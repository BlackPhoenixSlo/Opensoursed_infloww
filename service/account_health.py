from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, NamedTuple

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.engine import get_session
from db.models import AccountHealth
import permission_cache

log = logging.getLogger("of-relay.account-health")


class _HealthRow(NamedTuple):
    deactivated_at: datetime | None
    session_dead_at: datetime | None
    session_dead_reason: str | None
    last_probe_at: datetime | None


_health_cache = permission_cache.TableCache(frozenset({"account_health"}))


async def _health_snapshot() -> dict[str, _HealthRow]:
    key = ("all",)
    if (hit := _health_cache.get(key)) is not None:
        return hit
    gen = _health_cache.generation()
    async with get_session() as s:
        rows = (await s.execute(
            select(
                AccountHealth.account_id,
                AccountHealth.deactivated_at,
                AccountHealth.session_dead_at,
                AccountHealth.session_dead_reason,
                AccountHealth.last_probe_at,
            )
        )).all()
    snap = {
        aid: _HealthRow(deact, dead_at, reason, last_probe)
        for aid, deact, dead_at, reason, last_probe in rows
    }
    _health_cache.store(key, snap, gen)
    return snap


# Strict: only wrong_user (301), otp_required (101), no_session and a dead Fanvue grant flag an account; transient 429/5xx must never pause a healthy one.
# 101 = OF re-inits auth and never retries; 105 is a per-request step-up, not session death.
def is_session_dead_error(exc: BaseException) -> str | None:
    from fanvue_backend import FanvueAuthDead, safe_code, superseded
    from of_client import OFAPIError

    if isinstance(exc, FanvueAuthDead):
        return None if superseded(exc) else safe_code(exc.code) or "reauth_required"
    if isinstance(exc, OFAPIError) and "Wrong user" in str(exc):
        return "wrong_user"
    if isinstance(exc, OFAPIError) and _wants_otp(exc):
        return "otp_required"
    if isinstance(exc, FileNotFoundError) and "no captured session" in str(exc):
        return "no_session"
    return None


def still_current(exc: BaseException | None) -> Callable[[], bool] | None:
    from fanvue_backend import FanvueAuthDead, superseded

    return (lambda: not superseded(exc)) if isinstance(exc, FanvueAuthDead) else None


def _wants_otp(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) if response is not None else None
    if status is None:
        head = str(exc).split(" ", 1)[0]
        status = int(head) if head.isdigit() else None
    if status != 400:
        return False
    body = None
    try:
        body = exc.response.json() if getattr(exc, "response", None) is not None else None
    except Exception:
        body = None
    if body is None:
        message = str(exc)
        start = message.find("{")
        try:
            body, _ = json.JSONDecoder().raw_decode(message, start) if start >= 0 else (None, 0)
        except ValueError:
            return False
    err = body.get("error") if isinstance(body, dict) else None
    payload = err.get("payload") if isinstance(err, dict) else None
    return isinstance(payload, dict) and err.get("code") == 101 and "otpState" in payload


async def is_session_dead(account_id: str) -> bool:
    row = (await _health_snapshot()).get(account_id)
    return row is not None and row.session_dead_at is not None


async def mark_session_dead(account_id: str, reason: str, *, current: Callable[[], bool] | None = None) -> bool:
    # Shielded: later callers' claims match nothing, so a cancelled winner would leave the episode untold.
    return await asyncio.shield(_claim_session_dead(account_id, reason, current or (lambda: True)))


# First statement is a write so the txn holds SQLite's write lock; the conditional UPDATE then matches exactly one caller.
async def _claim_session_dead(account_id: str, reason: str, current: Callable[[], bool]) -> bool:
    now = datetime.utcnow()
    async with get_session() as s:
        await s.execute(sqlite_insert(AccountHealth).values(account_id=account_id)
                        .on_conflict_do_nothing(index_elements=["account_id"]))
        if not current():
            await s.rollback()
            return False
        # While dead, the first reason stays: it is the one the owner was told.
        newly = (await s.execute(
            update(AccountHealth)
            .where(AccountHealth.account_id == account_id, AccountHealth.session_dead_at.is_(None))
            .values(session_dead_at=now, session_dead_reason=reason, last_probe_at=None)
        )).rowcount == 1
        if newly:
            _announce(s, "session_dead", account_id, dead=True, reason=reason)
    if newly:
        import relay_cache
        relay_cache.invalidate("health_probe", str(account_id))
    if newly and current():
        from notifications_api import notify_session_dead
        await notify_session_dead(account_id, reason, now)
    return newly


async def clear_session_dead(account_id: str, *, reasons: frozenset[str] | None = None) -> bool:
    async with get_session() as s:
        only = () if reasons is None else (AccountHealth.session_dead_reason.in_(reasons),)
        cleared = (await s.execute(
            update(AccountHealth)
            .where(AccountHealth.account_id == account_id, AccountHealth.session_dead_at.is_not(None), *only)
            .values(session_dead_at=None, session_dead_reason=None, last_probe_at=None)
        )).rowcount == 1
        if cleared:
            _announce(s, "session_dead", account_id, dead=False, reason=None)
    if cleared:
        import relay_cache
        relay_cache.invalidate("health_probe", str(account_id))
    return cleared


def _announce(s, event_type: str, account_id: str, **fields: object) -> None:
    import events
    events.on_commit(s, event_type, account_id=account_id, **fields)



# In-process mirror: OFClient._http_call runs in worker threads and cannot await the DB.
_writes_off: frozenset[str] = frozenset()


def refuses_writes(account_id: str) -> bool:
    return str(account_id) in _writes_off


def write_gate_snapshot() -> frozenset[str]:
    return _writes_off


async def load_write_gate() -> None:
    global _writes_off
    _writes_off = frozenset(await deactivated_ids())


async def deactivated_since(account_id: str) -> datetime | None:
    row = (await _health_snapshot()).get(account_id)
    return row.deactivated_at if row is not None else None


async def is_deactivated(account_id: str) -> bool:
    return await deactivated_since(account_id) is not None


async def deactivated_ids() -> set[str]:
    snap = await _health_snapshot()
    return {aid for aid, row in snap.items() if row.deactivated_at is not None}


async def unscannable_ids() -> set[str]:
    snap = await _health_snapshot()
    return {aid for aid, row in snap.items() if row.deactivated_at is not None or row.session_dead_at is not None}


async def is_unscannable(account_id: str) -> bool:
    row = (await _health_snapshot()).get(account_id)
    return row is not None and (row.deactivated_at is not None or row.session_dead_at is not None)


async def deactivate(account_id: str) -> bool:
    async with get_session() as s:
        row = (await s.execute(
            select(AccountHealth).where(AccountHealth.account_id == account_id)
        )).scalar_one_or_none()
        if row is not None and row.deactivated_at is not None:
            return False
        if row is None:
            s.add(AccountHealth(account_id=account_id, deactivated_at=datetime.utcnow()))
        else:
            row.deactivated_at = datetime.utcnow()
        _announce(s, "account_active", account_id, active=False)
    global _writes_off
    _writes_off = _writes_off | {account_id}
    return True


async def activate(account_id: str) -> datetime | None:
    async with get_session() as s:
        row = (await s.execute(
            select(AccountHealth).where(AccountHealth.account_id == account_id)
        )).scalar_one_or_none()
        if row is None or row.deactivated_at is None:
            return None
        since = row.deactivated_at
        row.deactivated_at = None
        _announce(s, "account_active", account_id, active=True)
    global _writes_off
    _writes_off = _writes_off - {account_id}
    return since


@dataclass(frozen=True, slots=True)
class DeadSession:

    at: str | None = None
    reason: str | None = None


# Typed row, not dict: a mistyped key would render a paused account as healthy.
NO_DEAD_SESSION = DeadSession()


async def dead_session_map() -> dict[str, DeadSession]:
    snap = await _health_snapshot()
    return {
        aid: DeadSession(at=row.session_dead_at.isoformat() + "Z", reason=row.session_dead_reason)
        for aid, row in snap.items()
        if row.session_dead_at is not None
    }


# Widening ladder: probing weeks-dead sessions every base interval is pointless; a re-capture clears the flag directly.
_PROBE_BACKOFF: tuple[tuple[timedelta, int], ...] = (
    (timedelta(hours=1), 1),
    (timedelta(days=1), 3),
    (timedelta(days=7), 6),
    (timedelta.max, 36),
)


def probe_interval_s(base_interval_s: int, dead_for: timedelta) -> int:
    return base_interval_s * next(
        mult for horizon, mult in _PROBE_BACKOFF if dead_for < horizon
    )


async def due_probe_ids(base_interval_s: int) -> list[str]:
    now = datetime.utcnow()
    snap = await _health_snapshot()
    due: list[str] = []
    for aid, row in snap.items():
        # A deactivated Creator gets no OF call at all, the probe included.
        if row.session_dead_at is None or row.deactivated_at is not None:
            continue
        if row.last_probe_at is None:
            due.append(aid)
            continue
        wait_s = probe_interval_s(base_interval_s, now - row.session_dead_at)
        if (now - row.last_probe_at).total_seconds() >= wait_s:
            due.append(aid)
    return due


async def stamp_probe(account_id: str) -> None:
    async with get_session() as s:
        await s.execute(
            update(AccountHealth)
            .where(AccountHealth.account_id == account_id)
            .values(last_probe_at=datetime.utcnow())
        )
