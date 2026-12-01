from __future__ import annotations

import re
import subprocess
import time
from collections import defaultdict
from pathlib import Path

K, TOP, PROBE_S = 8, 5, 10.0
ADMISSION = re.compile(r"^\s*gate: waiting \d+s for admission(?: after the stagger)? \([^)]*\): (.*) "
                       r"\(load [^)]*; (\d{1,9})/\d+s\)\s*$")
PS_ROW = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+(\d+)\s+(.*\S)\s*$")
WORKTREE = re.compile(r"/worktrees/[^/]+/([^/]+)")


def admission_wait(line: str) -> tuple[int, str] | None:
    m = ADMISSION.match(line)
    return (int(m.group(2)), m.group(1)) if m else None


def parse_ps(text: str) -> list[tuple[float, int, str]]:
    rows = []
    for ln in text.splitlines():
        if (m := PS_ROW.match(ln)) and (name := m.group(3).rstrip("/").rsplit("/", 1)[-1]):
            rows.append((float(m.group(1)), int(m.group(2)), name))
    return rows


def parse_cwd(text: str) -> dict[int, str]:
    out, pid = {}, None
    for ln in text.splitlines():
        if ln.startswith("p") and ln[1:].isdigit():
            pid = int(ln[1:])
        elif ln.startswith("n") and pid is not None:
            out[pid] = ln[1:]
    return out


def checkout(path: str, home: str) -> str:
    home = home.rstrip("/")
    path = path.rstrip("/")
    if path == home or path.startswith(home + "/"):
        match = WORKTREE.search(path[len(home):])
        return match.group(1) if match else "~"
    return "?"


def groups(rows: list[tuple[float, int, str]], k: int = K) -> list[tuple[str, float, int]]:
    pct, n = defaultdict(float), defaultdict(int)
    for p, _pid, name in rows:
        pct[name] += p
        n[name] += 1
    summed = {name: round(v, 1) for name, v in pct.items()}
    ranked = sorted((name for name in summed if summed[name] > 0), key=lambda name: (-summed[name], name))
    return [(name, summed[name], n[name]) for name in ranked[:k]]


def err(e: BaseException) -> str:
    return " ".join(f"{type(e).__name__}: {e}".split())[:300]


def _run(argv: list[str], deadline: float) -> subprocess.CompletedProcess:
    if (left := deadline - time.monotonic()) <= 0:
        raise TimeoutError(f"probe deadline passed before {argv[0]}")
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=left)


def snapshot(load: float, cores: int | None, waited_s: int, reason: str, at_run: str,
             k: int = K, top: int = TOP) -> dict:
    snap = {"at": time.strftime("%H:%MZ", time.gmtime()), "load": round(load, 2), "cores": cores,
            "waited_s": waited_s, "reason": reason, "at_run": at_run, "procs": [], "top": []}
    deadline = time.monotonic() + PROBE_S
    try:
        r = _run(["ps", "-Ao", "pcpu=,pid=,comm="], deadline)
        if r.returncode:
            raise RuntimeError(f"ps exit {r.returncode}: {r.stderr[:200]}")
        if not (rows := parse_ps(r.stdout)):
            raise RuntimeError("ps printed no processes")
        big = sorted(rows, key=lambda row: (-row[0], row[1]))[:top]
        r = _run(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(str(pid) for _p, pid, _n in big)], deadline)
        cwd, home = parse_cwd(r.stdout), str(Path.home())
        snap["procs"] = [list(g) for g in groups(rows, k)]
        snap["top"] = [{"pid": pid, "pct": p, "name": name, "where": checkout(cwd[pid], home) if pid in cwd else "?"}
                       for p, pid, name in big]
        if r.returncode:
            missing = ",".join(str(pid) for _p, pid, _n in big if pid not in cwd)
            why = " ".join(r.stderr.split())[:200] or f"no cwd for pids {missing}"
            snap["cwd_error"] = f"lsof exit {r.returncode}: {why}"
    except Exception as e:
        return {**snap, "procs": [], "top": [], "error": err(e)}
    return snap


def cpu_line(snap: dict) -> str:
    head = (f"slop: nightly cpu {snap['at']} {snap['at_run']}: 1-min load {snap['load']:.1f} on {snap['cores']} "
            f"cores, {snap['waited_s']}s in admission ({snap['reason']})")
    if snap.get("error"):
        return f"{head}: cpu snapshot failed: {snap['error']}"
    procs = " · ".join(f"{n} {p:.0f}% ×{c}" for n, p, c in snap["procs"])
    big = " · ".join(f"{t['pct']:.0f}% {t['where']} {t['name']}" for t in snap["top"])
    cwd = f"; cwd lookup: {snap['cwd_error']}" if snap.get("cwd_error") else ""
    return f"{head}; top CPU: {procs}; biggest: {big}{cwd}"


def cpu_digest(snaps: list[dict], top: int = 3) -> str | None:
    if not snaps:
        return None
    n, seen, pct, where_seen = len(snaps), defaultdict(int), defaultdict(float), defaultdict(int)
    for s in snaps:
        per = defaultdict(float)
        for t in s["top"]:
            per[t["name"]] += t["pct"]
        for name, p in per.items():
            seen[name] += 1
            pct[name] += p
        for w in {t["where"] for t in s["top"]} - {"?"}:
            where_seen[w] += 1
    wts = sorted(where_seen, key=lambda w: (-where_seen[w], w))[:top]
    exes = sorted(seen, key=lambda x: (-seen[x], -pct[x] / seen[x], x))[:top]
    head = f"CPU while the gate waited ({n} snapshot{'s' * (n != 1)}, {snaps[0]['at']}–{snaps[-1]['at']})"
    checkouts = " · ".join(f"{w} in {where_seen[w]}/{n}" for w in wts) or "none"
    executables = " · ".join(f"{x} in {seen[x]}/{n} (mean {pct[x] / seen[x]:.0f}%)" for x in exes) or "none"
    return f"{head}: checkouts {checkouts}; executables {executables}"
