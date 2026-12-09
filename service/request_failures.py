from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.exc import OperationalError

import proxies as proxy_registry
from db.engine import get_session
from db.models import RequestFailure

log = logging.getLogger("of-relay.request_failures")

FLUSH_EVERY_S = 60
PRUNE_EVERY_S = 60 * 60
RETAIN = timedelta(days=30)
MAX_KEYS = 5000
DETAIL_MAX = 300
_OVERFLOW = (None, None, "-", "(overflow)", 0)

_buckets: dict[tuple, dict] = {}
_last_flush = time.monotonic()
_last_prune = time.monotonic()
_tasks: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.utcnow()


def wanted(method: str, status: int, *, has_actor: bool) -> bool:
    if status < 400:
        return False
    if status == 404 and method in ("GET", "HEAD"):
        return False
    return has_actor or status not in (401, 403)


def record(employee_id: int | None, account_id: str | None, method: str, path: str, status: int,
           detail: str | None) -> None:
    now = _now()
    minute = now.replace(second=0, microsecond=0)
    key = (minute, employee_id, (account_id or None) and account_id[:64], method[:8], path[:200], status)
    if key not in _buckets and len(_buckets) >= MAX_KEYS:
        key, detail = (minute, *_OVERFLOW), None
    b = _buckets.get(key)
    if b is None:
        if detail:
            detail = (proxy_registry.scrub_pool_secrets(detail) or "")[:DETAIL_MAX] or None
        _buckets[key] = {"first_at": now, "last_at": now, "count": 1, "detail": detail}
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


async def flush(before: datetime | None = None) -> int:
    global _last_prune
    cutoff = before or _now().replace(second=0, microsecond=0)
    due = [k for k in _buckets if k[0] < cutoff]
    rows = [(k, _buckets.pop(k)) for k in due]
    try:
        if rows:
            async with get_session() as s:
                for (_m, emp, acct, method, path, status), b in rows:
                    s.add(RequestFailure(first_at=b["first_at"], last_at=b["last_at"], employee_id=emp,
                                         account_id=acct, method=method, path=path, status=status,
                                         count=b["count"], detail=b["detail"]))
        if time.monotonic() - _last_prune >= PRUNE_EVERY_S:
            _last_prune = time.monotonic()
            await prune()
    except OperationalError as exc:
        if "no such table" not in str(exc):
            log.exception("request_failures flush failed (%d buckets dropped)", len(rows))
    except Exception:
        log.exception("request_failures flush failed (%d buckets dropped)", len(rows))
    return len(rows)


async def drain() -> int:
    return await flush(before=datetime.max)


async def prune() -> int:
    async with get_session() as s:
        res = await s.execute(delete(RequestFailure).where(RequestFailure.last_at < _now() - RETAIN))
        return res.rowcount or 0
