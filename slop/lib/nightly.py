from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import itertools
import json
import math
import os
import secrets
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from slop.lib import covmap, cpu_top, gate, phases, procs, selection
from slop.lib.identity import GATE_ENV, LOCK_SHA
from slop.lib.nightly_report import (ALL_SOURCES, CUT_APP_DEPS, CUT_MAP_BUDGET, CUT_NOT_RUN, CUT_STOPPED,
                                     FORCED_SOURCES, HEAVY_K, HEAVY_MIN_S, KNOBS, MAP_BUDGET_S, MAP_NIGHT_EVERY,
                                     MAP_PER_NIGHT, NOT_STARTED, P95_MOVE, VOLUME_PER_NIGHT, WALL_CUTS,
                                     _plan_text, all_skipped, digest, effective_knobs, exit_code, plan_notes,
                                     recorded_knobs, stop_md)
from slop.lib.procs import kill_tree, stop_child
from slop.lib.report import EVIDENCE, parse_folder_line, write_atomic

HEAVY_N, HEAVY_PER_NIGHT = 10, 3
CUT_NO_RERUN = "no re-run: 8 h limit"
SLOP = Path(__file__).resolve().parents[1]
RUN, APP = SLOP / "run", SLOP.parent / "app"
PHASES = ("volume", "map", "all")  # volume first: exclusive runs queue least before the day's sessions
PREV_LOOKBACK = 40  # 57 volume scenarios / 3 per night = 19 nights
SMOKE = {"all": ("2026-11-03-os-ping-push", "2026-10-23-inbox-unread-fan-burst"),
         "volume": ("2026-11-01-notifications-feed-volume",)}
COV_RED = "RED (coverage)"
GREEN, RED = ("OK", "FLAKY", COV_RED), ("FAIL",)
INSTALL_TIMEOUT_S = 1200
GATE_PY = gate.GATE
CHILD_LOCK_WAIT_S = "7200"
GATE_INFRA = 75
CPU_EVERY_S = 300
HEARTBEAT_S = 600
INSTALL_DEADLINE_S = int(CHILD_LOCK_WAIT_S) + INSTALL_TIMEOUT_S
WALL_S = 8 * 3600  # the night ends within 8 h; the running child is stopped
LAST_START_S = 30 * 60  # the longest scenario takes ~27 min


def map_rule(ages: dict[str, int | None], picked: int, due: int) -> str:
    _stale, reason = covmap.map_stale(ages)
    left = f"; {due - picked} wait for later nights" if due > picked else ""
    return f"{reason}: {picked} of {due} unmapped + stale entries (cap {MAP_PER_NIGHT}, most behind first){left}"


def stale_entry(entry: dict, ages: dict[str, int | None]) -> bool:
    n = ages.get(entry.get("sha") or "")
    return n is None or n > covmap.MAP_STALE


def map_pick(names: list[str], mapped: dict, ages: dict[str, int | None],
             k: int = MAP_PER_NIGHT, tried: dict[str, int] | None = None) -> tuple[list[str], int]:
    order, due = map_order(names, mapped, ages, tried)
    return order[:due][:k], due


def map_order(names: list[str], mapped: dict, ages: dict[str, int | None],
              tried: dict[str, int] | None = None) -> tuple[list[str], int]:
    tried = tried or {}
    due = {n for n in names if n not in mapped or stale_entry(mapped[n], ages)}

    def key(n: str):
        t = (n not in due, n in tried, -tried.get(n, 0))
        if n not in mapped:
            return (*t, 0, 0, n)
        a = ages.get(mapped[n].get("sha") or "")
        return (*t, 1, 0, n) if a is None else (*t, 2, -a, n)
    return sorted(names, key=key), sum(n in due for n in names)


def has_map_nights(phases: list[str]) -> bool:
    return {"map", "all"} <= set(phases)


def is_map_night(day: int, smoke: bool, phases: list[str]) -> bool:
    return not smoke and has_map_nights(phases) and day % MAP_NIGHT_EVERY == 0


def normal_night(day: int) -> int:
    return day - day // MAP_NIGHT_EVERY


def map_night_rule(n: int, due: int) -> str:
    return (f"map night (every {MAP_NIGHT_EVERY} nights): all {n} scenarios under --map, the {due} unmapped + stale"
            " first, no map budget; all phase rests")


NIGHTLY_TIERS = ("own", "flow")
ALL_CADENCE = 7


def unmapped(names: list[str], mapped: dict) -> list[str]:
    return [n for n in names if not (mapped.get(n) or {}).get("sha")]


def newest(history: Sequence[tuple[str, list[dict]]], counts=lambda r: True) -> dict[str, tuple[int, str, dict]]:
    out: dict[str, tuple[int, str, dict]] = {}
    for i, (night, rows) in enumerate(history, 1):
        for r in rows:
            if r.get("phase") == "all" and counts(r):
                out.setdefault(r["scenario"], (i, night, r))
    return out


def result_ages(history: Sequence[tuple[str, list[dict]]]) -> dict[str, int]:
    return {n: v[0] for n, v in newest(history, lambda r: r.get("verdict") in GREEN + RED).items()}


def attempt_ages(history: list[tuple[str, list[dict]]]) -> dict[str, int]:
    return {n: v[0] for n, v in newest(history, lambda r: r.get("cut") not in NOT_STARTED).items()}


def overdue(names: list[str], history: Sequence[tuple[str, list[dict]]], k: int = ALL_CADENCE - 1) -> list[str]:
    if len(history) < k:
        return []
    ages = result_ages(history[:k])
    return [n for n in names if n not in ages]


def cadence_note(history: list[tuple[str, list[dict]]], k: int = ALL_CADENCE - 1) -> str:
    if len(history) >= k:
        d = history[k - 1][0]
        window = f"window since {d[:4]}-{d[4:6]}-{d[6:8]}"
    else:
        window = f"window not full: {len(history)} of {k} earlier finished nightlies on disk, no overdue yet"
    return (f"map night every {MAP_NIGHT_EVERY} nights; every scenario within {k + 1} finished non-map nightlies"
            f" while each night has room for its front group ({window})")


def changed_src(rs: list[tuple[str, str]]) -> str:
    return f"changed ({selection.tier(rs)}: {rs[0][1][:120]})"


@dataclass(frozen=True)
class HeavyPlan:
    set: dict[str, float]
    per_night: int
    cadence: int
    today: list[str]
    carry: dict[str, str]
    overdue: dict[str, int | None]
    resting: list[dict]
    off: str | None
    front: list[str]


def heavy_why(hp: HeavyPlan, n: str) -> list[tuple[str, str]]:
    rotation = ([("rotation", "heavy rotation off")] if hp.off else
                [("rotation", "heavy rotation")] if n in hp.today else [])
    age = hp.overdue.get(n)
    return (rotation
            + ([("carry-over", f"carry-over (heavy, {hp.carry[n]})")] if n in hp.carry else [])
            + ([("overdue", f"overdue (heavy: {f'last result {age} nightlies ago' if age else 'no result in lookback'})")]
               if n in hp.overdue else []))


def heavy_notes(hp: HeavyPlan, kinds: dict[str, set[str]]) -> dict:
    lists = {"carry_over": "carry-over", "changed": "changed", "late": "overdue", "unmapped": "unmapped"}
    return {**asdict(hp), **{k: [n for n in sorted(hp.set) if kind in kinds.get(n, ())] for k, kind in lists.items()}}


def all_plan(names: list[str], mapped: dict, prev: dict | None, picked: dict | None,
             fallback: str | None, late: list[str], cadence: str, *,
             history: Sequence[tuple[str, list[dict]]], day: int) -> tuple[list[str], dict]:
    have, why, kinds = set(names), {}, {}

    def add(n: str, kind: str, src: str | None = None) -> None:
        if n in have and kind not in kinds.setdefault(n, set()):
            kinds[n].add(kind)
            why.setdefault(n, []).append(src or kind)
    for n in SMOKE["all"]:
        add(n, "canary")
    for r in (prev or {}).get("rows") or []:
        if r.get("phase") == "all" and r.get("verdict") != "OK":
            add(r["scenario"], "carry-over", f"carry-over ({r['phase']} {r['verdict']}" + (f": {r['cut']}" if r.get("cut") else "") + ")")
    for n, rs in (picked or {}).items():
        if selection.tier(rs) in NIGHTLY_TIERS:
            add(n, "changed", changed_src(rs))
    for n in unmapped(names, mapped):
        add(n, "unmapped")
    base = set(why).union(late)
    hp = heavy_plan(heavy_set(history, names), history, day, base, fallback=fallback)
    for n in sorted(hp.set):
        for kind, src in heavy_why(hp, n):
            add(n, kind, src)
    for n in late:
        add(n, "overdue")
    run = [n for n in names if fallback or n in why]
    rest = len(hp.resting)
    added = len(set(run) - base) if not fallback else 0
    tail = f"; heavy rotation: {rest} resting, {added} added" if hp.set else ""
    forced = [n for n in run if kinds.get(n, set()) & set(FORCED_SOURCES)]
    if fallback:
        notes = plan_notes(f"every scenario (fallback: {fallback}); {cadence}{tail}", why, forced=forced)
    else:
        n_src = {k: sum(k in kinds[n] for n in run) for k in ALL_SOURCES}
        wide = sum(n in have and n not in why for n, rs in picked.items() if selection.tier(rs) not in NIGHTLY_TIERS)
        line = (f"relevant only since nightly {prev['name']} @ {prev['sha']}: {len(run)} of {len(names)} ("
                + ", ".join(f"{k} {v}" for k, v in n_src.items()) + f"); {len(names) - len(run)} left out as unaffected"
                + f" ({wide} of them shared/layout picks only); {cadence}{tail}")
        notes = plan_notes(line, {n: why[n] for n in run}, len(names) - len(run), wide, forced=forced)
    if hp.set:
        notes["heavy"] = heavy_notes(hp, kinds)
    front = wall_cut_names(prev).union(late, hp.front)
    return all_order(run, front, history), notes


def wall_cut_names(prev: dict | None) -> set[str]:
    return {r["scenario"] for r in (prev or {}).get("rows") or []
            if r.get("phase") == "all" and r.get("cut") in WALL_CUTS}


def all_order(run: list[str], front: set[str], history: Sequence[tuple[str, list[dict]]]) -> list[str]:
    ages, pos = attempt_ages(history), {n: i for i, n in enumerate(run)}
    ordered = sorted((n for n in run if n in front), key=lambda n: (n in ages, -ages.get(n, 0), pos[n]))
    return ordered + [n for n in run if n not in front]


def volume_slice(names: list[str], day: int, k: int = VOLUME_PER_NIGHT) -> list[str]:
    names = sorted(names)
    if len(names) <= k:
        return names
    start = (day * k) % len(names)
    return [names[(start + i) % len(names)] for i in range(k)]


def attempt_seconds(row: dict) -> float | None:
    secs, wait = row.get("seconds"), row.get("gate_wait_s")
    rerun_ran = "rerun_verdict" in row and row.get("rerun_cut") not in NOT_STARTED
    if (row.get("verdict") == "INFRA" or row.get("cut") in {*WALL_CUTS, *NOT_STARTED}
            or row.get("rerun_cut") not in (None, *NOT_STARTED) or not isinstance(secs, (int, float))):
        return None
    try:
        out = (float(secs) - float(wait if isinstance(wait, (int, float)) else 0)) / (2 if rerun_ran else 1)
    except OverflowError:
        return None
    return out if 0 <= out <= WALL_S else None


def heavy_set(history: Sequence[tuple[str, list[dict]]], names: list[str], n: int = HEAVY_N,
              floor_s: float = HEAVY_MIN_S, k: int = HEAVY_K) -> dict[str, float]:
    keep, got = set(names) - set(SMOKE["all"]), {}
    for _night, rows in history:
        for r in rows:
            if r.get("phase") == "all" and r["scenario"] in keep and (sec := attempt_seconds(r)) is not None:
                got.setdefault(r["scenario"], []).append(sec)
    med = {x: statistics.median(v[:k]) for x, v in got.items()}
    return {x: round(med[x], 1) for x in sorted((x for x in med if med[x] >= floor_s), key=lambda x: (-med[x], x))[:n]}


def heavy_plan(heavy: dict[str, float], history: Sequence[tuple[str, list[dict]]], day: int, required: set[str],
               *, fallback: str | None = None) -> HeavyPlan:
    names = sorted(heavy)
    cadence = -(-len(names) // HEAVY_PER_NIGHT)
    last = newest(history)
    carry = {n: last[n][2]["verdict"] if n in last else "no row"
             for n in names if n not in last or last[n][2]["verdict"] != "OK"}
    ages = result_ages(history)
    late = {n: ages.get(n) for n in overdue(names, history, cadence - 1)} if cadence > 1 else {}
    today = volume_slice(names, day, HEAVY_PER_NIGHT)
    forced = required | set(today) | carry.keys() | late.keys()
    resting = [] if fallback else [{"scenario": n, "verdict": last[n][2]["verdict"], "nightly": last[n][1], "age": last[n][0]}
                              for n in names if n not in forced]
    front = [*late, *(n for n in carry if n in last and last[n][2].get("cut") in WALL_CUTS)]
    return HeavyPlan(dict(heavy), HEAVY_PER_NIGHT, cadence, today, carry, late, resting, fallback, front)


def volume_carry(prev: dict | None, volume: list[str]) -> list[str]:
    have = set(volume)
    return sorted({r["scenario"] for r in (prev or {}).get("rows") or []
                   if r.get("phase") == "volume" and r.get("verdict") != "OK" and r.get("scenario") in have})


def build_plan(paths: dict[str, Path], doc: dict, phases: list[str], smoke: bool, ages: dict[str, int | None],
               day: int, *, prev: dict | None = None, picked: dict | None = None,
               fallback: str | None = None, tried: dict[str, int] | None = None,
               vol_prev: dict | None = None,
               history: list[tuple[str, list[dict]]]) -> tuple[dict[str, list[str]], str, dict]:
    names = list(paths)
    mapped = doc.get("scenarios", {})
    map_night = is_map_night(day, smoke, phases)
    if not map_night:
        to_map, due = map_pick(names, mapped, ages, tried=tried)
        why = map_rule(ages, len(to_map), due)
    if smoke:
        plan = {"all": [n for n in SMOKE["all"] if n in names],
                "volume": [n for n in SMOKE["volume"] if n in names], "map": unmapped(names, mapped)}
        why = f"smoke: unmapped only (rule: {why})"
        notes = plan_notes("smoke set")
    else:
        vol = [n for n in names if covmap.is_volume(paths[n])]
        today = volume_slice(vol, day)
        carry = [n for n in volume_carry(vol_prev, vol) if n not in today]
        if map_night:
            order, due = map_order(names, mapped, ages, tried)
            plan, why = {"volume": today + carry, "map": order}, map_night_rule(len(names), due)
            notes = {**plan_notes(why, volume_carry=carry, forced=order[:due]), "map_night": True}
        else:
            fallback = fallback or ("no previous nightly" if prev is None else "no pick" if picked is None else None)
            late = overdue(names, history)
            rotation_day = normal_night(day) if has_map_nights(phases) else day
            run, notes = all_plan(names, mapped, prev, picked, fallback, late, cadence_note(history),
                                  history=history, day=rotation_day)
            notes = {**notes, "volume_carry": carry}
            plan = {"all": run, "volume": today + carry, "map": to_map}
    return {p: plan[p] for p in PHASES if p in phases and p in plan}, why, notes


def verdict(code: int, checks: list[dict] | None, meta: dict | None, *, map_run: bool = False,
            tail: str = "", gate_line: str = "") -> tuple[str, list[str], str | None]:
    failed = [c["name"] for c in checks or [] if c.get("status") == "fail"]
    if code == GATE_INFRA:
        return "INFRA", failed, "machine gate: " + (gate_line.removeprefix("INFRA: ") or f"exit 75: {tail}")
    if code == 0:
        return "OK", [], None
    if code == 1:
        if not checks:
            return "INFRA", [], "slop/run exit 1 without invariants.json" + (f": {tail}" if tail else "")
        if not failed:
            return "SKIP", [], None
        if map_run and all(c.get("budget") for c in checks if c.get("status") == "fail"):
            return COV_RED, failed, None
        return "FAIL", failed, None
    if code == 3 and (meta or {}).get("infra"):
        return "INFRA", failed, str(meta["infra"])
    return "INFRA", failed, f"slop/run exit {code}" + (f": {tail}" if tail else "")


def settle(first: str, rerun: str | None) -> str:
    if first != "FAIL" or rerun is None:
        return first
    return {"OK": "FLAKY", "INFRA": "INFRA"}.get(rerun, "FAIL")


def merge_rerun(first: dict, again: dict) -> dict:
    return {**first, "verdict": settle(first["verdict"], again["verdict"]), "first_verdict": first["verdict"],
            "rerun_verdict": again["verdict"], "rerun_folder": again["folder"],
            **({"rerun_cut": again["cut"]} if again.get("cut") else {}),
            "failed": again["failed"] or first["failed"], "infra": again["infra"],
            "p95": again["p95"] or first["p95"], "seconds": round(first["seconds"] + again["seconds"], 1),
            "gate_wait_s": phases.add(first.get("gate_wait_s"), again.get("gate_wait_s")),
            "run_phases": phases.merge(first.get("run_phases"), again.get("run_phases")),
            "untimed": first["untimed"] + again["untimed"]}


def cut_row(phase: str, name: str, why: str = CUT_NOT_RUN) -> dict:
    return {**row_of(phase, name, None, 0, 0), "verdict": "SKIP", "untimed": [], "cut": why}


def deps_row(phase: str, name: str, err: str) -> dict:
    return {**cut_row(phase, name, CUT_APP_DEPS), "verdict": "INFRA", "infra": err}


def headline(stamp: str, verdicts: list[str], infra: bool = False, *, incomplete: bool = False) -> str:
    code = exit_code(verdicts, infra, incomplete)
    n = {v: verdicts.count(v) for v in ("OK", "FLAKY", "FAIL", "INFRA", "SKIP", COV_RED)}
    word = ("INFRA" if infra or "INFRA" in verdicts else "RED" if code == 1 else "INCOMPLETE" if incomplete
            else "SKIPPED" if all_skipped(verdicts) else "OK")
    return (f"NIGHTLY {word} {stamp}: "
            f"{n['OK'] + n[COV_RED]}/{n['FLAKY']}/{n['FAIL']}/{n['INFRA']}/{n['SKIP']} of {len(verdicts)}"
            + ("" if verdicts else " (no work: nothing planned ran)"))


def _gate_var(k: str) -> bool:
    return k.startswith("SLOP_GATE")


def child_env(env: dict) -> dict:
    return {**{k: v for k, v in env.items() if not _gate_var(k)}, "SLOP_LOCK_WAIT_S": CHILD_LOCK_WAIT_S,
            "SLOP_NIGHTLY": "1"}


def scrub_gate_env(env) -> bool:
    had = [k for k in env if _gate_var(k)]
    for k in had:
        del env[k]
    return bool(had)


def child_argv(args, out: Path) -> list[str]:
    return [f"--phases={args.phases}", *(["--smoke"] if args.smoke else []), f"--folder={out}"]


def merge_map(cur: dict, got: dict, names: list[str]) -> tuple[dict, list[str], list[str], list[str]]:
    sc, new = dict(cur.get("scenarios", {})), got.get("scenarios", {})
    replaced = [n for n in names if n in new and n in sc]
    added = [n for n in names if n in new and n not in sc]
    for n in replaced + added:
        sc[n] = new[n]
    return {**cur, "scenarios": sc}, replaced, added, [n for n in names if n not in new]


def changes(rows: list[dict], prev: list[dict] | None) -> dict:
    if prev is None:
        return {"newly_red": [], "newly_infra": [], "newly_green": [], "p95": [], "load_changed": [], "first": True}
    before = {(r["phase"], r["scenario"]): r for r in prev}
    red, infra, green, p95, load_changed = [], [], [], [], []
    for r in rows:
        k, b = (r["phase"], r["scenario"]), before.get((r["phase"], r["scenario"]))
        if b is not None and recorded_knobs(r) != recorded_knobs(b):
            load_changed.append(f"{k[0]} {k[1]}: {' '.join(recorded_knobs(b))} -> {' '.join(recorded_knobs(r))}; not comparable")
            continue
        if r["verdict"] in RED and (b is None or b["verdict"] not in RED):
            red.append(f"{k[0]} {k[1]}")
        if r["verdict"] == "INFRA" and (b is None or b["verdict"] != "INFRA"):
            infra.append(f"{k[0]} {k[1]}")
        if r["verdict"] in GREEN and b is not None and b["verdict"] in RED:
            green.append(f"{k[0]} {k[1]}")
        for key, now in _p95(r).items():
            last = _p95(b).get(key)
            cur, base = _ms(now), _ms(last)
            if cur is not None and base and abs(cur - base) / base > P95_MOVE:
                p95.append(f"{k[0]} {k[1]} {key}: {last} -> {now} ms ({(cur - base) / base:+.0%})")
    return {"newly_red": red, "newly_infra": infra, "newly_green": green, "p95": p95, "load_changed": load_changed, "first": False}


def _p95(r: dict | None) -> dict:
    p = (r or {}).get("p95")
    return p if isinstance(p, dict) else {}


def _ms(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def row_of(phase: str, name: str, folder: Path | None, seconds: float, code: int, tail: str = "",
           gate_line: str = "") -> dict:
    meta = checks = None
    if folder:
        try:
            meta = json.loads((folder / "metrics.json").read_text())
            checks = json.loads((folder / "invariants.json").read_text())
        except (OSError, ValueError):
            pass
    v, failed, infra = verdict(code, checks, meta, map_run=phase == "map", tail=tail, gate_line=gate_line)
    return {"phase": phase, "scenario": name, "verdict": v, "seconds": round(seconds, 1),
            "folder": folder.name if folder else None, "failed": failed, "infra": infra,
            "p95": (meta or {}).get("p95_vs_last_green") or {}, "exit": code,
            "gate_wait_s": ((meta or {}).get("params") or {}).get("lock_wait_s"),
            "run_phases": (meta or {}).get("run_phases"),
            "untimed": [] if phases.timed((meta or {}).get("run_phases")) else [round(seconds, 1)]}


def warm_docker() -> str:
    # a cold Docker Desktop VM timed the first 3 edge starts out at 60 s; never fatal
    from slop.lib.edge import IMAGE, docker_ok
    if (why := docker_ok(IMAGE)) and not why.startswith("docker: "):
        return f"skipped ({why})"
    t0 = time.time()
    try:
        r = subprocess.run(["docker", "run", "--rm", IMAGE, "caddy", "version"], capture_output=True, text=True,
                           timeout=180)
    except subprocess.TimeoutExpired:
        return "timed out after 180 s"
    return f"{'ok' if r.returncode == 0 else 'exit ' + str(r.returncode)} in {time.time() - t0:.0f}s"


def app_deps_stale() -> str | None:
    nm = APP / "node_modules"
    if not nm.is_dir():
        return "app/node_modules missing"
    want = hashlib.sha256((APP / "pnpm-lock.yaml").read_bytes()).hexdigest()
    have = (nm / LOCK_SHA).read_text().strip() if (nm / LOCK_SHA).exists() else None
    if have != want:
        return f"app/pnpm-lock.yaml sha256 {want[:12]} != installed {(have or 'none')[:12]}"
    return None


class Night:
    def __init__(self, out: Path, tee: bool):
        self.out, self.log, self.proc = out, open(out / "run.log", "a") if tee else None, None
        self.t0, self.walled = time.time(), False
        self.cpu_waits, self.cpu_at = [], None
        self.cpu_thread: threading.Thread | None = None
        self._say_lock, self._mark_lock = threading.Lock(), threading.Lock()
        self.status = {"pid": os.getpid(), "pid_lstart": procs.lstart(os.getpid()) or "", "phase": None, "scenario": None, "done": 0, "total": 0,
                       "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "updated": None}

    def say(self, *lines: str) -> None:
        with self._say_lock:
            for ln in lines:
                print(ln, flush=True)
                if self.log:
                    self.log.write(ln + "\n")
                    self.log.flush()

    def mark(self, **kw) -> None:
        with self._mark_lock:
            self.status.update(kw, updated=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            write_atomic(self.out / "status.json", json.dumps(self.status, indent=1) + "\n")

    def stream(self, cmd: list[str], cwd: Path, env: dict | None = None,
               timeout: float | None = None) -> tuple[int, Path | None, str, bool, str]:
        folder, last, gate_line = None, deque(maxlen=4), ""
        self.proc = p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True)
        fired = threading.Event()
        timer = threading.Timer(timeout, lambda: (fired.set(), kill_tree(p))) if timeout else None
        if timer:
            timer.start()
        stop_beat = self.heartbeat(p, fired)
        try:
            for line in p.stdout:
                line = line.rstrip("\n")
                self.say(line)
                folder = parse_folder_line(line) or folder
                if line.startswith("INFRA: "):
                    gate_line = line.strip()
                if (w := cpu_top.admission_wait(line)) is not None:
                    self.cpu_probe(*w)
                if line.strip():
                    last.append(line.strip())
            code = p.wait()
        finally:
            if timer:
                timer.cancel()
            killed = fired.is_set()
            stop_beat()
        self.proc = None
        return code, folder, " | ".join(last)[:400], killed, gate_line

    def heartbeat(self, p: subprocess.Popen, fired: threading.Event):
        stop, start = threading.Event(), time.monotonic()

        def beat():
            failed = False
            while (not stop.wait(HEARTBEAT_S - (time.monotonic() - start) % HEARTBEAT_S)
                   and p.poll() is None and not fired.is_set() and not self.walled):
                try:
                    self.mark()
                except Exception as e:
                    if not failed:
                        failed = True
                        with contextlib.suppress(Exception):
                            self.say(f"slop: nightly heartbeat write failed: {cpu_top.err(e)}")
        try:
            t = threading.Thread(target=beat, daemon=True)
            t.start()
        except Exception as e:
            self.say(f"slop: nightly heartbeat off: {cpu_top.err(e)}")
            return lambda: None
        return stop.set

    def cpu_probe(self, waited_s: int, reason: str) -> None:
        if self.cpu_at is not None and time.monotonic() - self.cpu_at < CPU_EVERY_S:
            return
        self.cpu_at = time.monotonic()
        at_run = " ".join(str(x) for x in (self.status["phase"], self.status["scenario"]) if x)

        def failed(e: BaseException) -> None:
            self.say(f"slop: nightly cpu {at_run}: cpu snapshot failed: {cpu_top.err(e)}")

        def take():
            try:
                snap = cpu_top.snapshot(os.getloadavg()[0], os.cpu_count(), waited_s, reason, at_run)
                line = cpu_top.cpu_line(snap)
            except Exception as e:
                failed(e)
            else:
                self.cpu_waits.append(snap)
                self.say(line)
        try:
            probe = threading.Thread(target=take, daemon=True)
            probe.start()
            self.cpu_thread = probe
        except Exception as e:
            failed(e)

    def drain_cpu_probe(self) -> None:
        if self.cpu_thread is not None and self.cpu_at is not None:
            self.cpu_thread.join(timeout=max(0.0, self.cpu_at + cpu_top.PROBE_S - time.monotonic()))

    def may_start(self) -> bool:
        return not self.walled and time.time() - self.t0 < WALL_S - LAST_START_S

    def start_wall(self) -> threading.Timer:
        def hit():
            self.walled = True
            self.stop_child()
            self.say("slop: nightly 8 h limit reached: stopping the running scenario, starting no more")
        t = threading.Timer(max(0.0, self.t0 + WALL_S - time.time()), hit)
        t.daemon = True
        t.start()
        return t

    def run(self, phase: str, name: str) -> dict:
        """One `slop/run <name> <knobs>`; its folder from report.FOLDER_LINE. Not started past the wall
        (cut_row); stopped by it: SKIP with CUT_STOPPED (a killed child proves nothing either way)."""
        if not self.may_start():
            self.say(f"slop: nightly {phase} SKIP {name} ({CUT_NOT_RUN})")
            return cut_row(phase, name)
        t0 = time.time()
        knobs = effective_knobs(phase, name)
        code, folder, tail, _, gate_line = self.stream([str(RUN), name, *knobs], SLOP.parent, env=child_env(os.environ))
        r = row_of(phase, name, folder, time.time() - t0, code, tail, gate_line)
        if self.walled and code:
            r.update(verdict="SKIP", failed=[], infra=None, cut=CUT_STOPPED)
        r["knobs"] = knobs
        self.say(f"slop: nightly {phase} {r['verdict']} {name} ({r['seconds']:.0f}s) {r['folder']}")
        return r

    def stop_child(self) -> None:
        stop_child(self.proc)

    def install_app_deps(self, why: str) -> str | None:
        nm = APP / "node_modules"
        self.say(f"slop: nightly app deps: {why}: gate.py run -- pnpm install --frozen-lockfile in app/")
        code, _, tail, killed, gate_line = self.stream(["python3", str(GATE_PY), "run", "--", "pnpm", "install", "--frozen-lockfile"],
                                            APP, env={**child_env(os.environ), "CI": "true"}, timeout=INSTALL_DEADLINE_S)
        if code == GATE_INFRA:
            return f"pnpm install preflight: machine gate: {gate_line.removeprefix('INFRA: ') or tail[:200]}"
        if killed:
            return (f"pnpm install --frozen-lockfile in app/ timed out after {INSTALL_DEADLINE_S}s "
                    f"(gate wait {CHILD_LOCK_WAIT_S}s + install {INSTALL_TIMEOUT_S}s); see run.log")
        if code:
            return f"pnpm install --frozen-lockfile in app/ failed (exit {code}): {tail[:200]}"
        (nm / LOCK_SHA).write_text(hashlib.sha256((APP / "pnpm-lock.yaml").read_bytes()).hexdigest() + "\n")
        return None


def gate_status() -> str:
    try:
        r = subprocess.run(["python3", str(GATE_PY), "status"], capture_output=True, text=True, timeout=60)
        return (r.stdout + r.stderr).rstrip() or f"(exit {r.returncode}, no output)"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(gate status failed: {type(e).__name__}: {e})"


def nightly_folders(before: str | None) -> list[Path]:
    return [d for d in sorted(EVIDENCE.glob("*-nightly-*"), reverse=True)
            if before is None or d.name < before]


def done_nightlies(before: str | None = None) -> list[Path]:
    return [d for d in nightly_folders(before) if (d / "done").exists()]


def finished_nightlies(before: str | None = None):
    for d in done_nightlies(before):
        if (s := _summary(d)) is not None:
            yield d, s


def _read_summary(d: Path) -> dict | None:
    try:
        s = json.loads((d / "summary.json").read_text())
    except (OSError, ValueError):
        return None
    return s if isinstance(s, dict) else None


def _rows(s: dict) -> list[dict]:
    rows = s.get("rows")
    return [r for r in rows if _row_ok(r)] if isinstance(rows, list) else []


def _checked(s: dict | None) -> dict | None:
    if s is None:
        return None
    phases = s.get("phase_names") or []
    if not _str_list(phases) or not isinstance(s.get("rows"), list):
        return None
    return {**s, "phase_names": phases, "rows": _rows(s)}


def _summary(d: Path) -> dict | None:
    return _checked(_read_summary(d))


def _row_ok(r) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("phase"), str) and r["phase"] in KNOBS
            and isinstance(r.get("scenario"), str) and isinstance(r.get("verdict"), str)
            and ("knobs" not in r or _str_list(r["knobs"]))
            and all(r.get(k) is None or isinstance(r[k], str) for k in ("cut", "rerun_cut")))


def phase_nightlies(before: str | None = None, phase: str = "all"):
    for d, s in finished_nightlies(before):
        if not s.get("smoke") and phase in s["phase_names"]:
            yield d.name, s["sha"] if isinstance(s.get("sha"), str) else None, s["rows"]


def last_nightly(before: str | None = None, phase: str = "all") -> dict | None:
    return next(({"name": n, "sha": sha, "rows": rows} for n, sha, rows in phase_nightlies(before, phase) if sha), None)


def all_history(before: str | None = None, lookback: int = PREV_LOOKBACK) -> list[tuple[str, list[dict]]]:
    return [(n, rows) for n, _sha, rows in itertools.islice(phase_nightlies(before), lookback)]


def _str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _map_result(d: Path) -> dict:
    try:
        result = json.loads((d / "map_result.json").read_text())
    except FileNotFoundError:
        summary = _read_summary(d)
        if summary is None:
            raise ValueError("invalid or missing summary")
        legacy_map = summary.get("map")
        result = dict(legacy_map) if isinstance(legacy_map, dict) else {}
        result["tried"] = [r["scenario"] for r in _rows(summary)
                           if r["phase"] == "map" and r.get("cut") not in NOT_STARTED]
    if not isinstance(result, dict):
        raise TypeError("map result must be an object")
    return result


def _map_tried(d: Path) -> list[str]:
    try:
        tried = _map_result(d).get("tried")
    except (OSError, ValueError, TypeError):
        return []
    return tried if _str_list(tried) else []


def map_attempts(before: str | None = None, lookback: int = PREV_LOOKBACK) -> dict[str, int]:
    tried: dict[str, int] = {}
    i = 0
    for d in nightly_folders(before):
        if not ((d / "map_result.json").exists() or (d / "done").exists()):
            continue
        names = _map_tried(d)
        if not names:
            continue
        for n in names:
            tried.setdefault(n, i)
        i += 1
        if i >= lookback:
            break
    return tried


def relevance(doc: dict, prev: dict | None) -> tuple[dict | None, str | None]:
    if not doc.get("scenarios"):
        return None, "no map"
    if prev is None:
        return None, "no previous nightly with summary.json"
    try:
        g, picked, _warns = covmap.pick_changed(doc, prev["sha"])
    except (Exception, SystemExit) as e:
        if isinstance(e, SystemExit) and isinstance(e.code, int):
            raise
        return None, f"pick since {prev['sha']} failed: {type(e).__name__}: {e}"
    blind = sorted(selection.unjudged(g["changed"], g["untracked"], g["map_missing"]))
    if blind:
        return picked, (f"map cannot judge {len(blind)} file(s) changed since {prev['sha']}: "
                        + ", ".join(blind[:3]) + (f" (+{len(blind) - 3} more)" if len(blind) > 3 else "")
                        + "; refresh: slop/run all --map")
    return picked, None


def _prev(out: Path, smoke: bool, phases: list[str], *, map_night: bool = False) -> tuple[str | None, list | None]:
    name, rows, seen = None, [], set()
    phase_set = set(phases)
    looked, map_looked = 0, 0
    limit = (1 if smoke and "volume" not in phase_set else PREV_LOOKBACK) if phase_set - {"map"} else 0
    map_limit = (PREV_LOOKBACK if map_night and not smoke else 1) if "map" in phase_set else 0
    for d, s in finished_nightlies(out.name):
        if bool(s.get("smoke")) != smoke or set(s["phase_names"]) != phase_set:
            continue
        use_non_map = looked < limit
        use_map = map_looked < map_limit and bool(s.get("map_night")) == map_night
        if not (use_non_map or use_map):
            continue
        for r in s["rows"]:
            phase = r["phase"]
            if phase == "map":
                eligible = use_map
                skip_wall_cut = map_night and not smoke
            else:
                eligible = use_non_map and (looked == 0 or phase == "volume" or (phase == "all" and not smoke))
                skip_wall_cut = phase == "all" and not smoke
            k = (phase, r["scenario"])
            if eligible and k not in seen and not (skip_wall_cut and r.get("cut") in WALL_CUTS):
                seen.add(k)
                rows.append(r)
        name = name or d.name
        looked += use_non_map
        map_looked += use_map
        if looked >= limit and map_looked >= map_limit:
            break
    return name, (rows if name else None)


def _map_phase(night: Night, names: list[str], all_names: list[str],
               budget: float | None) -> tuple[list[dict], dict]:
    t0 = time.monotonic()
    was_dirty = covmap.git("status", "--porcelain", "--", "slop/map.json").strip()
    before, rows, tried, map_error = {}, [], [], None
    try:
        before = covmap.load_map()["scenarios"]
        for name in names:
            night.mark(phase="map", scenario=name)
            if budget is None or time.monotonic() - t0 < budget:
                tried.append(name)
                rows.append(night.run("map", name))
                if rows[-1].get("cut") in NOT_STARTED:
                    tried.pop()
                else:
                    write_atomic(night.out / "map_result.json", json.dumps({"tried": tried}) + "\n")
            else:
                night.say(f"slop: nightly map SKIP {name} ({CUT_MAP_BUDGET})")
                rows.append(cut_row("map", name, CUT_MAP_BUDGET))
            night.mark(done=night.status["done"] + 1)
    except covmap.MapInvalid as e:
        map_error = e
    finally:
        night.stop_child()
        try:
            after = covmap.load_map()["scenarios"] if not map_error else {}
        except covmap.MapInvalid as e:
            after, map_error = {}, e
        try:
            if covmap.MAP.exists():
                shutil.copyfile(covmap.MAP, night.out / "map.json")
            mapped = [] if map_error else sorted(n for n in names if after.get(n) != before.get(n))
            write_atomic(night.out / "map_result.json", json.dumps({"mapped": mapped, "tried": tried}) + "\n")
        finally:
            if was_dirty:
                restored = "left as it was (it had local edits before this run)"
            else:
                covmap.git("checkout", "--", "slop/map.json")
                restored = "restored (git checkout)"
        night.say(f"slop: nightly map: entries -> {night.out.name}/map.json; slop/map.json {restored}")
    if map_error:
        reason = f"nightly map invalid after phase: {covmap.map_invalid_reason(map_error)}"
        for row in rows:
            if row.get("cut") not in NOT_STARTED:
                row.update(verdict="INFRA", infra=reason)
    return rows, {"mapped": mapped,
                  "unmapped_left": [] if map_error else sorted(unmapped(all_names, after)), "restored": restored,
                  "map_error": reason if map_error else None}


def sweep(night: Night, args, plan: dict, why: str, stamp: str, sha: str, all_names: list[str],
          notes: dict) -> int:
    if shutil.which("caffeinate"):
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    night.say(f"slop: nightly {stamp} @ {sha} -> {night.out.name}", (night.out / "plan.txt").read_text().rstrip())
    cores = os.cpu_count() or 1
    s = {"stamp": stamp, "sha": sha, "smoke": args.smoke, "phase_names": list(plan), "cores": cores,
         "map_night": bool(notes.get("map_night")),
         "load_start": os.getloadavg()[0], "started": time.strftime("%Y-%m-%d %H:%M %Z"), "phases": {}, "rows": [],
         "all_plan": notes if "all" in plan and not args.smoke else None}
    if "map" in plan:
        s["map_rule"] = why
    night.mark(phase="app deps", total=sum(map(len, plan.values())))
    night.start_wall()
    stale = app_deps_stale()
    deps_err = night.install_app_deps(stale) if stale else None
    s["deps"] = deps_err or (f"installed ({stale})" if stale else "up to date")
    s["docker_warm"] = warm_docker()
    night.say(f"slop: nightly docker warm-up: {s['docker_warm']}")
    for phase, names in plan.items():
        t0 = time.time()
        if deps_err:
            rows = [deps_row(phase, n, deps_err) for n in names]
        elif phase == "map":
            rows, s["map"] = _map_phase(night, names, all_names,
                                        budget=None if notes.get("map_night") else MAP_BUDGET_S)
        else:
            rows = []
            for name in names:
                night.mark(phase=phase, scenario=name)
                rows.append(night.run(phase, name))
                night.mark(done=night.status["done"] + 1)
            for i, r in enumerate(rows):
                if r["verdict"] == "FAIL" and not night.may_start():
                    rows[i] = {**r, "cut": CUT_NO_RERUN}
                elif r["verdict"] == "FAIL":
                    night.mark(phase=f"{phase} rerun", scenario=r["scenario"])
                    rows[i] = merge_rerun(r, night.run(phase, r["scenario"]))
        s["rows"] += rows
        s["phases"][phase] = {"wall_s": round(time.time() - t0, 1), "n": len(rows)}
    s["prev"], prev_rows = _prev(night.out, args.smoke, list(plan), map_night=s["map_night"])
    s["changes"] = changes(s["rows"], prev_rows)
    s.update(load_end=os.getloadavg()[0], ended=time.strftime("%Y-%m-%d %H:%M %Z"))
    s["infra"] = deps_err or s.get("map", {}).get("map_error")
    verdicts = [r["verdict"] for r in s["rows"]]
    forced = set(notes["forced"])
    required_phase = "map" if s["map_night"] else "all"
    incomplete = any(r["phase"] == required_phase and r.get("cut") in WALL_CUTS and r["scenario"] in forced
                     for r in s["rows"])
    if s["map_night"] and not any(r["phase"] == "map" and r.get("cut") not in (*WALL_CUTS, *NOT_STARTED)
                                  for r in s["rows"]):
        incomplete = True
    s["headline"] = headline(stamp, verdicts, bool(s["infra"]), incomplete=incomplete)
    s["exit"] = exit_code(verdicts, bool(s["infra"]), incomplete)
    night.drain_cpu_probe()
    s["cpu_waits"] = list(night.cpu_waits)
    write_atomic(night.out / "summary.json", json.dumps(s, indent=1) + "\n")
    md = digest(s)
    write_atomic(night.out / "summary.md", md)
    night.say("", md.rstrip(), "", s["headline"])
    return s["exit"]


def apply_map(arg: str) -> int:
    d = Path(arg) if Path(arg).is_dir() else EVIDENCE / arg
    try:
        names = _map_result(d)["mapped"]
        got = json.loads((d / "map.json").read_text())
        if not _str_list(names):
            raise TypeError(f"mapped is not a list of names: {names!r}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"slop: --apply-map: {d}: no map phase result ({type(e).__name__}: {e})")
        return 2
    try:
        with covmap.locked_map() as current:
            merged, replaced, added, missing = merge_map(current, got, names)
            current.clear()
            current.update(merged)
    except covmap.MapInvalid as e:
        print(f"slop: --apply-map INFRA: {covmap.map_invalid_reason(e)}")
        return 3
    print(f"slop: --apply-map {d.name} -> {covmap.MAP.relative_to(SLOP.parent)}: replaced {len(replaced)}, "
          f"added {len(added)}" + "".join(f"\n  replaced {n}" for n in replaced) + "".join(f"\n  added {n}" for n in added)
          + (f"\nslop: WARN not in its map.json: {', '.join(missing)}" if missing else ""))
    return 0


def main(argv: list[str], all_s: dict[str, Path]) -> int:
    ap = argparse.ArgumentParser(prog="slop/run nightly", allow_abbrev=False)
    ap.add_argument("--dry", action="store_true", help="print the plan, run nothing, write nothing")
    ap.add_argument("--phases", default=",".join(PHASES), help="comma list of volume,map,all")
    ap.add_argument("--smoke", action="store_true", help="2 UI scenarios, 1 volume, the unmapped: the mechanics")
    ap.add_argument("--detach", action="store_true", help="run in the background; print the folder, return")
    ap.add_argument("--apply-map", metavar="FOLDER", help="merge that nightly's map entries into slop/map.json")
    ap.add_argument("--folder", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if scrub_gate_env(os.environ):
        print("slop: nightly: ignoring inherited SLOP_GATED")
    gate.nice10()
    if args.apply_map:
        return apply_map(args.apply_map)
    phases = [p for p in args.phases.split(",") if p]
    if not phases or set(phases) - set(PHASES):
        ap.error(f"--phases: comma list of {','.join(PHASES)}")
    if args.dry:
        try:
            plan, why, sha, notes = _plan(args, phases, all_s)
        except covmap.MapInvalid as e:
            print(f"slop: INFRA {covmap.map_invalid_reason(e)}", file=sys.stderr)
            return 3
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        print(_plan_text(stamp, sha, args.smoke, plan, why, notes) + f"gate now:\n{gate_status()}\n"
              f"app deps: {app_deps_stale() or 'up to date'}"
              f"{' (would pnpm install)' if app_deps_stale() else ''}\nslop: nightly --dry: nothing run, nothing written")
        return 0
    if args.folder:
        out = Path(args.folder)
    else:
        out = EVIDENCE / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-nightly-{secrets.token_hex(2)}"
        out.mkdir(parents=True)
    stamp = out.name.split("-nightly-")[0]
    if args.detach:
        child = [str(SLOP.parent / "venv" / "bin" / "python"), "-u", "-m", "slop.lib.nightly",  # not cli.py: the venv hook would gate it
                 *child_argv(args, out)]
        with open(out / "run.log", "a") as log:
            p = subprocess.Popen(child, cwd=SLOP.parent, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True)
        print(f"slop: nightly detached (pid {p.pid}) -> {out}\n"
              f"slop: progress {out}/status.json; done when {out}/done exists (holds the exit code)")
        return 0
    code, night, why_infra, notes = 3, None, None, {}

    def term(*_):
        raise SystemExit(3)
    old_term = signal.signal(signal.SIGTERM, term)
    try:
        try:
            night = Night(out, tee=not args.folder)
            night.mark(phase="plan")
            plan, why, sha, notes = _plan(args, phases, all_s, out.name)
            write_atomic(out / "plan.txt", _plan_text(stamp, sha, args.smoke, plan, why, notes)
                         + f"\ngate at start (`python3 ~/.slop/gate.py status`):\n{gate_status()}\n")
            code = sweep(night, args, plan, why, stamp, sha, list(all_s), notes)
        finally:
            if night:
                night.stop_child()
    except SystemExit as e:
        code = 3
        why_infra = f"stopped (SIGTERM or exit {e.code})" + (
            f" during {night.status['phase']} {night.status['scenario'] or ''}" if night else "")
    except BaseException as e:
        code, why_infra = 3, f"crashed: {type(e).__name__}: {e}"
        msg = traceback.format_exc()
        night.say(msg) if night else print(msg, file=sys.stderr)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

        def mark_done():
            with contextlib.suppress(OSError):
                night.mark(phase="done", scenario=None)
        with contextlib.ExitStack() as last:
            last.callback(signal.signal, signal.SIGTERM, old_term)
            last.callback(write_atomic, out / "done", f"{code}\n")
            if night:
                last.callback(mark_done)
            if why_infra:
                summary = _read_summary(out)
                if summary:
                    summary.update(headline=f"NIGHTLY INFRA {stamp}: {why_infra}", infra=why_infra, exit=code)
                    write_atomic(out / "summary.json", json.dumps(summary, indent=1) + "\n")
                report = _checked(summary)
                write_atomic(out / "summary.md", digest(report) if report else stop_md(stamp, why_infra, notes))
                if night:
                    night.say(f"slop: nightly {why_infra}: exit {code}")
    return code


def _plan(args, phases: list[str], paths: dict[str, Path], before: str | None = None) -> tuple[dict, str, str, dict]:
    doc = covmap.load_map()
    day = datetime.date.today().toordinal()
    map_night = is_map_night(day, args.smoke, phases)
    need_all = "all" in phases and not args.smoke and not map_night
    prev = last_nightly(before) if need_all else None
    vol_prev = last_nightly(before, "volume") if "volume" in phases and not args.smoke else None
    picked, fallback = relevance(doc, prev) if need_all else (None, "not needed")
    tried = map_attempts(before) if "map" in phases and not args.smoke else None
    history = all_history(before) if need_all else []
    plan, why, notes = build_plan(paths, doc, phases, args.smoke, covmap.map_ages(doc), day, prev=prev,
                                  picked=picked, fallback=fallback, tried=tried, vol_prev=vol_prev, history=history)
    return plan, why, covmap.git("rev-parse", "--short", "HEAD").strip(), notes


if __name__ == "__main__":
    from slop.lib.cli import scenarios
    sys.exit(main(sys.argv[1:], scenarios()))
