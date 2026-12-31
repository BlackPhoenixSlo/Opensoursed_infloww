from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from slop.lib import heavy_session as hs
from slop.lib.cli import load


def _row(act, long=(), event=None, **kw):
    return {"split": "low-end", "act": act, "long": [{"ms": m, "blocking": max(0, m - 50), "scripts": []} for m in long],
            "event": {"ms": event} if event else None, "err": None, **kw}


def test_board_ranks_by_the_worst_frame_or_press():
    rows = [_row("type", event=300), _row("load", long=(120, 260)), _row("load", long=(140,)), _row("idle")]
    got = hs.board(rows)
    assert [(b["act"], b["worst"], b["event"], b["frames"], b["n"]) for b in got] == [
        ("type", 0, 300, 0, 1), ("load", 260, 0, 3, 2), ("idle", 0, 0, 0, 1)]


def test_calls_add_up_and_costs_are_medians():
    rows = [_row("open", calls={"find": 2}), _row("open", calls={"find": 3}), _row("type", calls={"hashKey": 7})]
    text = "\n".join(hs.calls_table(rows))
    assert [ln.split() for ln in text.splitlines() if ln.endswith("  open")][0][0] == "5"
    cost = lambda ms: {"layouts": 1, "layout_s": ms / 1000, "style_s": 0, "script_s": 0, "task_s": 0}  # noqa: E731
    line = hs.cost_table([_row("open", cost=cost(m)) for m in (1, 9, 4)])[1].split()
    assert (line[1], line[5], line[-1]) == ("4.0", "3", "open")


def test_a_failed_action_is_in_no_sum_or_median():
    cost = {"layouts": 1, "layout_s": 0.004, "style_s": 0, "script_s": 0, "task_s": 0}
    rows = [_row("open", cost=cost, calls={"find": 2}), _row("open", cost={**cost, "layout_s": 0.008}, calls={"find": 2}),
            _row("open", cost={**cost, "layout_s": 9}, calls={"find": 50}, err="TimeoutError")]
    assert hs.cost_table(rows)[1].split()[1:6:4] == ["6.0", "2"]
    assert hs.calls_table(rows)[1].split()[0] == "4" and hs.calls_table(rows)[1].endswith("open (1 failed, not counted)")


@pytest.mark.parametrize("act, err, bad", [
    ("open fan", None, False), ("open fan", "TimeoutError: 4000ms", True), ("inbox chip All", "RuntimeError: covered or hidden at x", True),
    ("click /creators [Sort]", "RuntimeError: covered or hidden at x", False), ("click /creators [Sort]", "TimeoutError: x", True), ("load /creators", "RuntimeError: HTTP 500", True)])
def test_only_a_covered_route_probe_may_fail(act, err, bad):
    assert bool(hs.failed([_row(act, err=err)])) is bad


HASH = "function p(e){return JSON.stringify(e,(e,t)=>v(t)?Object.keys(t).sort().reduce((e,n)=>(e[n]=t[n],e),{}):t)}"
MATCH = 'function d(e,t){let{type:n="all",exact:r,fetchStatus:s,predicate:i,queryKey:a,stale:o}=e;if(a){return!1}return!0}'
MUTATION = "function f(e,t){let{exact:r,status:n,predicate:i,mutationKey:s}=e;if(s){return!1}return!0}"
HASH_SRC = """function hashKey(queryKey) {
  return JSON.stringify(
    queryKey,
    (_, val) => isPlainObject(val) ? Object.keys(val) : val
  );
}"""
MATCH_SRC = """function matchQuery(filters, query) {
  const {
    type = "all",
    exact,
    fetchStatus,
    predicate,
    queryKey,
    stale
  } = filters;
}"""


@pytest.mark.parametrize("name, text, want", [
    ("p", HASH, "hashKey"), ("d", MATCH, "matchQuery"), ("x", HASH_SRC, "hashKey"), ("x", MATCH_SRC, "matchQuery"), ("getAll", "getAll(){}", "getAll"),
    ("f", MUTATION, None), ("", f"function(e,t,n){{{HASH}{MATCH}}}", None), ("w", f"function w(e,t){{{MATCH}}}", None), ("s", "function s(e){return JSON.stringify(e)}", None)])
def test_a_counter_is_told_by_name_or_by_how_its_source_starts(name, text, want):
    before = "/* \U0001f600\U0001f600 */"
    assert hs.counter(name, (before + text).encode("utf-16-le"), len(before) + 2) == want


class _Page:
    def on(self, *_):
        pass


class _Cdp(_Page):
    def __init__(self, *urls):
        self.urls, self.asked = urls, []

    async def send(self, method, params=None):
        if method == "Debugger.getScriptSource":
            self.asked.append(params["scriptId"])
            if params["scriptId"] == "gone":
                raise RuntimeError("No script for id")
            return {"scriptSource": HASH + MATCH}
        fns = [("", 0, 1), ("p", 0, 7), ("d", len(HASH), 5), ("find", 900, 2)]
        return {"result": [{"scriptId": i, "url": u, "functions": [{"functionName": n, "ranges": [{"startOffset": at, "count": c}]} for n, at, c in fns]} for i, u in self.urls]}


def test_calls_are_counted_in_the_page_s_own_scripts_and_a_source_is_read_once():
    cdp = _Cdp(("1", "http://x/a.js"), ("2", ""), ("gone", "http://x/old.js"))
    t = hs.Tab(_Page(), cdp, {}, "", False, True)
    for _ in range(2):
        assert asyncio.run(t._calls()) == {"hashKey": 8, "matchQuery": 5, "find": 4}
    assert cdp.asked == ["1", "gone"]


def test_a_counter_that_stayed_at_zero_was_not_measured():
    full = dict.fromkeys(hs.MUST, 3)
    assert hs.unmeasured([_row("a", calls=full)]) == []
    rows = [_row("a", calls={**full, "hashKey": 0}), _row("b", calls=full, err="x")]
    assert hs.unmeasured(rows) == ["hashKey"]
    head, _a, total, _b = hs.calls_table(rows)
    assert total.count("not measured") == 1 and total.split()[head.split().index("hashKey")] == "not"
    assert total.split()[0] == "0"


CFG = {"only": None, "laps": 2, "clicks": 8}


@pytest.mark.parametrize("cfg, plan, name", [
    ({"only": ["/nope"]}, [("routes", "time")], "only"), ({"laps": 0}, [("long", "time")], "laps"), ({"clicks": 0}, [("tabs", "time")], "clicks"),
    ({}, [("inbox", "time"), ("inbx", "time")], "parts"), ({}, [("all+inbox", "time")], "parts"), ({}, [("inbox", "")], "mode"), ({}, [("inbox", "cuont")], "mode")])
def test_a_wrong_name_or_count_is_refused(cfg, plan, name):
    hs.check_cfg({**CFG, "only": ["/", "/creators"]}, [("all", "time"), ("inbox+multi", "count")])
    with pytest.raises(ValueError, match=f"heavy session: {name}="):
        hs.check_cfg({**CFG, **cfg}, plan)


class _El:
    def __init__(self, free_at):
        self.n, self.free_at = 0, free_at

    async def scroll_into_view_if_needed(self, **_):
        pass

    async def evaluate(self, *_, **__):
        self.n += 1
        return [5, 6] if self.n > self.free_at else None


@pytest.mark.parametrize("free_at, clicked", [(0, True), (2, True), (99, False)])
def test_a_click_lands_on_its_element_or_fails(monkeypatch, free_at, clicked):
    t, at = hs.Tab(_Page(), _Page(), {}, "", False), []

    async def click_at(x):
        at.append(x)

    async def no_wait(_s):
        pass

    monkeypatch.setattr(t, "click_at", click_at)
    monkeypatch.setattr(hs.asyncio, "sleep", no_wait)
    if clicked:
        asyncio.run(t.click_on(_El(free_at)))
    else:
        with pytest.raises(RuntimeError, match="covered or hidden"):
            asyncio.run(t.click_on(_El(free_at)))
    assert at == ([[5, 6]] if clicked else [])


@pytest.mark.parametrize("status, url, err", [(200, "http://x/creators", None), (500, "http://x/creators", "HTTP 500"), (200, "http://x/login?next=/creators", "landed on /login")])
def test_a_page_that_did_not_load_is_a_failed_action(monkeypatch, status, url, err):
    class Page(_Page):
        async def goto(self, *_, **__):
            self.url = url
            return type("R", (), {"status": status})

    async def act(name, body, **_):
        row = _row(name)
        try:
            await body()
        except RuntimeError as e:
            row["err"] = str(e)
        t.rows.append(row)

    t = hs.Tab(Page(), _Page(), {}, "", False)
    monkeypatch.setattr(t, "act", act)
    asyncio.run(t.load("load /creators", "http://x/creators"))
    assert t.rows[-1]["err"] == err


@pytest.mark.parametrize("text, err", [("f1 live line 1 f2 live line 2", None), ("f1 live line 1", "no message of this burst on screen")])
def test_only_this_burst_s_messages_count_as_arrived(text, err):
    class Page(_Page):
        async def evaluate(self, _js, mark):
            return text.count(mark)

    async def push(n):
        return f"live line {n}"

    t = hs.Tab(Page(), _Page(), {}, "", False)
    t.rows.append(_row("wake"))
    asyncio.run(t.burst(push, 2))
    asyncio.run(t.arrived())
    assert t.rows[-1]["err"] == err


def test_the_scenario_loads():
    assert load(Path(__file__).parents[1] / "scenarios" / "2026-12-30-heavy-session-bench.py").UI


def test_creator_tabs_end_on_the_creator_they_started_from(monkeypatch):
    class Page(_Page):
        async def evaluate(self, *_):
            return 0

    clicked = []

    async def click(_sel, nth):
        clicked.append(nth)

    async def act(_name, body, **_):
        await body()

    t = hs.Tab(Page(), _Page(), {}, "", False)
    monkeypatch.setattr(t, "click", click)
    monkeypatch.setattr(t, "act", act)
    asyncio.run(hs.tabs(t, 8))
    assert clicked == [1, 2, 3, 4, 0, 1, 2, 3, 0]
