from __future__ import annotations

import asyncio
import logging
import weakref
from datetime import datetime, timedelta

from sqlalchemy import and_, case, delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.engine import delete_if_any, get_session
from db.models import Fan, FanLease

log = logging.getLogger("of-relay.automation")

# Held for the WHOLE send and not released on success, so the TTL must clear the worst LLM+send latency or a second automation steals the fan.
_LEASE_TTL_S = 900
# After a confirmed send every sender skips the fan BEFORE the lease: the cross-tick anti-double-message guard. Chat senders use a shorter one.
_FAN_COOLDOWN_S = 600
_TASK_LEASES: weakref.WeakKeyDictionary[
    asyncio.Task, dict[tuple[str, int], tuple[str, datetime, datetime]]
] = weakref.WeakKeyDictionary()



# A live lease blocks every kind regardless of priority; priority only orders who tries first.
async def acquire_fan_lease(
    account_id: str,
    fan_id: int,
    automation_kind: str,
    *,
    ttl_s: int = _LEASE_TTL_S,
) -> bool:
    now = datetime.utcnow()
    until = now + timedelta(seconds=ttl_s)
    stmt = (
        sqlite_insert(FanLease)
        .values(
            account_id=str(account_id),
            fan_id=int(fan_id),
            automation_kind=automation_kind,
            leased_until=until,
            acquired_at=now,
        )
        .on_conflict_do_update(
            index_elements=["account_id", "fan_id"],
            set_={
                "automation_kind": automation_kind,
                "leased_until": until,
                "acquired_at": now,
            },
            where=FanLease.leased_until <= now,
        )
    )
    async with get_session() as s:
        res = await s.execute(stmt)
        got = (res.rowcount or 0) > 0
    if got:
        task = asyncio.current_task()
        if task is not None:
            _TASK_LEASES.setdefault(task, {})[(str(account_id), int(fan_id))] = (
                str(automation_kind), now, until,
            )
        log.debug(
            "fan_lease_acquired account=%s fan=%s kind=%s ttl=%ds",
            account_id, fan_id, automation_kind, ttl_s,
        )
    else:
        log.debug(
            "fan_lease_blocked account=%s fan=%s kind=%s (live lease held)",
            account_id, fan_id, automation_kind,
        )
    return got


# `holder` narrows the DELETE: an expired holder must not tear down a lease a different automation has since acquired.
async def release_fan_lease(account_id: str, fan_id: int, *,
                            holder: str | None = None) -> None:
    aid, fid = str(account_id), int(fan_id)
    conds = [FanLease.account_id == aid, FanLease.fan_id == fid]
    task = asyncio.current_task()
    owned = _TASK_LEASES.get(task, {}).pop((aid, fid), None) if task is not None else None
    if owned is not None and (holder is None or str(holder) == owned[0]):
        conds.extend((
            FanLease.automation_kind == owned[0],
            FanLease.acquired_at == owned[1],
            FanLease.leased_until == owned[2],
        ))
    elif holder is not None:
        conds.append(FanLease.automation_kind == str(holder))
    async with get_session() as s:
        await delete_if_any(s, FanLease, *conds)


async def _sweep_expired_leases() -> int:
    now = datetime.utcnow()
    async with get_session() as s:
        return await delete_if_any(s, FanLease, FanLease.leased_until < now)



# Cooldown is per fan, not per kind: positive durations only ever extend an existing pause, never shorten a longer human/decline/quarantine brake.
# UPSERT: an eligible fan may have no fans row yet, and a bare UPDATE would silently fail to pause.
async def start_fan_cooldown(
    account_id: str, fan_id: int, *, cooldown_s: int = _FAN_COOLDOWN_S, conn=None,
) -> datetime:
    now = datetime.utcnow()
    until = now + timedelta(seconds=cooldown_s)
    paused = (
        case(
            (and_(Fan.automation_paused_until.is_not(None), Fan.automation_paused_until > until),
             Fan.automation_paused_until),
            else_=until,
        )
        if cooldown_s > 0 else until
    )
    stmt = (
        sqlite_insert(Fan)
        .values(
            account_id=str(account_id),
            fan_id=int(fan_id),
            automation_paused_until=until,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=["account_id", "fan_id"],
            set_={"automation_paused_until": paused, "updated_at": now},
        )
        .returning(Fan.automation_paused_until)
    )
    if conn is not None:
        return (await conn.execute(stmt)).scalar_one()
    async with get_session() as s:
        return (await s.execute(stmt)).scalar_one()


# Fresh read, not the gather-time snapshot: a fan paused earlier in the same tick must still be skipped.
async def fan_on_cooldown(account_id: str, fan_id: int) -> bool:
    return int(fan_id) in await fans_on_cooldown(account_id, [fan_id])


async def fans_on_cooldown(account_id: str, fan_ids) -> set[int]:
    ids = [int(f) for f in fan_ids]
    if not ids:
        return set()
    now = datetime.utcnow()
    async with get_session() as s:
        rows = (
            await s.execute(
                select(Fan.fan_id, Fan.automation_paused_until).where(
                    Fan.account_id == str(account_id),
                    Fan.fan_id.in_(ids),
                )
            )
        ).all()
    return {int(f) for f, until in rows if until is not None and until > now}
