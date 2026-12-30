#!/usr/bin/env python3
import _harness

_harness.bootstrap()

from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import event, func, select  # noqa: E402

import db_retention  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, Action, AiDecision, AutomationRun, EventInbox, GrokCall, ScheduledJob,
)

ACCT = "acct_nsq3_ret"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _dml_counter():
    writes: list[tuple[str, int]] = []

    def _after(_conn, cursor, statement, _params, _ctx, _many):
        head = statement.lstrip().upper()
        if head.startswith(("DELETE ", "UPDATE ", "INSERT ")):
            rc = int(cursor.rowcount) if cursor.rowcount is not None else -1
            writes.append((" ".join(statement.split())[:100], rc))

    return writes, _after


async def _clear_and_seed_fresh() -> None:
    fresh = _now() - timedelta(minutes=5)
    async with get_session() as s:
        for M in (AiDecision, AutomationRun, GrokCall, ScheduledJob, Action, EventInbox, Account):
            await s.execute(M.__table__.delete())
        s.add(Account(id=ACCT, nickname="NSQ3"))
        await s.flush()
        s.add(AutomationRun(account_id=ACCT, kind="gen_info", started_at=fresh, status="ok"))
        s.add(GrokCall(purpose="gen_info", model="m", endpoint="/chat", prompt_json="{}", called_at=fresh))
        s.add(ScheduledJob(account_id=ACCT, kind="x", payload_json="{}", run_at=fresh, status="done", created_at=fresh))
        s.add(Action(account_id=ACCT, action="send", at=fresh))
        s.add(AiDecision(
            account_id=ACCT, fan_id=1, mode="live", trigger_kind="inbound", trigger_key="fresh_1",
            route="chat", heat=1, route_row="otherwise", question_version="v", status="sent",
            jev_json='{"a":1}', reply_json='{"parts":["hi"]}', created_at=fresh, updated_at=fresh,
        ))
        s.add(EventInbox(account_id=ACCT, source="ws", event_type="messages", payload_json="{}", received_at=fresh))
        await s.commit()


async def case_idle_retention_sweep_takes_zero_empty_write_locks():
    await _clear_and_seed_fresh()
    writes, cb = _dml_counter()
    event.listen(engine.sync_engine, "after_cursor_execute", cb)
    try:
        audit_res = await db_retention.evict_audit_logs_once()
        ev_res = await db_retention.prune_event_inbox_once()
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", cb)

    assert all(v == 0 for v in audit_res.values()), audit_res
    assert ev_res["deleted_events"] == 0, ev_res
    assert len(writes) == 0, f"expected 0 writes on fresh DB, got {len(writes)}: {writes}"


async def case_exact_batch_multiple_has_no_trailing_empty_write_lock():
    await _clear_and_seed_fresh()
    now = _now()
    old_95 = now - timedelta(days=95)
    old_40 = now - timedelta(days=40)
    old_10 = now - timedelta(days=10)
    fresh = now - timedelta(minutes=2)
    async with get_session() as s:
        s.add_all([
            GrokCall(purpose="nsq3", model="m", endpoint="/chat", prompt_json="{}", called_at=old_40)
            for _ in range(4)
        ])
        s.add_all([
            EventInbox(account_id=ACCT, source="ws", event_type="messages", payload_json="{}", received_at=old_10)
            for _ in range(4)
        ])
        for i in range(2):
            s.add(AiDecision(
                account_id=ACCT, fan_id=50 + i, mode="live", trigger_kind="inbound", trigger_key=f"old_{i}",
                route="chat", heat=1, route_row="otherwise", question_version="v", status="sent",
                jev_json='{"a":1}', reply_json='{"parts":["hi"]}', created_at=old_95, updated_at=old_95,
            ))
            s.add(AiDecision(
                account_id=ACCT, fan_id=50 + i, mode="live", trigger_kind="inbound", trigger_key=f"new_{i}",
                route="chat", heat=1, route_row="otherwise", question_version="v", status="sent",
                jev_json='{"a":2}', reply_json='{"parts":["yo"]}', created_at=fresh, updated_at=fresh,
            ))
        await s.commit()

    prev_audit, prev_json = db_retention._AUDIT_EVICT_BATCH, db_retention._FULL_AI_JSON_BATCH
    db_retention._AUDIT_EVICT_BATCH = 2
    db_retention._FULL_AI_JSON_BATCH = 2
    writes, cb = _dml_counter()
    event.listen(engine.sync_engine, "after_cursor_execute", cb)
    try:
        audit_res = await db_retention.evict_audit_logs_once()
        ev_res = await db_retention.prune_event_inbox_once(batch=2)
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", cb)
        db_retention._AUDIT_EVICT_BATCH = prev_audit
        db_retention._FULL_AI_JSON_BATCH = prev_json

    assert audit_res["grok_calls"] == 4, audit_res
    assert audit_res["ai_decisions_json"] == 2, audit_res
    assert ev_res["deleted_events"] == 4, ev_res
    assert len(writes) == 5, f"expected 5 real writes (0 empty locks), got {len(writes)}: {writes}"
    assert all(rc != 0 for _, rc in writes), writes
    async with get_session() as s:
        kept_grok = (await s.execute(select(func.count()).select_from(GrokCall))).scalar_one()
        kept_ev = (await s.execute(select(func.count()).select_from(EventInbox))).scalar_one()
    assert kept_grok == 1 and kept_ev == 1, (kept_grok, kept_ev)


_harness.run()
