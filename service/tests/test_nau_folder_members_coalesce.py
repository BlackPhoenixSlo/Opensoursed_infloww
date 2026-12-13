#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from automations import autoreply  # noqa: E402


class _SlowListOF:
    def __init__(self, lists: dict[int, list[int]], delay_s: float = 0.05):
        self.lists = lists
        self.delay_s = delay_s
        self.calls: list[int] = []
        self._lock = threading.Lock()

    def list_users_in(self, list_id, *, limit: int = 100, offset: int = 0) -> dict:
        if offset == 0:
            time.sleep(self.delay_s)
            with self._lock:
                self.calls.append(int(list_id))
        rows = [{"id": uid} for uid in self.lists.get(int(list_id), [])]
        page = rows[offset:offset + limit]
        return {"list": page, "hasMore": offset + len(page) < len(rows)}


async def case_concurrent_folder_reads_coalesce_to_one_crawl():
    autoreply._folder_cache.clear()
    autoreply._folder_failed.clear()
    autoreply._folder_partial.clear()
    aid = "nau_fmc_herd"
    fake = _SlowListOF({101: [1, 2, 3, 4]}, delay_s=0.06)

    results = await asyncio.gather(*(autoreply._folder_members(aid, fake, (101,)) for _ in range(4)))
    assert all(r == frozenset({1, 2, 3, 4}) for r in results), results
    assert len(fake.calls) == 1, f"expected 1 coalesced crawl for 4 concurrent callers, got {len(fake.calls)}"


async def case_overlapping_list_sets_reuse_per_list_cache():
    autoreply._folder_cache.clear()
    autoreply._folder_failed.clear()
    autoreply._folder_partial.clear()
    aid = "nau_fmc_overlap"
    fake = _SlowListOF({201: [10, 11], 202: [20, 21], 301: [30], 302: [31]}, delay_s=0.0)

    both = await autoreply._folder_members(aid, fake, (201, 202))
    assert both == frozenset({10, 11, 20, 21}), both
    assert fake.calls == [201, 202], fake.calls

    one = await autoreply._folder_members(aid, fake, (201,))
    assert one == frozenset({10, 11}), one
    assert fake.calls == [201, 202], f"expected 0 extra calls for already-cached list 201, got {fake.calls}"

    only301 = await autoreply._folder_members(aid, fake, (301,))
    assert only301 == frozenset({30}), only301
    pair3 = await autoreply._folder_members(aid, fake, (301, 302))
    assert pair3 == frozenset({30, 31}), pair3
    assert fake.calls == [201, 202, 301, 302], f"expected list 301 reused without re-crawl, got {fake.calls}"


async def case_combined_cache_inherits_oldest_per_list_stamp():
    autoreply._folder_cache.clear()
    autoreply._folder_failed.clear()
    autoreply._folder_partial.clear()
    aid = "nau_fmc_ttl"
    fake = _SlowListOF({401: [1, 2], 402: [3]}, delay_s=0.0)
    old_ts = time.monotonic() - 290.0
    autoreply._folder_cache[(aid, (401,))] = (old_ts, frozenset({1, 2}))

    got = await autoreply._folder_members(aid, fake, (401, 402))
    assert got == frozenset({1, 2, 3}), got
    assert fake.calls == [402], fake.calls
    combined_ts, _ = autoreply._folder_cache[(aid, (401, 402))]
    assert combined_ts == old_ts, f"combined stamp must be oldest list stamp ({old_ts}), got {combined_ts}"

    fake.lists[401] = [1]
    autoreply._folder_cache[(aid, (401,))] = (time.monotonic() - 305.0, frozenset({1, 2}))
    autoreply._folder_cache[(aid, (401, 402))] = (time.monotonic() - 305.0, frozenset({1, 2, 3}))
    refreshed = await autoreply._folder_members(aid, fake, (401, 402))
    assert refreshed == frozenset({1, 3}), refreshed
    assert fake.calls == [402, 401], f"expected only expired list 401 re-crawled, got {fake.calls}"


async def case_failure_and_leader_cancel_coalesce_and_clean_inflight():
    autoreply._folder_cache.clear()
    autoreply._folder_failed.clear()
    autoreply._folder_partial.clear()
    aid = "nau_fmc_fail_cancel"

    class _FailOnceOF:
        def __init__(self):
            self.calls = 0

        def list_users_in(self, *_a, **_k):
            time.sleep(0.05)
            self.calls += 1
            raise RuntimeError("boom")

    failing = _FailOnceOF()
    res = await asyncio.gather(*(autoreply._folder_members(aid, failing, (501,)) for _ in range(4)))
    assert all(r is None for r in res), res
    assert failing.calls == 1, f"expected 1 coalesced failing crawl, got {failing.calls}"

    slow = _SlowListOF({502: [7, 8]}, delay_s=0.08)
    t1 = asyncio.create_task(autoreply._folder_members(aid, slow, (502,)))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(autoreply._folder_members(aid, slow, (502,)))
    await asyncio.sleep(0.01)
    t1.cancel()
    try:
        await t1
    except asyncio.CancelledError:
        pass
    got = await t2
    assert got == frozenset({7, 8}), got
    assert slow.calls == [502], f"cancelling leader must not start duplicate crawl, got {slow.calls}"
    loop = asyncio.get_running_loop()
    assert not autoreply._folder_inflight.get(loop), autoreply._folder_inflight.get(loop)


if __name__ == "__main__":
    _harness.run(
        case_concurrent_folder_reads_coalesce_to_one_crawl,
        case_overlapping_list_sets_reuse_per_list_cache,
        case_combined_cache_inherits_oldest_per_list_stamp,
        case_failure_and_leader_cancel_coalesce_and_clean_inflight,
    )
