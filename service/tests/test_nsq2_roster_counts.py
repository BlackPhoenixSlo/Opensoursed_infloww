#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi import Response  # noqa: E402
from sqlalchemy import event as sa_event, update  # noqa: E402
import server  # noqa: E402, F401
import accounts_admin_api as aa  # noqa: E402
import auth  # noqa: E402
import owed_chats  # noqa: E402
import relay_cache  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, AutomationRule, Chat, Fan, Message  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

AIDS = [f"nsq2_side_{i}" for i in range(1, 7)]
ME = 999
_sql: list[tuple[str, tuple]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _tracked(coro):
    _sql.clear()
    out = asyncio.run(coro)
    return out, list(_sql)


def _write(*stmts):
    async def go():
        async with get_session() as s:
            for st in stmts:
                await s.execute(st)
    asyncio.run(go())


def _add(*rows):
    async def go():
        async with get_session() as s:
            for row in rows:
                s.add(row)
                await s.flush()
    asyncio.run(go())


def _waiting(aid: str, fid: int, at: datetime) -> list:
    return [Fan(account_id=aid, fan_id=fid),
            Message(account_id=aid, fan_id=fid, message_id=fid * 10, direction="in", body="hi", created_at=at),
            Chat(account_id=aid, fan_id=fid, last_message_id=fid * 10, last_message_at=at, unread_count=0)]


def _ai_reply(aid: str, fid: int, at: datetime) -> Message:
    return Message(account_id=aid, fan_id=fid, message_id=fid * 10 + 1, direction="out", body="yo",
                   automation_kind="full_ai_chat", created_at=at)


def _seed() -> None:
    now = datetime.utcnow()
    for i, aid in enumerate(AIDS, start=1):
        _add(Account(id=aid, nickname=aid), *(row for f in range(1, i + 1) for row in _waiting(aid, f, now)))
    _add(AutomationRule(account_id=AIDS[0], name="ai", kind="full_ai_chat", trigger_json="{}", steps_json="[]", is_enabled=True),
         _ai_reply(AIDS[1], 90, now))


def _hold_windows() -> None:
    for aid in AIDS:
        relay_cache.put("list_chats", aid, WINDOW_KEY, {"list": [], "fetched_at": 1_700_000_000_000}, 600.0)


async def _roster() -> dict:
    aa._owed_memo.clear()
    return await aa.admin_accounts_roster_counts(Response())


def _roster_poll():
    _hold_windows()
    real = aa._load_client
    aa._load_client = lambda aid: SimpleNamespace(user_id=ME)
    tok = auth._request_user.set(auth.AuthedUser("u-side", "side", frozenset(AIDS)))
    try:
        out, seen = _tracked(_roster())
    finally:
        aa._load_client = real
        auth._request_user.reset(tok)
    owe = {a: c["owe_reply"] for a, c in out["counts"].items()}
    own = [q for q, _ in seen if " AS in_at" in q or "full_ai_chat" in q or "automation_rules" in q]
    return owe, out["full_ai"], own


def case_roster_poll_counts_all_creators_in_one_statement_and_an_idle_poll_in_none():
    want = {a: i for i, a in enumerate(AIDS, start=1)}
    owe, full_ai, own = _roster_poll()
    assert (owe, full_ai) == (want, sorted(AIDS[:2])), (owe, full_ai)
    assert len(own) == 2, own
    owe, full_ai, own = _roster_poll()
    assert (owe, full_ai, own) == (want, sorted(AIDS[:2]), []), (owe, full_ai, own)


def case_roster_poll_sees_every_write_at_once():
    want = {a: i for i, a in enumerate(AIDS, start=1)}
    _roster_poll()
    now = datetime.utcnow()
    _add(*_waiting(AIDS[0], 50, now))
    assert _roster_poll()[0] == {**want, AIDS[0]: 2}
    _add(Message(account_id=AIDS[0], fan_id=50, message_id=501, direction="out", body="late", created_at=now))
    assert _roster_poll()[0] == want
    _write(update(Fan).where(Fan.account_id == AIDS[2], Fan.fan_id == 1).values(is_muted=True))
    assert _roster_poll()[0] == {**want, AIDS[2]: 2}
    _write(update(Fan).where(Fan.account_id == AIDS[2], Fan.fan_id == 1).values(is_muted=False))
    _write(update(Chat).where(Chat.account_id == AIDS[3], Chat.fan_id == 1).values(unread_count=3))
    assert _roster_poll()[0] == {**want, AIDS[3]: 3}
    _write(update(Chat).where(Chat.account_id == AIDS[3], Chat.fan_id == 1).values(unread_count=0))
    _write(update(AutomationRule).values(is_enabled=False))
    assert _roster_poll()[:2] == (want, [AIDS[1]])
    _add(*_waiting(AIDS[4], 60, now - timedelta(days=30)), _ai_reply(AIDS[4], 60, now))
    assert _roster_poll()[1] == [AIDS[1], AIDS[4]]
    _write(update(Message).where(Message.account_id == AIDS[4], Message.fan_id == 60).values(is_unsent=True))
    assert _roster_poll()[1] == [AIDS[1]]
    _write(update(AutomationRule).values(is_enabled=True))
    assert _roster_poll()[1] == sorted(AIDS[:2])


def case_a_held_count_ends_when_its_oldest_chat_leaves_the_window():
    aid = "nsq2_side_edge"
    _add(Account(id=aid, nickname=aid), *_waiting(aid, 1, datetime.utcnow() - timedelta(days=7) + timedelta(seconds=2)),
         _ai_reply(aid, 2, datetime.utcnow() - timedelta(hours=24) + timedelta(seconds=2)))

    async def go():
        first = await owed_chats.owed_counts(aid), await aa._full_ai_active_ids([aid])
        await asyncio.sleep(2.2)
        return first, (await owed_chats.owed_counts(aid), await aa._full_ai_active_ids([aid]))
    first, later = asyncio.run(go())
    assert first == ((1, {}), [aid]) and later == ((0, {}), []), (first, later)


def case_the_batched_count_keeps_the_per_creator_index():
    import read_cache
    read_cache.invalidate_all()
    _, seen = _tracked(owed_chats.owed_counts_many(dict.fromkeys(AIDS)))
    assert len(seen) == 1, seen
    read_cache.invalidate_all()
    _, ai = _tracked(aa._full_ai_active_ids(AIDS))
    assert len(ai) == 1, ai
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + seen[0][0], seen[0][1])]
        ai_plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + ai[0][0], ai[0][1])]
    assert sum("COVERING INDEX ix_messages_dir_created_fan (account_id=? AND direction=? AND created_at>?)" in p for p in plan) == len(AIDS), plan
    assert not [p for p in plan if p.startswith("SCAN chats") or p.startswith("SCAN messages")], plan
    assert any(p.startswith("SEARCH messages USING") and "created_at>?" in p for p in ai_plan), ai_plan


_seed()
_harness.run()
