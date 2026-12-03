from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import pytest

from slop.lib import nightly as nt
from slop.lib import nightly_report as nr
from slop.lib.test_nightly import DOC, MIXED, NAMES, R, _local_sweep, _map_night, _prev_night, _row


def _nightlies(root, specs):
    for name, s, done in specs:
        d = root / name
        d.mkdir()
        if s is not None:
            (d / "summary.json").write_text(s if isinstance(s, str) else json.dumps(s))
        if done:
            (d / "done").write_text("0\n")


def test_all_history_reads_finished_non_smoke_all_nightlies_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    rows = [_row("all", "a", "OK")]
    _nightlies(tmp_path, [
        ("20261101T000000Z-nightly-aaaa", {"phase_names": ["volume", "map", "all"], "rows": rows}, True),
        ("20261102T000000Z-nightly-bbbb", {"phase_names": ["all"], "rows": rows, "smoke": True}, True),
        ("20261103T000000Z-nightly-cccc", {"phase_names": ["volume", "map"], "rows": []}, True),
        ("20261104T000000Z-nightly-dddd", {"phase_names": ["all"], "rows": rows}, False),
        ("20261105T000000Z-nightly-eeee", "{not json", True),
        ("20261106T000000Z-nightly-ffff", {"phase_names": ["all"], "rows": None}, True),
        ("20261107T000000Z-nightly-gggg", None, True),
        ("20261108T000000Z-nightly-hhhh", {"phase_names": ["map", "all"], "rows": []}, True),
        ("20261109T000000Z-nightly-iiii", {"phase_names": ["all"], "rows": rows}, True),
    ])
    assert nt.all_history() == [("20261109T000000Z-nightly-iiii", rows), ("20261108T000000Z-nightly-hhhh", []),
                                ("20261101T000000Z-nightly-aaaa", rows)]
    assert [n for n, _ in nt.all_history("20261109T000000Z-nightly-iiii")] == [
        "20261108T000000Z-nightly-hhhh", "20261101T000000Z-nightly-aaaa"]
    assert [n for n, _ in nt.all_history(lookback=1)] == ["20261109T000000Z-nightly-iiii"]
    assert nt.all_history("20261101T000000Z-nightly-aaaa") == []


def test_one_reader_skips_malformed_rows_and_feeds_last_nightly(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    ok = [_row("all", "a", "OK")]
    bad = [_row("all", [], "OK"), "junk", _row("all", None, "OK"), _row("all", "b", "OK")]
    _nightlies(tmp_path, [(f"2026110{i}T000000Z-nightly-aaaa", {"sha": "s", "phase_names": ["all"], "rows": ok}, True)
                          for i in range(1, 6)]
               + [("20261106T000000Z-nightly-bbbb", {"sha": "s6", "phase_names": ["all"], "rows": bad}, True),
                  ("20261107T000000Z-nightly-cccc", {"phase_names": ["all"], "rows": ok}, True)])
    h = nt.all_history()
    assert h[:2] == [("20261107T000000Z-nightly-cccc", ok), ("20261106T000000Z-nightly-bbbb", [_row("all", "b", "OK")])]
    assert nt.last_nightly() == {"name": "20261106T000000Z-nightly-bbbb", "sha": "s6", "rows": [_row("all", "b", "OK")]}
    assert nt.overdue(["a", "b", "c"], h) == ["c"]


GOOD = {"sha": "s", "phase_names": ["volume", "map", "all"], "rows": [_row("all", "a", "OK"), _row("volume", "v", "OK")]}


@pytest.mark.parametrize("bad", [
    {"phase_names": 17, "rows": []}, {"phase_names": "all", "rows": []}, {"phase_names": ["all", 3], "rows": []},
    {"phase_names": ["all"], "rows": {"a": 1}}, {"sha": 17, "phase_names": ["all"], "rows": []}, [], 17,
])
def test_one_reader_skips_malformed_summaries_for_history_last_and_prev(bad, tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _nightlies(tmp_path, [("20261101T000000Z-nightly-aaaa", bad, True), ("20261102T000000Z-nightly-bbbb", GOOD, True)])
    assert [n for n, _ in nt.all_history()][0] == "20261102T000000Z-nightly-bbbb"
    assert nt.last_nightly("20261102T000000Z-nightly-bbbb") is None
    out = tmp_path / "20261103T000000Z-nightly-cccc"
    assert nt._prev(out, False, ["volume", "map", "all"]) == ("20261102T000000Z-nightly-bbbb", GOOD["rows"])


def test_prev_skips_malformed_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    junk = [_row("all", [], "OK"), "junk", _row("bogus", "x", "OK"), {"phase": "all", "scenario": "y"},
            _row([], "p", "OK"), _row({}, "q", "OK"), _row("volume", "k", "OK", knobs=None),
            _row("all", "c1", "SKIP", cut=[]), _row("all", "c2", "FAIL", rerun_cut={})]
    _nightlies(tmp_path, [("20261101T000000Z-nightly-aaaa", {**GOOD, "rows": junk + GOOD["rows"]}, True)])
    name, rows = nt._prev(tmp_path / "20261102T000000Z-nightly-bbbb", False, ["volume", "map", "all"])
    assert (name, rows) == ("20261101T000000Z-nightly-aaaa", GOOD["rows"])
    assert nt.changes(GOOD["rows"], rows)["first"] is False


@pytest.mark.parametrize("bad", [{"GET /x": "100"}, {"GET /x": 10**400}, {"GET /x": True}, ["100"], "100"])
def test_bad_p95_keeps_the_row_and_its_verdict(bad, tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _nightlies(tmp_path, [
        ("20261101T000000Z-nightly-aaaa", {"sha": "s", "phase_names": ["all"], "rows": [_row("all", "a", "OK", p95={"GET /x": 100})]}, True),
        ("20261102T000000Z-nightly-bbbb", {"sha": "s", "phase_names": ["all"], "rows": [_row("all", "a", "FAIL", p95=bad)]}, True)])
    h = nt.all_history()
    assert [(n, [r["verdict"] for r in rows]) for n, rows in h] == [
        ("20261102T000000Z-nightly-bbbb", ["FAIL"]), ("20261101T000000Z-nightly-aaaa", ["OK"])]
    assert nt.heavy_plan({"a": 600.0}, h, 0, set()).carry == {"a": "FAIL"}
    name, rows = nt._prev(tmp_path / "20261103T000000Z-nightly-cccc", False, ["all"])
    c = nt.changes([_row("all", "a", "OK", p95={"GET /x": 150})], rows)
    assert (name, c["newly_green"], c["p95"]) == ("20261102T000000Z-nightly-bbbb", ["all a"], [])


@pytest.mark.parametrize("now, last", [
    ("100", 100), (150, "100"), (10**400, 100.0), (150.0, 10**400), (True, 100), (150, False),
    (float("inf"), 100), (150, float("nan")), (150, [100]),
], ids=lambda v: "10**400" if v == 10**400 else repr(v))
def test_changes_compares_p95_only_between_finite_numbers(now, last):
    c = nt.changes([_row("all", "a", "OK", p95={"GET /x": now, "GET /y": 200})],
                   [_row("all", "a", "OK", p95={"GET /x": last, "GET /y": 100})])
    assert c["p95"] == ["all a GET /y: 100 -> 200 ms (+100%)"]


@pytest.mark.parametrize("now, last", [("100", {"GET /x": 100}), ({"GET /x": 150}, ["100"]), ([150], 100)])
def test_changes_skips_p95_that_is_not_a_dict(now, last):
    assert nt.changes([_row("all", "a", "OK", p95=now)], [_row("all", "a", "OK", p95=last)])["p95"] == []


def test_prev_all_rows_reach_back_without_volume_and_stop_at_lookback(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261101T0100Z", [R("all", "a", "FAIL"), R("map", "m", "FAIL")], ("all", "map"))
    _prev_night(tmp_path, "20261102T0100Z", [R("all", "b", "OK"), nt.cut_row("all", "a"), R("map", "n", "OK")], ("all", "map"))
    out, now = tmp_path / "20261103T0100Z-nightly-ab", [R("all", "a", "FAIL"), R("all", "b", "OK")]
    name, rows = nt._prev(out, False, ["all", "map"])
    assert name == "20261102T0100Z-nightly-ab"
    assert [(r["phase"], r["scenario"], r["verdict"]) for r in rows] == [("all", "b", "OK"), ("map", "n", "OK"), ("all", "a", "FAIL")]
    assert nt.changes(now, rows)["newly_red"] == []
    monkeypatch.setattr(nt, "PREV_LOOKBACK", 1)
    name, rows = nt._prev(out, False, ["all", "map"])
    assert [r["scenario"] for r in rows] == ["b", "n"] and nt.changes(now, rows)["newly_red"] == ["all a"]


def test_prev_map_night_backfills_wall_cut_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261101T0100Z", [R("map", "a", "FAIL")], ("map",), map_night=True)
    _prev_night(tmp_path, "20261104T0100Z", [nt.cut_row("map", "a")], ("map",), map_night=True)
    _prev_night(tmp_path, "20261105T0100Z", [R("map", "a", "OK")], ("map",))
    out = tmp_path / "20261107T0100Z-nightly-ab"

    name, rows = nt._prev(out, False, ["map"], map_night=True)
    assert name == "20261104T0100Z-nightly-ab"
    assert nt.changes([R("map", "a", "FAIL")], rows)["newly_red"] == []
    monkeypatch.setattr(nt, "PREV_LOOKBACK", 1)
    assert nt._prev(out, False, ["map"], map_night=True) == (name, [])


def test_prev_capped_run_compares_volume_against_map_night(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    phases = ("volume", "map")
    _prev_night(tmp_path, "20261101T0100Z", [R("map", "m", "OK")], phases)
    _prev_night(tmp_path, "20261104T0100Z", [R("volume", "v", "FAIL"), R("map", "m", "FAIL")],
                phases, map_night=True)

    name, rows = nt._prev(tmp_path / "20261105T0100Z-nightly-ab", False, list(phases))
    assert nt.changes([R("volume", "v", "OK"), R("map", "m", "OK")], rows)["newly_green"] == ["volume v"]
    assert name == "20261104T0100Z-nightly-ab"
    assert [r["verdict"] for r in rows if r["phase"] == "map"] == ["OK"]


def test_smoke_prev_keeps_the_head_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261101T0100Z", [R("all", "a", "FAIL"), R("all", "b", "FAIL")], ("all", "map"), smoke=True)
    _prev_night(tmp_path, "20261102T0100Z", [nt.cut_row("all", "a")], ("all", "map"), smoke=True)
    name, rows = nt._prev(tmp_path / "20261103T0100Z-nightly-ab", True, ["all", "map"])
    assert (name, rows) == ("20261102T0100Z-nightly-ab", [nt.cut_row("all", "a")])
    assert nt.changes([R("all", "a", "OK"), R("all", "b", "OK")], rows)["newly_green"] == []


@pytest.mark.parametrize("row", [R("map", "m", "INFRA", cut=nt.CUT_STOPPED), R("map", "m", "SKIP", cut=nt.CUT_MAP_BUDGET),
                                 R("volume", "m", "SKIP", cut=nt.CUT_STOPPED)])
def test_prev_keeps_cut_map_and_volume_rows_as_the_base(row, tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _prev_night(tmp_path, "20261101T0100Z", [{**row, "verdict": "OK", "cut": None}])
    _prev_night(tmp_path, "20261102T0100Z", [row])
    name, rows = nt._prev(tmp_path / "20261103T0100Z-nightly-ab", False, ["all", "volume", "map"])
    assert (name, rows) == ("20261102T0100Z-nightly-ab", [row]) and nt.changes([row], rows)["newly_infra"] == []


def test_app_deps_rows_are_infra_but_not_attempts(tmp_path):
    rows = [nt.deps_row("all", "a", "pnpm: boom"), nt.deps_row("all", "b", "pnpm: boom")]
    assert [(r["verdict"], r["infra"], r["cut"]) for r in rows] == [("INFRA", "pnpm: boom", nt.CUT_APP_DEPS)] * 2
    assert nr._phase_totals(rows, 0).startswith("run phases (0 of 0 attempts timed)")
    assert "untimed none" in nr._phase_totals(rows, 0)
    assert nt.attempt_ages([("n0", rows)]) == {}
    (tmp_path / "summary.json").write_text(json.dumps({"phase_names": ["map"], "rows": [nt.deps_row("map", "m", "x")]}))
    assert nt._map_tried(tmp_path) == []


def test_map_tried_keeps_valid_rows_beside_a_corrupt_one(tmp_path):
    (tmp_path / "summary.json").write_text(json.dumps({"phase_names": ["map"], "rows": [
        _row("map", "a", "OK"), _row("map", 17, "OK"), _row("map", "b", "SKIP", cut=nt.CUT_MAP_BUDGET)]}))
    (tmp_path / "map_result.json").write_text(json.dumps({"mapped": [], "tried": ["z"]}))
    assert nt._map_tried(tmp_path) == ["z"]
    (tmp_path / "map_result.json").unlink()
    assert nt._map_tried(tmp_path) == ["a"]


def _hist(*nights):
    return [(f"202611{30 - i:02d}T010000Z-nightly-{i:04x}", [_row("all", n, v) for n, v in rows])
            for i, rows in enumerate(nights)]


OD_NAMES = ["a", "b", "c", "d"]


@pytest.mark.parametrize("history,want", [
    (_hist(*[[]] * 5), []),
    (_hist(*[[]] * 6), ["a", "b", "c", "d"]),
    (_hist([("a", "OK"), ("b", "FLAKY"), ("c", "FAIL"), ("d", nt.COV_RED)], *[[]] * 5), []),
    (_hist([("a", "SKIP"), ("b", "INFRA"), ("c", "OK")], *[[]] * 5), ["a", "b", "d"]),
    (_hist(*[[]] * 5, [("a", "OK")], [("b", "OK")]), ["b", "c", "d"]),
    (_hist([("gone", "OK")], *[[]] * 5), ["a", "b", "c", "d"]),
])
def test_overdue(history, want):
    assert nt.overdue(OD_NAMES, history, nt.ALL_CADENCE - 1) == want


def test_overdue_ignores_other_phases():
    h = [("n", [_row("map", "a", "OK"), _row("volume", "b", "OK"), _row("all", "c", "OK")])] * 6
    assert nt.overdue(OD_NAMES, h, 6) == ["a", "b", "d"]


def test_overdue_skips_smoke_nightlies_through_the_reader(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    ok = [_row("all", n, "OK") for n in OD_NAMES]
    _nightlies(tmp_path, [(f"2026110{i}T000000Z-nightly-aaaa", {"phase_names": ["all"], "rows": []}, True)
                          for i in range(1, 7)]
               + [("20261107T000000Z-nightly-smok", {"phase_names": ["all"], "rows": ok, "smoke": True}, True)])
    assert nt.overdue(OD_NAMES, nt.all_history(), 6) == OD_NAMES


CAD = "map night every 3 nights; every scenario within 7 finished non-map nightlies"


@pytest.mark.parametrize("nights,want", [
    (7, f"{CAD} while each night has room for its front group (window since 2026-11-25)"),
    (6, f"{CAD} while each night has room for its front group (window since 2026-11-25)"),
    (3, f"{CAD} while each night has room for its front group (window not full: 3 of 6 earlier "
        "finished nightlies on disk, no overdue yet)"),
])
def test_cadence_note_names_the_window_oldest_date(nights, want):
    assert nt.cadence_note(_hist(*[[]] * nights)) == want


ORDER_PREV = {"name": "N", "sha": "s", "rows": [_row("all", "b", "SKIP", cut=nt.CUT_NOT_RUN),
                                                _row("all", "c", "SKIP", cut=nt.CUT_STOPPED), _row("all", "e", "FAIL")]}


@pytest.mark.parametrize("late,history,want", [
    ([], [], ["b", "c", "a", "d", "e", "f"]),
    (["f", "a"], [], ["a", "b", "c", "f", "d", "e"]),
    (["f"], _hist([("a", "OK"), ("e", "FAIL")], [("b", "OK")], [("c", "FLAKY")]), ["f", "c", "b", "a", "d", "e"]),
    (["f"], _hist([("b", "SKIP"), ("c", "INFRA")], [("f", "OK"), ("c", "OK")]), ["f", "b", "c", "a", "d", "e"]),
    ([], [("n0", [_row("all", "b", "SKIP", cut=nt.CUT_NOT_RUN)]), ("n1", [_row("all", "c", "OK")])],
     ["b", "c", "a", "d", "e", "f"]),
    ([], [("n0", [_row("all", "b", "INFRA", cut=nt.CUT_APP_DEPS)]), ("n1", [_row("all", "c", "OK")])],
     ["b", "c", "a", "d", "e", "f"]),
    ([], _hist([("b", "OK")], [("c", "OK")]), ["c", "b", "a", "d", "e", "f"]),
])
def test_all_order_front_group_oldest_last_attempt_first(late, history, want):
    assert nt.all_order(["a", "b", "c", "d", "e", "f"], nt.wall_cut_names(ORDER_PREV).union(late), history) == want


def test_all_order_beyond_the_lookback_counts_as_never_run(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    _nightlies(tmp_path, [(f"20261{i // 28 + 1:01d}{i % 28 + 1:02d}T000000Z-nightly-aaaa",
                           {"phase_names": ["all"], "rows": [_row("all", {0: "c", 1: "d"}.get(i, "a"), "OK")] if i < 2
                            else []}, True) for i in range(nt.PREV_LOOKBACK + 1)])
    h = nt.all_history()
    assert len(h) == nt.PREV_LOOKBACK and nt.result_ages(h) == {"d": nt.PREV_LOOKBACK}
    assert nt.all_order(["a", "b", "c", "d"], {"a", "b", "c", "d"}, h) == ["a", "b", "c", "d"]


@pytest.mark.parametrize("names,room,nights,infra", [(list("abcde"), 2, 14, ""), (list("abcdefghij"), 3, 21, ""),
                                                      (list("abcdefg"), 1, 30, ""), (list("abcde"), 2, 21, "ab")])
def test_all_order_wall_never_starves_a_name(names, room, nights, infra):
    history, got, tried = [], {n: [] for n in names}, {n: [] for n in names}
    for night in range(nights):
        prev = {"name": f"n{night}", "sha": "s", "rows": history[0][1]} if history else None
        order = nt.all_order(names, nt.wall_cut_names(prev).union(nt.overdue(names, history)), history)
        rows = [_row("all", n, "INFRA" if n in infra else "OK") if i < room
                else _row("all", n, "SKIP", cut=nt.CUT_NOT_RUN) for i, n in enumerate(order)]
        for r in rows:
            if r["verdict"] != "SKIP":
                tried[r["scenario"]].append(night)
            if r["verdict"] == "OK":
                got[r["scenario"]].append(night)
        history.insert(0, (f"n{night}", rows))
    bound = -(-len(names) // room)

    def gap(ran):
        return max(b - a for a, b in zip([-1] + ran, ran + [nights]))
    assert all(gap(ran) <= bound for ran in tried.values()), tried
    assert all(gap(ran) <= min(bound, nt.ALL_CADENCE) for n, ran in got.items() if n not in infra), got


@pytest.mark.parametrize("picked,fallback,want_all", [
    ({}, None, ["d-new", "c-vol", "b-vol", "2026-11-03-os-ping-push"]),
    (None, "no map", ["d-new", "c-vol", "a-ui", "b-vol", "2026-11-03-os-ping-push",
                      "2026-11-01-notifications-feed-volume"]),
])
def test_build_plan_runs_overdue_first_and_states_cadence(picked, fallback, want_all, monkeypatch):
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    fresh = [("a-ui", "OK"), ("b-vol", "FAIL"), ("2026-11-03-os-ping-push", "OK"),
             ("2026-11-01-notifications-feed-volume", "OK")]
    history = _hist(fresh, *[[]] * 5, [("c-vol", "OK")])
    prev = {"name": history[0][0], "sha": "s", "rows": history[0][1] + [_row("all", "d-new", "SKIP", cut=nt.CUT_NOT_RUN)]}
    plan, _why, notes = nt.build_plan(paths, DOC, ["all"], False, {"x": 3}, day=0, prev=prev, picked=picked,
                                      fallback=fallback, history=history)
    assert plan["all"] == want_all
    assert notes["line"].endswith(f"; {CAD} while each "
                                  "night has room for its front group (window since 2026-11-25)")
    assert notes["why"]["c-vol"] == ["overdue"] and notes["why"]["d-new"][-2:] == ["unmapped", "overdue"]
    assert ("overdue 2)" in notes["line"]) == (picked is not None)
    txt = nr._plan_text("S", "abc", False, plan, "r", notes)
    assert "  c-vol small, UI on  <- overdue" in txt and "unmapped; overdue\n" in txt.split("  d-new small, UI on  <- ")[1]
    placeholder = {"scenarios": {**DOC["scenarios"], "c-vol": {"scale": "small"}}}
    smoke, _w, smoke_notes = nt.build_plan(paths, placeholder, ["all", "map"], True, {"x": 3}, day=0, prev=prev,
                                           history=history)
    assert smoke == {"map": ["c-vol", "d-new"], "all": ["2026-11-03-os-ping-push"]} and smoke_notes["line"] == "smoke set"


def test_map_digest_counts_sha_less_entries_as_unmapped_left(tmp_path, monkeypatch):
    night, _ = _map_night(tmp_path, monkeypatch)
    after = iter([{"scenarios": {}}, {"scenarios": {"a": {"sha": "new"}, "c": {"scale": "small"}}}])
    monkeypatch.setattr(nt.covmap, "load_map", lambda: next(after))
    _rows, result = nt._map_phase(night, ["a"], ["a", "b", "c"], budget=nt.MAP_BUDGET_S)
    assert result["unmapped_left"] == ["b", "c"]


def test_plan_reads_history_for_overdue_never_for_smoke(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "EVIDENCE", tmp_path)
    ok = [_row("all", n, "OK") for n in NAMES if n != "c-vol"]
    bad = ok + [_row("all", [], "OK"), _row("all", {"x": 1}, "FAIL"), "junk"]
    _nightlies(tmp_path, [(f"2026110{i}T010000Z-nightly-aaaa", {"sha": "s", "phase_names": ["all"],
                                                                "rows": bad if i == 1 else ok}, True)
                          for i in range(1, 7)]
               + [("20261031T010000Z-nightly-zzzz", {"sha": "s", "phase_names": 17, "rows": "junk"}, True),
                  ("20261108T010000Z-nightly-cccc", {"sha": "s", "phase_names": ["all"],
                                                     "rows": [_row("all", "c-vol", "OK")]}, True)])
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: DOC)
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {"x": 3})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    monkeypatch.setattr(nt, "relevance", lambda doc, prev: ({}, None))
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), ["all"], paths,
                                       "20261107T010000Z-nightly-bbbb")
    assert notes["why"]["c-vol"] == ["overdue"] and plan["all"][0] == "c-vol"
    assert "(window since 2026-11-01)" in notes["line"]

    def boom(*_a, **_k):
        raise AssertionError("smoke read history")
    monkeypatch.setattr(nt, "all_history", boom)
    plan, _why, _sha, notes = nt._plan(argparse.Namespace(smoke=True), ["all"], paths)
    assert notes["line"] == "smoke set"


@pytest.mark.parametrize("day,smoke,phases,want", [
    (9, False, ["volume", "map", "all"], True),
    (3, False, ["map", "all"], True),
    (3, False, ["map"], False),
    (3, False, ["volume", "map"], False),
    (10, False, ["volume", "map", "all"], False),
    (11, False, ["volume", "map", "all"], False),
    (9, True, ["volume", "map", "all"], False),
    (9, False, ["volume", "all"], False),
])
def test_is_map_night(day, smoke, phases, want):
    assert nt.is_map_night(day, smoke, phases) is want


MAP_NIGHT_ORDER = ["d-new", "2026-11-03-os-ping-push", "b-vol", "2026-11-01-notifications-feed-volume", "c-vol", "a-ui"]


@pytest.mark.parametrize("map_night,phases,want", [
    (True, ["volume", "map", "all"], {"volume": ["2026-11-01-notifications-feed-volume", "2026-11-03-os-ping-push",
                                                 "b-vol"], "map": MAP_NIGHT_ORDER}),
    (True, ["map", "all"], {"map": MAP_NIGHT_ORDER}),
    (False, ["volume", "map", "all"], {"volume": ["2026-11-01-notifications-feed-volume", "2026-11-03-os-ping-push",
                                                  "b-vol"], "map": ["d-new", "2026-11-03-os-ping-push", "b-vol"],
                                       "all": NAMES}),
])
def test_build_plan_map_night_maps_every_scenario_and_rests_all(map_night, phases, want, monkeypatch):
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: p.stem in
                        {"b-vol", "c-vol", "2026-11-03-os-ping-push", "2026-11-01-notifications-feed-volume"})
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, why, notes = nt.build_plan(paths, MIXED, phases, False, {"x": 3, "y": 300},
                                     day=0 if map_night else 4, tried={"a-ui": 0, "b-vol": 0}, history=[])
    assert plan == want and list(plan) == list(want)
    assert why.startswith("map night") == map_night == bool(notes.get("map_night"))
    if map_night:
        assert notes["forced"] == MAP_NIGHT_ORDER[:3]
        assert why == ("map night (every 3 nights): all 6 scenarios under --map, the 3 unmapped + stale first,"
                       " no map budget; all phase rests")
        txt = nr._plan_text("S", "abc", False, plan, why, notes)
        assert f"map (6): {why}; only the 8 h limit stops it" in txt and "budget 3600" not in txt


def test_plan_on_map_night_skips_all_inputs(monkeypatch):
    monkeypatch.setattr(nt, "is_map_night", lambda day, smoke, phases: True)
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: DOC)
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {"x": 3})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    monkeypatch.setattr(nt, "map_attempts", lambda before: {})

    def boom(*_a, **_k):
        raise AssertionError("map night read all inputs")
    for f in ("relevance", "all_history", "last_nightly"):
        monkeypatch.setattr(nt, f, boom)
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), ["map", "all"], paths)
    assert list(plan) == ["map"] and sorted(plan["map"]) == sorted(NAMES) and notes["map_night"]


@pytest.mark.parametrize("phases,map_night", [
    (["volume", "map", "all"], True),
    (["map", "all"], True),
    (["map"], False),
    (["volume", "map"], False),
])
def test_plan_map_night_needs_the_all_phase(phases, map_night, monkeypatch):
    day = SimpleNamespace(toordinal=lambda: 739002)
    monkeypatch.setattr(nt, "datetime", SimpleNamespace(date=SimpleNamespace(today=lambda: day)))
    monkeypatch.setattr(nt.covmap, "is_volume", lambda p: False)
    monkeypatch.setattr(nt.covmap, "load_map", lambda: MIXED)
    monkeypatch.setattr(nt.covmap, "map_ages", lambda doc: {"x": 3, "y": 300})
    monkeypatch.setattr(nt.covmap, "git", lambda *a: "abc\n")
    monkeypatch.setattr(nt, "map_attempts", lambda before: {"a-ui": 0, "b-vol": 0})
    monkeypatch.setattr(nt, "last_nightly", lambda before, phase="all": None)
    monkeypatch.setattr(nt, "relevance", lambda doc, prev: ({}, None))
    monkeypatch.setattr(nt, "all_history", lambda before: [])
    paths = {n: nt.SLOP / "scenarios" / f"{n}.py" for n in NAMES}
    plan, why, _sha, notes = nt._plan(argparse.Namespace(smoke=False), phases, paths)
    assert bool(notes.get("map_night")) == map_night == why.startswith("map night") and "all" not in plan
    assert plan["map"] == (MAP_NIGHT_ORDER if map_night else ["d-new", "2026-11-03-os-ping-push", "b-vol"])
    assert ("budget 3600" in nr._plan_text("S", "abc", False, plan, why, notes)) != map_night


def test_map_night_map_phase_has_no_budget(tmp_path, monkeypatch):
    night, started = _map_night(tmp_path, monkeypatch, step=nt.MAP_BUDGET_S)
    rows, _ = nt._map_phase(night, ["a", "b", "c"], ["a", "b", "c"], budget=None)
    assert started == ["a", "b", "c"] and [r.get("cut") for r in rows] == [None, None, None]


@pytest.mark.parametrize("due,map_verdicts,want,word", [
    (1, ["OK", "RED (coverage)"], 0, "OK"),
    (1, ["FAIL", "OK"], 1, "RED"),
    (1, ["OK", "SKIP"], 0, "OK"),
    (1, ["SKIP", "OK"], 3, "INCOMPLETE"),
    (1, ["SKIP", "SKIP"], 3, "INCOMPLETE"),
    (0, ["SKIP", "SKIP"], 3, "INCOMPLETE"),
])
def test_sweep_map_night_exits_on_map_verdicts(due, map_verdicts, want, word, tmp_path, monkeypatch):
    _local_sweep(monkeypatch, tmp_path)
    (tmp_path / "plan.txt").write_text("plan\n")
    night = nt.Night(tmp_path, tee=False)
    monkeypatch.setattr(night, "run", lambda phase, name: nt.row_of(phase, name, None, 1, 0))
    budgets = []

    def map_phase(night, names, all_names, budget):
        budgets.append(budget)
        rows = [nt.cut_row("map", n) if v == "SKIP" else {**nt.row_of("map", n, None, 1, 0), "verdict": v}
                for n, v in zip(names, map_verdicts)]
        return rows, {"mapped": names, "unmapped_left": [], "restored": "restored", "map_error": None}
    monkeypatch.setattr(nt, "_map_phase", map_phase)
    why = nt.map_night_rule(2, due)
    notes = {**nr.plan_notes(why, forced=["a"] if due else []), "map_night": True}
    code = nt.sweep(night, SimpleNamespace(smoke=False), {"volume": ["v"], "map": ["a", "b"]}, why, "stamp", "sha",
                    ["a", "b"], notes)
    s = json.loads((tmp_path / "summary.json").read_text())
    md = (tmp_path / "summary.md").read_text()
    assert code == s["exit"] == want and budgets == [None]
    assert s["phase_names"] == ["volume", "map"] and s["all_plan"] is None
    assert md.startswith(f"NIGHTLY {word}") and f"- rule: {why}" in md
    cuts = map_verdicts.count("SKIP")
    assert (f"8 h limit: {cuts} map runs not run or stopped (unmapped / stale ones stay due" in md) == bool(cuts)
    assert "the next night runs them" not in md


@pytest.mark.parametrize("map_night", [True, False])
def test_sweep_reports_map_rule_when_app_deps_fail(map_night, tmp_path, monkeypatch):
    _local_sweep(monkeypatch, tmp_path)
    why = nt.map_night_rule(1, 1) if map_night else nt.map_rule({}, 1, 1)
    notes = {**nr.plan_notes(why, forced=["a"]), "map_night": map_night}
    plan = {"map": ["a"]}
    (tmp_path / "plan.txt").write_text(nr._plan_text("S", "sha", False, plan, why, notes))
    night = nt.Night(tmp_path, tee=False)
    monkeypatch.setattr(nt, "app_deps_stale", lambda: "missing")
    monkeypatch.setattr(night, "install_app_deps", lambda _stale: "install failed")

    assert nt.sweep(night, SimpleNamespace(smoke=False), plan, why, "S", "sha", ["a"], notes) == 3
    summary = json.loads((tmp_path / "summary.json").read_text())
    md = (tmp_path / "summary.md").read_text()
    assert summary["map_rule"] == why and "map" not in summary
    assert summary["rows"][0]["cut"] == nt.CUT_APP_DEPS
    assert f"- rule: {why}" in md and "entries refreshed:" not in md
