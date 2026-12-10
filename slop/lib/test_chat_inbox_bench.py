import importlib

import pytest

from slop.lib.chat_inbox_bench import (PEEK_ID, cold_verdict, count_429, nonpeek_heads, of_calls, overlaps,
                                       page2_new, queue_ms, queued_sends, send_verdict, sent_ok, too_soon,
                                       unmeasured)

THREAD = "GET /api2/v2/chats/{id}/messages"


def call(fan=1, query="", account="a", status=200, route=THREAD, t=10.0):
    return {"account": account, "route": route, "path": f"/api2/v2/chats/{fan}/messages", "query": query,
            "status": status, "t0": t, "t": t + 0.3}


@pytest.mark.parametrize("calls,clicks,cursors,want", [
    ([call(query=f"id={PEEK_ID}&limit=30")], {}, set(), 0),
    ([call(query="limit=30")], {}, set(), 1),
    ([call(query="id=123&limit=30")], {}, set(), 1),
    ([call(query="id=123&limit=30")], {}, {123}, 0),
    ([call(query="limit=30", t=12.0)], {("a", 1): 11.0}, set(), 0),
    ([call(query="limit=30", t=10.0)], {("a", 1): 11.0}, set(), 1),
    ([call(query="limit=30", account="b")], {("a", 1): 0.0}, set(), 1),
    ([call(query="before_id=5&limit=30")], {}, set(), 1),
    ([call(query="filter=pinned")], {}, set(), 1),
    ([call(query=f"filter=pinned&id={PEEK_ID}")], {}, set(), 0),
    ([call(query="", route="POST /api2/v2/chats/{id}/messages")], {}, set(), 0),
    ([call(query="", route="GET /api2/v2/chats")], {}, set(), 0),
])
def test_nonpeek_heads(calls, clicks, cursors, want):
    assert len(nonpeek_heads(calls, clicks, cursors)) == want


def test_count_429_forced():
    assert count_429([call(), call()]) == 0
    assert count_429([call(), call(status=429)]) == 1


def test_of_calls_window():
    calls = [call(t=1.0), call(t=2.0), call(t=3.0)]
    assert of_calls(calls, 1.5, 3.0) == 1
    assert of_calls(calls, 0, 99) == 3


@pytest.mark.parametrize("s,e,bg,ok", [
    (1.0, 2.0, [{"start": 1.5, "end": 3.0}], True),
    (1.0, 2.0, [{"start": 0.0, "end": None}], True),
    (1.0, 2.0, [{"start": 2.0, "end": 3.0}], False),
    (1.0, 2.0, [{"start": 0.0, "end": 1.0}], False),
    (1.0, 2.0, [], False),
])
def test_overlaps(s, e, bg, ok):
    assert overlaps(s, e, bg) is ok


def test_overlaps_same_creator_only():
    bg = [{"start": 1.5, "end": 3.0, "account": "b"}]
    assert not overlaps(1.0, 2.0, bg, "a")
    assert overlaps(1.0, 2.0, bg, "b")


def test_queue_ms_lost_send_costs_one_pair():
    sends = [{"marker": f"[sb:on:{i}]", "start": float(i)} for i in range(3)]
    arrivals = [("hi [sb:on:2]", 2.02), ("hi [sb:on:0]", 0.01)]
    assert queue_ms(sends, arrivals) == [10, None, 20]


def test_too_soon_names_the_collision():
    r = "GET /api2/v2/chats/{id}/messages"
    calls = [call(fan=1, query="id=1", t=10.0), call(fan=2, query="filter=pinned", t=10.2, status=429),
             call(fan=3, account="b", t=10.3), call(fan=4, t=12.0, status=429)]
    got = too_soon(calls, r)
    assert len(got) == 2 and got[0]["fan"] == 2 and got[1]["prev"]["dt_ms"] == 1800 and got[0]["prev"] == {"fan": 1, "query": "id=1", "dt_ms": 200}


@pytest.mark.parametrize("status,ok", [(200, True), (299, True), (0, False), (300, False), (500, False)])
def test_sent_ok_timed_out_send_fails(status, ok):
    assert sent_ok({"status": status}) is ok


@pytest.mark.parametrize("burst,quiet,quiet_overlap,ok", [
    ([600] * 10, [600] * 10, 0, True),
    ([650] * 10, [600] * 10, 0, True),
    ([700] * 10, [600] * 10, 0, False),
    ([500] * 10, [600] * 10, 0, False),
    ([600] * 9, [600] * 10, 0, False),
    ([600] * 10, [600] * 9, 0, False),
    ([600] * 10, [600] * 10, 1, False),
    ([600] * 25, [600] * 10, 0, True),
])
def test_send_verdict(burst, quiet, quiet_overlap, ok):
    assert send_verdict(burst, quiet, quiet_overlap)[0] is ok


@pytest.mark.parametrize("burst,quiet,want", [
    ([20, 30, 25], [20, 25, 30], []),
    ([20, 400, 25], [20, 25, 30], [1]),
    ([20, None, 25], [20, 25, 30], [1]),
    ([20, 30], [], [0, 1]),
    ([175, 176], [25], [1]),
])
def test_queued_sends(burst, quiet, want):
    assert queued_sends(burst, quiet, slack_ms=150) == want


B2 = [{"inbox_paint_ms": 900, "chat_paint_ms": 400}, {"inbox_paint_ms": 950, "chat_paint_ms": 420}]


@pytest.mark.parametrize("cur,base,ok,mode", [
    ({"inbox_paint_ms": 900, "chat_paint_ms": 400}, [], None, "capture_only"),
    ({"inbox_paint_ms": None, "chat_paint_ms": 400}, [], False, "capture_only"),
    ({"inbox_paint_ms": 1000, "chat_paint_ms": 400}, B2, True, "compare"),
    ({"inbox_paint_ms": 1100, "chat_paint_ms": 400}, B2, False, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 600}, B2, False, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 400}, B2[:1], False, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 400}, [*B2, B2[0]], False, "compare"),
    ({"inbox_paint_ms": 1700, "chat_paint_ms": 400},
     [{"inbox_paint_ms": 900, "chat_paint_ms": 400}, {"inbox_paint_ms": 1800, "chat_paint_ms": 420}], True, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 85}, [{"inbox_paint_ms": 900, "chat_paint_ms": 70}] * 2, True, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 160}, [{"inbox_paint_ms": 900, "chat_paint_ms": 70}] * 2, False, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 95},
     [{"inbox_paint_ms": 900, "chat_paint_ms": 60}, {"inbox_paint_ms": 900, "chat_paint_ms": 85}], True, "compare"),
    ({"inbox_paint_ms": 900, "chat_paint_ms": 100},
     [{"inbox_paint_ms": 900, "chat_paint_ms": 60}, {"inbox_paint_ms": 900, "chat_paint_ms": 85}], False, "compare"),
])
def test_cold_verdict(cur, base, ok, mode):
    got, d = cold_verdict(cur, base, floor_ms=150)
    assert got is ok and d["mode"] == mode


@pytest.mark.parametrize("handles,want", [
    (["u1", "u2"], []),
    (["u1", "u2", "u9"], ["u9"]),
    (["u1", "u5"], []),
])
def test_page2_new(handles, want):
    assert page2_new(handles, {"u1", "u2"}, {"u5"}) == want


@pytest.mark.parametrize("named,want", [
    ([("a", 0), ("b", 12.5)], []),
    ([("a", None), ("b", 3)], ["a"]),
    ([("a", -4), ("b", 3)], ["a"]),
    ([], []),
])
def test_unmeasured_none_or_negative_fails(named, want):
    assert unmeasured(named) == want


def test_bench_scenario_loads_its_slow_connections_helpers():
    pytest.importorskip("playwright")
    mod = importlib.import_module("slop.scenarios.2026-12-10-chat-inbox-bench")
    for name in ("_of_world", "_vault", "_warm_up", "_cold_relay", "_shot"):
        assert callable(getattr(mod._sc, name, None)), name
    assert mod.BUDGET_S <= 15 * 60
