#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import messages  # noqa: E402
import read_flip  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chat  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _chat(fan_id: int):
    async def go():
        async with get_session() as s:
            return await s.get(Chat, (AID, fan_id))
    return asyncio.run(go())


def case_mark_read_writes_the_chat_only_when_its_unread_moves():
    fan = 87005

    async def seed(n: int):
        async with get_session() as s:
            await s.merge(Chat(account_id=AID, fan_id=fan, unread_count=n))

    async def flip(value: int):
        _sql.clear()
        assert await read_flip.set_local_unread(AID, fan_id=fan, value=value, at=int(time.time() * 1000))
        return [q for q in _sql if q.startswith(("UPDATE", "INSERT", "BEGIN IMMEDIATE"))]

    asyncio.run(seed(3))
    assert len(asyncio.run(flip(0))) == 1 and _chat(fan).unread_count == 0
    epoch = messages._CHAT_EPOCHS[(AID, fan)]
    writes = asyncio.run(flip(0))
    assert writes == [] and _chat(fan).unread_count == 0, writes
    assert messages._CHAT_EPOCHS[(AID, fan)] > epoch
    assert len(asyncio.run(flip(1))) == 1 and _chat(fan).unread_count == 1
    assert asyncio.run(flip(1)) == []

    async def missing():
        _sql.clear()
        assert await read_flip.set_local_unread(AID, fan_id=87099, value=0, at=int(time.time() * 1000))
        assert not await read_flip.set_local_unread(AID, fan_id=fan, value=1, still=lambda: False)
        return [q for q in _sql if q.startswith(("UPDATE", "INSERT", "BEGIN IMMEDIATE"))]
    assert asyncio.run(missing()) == [] and _chat(87099) is None
    asyncio.run(seed(2))
    assert len(asyncio.run(flip(0))) == 1 and _chat(fan).unread_count == 0


_harness.run()
