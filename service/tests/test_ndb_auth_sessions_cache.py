import _harness
_harness.bootstrap()

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import event

import login_sessions
import read_cache
from db.engine import engine, get_session
from db.models import LoginSession

_PID = uuid.uuid4().hex


def _seed():
    async def _go():
        base = datetime(2026, 12, 10, 12, 0, 0)
        async with get_session() as s:
            s.add_all([
                LoginSession(
                    sid=f"sid-{i}",
                    kind="user",
                    principal_id=_PID,
                    issued_ms=int((base + timedelta(minutes=i)).replace(tzinfo=timezone.utc).timestamp() * 1000),
                    created_at=base + timedelta(minutes=i),
                    last_seen_at=base + timedelta(minutes=i),
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0 Safari/537.36",
                    country="US",
                )
                for i in range(40)
            ])
    asyncio.run(_go())


def _capture(coro_fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, *_a):
        sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = asyncio.run(coro_fn())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_listed_pushes_valid_after_into_sql_and_caches_in_read_cache():
    read_cache.invalidate_all()
    valid_after = datetime(2026, 12, 10, 12, 30, 0)
    cur_ms = int(datetime(2026, 12, 10, 12, 39, 0, tzinfo=timezone.utc).timestamp() * 1000)

    async def _call():
        async with get_session() as s:
            return await login_sessions.listed(s, "user", _PID, valid_after, cur_ms)

    r1, sql1 = _capture(_call)
    assert len(r1) == 10 and r1[0]["current"] is True and not r1[1]["current"], r1[:2]
    ls_sqls1 = [q for q in sql1 if "FROM login_sessions" in q]
    assert len(ls_sqls1) == 1 and "issued_ms >=" in ls_sqls1[0], ls_sqls1

    r2, sql2 = _capture(_call)
    assert r2 == r1
    ls_sqls2 = [q for q in sql2 if "FROM login_sessions" in q]
    assert not ls_sqls2, f"expected 0 login_sessions SELECTs on warm hit, got {ls_sqls2}"


if __name__ == "__main__":
    _seed()
    _harness.run(case_listed_pushes_valid_after_into_sql_and_caches_in_read_cache)
