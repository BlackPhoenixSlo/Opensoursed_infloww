import ctypes
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_scripts_and_their_children_skip_the_disk_sync(tmp_path):
    if sys.platform != "linux":
        pytest.skip("libeatmydata is Linux-only")
    try:
        ctypes.CDLL("libeatmydata.so")
    except OSError:
        pytest.skip("libeatmydata.so not loadable")
    probe = "import os; assert ('libeatmydata' in open('/proc/self/maps').read()) == (os.environ['WANT'] == 'skip')"
    (tmp_path / "test_child.py").write_text(
        f"import subprocess, sys\nexec({probe!r})\nsubprocess.run([sys.executable, '-c', {probe!r}], check=True)\n"
    )
    base = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin"}
    cmd = [sys.executable, str(RUNNER), str(tmp_path / "test_child.py"), "-j", "1"]
    for extra in ({"WANT": "skip"}, {"WANT": "skip", "RUN_TESTS_PREFORK": "1"}, {"WANT": "sync", "RUN_TESTS_FSYNC": "1"}):
        res = subprocess.run(cmd, env={**base, **extra}, capture_output=True, text=True, timeout=60)
        assert res.returncode == 0, res.stdout + res.stderr
        assert (", no fsync," in res.stdout) == (extra["WANT"] == "skip"), res.stdout


def test_accepts_explicit_file_list_and_does_not_poison_cache(tmp_path, monkeypatch):
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_one.py").write_text("print('one ok')\n")
    (tests / "test_two.py").write_text("print('two ok')\n")
    (tests / "test_skip.py").write_text("raise SystemExit(1)\n")
    cache_home = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    cache = rtp.times_path(tests, pytest=False)
    rtp.save_times(cache, {"test_one.py": 99.0})
    env = {"XDG_CACHE_HOME": str(cache_home), "PATH": "/usr/bin:/bin"}

    res = subprocess.run(
        [sys.executable, str(RUNNER), str(tests / "test_one.py"), str(tests / "test_two.py"), "-j", "2"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "2 scripts:" in res.stdout and "2 files passed, 0 failed" in res.stdout
    assert "test_skip.py" not in res.stdout
    assert rtp.load_times(cache) == {"test_one.py": 99.0}

    missing = subprocess.run(
        [sys.executable, str(RUNNER), str(tests / "test_missing.py"), "-j", "1"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert missing.returncode == 1 and "path not found" in missing.stdout


def test_pattern_matching_repo_root_name_stays_pattern(monkeypatch):
    monkeypatch.chdir(rtp.REPO)
    scripts, cache_dir, is_full_dir, pat = rtp.resolve_targets(["service/tests", "fansly"])
    assert cache_dir == Path("service/tests") and not is_full_dir and pat == "fansly"
    assert scripts and len(scripts) < 100
    assert all("fansly" in s.name and s.parent == Path("service/tests") for s in scripts)

    for name in ("fanvue", "privacy", "app", "scripts"):
        s2, _, _, p2 = rtp.resolve_targets(["service/tests", name])
        assert p2 == name and all(name in s.name for s in s2)


def test_second_bare_dir_name_stays_a_pattern_and_fails_with_hint(tmp_path, monkeypatch, capsys):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_one.py").write_text("")
    (tmp_path / "proxy-health").mkdir()
    (tmp_path / "proxy-health" / "test_flags.py").write_text("")
    monkeypatch.chdir(tmp_path)
    scripts, _, _, pat = rtp.resolve_targets(["tests", "proxy-health"])
    assert scripts == [] and pat == "proxy-health"
    scripts, _, _, pat = rtp.resolve_targets(["tests", "proxy-health/"])
    assert pat == "" and sorted(s.name for s in scripts) == ["test_flags.py", "test_one.py"]
    monkeypatch.setattr(sys, "argv", ["run_tests_parallel.py", "tests", "proxy-health"])
    assert rtp.main() == 1
    assert "pass proxy-health/ to run that directory" in capsys.readouterr().out


def test_empty_listed_folder_fails_and_is_not_silently_green(tmp_path):
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_one.py").write_text("print('ok')\n")
    empty = tmp_path / "empty"
    empty.mkdir()
    env = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin"}

    r1 = subprocess.run(
        [sys.executable, str(RUNNER), str(empty), "-j", "1"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert r1.returncode == 1

    r2 = subprocess.run(
        [sys.executable, str(RUNNER), str(tests / "test_one.py"), str(empty), "-j", "1"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert r2.returncode == 1 and "no " in r2.stdout


def test_service_tests_conftest_guides_pytest_cli_and_allows_pytest_main_and_batch_add():
    cli = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "service/tests/test_account_ttl_cache.py::test_x"],
        cwd=rtp.REPO, capture_output=True, text=True, timeout=30,
    )
    assert cli.returncode == 4, cli.stdout + cli.stderr
    assert "standalone scripts, not pytest" in cli.stderr
    assert "venv/bin/python service/tests/test_account_ttl_cache.py" in cli.stderr
    assert "no:cacheprovider" not in cli.stderr
    assert "::" not in cli.stderr

    direct_batch = subprocess.run(
        [sys.executable, "service/tests/test_batch_add_users.py"],
        cwd=rtp.REPO, capture_output=True, text=True, timeout=60,
    )
    assert direct_batch.returncode == 0 and "7 passed" in direct_batch.stdout, direct_batch.stdout + direct_batch.stderr

    pytest_batch = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "service/tests/test_batch_add_users.py"],
        cwd=rtp.REPO, capture_output=True, text=True, timeout=60,
    )
    assert pytest_batch.returncode == 0 and "7 passed" in pytest_batch.stdout, pytest_batch.stdout + pytest_batch.stderr

    pytest_existing = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "service/tests/test_auto_mute_api.py"],
        cwd=rtp.REPO, capture_output=True, text=True, timeout=60,
    )
    assert pytest_existing.returncode == 0, pytest_existing.stdout + pytest_existing.stderr

    direct = subprocess.run(
        [sys.executable, "service/tests/test_auto_mute_api.py"],
        cwd=rtp.REPO, capture_output=True, text=True, timeout=60,
    )
    assert direct.returncode == 0, direct.stdout + direct.stderr

def test_prefork_children_start_with_a_frozen_heap_and_the_schema_key(tmp_path):
    if sys.platform != "linux":
        pytest.skip("prefork is Linux-only")
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_warm.py").write_text(
        "import gc, sys\n"
        "assert not any(p.endswith('service/tests') for p in sys.path), sys.path\n"
        "assert gc.isenabled() and gc.get_freeze_count() > 100_000 and gc.get_threshold()[0] == 20_000\n"
        f"sys.path.insert(0, {str(rtp.REPO / 'service' / 'tests')!r})\n"
        "import _harness\n"
        "key = sys.modules['_schema_key'].schema_key\n"
        "assert key.cache_info().misses == 1 and len(_harness._schema_key()) == 16 and key.cache_info().misses == 1\n"
    )
    env = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin", "RUN_TESTS_PREFORK": "1"}
    res = subprocess.run([sys.executable, str(RUNNER), "t", "-j", "1"], cwd=tmp_path, env=env, capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0 and ", prefork," in res.stdout, res.stdout + res.stderr


def test_prefork_preloads_models_without_binding_engine(tmp_path):
    if sys.platform != "linux":
        pytest.skip("prefork is Linux-only")
    tests = tmp_path / "t"
    tests.mkdir()
    (tests / "test_models_warm.py").write_text(
        "import sys\n"
        "assert 'db.models' in sys.modules, 'db.models not preloaded'\n"
        "assert 'db.engine' not in sys.modules, 'db.engine bound before test env'\n"
        "assert 'httpcore' in sys.modules and 'requests' in sys.modules and 'PIL.Image' in sys.modules\n"
        "assert not any(p.endswith('service') or p.endswith('service/tests') for p in sys.path), sys.path\n"
    )
    env = {"XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/usr/bin:/bin", "RUN_TESTS_PREFORK": "1"}
    res = subprocess.run([sys.executable, str(RUNNER), "t", "-j", "1"], cwd=tmp_path, env=env, capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0 and ", prefork," in res.stdout, res.stdout + res.stderr
