import _harness
_harness.bootstrap()

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import event

import db_retention
from db.engine import engine, get_session
from db.models import Account, EventInbox, GrokCall

_harness.make_client()


def case_retention_deletes_use_small_batches():
    assert db_retention._AUDIT_EVICT_BATCH <= 50, db_retention._AUDIT_EVICT_BATCH
    assert db_retention._FULL_AI_JSON_BATCH <= 50, db_retention._FULL_AI_JSON_BATCH
    assert db_retention._PAYLOAD_EVICT_BATCH <= 100, db_retention._PAYLOAD_EVICT_BATCH

    old_grok = datetime.utcnow() - timedelta(days=60)
    old_ev = datetime.utcnow() - timedelta(days=10)

    async def _seed():
        async with get_session() as s:
            s.add(Account(id="acct_ndb_batch", nickname="Batch"))
            await s.flush()
            s.add_all([
                GrokCall(purpose="ndb_batch", model="m", endpoint="/chat", prompt_json="{}", called_at=old_grok)
                for _ in range(120)
            ])
            s.add_all([
                EventInbox(
                    account_id="acct_ndb_batch", source="ws", event_type="messages",
                    payload_json='{"x": 1}', received_at=old_ev,
                )
                for _ in range(230)
            ])

    asyncio.run(_seed())

    grok_dels = 0
    ev_dels = 0

    def _before(_conn, _cur, stmt, *_a):
        nonlocal grok_dels, ev_dels
        s = " ".join(stmt.split())
        if s.startswith("DELETE FROM grok_calls"):
            grok_dels += 1
        elif s.startswith("DELETE FROM event_inbox"):
            ev_dels += 1

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res_audit = asyncio.run(db_retention.evict_audit_logs_once())
        res_ev = asyncio.run(db_retention.prune_event_inbox_once())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)

    assert res_audit["grok_calls"] == 120 and grok_dels >= 3, (res_audit, grok_dels)
    assert res_ev["deleted_events"] == 230 and ev_dels >= 3, (res_ev, ev_dels)


def case_full_ai_json_null_batches_seek_past_last_id():
    import sqlite3

    sql = db_retention._FULL_AI_JSON_NULL
    params = {"cutoff": "2099-01-01", "batch": 50, "last": 100}
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        c.close()
    assert any("SEARCH d USING INTEGER PRIMARY KEY (rowid>?)" in p for p in plan), plan


if __name__ == "__main__":
    _harness.run(case_retention_deletes_use_small_batches, case_full_ai_json_null_batches_seek_past_last_id)
