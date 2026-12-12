from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from starlette.routing import Match

from db.engine import get_session
from db.models import RequestFailure

log = logging.getLogger("of-relay.request_failures")

FLUSH_EVERY_S = 60
PRUNE_EVERY_S = 60 * 60
RETAIN = timedelta(days=30)
MAX_KEYS = 5000
# Owner limit: never typed text, ids or free-text errors; a detail survives only as a short machine code.
_DETAIL_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:,-]{0,47}")
_LONG_DIGITS = re.compile(r"\d{5}")
_OVERFLOW = (None, None, "-", "(overflow)", 0)
SKIP_PREFIXES = ("/health", "/events", "/ws/")
BACKGROUND_WRITES = (("POST", "/admin/perflog/"), ("POST", "/admin/errors"))
ROUTE_MEMO_MAX = 1024

_buckets: dict[tuple, dict] = {}
_last_flush = time.monotonic()
_last_prune = time.monotonic()
_tasks: set[asyncio.Task] = set()
_warned_missing = False
_route_memo: dict[tuple, str] = {}


class FailureActor(NamedTuple):
    emp_id: int | None
    chatter_key: str
    owner_ids: tuple[str, ...]
    chatter_id: str | None


def _code(detail: str | None) -> str | None:
    if not detail or not _DETAIL_CODE.fullmatch(detail) or _LONG_DIGITS.search(detail):
        return None
    return detail


def _now() -> datetime:
    return datetime.utcnow()


def wanted(method: str, path: str, status: int, *, has_actor: bool) -> bool:
    if status < 400 or path.startswith(SKIP_PREFIXES):
        return False
    if any(method == m and path.startswith(p) for m, p in BACKGROUND_WRITES):
        return False
    if status == 404 and method in ("GET", "HEAD"):
        return False
    return has_actor or status >= 500


def route_key(scope) -> str:
    route = scope.get("route")
    if route is not None:
        return getattr(route, "path_format", None) or "(unmatched)"
    memo = (scope.get("method"), scope.get("path"))
    if memo in _route_memo:
        return _route_memo[memo]
    routes = getattr(getattr(scope.get("app"), "router", None), "routes", ())
    matches = [r.matches(scope)[0] for r in routes]
    hit = next((r for want in (Match.FULL, Match.PARTIAL) for r, m in zip(routes, matches) if m is want), None)
    if len(_route_memo) >= ROUTE_MEMO_MAX:
        _route_memo.clear()
    _route_memo[memo] = key = getattr(hit, "path_format", None) or "(unmatched)"
    return key


def record(actor: FailureActor | None, account_id: str | None, method: str, path: str, status: int,
           detail: str | None) -> None:
    now = _now()
    minute = now.replace(second=0, microsecond=0)
    key = (minute, actor, (account_id or None) and account_id[:64], method[:8], path[:200], status)
    if key not in _buckets and len(_buckets) >= MAX_KEYS:
        key, detail = (minute, *_OVERFLOW), None
    b = _buckets.get(key)
    if b is None:
        _buckets[key] = {"first_at": now, "last_at": now, "count": 1, "detail": _code(detail)}
    else:
        b["last_at"] = now
        b["count"] += 1


def maybe_flush() -> None:
    global _last_flush
    t = time.monotonic()
    if not _buckets or t - _last_flush < FLUSH_EVERY_S:
        return
    _last_flush = t
    task = asyncio.get_running_loop().create_task(flush())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _employee_id(s, actor: FailureActor | None, account_id: str | None) -> int | None:
    import employees
    if actor is None:
        return None
    if actor.emp_id is not None:
        return actor.emp_id
    return await employees.existing_employee_id(s, actor.chatter_key, actor.owner_ids, account_id)


async def flush(before: datetime | None = None) -> int:
    global _last_prune, _warned_missing
    cutoff = before or _now().replace(second=0, microsecond=0)
    due = [k for k in _buckets if k[0] < cutoff]
    rows = [(k, _buckets.pop(k)) for k in due]
    try:
        if rows:
            emps: dict[tuple, int | None] = {}
            async with get_session() as s:
                for (_m, actor, acct, *_), _b in rows:
                    if (actor, acct) in emps:
                        continue
                    try:
                        emps[actor, acct] = await _employee_id(s, actor, acct)
                    except Exception:
                        log.exception("request_failures employee lookup failed (actor=%s)", actor)
                        emps[actor, acct] = None
            async with get_session() as s:
                for (_m, actor, acct, method, path, status), b in rows:
                    s.add(RequestFailure(first_at=b["first_at"], last_at=b["last_at"],
                                         employee_id=emps[actor, acct], account_id=acct, method=method,
                                         path=path, status=status,
                                         count=b["count"], detail=b["detail"],
                                         chatter_id=actor.chatter_id if actor else None))
        if time.monotonic() - _last_prune >= PRUNE_EVERY_S:
            _last_prune = time.monotonic()
            await prune()
    except OperationalError as exc:
        if "no such table" not in str(exc):
            log.exception("request_failures flush failed (%d buckets dropped)", len(rows))
        elif not _warned_missing:
            _warned_missing = True
            log.warning("request_failures table missing (%d buckets dropped): run migrations", len(rows))
    except Exception:
        log.exception("request_failures flush failed (%d buckets dropped)", len(rows))
    return len(rows)


async def drain() -> int:
    return await flush(before=datetime.max)


async def prune() -> int:
    cutoff = _now() - RETAIN
    async with get_session() as s:
        if (await s.execute(select(RequestFailure.last_at).where(RequestFailure.last_at < cutoff).limit(1))).first() is None:
            return 0
        res = await s.execute(delete(RequestFailure).where(RequestFailure.last_at < cutoff))
        return res.rowcount or 0
