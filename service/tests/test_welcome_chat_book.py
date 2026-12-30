#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import random  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, event as sa_event, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import read_cache  # noqa: E402
from automations import _chat_book, welcome_chatter_for_info as wc  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import MassRun, Message  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
for _aid in (A, B):
    account_registry.upsert_account(_aid, nickname=f"n{_aid}")

T0 = datetime(2026, 12, 1, 12, 0, 0)
FANS = list(range(7001, 7013))
_clock = [1000.0]
_chat_book.time = SimpleNamespace(monotonic=lambda: _clock[0])
_reads: list[int | None] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    if statement.lstrip().startswith("SELECT messages.fan_id, messages.direction, messages.body, messages.image_desc"):
        _reads.append(len(params) - 1 if "messages.fan_id IN" in statement else None)


def _plain(c) -> dict:
    return {n: getattr(c, n) for n in c.__slots__}


async def _same(aid: str, label: str) -> None:
    got, want = await wc._gather(aid), await wc._read_chats(aid)
    assert list(got) == list(want), f"{label}: fans {list(got)} != {list(want)}"
    for fid in want:
        assert _plain(got[fid]) == _plain(want[fid]), f"{label}: fan {fid}"


async def _add(aid: str, fid: int, mid: int, direction: str = "in", **kw) -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction=direction,
                      body=kw.pop("body", f"line {mid}"), created_at=T0 + timedelta(seconds=mid), **kw))


async def _warm(aid: str) -> None:
    read_cache.invalidate_all()
    await wc._gather(aid)
    _clock[0] += 60
    await wc._gather(aid)


async def case_a_quiet_tick_reads_nothing_and_a_new_message_reads_one_fan():
    for i, fid in enumerate(FANS):
        await _add(A, fid, 10 + i)
    await _warm(A)
    _clock[0] += 60
    _reads.clear()
    await wc._gather(A)
    assert _reads == [], f"nothing was written, yet {_reads}"
    await _add(A, FANS[3], 40)
    await wc._gather(A)
    assert _reads == [1], f"one fan wrote, want one one-fan read, got {_reads}"
    await _same(A, "after one inbound")


async def case_random_writes_match_a_full_read():
    rng = random.Random(20)
    await _warm(A)
    async with get_session() as s:
        for rid in (71, 72):
            s.add(MassRun(id=rid, account_id=A, status="ok", started_at=T0))
    mid = 100
    for step in range(120):
        fid, mid, kind = rng.choice(FANS), mid + 1, rng.randrange(8)
        mine = (Message.account_id == A, Message.fan_id == fid)
        if kind < 3:
            await _add(A, fid, mid, rng.choice(("in", "out")), media_count=rng.randrange(2),
                       image_desc=rng.choice((None, "a cat")),
                       automation_kind=rng.choice((None, wc._PURPOSE, "welcome", *wc.TURN_NEUTRAL_KINDS)),
                       mass_run_id=rng.choice((None, None, 71, 72)) if step < 60 else None)
        elif kind == 3:
            await _add(B, fid, mid)
        else:
            async with get_session() as s:
                if kind == 4:
                    await s.execute(update(Message).where(*mine).values(is_unsent=True))
                elif kind == 5:
                    await s.execute(update(Message).where(*mine, Message.message_id < mid).values(body=f"edit {step}"))
                elif kind == 6:
                    await s.execute(delete(Message).where(*mine))
                else:
                    await s.execute(update(Message).where(Message.account_id == A).values(is_unsent=False))
        if step == 60:
            async with get_session() as s:
                await s.execute(delete(MassRun).where(MassRun.id == 71))
        _clock[0] += rng.choice((0, 1, 15, 60))
        await _same(A, f"step {step} kind {kind}")


async def case_a_write_seen_before_its_commit_is_read_again():
    await _warm(A)
    async with get_session() as s:
        s.add(Message(account_id=A, fan_id=FANS[0], message_id=5000, direction="in", body="late",
                      created_at=T0 + timedelta(seconds=5000)))
        await s.flush()
        assert (await wc._gather(A)).get(FANS[0], wc._Candidate(0)).last_body != "late"
        with patch.object(read_cache, "_fire_invalidation_listeners", lambda *a, **k: None):
            await s.commit()
    await _same(A, "commit landed after the read")


async def case_callers_cannot_change_the_book():
    read_cache.invalidate_all()
    _clock[0] += 60
    for label in ("build", "held"):
        for c in (await wc._gather(A)).values():
            c.messages.append(("in", "x"))
            c.msg_ids.append(1)
            c.turn_ids.clear()
            c.said[1] = "x"
            c.sent_idx.add(9)
            c.turn.on_inbound("hacked", "hacked")
            c.last_dir = "nope"
        await _same(A, f"after a caller changed its copy ({label})")


async def case_book_expires_is_bounded_and_can_be_switched_off():
    await _warm(A)
    _clock[0] += read_cache.TTL_S
    _reads.clear()
    await wc._gather(A)
    assert _reads == [None], f"expired book must reload whole, got {_reads}"
    await _add(B, 1, 9001)
    with patch.object(_chat_book, "MAX_MESSAGES", 1):
        await wc._gather(B)
        _clock[0] += 60
        await wc._gather(B)
        assert sum(b.size for b in _chat_book._books.values()) <= 1 + len(FANS) * 100
    with patch.object(read_cache, "TTL_S", 0):
        _reads.clear()
        await wc._gather(A)
        await wc._gather(A)
        assert _reads == [None, None], _reads


def _after_first_read(aid: str, then):
    real, calls = wc._read_chats, []

    async def _read(account_id, *a, **kw):
        got = await real(account_id, *a, **kw)
        if account_id == aid and not calls:
            calls.append(1)
            await then()
        return got
    return patch.object(wc, "_read_chats", _read)


async def _gather_is_fresh(label: str, then) -> None:
    with _after_first_read(A, then):
        got = await wc._gather(A)
    want = await wc._read_chats(A)
    assert {f: _plain(c) for f, c in got.items()} == {f: _plain(c) for f, c in want.items()}, label


async def case_an_unscoped_write_during_a_read_is_not_missed():
    await _add(A, FANS[1], 20001)
    await _warm(A)
    await _add(A, FANS[0], 20002)

    async def _unsend():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.message_id == 20001).values(is_unsent=True))
    await _gather_is_fresh("unscoped unsend during the read", _unsend)


async def case_a_full_cap_during_a_read_loses_no_write():
    await _add(B, 1, 21000)
    await _warm(A)
    size = sum(len(c.messages) for c in (await wc._read_chats(A)).values())
    await _add(A, FANS[0], 21001)

    async def _fill_and_answer():
        await wc._gather(B)
        await _add(A, FANS[1], 21002, "out")
    with patch.object(_chat_book, "MAX_MESSAGES", size):
        await _gather_is_fresh("chatter answered while another Creator filled the cap", _fill_and_answer)


async def case_a_slow_older_read_does_not_overwrite_a_newer_one():
    await _warm(A)
    await _add(A, FANS[0], 22001)
    read, go = asyncio.Event(), asyncio.Event()

    async def _stall():
        read.set()
        await go.wait()
    with _after_first_read(A, _stall):
        slow = asyncio.create_task(wc._gather(A))
        await read.wait()
        await _add(A, FANS[0], 22002, "out")
        _clock[0] += _chat_book.SETTLE_S + 1
        await wc._gather(A)
        go.set()
        await slow
    await _same(A, "after the slow read finished last")


async def case_a_full_cap_keeps_the_books_it_has():
    await _warm(A)
    size = sum(len(c.messages) for c in (await wc._read_chats(A)).values())
    with patch.object(_chat_book, "MAX_MESSAGES", size):
        await wc._gather(B)
        _reads.clear()
        await wc._gather(A)
        assert _reads == [], f"B must not push A out, got {_reads}"
        _clock[0] += read_cache.TTL_S
        await wc._gather(B)
        _reads.clear()
        await wc._gather(B)
        assert _reads == [], f"an expired book gives its room away, got {_reads}"


async def _no_book(aid: str) -> _chat_book._Book:
    read_cache.invalidate_all()
    _clock[0] += 60
    with patch.object(_chat_book, "MAX_MESSAGES", 0):
        await wc._gather(aid)
    book = _chat_book._books[(engine.url, aid)]
    assert book.chats is None
    return book


async def case_a_creator_without_a_book_forgets_old_writes():
    book = await _no_book(A)
    with patch.object(_chat_book, "MAX_MESSAGES", 0):
        for i in range(50):
            _clock[0] += 60
            await _add(A, 7101 + i, 23001 + i)
            await wc._gather(A)
            assert len(book.dirty) <= 2, f"tick {i}: {len(book.dirty)} written fans kept without a book"
    _clock[0] += 60
    await _same(A, "first book after 50 ticks without one")
    await _same(A, "from the book")


async def case_a_late_commit_without_a_book_is_read_again():
    book = await _no_book(A)
    async with get_session() as s:
        s.add(Message(account_id=A, fan_id=FANS[0], message_id=24001, direction="in", body="late",
                      created_at=T0 + timedelta(seconds=24001)))
        await s.flush()
        _clock[0] += _chat_book.SETTLE_S / 2
        with patch.object(_chat_book, "MAX_MESSAGES", 0):
            await wc._gather(A)
        _clock[0] += 1
        await wc._gather(A)
        assert book.chats is not None
        with patch.object(read_cache, "_fire_invalidation_listeners", lambda *a, **k: None):
            await s.commit()
    await _same(A, "commit landed after the book was built")


async def case_a_slow_read_does_not_become_the_book_after_writes_were_forgotten():
    book = await _no_book(A)
    read, go = asyncio.Event(), asyncio.Event()

    async def _stall():
        read.set()
        await go.wait()
    with _after_first_read(A, _stall):
        slow = asyncio.create_task(wc._gather(A))
        await read.wait()
        await _add(A, FANS[0], 25001, "out")
        _clock[0] += _chat_book.SETTLE_S + 1
        with patch.object(_chat_book, "MAX_MESSAGES", 0):
            await wc._gather(A)
        assert FANS[0] not in book.dirty
        go.set()
        await slow
    await _same(A, "after the slow read finished last")


_harness.run(
    case_a_quiet_tick_reads_nothing_and_a_new_message_reads_one_fan,
    case_random_writes_match_a_full_read,
    case_a_write_seen_before_its_commit_is_read_again,
    case_callers_cannot_change_the_book,
    case_book_expires_is_bounded_and_can_be_switched_off,
    case_an_unscoped_write_during_a_read_is_not_missed,
    case_a_full_cap_during_a_read_loses_no_write,
    case_a_slow_older_read_does_not_overwrite_a_newer_one,
    case_a_full_cap_keeps_the_books_it_has,
    case_a_creator_without_a_book_forgets_old_writes,
    case_a_late_commit_without_a_book_is_read_again,
    case_a_slow_read_does_not_become_the_book_after_writes_were_forgotten,
)
