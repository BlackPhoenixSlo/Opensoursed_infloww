#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
from _sse import EventSourceParser, is_head, next_non_ping  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import automation_executor  # noqa: E402
import automation_registry  # noqa: E402
import chatters  # noqa: E402
import events  # noqa: E402
import proxies  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import ChatterAccountAccess  # noqa: E402

A, B = "9101", "9102"
OWNER, OTHER = "owner-1", "owner-2"
SEEN = frozenset({A})
IDS = fx.seed_two_agencies()


class _Req:
    def __init__(self, headers: dict | None = None):
        self.headers = headers or {}
        self.state = SimpleNamespace(ring_mark_before_identity=events.ring_mark())

    async def is_disconnected(self) -> bool:
        return False


def _parse(raw: bytes) -> dict:
    out: dict = {}
    for line in raw.decode().split("\n"):
        if line and not line.startswith(":"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


async def _frames(gen, n: int) -> list[dict]:
    return [_parse(await next_non_ping(gen)) for _ in range(n)]


def _stream(last: str | None = None, *, accounts=SEEN, scope="all"):
    return events.sse_stream(_Req(), scope, accounts=accounts,
                             agencies=frozenset({OWNER}), last_event_id=last)


def _msg(aid: str, mid: int) -> dict:
    return {"api2_chat_message": {"id": mid}, "__account_id": aid}


def _mid(frame: dict) -> int:
    return json.loads(frame["data"])["api2_chat_message"]["id"]


def _replayed(frame: dict) -> list[int]:
    if frame.get("event") != "batch":
        return [_mid(frame)]
    members = json.loads(frame["data"])
    assert frame["id"] == members[-1]["id"], frame
    return [m["data"]["api2_chat_message"]["id"] for m in members]


def _bare_resync(f: dict) -> bool:
    return f.get("event") == "resync" and set(json.loads(f["data"])) == {"__st"}


def _bare(f: dict) -> dict:
    return {k: v for k, v in f.items() if k != "__st"}


def _drain(q: asyncio.Queue) -> list:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def _types(got: list) -> list:
    return [(events.ed.first_key(e), e.get("__account_id")) for e in got]


def _reset() -> None:
    events._subs.clear()
    events._ring = events.ed.Rings(events._EPOCH)


def _opened(frames: list[dict]) -> bool:
    return len(frames) == 2 and frames[0] == {} and is_head(frames[1])


async def _until_ping(gen) -> tuple[list[bytes], bytes]:
    before = []
    async with asyncio.timeout(3):
        while not (raw := await anext(gen)).startswith(b": ping"):
            before.append(raw)
    return before, raw


def _ping_id(raw: bytes) -> str | None:
    return json.loads(_parse(raw)["data"]).get("id")


def _app_cursor(dispatched: list[tuple[str, str, str]], cursor: str = "") -> str:
    for kind, data, last_id in dispatched:
        if kind == "ping":
            cursor = json.loads(data).get("id") or cursor
        else:
            cursor = last_id or cursor
    return cursor


async def case_a_new_stream_names_the_head_id_in_its_first_dispatched_event():
    _reset()
    await events.broadcast(_msg(A, 1))
    await events.broadcast(_msg(B, 2))
    head = events.ed.head_id(events._ring)
    es = EventSourceParser()
    gen = _stream()
    before, beat = await _until_ping(gen)
    dispatched = [ev for raw in before for ev in es.feed(raw)]
    assert dispatched and dispatched[0][0] == "ping" and dispatched[0][2] == head, dispatched
    assert json.loads(dispatched[0][1]).keys() == {"id", "__st"}, dispatched
    assert json.loads(dispatched[0][1])["id"] == head, dispatched
    assert _app_cursor(dispatched) == head, "the window knows the head before the first heartbeat"
    es.feed(beat)
    assert es.last_event_id == head
    await gen.aclose()


async def case_open_and_ping_leave_the_ring_alone():
    _reset()
    old_hb = events._HEARTBEAT_S
    events._HEARTBEAT_S = 0.05
    try:
        await events.broadcast(_msg(A, 1))
        ring = events._ring
        gen = _stream()
        await _until_ping(gen)
        await _until_ping(gen)
        assert events._ring is ring and events._ring.seq == 1
        await gen.aclose()
    finally:
        events._HEARTBEAT_S = old_hb


async def case_a_ping_names_the_head_only_with_nothing_queued_behind_it():
    _reset()
    old_hb = events._HEARTBEAT_S
    events._HEARTBEAT_S = 0
    try:
        es = EventSourceParser()
        gen = _stream()
        before, beat = await _until_ping(gen)
        for raw in (*before, beat):
            es.feed(raw)
        await events.broadcast(_msg(B, 7))
        head = events.ed.head_id(events._ring)
        _, beat = await _until_ping(gen)
        assert _ping_id(beat) == head, "empty queue: the ping names the head past B's unseen frame"
        es.feed(beat)
        await events.broadcast(_msg(A, 8))
        es.feed(raw := await next_non_ping(gen))
        assert _mid(_parse(raw)) == 8
        await events.broadcast(_msg(A, 9))
        _, beat = await _until_ping(gen)
        assert _ping_id(beat) is None and "id" not in _parse(beat), "A's 9 is still queued behind it"
        es.feed(beat)
        cursor = _app_cursor(es.dispatched)
        assert cursor == _parse(raw)["id"] == es.last_event_id, (cursor, es.last_event_id)
        await gen.aclose()

        gen = _stream(cursor)
        got = await _frames(gen, 3)
        assert _replayed(got[1]) == [9], "the queued frame survives a reconnect from the ping's position"
        assert is_head(got[2], got[1]["id"]), got
        await gen.aclose()
    finally:
        events._HEARTBEAT_S = old_hb


async def case_a_dm_sent_during_the_replay_keeps_its_lag_sample():
    _reset()
    await events.broadcast(_msg(A, 1))
    cursor = events.ed.head_id(events._ring)
    await events.broadcast(_msg(A, 2))
    await asyncio.sleep(0.005)
    es = EventSourceParser()
    gen = _stream(cursor)
    es.feed(await anext(gen))
    await events.broadcast(_msg(A, 3))
    before, beat = await _until_ping(gen)
    for raw in (*before, beat):
        es.feed(raw)
    es.feed(await next_non_ping(gen))
    first_ping = next(json.loads(d)["__st"] for kind, d, _ in es.dispatched if kind == "ping")
    st = {json.loads(d)["api2_chat_message"]["id"]: json.loads(d)["__st"]
          for kind, d, _ in es.dispatched if kind == "api2_chat_message"}
    assert set(st) == {2, 3}, st
    assert st[2] < first_ping, "the replayed frame stays out of the lag sample"
    assert st[3] >= first_ping, "a DM sent while the replay streamed counts as live"
    await gen.aclose()


async def case_an_open_batch_keeps_the_ping_from_naming_the_head():
    _reset()
    old_hb = events._HEARTBEAT_S
    events._HEARTBEAT_S = 0
    try:
        gen = _stream()
        await _until_ping(gen)
        (sub,) = events._subs.values()
        sub.open = events._Batch()
        _, beat = await _until_ping(gen)
        assert _ping_id(beat) is None and "id" not in _parse(beat), "a batch still open may hold an unsent frame"
        sub.open = None
        _, beat = await _until_ping(gen)
        assert _ping_id(beat) == events.ed.head_id(events._ring)
        await gen.aclose()
    finally:
        events._HEARTBEAT_S = old_hb


async def case_a_quiet_window_switches_creator_from_its_last_ping():
    _reset()
    old_hb = events._HEARTBEAT_S
    events._HEARTBEAT_S = 0
    clamp = frozenset({A, B})
    try:
        gen = _stream(accounts=clamp, scope=f"model:{A}")
        await _until_ping(gen)
        for mid in range(60, 63):
            await events.broadcast(_msg(B, mid))
        _, beat = await _until_ping(gen)
        last = _ping_id(beat)
        assert last == events.ed.head_id(events._ring), beat
        await gen.aclose()
        await events.broadcast(_msg(B, 63))

        gen = _stream(last, accounts=clamp, scope=f"model:{B}")
        got = await _frames(gen, 3)
        assert _replayed(got[1]) == [63], "only what landed after the last ping"
        assert is_head(got[2]), got
        await gen.aclose()
    finally:
        events._HEARTBEAT_S = old_hb


async def case_replay_after_reconnect():
    _reset()
    gen = _stream()
    hello, head = await _frames(gen, 2)
    assert _opened([hello, head]), (hello, head)
    await events.broadcast(_msg(A, 1))
    (f1,) = await _frames(gen, 1)
    assert f1["event"] == "api2_chat_message" and f1["id"], f1
    await gen.aclose()
    assert events.subscriber_count() == 0

    for ev in (_msg(A, 2), _msg(B, 3), _msg(A, 4)):
        await events.broadcast(ev)

    gen = _stream(f1["id"])
    got = await _frames(gen, 3)
    assert got[0] == {}
    assert _replayed(got[1]) == [2, 4], got
    assert is_head(got[2], got[1]["id"]), "the head marker names the last event replayed"
    await events.broadcast(_msg(A, 5))
    (f5,) = await _frames(gen, 1)
    assert _mid(f5) == 5
    await gen.aclose()

    gen = _stream()
    assert _opened(await _frames(gen, 2))
    await gen.aclose()


async def case_ring_overflow_resyncs():
    _reset()
    old = events.ed.RING_MAX
    events.ed.RING_MAX = 3
    try:
        gen = _stream()
        _, head = await _frames(gen, 2)
        await gen.aclose()
        for mid in range(10, 15):
            await events.broadcast(_msg(A, mid))

        gen = _stream(head["id"])
        got = await _frames(gen, 4)
        assert _bare_resync(got[1]), got[1]
        assert _replayed(got[2]) == [12, 13, 14], "what the ring still holds is replayed"
        await gen.aclose()

        twelve = json.loads(got[2]["data"])[0]["id"]
        gen = _stream(twelve)
        inside = await _frames(gen, 3)
        assert _replayed(inside[1]) == [13, 14] and is_head(inside[2]), inside
        await gen.aclose()

        gen = _stream(head["id"], accounts=frozenset({B}))
        assert _opened(await _frames(gen, 2))
        await gen.aclose()

        for stale in ("0.1", "not-an-id"):
            gen = _stream(stale)
            got = await _frames(gen, 3)
            assert got[1]["event"] == "resync" and is_head(got[2]), (stale, got)
            await gen.aclose()
    finally:
        events.ed.RING_MAX = old


async def case_typing_is_live_only_and_never_pushes_a_missed_sale_out():
    _reset()
    gen = _stream()
    _, head = await _frames(gen, 2)
    await events.broadcast({"chat_typing": {"fan_id": 7}, "__account_id": A})
    (live,) = await _frames(gen, 1)
    assert live["event"] == "chat_typing" and "id" not in live, live
    await gen.aclose()

    await events.broadcast(_msg(A, 1))
    await events.broadcast({"purchase_notified": {"id": 9}, "__account_id": A})
    for fan in range(300):
        await events.broadcast({"chat_typing": {"fan_id": fan}, "__account_id": A})
    gen = _stream(head["id"])
    got = await _frames(gen, 3)
    assert got[1].get("event") == "batch", got[1]
    assert [m["type"] for m in json.loads(got[1]["data"])] == ["api2_chat_message", "purchase_notified"], got[1]
    assert is_head(got[2]), got[2]
    await gen.aclose()


async def case_any_scope_replay_reaches_a_model_scoped_tab():
    _reset()
    clamp = frozenset({A, B})
    old = events.ed.RING_MAX
    try:
        gen = _stream(accounts=clamp, scope=f"model:{A}")
        _, head = await _frames(gen, 2)
        await gen.aclose()
        bought = {"purchase_notified": {"notif_id": "n1", "fan_id": 7}, "__account_id": B}
        for ev in (_msg(B, 30), bought, _msg(A, 31)):
            await events.broadcast(ev)
        gen = _stream(head["id"], accounts=clamp, scope=f"model:{A}")
        got = await _frames(gen, 3)
        assert got[1].get("event") == "batch", got
        kinds = [(m["type"], m["data"]["__account_id"]) for m in json.loads(got[1]["data"])]
        assert kinds == [("purchase_notified", B), ("api2_chat_message", A)], kinds
        assert is_head(got[2]), got
        await gen.aclose()

        _reset()
        events.ed.RING_MAX = 3
        gen = _stream(accounts=clamp, scope=f"model:{A}")
        _, head = await _frames(gen, 2)
        await gen.aclose()
        for mid in range(40, 45):
            await events.broadcast(_msg(B, mid))
        gen = _stream(head["id"], accounts=clamp, scope=f"model:{A}")
        assert _opened(await _frames(gen, 2))
        await gen.aclose()

        _reset()
        gen = _stream(accounts=clamp, scope=f"model:{A}")
        _, head = await _frames(gen, 2)
        await gen.aclose()
        await events.broadcast(bought)
        for mid in range(50, 53):
            await events.broadcast(_msg(B, mid))
        gen = _stream(head["id"], accounts=clamp, scope=f"model:{A}")
        got = await _frames(gen, 3)
        assert _bare_resync(got[1]), got
        assert is_head(got[2]), got
        await gen.aclose()
    finally:
        events.ed.RING_MAX = old


async def case_queue_overflow_resyncs():
    _reset()
    old = events._QUEUE_MAX
    events._QUEUE_MAX = 2
    try:
        gen = _stream()
        await _frames(gen, 2)
        for mid in (20, 21, 22):
            await events.broadcast(_msg(A, mid))
        got = await _frames(gen, 3)
        assert got[0]["event"] == "resync", got
        assert [_mid(f) for f in got[1:]] == [21, 22], "a slow tab loses the oldest"
        await gen.aclose()
    finally:
        events._QUEUE_MAX = old


async def case_state_events_reach_only_granted_creators():
    _reset()
    q = await events.subscribe("all", accounts=SEEN, agencies=frozenset({OWNER}))
    for aid in (A, B):
        events.publish_state("session_dead", account_id=aid, dead=True, reason="wrong_user")
        events.publish_state("proxy_switched", account_id=aid, proxied=True)
        events.publish_state("rule_run_finished", account_id=aid, run_id=1, kind="k",
                             status="ok", rule_id=None)
    for agency in (OWNER, OTHER):
        events.publish_state("permissions_changed", agency=agency)
    events.publish_state("assignment_changed", agency=OTHER)
    assert _types(_drain(q)) == [
        ("session_dead", A), ("proxy_switched", A), ("rule_run_finished", A),
        ("permissions_changed", None),
    ]
    await events.unsubscribe("all", q)

    q = await events.subscribe(f"model:{B}", accounts=frozenset({A, B}), agencies=frozenset({OWNER}))
    events.publish_state("session_dead", account_id=A, dead=False, reason=None)
    events.publish_state("session_dead", account_id=B, dead=False, reason=None)
    events.publish_state("permissions_changed", agency=OWNER)
    assert _types(_drain(q)) == [("session_dead", B), ("permissions_changed", None)]
    await events.unsubscribe(f"model:{B}", q)

    gen = _stream()
    _, head = await _frames(gen, 2)
    await gen.aclose()
    events.publish_state("rule_run_finished", account_id=B, run_id=2, kind="k", status="ok", rule_id=None)
    events.publish_state("permissions_changed", agency=OTHER)
    events.publish_state("rule_run_finished", account_id=A, run_id=3, kind="k", status="ok", rule_id=None)
    gen = _stream(head["id"])
    got = await _frames(gen, 3)
    assert got[1]["event"] == "rule_run_finished" and json.loads(got[1]["data"])["__account_id"] == A, got
    assert is_head(got[2])
    await gen.aclose()


async def case_events_route_scopes_to_the_session():
    import auth
    import server

    _reset()
    ident = chatters.ChatterIdentity(
        id_="c-1", username="chat1", display_name=None, color=None,
        owner_user_ids=frozenset({OWNER}), account_ids=SEEN,
    )
    tok = chatters._request_chatter.set(ident)
    try:
        try:
            await server.sse_events(_Req(), scope=f"model:{B}", last_event_id=None)
            raise AssertionError("another Creator's scope must be refused")
        except HTTPException as e:
            assert e.status_code == 403, e.status_code
        resp = await server.sse_events(_Req(), scope="all", last_event_id=None)
        gen = resp.body_iterator
        await _frames(gen, 2)
        events.publish_state("session_dead", account_id=B, dead=True, reason="wrong_user")
        events.publish_state("session_dead", account_id=A, dead=True, reason="wrong_user")
        (f,) = await _frames(gen, 1)
        assert json.loads(f["data"])["__account_id"] == A, f
        events.publish_state("assignment_changed", agency=OWNER)
        (f,) = await _frames(gen, 1)
        assert f["event"] == "assignment_changed"
        try:
            await asyncio.wait_for(gen.__anext__(), 3)
            raise AssertionError("assignment_changed must end the stream")
        except StopAsyncIteration:
            pass
        assert events.subscriber_count() == 0
    finally:
        chatters._request_chatter.reset(tok)

    assert auth.get_request_user() is None
    try:
        await server.sse_events(_Req(), scope="all", last_event_id=None)
        raise AssertionError("signed out must be refused")
    except HTTPException as e:
        assert e.status_code == 401, e.status_code


async def case_a_grant_changed_between_the_identity_read_and_the_handler_opens_no_stream():
    import auth
    import login_sessions
    import server
    from account_security import revoke_sessions
    from starlette.requests import Request
    chatter, owner = IDS["chatter_a"], IDS["agency_a_owner"]

    async def nothing(_s):
        pass

    async def restrict(s):
        s.add(ChatterAccountAccess(chatter_id=chatter, user_id=owner, account_id=IDS["creator_b"]))
        events.on_commit(s, "permissions_changed", agency=owner)

    async def revoke(s):
        await revoke_sessions(s, "user", owner)

    async def connected():
        await asyncio.Event().wait()

    async def opens(module, pid: str, change) -> bool:
        _reset()
        changed = []

        async def touched(*_a):
            async with get_session() as s:
                await change(s)
            changed.append(1)
        cookie = f"{module.COOKIE_NAME}={module._make_cookie(pid)}".encode()
        request = Request({"type": "http", "method": "GET", "scheme": "http", "server": ("testserver", 80),
                           "client": ("testclient", 1), "path": "/events", "query_string": b"",
                           "headers": [(b"cookie", cookie)]}, connected)
        real, login_sessions.touched = login_sessions.touched, touched
        try:
            resp = await server._http_hooks.dispatch(
                request, lambda r: server.sse_events(r, scope="all", last_event_id=None, lease="1"))
        finally:
            login_sessions.touched = real
        assert changed and resp.status_code == 200, (changed, resp.status_code)
        try:
            await asyncio.wait_for(anext(resp.body_iterator), 3)
            return True
        except StopAsyncIteration:
            return False
        finally:
            await resp.body_iterator.aclose()

    _role_presets_written = await opens(chatters, chatter, nothing)
    for module, pid, change in ((chatters, chatter, restrict), (auth, owner, revoke)):
        assert await opens(module, pid, nothing), f"{module.__name__}: no stream without a change"
        assert not await opens(module, pid, change), f"{module.__name__}: a stream opened on the old grant"


async def case_on_commit_and_threads():
    _reset()
    q = await events.subscribe("all", agencies=frozenset({OWNER}))
    async with get_session() as s:
        await s.execute(text("SELECT 1"))
        events.on_commit(s, "permissions_changed", agency=OWNER)
        assert _drain(q) == [], "nothing before the commit"
    assert _types(_drain(q)) == [("permissions_changed", None)]
    try:
        async with get_session() as s:
            await s.execute(text("SELECT 1"))
            events.on_commit(s, "permissions_changed", agency=OWNER)
            raise RuntimeError("roll back")
    except RuntimeError:
        pass
    assert _drain(q) == [], "a rolled-back change is not announced"

    t = threading.Thread(target=events.publish_state, args=("proxy_switched",),
                         kwargs={"account_id": A, "proxied": False})
    t.start()
    t.join()
    await asyncio.sleep(0.05)
    assert _types(_drain(q)) == [("proxy_switched", A)]
    await events.unsubscribe("all", q)


async def case_emitted_where_state_changes():
    _reset()
    q = await events.subscribe("all")

    assert await account_health.mark_session_dead(A, "wrong_user")
    assert not await account_health.mark_session_dead(A, "wrong_user")
    assert await account_health.clear_session_dead(A)
    got = _drain(q)
    assert [e["session_dead"]["dead"] for e in got] == [True, False], got

    old_path = proxies.REGISTRY_PATH
    proxies.REGISTRY_PATH = Path(tempfile.mkdtemp()) / "proxies.json"
    try:
        p = {"label": "p1", "scheme": "http", "host": "h", "port": 1, "assigned_account_ids": [A]}
        proxies.save({"proxies": [p]})
        proxies.save({"proxies": [{**p, "verified_ip": "1.2.3.4"}]})
        proxies.save({"proxies": [{**p, "port": 2}]})
        proxies.save({"proxies": [{**p, "assigned_account_ids": []}]})
    finally:
        proxies.REGISTRY_PATH = old_path
    got = _drain(q)
    assert [(e["__account_id"], e["proxy_switched"]["proxied"]) for e in got] == \
        [(A, True), (A, True), (A, False)], got

    run_id = await automation_executor._open_run(A, "scheduled_send")
    await automation_executor._finalize_run(run_id, "error", None, "boom")
    (e,) = _drain(q)
    assert e["__account_id"] == A and e["rule_run_finished"] == {
        "run_id": run_id, "kind": "scheduled_send", "status": "error", "rule_id": None,
    }, e
    await events.unsubscribe("all", q)


async def _ensure_account() -> None:
    from db.models import Account
    async with get_session() as s:
        if await s.get(Account, A) is None:
            s.add(Account(id=A))


def _job_status(job_id: int) -> str:
    with sqlite3.connect(_harness.DB_PATH) as c:
        return c.execute("SELECT status FROM scheduled_jobs WHERE id=?", (job_id,)).fetchone()[0]


async def case_run_finished_reads_the_written_job():
    _reset()
    automation_registry.load_automation_plugins()
    reg = automation_registry._REGISTRY
    real = reg["scheduled_send"]
    seen: list[tuple[str, str]] = []
    real_publish = events.publish_state

    def spy(event_type, **kw):
        job_id = kw.get("job_id") or jobs.get(kw.get("run_id"))
        if job_id is not None:
            seen.append((event_type, _job_status(job_id)))
        return real_publish(event_type, **kw)

    jobs: dict = {}
    outcome = {"raise": False}

    async def fake(account_id, payload, run_id=None):
        jobs[run_id] = job_id
        if outcome["raise"]:
            raise RuntimeError("boom")
        return {}

    await _ensure_account()
    reg["scheduled_send"] = fake
    events.publish_state = spy
    try:
        q = await events.subscribe("all", accounts=SEEN)
        job_id = await automation_executor.enqueue_job(A, "scheduled_send", payload={"fan_id": 1})
        await automation_executor.run_once(A, "scheduled_send")
        assert seen == [("scheduled_send_changed", "pending"), ("scheduled_send_changed", "running"),
                        ("scheduled_send_changed", "done"), ("rule_run_finished", "done")], seen
        assert {events.ed.first_key(e) for e in _drain(q)} == \
            {"scheduled_send_changed", "rule_run_finished"}

        seen.clear()
        outcome["raise"] = True
        job_id = await automation_executor.enqueue_job(A, "scheduled_send", payload={"fan_id": 1})
        await automation_executor.run_once(A, "scheduled_send")
        assert seen[-2:] == [("scheduled_send_changed", "pending"), ("rule_run_finished", "pending")], seen

        seen.clear()
        await automation_executor.enqueue_job(A, "nudge_online_fire", payload={})
        assert seen == [], seen
        await events.unsubscribe("all", q)
    finally:
        reg["scheduled_send"] = real
        events.publish_state = real_publish


async def case_finalize_without_a_run_row_still_closes_the_job():
    await _ensure_account()
    job_id = await automation_executor.enqueue_job(A, "scheduled_send", payload={"fan_id": 1})
    await automation_executor._finalize_run(10**9, "ok", {}, None, job_id=job_id)
    assert _job_status(job_id) == "done"


async def case_cancel_route_announces():
    import server
    _reset()
    await _ensure_account()
    q = await events.subscribe("all", accounts=SEEN)
    job_id = await automation_executor.enqueue_job(A, "scheduled_send", payload={"fan_id": 1})
    _drain(q)
    real_resolve = server._resolve_account_id
    server._resolve_account_id = lambda _r: A
    try:
        assert (await server.cancel_scheduled_send(_Req(), job_id))["cancelled"]
        (e,) = _drain(q)
        assert e["__account_id"] == A and e["scheduled_send_changed"] == {"job_id": job_id}, e
        assert not (await server.cancel_scheduled_send(_Req(), job_id))["cancelled"]
        assert _drain(q) == []
    finally:
        server._resolve_account_id = real_resolve
    await events.unsubscribe("all", q)


async def case_deleting_a_user_ends_its_agency_streams():
    import auth
    from db.models import User
    _reset()
    async with get_session() as s:
        s.add(User(id="gone-1", username="gone-1", password="x"))
    owner = await events.subscribe("all", accounts=SEEN, agencies=frozenset({"gone-1"}))
    chatter = await events.subscribe(f"model:{A}", accounts=SEEN, agencies=frozenset({"gone-1"}))
    other = await events.subscribe("all", accounts=SEEN, agencies=frozenset({OTHER}))
    tok = auth._request_user.set(auth.AuthedUser("master-1", "master", frozenset(), is_admin=True))
    try:
        await auth.admin_delete_user(
            "gone-1", auth.DeleteUserBody(confirm="delete", admin_password="test-admin-password"))
    finally:
        auth._request_user.reset(tok)
    for q in (owner, chatter):
        (e,) = _drain(q)
        assert _bare(e) == {"assignment_changed": {}, "__agency": "gone-1"}, e
    assert _drain(other) == []
    for scope, q in (("all", owner), (f"model:{A}", chatter), ("all", other)):
        await events.unsubscribe(scope, q)


async def case_revoking_a_sign_ins_sessions_ends_its_streams_only():
    import server
    from account_security import revoke_sessions
    _reset()
    ident = chatters.ChatterIdentity(
        id_="c-rv", username="rv", display_name=None, color=None,
        owner_user_ids=frozenset({OWNER}), account_ids=SEEN,
    )
    tok = chatters._request_chatter.set(ident)
    try:
        gen = (await server.sse_events(_Req(), scope="all", last_event_id=None)).body_iterator
        await _frames(gen, 2)
    finally:
        chatters._request_chatter.reset(tok)
    other = await events.subscribe("all", accounts=SEEN, agencies=frozenset(
        {OWNER, events.sessions_audience("chatter", "c-other")}))
    owner = await events.subscribe("all", accounts=SEEN, agencies=frozenset(
        {OWNER, events.sessions_audience("user", "c-rv")}))
    async with get_session() as s:
        await revoke_sessions(s, "chatter", "c-rv")
    (f,) = await _frames(gen, 1)
    assert f["event"] == "sessions_revoked", f
    try:
        await asyncio.wait_for(gen.__anext__(), 3)
        raise AssertionError("sessions_revoked must end the stream")
    except StopAsyncIteration:
        pass
    assert _drain(other) == [] and _drain(owner) == []
    async with get_session() as s:
        await revoke_sessions(s, "user", "c-rv")
    assert [_bare(f) for f in _drain(owner)] == [{"sessions_revoked": {}, "__agency": "sessions:user:c-rv"}]
    assert _drain(other) == []
    for q in (other, owner):
        await events.unsubscribe("all", q)


async def case_sigterm_ends_open_streams_then_stops_the_relay():
    import signal
    import server
    import automation_executor as ax
    _reset()
    gen = _stream()
    await _frames(gen, 2)
    await _until_ping(gen)
    calls = []
    prev = signal.signal(signal.SIGTERM, lambda sig, frame: calls.append(sig))
    try:
        await server._close_streams_on_term()
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        assert calls == [signal.SIGTERM], "uvicorn's handler still runs"
        assert ax.begin_send() is False, "no send is claimed after SIGTERM"
        try:
            await asyncio.wait_for(gen.__anext__(), 3)
            raise AssertionError("the stream kept going after SIGTERM")
        except StopAsyncIteration:
            pass
        assert events.subscriber_count() == 0
    finally:
        signal.signal(signal.SIGTERM, prev)
        events._closing = False
        ax._draining = False


async def case_proxies_save_survives_a_malformed_old_file():
    _reset()
    old_path = proxies.REGISTRY_PATH
    proxies.REGISTRY_PATH = Path(tempfile.mkdtemp()) / "proxies.json"
    try:
        proxies.REGISTRY_PATH.write_text(json.dumps({"proxies": ["not-an-entry", {"assigned_account_ids": 5}]}))
        p = {"label": "p1", "scheme": "http", "host": "h", "port": 1, "assigned_account_ids": [A]}
        proxies.save({"proxies": [p]})
        assert proxies.load() == {"proxies": [p]}
    finally:
        proxies.REGISTRY_PATH = old_path


_harness.run()
