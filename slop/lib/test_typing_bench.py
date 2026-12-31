from slop.lib import typing_bench as tb


def _act(name, events, **kw):
    return {"name": name, "i": 0, "ready": None, "readyAt": None, "loaf": 0, "commits": 1, "renders": 3,
            "by": {"Row": 3}, "storage": {}, "net": {}, "events": events, **kw}


def _ev(kind, at, start, end, frame, paint, shown=None):
    return {"type": kind, "at": at, "start": start, "end": end, "frame": frame, "paint": paint, "shown": shown}


def test_typing_is_scored_per_keydown_and_clicks_by_their_slowest_event():
    typing = _act("typing", [_ev("keydown", 0, 1, 5, 16, 20), _ev("keyup", 2, 3, 90, 91, 99), _ev("keydown", 30, 30, 34, 46, 60, 32)])
    click = _act("fan", [_ev("pointerdown", 100, 102, 150, 151, 160), _ev("pointerup", 150, 160, 161, 162, 170)], ready=True, readyAt=300)
    out = tb.summary([typing, click])
    assert out["typing"]["n"] == 2 and out["typing"]["paint"]["max"] == 30
    assert out["typing"]["shown"]["max"] == 32 and out["typing"]["commits"] == 0.5
    assert out["fan"]["paint"]["max"] == 60 and out["fan"]["ready"]["p50"] == 200


def test_work_leaves_out_the_wait_for_the_next_frame():
    out = tb.summary([_act("fan", [_ev("click", 0, 2, 10, 16, 21)])])
    assert out["fan"]["work"]["max"] == 15


def test_a_click_that_never_reached_its_end_state_is_counted():
    assert tb.summary([_act("vault", [_ev("click", 0, 1, 2, 3, 4)], ready=True, readyAt=0)])["vault"]["not_ready"] == 1


def test_only_layout_forced_by_script_counts_as_forced():
    mark = lambda kind, ts: {"cat": "blink.user_timing", "name": f"tb-{kind}|typing|0", "pid": 1, "tid": 1, "ts": ts}  # noqa: E731
    x = lambda name, ts, dur, args=None: {"ph": "X", "name": name, "pid": 1, "tid": 1, "ts": ts, "dur": dur, "args": args or {}}  # noqa: E731
    by_script = {"beginData": {"stackTrace": [{"functionName": "pin", "url": "a/b.js", "lineNumber": 1, "columnNumber": 2}]}}
    raw = tb.json.dumps({"traceEvents": [
        mark("begin", 0), x("FunctionCall", 10, 50), x("Layout", 20, 5, by_script), x("Layout", 100, 5), mark("end", 200),
    ]}).encode()
    got = tb.trace_summary(raw)["typing"]
    assert (got["layouts"], got["forced_layout"]) == (2, 1)


def test_cpu_time_is_per_key_for_typing_and_the_median_action_for_clicks():
    typing = _act("typing", [_ev("keydown", t, t, t + 1, t + 2, t + 3) for t in (0, 30)])
    click = _act("fan", [_ev("click", 0, 1, 2, 3, 4)])
    out = tb.summary([typing, click, click, click], {"typing": [(40.0, 10.0)], "fan": [(100.0, 50.0), (900.0, 600.0), (110.0, 60.0)]})
    assert out["typing"]["cpu"] == {"task": 20.0, "script": 5.0}
    assert out["fan"]["cpu"] == {"task": 110.0, "script": 60.0}


def test_the_table_prints_forced_style_and_layout_per_action_not_as_a_total():
    counts = {"world": {}, "acts": {"vault_open": {"n": 8, "commits": 4, "renders": 150, "storage_n": 5, "net_n": 2}},
              "trace": {"vault_open": {"forced_style": 16, "forced_layout": 8, "restyled": 80, "restyled_max": 20}}}
    row = tb.table({"desktop": {"counts": counts}})[-1].split()
    assert row[-3:] == ["2.0/1.0", "10.0", "20"]
