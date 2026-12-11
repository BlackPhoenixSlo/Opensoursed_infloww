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


def _out(ok: bool, why: str | None = None, **detail) -> tuple[bool, dict]:
    return ok, {**({"why": why} if why else {}), **detail}


ERR_NAME = "errName"
_ID = re.compile(r"\d{1,20}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_RID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_JSFILE = re.compile(r"[A-Za-z0-9_.$-]+\.(?:js|mjs|cjs)")
_FNNAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,63}")


def allowed_keys(registry: dict) -> dict[str, dict]:
    glob = dict(registry.get("global") or {})
    err = list(registry.get("errName") or ())
    routes = list(registry.get("routes") or ())
    return {k: {**{n: routes if t == "route" else t for n, t in v.items()}, **glob, ERR_NAME: err}
            for k, v in registry["kinds"].items()}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _valid(spec, v) -> bool:
    if isinstance(spec, list):
        return isinstance(v, str) and v in spec
    return {"num": _num(v), "int": isinstance(v, int) and not isinstance(v, bool), "bool": isinstance(v, bool),
            "account": isinstance(v, str) and bool(_ID.fullmatch(v)),
            "uuid": isinstance(v, str) and bool(_UUID.fullmatch(v)),
            "rid": isinstance(v, str) and bool(_RID.fullmatch(v)),
            "jsfile": isinstance(v, str) and len(v) <= 64 and bool(_JSFILE.fullmatch(v)),
            "fnname": isinstance(v, str) and bool(_FNNAME.fullmatch(v))}.get(spec, False)


def _clean(r: dict, allow: dict[str, dict]) -> bool:
    spec = allow.get(r["kind"], {})
    return all(k in spec and (k != ERR_NAME or r["phase"] == "error") and _valid(spec[k], v)
               for k, v in (r.get("meta") or {}).items())


def _identity(got: list[dict], chatter_id, account_id: str,
              allow: dict[str, dict] | None = None) -> tuple[bool, dict] | None:
    if bad := sum(1 for r in got if str(r["chatter_id"]) != str(chatter_id)):
        return _out(False, "foreign chatter", rows=bad)
    if bad := sum(1 for r in got if r["account_id"] != account_id):
        return _out(False, "creator", rows=bad)
    if allow is not None and (bad := sum(1 for r in got if not _clean(r, allow))):
        return _out(False, "allowlist", rows=bad)
    return None


def _n(v):
    return v if _num(v) else None


def _fg(r: dict):
    v = r.get("fg_ms")
    return v if v is not None else (r.get("meta") or {}).get("fgMs")


def _tol(seen_ms: float) -> float:
    return max(ROW_TOL * seen_ms, ROW_TOL_FLOOR_MS)


def _op_rows(rows: list[dict], *, ops: list[str], kind: str, chatter_id, account_id: str,
             allow: dict[str, dict] | None = None, ops_why: str = "ops", start: str | None = None,
             click_ms: float | None = None, no_start: str = "missing", twice: bool = False):
    if len(ops) != 1:
        return _out(False, ops_why, ops=len(ops)), None
    got = [r for r in rows if r["kind"] == kind and r["op_id"] == ops[0]]
    if not got:
        return _out(False, "missing"), None
    if bad := _identity(got, chatter_id, account_id, allow):
        return bad, None
    if twice and _twice(got):
        return _out(False, "stored twice", phases=[r["phase"] for r in got]), None
    if start is None:
        return None, (got, None)
    starts = [r for r in got if r["phase"] == start]
    if not starts:
        return _out(False, no_start), None
    if any(r["client_ts_ms"] < math.floor(click_ms) for r in starts):
        return _out(False, "before click"), None
    return None, (got, starts[0])


def row_match(rows: list[dict], *, click_ops: list[str], chatter_id, account_id: str, seen_ms: float | None,
              click_ms: float | None, kind: str = "chat.open",
              allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    if seen_ms is None or click_ms is None:
        return _out(False, "no open seen")
    bad, hit = _op_rows(rows, ops=click_ops, kind=kind, chatter_id=chatter_id, account_id=account_id, allow=allow,
                        ops_why="click ops", start="start", click_ms=click_ms)
    if bad:
        return bad
    got = hit[0]
    ends = [r for r in got if r["phase"] in ("done", "error")]
    meta = ends[0]["meta"] or {} if len(ends) == 1 else {}
    if len(ends) != 1 or ends[0]["phase"] != "done" or meta.get("empty"):
        return _out(False, "terminal", phases=[r["phase"] for r in got], empty=meta.get("empty") is True)
    fg, tol = _n(meta.get("fgMs")), _tol(seen_ms)
    if fg is None or abs(fg - seen_ms) > tol:
        return _out(False, "late", fg_ms=fg, seen_ms=seen_ms, tol_ms=tol)
    return _out(True, fg_ms=fg, seen_ms=seen_ms, tol_ms=tol)


def outage_row(rows: list[dict], *, op_id: str, chatter_id, account_id: str,
               doc_id: str | None = None, kind: str = "chat.open") -> tuple[bool, dict]:
    got = [r for r in rows if r["kind"] == kind and r["op_id"] == op_id]
    if not got:
        return _out(False, "missing")
    if bad := _identity(got, chatter_id, account_id):
        return bad
    phases = [r["phase"] for r in got]
    ends = [r for r in got if r["phase"] in ("done", "error")]
    if phases.count("start") > 1 or phases.count("waiting") > 1 or len(ends) > 1:
        return _out(False, "stored twice", phases=phases)
    if "start" not in phases:
        return _out(False, "no start", phases=phases)
    if not ends:
        return _out(False, "no end", phases=phases)
    end = ends[0]
    start = next(r for r in got if r["phase"] == "start")
    if doc_id is not None and end.get("doc_id") != doc_id:
        return _out(False, "other document", phases=phases)
    if start.get("doc_id") is None or start.get("doc_id") != end.get("doc_id"):
        return _out(False, "split wait", phases=phases)
    seqs, ts = (start.get("seq"), end.get("seq")), (start.get("client_ts_ms"), end.get("client_ts_ms"))
    if None in seqs or None in ts or seqs[1] <= seqs[0] or ts[1] < ts[0]:
        return _out(False, "order", phases=phases)
    ms = _fg(end)
    if not isinstance(ms, (int, float)):
        return _out(False, "no fgMs", phases=phases)
    if ms <= 0:
        return _out(False, "no wait", phases=phases)
    return _out(True, end=end["phase"], fg_ms=ms, phases=phases)


def warm_open(rows: list[dict], *, click_ops: list[str], warm_ops: list[str], chatter_id, account_id: str,
              seen_ms: float | None, click_ms: float | None,
              allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    ok, detail = row_match(rows, click_ops=click_ops, chatter_id=chatter_id, account_id=account_id, seen_ms=seen_ms,
                           click_ms=click_ms, allow=allow)
    if not ok:
        return ok, detail
    meta = next(r["meta"] or {} for r in rows if r["op_id"] == click_ops[0] and r["phase"] == "done")
    warm = {"warm": meta.get("warm") if meta.get("warm") in ("hit", "miss", "partial") else None,
            "warmedBy": meta.get("warmedBy") if meta.get("warmedBy") in ("hover", "prefetch", "none") else None}
    if warm != {"warm": "hit", "warmedBy": "hover"}:
        return _out(False, "cold", **warm)
    got = [r for r in rows if r["kind"] == "chat.warm" and r["op_id"] in warm_ops]
    if bad := _identity(got, chatter_id, account_id, allow):
        return bad
    if not any((r["meta"] or {}).get("trigger") == "hover" for r in got):
        return _out(False, "no hover warm", warm_rows=len(got))
    return _out(True, **detail, **warm)


def dm_match(rows: list[dict], *, ops: list[str], kind: str, chatter_id, account_id: str, frame_ms: float | None,
             seen_ms: float | None, allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    if frame_ms is None:
        return _out(False, "no frame")
    if seen_ms is None:
        return _out(False, "not painted")
    bad, hit = _op_rows(rows, ops=ops, kind=kind, chatter_id=chatter_id, account_id=account_id, allow=allow)
    if bad:
        return bad
    got = hit[0]
    if len(got) != 1 or got[0]["phase"] != "done":
        return _out(False, "terminal", phases=[r["phase"] for r in got])
    meta = got[0]["meta"] or {}
    if meta.get("outcome") != "usable":
        return _out(False, "outcome", outcome=meta.get("outcome") if meta.get("outcome") == "na" else None)
    tol = _tol(seen_ms)
    ts = got[0]["client_ts_ms"]
    if ts is None or abs(ts - frame_ms) > tol:
        return _out(False, "frame time", ts_off_ms=None if ts is None else round(ts - frame_ms, 1), tol_ms=tol)
    paint = _n(meta.get("paintMs"))
    if paint is None or abs(paint - seen_ms) > tol:
        return _out(False, "late", paint_ms=paint, seen_ms=seen_ms, tol_ms=tol)
    return _out(True, paint_ms=paint, seen_ms=seen_ms, tol_ms=tol, excess_ms=_n(meta.get("excessMs")))


def superseded(rows: list[dict], *, op: str, chatter_id, account_id: str,
               allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    got = [r for r in rows if r["kind"] == "model.switch" and r["op_id"] == op]
    if not got:
        return _out(False, "missing")
    if bad := _identity(got, chatter_id, account_id, allow):
        return bad
    phases = [r["phase"] for r in got]
    if "done" in phases:
        return _out(False, "finished", phases=phases)
    if "error" not in phases:
        return _out(False, "no end", phases=phases)
    if any((r["meta"] or {}).get(ERR_NAME) != "aborted" for r in got if r["phase"] == "error"):
        return _out(False, "not aborted", phases=phases)
    return _out(True, phases=phases)


def stream_drop(*, cut_ms: float, lift_ms: float, opens: list[float], errors: list[float], sent_ms: float | None,
                painted_ms: float | None, slack_ms: float = 800) -> tuple[bool, dict]:
    if not any(cut_ms <= e <= lift_ms for e in errors):
        return _out(False, "no drop")
    if any(cut_ms < o < lift_ms for o in opens):
        return _out(False, "not blocked")
    back = min((o for o in opens if o >= lift_ms), default=None)
    if back is None:
        return _out(False, "no reconnect")
    if sent_ms is None or not cut_ms <= sent_ms <= lift_ms:
        return _out(False, "not sent while down")
    if painted_ms is None or painted_ms < sent_ms:
        return _out(False, "not painted")
    if painted_ms < back:
        return _out(False, "painted before reconnect", early_ms=round(back - painted_ms, 1))
    return _out(True, reconnect_ms=round(back - lift_ms, 1), paint_after_reconnect_ms=round(painted_ms - back, 1),
                budget_ok=painted_ms <= back + slack_ms)


def flips(base: list[float | None], red: float | None, limit: float, consumed: int | None) -> tuple[bool, dict]:
    green = [b is not None and b <= limit for b in base]
    red_over = red is None or red > limit
    ok = len(base) >= BASELINES and all(green) and red_over and (consumed or 0) >= 1
    return ok, {"baselines_green": green, "red_ms": red, "red_over_limit": red_over, "consumed": consumed,
                "limit_ms": limit}


def required_missing(checks: list[dict], required: Iterable[str]) -> list[str]:
    ran = {c["name"] for c in checks if c["ok"] is not None}
    return [n for n in required if n not in ran]


def median_diff(on: list[float | None], off: list[float | None], n: int | None = None) -> float | None:
    if not on or not off or None in on or None in off or (n is not None and (len(on) != n or len(off) != n)):
        return None
    return statistics.median(on) - statistics.median(off)


RECOVERY = "update.recovery"
BLOCKED = ("wait.send.blocked", "wait.script.blocked")
KEPT = {"draft_kept": "draftKept", "attach_kept": "attachKept", "script_place_kept": "scriptPlaceKept"}
UNCONFIRMED = ("updating", "transport")
OUTCOMES = ("cancelled", "upload_failed", "rejected", "transport", "updating")
ENDS = ("done", "error")
BANNER_GONE_S, BLOCKED_MS, BLOCKED_TOL_MS = 10.0, 300_000, 2_000


def _twice(got: list[dict]) -> bool:
    keys = [(r["op_id"], r["phase"]) for r in got]
    return len(keys) != len(set(keys))


def _update_refusal(r: dict) -> bool:
    return r["kind"] == "wait.script.blocked" or (r["meta"] or {}).get("reason") == "updating"


def _bool(v):
    return v if isinstance(v, bool) else None


def recovery_match(rows: list[dict], *, chatter_id, account_id: str, screen: dict) -> tuple[bool, dict]:
    got = [r for r in rows if r["kind"] == RECOVERY]
    blocked = [r for r in rows if r["kind"] in BLOCKED]
    if not got:
        return _out(False, "missing")
    if bad := _identity(got + blocked, chatter_id, account_id):
        return bad
    if len(got) > 1 or _twice(blocked):
        return _out(False, "stored twice", rows=len(got))
    meta = got[0]["meta"] or {}
    for k, m in KEPT.items():
        if k in screen and meta.get(m) is not screen[k]:
            return _out(False, m, stored=_bool(meta.get(m)), screen=screen[k])
    refusals = sum(1 for r in blocked if _update_refusal(r))
    if meta.get("sendsRefused") != screen["refused"] or refusals != screen["refused"]:
        return _out(False, "refused", stored=_n(meta.get("sendsRefused")), blocked_rows=refusals,
                    screen=screen["refused"])
    return _out(True, blocked_ms=_n(meta.get("blockedMs")), refused=refusals,
                **{m: _bool(meta.get(m)) for m in KEPT.values()})


def _outcome(r: dict):
    v = (r["meta"] or {}).get("outcome")
    return v if v in OUTCOMES else None


def _confirmed(r: dict) -> bool:
    return r["phase"] == "done" and (r["meta"] or {}).get("confirmed") is True


def send_unconfirmed(rows: list[dict], *, chatter_id, account_id: str, screen: dict) -> tuple[bool, dict]:
    # Second op = the chatter's resend while down: BubbleMeta shows no Retry on an unconfirmed bubble.
    sends = [r for r in rows if r["kind"] == "chat.send"]
    if bad := _identity(sends, chatter_id, account_id):
        return bad
    if _twice(sends):
        return _out(False, "stored twice")
    if retried := sum(1 for r in sends if r["phase"] == "requested" and (r["meta"] or {}).get("retry")):
        return _out(False, "retry op", retries=retried)
    ops = [r["op_id"] for r in sends if r["phase"] == "requested"]
    if len(ops) != 2:
        return _out(False, "send ops", ops=len(ops))
    ends = [[r for r in sends if r["op_id"] == op and r["phase"] in ENDS] for op in ops]
    if any(len(e) > 1 for e in ends):
        return _out(False, "both ends")
    if not all(ends):
        return _out(False, "no end", send=[bool(e) for e in ends].index(False))
    first, again = ends[0][0], ends[1][0]
    confirmed = _confirmed(first)
    if confirmed:
        if screen["unconfirmed"]:
            return _out(False, "confirmed", confirmed=True)
    elif first["phase"] != "done" or _outcome(first) not in UNCONFIRMED:
        return _out(False, "outcome", outcome=_outcome(first))
    elif not screen["unconfirmed"]:
        return _out(False, "unconfirmed", outcome=_outcome(first))
    refused = not _confirmed(again) and _outcome(again) == "updating"
    if refused != screen["retry_refused"]:
        return _out(False, "retry refused" if refused else "retry sent", resend=again["phase"],
                    outcome=_outcome(again))
    return _out(True, outcome=None if confirmed else _outcome(first), confirmed=confirmed, resend=_outcome(again))


def blocked_match(rows: list[dict], *, chatter_id, account_id: str, harness_ms: float | None) -> tuple[bool, dict]:
    got = [r for r in rows if r["kind"] == RECOVERY]
    waits = [r for r in rows if r["kind"] == "wait.send.blocked"]
    if bad := _identity(got + waits, chatter_id, account_id):
        return bad
    if len(got) != 1 or len(waits) != 1:
        return _out(False, "rows", recovery=len(got), waits=len(waits))
    if not _num(harness_ms):
        return _out(False, "no harness")
    tol = max(BLOCKED_TOL_MS, ROW_TOL * harness_ms)
    stored, fg = _n((got[0]["meta"] or {}).get("blockedMs")), _n(_fg(waits[0]))
    seen = {"blocked_ms": stored, "fg_ms": fg, "harness_ms": harness_ms, "tol_ms": round(tol)}
    if stored is None or abs(stored - harness_ms) > tol:
        return _out(False, "blockedMs", **seen)
    if fg is None or abs(fg - harness_ms) > tol:
        return _out(False, "fgMs", **seen)
    return _out(True, **seen)


def update_budget(*, banner_up_s: float | None, banner_gone_s: float | None, blocked_ms: float | None, refused: bool,
                  of_posts: int) -> tuple[bool, dict]:
    ok = (banner_up_s is not None and refused and banner_gone_s is not None and banner_gone_s <= BANNER_GONE_S
          and blocked_ms is not None and blocked_ms <= BLOCKED_MS and of_posts == 1)
    return ok, {"banner_up_s": banner_up_s, "banner_gone_s": banner_gone_s, "banner_budget_s": BANNER_GONE_S,
                "refused": refused, "blocked_ms": blocked_ms, "blocked_budget_ms": BLOCKED_MS, "of_posts": of_posts}


SEND_ROUTE = "POST /api2/v2/chats/{id}/messages"


def one_post(calls: list[dict], *, fan: int, account: str) -> tuple[bool, dict]:
    n = sum(1 for c in calls if c["route"] == SEND_ROUTE and c["path"] == f"/api2/v2/chats/{fan}/messages"
            and c["account"] == account)
    if n != 1:
        return _out(False, "no post" if n == 0 else "posts", of_posts=n)
    return _out(True, of_posts=n)


def lost_ack_once(run: dict) -> tuple[bool, dict]:
    post = run.get("post") or (False, {"why": "no run"})
    nc, ok = run.get("unconfirmed_ms"), run.get("confirmed_ms")
    detail = {"of_posts": post[1].get("of_posts"), "dropped": run.get("dropped"), "unconfirmed_ms": nc,
              "confirmed_ms": ok}
    if not run.get("dropped"):
        return _out(False, "no drop", **detail)
    if nc is None:
        return _out(False, "not unconfirmed", **detail)
    if ok is not None and ok < nc:
        return _out(False, "confirmed first", **detail)
    if not post[0]:
        return _out(False, post[1].get("why"), **detail)
    return _out(True, **detail)


def _seen(click_ms: float | None, seen_ms: float | None) -> tuple[bool, dict] | None:
    if click_ms is None:
        return _out(False, "no click")
    if seen_ms is None:
        return _out(False, "not seen")
    return None


def _requested(rows: list[dict], *, ops: list[str], kind: str, chatter_id, account_id: str, click_ms: float | None,
               seen_ms: float | None, allow: dict[str, dict] | None, ops_why: str):
    if bad := _seen(click_ms, seen_ms):
        return bad, None
    return _op_rows(rows, ops=ops, kind=kind, chatter_id=chatter_id, account_id=account_id, allow=allow,
                    ops_why=ops_why, start="requested", click_ms=click_ms, no_start="no request", twice=True)


def send_match(rows: list[dict], *, ops: list[str], chatter_id, account_id: str, click_ms: float | None,
               seen_ms: float | None, confirmed: bool = True, media: bool | None = None,
               allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    bad, hit = _requested(rows, ops=ops, kind="chat.send", chatter_id=chatter_id, account_id=account_id,
                          click_ms=click_ms, seen_ms=seen_ms, allow=allow, ops_why="send ops")
    if bad:
        return bad
    got, req = hit
    if (req["meta"] or {}).get("retry"):
        return _out(False, "retry op")
    ends = [r for r in got if r["phase"] in ENDS]
    if len(ends) != 1:
        return _out(False, "terminal", phases=[r["phase"] for r in got])
    end = ends[0]
    meta = end["meta"] or {}
    if end["phase"] == "error":
        return _out(False, "refused", outcome=_outcome(end))
    flag = meta.get("confirmed")
    if confirmed and flag is not True:
        return _out(False, "not confirmed", outcome=_outcome(end))
    if not confirmed and flag is not False:
        return _out(False, "confirmed" if flag is True else "no confirmed flag", outcome=_outcome(end))
    if media is not None and meta.get("hasMedia") is not media:
        return _out(False, "media", has_media=_bool(meta.get("hasMedia")))
    total, tol = _n(meta.get("totalMs")), _tol(seen_ms)
    if total is None or abs(total - seen_ms) > tol:
        return _out(False, "late", total_ms=total, seen_ms=seen_ms, tol_ms=tol)
    return _out(True, total_ms=total, seen_ms=seen_ms, tol_ms=tol, outcome=_outcome(end))


def span_match(rows: list[dict], *, ops: list[str], kind: str, chatter_id, account_id: str, seen_ms: float | None,
               click_ms: float | None, allow: dict[str, dict] | None = None) -> tuple[bool, dict]:
    bad, hit = _requested(rows, ops=ops, kind=kind, chatter_id=chatter_id, account_id=account_id, click_ms=click_ms,
                          seen_ms=seen_ms, allow=allow, ops_why="ops")
    if bad:
        return bad
    got, req = hit
    ends = [r for r in got if r["phase"] in ("painted", "error")]
    if len(ends) != 1 or ends[0]["phase"] != "painted":
        return _out(False, "terminal", phases=[r["phase"] for r in got])
    if (ends[0]["meta"] or {}).get("hadError") is True:
        return _out(False, "had error")
    span, tol = ends[0]["client_ts_ms"] - req["client_ts_ms"], _tol(seen_ms)
    if abs(span - seen_ms) > tol:
        return _out(False, "late", span_ms=span, seen_ms=seen_ms, tol_ms=tol)
    return _out(True, span_ms=span, seen_ms=seen_ms, tol_ms=tol)


def open_settled(rows: list[dict], *, click_ops: list[str], chatter_id, account_id: str,
                 screen: dict) -> tuple[bool, dict]:
    if screen["spinner"]:
        return _out(False, "spinner")
    if not (screen["thread"] or screen["named_error"]):
        return _out(False, "blank")
    bad, hit = _op_rows(rows, ops=click_ops, kind="chat.open", chatter_id=chatter_id, account_id=account_id,
                        ops_why="click ops")
    if bad:
        return bad
    got = hit[0]
    ends = [r for r in got if r["phase"] in ENDS]
    if len(ends) != 1:
        return _out(False, "terminal", phases=[r["phase"] for r in got])
    meta = ends[0]["meta"] or {}
    err = meta.get(ERR_NAME)
    return _out(True, end=ends[0]["phase"], err_name=err if isinstance(err, str) and _RID.fullmatch(err) else None,
                fg_ms=_n(_fg(ends[0])), **screen)
