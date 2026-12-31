#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from sqlalchemy import delete, event as sa_event, select, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402, F401
import employees  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, ClockEvent, Employee, Shift, ShiftAssignment  # noqa: E402
_sql: list[tuple[str, tuple]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _write(*stmts):
    async def go():
        async with get_session() as s:
            for st in stmts:
                await s.execute(st)
    asyncio.run(go())


import _clock_fixtures as clock_fx  # noqa: E402

IDS = clock_fx.IDS
CHATTER_A = fx.login_chatter("chatter_a")
asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color=None))


def _my_shifts() -> tuple[dict, list[str]]:
    _sql.clear()
    r = CHATTER_A.get("/admin/shifts/me")
    assert r.status_code == 200, r.text
    own = [q for q, _ in _sql if q.startswith(("SELECT shifts.id", "SELECT clock_events.id"))
           or ("FROM accounts" in q and "nickname" in q)]
    return r.json(), own


def case_my_shifts_poll_reads_again_only_after_a_write():
    now, acc = datetime.utcnow().replace(microsecond=0), IDS["creator_a"]
    emp = asyncio.run(_mirror_id())
    sid = asyncio.run(clock_fx._insert_shift(now - timedelta(hours=1), now + timedelta(hours=1), [(emp, acc)],
                                             "agency_a_owner"))
    far = asyncio.run(clock_fx._insert_shift(now + timedelta(days=9), now + timedelta(days=9, hours=1), [(emp, acc)],
                                             "agency_a_owner"))
    first, own = _my_shifts()
    assert [o["shift_id"] for o in first["occurrences"]] == [sid] and first["open_clocks"] == [], first
    assert len(own) == 3, own
    again, own = _my_shifts()
    assert (again, own) == (first, []), (again, own)

    ev = clock_fx.event(emp, now)
    assert [c["clock_event_id"] for c in _my_shifts()[0]["open_clocks"]] == [ev]
    _write(update(ClockEvent).where(ClockEvent.id == ev).values(out_utc=now))
    assert _my_shifts()[0]["open_clocks"] == []
    _write(update(Account).where(Account.id == acc).values(nickname="Renamed"))
    assert "Renamed" in [a["display_name"] for a in _my_shifts()[0]["accounts"]]
    _write(update(Shift).where(Shift.id == far).values(start_utc=now + timedelta(days=2),
                                                       end_utc=now + timedelta(days=2, hours=1)))
    assert [o["shift_id"] for o in _my_shifts()[0]["occurrences"]] == [sid, far]
    _write(update(Shift).where(Shift.id == sid).values(status="cancelled"))
    assert [o["shift_id"] for o in _my_shifts()[0]["occurrences"]] == [far]
    _write(delete(ShiftAssignment).where(ShiftAssignment.shift_id == far))
    assert _my_shifts()[0]["occurrences"] == []


async def _mirror_id() -> int:
    async with get_session() as s:
        return (await s.execute(select(Employee.id).where(
            Employee.chatter_id == IDS["chatter_a"], Employee.user_id == IDS["agency_a_owner"]))).scalars().first()


_harness.run()
