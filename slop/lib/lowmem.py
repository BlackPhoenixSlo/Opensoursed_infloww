from __future__ import annotations

import re
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

FILLER = Path(__file__).resolve().parent / "lowmem_filler.py"
CG = "lowmem-cgroup.txt"
RSS = "lowmem-filler-rss-kb.txt"
CGROUP_ROOT = Path("/sys/fs/cgroup")
FILLER_MIN = 0.95


def headless_shell(chrome: str) -> str:
    p = Path(chrome)
    rev = p.parents[1].name.rsplit("-", 1)[-1]
    shell = p.parents[2] / f"chromium_headless_shell-{rev}" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
    return str(shell) if shell.exists() else chrome


def wrapper(out: Path, chrome: str, mem: dict, unit: str) -> Path:
    w = out / "lowmem-chrome.sh"
    # cpuset is not delegated to the user manager on founder, so AllowedCPUs is a no-op there; taskset pins for real.
    # The filler must not hold Playwright's pipe fds 3/4 or the browser pipe never closes.
    w.write_text(
        "#!/bin/sh\n"
        f"exec systemd-run --user --scope --quiet --collect --unit={unit} -p MemoryMax={mem['max']} -p MemorySwapMax=0 "
        f"-p AllowedCPUs={mem['cpus']} taskset -c {mem['cpus']} sh -c '"
        f"cat /proc/self/cgroup > {out / CG}; grep Cpus_allowed_list /proc/self/status >> {out / CG}; "
        f"{sys.executable} {FILLER} {mem['filler_mb']} {out / RSS} 3>&- 4>&- & "
        f'exec {chrome} "$@"\' sh "$@"\n')
    w.chmod(0o755)
    return w


def _read(p: Path) -> str | None:
    try:
        return p.read_text().strip()
    except OSError:
        return None


def _int(s: str | None) -> int | None:
    return int(s) if s and s.isdigit() else None


def applied(out: Path, root: Path = CGROUP_ROOT) -> dict:
    lines = (_read(out / CG) or "").splitlines()
    scope = next((ln.split("::", 1)[1] for ln in lines if ln.startswith("0::")), None)
    cpus = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("Cpus_allowed_list")), None)
    d = root / scope.lstrip("/") if scope else None
    get = (lambda f: _int(_read(d / f))) if d else (lambda f: None)
    return {"scope": scope, "memory_max": get("memory.max"), "memory_peak": get("memory.peak"),
            "swap_max": get("memory.swap.max"), "swap_current": get("memory.swap.current"), "cpus_allowed": cpus,
            "filler_rss_kb": _int(_read(out / RSS))}


def _bytes(size: str) -> int:
    units = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
    return int(size[:-1]) * units[size[-1]] if size[-1] in units else int(size)


def ok(got: dict, mem: dict) -> bool:
    return (got.get("memory_max") == _bytes(mem["max"]) and got.get("cpus_allowed") == mem["cpus"]
            and got.get("swap_max") == 0 and got.get("swap_current") == 0
            and (got.get("filler_rss_kb") or 0) >= FILLER_MIN * mem["filler_mb"] * 1024)


def stop(unit: str) -> None:
    subprocess.run(["systemctl", "--user", "stop", f"{unit}.scope"], capture_output=True, timeout=30, check=False)


def unit_for(out: Path) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", f"slop-lowmem-{out.name}")


@asynccontextmanager
async def browser(pw, args: list[str], out: Path, mem: dict | None, rec: dict):
    if not mem:
        b = await pw.chromium.launch(args=args)
        try:
            yield b
        finally:
            await b.close()
        return
    unit = unit_for(out)
    try:
        b = await pw.chromium.launch(args=args, executable_path=str(
            wrapper(out, headless_shell(pw.chromium.executable_path), mem, unit)))
        try:
            yield b
        finally:
            rec.update(applied(out))
            await b.close()
    finally:
        stop(unit)
