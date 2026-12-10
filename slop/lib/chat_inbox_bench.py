from __future__ import annotations

from statistics import median
from urllib.parse import parse_qs

PEEK_ID = "9223372036854775807"
THREAD_ROUTE = "GET /api2/v2/chats/{id}/messages"
COLD_KEYS = ("inbox_paint_ms", "chat_paint_ms")


def _fan(path: str) -> int | None:
    parts = path.rstrip("/").split("/")
    return int(parts[-2]) if len(parts) >= 2 and parts[-2].isdigit() else None


def nonpeek_heads(calls: list[dict], clicks: dict[tuple[str, int], float],
                  cursors: frozenset[int] | set[int] = frozenset()) -> list[dict]:
    """Thread GETs that could mark read: no `id`, or an `id` that is neither the peek id nor a real message id
    (an older-page cursor). A Fan's own GETs are exempt only from the moment the bench clicked it."""
    out = []
    for c in calls:
        if c["route"] != THREAD_ROUTE:
            continue
        ids = parse_qs(c.get("query") or "").get("id") or []
        if ids and all(i == PEEK_ID or (i.isdigit() and int(i) in cursors) for i in ids):
            continue
        fan = _fan(c["path"])
        at = clicks.get((str(c["account"]), fan))
        if at is not None and (c.get("t0") or c["t"]) >= at:
            continue
        out.append({"account": c["account"], "fan": fan, "query": c.get("query"), "t0": c.get("t0")})
    return out


def count_429(calls: list[dict]) -> int:
    return sum(1 for c in calls if c["status"] == 429)


def of_calls(calls: list[dict], t0: float, t1: float) -> int:
    return sum(1 for c in calls if t0 <= (c.get("t0") or c["t"]) < t1)


def overlaps(start: float, end: float, bg: list[dict], account: str | None = None) -> bool:
    return any(x["start"] < end and (x["end"] is None or x["end"] > start)
               and (account is None or x.get("account") == account) for x in bg)


def queue_ms(sends: list[dict], arrivals: list[tuple[str, float]]) -> list[float | None]:
    out = []
    for s in sends:
        t = next((at for text, at in arrivals if s["marker"] in text), None)
        out.append(None if t is None else round((t - s["start"]) * 1000))
    return out


def too_soon(calls: list[dict], route: str) -> list[dict]:
    out, last = [], {}
    for c in sorted((c for c in calls if c["route"] == route), key=lambda c: c.get("t0") or c["t"]):
        t = c.get("t0") or c["t"]
        prev = last.get(c["account"])
        if c["status"] == 429:
            out.append({"account": c["account"], "fan": _fan(c["path"]), "query": c.get("query"),
                        "prev": prev and {"fan": _fan(prev["path"]), "query": prev.get("query"),
                                          "dt_ms": round((t - (prev.get("t0") or prev["t"])) * 1000)}})
        last[c["account"]] = c
    return out


def sent_ok(send: dict) -> bool:
    return 0 < send["status"] < 300


def send_verdict(burst_ms: list[float], quiet_ms: list[float], quiet_overlapped: int, *, tol: float = 0.10,
                 min_n: int = 10) -> tuple[bool, dict]:
    mb = median(burst_ms) if burst_ms else None
    mq = median(quiet_ms) if quiet_ms else None
    d = {"burst_median_ms": mb, "quiet_median_ms": mq, "n_burst": len(burst_ms), "n_quiet": len(quiet_ms),
         "quiet_overlapped": quiet_overlapped, "tol": tol}
    if quiet_overlapped:
        return False, {**d, "why": "a quiet send overlapped a background read"}
    if len(burst_ms) < min_n or len(quiet_ms) < min_n or not mq:
        return False, {**d, "why": f"fewer than {min_n} sends in a sample"}
    d["delta"] = round((mb - mq) / mq, 3)
    return abs(mb - mq) <= tol * mq, d


def queued_sends(burst_queue_ms: list[float | None], quiet_queue_ms: list[float], *, slack_ms: float) -> list[int]:
    if not quiet_queue_ms:
        return list(range(len(burst_queue_ms)))
    ref = median(quiet_queue_ms)
    return [i for i, q in enumerate(burst_queue_ms) if q is None or q - ref > slack_ms]


def cold_verdict(cur: dict, baselines: list[dict], *, floor_ms: float, rel: float = 0.25) -> tuple[bool | None, dict]:
    d: dict = {"current": {k: cur.get(k) for k in COLD_KEYS}, "mode": "compare" if baselines else "capture_only"}
    if any(cur.get(k) is None for k in COLD_KEYS):
        return False, {**d, "why": "a cold paint was not measured"}
    if not baselines:
        return None, {**d, "why": "no baseline: numbers captured, not a verdict"}
    if len(baselines) != 2:
        return False, {**d, "why": f"baseline needs exactly 2 main runs, got {len(baselines)}"}
    ok = True
    for k in COLD_KEYS:
        base = [b.get(k) for b in baselines]
        if None in base:
            return False, {**d, "why": f"baseline has no {k}"}
        tol = max(max(base) - min(base), min(floor_ms, rel * median(base)))
        lim = median(base) + tol
        d[k] = {"base": base, "tol_ms": tol, "limit_ms": lim}
        ok = ok and cur[k] <= lim
    return ok, d


def page2_new(handles: list[str], page1: set[str], skip: set[str]) -> list[str]:
    return [h for h in handles if h not in page1 and h not in skip]


def unmeasured(named: list[tuple[str, float | None]]) -> list[str]:
    return [k for k, v in named if v is None or v < 0]
