from __future__ import annotations

import pytest

from slop.lib import cpu_top

LOAD = "1-min load 38.41 >= SLOP_MAX_LOAD 12"


@pytest.mark.parametrize("line,want", [
    (f"gate: waiting 150s for admission (holding slot 6): {LOAD} (load 38.41, threads 4990, sockets 248; 120/1800s)",
     (120, LOAD)),
    ("gate: waiting 83s for admission after the stagger (holding slot 6): 1-min load 32.35 >= SLOP_MAX_LOAD 12 "
     "(re-checked after the stagger) (load 32.35, threads 5016, sockets 276; 60/1800s)",
     (60, "1-min load 32.35 >= SLOP_MAX_LOAD 12 (re-checked after the stagger)")),
    ("gate: waiting 40s for admission (holding slot 2): machine threads 12500 >= SLOP_MAX_THREADS_MACHINE 12000 "
     "(load 3.10, threads 12500, sockets 248; 30/1800s)",
     (30, "machine threads 12500 >= SLOP_MAX_THREADS_MACHINE 12000")),
    ("gate: waiting 0s for admission (holding slot 6): machine TCP sockets 9000 >= SLOP_MAX_SOCKETS 8000 "
     "(ephemeral ports 16384) (load 2.00, threads 5000, sockets 9000; 0/1800s)",
     (0, "machine TCP sockets 9000 >= SLOP_MAX_SOCKETS 8000 (ephemeral ports 16384)")),
    ("gate: waiting 30s for one of 6 slots (SLOP_MAX_RUNS): slot 1: pid 4 started", None),
    ("gate: waiting 60s for the runs before this exclusive one (holding slot 6): slot 1: this run is exclusive", None),
    ("gate: stagger: another slot started < 20s ago (SLOP_START_STAGGER_S): starting in 23s", None),
    (f"INFRA: gave up waiting for admission after 1800s (SLOP_LOAD_TIMEOUT 1800s): {LOAD}", None),
    ("slop: nightly all OK 2026-10-30-dispatch-plan (1585s) folder", None),
    (f"gate: waiting 1s for admission (holding slot 1): {LOAD} (load 1, threads 1, sockets 1; {'9' * 4301}/1800s)",
     None),
    ("", None),
])
def test_admission_wait(line, want):
    assert cpu_top.admission_wait(line) == want


def test_parse_ps():
    text = ("  412.0 101 /opt/homebrew/Cellar/node/23.6.1/bin/node\n"
            " 33.5   202 /Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper (Renderer).app/"
            "Contents/MacOS/Google Chrome Helper (Renderer)\n"
            "100.5 303 next-server (v16.2.6)\n"
            "\n"
            "garbage line\n"
            "1.0 notapid node\n"
            "  0.0     1 /sbin/launchd\n")
    assert cpu_top.parse_ps(text) == [(412.0, 101, "node"), (33.5, 202, "Google Chrome Helper (Renderer)"),
                                      (100.5, 303, "next-server (v16.2.6)"), (0.0, 1, "launchd")]


def test_parse_cwd():
    text = "p101\nfcwd\nn/home/me/.tool/worktrees/repo/wt-a\np202\nfcwd\nn/\np303\n"
    assert cpu_top.parse_cwd(text) == {101: "/home/me/.tool/worktrees/repo/wt-a", 202: "/"}


@pytest.mark.parametrize("path,want", [
    ("/home/me/.tool/worktrees/repo/perf-x-p3/app/node_modules", "perf-x-p3"),
    ("/home/me/.tool/worktrees/repo/perf-x-p3", "perf-x-p3"),
    ("/home/me/oi-slop-nightly/slop", "~"),
    ("/home/me/repo", "~"),
    ("/", "?"),
    ("/home/me", "~"),
    ("/home/meow/x", "?"),
    ("/Users/Other/repo", "?"),
    ("/Users/Other/.tool/worktrees/repo/branch", "?"),
    ("/private/tmp/x", "?"),
    ("/Volumes/work/repo", "?"),
])
def test_checkout(path, want):
    label = cpu_top.checkout(path, "/home/me")
    assert label == want
    assert all(prefix not in label for prefix in ("/Users/", "/home/", "/private/"))



def test_groups_sum_count_cut_and_ties():
    rows = [(100.0, 1, "node"), (50.0, 2, "node"), (0.0, 3, "node"), (150.0, 4, "Python"), (20.0, 5, "b"),
            (20.0, 6, "a"), (0.0, 7, "idle")]
    assert cpu_top.groups(rows) == [("Python", 150.0, 1), ("node", 150.0, 3), ("a", 20.0, 1), ("b", 20.0, 1)]
    assert cpu_top.groups(rows, k=2) == [("Python", 150.0, 1), ("node", 150.0, 3)]
    assert cpu_top.groups([(0.1, 1, "z"), (0.2, 2, "z"), (0.3, 3, "a")], k=1) == [("a", 0.3, 1)]


SNAP = {"at": "03:12Z", "load": 38.41, "cores": 16, "waited_s": 120, "reason": LOAD, "at_run": "all slow-connections",
        "procs": [["node", 412.0, 23], ["Python", 260.0, 11]],
        "top": [{"pid": 9, "pct": 210.0, "name": "node", "where": "perf-x-p3"},
                {"pid": 8, "pct": 99.6, "name": "fseventsd", "where": "?"}]}


def test_cpu_line():
    assert cpu_top.cpu_line(SNAP) == (
        "slop: nightly cpu 03:12Z all slow-connections: 1-min load 38.4 on 16 cores, 120s in admission "
        f"({LOAD}); top CPU: node 412% ×23 · Python 260% ×11; biggest: 210% perf-x-p3 node · 100% ? fseventsd")


def test_cpu_line_flags_a_failed_cwd_lookup():
    assert cpu_top.cpu_line({**SNAP, "cwd_error": "lsof exit 1: no cwd for pids 8"}).endswith(
        "biggest: 210% perf-x-p3 node · 100% ? fseventsd; cwd lookup: lsof exit 1: no cwd for pids 8")


def test_err_is_one_line():
    assert cpu_top.err(RuntimeError("lsof exit 2: bad\n  second line\n")) == "RuntimeError: lsof exit 2: bad second line"


def test_cpu_line_error():
    snap = {**SNAP, "procs": [], "top": [], "error": "FileNotFoundError: ps"}
    assert cpu_top.cpu_line(snap) == (
        "slop: nightly cpu 03:12Z all slow-connections: 1-min load 38.4 on 16 cores, 120s in admission "
        f"({LOAD}): cpu snapshot failed: FileNotFoundError: ps")


def test_snapshot_without_ps_or_lsof_is_an_error_dict(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    s = cpu_top.snapshot(13.0, 16, 30, LOAD, "app deps")
    assert s["error"].startswith("FileNotFoundError") and s["procs"] == [] and s["top"] == []
    assert {k: s[k] for k in ("load", "cores", "waited_s", "reason", "at_run")} == {
        "load": 13.0, "cores": 16, "waited_s": 30, "reason": LOAD, "at_run": "app deps"}
    assert cpu_top.cpu_line(s).endswith(f"({LOAD}): cpu snapshot failed: {s['error']}")


def test_snapshot_past_its_deadline_launches_nothing(monkeypatch):
    monkeypatch.setattr(cpu_top, "PROBE_S", 0.0)
    assert cpu_top.snapshot(1.0, 16, 0, LOAD, "all x")["error"] == "TimeoutError: probe deadline passed before ps"


def _snap(at, *top, error=None):
    s = {**SNAP, "at": at, "top": [{"pid": i, "pct": p, "name": n, "where": w} for i, (p, n, w) in enumerate(top)]}
    return {**s, "procs": [], "top": [], "error": error} if error else s


def test_cpu_digest_none_without_snapshots():
    assert cpu_top.cpu_digest([]) is None


def test_cpu_digest_one_snapshot():
    assert cpu_top.cpu_digest([_snap("03:12Z", (210.0, "node", "perf-x-p3"), (99.6, "fseventsd", "~"))]) == (
        "CPU while the gate waited (1 snapshot, 03:12Z–03:12Z): checkouts perf-x-p3 in 1/1 · ~ in 1/1; "
        "executables node in 1/1 (mean 210%) · fseventsd in 1/1 (mean 100%)")


def test_cpu_digest_many_with_shared_checkouts():
    snaps = [_snap("03:00Z", (300.0, "node", "wt-a"), (100.0, "node", "wt-a"), (50.0, "Python", "~"),
                   (40.0, "codex", "?")),
             _snap("03:05Z", (200.0, "node", "wt-a"), (90.0, "Python", "wt-b"), (80.0, "codex", "wt-b"),
                   (10.0, "git", "wt-c")),
             _snap("03:10Z", error="FileNotFoundError: ps"),
             _snap("03:15Z", (120.0, "Python", "wt-b"), (60.0, "git", "wt-c"), (5.0, "zsh", "wt-d"))]
    assert cpu_top.cpu_digest(snaps) == (
        "CPU while the gate waited (4 snapshots, 03:00Z–03:15Z): checkouts wt-a in 2/4 · wt-b in 2/4 · "
        "wt-c in 2/4; executables Python in 3/4 (mean 87%) · node in 2/4 (mean 300%) · codex in 2/4 (mean 60%)")


def test_cpu_digest_all_failed_names_nothing():
    assert cpu_top.cpu_digest([_snap("03:00Z", error="TimeoutError: x")]) == (
        "CPU while the gate waited (1 snapshot, 03:00Z–03:00Z): checkouts none; executables none")
