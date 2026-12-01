from __future__ import annotations

import pytest

from slop.lib import nightly as nt
from slop.lib import nightly_report as nr
from slop.lib.test_nightly import C, R, _folder, _ph


@pytest.mark.parametrize("vs,code,word", [
    (["OK", "OK"], 0, "OK"), (["OK", "FLAKY", "SKIP"], 0, "OK"), (["OK", "FAIL", "FLAKY"], 1, "RED"),
    (["FAIL", "INFRA"], 3, "INFRA"), ([], 3, "SKIPPED"), (["OK", "RED (coverage)"], 0, "OK"),
    (["SKIP", "SKIP"], 3, "SKIPPED"),
])
def test_exit_and_headline(vs, code, word):
    assert nr.exit_code(vs) == code
    assert nr.exit_code(vs, infra=True) == 3 and nt.headline("S", vs, infra=True).startswith("NIGHTLY INFRA")
    h = nt.headline("20261105T000000Z", vs)
    assert h.startswith(f"NIGHTLY {word} 20261105T000000Z: ")
    counts = h.split(": ")[1].split(" of ")[0].split("/")
    assert sum(map(int, counts)) == len(vs)
    assert h.endswith(f" of {len(vs)}" + ("" if vs else " (no work: nothing planned ran)"))


def test_plan_text_and_digest_record_why():
    notes = {"line": "relevant only since nightly N @ s: 2 of 9 (changed 1, carry-over 1, unmapped 0, canary 0); "
                     "7 left out as unaffected", "why": {"a": ["changed (own: scenario file changed)"],
                                                       "b": ["carry-over (all FAIL)"], "c": ["overdue"]},
             "left_out": 7}
    txt = nr._plan_text("S", "abc", False, {"all": ["a", "b", "c"]}, "r", notes)
    assert "all (3): relevant only since nightly N" in txt and "  a small, UI on  <- changed (own:" in txt
    assert "  c small, UI on  <- overdue" in txt
    s = {"headline": "NIGHTLY OK S", "sha": "a", "smoke": False, "started": "", "ended": "", "load_start": 0.0,
         "load_end": 0.0, "cores": 1, "rows": [], "phases": {}, "changes": {"first": True}, "all_plan": notes}
    md = nr.digest(s)
    assert "all plan: relevant only" in md and "7 left out as unaffected" in md
    assert "- changed (1): a" in md and "- carry-over (1): b" in md and "- unmapped" not in md
    assert "- overdue (1): c" in md


def test_digest_from_fake_folders(tmp_path):
    ok = _folder(tmp_path, "T1-a-ok", {"p95_vs_last_green": {"GET /x": 9}, "params": {"lock_wait_s": 7.2}}, [C("pass")])
    bad = _folder(tmp_path, "T2-b-bad", {}, [C("pass"), C("fail", name="nothing dropped")])
    inf = _folder(tmp_path, "T3-c-inf", {"infra": "stack: port taken"}, [C("fail", name="stack started")])
    rows = [nt.row_of("all", "a", ok, 12.3, 0), nt.row_of("all", "b", bad, 20, 1),
            nt.row_of("volume", "c", inf, 5, 3), nt.row_of("map", "d", None, 1, 2, "slop: --map needs a clean tree")]
    assert [r["verdict"] for r in rows] == ["OK", "FAIL", "INFRA", "INFRA"]
    assert rows[0]["p95"] == {"GET /x": 9} and "slop/run exit 2: slop: --map needs" in rows[3]["infra"]
    vs = [r["verdict"] for r in rows]
    s = {"headline": nt.headline("S", vs), "sha": "abc1234", "smoke": True, "started": "t0", "ended": "t1",
         "load_start": 1.0, "load_end": 2.0, "cores": 16, "rows": rows,
         "phases": {"all": {"wall_s": 32}, "volume": {"wall_s": 5}, "map": {"wall_s": 1}},
         "changes": nt.changes(rows, None), "prev": None,
         "map": {"rule": "smoke: unmapped only", "mapped": [], "unmapped_left": ["d"], "restored": "restored"}}
    md = nr.digest(s)
    assert md.splitlines()[0] == "NIGHTLY INFRA S: 1/0/1/2/0 of 4"
    assert "| b | small, UI on | FAIL | 20 | T2-b-bad | nothing dropped |" in md
    assert "infra: stack: port taken" in md and "latest" not in md
    assert "- unmapped left: d" in md
    assert "gate wait: 7s total, max 7s (a)" in md


def test_digest_green_night_is_short():
    rows = [R("all", f"s{i}", "OK") for i in range(60)] + [R("volume", f"v{i}", "OK") for i in range(40)]
    s = {"headline": nt.headline("S", ["OK"] * 100), "sha": "a", "smoke": False, "started": "", "ended": "",
         "load_start": 0.0, "load_end": 0.0, "cores": 1, "rows": rows,
         "phases": {"all": {"wall_s": 1}, "volume": {"wall_s": 1}}, "changes": nt.changes(rows, rows), "prev": "P",
         "map": {"rule": "r", "mapped": ["x", "y"], "unmapped_left": [], "restored": "restored"}}
    md = nr.digest(s)
    assert len(md.splitlines()) <= 60 and "60 OK rows not listed" in md


@pytest.mark.parametrize("extra,want", [
    ({"cpu_waits": [{"at": "03:12Z", "top": [{"pid": 9, "pct": 210.0, "name": "node", "where": "wt-a"}]}]},
     "CPU while the gate waited (1 snapshot, 03:12Z–03:12Z): checkouts wt-a in 1/1; executables node in 1/1 (mean 210%)"),
    ({"cpu_waits": []}, None),
    ({}, None),
])
def test_digest_cpu_line_follows_gate_wait(extra, want):
    rows = [{**R("all", "a", "OK"), "gate_wait_s": 120.0}]
    s = {"headline": "H", "sha": "a", "smoke": False, "started": "", "ended": "", "load_start": 0.0,
         "load_end": 0.0, "cores": 1, "rows": rows, "phases": {"all": {"wall_s": 1}}, "changes": {"first": True},
         "prev": None, **extra}
    lines = nr.digest(s).splitlines()
    gate = next(i for i, ln in enumerate(lines) if ln.startswith("gate wait:"))
    cpu = [ln for ln in lines if ln.startswith("CPU while the gate waited")]
    assert cpu == ([want] if want else []) and (not want or lines[gate + 1] == want)


def test_digest_invalid_map_has_no_refresh_or_unmapped_list():
    s = {"headline": "NIGHTLY INFRA S", "sha": "abc", "smoke": False,
         "started": "", "ended": "", "load_start": 0.0, "load_end": 0.0,
         "cores": 1, "rows": [], "phases": {}, "changes": {"first": True},
         "map": {"rule": "refresh", "mapped": ["a"], "unmapped_left": ["b"],
                 "restored": "restored", "map_error": "invalid JSON"}}
    md = nr.digest(s)
    assert "- INFRA: invalid JSON" in md
    assert "- entries refreshed: n/a" in md
    assert "unmapped left" not in md
    assert "ship:" not in md


def test_digest_totals_timed_attempts_and_lists_untimed_apart(tmp_path):
    first = {**R("all", "f", "FAIL"), "seconds": 40.0, "gate_wait_s": 2.0, "run_phases": _ph(10.0, 2.0, 20.0, 5.0),
             "untimed": []}
    again = {**R("all", "f", "INFRA", seconds=30.0), "folder": None, "gate_wait_s": None}
    ok = {**R("all", "o", "OK"), "seconds": 100.0, "gate_wait_s": 3.0, "run_phases": _ph(30.0, 4.0, 50.0, 10.0),
          "untimed": []}
    rows = [nt.merge_rerun(first, again), ok, {**R("volume", "i", "INFRA", seconds=25.0), "gate_wait_s": None}]
    s = {"headline": "H", "sha": "a", "smoke": False, "started": "", "ended": "", "load_start": 0.0,
         "load_end": 0.0, "cores": 1, "rows": rows, "phases": {"all": {"wall_s": 1}, "volume": {"wall_s": 1}},
         "changes": nt.changes(rows, None), "prev": None}
    md = nr.digest(s)
    assert ("run phases (2 of 4 attempts timed): startup 40s · seeding 6s · execution 70s · teardown 15s; seeding "
            "4.6% of 131s measured run seconds; untimed 2 attempts, 55s wall (no run phases); gate wait 5s"
            ) in md.splitlines(), md


def test_wall_pattern_plan_text_map_line_states_budget():
    txt = nr._plan_text("S", "abc", False, {"map": ["a"]}, "r")
    assert ("map (1): r; budget 3600 s wall, gate waits included, then no map run starts (not run: map budget); "
            "the budget never stops a started run") in txt


def test_digest_heavy_line_after_all_plan_and_resting_never_counts():
    rows = [R("all", "a", "OK"), R("all", "b", "FAIL"), R("all", "c", "OK")]
    history = [("20261128T010000Z-nightly-aaaa", [R("all", n, "OK") for n in "abcd"])]
    hp = nt.heavy_notes(nt.heavy_plan({"a": 600.0, "b": 500.0, "c": 400.0, "d": 350.0}, history, 0, set()),
                        {"b": {"carry-over"}})
    s = {"headline": nt.headline("S", [r["verdict"] for r in rows]), "sha": "a", "smoke": False, "started": "", "ended": "", "load_start": 0.0,
         "load_end": 0.0, "cores": 1, "rows": rows, "phases": {"all": {"wall_s": 1}},
         "changes": nt.changes(rows, history[0][1]), "prev": history[0][0],
         "all_plan": {"line": "every scenario", "why": {"b": ["carry-over (all FAIL)"]}, "heavy": hp}}
    lines = nr.digest(s).splitlines()
    i = lines.index("all plan: every scenario")
    assert lines[i + 1] == nr.heavy_line(hp) and "resting: d OK, 1 nightlies ago (20261128T010000Z-nightly-aaaa)" in lines[i + 1]
    assert sum(ln.startswith("heavy rotation:") for ln in lines) == 1
    assert lines[0] == "NIGHTLY RED S: 2/0/1/0/0 of 3" and lines[3].startswith("exit 1 ")
    assert "## all: 2 OK of 3 (effective knobs per row)" in lines and not any(ln.startswith("| d |") for ln in lines)
