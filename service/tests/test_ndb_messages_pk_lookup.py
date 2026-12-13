#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import sqlite3
from datetime import datetime, timedelta

from sqlalchemy import event

import messages
import open_catchup
from db.engine import engine, get_session
from db.models import Account, Chat, Fan, Message

AID = "ndb_msg_pk_whale"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="Msg PK Whale"))
            for fid in range(1, 51):
                s.add(Fan(account_id=AID, fan_id=fid, of_display_name=f"F{fid}", of_username=f"f{fid}"))
                s.add(Chat(
                    account_id=AID, fan_id=fid, last_message_id=10000 + fid,
                    last_message_at=now - timedelta(minutes=fid), unread_count=0,
                ))
                s.add(Message(
                    account_id=AID, fan_id=fid, message_id=10000 + fid,
                    direction="in", body="hi", created_at=now - timedelta(minutes=fid),
                ))
            await s.commit()

    asyncio.run(go())


_seed()


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_open_catchup_stored_and_gaps_filter_by_fan_id():
    rows = [
        {"withUser": {"id": fid}, "lastMessage": {"id": 10000 + fid}}
        for fid in (1, 2, 3)
    ]
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM messages" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        got = asyncio.run(open_catchup.stored(AID, rows))
        asyncio.run(open_catchup._gaps(
            AID, {1: 10001, 2: 10002},
            datetime.utcnow() - timedelta(hours=1),
            datetime.utcnow() - timedelta(minutes=30),
        ))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert got == {(1, 10001), (2, 10002), (3, 10003)}, got
    assert len(captured) >= 2, captured
    for stmt, params in captured[:2]:
        plan = _plan(stmt, params)
        assert any("fan_id=?" in line for line in plan), (stmt, plan)


def case_reconcile_noop_filter_constrains_fan_id_on_messages_pk():
    now = datetime.utcnow()
    of_chats = [
        {
            "withUser": {"id": fid, "name": f"F{fid}", "username": f"f{fid}"},
            "lastMessage": {
                "id": 10000 + fid,
                "text": "hi",
                "createdAt": (now - timedelta(minutes=fid)).isoformat() + "Z",
                "fromUser": {"id": fid},
            },
            "unreadMessagesCount": 0,
        }
        for fid in (1, 2, 3)
    ]
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM messages" in stmt:
            captured.append((stmt, params))

    messages.forget_reconciled_chat("", None)
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        asyncio.run(messages.reconcile_chats_from_of(AID, of_chats))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    msg_selects = [(s, p) for s, p in captured if s.lstrip().upper().startswith("SELECT")]
    assert len(msg_selects) >= 1, captured
    for stmt, params in msg_selects:
        plan = _plan(stmt, params)
        assert any("fan_id=?" in line for line in plan), (stmt, plan)


def case_open_catchup_stored_handles_shared_head_message_id():
    import open_catchup_decide as decide

    now = datetime.utcnow()
    shared_mid = 990001

    async def _add_shared():
        async with get_session() as s:
            s.add(Message(
                account_id=AID, fan_id=1, message_id=shared_mid,
                direction="out", body="mass", created_at=now,
            ))
            s.add(Message(
                account_id=AID, fan_id=2, message_id=shared_mid,
                direction="out", body="mass", created_at=now,
            ))
            await s.commit()

    asyncio.run(_add_shared())
    rows = [
        {"withUser": {"id": 1}, "lastMessage": {"id": shared_mid}},
        {"withUser": {"id": 2}, "lastMessage": {"id": shared_mid}},
    ]
    have = asyncio.run(open_catchup.stored(AID, rows))
    assert have == {(1, shared_mid), (2, shared_mid)}, have
    assert decide.missing(rows, have) == []


_harness.run()
