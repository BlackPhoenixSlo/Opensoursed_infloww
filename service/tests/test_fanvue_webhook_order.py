#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import event

import test_fanvue_webhook as w

import _harness
import db_retention
import event_transcoder
import events
import events_persist
import fanvue_backend
import fanvue_ids
import fanvue_webhook as fw
from db.engine import engine, get_session
from db.models import FanvueWebhookEvent
from fake_fanvue import _uuid

A, FAN1, FAN2 = w.A, w.FAN1, w.FAN2


def _received(uuid: str, at, fan: str = FAN2, text: str = "hi") -> dict:
    w.FAKE.add_message(A, fan, uuid, at, from_creator=False, text=text)
    return w._env(fw.RECEIVED, w._msg_data(uuid, at, fan=fan, text=text))


def _published_once(alias: int) -> None:
    assert w._hooked == [(A, w._fan(FAN2), alias)] and w._relay == [alias] and w._broadcast == [alias], (
        w._hooked, w._relay, w._broadcast)


async def _cancel_while_held(patch_owner, name: str, held_after: bool, uuid: str, at) -> str:
    reached, release = asyncio.Event(), asyncio.Event()
    real = getattr(patch_owner, name)

    async def held(*args, **kw):
        if not held_after:
            reached.set()
            await release.wait()
        out = await real(*args, **kw)
        if held_after:
            reached.set()
            await release.wait()
        return out

    setattr(patch_owner, name, held)
    body = _received(uuid, at, text=name)
    try:
        receiver = asyncio.create_task(w._deliver(body))
        await asyncio.wait_for(reached.wait(), 30)
        receiver.cancel()
        await asyncio.gather(receiver, return_exceptions=True)
        release.set()
        await w._settle()
    finally:
        setattr(patch_owner, name, real)
    return body["id"]


async def _cancelled_then_polled(patch_owner, name: str, held_after: bool, uuid: str, at) -> None:
    async with w._pumping() as ticker:
        await _cancel_while_held(patch_owner, name, held_after, uuid, at)
        _published_once(w._alias(uuid))
        await ticker.tick()
        await ticker.tick()
    _published_once(w._alias(uuid))


async def case_a_receiver_cancelled_mid_transcode_still_publishes_once():
    await _cancelled_then_polled(event_transcoder, "transcode_strict", False, _uuid(0x7, 0x80), w._day(1))


async def case_a_receiver_cancelled_after_the_message_write_still_publishes_once():
    await _cancelled_then_polled(event_transcoder, "transcode_strict", True, _uuid(0x7, 0x81), w._day(2))


async def case_a_receiver_cancelled_mid_persist_still_broadcasts_once():
    await _cancelled_then_polled(events_persist, "persist_strict", False, _uuid(0x7, 0x82), w._day(3))


async def case_a_strict_failure_after_the_receiver_left_is_logged():
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append
    events.log.addHandler(handler)
    real = events_persist.persist_strict

    async def broken(rows):
        raise RuntimeError("synthetic persist failure")

    events_persist.persist_strict = broken
    try:
        event_id = await _cancel_while_held(event_transcoder, "transcode_strict", True, _uuid(0x7, 0x83), w._day(4))
    finally:
        events_persist.persist_strict = real
        events.log.removeHandler(handler)
    assert [r.getMessage() for r in records] == ["strict publish failed"], records
    assert isinstance(records[0].exc_info[1], RuntimeError), records[0].exc_info
    await w.api._mark_applied(event_id)


async def case_a_strict_failure_after_the_receiver_left_is_applied_by_the_next_tick():
    uuid = _uuid(0x7, 0x84)
    real = events_persist.persist_strict
    failed = []

    async def broken_once(rows):
        if not failed:
            failed.append(1)
            raise RuntimeError("synthetic persist failure")
        return await real(rows)

    async with w._pumping() as ticker:
        events_persist.persist_strict = broken_once
        try:
            event_id = await _cancel_while_held(event_transcoder, "transcode_strict", True, uuid, w._day(5))
        finally:
            events_persist.persist_strict = real
        assert failed and (await w._stored(event_id)).applied_at is None
        with w._no_grace():
            await ticker.tick()
            await ticker.tick()
        await w._settle()
    assert (await w._stored(event_id)).applied_at is not None
    _published_once(w._alias(uuid))


async def case_a_history_written_row_the_webhook_never_published_is_still_published_once():
    e1, scraped, at = _uuid(0x7, 0x86), _uuid(0x7, 0x88), w._day(6)
    async with w._pumping() as ticker:
        body = w._env(fw.RECEIVED, w._msg_data(e1, at + timedelta(seconds=1), fan=FAN1, text="e1"))
        assert (await w._deliver(body)).status_code == 200
        await w._settle()
        w.FAKE.add_message(A, FAN2, scraped, at, from_creator=False, text="scraped")
        m = fw.Msg(uuid=scraped, fan=FAN2, created_at=w._iso(at), inbound=True, text="scraped",
                   price_cents=0, has_media=False, name=None, username=None, avatar=None)
        alias = fanvue_ids.to_alias(A, "message", scraped, sent_at_ms=fanvue_ids.iso_ms(m.created_at))
        await fanvue_backend.save_history(A, w._fan(FAN2), [fw.rest_row(A, w._fan(FAN2), alias, m)])
        assert await w._message(scraped) is not None
        await ticker.tick()
        await ticker.tick()
        assert w._alias(e1) in fanvue_backend.poller(A)._adopted
    want = [w._alias(e1), alias]
    assert w._relay == want and w._broadcast == want, (w._relay, w._broadcast)


async def case_a_tick_during_a_cancelled_receivers_pending_publish_leaves_the_row_retryable_when_it_fails():
    uuid = _uuid(0x7, 0x85)
    reached, release = asyncio.Event(), asyncio.Event()
    real_transcode, real_persist = event_transcoder.transcode_strict, events_persist.persist_strict
    failed = []

    async def held(*args, **kw):
        out = await real_transcode(*args, **kw)
        if not reached.is_set():
            reached.set()
            await release.wait()
        return out

    async def broken_once(rows):
        if not failed:
            failed.append(1)
            raise RuntimeError("synthetic persist failure")
        return await real_persist(rows)

    records: list[logging.LogRecord] = []
    handler = logging.Handler(logging.ERROR)
    handler.emit = records.append
    async with w._pumping() as ticker:
        event_transcoder.transcode_strict, events_persist.persist_strict = held, broken_once
        w.api.log.addHandler(handler)
        try:
            body = _received(uuid, w._day(7), text="overlap")
            receiver = asyncio.create_task(w._deliver(body))
            await asyncio.wait_for(reached.wait(), 30)
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
            with w._no_grace():
                ticker._go.set()
                await ticker.parked()
            release.set()
            await w._settle()
        finally:
            event_transcoder.transcode_strict, events_persist.persist_strict = real_transcode, real_persist
            w.api.log.removeHandler(handler)
        assert failed and (await w._stored(body["id"])).applied_at is None
        with w._no_grace():
            await ticker.tick()
            await ticker.tick()
    assert (await w._stored(body["id"])).applied_at is not None
    _published_once(w._alias(uuid))
    assert [r.getMessage().split()[0] for r in records] == ["fanvue_webhook_apply_failed"], records


async def case_startup_replay_during_a_cancelled_receivers_pending_publish_leaves_the_row_retryable():
    uuid = _uuid(0x7, 0x89)
    reached, release = asyncio.Event(), asyncio.Event()
    real_transcode, real_persist = event_transcoder.transcode_strict, events_persist.persist_strict
    failed = []

    async def held(*args, **kw):
        out = await real_transcode(*args, **kw)
        if not reached.is_set():
            reached.set()
            await release.wait()
        return out

    async def broken_once(rows):
        if not failed:
            failed.append(1)
            raise RuntimeError("synthetic persist failure")
        return await real_persist(rows)

    async with w._pumping() as ticker:
        event_transcoder.transcode_strict, events_persist.persist_strict = held, broken_once
        try:
            body = _received(uuid, w._day(8), text="replay overlap")
            receiver = asyncio.create_task(w._deliver(body))
            await asyncio.wait_for(reached.wait(), 30)
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
            assert await w.api.replay_unapplied(datetime.utcnow() + timedelta(minutes=1)) == 0
            release.set()
            await w._settle()
        finally:
            event_transcoder.transcode_strict, events_persist.persist_strict = real_transcode, real_persist
        assert failed and (await w._stored(body["id"])).applied_at is None
        with w._no_grace():
            await ticker.tick()
            await ticker.tick()
    assert (await w._stored(body["id"])).applied_at is not None
    _published_once(w._alias(uuid))


async def _unapplied_row(aid: str, n: int) -> str:
    body = w._env(fw.RECEIVED, w._msg_data(_uuid(0x7, n), w._day(9), text=f"row {n}"))
    async with get_session() as s:
        s.add(FanvueWebhookEvent(event_id=body["id"], account_id=aid, type=body["type"], raw=w._raw(body),
                                 received_at=datetime.utcnow() - timedelta(minutes=5)))
    return body["id"]


async def case_a_tick_skips_a_row_whose_receiver_holds_its_lock_instead_of_waiting():
    await w._ensure_account()
    w._reset()
    event_id = await _unapplied_row(A, 0x8A)
    held = w.api._deliveries.setdefault(event_id, asyncio.Lock())
    async with held:
        assert await asyncio.wait_for(w.api.retry_unapplied(A), 5) == 0
    assert (await w._stored(event_id)).applied_at is None
    assert await w.api.retry_unapplied(A) == 1
    await w._settle()


def _unreadable(*ids: str):
    real = w.api._unapplied

    async def flaky(event_id):
        if event_id in ids:
            raise RuntimeError("database is locked")
        return await real(event_id)
    return patch.object(w.api, "_unapplied", flaky)


async def case_another_accounts_backed_off_rows_never_ride_in_this_accounts_query():
    await w._ensure_account()
    w._reset()
    other = "00000000-0000-4000-8000-0000000b0b0b"
    theirs = await _unapplied_row(other, 0x8B)
    with _unreadable(theirs):
        assert await w.api.retry_unapplied(other) == 0
    sent: list = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "fanvue_webhook_events" in statement:
            sent.append(parameters)
    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        await w.api.retry_unapplied(A)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert sent and not [p for p in sent if theirs in str(p)], sent
    await w.api._mark_applied(theirs)


async def case_a_capped_row_is_tried_again_once_the_rows_retention_has_passed():
    await w._ensure_account()
    w._reset()
    event_id = await _unapplied_row(A, 0x8C)
    tried = []
    real = w.api._unapplied

    async def broken(eid):
        if eid == event_id:
            tried.append(1)
            raise RuntimeError("database is locked")
        return await real(eid)

    clock = fanvue_backend.clock
    now = [clock()]
    fanvue_backend.clock = lambda: now[0]
    try:
        with patch.object(w.api, "_unapplied", broken):
            for _ in range(w.api.RETRY_CAP + 3):
                await w.api.retry_unapplied(A)
                now[0] += w.api.RETRY_BASE_S * 2 ** w.api.RETRY_CAP
            assert len(tried) == w.api.RETRY_CAP, tried
            now[0] += db_retention._FANVUE_WEBHOOK_RETAIN_S
            await w.api.retry_unapplied(A)
            assert len(tried) == w.api.RETRY_CAP + 1, tried
    finally:
        fanvue_backend.clock = clock
    await w.api._mark_applied(event_id)
    w.api._retries.get(A, {}).pop(event_id, None)


_harness.run()
