#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import attribution  # noqa: E402
import messages  # noqa: E402
import permission_cache  # noqa: E402
from automations import scrape_chats  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chat, Message  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _capture(coro):
    _sql.clear()
    res = asyncio.run(coro)
    return res, list(_sql)


def case_save_thread_page_skips_unchanged_and_writes_deltas():
    now = datetime.utcnow().replace(microsecond=0)
    fan_id = 950001
    rows = [
        {
            "id": 960000 + i,
            "fromUser": {"id": fan_id if i % 2 else int(AID)},
            "text": f"hello {i}",
            "price": 5.0 if i == 0 else 0,
            "isOpened": False,
            "createdAt": (now - timedelta(minutes=10 - i)).isoformat() + "Z",
        }
        for i in range(5)
    ]

    _, q1 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, rows))
    assert any("INSERT INTO messages" in q for q in q1), q1

    _, q2 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, rows))
    assert len(q2) == 0, f"expected 0 SQL statements on repeat save_thread_page, got {len(q2)}: {q2}"

    paid_rows = [{**rows[0], "isOpened": True}, *rows[1:]]
    _, q3 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, paid_rows))
    assert any("INSERT INTO messages" in q for q in q3), q3

    async def _check_paid():
        async with get_session() as s:
            m = await s.get(Message, (AID, fan_id, 960000))
            assert m is not None and m.is_paid is True, m
    asyncio.run(_check_paid())

    _, q4 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, paid_rows))
    assert len(q4) == 0, f"expected 0 SQL on repeat after update, got {len(q4)}: {q4}"

    permission_cache.invalidate()
    _, q5 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, paid_rows))
    assert not any("BEGIN IMMEDIATE" in q or "INSERT INTO messages" in q for q in q5), (
        f"cold unchanged save_thread_page must not take a write lock: {q5}"
    )
    assert any("SELECT " in q for q in q5), "permission_cache.invalidate must re-check DB"

    _, q6 = _capture(scrape_chats.save_thread_page(AID, fan_id, AID, paid_rows))
    assert len(q6) == 0, f"expected 0 SQL after cold pre-check re-seeded cache: {q6}"


def case_reconcile_chats_skips_unchanged_and_reconciles_after_chat_writes():
    now = datetime.utcnow().replace(microsecond=0)
    of_chats = [
        {
            "withUser": {"id": 951000 + i},
            "unreadMessagesCount": 1 if i == 0 else 0,
            "lastMessage": {
                "id": 970000 + i,
                "fromUser": {"id": 951000 + i},
                "text": f"dm {i}",
                "createdAt": (now - timedelta(minutes=i)).isoformat() + "Z",
            },
        }
        for i in range(4)
    ]

    n1, q1 = _capture(messages.reconcile_chats_from_of(AID, of_chats))
    assert n1 == 4 and any("INSERT INTO chats" in q for q in q1), (n1, q1)

    n2, q2 = _capture(messages.reconcile_chats_from_of(AID, of_chats))
    assert n2 == 4 and len(q2) == 0, f"expected 0 SQL on repeat reconcile_chats_from_of, got {len(q2)}: {q2}"

    changed = [
        {**of_chats[0], "unreadMessagesCount": 0},
        *of_chats[1:],
    ]
    n3, q3 = _capture(messages.reconcile_chats_from_of(AID, changed))
    assert n3 == 4 and any("INSERT INTO chats" in q for q in q3), (n3, q3)

    async def _check_unread(fid: int, want: int):
        async with get_session() as s:
            c = await s.get(Chat, (AID, fid))
            assert c is not None and c.unread_count == want, c
    asyncio.run(_check_unread(951000, 0))

    permission_cache.invalidate()
    n3b, q3b = _capture(messages.reconcile_chats_from_of(AID, changed))
    assert n3b == 4 and not any("BEGIN IMMEDIATE" in q or "INSERT INTO" in q for q in q3b), (
        f"cold unchanged reconcile_chats_from_of must not take a write lock: {q3b}"
    )

    asyncio.run(attribution._advance_chat_preview(
        account_id=AID, fan_id=951000, message_id=970050, body="reply", created_at=now + timedelta(seconds=5),
    ))
    n4, q4 = _capture(messages.reconcile_chats_from_of(AID, of_chats))
    assert n4 == 4 and any("INSERT INTO chats" in q for q in q4), "chat write must invalidate reconciled fingerprint"

    import read_flip
    asyncio.run(read_flip.set_local_unread(AID, fan_id=951000, value=0))
    n5, q5 = _capture(messages.reconcile_chats_from_of(AID, of_chats))
    assert n5 == 4 and any("INSERT INTO chats" in q for q in q5), "set_local_unread must invalidate reconciled fingerprint"


def case_noop_skip_caches_bounded_and_ttl_capped():
    assert hasattr(scrape_chats, "_PAGE_SEEN_TTL_S") and 0 < scrape_chats._PAGE_SEEN_TTL_S <= 120.0
    assert hasattr(scrape_chats, "_PAGE_SEEN_MAX") and scrape_chats._PAGE_SEEN_MAX <= 4096
    assert hasattr(messages, "_RECONCILE_TTL_S") and 0 < messages._RECONCILE_TTL_S <= 120.0
    assert hasattr(messages, "_RECONCILE_MAX") and messages._RECONCILE_MAX <= 4096


_harness.run()
