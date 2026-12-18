#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402

import read_cache  # noqa: E402
import read_cache_load  # noqa: E402

T = ("rc_load_t",)


def _fetcher(value, gate: asyncio.Event | None = None, exc: BaseException | None = None):
    calls = []

    async def fetch():
        calls.append(1)
        if gate is not None:
            await gate.wait()
        if exc is not None:
            raise exc
        return value

    return fetch, calls


def case_hit_skips_fetch():
    read_cache.invalidate_all()

    async def go():
        fetch, calls = _fetcher({"n": 1})
        assert await read_cache_load.load(T, ("hit",), fetch) == {"n": 1}
        assert await read_cache_load.load(T, ("hit",), fetch) == {"n": 1}
        return calls

    assert len(asyncio.run(go())) == 1


def case_concurrent_miss_shares_one_fetch():
    read_cache.invalidate_all()

    async def go():
        gate = asyncio.Event()
        fetch, calls = _fetcher([1, 2], gate)
        waiters = [asyncio.ensure_future(read_cache_load.load(T, ("share",), fetch)) for _ in range(4)]
        await asyncio.sleep(0)
        gate.set()
        return await asyncio.gather(*waiters), calls

    results, calls = asyncio.run(go())
    assert len(calls) == 1, calls
    assert all(r == [1, 2] for r in results)
    assert not read_cache_load._flights


def case_cancelled_leader_does_not_cancel_shared_fetch():
    read_cache.invalidate_all()

    async def go():
        gate = asyncio.Event()
        fetch, calls = _fetcher("v", gate)
        leader = asyncio.ensure_future(read_cache_load.load(T, ("cancel",), fetch))
        await asyncio.sleep(0)
        follower = asyncio.ensure_future(read_cache_load.load(T, ("cancel",), fetch))
        await asyncio.sleep(0)
        leader.cancel()
        gate.set()
        return await follower, calls

    value, calls = asyncio.run(go())
    assert value == "v" and len(calls) == 1


def case_exception_not_cached_and_flight_cleared():
    read_cache.invalidate_all()

    async def go():
        bad, _ = _fetcher(None, exc=RuntimeError("boom"))
        try:
            await read_cache_load.load(T, ("exc",), bad)
        except RuntimeError:
            pass
        else:
            raise AssertionError("exception swallowed")
        assert not read_cache_load._flights
        assert read_cache.get(T, ("exc",)) == (False, None)
        good, calls = _fetcher("ok")
        return await read_cache_load.load(T, ("exc",), good), calls

    value, calls = asyncio.run(go())
    assert value == "ok" and len(calls) == 1


def case_stamp_change_during_fetch_skips_store_and_starts_new_flight():
    read_cache.invalidate_all()

    async def go():
        gate = asyncio.Event()
        fetch, calls = _fetcher("old", gate)
        first = asyncio.ensure_future(read_cache_load.load(T, ("stamp",), fetch))
        await asyncio.sleep(0)
        read_cache.invalidate_tables(T)
        fresh, fresh_calls = _fetcher("new")
        second = await read_cache_load.load(T, ("stamp",), fresh)
        gate.set()
        assert await first == "old"
        assert read_cache.get(T, ("stamp",)) == (True, "new")
        return second, calls, fresh_calls

    second, calls, fresh_calls = asyncio.run(go())
    assert second == "new" and len(calls) == 1 and len(fresh_calls) == 1


def case_cacheable_false_returns_value_without_store():
    read_cache.invalidate_all()

    async def go():
        fetch, calls = _fetcher("partial")
        assert await read_cache_load.load(T, ("nostore",), fetch, cacheable=lambda _v: False) == "partial"
        assert read_cache.get(T, ("nostore",)) == (False, None)
        return calls

    assert len(asyncio.run(go())) == 1


def case_per_account_fetches_only_misses_and_caches_default():
    read_cache.invalidate_all()
    asked: list[list[str]] = []

    async def fetch(miss):
        asked.append(list(miss))
        return {aid: aid.upper() for aid in miss if aid != "c"}

    async def go():
        key = lambda aid: ("pa", aid)  # noqa: E731
        first = await read_cache_load.load_per_account(T, ["b", "a", "b", "c"], key, fetch, default="-")
        second = await read_cache_load.load_per_account(T, ["a", "c", "d"], key, fetch, default="-")
        return first, second

    first, second = asyncio.run(go())
    assert first == {"b": "B", "a": "A", "c": "-"} and list(first) == ["b", "a", "c"]
    assert second == {"a": "A", "c": "-", "d": "D"}
    assert asked == [["b", "a", "c"], ["d"]], asked


_harness.run()
