#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT / "service"))

from service.relay_cache import (  # noqa: E402
    get_or_fetch,
    invalidate,
    invalidate_account,
    invalidate_money_feeds,
    stats,
)


async def main() -> None:
    calls = 0

    async def fetcher():
        nonlocal calls
        calls += 1
        return {"x": 1}

    v = await get_or_fetch("ns", "acc1", (), 60, fetcher)
    assert v == {"x": 1} and calls == 1, f"case1: {v} calls={calls}"

    calls = 0

    async def slow_fetcher():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return calls

    results = await asyncio.gather(*[
        get_or_fetch("ns2", "acc1", (), 60, slow_fetcher) for _ in range(5)
    ])
    assert calls == 1, f"case2: calls={calls}"
    assert all(r == 1 for r in results), f"case2 results: {results}"

    n = invalidate("ns", "acc1")
    assert n >= 1, f"case3: should have removed at least one entry, got {n}"

    def sync_fetcher():
        return "sync-result"

    v = await get_or_fetch("ns3", "acc1", (), 60, sync_fetcher)
    assert v == "sync-result", f"case4: {v}"

    calls = 0

    async def f5():
        nonlocal calls
        calls += 1
        return calls

    await get_or_fetch("ns5", "acc1", (), 60, f5)
    await get_or_fetch("ns5", "acc1", (), 60, f5, bypass=True)
    assert calls == 2, f"case5: calls={calls}"

    calls = 0

    async def boom():
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    for _ in range(2):
        try:
            await get_or_fetch("ns6", "acc1", (), 60, boom)
        except RuntimeError:
            pass
    assert calls == 2, f"case6: calls={calls}"

    await get_or_fetch("ns7", "accA", (), 60, lambda: "A")
    await get_or_fetch("ns7", "accB", (), 60, lambda: "B")
    invalidate("ns7", "accA")
    again = await get_or_fetch("ns7", "accB", (), 60, lambda: "FRESH")
    assert again == "B", f"case7: invalidate leaked across accounts, got {again}"

    await get_or_fetch("ns8", "acc1", ("a",), 60, lambda: 1)
    await get_or_fetch("ns8", "acc1", ("b",), 60, lambda: 2)
    n = invalidate("ns8", "acc1", match=lambda extras: extras == ("a",))
    assert n == 1, f"case8 match: expected 1 removed, got {n}"
    v = await get_or_fetch("ns8", "acc1", ("b",), 60, lambda: 999)
    assert v == 2, f"case8: ('b',) should still be cached, got {v}"

    s = stats()
    assert "namespaces" in s and "total_entries" in s, f"case9 shape: {s}"
    assert s["namespaces"].get("ns", {}).get("hits", 0) >= 0, f"case9 hits: {s}"

    await get_or_fetch("list_chats", "accDrop", (), 60, lambda: "chats")
    await get_or_fetch("my_settings", "accDrop", (), 60, lambda: "settings")
    await get_or_fetch("init", "accDrop", ("x",), 60, lambda: "init")
    await get_or_fetch("list_chats", "accKeep", (), 60, lambda: "keep")
    n = invalidate_account("accDrop")
    assert n == 3, f"case10: expected 3 entries dropped across namespaces, got {n}"
    assert await get_or_fetch("list_chats", "accDrop", (), 60, lambda: "FRESH") == "FRESH", "case10: list_chats not dropped"
    assert await get_or_fetch("my_settings", "accDrop", (), 60, lambda: "FRESH") == "FRESH", "case10: my_settings not dropped"
    assert await get_or_fetch("list_chats", "accKeep", (), 60, lambda: "LEAK") == "keep", "case10: leaked across accounts"
    assert invalidate_account("accNeverSeen") == 0, "case10: phantom account should remove 0"

    for ns in ("notifications", "notifications_count"):
        await get_or_fetch(ns, "accMoney", (), 60, lambda: "stale")
    await get_or_fetch("list_chats", "accMoney", (), 60, lambda: "chats")
    await get_or_fetch("notifications", "accOther", (), 60, lambda: "other")

    n = invalidate_money_feeds("accMoney")
    assert n == 2, f"case11: expected the money pair dropped, got {n}"
    for ns in ("notifications", "notifications_count"):
        got = await get_or_fetch(ns, "accMoney", (), 60, lambda: "FRESH")
        assert got == "FRESH", f"case11: {ns} survived the money bust ({got})"
    assert await get_or_fetch("list_chats", "accMoney", (), 60, lambda: "LEAK") == "chats", \
        "case11: busted a namespace that has nothing to do with money"
    assert await get_or_fetch("notifications", "accOther", (), 60, lambda: "LEAK") == "other", \
        "case11: leaked across accounts"

    calls = 0

    async def slow_boom():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        raise RuntimeError(f"boom {calls}")

    got = await asyncio.gather(*[
        get_or_fetch("ns12", "acc1", (), 60, slow_boom) for _ in range(5)
    ], return_exceptions=True)
    assert calls == 1, f"case12: queued callers went upstream again, calls={calls}"
    assert [str(e) for e in got] == ["boom 1"] * 5, f"case12: {got}"
    assert len({id(e) for e in got}) == 5 and all(type(e) is RuntimeError for e in got), \
        "case12: each waiter raises its own copy of the failure (no shared traceback)"
    from fastapi import HTTPException
    from service import relay_cache as _rc0
    h = _rc0._fresh(HTTPException(status_code=502, detail={"upstream_status": "proxy_unreachable"}))
    assert (type(h), h.status_code, h.detail) == (HTTPException, 502, {"upstream_status": "proxy_unreachable"}), h
    try:
        await get_or_fetch("ns12", "acc1", (), 60, slow_boom)
    except RuntimeError as e:
        assert str(e) == "boom 2", f"case12: a later caller got the old failure: {e}"
    assert calls == 2, f"case12: a later caller did not fetch, calls={calls}"
    assert await get_or_fetch("ns12", "acc1", (), 60, lambda: "ok") == "ok", "case12: no recovery"
    from service import relay_cache as _rc
    assert ("ns12", "acc1", ()) not in _rc._failed, "case12: a success left the failure behind"

    with patch.dict("os.environ", {"OI_CELL_MAP": "", "OI_LEGACY_CELL": ""}):
        _rc.put("list_chats", "single-box", (), "rows", 60)
        invalidate("list_chats", "single-box", keep_held=True)
        single_box_held = _rc.peek_held("list_chats", "single-box", ())
    with patch.dict("os.environ", {"OI_CELL_MAP": "test"}), patch.object(_rc, "_MAX_ENTRIES", 10):
        for i in range(25):
            _rc.put("list_chats", "held-cap", (i,), i, 60)
            invalidate("list_chats", "held-cap", keep_held=True)
        entries = len(_rc._cache) + len(_rc._held)
        assert _rc.peek_held("list_chats", "held-cap", (24,)) == 24
    assert (single_box_held, entries <= 10) == (None, True), (single_box_held, entries)

    with patch.dict("os.environ", {"OI_CELL_MAP": "test"}):
        await held_cases(_rc)
    await stats_line_cases(_rc)
    print("[relay_cache] all cases passed")


async def stats_line_cases(_rc) -> None:
    import logging
    import re
    rx = re.compile(r"^relay_cache_stats ns=(\S+) hits=(\d+) stale_hits=(\d+) misses=(\d+) refreshes=(\d+) "
                    r"uptime_s=(\d+)$")
    with patch.dict(_rc._hits, {"stat_ns": 7}, clear=True), patch.dict(_rc._misses, {"stat_ns": 3}, clear=True), \
            patch.dict(_rc._stale_hits, {"stat_ns": 2}, clear=True), \
            patch.dict(_rc._refreshes, {"stat_ns": 4, "only_refresh": 1}, clear=True), \
            patch.object(_rc, "_counters_since", _rc.time.monotonic() - 125.4), \
            patch.object(_rc.log, "info") as info:
        await _rc.log_stats()
    lines = sorted(call.args[0] % call.args[1:] for call in info.call_args_list)
    assert lines == ["relay_cache_stats ns=only_refresh hits=0 stale_hits=0 misses=0 refreshes=1 uptime_s=125",
                     "relay_cache_stats ns=stat_ns hits=7 stale_hits=2 misses=3 refreshes=4 uptime_s=125"], lines
    assert all(rx.match(ln) for ln in lines), lines
    assert logging.getLogger("of-relay.relay_cache") is _rc.log


async def held_cases(_rc) -> None:
    import time as _t
    _rc.retain("ns13", expired_for=60, failures_for=0)
    await get_or_fetch("ns13", "acc1", ("w",), 60, lambda: {"rows": [1]})
    assert invalidate("ns13", "acc1", keep_held=True) == 1
    assert _rc.peek("ns13", "acc1", ("w",)) is None, "case13: a soft bust still answers peek"
    assert _rc.peek_held("ns13", "acc1", ("w",)) == {"rows": [1]}, "case13: soft bust lost the held copy"
    _rc.patch("ns13", "acc1", lambda _k, v: {"rows": v["rows"] + [2]})
    assert _rc.peek_held("ns13", "acc1", ("w",)) == {"rows": [1, 2]}, "case13: socket patch skipped the held copy"
    assert await get_or_fetch("ns13", "acc1", ("w",), 60, lambda: {"rows": [9]}) == {"rows": [9]}, \
        "case13: a held copy answered a normal read"
    invalidate("ns13", "acc1", keep_held=True)
    invalidate("ns13", "acc1")
    assert _rc.peek_held("ns13", "acc1", ("w",)) is None, "case13: a hard bust kept the held copy"
    _rc._held[("ns13", "acc1", ("old",))] = ({"rows": []}, _t.monotonic() - 61)
    assert _rc.peek_held("ns13", "acc1", ("old",)) is None, "case13: held past TTL + grace"


if __name__ == "__main__":
    asyncio.run(main())
    sys.exit(0)
