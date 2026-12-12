from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import time
from threading import Event
from typing import Any, Awaitable, Callable

import of_call_counter
import of_pacing
import of_paging
import platforms
import relay_cache
import relay_coalesce
import relay_host
import transaction_ingest
from of_client import OFClient

log = logging.getLogger("of-relay.online_ids")

NS = "online_ids"
CAP = 100
TTL_S = 120.0
FAIL_HOLD_S = 300.0
STARTUP_SPREAD_S = 120
READ_BUDGET_S = 3.0
MAX_AGE_S = 1200.0
REFRESH_RETRY_S = 2
COOLING_RETRY_S = 30
WARM_S = 900
WARM_TICK_S = 30.0
WARM_PAGE = 20

_t0 = time.monotonic()
relay_cache.retain(NS, expired_for=MAX_AGE_S, failures_for=FAIL_HOLD_S)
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


def write_fence(aid: str):
    return relay_cache.write_fence(NS, aid, ())


def store(aid: str, rows: list[dict] | None, *, has_more: bool, fence: int | None = None) -> bool:
    value = {**shape(rows, partial=has_more), "written_at": time.monotonic()}
    return relay_cache.put(NS, aid, (), value, ttl_seconds=TTL_S, fence=fence, provisional=has_more)


def store_nudge_scan(aid: str, rows: list[dict] | None, *, limit: int, fence: int) -> bool:
    return store(aid, rows, has_more=limit <= CAP and len(rows or ()) >= limit, fence=fence)


def _age(value: dict[str, Any]) -> float:
    return time.monotonic() - value["written_at"]


def _with_age(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value, age_s=_age(value))
    del out["written_at"]
    return out


def _aged(aid: str) -> dict[str, Any] | None:
    last = relay_cache.peek(NS, aid, ())
    return None if last is None else _with_age(last)


def written_age(aid: str) -> float | None:
    value = relay_cache.peek(NS, aid, ())
    return None if value is None else _age(value)


def _kept(aid: str, retry_after: float | None = None) -> dict[str, Any]:
    last = _aged(aid)
    if last is not None and last["age_s"] < MAX_AGE_S:
        return {**last, "stale": True,
                "retry_after_s": math.ceil(min(TTL_S, MAX_AGE_S - last["age_s"]))}
    pending = {"ids": [], "fans": [], "capped": False, "pending": True}
    if retry_after is not None:
        pending["retry_after_s"] = math.ceil(retry_after)
    return pending


def _fetcher(aid: str, fetch_rows: Callable[[], Awaitable[list[dict]]]) -> Callable[[], Awaitable[dict[str, Any]]]:
    async def _fetch() -> dict[str, Any]:
        rows = await relay_coalesce.coalesce((NS, aid), fetch_rows)
        return {**shape(rows), "written_at": time.monotonic()}
    return _fetch


async def read(aid: str, fetch_rows: Callable[[], Awaitable[list[dict]]]) -> dict[str, Any]:
    if (hit := relay_cache.peek_fresh(NS, aid, ())) is not None:
        return _with_age(hit)
    now = time.monotonic()
    if (startup_wait := _t0 + _startup_slot(aid) - now) > 0:
        return _kept(aid, startup_wait)
    failed_at = relay_cache.last_failure_at(NS, aid, ())
    if failed_at is not None and (failure_wait := failed_at + FAIL_HOLD_S - now) > 0:
        return _kept(aid, failure_wait)
    if of_pacing.cooling(aid):
        return _kept(aid, COOLING_RETRY_S)

    age = written_age(aid)
    kept = age is not None and age < MAX_AGE_S
    try:
        out = await relay_cache.get_or_fetch(
            NS, aid, (), ttl_seconds=TTL_S, fetcher=_fetcher(aid, fetch_rows),
            stale_while_revalidate=MAX_AGE_S if kept else 0.0,
        )
    except Exception as e:
        log.info("online_ids_failed account=%s hold_s=%.0f err=%s", aid, FAIL_HOLD_S, type(e).__name__)
        fallback = _kept(aid, FAIL_HOLD_S)
        if not fallback.get("pending"):
            return fallback
        raise
    reply = _with_age(out)
    if kept:
        return {**reply, "stale": True, "refreshing": True, "retry_after_s": REFRESH_RETRY_S}
    return reply


def _warm_page(aid: str, client: OFClient, stop: Event) -> tuple[list[dict], bool]:
    def attempt():
        if stop.is_set():
            raise of_pacing.ReadPacingExpired()
        with relay_host.priority_lane_background(aid):
            if stop.is_set():
                raise of_pacing.ReadPacingExpired()
            return client.subscribers(limit=WARM_PAGE, offset=0, online=True)

    with of_pacing.read_budget(READ_BUDGET_S), of_call_counter.caller("walk:online_warm"):
        page = of_pacing.absorb_429(aid, attempt, prio=of_pacing.BACKGROUND)
    if isinstance(page, list):
        return of_paging.page_items(page), len(page) >= WARM_PAGE
    if isinstance(page, dict) and isinstance(page.get("list"), list):
        return of_paging.page_items(page), bool(page.get("hasMore"))
    raise ValueError(f"subscribers page is {type(page).__name__}")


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
    stop = Event()
    client = None
    with write_fence(aid) as fence:
        try:
            client = await asyncio.to_thread(relay_host.load_client, aid)
            rows, has_more = await asyncio.to_thread(_warm_page, aid, client, stop)
            written = store(aid, rows, has_more=has_more, fence=fence)
        except Exception as e:  # noqa: BLE001 — the next period tries again
            await relay_host.flag_dead_session(aid, e, "online_warm", client)
            log.info("online_ids_warm_failed account=%s err=%s", aid, type(e).__name__)
            return "failed"
        finally:
            stop.set()
    return "warmed" if written else "overtaken"


async def warm_tick() -> None:
    try:
        async with asyncio.timeout(WARM_TICK_S):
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
    except TimeoutError:
        log.info("online_ids_warm_tick_timed_out budget_s=%.0f", WARM_TICK_S)
