import importlib.util
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

SRC = Path(__file__).parents[2] / "scripts/automation-cost/bench.py"
spec = importlib.util.spec_from_file_location("automation_cost_bench", SRC)
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)

LAT = {"n": 40, "p50": 9.0, "p95": 20.0}
GOOD = {"args": {"creators": 2}, "chat": {"open": LAT, "send": LAT, "bad": []}, "config_failures": [], "ws_live": {"1": 1, "2": 1},
        "runs": {"send_welcome": {"runs": 3, "noop": 3, "status": Counter(ok=2, running=1), "sample": None}}}


@pytest.mark.parametrize("change, want", [
    ({}, []), ({"runs": {}}, ["no automation finished a run ok"]),
    ({"runs": {"gen_info": {"runs": 1, "noop": 0, "status": Counter(running=1), "sample": None}}}, ["no automation finished a run ok"]),
    ({"runs": {"gen_info": {"runs": 3, "noop": 3, "status": Counter(error=3), "sample": None}}}, ["no automation finished a run ok"]),
    ({"ws_live": {"1": 1}}, ["1 of 2 Creator sockets live"]), ({"chat": {"bad": []}}, ["no open by the chat probe", "no send by the chat probe"]),
    ({"chat": {"open": LAT, "send": LAT, "bad": [("send", 502, "x")]}}, ["chat probe ('send', 502, 'x')"]),
    ({"config_failures": [("/admin/nudge-config", None, 422, "x")]}, ["config refused ('/admin/nudge-config', None, 422, 'x')"])])
def test_problems_names_what_the_run_did_not_measure(change, want):
    assert ac.problems({**GOOD, **change}) == want


@pytest.mark.parametrize("flag", ["--seconds=0", "--seconds=-5", "--creators=0"])
def test_a_run_of_nothing_is_refused_before_anything_starts(flag):
    r = subprocess.run([sys.executable, str(SRC), flag], capture_output=True, text=True, timeout=50)
    assert r.returncode == 2 and "must be > 0" in r.stderr
