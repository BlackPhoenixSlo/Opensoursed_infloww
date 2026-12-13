import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

_tmp = tempfile.mkdtemp(prefix="ndb_ret_ix_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import db_retention  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Account, EventInbox, ScheduledJob  # noqa: E402


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def case_retention_plans_and_eviction():
    await init_db()
    aid = "acc_ndb_ret"
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        await s.flush()
        for i in range(120):
            s.add(ScheduledJob(
                account_id=aid, kind="send_followup", payload_json="{}",
                run_at=now - timedelta(days=1 if i < 100 else 15),
                status="done",
                created_at=now - timedelta(days=1 if i < 100 else 15),
            ))
        for i in range(120):
            s.add(EventInbox(
                account_id=aid, source="ws", event_type="messages",
                payload_json='{"x":1}',
                received_at=now - timedelta(hours=6 if i < 100 else 72),
            ))

    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()

    cutoff_s = (now - timedelta(days=7)).isoformat(sep=" ")
    ev_cutoff_s = (now - timedelta(days=2)).isoformat(sep=" ")
    toast_s = (now - timedelta(days=14)).isoformat(sep=" ")

    p_jobs = _plan(
        "SELECT id FROM scheduled_jobs WHERE created_at < ? AND status IN ('done', 'error')",
        (cutoff_s,),
    )
    assert any("COVERING INDEX ix_jobs_status_created" in x for x in p_jobs), p_jobs

    p_ev = _plan(
        f"SELECT rowid FROM event_inbox WHERE {db_retention._PRUNABLE} ORDER BY received_at ASC LIMIT 2000",
        (ev_cutoff_s, toast_s),
    )
    assert any("COVERING INDEX ix_event_inbox_received" in x for x in p_ev), p_ev
    assert not any("TEMP B-TREE" in x for x in p_ev), p_ev

    res_audit = await db_retention.evict_audit_logs_once()
    assert res_audit["scheduled_jobs"] == 20, res_audit
    res_ev = await db_retention.prune_event_inbox_once()
    assert res_ev["deleted_events"] == 20, res_ev


async def main():
    await case_retention_plans_and_eviction()
    print("OK test_ndb_retention_indexes")


if __name__ == "__main__":
    asyncio.run(main())
