import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_tests_parallel as rtp

RUNNER = Path(rtp.__file__)


def test_longest_first_unknown_files_lead():
    names = [Path(n) for n in ("test_a.py", "test_b.py", "test_c.py", "test_new.py")]
    times = {"test_a.py": 1.0, "test_b.py": 30.0, "test_c.py": 5.0}
    assert [p.name for p in rtp.longest_first(names, times)] == ["test_new.py", "test_b.py", "test_c.py", "test_a.py"]


def test_no_cache_keeps_alphabetical():
    names = [Path(n) for n in ("test_a.py", "test_b.py")]
    assert rtp.longest_first(names, {}) == names


def test_missing_or_corrupt_cache_is_empty(tmp_path):
    assert rtp.load_times(tmp_path / "nope.tsv") == {}
    bad = tmp_path / "bad.tsv"
    bad.write_text("12.0\ttest_a.py\ngarbage\n")
    assert rtp.load_times(bad) == {}
    bad.write_bytes(b"\xff\xfe\x00")
    assert rtp.load_times(bad) == {}


def test_save_merges_with_previous_run(tmp_path):
    f = tmp_path / "sub" / "t.tsv"
    rtp.save_times(f, {"test_a.py": 3.0, "test_b.py": 9.0})
    rtp.save_times(f, {"test_a.py": 4.0})
    assert rtp.load_times(f) == {"test_a.py": 4.0, "test_b.py": 9.0}


def test_key_is_repo_relative(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert rtp.times_path(rtp.REPO / "service" / "tests", False) == tmp_path / "oi-test-times" / "service__tests.tsv"
    assert rtp.times_path(rtp.REPO / "slop" / "lib", True).name == "slop__lib-pytest.tsv"


def test_run_seeds_cache_then_starts_slowest_first(tmp_path):
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_fast.py").write_text("print('fast ok')\n")
    (tests / "test_slow.py").write_text("import time; time.sleep(0.6); print('slow ok')\n")
    env = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin"}
    cmd = [sys.executable, str(RUNNER), str(tests), "-j", "1"]
    first = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert first.returncode == 0, first.stdout
    assert "no timing cache" in first.stdout
    assert first.stdout.index("▶ test_fast.py") < first.stdout.index("▶ test_slow.py")
    second = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert second.returncode == 0, second.stdout
    assert "longest first" in second.stdout
    assert second.stdout.index("▶ test_slow.py") < second.stdout.index("▶ test_fast.py")
    assert "2 files passed, 0 failed" in second.stdout


def test_targeted_and_failed_runs_do_not_poison_cache(tmp_path, monkeypatch):
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_a.py").write_text("print('a ok')\n")
    (tests / "test_b.py").write_text("print('b ok')\n")
    cache_home = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    cache = rtp.times_path(tests, pytest=False)
    rtp.save_times(cache, {"test_a.py": 180.0, "test_b.py": 10.0})
    env = {"XDG_CACHE_HOME": str(cache_home), "PATH": "/usr/bin:/bin"}

    targeted = subprocess.run(
        [sys.executable, str(RUNNER), str(tests), "test_a", "-j", "1"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert targeted.returncode == 0, targeted.stdout
    assert rtp.load_times(cache) == {"test_a.py": 180.0, "test_b.py": 10.0}

    (tests / "test_a.py").write_text("raise SystemExit(1)\n")
    failed = subprocess.run(
        [sys.executable, str(RUNNER), str(tests), "-j", "1"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert failed.returncode == 1
    times = rtp.load_times(cache)
    assert times["test_a.py"] == 180.0
    assert times["test_b.py"] < 10.0


def test_prefork_isolation_atexit_failure_and_timeout(tmp_path):
    if sys.platform != "linux":
        return
    tests = tmp_path / "t"
    tests.mkdir()
    marker = tmp_path / "atexit.done"
    thread_marker = tmp_path / "thread.done"
    (tests / "test_ok.py").write_text(
        "import atexit, os, sys, threading, time\n"
        "from pathlib import Path\n"
        "def f(x: int) -> str:\n"
        "    return str(x)\n"
        "assert f.__annotations__ == {'x': int, 'return': str}, f.__annotations__\n"
        f"assert __name__ == '__main__' and Path(__file__).is_absolute() and Path(__file__).name == 'test_ok.py'\n"
        "assert sys.argv[0].endswith('test_ok.py')\n"
        "os.environ['LEAK_TEST'] = '1'\n"
        f"atexit.register(lambda: Path({str(marker)!r}).write_text(f'{{os.getpid()}}:{{Path({str(thread_marker)!r}).read_text()}}'))\n"
        "def bg():\n"
        "    time.sleep(0.25)\n"
        f"    Path({str(thread_marker)!r}).write_text('joined')\n"
        "threading.Thread(target=bg, daemon=False).start()\n"
        "print('ok-pid', os.getpid())\n"
    )
    (tests / "test_iso.py").write_text(
        "import os\n"
        "assert 'LEAK_TEST' not in os.environ\n"
        "print('iso-pid', os.getpid())\n"
    )
    (tests / "_clock.py").write_text("import sys; PRELOADED = 'sqlalchemy' in sys.modules\n")
    (tests / "test_clock_fresh.py").write_text("import _clock\nassert not _clock.PRELOADED\nprint('clock-fresh ok')\n")
    (tests / "test_fail.py").write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
    (tests / "test_hang.py").write_text("import time; time.sleep(30)\n")
    env = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin", "RUN_TESTS_PREFORK": "1"}
    cmd = [sys.executable, str(RUNNER), str(tests.relative_to(tmp_path)), "-j", "4", "--timeout", "1"]
    res = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 1, res.stdout + res.stderr
    assert ", prefork," in res.stdout, res.stdout
    assert "3 files passed, 1 failed, 1 timed out" in res.stdout, res.stdout
    assert "boom" in res.stdout and "✗ FAILED   test_fail.py" in res.stdout
    assert "✗ TIMEOUT  test_hang.py" in res.stdout
    assert marker.exists() and marker.read_text().endswith(":joined")
    assert thread_marker.exists() and thread_marker.read_text() == "joined"
