import asyncio
import contextlib
import sys
import types

import pytest

import slop.actors.ui  # noqa: F401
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


def test_a_typing_run_without_a_painted_key_reports_zero_and_no_rates():
    out = tb.summary([_act("typing", [])], {"typing": [(40.0, 10.0)]})
    assert out == {"typing": {"n": 0, "not_ready": 0, "loaf_max": 0}}
    assert "typing" in tb.table({"desktop": {"timing": [{"world": {}, "acts": out}]}})[-1]


def test_cpu_per_key_counts_the_keys_of_every_typing_run():
    run = lambda n: _act("typing", [_ev("keydown", t, t, t + 1, t + 2, t + 3) for t in range(n)])  # noqa: E731
    assert tb.summary([run(6), run(2)], {"typing": [(60.0, 12.0), (20.0, 4.0)]})["typing"]["cpu"] == {"task": 10.0, "script": 2.0}


CFG = {"only": ["all"], "vps": ["desktop"], "keys": 20, "gap_s": 0, "n": 2, "rows": 500, "msgs": 300}
WORLD = {"fan": 1, "whale": 2, "cold": [10, 11, 12, 13], "names": {str(f): f"Fan {f}" for f in (1, 2, 10, 11, 12, 13)},
         "tabs": [{"name": "A", "row": "of 01"}, {"name": "B", "row": "of 02"}], "run": "r", "account": "a"}


class _Page:
    def __init__(self):
        self.begun, self.keyboard = [], types.SimpleNamespace(press=self._nothing)

    async def _nothing(self, *_, **__):
        return None

    wait_for_timeout = _nothing

    async def evaluate(self, js, arg=None):
        if ".begin(" in js:
            self.begun.append(arg)
        if js == tb.GROW_JS:
            return {"rows": 500} if arg[0] else {"loaded": 300}
        if ".take()" in js:
            return []
        return [1, 1] if js == tb.CENTER_JS else 36 if "[data-msg-id]" in js else True

    async def send(self, *_):
        return {"metrics": []}

    def on(self, *_):
        return None

    def locator(self, _sel):
        return types.SimpleNamespace(first=types.SimpleNamespace(wait_for=self._nothing))

    async def _self(self, *_, **__):
        return self

    goto = launch = new_context = new_page = new_cdp_session = add_init_script = add_cookies = close = _self


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(tb.asyncio, "sleep", no_sleep)


def _drive(**cfg):
    page = _Page()
    d = tb.Driver(page, page, WORLD, phone=False)
    asyncio.run(tb.flow(d, {**CFG, **cfg}))
    return d, page.begun


def test_a_flow_runs_every_named_action_and_counts_what_it_started_and_mounted():
    d, _ = _drive()
    assert set(d.started) - {"warm_up"} == {n for names in tb.ACTIONS.values() for n in names}
    assert (d.started["typing"], d.started["vault_close"], d.started["send"]) == (20, 4, 2)
    assert d.mounted == {"typing": 36, "typing_whale": 36} and d.loaded == {"whale": 300}


def test_a_viewport_reports_the_loaded_and_mounted_bubbles_of_both_chats():
    pw = types.SimpleNamespace(chromium=_Page())
    got = asyncio.run(tb.viewport(pw, "", [], WORLD, "desktop", {**CFG, "cpu": 4, "trace": False}, [], "", None))
    assert got["world"] == {"rows": 500, "elements": True, "loaded": {"opened": 300, "whale": 300},
                            "mounted": {"typing": 36, "typing_whale": 36}}


@pytest.mark.parametrize("n", [1, 2, 4, 5, 9, 10])
def test_no_chat_click_hits_the_chat_that_is_already_open(n):
    _, begun = _drive(n=n, only=["fan", "minute", "whale"])
    chats = [ready[1] for _, _, ready in begun if ready and ready[0] == "chat"]
    assert not [i for i, (a, b) in enumerate(zip(chats, chats[1:], strict=False)) if a == b]


def _flow(**kw):
    started = {n: 20 if n.startswith("typing") else 10 for names in tb.ACTIONS.values() for n in names}
    return {"world": {"rows": 500, "loaded": {"opened": 300, "whale": 300}, "mounted": {"typing": 36}}, "started": started, "commits": 9,
            "acts": {k: {"n": n, "not_ready": 0, "loaf_max": 0} for k, n in started.items()}, "trace": dict.fromkeys(started, {}), "errors": [], **kw}


def _with(name, **act):
    f = _flow()
    f["acts"][name] = {**f["acts"][name], **act}
    return f


@pytest.mark.parametrize("flow,want", [
    (_flow(), []),
    (_with("typing", n=18), []),
    (_with("typing", n=17), ["typing: 17 of 20 painted"]),
    (_with("send", n=0), ["send: 0 of 10 painted"]),
    (_with("vault_open", not_ready=1), ["vault_open: 1 never reached the painted end state"]),
    (_flow(commits=0), ["no React commit counted"]),
    (_flow(errors=["boom"]), ["page error: boom"]),
    (_flow(world={"rows": 499, "loaded": {"opened": 299}}),
     ["499 of 500 rows loaded", "opened chat: 299 of 300 bubbles loaded", "whale chat: 0 of 300 bubbles loaded"]),
])
def test_problems_names_what_a_flow_did_not_measure(flow, want):
    assert tb.problems(CFG, flow) == want


def test_problems_wants_each_requested_action_measured_and_traced():
    nothing = {"world": {"rows": 500, "loaded": {"opened": 300}}, "acts": {}, "started": {}, "commits": 0, "errors": []}
    cfg = {**CFG, "only": ["minute"]}
    assert tb.problems(cfg, nothing) == ["fan_minute: 0 of 0 painted"]
    assert tb.problems(cfg, {**nothing, "trace": {}}) == ["fan_minute: 0 of 0 painted", "fan_minute: not in the trace", "no React commit counted"]


@pytest.mark.parametrize("bad", [{"only": ["typo"]}, {"only": ["all", "typing"]}, {"only": []}, {"vps": ["phnoe"]}, {"vps": []},
                                 {"n": 0}, {"keys": 0}])
def test_a_wrong_name_or_count_is_refused(bad):
    tb.check_cfg(CFG)
    with pytest.raises(ValueError, match=f"typing bench: {next(iter(bad))}="):
        tb.check_cfg({**CFG, **bad})


@pytest.mark.parametrize("flows,code", [([_flow()], 0), ([_with("send", n=0)], 1), ([], 1)])
def test_the_cli_exits_non_zero_when_something_was_not_measured(monkeypatch, tmp_path, flows, code):
    async def measure(*_):
        return {"desktop": {"timing": flows}} if flows else {}

    monkeypatch.setitem(sys.modules, "playwright.async_api", types.SimpleNamespace(async_playwright=contextlib.nullcontext))
    monkeypatch.setattr(tb, "measure", measure)
    (tmp_path / "world.json").write_text(tb.json.dumps({"base": "", "cookies": [], "world": {}, "cfg": CFG}))
    assert asyncio.run(tb._cli(str(tmp_path / "world.json"))) == code


def test_the_table_prints_forced_style_and_layout_per_action_not_as_a_total():
    counts = {"world": {}, "acts": {"vault_open": {"n": 8, "commits": 4, "renders": 150, "storage_n": 5, "net_n": 2}},
              "trace": {"vault_open": {"forced_style": 16, "forced_layout": 8, "restyled": 80, "restyled_max": 20}}}
    row = tb.table({"desktop": {"counts": counts}})[-1].split()
    assert row[-3:] == ["2.0/1.0", "10.0", "20"]
