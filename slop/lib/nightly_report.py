from __future__ import annotations

from slop.lib import cpu_top, phases
from slop.lib.latency_acceptance import volume_knobs

VOLUME_PER_NIGHT = 3
HEAVY_MIN_S, HEAVY_K = 300, 7
KNOBS = {"all": [], "volume": ["--scale=medium", "--users=120", "--no-ui"], "map": ["--map"]}
MAP_BUDGET_S = 3600
MAP_PER_NIGHT = 10
MAP_NIGHT_EVERY = 3
MAP_WALL_RULE = (f"unmapped / stale ones stay due for the nightly map phase, {MAP_PER_NIGHT} a night; "
                 "a due cut or no uncut map run makes the night incomplete; fresh ones wait for the next map night")
P95_MOVE = 0.20
FULL_TABLE_MAX = 10
CUT_NOT_RUN, CUT_STOPPED = "not run: 8 h limit", "stopped at the 8 h limit"
CUT_MAP_BUDGET, CUT_APP_DEPS = "not run: map budget", "not run: app deps failed"
WALL_CUTS, NOT_STARTED = (CUT_NOT_RUN, CUT_STOPPED), (CUT_NOT_RUN, CUT_MAP_BUDGET, CUT_APP_DEPS)
ALL_SOURCES = ("changed", "carry-over", "unmapped", "canary", "overdue")
FORCED_SOURCES = ("carry-over", "changed", "unmapped", "overdue")


def plan_notes(line: str, why: dict | None = None, left_out: int = 0, wide: int | None = None,
               volume_carry: list[str] | None = None, forced: list[str] | None = None) -> dict:
    return {"line": line, "why": why or {}, "left_out": left_out, "wide": wide, "volume_carry": volume_carry or [],
            "forced": forced or []}


def all_skipped(verdicts: list[str]) -> bool:
    return all(v == "SKIP" for v in verdicts)


def exit_code(verdicts: list[str], infra: bool = False, incomplete: bool = False) -> int:
    if infra or "INFRA" in verdicts or all_skipped(verdicts):
        return 3
    return 1 if "FAIL" in verdicts else 3 if incomplete else 0


def effective_knobs(phase, name):
    return volume_knobs(name, KNOBS[phase]) if phase == 'volume' else list(KNOBS[phase])


def recorded_knobs(row):
    return row.get('knobs', KNOBS[row['phase']])


def heavy_line(h: dict) -> str:
    rule = (f"{min(h['per_night'], len(h['set']))} of {len(h['set'])} by median net s >= {HEAVY_MIN_S} over the newest {HEAVY_K} runs,"
            f" each every <= {h['cadence']} nights")
    if h["off"]:
        return (f"heavy rotation: off (no pick: {h['off']}); all {len(h['set'])} run: {', '.join(sorted(h['set']))};"
                f" rule when on: {rule}")
    tonight = [("rotation", h["today"]),
               ("carry-over", [f"{n} ({h['carry'][n]})" if n in h["carry"] else n for n in h["carry_over"]]),
               ("changed", h["changed"]), ("overdue", h["late"]), ("unmapped", h["unmapped"])]
    rest = ", ".join(f"{r['scenario']} {r['verdict']}, {r['age']} nightlies ago ({r['nightly']})" for r in h["resting"])
    return (f"heavy rotation: {rule}; tonight: " + "; ".join(f"{k} {', '.join(v)}" for k, v in tonight if v)
            + f"; resting: {rest or 'none'}")


def _cell(r: dict) -> str:
    bits = []
    if r.get("failed"):
        f = r["failed"]
        bits.append("; ".join(x[:90] for x in f[:3]) + (f" (+{len(f) - 3} more)" if len(f) > 3 else ""))
    if r.get("infra"):
        bits.append(f"infra: {r['infra'][:200]}")
    if r.get("cut"):
        bits.append(r["cut"])
    return " · ".join(bits).replace("|", "/")


def _folders(r: dict) -> str:
    if "rerun_verdict" in r:
        return f"{r['folder'] or '-'} -> re-run {r['rerun_folder'] or '-'}"
    return r["folder"] or "-"


def _phase_totals(rows: list[dict], gate_s: float) -> str:
    attempts = sum(2 if "rerun_verdict" in r else 1 for r in rows if r.get("cut") not in NOT_STARTED)
    untimed = [x for r in rows for x in r["untimed"]]
    tot = {k: sum((r["run_phases"] or {}).get(k) or 0 for r in rows) for k in phases.KEYS}
    run_s = sum(tot.values())
    share = f"{100 * tot['seeding_s'] / run_s:.1f}%" if run_s else "-"
    return (f"run phases ({attempts - len(untimed)} of {attempts} attempts timed): "
            + " · ".join(f"{k[:-2]} {tot[k]:.0f}s" for k in phases.KEYS)
            + f"; seeding {share} of {run_s:.0f}s measured run seconds; untimed "
            + (f"{len(untimed)} attempts, {sum(untimed):.0f}s wall (no run phases)" if untimed else "none")
            + f"; gate wait {gate_s:.0f}s")


def stop_md(stamp: str, why: str, notes: dict) -> str:
    return f"NIGHTLY INFRA {stamp}: {why} (see run.log)\n" + (f"{heavy_line(notes['heavy'])}\n" if notes.get("heavy") else "")


def digest(s: dict) -> str:
    code = s["exit"] if "exit" in s else exit_code([r["verdict"] for r in s["rows"]], bool(s.get("infra")))
    out = [s["headline"],
           f"sha {s['sha']}{' (smoke)' if s['smoke'] else ''} · {s['started']} -> {s['ended']} · "
           f"load {s['load_start']:.1f} -> {s['load_end']:.1f} ({s['cores']} cores)",
           "walls: " + " · ".join(f"{p} {w['wall_s']:.0f}s" for p, w in s["phases"].items()),
           f"exit {code} (0 OK/FLAKY, 1 FAIL, 3 INFRA, incomplete, all SKIP or no work); counts ok/flaky/fail/infra/skip"]
    if s.get("deps"):
        out.append(f"app deps: {s['deps']}")
    if s.get("all_plan"):
        a = s["all_plan"]
        out.append(f"all plan: {a['line']}")
        if a.get("heavy"):
            out.append(heavy_line(a["heavy"]))
        for k in ALL_SOURCES:
            hit = [n for n, srcs in a["why"].items() if any(x.startswith(k) for x in srcs)]
            if hit:
                out.append(f"- {k} ({len(hit)}): " + ", ".join(hit[:20]) + (f" (+{len(hit) - 20} more)" if len(hit) > 20 else ""))
    cut = [r for r in s["rows"] if r.get("cut") in WALL_CUTS]
    map_cut = [r for r in cut if s.get("map_night") and r["phase"] == "map"]
    if len(cut) > len(map_cut):
        out.append(f"8 h limit: {len(cut) - len(map_cut)} scenarios not run or stopped (the next night runs them)")
    if map_cut:
        out.append(f"8 h limit: {len(map_cut)} map runs not run or stopped ({MAP_WALL_RULE})")
    waits = [(r["gate_wait_s"], r["scenario"]) for r in s["rows"] if r.get("gate_wait_s")]
    if waits:
        out.append(f"gate wait: {sum(w for w, _ in waits):.0f}s total, max {max(waits)[0]:.0f}s ({max(waits)[1]})")
    if cpu := cpu_top.cpu_digest(s.get("cpu_waits") or []):
        out.append(cpu)
    if s["rows"]:
        out.append(_phase_totals(s["rows"], sum(w for w, _ in waits)))
    for p in s["phases"]:
        rows = [r for r in s["rows"] if r["phase"] == p]
        ok = [r for r in rows if r["verdict"] == "OK"]
        show = rows if len(rows) <= FULL_TABLE_MAX else [r for r in rows if r["verdict"] != "OK"]
        out += ["", f"## {p}: {len(ok)} OK of {len(rows)} (effective knobs per row)"]
        if show:
            out += ["| scenario | knobs | verdict | s | folder | failed / infra |", "|---|---|---|---|---|---|"]
            out += [f"| {r['scenario']} | {' '.join(recorded_knobs(r)) or 'small, UI on'} | {r['verdict']} | {r['seconds']:.0f} | {_folders(r)} | {_cell(r)} |"
                    for r in show]
        if len(show) < len(rows):
            out.append(f"{len(ok)} OK rows not listed (folders: summary.json `rows`)")
    c = s["changes"]
    out += ["", f"## changes vs previous nightly {s.get('prev') or '(none)'}"]
    if not c["first"]:
        out += [f"- newly red: {', '.join(c['newly_red']) or 'none'}",
                f"- newly infra: {', '.join(c['newly_infra']) or 'none'}",
                f"- newly green: {', '.join(c['newly_green']) or 'none'}",
                f"- p95 moved > {P95_MOVE:.0%}:" + ("" if c["p95"] else " none")]
        out += [f"- load changed: {x}" for x in c.get("load_changed", [])]
        out += [f"  - {x}" for x in c["p95"][:15]] + ([f"  - (+{len(c['p95']) - 15} more)"] if len(c["p95"]) > 15 else [])
    m = s.get("map")
    if rule := s.get("map_rule", (m or {}).get("rule")):
        out += ["", "## map", f"- rule: {rule}"]
    if m:
        if m.get("map_error"):
            out += [f"- INFRA: {m['map_error']}", "- entries refreshed: n/a"]
        else:
            out += [f"- entries refreshed: {len(m['mapped'])} -> map.json here; slop/map.json {m['restored']}; "
                    "ship: `slop/run nightly --apply-map=<this folder>` on a branch from origin/main",
                    f"- unmapped left: {', '.join(m['unmapped_left']) or 'none'}"]
    return "\n".join(out) + "\n"


def _plan_text(stamp: str, sha: str, smoke: bool, plan: dict, why: str, notes: dict | None = None) -> str:
    notes = notes or plan_notes("every scenario")
    carry = notes.get("volume_carry") or []
    map_how = (f"{why}; only the 8 h limit stops it; if wall-cut, {MAP_WALL_RULE}"
               if notes.get("map_night") else
               f"{why}; budget {MAP_BUDGET_S} s wall, gate waits included, then no map run starts ({CUT_MAP_BUDGET}); "
               f"the budget never stops a started run, so on a loaded night up to {MAP_BUDGET_S} s + 1 run moves from all to wall-cut carry")
    lines = [f"nightly plan {stamp} @ {sha}{' (smoke)' if smoke else ''}: "
             f"{sum(map(len, plan.values()))} runs, each `slop/run <scenario> <knobs>`; a FAIL in all/volume re-runs once"]
    for p, names in plan.items():
        how = {"all": notes["line"], "volume": f"{VOLUME_PER_NIGHT} scenarios declaring volume gates (dated rotation)"
               + (f" + {len(carry)} not OK last night: {', '.join(carry)}" if carry else ""),
               "map": map_how}[p] if not smoke else ("smoke set" if p != "map" else map_how)
        lines += [f"{p} ({len(names)}): {how}; effective knobs below"]
        if p == "all" and not smoke and notes.get("heavy"):
            lines.append(heavy_line(notes["heavy"]))
        lines += [f"  {n} {' '.join(effective_knobs(p, n)) or 'small, UI on'}"
                  + (f"  <- {'; '.join(notes['why'][n])}" if p == "all" and n in notes["why"] else "") for n in names]
    return "\n".join(lines) + "\n"
