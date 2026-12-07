from __future__ import annotations

import contextlib
import hashlib
import hmac
import html
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import make_url
from starlette.concurrency import run_in_threadpool

import client_addr
import signed_cookie
from tx_rollup import net_or_80_sql
from attribution_backfill import TRACKED_STATUSES
from db.engine import sync_database_url

log = logging.getLogger("of-relay.db_overview")

router = APIRouter(include_in_schema=False)

PREFIX = "/database"
COOKIE = "db_overview_session"
SESSION_S = 14 * 24 * 3600
FAIL_LIMIT = 5
GLOBAL_FAIL_LIMIT = 30
FAIL_WINDOW_S = 600.0
MAX_BODY = 4096
MAX_ROWS = 500
NEW_ROWS = 15
OWNER_ROWS = 10
WEEKS = 12
_HEADERS = {
    "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'",
}
_STATUSES = ", ".join(f"'{s}'" for s in TRACKED_STATUSES)

_fails: dict[str, deque[float]] = {}
_all_fails: deque[float] = deque()
_fail_lock = threading.Lock()
_cookie_secret = secrets.token_bytes(32)


def _password() -> str:
    return os.environ.get("DB_OVERVIEW_PASSWORD", "").strip()


def enabled() -> bool:
    return bool(_password())


def owns(path: str) -> bool:
    return enabled() and (path == PREFIX or path.startswith(PREFIX + "/"))


def _require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=404, detail="Not Found")


def _key() -> bytes:
    return hmac.new(_cookie_secret, _password().encode(), hashlib.sha256).digest()


def _new_cookie(now: float) -> str:
    return signed_cookie.make(_key(), str(int(now) + SESSION_S))


def _cookie_ok(value: str | None, now: float) -> bool:
    if not value or not value.isascii():
        return False
    fields = signed_cookie.parse(_key(), value, 1)
    if fields is None:
        return False
    exp = fields[0]
    return exp.isdigit() and len(exp) <= 12 and int(exp) > now


def _prune(q: deque[float], now: float) -> None:
    while q and q[0] <= now - FAIL_WINDOW_S:
        q.popleft()


def _reserve(ip: str, now: float) -> bool:
    with _fail_lock:
        for addr, q in list(_fails.items()):
            _prune(q, now)
            if not q:
                del _fails[addr]
        _prune(_all_fails, now)
        if len(_all_fails) >= GLOBAL_FAIL_LIMIT or len(_fails.get(ip, ())) >= FAIL_LIMIT:
            return False
        _fails.setdefault(ip, deque()).append(now)
        _all_fails.append(now)
        return True


def _release(ip: str, now: float) -> None:
    with _fail_lock:
        _fails.pop(ip, None)
        with contextlib.suppress(ValueError):
            _all_fails.remove(now)


def _db_path() -> str | None:
    url = make_url(sync_database_url())
    return url.database if url.get_backend_name() == "sqlite" and url.database else None


def _try(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return fn(*args)
    except (sqlite3.Error, ValueError, TypeError) as e:
        log.info("db overview: section skipped (%s: %s)", type(e).__name__, e)
        return None


def _one(db: sqlite3.Connection, sql: str, *params: Any) -> tuple:
    return tuple(db.execute(sql, params).fetchone())


def _map(db: sqlite3.Connection, sql: str, *params: Any) -> dict[str, Any]:
    return {r[0]: (r[1] if len(r) == 2 else tuple(r[1:])) for r in db.execute(sql, params)}


def _models(db: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(id=r[0], nickname=r[1], created_at=r[2], last_used_at=r[3]) for r in db.execute(
        "SELECT id, nickname, created_at, last_used_at FROM accounts")]


def _msg_counts(db: sqlite3.Connection, since_7d: str, since_24h: str) -> dict[str, Any]:
    q = ("SELECT COUNT(*) FROM messages m WHERE m.account_id = a.id AND m.direction IN ('in', 'out') "
         "AND m.created_at >= ?")
    return _map(db, f"SELECT a.id, ({q}), ({q}) FROM accounts a", since_7d, since_24h)


def _revenue(db: sqlite3.Connection, since_30d: str, since_7d: str) -> dict[str, Any]:
    net = net_or_80_sql()
    rows = db.execute(
        f"SELECT account_id, currency, SUM({net}), SUM(CASE WHEN occurred_at >= ? THEN {net} ELSE 0 END) "
        f"FROM transactions WHERE occurred_at >= ? AND status IN ({_STATUSES}) GROUP BY account_id, currency",
        (since_7d, since_30d),
    )
    by_account: dict[str, dict[str, tuple[int, int]]] = {}
    for aid, currency, month, week in rows:
        by_account.setdefault(aid, {})[currency or "Unknown currency"] = (month, week)
    return by_account


def _week(ts: str | None) -> date | None:
    if not ts:
        return None
    d = date.fromisoformat(str(ts)[:10])
    return d - timedelta(days=d.weekday())


def _weekly(db: sqlite3.Connection, table: str, since: str) -> dict[date, int]:
    out: dict[date, int] = {}
    for (ts,) in db.execute(f"SELECT created_at FROM {table} WHERE created_at >= ?", (since,)):
        wk = _try(_week, ts)
        if wk is not None:
            out[wk] = out.get(wk, 0) + 1
    return out


def _collect(db: sqlite3.Connection, now: datetime) -> dict[str, Any]:
    def ago(**kw: float) -> str:
        return (now - timedelta(**kw)).strftime("%Y-%m-%d %H:%M:%S")

    h24, d7, d30 = ago(hours=24), ago(days=7), ago(days=30)
    this_week = now.date() - timedelta(days=now.weekday())
    first_week = this_week - timedelta(weeks=WEEKS - 1)
    return {
        "models": _try(_one, db, "SELECT COUNT(*), COALESCE(SUM(created_at >= ?), 0), "
                                 "COALESCE(SUM(created_at >= ?), 0), COALESCE(SUM(created_at >= ?), 0) FROM accounts",
                       h24, d7, d30),
        "live": _try(_one, db, "SELECT COALESCE(SUM(h.account_id IS NULL OR (h.session_dead_at IS NULL "
                               "AND h.deactivated_at IS NULL)), 0) FROM accounts a "
                               "LEFT JOIN account_health h ON h.account_id = a.id"),
        "owners": _try(_one, db, "SELECT COUNT(*), COALESCE(SUM(is_admin), 0), COALESCE(SUM(created_at >= ?), 0), "
                                 "COALESCE(SUM(created_at >= ?), 0), COALESCE(SUM(last_seen_at >= ?), 0) FROM users",
                       d7, d30, d7),
        "chatters": _try(_one, db, "SELECT COUNT(*), COALESCE(SUM(is_active), 0), "
                                   "COALESCE(SUM(last_seen_at >= ?), 0) FROM chatters", d7),
        "fans": _try(_one, db, "SELECT COUNT(*) FROM fans"),
        "messages": _try(_one, db, "SELECT COUNT(*) FROM messages"),
        "ai": _try(_one, db, "SELECT COALESCE(SUM(cost_cents), 0), COALESCE(SUM(call_count), 0), "
                             "COALESCE(SUM(CASE WHEN day >= ? THEN cost_cents ELSE 0 END), 0), "
                             "COALESCE(SUM(CASE WHEN day >= ? THEN call_count ELSE 0 END), 0) "
                             "FROM grok_daily_cost WHERE day >= ?", d7[:10], d7[:10], d30[:10]),
        "rows": _try(_models, db),
        "health": _try(_map, db, "SELECT account_id, session_dead_at, session_dead_reason, deactivated_at "
                                 "FROM account_health"),
        "owner_names": _try(_map, db, "SELECT ua.account_id, GROUP_CONCAT(u.username, ', ') FROM user_accounts ua "
                                      "JOIN users u ON u.id = ua.user_id GROUP BY ua.account_id"),
        "fans_by": _try(_map, db, "SELECT account_id, COUNT(*) FROM fans GROUP BY account_id"),
        "msgs_by": _try(_msg_counts, db, d7, h24),
        "rev_by": _try(_revenue, db, d30, d7),
        "weeks": [first_week + timedelta(weeks=i) for i in range(WEEKS)],
        "week_models": _try(_weekly, db, "accounts", first_week.isoformat()),
        "week_owners": _try(_weekly, db, "users", first_week.isoformat()),
        "new_owners": _try(lambda: db.execute(
            "SELECT id, username, created_at, last_seen_at FROM users ORDER BY created_at DESC LIMIT ?",
            (OWNER_ROWS,)).fetchall()),
        "models_by_owner": _try(_map, db, "SELECT user_id, COUNT(*) FROM user_accounts GROUP BY user_id"),
    }


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _n(v: Any) -> str:
    return "n/a" if v is None else f"{int(v):,}"


def _usd(cents: Any) -> str:
    if cents is None:
        return "n/a"
    v = int(cents) / 100
    return f"${v:,.2f}" if abs(v) < 100 else f"${v:,.0f}"


def _currency_order(code: str) -> tuple[bool, str]:
    return code != "USD", code


def _amounts(by_currency: dict[str, tuple[int, int]] | None, window: int = 0) -> str:
    if by_currency is None:
        return "n/a"
    return " · ".join(
        f"{_e({'USD': '$', 'EUR': '€', 'GBP': '£'}.get(code, code + ' '))}{by_currency[code][window] / 100:,.2f}"
        for code in sorted(by_currency, key=_currency_order)
    ) or "—"


def _revenue_order(row: dict[str, Any]) -> tuple:
    amounts = row["rev_30d"] or {}
    code = min(amounts, key=_currency_order) if amounts else ""
    return not amounts, _currency_order(code), -amounts.get(code, (0, 0))[0], str(row["nickname"] or row["id"]).lower()


def _ts(v: Any) -> str:
    return _e(str(v)[:16]) if v else "—"


def _status(health: dict[str, Any] | None, aid: str) -> str:
    if health is None:
        return "n/a"
    h = health.get(aid)
    if h is None:
        return "live"
    dead_at, reason, deactivated_at = h
    if deactivated_at:
        return "deactivated"
    if dead_at:
        return "dead" + (f": {reason}" if reason else "")
    return "live"


def _model_rows(d: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for m in d["rows"]:
        aid = m["id"]

        def pick(key: str, i: int | None = None, default: Any = 0) -> Any:
            src = d[key]
            if src is None:
                return None
            v = src.get(aid, default)
            return v[i] if i is not None and isinstance(v, tuple) else v

        out.append(m | {
            "owners": None if d["owner_names"] is None else d["owner_names"].get(aid, ""),
            "status": _status(d["health"], aid),
            "fans": pick("fans_by"),
            "msgs_7d": pick("msgs_by", 0, (0, 0)),
            "rev_30d": pick("rev_by", default={}),
        })
    return out


def _card(label: str, value: str, sub: str = "") -> str:
    return (f'<div class="card"><div class="lbl">{_e(label)}</div><div class="val">{value}</div>'
            f'<div class="sub">{sub}</div></div>')


def _cards(d: dict[str, Any]) -> str:
    m, o, c, ai = d["models"], d["owners"], d["chatters"], d["ai"]
    msgs = None if d["msgs_by"] is None else [sum(v[i] for v in d["msgs_by"].values()) for i in (0, 1)]
    rev = None
    if d["rev_by"] is not None:
        rev = {}
        for by_currency in d["rev_by"].values():
            for code, (month, week) in by_currency.items():
                m30, w7 = rev.get(code, (0, 0))
                rev[code] = (m30 + month, w7 + week)
    live = d["live"][0] if d["live"] else None
    dead = None if live is None or m is None else m[0] - live
    cards = [
        _card("Models", _n(m and m[0]), "n/a" if m is None else
              f"+{_n(m[1])} 24h · +{_n(m[2])} 7d · +{_n(m[3])} 30d"),
        _card("Live sessions", _n(live), f"{_n(dead)} dead or deactivated"),
        _card("Owners", _n(o and o[0]), "n/a" if o is None else
              f"{_n(o[1])} admin · +{_n(o[2])} 7d · +{_n(o[3])} 30d · {_n(o[4])} active 7d"),
        _card("Chatters", _n(c and c[0]), "n/a" if c is None else f"{_n(c[1])} enabled · {_n(c[2])} seen 7d"),
        _card("Fans", _n(d["fans"] and d["fans"][0])),
        _card("Messages", _n(d["messages"] and d["messages"][0]),
              "n/a" if msgs is None else f"{_n(msgs[1])} 24h · {_n(msgs[0])} 7d"),
        _card("Net revenue 30d", _amounts(rev), f"{_amounts(rev, 1)} last 7d"),
        _card("AI spend 30d", _usd(ai and ai[0]), "n/a" if ai is None else
              f"{_usd(ai[2])} 7d · {_n(ai[1])} calls 30d · {_n(ai[3])} 7d"),
    ]
    return f'<div class="cards">{"".join(cards)}</div>'


def _models_table(rows: list[dict[str, Any]] | None) -> str:
    if rows is None:
        return '<p class="na">n/a</p>'
    if not rows:
        return '<p class="na">No models.</p>'
    head = ("<tr><th>Model</th><th>Created</th><th>Owners</th><th>Session</th><th>Last used</th>"
            '<th class="r">Fans</th><th class="r">Msgs 7d</th><th class="r">Net 30d</th></tr>')
    body = "".join(
        f'<tr><td><b>{_e(r["nickname"] or r["id"])}</b><div class="id">{_e(r["id"])}</div></td>'
        f'<td>{_ts(r["created_at"])}</td><td>{"n/a" if r["owners"] is None else _e(r["owners"])}</td>'
        f'<td><span class="st {_e(r["status"].split(":")[0])}">{_e(r["status"])}</span></td>'
        f'<td>{_ts(r["last_used_at"])}</td><td class="r">{_n(r["fans"])}</td>'
        f'<td class="r">{_n(r["msgs_7d"])}</td><td class="r">{_amounts(r["rev_30d"])}</td></tr>'
        for r in rows)
    return f'<div class="tw"><table>{head}{body}</table></div>'


def _weeks_chart(d: dict[str, Any]) -> str:
    wm, wo = d["week_models"], d["week_owners"]
    if wm is None and wo is None:
        return '<p class="na">n/a</p>'
    top = max([*(wm or {}).values(), *(wo or {}).values(), 1])

    def bar(src: dict[date, int] | None, wk: date, cls: str) -> str:
        if src is None:
            return '<span class="na">n/a</span>'
        v = src.get(wk, 0)
        return f'<span class="bar {cls}" style="width:{v * 100 / top:.1f}%"></span><span class="bv">{v}</span>'

    rows = "".join(
        f'<tr><td class="wk">{wk.isocalendar()[0]}-W{wk.isocalendar()[1]:02d}<div class="id">{wk:%b %d}</div></td>'
        f'<td class="bars"><div class="bl">{bar(wm, wk, "m")}</div><div class="bl">{bar(wo, wk, "o")}</div></td></tr>'
        for wk in reversed(d["weeks"]))
    return ('<p class="legend"><span class="bar m key"></span>models <span class="bar o key"></span>owners</p>'
            f'<div class="tw"><table class="weeks">{rows}</table></div>')


def _owners_table(rows: list | None, models_by: dict[str, Any] | None) -> str:
    if rows is None:
        return '<p class="na">n/a</p>'
    if not rows:
        return '<p class="na">No owners.</p>'
    body = "".join(f'<tr><td><b>{_e(r[1])}</b></td><td>{_ts(r[2])}</td><td>{_ts(r[3])}</td>'
                   f'<td class="r">{_n(None if models_by is None else models_by.get(r[0], 0))}</td></tr>'
                   for r in rows)
    return ('<div class="tw"><table><tr><th>Owner</th><th>Signed up</th><th>Last seen</th>'
            f'<th class="r">Models</th></tr>{body}</table></div>')


_CSS = """
*{box-sizing:border-box}body{margin:0;background:#fff;color:#111;font:14px/1.45 -apple-system,BlinkMacSystemFont,
"Segoe UI",Helvetica,Arial,sans-serif}main{max-width:1180px;margin:0 auto;padding:20px 14px 40px}
h1{font-size:22px;margin:0}h2{font-size:15px;margin:28px 0 10px;text-transform:uppercase;letter-spacing:.04em}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:2px solid #111;
padding-bottom:10px}button{font:inherit;background:#111;color:#fff;border:0;border-radius:8px;padding:8px 14px;
cursor:pointer}button.ghost{background:#fff;color:#111;border:1px solid #111}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;margin-top:16px}
.card,.panel{background:#faf7f0;border:1px solid #e8e1d0;border-radius:12px;padding:12px 14px}
.lbl{font-size:12px;color:#6b6457;text-transform:uppercase;letter-spacing:.04em}.val{font-size:26px;font-weight:700}
.sub{font-size:12px;color:#4a453c}.tw{overflow-x:auto;background:#faf7f0;border:1px solid #e8e1d0;border-radius:12px}
table{border-collapse:collapse;width:100%}th,td{padding:7px 10px;text-align:left;border-bottom:1px solid #ece5d4;
white-space:nowrap;vertical-align:top}th{font-size:12px;color:#6b6457;font-weight:600}tr:last-child td{border-bottom:0}
.r{text-align:right}.id{font-size:11px;color:#8a8273}.na{color:#8a8273}.st{border-radius:6px;padding:1px 7px;
font-size:12px;background:#e8e1d0}.st.live{background:#d8eed8}.st.dead{background:#f4d6d2}
.st.deactivated{background:#e2e2e2}.weeks td.bars{width:100%}.bl{display:flex;align-items:center;gap:6px;height:16px}
.bar{display:inline-block;height:10px;border-radius:3px;min-width:2px}.bar.m{background:#111}.bar.o{background:#c9a75b}
.bar.key{width:14px;margin:0 4px 0 10px}.bv{font-size:12px;color:#4a453c}.legend{font-size:12px;margin:0 0 8px}
footer{margin-top:28px;font-size:12px;color:#6b6457}.login{max-width:340px;margin:12vh auto;padding:24px}
.login input{width:100%;font:inherit;padding:10px;border:1px solid #cfc6b0;border-radius:8px;margin:12px 0}
.login button{width:100%}.err{color:#a3261b;font-size:13px}
@media(max-width:600px){.val{font-size:22px}th,td{padding:6px 8px}h1{font-size:19px}}
"""


def _doc(body: str) -> str:
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex,nofollow"><title>Database overview</title>'
            f"<style>{_CSS}</style></head><body>{body}</body></html>")


def login_page(error: str = "") -> str:
    err = f'<p class="err">{_e(error)}</p>' if error else ""
    return _doc(f'<form class="panel login" method="post" action="{PREFIX}/login"><h1>Database overview</h1>{err}'
                '<input type="password" name="password" autocomplete="current-password" autofocus required '
                'placeholder="Password"><button type="submit">Sign in</button></form>')


def render(path: str | None, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    t0 = time.perf_counter()
    d: dict[str, Any] | None = None
    size = None
    if path:
        try:
            size = sum(os.path.getsize(p) for p in (path, path + "-wal") if os.path.exists(p))
            db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        except (sqlite3.Error, OSError) as e:
            log.warning("db overview: cannot open db (%s)", e)
        else:
            with contextlib.closing(db):
                d = _collect(db, now)
    ms = (time.perf_counter() - t0) * 1000
    if d is None:
        main = '<p class="na">Database not available (not SQLite or cannot be opened).</p>'
    else:
        rows = None if d["rows"] is None else _model_rows(d)
        newest = None if rows is None else sorted(rows, key=lambda r: str(r["created_at"] or ""),
                                                  reverse=True)[:NEW_ROWS]
        by_rev = None if rows is None else sorted(rows, key=_revenue_order)[:MAX_ROWS]
        main = (_cards(d) + "<h2>New models</h2>" + _models_table(newest)
                + "<h2>All models · net revenue 30d by currency</h2>" + _models_table(by_rev)
                + f"<h2>Signups by week · last {WEEKS}</h2>" + _weeks_chart(d)
                + "<h2>Newest owners</h2>" + _owners_table(d["new_owners"], d["models_by_owner"]))
    size_s = "n/a" if size is None else f"{size / 1024 / 1024:,.1f} MB"
    return _doc(
        f'<main><header><h1>Database overview</h1><form method="post" action="{PREFIX}/logout">'
        f'<button class="ghost" type="submit">Sign out</button></form></header>{main}'
        f'<footer>Generated {now:%Y-%m-%d %H:%M:%S} UTC · DB {size_s} · queries {ms:,.0f} ms</footer></main>')


def _html(body: str, status: int = 200, extra: dict[str, str] | None = None) -> HTMLResponse:
    return HTMLResponse(body, status_code=status, headers=_HEADERS | (extra or {}))


def _redirect() -> RedirectResponse:
    return RedirectResponse(PREFIX, status_code=303, headers=_HEADERS)


@router.get(PREFIX)
async def db_page(request: Request) -> Response:
    _require_enabled()
    if not _cookie_ok(request.cookies.get(COOKIE), time.time()):
        return _html(login_page())
    return _html(await run_in_threadpool(render, _db_path()))


@router.post(PREFIX + "/login")
async def db_login(request: Request) -> Response:
    _require_enabled()
    ip = str(client_addr.client_address(request))
    now = time.time()
    if not _reserve(ip, now):
        log.warning("db overview: login throttled addr=%s", ip)
        return _html(login_page("Too many tries. Wait 10 minutes."), 429, {"Retry-After": str(int(FAIL_WINDOW_S))})
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            return _html(login_page("Request too large."), 413)
    given = parse_qs(raw.decode("utf-8", "replace")).get("password", [""])[0]
    if not hmac.compare_digest(given.encode(), _password().encode()):
        log.warning("db overview: wrong password addr=%s", ip)
        return _html(login_page("Wrong password."), 401)
    _release(ip, now)
    resp = _redirect()
    resp.set_cookie(COOKIE, _new_cookie(now), max_age=SESSION_S, path=PREFIX,
                    httponly=True, secure=True, samesite="lax")
    return resp


@router.post(PREFIX + "/logout")
def db_logout() -> Response:
    _require_enabled()
    resp = _redirect()
    resp.delete_cookie(COOKIE, path=PREFIX, httponly=True, secure=True, samesite="lax")
    return resp
