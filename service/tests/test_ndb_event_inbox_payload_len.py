#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import db_retention  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import EventInbox  # noqa: E402


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            for i in range(40):
                s.add(EventInbox(
                    source="ws", event_type="chat_message",
                    payload_json='{"x":"' + ("a" * 500) + '"}',
                    received_at=now - timedelta(minutes=i),
                ))
            await s.commit()

    asyncio.run(go())


_seed()


def case_noop_evict_payloads_runs_one_size_query():
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if "SUM(LENGTH(PAYLOAD_JSON)), 0) FROM EVENT_INBOX" in stmt.upper():
            seen.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        summary = asyncio.run(db_retention.evict_payloads_once(budget_bytes=10_000_000))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert summary["deleted_events"] == 0 and summary["before_bytes"] == summary["after_bytes"]
    assert summary["before_bytes"] > 0
    assert len(seen) == 1, f"no-op evict_payloads ran _payload_bytes {len(seen)} times: {seen}"


def case_evicting_run_still_recomputes_after_bytes():
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if "SUM(LENGTH(PAYLOAD_JSON)), 0) FROM EVENT_INBOX" in stmt.upper():
            seen.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        summary = asyncio.run(db_retention.evict_payloads_once(budget_bytes=2_000, floor_s=0))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert summary["deleted_events"] > 0
    assert summary["after_bytes"] < summary["before_bytes"]
    assert len(seen) == 2, f"evicting run expected 2 size queries, got {len(seen)}"


_harness.run(
    case_noop_evict_payloads_runs_one_size_query,
    case_evicting_run_still_recomputes_after_bytes,
)
