from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import time
from collections import deque
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable

from fastapi import Request

import chatter_identity_cache
import event_transcode_decide as td
import events_decide as ed
import events_persist
import events_ring_store
import events_wire as ew
import event_transcoder
import relay_hooks
import push_send
import split_inbox
from db import write_telemetry
from db.engine import sidecar_path
from js_safe_json import JS_MAX_SAFE_INT

if TYPE_CHECKING:
    from actor_token import Claims

log = logging.getLogger("of-relay.events")

SSE_TYPES = ed.SSE_TYPES
is_feed_noise = ed.is_feed_noise

# a 100 events/s spike rides through; a wedged tab is evicted within seconds
_QUEUE_MAX = 256

# two missed pings before the frontend's 45 s STALE_MS trips; also under proxies' ~60 s idle close
_HEARTBEAT_S = 20


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        log.warning("%s=%r is not a number; using %s", name, os.environ.get(name), default)
        return default


SSE_BATCH_MIN_RATE = _env_float("SSE_BATCH_MIN_RATE", 5.0)
SSE_BATCH_WINDOW_MS = _env_float("SSE_BATCH_WINDOW_MS", 100.0)
SSE_BATCH_MAX_WINDOW_MS = _env_float("SSE_BATCH_MAX_WINDOW_MS", 250.0)


def _knobs() -> ed.Knobs:
    return ed.Knobs(SSE_BATCH_MIN_RATE, SSE_BATCH_WINDOW_MS, SSE_BATCH_MAX_WINDOW_MS)


class _Batch(list):
    __slots__ = ("deadline",)


class _Sub:
    __slots__ = ("q", "scope", "accounts", "agencies", "lost", "batching",
                 "st", "open", "batches", "coalesced", "displaced", "tab", "readable", "ended", "chatter", "cut")

    def __init__(self, scope: str, accounts: frozenset[str] | None,
                 agencies: frozenset[str], tab: bool = False,
                 readable: frozenset[str] | None = None, chatter: str | None = None):
        self.q: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAX)
        self.scope = scope
        self.accounts = accounts
        self.agencies = agencies
        self.tab = tab
        self.readable = readable
        self.chatter = chatter
        self.lost = False
        self.ended = False
        self.cut = False
        self.batching = False
        self.st = ed.Stream(rate_at=time.monotonic())
        self.open: _Batch | None = None
        self.batches = 0
        self.coalesced = 0
        self.displaced = 0


# Event-loop thread only, never across an await: no lock; other threads go through publish
_subs: dict[asyncio.Queue, _Sub] = {}
_loop: asyncio.AbstractEventLoop | None = None


_EPOCH = format(int(time.time() * 1000), "x")
_ring = ed.Rings(_EPOCH)

# With a store attached every relay on this DB gets its ids from it: a frame is delivered only once its row is committed.
_store: events_ring_store.Store | None = None
_in_publish_order: deque[tuple[ew.Frame, bool | None]] = deque()
_sse_displaced = 0
_ring_detaches = 0
_stall: asyncio.TimerHandle | None = None
STALL_S = 2.0
CATCH_UP_S = 1.0
FINISH_S = 3.0


def ring_persist_on() -> bool:
    return os.environ.get("SSE_RING_PERSIST", "1") != "0"


async def attach_ring() -> None:
    global _store, _ring, _loop
    path = sidecar_path(events_ring_store.SUFFIX)
    if path is None or _store is not None:
        return
    store = events_ring_store.Store(path, _sequenced, _store_failed)
    ring = None
    if ring_persist_on():
        try:
            ring = await asyncio.to_thread(store.load)
        except Exception:
            log.error("sse ring store %s unusable: event ids stay in RAM", path, exc_info=True)
    if ring is None:
        await asyncio.to_thread(store.stand_aside)
        return
    _loop = asyncio.get_running_loop()
    _ring, _store = ring, store
    _cut_streams_to_reread_grants_and_resync()
    store.start(_loop)
    log.info("sse ring attached epoch=%s seq=%d resumed=%s", ring.epoch, ring.seq, store.resumed)


def ring_resumed() -> bool:
    return _store is not None and _store.resumed


async def close_ring() -> None:
    if _store is None:
        return
    if _publishing:
        await asyncio.wait(set(_publishing), timeout=FINISH_S)
    if _publishing:
        _detach("a publish was still running at shutdown")
    else:
        await asyncio.to_thread(_store.finish, FINISH_S)


def new_epoch_unless_ring_resumed() -> int:
    if _store is None:
        return mark_all_resync()
    if ring_resumed():
        return 0
    _store.lead_a_new_epoch()
    return _cut_streams_to_reread_grants_and_resync()


def _cut_streams_to_reread_grants_and_resync() -> int:
    chatter_identity_cache.invalidate()
    return cut_streams()


def _reach(frame: ew.Frame, ringed: bool | None) -> int:
    return sum(1 for sub in _subs.values() if not sub.ended and (
        ringed is None or (_wants(sub, frame) and split_inbox.narrow(sub.chatter, frame) is not None)))


def _sequence(frame: ew.Frame, ringed: bool | None) -> int:
    global _stall
    assert _store is not None
    if ringed and not _store.put(frame):
        _detach("published after close")
        return _send(frame, ringed)
    _in_publish_order.append((frame, ringed))
    if ringed and _stall is None and _loop is not None and not _loop.is_closed():
        _stall = _loop.call_later(STALL_S, _check_stall)
    return _reach(frame, ringed)


def _sequenced(store: events_ring_store.Store, read: events_ring_store.Read) -> None:
    global _ring
    if store is not _store:
        return
    try:
        if read.epoch != _ring.epoch:
            _ring = ed.Rings(read.epoch, _ring.seq)
            store.resumed = False
        if read.floor > _ring.floor:
            _ring = replace(_ring, floor=read.floor)
        if read.gap:
            _cut_streams_to_reread_grants_and_resync()
        for seq, frame in read.rows:
            if _in_publish_order and _in_publish_order[0][0] is frame:
                _in_publish_order.popleft()
                _emit(frame, True, seq)
                while _in_publish_order and not _in_publish_order[0][1]:
                    _send(*_in_publish_order.popleft())
            elif seq > _ring.seq:
                if ed.first_key(frame) in ed.ENDS_STREAM:
                    chatter_identity_cache.invalidate()
                _emit(frame, True, seq)
    except Exception:
        log.error("sse ring rows not delivered", exc_info=True)
        _detach("deliver failed")


def _check_stall() -> None:
    global _stall
    _stall = None
    if not _in_publish_order or _loop is None:
        return
    left = STALL_S - (time.monotonic() - _in_publish_order[0][0].t)
    if left > 0:
        _stall = _loop.call_later(left, _check_stall)
    else:
        _detach(f"no commit for {STALL_S:.0f} s")


def _store_failed(store: events_ring_store.Store) -> None:
    if store is _store:
        _detach("write failed")


def _detach(why: str) -> None:
    global _store, _ring, _ring_detaches
    store, _store = _store, None
    if store is None:
        return
    _ring_detaches += 1
    log.error("sse ring store detached (%s): event ids back in RAM, every stream resyncs", why)
    store.abandon()
    _ring = ed.Rings(events_ring_store.new_epoch())
    _cut_streams_to_reread_grants_and_resync()
    waiting = list(_in_publish_order)
    _in_publish_order.clear()
    for frame, ringed in waiting:
        _send(frame, ringed)


async def _catch_up(last_event_id: str | None) -> None:
    epoch, _, n = (last_event_id or "").partition(".")
    try:
        seq = int(n)
    except ValueError:
        return
    until = time.monotonic() + CATCH_UP_S
    while _store is not None and epoch == _ring.epoch and seq > _ring.seq and time.monotonic() < until:
        _store.wake()
        await asyncio.sleep(0.02)



# Set on SIGTERM so open streams end and uvicorn's graceful wait finishes
_closing = False


def close_streams() -> None:
    global _closing
    _closing = True


def cut_streams() -> int:
    n = 0
    for sub in list(_subs.values()):
        n += not sub.cut
        sub.cut = True
    return n


# OF re-sends typing every ~2-3 s; one push per window is enough
_TYPING_THROTTLE_S = 3.0
_typing_last: dict[tuple[str, int], float] = {}
_typing_shape_logged = False


async def _forward_typing(account_id: object, payload: object) -> None:
    global _typing_shape_logged
    if not _typing_shape_logged:
        _typing_shape_logged = True
        log.info("first inbound typing frame: %s", json.dumps(payload, default=str)[:300])
    fan_id = ed.typing_fan_id(payload)
    if account_id is None or fan_id is None:
        return
    key = (str(account_id), fan_id)
    now = time.monotonic()
    if not ed.typing_due(_typing_last.get(key), now, _TYPING_THROTTLE_S):
        return
    if len(_typing_last) > 10_000:
        _typing_last.clear()
    _typing_last[key] = now
    await broadcast({"chat_typing": {"fan_id": fan_id}, "__account_id": str(account_id)})



async def subscribe(
    scope: str, *, accounts: frozenset[str] | None = None,
    agencies: frozenset[str] = frozenset(), tab: bool = False,
) -> asyncio.Queue:
    return _register(scope, accounts, agencies, tab).q


def _register(scope: str, accounts: frozenset[str] | None,
              agencies: frozenset[str], tab: bool = False,
              readable: frozenset[str] | None = None, chatter: str | None = None) -> _Sub:
    global _loop
    _loop = asyncio.get_running_loop()
    sub = _Sub(scope, accounts, agencies, tab, readable, chatter)
    _subs[sub.q] = sub
    return sub


def mark_all_resync() -> int:
    n = 0
    for sub in list(_subs.values()):
        if not sub.ended:
            sub.lost = True
            n += 1
    return n


def is_app_tab(lease: str | None, referer: str | None) -> bool:
    return lease is not None or bool(referer)


def open_tab_accounts() -> frozenset[str]:
    import accounts
    return frozenset(a for a in _tab_clamps(badges=False) if not accounts.is_watcher(a))


# Badge-only tabs get the refresher's published snapshot but never schedule an OF read (owner 2026-12-06).
def badge_tab_accounts() -> frozenset[str]:
    import accounts
    return frozenset(a for a in _tab_clamps() - _tab_clamps(badges=False) if not accounts.is_watcher(a))


def tab_scopes(user_id: str | None, chatter_id: str | None) -> list[tuple[str, frozenset[str] | None, bool]]:
    def own(s: _Sub) -> bool:
        return s.chatter == chatter_id if chatter_id is not None else s.chatter is None and user_id in s.agencies
    return [(s.scope, s.accounts, own(s)) for s in list(_subs.values()) if s.tab and not s.ended]


def _tab_clamps(badges: bool = True) -> set[str]:
    return {a for s in list(_subs.values()) if s.tab and s.accounts is not None and ed.clamps_tab(s.scope)
            and (badges or s.scope != "badges") for a in s.accounts}


def _ping_maps(sub: _Sub, shared_refresher) -> tuple[dict[str, int], dict[str, int]]:
    import unread_total  # noqa: PLC0415 — lazy: unread_total → shared_refresher → events
    ids = _tab_clamps()
    ids = frozenset(ids if sub.accounts is None else ids & sub.accounts)
    badge = unread_total.badge_versions(ids)
    if sub.chatter is not None:
        badge = {a: v for a, v in badge.items() if not split_inbox.bound_cached(sub.chatter, a)}
    return shared_refresher.fresh_at(ids), badge


def _ping_delta(
    sub: _Sub, shared_refresher, prev: tuple[dict[str, int], dict[str, int]] | None = None, eid: str | None = None,
) -> tuple[bytes, tuple[dict[str, int], dict[str, int]]]:
    fresh, badge = _ping_maps(sub, shared_refresher)
    if prev is None:
        return ew.ping(time.time(), fresh, badge or None, eid), (fresh, badge)
    prev_fresh, prev_badge = prev
    dfresh = {a: v for a, v in fresh.items() if prev_fresh.get(a) != v}
    dbadge = {a: v for a, v in badge.items() if prev_badge.get(a) != v}
    if not dfresh and not dbadge:
        return ew.ping(time.time(), eid=eid), (fresh, badge)
    return ew.ping(time.time(), dfresh, dbadge or None, eid), (fresh, badge)


def _ping(sub: _Sub, shared_refresher) -> bytes:
    return _ping_delta(sub, shared_refresher, None)[0]


async def unsubscribe(scope: str, q: asyncio.Queue) -> None:
    _subs.pop(q, None)


def ring_mark() -> tuple[str, int]:
    return _ring.epoch, _ring.seq


def subscriber_count(scope: str | None = None) -> int:
    return sum(1 for s in list(_subs.values()) if scope is None or s.scope == scope)


def _wants(sub: _Sub, frame: dict) -> bool:
    return ed.wants(sub.scope, sub.accounts, sub.agencies, frame)


def _for(sub: _Sub, frame: ew.Frame) -> ew.Frame | None:
    narrowed = split_inbox.narrow(sub.chatter, frame)
    if narrowed is None:
        return None
    strip = ed.strips_message(sub.scope, sub.readable, frame)
    if narrowed is frame and not strip:
        return frame
    out = ew.Frame(narrowed)
    if strip:
        out["chat_responded"] = {k: v for k, v in frame["chat_responded"].items() if k != "message"}
    out.eid = getattr(frame, "eid", None)
    out.t = getattr(frame, "t", time.monotonic())
    return out



STATS: dict[str, Any] = {"received": 0, "by_type": {}, "by_account": {}, "started_at": None, "last_event_ts": None}


def _count(event: Any, account_id: Any) -> None:
    STATS["received"] += 1
    STATS["last_event_ts"] = time.time()
    if isinstance(event, dict):
        for k in event:
            if not k.startswith("__"):
                STATS["by_type"][k] = STATS["by_type"].get(k, 0) + 1
        if account_id:
            STATS["by_account"][account_id] = STATS["by_account"].get(account_id, 0) + 1


def _admit(event: dict, account_id: Any, event_type: str | None) -> bool:
    if event_type in ed.BROADCAST_TYPES:
        return False
    _count(event, account_id)
    write_telemetry.frame(account_id, event_type, event)
    if ed.is_feed_noise(event, account_id):
        return False
    counter = td.counter_of(event)
    if counter is not None and account_id is not None:
        import unread_total  # noqa: PLC0415 — lazy: unread_total → shared_refresher → events
        unread_total.observe_counter(account_id, counter, int(time.time() * 1000))
        if counter == 0:
            import read_flip  # noqa: PLC0415 — lazy: read_flip → events
            if read_flip.unread_is_ours(str(account_id)):
                at = read_flip.now_ms() - read_flip.COUNTER_LAG_MS
                _spawn(read_flip.clear_all_ours(str(account_id), at), "unread clear")
    return True


async def handle_event(event: dict) -> None:
    account_id = event.get("__account_id") if isinstance(event, dict) else None
    event_type = ed.first_key(event)
    if not _admit(event, account_id, event_type):
        return
    if event_type == "typing":
        await _forward_typing(account_id, event.get("typing"))

    persistable = {k: v for k, v in event.items() if not k.startswith("__")} if isinstance(event, dict) else {}
    if event_type == "toasts" and isinstance(event, dict) and not event.get(td.REPLAY):
        _spawn(_deliver_toasts(account_id, event, persistable), "toast delivery")
        return

    if isinstance(event, dict) and event.get(td.REPLAY):
        events_persist.enqueue(account_id, event_type, persistable, event)
        return

    await _go_live(account_id, event_type, event, persistable)


async def _go_live(account_id: str | None, event_type: str | None, event: dict, persistable: dict | None) -> None:
    await event_transcoder.announce_live(event)
    # Update message readers before fan-out so a refetch sees the event
    relay_hooks.fire_inbound_message(account_id, event_type, event)
    prior = event_transcoder.patch_inbox_at_receipt(account_id, event)
    event_transcoder.drop_unsent_thread_pages(account_id, event)
    bump_inbound(account_id, event, prior)

    events_persist.enqueue(account_id, event_type, persistable, event, prior)

    await broadcast(event)


CLAIM_TIMEOUT_S = 1.0
_TOAST_KEYS_MAX = 4096
_toast_keys: dict[str, None] = {}


async def _deliver_toasts(account_id: str | None, event: dict, persistable: dict) -> None:
    event, persistable = await _claim_toasts(account_id, event, persistable)
    if event is None:
        return
    if account_id and isinstance(event.get("toasts"), list):
        new_subs = sum(1 for t in event["toasts"] if ed.is_new_sub(t))
        if new_subs > 0:
            import model_card_snapshot
            model_card_snapshot.bump_new_sub_bg(account_id, new_subs)
    try:
        await _go_live(account_id, "toasts", event, persistable)
    except Exception:
        log.error("toast live path failed account=%s, broadcasting anyway", account_id, exc_info=True)
        await broadcast(event)


# OF re-sends toasts on connect, re-batched and on each socket; the first insert of an item's key claims its alert.
async def _claim_toasts(account_id: str | None, event: dict, persistable: dict) -> tuple[dict | None, dict | None]:
    items = event.get("toasts")
    keys = [ed.toast_key(account_id, t) for t in items] if isinstance(items, list) else []
    if not any(keys):
        return event, persistable
    if _closing:
        return event, None
    new = dict.fromkeys(k for k in keys if k and k not in _toast_keys)
    _remember(_toast_keys, new, _TOAST_KEYS_MAX)
    claimed: set[str] | None = set()
    if new:
        from db.repo import claim_events
        rows = ed.toast_rows(account_id, {**persistable, "toasts": [t for t, k in zip(items, keys) if k in new]})
        claimed = None
        try:
            claimed = await asyncio.wait_for(claim_events(rows), CLAIM_TIMEOUT_S)
        except TimeoutError:
            log.warning("toast claim exceeded %.2fs, delivering unclaimed", CLAIM_TIMEOUT_S)
        except Exception:
            log.warning("toast claim failed, delivering unclaimed", exc_info=True)
    fresh, store = ed.toast_claim_plan(items, keys, new if claimed is None else claimed, claimed is None)
    if not fresh:
        return None, None
    return ({**event, "toasts": fresh} if len(fresh) < len(items) else event), ({**persistable, "toasts": store} if store else None)


_BUMPED_MAX = 4096
_bumped: dict[tuple[str, str, str], None] = {}


def _remember(seen: dict, keys: Any, cap: int) -> None:
    seen.update(dict.fromkeys(keys))
    while len(seen) > cap:
        del seen[next(iter(seen))]


# The WS frame and the socket-open catch-up can both deliver one DM, in either order: it bumps once.
def _first_bump(account_id: Any, frame: dict) -> bool:
    b = frame["chat_bumped"]
    key = (str(account_id), b["fan_id"], b["message_id"])
    if key in _bumped:
        return False
    _remember(_bumped, [key], _BUMPED_MAX)
    return True


def bump_inbound(account_id: Any, event: dict, prior: Any) -> None:
    try:
        import accounts
        if account_id is None or accounts.is_watcher(str(account_id)):
            return
        # Not imported here: accounts_admin_api must be loaded by server.py first.
        ctx = getattr(sys.modules.get("accounts_admin_api"), "_amber_ctx", {}).get(str(account_id))
        frame = ed.bump_frame(account_id, event, prior, ctx[1] if ctx is not None else frozenset())
        if frame is not None and _first_bump(account_id, frame):
            log.info("chat_bumped account=%s subs=%d", account_id, _fanout(frame))
    except Exception:  # noqa: BLE001 — the +1 is a hint; the roster poll catches up
        log.warning("chat_bumped failed account=%s", account_id, exc_info=True)


def bump_head(account_id: str, lm: dict) -> None:
    event = {"api2_chat_message": lm, "__account_id": account_id}
    bump_inbound(account_id, event, event_transcoder.patch_inbox_at_receipt(account_id, event))


async def handle_strict(event: dict, claim: Callable[[], bool], *, retry: bool = False) -> bool:
    return await _detached(_strict(event, claim, retry=retry), "strict publish")


_publishing: set[asyncio.Task] = set()


def _spawn(coro: Awaitable[Any], what: str) -> asyncio.Task:
    task = asyncio.ensure_future(coro)
    _publishing.add(task)
    task.add_done_callback(lambda t: _detached_done(t, what))
    return task


# Shielded: the caller's cancel (pump restart, shutdown) must not cut a publish that already claimed its event.
async def _detached(coro: Awaitable[Any], what: str) -> Any:
    return await asyncio.shield(_spawn(coro, what))


def _detached_done(task: asyncio.Task, what: str) -> None:
    _publishing.discard(task)
    if not task.cancelled() and (e := task.exception()) is not None:
        log.error("%s failed", what, exc_info=e)


async def _strict(event: dict, claim: Callable[[], bool], *, retry: bool) -> bool:
    account_id = event.get("__account_id")
    event_type = ed.first_key(event)
    if not _admit(event, account_id, event_type):
        return False
    event_transcoder.drop_unsent_thread_pages(account_id, event)
    if not await event_transcoder.transcode_strict(event, claim, retry=retry):
        return False
    persistable = {k: v for k, v in event.items() if not k.startswith("__")}
    await events_persist.persist_strict(ed.persist_plan([ed.PersistItem(account_id, event_type, persistable, event)]))
    await broadcast(event)
    relay_hooks.fire_inbound_message(account_id, event_type, event)
    return True


async def broadcast(event: dict, *, ring: bool = True) -> int:
    return _fanout(event, ring=ring)


# A cold backfill inserts hundreds of ancient sales nobody has open
_ANNOUNCE_MAX_AGE = timedelta(hours=48)


def js_safe_id(fid: int) -> int | str:
    return fid if abs(fid) <= JS_MAX_SAFE_INT else str(fid)


# Call after the writer's commit. Never put an amount in `fields`: every session of the Creator gets it, chatters whose role hides revenue too.
async def announce_transaction(
    account_id: object, fan_id: int, *, occurred_at: datetime | None = None, capped: bool = False,
    **fields: object,
) -> None:
    if capped and (occurred_at is None or occurred_at < datetime.utcnow() - _ANNOUNCE_MAX_AGE):
        return
    try:
        fid = int(fan_id)
        await broadcast({
            "transaction_recorded": {"fan_id": js_safe_id(fid), **fields},
            "__account_id": str(account_id),
        })
    except Exception:
        log.debug("transaction_recorded broadcast failed", exc_info=True)


def _cell_stamp() -> dict | None:
    if not os.environ.get("OI_CELL_MAP"):
        return None
    import cell_mode
    return {"cell": os.environ.get("OI_CELL_ID", ""), "data_gen": cell_mode.data_gen()}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _resync(sub: _Sub) -> bytes:
    cell = _cell_stamp()
    if cell is None:
        return ew.resync(None, [], _now_ms())
    import cell_mode
    owned = cell_mode.read_scope(sub.accounts)
    one = sub.scope[len("model:"):] if sub.scope.startswith("model:") else None
    return ew.resync(cell, [one] if one is not None and one in owned else sorted(owned), _now_ms())


def _fanout(event: dict, *, ring: bool = True) -> int:
    kind = ed.first_key(event)
    if kind not in ed.SSE_TYPES:
        return 0
    frame = ew.Frame(ew.slim_sse_event(event))
    if cell := _cell_stamp():
        frame.update(cell)
    frame.t = time.monotonic()
    frame["__st"] = _now_ms()
    ringed: bool | None = ring and kind not in ed.UNRINGED_TYPES
    if kind in ed.BROADCAST_TYPES:
        if not ed.is_relay_broadcast(frame):
            return 0
        frame.pop("__relay_notice")
        ringed = None
    elif kind not in ed.UNRINGED_TYPES:
        push_send.offer(frame)
    if _store is not None and (ringed or _in_publish_order):
        return _sequence(frame, ringed)
    return _send(frame, ringed)


def _send(frame: ew.Frame, ringed: bool | None) -> int:
    if ringed is not None:
        return _emit(frame, ringed)
    subs = [sub for sub in _subs.values() if not sub.ended]
    for sub in subs:
        _put(sub, frame)
    return len(subs)


def _emit(frame: ew.Frame, ringed: bool, seq: int | None = None) -> int:
    global _ring
    nxt = ed.decide_ring(_ring, ed.Published(frame, seq)) if ringed else _ring
    frame.eid = None if nxt is _ring else ed.head_id(nxt)
    _ring = nxt

    knobs = _knobs()
    ends = ed.first_key(frame) in ed.ENDS_STREAM
    delivered = 0
    for sub in list(_subs.values()):
        if sub.ended or not _wants(sub, frame):
            continue
        outgoing = _for(sub, frame)
        if outgoing is None:
            continue
        delivered += 1
        _deliver(sub, outgoing, ends, knobs)
        # Synchronous: a reply published after a revocation never reaches this stream
        sub.ended = ends and sub.batching
    return delivered


def _deliver(sub: _Sub, frame: ew.Frame, ends: bool, knobs: ed.Knobs) -> None:
    if not sub.batching:
        _put(sub, frame)
        return
    b = sub.open
    sub.st, e = ed.decide_stream(sub.st, ed.Deliver(
        time.monotonic(), ends, len(b) if b is not None else 0, b.deadline if b is not None else 0.0, knobs))
    if isinstance(e, ed.Append):
        assert b is not None
        b.append(frame)
        if e.close:
            b.deadline = 0.0
            sub.open = None
    elif isinstance(e, ed.Send):
        sub.open = None
        _put(sub, frame)
    elif isinstance(e, ed.Open):
        nb = _Batch((frame,))
        nb.deadline = e.deadline
        sub.open = nb
        _put(sub, nb)


def _put(sub: _Sub, item: ew.Frame | _Batch) -> None:
    global _sse_displaced
    try:
        sub.q.put_nowait(item)
    except asyncio.QueueFull:
        # Slow tab loses history, not freshness; lost makes its stream send resync
        sub.lost = True
        sub.displaced += 1
        _sse_displaced += 1
        with contextlib.suppress(asyncio.QueueEmpty):
            sub.q.get_nowait()
        try:
            sub.q.put_nowait(item)
        except Exception:
            pass


def publish(event: dict) -> None:
    try:
        asyncio.get_running_loop()
        inline = True
    except RuntimeError:
        inline = _loop is None or _loop.is_closed()
    if inline:
        _fanout(event)
    else:
        _loop.call_soon_threadsafe(_fanout, event)  # type: ignore[union-attr]


def owner_audience(user_id: object) -> str:
    return f"owner:{user_id}"


def sessions_audience(kind: str, principal_id: object) -> str:
    return f"sessions:{kind}:{principal_id}"


def publish_state(
    event_type: str, *, account_id: object = None, agency: object = None, **fields: object,
) -> None:
    if event_type in ed.ENDS_STREAM:
        # Before the event goes out: a reconnect reads the new grants
        chatter_identity_cache.invalidate()
    event: dict = {event_type: fields}
    if account_id is not None:
        event["__account_id"] = str(account_id)
    if agency is not None:
        event["__agency"] = str(agency)
    try:
        publish(event)
    except Exception:
        log.exception("publish_state failed (type=%s)", event_type)


def on_commit(session, event_type: str, **kw: object) -> None:
    from sqlalchemy import event as sa_event
    sa_event.listen(session.sync_session, "after_commit",
                    lambda _s: publish_state(event_type, **kw), once=True)


async def publish_db_message(
    *,
    account_id: str,
    fan_id: int,
    message_id: int,
    body: str = "",
    created_at: object | None = None,
    price_cents: int = 0,
    media: list | None = None,
    media_count: int = 0,
    sender_name: str = "",
) -> None:
    try:
        try:
            of_uid: object = js_safe_id(int(account_id))
        except (TypeError, ValueError):
            of_uid = account_id
        # Naive datetimes are UTC: tag 'Z' so consumers don't render them in the viewer's zone
        if hasattr(created_at, "isoformat"):
            created = created_at.isoformat()
            if getattr(created_at, "tzinfo", None) is None:
                created += "Z"
        else:
            created = created_at or None
        event = {
            "api2_chat_message": {
                "id": js_safe_id(int(message_id)),
                "text": body or "",
                "fromUser": {"id": of_uid, "name": sender_name or ""},
                "toUser": {"id": js_safe_id(int(fan_id))},
                "createdAt": created,
                "mediaCount": int(media_count or 0),
                "media": media or [],
                "price": (price_cents or 0) / 100.0,
            },
            "__account_id": str(account_id),
            "__fan_id": js_safe_id(int(fan_id)),
        }
        await broadcast(event)
    except Exception:
        log.exception("publish_db_message failed (account=%s fan=%s msg=%s)",
                      account_id, fan_id, message_id)


async def publish_chat_responded(
    *, account_id: str, fan_id: int, employee_id: int | None,
    message: Any = None, at: int | None = None,
) -> None:
    try:
        by = ""
        if employee_id is not None:
            import read_cache
            emp_key = ("emp_display_name", int(employee_id))
            hit, cached_by = read_cache.get(("employees",), emp_key)
            if hit:
                by = cached_by
            else:
                st = read_cache.stamp(("employees",))
                from db.engine import get_session
                from db.models import Employee
                async with get_session() as s:
                    e = await s.get(Employee, int(employee_id))
                by = e.display_name if e is not None else ""
                read_cache.store(("employees",), emp_key, by, st)
        body: dict[str, Any] = {"fan_id": int(fan_id), "by": by,
                                "at": at if at is not None else int(time.time() * 1000)}
        if isinstance(message, dict) and message.get("id") is not None:
            body["message"] = {
                "id": message.get("id"),
                "text": str(message.get("text") or ""),
                "createdAt": message.get("createdAt"),
                "mediaCount": int(message.get("mediaCount") or len(message.get("media") or [])),
                "price": float(message.get("price") or 0),
            }
        publish({"chat_responded": body, "__account_id": str(account_id)})
    except Exception:
        log.exception("publish_chat_responded failed (account=%s fan=%s)", account_id, fan_id)


def start_persist_worker() -> None:
    global _loop
    if events_persist.start_persist_worker():
        _loop = asyncio.get_running_loop()



def ring_stats() -> dict[str, object]:
    try:
        head = _in_publish_order[0][0]
    except IndexError:
        oldest_ms = 0.0
    else:
        oldest_ms = round(max(0.0, (time.monotonic() - head.t) * 1000.0), 2)
    store = _store
    return {
        "attached": store is not None,
        "resumed": ring_resumed(),
        "pending": len(_in_publish_order),
        "store_queued": store.qsize() if store is not None else 0,
        "oldest_age_ms": oldest_ms,
        "detaches": _ring_detaches,
    }


def _queue_oldest_age_ms(q: asyncio.Queue, now: float) -> float:
    raw = getattr(q, "_queue", None)
    if not raw:
        return 0.0
    try:
        head = raw[0]
        first = head[0] if isinstance(head, _Batch) and head else head
    except IndexError:
        return 0.0
    ts = getattr(first, "t", None)
    return round(max(0.0, (now - ts) * 1000.0), 2) if isinstance(ts, (int, float)) else 0.0


def sse_stats() -> dict:
    now = time.monotonic()
    knobs = _knobs()
    streams = []
    for sub in list(_subs.values()):
        rate = ed.rate_now(sub.st, now)
        window = ed.window_s(rate, knobs) if sub.batching else 0.0
        streams.append({
            "mode": "batch" if window else "immediate" if sub.batching else "queue",
            "rate": round(rate, 2),
            "window_ms": round(window * 1000),
            "queued": sub.q.qsize(),
            "oldest_age_ms": _queue_oldest_age_ms(sub.q, now),
            "batches": sub.batches,
            "coalesced": sub.coalesced,
            "displaced": sub.displaced,
        })
    return {
        "knobs": {"SSE_BATCH_MIN_RATE": SSE_BATCH_MIN_RATE,
                  "SSE_BATCH_WINDOW_MS": SSE_BATCH_WINDOW_MS,
                  "SSE_BATCH_MAX_WINDOW_MS": SSE_BATCH_MAX_WINDOW_MS},
        "batching": sum(1 for st in streams if st["mode"] == "batch"),
        "displaced": _sse_displaced,
        "streams": streams,
        "persist": events_persist.stats(),
        "ring": ring_stats(),
        "push": push_send.stats(),
    }


async def sse_stream(
    request: Request, scope: str, *, accounts: frozenset[str] | None = None,
    agencies: frozenset[str] = frozenset(), last_event_id: str | None = None, tab: bool = False,
    readable: frozenset[str] | None = None, granted_at: tuple[str, int] | None = None, chatter: str | None = None,
    actor: Claims | None = None, since_gen: int | None = None,
) -> AsyncIterator[bytes]:
    import actor_token
    import deploy_notice
    import shared_refresher
    fresh_on = shared_refresher.ENABLED
    opened_ms = _now_ms()
    await _catch_up(last_event_id)
    sub = _register(scope, accounts, agencies, tab, readable, chatter)
    sub.batching = True
    replay = ed.replay(_ring, last_event_id, lambda key: ed.sees(sub.scope, sub.accounts, key),
                       lambda f: _wants(sub, f), _knobs(),
                       sees_any=lambda key: ed.sees(sub.scope, sub.accounts, key, any_scope=True),
                       project=lambda frame: _for(sub, frame))
    q = sub.q

    def expired() -> bool:
        return (actor is not None and time.time() >= actor.exp) or actor_token.moved(since_gen)

    last_ping_maps: tuple[dict[str, int], dict[str, int]] | None = None
    beat_num = 0

    def beat() -> bytes:
        nonlocal last_ping_maps, beat_num
        eid = ed.ping_eid(_ring, q.empty(), sub.open is not None, sub.lost or sub.cut)
        if not fresh_on:
            return ew.ping(time.time(), eid=eid)
        prev = None if beat_num % 3 == 0 else last_ping_maps
        beat_num += 1
        raw, last_ping_maps = _ping_delta(sub, shared_refresher, prev, eid)
        return raw

    try:
        if expired():
            return
        if granted_at is not None and (granted_at[0] != _ring.epoch
                                       or ed.ended_since(_ring, granted_at[1], lambda f: _wants(sub, f))):
            return
        notice = deploy_notice.frame()
        yield ew.CONNECTED if notice is None else ew.CONNECTED + ew.sse_frame({**notice, "__st": _now_ms()})
        for e in replay:
            if expired() or sub.cut:
                return
            if isinstance(e, ed.Resync):
                yield _resync(sub)
            elif isinstance(e, ed.Emit):
                yield ew.sse_out(e.frames)
            elif isinstance(e, ed.Head):
                yield ew.head(e.eid, opened_ms)
        yield beat()
        last_beat = time.monotonic()
        while True:
            if expired() or _closing or sub.cut or await request.is_disconnected() or (sub.ended and q.empty()):
                return
            if sub.lost:
                sub.lost = False
                yield _resync(sub)
            if fresh_on and time.monotonic() - last_beat >= _HEARTBEAT_S:
                yield beat()
                last_beat = time.monotonic()
            try:
                event = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if not fresh_on and time.monotonic() - last_beat >= _HEARTBEAT_S:
                    yield beat()
                    last_beat = time.monotonic()
                continue

            if isinstance(event, _Batch):
                delay = event.deadline - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                if sub.open is event:
                    sub.open = None
                frames = ed.coalesce(event)
                sub.coalesced += len(event) - len(frames)
                sub.batches += 1
            else:
                frames = [event]
            if sub.lost and not sub.cut:
                sub.lost = False
                yield _resync(sub)
            if expired() or sub.cut:
                return
            yield ew.sse_out(frames)
            sent = time.monotonic()
            if not fresh_on:
                last_beat = sent
            if write_telemetry.ENABLED:
                for f in frames:
                    if "api2_chat_message" in f:
                        write_telemetry.sse_sent((sent - getattr(f, "t", sent)) * 1000)
            if ed.first_key(frames[-1]) in ed.ENDS_STREAM:
                return
    finally:
        await unsubscribe(scope, q)


