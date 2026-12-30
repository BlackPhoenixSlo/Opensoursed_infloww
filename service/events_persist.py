# Bounded, not durable: DMs are lost when PERSIST_QUEUE_MAX DMs are already queued, a stop's drain runs out of time, or on a crash; overflow drops the oldest non-DM first (a DM costs a reply).
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque

from sqlalchemy import select

import event_transcode_decide as td
import events_decide as ed
from db import of_writer, write_telemetry
from db.engine import get_session
from db.models import Message
from db.repo import insert_events

log = logging.getLogger("of-relay.events")

_PERSIST_QUEUE_MAX = max(1, int(os.environ.get("PERSIST_QUEUE_MAX", "8000")))
_PERSIST_BATCH_MAX = 200
_STOP_DRAIN_S = 5.0
_COMMITTED_CHUNK = 500
_persist_queue: "_Lanes | None" = None
_persist_worker_task: asyncio.Task | None = None
_persist_drops = 0
_persist_displaced = 0
_persist_dropped = 0
_persist_dm_drops = 0
_persist_high_water = 0
_persist_batches = 0
_persist_inflight = 0
_inflight_oldest_at: float | None = None
_inflight_items: list[ed.PersistItem] = []
_early: dict[asyncio.Task, dict] = {}


class _Lanes:

    def __init__(self, maxsize: int) -> None:
        self.maxsize = maxsize
        self.dms: deque[tuple[int, ed.PersistItem]] = deque()
        self.rest: deque[tuple[int, ed.PersistItem]] = deque()
        self.dms_first = False
        self._seq = 0
        self._ts: dict[int, float] = {}
        self._ready: asyncio.Event | None = None

    def qsize(self) -> int:
        return len(self.dms) + len(self.rest)

    def empty(self) -> bool:
        return not self.dms and not self.rest

    def put(self, item: ed.PersistItem) -> str:
        outcome = "queued"
        if self.qsize() >= self.maxsize:
            if not self.rest:
                return "dropped"
            old_seq, _ = self.rest.popleft()
            self._ts.pop(old_seq, None)
            outcome = "displaced"
        self._seq += 1
        self._ts[self._seq] = time.monotonic()
        (self.dms if item.inbound_dm else self.rest).append((self._seq, item))
        if self._ready is not None:
            self._ready.set()
        return outcome

    def take_with_ts(self) -> tuple[ed.PersistItem, float | None] | None:
        if not self.dms or (self.rest and not self.dms_first and self.rest[0][0] < self.dms[0][0]):
            if not self.rest:
                return None
            seq, item = self.rest.popleft()
            return item, self._ts.pop(seq, None)
        seq, item = self.dms.popleft()
        return item, self._ts.pop(seq, None)

    def take(self) -> ed.PersistItem | None:
        got = self.take_with_ts()
        return got[0] if got is not None else None

    def oldest_at(self) -> float | None:
        ts: list[float] = []
        for q in (self.dms, self.rest):
            try:
                seq = q[0][0]
            except IndexError:
                continue
            if (t := self._ts.get(seq)) is not None:
                ts.append(t)
        return min(ts) if ts else None

    async def get_with_ts(self) -> tuple[ed.PersistItem, float | None]:
        while (got := self.take_with_ts()) is None:
            if self._ready is None:
                self._ready = asyncio.Event()
            self._ready.clear()
            await self._ready.wait()
        return got

    async def get(self) -> ed.PersistItem:
        return (await self.get_with_ts())[0]


def enqueue(account_id: str | None, event_type: str | None, persistable: dict | None, event: dict,
            prior: ed.PriorInboxRow = ed.InboxRowUnpatched.VALUE) -> None:
    global _persist_drops, _persist_displaced, _persist_dropped, _persist_dm_drops, _persist_high_water
    if _persist_queue is not None:
        item = ed.PersistItem(account_id, event_type, persistable, event, td.is_inbound_dm(event), prior)
        outcome = _persist_queue.put(item)
        if outcome != "queued":
            _persist_drops += 1
            write_telemetry.drop("queue_full")
            if _persist_drops % 100 == 1:
                log.warning(
                    "persist queue at capacity — %d events displaced so far "
                    "(SQLite writer can't keep up; check disk / batch size)",
                    _persist_drops,
                )
            if outcome == "dropped":
                _persist_dropped += 1
                if item.inbound_dm:
                    _persist_dm_drops += 1
                    if _persist_dm_drops % 100 == 1:
                        log.error("persist queue full of DMs — a Fan's DM dropped unwritten "
                                  "(%d so far, account=%s)", _persist_dm_drops, account_id)
                    _scrape_dropped_dm(account_id, event)
                return
            _persist_displaced += 1
            write_telemetry.dequeued()
        depth = _persist_queue.qsize()
        if depth > _persist_high_water:
            _persist_high_water = depth
        write_telemetry.enqueued(depth)
    else:
        from event_transcoder import transcode as _transcode
        rows = ed.persist_plan([ed.PersistItem(account_id, event_type, persistable, event)])
        if rows:
            asyncio.create_task(persist_batch(rows))
        task = asyncio.create_task(_transcode(event, prior))
        _early[task] = event
        task.add_done_callback(lambda t: _early.pop(t, None))


def queued_message_ids(account_id: str) -> set:
    items = list(_inflight_items)
    if _persist_queue is not None:
        items += [it for _seq, it in (*_persist_queue.dms, *_persist_queue.rest)]
    evs = [it.event for it in items if str(it.account_id) == str(account_id)]
    evs += [ev for ev in _early.values() if str(ev.get("__account_id")) == str(account_id)]
    return {r[2].get("id") for ev in evs if (r := td.route(ev)) is not None and r[0] == "chat_message"}


async def committed(account_id: str, ids: list[int]) -> set[int]:
    found: set[int] = set()
    async with get_session() as s:
        for i in range(0, len(ids), _COMMITTED_CHUNK):
            found.update((await s.execute(select(Message.message_id).where(
                Message.account_id == account_id, Message.message_id.in_(ids[i:i + _COMMITTED_CHUNK])))).scalars())
    return found


def _scrape_dropped_dm(account_id: str | None, event: dict) -> None:
    fan = td._int_id(td.route(event)[2]["fromUser"]["id"])
    if not account_id or not fan:
        return
    import webhook_dispatch  # noqa: PLC0415 — lazy: it imports the executor graph
    asyncio.create_task(webhook_dispatch.enqueue_fan_scrape(
        str(account_id), fan, DM_DROPPED_SOURCE, peek_only=True))


DM_DROPPED_SOURCE = "dm_dropped"


async def persist_strict(rows: list[dict]) -> None:
    if rows:
        await insert_events(rows)


async def persist_batch(rows: list[dict]) -> None:
    if not rows:
        return
    try:
        await insert_events(rows)
        return
    except Exception:
        if len(rows) == 1:
            log.exception("persist event failed (type=%s)", rows[0]["event_type"])
            write_telemetry.drop("persist_error")
            return
        log.warning("persist batch of %d failed; retrying row by row", len(rows),
                    exc_info=True)
    for row in rows:
        try:
            await insert_events([row])
        except Exception:
            log.exception("persist event failed (type=%s)", row["event_type"])
            write_telemetry.drop("persist_error")


def stats() -> dict[str, object]:
    q = _persist_queue
    queued = q.qsize() if q is not None else 0
    ts = [t for t in (q.oldest_at() if q is not None else None, _inflight_oldest_at) if t is not None]
    oldest_age_ms = round(max(0.0, (time.monotonic() - min(ts)) * 1000.0), 2) if ts else 0.0
    return {
        "running": _persist_worker_task is not None and not _persist_worker_task.done(),
        "queued": queued,
        "queued_dms": len(q.dms) if q is not None else 0,
        "queued_rest": len(q.rest) if q is not None else 0,
        "capacity": q.maxsize if q is not None else _PERSIST_QUEUE_MAX,
        "high_water": _persist_high_water,
        "inflight": _persist_inflight,
        "displaced": _persist_displaced,
        "dropped": _persist_dropped,
        "dm_drops": _persist_dm_drops,
        "batches": _persist_batches,
        "oldest_age_ms": oldest_age_ms,
    }


def _drain_batch(first: ed.PersistItem, first_ts: float | None = None) -> tuple[list[ed.PersistItem], float | None]:
    batch = [first]
    oldest = first_ts
    while len(batch) < _PERSIST_BATCH_MAX and (got := _persist_queue.take_with_ts()) is not None:
        item, ts = got
        batch.append(item)
        if ts is not None and (oldest is None or ts < oldest):
            oldest = ts
    write_telemetry.dequeued(len(batch))
    write_telemetry.batch(len(batch))
    return batch, oldest


async def _persist_worker_loop() -> None:
    # Each transcode queues its write before its first await, so the writer gets them in queue order, inbox rows first; one consumer keeps each account's events ordered.
    global _persist_inflight, _inflight_items, _inflight_oldest_at, _persist_batches
    assert _persist_queue is not None
    from event_transcoder import transcode as _transcode
    while True:
        try:
            first, first_ts = await _persist_queue.get_with_ts()
        except asyncio.CancelledError:
            return
        batch, oldest = _drain_batch(first, first_ts)
        _inflight_items = batch
        _inflight_oldest_at = oldest
        _persist_inflight = len(batch)
        _persist_batches += 1
        rows = ed.persist_plan(batch)

        async def _one(event, prior) -> None:
            global _persist_inflight
            try:
                await _transcode(event, prior)
            except Exception:
                log.exception("persist worker: transcode failed")
                write_telemetry.drop("transcode_exception")
            _persist_inflight -= 1

        try:
            with write_telemetry.writer("persist"):
                await asyncio.gather(persist_batch(rows), *(_one(it.event, it.prior) for it in batch))
        finally:
            _inflight_items = []
            _inflight_oldest_at = None


def start_persist_worker() -> bool:
    # Must run inside the event loop after init_db() but before any WS pump spawns, else the first burst takes the pre-startup fallback in enqueue.
    global _persist_queue, _persist_worker_task
    if _persist_worker_task is not None and not _persist_worker_task.done():
        return False
    _persist_queue = _Lanes(_PERSIST_QUEUE_MAX)
    _persist_worker_task = asyncio.create_task(
        _persist_worker_loop(), name="event-persist-worker",
    )
    log.info("persist worker started (queue maxsize=%d)", _PERSIST_QUEUE_MAX)
    of_writer.start()
    write_telemetry.start()
    return True


async def stop_persist_worker() -> None:
    global _persist_worker_task
    if _persist_worker_task is None:
        return
    if _persist_queue is not None:
        _persist_queue.dms_first = True
    deadline = time.monotonic() + _STOP_DRAIN_S
    while ((_persist_queue is not None and _persist_queue.qsize()) or _persist_inflight) \
            and not _persist_worker_task.done() and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    queued = _persist_queue.qsize() if _persist_queue is not None else 0
    if queued or _persist_inflight:
        log.error("persist stop: %d queued (%d Fans' DMs) and %d in flight lost unwritten",
                  queued, len(_persist_queue.dms) if _persist_queue is not None else 0, _persist_inflight)
    write_telemetry.drop("shutdown_queued", queued)
    write_telemetry.drop("shutdown_inflight", _persist_inflight)
    _persist_worker_task.cancel()
    try:
        await _persist_worker_task
    except (asyncio.CancelledError, Exception):
        pass
    _persist_worker_task = None
    await of_writer.stop()
    await write_telemetry.stop()
