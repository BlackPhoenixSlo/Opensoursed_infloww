from __future__ import annotations

import math
import re
import statistics
from collections.abc import Iterable

LOADING_MS = 300
USABLE_SLACK_MS = 1_200
ROW_TOL = 0.2
ROW_TOL_FLOOR_MS = 150
BASELINES = 3
THREAD_PATH = re.compile(r"/api2/v2/chats/(\d+)/messages")
OF_MSG_BASE = 8_000_000


def budget(seen: dict, hold_ms: int) -> tuple[bool, dict]:
    loading, usable = seen.get("loading_ms"), seen.get("usable_ms")
    first = min((v for v in (loading, usable) if v is not None), default=None)
    limit = hold_ms + USABLE_SLACK_MS
    ok = first is not None and usable is not None and first <= LOADING_MS and usable <= limit
    return ok, {"first_feedback_ms": first, "usable_ms": usable, "loading_budget_ms": LOADING_MS,
                "usable_budget_ms": limit}


def discriminates(baselines: list[dict], held: dict, held_reads: int | None) -> tuple[bool, dict]:
    clean = [budget(b, 0)[0] for b in baselines]
    held_clean = budget(held, 0)[0]
    ok = len(baselines) >= BASELINES and all(clean) and not held_clean and (held_reads or 0) >= 1
    return ok, {"baselines_green": clean, "held_vs_clean_budget": held_clean, "held_reads": held_reads}


def held_reads(calls: list[dict], *, route: str, usable_id: int | None, hold_ms: int) -> int:
    if usable_id is None:
        return 0
    fan_tail = usable_id - OF_MSG_BASE
    return sum(1 for c in calls if c["route"] == route and (m := THREAD_PATH.fullmatch(c["path"]))
               and int(m.group(1)) % 1_000_000 == fan_tail and c["t0"] is not None
               and c["t"] - c["t0"] >= hold_ms / 1000)


def row_match(rows: list[dict], *, click_ops: list[str], chatter_id, account_id: str, seen_ms: float | None,
              click_ms: float | None) -> tuple[bool, dict]:
    def out(ok: bool, why: str | None = None, **detail) -> tuple[bool, dict]:
        return ok, {**({"why": why} if why else {}), **detail}

    if seen_ms is None or click_ms is None:
        return out(False, "no open seen")
    if len(click_ops) != 1:
        return out(False, "click ops", click_ops=len(click_ops))
    got = [r for r in rows if r["kind"] == "chat.open" and r["op_id"] == click_ops[0]]
    starts = [r for r in got if r["phase"] == "start"]
    if not starts:
        return out(False, "missing")
    if any(r["client_ts_ms"] < math.floor(click_ms) for r in starts):
        return out(False, "before click")
    if any(str(r["chatter_id"]) != str(chatter_id) for r in got):
        return out(False, "foreign chatter", chatters=sorted({str(r["chatter_id"]) for r in got}))
    if any(r["account_id"] != account_id for r in got):
        return out(False, "creator", creators=sorted({str(r["account_id"]) for r in got}))
    ends = [r for r in got if r["phase"] in ("done", "error")]
    meta = ends[0]["meta"] or {} if len(ends) == 1 else {}
    if len(ends) != 1 or ends[0]["phase"] != "done" or meta.get("empty"):
        return out(False, "terminal", phases=[r["phase"] for r in got], meta=meta)
    fg = meta.get("fgMs")
    tol = max(ROW_TOL * seen_ms, ROW_TOL_FLOOR_MS)
    if not isinstance(fg, (int, float)) or abs(fg - seen_ms) > tol:
        return out(False, "late", fg_ms=fg, seen_ms=seen_ms, tol_ms=tol)
    return out(True, fg_ms=fg, seen_ms=seen_ms, tol_ms=tol)


def required_missing(checks: list[dict], required: Iterable[str]) -> list[str]:
    ran = {c["name"] for c in checks if c["ok"] is not None}
    return [n for n in required if n not in ran]


def median_diff(on: list[float], off: list[float]) -> float | None:
    if not on or not off:
        return None
    return statistics.median(on) - statistics.median(off)
