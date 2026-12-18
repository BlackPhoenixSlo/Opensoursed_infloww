from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Collection, Sequence

from sqlalchemy import select

import account_health
import accounts as account_registry
import client_pool
import model_card_snapshot as mcs
import of_stats_daily as osd
import platforms
from cadence import boot_grace
from db.engine import get_session
from db.models import Account

log = logging.getLogger("of-relay.model_card_refresh")

PROFILE_TTL_S = 30 * 60
COUNTS_TTL_S = 20 * 60
MANUAL_COOLDOWN_S = 60
RETRY_BACKOFF_S = 5 * 60
MAX_CONCURRENCY = 2
MAX_QUEUE = 256
TICK_S = 60.0
BOOT_GRACE_S = 90.0
BACKFILL_DAYS = 30

_INFLIGHT: dict[tuple[str, str], asyncio.Task[Any]] = {}
_LAST_DISPATCH: dict[tuple[str, str], float] = {}
_LAST_MANUAL: dict[str, float] = {}
_BURST_DEDUPE_S = 5.0
_SEM: asyncio.Semaphore | None = None
FIELD_METHOD = {"profile": "me", "active": "subscription_counts_all", "new_fans": "subscribers_chart"}


def enabled() -> bool:
    return os.environ.get("MODEL_CARD_REFRESH_OFF", "").strip().lower() not in ("1", "true", "yes")


def _sem() -> asyncio.Semaphore:
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(MAX_CONCURRENCY)
    return _SEM


def stagger_offset_s(account_id: str, period_s: int = COUNTS_TTL_S) -> int:
    h = int.from_bytes(hashlib.blake2b(account_id.encode(), digest_size=4).digest(), "big")
    return h % max(1, period_s)


def is_refreshing(account_id: str) -> bool:
    return any(aid == account_id and not t.done() for (aid, _), t in list(_INFLIGHT.items()))


def _parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


def _is_stale(ts_iso: str | None, ttl_s: int, now: datetime) -> bool:
    dt = _parse_iso(ts_iso)
    if dt is None:
        return True
    return (now - dt).total_seconds() >= ttl_s


def _retry_blocked(snap: dict[str, Any] | None, now: datetime) -> bool:
    if not snap:
        return False
    ra = _parse_iso(snap.get("retry_after"))
    return ra is not None and now < ra


def stale_fields(
    snap: dict[str, Any] | None,
    *,
    supported: Collection[str],
    now: datetime,
    force: bool = False,
) -> tuple[str, ...]:
    if _retry_blocked(snap, now):
        return ()
    fields: list[str] = []
    if "profile" in supported and (force or not snap or _is_stale(snap.get("profile_at"), PROFILE_TTL_S, now)):
        fields.append("profile")
    if "active" in supported and (force or not snap or _is_stale(snap.get("active_at"), COUNTS_TTL_S, now)):
        fields.append("active")
    if "new_fans" in supported:
        today_iso = now.date().isoformat()
        if (
            force
            or not snap
            or snap.get("today_day") != today_iso
            or _is_stale(snap.get("today_at"), COUNTS_TTL_S, now)
        ):
            fields.append("new_fans")
    return tuple(fields)


async def _refresh_field(account_id: str, field: str, *, backfill_days: int = BACKFILL_DAYS) -> bool:
    if await account_health.is_session_dead(account_id) or await account_health.is_deactivated(account_id):
        return False
    async with _sem():
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        try:
            saved = await _fetch_and_save(account_id, field, now, backfill_days)
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
            backoff = RETRY_BACKOFF_S * 2 if status == 429 else RETRY_BACKOFF_S
            await mcs.record_attempt(account_id, retry_after=now + timedelta(seconds=backoff), now=now)
            log.debug("model_card_refresh failed account=%s field=%s: %s", account_id, field, exc)
            return False
        if not saved:
            await mcs.record_attempt(account_id, retry_after=now + timedelta(seconds=RETRY_BACKOFF_S), now=now)
            log.debug("model_card_refresh unparseable reply account=%s field=%s", account_id, field)
        return saved


async def _fetch_and_save(account_id: str, field: str, now: datetime, backfill_days: int) -> bool:
    client = await asyncio.to_thread(client_pool.get, account_id)
    if field == "profile":
        raw = await asyncio.to_thread(client.me)
        return await mcs.save_profile(account_id, raw, now=now)
    if field == "active":
        raw = await asyncio.to_thread(client.subscription_counts_all)
        return await mcs.save_active_fans(account_id, raw, now=now)
    if field == "new_fans":
        today = now.date()
        first = today - timedelta(days=backfill_days)
        pts, header_total = await asyncio.to_thread(osd.fetch_new_fans_blocking, client, first, today)
        today_iso = today.isoformat()
        saved = False
        if pts is not None:
            hist = {d: c for d, c in pts.items() if d < today_iso}
            if hist:
                await osd.save_new_fans_days(account_id, hist, now=now)
                saved = True
            if today_iso in pts:
                await mcs.save_today_new_fans(account_id, today_iso, pts[today_iso], now=now)
                saved = True
            elif header_total is not None:
                today_val = max(0, header_total - sum(hist.values()))
                await mcs.save_today_new_fans(account_id, today_iso, today_val, now=now)
                saved = True
        return saved
    return False


def schedule_field(account_id: str, field: str, *, force: bool = False) -> asyncio.Task[Any] | None:
    if not enabled() or not account_id:
        return None
    key = (account_id, field)
    cur = _INFLIGHT.get(key)
    if cur is not None and not cur.done():
        return cur
    mono = time.monotonic()
    if not force and mono - _LAST_DISPATCH.get(key, 0.0) < _BURST_DEDUPE_S:
        return None
    if len(_INFLIGHT) >= MAX_QUEUE:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    _LAST_DISPATCH[key] = mono
    task = loop.create_task(_refresh_field(account_id, field))
    _INFLIGHT[key] = task
    task.add_done_callback(lambda _t, k=key: _INFLIGHT.pop(k, None))
    return task


async def _eligible_accounts(account_ids: Sequence[str] | None = None) -> list[tuple[str, frozenset[str]]]:
    async with get_session() as s:
        q = select(Account.id)
        if account_ids is not None:
            ids = list(dict.fromkeys(a for a in account_ids if a))
            if not ids:
                return []
            q = q.where(Account.id.in_(ids))
        rows = (await s.execute(q)).scalars().all()
    with_session = {m["id"] for m in await asyncio.to_thread(account_registry.list_accounts) if m.get("has_session")}
    out: list[tuple[str, frozenset[str]]] = []
    for aid in rows:
        if aid not in with_session:
            continue
        if await account_health.is_session_dead(aid) or await account_health.is_deactivated(aid):
            continue
        fields = frozenset(f for f, method in FIELD_METHOD.items() if platforms.lacks_reason(aid, method) is None)
        if fields:
            out.append((aid, fields))
    return out


async def enqueue_stale(
    account_ids: Sequence[str],
    *,
    snapshots: dict[str, dict[str, Any]] | None = None,
    force: bool = False,
    now: datetime | None = None,
) -> list[tuple[str, str]]:
    if not enabled():
        return []
    eligible = await _eligible_accounts(account_ids)
    if not eligible:
        return []
    cur_now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    snaps = snapshots if snapshots is not None else await mcs.load_snapshots([aid for aid, _ in eligible])
    scheduled: list[tuple[str, str]] = []
    mono = time.monotonic()
    for aid, supported in eligible:
        if force:
            if mono - _LAST_MANUAL.get(aid, 0.0) < MANUAL_COOLDOWN_S:
                continue
            _LAST_MANUAL[aid] = mono
        for field in stale_fields(snaps.get(aid), supported=supported, now=cur_now, force=force):
            if schedule_field(aid, field, force=force) is not None:
                scheduled.append((aid, field))
    return scheduled


async def tick(*, now: datetime | None = None) -> list[tuple[str, str]]:
    if not enabled():
        return []
    eligible = await _eligible_accounts()
    if not eligible:
        return []
    cur_now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    snaps = await mcs.load_snapshots([aid for aid, _ in eligible])
    slot_now = int(cur_now.timestamp()) % COUNTS_TTL_S
    scheduled: list[tuple[str, str]] = []
    for aid, supported in eligible:
        snap = snaps.get(aid)
        fields = stale_fields(snap, supported=supported, now=cur_now)
        if not fields:
            continue
        if snap is not None:
            offset = stagger_offset_s(aid, COUNTS_TTL_S)
            if (slot_now - offset) % COUNTS_TTL_S > int(TICK_S * 2):
                continue
        for field in fields:
            if schedule_field(aid, field) is not None:
                scheduled.append((aid, field))
    return scheduled


async def run_loop() -> None:
    await boot_grace(BOOT_GRACE_S, name="model-card-refresh")
    while True:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("model-card-refresh tick failed")
        await asyncio.sleep(TICK_S)
