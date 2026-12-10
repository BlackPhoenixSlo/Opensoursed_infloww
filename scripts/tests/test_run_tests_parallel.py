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


def test_targeted_and_failed_runs_do_not_poison_cache(tmp_path):
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_a.py").write_text("print('a ok')\n")
    (tests / "test_b.py").write_text("print('b ok')\n")
    cache_home = tmp_path / "cache"
    cache = cache_home / "oi-test-times" / (
        "__".join(p for p in tests.resolve().parts if p != "/") + ".tsv"
    )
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
