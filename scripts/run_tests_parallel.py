#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SERIAL: dict[str, str] = {
    "test_chats_recent_stall.py": "times a 100-load herd against a relay subprocess; parallel neighbours skew it",
}
REPO = Path(__file__).resolve().parents[1]
CELL_PROBE_DIR = REPO / "service" / "tests" / "_cell_probe"
RUN_FILE = "_run.json"


_LIVE: set[subprocess.Popen] = set()


def _run(py: str, path: Path, timeout: float, pytest: bool = False) -> tuple[int, float, bytes, bool]:
    env = {**os.environ, "PYTHONFAULTHANDLER": "1", "PYTHONUNBUFFERED": "1"}
    if env.get("CELL_PROBE"):
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(CELL_PROBE_DIR), env.get("PYTHONPATH"))))
    t0 = time.monotonic()
    cmd = [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)] if pytest else [py, str(path)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env=env, start_new_session=True)
    _LIVE.add(p)
    out: list[bytes] = []
    reader = threading.Thread(target=lambda: out.append(p.stdout.read()), daemon=True)
    reader.start()
    timed_out = False
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        p.send_signal(signal.SIGABRT)
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    reader.join(timeout=10)
    _LIVE.discard(p)
    return p.returncode, time.monotonic() - t0, b"".join(out), timed_out


def discover_scripts(directory: Path) -> list[Path]:
    return sorted(directory.glob("test_*.py"))


def times_path(tests_dir: Path, pytest: bool) -> Path:
    d = tests_dir.resolve()
    rel = d.relative_to(REPO) if d.is_relative_to(REPO) else d
    key = "__".join(p for p in rel.parts if p != "/") + ("-pytest" if pytest else "")
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "oi-test-times" / f"{key}.tsv"


def load_times(path: Path) -> dict[str, float]:
    times: dict[str, float] = {}
    try:
        for line in path.read_text().splitlines():
            secs, name = line.split("\t")
            times[name] = float(secs)
    except (OSError, ValueError):
        return {}
    return times


def save_times(path: Path, new: dict[str, float]) -> None:
    merged = {**load_times(path), **new}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text("".join(f"{merged[n]:.1f}\t{n}\n" for n in sorted(merged)))
        tmp.replace(path)
    except OSError:
        pass


def longest_first(scripts: list[Path], times: dict[str, float]) -> list[Path]:
    return sorted(scripts, key=lambda s: -times.get(s.name, float("inf")))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tests_dir", type=Path)
    ap.add_argument("pattern", nargs="?", default="", help="substring or glob on the script name")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--timeout", type=float, default=600.0)
    ap.add_argument("--slowest", type=int, default=10)
    ap.add_argument("--times", type=Path, help="write `seconds<TAB>status<TAB>name` per script")
    ap.add_argument("--pytest", action="store_true", help="run each file under pytest")
    a = ap.parse_args()

    pat = a.pattern
    if pat and not any(c in pat for c in "*?["):
        pat = f"*{pat}*"
    scripts = [p for p in discover_scripts(a.tests_dir) if not pat or fnmatch.fnmatch(p.name, pat)]
    if not scripts:
        print(f"✗ no {a.tests_dir}/test_*.py matches {a.pattern!r}")
        return 1
    py = sys.executable
    if os.environ.get("CELL_PROBE"):
        out = os.environ.get("CELL_PROBE_OUT")
        if not out:
            print("✗ CELL_PROBE set without CELL_PROBE_OUT")
            return 1
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "_rc.tsv").unlink(missing_ok=True)
        (Path(out) / RUN_FILE).write_text(json.dumps({"mode": os.environ["CELL_PROBE"].strip(), "run_id": uuid.uuid4().hex}))
        for stale in Path(out).glob("*.jsonl"):
            stale.unlink()
        (Path(out) / "_scripts.txt").write_text("".join(s.stem + "\n" for s in scripts))
    cache = times_path(a.tests_dir, a.pytest)
    times = load_times(cache)
    par = longest_first([s for s in scripts if s.name not in SERIAL], times)
    ser = [s for s in scripts if s.name in SERIAL]
    print(f"{len(scripts)} scripts: {len(par)} at -j {a.j}, {len(ser)} serial, timeout {a.timeout:.0f} s, "
          f"{'longest first' if times else 'no timing cache'} ({cache})")

    results: dict[Path, tuple[int, float, bytes, bool]] = {}
    finished: queue.Queue[Path] = queue.Queue()

    def job(s: Path) -> None:
        results[s] = _run(py, s, a.timeout, a.pytest)
        finished.put(s)

    t0, w0 = time.monotonic(), time.time()
    order = sorted(par) + ser

    def printer() -> None:
        for _ in order:
            s = finished.get()
            rc, dt, out, to = results[s]
            sys.stdout.write(f"▶ {s.name}\n")
            sys.stdout.flush()
            sys.stdout.buffer.write(out)
            if to:
                sys.stdout.write(f"  ✗ TIMEOUT after {a.timeout:.0f} s\n")
            elif rc != 0:
                sys.stdout.write("  ✗ FAILED\n")
            sys.stdout.flush()

    pt = threading.Thread(target=printer, daemon=True)
    pt.start()
    ex = ThreadPoolExecutor(max_workers=a.j)
    try:
        list(ex.map(job, par))
        ex.shutdown()
        for s in ser:
            job(s)
    except KeyboardInterrupt:
        ex.shutdown(wait=False, cancel_futures=True)
        for p in list(_LIVE):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        sys.stdout.write("\n✗ interrupted\n")
        sys.stdout.flush()
        os._exit(130)
    pt.join()
    if not pat:
        recorded = {s.name: results[s][1] for s in order if results[s][0] == 0 or results[s][3]}
        if recorded:
            save_times(cache, recorded)
    wall = time.monotonic() - t0
    slept = (time.time() - w0) - wall

    failed = [s.name for s in order if results[s][0] != 0 and not results[s][3]]
    timed = [s.name for s in order if results[s][3]]
    slow = sorted(order, key=lambda s: -results[s][1])[: a.slowest]
    print(f"──── {a.slowest} slowest ────")
    for s in slow:
        print(f"  {results[s][1]:7.1f} s  {s.name}")
    if os.environ.get("CELL_PROBE"):
        (Path(os.environ["CELL_PROBE_OUT"]) / "_rc.tsv").write_text("".join(
            f"{'TIMEOUT' if results[s][3] else results[s][0]}\t{s.stem}\n" for s in order))
    if a.times:
        a.times.write_text("".join(
            f"{results[s][1]:.1f}\t{'TIMEOUT' if results[s][3] else 'PASS' if results[s][0] == 0 else 'FAIL'}\t{s.name}\n"
            for s in order))
    print(f"{'pytest' if a.pytest else 'backend'}: {len(order) - len(failed) - len(timed)} files passed, {len(failed)} failed, "
          f"{len(timed)} timed out, wall {wall:.0f} s awake"
          + (f" (+{slept:.0f} s machine asleep)" if slept > 30 else ""))
    for n in failed:
        print(f"  ✗ FAILED   {n}")
    for n in timed:
        print(f"  ✗ TIMEOUT  {n}")
    return 0 if not failed and not timed else 1


if __name__ == "__main__":
    sys.exit(main())
