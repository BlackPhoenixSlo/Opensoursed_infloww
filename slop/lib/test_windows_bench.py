import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from slop.lib import windows_bench as wb


def _mark(cycle: int, v: float) -> dict:
    return {"cycle": cycle, **dict.fromkeys(wb.LINES, v)}


def test_growth_is_measured_from_the_warm_mark():
    g = wb.growth([_mark(6, 10), _mark(30, 15), _mark(56, 20)])
    assert set(g) == set(wb.LINES)
    assert g["timers"] == {"warm": 10, "mid": 15, "final": 20, "x": 2.0, "per_cycle": 0.2}
    assert wb.growth([_mark(6, 0), _mark(16, 5)])["idb"]["x"] is None


def test_actions_before_warm_do_not_count():
    s = wb.action_stats({"acts": {"send": [(0, 900.0), (6, 20.0), (7, 30.0), (8, 40.0), (9, 50.0)], "vault_open": [(1, 5.0)]}}, 6)
    assert s == {"send": {"n": 4, "p50": 40.0, "p95": 50.0, "max": 50.0, "p50_early": 20.0, "p50_late": 40.0}}


def test_delta_drops_what_did_not_change():
    assert wb.delta({"fetch": {"a": 2}, "commits": 4}, {"fetch": {"a": 2, "b": 3}, "commits": 9}) == {"fetch": {"b": 3}, "commits": 5}


def test_heap_groups_add_up_by_kind_and_name():
    snap = {"snapshot": {"meta": {"node_fields": ["type", "name", "id", "self_size"], "node_types": [["object", "string"]]}},
            "nodes": [0, 0, 1, 1000, 0, 0, 2, 500, 1, 1, 3, 200, 1, 2, 4, 100], "strings": ["Map", "hey", "babe"]}
    assert wb.heap_groups(snap, 9) == {"object Map": [2, 1.5], "string": [2, 0.3]}


@pytest.mark.parametrize("chromium", ["exec sleep 60", "exit 1"])
def test_a_chromium_that_never_comes_up_leaves_nothing_behind(tmp_path, monkeypatch, chromium):
    monkeypatch.setattr(wb.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(wb, "BOOT_TRIES", 3)
    exe = tmp_path / "chromium"
    exe.write_text(f"#!/bin/sh\n{chromium}\n")
    exe.chmod(0o755)
    c = wb.Chrome(str(exe), [], False)

    async def go():
        async with c:
            pass

    with pytest.raises(FileNotFoundError):
        asyncio.run(go())
    assert c.proc.returncode is not None
    assert list(tmp_path.glob("nh42-*")) == []


def test_one_chat_needs_the_first_line_still_rows_and_a_landed_jump():
    ok = {"first_line_found": True, "row_shift_px": [0, 1], "quote_jump": {"shown": True}}
    assert wb.one_chat_ok(ok)
    for bad in ({"first_line_found": False}, {"row_shift_px": []}, {"row_shift_px": [0, None]}, {"row_shift_px": [40]}, {"quote_jump": {"shown": False}}):
        assert not wb.one_chat_ok({**ok, **bad})


CFG = {"cycles": 60, "warm": 6, "every": 18, "keys": 12, "reps": 1, "wins": [1, 3]}


@pytest.mark.parametrize("bad", [{"reps": 0}, {"warm": 0}, {"every": 0}, {"keys": 0}, {"wins": [1, 0]}, {"cycles": 6}])
def test_a_count_that_measures_nothing_is_refused(bad):
    wb.check_cfg(CFG)
    with pytest.raises(ValueError, match=f"windows bench: {next(iter(bad))}="):
        wb.check_cfg({**CFG, **bad})


def test_two_builds_of_one_name_are_refused():
    assert list(wb.builds("/x/a/app+/x/b/app")) == ["a", "b"] and wb.builds("") == {}
    for other in ("/x/a/app+/y/a/app", "/x/this/app"):
        with pytest.raises(ValueError, match="second build"):
            wb.builds(other)


def test_a_mark_without_the_query_client_is_named():
    assert wb.blind([{"cycle": 6, "wins": [{"rq": 4}, {"rq": 9}]}, {"cycle": 60, "wins": [{"rq": 4}, {"rq": 0}]}]) == ["cycle 60 window 2"]


class _First:
    async def send(self, *_, **__):
        pass

    js = until = send


def _shift(tabs):
    return wb.Shift(SimpleNamespace(tabs=tabs, send=_First().send), {"account": "1", "fans": [1, 2, 3]}, None, {})


def test_a_window_that_never_opens_ends_the_leg(monkeypatch):
    monkeypatch.setattr(wb, "WINDOW_S", 0.1)
    with pytest.raises(RuntimeError, match="window 2 of 3 never opened"):
        asyncio.run(asyncio.wait_for(_shift([_First()]).open("http://x", [], 3), 5))


def test_a_window_closed_or_added_during_the_leg_ends_it():
    s = _shift([1, 2])
    s.wins = [1, 2]
    s.same_windows()
    for tabs in ([1], [1, 2, 3]):
        s.c.tabs = tabs
        with pytest.raises(RuntimeError, match=f"{len(tabs)} tabs at the end, 2 opened"):
            s.same_windows()


def test_a_dialog_that_never_closes_is_a_missed_action():
    class Stuck:
        async def js(self, expr):
            return None

    async def press():
        pass

    s = wb.Shift(None, {}, None, {})
    assert asyncio.run(s.timed(Stuck(), "vault_close", "gone", "", press)) is False
    assert s.missed == ["0 vault_close  None"]


def test_the_scenario_loads():
    root = Path(__file__).resolve().parents[2]
    code = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path.cwd()))\nfrom slop.lib.cli import load, SCEN\n"
            "m = load(SCEN / '2026-12-28-three-windows-bench.py')\n"
            "n = lambda **kw: m._n_fans(lambda k, d: kw.get(k, d))\n"
            "assert n() == 140\n"
            "for k in m.EXTRA:\n"
            "    assert (n(**{k: 60}, other='x/app'), n(**{k: 60}, other='x/app', order='01')) == (244, 140)")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
