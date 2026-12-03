from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import pytest

from slop.lib import nightly as nt
from slop.lib import nightly_report as nr
from slop.lib import procs

NAMES = ["a-ui", "b-vol", "c-vol", "d-new", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"]
DOC = {"scenarios": {"a-ui": {"sha": "x"}, "b-vol": {"sha": "x"}, "c-vol": {"sha": "x"},
                     "2026-11-03-os-ping-push": {"sha": "x"},
                     "2026-11-01-notifications-feed-volume": {"sha": "x"}}}
MIXED = {"scenarios": {**DOC["scenarios"], "b-vol": {"sha": "y"}, "2026-11-03-os-ping-push": {"sha": "y"}}}


def test_volume_runs_medium_120_without_ui(tmp_path):
    assert nt.KNOBS["volume"] == ["--scale=medium", "--users=120", "--no-ui"]
    night = nt.Night(tmp_path, tee=False)
    calls = []

    def capture(argv, cwd, env):
        calls.append((argv, cwd, env))
        return 0, None, "", False, ""

    night.stream = capture
    assert night.run("volume", "example")["verdict"] == "OK"
    assert calls[0][0] == [str(nt.RUN), "example", "--scale=medium", "--users=120", "--no-ui"]


@pytest.mark.parametrize("ages,picked,due,word", [
    ({}, 0, 0, "no map entry: 0 of 0 unmapped + stale entries (cap 10"),
    ({"a" * 40: 201}, 10, 37, "201 commits behind HEAD (> 200): 10 of 37 unmapped + stale entries (cap 10, most "
                              "behind first); 27 wait for later nights"),
    ({"a" * 40: 500, "b" * 40: 1}, 3, 3, "500 commits"),
    ({"a" * 40: 3, "b" * 40: None}, 1, 1, "not ancestors of HEAD: bbbbbbb"),
    ({"a" * 40: 5}, 1, 1, "(<= 200): 1 of 1 unmapped"),
])
def test_map_rule(ages, picked, due, word):
    why = nt.map_rule(ages, picked, due)
    assert word in why and "Sunday" not in why and ("wait for later" in why) == (due > picked)


MAP_ALL_STALE = ["d-new", "2026-11-01-notifications-feed-volume", "2026-11-03-os-ping-push", "a-ui", "b-vol", "c-vol"]


@pytest.mark.parametrize("smoke,phases,ages,want", [
    (False, ["all", "volume", "map"], {"x": 3},
     {"volume": ["2026-11-01-notifications-feed-volume", "2026-11-03-os-ping-push", "b-vol"], "map": ["d-new"],
      "all": NAMES}),
    (False, ["all", "map"], {"x": 300}, {"map": MAP_ALL_STALE, "all": NAMES}),
    (False, ["map"], {"x": 3, "y": 201}, {"map": ["d-new", "2026-11-03-os-ping-push", "b-vol"]}),
    (False, ["map"], {"x": 3, "y": None}, {"map": ["d-new", "2026-11-03-os-ping-push", "b-vol"]}),
    (False, ["map"], {"x": 3}, {"map": ["d-new", "2026-11-03-os-ping-push", "b-vol"]}),
    (True, ["all", "volume", "map"], {"x": 300},
     {"volume": ["2026-11-01-notifications-feed-volume"], "map": ["d-new"], "all": ["2026-11-03-os-ping-push"]}),
])
def test_build_plan(smoke, phases, ages, want, monkeypatch):
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: p.stem in
                        {"b-vol", "c-vol", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"})
    doc = MIXED if phases == ["map"] else DOC
    plan, why, notes = nt.build_plan({n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}, doc, phases, smoke, ages, day=4,
                                     history=[])
    assert plan == want and list(plan) == list(want)
    assert why.startswith("smoke") == smoke
    assert notes["line"] == ("smoke set" if smoke else "every scenario (fallback: no previous nightly); map night every 3 "
                             "nights; every scenario within 7 finished non-map nightlies while each night has room for its "
                             "front group (window not full: 0 of 6 earlier finished nightlies on disk, no overdue yet)")


@pytest.mark.parametrize("n_unmapped,ages_of,want,due", [
    (12, {}, [f"u{i:02d}" for i in range(10)], 24),
    (2, {"old": 900, "mid": 400, "new": 3},
     ["u00", "u01", "div", "nosha", "unknown", "old0", "old1", "old2", "mid0", "mid1"], 11),
    (0, {"old": 900, "mid": 400, "new": 3}, ["div", "nosha", "unknown", "old0", "old1", "old2", "mid0", "mid1", "mid2"], 9),
    (0, {"old": 3, "mid": 3, "new": 3}, ["div", "nosha", "unknown"], 3),
])
def test_map_pick_cap_and_order(n_unmapped, ages_of, want, due):
    mapped = {"nosha": {}, "unknown": {"sha": "zzz"}, "div": {"sha": "dv"},
              **{f"{s}{i}": {"sha": s} for s in ("old", "mid", "new") for i in range(3)}}
    names = sorted(mapped) + [f"u{i:02d}" for i in range(n_unmapped)]
    got, n_due = nt.map_pick(names, mapped, {**ages_of, "dv": None})
    assert got == want and len(got) <= nt.MAP_PER_NIGHT and n_due == due


def test_map_pick_rotates_over_nights():
    mapped = {f"s{i:02d}": {"sha": "old" if i else "older"} for i in range(25)}
    ages = {"old": 500, "older": 900}
    nights, done = [], set()
    for _night in range(3):
        tried = {n: i for i, got in reversed(list(enumerate(reversed(nights)))) for n in got}
        got, due = nt.map_pick(sorted(mapped), mapped, ages, tried=tried)
        assert due == 25 and len(got) == nt.MAP_PER_NIGHT
        nights.append(got)
        done |= set(got)
    assert done == set(mapped) and set(nights[0]).isdisjoint(nights[1]) and "s00" in nights[0]
    assert nights[2] == [f"s{i:02d}" for i in (20, 21, 22, 23, 24, 0, 1, 2, 3, 4)]
    tried = {n: i for i, got in reversed(list(enumerate(reversed(nights)))) for n in got}
    assert nt.map_pick(sorted(mapped), mapped, ages, tried=tried)[0] == [f"s{i:02d}" for i in range(5, 15)]
    assert nt.map_pick(sorted(mapped), mapped, ages)[0] == nights[0]


def test_map_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)

    def night(name, rows, done=True):
        d = tmp_path / name
        d.mkdir()
        (d / "summary.json").write_text(json.dumps({"sha": "s", "rows": rows, "phase_names": ["map"]}))
        if done:
            (d / "done").write_text("")
    night("20261101T000000Z-nightly-aaaa", [_row("map", "a", "OK"), _row("map", "b", "FAIL")])
    night("20261102T000000Z-nightly-bbbb", [_row("all", "z", "OK")])
    night("20261102T060000Z-nightly-bad1", 17)
    night("20261102T070000Z-nightly-bad2", [{"phase": "map"}])
    night("20261102T080000Z-nightly-bad3", [_row("map", ["x"], "OK")])
    night("20261103T000000Z-nightly-cccc", [_row("map", "b", "INFRA"), _row("map", "c", "SKIP", cut=nt.CUT_NOT_RUN),
                                            _row("map", "e", "SKIP", cut="not run: map budget")])
    night("20261104T000000Z-nightly-dddd", [_row("map", "d", "OK")], done=False)
    night("20261104T060000Z-nightly-eeee", [_row("map", "a", "SKIP", cut="not run: map budget")])
    assert nt.map_attempts("20261105T000000Z-nightly-ffff") == {"b": 0, "a": 1}
    assert nt.map_attempts("20261105T000000Z-nightly-ffff", lookback=1) == {"b": 0}
    assert nt.map_attempts("20261101T000000Z-nightly-aaaa") == {}


ALL = ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "a-ui", "b-vol", "c-vol", "d-new", "e-ok",
       "f-gone-ok"]
ALL_MAP = {**{n: {"sha": "x"} for n in ALL if n != "d-new"}, "c-vol": {"seconds": 40, "scale": "small"}}


def _row(phase, name, v, **kw):
    return {"phase": phase, "scenario": name, "verdict": v, **kw}


PREV = {"name": "20261120T010020Z-nightly-d307", "sha": "3ab64de",
        "rows": [_row("all", "a-ui", "FAIL"), _row("all", "e-ok", "OK"), _row("volume", "c-vol", "INFRA"),
                 _row("all", "b-vol", "SKIP", cut=nt.CUT_NOT_RUN), _row("map", "f-gone-ok", "SKIP", cut=nt.CUT_NOT_RUN),
                 _row("all", "removed", "FAIL")]}


SHARED = [("shared", "service/x.py (module level @ L1; loaded by 8/8)")]
LAYOUT = [("layout", "app: every page <- app/app/layout.tsx")]


CADENCE = "map night every 3 nights; every scenario within 7 finished non-map nightlies (window since 2026-11-24)"


@pytest.mark.parametrize("prev,picked,fallback,want_run,want_why,wide,late", [
    (PREV, {"e-ok": [("flow", "service/x.py::f (hunk @ L3; run by 1/8)")]}, None,
     ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "a-ui", "b-vol", "c-vol", "d-new", "e-ok"],
     {"a-ui": ["carry-over (all FAIL)"], "b-vol": [f"carry-over (all SKIP: {nt.CUT_NOT_RUN})"],
      "c-vol": ["unmapped"], "d-new": ["unmapped"],
      "e-ok": ["changed (flow: service/x.py::f (hunk @ L3; run by 1/8))"],
      "2026-11-03-os-ping-push": ["canary"], "2026-10-23-inbox-unread-fan-burst": ["canary"]}, 0, []),
    ({**PREV, "rows": [_row("all", "a-ui", "FAIL")]},
     {"e-ok": SHARED, "f-gone-ok": LAYOUT, "a-ui": SHARED, "2026-11-03-os-ping-push": LAYOUT}, None,
     ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "a-ui", "c-vol", "d-new"],
     {"a-ui": ["carry-over (all FAIL)"], "c-vol": ["unmapped"], "d-new": ["unmapped"],
      "2026-11-03-os-ping-push": ["canary"], "2026-10-23-inbox-unread-fan-burst": ["canary"]}, 2, []),
    ({**PREV, "rows": []}, {}, None,
     ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "c-vol", "d-new"],
     {"c-vol": ["unmapped"], "d-new": ["unmapped"], "2026-11-03-os-ping-push": ["canary"],
      "2026-10-23-inbox-unread-fan-burst": ["canary"]}, 0, []),
    ({**PREV, "rows": []}, {"2026-11-03-os-ping-push": [("own", "scenario file changed")]}, None,
     ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "c-vol", "d-new"],
     {"c-vol": ["unmapped"], "d-new": ["unmapped"],
      "2026-11-03-os-ping-push": ["canary", "changed (own: scenario file changed)"],
      "2026-10-23-inbox-unread-fan-burst": ["canary"]}, 0, []),
    ({**PREV, "rows": []}, {"e-ok": SHARED}, None,
     ["2026-10-23-inbox-unread-fan-burst", "2026-11-03-os-ping-push", "c-vol", "d-new", "e-ok"],
     {"c-vol": ["unmapped"], "d-new": ["unmapped", "overdue"], "e-ok": ["overdue"],
      "2026-11-03-os-ping-push": ["canary"], "2026-10-23-inbox-unread-fan-burst": ["canary"]}, 0,
     ["d-new", "e-ok", "removed"]),
    (None, None, "no previous nightly", ALL, {"c-vol": ["unmapped"], "d-new": ["unmapped"]}, None, []),
    (PREV, None, "pick since 3ab64de failed: SystemExit: not a commit", ALL,
     {"a-ui": ["carry-over (all FAIL)"], "b-vol": [f"carry-over (all SKIP: {nt.CUT_NOT_RUN})"], "c-vol": ["unmapped"], "d-new": ["unmapped"]}, None, []),
    (None, None, "no map", ALL, {"c-vol": ["unmapped"], "d-new": ["unmapped"]}, None, []),
    (None, None, "no map", ALL, {"c-vol": ["unmapped"], "d-new": ["unmapped", "overdue"], "e-ok": ["overdue"]},
     None, ["d-new", "e-ok"]),
])
def test_all_plan_sources_and_fallback(prev, picked, fallback, want_run, want_why, wide, late):
    run, notes = nt.all_plan(ALL, ALL_MAP, prev, picked, fallback, late, CADENCE, history=[], day=0)
    if fallback:
        want_why = {**{n: ["canary"] for n in nt.SMOKE["all"]}, **want_why}
    assert set(run) == set(want_run) and notes["why"] == want_why
    assert set(notes["forced"]) == {n for n, v in want_why.items() if any(x.partition(" ")[0] in nr.FORCED_SOURCES for x in v)}
    assert notes["left_out"] == len(ALL) - len(run) and notes.get("wide") == wide
    assert "cadence" not in notes
    tail = f"; {CADENCE}"
    if not (fallback or prev is None or picked is None):
        n_src = {k: sum(any(x.startswith(k) for x in v) for v in want_why.values())
                 for k in ("changed", "carry-over", "unmapped", "canary", "overdue")}
        assert notes["line"].startswith(f"relevant only since nightly {PREV['name']} @ 3ab64de: {len(run)} of 8 ("
                                        + ", ".join(f"{k} {v}" for k, v in n_src.items()) + ")")
        assert notes["line"].endswith(f"; {len(ALL) - len(run)} left out as unaffected ({wide} of them shared/layout "
                                      "picks only)" + tail)
    else:
        assert notes["line"].startswith("every scenario (fallback: ") and (fallback or "no previous") in notes["line"]
        assert notes["line"].endswith(tail)


def test_smoke_canaries_include_electron_notification_click():
    src = (nt.SLOP / "scenarios" / f"{nt.SMOKE['all'][1]}.py").read_text()
    assert "notif_click.desktop(" in src


def test_last_nightly_and_relevance(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)

    def night(name, done=True, **s):
        d = tmp_path / name
        d.mkdir()
        if s:
            (d / "summary.json").write_text(json.dumps({"sha": "abc", "rows": [], "phase_names": ["all"], **s}))
        if done:
            (d / "done").write_text("")
    night("20261101T000000Z-nightly-aaaa", sha="old")
    night("20261102T000000Z-nightly-bbbb", smoke=True)
    night("20261103T000000Z-nightly-cccc", phase_names=["map"])
    night("20261104T000000Z-nightly-dddd")
    night("20261104T120000Z-nightly-dddd", done=False, sha="unfinished")
    night("20261109T000000Z-nightly-eeee", sha="later")
    got = nt.last_nightly("20261105T000000Z-nightly-ffff")
    assert (got["name"], got["sha"]) == ("20261101T000000Z-nightly-aaaa", "old")
    assert nt.last_nightly(None)["sha"] == "later"
    assert nt.last_nightly("20261101T000000Z-nightly-aaaa") is None
    doc = {"scenarios": {"a": {"sha": "x"}}}
    old, later = nt.last_nightly("20261105T000000Z-nightly-ffff"), nt.last_nightly(None)
    assert nt.relevance({"scenarios": {}}, later) == (None, "no map")
    assert nt.relevance(doc, None) == (None, "no previous nightly with summary.json")

    def boom(_doc, since):
        raise SystemExit(f"slop: --since={since}: not a commit")
    monkeypatch.setattr(nt.covmap, "pick_changed", boom)
    picked, why = nt.relevance(doc, old)
    assert why == "pick since old failed: SystemExit: slop: --since=old: not a commit" and picked is None

    def term(_doc, since):
        raise SystemExit(3)
    monkeypatch.setattr(nt.covmap, "pick_changed", term)
    with pytest.raises(SystemExit) as e:
        nt.relevance(doc, old)
    assert e.value.code == 3
    g0 = {"changed": {"x": ["service/a.py"]}, "untracked": [], "map_missing": {}}
    monkeypatch.setattr(nt.covmap, "pick_changed", lambda _d, since: (g0, {"a": [("own", since)]}, []))
    assert nt.relevance(doc, later) == ({"a": [("own", "later")]}, None)
    blind = [f"service/f{i}.py" for i in range(5)]
    g = {"changed": {"x": blind + ["service/a.py"]}, "untracked": [], "map_missing": {"x": set(blind)}}
    monkeypatch.setattr(nt.covmap, "pick_changed", lambda _d, since: (g, {"a": [("shared", "x")]}, ["WARN x"]))
    picked, why = nt.relevance(doc, later)
    assert why == ("map cannot judge 5 file(s) changed since later: service/f0.py, service/f1.py, service/f2.py "
                   "(+2 more); refresh: slop/run all --map")
    run, notes = nt.all_plan(["a", "b"], doc["scenarios"], later, picked, why, [], "c", history=[], day=0)
    assert run == ["a", "b"] and "every scenario (fallback: map cannot judge 5" in notes["line"]
    assert notes["why"] == {"b": ["unmapped"]}


def test_plan_no_map_still_carries_volume_reds(monkeypatch):
    vol = {"b-vol", "c-vol", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"}
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: p.stem in vol)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: {})
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    monkeypatch.setattr(nt, "last_nightly", lambda before, phase="all": {"name": "N", "sha": "s",
                                                                         "rows": [_row("volume", "c-vol", "FAIL")]})
    monkeypatch.setattr(nt, "map_attempts", lambda before: {})
    monkeypatch.setattr(nt, "all_history", lambda before: [])
    day0 = SimpleNamespace(toordinal=lambda: 0)
    monkeypatch.setattr(nt, "datetime", SimpleNamespace(date=SimpleNamespace(today=lambda: day0)))
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), ["volume", "all"], paths)
    assert notes["line"].startswith("every scenario (fallback: no map); map night every 3 nights") and plan["all"] == NAMES
    assert notes["volume_carry"] == ["c-vol"] and plan["volume"][-1] == "c-vol"


@pytest.mark.parametrize("history", [
    [(["volume", "all"], [_row("volume", "c-vol", "OK")]), (["volume"], [_row("volume", "c-vol", "FAIL")])],
    [(["volume", "all"], [_row("volume", "c-vol", "FAIL")]), (["all"], [_row("all", "a-ui", "OK")])],
])
def test_volume_carry_reads_the_newest_volume_night(history, tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    for i, (phases, rows) in enumerate(history + [(["volume"], [_row("volume", "c-vol", "OK")])]):
        d = tmp_path / f"2026110{i + 1}T000000Z-nightly-aaaa"
        d.mkdir()
        smoke = i == len(history)
        (d / "summary.json").write_text(json.dumps({"sha": "s", "rows": rows, "phase_names": phases,
                                                    "smoke": smoke}))
        (d / "done").write_text("")
    vol = {"b-vol", "c-vol", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"}
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: p.stem in vol)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: {})
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    day0 = SimpleNamespace(toordinal=lambda: 0)
    monkeypatch.setattr(nt, "datetime", SimpleNamespace(date=SimpleNamespace(today=lambda: day0)))
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    _plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), ["volume", "all"], paths,
                                        "20261109T000000Z-nightly-ffff")
    assert notes["volume_carry"] == ["c-vol"]


def test_volume_carry_runs_at_volume(monkeypatch):
    vol = {"b-vol", "c-vol", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"}
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: p.stem in vol)
    prev = {"name": "N", "sha": "s", "rows": [_row("volume", "c-vol", "INFRA"), _row("volume", "b-vol", "FAIL"),
                                              _row("volume", "a-ui", "FAIL"), _row("volume", "gone", "FAIL"),
                                              _row("volume", "2026-11-03-os-ping-push", "OK")]}
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, _why, notes = nt.build_plan(paths, DOC, ["all", "volume"], False, {"x": 3}, day=0, prev=prev, picked={},
                                      vol_prev=prev, history=[])
    assert plan["volume"] == ["2026-11-01-notifications-feed-volume", "2026-11-03-os-ping-push", "b-vol", "c-vol"]
    assert notes["volume_carry"] == ["c-vol"] and "c-vol" not in plan["all"]
    txt = nr._plan_text("S", "abc", False, plan, "r", notes)
    assert "+ 1 not OK last night: c-vol" in txt


@pytest.mark.parametrize("names,day,want", [
    (["d", "b", "a", "c", "e"], 0, ["a", "b", "c"]),
    (["d", "b", "a", "c", "e"], 1, ["d", "e", "a"]),
    (["d", "b", "a", "c", "e"], 2, ["b", "c", "d"]),
    (["b", "a"], 9, ["a", "b"]),
    ([], 5, []),
])
def test_volume_slice(names, day, want):
    assert nt.volume_slice(names, day, 3) == want


def test_volume_rotation_covers_all():
    names = [f"s{i:02d}" for i in range(54)]
    seen = {n for d in range(18) for n in nt.volume_slice(names, 739000 + d)}
    assert seen == set(names)


def C(status, budget=False, name=None):
    return {"name": name or f"c-{status}", "status": status, **({"budget": True} if budget else {})}


@pytest.mark.parametrize("code,checks,meta,map_run,tail,want", [
    (0, [C("pass")], {}, False, "", ("OK", [], None)),
    (0, None, None, False, "", ("OK", [], None)),
    (1, [C("pass"), C("fail")], {}, False, "", ("FAIL", ["c-fail"], None)),
    (1, [C("pass"), C("fail", budget=True)], {}, False, "", ("FAIL", ["c-fail"], None)),
    (1, [C("pass"), C("fail", budget=True)], {}, True, "", ("RED (coverage)", ["c-fail"], None)),
    (1, [C("fail", budget=True), C("fail")], {}, True, "", ("FAIL", ["c-fail", "c-fail"], None)),
    (1, [C("skip")], {}, False, "", ("SKIP", [], None)),
    (1, None, None, False, "ImportError: x", ("INFRA", [], "exit 1 without invariants.json: ImportError")),
    (1, [], {}, False, "", ("INFRA", [], "without invariants.json")),
    (3, [C("fail", name="stack started")], {"infra": "stack: boom"}, False, "", ("INFRA", ["stack started"], "stack: boom")),
    (3, None, None, False, "", ("INFRA", [], "slop/run exit 3")),
    (2, None, None, True, "slop: --map needs a clean tree", ("INFRA", [], "exit 2: slop: --map needs a clean tree")),
    (-9, None, None, False, "", ("INFRA", [], "slop/run exit -9")),
    (75, None, None, False, "INFRA: machine lock x still held after 7201s by pid 9 | gate: y",
     ("INFRA", [], "machine gate: exit 75: INFRA: machine lock")),
])
def test_verdict(code, checks, meta, map_run, tail, want):
    v, failed, infra = nt.verdict(code, checks, meta, map_run=map_run, tail=tail)
    assert (v, failed) == want[:2]
    assert (infra is None) if want[2] is None else want[2] in infra


@pytest.mark.parametrize("gate_line,want", [
    ("INFRA: machine lock /x still held after 7201s by pid 9 (SLOP_LOCK_WAIT_S)",
     "machine gate: machine lock /x still held after 7201s"),
    ("INFRA: thread guard tripped at 2026-11-06T01:00:00Z", "machine gate: thread guard tripped"),
])
def test_verdict_gate_exit_75(gate_line, want):
    v, failed, infra = nt.verdict(75, None, None, tail="last | lines", gate_line=gate_line)
    assert (v, failed) == ("INFRA", []) and infra.startswith(want)


@pytest.mark.parametrize("first,rerun,want", [
    ("FAIL", "OK", "FLAKY"), ("FAIL", "FAIL", "FAIL"), ("FAIL", "INFRA", "INFRA"), ("FAIL", "SKIP", "FAIL"),
    ("FAIL", None, "FAIL"), ("OK", None, "OK"), ("INFRA", None, "INFRA"),
])
def test_settle(first, rerun, want):
    assert nt.settle(first, rerun) == want


@pytest.mark.parametrize("again,verdict,folder,failed,infra", [
    (dict(verdict="OK", folder="F2", failed=[], infra=None, p95={"k": 2}), "FLAKY", "F2", ["x"], None),
    (dict(verdict="FAIL", folder="F2", failed=["y"], infra=None, p95={}), "FAIL", "F2", ["y"], None),
    (dict(verdict="INFRA", folder=None, failed=[], infra="slop/run exit -9", p95={}), "INFRA", None, ["x"],
     "slop/run exit -9"),
])
def test_merge_rerun(again, verdict, folder, failed, infra):
    first = {"phase": "all", "scenario": "s", "verdict": "FAIL", "seconds": 10.0, "folder": "F1", "failed": ["x"],
             "infra": None, "p95": {"k": 1}, "exit": 1, "untimed": []}
    m = nt.merge_rerun(first, {**again, "seconds": 5.0, "untimed": []})
    assert (m["verdict"], m["folder"], m["rerun_folder"], m["failed"], m["infra"]) == (verdict, "F1", folder, failed, infra)
    assert m["first_verdict"] == "FAIL" and m["seconds"] == 15.0 and m["p95"] == (again["p95"] or {"k": 1})
    assert nr._folders(m) == f"F1 -> re-run {folder or '-'}"


@pytest.mark.parametrize("cur,names,replaced,added,missing,keep", [
    ({"a": {"sha": "old"}, "z": {"sha": "z"}}, ["a", "b"], ["a"], ["b"], [], "z"),
    ({"z": {"sha": "z"}}, ["c"], [], [], ["c"], "z"),
    ({}, [], [], [], [], None),
])
def test_merge_map(cur, names, replaced, added, missing, keep):
    got = {"scenarios": {"a": {"sha": "new"}, "b": {"sha": "new"}, "z": {"sha": "NOT-ASKED"}}, "version": 1}
    doc, r, a, m = nt.merge_map({"scenarios": cur, "version": 1}, got, names)
    assert (r, a, m) == (replaced, added, missing)
    assert all(doc["scenarios"][n] == {"sha": "new"} for n in r + a)
    if keep:
        assert doc["scenarios"][keep] == {"sha": "z"}


def test_folder_line_round_trip(tmp_path):
    from slop.lib.report import FOLDER_LINE, parse_folder_line
    p = tmp_path / "20261105T000000Z-x-ab12"
    assert parse_folder_line(FOLDER_LINE.format(path=p)) == p
    assert parse_folder_line("slop: x scale=small -> /tmp/y") is None


def test_child_env_leaves_the_gate():
    env = {"PATH": "/bin", "SLOP_GATED": "1", "SLOP_GATE_PID": "9", "SLOP_GATE_WAIT_S": "3",
           "SLOP_GATE_LOAD": "2.0", "SLOP_LOCK_WAIT_S": "60"}
    assert nt.child_env(env) == {"PATH": "/bin", "SLOP_LOCK_WAIT_S": "7200", "SLOP_NIGHTLY": "1"}
    nt.scrub_gate_env(env)
    assert nt.child_env(env) == {"PATH": "/bin", "SLOP_LOCK_WAIT_S": "7200", "SLOP_NIGHTLY": "1"}
    assert "SLOP_GATED" not in env


def test_child_env_drops_every_gate_var():
    env = {"PATH": "/bin", "SLOP_GATE": "off", "SLOP_GATE_EXCLUSIVE": "1", "SLOP_GATE_LATER": "x", "SLOP_GATED": "1"}
    assert nt.child_env(env) == {"PATH": "/bin", "SLOP_LOCK_WAIT_S": "7200", "SLOP_NIGHTLY": "1"}
    assert nt.scrub_gate_env(env) and env == {"PATH": "/bin"}


@pytest.mark.parametrize("env,had,left", [
    ({"PATH": "/bin"}, False, {"PATH": "/bin"}),
    ({"PATH": "/bin", "SLOP_GATED": "1", "SLOP_GATE_PID": "1"}, True, {"PATH": "/bin"}),
    ({"SLOP_GATED": "1", "SLOP_GATE_PID": "abc"}, True, {}),
    ({"SLOP_GATE_PID": "9", "SLOP_GATE_WAIT_S": "3", "SLOP_GATE_LOAD": "2"}, True, {}),
])
def test_scrub_gate_env(env, had, left):
    assert nt.scrub_gate_env(env) is had and env == left


@pytest.mark.parametrize("phases,smoke,want", [
    ("all,volume,map", False, ["--phases=all,volume,map", "--folder=/e/N"]),
    ("volume", True, ["--phases=volume", "--smoke", "--folder=/e/N"]),
])
def test_child_argv_from_parsed_options(phases, smoke, want):
    args = argparse.Namespace(phases=phases, smoke=smoke, detach=True, dry=False, apply_map=None, folder=None)
    assert nt.child_argv(args, nt.Path("/e/N")) == want


@pytest.mark.parametrize("argv", [["--det"], ["--detac"], ["--sm"], ["--phase=volume"]])
def test_no_abbreviations(argv, capsys):
    with pytest.raises(SystemExit) as e:
        nt.main(argv, {})
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err


def test_stream_timeout_kills_a_child_in_its_own_session(tmp_path):
    inner = "import subprocess, time; subprocess.Popen(['sh', '-c', 'echo $$; exec sleep 60'], start_new_session=True); time.sleep(60)"
    n = nt.Night(tmp_path, tee=True)
    t0 = nt.time.time()
    code, _, tail, killed, _ = n.stream([nt.sys.executable, "-c", inner], tmp_path, timeout=3)
    assert killed and code < 0 and nt.time.time() - t0 < 20
    end = nt.time.time() + 5
    while procs.exists(int(tail)) and nt.time.time() < end:
        nt.time.sleep(0.05)
    assert not procs.exists(int(tail))


def R(phase, name, v, p95=None, **kw):
    r = {"phase": phase, "scenario": name, "verdict": v, "p95": p95 or {}, "seconds": 1.0, "folder": f"F-{name}",
         "failed": [], "infra": None, "run_phases": None, **kw}
    return {"untimed": [] if r["run_phases"] else [r["seconds"]], **r}


def test_changes():
    prev = [R("all", "a", "OK", {"GET /x": 100}), R("all", "b", "FAIL"), R("volume", "c", "OK", {"k": 10})]
    now = [R("all", "a", "FAIL", {"GET /x": 125}), R("all", "b", "FLAKY"), R("volume", "c", "OK", {"k": 11}),
           R("volume", "new", "FAIL"), R("all", "infra-new", "INFRA")]
    c = nt.changes(now, prev)
    assert c["newly_red"] == ["all a", "volume new"] and c["newly_green"] == ["all b"]
    assert c["newly_infra"] == ["all infra-new"]
    assert c["p95"] == ["all a GET /x: 100 -> 125 ms (+25%)"]
    assert nt.changes(now, None)["first"] is True


def _folder(root, name, meta, checks):
    d = root / name
    d.mkdir()
    (d / "metrics.json").write_text(json.dumps(meta))
    (d / "invariants.json").write_text(json.dumps(checks))
    return d


def test_dry_invalid_map_is_one_line_infra(tmp_path, monkeypatch, capsys):
    bad_map = tmp_path / "map.json"
    bad_map.write_text("{invalid")
    monkeypatch.setattr(nt.covmap, "MAP", bad_map)
    monkeypatch.setattr(nt, "scrub_gate_env", lambda _env: False)
    monkeypatch.setattr(nt.gate, "nice10", lambda: None)

    assert nt.main(["--dry"], {}) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("slop: INFRA slop/map.json invalid: Expecting property name")
    assert lines[0].endswith("(restore: git checkout slop/map.json, or slop/run all --map)")


def test_sigterm_during_plan_stops_the_night(tmp_path, monkeypatch):
    import os
    import signal
    import time
    out = tmp_path / "20261130T020000Z-nightly-abcd"
    out.mkdir()
    monkeypatch.setattr(nt, "scrub_gate_env", lambda _env: False)
    monkeypatch.setattr(nt.gate, "nice10", lambda: None)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: {"scenarios": {"a": {"sha": "x"}}})
    monkeypatch.setattr(nt, "last_nightly", lambda *a: {"name": "prev", "sha": "old", "rows": []})
    monkeypatch.setattr(nt, "gate_status", lambda: "")
    swept = []
    monkeypatch.setattr(nt, "sweep", lambda *a: swept.append(a) or 0)

    def killed(_doc, since):
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)
    monkeypatch.setattr(nt.covmap, "pick_changed", killed)
    old = signal.getsignal(signal.SIGTERM)
    try:
        code = nt.main(["--folder", str(out), "--phases", "all"], {"a": tmp_path / "a.py"})
    finally:
        signal.signal(signal.SIGTERM, old)
    assert code == 3 and (out / "done").read_text() == "3\n"
    md = (out / "summary.md").read_text().splitlines()
    assert len(md) == 1 and md[0].startswith("NIGHTLY INFRA 20261130T020000Z: stopped (SIGTERM or exit 3) during plan")
    assert swept == [] and not (out / "plan.txt").exists()


def test_prev_same_phases_and_smoke_earlier_only(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    def night(name, smoke, phases, done=True):
        d = tmp_path / name
        d.mkdir()
        if done:
            (d / "done").write_text("0\n")
        (d / "summary.json").write_text(json.dumps({"rows": [], "smoke": smoke, "phase_names": phases}))
    night("20261101T000000Z-nightly-aaaa", False, ["all", "volume", "map"])
    night("20261102T000000Z-nightly-bbbb", True, ["all", "volume", "map"])
    night("20261103T000000Z-nightly-cccc", False, ["all"])
    night("20261109T000000Z-nightly-dddd", False, ["all", "volume", "map"])
    night("20261104T000000Z-nightly-ffff", False, ["all", "volume", "map"], done=False)
    out = tmp_path / "20261105T000000Z-nightly-eeee"
    assert nt._prev(out, False, ["all", "volume", "map"])[0] == "20261101T000000Z-nightly-aaaa"
    assert nt._prev(out, True, ["all", "volume", "map"])[0] == "20261102T000000Z-nightly-bbbb"


def test_stream_timeout_kills_and_logs(tmp_path):
    n = nt.Night(tmp_path, tee=True)
    code, folder, tail, killed, _ = n.stream(["sh", "-c", "echo started; sleep 30"], tmp_path, timeout=0.5)
    assert killed and code < 0 and tail == "started" and folder is None and n.proc is None
    assert "started" in (tmp_path / "run.log").read_text()
    assert n.stream(["sh", "-c", "echo slop: folder /x/y; exit 2"], tmp_path, timeout=5)[:2] == (2, nt.Path("/x/y"))


def test_app_deps_install_runs_in_the_gate(tmp_path, monkeypatch):
    gate = tmp_path / "gate.py"
    gate.write_text('import os, sys\nprint("argv", *sys.argv[1:], "gated", os.environ.get("SLOP_GATED"), '
                    '"wait", os.environ.get("SLOP_LOCK_WAIT_S"))\nprint("INFRA: no slot free after 7200s", '
                    'file=sys.stderr)\nsys.exit(75)\n')
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "pnpm-lock.yaml").write_text("lock\n")
    monkeypatch.setattr(nt, "GATE_PY", gate)
    monkeypatch.setattr(nt, "APP", tmp_path / "app")
    monkeypatch.setenv("SLOP_GATED", "stale")
    n = nt.Night(tmp_path, tee=True)
    assert n.install_app_deps("app/node_modules missing") == "pnpm install preflight: machine gate: no slot free after 7200s"
    log = (tmp_path / "run.log").read_text()
    assert "argv run -- pnpm install --frozen-lockfile gated None wait 7200" in log


def test_app_deps_install_timeout_includes_gate_wait(tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    monkeypatch.setattr(nt, "APP", tmp_path / "app")
    night = nt.Night(tmp_path, tee=False)
    seen = []
    def timed_out(argv, cwd, *, env, timeout):
        seen.append(timeout)
        return -9, None, "", True, ""
    monkeypatch.setattr(night, "stream", timed_out)
    err = night.install_app_deps("missing")
    assert seen == [nt.INSTALL_DEADLINE_S]
    assert f"timed out after {nt.INSTALL_DEADLINE_S}s" in err
    assert "gate wait 7200s" in err


ADMIT = ("gate: waiting {n}s for admission (holding slot 6): 1-min load 38.41 >= SLOP_MAX_LOAD 12 "
         "(load 38.41, threads 4990, sockets 248; {w}/1800s)")


def fake_snapshot(calls, error=None, release=None):
    def snap(load, cores, waited_s, reason, at_run):
        if release:
            release.wait(5)
        calls.append((waited_s, reason, at_run))
        return {"at": "03:12Z", "load": load, "cores": cores, "waited_s": waited_s, "reason": reason,
                "at_run": at_run, "procs": [] if error else [["node", 412.0, 23]],
                "top": [] if error else [{"pid": 9, "pct": 210.0, "name": "node", "where": "wt"}],
                **({"error": error} if error else {})}
    return snap


def _cpu_lines(n, want=1):
    until = nt.time.monotonic() + 5
    while True:
        lines = [ln for ln in (n.out / "run.log").read_text().splitlines() if ln.startswith("slop: nightly cpu ")]
        if len(lines) >= want or nt.time.monotonic() > until:
            return lines
        nt.time.sleep(0.02)


@pytest.mark.parametrize("error", [None, "FileNotFoundError: ps"])
def test_stream_admission_waits_take_one_cpu_snapshot(tmp_path, monkeypatch, error):
    calls = []
    monkeypatch.setattr(nt.cpu_top, "snapshot", fake_snapshot(calls, error))
    n = nt.Night(tmp_path, tee=True)
    n.mark(phase="all", scenario="slow-connections")
    line = ADMIT.format(n=150, w=120)
    script = f"echo '{line}' >&2; echo '{line}'; echo hello; exit 3"
    assert n.stream(["sh", "-c", script], tmp_path, timeout=10) == (3, None, f"{line} | {line} | hello"[:400],
                                                                       False, "")
    lines = _cpu_lines(n)
    assert calls == [(120, "1-min load 38.41 >= SLOP_MAX_LOAD 12", "all slow-connections")]
    assert len(lines) == 1 and len(n.cpu_waits) == 1
    assert lines[0].startswith("slop: nightly cpu 03:12Z all slow-connections: ")
    assert lines[0].endswith(f"cpu snapshot failed: {error}") if error else "top CPU: node 412% ×23" in lines[0]
    assert "hello" in (tmp_path / "run.log").read_text()


def test_cpu_snapshot_at_most_once_per_cpu_every_s(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(nt.cpu_top, "snapshot", fake_snapshot(calls))
    n = nt.Night(tmp_path, tee=True)
    line = ADMIT.format(n=40, w=30)
    n.stream(["sh", "-c", f"echo '{line}'"], tmp_path)
    assert len(_cpu_lines(n)) == 1
    n.stream(["sh", "-c", f"echo '{line}'"], tmp_path)
    assert len(_cpu_lines(n)) == 1
    n.cpu_at -= nt.CPU_EVERY_S
    n.stream(["sh", "-c", f"echo '{line}'"], tmp_path)
    assert len(_cpu_lines(n, want=2)) == 2 and len(calls) == 2


def test_stalled_cpu_snapshot_does_not_delay_stream(tmp_path, monkeypatch):
    calls, release = [], nt.threading.Event()
    monkeypatch.setattr(nt.cpu_top, "snapshot", fake_snapshot(calls, release=release))
    n = nt.Night(tmp_path, tee=True)
    t0 = nt.time.monotonic()
    script = f"echo '{ADMIT.format(n=0, w=0)}'; echo after; exit {nt.GATE_INFRA}"
    assert n.stream(["sh", "-c", script], tmp_path)[0] == nt.GATE_INFRA
    assert nt.time.monotonic() - t0 < 1.5 and calls == [] and _cpu_lines(n, want=0) == []
    assert (tmp_path / "run.log").read_text().endswith("after\n")
    release.set()
    assert len(_cpu_lines(n)) == 1


@pytest.mark.parametrize("where", ["thread", "snapshot"])
def test_cpu_probe_failure_logs_one_line_and_never_escapes_stream(tmp_path, monkeypatch, where):
    def boom(*a, **k):
        raise RuntimeError("can't start new thread\nsecond line")
    if where == "thread":
        monkeypatch.setattr(nt.threading, "Thread", boom)
    else:
        monkeypatch.setattr(nt.cpu_top, "snapshot", boom)
    n = nt.Night(tmp_path, tee=True)
    n.mark(phase="all", scenario="x")
    assert n.stream(["sh", "-c", f"echo '{ADMIT.format(n=0, w=0)}'; echo after"], tmp_path)[0] == 0
    assert _cpu_lines(n) == ["slop: nightly cpu all x: cpu snapshot failed: RuntimeError: can't start new thread second line"]
    assert "after" in (tmp_path / "run.log").read_text() and n.cpu_waits == []


def test_app_deps_admission_wait_takes_a_cpu_snapshot(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(nt.cpu_top, "snapshot", fake_snapshot(calls))
    gate = tmp_path / "gate.py"
    gate.write_text(f"import sys\nprint({ADMIT.format(n=30, w=0)!r}, file=sys.stderr)\n")
    (tmp_path / "app" / "node_modules").mkdir(parents=True)
    (tmp_path / "app" / "pnpm-lock.yaml").write_text("lock\n")
    monkeypatch.setattr(nt, "GATE_PY", gate)
    monkeypatch.setattr(nt, "APP", tmp_path / "app")
    n = nt.Night(tmp_path, tee=True)
    n.mark(phase="app deps")
    assert n.install_app_deps("app/node_modules missing") is None
    assert len(_cpu_lines(n)) == 1 and calls == [(0, "1-min load 38.41 >= SLOP_MAX_LOAD 12", "app deps")]


def test_apply_map_invalid_current_map_is_infra(tmp_path, monkeypatch):
    import json
    d = tmp_path / "night"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"map": {"mapped": ["a"]}}))
    (d / "map.json").write_text(json.dumps({"scenarios": {"a": {"sha": "x"}}}))
    current = tmp_path / "map.json"
    current.write_text("{")
    monkeypatch.setattr(nt.covmap, "MAP", current)
    assert nt.apply_map(str(d)) == 3


def test_invalid_map_phase_keeps_rows_and_reports_infra(tmp_path, monkeypatch):
    map_file = tmp_path / "map.json"
    map_file.write_text("{")
    night_out = tmp_path / "night"
    night_out.mkdir()
    monkeypatch.setattr(nt.covmap, "MAP", map_file)
    calls = iter([{"scenarios": {}}, nt.covmap.MapInvalid("invalid JSON")])
    def load():
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(nt.covmap, "load_map", load)
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "")
    class Night:
        out = night_out
        status = {"done": 0}
        def mark(self, **kw):
            pass
        def run(self, phase, name):
            return R(phase, name, "OK")
        def stop_child(self):
            pass
        def say(self, *lines):
            pass
    rows, result = nt._map_phase(Night(), ["a"], ["a"], budget=nt.MAP_BUDGET_S)
    assert rows[0]["verdict"] == "INFRA"
    assert "invalid JSON" in rows[0]["infra"]
    assert result["map_error"] == rows[0]["infra"]
    assert result["mapped"] == [] and result["unmapped_left"] == []
    assert (night_out / "map.json").read_text() == "{"


def test_changed_load_not_reported_as_improvement():
    name='2026-11-05-relay-admission'
    old=R('volume',name,'FAIL',{'flood':900},knobs=['--scale=medium','--users=200','--no-ui'])
    new=R('volume',name,'OK',{'flood':600},knobs=nr.effective_knobs('volume',name))
    result=nt.changes([new],[old])
    assert result['p95']==[] and result['newly_green']==[]
    assert 'not comparable' in result['load_changed'][0]
    assert '--users=200' in result['load_changed'][0]
    assert '--users=120' in result['load_changed'][0]
    plan=nr._plan_text('stamp','sha',False,{'volume':[name]},'reason')
    assert '--users=120' in plan and '--users=200' not in plan


def _ph(startup, seeding, execution, teardown, calls=1, failed=0, waits=()):
    return {"startup_s": startup, "seeding_s": seeding, "execution_s": execution, "teardown_s": teardown,
            "seed_calls": calls, "seed_failed": failed, "waits": list(waits)}


def test_merge_rerun_sums_both_attempts_gate_wait_and_run_phases():
    first = {"phase": "all", "scenario": "s", "verdict": "FAIL", "seconds": 10.0, "folder": "F1", "failed": ["x"],
             "infra": None, "p95": {}, "exit": 1, "gate_wait_s": 2.0, "untimed": [],
             "run_phases": _ph(1.0, 2.0, 3.0, 4.0, waits=[{"name": "relay", "seconds": 1.0, "polls": 2}])}
    again = {**first, "verdict": "OK", "seconds": 20.0, "folder": "F2", "failed": [], "gate_wait_s": 3.0,
             "run_phases": _ph(10.0, 20.0, 30.0, 40.0, calls=2, failed=1,
                               waits=[{"name": "relay", "seconds": 3.0, "polls": 4}])}
    m = nt.merge_rerun(first, again)
    assert m["seconds"] == 30.0 and m["gate_wait_s"] == 5.0
    assert m["run_phases"] == _ph(11.0, 22.0, 33.0, 44.0, calls=3, failed=1,
                                  waits=[{"name": "relay", "seconds": 1.0, "polls": 2},
                                         {"name": "relay", "seconds": 3.0, "polls": 4}])


@pytest.mark.parametrize("a,b,want,untimed", [
    (None, None, None, [1.0, 2.0]),
    (_ph(1.0, None, None, 0.5, calls=0), None, _ph(1.0, None, None, 0.5, calls=0), [2.0]),
    (_ph(1.0, None, None, 0.5, calls=0), _ph(2.0, 3.0, 4.0, 5.0), _ph(3.0, 3.0, 4.0, 5.5), []),
])
def test_merge_rerun_phases_with_missing_attempts(a, b, want, untimed):
    first = {"verdict": "FAIL", "seconds": 1.0, "folder": "F1", "failed": ["x"], "infra": None, "p95": {},
             "gate_wait_s": None, "run_phases": a, "untimed": [] if a else [1.0]}
    m = nt.merge_rerun(first, {**first, "verdict": "INFRA", "folder": None, "seconds": 2.0, "gate_wait_s": 4.0,
                               "run_phases": b, "untimed": [] if b else [2.0]})
    assert m["run_phases"] == want and m["gate_wait_s"] == 4.0 and m["untimed"] == untimed and m["seconds"] == 3.0


def test_row_of_copies_run_phases_and_gate_wait(tmp_path):
    ph = _ph(1.5, 0.5, 2.0, 1.0, waits=[{"name": "relay", "seconds": 1.2, "polls": 2}])
    d = _folder(tmp_path, "T-a", {"params": {"lock_wait_s": 4.5}, "run_phases": ph}, [C("pass")])
    r = nt.row_of("all", "a", d, 9.0, 0)
    assert r["run_phases"] == ph and r["gate_wait_s"] == 4.5 and r["untimed"] == []
    none = nt.row_of("all", "a", None, 61.0, 75)
    assert none["run_phases"] is None and none["untimed"] == [61.0]
    nulls = _folder(tmp_path, "T-b", {"run_phases": _ph(None, None, None, None, calls=0)}, [C("pass")])
    assert nt.row_of("all", "b", nulls, 3.0, 3)["untimed"] == [3.0]


def _prev_night(root, stamp, rows, phases=("all", "volume", "map"), smoke=False, *, map_night=False):
    d = root / f"{stamp}-nightly-ab"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"rows": rows, "smoke": smoke, "phase_names": list(phases),
                                                **({"map_night": True} if map_night else {})}))
    (d / "done").write_text("0\n")


def test_prev_rotated_volume_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261110T0100Z", [R("volume", "v1", "FAIL"), R("all", "a", "FAIL")])
    _prev_night(tmp_path, "20261111T0100Z", [R("volume", "v2", "OK"), R("all", "a", "OK")])
    name, rows = nt._prev(tmp_path / "20261112T0100Z-nightly-ab", False, ["volume", "all", "map"])
    assert name == "20261111T0100Z-nightly-ab"
    assert {(r["phase"], r["scenario"], r["verdict"]) for r in rows} == {
        ("volume", "v2", "OK"), ("all", "a", "OK"), ("volume", "v1", "FAIL")}
    c = nt.changes([R("volume", "v1", "FAIL"), R("volume", "v2", "OK")], rows)
    assert c["newly_red"] == []
    assert nt._prev(tmp_path / "20261110T0000Z-nightly-ab", False, ["volume", "all", "map"]) == (None, None)
    monkeypatch.setattr(nt, "PREV_LOOKBACK", 1)
    assert [r["scenario"] for r in nt._prev(tmp_path / "20261112T0100Z-nightly-ab", False, ["all", "volume", "map"])[1]] == ["v2", "a"]


def test_wall_cuts_unstarted_and_stopped_runs(tmp_path, monkeypatch):
    night = nt.Night(tmp_path, tee=False)
    assert night.may_start()
    night.t0 -= nt.WALL_S - nt.LAST_START_S + 1
    assert not night.may_start()
    r = night.run("map", "x")
    assert (r["verdict"], r["cut"], r["folder"]) == ("SKIP", nt.CUT_NOT_RUN, None)
    night.t0 = __import__("time").time()
    monkeypatch.setattr(night, "stream", lambda *a, **k: (setattr(night, "walled", True), (3, None, "", False, ""))[1])
    r = night.run("all", "y")
    assert (r["verdict"], r["cut"], r["infra"]) == ("SKIP", nt.CUT_STOPPED, None)
    rows = [nt.cut_row("map", "x"), r, {**R("all", "z", "FAIL"), "cut": nt.CUT_NO_RERUN}]
    vs = [x["verdict"] for x in rows]
    s = {"headline": nt.headline("S", vs), "sha": "a", "smoke": False, "started": "", "ended": "",
         "load_start": 0.0, "load_end": 0.0, "cores": 1, "rows": rows,
         "phases": {"all": {"wall_s": 1}, "map": {"wall_s": 1}}, "changes": {"first": True}, "prev": None}
    md = nr.digest(s)
    assert "8 h limit: 2 scenarios not run or stopped" in md
    assert nt.CUT_NO_RERUN in md and nr.exit_code(vs) == 1


def test_digest_renders_saved_legacy_map_rule():
    summary = {"headline": "nightly", "sha": "a", "smoke": False, "started": "", "ended": "",
               "load_start": 0.0, "load_end": 0.0, "cores": 1, "rows": [], "phases": {},
               "changes": {"first": True},
               "map": {"rule": "refresh due scenarios", "mapped": ["a"],
                       "restored": "restored", "unmapped_left": []}}

    assert "## map\n- rule: refresh due scenarios\n- entries refreshed: 1" in nr.digest(summary)


def _map_night(tmp_path, monkeypatch, step=0.0, out=None):
    monkeypatch.setattr(nt.covmap, "MAP", tmp_path / "map.json")
    monkeypatch.setattr(nt.covmap, "load_map", lambda: {"scenarios": {}})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "")
    clock = [0.0]
    monkeypatch.setattr(nt.time, "monotonic", lambda: clock[0])
    out = out or tmp_path / "night"
    out.mkdir(parents=True)
    night = nt.Night(out, tee=False)
    started = []

    def stream(argv, cwd, env):
        started.append(argv[1])
        clock[0] += step
        return 0, None, "", False, ""
    monkeypatch.setattr(night, "stream", stream)
    return night, started


@pytest.mark.parametrize("map_ok", [True, False])
def test_wall_pattern_map_budget_cuts_unstarted_runs_not_the_started_one(map_ok, tmp_path, monkeypatch):
    assert nt.MAP_BUDGET_S == 3600 and nt.CUT_MAP_BUDGET == "not run: map budget"
    night, started = _map_night(tmp_path, monkeypatch, step=nt.MAP_BUDGET_S / 2)
    if not map_ok:
        loads = iter([{"scenarios": {}}])

        def load():
            for v in loads:
                return v
            raise nt.covmap.MapInvalid("invalid JSON")
        monkeypatch.setattr(nt.covmap, "load_map", load)
    rows, _ = nt._map_phase(night, ["a", "b", "c", "d"], ["a", "b", "c", "d"], budget=nt.MAP_BUDGET_S)
    assert started == ["a", "b"]
    ran = "OK" if map_ok else "INFRA"
    assert [(r["scenario"], r["verdict"], r.get("cut")) for r in rows] == [
        ("a", ran, None), ("b", ran, None), ("c", "SKIP", "not run: map budget"), ("d", "SKIP", "not run: map budget")]
    assert night.status["done"] == 4
    assert nr._phase_totals(rows, 0).startswith("run phases (0 of 2 attempts timed)")


def test_map_phase_writes_map_result_for_apply_map(tmp_path, monkeypatch):
    night, _ = _map_night(tmp_path, monkeypatch)
    after = iter([{"scenarios": {"a": {"sha": "old"}}}, {"scenarios": {"a": {"sha": "new"}, "b": {"sha": "new"}}}])
    monkeypatch.setattr(nt.covmap, "load_map", lambda: next(after))
    _rows, result = nt._map_phase(night, ["a", "b", "c"], ["a", "b", "c"], budget=nt.MAP_BUDGET_S)
    assert result["mapped"] == ["a", "b"]
    assert json.loads((night.out / "map_result.json").read_text()) == {"mapped": ["a", "b"], "tried": ["a", "b", "c"]}


def test_map_attempts_counts_stopped_nights_by_map_result(tmp_path, monkeypatch):
    ev = tmp_path / "ev"
    monkeypatch.setattr(nt, "EVIDENCE", ev)
    names = ["u0", "u1", "u2", "u3"]
    firsts = []
    for stamp in ("20261201T000000Z", "20261202T000000Z", "20261203T000000Z"):
        folder = ev / f"{stamp}-nightly-abcd"
        tried = nt.map_attempts(folder.name)
        picked, _due = nt.map_pick(names, {}, {}, tried=tried)
        firsts.append((picked[0], tried))
        night, started = _map_night(tmp_path, monkeypatch, step=nt.MAP_BUDGET_S, out=folder)
        nt._map_phase(night, picked, names, budget=nt.MAP_BUDGET_S)
        assert started == [picked[0]] and not (folder / "summary.json").exists()
        (folder / "done").write_text("3\n")
    assert firsts == [("u0", {}), ("u1", {"u0": 0}), ("u2", {"u1": 0, "u0": 1})]


@pytest.mark.parametrize("summary,cached,want", [
    (None, True, "replaced 1, added 1\n  replaced a\n  added b"),
    ({"map": {"mapped": ["a"]}}, False, "replaced 1, added 0\n  replaced a"),
    ("{invalid", True, "replaced 1, added 1\n  replaced a\n  added b"),
])
def test_apply_map_prefers_map_result(summary, cached, want, tmp_path, monkeypatch, capsys):
    d = tmp_path / "20261201T010000Z-nightly-abcd"
    d.mkdir()
    (d / "map.json").write_text(json.dumps({"scenarios": {"a": {"sha": "new"}, "b": {"sha": "new"},
                                                          "z": {"sha": "NOT-ASKED"}}}))
    if cached:
        (d / "map_result.json").write_text(json.dumps({"mapped": ["a", "b"]}))
    if summary:
        (d / "summary.json").write_text(summary if isinstance(summary, str) else json.dumps(summary))
    current = tmp_path / "map.json"
    current.write_text(json.dumps({"scenarios": {"a": {"sha": "old"}, "z": {"sha": "z"}}, "version": 1}))
    monkeypatch.setattr(nt.covmap, "MAP", current)
    monkeypatch.setattr(nt.covmap, "MAP_LOCK", tmp_path / ".map.lock")
    monkeypatch.setattr(nt, "SLOP", tmp_path / "slop")
    assert nt.apply_map(str(d)) == 0
    assert want in capsys.readouterr().out
    got = json.loads(current.read_text())["scenarios"]
    assert got["a"] == {"sha": "new"} and got["z"] == {"sha": "z"} and ("b" in got) == cached


@pytest.mark.parametrize("mapped", [None, {"a-refresh": False}])
def test_apply_map_rejects_malformed_map_result(mapped, tmp_path, monkeypatch, capsys):
    d = tmp_path / "20261201T010000Z-nightly-abcd"
    d.mkdir()
    (d / "map.json").write_text(json.dumps({"scenarios": {"a-refresh": {"sha": "new"}}}))
    (d / "map_result.json").write_text(json.dumps({"mapped": mapped}))
    current = tmp_path / "map.json"
    current.write_text(before := json.dumps({"scenarios": {"a-refresh": {"sha": "old"}}}))
    monkeypatch.setattr(nt.covmap, "MAP", current)
    monkeypatch.setattr(nt.covmap, "MAP_LOCK", tmp_path / ".map.lock")
    assert nt.apply_map(str(d)) == 2
    assert "no map phase result (TypeError: mapped is not a list of names" in capsys.readouterr().out
    assert current.read_text() == before and not (tmp_path / ".map.lock").exists()


WALL_PREV = {"name": "N", "sha": "s", "rows": [
    _row("all", "a-ui", "FAIL"), _row("all", "c-vol", "SKIP", cut="stopped at the 8 h limit"),
    _row("all", "d-new", "SKIP", cut="not run: 8 h limit"), _row("all", "b-vol", "FAIL", cut="no re-run: 8 h limit"),
    _row("map", "a-ui", "SKIP", cut="not run: 8 h limit"), _row("all", "gone", "SKIP", cut="not run: 8 h limit")]}


@pytest.mark.parametrize("run,prev,want", [
    (["a-ui", "b-vol", "c-vol", "d-new", "e-ok"], WALL_PREV, ["c-vol", "d-new", "a-ui", "b-vol", "e-ok"]),
    (["a-ui", "b-vol", "e-ok"], WALL_PREV, ["a-ui", "b-vol", "e-ok"]),
    (["a-ui", "d-new"], {**WALL_PREV, "rows": [_row("all", "a-ui", "FAIL")]}, ["a-ui", "d-new"]),
    (["a-ui", "d-new"], None, ["a-ui", "d-new"]),
])
def test_all_order(run, prev, want):
    assert nt.all_order(run, nt.wall_cut_names(prev), []) == want


def test_build_plan_runs_wall_cut_carry_first_on_fallback_nights(monkeypatch):
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, _why, notes = nt.build_plan(paths, DOC, ["all"], False, {"x": 3}, day=0, prev=WALL_PREV, picked=None,
                                      fallback="no map", history=[])
    assert notes["line"].startswith("every scenario (fallback: no map); map night every")
    assert plan["all"] == ["c-vol", "d-new", "a-ui", "b-vol", "2026-11-03-os-ping-push",
                           "2026-11-01-notifications-feed-volume"]


A_OK, DEPS = R("all", "a", "OK", {"GET /x": 150}), nt.deps_row("all", "a", "pnpm: boom")


@pytest.mark.parametrize("a4, now_a, want_a, green, infra", [
    *[(nt.cut_row("all", "a", c), A_OK, "FAIL", ["all a", "all b"], []) for c in nt.WALL_CUTS],
    (DEPS, DEPS, "INFRA", ["all b"], []), (DEPS, A_OK, "INFRA", ["all b"], []), (R("all", "a", "OK"), DEPS, "OK", ["all b"], ["all a"]),
])
def test_prev_all_row_from_the_last_nightly_it_ran_in(a4, now_a, want_a, green, infra, tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261101T0100Z", [R("all", "a", "FAIL", {"GET /x": 100}), R("all", "b", "OK")])
    _prev_night(tmp_path, "20261102T0100Z", [R("all", "a", "OK")], phases=("all",))
    _prev_night(tmp_path, "20261103T0100Z", [R("all", "a", "OK")], smoke=True)
    _prev_night(tmp_path, "20261104T0100Z", [a4, R("all", "b", "OK")])
    _prev_night(tmp_path, "20261105T0100Z", [R("all", "b", "FAIL")])
    name, rows = nt._prev(tmp_path / "20261106T0100Z-nightly-ab", False, ["all", "volume", "map"])
    assert name == "20261105T0100Z-nightly-ab" and {(r["scenario"], r["verdict"]) for r in rows} == {("a", want_a), ("b", "FAIL")}
    c = nt.changes([now_a, R("all", "b", "OK")], rows)
    p95 = ["all a GET /x: 100 -> 150 ms (+50%)"] if want_a == "FAIL" else []
    assert (c["newly_green"], c["newly_infra"], c["p95"]) == (green, infra, p95)


def _local_sweep(monkeypatch, out):
    monkeypatch.setattr(nt, "app_deps_stale", lambda: None)
    monkeypatch.setattr(nt, "warm_docker", lambda: "stub")
    monkeypatch.setattr(nt, "gate_status", lambda: "")
    monkeypatch.setattr(nt, "scrub_gate_env", lambda env: False)
    monkeypatch.setattr(nt.gate, "nice10", lambda: None)
    monkeypatch.setattr(nt.shutil, "which", lambda name: None)
    monkeypatch.setattr(nt.Night, "start_wall", lambda self: None)
    monkeypatch.setattr(nt, "EVIDENCE", out.parent)


@pytest.mark.parametrize("cut", [nt.CUT_NOT_RUN, nt.CUT_STOPPED])
@pytest.mark.parametrize("forced,result,word,want", [
    (False, "OK", "OK", 0),
    (True, "OK", "INCOMPLETE", 3),
    (True, "FAIL", "RED", 1),
    (False, "FAIL", "RED", 1),
])
def test_sweep_wall_cut_outcome(tmp_path, monkeypatch, cut, forced, result, word, want):
    _local_sweep(monkeypatch, tmp_path)
    (tmp_path / "plan.txt").write_text("plan\n")
    night = nt.Night(tmp_path, tee=False)
    monkeypatch.setattr(night, "run", lambda phase, name: nt.cut_row(phase, name, cut) if name == "cut"
                        else {**nt.row_of(phase, name, None, 1, 0), "verdict": result})
    monkeypatch.setattr(night, "may_start", lambda: False)
    notes = nr.plan_notes("selected", forced=["cut"] if forced else [])
    code = nt.sweep(night, SimpleNamespace(smoke=False), {"volume": ["finished"], "all": ["cut"]},
                    "", "stamp", "sha", ["cut"], notes)
    summary = json.loads((tmp_path / "summary.json").read_text())
    md = (tmp_path / "summary.md").read_text()
    assert code == summary["exit"] == want
    assert md.startswith(f"NIGHTLY {word}") and f"\nexit {want} " in md


@pytest.mark.parametrize("reason,want", [
    ("changed", 3), ("carry-over", 3), ("heavy carry-over", 3), ("heavy overdue", 3),
    ("overdue", 3), (None, 0),
])
def test_fallback_sweep_wall_cut(tmp_path, monkeypatch, reason, want):
    _local_sweep(monkeypatch, tmp_path)
    (tmp_path / "plan.txt").write_text("plan\n")
    night = nt.Night(tmp_path, tee=False)
    monkeypatch.setattr(night, "run", lambda phase, name: nt.cut_row(phase, name, nt.CUT_NOT_RUN)
                        if name == "cut" else nt.row_of(phase, name, None, 1, 0))
    names = ["cut", "ok"]
    if reason == "heavy overdue":
        names += ["a", "b", "c"]
    paths = {n: tmp_path / f"{n}.py" for n in names}
    picked = {"cut": [("own", "scenario file changed")]} if reason == "changed" else {}
    doc = {"scenarios": {n: {"sha": "s"} for n in paths}}
    rows = [_row("all", n, "OK", seconds=nt.HEAVY_MIN_S if reason == "heavy overdue" else 1)
            for n in names if n != "cut"]
    prev = {"name": "latest", "sha": "s",
            "rows": rows + ([_row("all", "cut", "FAIL")] if reason == "carry-over" else [])}
    history = [(prev["name"], prev["rows"])]
    if reason == "heavy carry-over":
        history.append(("older", [_row("all", "cut", "FAIL", seconds=nt.HEAVY_MIN_S)]))
    if reason == "heavy overdue":
        history.append(("older", [_row("all", "cut", "OK", seconds=nt.HEAVY_MIN_S)]))
    if reason == "overdue":
        history *= nt.ALL_CADENCE - 1
    plan, why, notes = nt.build_plan(paths, doc, ["all"], False, {}, day=0, prev=prev, picked=picked,
                                     fallback="map cannot judge 1 file(s)", history=history)
    assert set(plan["all"]) == set(paths)
    code = nt.sweep(night, SimpleNamespace(smoke=False), plan, why, "stamp", "sha", names, notes)
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert code == summary["exit"] == want
    assert summary["headline"].startswith("NIGHTLY INCOMPLETE" if want else "NIGHTLY OK")


@pytest.mark.parametrize("report_fails", [False, True])
def test_sigterm_during_publication_keeps_summary_and_done_consistent(tmp_path, monkeypatch, report_fails):
    import os
    import signal

    _local_sweep(monkeypatch, tmp_path)
    monkeypatch.setattr(nt, "_plan", lambda *a: ({"all": ["a"]}, "", "sha", nr.plan_notes("selected")))
    monkeypatch.setattr(nt.Night, "run", lambda self, phase, name: nt.row_of(phase, name, None, 1, 0))
    write, mark = nt.write_atomic, nt.Night.mark
    marks = []
    raw_row = {"unrecognized": "row"}

    def write_then_term(path, data):
        if path.name == "summary.md":
            if data.startswith("NIGHTLY OK"):
                write(path, data)
                summary_path = path.with_suffix(".json")
                summary = json.loads(summary_path.read_text())
                summary["rows"].append(raw_row)
                write(summary_path, json.dumps(summary))
                os.kill(os.getpid(), signal.SIGTERM)
            if report_fails:
                raise RuntimeError("report failed")
        write(path, data)

    def track_done(self, **kw):
        mark(self, **kw)
        if kw.get("phase") == "done":
            marks.append(kw)

    monkeypatch.setattr(nt, "write_atomic", write_then_term)
    monkeypatch.setattr(nt.Night, "mark", track_done)
    old = signal.getsignal(signal.SIGTERM)
    argv = ["--folder", str(tmp_path), "--phases", "all"]
    if report_fails:
        with pytest.raises(RuntimeError, match="report failed"):
            nt.main(argv, {})
    else:
        assert nt.main(argv, {}) == 3
        assert (tmp_path / "summary.md").read_text().startswith("NIGHTLY INFRA")
    assert signal.getsignal(signal.SIGTERM) == old
    assert (tmp_path / "done").read_text() == "3\n"
    assert len(marks) == 1
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["exit"] == 3 and summary["headline"].startswith("NIGHTLY INFRA")
    assert summary["rows"][-1] == raw_row


def test_interrupted_map_phase_publishes_progress(tmp_path, monkeypatch):
    folder = tmp_path / "20261201T000000Z-nightly-abcd"
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    night, _ = _map_night(tmp_path, monkeypatch, out=folder)
    mapping = {"scenarios": {}}
    monkeypatch.setattr(nt.covmap, "load_map", lambda: mapping)

    def stream(argv, cwd, env):
        if argv[1] == "b":
            assert nt.map_attempts("20261202T000000Z-nightly-abcd") == {"a": 0}
            raise SystemExit(3)
        mapping["scenarios"] = {"a": {"sha": "new"}}
        nt.covmap.MAP.write_text(json.dumps(mapping))
        return 0, None, "", False, ""

    monkeypatch.setattr(night, "stream", stream)
    with pytest.raises(SystemExit, match="3"):
        nt._map_phase(night, ["a", "b", "c"], ["a", "b", "c"], budget=nt.MAP_BUDGET_S)
    (night.out / "summary.json").write_text("{invalid")
    assert nt._map_tried(night.out) == ["a", "b"]
    assert json.loads((night.out / "map_result.json").read_text())["mapped"] == ["a"]


def test_sweep_drains_final_cpu_snapshot(tmp_path, monkeypatch):
    from threading import Event

    _local_sweep(monkeypatch, tmp_path)
    (tmp_path / "plan.txt").write_text("plan\n")
    night = nt.Night(tmp_path, tee=False)
    release = Event()
    monkeypatch.setattr(nt.cpu_top, "snapshot", fake_snapshot([], release=release))

    def run(phase, name):
        night.cpu_probe(10, "busy")
        probe = night.cpu_thread
        join = probe.join

        def release_and_join(timeout=None):
            assert 0 < timeout <= nt.cpu_top.PROBE_S
            release.set()
            join(timeout)

        monkeypatch.setattr(probe, "join", release_and_join)
        return nt.row_of(phase, name, None, 1, 0)

    monkeypatch.setattr(night, "run", run)
    try:
        assert nt.sweep(night, SimpleNamespace(smoke=False), {"all": ["a"]}, "", "stamp", "sha", ["a"],
                        nr.plan_notes("selected")) == 0
        summary = json.loads((tmp_path / "summary.json").read_text())
        assert [snap["at_run"] for snap in summary["cpu_waits"]] == ["all a"]
    finally:
        release.set()
