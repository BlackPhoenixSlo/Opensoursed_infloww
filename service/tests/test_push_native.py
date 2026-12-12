#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402  (first: temp DB)

import asyncio  # noqa: E402
import base64  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

os.environ.setdefault("VAPID_SUBJECT", "mailto:push-test@example.com")

import httpx  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

_harness.bootstrap()
import _agency_fixtures as fx  # noqa: E402
import accounts as registry  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import events  # noqa: E402
import push_api  # noqa: E402
import push_decide as pd  # noqa: E402
import push_native  # noqa: E402
import push_notice as pn  # noqa: E402
import push_scope  # noqa: E402
import push_send  # noqa: E402
import split_inbox  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import PushSent, PushSubscription  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
(registry.ACCOUNTS_DIR / A / "latest.json").write_text("{}")
OWNER_A = fx.login_owner("agency_a_owner")
CHATTER_A = fx.login_chatter("chatter_a")
CHATTER_B = fx.login_chatter("chatter_b")
TOPIC = "com.inflowwww.app"

APNS_TOKEN = "AB" * 32
FCM_TOKEN = "fGx1:APA91b" + "Q" * 40


class Fake:
    def __init__(self, on=True, status=200, retry_after=None):
        self.on, self.status, self.retry_after = on, status, retry_after
        self.gone_ms: int | None = None
        self.note: str | None = None
        self.calls: list[tuple] = []
        self.closed = 0
        self.entered: asyncio.Event | None = None
        self.gate: asyncio.Event | None = None

    def enabled(self):
        return self.on

    async def send(self, token, topic, payload, urgency, client):
        self.calls.append((token, topic, payload, urgency, client))
        if self.entered is not None:
            self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        st = self.status(token) if callable(self.status) else self.status
        return pd.Sent(st, self.retry_after, self.gone_ms, self.note)

    async def aclose(self):
        self.closed += 1


_live: dict[str, Fake | None] = {p: None for p in push_native.PROVIDERS}


def _switchboard(name: str) -> types.ModuleType:
    mod = types.ModuleType(f"push_{name}")

    async def send(*a):
        return await _live[name].send(*a)

    async def aclose():
        if _live[name] is not None:
            await _live[name].aclose()
    mod.enabled = lambda: _live[name] is not None and _live[name].enabled()
    mod.send, mod.aclose = send, aclose
    return mod


@contextlib.contextmanager
def _native_transports():
    modules = {name: _switchboard(name) for name in push_native.PROVIDERS}
    with mock.patch.dict(push_native._mods, modules):
        yield


@pytest.fixture(scope="module", autouse=True)
def native_transports():
    with _native_transports():
        yield


@contextlib.contextmanager
def installed(name, fake):
    had = _live[name]
    _live[name] = fake
    try:
        yield fake
    finally:
        _live[name] = had


def test_endpoint_round_trips_fcm_token_with_colons():
    ep = push_native.endpoint("fcm", "com.inflowwww.app", FCM_TOKEN)
    assert ep == f"native:fcm:com.inflowwww.app:{FCM_TOKEN}"
    assert push_native.parse(ep) == ("fcm", "com.inflowwww.app", FCM_TOKEN)
    assert push_native.parse(f"native:apns:com.inflowwww.app:{APNS_TOKEN}") == (
        "apns", "com.inflowwww.app", APNS_TOKEN)


def test_parse_refuses_bad_endpoints():
    for ep in ("native:gcm:t:x", "native:apns::x", "native:apns:t:", f"apns:t:{APNS_TOKEN}",
               f"nativ:apns:t:{APNS_TOKEN}", "native:apns:t", "https://fcm.googleapis.com/x", "",
               "native:fcm:t:" + "a" * 2040):
        assert push_native.parse(ep) is None, ep
    assert push_native.parse("native:fcm:t:" + "a" * (2048 - 13)) is not None


def test_token_rules():
    assert push_native.clean_token("apns", APNS_TOKEN) == "ab" * 32
    assert push_native.clean_token("apns", "a" * 200) == "a" * 200
    for bad in ("a" * 63, "a" * 201, "g" * 64, "ab" * 31 + " a", ""):
        assert push_native.clean_token("apns", bad) is None, bad
    assert push_native.clean_token("fcm", FCM_TOKEN) == FCM_TOKEN
    assert push_native.clean_token("fcm", "A" * 1024) == "A" * 1024
    for bad in ("a" * 31, "a" * 1025, "a" * 40 + "/", "a" * 40 + "."):
        assert push_native.clean_token("fcm", bad) is None, bad
    assert push_native.clean_token("gcm", FCM_TOKEN) is None


def test_default_topics():
    assert push_native.TOPICS == frozenset({"com.inflowwww.app"})
    service = str(Path(push_native.__file__).resolve().parent)
    for env, want in ((" ", push_native.TOPICS), ("brand:project", frozenset())):
        out = subprocess.run(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {service!r}); import push_native; print(sorted(push_native.TOPICS))"],
            env={**os.environ, "PUSH_NATIVE_TOPICS": env}, capture_output=True, text=True, timeout=60)
        assert out.stdout.strip() == str(sorted(want)), (env, out.stdout, out.stderr)


def test_off_or_raising_enabled_is_off():
    assert push_native.PROVIDERS == ("apns", "fcm")
    assert push_native.status() == {"apns": False, "fcm": False}
    assert push_native.transport("gcm") is None
    broken = Fake()

    def boom():
        raise RuntimeError("bad key")
    broken.enabled = boom
    with installed("fcm", broken):
        assert push_native.enabled("fcm") is False
    with installed("apns", Fake()):
        assert push_native.status() == {"apns": True, "fcm": False}
    assert push_native.status() == {"apns": False, "fcm": False}


_REGISTRY_PROBE = """
import asyncio, logging, os, sys, threading
sys.path[:0] = [{tmp!r}, {service!r}]
os.environ["PUSH_NATIVE_TOPICS"] = "brand:project, ok.app"
import gate, push_native
assert push_native.TOPICS == frozenset({{"ok.app"}}), push_native.TOPICS
push_native.PROVIDERS = ("zz", "yy", "ww", "vv", "xx")
records = []
h = logging.Handler()
h.emit = records.append
log = logging.getLogger("of-relay.push")
log.addHandler(h)
log.setLevel(logging.INFO)
t = threading.Thread(target=push_native.transport, args=("ww",))
t.start()
assert gate.started.wait(5)
assert push_native.enabled("ww") is False, "a half-imported transport reported enabled"
t.join()
for name in ("zz", "yy", "ww", "vv", "xx"):
    assert push_native.transport(name) is None and push_native.enabled(name) is False, name
assert push_native.status() == {{"zz": False, "yy": False, "ww": False, "vv": False, "xx": False}}
assert gate.tries == {{"yy": 1, "ww": 1}}, gate.tries
for name in ("zz", "yy", "ww", "xx"):
    lines = [r.getMessage() for r in records if f"push_{{name}}" in r.getMessage()]
    assert len(lines) == 1, (name, lines)
got = asyncio.run(push_native.send("zz", "t", "x" * 40, {{}}, "normal", None, lambda: True))
assert got.status is None and "zz" in (got.note or ""), got
"""


def test_registry_missing_raising_or_half_imported_module_is_off_and_logged_once():
    service = str(Path(push_native.__file__).resolve().parent)
    with tempfile.TemporaryDirectory() as tmp:
        files = {
            "gate.py": "import threading\nstarted = threading.Event()\ntries = {}\n",
            "push_yy.py": "import gate\ngate.tries['yy'] = gate.tries.get('yy', 0) + 1\n"
                          "raise SyntaxError('broken transport')\n",
            "push_xx.py": "def enabled(): return True\nsend = None\n",
            "push_vv.py": "raise SystemExit(3)\n",
            "push_ww.py": "import time, gate\ngate.tries['ww'] = gate.tries.get('ww', 0) + 1\n"
                          "def enabled():\n    return True\n"
                          "gate.started.set()\ntime.sleep(0.3)\nraise RuntimeError('late failure')\n",
        }
        for name, body in files.items():
            (Path(tmp) / name).write_text(body)
        r = subprocess.run([sys.executable, "-c", textwrap.dedent(_REGISTRY_PROBE.format(tmp=tmp, service=service))],
                           capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]


def _who(client, kind="user") -> tuple[str, int]:
    name, parse = ((auth.COOKIE_NAME, auth.parse_cookie_issued) if kind == "user"
                   else (chatters.COOKIE_NAME, chatters.parse_cookie_issued))
    pid, issued = parse(client.cookies.get(name))
    return pid, int(issued)


def _row(client, kind="user", provider="apns", token=None, types=("purchases", "tip", "message"), platforms="{}"):
    token = token or secrets.token_hex(32)
    pid, issued = _who(client, kind)
    return PushSubscription(id=uuid.uuid4().hex, endpoint=push_native.endpoint(provider, TOPIC, token), p256dh="",
                            auth="", principal_kind=kind, principal_id=pid, issued_ms=issued,
                            types=json.dumps(sorted(types)), platforms=platforms)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _web_row(client):
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    pid, issued = _who(client)
    sid = uuid.uuid4().hex
    return PushSubscription(id=sid, endpoint=f"https://fcm.googleapis.com/fcm/send/{sid}", p256dh=_b64(pub),
                            auth=_b64(secrets.token_bytes(16)), principal_kind="user", principal_id=pid,
                            issued_ms=issued, types='["purchases"]', platforms="{}")


def _web_body(types=("purchases",)) -> dict:
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": f"https://fcm.googleapis.com/fcm/send/{secrets.token_hex(8)}",
            "keys": {"p256dh": _b64(pub), "auth": _b64(secrets.token_bytes(16))},
            "types": list(types), "platforms": {}}


def _native_body(token=None, provider="apns", topic=TOPIC, types=("purchases", "tip"), platforms=None) -> dict:
    return {"provider": provider, "topic": topic, "token": token or secrets.token_hex(32),
            "types": list(types), "platforms": platforms or {"onlyfans": True}}


async def _arows(**where) -> list:
    async with get_session() as s:
        stmt = select(PushSubscription)
        for k, v in where.items():
            stmt = stmt.where(getattr(PushSubscription, k) == v)
        return (await s.execute(stmt)).scalars().all()


def _rows(**where) -> list:
    return asyncio.run(_arows(**where))


async def _sent(sub_id) -> list:
    async with get_session() as s:
        return (await s.execute(select(PushSent.tag).where(PushSent.sub_id == sub_id))).scalars().all()


async def _wipe(rows=()) -> None:
    push_api._puts.clear()
    push_api._test_requests.clear()
    push_send._subs.clear()
    async with get_session() as s:
        await s.execute(delete(PushSent))
        await s.execute(delete(PushSubscription))
        for r in rows:
            s.add(r)


def _fresh() -> None:
    asyncio.run(_wipe())
    push_send._disabled = None


web_reqs: list = []


async def _boot(rows=(), env=None) -> None:
    await push_send.stop()
    push_scope.clear()
    push_send._platforms.clear()
    push_send._n.clear()
    push_send._disabled = None
    web_reqs.clear()
    await _wipe(rows)
    real = httpx.AsyncClient

    def handler(req):
        web_reqs.append(req)
        return httpx.Response(201)
    with mock.patch.dict(os.environ, env or {}), \
            mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)):
        await push_send.start()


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
    raise AssertionError(f"push pipeline not settled in {t}s: stats={push_send.stats()}")


def purchase(nid, aid=None, fan=4242):
    return {"purchase_notified": {"notif_id": str(nid), "fan_id": fan, "message_id": 1, "amount_cents": 1500,
                                  "created_at": None, "name": "Tom"}, "__account_id": aid or A}


async def _put(client, body) -> httpx.Response:
    return await asyncio.to_thread(client.put, "/push/native", json=body)


def test_put_native_checks_in_order():
    _fresh()
    anon = _harness.make_client()
    assert anon.put("/push/native", json=_native_body(provider="gcm")).status_code == 401
    assert anon.put("/push/native", json={"provider": "apns", "topic": "", "token": ""}).status_code == 401
    master = fx.login_owner("agency_master")
    r = master.post("/admin/impersonate", json={"user_id": IDS["agency_a_owner"],
                                                "admin_password": os.environ["ADMIN_PASSWORD"]})
    assert r.status_code == 200, r.text
    assert master.put("/push/native", json=_native_body(provider="gcm")).status_code == 403
    assert master.put("/push/native", json=_native_body(types=["message"] * 33)).status_code == 403
    a = fx.login_owner("agency_a_owner")
    r = a.put("/push/native", json={})
    assert r.status_code == 400 and "unknown push provider" in r.text, r.text
    for prov, tok in (("apns", None), ("fcm", FCM_TOKEN)):
        r = a.put("/push/native", json=_native_body(provider=prov, token=tok, topic="com.evil.app"))
        assert r.status_code == 400 and "not configured" in r.text, (prov, r.text)
    with installed("apns", Fake()):
        r = a.put("/push/native", json=_native_body(provider="gcm"))
        assert r.status_code == 400 and "unknown push provider" in r.text, r.text
        for topic in ("com.evil.app", ""):
            r = a.put("/push/native", json=_native_body(topic=topic, token="zz"))
            assert r.status_code == 400 and "topic" in r.text, r.text
        for tok in ("", "a" * 3000):
            r = a.put("/push/native", json={**_native_body(), "token": tok})
            assert r.status_code == 400 and "token" in r.text, r.text
        for _ in range(25):
            r = a.put("/push/native", json=_native_body(token="zz"))
            assert r.status_code == 400 and "token" in r.text, r.text
        assert a.put("/push/native", json=_native_body(types=["message"] * 33)).status_code == 422
        r = a.put("/push/native", json=_native_body(token=APNS_TOKEN, types=["purchases", "bogus"],
                                                    platforms={"onlyfans": False, "myspace": True}))
        assert r.status_code == 200 and set(r.json()) == {"id"}, r.text
        row = _rows(id=r.json()["id"])[0]
        assert row.endpoint == f"native:apns:{TOPIC}:{'ab' * 32}" and (row.p256dh, row.auth) == ("", "")
        assert row.types == '["purchases"]' and row.platforms == '{"onlyfans": false}'
        assert push_send._subs[row.id].endpoint == row.endpoint
    with installed("fcm", Fake()), \
            mock.patch.object(push_native, "TOPICS", push_native.TOPICS | {"x" * 1100}):
        r = a.put("/push/native", json=_native_body(provider="fcm", topic="x" * 1100, token="A" * 1024))
        assert r.status_code == 400 and "too long" in r.text, r.text


def test_shared_cap_and_rate_across_routes():
    _fresh()
    c = fx.login_chatter("chatter_b")
    pid, _ = _who(c, "chatter")
    ids = []
    with installed("apns", Fake()):
        for i in range(12):
            r = c.put("/push/native", json=_native_body()) if i % 2 else c.put("/push/subscription", json=_web_body())
            assert r.status_code == 200, r.text
            ids.append(r.json()["id"])
            time.sleep(0.002)
        mine = {r.id for r in _rows(principal_kind="chatter", principal_id=pid)}
        assert mine == set(ids[-10:]), "the two oldest evicted, web and native alike"
        assert not set(ids[:2]) & set(push_send._subs)
        codes = [(c.put("/push/native", json=_native_body()) if i % 2 else
                  c.put("/push/subscription", json=_web_body())).status_code for i in range(8)]
        assert codes == [200] * 8, codes
        assert c.put("/push/native", json=_native_body()).status_code == 429
        assert c.put("/push/subscription", json=_web_body()).status_code == 429


def test_concurrent_first_native_put_via_http_one_row():
    import server
    _fresh()
    a = fx.login_owner("agency_a_owner")
    body = _native_body()

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://testserver",
                                     cookies=dict(a.cookies)) as hc:
            return await asyncio.gather(*(hc.put("/push/native", json=body) for _ in range(2)))
    with installed("apns", Fake()):
        rs = asyncio.run(go())
        assert [r.status_code for r in rs] == [200, 200], [r.text for r in rs]
        ids = {r.json()["id"] for r in rs}
        ep = push_native.endpoint("apns", TOPIC, body["token"])
        assert len(ids) == 1 and [r.id for r in _rows(endpoint=ep)] == list(ids)
        sid = ids.pop()
        r = a.put("/push/native", json={**body, "types": ["message"], "platforms": {"fansly": False}})
        assert r.json()["id"] == sid and len(_rows(endpoint=ep)) == 1
        row = _rows(id=sid)[0]
        assert row.types == '["message"]' and row.platforms == '{"fansly": false}'
        assert push_send._subs[sid].types == frozenset({"message"}) and push_send._subs[sid].platforms == {"fansly": False}


def test_rebind_moves_device_and_resets_dedup():
    async def go():
        fake = Fake()
        with installed("apns", fake):
            await _boot()
            body = _native_body(types=["purchases"])
            sid = (await _put(OWNER_A, body)).json()["id"]
            await events.broadcast(purchase(5001))
            await _settle()
            assert len(fake.calls) == 1 and await _sent(sid) == [f"{A}:5001"], (fake.calls, await _sent(sid))
            r = await _put(CHATTER_A, body)
            assert r.status_code == 200 and r.json()["id"] == sid, r.text
            assert ((await _arows(id=sid))[0].principal_kind, push_send._subs[sid].kind) == ("chatter", "chatter")
            assert await _sent(sid) == [], "the old owner's push_sent went with the rebind"
            await push_send.stop()
            await push_send.start()
            await events.broadcast(purchase(5001))
            await _settle(lambda: len(fake.calls) == 2)
            assert len(fake.calls) == 2, "a tag the old owner claimed still reaches the new one after a restart"
            r = await _put(OWNER_A, body)
            assert r.json()["id"] == sid and push_send._subs[sid].kind == "user", r.text
            await events.broadcast(purchase(5001))
            await _settle(lambda: len(fake.calls) == 3)
            assert len(fake.calls) == 3, "in-memory dedup reset on rebind"
            await push_send.stop()
    asyncio.run(go())


def test_rebind_during_scope_resolution_sends_nothing():
    for held_call in (1, 2):
        async def go():
            fake = Fake()
            row = _row(OWNER_A)
            token = push_native.parse(row.endpoint)[2]
            entered, gate, calls = asyncio.Event(), asyncio.Event(), [0]
            real = push_send._scope

            async def held(sub):
                calls[0] += 1
                if calls[0] == held_call:
                    entered.set()
                    await gate.wait()
                return await real(sub)
            with installed("apns", fake), mock.patch.object(push_send, "_scope", held):
                await _boot([row])
                await events.broadcast(purchase(5101))
                await asyncio.wait_for(entered.wait(), 3)
                r = await _put(CHATTER_A, _native_body(token=token))
                assert r.json()["id"] == row.id
                gate.set()
                await _settle()
                assert fake.calls == [] and push_send.stats()["skipped"] == 1, (held_call, fake.calls,
                                                                                push_send.stats())
                await push_send.stop()
        asyncio.run(go())


def test_alerts_turned_off_while_the_worker_resolves_scope_send_nothing():
    async def go():
        fake = Fake()
        row = _row(OWNER_A, types=("purchases",))
        token = push_native.parse(row.endpoint)[2]
        entered, gate, calls = asyncio.Event(), asyncio.Event(), [0]
        real = push_send._scope

        async def held(sub):
            calls[0] += 1
            if calls[0] == 2:
                entered.set()
                await gate.wait()
            return await real(sub)
        with installed("apns", fake), mock.patch.object(push_send, "_scope", held):
            await _boot([row])
            await events.broadcast(purchase(5131))
            await asyncio.wait_for(entered.wait(), 3)
            r = await _put(OWNER_A, _native_body(token=token, types=["tip"]))
            assert r.json()["id"] == row.id and push_send._subs[row.id].types == frozenset({"tip"}), r.text
            gate.set()
            await _settle()
            assert fake.calls == [], "the worker sent with the prefs it had before the update"
            await push_send.stop()
    asyncio.run(go())


def test_same_owner_cookie_refresh_releases_the_dropped_claim():
    async def go():
        fake = Fake()
        row = _row(OWNER_A, types=("purchases",))
        token = push_native.parse(row.endpoint)[2]
        entered, gate, calls = asyncio.Event(), asyncio.Event(), [0]
        real = push_send._scope

        async def held(sub):
            calls[0] += 1
            if calls[0] == 2:
                entered.set()
                await gate.wait()
            return await real(sub)
        with installed("apns", fake), mock.patch.object(push_send, "_scope", held):
            await _boot([row])
            await events.broadcast(purchase(5151))
            await asyncio.wait_for(entered.wait(), 3)
            fresh = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
            r = await _put(fresh, _native_body(token=token, types=["purchases"]))
            assert r.json()["id"] == row.id and push_send._subs[row.id].issued_ms != row.issued_ms, r.text
            gate.set()
            await _settle()
            assert fake.calls == [] and push_send.stats()["skipped"] == 1, push_send.stats()
            await events.broadcast(purchase(5151))
            await _settle(lambda: len(fake.calls) == 1)
            assert len(fake.calls) == 1, "the dropped job's claim suppressed the replay"
            await push_send.stop()
    asyncio.run(go())


def test_late_410_prunes_the_rebound_row():
    async def go():
        fake = Fake()
        fake.entered, fake.gate = asyncio.Event(), asyncio.Event()
        row = _row(OWNER_A, types=("purchases",))
        with installed("apns", fake):
            await _boot([row])
            await events.broadcast(purchase(5161))
            await asyncio.wait_for(fake.entered.wait(), 3)
            r = await _put(CHATTER_A, _native_body(token=push_native.parse(row.endpoint)[2], types=["purchases"]))
            assert r.json()["id"] == row.id, r.text
            fake.status = 410
            fake.gate.set()
            await _settle()
            assert await _arows(id=row.id) == [] and row.id not in push_send._subs
            assert push_send.stats()["pruned"] == 1, push_send.stats()
            await push_send.stop()
    asyncio.run(go())


def test_delayed_410_spares_a_registration_newer_than_apples_timestamp():
    async def go():
        fake = Fake()
        fake.entered, fake.gate = asyncio.Event(), asyncio.Event()
        row = _row(OWNER_A, types=("purchases",))
        token = push_native.parse(row.endpoint)[2]
        with installed("apns", fake):
            await _boot([row])
            await events.broadcast(purchase(5181))
            await asyncio.wait_for(fake.entered.wait(), 3)
            gone_ms = int(time.time() * 1000)
            await asyncio.sleep(0.02)
            r = await _put(OWNER_A, _native_body(token=token, types=["purchases"]))
            assert r.json()["id"] == row.id, r.text
            fake.status, fake.gone_ms = 410, gone_ms
            fake.gate.set()
            await _settle()
            assert [x.id for x in await _arows()] == [row.id] and row.id in push_send._subs, \
                "Apple's 410 predates the re-registration, yet the row was pruned"
            fake.entered = fake.gate = None
            fake.gone_ms = int(time.time() * 1000) + 1000
            await events.broadcast(purchase(5182))
            await _settle(lambda: row.id not in push_send._subs)
            assert await _arows() == [] and row.id not in push_send._subs, "a 410 newer than the row kept it"
            assert push_send.stats()["pruned"] == 1, push_send.stats()
            await push_send.stop()
    asyncio.run(go())


def test_cookie_refresh_during_a_send_keeps_durable_dedup():
    async def go():
        fake = Fake()
        fake.entered, fake.gate = asyncio.Event(), asyncio.Event()
        row = _row(OWNER_A, types=("purchases",))
        with installed("apns", fake):
            await _boot([row])
            await events.broadcast(purchase(5171))
            await asyncio.wait_for(fake.entered.wait(), 3)
            fresh = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
            r = await _put(fresh, _native_body(token=push_native.parse(row.endpoint)[2], types=["purchases"]))
            assert r.json()["id"] == row.id and push_send._subs[row.id].issued_ms != row.issued_ms, r.text
            fake.gate.set()
            await _settle()
            assert len(fake.calls) == 1 and len(await _sent(row.id)) == 1, "a cookie refresh lost the dedup row"
            await push_send.stop()
    asyncio.run(go())


def test_send_test_rebound_during_delay_is_gone():
    async def go():
        fake = Fake()
        row = _row(OWNER_A)
        with installed("apns", fake):
            await _boot([row])
            pid, _ = _who(OWNER_A)
            t = asyncio.create_task(push_send.send_test(row.id, 0.5, "user", pid))
            await _put(CHATTER_A, _native_body(token=push_native.parse(row.endpoint)[2]))
            assert await t == {"status": None, "reason": "subscription gone"}
            assert fake.calls == []
            await push_send.stop()
    asyncio.run(go())


def test_native_employee_filtering_matches_browser():
    async def go():
        fake = Fake()
        ok = _row(CHATTER_A, "chatter", types=("purchases",))
        by_type = _row(CHATTER_A, "chatter", types=("message",))
        by_platform = _row(CHATTER_A, "chatter", types=("purchases",), platforms='{"onlyfans": false}')
        by_scope = _row(CHATTER_B, "chatter", types=("purchases",))
        with installed("apns", fake):
            await _boot([ok, by_type, by_platform, by_scope])
            with mock.patch.object(pn, "payload", wraps=pn.payload) as built:
                await events.broadcast(purchase(5201))
                await _settle()
            assert built.call_count == 1, built.call_count
            n = pn.notices_for({**purchase(5201), "__st": fake.calls[0][2]["at"]})[0] if fake.calls else None
            assert fake.calls == [(push_native.parse(ok.endpoint)[2], TOPIC, {**pn.payload(n), "sid": ok.id}, pn.urgency(n),
                                   push_send._client)], fake.calls
            split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {IDS["chatter_a"]: 2}})
            try:
                await events.broadcast(purchase(5202))
                await _settle()
            finally:
                split_inbox.remember(A, split_inbox.unset())
            assert len(fake.calls) == 1, "fan 4242 sits in group 1, the chatter in group 2"
            await push_send.stop()
    asyncio.run(go())


def test_group_change_during_native_mint_sends_nothing():
    async def go():
        fake = Fake()
        fake.entered, fake.gate = asyncio.Event(), asyncio.Event()
        posted: list[str] = []
        mint = fake.send

        async def send(*a):
            sent = await mint(*a)
            if push_native.fenced():
                posted.append(a[2]["tag"])
            return sent
        fake.send = send
        row = _row(CHATTER_A, "chatter", types=("purchases",))
        split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {IDS["chatter_a"]: 1}})
        try:
            with installed("apns", fake):
                await _boot([row])
                await events.broadcast(purchase(5251))
                await asyncio.wait_for(fake.entered.wait(), 3)
                split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {IDS["chatter_a"]: 2}})
                fake.gate.set()
                await _settle()
            assert len(fake.calls) == 1 and posted == [], (fake.calls, posted)
            assert push_send.stats()["skipped"] == 1, push_send.stats()
        finally:
            split_inbox.remember(A, split_inbox.unset())
            await push_send.stop()
    asyncio.run(go())


def test_410_prunes_and_429_retries_twice_at_30s_then_fails():
    async def go():
        gone, busy = _row(OWNER_A), _row(OWNER_A)
        busy_token = push_native.parse(busy.endpoint)[2]
        fake = Fake(status=lambda tok: 429 if tok == busy_token else 410, retry_after="120")
        waits, real_sleep = [], asyncio.sleep

        async def sleep(d, *a, **kw):
            if 1 <= d < push_send.SENT_PRUNE_S:
                waits.append(d)
                d = 0
            return await real_sleep(d, *a, **kw)
        with installed("apns", fake), mock.patch.object(asyncio, "sleep", sleep):
            await _boot([gone, busy])
            await events.broadcast(purchase(5301))
            await _settle(lambda: sum(c[0] == busy_token for c in fake.calls) == 3 and not push_send._retries)
            await _settle()
        assert sum(c[0] == busy_token for c in fake.calls) == 3 and waits == [30.0, 30.0], (fake.calls, waits)
        assert [r.id for r in (await _arows())] == [busy.id] and set(push_send._subs) == {busy.id}
        st = push_send.stats()
        assert (st["failed"], st["retries"], st["pruned"]) == (1, 2, 1), st
        assert st["native"] == {"apns": {"sent": 0, "failed": 1, "pruned": 1},
                                "fcm": {"sent": 0, "failed": 0, "pruned": 0}}, st
        await push_send.stop()
    asyncio.run(go())


def test_off_transport_skips_then_serves_without_restart():
    async def go():
        fake = Fake(on=False)
        row = _row(OWNER_A)
        with installed("apns", fake):
            await _boot([row])
            assert row.id in push_send._subs, "an off transport's row still loads"
            await events.broadcast(purchase(5401))
            await _settle()
            st = push_send.stats()
            assert fake.calls == [] and (st["off_native"], st["retries"], st["pruned"]) == (1, 0, 0), st
            assert [r.id for r in (await _arows())] == [row.id] and row.id in push_send._subs
            fake.on = True
            await events.broadcast(purchase(5401))
            await _settle(lambda: len(fake.calls) == 1)
            assert len(fake.calls) == 1 and push_send.stats()["native"]["apns"]["sent"] == 1
            await push_send.stop()
    asyncio.run(go())


RSA_PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
P384_PEM = ec.generate_private_key(ec.SECP384R1()).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def test_vapid_off_native_still_registers_and_delivers():
    cases = (({"VAPID_SUBJECT": "", "SITE_URL": ""}, "VAPID_SUBJECT", False),
             ({"VAPID_SUBJECT": "https://["}, "VAPID_SUBJECT", False),
             ({"VAPID_PRIVATE_KEY": "not-a-key"}, "VAPID key unusable", True),
             ({"VAPID_PRIVATE_KEY": RSA_PEM}, "VAPID key unusable", True),
             ({"VAPID_PRIVATE_KEY": P384_PEM}, "VAPID key unusable", True))
    saved = push_send._vapid
    for env, why, resolved in cases:
        key_file = Path(tempfile.gettempdir()) / f"vapid_never_{uuid.uuid4().hex}.pem"
        fake = Fake()

        async def go():
            native, web = _row(OWNER_A, types=("purchases",)), _web_row(OWNER_A)
            push_send._vapid = None
            await _boot([native, web], {**env, "VAPID_KEY_FILE": str(key_file)})
            assert why in (push_send.disabled() or ""), (env, push_send.disabled())
            assert set(push_send._subs) == {native.id}, "web rows kept in the DB but not loaded"
            assert sorted(r.id for r in (await _arows())) == sorted([native.id, web.id])
            assert resolved or not key_file.exists(), "no VAPID key generated for an unresolved subject"
            r = await asyncio.to_thread(OWNER_A.get, "/push/key")
            assert r.status_code == 200, r.text
            assert r.json() == {"key": None, "native": {"apns": True, "fcm": False}, "reason": push_send.disabled()}
            r = await _put(OWNER_A, _native_body(types=["purchases"]))
            assert r.status_code == 200, r.text
            await events.broadcast(purchase(5501))
            await _settle(lambda: len(fake.calls) == 2)
            assert len(fake.calls) == 2 and web_reqs == [], (env, fake.calls)
            r = await asyncio.to_thread(OWNER_A.post, "/push/test", json={"id": native.id})
            assert r.json() == {"status": 200, "reason": "accepted"} and len(fake.calls) == 3, r.text
            await push_send.stop()
        try:
            with installed("apns", fake):
                asyncio.run(go())
        finally:
            push_send._vapid = saved
            push_send._disabled = None
            key_file.unlink(missing_ok=True)


def test_post_test_native_reasons():
    async def go():
        fake = Fake()
        mine = _row(OWNER_A)
        theirs = _row(CHATTER_A, "chatter")
        with installed("apns", fake):
            await _boot([mine, theirs])
            post = lambda sid: asyncio.to_thread(OWNER_A.post, "/push/test", json={"id": sid})  # noqa: E731
            assert (await post(theirs.id)).status_code == 404
            push_send._disabled = "push is off: set VAPID_SUBJECT"
            assert (await post(theirs.id)).status_code == 404, "not yours comes before web push being off"
            assert (await post(mine.id)).json() == {"status": 200, "reason": "accepted"}
            assert fake.calls[-1][2]["type"] == "test" and "account_id" not in fake.calls[-1][2]
            fake.on = False
            assert (await post(mine.id)).json() == {"status": None,
                                                    "reason": "apns push is not configured on this relay"}
            fake.on, fake.status = True, 401
            assert (await post(mine.id)).json() == {
                "status": 401, "reason": "apns refused the relay's push credentials; check its key file"}
            fake.note = "the transport's own words"
            assert (await post(mine.id)).json() == {"status": 401, "reason": "the transport's own words"}
            assert mine.id in push_send._subs and len(fake.calls) == 3
            await push_send.stop()
    asyncio.run(go())


def test_enabled_fcm_module_gets_puts_and_notices():
    async def go():
        fcm = Fake()
        with installed("fcm", fcm):
            await _boot()
            r = await asyncio.to_thread(OWNER_A.get, "/push/key")
            assert r.json()["native"] == {"apns": False, "fcm": True}
            assert (await _put(OWNER_A, _native_body())).status_code == 400, "apns absent on this branch"
            r = await _put(OWNER_A, _native_body(provider="fcm", token=FCM_TOKEN, types=["purchases"]))
            assert r.status_code == 200, r.text
            assert (await _arows(id=r.json()["id"]))[0].endpoint == f"native:fcm:{TOPIC}:{FCM_TOKEN}"
            await events.broadcast(purchase(5601))
            await _settle(lambda: len(fcm.calls) == 1)
            n = pn.notices_for({**purchase(5601), "__st": fcm.calls[0][2]["at"]})[0] if fcm.calls else None
            assert fcm.calls == [(FCM_TOKEN, TOPIC, {**pn.payload(n), "sid": r.json()["id"]}, pn.urgency(n),
                                  push_send._client)], fcm.calls
            assert push_send.stats()["native"]["fcm"] == {"sent": 1, "failed": 0, "pruned": 0}
            await push_send.stop()
    asyncio.run(go())


def test_stop_closes_loaded_transports():
    async def go():
        apns, fcm = Fake(), Fake()
        with installed("apns", apns), installed("fcm", fcm):
            await _boot()
            before = (apns.closed, fcm.closed)
            await push_send.stop()
        assert (apns.closed - before[0], fcm.closed - before[1]) == (1, 1), (before, apns.closed, fcm.closed)
    asyncio.run(go())


def test_delete_and_logout_remove_native_row():
    _fresh()
    with installed("apns", Fake()):
        a = fx.login_owner("agency_a_owner")
        sid = a.put("/push/native", json=_native_body(token=APNS_TOKEN)).json()["id"]
        r = a.request("DELETE", "/push/subscription", json={"endpoint": f"native:apns:{TOPIC}:{APNS_TOKEN.lower()}"})
        assert r.json() == {"deleted": 1} and not _rows(id=sid) and sid not in push_send._subs
        sid = a.put("/push/native", json=_native_body()).json()["id"]
        assert a.post("/auth/logout").status_code == 200
        assert not _rows(id=sid) and sid not in push_send._subs


def test_put_paused_across_logout_leaves_no_row_and_no_cache_entry():
    import server
    _fresh()
    a = fx.login_owner("agency_a_owner")
    pid, _ = _who(a)
    real = push_api._store

    async def go():
        entered, gate = asyncio.Event(), asyncio.Event()

        async def paused(*args):
            entered.set()
            await gate.wait()
            return await real(*args)
        with mock.patch.object(push_api, "_store", paused):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://testserver",
                                         cookies=dict(a.cookies)) as hc:
                put = asyncio.create_task(hc.put("/push/native", json=_native_body()))
                await asyncio.wait_for(entered.wait(), 3)
                assert (await hc.post("/auth/logout")).status_code == 200
                gate.set()
                return await put
    with installed("apns", Fake()):
        r = asyncio.run(go())
    assert r.status_code == 401, r.text
    assert not _rows(principal_id=pid), "a PUT that commits after logout must not leave a row"
    assert not [s for s in push_send._subs.values() if s.principal_id == pid]


def test_test_push_for_unknown_id_is_404_even_with_web_push_off():
    _fresh()
    a = fx.login_owner("agency_a_owner")
    with mock.patch.object(push_send, "_disabled", "push is off: set VAPID_SUBJECT"):
        r = a.post("/push/test", json={"id": "nope"})
    assert r.status_code == 404, r.text


def test_queued_retry_after_rebind_never_reaches_new_owner():
    async def go():
        row = _row(OWNER_A)
        fake = Fake(status=429)
        held, release, real_sleep = asyncio.Event(), asyncio.Event(), asyncio.sleep

        async def sleep(d, *a, **kw):
            if 1 <= d < push_send.SENT_PRUNE_S:
                held.set()
                await release.wait()
                d = 0
            return await real_sleep(d, *a, **kw)
        with installed("apns", fake), mock.patch.object(asyncio, "sleep", sleep):
            await _boot([row])
            await events.broadcast(purchase(5701))
            await asyncio.wait_for(held.wait(), 3)
            fake.status = 200
            split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {IDS["chatter_a"]: 2}})
            try:
                r = await _put(CHATTER_A, _native_body(token=push_native.parse(row.endpoint)[2]))
                assert r.json()["id"] == row.id, r.text
                release.set()
                await _settle(lambda: not push_send._retries)
                await _settle()
            finally:
                split_inbox.remember(A, split_inbox.unset())
            assert len(fake.calls) == 1, "the old owner's retry reached the rebound device"
            assert push_send.stats()["skipped"] == 1, push_send.stats()
            await push_send.stop()
    asyncio.run(go())


def test_old_session_expiry_never_prunes_rebound_device():
    for held_call in (1, 2):
        async def go():
            fake = Fake()
            row = _row(OWNER_A)
            entered, gate, calls = asyncio.Event(), asyncio.Event(), [0]
            real = push_send._scope

            async def expiring(sub):
                calls[0] += 1
                if calls[0] == held_call:
                    entered.set()
                    await gate.wait()
                    return None
                return await real(sub)
            with installed("apns", fake), mock.patch.object(push_send, "_scope", expiring):
                await _boot([row])
                await events.broadcast(purchase(5751))
                await asyncio.wait_for(entered.wait(), 3)
                await _put(CHATTER_A, _native_body(token=push_native.parse(row.endpoint)[2]))
                gate.set()
                await _settle()
                rows = await _arows(id=row.id)
                assert [r.principal_kind for r in rows] == ["chatter"], (held_call, "rebound row pruned from the DB")
                assert push_send._subs[row.id].kind == "chatter", held_call
                assert fake.calls == [] and push_send.stats()["pruned"] == 0, (held_call, push_send.stats())
                await push_send.stop()
        asyncio.run(go())


def test_old_send_never_restores_cleared_dedup():
    async def go():
        fake = Fake()
        fake.entered, fake.gate = asyncio.Event(), asyncio.Event()
        row = _row(OWNER_A, types=("purchases",))
        with installed("apns", fake):
            await _boot([row])
            await events.broadcast(purchase(5801))
            await asyncio.wait_for(fake.entered.wait(), 3)
            await _put(CHATTER_A, _native_body(token=push_native.parse(row.endpoint)[2], types=["purchases"]))
            fake.gate.set()
            await _settle()
            assert await _sent(row.id) == [], "the old owner's send wrote push_sent after the rebind"
            fake.entered = fake.gate = None
            await push_send.stop()
            await push_send.start()
            await events.broadcast(purchase(5801))
            await _settle(lambda: len(fake.calls) == 2)
            assert len(fake.calls) == 2, "the new owner was denied a tag the old owner's send claimed"
            await push_send.stop()
    asyncio.run(go())


@contextlib.contextmanager
def _between_statements(hook, method="execute", skip=1):
    real, armed = push_api.get_session, [True]

    @contextlib.asynccontextmanager
    async def gated():
        async with real() as s:
            orig, n = getattr(s, method), [0]

            async def paused(*a, **kw):
                if n[0] >= skip and armed[0]:
                    armed[0] = False
                    await hook()
                n[0] += 1
                return await orig(*a, **kw)
            setattr(s, method, paused)
            yield s
    with mock.patch.object(push_api, "get_session", gated):
        yield


def test_old_owner_delete_or_logout_never_removes_rebound_row():
    cpid, cissued = _who(CHATTER_A, "chatter")
    for how in ("delete", "logout"):
        _fresh()
        with installed("apns", Fake()):
            a = fx.login_owner("agency_a_owner")
            body = _native_body()
            a.put("/push/native", json=body)
            ep = push_native.endpoint("apns", TOPIC, body["token"])
            ran = []

            async def rebind():
                ran.append(how)
                await push_api._save("chatter", cpid, cissued, ep, "", "", ["purchases"], {})
            with _between_statements(rebind):
                r = (a.request("DELETE", "/push/subscription", json={"endpoint": ep}) if how == "delete"
                     else a.post("/auth/logout"))
            assert r.status_code == 200, r.text
            if not ran:
                asyncio.run(rebind())
            rows = _rows(endpoint=ep)
            assert [(x.principal_kind, x.principal_id) for x in rows] == [("chatter", cpid)], (how, ran)
            assert push_send._subs[rows[0].id].kind == "chatter", how


def test_overlapping_puts_never_mix_owners():
    _fresh()
    cpid, cissued = _who(CHATTER_A, "chatter")
    with installed("apns", Fake()):
        a = fx.login_owner("agency_a_owner")
        body = _native_body(types=["purchases"])
        sid = a.put("/push/native", json=body).json()["id"]
        ep = push_native.endpoint("apns", TOPIC, body["token"])
        apid, aissued = _who(a)

        async def go():
            gate = asyncio.Event()
            with _between_statements(gate.wait, "flush", 0):
                old = asyncio.create_task(push_api._save("user", apid, aissued, ep, "", "", ["message"], {}))
                await asyncio.sleep(0.05)
                new = asyncio.create_task(push_api._save("chatter", cpid, cissued, ep, "", "", ["tip"], {}))
                await asyncio.sleep(0.05)
                gate.set()
                await asyncio.gather(old, new)
        asyncio.run(go())
        row, sub = _rows(id=sid)[0], push_send._subs[sid]
        assert (row.principal_id, json.loads(row.types)) == (cpid, ["tip"]), vars(row)
        assert (sub.kind, sub.principal_id, sub.issued_ms, sub.types) == (
            row.principal_kind, row.principal_id, row.issued_ms, frozenset(json.loads(row.types))), (vars(row), sub)


def test_old_owner_delete_during_rebind_put_keeps_the_device_subscribed():
    _fresh()
    cpid, cissued = _who(CHATTER_A, "chatter")
    with installed("apns", Fake()):
        a = fx.login_owner("agency_a_owner")
        body = _native_body()
        sid = a.put("/push/native", json=body).json()["id"]
        ep = push_native.endpoint("apns", TOPIC, body["token"])

        async def old_owner_delete():
            async with get_session() as s:
                await s.execute(delete(PushSubscription).where(PushSubscription.id == sid))
            push_send.forget(sid)
        with _between_statements(old_owner_delete):
            new = asyncio.run(push_api._save("chatter", cpid, cissued, ep, "", "", ["purchases"], {}))
        rows = _rows(endpoint=ep)
        assert [(x.id, x.principal_kind) for x in rows] == [(new, "chatter")], [vars(x) for x in rows]
        assert push_send._subs[new].kind == "chatter"


if __name__ == "__main__":
    fails = 0
    with _native_transports():
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                try:
                    fn()
                    print(f"ok   {name}")
                except AssertionError as e:
                    fails += 1
                    print(f"FAIL {name}: {e}")
    sys.exit(1 if fails else 0)
