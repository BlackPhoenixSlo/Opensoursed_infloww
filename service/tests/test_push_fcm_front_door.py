import asyncio
from datetime import datetime, timezone
import json
import os
import pathlib
import sys
import threading
import time
import uuid
from unittest import mock

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from sqlalchemy import delete, select

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fcm_fixtures import Google, KEY_FILE, _body, _install, check_secrets
import _agency_fixtures as fx
import accounts as registry
import auth
import events
import push_api
import push_fcm
import push_native
import push_scope
import push_send
from db.engine import get_session
from db.models import PushSent, PushSubscription

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
(registry.ACCOUNTS_DIR / A / "latest.json").write_text("{}")
OWNER_A = fx.login_owner("agency_a_owner")
CHATTER_A = fx.login_chatter("chatter_a")
BRAND = "com.inflowwww.app"
PHONE = "cXy9-Ph0ne_" + "P" * 150 + ":APA91b"
TIPPER = "tIp9-Ph0ne_" + "T" * 150 + ":APA91b"
DEVICE_PREFIXES = (PHONE[:40], TIPPER[:40])


def _key_off() -> None:
    KEY_FILE.unlink(missing_ok=True)
    assert not push_fcm.enabled()


async def _boot(g: Google, rows=(), env=None) -> None:
    await push_send.stop()
    push_scope.clear()
    push_send._platforms.clear()
    push_send._n.clear()
    push_send._disabled = None
    push_api._puts.clear()
    push_api._test_requests.clear()
    async with get_session() as s:
        await s.execute(delete(PushSent))
        await s.execute(delete(PushSubscription))
        for r in rows:
            s.add(r)
    real = httpx.AsyncClient
    with mock.patch.dict(os.environ, env or {}), \
            mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(g), **kw)):
        await push_send.start()


def _waiting(q: asyncio.Queue) -> bool:
    return q.empty() and sum(not f.done() for f in q._getters) == 1


def _idle() -> bool:
    return (push_send._inbox is not None and _waiting(push_send._inbox) and len(push_send._workers) > 0
            and all(_waiting(q) for q in push_send._workers) and not push_send._retries)


async def _settle(cond=lambda: True, t=3.0) -> None:
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond() and _idle():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"push pipeline not settled in {t}s: cond={cond()} stats={push_send.stats()}")


def _phone_body(types=("message", "purchases"), token=PHONE) -> dict:
    return {"provider": "fcm", "topic": BRAND, "token": token, "types": list(types), "platforms": {"onlyfans": True}}


async def _put(client, body) -> httpx.Response:
    return await asyncio.to_thread(client.put, "/push/native", json=body)


async def _get_key(client) -> httpx.Response:
    return await asyncio.to_thread(client.get, "/push/key")


def _to(req: httpx.Request) -> tuple[str, str]:
    msg = _body(req)["message"]
    return msg["token"], msg["data"]["tag"]


def _phone_row(client, types=("message",)) -> PushSubscription:
    pid, issued = auth.parse_cookie_issued(client.cookies.get(auth.COOKIE_NAME))
    return PushSubscription(id=uuid.uuid4().hex, endpoint=f"native:fcm:{BRAND}:{PHONE}", p256dh="", auth="",
                            principal_kind="user", principal_id=pid, issued_ms=int(issued),
                            types=json.dumps(sorted(types)), platforms="{}")


async def _rows(**where) -> list:
    async with get_session() as s:
        stmt = select(PushSubscription)
        for k, v in where.items():
            stmt = stmt.where(getattr(PushSubscription, k) == v)
        return (await s.execute(stmt)).scalars().all()


async def _sent(sub_id) -> list:
    async with get_session() as s:
        return (await s.execute(select(PushSent.tag).where(PushSent.sub_id == sub_id))).scalars().all()


def dm(mid, tip=False, fan=4242):
    m = {"id": mid, "fromUser": {"id": fan, "name": "Tom"}, "toUser": {"id": int(A)}, "text": f"msg {mid}",
         "createdAt": datetime.now(timezone.utc).isoformat()}
    if tip:
        m.update(isTip=True, tipAmount=5)
    return {"api2_chat_message": m, "__account_id": A}


def purchase(nid, fan=4242):
    return {"purchase_notified": {"notif_id": str(nid), "fan_id": fan, "message_id": 1, "amount_cents": 1500,
                                  "created_at": None, "name": "Tom"}, "__account_id": A}


def test_front_door_key_gates_registration_and_key_report():
    async def go():
        _key_off()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        g = Google(key)
        await _boot(g)
        r = await _put(OWNER_A, _phone_body())
        assert r.status_code == 400 and "fcm push is not configured" in r.text, r.text
        assert await _rows() == [] and not push_send._subs
        _install(key=key)
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is True is push_fcm.enabled(), r.text
        r = await _put(OWNER_A, _phone_body())
        assert r.status_code == 200, r.text
        assert [x.endpoint for x in await _rows(id=r.json()["id"])] == [f"native:fcm:{BRAND}:{PHONE}"]
        before = [(x.id, x.types, x.updated_at) for x in await _rows()]
        _key_off()
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is False, r.text
        r = await _put(OWNER_A, _phone_body(types=["message", "tip"]))
        assert r.status_code == 400 and "fcm push is not configured" in r.text, r.text
        assert [(x.id, x.types, x.updated_at) for x in await _rows()] == before
        await push_send.stop()
    asyncio.run(go())


def test_front_door_dm_one_request_replay_none_unsubscribed_none():
    async def go():
        g = Google(_install())
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body(types=("message",)))).json()["id"]
        await events.handle_event(dm(801))
        await _settle(lambda: len(g.sends) == 1)
        assert len(g.sends) == 1, len(g.sends)
        assert await _sent(sid) == []
        msg = _body(g.sends[0])["message"]
        assert msg["token"] == PHONE
        assert msg["data"]["href"] == f"/messages-pro/{A}/4242?fanTab=Tom", msg["data"]
        assert msg["data"]["tag"] == f"{A}:m801" and msg["data"]["type"] == "message"
        assert msg["data"]["sid"] == sid, msg["data"]
        assert msg["android"]["priority"] == "HIGH" and msg["android"]["notification"]["channel_id"] == "activity"
        await events.handle_event(dm(801))
        await _settle()
        assert len(g.sends) == 1, "a replayed DM was pushed twice"
        assert (await _put(OWNER_A, _phone_body(types=("message", "tip"), token=TIPPER))).status_code == 200
        await events.handle_event(dm(802, tip=True))
        await _settle()
        assert [_to(r) for r in g.sends[1:]] == [(TIPPER, f"{A}:m802")], [_to(r) for r in g.sends]
        await events.handle_event(dm(803))
        await _settle()
        assert sorted(_to(r) for r in g.sends[2:]) == sorted([(PHONE, f"{A}:m803"), (TIPPER, f"{A}:m803")])
        assert push_send.stats()["native"]["fcm"] == {"sent": 4, "failed": 0, "pruned": 0}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_purchase_leaves_push_sent_row():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(
            400 if n == 1 else 200, json={"name": "projects/p/messages/1"}))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body(types=("purchases",)))).json()["id"]
        await events.handle_event(purchase(9300))
        await _settle(lambda: len(g.sends) == 1)
        assert await _sent(sid) == [], await _sent(sid)
        await events.handle_event(purchase(9301))
        await _settle(lambda: len(g.sends) == 2)
        assert len(g.sends) == 2 and await _sent(sid) == [f"{A}:9301"], (len(g.sends), await _sent(sid))
        await push_send.stop()
    asyncio.run(go())


def test_front_door_unregistered_prunes_db_and_cache():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(200, json={"name": "projects/p/messages/1"})
                   if _to(req)[0] == TIPPER else httpx.Response(
                       404, json={"error": {"code": 404, "details": [{"errorCode": "UNREGISTERED"}]}}))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        other = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        keep = (await _put(other, _phone_body(token=TIPPER))).json()["id"]
        await events.handle_event(dm(811))
        await _settle(lambda: sid not in push_send._subs and len(g.sends) == 2)
        assert len(g.sends) == 2 and await _rows(id=sid) == [] and sid not in push_send._subs
        assert [x.id for x in await _rows(id=keep)] == [keep] and keep in push_send._subs
        assert push_send.stats()["native"]["fcm"] == {"sent": 1, "failed": 0, "pruned": 1}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_bare_and_not_found_404_keep_db_and_cache():
    bodies = [{}, {"error": {"code": 404, "status": "NOT_FOUND", "details": [{"errorCode": "NOT_FOUND"}]}}]

    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(404, json=bodies[n - 1]))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        await events.handle_event(dm(812))
        await _settle(lambda: len(g.sends) == 1)
        await events.handle_event(dm(813))
        await _settle(lambda: len(g.sends) == 2)
        assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m812"), (PHONE, f"{A}:m813")], [_to(r) for r in g.sends]
        assert [x.id for x in await _rows(id=sid)] == [sid] and sid in push_send._subs
        assert push_send.stats()["native"]["fcm"] == {"sent": 0, "failed": 2, "pruned": 0}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_logout_removes_fcm_row():
    async def go():
        g = Google(_install())
        await _boot(g)
        phone = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        sid = (await _put(phone, _phone_body())).json()["id"]
        await asyncio.sleep(0.01)
        other = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        keep = (await _put(other, _phone_body(token=TIPPER))).json()["id"]
        assert await _rows(id=sid) and sid in push_send._subs and keep != sid
        assert (await asyncio.to_thread(phone.post, "/auth/logout")).status_code == 200
        assert await _rows(id=sid) == [] and sid not in push_send._subs
        assert [x.id for x in await _rows(id=keep)] == [keep] and keep in push_send._subs
        await push_send.stop()
    asyncio.run(go())


class _SleepLog:
    def __init__(self):
        self.slept: list[float] = []

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def sleep(self, delay, *a, **kw):
        self.slept.append(delay)
        await asyncio.sleep(0)


@pytest.mark.parametrize("retry_after, delay, mid", [("0", 0.0, 821), (None, 60.0, 822), ("20000", None, 823)])
def test_front_door_429_honors_retry_after_within_budget(retry_after, delay, mid):
    async def go():
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        g = Google(_install(), fcm=lambda n, req: httpx.Response(429, headers=headers, json={})
                   if n == 1 else httpx.Response(200, json={}))
        await _boot(g)
        try:
            assert (await _put(OWNER_A, _phone_body())).status_code == 200
            log = _SleepLog()
            count = 1 if delay is None else 2
            with mock.patch.object(push_send, "asyncio", log):
                await events.handle_event(dm(mid))
                await _settle(lambda: len(g.sends) >= count)
            assert log.slept == ([] if delay is None else [delay])
            assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m{mid}")] * count
            assert push_send.stats()["retries"] == count - 1
        finally:
            await push_send.stop()
    asyncio.run(go())


def test_front_door_no_key_file_sends_nothing_and_keeps_row():
    async def go():
        _key_off()
        g = Google(rsa.generate_private_key(public_exponent=65537, key_size=2048))
        row = _phone_row(OWNER_A)
        await _boot(g, [row])
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is False, r.text
        await events.handle_event(dm(831))
        await _settle()
        assert g.hits == [], g.hits
        assert [x.id for x in await _rows()] == [row.id] and row.id in push_send._subs
        assert push_send.stats()["off_native"] == 1, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_hot_key_install_on_vapid_off_relay():
    saved = push_send._vapid

    async def go():
        _key_off()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        g = Google(key)
        row = _phone_row(OWNER_A)
        push_send._vapid = None
        await _boot(g, [row], {"VAPID_PRIVATE_KEY": "not-a-key"})
        assert "VAPID key unusable" in (push_send.disabled() or ""), push_send.disabled()
        r = await _get_key(OWNER_A)
        assert r.status_code == 503, r.text
        await events.handle_event(dm(841))
        await _settle()
        assert g.hits == [] and push_send.stats()["off_native"] == 1, g.hits
        _install(key=key)
        r = await _get_key(OWNER_A)
        assert r.status_code == 200, r.text
        assert r.json()["key"] is None and r.json()["native"]["fcm"] is True, r.json()
        await events.handle_event(dm(842))
        await _settle(lambda: len(g.sends) == 1)
        assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m842")], [_to(r) for r in g.sends]
        assert [x.id for x in await _rows()] == [row.id] and row.id in push_send._subs
        await push_send.stop()
    try:
        with mock.patch.dict(os.environ, {"APNS_CONFIG_FILE": str(KEY_FILE.with_name("no-apns.json"))}):
            asyncio.run(go())
    finally:
        push_send._vapid = saved
        push_send._disabled = None


def test_front_door_rebind_during_mint_sends_nothing():
    async def go():
        g = Google(_install())
        g.entered, g.gate = asyncio.Event(), asyncio.Event()
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        await events.handle_event(dm(851))
        await asyncio.wait_for(g.entered.wait(), 3)
        r = await _put(CHATTER_A, _phone_body())
        assert r.status_code == 200 and r.json()["id"] == sid, r.text
        g.gate.set()
        await _settle(lambda: len(g.mints) == 1)
        assert g.sends == [], "the old owner's notice reached the rebound device"
        st = push_send.stats()
        assert st["skipped"] == 1 and st["retries"] == 0 and st["native"]["fcm"] == {
            "sent": 0, "failed": 0, "pruned": 0}, st
        assert [x.principal_kind for x in await _rows(id=sid)] == ["chatter"]
        await push_send.stop()
    asyncio.run(go())


def test_send_test_rebind_during_mint_is_gone():
    async def go():
        g = Google(_install())
        g.entered, g.gate = asyncio.Event(), asyncio.Event()
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        sub = push_send._subs[sid]
        t = asyncio.create_task(push_send.send_test(sid, 0, sub.kind, sub.principal_id))
        await asyncio.wait_for(g.entered.wait(), 3)
        assert (await _put(CHATTER_A, _phone_body())).json()["id"] == sid
        g.gate.set()
        assert await t == {"status": None, "reason": "subscription gone"}
        assert g.sends == [], "the old owner's test reached the rebound device"
        await push_send.stop()
    asyncio.run(go())


def test_front_door_one_fcm_token_one_binding_across_topics():
    other = "com.example.app"
    lookalike = "aB:" + PHONE

    async def go():
        g = Google(_install())
        await _boot(g)
        old = (await _put(OWNER_A, _phone_body())).json()["id"]
        r = await _put(CHATTER_A, {**_phone_body(), "topic": other})
        assert r.status_code == 200, r.text
        new = r.json()["id"]
        rows = [(x.id, x.endpoint, x.principal_kind) for x in await _rows()]
        assert rows == [(new, f"native:fcm:{other}:{PHONE}", "chatter")], rows
        assert old not in push_send._subs and new in push_send._subs
        keep = (await _put(OWNER_A, _phone_body(token=lookalike))).json()["id"]
        assert (await _put(CHATTER_A, {**_phone_body(), "topic": other})).json()["id"] == new
        assert sorted(x.id for x in await _rows()) == sorted([new, keep]) and keep in push_send._subs
        await push_send.stop()
    with mock.patch.object(push_native, "TOPICS", push_native.TOPICS | {other}):
        asyncio.run(go())


def test_delete_native_by_id_is_principal_scoped():
    async def go():
        await _boot(Google(_install()))
        try:
            sid = (await _put(OWNER_A, _phone_body())).json()["id"]
            wrong = await asyncio.to_thread(CHATTER_A.request, "DELETE", "/push/subscription", json={"id": sid})
            assert wrong.json() == {"deleted": 0}
            assert len(await _rows(id=sid)) == 1
            right = await asyncio.to_thread(OWNER_A.request, "DELETE", "/push/subscription", json={"id": sid})
            assert right.json() == {"deleted": 1}
            assert not await _rows(id=sid) and sid not in push_send._subs
        finally:
            await push_send.stop()
    asyncio.run(go())


def test_native_test_distinguishes_google_auth_and_missing_config():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(401))
        await _boot(g)
        try:
            sid = (await _put(OWNER_A, _phone_body())).json()["id"]
            refused = await asyncio.to_thread(OWNER_A.post, "/push/test", json={"id": sid})
            assert refused.json() == {"status": 503, "reason": "fcm refused the relay's push credentials; check its key file"}
            def remove_key_during_mint(n):
                KEY_FILE.unlink()
                return httpx.Response(200, json={"access_token": "fixture-oauth-token", "expires_in": 3599})

            g.mint = remove_key_during_mint
            missing = await asyncio.to_thread(OWNER_A.post, "/push/test", json={"id": sid})
            assert missing.json() == {"status": 401, "reason": "fcm push is not configured on this relay"}
            assert len(g.mints) == 2 and len(g.sends) == 1
        finally:
            await push_send.stop()
    asyncio.run(go())


def test_native_put_waiting_on_endpoint_cannot_rebind_after_logout():
    async def go():
        await _boot(Google(_install()))
        try:
            old = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
            pid, issued = auth.parse_cookie_issued(old.cookies.get(auth.COOKIE_NAME))
            sid = (await _put(CHATTER_A, _phone_body())).json()["id"]
            endpoint = push_native.endpoint("fcm", BRAND, PHONE)
            lock = push_api._endpoint_locks.setdefault(f"native:fcm::{PHONE}", asyncio.Lock())
            async with lock:
                stale = asyncio.create_task(push_api._save("user", pid, int(issued), endpoint, "", "", ["message"], {}))
                await asyncio.sleep(0)
                assert not stale.done()
                assert (await asyncio.to_thread(old.post, "/auth/logout")).status_code == 200
            try:
                await stale
            except HTTPException as e:
                assert e.status_code == 401
            else:
                raise AssertionError("signed out PUT succeeded")
            assert (await _rows(id=sid))[0].principal_kind == "chatter"
            assert push_send._subs[sid].kind == "chatter"
        finally:
            await push_send.stop()
    asyncio.run(go())


def test_native_put_rebind_preserves_previous_owner_when_logout_lands_during_store():
    async def go():
        await _boot(Google(_install()))
        try:
            old = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
            sid = (await _put(CHATTER_A, _phone_body())).json()["id"]
            before, = await _rows(id=sid)
            store = push_api._store

            async def store_then_logout(*args):
                result = await store(*args)
                assert (await asyncio.to_thread(old.post, "/auth/logout")).status_code == 200
                return result

            with mock.patch.object(push_api, "_store", store_then_logout):
                stale = await _put(old, {**_phone_body(), "types": []})
            assert stale.status_code == 401
            after, = await _rows(id=sid)
            assert (after.principal_kind, after.principal_id, after.issued_ms, after.types) == (
                before.principal_kind, before.principal_id, before.issued_ms, before.types)
            assert push_send._subs[sid].kind == "chatter"
        finally:
            await push_send.stop()
    asyncio.run(go())


def test_native_test_push_caps_in_flight_and_rate_per_principal():
    entered, release = threading.Event(), threading.Event()

    def send(n, req):
        if n == 1:
            entered.set()
            assert release.wait(5)
        return httpx.Response(200, json={})

    async def go():
        g = Google(_install(), fcm=send)
        await _boot(g)
        try:
            sid = (await _put(OWNER_A, _phone_body())).json()["id"]
            body = {"id": sid}
            first = asyncio.create_task(asyncio.to_thread(OWNER_A.post, "/push/test", json=body))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                overlap = await asyncio.to_thread(OWNER_A.post, "/push/test", json=body)
                assert overlap.status_code == 429
            finally:
                release.set()
                assert (await first).json()["status"] == 200
            for _ in range(4):
                assert (await asyncio.to_thread(OWNER_A.post, "/push/test", json=body)).json()["status"] == 200
            assert (await asyncio.to_thread(OWNER_A.post, "/push/test", json=body)).status_code == 429
            other = (await _put(CHATTER_A, _phone_body(token=TIPPER))).json()["id"]
            assert (await asyncio.to_thread(CHATTER_A.post, "/push/test", json={"id": other})).json()["status"] == 200
            assert len(g.sends) == 6
        finally:
            await push_send.stop()
    asyncio.run(go())


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
