from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from sqlalchemy import delete, exists, func, select, update
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import chatter_identity_cache
import client_addr
from db.engine import get_session
from db.models import LoginSession, PushSubscription
from session_stamps import session_revoked

log = logging.getLogger("of-relay.login_sessions")

_WRITE_BOUND_S = 2.0
LAST_SEEN_TOUCH_S = 300
_TOUCHED_MAX = 50_000
_touched: dict[tuple[str, str, int], float] = {}


def enabled() -> bool:
    return os.environ.get("LOGIN_DEVICES", "").strip().lower() in ("1", "true", "on", "yes")  ##ae_only


def require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=404, detail="Not Found")


def cookie_principals(request: Request) -> list[tuple[str, str, int]]:
    import auth
    import chatters
    out = []
    for kind, name, parse in (("user", auth.COOKIE_NAME, auth.parse_cookie_issued),
                              ("chatter", chatters.COOKIE_NAME, chatters.parse_cookie_issued)):
        raw = request.cookies.get(name)
        parsed = parse(raw) if raw else None
        if parsed:
            out.append((kind, parsed[0], int(parsed[1])))
    return out


def cookie_issued(request: Request, kind: str, principal_id: str) -> int | None:
    return next((i for k, p, i in cookie_principals(request) if (k, p) == (kind, principal_id)), None)


async def bump_actors(s, kind: str, principal_id: str) -> None:
    from account_security import MODELS
    model = MODELS[kind]
    await s.execute(update(model).where(model.id == principal_id).values(actors_valid_after=datetime.utcnow()))


async def record(s, kind: str, principal_id: str, issued_ms: int, request: Request) -> None:
    _ip, country = client_addr.edge(request)
    await s.execute(sqlite_insert(LoginSession).values(
        sid=secrets.token_hex(16), kind=kind, principal_id=principal_id, issued_ms=issued_ms,
        country=country, user_agent=(request.headers.get("user-agent") or "")[:512] or None,
    ).on_conflict_do_nothing(index_elements=["kind", "principal_id", "issued_ms"]))


async def _write(kind: str, principal_id: str, issued_ms: int, request: Request) -> None:
    async with get_session() as s:
        await record(s, kind, principal_id, issued_ms, request)


async def signed_in(kind: str, principal_id: str, issued_ms: int, request: Request) -> None:
    if not enabled() or client_addr.internal(request):
        return
    try:
        await asyncio.wait_for(_write(kind, principal_id, issued_ms, request), _WRITE_BOUND_S)
        _mark((kind, principal_id, issued_ms), time.monotonic())
    except Exception:
        log.warning("login_sessions row skipped (non-fatal)", exc_info=True)


def _mark(key: tuple[str, str, int], at: float) -> None:
    _touched.pop(key, None)
    while len(_touched) >= _TOUCHED_MAX:
        del _touched[next(iter(_touched))]
    _touched[key] = at


def _where(kind: str, principal_id, issued_ms: int | None = None) -> list:
    where = [LoginSession.kind == kind, LoginSession.principal_id == principal_id]
    return where if issued_ms is None else [*where, LoginSession.issued_ms == issued_ms]


def revoked_subquery(kind: str, principal_col):
    return select(func.json_group_array(LoginSession.issued_ms)).where(
        *_where(kind, principal_col), LoginSession.revoked_at.is_not(None),
    ).scalar_subquery()


def parse_revoked(raw: str | None) -> frozenset[int]:
    return frozenset(int(i) for i in json.loads(raw) if i is not None) if raw else frozenset()


def revoked_exists(kind: str, principal_col, issued_ms: int):
    return exists().where(*_where(kind, principal_col, issued_ms), LoginSession.revoked_at.is_not(None))


async def device_revoked(s, kind: str, principal_id: str, issued_ms: int) -> bool:
    return enabled() and bool(await s.scalar(select(revoked_exists(kind, principal_id, issued_ms))))


async def _touch(kind: str, principal_id: str, issued_ms: int, request: Request) -> None:
    _ip, country = client_addr.edge(request)
    async with get_session() as s:
        res = await s.execute(update(LoginSession).where(*_where(kind, principal_id, issued_ms)).values(
            last_seen_at=datetime.utcnow(), country=country))
        if not res.rowcount:
            await record(s, kind, principal_id, issued_ms, request)


async def touched(kind: str, principal_id: str, issued_ms: int, request: Request) -> None:
    if not enabled() or client_addr.internal(request):
        return
    key, now = (kind, principal_id, issued_ms), time.monotonic()
    last = _touched.get(key)
    if last is not None and now - last < LAST_SEEN_TOUCH_S:
        return
    _mark(key, now)
    try:
        await asyncio.wait_for(_touch(kind, principal_id, issued_ms, request), _WRITE_BOUND_S)
    except Exception:
        log.warning("login_sessions touch skipped (non-fatal)", exc_info=True)


async def signed_out(request: Request) -> None:
    keys = cookie_principals(request) if enabled() else []
    if not keys:
        return
    try:
        async with get_session() as s:
            for kind, principal_id, issued_ms in keys:
                await s.execute(update(LoginSession).where(
                    *_where(kind, principal_id, issued_ms), LoginSession.revoked_at.is_(None),
                ).values(revoked_at=datetime.utcnow()))
    except Exception:
        log.warning("login_sessions logout mark skipped (non-fatal)", exc_info=True)
        return
    if any(kind == "chatter" for kind, _pid, _issued in keys):
        chatter_identity_cache.invalidate()


async def log_out(s, kind: str, principal_id: str, *, sid: str | None = None, keep_issued: int | None = None,
                  notify: bool = True) -> int:
    import events
    import push_send
    if not enabled():
        return 0
    where = [*_where(kind, principal_id), LoginSession.revoked_at.is_(None)]
    if sid is not None:
        where.append(LoginSession.sid == sid)
    if keep_issued is not None:
        where.append(LoginSession.issued_ms != keep_issued)
    issued = (await s.execute(update(LoginSession).where(*where).values(
        revoked_at=datetime.utcnow()).returning(LoginSession.issued_ms))).scalars().all()
    if not issued:
        return 0
    await bump_actors(s, kind, principal_id)
    subs = (await s.execute(delete(PushSubscription).where(
        PushSubscription.principal_kind == kind, PushSubscription.principal_id == principal_id,
        PushSubscription.issued_ms.in_(issued)).returning(PushSubscription.id))).scalars().all()
    if subs:
        sa_event.listen(s.sync_session, "after_commit", lambda _s: [push_send.forget(i) for i in subs], once=True)
    if notify:
        events.on_commit(s, "sessions_revoked", agency=events.sessions_audience(kind, principal_id))
    return len(issued)


async def listed(s, kind: str, principal_id: str, valid_after: datetime | None,
                 current_issued: int | None) -> list[dict]:
    import read_cache

    cutoff_ms = (
        int(valid_after.replace(tzinfo=timezone.utc).timestamp() * 1000)
        if valid_after is not None else None
    )
    tables = ("login_sessions",)
    ckey = ("login_sessions_listed", kind, str(principal_id), cutoff_ms)
    hit, cached = read_cache.get(tables, ckey, s=s)
    if not hit:
        st = read_cache.stamp(tables)
        where = [*_where(kind, principal_id), LoginSession.revoked_at.is_(None)]
        if cutoff_ms is not None:
            where.append(LoginSession.issued_ms >= cutoff_ms)
        rows = (await s.execute(
            select(
                LoginSession.sid,
                LoginSession.user_agent,
                LoginSession.country,
                LoginSession.created_at,
                LoginSession.last_seen_at,
                LoginSession.issued_ms,
            )
            .where(*where)
            .order_by(LoginSession.last_seen_at.desc())
        )).all()
        cached = tuple((
            int(issued_ms),
            {
                "sid": sid,
                "device": device_label(ua),
                "country": country,
                "created_at": _iso(created_at),
                "last_seen_at": _iso(last_seen_at),
            },
        ) for sid, ua, country, created_at, last_seen_at, issued_ms in rows)
        read_cache.store(tables, ckey, cached, st, s=s)
    return [{**item, "current": issued_ms == current_issued} for issued_ms, item in cached]


def _iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt is not None else None


_APP = "Inflowwww app"


def _os(ua: str) -> str:
    if "iPad" in ua:
        return "iPad"
    if "iPhone" in ua or "iPod" in ua:
        return "iPhone"
    if "Android" in ua:
        return "Android"
    if "Windows" in ua:
        return "Windows"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "Mac"
    if "CrOS" in ua:
        return "ChromeOS"
    if "Linux" in ua or "X11" in ua:
        return "Linux"
    return "Unknown"


def _browser(ua: str) -> str:
    if "Edg/" in ua or "EdgiOS/" in ua or "EdgA/" in ua:
        return "Edge"
    if "OPR/" in ua or "Opera" in ua:
        return "Opera"
    if "Firefox/" in ua or "FxiOS/" in ua:
        return "Firefox"
    if "Chrome/" in ua or "CriOS/" in ua:
        return "Chrome"
    if "Safari/" in ua:
        return "Safari"
    return "Browser"


def device_label(ua: str | None) -> dict:
    ua = ua or ""
    os_name = _os(ua)
    if "InflowwwwApp/" in ua or "Electron/" in ua:
        return {"kind": "app", "os": os_name, "browser": _APP}
    if os_name == "Unknown":
        return {"kind": "desktop", "os": "Unknown", "browser": "Browser"}
    if os_name == "iPad" or (os_name == "Android" and "Mobile" not in ua):
        kind = "tablet"
    elif os_name in ("iPhone", "Android"):
        kind = "phone"
    else:
        kind = "desktop"
    return {"kind": kind, "os": os_name, "browser": _browser(ua)}
