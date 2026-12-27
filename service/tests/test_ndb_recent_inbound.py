#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio
import sqlite3
from datetime import datetime, timedelta

from sqlalchemy import event, insert

import audiences
import owed_chats
from db.engine import engine, get_session, init_db, optimize
from db.models import Account, Chat, Message

ACCT = "ndb2_recent"
BLASTED, WROTE, HISTORY = 1500, 40, 20


async def _fill() -> None:
    await init_db()
    now = datetime.utcnow()
    msgs, chats = [], []
    for i in range(BLASTED + WROTE):
        who = {"account_id": ACCT, "fan_id": i + 1}
        for h in range(HISTORY):
            msgs.append({**who, "message_id": h + 1, "direction": "in" if h % 2 else "out",
                         "created_at": now - timedelta(days=30 + h)})
        at = now - timedelta(hours=30 if i % 2 else 1, seconds=i)
        msgs.append({**who, "message_id": 1000 + i, "direction": "in" if i >= BLASTED else "out", "created_at": at})
        chats.append({**who, "last_message_id": 1000 + i, "last_message_at": at, "unread_count": 0})
    async with get_session() as s:
        s.add(Account(id=ACCT, nickname="NDB2"))
        await s.flush()
        await s.execute(insert(Message), msgs)
        await s.execute(insert(Chat), chats)
        await s.commit()
    await optimize()


def _steps(call):
    seen: list[tuple[str, tuple]] = []

    def grab(_c, _cur, sql, params, _ctx, _many):
        if "messages" in sql:
            seen.append((sql, params))

    event.listen(engine.sync_engine, "before_cursor_execute", grab)
    try:
        got = asyncio.run(call())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", grab)
    assert len(seen) == 1, seen
    steps = 0

    def tick():
        nonlocal steps
        steps += 100

    c = sqlite3.connect(str(_harness.DB_PATH))
    c.set_progress_handler(tick, 100)
    c.execute(*seen[0]).fetchall()
    c.set_progress_handler(None, 0)
    plan = " | ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + seen[0][0], seen[0][1]))
    c.close()
    print(call.__name__, steps, "VM steps")
    return got, steps, plan


async def owed():
    return await owed_chats.owed_counts(ACCT)


async def recent_fans():
    return await audiences.recent_chat_fan_ids(
        ACCT, hours=6, direction="out", exclude_bots=False, exclude_blacklisted=False)


async def recent_either_way():
    return await audiences.recent_chat_fan_ids(ACCT, hours=6, exclude_bots=False, exclude_blacklisted=False)


async def recent_fans_90_days():
    return await audiences.recent_chat_fan_ids(
        ACCT, hours=2160, direction="out", exclude_bots=False, exclude_blacklisted=False)


def case_owed_count_reads_only_fans_who_wrote() -> None:
    (n, by_group), steps, plan = _steps(owed)
    assert n == WROTE and by_group == {}, (n, by_group)
    assert "COVERING INDEX ix_messages_dir_created_fan" in plan, plan
    assert steps < 40_000, steps


def case_recent_fans_reads_only_the_window() -> None:
    got, steps, plan = _steps(recent_fans)
    assert got == list(range(1, BLASTED, 2)), got[:5]
    assert "COVERING INDEX ix_messages_dir_created_fan" in plan, plan
    assert steps < 40_000, steps


def case_either_way_reads_only_the_window() -> None:
    got, steps, plan = _steps(recent_either_way)
    assert set(got) == {i + 1 for i in range(0, BLASTED + WROTE, 2)}, len(got)
    assert "COVERING INDEX ix_messages_dir_created_fan" in plan, plan
    assert steps < 40_000, steps


def case_long_window_walks_the_chat_index() -> None:
    got, _steps_, plan = _steps(recent_fans_90_days)
    assert set(got) == set(range(1, BLASTED + WROTE + 1)), len(got)
    assert "COVERING INDEX ix_messages_chat_seq" in plan, plan


def main() -> int:
    asyncio.run(_fill())
    for case in (case_owed_count_reads_only_fans_who_wrote, case_recent_fans_reads_only_the_window,
                 case_either_way_reads_only_the_window, case_long_window_walks_the_chat_index):
        case()
        print(f"[ok] {case.__name__}")
    print("all cases passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
