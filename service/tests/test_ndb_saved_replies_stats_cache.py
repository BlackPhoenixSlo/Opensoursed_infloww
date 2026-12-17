import _harness
_harness.bootstrap()

import asyncio
from datetime import datetime

from sqlalchemy import event

import read_cache
import script_links
from db.engine import engine, get_session
from db.models import Account, Message, SavedReply

_AID = "ndb_sr_stats_acct"


def _seed():
    async def _go():
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Account(id=_AID, nickname="SR Stats"))
            s.add(SavedReply(
                account_id=_AID, title="Intro", text="hey", sent_count=7,
                created_at=now, updated_at=now,
            ))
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


def case_script_stats_caches_in_read_cache_and_invalidates_on_write():
    read_cache.invalidate_all()
    r1, sql1 = _capture(lambda: script_links.script_stats(_AID))
    assert len(r1) == 1 and r1[0]["sends"] == 7, r1
    assert any("FROM saved_replies" in q for q in sql1), sql1

    r2, sql2 = _capture(lambda: script_links.script_stats(_AID))
    assert r2 == r1
    assert not [q for q in sql2 if q.upper().startswith("SELECT")], sql2

    async def _send_msg():
        async with get_session() as s:
            s.add(Message(
                account_id=_AID, fan_id=501, message_id=9101, direction="out",
                body="plain reply", created_at=datetime.utcnow(),
            ))

    asyncio.run(_send_msg())
    r_msg, sql_msg = _capture(lambda: script_links.script_stats(_AID))
    assert r_msg == r1
    assert not any("FROM saved_replies" in q for q in sql_msg), sql_msg
    assert not any("FROM transactions AS ws" in q for q in sql_msg), sql_msg

    async def _bump():
        async with get_session() as s:
            row = await s.get(SavedReply, r1[0]["id"])
            row.sent_count = 8

    asyncio.run(_bump())
    r3, sql3 = _capture(lambda: script_links.script_stats(_AID))
    assert r3[0]["sends"] == 8 and any("FROM saved_replies" in q for q in sql3), (r3, sql3)


if __name__ == "__main__":
    _seed()
    _harness.run(case_script_stats_caches_in_read_cache_and_invalidates_on_write)
