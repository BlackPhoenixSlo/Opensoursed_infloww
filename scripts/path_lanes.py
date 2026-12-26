#!/usr/bin/env python3
from __future__ import annotations
import argparse, importlib.util, os, re, subprocess, sys
from pathlib import Path
LANES = (("desktop", "desktop/"), ("mobile", "mobile/"), ("slop-lib", "slop/lib/"), ("proxy-health", "scripts/proxy-health/"), ("deploy-fleet", "deploy/fleet/"),
         ("cell-route-mirror", ("app/lib/cellRoute.ts", "service/platforms.py", "service/platform_metadata.py")))

def _norm(p: str) -> str:
    return re.sub(r"^(\./)+", "", p.replace("\\", "/"))

def _git(root: Path, *args: str) -> list[str]:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip() or f'exit {r.returncode}'}")
    return r.stdout.splitlines()

def changed_paths(root: Path, base: str) -> list[str]:
    ref = _git(root, "merge-base", "HEAD", base)[0].strip()
    rows = _git(root, "diff", "--name-only", ref) + _git(root, "ls-files", "--others", "--exclude-standard")
    return sorted({_norm(p) for p in rows if p.strip()})

def select_lanes(paths: list[str]) -> list[str]:
    norm = [_norm(p) for p in paths]
    return [name for name, prefix in LANES if any(p.startswith(prefix) for p in norm)]

def lane_command(name: str, root: Path, py: str, jobs: int, timeout: int) -> tuple[list[str], Path] | None:
    if name == "desktop": return (["node", "--test", "test/**/*.test.js", "brands/*/*.test.js"], root / "desktop")
    if name == "mobile":
        if not (root / "mobile/node_modules").is_dir(): return None
        tests = ["scripts/*.test.mjs"] if sys.platform == "darwin" else [f"scripts/{p.name}" for p in sorted((root / "mobile/scripts").glob("*.test.mjs")) if p.name != "build-ios.test.mjs"]
        return (["node", "--test", *tests], root / "mobile")
    if name in ("slop-lib", "proxy-health"):
        d = "slop/lib" if name == "slop-lib" else "scripts/proxy-health"
        return ([py, str(root / "scripts/run_tests_parallel.py"), "--pytest", str(root / d), "-j", str(jobs), "--timeout", str(timeout)], root)
    if name == "deploy-fleet":
        xd = ["-n", str(jobs), "--dist", "loadscope"] if importlib.util.find_spec("xdist") else []
        return ([py, "-m", "pytest", "-q", *xd, str(root / "deploy/fleet/tests"), str(root / "deploy/fleet/bin")], root)
    if name == "cell-route-mirror": return ([py, "-m", "pytest", "-q", str(root / "deploy/fleet/tests/test_cell_route_mirror.py")], root)
    raise ValueError(f"unknown lane: {name}")

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--base", default=os.environ.get("RUN_TESTS_BASE") or os.environ.get("COMMENT_BASE") or "origin/main")
    ap.add_argument("--paths", nargs="*")
    ap.add_argument("-j", dest="jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args(argv)
    if a.paths is not None:
        paths = a.paths
    else:
        try:
            paths = changed_paths(a.root, a.base)
        except (RuntimeError, IndexError) as e:
            print(f"path lanes: cannot diff against {a.base} ({e}); no lanes selected", file=sys.stderr, flush=True)
            return 1
    lanes = select_lanes(paths)
    if not a.run:
        if lanes:
            print("\n".join(lanes))
        return 0
    rc = 0
    for n in lanes:
        lane = lane_command(n, a.root, sys.executable, a.jobs, a.timeout)
        if lane is None:
            print(f"… skipping path lane ({n}): {n}/node_modules not installed", flush=True)
            continue
        cmd, cwd = lane
        print(f"──────── Path lane ({n}) ────────", flush=True)
        rc |= subprocess.run(cmd, cwd=cwd).returncode != 0
    return int(rc)
if __name__ == "__main__": raise SystemExit(main())
