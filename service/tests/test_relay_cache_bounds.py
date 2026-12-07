#!/usr/bin/env python3
import _harness

import relay_cache as rc  # noqa: E402


def _reset(cap: int = 5000) -> None:
    rc._cache.clear()
    rc._locks.clear()
    rc._failed.clear()
    rc._ns_grace.clear()
    rc._MAX_ENTRIES = cap
    rc._next_sweep_at = rc.time.monotonic() + 3600
    rc._sweeps = 0


async def _put(ns: str, aid: str, extras: tuple, ttl: float, swr: float = 0.0) -> None:
    await rc.get_or_fetch(ns, aid, extras, ttl, lambda: {"k": extras},
                          stale_while_revalidate=swr)


def _expire(ns: str, aid: str) -> None:
    for k, (v, _exp) in list(rc._cache.items()):
        if k[0] == ns and k[1] == aid:
            rc._cache[k] = (v, 0.0)


def _sweep_due() -> None:
    rc._next_sweep_at = 0.0


async def case_the_interval_sweep_drops_expired_entries_and_their_locks_only():
    _reset()
    for day in range(20):
        await _put("payouts", "A", (f"2026-10-{day:02d}",), 60)
    await _put("payouts", "B", ("2026-10-01",), 60)
    await _put("me_stats", "A", ("x",), 60)
    _expire("payouts", "A")
    await _put("payouts", "A", ("between-sweeps",), 60)
    assert rc._sweeps == 0 and len(rc._cache) == 23, "a miss between sweeps scanned"
    _sweep_due()
    await _put("payouts", "A", ("fresh",), 60)
    assert rc._sweeps == 1
    a_keys = sorted(k[2] for k in rc._cache if k[:2] == ("payouts", "A"))
    assert a_keys == [("between-sweeps",), ("fresh",)], a_keys
    assert sorted(k.key[2] for k in rc._locks if k.key[:2] == ("payouts", "A")) == a_keys
    assert ("payouts", "B", ("2026-10-01",)) in rc._cache, "a live entry was swept"
    assert ("me_stats", "A", ("x",)) in rc._cache, "a live entry was swept"
    assert rc._next_sweep_at > rc.time.monotonic() + rc._SWEEP_INTERVAL_S - 5


async def case_an_entry_inside_its_stale_window_is_not_dead():
    _reset()
    await _put("list_chats", "A", ("old",), 30, swr=600)
    k = ("list_chats", "A", ("old",))
    v, _ = rc._cache[k]
    rc._cache[k] = (v, rc.time.monotonic() - 10)
    _sweep_due()
    await _put("list_chats", "A", ("new",), 30, swr=600)
    assert k in rc._cache, "a stale-servable entry was swept"
    rc._cache[k] = (v, rc.time.monotonic() - 700)
    _sweep_due()
    await _put("list_chats", "A", ("newer",), 30, swr=600)
    assert k not in rc._cache


async def case_a_held_for_key_outlives_its_stale_window_for_peek_held_only():
    _reset()
    rc._held.clear()
    rc.hold_for("list_chats", ("win",), 3600)
    try:
        await _put("list_chats", "A", ("win",), 600, swr=600)
        await _put("list_chats", "A", ("page2",), 600, swr=600)
        win, page2 = ("list_chats", "A", ("win",)), ("list_chats", "A", ("page2",))
        now = rc.time.monotonic()
        for k in (win, page2):
            rc._cache[k] = (rc._cache[k][0], now - 1800)
        _sweep_due()
        await _put("me_stats", "A", ("x",), 60)
        assert win not in rc._cache and page2 not in rc._cache, "past its stale window: never a hit"
        assert rc.peek("list_chats", "A", ("win",)) is None, "raw peek (the 429 path) sees no held copy"
        assert rc.peek_held("list_chats", "A", ("win",)) == {"k": ("win",)}, "held for the deadline path"
        assert rc.peek_held("list_chats", "A", ("page2",)) is None and page2 not in rc._held
        rc._held[win] = (rc._held[win][0], now - 3600 - 1)
        assert rc.peek_held("list_chats", "A", ("win",)) is None, "past hold_for: gone"
        _sweep_due()
        await _put("me_stats", "A", ("y",), 60)
        assert win not in rc._held
    finally:
        rc._held_for.pop(("list_chats", ("win",)), None)
        rc._held.clear()


async def case_a_held_for_key_survives_cap_eviction_for_peek_held():
    _reset(cap=100)
    rc._held.clear()
    rc.hold_for("list_chats", ("win",), 3600)
    try:
        await _put("list_chats", "A", ("win",), 600, swr=600)
        for i in range(101):
            await _put("me_stats", f"live{i}", ("x",), 6000 + i)
        assert ("list_chats", "A", ("win",)) not in rc._cache, "evicted first: soonest to expire"
        assert rc.peek_held("list_chats", "A", ("win",)) == {"k": ("win",)}, "cap eviction dropped a held_for key"
        assert len(rc._held) == 1, "only held_for keys move to _held on eviction"
        for i in range(101, 400):
            await _put("me_stats", f"live{i}", ("x",), 6000 + i)
        assert rc.peek_held("list_chats", "A", ("win",)) == {"k": ("win",)}, "later cap sweeps dropped it"
    finally:
        rc._held_for.pop(("list_chats", ("win",)), None)
        rc._held.clear()


async def case_held_for_values_are_capped_and_outlast_other_held_values():
    _reset(cap=10)
    rc._held.clear()
    rc.hold_for("list_chats", ("win",), 3600)
    try:
        now = rc.time.monotonic()
        for i in range(25):
            rc._held[("list_chats", f"a{i}", ("win",))] = ({}, now + i)
        rc._held[("list_chats", "A", ("page2",))] = ({}, now + 100)
        await _put("me_stats", "A", ("x",), 60)
        assert ("list_chats", "A", ("page2",)) not in rc._held, "other held values go first"
        assert sorted(int(k[1][1:]) for k in rc._held) == list(range(15, 25)), "held_for values capped, oldest first"
    finally:
        rc._held_for.pop(("list_chats", ("win",)), None)
        rc._held.clear()


async def case_crossing_the_cap_evicts_to_low_water_and_the_next_100_misses_sweep_at_most_once():
    cap, low = 1000, 800
    _reset(cap=cap)
    for i in range(50):
        await _put("payouts", f"acct{i}", ("d",), 60)
        _expire("payouts", f"acct{i}")
    for i in range(951):
        await _put("me_stats", f"live{i}", ("x",), 100 + i)
        assert len(rc._cache) <= cap, len(rc._cache)
    assert rc._sweeps == 1, rc._sweeps
    assert not any(k[0] == "payouts" for k in rc._cache), "dead entries survived the sweep"
    kept = sorted(int(k[1][4:]) for k in rc._cache)
    assert kept == list(range(951 - low, 951)), "not evicted to low water, soonest-to-expire first"
    assert len(rc._locks) == low, len(rc._locks)
    before = rc._sweeps
    for i in range(951, 1051):
        await _put("me_stats", f"live{i}", ("x",), 100 + i)
    assert rc._sweeps - before <= 1, f"{rc._sweeps - before} full sweeps for 100 misses"
    assert len(rc._cache) == low + 100, len(rc._cache)


async def case_a_held_lock_is_never_dropped():
    _reset(cap=5)
    await _put("payouts", "A", ("held",), 60)
    key = rc._LockKey(("payouts", "A", ("held",)), "user")
    held = rc._locks[key]
    _expire("payouts", "A")
    async with held:
        for i in range(10):
            _sweep_due()
            await _put("payouts", "A", (f"n{i}",), 60)
        assert rc._locks.get(key) is held, "a held lock was dropped"


async def case_a_failed_fetch_is_swept_with_its_lock():
    _reset()

    def boom():
        raise RuntimeError("dead proxy")

    for q in ("a", "an", "ann"):
        try:
            await rc.get_or_fetch("list_chats", "A", (q,), 30, boom)
        except RuntimeError:
            pass
    assert len(rc._failed) == 3, rc._failed
    _sweep_due()
    await _put("me_stats", "A", ("x",), 60)
    assert not rc._failed, f"failures outlived their locks: {list(rc._failed)}"


_harness.run()
