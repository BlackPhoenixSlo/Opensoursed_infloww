import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

_tmp = tempfile.mkdtemp(prefix="ndb_clock_act_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

from audit_log import BACKGROUND_WRITES, audit_action  # noqa: E402
from cell_activity import latest_activity  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Action, Employee, User  # noqa: E402


async def case_latest_activity_uses_per_employee_limit1_and_matches():
    await init_db()
    now = datetime(2026, 12, 13, 12, 0, 0)
    bg_act = audit_action(*BACKGROUND_WRITES[0])
    async with get_session() as s:
        s.add(User(id="u_clk", username="u_clk", password="x"))
        await s.flush()
        for eid in (10, 11, 12, 13):
            s.add(Employee(id=eid, user_id="u_clk", display_name=f"E{eid}"))
        await s.flush()
        for i in range(100):
            s.add(Action(employee_id=10, action="POST /api/of/v2/messages", at=now - timedelta(minutes=i + 1)))
        s.add(Action(employee_id=10, action=bg_act, at=now))
        s.add(Action(employee_id=11, action="POST /api/of/v2/messages", at=now - timedelta(hours=3)))
        s.add(Action(employee_id=12, action=bg_act, at=now - timedelta(minutes=2)))

    stmt = latest_activity([10, 11, 12, 13])
    compiled = stmt.compile(compile_kwargs={"literal_binds": True})
    sql_str = str(compiled)
    assert "LIMIT" in sql_str.upper(), sql_str
    assert "GROUP BY" not in sql_str.upper(), sql_str

    con = sqlite3.connect(_db_path)
    try:
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql_str).fetchall()]
    finally:
        con.close()
    assert sum("ix_actions_employee_at (employee_id=?)" in p for p in plan) == 4, plan
    assert not any("TEMP B-TREE" in p for p in plan), plan

    async with get_session() as s:
        got = dict((await s.execute(stmt)).all())
        got_since = dict((await s.execute(latest_activity([10, 11, 12, 13], since=now - timedelta(hours=1)))).all())
        got_one = dict((await s.execute(latest_activity([10]))).all())
    assert got == {10: now - timedelta(minutes=1), 11: now - timedelta(hours=3)}, got
    assert got_since == {10: now - timedelta(minutes=1)}, got_since
    assert got_one == {10: now - timedelta(minutes=1)}, got_one


async def case_latest_activity_fallback_accepts_generator_over_50_ids():
    now = datetime(2026, 12, 13, 14, 0, 0)
    eids = list(range(100, 151))
    async with get_session() as s:
        for eid in eids:
            s.add(Employee(id=eid, user_id="u_clk", display_name=f"E{eid}"))
        await s.flush()
        for eid in eids:
            s.add(Action(employee_id=eid, action="POST /api/of/v2/messages", at=now - timedelta(seconds=eid)))

    stmt = latest_activity(eid for eid in eids)
    async with get_session() as s:
        got = dict((await s.execute(stmt)).all())
    assert got == {eid: now - timedelta(seconds=eid) for eid in eids}, len(got)


async def main():
    await case_latest_activity_uses_per_employee_limit1_and_matches()
    await case_latest_activity_fallback_accepts_generator_over_50_ids()
    print("OK test_ndb_clock_activity")


if __name__ == "__main__":
    asyncio.run(main())
