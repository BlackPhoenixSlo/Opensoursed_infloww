from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import sub_cohort
from jsonsafe import dump_capped
from . import account_purge
from .engine import get_session
from .models import (
    Account,
    EventInbox,
    UserAccount,
)

log = logging.getLogger("of-relay.db")
_logged_unregistered_creators: set[str] = set()



async def ensure_user_account_link(user_id: str, account_id: str) -> None:
    # Caller must sync the registry into SQL first: accounts is the parent (FK on), so linking earlier raises.
    async with account_purge.write_guard(account_id, require_registered=False), get_session() as s:
        if await s.get(UserAccount, (user_id, account_id)) is not None:
            return
        s.add(UserAccount(user_id=user_id, account_id=account_id))
        # lazy: events imports this module
        import events
        events.on_commit(s, "assignment_changed", agency=user_id)



def _values(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{
        "account_id": r["account_id"],
        "source": r["source"],
        "provider_event_id": r["provider_event_id"],
        "event_type": r["event_type"],
        "payload_json": dump_capped(r["payload"]),
    } for r in rows]


async def insert_events(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    from db import of_writer
    await of_writer.write(_insert_events_on, _values(rows))


async def claim_events(rows: list[dict[str, Any]]) -> set[str] | None:
    from db import of_writer
    return await of_writer.write(_claim_events_on, _values(rows))


def _insert_inbox():
    return sqlite_insert(EventInbox).on_conflict_do_nothing(
        index_elements=["source", "provider_event_id"],
        # index_where must name the partial index's WHERE, or SQLite rejects the ON CONFLICT.
        index_where=EventInbox.provider_event_id.isnot(None),
    )


async def _writable(s, account_ids: set) -> set:
    blocked = set()
    for aid in sorted(account_ids):
        try:
            account_purge.check_registered(aid)
        except account_purge.AccountWriteConflict:
            blocked.add(aid)
    newly_blocked = blocked - _logged_unregistered_creators
    if newly_blocked:
        _logged_unregistered_creators.update(newly_blocked)
        log.warning("Dropping inbox events for unavailable Creators: %s", ", ".join(sorted(newly_blocked)))
    if writable := sorted(account_ids - blocked):
        import read_cache
        tables = ("accounts",)
        missing = [a for a in writable if not read_cache.get(tables, ("account_row_known", a), s=s, mutation_only=True)[0]]
        if missing:
            st = read_cache.stamp(tables, mutation_only=True)
            res = await s.execute(
                sqlite_insert(Account)
                .values([{"id": a, "is_active_default": False} for a in missing])
                .on_conflict_do_nothing(index_elements=["id"])
            )
            if res.rowcount == 0:
                for a in missing:
                    read_cache.store(tables, ("account_row_known", a), True, st, mutation_only=True)
    return blocked


async def _insert_events_on(s, items: list) -> list:
    blocked = await _writable(s, {row["account_id"] for values in items for row in values if row["account_id"] is not None})
    for values in items:
        values = [row for row in values if row["account_id"] not in blocked]
        if values:
            await s.execute(_insert_inbox(), values)
            if cohort := sub_cohort.inbox_rows(values):
                await s.execute(sub_cohort.insert(cohort))
    return [None] * len(items)


async def _claim_events_on(s, items: list) -> list:
    out = []
    for values in items:
        if await _writable(s, {row["account_id"] for row in values if row["account_id"] is not None}):
            out.append(None)
            continue
        res = await s.execute(_insert_inbox().values(values).returning(EventInbox.provider_event_id))
        out.append(set(res.scalars()))
    return out


async def mark_event_processed(
    event_id: int, *, status: str = "ok", error: str | None = None,
) -> None:
    try:
        async with get_session() as s:
            await s.execute(
                update(EventInbox)
                .where(EventInbox.id == event_id)
                .values(
                    processed_at=datetime.utcnow(),
                    processed_status=status,
                    processed_error=error,
                )
            )
    except Exception:
        log.exception("mark_event_processed failed (id=%s)", event_id)







_SYNC_LOCK = threading.Lock()


async def sync_from_disk() -> dict[str, int]:
    import asyncio
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as SyncSession

    from .engine import DATABASE_URL
    from .import_legacy import import_proxies, import_accounts_and_sessions

    def _run() -> dict[str, int]:
        sync_url = DATABASE_URL.replace("+aiosqlite", "").replace("+asyncpg", "")
        eng = create_engine(sync_url)
        try:
            with _SYNC_LOCK, SyncSession(eng) as s:
                # Serialize the disk snapshot with purge before the importer reads any Creator directory.
                s.connection().exec_driver_sql("BEGIN IMMEDIATE")
                proxies_n = import_proxies(s, dry_run=False)
                accounts_n, sessions_n = import_accounts_and_sessions(s, dry_run=False)
                s.commit()
                return {"proxies": proxies_n, "accounts": accounts_n, "sessions": sessions_n}
        finally:
            eng.dispose()

    try:
        return await asyncio.get_running_loop().run_in_executor(None, _run)
    except Exception:
        log.exception("sync_from_disk failed")
        return {"proxies": -1, "accounts": -1, "sessions": -1}
