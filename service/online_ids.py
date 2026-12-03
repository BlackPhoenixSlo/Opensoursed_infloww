from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import time
from typing import Any, Awaitable, Callable

import of_pacing
import platforms
import relay_cache
import relay_coalesce
import relay_host
import transaction_ingest

log = logging.getLogger("of-relay.online_ids")

NS = "online_ids"
CAP = 100
TTL_S = 120.0
FAIL_HOLD_S = 300.0
STARTUP_SPREAD_S = 120
READ_BUDGET_S = 3.0
MAX_AGE_S = 1200.0
REFRESH_RETRY_S = 2
WARM_S = 900
WARM_TICK_S = 30.0
WARM_PAGE = 20

_t0 = time.monotonic()
relay_cache.retain(NS, expired_for=MAX_AGE_S, failures_for=FAIL_HOLD_S)
_refreshing: dict[str, asyncio.Task] = {}
_warmed_period: dict[str, int] = {}


def _slot(aid: str, spread: int) -> int:
    return int(hashlib.sha1(aid.encode()).hexdigest()[:8], 16) % spread


def _startup_slot(aid: str) -> int:
    return _slot(aid, STARTUP_SPREAD_S)


def shape(rows: list[dict] | None, *, partial: bool = False) -> dict[str, Any]:
    rows = [f for f in rows or () if isinstance(f, dict) and f.get("id") is not None]
    fans = [{"id": str(f["id"]), "name": f.get("name"), "username": f.get("username"), "avatar": f.get("avatar")}
            for f in rows[:CAP]]
    out: dict[str, Any] = {"ids": [f["id"] for f in fans], "fans": fans, "capped": len(rows) > CAP}
    if partial:
        out["partial"] = True
    return out


def store(aid: str, rows: list[dict] | None, *, partial: bool = False) -> None:
    now = time.monotonic()
    relay_cache.put(NS, aid, (), shape(rows, partial=partial), now if partial else now + TTL_S)


def _aged(aid: str) -> tuple[dict[str, Any], float] | None:
    last = relay_cache.peek_with_expiry(NS, aid, ())
    if last is None:
        return None
    value, expires_at = last
    return value, time.monotonic() - expires_at + (0.0 if value.get("partial") else TTL_S)


def written_age(aid: str) -> float | None:
    last = _aged(aid)
    return None if last is None else last[1]


def _kept(aid: str, retry_after: float | None = None) -> dict[str, Any]:
    last = _aged(aid)
    if last is not None and last[1] < MAX_AGE_S:
        value, age = last
        return {**value, "stale": True, "age_s": age,
                "retry_after_s": math.ceil(min(TTL_S, MAX_AGE_S - age))}
    pending = {"ids": [], "fans": [], "capped": False, "pending": True}
    if retry_after is not None:
        pending["retry_after_s"] = math.ceil(retry_after)
    return pending


def _fetcher(aid: str, fetch_rows: Callable[[], Awaitable[list[dict]]]) -> Callable[[], Awaitable[dict[str, Any]]]:
    async def _fetch() -> dict[str, Any]:
        return shape(await relay_coalesce.coalesce((NS, aid), fetch_rows))
    return _fetch


def _refresh(aid: str, fetch_rows: Callable[[], Awaitable[list[dict]]]) -> None:
    task = _refreshing.get(aid)
    if task is not None and not task.done():
        return

    async def _run() -> None:
        try:
            await relay_cache.get_or_fetch(NS, aid, (), ttl_seconds=TTL_S, fetcher=_fetcher(aid, fetch_rows))
        except Exception as e:  # noqa: BLE001 — the kept list stays; the failure hold paces the next try
            log.info("online_ids_failed account=%s hold_s=%.0f err=%s", aid, FAIL_HOLD_S, type(e).__name__)
        finally:
            if _refreshing.get(aid) is asyncio.current_task():
                _refreshing.pop(aid, None)

    _refreshing[aid] = asyncio.create_task(_run(), name=f"online-ids-refresh-{aid}")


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

    last = _aged(aid)
    if last is not None and last[1] < MAX_AGE_S:
        _refresh(aid, fetch_rows)
        value, age = last
        return {**value, "stale": True, "age_s": age, "refreshing": True, "retry_after_s": REFRESH_RETRY_S}

    try:
        out = await relay_cache.get_or_fetch(NS, aid, (), ttl_seconds=TTL_S, fetcher=_fetcher(aid, fetch_rows))
    except Exception as e:
        log.info("online_ids_failed account=%s hold_s=%.0f err=%s", aid, FAIL_HOLD_S, type(e).__name__)
        kept = _kept(aid, FAIL_HOLD_S)
        if not kept.get("pending"):
            return kept
        raise
    return out


def _warm_page(aid: str) -> list[dict]:
    client = relay_host.load_client(aid)
    with relay_host.priority_lane_background(aid):
        return client.iter_online_subscribers(max_fans=WARM_PAGE, page_size=WARM_PAGE)


async def warm_one(aid: str) -> str:
    if platforms.lack_refusal(aid, platforms.Lack.ONLINE_SUBSCRIBERS):
        return "lacks"
    if (age := written_age(aid)) is not None and age < WARM_S:
        return "recent"
    if of_pacing.cooling(aid):
        return "cooling"
    failed_at = relay_cache.last_failure_at(NS, aid, ())
    if failed_at is not None and time.monotonic() - failed_at < FAIL_HOLD_S:
        return "held"
    started = time.monotonic()
    try:
        rows = await of_pacing.walk(aid, "online_warm", lambda: asyncio.to_thread(_warm_page, aid))
    except Exception as e:  # noqa: BLE001 — the next period tries again
        log.info("online_ids_warm_failed account=%s err=%s", aid, type(e).__name__)
        return "failed"
    if (age := written_age(aid)) is not None and age < time.monotonic() - started:
        return "overtaken"
    store(aid, rows, partial=len(rows or ()) >= WARM_PAGE)
    return "warmed"


async def warm_tick() -> None:
    now = time.monotonic()
    for aid in await transaction_ingest.live_account_ids():
        period = math.floor((now - _t0 - _slot(aid, WARM_S)) / WARM_S)
        if period < 0 or _warmed_period.get(aid, -1) >= period:
            continue
        _warmed_period[aid] = period
        try:
            result = await warm_one(aid)
        except Exception:  # noqa: BLE001 — one Creator never stops the others
            log.warning("online_ids_warm_failed account=%s", aid, exc_info=True)
            continue
        log.info("online_ids_warm account=%s result=%s", aid, result)
