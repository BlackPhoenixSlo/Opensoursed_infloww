from __future__ import annotations

import hashlib
import logging
import math
import time
from typing import Any, Awaitable, Callable

import of_pacing
import relay_cache
import relay_coalesce

log = logging.getLogger("of-relay.online_ids")

NS = "online_ids"
CAP = 100
TTL_S = 120.0
FAIL_HOLD_S = 300.0
STARTUP_SPREAD_S = 120
READ_BUDGET_S = 3.0

_t0 = time.monotonic()
MAX_AGE_S = 2 * FAIL_HOLD_S
relay_cache.retain(NS, expired_for=MAX_AGE_S - TTL_S, failures_for=FAIL_HOLD_S)


def _startup_slot(aid: str) -> int:
    return int(hashlib.sha1(aid.encode()).hexdigest()[:8], 16) % STARTUP_SPREAD_S


def _kept(aid: str, retry_after: float | None = None) -> dict[str, Any]:
    last = relay_cache.peek_with_expiry(NS, aid, ())
    if last is not None:
        value, expires_at = last
        age = time.monotonic() - expires_at + TTL_S
        if age < MAX_AGE_S:
            return {**value, "stale": True, "age_s": age,
                    "retry_after_s": math.ceil(min(TTL_S, MAX_AGE_S - age))}
    pending = {"ids": [], "fans": [], "capped": False, "pending": True}
    if retry_after is not None:
        pending["retry_after_s"] = math.ceil(retry_after)
    return pending


async def read(aid: str, fetch_rows: Callable[[], Awaitable[list[dict]]]) -> dict[str, Any]:
    if (hit := relay_cache.peek_fresh(NS, aid, ())) is not None:
        return hit
    now = time.monotonic()
    if (startup_wait := _t0 + _startup_slot(aid) - now) > 0:
        return _kept(aid, startup_wait)
    failed_at = relay_cache.last_failure_at(NS, aid, ())
    if failed_at is not None and (failure_wait := failed_at + FAIL_HOLD_S - now) > 0:
        return _kept(aid, failure_wait)
    if of_pacing.cooling(aid):
        return _kept(aid)

    async def _fetch() -> dict[str, Any]:
        rows = await relay_coalesce.coalesce((NS, aid), fetch_rows)
        rows = [f for f in rows if f.get("id") is not None]
        fans = [{"id": str(f["id"]), "name": f.get("name"), "username": f.get("username"), "avatar": f.get("avatar")}
                for f in rows[:CAP]]
        return {"ids": [f["id"] for f in fans], "fans": fans, "capped": len(rows) > CAP}

    try:
        out = await relay_cache.get_or_fetch(NS, aid, (), ttl_seconds=TTL_S, fetcher=_fetch)
    except Exception as e:
        log.info("online_ids_failed account=%s hold_s=%.0f err=%s", aid, FAIL_HOLD_S, type(e).__name__)
        kept = _kept(aid, FAIL_HOLD_S)
        if not kept.get("pending"):
            return kept
        raise
    return out
