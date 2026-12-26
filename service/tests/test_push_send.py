#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402  (first: temp DB)

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import base64  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import secrets  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from unittest import mock  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

os.environ.setdefault("VAPID_SUBJECT", "mailto:push-test@example.com")

import http_ece  # noqa: E402
import httpx  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from sqlalchemy import delete, event, inspect, select, update
from sqlalchemy.orm import Session  # noqa: E402

_harness.bootstrap()
import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import accounts as registry  # noqa: E402
import auth  # noqa: E402
import chatter_identity_cache  # noqa: E402
import chatters  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import event_transcoder  # noqa: E402
import push_decide as pd  # noqa: E402
import push_notice as pn  # noqa: E402
import push_scope  # noqa: E402
import push_send  # noqa: E402
from db import of_writer, repo  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import ChatterUser, EventInbox, Fan, PushSent, PushSubscription, Transaction, User  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
for _aid in (A, B):
    registry.save_meta(_aid, {"id": _aid, "nickname": f"c{_aid}", "platform": "onlyfans"})
    (registry.ACCOUNTS_DIR / _aid / "latest.json").write_text("{}")
OWNER_A = fx.login_owner("agency_a_owner")
CHATTER_A = fx.login_chatter("chatter_a")
CHATTER_B = fx.login_chatter("chatter_b")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Browser:
    def __init__(self, client, kind="user", types=("purchases", "tip", "message")):
        self.priv = ec.generate_private_key(ec.SECP256R1())
        self.auth = secrets.token_bytes(16)
        self.id = uuid.uuid4().hex
        self.endpoint = f"https://fcm.googleapis.com/fcm/send/{self.id}"
        name = auth.COOKIE_NAME if kind == "user" else chatters.COOKIE_NAME
        parse = auth.parse_cookie_issued if kind == "user" else chatters.parse_cookie_issued
        pid, issued = parse(client.cookies.get(name))
        pub = self.priv.public_key().public_bytes(serialization.Encoding.X962,
                                                  serialization.PublicFormat.UncompressedPoint)
        self.row = PushSubscription(id=self.id, endpoint=self.endpoint, p256dh=_b64(pub), auth=_b64(self.auth),
                                    principal_kind=kind, principal_id=pid, issued_ms=issued,
                                    types=json.dumps(sorted(types)), platforms="{}")
        self.got: list[dict] = []

    def decrypt(self, body: bytes) -> dict:
        return json.loads(http_ece.decrypt(body, private_key=self.priv, auth_secret=self.auth, version="aes128gcm"))


class PushService:
    def __init__(self, browsers, status=lambda b, n: 201, delay=None):
        self.by_ep = {b.endpoint: b for b in browsers}
        self.status, self.delay, self.reqs, self.n = status, delay, [], 0

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        self.n += 1
        n = self.n
        if self.delay:
            await self.delay(n)
        b = self.by_ep[str(req.url)]
        self.reqs.append(req)
        st = self.status(b, n)
        if 200 <= st < 300:
            b.got.append(b.decrypt(req.content))
        return httpx.Response(st)


async def _db(stmt):
    async with get_session() as s:
        r = await s.execute(stmt)
        return r.scalars().all() if hasattr(stmt, "column_descriptions") and stmt.is_select else None


async def _rows(stmt, n: int, t: float = 3.0) -> list:
    end = time.monotonic() + t
    while len(rows := await _db(stmt)) < n and time.monotonic() < end:
        await asyncio.sleep(0.01)
    return rows


async def _start(svc) -> None:
    real = httpx.AsyncClient
    with mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(svc), **kw)):
        await push_send.start()


async def _boot(browsers, svc) -> None:
    await push_send.stop()
    push_scope.clear()
    push_send._platforms.clear()
    push_send._currencies.clear()
    push_send._currency_reads.clear()
    push_send._marks = None
    push_send._n.clear()
    push_send._lat_ms.clear()
    push_send._disabled = None
    async with get_session() as s:
        await s.execute(delete(PushSent))
        await s.execute(delete(PushSubscription))
        for b in browsers:
            s.add(b.row)
    await _start(svc)
    assert push_send.disabled() is None


async def _settle(cond=lambda: False, t=3.0) -> None:
    end, idle = time.monotonic() + t, 0
    while time.monotonic() < end:
        if cond():
            return
        busy = push_send._inbox.qsize() + sum(q.qsize() for q in push_send._workers) + len(push_send._retries)
        idle = idle + 1 if busy == 0 else 0
        if idle >= 15:
            return
        await asyncio.sleep(0.01)


def purchase(nid, aid=A, fan=4242, cents=1500):
    return {"purchase_notified": {"notif_id": str(nid), "fan_id": fan, "message_id": 1, "amount_cents": cents,
                                  "created_at": None, "name": "Tom"}, "__account_id": aid}


def dm(mid, aid=A, tip=False, fan=4242):
    m = {"id": mid, "fromUser": {"id": fan, "name": "Tom"}, "toUser": {"id": int(aid)}, "text": f"msg {mid}",
         "createdAt": datetime.utcnow().isoformat()}
    if tip:
        m.update(isTip=True, tipAmount=5)
    return {"api2_chat_message": m, "__account_id": aid}


def test_one_push_per_notice_headers_and_payload():
    async def go():
        b = Browser(OWNER_A)
        svc = PushService([b])
        await _boot([b], svc)
        for _ in range(3):
            await events.broadcast(purchase(9001))
        await events.broadcast(dm(777, tip=True))
        await events.broadcast(purchase(9002, aid=B))
        await events.broadcast({"chat_responded": {}, "__account_id": A})
        await _settle()
        assert [p["tag"] for p in b.got] == [f"{A}:9001", f"{A}:m777"], b.got
        assert b.got[0] == pn.payload(pn.notices_for({**purchase(9001), "__st": b.got[0]["at"]})[0])
        assert b.got[1]["type"] == "tip" and b.got[1]["body"] == "Tipped you $5"
        h = svc.reqs[0].headers
        assert h["ttl"] == "14400" and h["urgency"] == "high" and h["content-encoding"] == "aes128gcm"
        assert h["authorization"].startswith("vapid t=") and f"k={push_send.public_key()}" in h["authorization"]
        sent = await _rows(select(PushSent.tag).where(PushSent.sub_id == b.id), 1)
        assert sent == [f"{A}:9001"], "DMs are not persisted: their freshness gate drops a replay"
        st = push_send.stats()
        assert st["sent"] == 2 and st["p95_ms"] is not None and events.sse_stats()["push"]["sent"] == 2
        await push_send.stop()
    asyncio.run(go())


def test_push_sent_survives_restart():
    async def go():
        b = Browser(OWNER_A)
        svc = PushService([b])
        await _boot([b], svc)
        await events.broadcast(purchase(9100))
        await _settle(lambda: len(b.got) == 1)
        assert await _rows(select(PushSent.tag), 1) == [f"{A}:9100"]
        await push_send.stop()
        await _start(svc)
        assert push_send._subs[b.id].seen.has(f"{A}:9100", time.monotonic())
        await events.broadcast(purchase(9100))
        await events.broadcast(purchase(9101))
        await _settle(lambda: len(b.got) == 2)
        assert [p["tag"] for p in b.got] == [f"{A}:9100", f"{A}:9101"], b.got
        assert len(await _rows(select(PushSent), 2)) == 2
        async with get_session() as s:
            await s.execute(update(PushSent).values(sent_at=datetime.utcnow() - timedelta(hours=25)))
        await push_send.stop()
        await _start(svc)
        assert await _db(select(PushSent)) == []
        await push_send.stop()
    asyncio.run(go())


def toasts(*rows, aid=A):
    return {"toasts": list(rows), "__account_id": aid}


def test_replayed_tip_and_new_sub_toasts_push_once_across_restart():
    async def go():
        b = Browser(OWNER_A, types=("tip", "subscribed"))
        svc = PushService([b])
        await _boot([b], svc)
        frame = toasts({"id": 9200, "type": "tip", "text": "tipped you $5", "data": {"relatedUser": {"id": 4242, "name": "Tom"}}},
                       {"id": 9201, "type": "subscribed", "subType": "new_subscriber", "text": "subscribed",
                        "data": {"relatedUser": {"id": 4243, "name": "Ann"}}})
        await events.broadcast(frame)
        await events.broadcast(frame)
        await _settle(lambda: len(b.got) == 2)
        await _rows(select(PushSent), 2)
        await push_send.stop()
        await _start(svc)
        await events.broadcast(frame)
        await _settle()
        assert sorted(p["tag"] for p in b.got) == [f"{A}:9200", f"{A}:9201"], b.got
        await push_send.stop()
    asyncio.run(go())


def tip(i, usd=5):
    return {"id": i, "type": "tip", "text": f"tipped you ${usd}", "data": {"relatedUser": {"id": 4242, "name": "Tom"}}}


def sub(i):
    return {"id": i, "type": "subscribed", "subType": "new_subscriber", "text": "subscribed",
            "data": {"relatedUser": {"id": 4243, "name": "Ann"}}}


def fanned(fanout):
    return [[t.get("id") for t in c.args[0]["toasts"]] for c in fanout.call_args_list]


def toast_rows(i):
    return select(EventInbox).where(EventInbox.provider_event_id == f"toasts:{A}:{i}")


def restart_memory():
    events._toast_keys.clear()


async def drain() -> None:
    while events._publishing:
        await asyncio.gather(*list(events._publishing), return_exceptions=True)


async def handle(frame) -> None:
    await events.handle_event(frame)
    await drain()


@contextlib.asynccontextmanager
async def toast_run(types=("tip",)):
    b = Browser(OWNER_A, types=types)
    svc = PushService([b])
    await _boot([b], svc)
    events_persist.start_persist_worker()
    try:
        with mock.patch.object(events, "broadcast", wraps=events.broadcast) as fanout:
            yield b, fanout, svc
    finally:
        await events_persist.stop_persist_worker()
        await push_send.stop()


def test_rebatched_toasts_after_restart_alert_only_the_new_item():
    async def go():
        async with toast_run() as (b, fanout, svc):
            await handle(toasts(tip(9300)))
            await _settle(lambda: len(b.got) == 1)
            assert await _rows(toast_rows(9300), 1)
            restart_memory()
            async with get_session() as s:
                await s.execute(delete(PushSent))
            await push_send.stop()
            await _start(svc)
            await handle(toasts(tip(9300)))
            await handle(toasts(tip(9300), tip(9301, 6)))
            assert fanned(fanout) == [[9300], [9301]], "only the item event_inbox lacks reaches a tab"
            await _settle(lambda: len(b.got) == 2)
            assert [p["tag"] for p in b.got] == [f"{A}:9300", f"{A}:9301"], b.got
            assert len(await _db(toast_rows(9300))) == 1 and len(await _rows(toast_rows(9301), 1)) == 1
    asyncio.run(go())


def test_two_distinct_tips_both_alert():
    async def go():
        async with toast_run() as (b, fanout, svc):
            await handle(toasts(tip(9310)))
            await handle(toasts(tip(9311)))
            assert fanned(fanout) == [[9310], [9311]]
            await _settle(lambda: len(b.got) == 2)
            assert [p["tag"] for p in b.got] == [f"{A}:9310", f"{A}:9311"], b.got
    asyncio.run(go())


def test_mixed_frame_keyed_unkeyed_and_duplicate_ids():
    async def go():
        async with toast_run() as (b, fanout, svc):
            idless = {"type": "tip", "text": "tipped you $1"}
            await handle(toasts(tip(9360), idless, tip(9360), tip(0), tip(True)))
            restart_memory()
            await handle(toasts(tip(9360), idless))
            assert fanned(fanout) == [[9360, None, 0, True], [None]], "id-less or invalid ids never drop; a repeated id alerts once"
            assert len(await _rows(toast_rows(9360), 1)) == 1
            assert await _db(select(EventInbox).where(EventInbox.provider_event_id.in_([f"toasts:{A}:0", f"toasts:{A}:True"]))) == []
    asyncio.run(go())


def test_same_toast_on_two_sockets_at_once_alerts_once():
    async def go():
        async with toast_run() as (b, fanout, svc):
            await asyncio.gather(handle(toasts(tip(9330))), handle(toasts(tip(9330))))
            assert fanned(fanout) == [[9330]], "the toast is claimed once before fan-out"
            await _settle(lambda: len(b.got) == 1)
            assert [p["tag"] for p in b.got] == [f"{A}:9330"], b.got
            assert len(await _rows(toast_rows(9330), 1)) == 1
    asyncio.run(go())


def test_claims_in_one_writer_batch_are_atomic():
    async def go():
        async with toast_run():
            sizes, real = [], of_writer._commit

            async def commit(batch):
                sizes.append(sum(len(e.items) for e in batch))
                return await real(batch)

            def row(i):
                return {"account_id": A, "source": "of_ws", "event_type": "toasts",
                        "payload": {"toasts": [tip(i)]}, "provider_event_id": f"toasts:{A}:{i}"}

            with mock.patch.object(of_writer, "_commit", commit):
                got = await asyncio.gather(repo.claim_events([row(9340)]), repo.claim_events([row(9340)]),
                                           repo.claim_events([row(9341)]))
            assert sizes == [3], sizes
            assert got == [{f"toasts:{A}:9340"}, set(), {f"toasts:{A}:9341"}], got
    asyncio.run(go())


@contextlib.contextmanager
def _warnings(log):
    got: list[logging.LogRecord] = []
    h = logging.Handler(logging.WARNING)
    h.emit = got.append
    log.addHandler(h)
    try:
        yield got
    finally:
        log.removeHandler(h)


def test_toast_claim_error_delivers_the_frame_whole():
    async def go():
        async with toast_run() as (b, fanout, svc):
            await handle(toasts(tip(9320)))
            assert await _rows(toast_rows(9320), 1)
            restart_memory()
            with _warnings(events.log) as recs, \
                    mock.patch("db.repo.claim_events", side_effect=RuntimeError("db down")):
                await handle(toasts(tip(9320), tip(9321)))
            assert fanned(fanout) == [[9320], [9320, 9321]], "fail open: a claim error never drops a tip"
            assert any("toast claim failed" in r.getMessage() and r.exc_info is not None for r in recs), [
                (r.getMessage(), r.exc_info) for r in recs]
            assert len(await _rows(toast_rows(9321), 1)) == 1, "the delivered item's key is stored for the next replay"
    asyncio.run(go())


def test_slow_claim_delivers_within_the_bound():
    async def go():
        async with toast_run() as (b, fanout, svc):
            async def stuck(rows):
                await asyncio.sleep(30)
            with _warnings(events.log) as recs, mock.patch("db.repo.claim_events", stuck), \
                    mock.patch.object(events, "CLAIM_TIMEOUT_S", 0.2):
                t0 = time.monotonic()
                await handle(toasts(tip(9370)))
                took = time.monotonic() - t0
            assert took < 1.0 and fanned(fanout) == [[9370]], took
            claim = [r for r in recs if "toast claim" in r.getMessage()]
            assert claim and all("toast claim exceeded" in r.getMessage() and r.levelno == logging.WARNING
                                 and r.exc_info is None for r in claim), [(r.getMessage(), r.exc_info) for r in claim]
            await _settle(lambda: len(b.got) == 1)
    asyncio.run(go())


def test_cancelled_pump_mid_claim_still_alerts():
    async def go():
        async with toast_run() as (b, fanout, svc):
            real = repo.claim_events

            async def slow(rows):
                await asyncio.sleep(0.2)
                return await real(rows)
            with mock.patch("db.repo.claim_events", slow):
                pump = asyncio.ensure_future(events.handle_event(toasts(tip(9380))))
                await asyncio.sleep(0.05)
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump
                await asyncio.sleep(0.4)
            assert len(await _db(toast_rows(9380))) == 1
            assert fanned(fanout) == [[9380]], "a committed claim reaches the tabs"
            await _settle(lambda: len(b.got) == 1)
    asyncio.run(go())


def test_live_path_failure_still_alerts_a_claimed_toast():
    async def go():
        for i, (target, name) in enumerate([(event_transcoder, "announce_live"), (events, "bump_inbound"),
                                            (events_persist, "enqueue")]):
            async with toast_run() as (b, fanout, svc):
                with mock.patch.object(target, name, side_effect=RuntimeError("boom")):
                    await handle(toasts(tip(9400 + i)))
                assert fanned(fanout) == [[9400 + i]], name
                assert len(await _db(toast_rows(9400 + i))) == 1
    asyncio.run(go())


def test_toast_during_shutdown_is_not_claimed():
    async def go():
        async with toast_run() as (b, fanout, svc):
            events._closing = True
            try:
                await handle(toasts(tip(9390)))
            finally:
                events._closing = False
            restart_memory()
            await handle(toasts(tip(9390)))
            assert fanned(fanout) == [[9390], [9390]], "OF's replay after the restart alerts"
            assert len(await _rows(toast_rows(9390), 1)) == 1
    asyncio.run(go())


def test_replayed_sub_toast_pokes_no_automation():
    async def go():
        async with toast_run(types=("subscribed",)) as (b, fanout, svc):
            with mock.patch("automation_executor.poke_rule") as poke:
                welcomes = lambda: [c.args[1] for c in poke.call_args_list].count("send_welcome")

                async def feed(*ids, want):
                    await handle(toasts(*(sub(i) for i in ids)))
                    end = time.monotonic() + 3
                    while welcomes() < want and time.monotonic() < end:
                        await asyncio.sleep(0.01)
                    await asyncio.sleep(0.1)
                    assert welcomes() == want, poke.call_args_list
                await feed(9395, want=1)
                await feed(9395, want=1)
                await feed(9395, 9396, want=2)
                assert await _rows(toast_rows(9396), 1)
                restart_memory()
                await feed(9395, 9396, want=2)
            assert fanned(fanout) == [[9395], [9396]]
    asyncio.run(go())


def test_slow_claim_never_blocks_the_socket_pump():
    async def go():
        async with toast_run() as (b, fanout, svc):
            real = repo.claim_events

            async def slow(rows):
                await asyncio.sleep(0.3)
                return await real(rows)
            with mock.patch("db.repo.claim_events", slow):
                t0 = time.monotonic()
                await events.handle_event(toasts(tip(9410)))
                took = time.monotonic() - t0
                await drain()
            assert took < 0.1, took
            assert fanned(fanout) == [[9410]]
            assert len(await _db(toast_rows(9410))) == 1
    asyncio.run(go())


def test_blocked_creator_toast_still_alerts():
    async def go():
        async with toast_run() as (b, fanout, svc):
            await handle(toasts(tip(9420), aid="999000111"))
            assert fanned(fanout) == [[9420]], "an unavailable Creator's claim fails open"
    asyncio.run(go())


def test_gone_prunes_forbidden_kept():
    async def go():
        g410, g404, f403 = Browser(OWNER_A), Browser(OWNER_A), Browser(OWNER_A)
        code = {g410.id: 410, g404.id: 404, f403.id: 403}
        svc = PushService([g410, g404, f403], status=lambda b, n: code[b.id])
        await _boot([g410, g404, f403], svc)
        await events.broadcast(purchase(9200))
        await _settle()
        left = await _db(select(PushSubscription.id))
        assert left == [f403.id] and set(push_send._subs) == {f403.id}
        st = push_send.stats()
        assert (st["pruned"], st["failed"], st["forbidden"]) == (2, 1, 1), st
        await push_send.stop()
    asyncio.run(go())


def test_retry_is_a_task_not_a_sleeping_worker():
    async def go():
        old = pd.RETRY_DELAYS_S
        pd.RETRY_DELAYS_S = (0.3, 0.3)
        try:
            flaky, ok = Browser(OWNER_A), Browser(OWNER_A)
            svc = PushService([flaky, ok], status=lambda b, n: 503 if b is flaky and len(flaky.got) == 0
                              and sum(r.url == flaky.endpoint for r in svc.reqs) == 1 else 201)
            push_send.N_WORKERS, n_old = 1, push_send.N_WORKERS
            await _boot([flaky, ok], svc)
            await events.broadcast(purchase(9300))
            await _settle(lambda: len(ok.got) == 1, 0.25)
            assert len(ok.got) == 1, "the worker did not wait on flaky's retry"
            await _settle(lambda: len(flaky.got) == 1)
            assert len(flaky.got) == 1 and push_send.stats()["retries"] == 1
        finally:
            pd.RETRY_DELAYS_S = old
            push_send.N_WORKERS = n_old
            await push_send.stop()
    asyncio.run(go())


def test_dead_session_prunes():
    async def go():
        b = Browser(OWNER_A)
        svc = PushService([b])
        await _boot([b], svc)
        async with get_session() as s:
            await s.execute(update(User).where(User.id == IDS["agency_a_owner"])
                            .values(sessions_valid_after=datetime.utcnow() + timedelta(seconds=5)))
        await events.broadcast({"sessions_revoked": {}, "__account_id": A})
        await events.broadcast(purchase(9400))
        await _settle()
        assert b.got == [] and b.id not in push_send._subs and await _db(select(PushSubscription)) == []
        async with get_session() as s:
            await s.execute(update(User).where(User.id == IDS["agency_a_owner"]).values(sessions_valid_after=None))
        await push_send.stop()
    asyncio.run(go())


def test_send_time_recheck():
    async def go():
        gate = asyncio.Event()

        async def hold(n):
            if n == 1:
                await gate.wait()
        b = Browser(OWNER_A)
        svc = PushService([b], delay=hold)
        await _boot([b], svc)
        await events.broadcast(dm(1))
        await events.broadcast(dm(2))
        await events.broadcast(purchase(9500))
        await _settle(lambda: svc.n == 1 and push_send.stats()["queued"] == 2)
        cur = push_send._subs[b.id]
        push_send.upsert(push_send.Sub(cur.id, cur.endpoint, cur.p256dh, cur.auth, cur.kind, cur.principal_id,
                                       cur.issued_ms, frozenset({"purchases"}), {}))
        gate.set()
        await _settle()
        assert [p["tag"] for p in b.got] == [f"{A}:m1", f"{A}:9500"], b.got
        assert push_send.stats()["skipped"] == 1
        await push_send.stop()
    asyncio.run(go())


def test_stale_or_undated_dm_never_pushes():
    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        old, undated, garbage = dm(1101), dm(1102), dm(1103)
        old["api2_chat_message"]["createdAt"] = (datetime.utcnow() - timedelta(minutes=6)).isoformat()
        del undated["api2_chat_message"]["createdAt"]
        garbage["api2_chat_message"]["createdAt"] = "not a time"
        for f in (old, undated, garbage):
            await events.broadcast(f)
        await events.broadcast(purchase(9150))
        await events.broadcast(dm(1104))
        await _settle(lambda: len(b.got) >= 2)
        assert [p["tag"] for p in b.got] == [f"{A}:9150", f"{A}:m1104"], b.got
        assert push_send.stats()["stale"] == 3, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_platform_read_failure_is_not_onlyfans():
    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        meta = registry.ACCOUNTS_DIR / A / "meta.json"
        good = meta.read_text()
        for bad in ("{not json", "[]"):
            meta.write_text(bad)
            try:
                await events.broadcast(purchase(9160))
                await _settle()
            finally:
                meta.write_text(good)
            assert b.got == [] and A not in push_send._platforms, (bad, b.got, push_send._platforms)
        assert push_send.stats()["no_platform"] == 2, push_send.stats()
        await events.broadcast(purchase(9161))
        await _settle(lambda: bool(b.got))
        assert [p["tag"] for p in b.got] == [f"{A}:9161"], b.got
        assert push_send._platforms[A][1] == "onlyfans"
        await push_send.stop()
    asyncio.run(go())


def test_platform_legacy_meta_without_key_is_onlyfans():
    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        meta = registry.ACCOUNTS_DIR / A / "meta.json"
        good = meta.read_text()
        meta.write_text(json.dumps({"id": A}))
        try:
            await events.broadcast(purchase(9170))
            await _settle(lambda: bool(b.got))
        finally:
            meta.write_text(good)
        assert [p["tag"] for p in b.got] == [f"{A}:9170"] and push_send._platforms[A][1] == "onlyfans", b.got
        await push_send.stop()
    asyncio.run(go())


def test_dm_that_ages_out_before_a_retry_is_dropped():
    async def go():
        b = Browser(OWNER_A)
        aged = []

        def status(_b, n):
            if n == 1:
                aged.append(pd.DM_FRESH_S)
                pd.DM_FRESH_S = 1
                return 503
            return 201
        svc = PushService([b], status=status)
        await _boot([b], svc)
        f = dm(1301)
        f["api2_chat_message"]["createdAt"] = (datetime.utcnow() - timedelta(seconds=2)).isoformat()
        try:
            await events.broadcast(f)
            await _settle(lambda: push_send.stats()["stale"] == 1, t=5.0)
        finally:
            pd.DM_FRESH_S = aged[0] if aged else pd.DM_FRESH_S
        assert svc.n == 1 and b.got == [], (svc.n, b.got)
        assert push_send.stats()["stale"] == 1, push_send.stats()
        await events.broadcast(purchase(9180))
        await _settle(lambda: bool(b.got))
        assert [p["tag"] for p in b.got] == [f"{A}:9180"], "a purchase is never aged out"
        await push_send.stop()
    asyncio.run(go())


def test_group_change_while_queued_follows_current_binding():
    import split_inbox

    async def go():
        gate = asyncio.Event()

        async def hold(n):
            if n == 1:
                await gate.wait()
        ca = Browser(CHATTER_A, "chatter")
        svc = PushService([ca], delay=hold)
        pid = ca.row.principal_id
        split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {pid: 2}})
        try:
            await _boot([ca], svc)
            await events.broadcast(dm(1201, fan=4243))
            await events.broadcast(dm(1202, fan=4245))
            await _settle(lambda: svc.n == 1 and push_send.stats()["queued"] == 1)
            split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {pid: 1}})
            gate.set()
            await _settle()
            assert [p["tag"] for p in ca.got] == [f"{A}:m1201"], ca.got
            assert push_send.stats()["skipped"] == 1, push_send.stats()
        finally:
            split_inbox._configs.pop(A, None)
            await push_send.stop()
    asyncio.run(go())


def test_chatter_scope_and_unassign():
    async def go():
        ca, cb = Browser(CHATTER_A, "chatter"), Browser(CHATTER_B, "chatter")
        svc = PushService([ca, cb])
        await _boot([ca, cb], svc)
        await events.broadcast(purchase(9600))
        await _settle()
        assert [p["tag"] for p in ca.got] == [f"{A}:9600"] and cb.got == []
        async with get_session() as s:
            await s.execute(delete(ChatterUser).where(ChatterUser.chatter_id == IDS["chatter_a"]))
        chatter_identity_cache.invalidate()
        await events.broadcast({"assignment_changed": {}, "__agency": IDS["agency_a_owner"]})
        await events.broadcast(purchase(9601))
        await _settle()
        assert len(ca.got) == 1 and ca.id in push_send._subs, "no push, but the session lives"
        async with get_session() as s:
            s.add(ChatterUser(chatter_id=IDS["chatter_a"], user_id=IDS["agency_a_owner"], created_at=datetime.utcnow()))
        chatter_identity_cache.invalidate()
        await push_send.stop()
    asyncio.run(go())


def test_live_account_filter():
    async def go():
        b = Browser(OWNER_A)
        svc = PushService([b])
        latest = registry.ACCOUNTS_DIR / A / "latest.json"
        latest.unlink()
        try:
            await _boot([b], svc)
            await events.broadcast(purchase(9700))
            await _settle()
            assert b.got == [], "no captured session: not a live Creator"
        finally:
            latest.write_text("{}")
        assert await account_health.deactivate(A)
        push_scope.clear()
        await events.broadcast(purchase(9701))
        await _settle()
        assert b.got == [], "deactivated"
        await account_health.activate(A)
        push_scope.clear()
        await events.broadcast(purchase(9702))
        await _settle()
        assert [p["tag"] for p in b.got] == [f"{A}:9702"], "live again"
        await push_send.stop()
    asyncio.run(go())


def test_order_kept_per_sub_under_jitter():
    async def go():
        rnd = random.Random(7)

        async def jitter(n):
            await asyncio.sleep(rnd.random() * 0.004)
        bs = [Browser(OWNER_A, types=("message",)) for _ in range(6)]
        svc = PushService(bs, delay=jitter)
        await _boot(bs, svc)
        assert len({pd.shard(b.id, push_send.N_WORKERS) for b in bs}) > 1
        for i in range(40):
            await events.broadcast(dm(1000 + i))
        await _settle(lambda: all(len(b.got) == 40 for b in bs), 10)
        want = [f"{A}:m{1000 + i}" for i in range(40)]
        assert all([p["tag"] for p in b.got] == want for b in bs), [(len(b.got), [p["tag"][-4:] for p in b.got][:12]) for b in bs]
        await push_send.stop()
    asyncio.run(go())


def test_stalled_push_service_never_blocks_fanout():
    async def go():
        stall = asyncio.Event()

        async def hang(n):
            await stall.wait()
        b = Browser(OWNER_A, types=("message",))
        await _boot([b], PushService([b], delay=hang))
        N = push_send.INBOX_MAX + 5000
        frames = [dm(50_000 + i) for i in range(N)]
        t = time.perf_counter()
        for f in frames:
            events._fanout(f)
        dt = time.perf_counter() - t
        assert push_send.stats()["dropped"] == 5000 and push_send._inbox.qsize() == push_send.INBOX_MAX
        assert dt < 5.0, f"{N} fan-outs took {dt:.2f}s"
        await push_send.stop()
        return dt
    asyncio.run(go())


def test_send_test_reasons():
    async def go():
        b = Browser(OWNER_A)
        codes = iter([201, 403, 410])
        svc = PushService([b], status=lambda _b, n: next(codes))
        await _boot([b], svc)
        who = (b.row.principal_kind, b.row.principal_id)
        assert await push_send.send_test(b.id, 0, *who) == {"status": 201, "reason": "accepted"}
        assert b.got[0]["type"] == "test" and b.got[0]["href"] == "/" and "account_id" not in b.got[0]
        r = await push_send.send_test(b.id, 0, *who)
        assert r["status"] == 403 and "VAPID" in r["reason"] and push_send.stats()["forbidden"] == 1
        r = await push_send.send_test(b.id, 0, *who)
        assert r["status"] == 410 and b.id not in push_send._subs
        assert (await push_send.send_test(b.id, 0, *who))["reason"] == "subscription gone"
        await push_send.stop()
    asyncio.run(go())


def test_failed_send_unclaims_tag():
    async def go():
        old = pd.RETRY_DELAYS_S
        pd.RETRY_DELAYS_S = (0.05, 0.05)
        try:
            b = Browser(OWNER_A)
            svc = PushService([b], status=lambda _b, n: 503 if n <= 3 else 201)
            await _boot([b], svc)
            await events.broadcast(purchase(9800))
            await _settle(lambda: svc.n == 3 and not push_send._retries)
            await _settle()
            assert svc.n == 3 and b.got == [] and push_send.stats()["failed"] == 1
            for _ in range(2):
                await events.broadcast(purchase(9800))
            await _settle()
            assert [p["tag"] for p in b.got] == [f"{A}:9800"], b.got
        finally:
            pd.RETRY_DELAYS_S = old
            await push_send.stop()
    asyncio.run(go())


def test_dropped_worker_item_unclaims_tag():
    async def go():
        stall = asyncio.Event()

        async def hang(n):
            if n == 1:
                await stall.wait()
        b = Browser(OWNER_A)
        svc = PushService([b], delay=hang)
        push_send.WORKER_MAX, w_old = 1, push_send.WORKER_MAX
        try:
            await _boot([b], svc)
            for nid in (9900, 9901, 9902):
                await events.broadcast(purchase(nid))
                await asyncio.sleep(0.1)
            assert push_send.stats()["dropped"] == 1
            stall.set()
            await _settle()
            await events.broadcast(purchase(9901))
            await _settle()
            assert sorted(p["tag"] for p in b.got) == [f"{A}:9900", f"{A}:9901", f"{A}:9902"], b.got
        finally:
            push_send.WORKER_MAX = w_old
            await push_send.stop()
    asyncio.run(go())


def test_scope_cache_generation_guard():
    async def go():
        push_scope.clear()
        entered, gate = asyncio.Event(), asyncio.Event()
        real = push_scope._owner

        async def slow(uid, issued):
            r = await real(uid, issued)
            entered.set()
            await gate.wait()
            return r
        pid, issued = auth.parse_cookie_issued(OWNER_A.cookies.get(auth.COOKIE_NAME))
        key = ("user", pid, issued)
        with mock.patch.object(push_scope, "_owner", slow):
            t = asyncio.create_task(push_scope.accounts_for("user", pid, issued))
            await entered.wait()
            push_scope.clear()
            gate.set()
            assert A in await t, "the caller still gets its read"
            assert key not in push_scope._cache, "the racing read was cached past the clear"
            gate.set()
            await push_scope.accounts_for("user", pid, issued)
            assert key in push_scope._cache
    asyncio.run(go())


def test_start_skips_but_keeps_off_host_endpoint():
    async def go():
        ok, apple = Browser(OWNER_A), Browser(OWNER_A)
        apple.row.endpoint = apple.endpoint = f"https://web.push.apple.com/{apple.id}"
        svc = PushService([ok, apple])
        with mock.patch.object(push_send, "HOSTS", pd.parse_hosts("fcm.googleapis.com")):
            await _boot([ok, apple], svc)
            assert set(push_send._subs) == {ok.id}
            assert sorted(await _db(select(PushSubscription.id))) == sorted([ok.id, apple.id]), "row kept"
            st = push_send.stats()
            assert (st["off_hosts"], st["pruned"]) == (1, 0), st
            await push_send.stop()
        await _start(svc)
        assert set(push_send._subs) == {ok.id, apple.id} and push_send.stats()["off_hosts"] == 0
        await events.broadcast(purchase(9950))
        await _settle()
        assert len(ok.got) == len(apple.got) == 1
        await push_send.stop()
    asyncio.run(go())


def test_live_accounts_single_flight():
    async def go():
        walks = [0]
        real = registry.list_accounts

        def counted(*a, **kw):
            walks[0] += 1
            time.sleep(0.05)
            return real(*a, **kw)
        with mock.patch.object(registry, "list_accounts", counted):
            push_scope.clear()
            got = await asyncio.gather(*(push_scope.live_accounts() for _ in range(9)))
            assert walks[0] == 1, walks
            assert all(g == got[0] for g in got) and A in got[0]
            await push_scope.live_accounts()
            assert walks[0] == 1
            push_scope.clear()
            await push_scope.live_accounts()
            assert walks[0] == 2
    asyncio.run(go())


def test_vapid_raw_env_key_and_jwt_refresh():
    priv = ec.generate_private_key(ec.SECP256R1())
    raw = _b64(priv.private_numbers().private_value.to_bytes(32, "big"))
    pub = _b64(priv.public_key().public_bytes(serialization.Encoding.X962,
                                              serialization.PublicFormat.UncompressedPoint))
    saved = push_send._vapid
    push_send._vapid = None
    push_send._jwt.clear()
    try:
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": raw}):
            assert push_send.public_key() == pub
            ep = "https://fcm.googleapis.com/fcm/send/x"
            h1 = push_send.vapid_headers(ep)
            assert f"k={pub}" in h1["Authorization"]
            assert push_send.vapid_headers(ep) is h1, "cached within JWT_CACHE_S"
            aud = "https://fcm.googleapis.com"
            at, _ = push_send._jwt[aud]
            push_send._jwt[aud] = (at - push_send.JWT_CACHE_S - 1, h1)
            h2 = push_send.vapid_headers(ep)
            assert h2 is not h1 and h2["Authorization"] != h1["Authorization"]
            claims = json.loads(push_send.b64d(h2["Authorization"].split("t=")[1].split(",")[0].split(".")[1]))
            assert claims["aud"] == aud and 0 < claims["exp"] - time.time() <= push_send.JWT_EXP_S
    finally:
        push_send._vapid = saved
        push_send._jwt.clear()


def test_fan_lookup_requires_a_deliverable_notice_and_is_shared():
    from db.models import Fan
    import push_fan_names

    async def go():
        a, b = Browser(OWNER_A), Browser(OWNER_A)
        await _boot([a, b], PushService([a, b]))
        await push_fan_names.start_warm()
        reads = []
        lookups = []
        real_lookup = push_fan_names.lookup

        def track(state):
            if state.is_select and inspect(Fan) in state.all_mappers:
                reads.append(state.parameters)

        async def spy_lookup(account_id: str, fan_id: int, *, timeout_s: float):
            lookups.append((account_id, fan_id))
            return await real_lookup(account_id, fan_id, timeout_s=timeout_s)

        event.listen(Session, "do_orm_execute", track)
        push_fan_names.lookup = spy_lookup
        old_timeout = push_send.FAN_NAME_TIMEOUT_S
        push_send.FAN_NAME_TIMEOUT_S = 5
        try:
            await events.broadcast(dm(800, aid=B, fan=5151))
            await events.broadcast(dm(801, fan=5151))
            await _settle(lambda: bool(a.got and b.got))
            assert [p["tag"] for p in a.got] == [f"{A}:m801"]
            assert lookups == [(A, 5151)], f"expected 1 shared lookup for deliverable A only, got {lookups}"
            assert len(reads) == 0, f"warm cache should need 0 DB reads, got {reads}"

            async with get_session() as s:
                s.add(Fan(account_id=A, fan_id=5151, custom_nickname="DirtyNick"))
            await events.broadcast(dm(802, aid=B, fan=5151))
            await events.broadcast(dm(803, fan=5151))
            end = time.monotonic() + 5
            while not (len(a.got) >= 2 and len(b.got) >= 2) and time.monotonic() < end:
                await asyncio.sleep(0.01)
            assert lookups == [(A, 5151), (A, 5151)], lookups
            assert len(reads) == 1, reads
            assert a.got[-1]["title"] == "DirtyNick" and b.got[-1]["title"] == "DirtyNick"

            await events.broadcast(dm(804, fan=5151))
            await _settle(lambda: len(a.got) >= 3 and len(b.got) >= 3)
            assert len(lookups) == 3, lookups
            assert len(reads) == 1, f"repeat push after refresh should hit RAM, got {reads}"
        finally:
            push_send.FAN_NAME_TIMEOUT_S = old_timeout
            push_fan_names.lookup = real_lookup
            event.remove(Session, "do_orm_execute", track)
            await push_send.stop()
    asyncio.run(go())


def test_title_is_the_chat_list_name():
    from db.models import Fan

    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        async with get_session() as s:
            await s.execute(delete(Fan).where(Fan.account_id == A, Fan.fan_id.in_([5151, 5252])))
            s.add(Fan(account_id=A, fan_id=5151, of_display_name="Easton", custom_nickname="Patrick"))
            s.add(Fan(account_id=A, fan_id=5252, of_display_name="Danny", of_username="u5252"))
        await events.broadcast(dm(801, fan=5151))
        await events.broadcast(purchase(9101, fan=5151))
        bare = dm(802, fan=5252)
        bare["api2_chat_message"]["fromUser"] = {"id": 5252}
        await events.broadcast(bare)
        await events.broadcast(dm(803, fan=6363))
        preferred = dm(804, fan=5151)
        preferred["api2_chat_message"]["fromUser"]["displayName"] = "Live label"
        await events.broadcast(preferred)
        await events.broadcast(dm(805, fan=5252))
        labeled_purchase = purchase(9102, fan=5151)
        labeled_purchase["purchase_notified"]["displayName"] = "Live &amp; local"
        await events.broadcast(labeled_purchase)
        await _settle(lambda: len(b.got) >= 7)
        got = {p["tag"]: p for p in b.got}
        assert got[f"{A}:m801"]["title"] == "Patrick" and "fanTab=Patrick" in got[f"{A}:m801"]["href"], got
        assert got[f"{A}:9101"]["title"] == "Patrick", got
        assert got[f"{A}:m802"]["title"] == "Danny", got
        assert got[f"{A}:m803"]["title"] == "Tom", got
        assert got[f"{A}:m804"]["title"] == "Live label", got
        assert got[f"{A}:m805"]["title"] == "Tom", got
        assert got[f"{A}:9102"]["title"] == "Live & local" and "fanTab=Live+%26+local" in got[f"{A}:9102"]["href"], got
        await push_send.stop()
    asyncio.run(go())


def test_cold_fansly_privacy_names_from_the_account_fan_row():
    from db.models import Fan
    snow = "900038385793998848"

    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        async with get_session() as s:
            await s.execute(delete(Fan).where(Fan.fan_id.in_([int(snow), 10000001])))
            s.add(Fan(account_id=A, fan_id=int(snow), of_display_name="Snow Fan"))
            s.add(Fan(account_id=A, fan_id=10000001, of_username="joao_p"))
            s.add(Fan(account_id=B, fan_id=10000001, of_display_name="Other Creator's fan"))
        for mid, fan in ((901, snow), (902, "10000001")):
            frame = dm(mid, fan=fan)
            frame["api2_chat_message"]["fromUser"] = {"id": fan}
            await events.broadcast(frame)
        await _settle(lambda: len(b.got) >= 2)
        got = {p["tag"]: p for p in b.got}
        assert got[f"{A}:m901"]["title"] == "Snow Fan" and f"/{snow}?" in got[f"{A}:m901"]["href"], got
        assert got[f"{A}:m902"]["title"] == "joao_p", got
        await push_send.stop()
    asyncio.run(go())


def test_money_push_uses_the_creators_currency():
    async def go(n, platform, ledger, own, want):
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": platform})
        b = Browser(OWNER_A)
        async with get_session() as s:
            await s.execute(delete(Transaction).where(Transaction.account_id == A))
            if await s.get(Fan, (A, 4242)) is None:
                s.add(Fan(account_id=A, fan_id=4242))
                await s.flush()
            if ledger:
                s.add(Transaction(account_id=A, fan_id=4242, kind="tip", amount_cents=100, currency=ledger,
                                  occurred_at=datetime.utcnow(), provider_transaction_id=f"cur:{n}"))
        await _boot([b], PushService([b]))
        try:
            tip, sale = dm(n, tip=True), purchase(n + 1, cents=1250)
            if own:
                tip["api2_chat_message"]["currency"] = sale["purchase_notified"]["currency"] = own
            await events.broadcast(tip)
            await events.broadcast(sale)
            await _settle(lambda: len(b.got) >= 2)
            got = sorted(p["body"] for p in b.got)
            assert got == [f"Tipped you {want[0]}", f"Unlocked your PPV — {want[1]}"], (platform, ledger, own, got)
        finally:
            await push_send.stop()

    cases = [("privacy", "BRL", None, ("R$5.00", "R$12.50")), ("privacy", "USD", None, ("$5", "$12.50")),
             ("privacy", None, "BRL", ("R$5.00", "R$12.50")), ("privacy", None, None, ("5", "12.50"))]
    cases += [(p, "BRL", "BRL", ("$5", "$12.50")) for p in ("onlyfans", "fansly", "fanvue")]
    try:
        for i, case in enumerate(cases):
            asyncio.run(go(9300 + 10 * i, *case))
    finally:
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})

        async def clean():
            async with get_session() as s:
                await s.execute(delete(Transaction).where(Transaction.account_id == A))
        asyncio.run(clean())


def test_a_failing_ledger_read_is_retried_only_after_the_ttl():
    import tx_rollup
    calls = []

    async def broken(_s, _ids):
        calls.append(1)
        raise RuntimeError("ledger down")

    async def go():
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "privacy"})
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        try:
            await events.broadcast(dm(9400, tip=True))
            await events.broadcast(purchase(9401, cents=1250))
            await _settle(lambda: len(b.got) >= 2)
            assert sorted(p["body"] for p in b.got) == ["Tipped you 5", "Unlocked your PPV — 12.50"], b.got
        finally:
            await push_send.stop()

    try:
        with mock.patch.object(tx_rollup, "ledger", broken):
            asyncio.run(go())
    finally:
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
    assert len(calls) == 1, calls


def test_a_slow_ledger_read_never_holds_a_push_and_lands_for_the_next_one():
    import tx_rollup
    real, calls = tx_rollup.ledger, []

    async def slow(s, ids):
        calls.append(1)
        await asyncio.to_thread(time.sleep, 1.5)
        return await real(s, ids)

    async def go():
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "privacy"})
        async with get_session() as s:
            await s.execute(delete(Transaction).where(Transaction.account_id == A))
            if await s.get(Fan, (A, 4242)) is None:
                s.add(Fan(account_id=A, fan_id=4242))
                await s.flush()
            s.add(Transaction(account_id=A, fan_id=4242, kind="tip", amount_cents=100, currency="BRL",
                              occurred_at=datetime.utcnow(), provider_transaction_id="cur:slow"))
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        try:
            t0 = time.monotonic()
            await events.broadcast(dm(9500, tip=True))
            while not b.got and time.monotonic() - t0 < 3.0:
                await asyncio.sleep(0.01)
            assert [p["body"] for p in b.got] == ["Tipped you 5"], b.got
            while push_send._currencies.get(A, (0, None))[1] != "BRL" and time.monotonic() - t0 < 4.0:
                await asyncio.sleep(0.01)
            await events.broadcast(dm(9502, tip=True))
            await _settle(lambda: len(b.got) >= 2)
            assert [p["body"] for p in b.got][1:] == ["Tipped you R$5.00"], b.got
            push_send._currencies[A] = (time.monotonic() - push_send.PLATFORM_TTL_S - 1, "BRL")
            await events.broadcast(dm(9504, tip=True))
            t1 = time.monotonic()
            while len(b.got) < 3 and time.monotonic() - t1 < 3.0:
                await asyncio.sleep(0.01)
            assert [p["body"] for p in b.got][2:] == ["Tipped you R$5.00"], b.got
        finally:
            await push_send.stop()

    try:
        with mock.patch.object(tx_rollup, "ledger", slow):
            asyncio.run(go())
    finally:
        registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})

        async def clean():
            async with get_session() as s:
                await s.execute(delete(Transaction).where(Transaction.account_id == A))
        asyncio.run(clean())
    assert len(calls) == 2, calls


def test_platform_mark_only_when_creator_names_clash():
    async def go():
        b = Browser(OWNER_A)
        await _boot([b], PushService([b]))
        await events.broadcast(dm(911))
        await _settle(lambda: len(b.got) >= 1)
        assert b.got[0]["title"] == "Tom", b.got
        registry.save_meta(B, {"id": B, "nickname": f"c{A}", "platform": "fansly"})
        push_send._marks = None
        try:
            await events.broadcast(dm(912))
            await _settle(lambda: len(b.got) >= 2)
            assert b.got[1]["title"] == f"Tom · c{A} · OnlyFans", b.got
        finally:
            registry.save_meta(B, {"id": B, "nickname": f"c{B}", "platform": "onlyfans"})
            await push_send.stop()
    asyncio.run(go())


def test_worst_case_payload_fits_4k():
    b = Browser(OWNER_A)
    sub = push_send.sub_from_row(b.row)
    huge = "\U0001F525" * 2000
    n = pn.Notice("9" * 20, A, "purchases", huge, huge, "/m/" + "%F0" * 400, "purchases")
    body = push_send.encrypt(sub, push_send.wire(n))
    assert len(body) <= 4096, len(body)
    p = b.decrypt(body)
    assert len(p["title"]) == pn.TITLE_MAX and len(p["body"]) == pn.BODY_MAX and p["href"] is None


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {name}: {e}")
    sys.exit(1 if fails else 0)
