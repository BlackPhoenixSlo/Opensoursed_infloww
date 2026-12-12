from __future__ import annotations

import json
import math
from pathlib import Path

KNOWN = Path(__file__).resolve().parent / "slow_chatter_known.json"
MULTI = "+multi-doc"
NONE_JUDGED = "(no budget judged)"
KNOBS = ("profile", "docs", "journey", "shell")
SHELLS = ("browser", "installed")
DOCS = (1, 3)
MAX_LOAD1 = 16.0
CEILING_X = 1.5
MIN_AVAIL_KB = 6 * 1024 * 1024
LOWMEM_MIN_AVAIL_KB = 12 * 1024 * 1024
SEED_MIN_HELD = 95

PROFILES: dict[str, dict] = {
    "slow-cpu": {"cpu": 6, "net": None, "loss": False},
    "slow-net": {"cpu": 1, "net": "jp-bad", "loss": False},
    "lossy-net": {"cpu": 1, "net": "jp-mobile", "loss": True},
    "slow-both": {"cpu": 6, "net": "jp-bad", "loss": False},
    "lowmem": {"cpu": 2, "net": None, "loss": False, "mem": {"max": "8G", "cpus": "0-7", "filler_mb": 4096}},
}
JOURNEYS = ("type", "send", "open", "filter", "panes", "freeze", "emoji", "inbox")

BUDGETS: dict[str, tuple[float | None, str]] = {
    "type.keystroke": (50, "keydown → next paint (second animation frame) p95, every char echoed"),
    "send.bubble": (100, "Send click → pending bubble painted and composer empty"),
    "send.post_start": (100, "Send click event → Resource Timing requestStart of the send POST"),
    "send.single": (1, "most bubbles for one message at any sample"),
    "send.delivered": (950, "Send click → delivered"),
    "open.paint": (200, "row click → selected row + chat header + held messages (skeleton only when nothing is held)"),
    "open.insights": (200, "row click → fan insights panel shows the fan's seeded total spend"),
    "filter.keep": (200, "filter click → open chat kept + held rows filtered, never the empty thread"),
    "inbox.grey": (3_500, "reload → inbox grey wait (fg ms); 0 when the inbox wait rows show no grey span"),
    "inbox.list_error": (0, "chat.list error rows with errName other over the throttled session"),
    "vault.open": (1_900, "Vault click → tiles"),
    "scripts.open": (500, "Scripts click → list"),
    "click.local": (200, "zero-network click → paint"),
    "type.max": (200, "worst keystroke → echo"),
    "emoji.open": (200, "picker click → picker painted"),
}


def label(profile: str, docs: int, hidden: int = 0) -> str:
    if docs == 1:
        return profile
    return f"{profile}{MULTI}" if hidden == docs - 1 else f"{profile}+{docs}-docs-{hidden}-hidden"


def flip_hidden(flips: list[dict]) -> int:
    return len({f["doc"] for f in flips if f["state"] == "hidden"})


def flip_ok(flips: list[dict], min_flips: int) -> tuple[bool, int]:
    doc2 = [f["state"] for f in flips if f["doc"] == 2]
    changes = sum(1 for a, b in zip(doc2, doc2[1:]) if a != b)
    rest = [f["state"] for f in flips if f["doc"] > 2]
    return changes >= min_flips and all(x == "hidden" for x in rest), changes


def parse_knobs(params: dict) -> dict:
    extra = sorted(set(params) - set(KNOBS))
    if extra:
        raise ValueError(f"unknown knob(s) {', '.join(extra)}; this scenario takes only {', '.join(KNOBS)}")
    profile = str(params.get("profile", "slow-cpu"))
    if profile not in PROFILES:
        raise ValueError(f"profile={profile}: one of {', '.join(PROFILES)}")
    docs = str(params.get("docs", "1"))
    if docs not in {str(d) for d in DOCS}:
        raise ValueError(f"docs={docs}: one of {', '.join(map(str, DOCS))}")
    journey = str(params.get("journey", "all"))
    if journey != "all" and journey not in JOURNEYS:
        raise ValueError(f"journey={journey}: one of all, {', '.join(JOURNEYS)}")
    shell = str(params.get("shell", "browser"))
    if shell not in SHELLS:
        raise ValueError(f"shell={shell}: one of {', '.join(SHELLS)}")
    return {"profile": profile, "docs": int(docs), "journey": journey, "shell": shell}


def min_avail_kb(profile: str) -> int:
    return LOWMEM_MIN_AVAIL_KB if "mem" in PROFILES[profile] else MIN_AVAIL_KB


def held(loadavg: str, meminfo: str, min_kb: int = MIN_AVAIL_KB) -> str | None:
    load1 = float(loadavg.split()[0])
    avail = next(int(line.split()[1]) for line in meminfo.splitlines() if line.startswith("MemAvailable:"))
    if load1 > MAX_LOAD1 or avail < min_kb:
        return f"held: {loadavg.strip()} MemAvailable: {avail} kB"
    return None


def seed_ok(held_chats: int, visited: int, total: int) -> bool:
    need = math.ceil(SEED_MIN_HELD * total / 100)
    return visited >= need and held_chats >= need


def loss_ok(stats: dict | None) -> bool:
    s = stats or {}
    return (s.get("requests") or 0) > 0 and (s.get("aborted") or 0) > 0


def worst(samples: list[dict], key: str, n: int) -> float | None:
    vals = [s.get(key) for s in samples]
    if not n or len(vals) < n or any(v is None for v in vals):
        return None
    return max(vals)


def keystroke_p95(echo: list[float], chars: int) -> float | None:
    return p95(echo) if chars and len(echo) == chars else None


def inbox_results(after: list[dict], session: list[dict]) -> tuple[float | None, int | None]:
    waits = [r for r in after if r["kind"].startswith("wait.inbox.")]
    grey = [r for r in waits if r["kind"] == "wait.inbox.grey"]
    done = [r["fg_ms"] for r in grey if r["phase"] == "done"]
    opened = sum(1 for r in grey if r["phase"] == "start")
    measured = any(r["phase"] == "start" for r in waits) and opened <= len(done) and None not in done
    lists = [r for r in session if r["kind"] == "chat.list"]
    errors = sum(1 for r in lists if r["phase"] == "error" and (r["meta"] or {}).get("errName") == "other")
    return ((max(done) if done else 0) if measured else None), (errors if lists else None)


def labels() -> set[str]:
    return {label(p, d, h) for p in PROFILES for d in DOCS for h in range(d)}


def ceiling(measured_ms: float) -> int:
    return math.ceil(CEILING_X * measured_ms / 10) * 10


def load_hold(at_throttle: list[str], at_end: list[str]) -> str | None:
    t, e = at_throttle[0], at_end[0]
    return f"held: load {t} {e}" if max(float(t), float(e)) > MAX_LOAD1 else None


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def load_known(path: Path = KNOWN) -> list[dict]:
    rows = json.loads(path.read_text())
    if not isinstance(rows, list):
        raise ValueError(f"{path}: not a JSON array")
    seen = set()
    for r in rows:
        if r.get("budget") not in BUDGETS:
            raise ValueError(f"{path}: unknown budget id {r.get('budget')!r}")
        if r.get("profile") != "*" and r.get("profile") not in labels():
            raise ValueError(f"{path}: unknown profile {r.get('profile')!r}")
        if not isinstance(r.get("reason"), str) or not r["reason"].strip():
            raise ValueError(f"{path}: {r['budget']}/{r['profile']} has no reason")
        m, cap, limit = r.get("measured_ms"), r.get("max_ms"), BUDGETS[r["budget"]][0]
        if not (_num(m) and _num(cap) and limit is not None and limit < m <= cap):
            raise ValueError(f"{path}: {r['budget']}/{r['profile']} needs measured_ms > budget {limit} "
                             f"and max_ms >= measured_ms")
        if (r["budget"], r["profile"]) in seen:
            raise ValueError(f"{path}: two entries for {r['budget']}/{r['profile']}")
        seen.add((r["budget"], r["profile"]))
    return rows


def p95(xs: list[float]) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[max(0, math.ceil(0.95 * len(xs)) - 1)]


def within(budget: str, value: float | None) -> bool:
    limit = BUDGETS[budget][0]
    return value is not None and limit is not None and value <= limit


def judge(results: dict[str, float | None], known: list[dict], run_label: str) -> dict:
    listed = {r["budget"]: r for r in known if r["profile"] in (run_label, "*")}
    out: dict = {"fail": [], "known": [], "pass": [], "listed_passed": []}
    if not results:
        out["fail"].append({"budget": NONE_JUDGED, "value": None, "limit": None})
    for b, v in results.items():
        if b not in BUDGETS:
            raise ValueError(f"unknown budget id {b!r}")
        ok = within(b, v)
        if ok:
            out["pass"].append(b)
            if b in listed:
                out["listed_passed"].append(b)
        elif b in listed and v is not None and v <= listed[b]["max_ms"]:
            out["known"].append({"budget": b, "value": v, "reason": listed[b]["reason"],
                                 "max_ms": listed[b]["max_ms"]})
        else:
            miss = {"budget": b, "value": v, "limit": BUDGETS[b][0]}
            if b in listed and v is not None:
                miss["max_ms"] = listed[b]["max_ms"]
            out["fail"].append(miss)
    return out


def budget_line(b: str, v: float | None, verdict: dict, run_label: str) -> str:
    limit, desc = BUDGETS[b]
    hit = next((x for x in verdict["known"] if x["budget"] == b), None)
    if hit:
        return f"{b} (known) measured {v}, budget {limit}, ceiling {hit['max_ms']} ({run_label}): {hit['reason']}"
    miss = next((x for x in verdict["fail"] if x["budget"] == b), {})
    over = f", over ceiling {miss['max_ms']}" if "max_ms" in miss else ""
    return f"{b}: {desc}: measured {v}, budget {limit}{over} ({run_label})"
