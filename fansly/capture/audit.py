from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import sites
from policy import DECISIONS, SAFE_METHODS, own_profile_row, own_thread_row, read_post_listed, session_refusal, waf_allowed
from store import proved_creator, read_json, session_accounts


@dataclass
class AuditResult:
    passed: bool
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "failures": self.failures,
                "warnings": self.warnings, "counts": self.counts}


def read_records(path: Path) -> tuple[list[dict], int]:
    out, bad = [], 0
    if path.exists():
        for ln in path.read_text().split("\n"):
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except ValueError:
                rec = None
            if isinstance(rec, dict):
                out.append(rec)
            else:
                bad += 1
    return out, bad


def read_jsonl(path: Path) -> list[dict]:
    return read_records(path)[0]


def _next_saved_page(session: Path, after: float):
    pages = session.parent.parent / "pages"
    best = None
    if pages.is_dir():
        for meta in pages.rglob("*.meta.json"):
            try:
                m = json.loads(meta.read_text())
            except ValueError:
                continue
            if m.get("session") != session.name:
                continue
            t = float(m.get("saved_at") or meta.stat().st_mtime)
            if t > after and (best is None or t < best[0]):
                best = (t, str(meta.relative_to(pages))[: -len(".meta.json")])
    return best[1] if best else None


def swept_files(session: Path):
    root = session.parent.parent
    for f in (*root.glob("*"), *(root / "ports").glob("*"), *session.rglob("*"), *(root / "pages").rglob("*.meta.json")):
        try:
            yield f, f.read_text(errors="replace")
        except (FileNotFoundError, IsADirectoryError):
            continue


def _at_or_after(ts, start: float) -> bool:
    return type(ts) not in (int, float) or not round(ts, 3) < start


def _late_rows(session: Path, start: float) -> int:
    late = 0
    for f, text in swept_files(session):
        own = session in f.parents
        if own and ("heartbeat" in f.name or f.name == "audit.json"):
            continue
        for ln in text.split("\n"):
            try:
                rows = json.loads(ln)
            except ValueError:
                continue
            late += sum(_at_or_after(next((r[k] for k in ("ts", "at", "saved_at") if k in r), 0), start)
                        for r in (rows if isinstance(rows, list) else [rows])
                        if isinstance(r, dict) and (own or r.get("session") == session.name)
                        and r.get("event") not in ("sweep", "stopped"))
    return late


def _strict_failures(session: Path, lines: list[dict]) -> list[str]:
    out = []
    if (n := len(read_json(session / "identities.json") or [])) != 1:
        out.append(f"session saw {n} different identities" if n else "no proved identity")
    sweeps = [ln for ln in lines if ln.get("event") == "sweep"]
    if len(sweeps) != 1:
        return [*out, f"{len(sweeps)} secret sweep(s) on record, not 1"]
    sweep = sweeps[0]
    if sweep.get("token_seen") is not True:
        out.append("the gate never saw a session token to sweep for")
    if sweep.get("hits") != 0:
        out.append(f"session secret found {sweep.get('hits')} time(s) in {sweep.get('files')}")
    if sweep.get("pending") != 0:
        out.append(f"{sweep.get('pending')} gate task(s) still running at the secret sweep")
    if late := _late_rows(session, sweep.get("start") or 0):
        out.append(f"{late} row(s) written after the secret sweep")
    return out


def audit(session: Path, now: float, site: sites.Site | None = None) -> AuditResult:
    site = site or sites.current()
    failures, warnings = [], []
    counts = Counter()
    stopped = False
    unverified: dict[str, float] = {}
    recorded_sites = set()
    lines, counts["malformed_lines"] = read_records(session / "gate.jsonl")
    for ln in lines:
        ev = ln.get("event")
        if "event" in ln and ("decision" in ln or "method" in ln):
            counts["malformed_lines"] += 1
            continue
        if ev:
            counts[f"event_{ev}"] += 1
            stopped = stopped or ev == "stopped"
            if ev == "site":
                recorded_sites.add(str(ln.get("site")))
            continue
        d = ln.get("decision")
        d = d if isinstance(d, str) else repr(d)
        counts[d] += 1
        method = str(ln.get("method", "")).upper()
        if d not in DECISIONS:
            counts["unknown_decisions"] += 1
        if d == "continued" and method not in SAFE_METHODS:
            counts["continued_writes"] += 1
        if d in ("continued", "read_post") and session_refusal(
                site, f"https://{ln.get('host', '')}{ln.get('path', '')}", site.api_origin):
            counts["passed_session_paths"] += 1
        if d == "read_post" and not read_post_listed(ln.get("method", ""), ln.get("host", ""), ln.get("path", ""),
                                                     site.read_posts):
            counts["invalid_read_post"] += 1
        if d == "own_thread" and not (own_thread_row(site, ln) and session_accounts(session).get("own_fan")):
            counts["invalid_own_thread"] += 1
        if d == "own_profile" and not (own_profile_row(site, ln) and proved_creator(session)):
            counts["invalid_own_profile"] += 1
        if d == "waf" and not waf_allowed(ln.get("method", ""), ln.get("origin", ""), ln.get("path", "")):
            counts["invalid_waf"] += 1
        if d == "faked" and ln.get("provenance") == "unverified":
            p = ln.get("path", "")
            unverified[p] = min(unverified.get(p, ln.get("ts", 0)), ln.get("ts", 0))
    counts.setdefault("continued_writes", 0)
    if recorded_sites - {site.key}:
        failures.append(f"session captured under {', '.join(sorted(recorded_sites))}, audited under {site.key}")
    if counts["malformed_lines"]:
        failures.append(f"{counts['malformed_lines']} malformed gate log line(s)")
    counts.setdefault("waf", 0)
    if counts["invalid_waf"]:
        failures.append(f"{counts['invalid_waf']} POST(s) outside the WAF endpoint allowlist")
    if counts["invalid_read_post"]:
        failures.append(f"{counts['invalid_read_post']} POST(s) passed outside the site's read-POST list")
    if counts["invalid_own_thread"]:
        failures.append(f"{counts['invalid_own_thread']} thread read(s) passed that are not our own fan's")
    if counts["invalid_own_profile"]:
        failures.append(f"{counts['invalid_own_profile']} profile read(s) passed that are not our own creator's")
    if counts["passed_session_paths"]:
        failures.append(f"{counts['passed_session_paths']} passed request(s) the site's session_paths refuse")
    if counts["unknown_decisions"]:
        failures.append(f"{counts['unknown_decisions']} request line(s) with an unknown decision label")
    if counts["continued_writes"]:
        failures.append(f"{counts['continued_writes']} continued request(s) outside GET/HEAD/OPTIONS")
    if counts["event_ws_frame_sent"]:
        failures.append(f"{counts['event_ws_frame_sent']} socket frame(s) sent after arming")
    if counts["event_ws_created"]:
        failures.append(f"{counts['event_ws_created']} socket(s) created after arming")
    if counts["event_ws_handshake"]:
        failures.append(f"{counts['event_ws_handshake']} socket handshake(s) completed after arming")
    if counts["event_blank_unconfirmed"]:
        failures.append(f"{counts['event_blank_unconfirmed']} blank(s) left a target without a confirmed crash")
    if (session / "HALT").exists() or counts["event_halt"] or counts["halted"]:
        failures.append("session halted")
    if (session / "WATCHDOG_TRIP").exists():
        failures.append("watchdog tripped")
    if not stopped:
        failures.append("no stopped event: session was not closed by gate.py stop")
    obs, bad_obs = read_records(session / "unread.jsonl")
    counts["groups_observations"] = len(obs)
    if bad_obs:
        failures.append(f"{bad_obs} malformed /messaging/groups observation line(s)")
    whole = [o for o in obs if o.get("partial") is not True]
    if len(whole) < 2:
        failures.append(f"{len(whole)} /messaging/groups observation(s); need at least 2")
    else:
        initial, previous = {}, {}
        compared, dropped, rose = set(), set(), set()
        for observation in obs:
            groups = {g: n for g, n in (observation.get("groups") or {}).items() if type(n) is int and n >= 0}
            partial = observation.get("partial") is True
            for group, count in groups.items():
                if not partial:
                    if group in initial:
                        compared.add(group)
                    initial.setdefault(group, count)
                if group in previous:
                    if count < previous[group]:
                        dropped.add(group)
                    elif count > previous[group]:
                        rose.add(group)
                previous[group] = count
            if not partial:
                closing = groups
        missing = sum(count > 0 and group not in closing for group, count in initial.items())
        counts["groups_compared"] = len(compared)
        if not compared:
            failures.append("no thread was seen in two /messaging/groups observations")
        if missing:
            failures.append(f"{missing} initially unread group(s) missing from closing observation")
        if dropped:
            failures.append(f"unread count dropped in {len(dropped)} group(s)")
        if any(o.get("more") for o in obs):
            warnings.append("the inbox has more pages; chats past its first page were not watched")
        if rose:
            warnings.append(f"unread count rose in {len(rose)} group(s) (fan activity)")
    if site.strict:
        failures += _strict_failures(session, lines)
    for path, ts in sorted(unverified.items()):
        page = _next_saved_page(session, ts)
        where = f"check the screenshot of page {page}" if page else "no page was saved after it"
        warnings.append(f"unverified fake {path} fired; {where}")
    return AuditResult(not failures, failures, warnings, dict(counts))
