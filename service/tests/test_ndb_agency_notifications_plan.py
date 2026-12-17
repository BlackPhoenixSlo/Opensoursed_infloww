#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import notifications_api as napi  # noqa: E402
import read_cache  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import AgencyNotification  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
BID = IDS["creator_b"]
UID = IDS["agency_a_owner"]
UID_B = IDS["agency_b_owner"]
OWNER = fx.login_owner("agency_a_owner")


def _seed() -> None:
    now = datetime(2026, 12, 16, 12, 0, 0)
    kinds = ("role_changed", "employee_deactivated", "message_unsent", "clock_in_missed")

    async def go():
        async with get_session() as s:
            for i in range(600):
                s.add(AgencyNotification(
                    agency_user_id=UID,
                    kind=kinds[i % len(kinds)],
                    text=f"notice {i}",
                    account_id=AID,
                    created_at=now - timedelta(minutes=i),
                    read_at=None if i < 5 else now,
                ))
            for i in range(200):
                s.add(AgencyNotification(
                    agency_user_id=UID_B,
                    kind=kinds[i % len(kinds)],
                    text=f"other {i}",
                    account_id=BID,
                    created_at=now - timedelta(minutes=i),
                    read_at=now,
                ))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()


_seed()


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_pinned_and_unread_use_narrow_indexes():
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, *_a):
        if "agency_notifications" in stmt:
            captured.append((stmt, params))

    async def _run():
        async with get_session() as s:
            pinned = await napi._pinned(s, UID)
            unread = await napi._unread(s, UID)
            return pinned, unread

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        pinned, unread = asyncio.run(_run())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert pinned == [] and unread >= 0, (pinned, unread)
    assert len(captured) == 2, captured
    p_pinned = _plan(*captured[0])
    assert any("ix_agency_notifications_agency_kind" in line and "kind=?" in line for line in p_pinned), p_pinned
    p_unread = _plan(*captured[1])
    assert any("ix_agency_notifications_unread" in line for line in p_unread), p_unread
    assert any("ix_agency_notifications_agency_kind" in line and "kind=?" in line for line in p_unread), p_unread


def case_list_notifications_caches_and_invalidates_on_read_all():
    read_cache.invalidate_all()
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, *_a):
        if "agency_notifications" in stmt:
            seen.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r1 = OWNER.get("/admin/agency-notifications?limit=20&offset=0")
        assert r1.status_code == 200 and r1.json()["unread"] == 5
        assert len(seen) == 3, seen

        seen.clear()
        r2 = OWNER.get("/admin/agency-notifications?limit=20&offset=0")
        assert r2.status_code == 200 and r2.json() == r1.json()
        assert not seen, f"warm list_notifications re-queried agency_notifications: {seen}"

        mr = OWNER.post("/admin/agency-notifications/read-all")
        assert mr.status_code == 200 and mr.json()["unread"] == 0

        seen.clear()
        r3 = OWNER.get("/admin/agency-notifications?limit=20&offset=0")
        assert r3.status_code == 200 and r3.json()["unread"] == 0
        assert len(seen) == 3, f"expected refresh after read-all: {seen}"
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)


_harness.run(
    case_pinned_and_unread_use_narrow_indexes,
    case_list_notifications_caches_and_invalidates_on_read_all,
)
