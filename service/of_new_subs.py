from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any

import account_health
import accounts as account_registry
import client_pool
import platforms
import settings_api
import sub_cohort
from cadence import boot_grace

log = logging.getLogger("of-relay.of_new_subs")

TTL_S = 30 * 60
TICK_S = 60.0
PAUSE_S = 2.0
BOOT_GRACE_S = 180.0
PAUSE_429_S = 15 * 60
ERROR_RETRY_S = 5 * 60
_TS = "%Y-%m-%d %H:%M:%S"

_counts: dict[str, dict[str, tuple[int, datetime]]] = {}
_retry_at: dict[str, float] = {}
_paused_until = 0.0


def counts(account_id: str) -> dict[str, int]:
    return {k: n for k, (n, _) in _counts.get(account_id, {}).items()}


def parse_count(reply: Any) -> int | None:
    pts = reply.get("subscribes") if isinstance(reply, dict) else None
    if not isinstance(pts, list):
        return None
    total = 0
    for p in pts:
        n = p.get("count") if isinstance(p, dict) else None
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n < 0 or n != int(n):
            return None
        total += int(n)
    return total


def fetch_blocking(client: Any, span: timedelta, now: datetime) -> int | None:
    return parse_count(client.subscribers_chart(start=(now - span).strftime(_TS), end=now.strftime(_TS), by="new"))


def _status(exc: BaseException) -> int | None:
    return getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)


def wanted(covered: datetime | None, now: datetime) -> list[str]:
    return [k for k, span in sub_cohort.WINDOWS
            if k in sub_cohort.OF_CHART_WINDOWS or covered is None or covered > now - span]


def due(account_id: str, keys: list[str], now: datetime) -> list[str]:
    have = _counts.get(account_id, {})
    return [k for k in keys if k not in have or (now - have[k][1]).total_seconds() >= TTL_S]


def _of_creators() -> list[str]:
    return [m["id"] for m in account_registry.list_accounts()
            if m.get("id") and m.get("has_session") and platforms.for_account(m["id"]) is platforms.ONLYFANS]


async def tick(*, now: datetime | None = None, pause_s: float = PAUSE_S) -> int:
    global _paused_until
    if not settings_api.spenders_pct_enabled() or time.monotonic() < _paused_until:
        return 0
    now = now or datetime.utcnow()
    ids = _of_creators()
    cov = await sub_cohort.covered_since(ids)
    stored = 0
    for aid in ids:
        keys = due(aid, wanted(cov.get(aid), now), now)
        if not keys or time.monotonic() < _retry_at.get(aid, 0.0):
            continue
        if await account_health.is_session_dead(aid) or await account_health.is_deactivated(aid):
            continue
        for key in keys:
            try:
                client = await asyncio.to_thread(client_pool.get, aid)
                got = await asyncio.to_thread(fetch_blocking, client, dict(sub_cohort.WINDOWS)[key], now)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if _status(e) == 429:
                    _paused_until = time.monotonic() + PAUSE_429_S
                    log.warning("of_new_subs: 429 account=%s; every Creator waits %ds", aid, PAUSE_429_S)
                    return stored
                _retry_at[aid] = time.monotonic() + ERROR_RETRY_S
                log.info("of_new_subs: chart failed account=%s window=%s: %s", aid, key, e)
                break
            if got is None:
                _retry_at[aid] = time.monotonic() + ERROR_RETRY_S
                log.info("of_new_subs: unparseable chart account=%s window=%s", aid, key)
                break
            _counts.setdefault(aid, {})[key] = (got, now)
            stored += 1
            await asyncio.sleep(pause_s)
    return stored


async def run_loop() -> None:
    await boot_grace(BOOT_GRACE_S, name="of-new-subs")
    while True:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("of-new-subs tick failed")
        await asyncio.sleep(TICK_S)
