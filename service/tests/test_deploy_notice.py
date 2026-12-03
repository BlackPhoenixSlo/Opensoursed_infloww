#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import deploy_notice  # noqa: E402
import events  # noqa: E402

A, B = "9401", "9402"
OWNER = "owner-1"
PATH = deploy_notice.PATH


class _Req:
    headers: dict = {}

    async def is_disconnected(self) -> bool:
        return False


def _client(host: str) -> TestClient:
    _harness.make_client()
    import server
    return TestClient(server.app, client=(host, 50123))


def _reset() -> None:
    events._subs.clear()
    events._ring = events.ed.Rings(events._EPOCH)
    deploy_notice._notice = None


def _parse(raw: bytes) -> dict:
    out: dict = {}
    for line in raw.decode().split("\n"):
        if line and not line.startswith(":"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


def _notices(raw: bytes) -> list[dict]:
    f = _parse(raw)
    if f.get("event") == "deploy_notice":
        return [json.loads(f["data"])["deploy_notice"]]
    if f.get("event") == "batch":
        return [m["data"]["deploy_notice"] for m in json.loads(f["data"]) if m["type"] == "deploy_notice"]
    return []


async def _next_notice(gen, frames: int = 6) -> dict | None:
    for _ in range(frames):
        try:
            raw = await asyncio.wait_for(gen.__anext__(), 3)
        except asyncio.TimeoutError:
            return None
        if got := _notices(raw):
            return got[0]
    return None


def _scoped(last_event_id=None):
    return events.sse_stream(_Req(), f"model:{A}", accounts=frozenset({A}), agencies=frozenset({OWNER}),
                             last_event_id=last_event_id)


def case_guard_refuses_remote_and_forwarded():
    _reset()
    assert _client("10.0.0.7").post(PATH, json={"in_s": 60}).status_code == 403
    local = _client("127.0.0.1")
    assert local.post("/admin/deploy-notice", json={"in_s": 60}).status_code in (401, 404)
    for hop in ({"X-Forwarded-For": "203.0.113.9"}, {"x-forwarded-host": "app.example"}, {"Forwarded": "for=1.2.3.4"},
                {"Via": "1.1 caddy"}):
        assert local.post(PATH, json={"in_s": 60}, headers=hop).status_code == 403, hop
    assert deploy_notice._notice is None, "a refused call set the notice"
    assert _client("testclient").post(PATH, json={"in_s": 60}).status_code == 403


def case_loopback_sets_notice():
    _reset()
    before = time.time()
    r = _client("127.0.0.1").post(PATH, json={"in_s": 60})
    assert r.status_code == 200, (r.status_code, r.text)
    body = r.json()
    assert before <= body["set_at"] <= time.time()
    assert abs(body["deadline_ts"] - body["set_at"] - 60) < 1e-6
    default = _client("::1").post(PATH).json()
    assert abs(default["deadline_ts"] - default["set_at"] - 60) < 1e-6
    import server
    real, server.SHARE_TOKEN = server.SHARE_TOKEN, "s" * 32
    try:
        assert _client("10.0.0.7").get("/admin/settings/applied").status_code == 401, "share gate not on"
        assert _client("127.0.0.1").post(PATH, json={"in_s": 5}).status_code == 200
    finally:
        server.SHARE_TOKEN = real


def case_bad_in_s_refused():
    _reset()
    local = _client("127.0.0.1")
    for bad in ({"in_s": "soon"}, {"in_s": -1}, {"in_s": 99999}, {"in_s": 10**400}, [1]):
        assert local.post(PATH, json=bad).status_code == 422, bad
    assert deploy_notice._notice is None


async def case_reaches_scoped_session():
    _reset()
    gen = _scoped()
    assert await asyncio.wait_for(gen.__anext__(), 3) == events.ew.CONNECTED
    sent = deploy_notice.announce(60)
    got = await _next_notice(gen)
    assert got == sent and got["linger_s"] == deploy_notice.LINGER_S, (got, sent)
    await gen.aclose()


async def case_other_account_frames_still_scoped():
    _reset()
    sub = events._register(f"model:{A}", frozenset({A}), frozenset({OWNER}))
    events.publish({"api2_chat_message": {"id": 1}, "__account_id": B})
    events.publish({"deploy_notice": {"deadline_ts": 1.0, "set_at": 0.0}, "__agency": "owner-2"})
    await events.handle_event({"deploy_notice": {"deadline_ts": 3}, "__relay_notice": True})
    got = [events.ed.first_key(sub.q.get_nowait()) for _ in range(sub.q.qsize())]
    assert not got, got


async def case_late_connect_gets_notice():
    _reset()
    last_id = events.ed.head_id(events._ring)
    sent = deploy_notice.announce(60)
    assert events.ed.head_id(events._ring) == last_id
    gen = _scoped(last_id)
    connected = await asyncio.wait_for(gen.__anext__(), 3)
    assert connected.startswith(events.ew.CONNECTED)
    assert _notices(connected[len(events.ew.CONNECTED):]) == [sent]
    assert next(iter(events._subs.values())).q.empty()
    await gen.aclose()


async def case_notice_after_connect_is_delivered_once():
    _reset()
    gen = _scoped()
    assert await gen.__anext__() == events.ew.CONNECTED
    sent = deploy_notice.announce(60)
    assert await _next_notice(gen) == sent
    assert next(iter(events._subs.values())).q.empty()
    await gen.aclose()


async def case_notice_lapses_after_linger():
    _reset()
    sent = deploy_notice.announce(60, now=1000.0)
    assert deploy_notice.frame(now=1000.0 + 60 + deploy_notice.LINGER_S) == {"deploy_notice": sent}
    assert deploy_notice.frame(now=1000.0 + 61 + deploy_notice.LINGER_S) is None
    deploy_notice._notice = {"deadline_ts": time.time() - deploy_notice.LINGER_S - 5, "set_at": 0.0}
    gen = _scoped()
    assert await asyncio.wait_for(gen.__anext__(), 3) == events.ew.CONNECTED
    assert await _next_notice(gen, frames=1) is None
    await gen.aclose()


_harness.run()
