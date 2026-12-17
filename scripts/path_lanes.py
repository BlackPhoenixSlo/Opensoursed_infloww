#!/usr/bin/env python3
from __future__ import annotations
import argparse, importlib.util, os, re, subprocess, sys
from pathlib import Path
LANES = (("desktop", "desktop/"), ("mobile", "mobile/"), ("slop-lib", "slop/lib/"), ("proxy-health", "scripts/proxy-health/"), ("deploy-fleet", "deploy/fleet/"))

def _norm(p: str) -> str:
    return re.sub(r"^(\./)+", "", p.replace("\\", "/"))

def _git(root: Path, *args: str) -> list[str]:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else []

def changed_paths(root: Path, base: str) -> list[str]:
    mb = _git(root, "merge-base", "HEAD", base)
    ref = mb[0].strip() if mb and mb[0].strip() else "HEAD"
    rows = _git(root, "diff", "--name-only", ref) + _git(root, "ls-files", "--others", "--exclude-standard")
    return sorted({_norm(p) for p in rows if p.strip()})

def select_lanes(paths: list[str]) -> list[str]:
    norm = [_norm(p) for p in paths]
    return [name for name, prefix in LANES if any(p.startswith(prefix) for p in norm)]

def lane_command(name: str, root: Path, py: str, jobs: int, timeout: int) -> tuple[list[str], Path]:
    if name == "desktop": return (["node", "--test", "test/**/*.test.js", "brands/*/*.test.js"], root / "desktop")
    if name == "mobile":
        if not (root / "mobile/node_modules").is_dir(): return ([], root / "mobile")
        tests = ["scripts/*.test.mjs"] if sys.platform == "darwin" else [f"scripts/{p.name}" for p in sorted((root / "mobile/scripts").glob("*.test.mjs")) if p.name != "build-ios.test.mjs"]
        return (["node", "--test", *tests], root / "mobile")
    if name in ("slop-lib", "proxy-health"):
        d = "slop/lib" if name == "slop-lib" else "scripts/proxy-health"
        return ([py, str(root / "scripts/run_tests_parallel.py"), "--pytest", str(root / d), "-j", str(jobs), "--timeout", str(timeout)], root)
    if name == "deploy-fleet":
        xd = ["-n", str(jobs), "--dist", "loadscope"] if importlib.util.find_spec("xdist") else []
        return ([py, "-m", "pytest", "-q", *xd, str(root / "deploy/fleet/tests"), str(root / "deploy/fleet/bin")], root)
    raise ValueError(f"unknown lane: {name}")

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    for flag, kw in (("--root", dict(type=Path, default=Path(__file__).resolve().parents[1])), ("--base", dict(default=os.environ.get("RUN_TESTS_BASE") or os.environ.get("COMMENT_BASE") or "origin/main")), ("--paths", dict(nargs="*")), ("-j", dict(dest="jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))), ("--timeout", dict(type=int, default=600)), ("--run", dict(action="store_true"))):
        ap.add_argument(flag, **kw)
    a = ap.parse_args(argv)
    lanes = select_lanes(a.paths if a.paths is not None else changed_paths(a.root, a.base))
    if not a.run: return (print("\n".join(lanes)) if lanes else None) or 0
    return int(any([0 if not cmd and print(f"… skipping path lane ({n}): {n}/node_modules not installed", flush=True) is None else subprocess.run(cmd, cwd=cwd).returncode != 0 for n in lanes for cmd, cwd in (lane_command(n, a.root, sys.executable, a.jobs, a.timeout),) if (not cmd or print(f"──────── Path lane ({n}) ────────", flush=True) is None)]))
if __name__ == "__main__": raise SystemExit(main())
