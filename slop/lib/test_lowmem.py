import asyncio
import os
import subprocess
import sys
import time

import pytest

from slop.lib import lowmem

MEM = {"max": "8G", "cpus": "0-7", "filler_mb": 4096}


def test_wrapper_runs_the_browser_and_filler_in_one_capped_scope(tmp_path):
    w = lowmem.wrapper(tmp_path, "/pw/chrome-headless-shell", MEM, "slop-lowmem-1")
    body = w.read_text()
    assert os.access(w, os.X_OK)
    for part in ("systemd-run --user --scope", "--unit=slop-lowmem-1", "-p MemoryMax=8G", "-p MemorySwapMax=0", "-p AllowedCPUs=0-7",
                 "taskset -c 0-7", f"{sys.executable} {lowmem.FILLER} 4096", "3>&- 4>&-",
                 'exec /pw/chrome-headless-shell "$@"'):
        assert part in body, part


def test_headless_shell_beside_the_full_build(tmp_path):
    full = tmp_path / "chromium-1243" / "chrome-linux64" / "chrome"
    shell = tmp_path / "chromium_headless_shell-1243" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
    assert lowmem.headless_shell(str(full)) == str(full)
    shell.parent.mkdir(parents=True)
    shell.touch()
    assert lowmem.headless_shell(str(full)) == str(shell)


def test_applied_reads_what_the_kernel_enforced(tmp_path):
    root = tmp_path / "cg"
    scope = root / "user.slice" / "slop-lowmem-1.scope"
    scope.mkdir(parents=True)
    for f, v in (("memory.max", "8589934592"), ("memory.peak", "6000000000"), ("memory.swap.max", "0"),
                 ("memory.swap.current", "0")):
        (scope / f).write_text(v + "\n")
    (tmp_path / lowmem.CG).write_text("0::/user.slice/slop-lowmem-1.scope\nCpus_allowed_list:\t0-7\n")
    (tmp_path / lowmem.RSS).write_text("4195000")
    got = lowmem.applied(tmp_path, root)
    assert got == {"scope": "/user.slice/slop-lowmem-1.scope", "memory_max": 8589934592, "memory_peak": 6000000000,
                   "swap_max": 0, "swap_current": 0, "cpus_allowed": "0-7", "filler_rss_kb": 4195000}
    assert lowmem.ok(got, MEM)
    assert not lowmem.ok({**got, "filler_rss_kb": 1000}, MEM)
    assert not lowmem.ok({**got, "cpus_allowed": "0-31"}, MEM)
    assert not lowmem.ok({**got, "memory_max": None}, MEM)
    assert not lowmem.ok({**got, "swap_max": None}, MEM)
    assert not lowmem.ok({**got, "swap_current": 4096}, MEM)


def test_applied_without_files_is_empty_and_not_ok(tmp_path):
    got = lowmem.applied(tmp_path, tmp_path)
    assert got["scope"] is None and not lowmem.ok(got, MEM)


@pytest.mark.skipif(sys.platform != "linux", reason="filler reads /proc")
def test_filler_holds_its_memory_and_exits_with_its_parent(tmp_path):
    rss = tmp_path / "rss"
    sh = subprocess.Popen(["sh", "-c", f'"{sys.executable}" {lowmem.FILLER} 16 {rss} & echo $!; sleep 2'],
                          stdout=subprocess.PIPE, text=True)
    pid = int(sh.stdout.readline())
    sh.wait(timeout=10)
    assert int(rss.read_text()) >= 16 * 1024
    end = time.monotonic() + 5
    while time.monotonic() < end and os.path.exists(f"/proc/{pid}"):
        time.sleep(0.2)
    assert not os.path.exists(f"/proc/{pid}")


class _Browser:
    def __init__(self, fail_close):
        self.fail_close = fail_close

    async def close(self):
        if self.fail_close:
            raise RuntimeError("close")


class _Pw:
    def __init__(self, fail_close=False):
        self.launched = {}
        self.chromium = self
        self.executable_path = "/pw/chromium-1243/chrome-linux64/chrome"
        self.fail_close = fail_close

    async def launch(self, **kw):
        self.launched = kw
        return _Browser(self.fail_close)


@pytest.mark.parametrize("fail_body, fail_close", [(False, False), (True, False), (False, True)])
def test_browser_records_then_stops_the_scope_even_when_the_run_or_close_fails(tmp_path, monkeypatch,
                                                                               fail_body, fail_close):
    calls = []
    monkeypatch.setattr(lowmem, "stop", lambda unit: calls.append(("stop", unit)))
    monkeypatch.setattr(lowmem, "applied", lambda out: calls.append(("applied", out)) or {"memory_max": 1})
    pw, rec = _Pw(fail_close), {}

    async def run():
        async with lowmem.browser(pw, ["--x"], tmp_path, MEM, rec) as b:
            assert isinstance(b, _Browser)
            if fail_body:
                raise ValueError("body")

    if fail_body or fail_close:
        with pytest.raises((ValueError, RuntimeError)):
            asyncio.run(run())
    else:
        asyncio.run(run())
    unit = lowmem.unit_for(tmp_path)
    assert calls == [("applied", tmp_path), ("stop", unit)]
    assert rec == {"memory_max": 1}
    assert pw.launched["args"] == ["--x"] and pw.launched["executable_path"].endswith("lowmem-chrome.sh")


def test_browser_without_mem_is_a_plain_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(lowmem, "stop", lambda unit: pytest.fail("stopped a scope that was never made"))
    pw, rec = _Pw(), {}

    async def run():
        async with lowmem.browser(pw, ["--x"], tmp_path, None, rec):
            pass

    asyncio.run(run())
    assert pw.launched == {"args": ["--x"]} and rec == {}


def test_unit_name_is_a_valid_systemd_unit(tmp_path):
    assert lowmem.unit_for(tmp_path / "2026 x:y") == "slop-lowmem-2026-x-y"
