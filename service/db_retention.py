from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta

import relay_host

log = logging.getLogger("of-relay")


# First pass of a daily sweeper after startup; short enough that a relay restarted twice a day still prunes twice a day.
_EVICT_BOOT_GRACE_S = int(os.environ.get("EVICT_BOOT_GRACE_S", str(5 * 60)))


# Row deletes only: prod is auto_vacuum=NONE, so deleted pages go to the freelist and the file never shrinks (_reclaim_freelist no-ops until INCREMENTAL); reclaiming disk needs an offline VACUUM. 0 disables a table.
_AUTOMATION_RUNS_RETAIN_S = int(os.environ.get("AUTOMATION_RUNS_RETAIN_S", str(14 * 24 * 60 * 60)))
_GROK_CALLS_RETAIN_S = int(os.environ.get("GROK_CALLS_RETAIN_S", str(30 * 24 * 60 * 60)))
_SCHEDULED_JOBS_RETAIN_S = int(os.environ.get("SCHEDULED_JOBS_RETAIN_S", str(7 * 24 * 60 * 60)))
_ACTIONS_RETAIN_S = int(os.environ.get("ACTIONS_RETAIN_S", str(90 * 24 * 60 * 60)))
# Only Full AI Chat's Test rows (mode test); shadow/live rows are never swept here.
_FULL_AI_TEST_RETAIN_S = int(os.environ.get("FULL_AI_TEST_RETAIN_S", str(7 * 24 * 60 * 60)))
# Non-test ledger rows are never deleted (ADR-0034), only their bulky JSON NULLed; never a `sending` row nor the newest row of its (account, fan, mode), which the live loader folds. A tease-priced row keeps `{"chat_tease": {"cents": N}}` (full_ai_test.is_tease, teases_sent_of).
_FULL_AI_JSON_RETAIN_S = int(os.environ.get("FULL_AI_JSON_RETAIN_S", str(90 * 24 * 60 * 60)))
_FULL_AI_JSON_BATCH = int(os.environ.get("FULL_AI_JSON_BATCH", "50"))
_AUDIT_EVICT_BATCH = int(os.environ.get("AUDIT_EVICT_BATCH", "50"))
# Applied rows only (applied_at NULL never matches). Must stay above Fanvue's retry window so a redelivered id still dedupes.
_FANVUE_WEBHOOK_RETAIN_S = int(os.environ.get("FANVUE_WEBHOOK_EVENTS_RETAIN_S", str(7 * 24 * 60 * 60)))
_ERRORS_RETAIN_S = int(os.environ.get("ERRORS_RETAIN_S", str(30 * 24 * 60 * 60)))
_TEASE_KEEP = ("CASE WHEN json_valid({c}) AND json_extract({c}, '$.chat_tease.cents') IS NOT NULL"
               " THEN json_object('chat_tease', json_object('cents', json_extract({c}, '$.chat_tease.cents'))) END")
_FULL_AI_JSON_SELECT = (
    "SELECT d.id FROM ai_decisions d WHERE d.id > :last AND d.mode != 'test' AND d.created_at < :cutoff"
    " AND d.status != 'sending'"
    f" AND (d.jev_json IS NOT NULL OR d.reply_json IS NOT {_TEASE_KEEP.format(c='d.reply_json')})"
    " AND EXISTS (SELECT 1 FROM ai_decisions n WHERE n.account_id = d.account_id AND n.fan_id = d.fan_id"
    " AND n.mode = d.mode AND (n.created_at, n.id) > (d.created_at, d.id))"
    " ORDER BY d.id LIMIT :batch")
_FULL_AI_JSON_NULL = (
    f"UPDATE ai_decisions SET jev_json = NULL, reply_json = {_TEASE_KEEP.format(c='reply_json')} WHERE id IN ("
    f" {_FULL_AI_JSON_SELECT}) RETURNING id")
_AUDIT_EVICT_INTERVAL_S = int(os.environ.get("AUDIT_EVICT_INTERVAL_S", str(24 * 60 * 60)))


async def evict_audit_logs_once() -> dict[str, int]:
    import auth
    import throughput
    from db.engine import get_session
    from db.models import (Action, AiDecision, AppError, AutomationRun, ErrorGroup, FanvueWebhookEvent, GrokCall,
                           LoginSession, ScheduledJob, ThroughputMinute)
    from sqlalchemy import delete as sa_delete, select, text

    now = datetime.utcnow()
    batch = max(1, _AUDIT_EVICT_BATCH)
    plan = [
        (AutomationRun, AutomationRun.id, AutomationRun.started_at, _AUTOMATION_RUNS_RETAIN_S, None, ()),
        (GrokCall, GrokCall.id, GrokCall.called_at, _GROK_CALLS_RETAIN_S, None, ()),
        (ScheduledJob, ScheduledJob.id, ScheduledJob.created_at, _SCHEDULED_JOBS_RETAIN_S,
         ScheduledJob.status.in_(("done", "error")), ()),
        (Action, Action.id, Action.at, _ACTIONS_RETAIN_S, None, ()),
        (AiDecision, AiDecision.id, AiDecision.created_at, _FULL_AI_TEST_RETAIN_S,
         text("ai_decisions.mode = 'test'"), (AiDecision.created_at.desc(), AiDecision.id.desc())),
        (FanvueWebhookEvent, FanvueWebhookEvent.event_id, FanvueWebhookEvent.applied_at,
         _FANVUE_WEBHOOK_RETAIN_S, text("fanvue_webhook_events.applied_at IS NOT NULL"), ()),
        (AppError, AppError.id, AppError.occurred_at, _ERRORS_RETAIN_S, None, ()),
        (ErrorGroup, ErrorGroup.id, ErrorGroup.last_seen, _ERRORS_RETAIN_S, None, ()),
        (ThroughputMinute, ThroughputMinute.id, ThroughputMinute.minute, throughput.retain_s(), None, ()),
        (LoginSession, LoginSession.sid, LoginSession.last_seen_at, auth.SESSION_INACTIVITY_SECONDS,
         LoginSession.revoked_at.is_(None), ()),
    ]
    out: dict[str, int] = {}
    for model, pk, col, retain_s, extra, order_by in plan:
        if retain_s <= 0:
            continue
        cutoff = now - timedelta(seconds=retain_s)
        subq = select(pk).where(col < cutoff)
        if extra is not None:
            subq = subq.where(extra)
        if order_by:
            subq = subq.order_by(*order_by)
        any_stmt = subq.limit(1)
        stmt = sa_delete(model).where(pk.in_(subq.limit(batch)))
        total = 0
        while True:
            async with get_session() as s:
                if (await s.execute(any_stmt)).first() is None:
                    break
                res = await s.execute(stmt)
                await s.commit()
                n = int(res.rowcount or 0)
            total += n
            if n < batch:
                break
            await asyncio.sleep(0)
        out[model.__tablename__] = total
    if _FULL_AI_JSON_RETAIN_S > 0:
        out["ai_decisions_json"] = await _null_full_ai_json(now - timedelta(seconds=_FULL_AI_JSON_RETAIN_S))
    out["login_sessions_revoked"] = await _evict_dead_revoked_logins(batch)
    return out


# The server never checks a cookie's age (max-age is browser-only) and idleness is per principal, so a revoked row may go only once sessions_valid_after kills its cookie: a missing row is recreated as live on touch.
async def _evict_dead_revoked_logins(batch: int) -> int:
    from account_security import MODELS
    from db.engine import get_session
    from db.models import LoginSession
    from session_stamps import session_revoked
    from sqlalchemy import delete, select
    total = 0
    for kind, model in MODELS.items():
        async with get_session() as s:
            rows = (await s.execute(
                select(LoginSession.sid, LoginSession.issued_ms, model.sessions_valid_after)
                .join(model, model.id == LoginSession.principal_id)
                .where(LoginSession.kind == kind, LoginSession.revoked_at.is_not(None),
                       model.sessions_valid_after.is_not(None)))).all()
        sids = [r.sid for r in rows if session_revoked(r.issued_ms, r.sessions_valid_after, False)]
        for i in range(0, len(sids), batch):
            async with get_session() as s:
                await s.execute(delete(LoginSession).where(LoginSession.sid.in_(sids[i:i + batch])))
                await s.commit()
            total += len(sids[i:i + batch])
            await asyncio.sleep(0)
    return total


async def _null_full_ai_json(cutoff: datetime) -> int:
    from db.engine import get_session
    from sqlalchemy import text
    total, batch = 0, max(1, _FULL_AI_JSON_BATCH)
    # SQLAlchemy's SQLite DateTime text, so the bound cutoff compares as the stored column does.
    params = {"cutoff": cutoff.strftime("%Y-%m-%d %H:%M:%S.%f"), "batch": batch, "last": 0}
    any_params = {**params, "batch": 1}
    while True:
        async with get_session() as s:
            any_params["last"] = params["last"]
            if (await s.execute(text(_FULL_AI_JSON_SELECT), any_params)).first() is None:
                return total
            ids = (await s.execute(text(_FULL_AI_JSON_NULL), params)).scalars().all()
            await s.commit()
        total += len(ids)
        if len(ids) < batch:
            return total
        params["last"] = max(ids)
        await asyncio.sleep(0)


async def _audit_retention_sweep() -> None:
    pruned = {k: v for k, v in (await evict_audit_logs_once()).items() if v}
    if pruned:
        log.info("audit-retention evictor pruned %s", pruned)


_AUDIT_EVICT_STAGGER_S = 30 * 60


async def _audit_retention_evictor_loop() -> None:
    await relay_host.periodic(
        "audit-retention evictor", _AUDIT_EVICT_INTERVAL_S, _audit_retention_sweep,
        first_after_s=_EVICT_BOOT_GRACE_S, stagger_s=_AUDIT_EVICT_STAGGER_S,
    )


_DB_OPTIMIZE_INTERVAL_S = 6 * 60 * 60


async def _db_optimize_loop() -> None:
    from db.engine import optimize as _db_optimize
    await relay_host.periodic(
        "sqlite optimize", _DB_OPTIMIZE_INTERVAL_S, _db_optimize,
        stagger_s=_DB_OPTIMIZE_INTERVAL_S,
    )


_WAL_TRIM_INTERVAL_S = 10 * 60


async def _wal_trim() -> None:
    from db.engine import trim_wal
    got = await trim_wal()
    if got is not None:
        log.info("wal-trim: checkpoint(TRUNCATE) -> %s", got)


async def _wal_trim_loop() -> None:
    await relay_host.periodic("wal trim", _WAL_TRIM_INTERVAL_S, _wal_trim, stagger_s=_WAL_TRIM_INTERVAL_S)


# Cap is driven off logical bytes (SUM(LENGTH)), not file size: auto_vacuum is off so the file plateaus. event_inbox only; never touches messages/fans/transactions, nor anything newer than the retention floor.
_PAYLOAD_BUDGET_BYTES = int(os.environ.get("PAYLOAD_BUDGET_BYTES", str(300_000_000)))
_PAYLOAD_RETAIN_FLOOR_S = int(os.environ.get("EVENT_INBOX_RETAIN_FLOOR_S", str(2 * 24 * 60 * 60)))
_PAYLOAD_CAP_INTERVAL_S = int(os.environ.get("PAYLOAD_CAP_INTERVAL_S", str(60 * 60)))
_PAYLOAD_EVICT_BATCH = int(os.environ.get("PAYLOAD_EVICT_BATCH", "100"))
# Unconditional age cap, every tick: the byte budget never fired while event_inbox accreted 360k rows / 421 MB. 0 = budget-only.
_EVENT_INBOX_MAX_AGE_S = int(os.environ.get("EVENT_INBOX_MAX_AGE_S", str(2 * 24 * 60 * 60)))
# OF re-sends old toasts on connect: a pruned claim key would alert that tip again.
_TOAST_CLAIM_KEEP_S = int(os.environ.get("TOAST_CLAIM_KEEP_S", str(14 * 24 * 60 * 60)))
_PRUNABLE = ("received_at < ? AND NOT (event_type = 'toasts' AND provider_event_id IS NOT NULL"
             " AND received_at >= ?)")
# One-time auto_vacuum=INCREMENTAL conversion (heavy full VACUUM): flip on for a single off-peak restart, then unset.
_PAYLOAD_VACUUM_ON_START = os.environ.get("PAYLOAD_VACUUM_ON_START", "0") == "1"
_PAYLOAD_INCR_VACUUM_PAGES = int(os.environ.get("PAYLOAD_INCR_VACUUM_PAGES", "20000"))

# VACUUM/incremental_vacuum are whole-DB write locks: never two at once, never overlapping an eviction pass.
_payload_vacuum_lock = asyncio.Lock()


# Fixed-width string SQLAlchemy stores DateTime in, so a raw `received_at < ?` sorts chronologically.
def _floor_cutoff_str(floor_s: int) -> str:
    return (datetime.utcnow() - timedelta(seconds=floor_s)).strftime("%Y-%m-%d %H:%M:%S.%f")


async def _payload_bytes(conn) -> int:
    return int((await conn.exec_driver_sql(
        "SELECT COALESCE(SUM(LENGTH(payload_json)), 0) FROM event_inbox"
    )).scalar() or 0)


async def evict_payloads_once(
    *,
    budget_bytes: int | None = None,
    floor_s: int | None = None,
    batch: int | None = None,
) -> dict[str, int]:
    from db.engine import engine, _is_sqlite
    budget = _PAYLOAD_BUDGET_BYTES if budget_bytes is None else budget_bytes
    floor = _PAYLOAD_RETAIN_FLOOR_S if floor_s is None else floor_s
    bsize = _PAYLOAD_EVICT_BATCH if batch is None else batch
    if not _is_sqlite:
        return {"skipped": 1}

    cutoff, keep = _floor_cutoff_str(floor), _floor_cutoff_str(_TOAST_CLAIM_KEEP_S)
    deleted_events = freed = 0

    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        before = await _payload_bytes(conn)
        over = before - budget

        for claim_keys_until in (keep, cutoff):
            while freed < over:
                row = (await conn.exec_driver_sql(
                    "SELECT COALESCE(SUM(LENGTH(payload_json)), 0), COUNT(*) FROM "
                    "(SELECT payload_json FROM event_inbox "
                    f" WHERE {_PRUNABLE} ORDER BY received_at ASC LIMIT ?)",
                    (cutoff, claim_keys_until, bsize),
                )).first()
                nbytes, cnt = int(row[0] or 0), int(row[1] or 0)
                if cnt == 0:
                    break
                await conn.exec_driver_sql(
                    "DELETE FROM event_inbox WHERE rowid IN "
                    f"(SELECT rowid FROM event_inbox WHERE {_PRUNABLE} "
                    " ORDER BY received_at ASC LIMIT ?)",
                    (cutoff, claim_keys_until, bsize),
                )
                deleted_events += cnt
                freed += nbytes
                await asyncio.sleep(0)

        after = await _payload_bytes(conn) if deleted_events else before

    summary = {
        "before_bytes": before,
        "after_bytes": after,
        "budget_bytes": budget,
        "freed_bytes": freed,
        "deleted_events": deleted_events,
        "floor_bound": int(after > budget),
    }
    return summary


async def prune_event_inbox_once(
    *,
    max_age_s: int | None = None,
    batch: int | None = None,
) -> dict[str, int]:
    from db.engine import engine, _is_sqlite
    age = _EVENT_INBOX_MAX_AGE_S if max_age_s is None else max_age_s
    bsize = _PAYLOAD_EVICT_BATCH if batch is None else batch
    if not _is_sqlite or age <= 0:
        return {"deleted_events": 0, "skipped": int(age <= 0)}

    cutoff, keep = _floor_cutoff_str(age), _floor_cutoff_str(_TOAST_CLAIM_KEEP_S)
    deleted = 0
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        while True:
            if (await conn.exec_driver_sql(
                f"SELECT 1 FROM event_inbox WHERE {_PRUNABLE} ORDER BY received_at ASC LIMIT 1",
                (cutoff, keep),
            )).first() is None:
                break
            res = await conn.exec_driver_sql(
                "DELETE FROM event_inbox WHERE rowid IN "
                f"(SELECT rowid FROM event_inbox WHERE {_PRUNABLE} "
                " ORDER BY received_at ASC LIMIT ?)",
                (cutoff, keep, bsize),
            )
            n = int(res.rowcount or 0)
            deleted += n
            if n < bsize:
                break
            # Yield between batches so the pump's writes get the lock.
            await asyncio.sleep(0)
    return {"deleted_events": deleted, "cutoff": cutoff}


async def _maybe_convert_to_incremental_autovacuum() -> None:
    from db.engine import engine, _is_sqlite
    if not _is_sqlite or not _PAYLOAD_VACUUM_ON_START:
        return
    async with _payload_vacuum_lock:
        try:
            async with engine.connect() as conn:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
                mode = (await conn.exec_driver_sql("PRAGMA auto_vacuum")).scalar()
                if int(mode or 0) == 2:
                    log.info("payload-cap: auto_vacuum already INCREMENTAL")
                    return
                log.warning("payload-cap: converting auto_vacuum→INCREMENTAL via full VACUUM "
                            "(heavy, whole-DB lock) — this runs once")
                await conn.exec_driver_sql("PRAGMA auto_vacuum=INCREMENTAL")
                await conn.exec_driver_sql("VACUUM")
                mode2 = (await conn.exec_driver_sql("PRAGMA auto_vacuum")).scalar()
                log.warning("payload-cap: auto_vacuum now=%s (2=INCREMENTAL)", mode2)
        except Exception:
            log.warning("payload-cap: auto_vacuum conversion failed", exc_info=True)


async def _reclaim_freelist() -> None:
    from db.engine import engine, _is_sqlite
    if not _is_sqlite:
        return
    async with _payload_vacuum_lock:
        try:
            async with engine.connect() as conn:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
                if int((await conn.exec_driver_sql("PRAGMA auto_vacuum")).scalar() or 0) != 2:
                    return
                free0 = int((await conn.exec_driver_sql("PRAGMA freelist_count")).scalar() or 0)
                if free0 <= 0:
                    return
                await conn.exec_driver_sql(f"PRAGMA incremental_vacuum({_PAYLOAD_INCR_VACUUM_PAGES})")
                free1 = int((await conn.exec_driver_sql("PRAGMA freelist_count")).scalar() or 0)
                if free0 != free1:
                    log.info("payload-cap: reclaimed %d freelist pages (%d→%d)",
                             free0 - free1, free0, free1)
        except Exception:
            log.warning("payload-cap: incremental_vacuum failed", exc_info=True)


async def _payload_size_cap_sweep() -> None:
    pruned = await prune_event_inbox_once()
    if pruned.get("deleted_events"):
        log.info("event-inbox prune: deleted %d rows older than %ds",
                 pruned["deleted_events"], _EVENT_INBOX_MAX_AGE_S)
    summary = await evict_payloads_once()
    if summary.get("freed_bytes"):
        log.info(
            "payload-cap: %d→%d MB (budget %d MB) — deleted %d events%s",
            summary["before_bytes"] // 1_000_000,
            summary["after_bytes"] // 1_000_000,
            summary["budget_bytes"] // 1_000_000,
            summary["deleted_events"],
            " (floor-bound)" if summary.get("floor_bound") else "",
        )
    await _reclaim_freelist()


async def _payload_size_cap_loop() -> None:
    await _maybe_convert_to_incremental_autovacuum()
    await relay_host.periodic(
        "payload-cap", _PAYLOAD_CAP_INTERVAL_S, _payload_size_cap_sweep,
        stagger_s=_PAYLOAD_CAP_INTERVAL_S,
    )
