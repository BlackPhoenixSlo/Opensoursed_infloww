from __future__ import annotations

import argparse
import json
import random
from types import SimpleNamespace

import pytest

from slop.lib import nightly as nt
from slop.lib import nightly_report as nr
from slop.lib.test_nightly import DOC, NAMES, _row

TEN = list("abcdefghij")


def _r(name, v="OK", s=400.0, **kw):
    return _row("all", name, v, **{"seconds": s, "gate_wait_s": 0.0, **kw})


def _h(*nights):
    return [(f"202611{28 - i:02d}T010000Z-nightly-{i:04x}", list(rows)) for i, rows in enumerate(nights)]


@pytest.mark.parametrize("row,want", [
    (_r("a", s=400), 400),
    (_r("a", s=700, gate_wait_s=100.0), 600),
    (_r("a", "FLAKY", s=900, gate_wait_s=100.0, rerun_verdict="OK"), 400),
    (_r("a", "FAIL", s=500, cut=nt.CUT_NO_RERUN), 500),
    (_r("a", "INFRA", s=900), None),
    (_r("a", "SKIP", s=0, cut=nt.CUT_NOT_RUN), None),
    (_r("a", "SKIP", s=1500, cut=nt.CUT_STOPPED), None),
    (_r("a", "INFRA", s=0, cut=nt.CUT_APP_DEPS), None),
    (_row("all", "a", "OK", seconds=350), 350),
    (_row("all", "a", "OK", seconds=350, gate_wait_s=None), 350),
    (_row("all", "a", "OK"), None),
    (_r("a", "FAIL", s=1000, rerun_verdict="SKIP"), 500),
    (_r("a", "FAIL", s=1300, rerun_verdict="SKIP", rerun_cut=nt.CUT_STOPPED), None),
    (_r("a", "FAIL", s=1300, rerun_verdict="SKIP", rerun_cut=nt.CUT_NOT_RUN), 1300),
    (_r("a", "FAIL", s=1300, rerun_verdict="FAIL"), 650),
    (_r("a", s=1e309), None),
    (_r("a", s=1e308), None),
    (_r("a", s=10 ** 400), None),
    (_r("a", s=400, gate_wait_s=10 ** 400), None),
    (_r("a", s=100, gate_wait_s=200.0), None),
    (_r("a", s=nt.WALL_S), nt.WALL_S),
    (_r("a", s=nt.WALL_S + 1), None),
    (_r("a", s=float("nan")), None),
    (_r("a", s=400, gate_wait_s=float("inf")), None),
    (_r("a", s="400"), None),
])
def test_attempt_seconds(row, want):
    assert nt.attempt_seconds(row) == want


@pytest.mark.parametrize("again,want", [
    ({"verdict": "SKIP", "seconds": 600.0}, 500), ({"verdict": "SKIP", "seconds": 600.0, "cut": nt.CUT_STOPPED}, None),
    ({"verdict": "SKIP", "seconds": 0, "cut": nt.CUT_NOT_RUN}, 400),
])
def test_attempt_seconds_after_merge_rerun_drops_only_a_wall_cut_rerun(again, want):
    first = {**_r("a", "FAIL", s=400.0), "folder": "f1", "failed": ["x"], "infra": None, "p95": None, "untimed": []}
    m = nt.merge_rerun(first, {**first, "folder": "f2", "failed": [], **again})
    assert nt.attempt_seconds(m) == want and ("rerun_cut" in m) == ("cut" in again)


def test_heavy_set_huge_samples_never_reach_summary_json():
    h = _h([_r("a", s=1e308)], [_r("a", s=1e308)], [_r("b", s=10 ** 400)], [_r("c", s=500)])
    got = nt.heavy_set(h, ["a", "b", "c"])
    assert got == {"c": 500} and json.dumps(got, allow_nan=False)


def test_heavy_set_floor_cap_median_and_drops():
    names = [f"s{i:02d}" for i in range(14)]
    nights = [[_r(n, s=1000 - 10 * i) for i, n in enumerate(names)] + [_r("gone", s=5000), _r(nt.SMOKE["all"][0], s=5000)]
              for _ in range(3)]
    got = nt.heavy_set(_h(*nights), names + [nt.SMOKE["all"][0]])
    assert list(got) == [f"s{i:02d}" for i in range(10)] and got["s00"] == 1000
    assert nt.heavy_set(_h(*nights), names, n=20, floor_s=880) == {f"s{i:02d}": 1000 - 10 * i for i in range(13)}


def test_heavy_set_median_over_newest_k_real_runs_only():
    h = _h([_r("a", s=100)], [_r("a", "INFRA", s=5000)], [_r("a", "SKIP", s=0, cut=nt.CUT_NOT_RUN)],
           [_r("a", s=200)], [_r("a", s=900)], [_r("a", s=900)], [_r("a", s=900)])
    assert nt.heavy_set(h, ["a"], floor_s=0, k=3) == {"a": 200}
    assert nt.heavy_set(h, ["a"], floor_s=0, k=5) == {"a": 900}
    assert nt.heavy_set(h, ["a"], floor_s=300, k=3) == {}
    assert nt.heavy_set([], ["a"]) == {} and nt.heavy_set(_h([_r("a", s=900)]), []) == {}


def test_heavy_set_ignores_other_phases():
    h = _h([_row("volume", "a", "OK", seconds=900), _row("map", "b", "OK", seconds=900), _r("c", s=900)])
    assert nt.heavy_set(h, ["a", "b", "c"]) == {"c": 900}


HEAVY = {n: 400.0 for n in TEN}
GREEN_H = _h(*[[_r(n) for n in TEN]] * 3)


def test_heavy_plan_rotation_covers_every_heavy_within_cadence():
    p = nt.heavy_plan(HEAVY, GREEN_H, 0, set())
    assert (p.cadence, p.per_night, p.off) == (4, nt.HEAVY_PER_NIGHT, None)
    for day in range(40):
        seen = set().union(*(nt.heavy_plan(HEAVY, GREEN_H, d, set()).today for d in range(day, day + p.cadence)))
        assert seen == set(TEN)
    rest = [r["scenario"] for r in p.resting]
    assert sorted(rest + p.today) == TEN and not set(rest) & set(p.today)
    assert all(r == {"scenario": r["scenario"], "verdict": "OK", "nightly": GREEN_H[0][0], "age": 1}
               for r in p.resting)


@pytest.mark.parametrize("row,label", [
    (_r("e", "FAIL"), "FAIL"), (_r("e", "FLAKY"), "FLAKY"), (_r("e", "INFRA"), "INFRA"),
    (_r("e", "SKIP"), "SKIP"), (_r("e", "SKIP", cut=nt.CUT_NOT_RUN), "SKIP"),
    (_r("e", "SKIP", cut=nt.CUT_STOPPED), "SKIP"), (_r("e", nt.COV_RED), nt.COV_RED),
    (_r("e", "FAIL", cut=nt.CUT_NO_RERUN), "FAIL"),
])
def test_heavy_plan_non_ok_newest_row_carries(row, label):
    h = _h([_r(n) for n in TEN if n != "e"] + [row], *(r for _n, r in GREEN_H[1:]))
    p = nt.heavy_plan(HEAVY, h, 0, set())
    assert "e" not in p.today and p.carry == {"e": label}
    assert p.front == (["e"] if row.get("cut") in nt.WALL_CUTS else [])
    assert "e" not in [r["scenario"] for r in p.resting]


def test_heavy_plan_carry_reads_newest_row_anywhere_in_lookback():
    h = _h([_r(n) for n in TEN if n != "e"], [_r(n) for n in TEN if n != "e"], [_r("e", "FAIL")], [_r("e")])
    assert nt.heavy_plan(HEAVY, h, 0, set()).carry == {"e": "FAIL"}
    h = _h([_r(n) for n in TEN if n != "e"], [_r("e")], [_r("e", "FAIL")])
    p = nt.heavy_plan(HEAVY, h, 0, set())
    assert p.carry == {} and {"scenario": "e", "verdict": "OK", "nightly": h[1][0], "age": 2} in p.resting


def test_heavy_plan_no_pick_turns_rotation_off():
    p = nt.heavy_plan(HEAVY, GREEN_H, 0, set(), fallback="no pick")
    assert p.off == "no pick" and p.resting == []
    p = nt.heavy_plan(HEAVY, GREEN_H, 0, set(), fallback="no map")
    assert p.off == "no map" and p.resting == []


def test_heavy_plan_required_scenario_never_rests():
    p = nt.heavy_plan(HEAVY, GREEN_H, 0, {"e", "not-heavy"})
    assert "e" not in [r["scenario"] for r in p.resting]


def test_heavy_plan_overdue_when_no_result_in_newest_cadence_minus_one():
    old = [_r(n) for n in TEN]
    others = [_r(n) for n in TEN if n != "e"]
    h = _h(others + [_r("e", "SKIP", cut=nt.CUT_NOT_RUN)], others + [_r("e", "INFRA")], others, old)
    p = nt.heavy_plan(HEAVY, h, 0, set())
    assert p.overdue == {"e": 4} and "e" in p.carry
    h = _h(others, others, others, old)
    p = nt.heavy_plan(HEAVY, h, 0, set())
    assert p.overdue == {"e": 4} and p.carry == {} and "e" not in [r["scenario"] for r in p.resting]
    assert nt.heavy_plan(HEAVY, _h(others, others, old), 0, set()).overdue == {}
    assert nt.heavy_plan(HEAVY, _h(others, others), 0, set()).overdue == {}
    small = {n: 400.0 for n in "abc"}
    assert nt.heavy_plan(small, _h([], [], [], [_r("a")]), 0, set()).cadence == 1
    assert nt.heavy_plan(small, _h([], [], [], [_r("a")]), 0, set()).overdue == {}


def test_heavy_plan_a_heavy_with_no_row_in_history_runs():
    p = nt.heavy_plan({**HEAVY, "k": 400.0}, GREEN_H, 0, set())
    assert "k" not in p.today and p.carry["k"] == "no row"
    assert "k" not in [r["scenario"] for r in p.resting]


@pytest.mark.parametrize("crash", [set(), {4}, {4, 5}, {2, 9, 10, 11}])
def test_heavy_plan_missed_dates_keep_one_result_per_cadence_finished_nightlies(crash):
    history, cadence = [], -(-len(TEN) // nt.HEAVY_PER_NIGHT)
    for day in range(40):
        if day in crash:
            continue
        p = nt.heavy_plan(HEAVY, history, day, set())
        rest = {r["scenario"] for r in p.resting}
        history.insert(0, (f"n{day:03d}", [_r(n) for n in TEN if n not in rest]))
    finished = [{r["scenario"] for r in rows} for _n, rows in reversed(history)]
    for i in range(len(finished) - cadence + 1):
        assert set().union(*finished[i:i + cadence]) == set(TEN), (i, finished[i:i + cadence])


VERDICTS = ("OK", "OK", "OK", "FAIL", "FLAKY", "INFRA", "SKIP", nt.COV_RED, "CUT")


def _rand_history(rng, names, nights):
    out = []
    for _ in range(nights):
        rows = []
        for n in names:
            if rng.random() < 0.5:
                v = rng.choice(VERDICTS)
                rows.append(_r(n, "SKIP", cut=nt.CUT_NOT_RUN) if v == "CUT" else _r(n, v))
        out.append(rows)
    return _h(*out)


@pytest.mark.parametrize("seed", range(40))
def test_invariant_only_ok_heavies_rest_and_every_forced_heavy_runs(seed):
    rng = random.Random(seed)
    names = [n for n in NAMES if n not in nt.SMOKE["all"]] + ["e-ok", "f-ok", "g-ok", "h-ok"]
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in names}
    history = _rand_history(rng, names, rng.randint(0, 8))
    doc = {"scenarios": {n: {"sha": "x"} for n in names if rng.random() < 0.8}}
    picked = rng.choice([None, {}, {n: [(rng.choice(["own", "flow", "shared", "layout"]), "r")]
                                    for n in names if rng.random() < 0.3}])
    prev = rng.choice([None, {"name": history[0][0], "sha": "s", "rows": history[0][1]}] if history else [None])
    picked = None if prev is None else picked
    fallback = rng.choice([None, "map cannot judge 1 file(s)"]) if picked is not None else "no map"
    day = rng.randint(0, 1000)
    plan, _why, notes = nt.build_plan(paths, doc, ["all"], False, {"x": 3}, day, prev=prev, picked=picked,
                                      fallback=fallback, history=history)
    heavy = nt.heavy_set(history, names)
    if not heavy:
        assert "heavy" not in notes
        return
    hp = notes["heavy"]
    newest = {}
    for night, rows in history:
        for r in rows:
            newest.setdefault(r["scenario"], (r, night))
    resting = {r["scenario"] for r in hp["resting"]}
    for r in hp["resting"]:
        assert newest[r["scenario"]][0]["verdict"] == "OK" and r["verdict"] == "OK"
        assert r["nightly"] == newest[r["scenario"]][1]
    off = picked is None or fallback is not None
    late = nt.overdue(sorted(heavy), history, hp["cadence"] - 1) if hp["cadence"] > 1 else []
    for n in heavy:
        forced = (off or n not in newest or newest[n][0]["verdict"] != "OK" or n in late
                  or n not in {k for k, v in doc["scenarios"].items() if v.get("sha")}
                  or (picked and n in picked and picked[n][0][0] in nt.NIGHTLY_TIERS)
                  or n in nt.volume_slice(sorted(heavy), day, nt.HEAVY_PER_NIGHT))
        assert (n in plan["all"]) == (n not in resting), n
        if forced:
            assert n in plan["all"] and n not in resting, (n, hp)
    assert not resting & set(plan["all"]) and not resting & set(notes["why"])
    by_prefix = {k: sorted(n for n, srcs in notes["why"].items() if any(x.partition(" ")[0] == k for x in srcs))
                 for k in nr.FORCED_SOURCES}
    assert set(notes["forced"]) == {n for v in by_prefix.values() for n in v} <= set(plan["all"])
    assert (hp["carry_over"], hp["late"]) == ([n for n in by_prefix["carry-over"] if n in heavy],
                                              [n for n in by_prefix["overdue"] if n in heavy])
    for srcs in notes["why"].values():
        for k in ("carry-over", "changed", "overdue", "heavy rotation"):
            assert sum(x.startswith((k, f"heavy {k}")) for x in srcs) <= 1, srcs
    assert f"; heavy rotation: {len(resting)} resting, " in notes["line"]
    if picked is not None and fallback is None:
        assert f": {len(plan['all'])} of {len(names)} (" in notes["line"]
    else:
        assert notes["line"].startswith("every scenario (")


GREEN_E = [_r(n) for n in TEN]
NO_E = [_r(n) for n in TEN if n != "e"]


@pytest.mark.parametrize("case,newest,picked,mapped,base,extra", [
    *[(v, [NO_E + [_r("e", v)], GREEN_E, GREEN_E], {}, True, [f"carry-over (all {v})"], [])
      for v in ("FAIL", "FLAKY", "INFRA", "SKIP", nt.COV_RED)],
    ("cut", [NO_E + [_r("e", "SKIP", cut=nt.CUT_NOT_RUN)], GREEN_E, GREEN_E], {}, True,
     [f"carry-over (all SKIP: {nt.CUT_NOT_RUN})"], []),
    ("older carry", [NO_E, NO_E + [_r("e", "FAIL")], GREEN_E], {}, True, [], ["carry-over (heavy, FAIL)"]),
    ("changed own", [GREEN_E] * 3, {"e": [("own", "x")]}, True, ["changed (own: x)"], []),
    ("changed flow", [GREEN_E] * 3, {"e": [("flow", "x")]}, True, ["changed (flow: x)"], []),
    ("unmapped", [GREEN_E] * 3, {}, False, ["unmapped"], []),
    ("overdue", [NO_E, NO_E, NO_E, GREEN_E], {}, True, [], ["overdue (heavy: last result 4 nightlies ago)"]),
    ("no pick", [GREEN_E] * 3, None, True, ["heavy rotation off"], None),
])
def test_invariant_only_ok_heavies_rest_every_forcing_case_runs_on_every_slice(case, newest, picked, mapped, base,
                                                                                extra):
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in TEN}
    doc = {"scenarios": {n: {"sha": "x"} for n in TEN if mapped or n != "e"}}
    history = _h(*newest)
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    for day in range(8):
        plan, _w, notes = nt.build_plan(paths, doc, ["all"], False, {"x": 3}, day, prev=prev, picked=picked,
                                        fallback=None if picked is not None else "no map", history=history)
        resting = notes["heavy"]["resting"]
        assert "e" in plan["all"] and "e" not in {r["scenario"] for r in resting}, (case, day)
        assert all(r["verdict"] == "OK" for r in resting)
        rot = ["heavy rotation"] if extra is not None and "e" in notes["heavy"]["today"] else []
        assert notes["why"]["e"] == base + rot + (extra or []), (case, day)
        assert ("e" in notes["forced"]) == (extra is not None), (case, day)


PATHS = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in TEN + list(nt.SMOKE["all"])}
TEN_DOC = {"scenarios": {n: {"sha": "x"} for n in PATHS}}


def _heavy_night():
    light = [_row("all", n, "OK", seconds=60, gate_wait_s=0.0) for n in nt.SMOKE["all"]]
    return _h(*[[_r(n) for n in TEN] + light] * 3)


@pytest.mark.parametrize("tier", ["own", "flow"])
def test_build_plan_selection_adds_tonights_slice_and_keeps_changed(tier):
    history = _heavy_night()
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev,
                                    picked={"j": [(tier, "x")], "i": [("shared", "x")], "h": [("layout", "x")]},
                                    history=history)
    today = nt.volume_slice(TEN, 0, nt.HEAVY_PER_NIGHT)
    assert set(plan["all"]) == set(nt.SMOKE["all"]) | set(today) | {"j"}
    assert notes["why"]["j"] == [f"changed ({tier}: x)"] and notes["heavy"]["changed"] == ["j"]
    assert all(notes["why"][n] == ["heavy rotation"] for n in today)
    resting = {r["scenario"] for r in notes["heavy"]["resting"]}
    assert resting == set(TEN) - set(today) - {"j"} and not resting & set(notes["why"])
    head = nr._plan_text("S", "abc", False, plan, "r", notes).splitlines()[1]
    assert len(plan["all"]) == 6 and len(resting) == 6
    assert head.startswith(f"all (6): relevant only since nightly {prev['name']} @ s: 6 of 12 (changed 1, ")
    assert "; 6 left out as unaffected (2 of them shared/layout picks only); " in notes["line"]
    assert notes["line"].endswith(f"; heavy rotation: 6 resting, {len(today)} added") and notes["left_out"] == 6


def test_build_plan_fallback_with_a_pick_runs_every_heavy():
    history = _heavy_night()
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev,
                                    picked={"j": [("flow", "service/x.py::f")]},
                                    fallback="map cannot judge 1 file(s)", history=history)
    assert set(plan["all"]) == set(PATHS)
    assert notes["heavy"]["off"] == "map cannot judge 1 file(s)" and notes["heavy"]["resting"] == []
    assert notes["line"].startswith("every scenario (fallback: map cannot judge 1 file(s));")
    assert notes["left_out"] == 0


@pytest.mark.parametrize("prev_none,fallback", [(False, "no map"), (True, "no previous nightly with summary.json")])
def test_build_plan_no_pick_runs_every_heavy(prev_none, fallback):
    history = _heavy_night()
    prev = None if prev_none else {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev, picked=None,
                                    fallback=fallback, history=history)
    assert set(plan["all"]) == set(PATHS) and notes["heavy"]["resting"] == []
    assert notes["heavy"]["off"] == fallback and notes["line"].endswith("; heavy rotation: 0 resting, 0 added")
    assert notes["line"].startswith(f"every scenario (fallback: {fallback});")
    assert all(notes["why"][n] == ["heavy rotation off"] for n in TEN)
    txt = nr._plan_text("S", "abc", False, plan, "r", notes)
    assert f"heavy rotation: off (no pick: {fallback}); all 10 run: {', '.join(TEN)}; rule when on: " in txt


def test_build_plan_unmapped_and_overdue_heavy_run_first_with_sources():
    others = [_r(n) for n in TEN if n != "e"]
    history = _h(others, others, others, [_r(n) for n in TEN])
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    doc = {"scenarios": {n: {"sha": "x"} for n in PATHS if n != "f"}}
    plan, _w, notes = nt.build_plan(PATHS, doc, ["all"], False, {"x": 3}, 0, prev=prev, picked={}, history=history)
    assert plan["all"][0] == "e" and notes["why"]["e"] == ["overdue (heavy: last result 4 nightlies ago)"]
    assert "f" in plan["all"] and notes["why"]["f"] == ["unmapped"] and notes["heavy"]["unmapped"] == ["f"]


def test_build_plan_wall_cut_heavy_carry_runs_first():
    rows = [_r(n) for n in TEN if n != "h"] + [_r("h", "SKIP", cut=nt.CUT_NOT_RUN)]
    history = _h(rows, *(r for _n, r in _heavy_night()))
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev, picked={}, history=history)
    assert plan["all"][0] == "h" and notes["why"]["h"] == [f"carry-over (all SKIP: {nt.CUT_NOT_RUN})"]


def test_build_plan_older_wall_cut_heavy_carry_runs_first():
    cut = [_r(n) for n in TEN if n != "h"] + [_r("h", "SKIP", s=1500, cut=nt.CUT_STOPPED)]
    history = _h([_r(n) for n in TEN if n != "h"], cut, *(r for _n, r in _heavy_night()))
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev, picked={}, history=history)
    assert notes["heavy"]["overdue"] == {} and notes["heavy"]["carry"] == {"h": "SKIP"}
    assert notes["heavy"]["front"] == ["h"]
    assert plan["all"][0] == "h" and notes["why"]["h"] == ["carry-over (heavy, SKIP)"]


def test_build_plan_header_counts_heavy_sources():
    history = _h(NO_E, NO_E + [_r("e", "FAIL")], GREEN_E)
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in TEN}
    doc = {"scenarios": {n: {"sha": "x"} for n in TEN}}
    _p, _w, notes = nt.build_plan(paths, doc, ["all"], False, {"x": 3}, 0, prev=prev, picked={}, history=history)
    assert notes["why"]["e"] == ["carry-over (heavy, FAIL)"] and "(changed 0, carry-over 1, " in notes["line"]


def test_build_plan_overdue_by_both_rules_states_the_heavy_age():
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in TEN}
    doc = {"scenarios": {n: {"sha": "x"} for n in TEN}}
    history = _h(*[NO_E] * (nt.ALL_CADENCE - 1), GREEN_E)
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    assert "e" in nt.overdue(TEN, history)
    _p, _w, notes = nt.build_plan(paths, doc, ["all"], False, {"x": 3}, 0, prev=prev, picked={}, history=history)
    assert notes["why"]["e"] == [f"overdue (heavy: last result {nt.ALL_CADENCE} nightlies ago)"]
    assert ", overdue 1);" in notes["line"]


def test_heavy_line_small_roster_counts():
    p = nt.heavy_plan({"a": 400.0}, _h([_r("a")]), 0, set())
    assert nr.heavy_line(nt.heavy_notes(p, {})).startswith("heavy rotation: 1 of 1 by median")


def test_build_plan_empty_history_and_smoke_unchanged():
    prev = {"name": "N", "sha": "s", "rows": []}
    for kw in ({"picked": {}}, {"picked": None, "fallback": "no map"}):
        a = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev, history=[], **kw)
        light = _h(*[[_row("all", n, "OK", seconds=60) for n in PATHS]] * 3)
        b = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev, history=light, **kw)
        assert "heavy" not in a[2] and "heavy" not in b[2] and "heavy rotation" not in a[2]["line"]
    s0 = nt.build_plan(PATHS, TEN_DOC, ["all", "map"], True, {"x": 3}, 0, prev=prev, history=[])
    s1 = nt.build_plan(PATHS, TEN_DOC, ["all", "map"], True, {"x": 3}, 0, prev=prev, history=_heavy_night())
    assert s0 == s1 and s0[2]["line"] == "smoke set"


def test_plan_text_heavy_line_lists_sources_and_resting():
    rows = [_r(n) for n in TEN if n != "h"] + [_r("h", "FAIL")]
    history = _h(rows, *(r for _n, r in _heavy_night()))
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    plan, _w, notes = nt.build_plan(PATHS, TEN_DOC, ["all"], False, {"x": 3}, 0, prev=prev,
                                    picked={"j": [("own", "x")]}, history=history)
    lines = nr._plan_text("S", "abc", False, plan, "r", notes).splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith("all ("))
    heavy = lines[i + 1]
    assert heavy.startswith(f"heavy rotation: {nt.HEAVY_PER_NIGHT} of 10 by median net s >= {nt.HEAVY_MIN_S}")
    assert "every <= 4 nights" in heavy and "rotation a, b, c" in heavy
    assert "carry-over h (FAIL)" in heavy and "changed j" in heavy
    assert f"d OK, 1 nightlies ago ({history[0][0]})" in heavy
    assert sum(ln.startswith("heavy rotation:") for ln in lines) == 1 and lines[i].startswith("all (7): ")
    assert ": 7 of 12 (" in lines[i] and lines[i].endswith("; heavy rotation: 5 resting, 3 added; effective knobs below")
    assert notes["why"]["h"] == ["carry-over (all FAIL)"]
    assert all(f"  {n} " not in "\n".join(lines) for n in "defgi")


def test_plan_returns_heavy_notes_and_smoke_never_reads_history(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    for i, (name, rows) in enumerate(reversed(_heavy_night())):
        d = tmp_path / f"2026110{i + 1}T010000Z-nightly-aaaa"
        d.mkdir()
        (d / "summary.json").write_text(json.dumps({"sha": "s", "phase_names": ["all"], "rows": rows}))
        (d / "done").write_text("0\n")
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: TEN_DOC)
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {"x": 3})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    monkeypatch.setattr(nt, "relevance", lambda doc, prev: ({}, None))
    day0 = SimpleNamespace(toordinal=lambda: 0)
    monkeypatch.setattr(nt, "datetime", SimpleNamespace(date=SimpleNamespace(today=lambda: day0)))
    plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), ["all"], PATHS, "20261109T010000Z-nightly-bbbb")
    h = notes["heavy"]
    assert h["today"] == ["a", "b", "c"] and len(h["resting"]) == 7 and h["off"] is None
    assert h["resting"][0] == {"scenario": "d", "verdict": "OK", "nightly": "20261103T010000Z-nightly-aaaa", "age": 1}
    assert set(plan["all"]) == set(nt.SMOKE["all"]) | {"a", "b", "c"}
    json.dumps(notes)

    def boom(*_a, **_k):
        raise AssertionError("smoke read history")
    monkeypatch.setattr(nt, "all_history", boom)
    plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=True), ["all"], PATHS)
    assert notes["line"] == "smoke set" and "heavy" not in notes


@pytest.mark.parametrize("why, notes, heavy", [
    ("stopped (SIGTERM or exit 3) during all a", "plan", True),
    ("stopped (SIGTERM or exit 3) during plan ", {}, False),
    ("crashed: RuntimeError: boom", {"line": "smoke set"}, False),
])
def test_stop_md_keeps_the_heavy_line_once_planning_got_that_far(why, notes, heavy):
    hp = nt.heavy_plan({"a": 600.0, "b": 500.0, "c": 400.0, "d": 350.0},
                       [("20261128T010000Z-nightly-aaaa", [_row("all", n, "OK") for n in "abcd"])], 0, set())
    hp = nt.heavy_notes(hp, {})
    md = nr.stop_md("20261130T020000Z", why, {"line": "x", "heavy": hp} if notes == "plan" else notes).splitlines()
    assert md[0] == f"NIGHTLY INFRA 20261130T020000Z: {why} (see run.log)"
    assert md[1:] == ([nr.heavy_line(hp)] if heavy else []) and ("resting: d OK" in md[-1]) == heavy


@pytest.mark.parametrize("n", [9, 10])
@pytest.mark.parametrize("phases", [["all"], ["volume", "all"], list(nt.PHASES)])
def test_heavy_rotation_gives_every_heavy_a_slot_within_cadence_normal_nights(n, phases):
    names = TEN[:n]
    paths = {x: nt.SLOP / "scenarios" / f"{x}.py" for x in names}
    doc = {"scenarios": {x: {"sha": "x"} for x in names}}
    history = _h(*[[_r(x) for x in names]] * 3)
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1]}
    normal = [d for d in range(739000, 739060) if not nt.is_map_night(d, False, phases)]
    today = [nt.build_plan(paths, doc, phases, False, {"x": 3}, d, prev=prev, picked={},
                           history=history)[2]["heavy"]["today"] for d in normal]
    k = -(-n // nt.HEAVY_PER_NIGHT)
    assert all(set().union(*today[i:i + k]) == set(names) for i in range(len(today) - k + 1))
