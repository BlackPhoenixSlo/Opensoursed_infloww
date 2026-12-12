#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import fan_lease  # noqa: E402
import notifications_api  # noqa: E402
import push_send  # noqa: E402
import request_failures  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import AgencyNotification, ClockEvent, FanLease, PushSent, RequestFailure, SettingsVersion  # noqa: E402

IDS = fx.seed_two_agencies()
_writes: list[str] = []
_tx_cmds: list[str] = []


def _raw_sqlite(dbapi_conn):
    cur = dbapi_conn
    for _ in range(6):
        if isinstance(cur, sqlite3.Connection):
            return cur
        nxt = getattr(cur, "_connection", None) or getattr(cur, "_conn", None) or getattr(cur, "driver_connection", None)
        if nxt is None or nxt is cur:
            break
        cur = nxt
    return None


def _on_sqlite_trace(sql: str) -> None:
    verb = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    if verb in ("INSERT", "UPDATE", "DELETE", "REPLACE"):
        _writes.append(sql)
    elif verb in ("BEGIN", "COMMIT"):
        _tx_cmds.append(sql)


@sa_event.listens_for(engine.sync_engine, "checkout")
def _on_checkout(dbapi_conn, _rec, _proxy):
    raw = _raw_sqlite(dbapi_conn)
    if raw is not None:
        raw.set_trace_callback(_on_sqlite_trace)


def _track(fn):
    _writes.clear()
    _tx_cmds.clear()
    res = fn()
    commits = sum(1 for q in _tx_cmds if q.lstrip().upper().startswith("COMMIT"))
    return res, list(_writes), commits


def case_fan_lease_sweep_skips_write_when_empty():
    n, writes, commits = _track(lambda: asyncio.run(fan_lease._sweep_expired_leases()))
    assert n == 0
    assert writes == [] and commits == 0, (writes, commits)

    async def _seed_expired():
        past = datetime.utcnow() - timedelta(minutes=5)
        async with get_session() as s:
            s.add(FanLease(account_id=IDS["creator_a"], fan_id=12345, automation_kind="test",
                           leased_until=past, acquired_at=past))
    asyncio.run(_seed_expired())
    n2, writes2, commits2 = _track(lambda: asyncio.run(fan_lease._sweep_expired_leases()))
    assert n2 == 1 and len(writes2) == 1 and commits2 == 1, (n2, writes2, commits2)


def case_notifications_tick_skips_delete_when_no_expired_rows():
    n, writes, commits = _track(lambda: asyncio.run(notifications_api.tick()))
    assert n == 0
    assert writes == [] and commits == 0, (writes, commits)

    async def _seed_old():
        old = datetime.utcnow() - timedelta(days=120)
        async with get_session() as s:
            s.add(AgencyNotification(
                agency_user_id=IDS["agency_a_owner"],
                kind="clock_in_missed",
                text="old notice",
                created_at=old,
                dedupe_key="nsq-old-1",
            ))
    asyncio.run(_seed_old())
    _, writes2, _ = _track(lambda: asyncio.run(notifications_api.tick()))
    assert len(writes2) == 1, writes2
    async def _remaining():
        async with get_session() as s:
            return (await s.execute(select(AgencyNotification).where(
                AgencyNotification.dedupe_key == "nsq-old-1"))).scalar_one_or_none()
    assert asyncio.run(_remaining()) is None


def case_clock_heartbeat_skips_write_when_not_clocked_in():
    owner = fx.login_owner("agency_a_owner")
    r = owner.put("/admin/settings/time-tracking", json={
        "enabled": True,
        "clock_in_reminder": False,
        "auto_clock_out_minutes": 30,
        "role_ids": ["owner", "chatter", "admin"],
    })
    assert r.status_code == 200, r.text
    r_roles = owner.put("/admin/settings/roles", json={"enforce": False})
    assert r_roles.status_code == 200, r_roles.text

    chatter = fx.login_chatter("chatter_a")
    assert chatter.get("/admin/shifts/clock-status").status_code == 200

    resp, writes, commits = _track(lambda: chatter.post("/admin/shifts/clock-heartbeat"))
    assert resp.status_code == 200 and resp.json()["open"] is None, resp.text
    assert writes == [] and commits == 0, f"unclocked heartbeat wrote: {writes} commits={commits}"

    r_in = chatter.post("/admin/shifts/clock-in", json={})
    assert r_in.status_code == 200, r_in.text
    event_id = r_in.json()["clock_event_id"]

    resp2, writes2, commits2 = _track(lambda: chatter.post("/admin/shifts/clock-heartbeat"))
    assert resp2.status_code == 200 and resp2.json()["open"]["clock_event_id"] == event_id, resp2.text
    assert len(writes2) == 1 and commits2 == 1, (writes2, commits2)

    async def _last_seen():
        async with get_session() as s:
            return (await s.get(ClockEvent, event_id)).last_seen_utc
    assert asyncio.run(_last_seen()) is not None

    assert chatter.post("/admin/shifts/clock-out", json={"clock_event_id": event_id}).status_code == 200

    resp3, writes3, commits3 = _track(lambda: chatter.post("/admin/shifts/clock-heartbeat"))
    assert resp3.status_code == 200 and resp3.json()["open"] is None, resp3.text
    assert writes3 == [] and commits3 == 0, f"unclocked heartbeat with employee row wrote: {writes3} commits={commits3}"


def case_push_and_request_failures_prune_skip_write_when_empty():
    n1, w1, c1 = _track(lambda: asyncio.run(push_send._prune_sent()))
    assert n1 == 0 and w1 == [] and c1 == 0, (n1, w1, c1)
    n2, w2, c2 = _track(lambda: asyncio.run(request_failures.prune()))
    assert n2 == 0 and w2 == [] and c2 == 0, (n2, w2, c2)

    async def _seed_rf():
        old = datetime.utcnow() - timedelta(days=31)
        async with get_session() as s:
            s.add(RequestFailure(
                first_at=old, last_at=old, method="GET", path="/test",
                status=500, count=1, detail="err",
            ))
    asyncio.run(_seed_rf())
    n3, w3, c3 = _track(lambda: asyncio.run(request_failures.prune()))
    assert n3 == 1 and len(w3) == 1 and c3 == 1, (n3, w3, c3)


_harness.run()
