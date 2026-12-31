import asyncio
import json
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from slop.lib import burst_bench as bb

WORLD = {"account": "1", "fan": 9, "cold": [2, 3], "others": {"5": [6], "7": [8]}}


def _act(**kw):
    return {"fired": 40, "task": 100.0, "script": 40.0, "style": 10.0, "layout": 20.0, "wall": 2.0, "sync": 4.0, "dropped": 0, "gapMax": 17.0, "loaf": 0, "keys": [], "commits": 0, "maxCommits": 0,
            "renders": {}, "by": {}, "late": {}, "subscriberCalls": 0, "observerCalls": 0, "writes": {}, "paints": [], "waiting": 0, "net": {}, "order": [], "twice": 0, **kw}


def test_every_phase_fills_its_burst_with_fresh_ids():
    ev = bb.Events(WORLD)
    for name in bb.PHASES[1:]:
        assert len(ev.phase(name, 50)) == 50, name
    ids = [e["data"]["api2_chat_message"]["id"] for e in ev.phase("mixed", 200) if e["type"] == "api2_chat_message"]
    assert ids and len(ids) == len(set(ids))


def test_a_message_of_another_creator_reaches_the_tab_as_a_bump_only():
    kinds = {e["type"] for e in bb.Events(WORLD).phase("dm_other", 20)}
    assert kinds == {"chat_bumped"}


def test_cost_per_event_leaves_out_what_the_idle_page_spends():
    got = bb.summary({"idle": {"cost": [_act(fired=0, task=20.0)]}, "dm_open": {"cost": [_act()]}})
    assert got["dm_open"]["ms_ev"] == 2.0 and got["idle"]["ms_ev"] == 0
    assert got["dm_open"]["split_ev"] == {"task": 2.5, "script": 1.0, "style": 0.25, "layout": 0.5}


def test_a_late_or_lost_message_is_counted():
    got = bb.summary({"dm_open": {"count": [_act(waiting=2, paints=[["bubble", 12.0, 1], ["bubble", 40.0, 3]], order=["11", "10"])]}})["dm_open"]
    assert (got["missing"], got["want"]) == (2, 4) and got["bubble_frames"] == {"p50": 1, "max": 3, "n": 2} and got["in_order"] is False


@pytest.mark.parametrize("got, ok", [
    ({"missing": 0, "in_order": True}, True), ({"missing": 0, "in_order": True, "twice": 0}, True),
    ({"missing": 1, "in_order": True}, False), ({"missing": 0, "in_order": False}, False), ({"missing": 0, "in_order": True, "twice": 1}, False),
    ({"missing": 0, "in_order": True, "uncut": 0}, True), ({"missing": 0, "in_order": True, "uncut": 1}, False), ({"missing": 0, "in_order": True, "uncut": True}, False)])
def test_a_missing_doubled_or_reordered_message_fails_the_run_on_every_viewport(got, ok):
    assert bb.clean(got) is ok


def test_a_bubble_shown_twice_in_a_burst_fails_it():
    got = bb.summary({"dm_open": {"count": [_act(order=["10", "11"], twice=1)]}})["dm_open"]
    assert got["twice"] == 1 and not bb.clean(got)


CFG = {"only": ["all"], "modes": ["cost", "typing", "count"], "vps": ["desktop", "phone"], "n": 80, "rate": 40.0, "reps": 2, "cuts": 5, "gaps": 2}


@pytest.mark.parametrize("bad", [
    {"only": ["typo"]}, {"only": ["all", "storm"]}, {"only": [""]}, {"modes": ["cuont"]}, {"vps": ["phnoe"]}, {"n": 0}, {"rate": 0.0}, {"reps": 0}, {"cuts": 0}, {"gaps": 0},
    {"only": ["floor_row"], "vps": ["phone"]}])
def test_a_wrong_name_or_count_is_refused(bad):
    for good in ({}, {"only": ["storm", "gap", "mixed"]}, {"only": ["floor_row"], "vps": ["desktop"]}):
        bb.check_cfg({**CFG, **good})
    with pytest.raises(ValueError, match=f"burst bench: {next(iter(bad))}="):
        bb.check_cfg({**CFG, **bad})


def test_the_list_floor_is_not_run_on_a_phone():
    assert bb.phases(["all"], "desktop") == list(bb.PHASES)
    assert set(bb.PHASES) - set(bb.phases(["all"], "phone")) == {"floor_row"}
    assert bb.phases(["storm", "dm_open"], "phone") == ["idle", "dm_open"]


@pytest.mark.parametrize("drop, missing, ok", [(None, [], True), ("chat_bumped", [], False), (None, ["fan_id"], False)])
def test_the_shape_check_needs_the_events_it_compares(drop, missing, ok):
    shape = {t: {"missing": missing, "extra": []} for t in bb.SHAPED if t != drop}
    assert bb.shape_ok(shape) is ok and not bb.shape_ok({})


class _Tab:
    w = {"account": "1", "others": {"5": [6], "7": [8]}}

    def __init__(self):
        self.page = self

    def on(self, *_):
        pass

    remove_listener = on

    async def evaluate(self, js, _arg=None):
        return [] if "querySelectorAll" in js else True

    async def begin(self, *_):
        pass

    async def finish(self):
        return _act()


@pytest.fixture
def no_wait(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(bb.asyncio, "sleep", lambda _s: real(0))
    monkeypatch.setattr(bb, "REOPEN_S", 0.05)


@pytest.mark.parametrize("cuts, ok", [([1, 2], True), ([1, 0], False)])
def test_a_storm_that_cut_no_stream_is_not_clean(no_wait, cuts, ok):
    left = iter(cuts)

    class Relay:
        async def post(self, path, **_):
            return SimpleNamespace(json=lambda: {"cut": next(left)}) if "sse-cut" in path else None

    assert bb.clean(asyncio.run(bb.storm(_Tab(), Relay(), bb.Events(WORLD), len(cuts)))) is ok


def _gap_fake(live, back):
    up = [live]

    def drop_ws(accounts):
        up[0] = set(accounts) if back else set()
        return len(live)
    return SimpleNamespace(lock=threading.Lock(), calls=[], ws_connects=[], ws_live=lambda: up[0], drop_ws=drop_ws, head_chat=lambda *_: None,
                           messages={a: {} for a in ("1", "5", "7")}, chats={a: [{}] for a in ("1", "5", "7")})


@pytest.mark.parametrize("live, back, ok", [({"1", "5", "7"}, True, True), ({"1", "5"}, True, False), ({"1", "5", "7"}, False, False)])
def test_a_gap_needs_every_socket_dropped_and_back(no_wait, live, back, ok):
    fake = _gap_fake(live, back)
    relay = SimpleNamespace(post=lambda *_, **__: asyncio.sleep(0))
    assert bb.clean(asyncio.run(bb.gap(_Tab(), relay, fake, bb.Events(WORLD), 1))) is ok


def test_shape_names_the_keys_the_relay_adds():
    ours = bb.Events(WORLD).one("typing_same")
    real = [["chat_typing", {"chat_typing": {"fan_id": 2, "new": 1}, "__account_id": "1", "__st": 1, "__account_name": "x"}], ["resync", {}]]
    assert bb.wire_shape(real, ours) == {"chat_typing": {"missing": ["chat_typing.new"], "extra": []}}


@pytest.mark.skipif(not shutil.which("node"), reason="node")
def test_probe_paces_a_burst_and_counts_two_commits_in_one_frame():
    js = """
      let t = 0; const timers = []; const frames = [];
      const el = { querySelectorAll: () => [] };
      globalThis.performance = { now: () => t };
      globalThis.location = { href: "http://x/" };
      globalThis.document = el; globalThis.PerformanceObserver = class { observe() {} };
      globalThis.MutationObserver = class { observe() {} };
      class ES { constructor() { this.readyState = 1; this.got = []; } addEventListener(k, f) { this.f = f; } dispatchEvent(e) { this.f?.(e); } close() {} }
      globalThis.window = { EventSource: ES, requestAnimationFrame: (f) => frames.push(f), addEventListener() {}, fetch() {} };
      globalThis.setTimeout = (f, ms) => timers.push([t + ms, f]);
      eval(PROBE);
      const hook = window.__REACT_DEVTOOLS_GLOBAL_HOOK__;
      const root = { current: { memoizedProps: null, child: null, alternate: null } };
      const es = new window.EventSource("/events?x=1"); const at = [];
      es.addEventListener("chat_typing", () => { at.push(t); hook.onCommitFiberRoot(1, root); });
      window.__bb.begin("p", "cost");
      const ev = Array.from({ length: 4 }, () => ({ type: "chat_typing", data: {}, waits: [] }));
      window.__bb.fire(ev, 5);
      for (; t < 40; t += 1) {
        for (const x of timers.splice(0)) x[0] <= t ? x[1]() : timers.push(x);
        if (t % 16 === 15) for (const f of frames.splice(0)) f();
      }
      window.__bb.end();
      const [a] = window.__bb.take();
      console.log(JSON.stringify({ at, fired: a.fired, commits: a.commits, max: a.maxCommits }));
    """
    run = subprocess.run(["node", "-e", f"const PROBE = {json.dumps(bb.PROBE)};{js}"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["fired"] == 4 and got["commits"] == 4 and got["max"] >= 3, got
    assert [b - a for a, b in zip(got["at"], got["at"][1:])] == [5, 5, 5], got
