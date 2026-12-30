from __future__ import annotations

import asyncio
import heapq
import itertools
import logging
import os
import time
from contextlib import contextmanager, nullcontext
from typing import Any, Awaitable, Callable, NamedTuple, Sequence

import cell_mode
import relay_coalesce
import unread_total_decide

log = logging.getLogger("of-relay.relay_cache")

_cache: dict[tuple[str, str, tuple], tuple[Any, float]] = {}
# A busted entry's last value: never a hit, only peek_held's answer for a caller past its deadline.
_held: dict[tuple[str, str, tuple], tuple[Any, float]] = {}

_active_fetches: dict[int, tuple[str, str, tuple]] = {}


def _fence_fetches(namespace: str, account_id: str, match: Callable[[tuple], bool] | None = None) -> None:
    if namespace in _serve_stale:
        relay_coalesce.forget(account_id, namespace)
    if namespace in _failure_hold:
        for lock_key in list(_failed):
            ns, aid, extras = lock_key.key
            if ns == namespace and aid == account_id and (match is None or match(extras)):
                _failed.pop(lock_key, None)
    for seq, (ns, aid, extras) in list(_active_fetches.items()):
        if ns == namespace and aid == account_id and (match is None or match(extras)):
            _active_fetches.pop(seq, None)


class _LockKey(NamedTuple):
    key: tuple[str, str, tuple]
    priority: str


# Guarded by _registry_lock so two coroutines can't both mint a lock for one key.
_locks: dict[_LockKey, asyncio.Lock] = {}
_registry_lock = asyncio.Lock()

# A caller queued on the key's lock while the fetch failed gets that failure instead of going upstream again (single-flight on errors).
_failed: dict[_LockKey, tuple[BaseException, float]] = {}
_failure_hold: dict[str, float] = {}


# Write fence: of two classes fetching one key, the one that STARTED later wins, whichever finishes last.
_fetch_seq = itertools.count()
_written: dict[tuple[str, str, tuple], int] = {}


def _fresh(e: BaseException) -> BaseException:
    try:
        c = type(e).__new__(type(e))
        c.args = e.args
        c.__dict__.update(e.__dict__)
        return c
    except Exception:
        return e

_hits: dict[str, int] = {}
_misses: dict[str, int] = {}
_stale_hits: dict[str, int] = {}
_refreshes: dict[str, int] = {}
_counters_since = time.monotonic()


def _record_hit(namespace: str) -> None:
    _hits[namespace] = _hits.get(namespace, 0) + 1


def _record_miss(namespace: str) -> None:
    _misses[namespace] = _misses.get(namespace, 0) + 1


def _record_refresh(namespace: str) -> None:
    _refreshes[namespace] = _refreshes.get(namespace, 0) + 1


# Keys carry free-form request values, so the cache is swept and capped or it grows for the life of the process.
_MAX_ENTRIES = 5000
_LOW_WATER_RATIO = 0.8
_SWEEP_INTERVAL_S = 60.0
_next_sweep_at = 0.0
_sweeps = 0
_ns_grace: dict[str, float] = {}
_serve_stale: dict[str, float] = {}


_held_for: dict[tuple[str, tuple], float] = {}
# Restored from disk, not yet re-read from OF: never held, dropped by the first failed fetch.
_unconfirmed: set[tuple[str, str, tuple]] = set()
_get_chat_dirty: dict[str, dict[int | None, int]] = {}


def is_get_chat_dirty(account_id: str, chat_id: int) -> bool:
    dirty = _get_chat_dirty.get(account_id)
    return bool(dirty and (None in dirty or chat_id in dirty))


def _mark_get_chat_dirty(account_id: str, match: Callable[[tuple], bool] | None) -> None:
    seq = next(_fetch_seq)
    wkey = ("list_chats", account_id, unread_total_decide.WINDOW_KEY)
    if match is None or wkey in _active_fetches.values():
        _get_chat_dirty[account_id] = {None: seq}
        return
    entry = _cache.get(wkey)
    if entry is None or not isinstance(entry[0], dict):
        return
    dirty = _get_chat_dirty.setdefault(account_id, {})
    if None in dirty:
        dirty[None] = seq
        return
    for row in unread_total_decide.window_rows(entry[0]):
        fid = unread_total_decide.window_fan_id(row)
        if fid is None:
            continue
        try:
            hit = match((fid,))
        except Exception:
            _get_chat_dirty[account_id] = {None: seq}
            return
        if hit:
            dirty[fid] = seq


def _clear_get_chat_dirty(account_id: str, written_seq: int) -> None:
    dirty = _get_chat_dirty.get(account_id)
    if not dirty:
        return
    for k, seq in list(dirty.items()):
        if seq < written_seq and dirty.get(k) == seq:
            dirty.pop(k, None)


def _dead(key: tuple[str, str, tuple], expires_at: float, now: float) -> bool:
    return expires_at + _ns_grace.get(key[0], 0.0) <= now


def _cells_hold() -> bool:
    return cell_mode.cells_on() or bool(os.environ.get("OI_LEGACY_CELL"))


def _holds(key: tuple[str, str, tuple]) -> bool:
    return (key[0], key[2]) in _held_for and _cells_hold()


def _held_dead(key: tuple[str, str, tuple], expires_at: float, now: float) -> bool:
    return _dead(key, expires_at, now) and (
        expires_at + _held_for.get((key[0], key[2]), 0.0) <= now or not _cells_hold()
    )


def _idle_lock(key: _LockKey) -> bool:
    lock = _locks.get(key)
    return lock is not None and not lock.locked() and not getattr(lock, "_waiters", None)


def _maintain(keep: tuple[str, str, tuple]) -> None:
    global _next_sweep_at, _sweeps
    now = time.monotonic()
    over_cap = len(_cache) + len(_held) > _MAX_ENTRIES
    if not over_cap and now < _next_sweep_at:
        return
    _next_sweep_at = now + _SWEEP_INTERVAL_S
    _sweeps += 1
    for k, entry in list(_cache.items()):
        if k != keep and _dead(k, entry[1], now):
            removed = _cache.pop(k, None)
            if removed is not None and k not in _unconfirmed and not _held_dead(k, removed[1], now):
                _held[k] = removed
    for k, entry in list(_held.items()):
        if k in _cache or _held_dead(k, entry[1], now):
            _held.pop(k, None)
    for k in list(_locks):
        if k.key != keep and k.key not in _cache and _idle_lock(k):
            _locks.pop(k, None)
    for k in list(_failed):
        if k not in _locks and _failed[k][1] + _failure_hold.get(k.key[0], 0.0) <= now:
            _failed.pop(k, None)
    active_keys = set(_active_fetches.values())
    for k in list(_written):
        if k not in _cache and k not in active_keys:
            _written.pop(k, None)
    _unconfirmed.intersection_update(_cache.keys())
    for aid in list(_get_chat_dirty):
        wkey = ("list_chats", aid, unread_total_decide.WINDOW_KEY)
        if wkey not in _cache and wkey not in active_keys:
            _get_chat_dirty.pop(aid, None)
    low_water = int(_MAX_ENTRIES * _LOW_WATER_RATIO)
    held_budget = _MAX_ENTRIES - low_water
    if over_cap:
        evicted = _evict_to(low_water, keep)
        if evicted:
            log.info("relay_cache.evicted count=%d cap=%d low_water=%d", evicted, _MAX_ENTRIES, low_water)
    else:
        _cap_protected(held_budget)


def _cap_protected(budget: int) -> None:
    protected = [entry for entry in _held.items() if _holds(entry[0])]
    excess = len(protected) - budget
    if excess <= 0:
        return
    for key, _entry in heapq.nsmallest(excess, protected, key=lambda e: e[1][1]):
        _held.pop(key, None)


def _evict_to(low_water: int, keep: tuple[str, str, tuple]) -> int:
    before = len(_cache) + len(_held)
    held_budget = _MAX_ENTRIES - low_water
    excess = before - low_water
    ordinary = [entry for entry in _held.items() if not _holds(entry[0])]
    dropped = heapq.nsmallest(excess, ordinary, key=lambda e: e[1][1])
    for key, _entry in dropped:
        _held.pop(key, None)

    ordinary_count = len(ordinary) - len(dropped)
    protected_count = len(_held) - ordinary_count
    candidates = sorted((e for e in _cache.items() if e[0] != keep), key=lambda e: e[1][1])
    for key, _entry in candidates:
        if len(_cache) + ordinary_count + min(protected_count, held_budget) <= low_water:
            break
        entry = _cache.pop(key, None)
        if entry is not None and _holds(key) and key not in _unconfirmed:
            _held[key] = entry
            protected_count += 1
        _unconfirmed.discard(key)
        for priority in ("user", "background"):
            lock_key = _LockKey(key, priority)
            if _idle_lock(lock_key):
                _locks.pop(lock_key, None)

    _cap_protected(held_budget)
    return before - len(_cache) - len(_held)


async def _get_or_make_lock(key: _LockKey) -> asyncio.Lock:
    async with _registry_lock:
        lock = _locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _locks[key] = lock
        return lock


# Account-scoped: a response that varies by X-Employee-Id must carry the employee id in key_extras.
async def get_or_fetch(
    namespace: str,
    account_id: str,
    key_extras: tuple,
    ttl_seconds: float,
    fetcher: Callable[[], Awaitable[Any]] | Callable[[], Any],
    *,
    bypass: bool = False,
    stale_while_revalidate: float | None = None,
) -> Any:
    key = (namespace, account_id, tuple(key_extras))
    if stale_while_revalidate is None:
        stale_while_revalidate = _serve_stale.get(namespace, 0.0)
    if stale_while_revalidate > _ns_grace.get(namespace, 0.0):
        _ns_grace[namespace] = float(stale_while_revalidate)

    if not bypass:
        entry = _cache.get(key)
        if entry is not None:
            value, expires_at = entry
            now = time.monotonic()
            if expires_at > now:
                _record_hit(namespace)
                return value
            if expires_at + stale_while_revalidate > now:
                _record_hit(namespace)
                _stale_hits[namespace] = _stale_hits.get(namespace, 0) + 1
                if key not in _revalidating:
                    _revalidating.add(key)
                    asyncio.create_task(
                        _revalidate(key, ttl_seconds, fetcher),
                        name=f"relay-cache-swr-{namespace}-{account_id}",
                    )
                return value
        if (namespace == "get_chat" and len(key_extras) == 1 and type(key_extras[0]) is int
                and relay_coalesce.priority_class() == "background"):
            import chat_window
            row = chat_window.live_chat_row(account_id, key_extras[0])
            if row is not None:
                _record_hit(namespace)
                return row

    return await _fetch_locked(key, ttl_seconds, fetcher, bypass=bypass)


_revalidating: set[tuple[str, str, tuple]] = set()


async def _revalidate(key: tuple[str, str, tuple], ttl_seconds: float, fetcher) -> None:
    try:
        # Own slot BEFORE the key lock: waiting for a slot while holding it deadlocks the slot holders queued on it.
        with relay_coalesce.background() if key in _unconfirmed else nullcontext():
            async with relay_coalesce.admission(own=True):
                await _fetch_locked(key, ttl_seconds, fetcher, bypass=False, revalidate=True)
    except Exception:
        log.warning("relay_cache swr refresh failed ns=%s account=%s", key[0], key[1], exc_info=True)
    finally:
        _revalidating.discard(key)


async def _fetch_locked(
    key: tuple[str, str, tuple], ttl_seconds: float, fetcher, *, bypass: bool, revalidate: bool = False,
) -> Any:
    namespace, account_id, _extras = key
    lkey = _LockKey(key, relay_coalesce.priority_class())
    lock = await _get_or_make_lock(lkey)
    arrived = time.monotonic()
    async with lock:
        failed = _failed.get(lkey)
        if failed is not None and failed[1] >= arrived:
            log.info("relay_cache %s account=%s: a queued caller gets the failure of the fetch it waited on "
                     "(%s; that first caller's retry policy decided it)",
                     namespace, account_id, type(failed[0]).__name__)
            raise _fresh(failed[0])
        if not bypass:
            entry = _cache.get(key)
            if entry is not None:
                value, expires_at = entry
                if expires_at > time.monotonic():
                    if not revalidate:
                        _record_hit(namespace)
                    return value

        if bypass or revalidate:
            _record_refresh(namespace)
        else:
            _record_miss(namespace)
        seq0 = next(_fetch_seq)
        _active_fetches[seq0] = key
        try:
            if asyncio.iscoroutinefunction(fetcher):
                value = await fetcher()
            else:
                # A sync fetcher takes a worker thread: a background read waits for its Creator's background lane first.
                async with relay_coalesce.admission():
                    value = await asyncio.to_thread(fetcher)
        except Exception as e:
            entry = _cache.get(key)
            if key in _unconfirmed or (namespace in _serve_stale and entry is not None
                                       and entry[1] <= time.monotonic()):
                _unconfirmed.discard(key)
                _cache.pop(key, None)
            if (namespace not in _failure_hold and namespace not in _serve_stale) or seq0 in _active_fetches:
                _failed[lkey] = (e, time.monotonic())
            raise
        finally:
            current = _active_fetches.pop(seq0, None) is not None
        _failed.pop(lkey, None)

        # Latest-wins: skip write-back if an invalidation landed or the other class's later-started fetch already wrote.
        if current and seq0 > _written.get(key, -1):
            _cache[key] = (value, time.monotonic() + float(ttl_seconds))
            _written[key] = seq0
            _unconfirmed.discard(key)
            if namespace == "list_chats" and _extras == unread_total_decide.WINDOW_KEY:
                _clear_get_chat_dirty(account_id, seq0)
        _maintain(keep=key)
        return value


def last_failure_at(namespace: str, account_id: str, key_extras: tuple) -> float | None:
    key = (namespace, account_id, key_extras)
    return max(
        (failed[1] for priority in ("user", "background")
         if (failed := _failed.get(_LockKey(key, priority))) is not None),
        default=None,
    )


@contextmanager
def write_fence(namespace: str, account_id: str, key_extras: Sequence[Any]):
    seq = next(_fetch_seq)
    _active_fetches[seq] = (namespace, account_id, tuple(key_extras))
    try:
        yield seq
    finally:
        _active_fetches.pop(seq, None)


def fence_holds(fence: int) -> bool:
    key = _active_fetches.get(fence)
    return key is not None and fence > _written.get(key, -1)


def put(namespace: str, account_id: str, key_extras: Sequence[Any], value: Any, ttl_seconds: float,
        *, fence: int | None = None, provisional: bool = False, unconfirmed: bool = False) -> bool:
    key = (namespace, account_id, tuple(key_extras))
    if fence is not None and (_active_fetches.get(fence) != key or fence <= _written.get(key, -1)):
        return False
    if provisional and peek_fresh(*key) is not None:
        return False
    _cache[key] = (value, time.monotonic() + (0 if provisional else ttl_seconds))
    (_unconfirmed.add if unconfirmed else _unconfirmed.discard)(key)
    if not provisional:
        written_seq = next(_fetch_seq) if fence is None else fence
        _written[key] = written_seq
        if not unconfirmed and namespace == "list_chats" and key[2] == unread_total_decide.WINDOW_KEY:
            _clear_get_chat_dirty(account_id, written_seq)
    _maintain(keep=key)
    return True


def retain(namespace: str, *, expired_for: float, failures_for: float | None = None) -> None:
    _ns_grace[namespace] = max(expired_for, _ns_grace.get(namespace, 0.0))
    if failures_for is not None:
        _failure_hold[namespace] = max(failures_for, _failure_hold.get(namespace, 0.0))


def serve_stale(namespace: str, grace: float) -> None:
    _serve_stale[namespace] = float(grace)
    _ns_grace[namespace] = max(float(grace), _ns_grace.get(namespace, 0.0))


def hold_for(namespace: str, key_extras: Sequence[Any], seconds: float) -> None:
    _held_for[(namespace, tuple(key_extras))] = float(seconds)


def peek_with_expiry(namespace: str, account_id: str, key_extras: tuple) -> tuple[Any, float] | None:
    return _cache.get((namespace, account_id, tuple(key_extras)))


def is_revalidating(namespace: str, account_id: str, key_extras: tuple) -> bool:
    return (namespace, account_id, tuple(key_extras)) in _revalidating


def is_unconfirmed(namespace: str, account_id: str, key_extras: tuple) -> bool:
    return (namespace, account_id, tuple(key_extras)) in _unconfirmed


def peek(namespace: str, account_id: str, key_extras: tuple) -> Any | None:
    entry = peek_with_expiry(namespace, account_id, key_extras)
    return entry[0] if entry is not None else None


def peek_fresh(namespace: str, account_id: str, key_extras: tuple) -> Any | None:
    entry = _cache.get((namespace, account_id, tuple(key_extras)))
    return entry[0] if entry is not None and entry[1] > time.monotonic() else None


def peek_held(namespace: str, account_id: str, key_extras: tuple) -> Any | None:
    key = (namespace, account_id, tuple(key_extras))
    entry = None if key in _unconfirmed else _cache.get(key) or _held.get(key)
    return entry[0] if entry is not None and not _held_dead(key, entry[1], time.monotonic()) else None


def export_live(namespace: str, key_extras: Sequence[Any], grace: float) -> list[tuple[str, Any, float]]:
    now_m, now_w = time.monotonic(), time.time()
    extras = tuple(key_extras)
    return [(aid, value, now_w + (expires_at - now_m))
            for (ns, aid, ex), (value, expires_at) in list(_cache.items())
            if ns == namespace and ex == extras and expires_at + grace > now_m]


# Call only after the DB commit (same for patch): before it, a concurrent miss can re-cache pre-commit state.
def invalidate(
    namespace: str,
    account_id: str,
    *,
    match: Callable[[tuple], bool] | None = None,
    keep_held: bool = False,
) -> int:
    # Keep the locks so invalidating during a fetch preserves single-flight.
    keep_held = keep_held and _cells_hold()
    _fence_fetches(namespace, account_id, match)
    if namespace == "get_chat":
        _mark_get_chat_dirty(account_id, match)
    removed = 0
    hit = lambda key: key[0] == namespace and key[1] == account_id and (match is None or match(key[2]))  # noqa: E731
    if not keep_held:
        for key in [k for k in list(_held) if hit(k)]:
            _held.pop(key, None)
    for key in [k for k in list(_cache) if hit(k)]:
        entry = _cache.pop(key, None)
        if keep_held and entry is not None and key not in _unconfirmed:
            _held[key] = entry
        _unconfirmed.discard(key)
        removed += 1
    if removed:
        log.debug(
            "relay_cache.invalidate ns=%s account=%s removed=%d",
            namespace, account_id, removed,
        )
    return removed


class Expired(NamedTuple):
    value: Any


def patch(
    namespace: str,
    account_id: str,
    fn: Callable[[tuple, Any], Any],
) -> None:
    _fence_fetches(namespace, account_id)
    for store in (_cache, _held):
        for key in [k for k in list(store) if k[0] == namespace and k[1] == account_id]:
            entry = store.get(key)
            if entry is None:
                continue
            if key in _unconfirmed:
                store.pop(key, None)
                _unconfirmed.discard(key)
                continue
            value, expires_at = entry
            try:
                new_value = fn(key[2], value)
            except Exception:
                log.warning("relay_cache.patch fn failed ns=%s account=%s", namespace, account_id, exc_info=True)
                new_value = None
            if new_value is None:
                store.pop(key, None)
            elif isinstance(new_value, Expired):
                store[key] = (new_value.value, min(expires_at, time.monotonic()))
            else:
                store[key] = (new_value, expires_at)


_MONEY_FEED_NAMESPACES = ("notifications", "notifications_count", "chat_pinned", "payouts", "chat_media", "get_user")


def invalidate_money_feeds(account_id: str) -> int:
    removed = 0
    for namespace in _MONEY_FEED_NAMESPACES:
        removed += invalidate(namespace, account_id)
    return removed


def invalidate_user(account_id: str, user_id: int | str | None = None) -> int:
    if user_id is None:
        return invalidate("get_user", account_id)
    sid = str(user_id)
    return invalidate("get_user", account_id, match=lambda ex: ex[0] == sid or not ex[0].isdigit())


def invalidate_account(account_id: str) -> int:
    to_drop = [key for key in list(_cache) if key[1] == account_id]
    namespaces = {key[0] for key in to_drop}
    namespaces.update(ns for ns, aid, _ in list(_active_fetches.values()) if aid == account_id)
    namespaces.update(ns for (ns, aid, _), _ in _locks if aid == account_id)
    namespaces.update(ns for (ns, aid, _), _ in _failed if aid == account_id and ns in _failure_hold)
    for ns in namespaces:
        _fence_fetches(ns, account_id)
    for key in to_drop:
        _cache.pop(key, None)
        _unconfirmed.discard(key)
    for key in [k for k in list(_held) if k[1] == account_id]:
        _held.pop(key, None)
    _get_chat_dirty.pop(account_id, None)
    if to_drop:
        log.debug(
            "relay_cache.invalidate_account account=%s removed=%d",
            account_id, len(to_drop),
        )
    return len(to_drop)


async def log_stats() -> None:
    uptime_s = int(time.monotonic() - _counters_since)
    for ns, c in sorted(stats()["namespaces"].items()):
        log.info("relay_cache_stats ns=%s hits=%d stale_hits=%d misses=%d refreshes=%d uptime_s=%d",
                 ns, c["hits"], c["stale_hits"], c["misses"], c["refreshes"], uptime_s)


def stats() -> dict[str, Any]:
    """Snapshot of hit/miss counters + current entry counts.

    `stale_hits` is a subset of `hits` (SWR serves); `misses` are blocking fetches only; `refreshes` are bypass
    reads + SWR revalidations, so hits / (hits + misses) is the hit rate callers see.

    Exposed via /admin/_debug/relay-cache-stats. Useful for tuning TTLs
    once Stage C wires real namespaces in — a namespace with 0 hits
    after a warm-up window is either keyed wrong (per-employee data
    cached account-wide?) or has TTL=0 / always-bypass callers.
    """
    namespaces = set(_hits) | set(_misses) | set(_refreshes)
    per_ns: dict[str, dict[str, int]] = {}
    for ns in namespaces:
        per_ns[ns] = {
            "hits": _hits.get(ns, 0),
            "stale_hits": _stale_hits.get(ns, 0),
            "misses": _misses.get(ns, 0),
            "refreshes": _refreshes.get(ns, 0),
        }
    entries_per_ns: dict[str, int] = {}
    for (ns, _aid, _extras) in list(_cache):
        entries_per_ns[ns] = entries_per_ns.get(ns, 0) + 1
    return {
        "namespaces": per_ns,
        "entries": entries_per_ns,
        "total_entries": len(_cache),
        "total_locks": len(_locks),
        "sweeps": _sweeps,
    }
