import _harness

import time

import relay_cache


def _reset():
    for store in (
        relay_cache._cache,
        relay_cache._held,
        relay_cache._locks,
        relay_cache._failed,
        relay_cache._written,
        relay_cache._active_fetches,
        relay_cache._unconfirmed,
        relay_cache._revalidating,
        relay_cache._hits,
        relay_cache._misses,
    ):
        store.clear()
    relay_cache._next_sweep_at = 0.0


def case_written_survives_eviction_while_within_ttl_or_active_fetch():
    orig_mono = time.monotonic
    _reset()
    try:
        now = [1000.0]
        time.monotonic = lambda: now[0]
        with relay_cache.write_fence("chats", "a1", ("k",)) as slow_seq:
            relay_cache.put("chats", "a1", ("k",), "newer", 30.0)
            assert relay_cache.fence_holds(slow_seq) is False
            relay_cache._cache.pop(("chats", "a1", ("k",)), None)
            now[0] += 5.0
            relay_cache._next_sweep_at = 0.0
            relay_cache._maintain(keep=("other", "a1", ()))
            assert relay_cache.fence_holds(slow_seq) is False
            assert relay_cache.put("chats", "a1", ("k",), "stale", 30.0, fence=slow_seq) is False
            assert relay_cache.peek("chats", "a1", ("k",)) is None

            now[0] += 100.0
            relay_cache._next_sweep_at = 0.0
            relay_cache._maintain(keep=("other", "a1", ()))
            assert relay_cache.fence_holds(slow_seq) is False

        relay_cache._next_sweep_at = 0.0
        relay_cache._maintain(keep=("other", "a1", ()))
        assert ("chats", "a1", ("k",)) not in relay_cache._written
    finally:
        time.monotonic = orig_mono
        _reset()


def case_written_dropped_once_no_fetch_is_in_flight():
    orig_mono = time.monotonic
    _reset()
    try:
        now = [2000.0]
        time.monotonic = lambda: now[0]
        key = ("chats", "a1", ("hot",))
        relay_cache.put("chats", "a1", ("hot",), "v1", 60.0)
        relay_cache._cache.pop(key, None)
        now[0] += 10.0
        relay_cache._next_sweep_at = 0.0
        relay_cache._maintain(keep=("other", "a1", ()))
        assert key not in relay_cache._written
    finally:
        time.monotonic = orig_mono
        _reset()


_harness.run()
