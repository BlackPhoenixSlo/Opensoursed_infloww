#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from sqlalchemy import event as sa_event, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import messages  # noqa: E402
import server  # noqa: E402,F401
from db import of_writer  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chat, Fan  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    _sql.append((statement, params))


def _hits(part: str) -> list[tuple[str, object]]:
    return [q for q in _sql if part in q[0]]


async def _all(stmt) -> list:
    async with get_session() as s:
        return list((await s.execute(stmt)).scalars())


async def _unread_and_rev(fan: int) -> tuple[int, int]:
    async with get_session() as s:
        return tuple((await s.execute(select(Chat.unread_count, Chat.rev).where(
            Chat.account_id == AID, Chat.fan_id == fan))).one())


async def _writer_noops():
    async with get_session() as s:
        s.add_all([Fan(account_id=AID, fan_id=f, is_muted=False) for f in (7101, 7102)])
        s.add_all([Chat(account_id=AID, fan_id=7101, unread_count=0), Chat(account_id=AID, fan_id=7102, unread_count=2)])
    rev = (await _unread_and_rev(7101))[1]
    for fan, key in ((7101, (AID, 7101)), (7199, (AID, 7199))):
        _sql.clear()
        assert await of_writer.write(messages._clear_unread, key, key=key) is False
        assert not _hits("BEGIN IMMEDIATE") and len(_sql) == 1, (fan, _sql)
    assert await _unread_and_rev(7101) == (0, rev)

    _sql.clear()
    rev = (await _unread_and_rev(7102))[1]
    assert await of_writer.write(messages._clear_unread, (AID, 7102), key=(AID, 7102)) is True
    assert len(_hits("BEGIN IMMEDIATE")) == 1 and await _unread_and_rev(7102) == (0, rev + 1)

    _sql.clear()
    messages._MUTE_SEEN.clear()
    listed = [{"withUser": {"id": f}, "isMutedNotifications": False} for f in (7101, 7102, 7198)]
    await messages._sync_mutes(AID, listed)
    assert not _hits("BEGIN IMMEDIATE") and len(_sql) == 1, _sql
    listed[1]["isMutedNotifications"] = True
    await messages._sync_mutes(AID, listed)
    assert len(_hits("BEGIN IMMEDIATE")) == 1
    assert await _all(select(Fan.fan_id).where(Fan.account_id == AID, Fan.is_muted.is_(True))) == [7102]


async def _wipe():
    async with get_session() as s:
        for t in ("chats", "messages", "fans"):
            await s.execute(text(f"DELETE FROM {t} WHERE account_id = :a"), {"a": AID})


async def case_a_noop_clear_or_mute_takes_no_write_lock():
    await _writer_noops()
    await _wipe()
    of_writer.start()
    try:
        await _writer_noops()
    finally:
        await of_writer.stop()
    await _wipe()


async def case_a_clear_queued_behind_the_chats_dm_still_clears_it():
    async def _dm(conn, items):
        for fan in items:
            await conn.execute(text("UPDATE chats SET unread_count = unread_count + 1 WHERE account_id = :a AND fan_id = :f"),
                               {"a": AID, "f": fan})
        return [None] * len(items)

    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=7201))
        s.add(Chat(account_id=AID, fan_id=7201, unread_count=0))
    of_writer.start()
    try:
        key = (AID, 7201)
        first = of_writer.submit(_dm, 7201, key=key)
        assert await of_writer.submit(messages._clear_unread, key, key=key) is True
        await first
        assert (await _unread_and_rev(7201))[0] == 0
    finally:
        await of_writer.stop()
        await _wipe()


_harness.run()
