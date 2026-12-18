from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Collection, Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import of_wire_slim
from db.engine import get_session
from db.models import ModelCardSnapshot, OfStatsDaily

log = logging.getLogger("of-relay.model_card_snapshot")

_PROFILE_KEYS = ("id", "name", "username", "avatar", "avatarThumbs", "subscribePrice", "isFree")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BG_TASKS: set[asyncio.Task[Any]] = set()
CAPTURE_EVERY_S = 5 * 60
_captured_at: dict[tuple[str, str], float] = {}


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    return now.astimezone(timezone.utc).replace(tzinfo=None) if now.tzinfo else now


def _nonneg_int(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v != int(v) or v < 0:
        return None
    return int(v)


def extract_profile(raw: Any) -> dict[str, Any] | None:
    slim = of_wire_slim.slim_identity_me(raw)
    if not isinstance(slim, dict) or "id" not in slim:
        return None
    out: dict[str, Any] = {}
    for k in _PROFILE_KEYS:
        if k in slim:
            out[k] = slim[k]
    return out if "id" in out else None


def extract_active_fans(raw: Any) -> int | None:
    if not isinstance(raw, dict):
        return None
    subs = raw.get("subscribers")
    if not isinstance(subs, dict) or "active" not in subs:
        return None
    return _nonneg_int(subs.get("active"))


async def save_profile(account_id: str, raw: Any, *, now: datetime | None = None) -> bool:
    if not account_id:
        return False
    prof = extract_profile(raw)
    if prof is None:
        return False
    ts = _utc_now(now)
    payload = json.dumps(prof, separators=(",", ":"), sort_keys=True)
    async with get_session() as s:
        stmt = sqlite_insert(ModelCardSnapshot).values(
            account_id=account_id, profile_json=payload, profile_at=ts,
        )
        await s.execute(stmt.on_conflict_do_update(
            index_elements=["account_id"],
            set_={"profile_json": stmt.excluded.profile_json, "profile_at": stmt.excluded.profile_at},
        ))
        await s.commit()
    return True


async def save_active_fans(account_id: str, raw: Any, *, now: datetime | None = None) -> bool:
    if not account_id:
        return False
    active = extract_active_fans(raw)
    if active is None:
        return False
    ts = _utc_now(now)
    async with get_session() as s:
        stmt = sqlite_insert(ModelCardSnapshot).values(
            account_id=account_id, active_fans=active, active_at=ts,
        )
        await s.execute(stmt.on_conflict_do_update(
            index_elements=["account_id"],
            set_={"active_fans": stmt.excluded.active_fans, "active_at": stmt.excluded.active_at},
        ))
        await s.commit()
    return True


async def save_today_new_fans(
    account_id: str, day: str, count: Any, *, now: datetime | None = None,
) -> bool:
    if not account_id or not _DAY_RE.match(day):
        return False
    n = _nonneg_int(count)
    if n is None:
        return False
    ts = _utc_now(now)
    async with get_session() as s:
        cur = await s.get(ModelCardSnapshot, account_id)
        if cur is not None and cur.today_day is not None and day < cur.today_day:
            return False
        stmt = sqlite_insert(ModelCardSnapshot).values(
            account_id=account_id, today_day=day, today_new_fans=n, today_at=ts,
        )
        await s.execute(stmt.on_conflict_do_update(
            index_elements=["account_id"],
            set_={
                "today_day": stmt.excluded.today_day,
                "today_new_fans": stmt.excluded.today_new_fans,
                "today_at": stmt.excluded.today_at,
            },
        ))
        await s.commit()
    return True


async def record_attempt(
    account_id: str, *, retry_after: datetime | None = None, now: datetime | None = None,
) -> None:
    if not account_id:
        return
    ts = _utc_now(now)
    ra = _utc_now(retry_after) if retry_after is not None else None
    async with get_session() as s:
        stmt = sqlite_insert(ModelCardSnapshot).values(
            account_id=account_id, attempted_at=ts, retry_after=ra,
        )
        await s.execute(stmt.on_conflict_do_update(
            index_elements=["account_id"],
            set_={"attempted_at": stmt.excluded.attempted_at, "retry_after": stmt.excluded.retry_after},
        ))
        await s.commit()


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


async def load_snapshots(account_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    ids = list(dict.fromkeys(a for a in account_ids if a))
    if not ids:
        return {}
    async with get_session() as s:
        rows = (await s.execute(
            select(ModelCardSnapshot).where(ModelCardSnapshot.account_id.in_(ids))
        )).scalars().all()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        prof = None
        if r.profile_json:
            try:
                parsed = json.loads(r.profile_json)
                if isinstance(parsed, dict):
                    prof = parsed
            except ValueError:
                prof = None
        out[r.account_id] = {
            "profile": prof,
            "profile_at": _iso(r.profile_at),
            "active_fans": r.active_fans,
            "active_at": _iso(r.active_at),
            "today_day": r.today_day,
            "today_new_fans": r.today_new_fans,
            "today_at": _iso(r.today_at),
            "attempted_at": _iso(r.attempted_at),
            "retry_after": _iso(r.retry_after),
        }
    return out


def _spawn(coro: Any) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return

    async def _guarded() -> None:
        try:
            await coro
        except Exception:
            log.debug("model_card_snapshot passive capture skipped", exc_info=True)

    task = loop.create_task(_guarded())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


def _claim_capture(account_id: str, kind: str) -> bool:
    now = time.monotonic()
    key = (account_id, kind)
    if now - _captured_at.get(key, float("-inf")) < CAPTURE_EVERY_S:
        return True
    _captured_at[key] = now
    return False


def capture_profile_bg(account_id: str | None, raw: Any) -> None:
    if not account_id or extract_profile(raw) is None or _claim_capture(account_id, "profile"):
        return
    _spawn(save_profile(account_id, raw))


def capture_active_fans_bg(account_id: str | None, raw: Any) -> None:
    if not account_id or extract_active_fans(raw) is None or _claim_capture(account_id, "active"):
        return
    _spawn(save_active_fans(account_id, raw))


async def bump_new_sub(
    account_id: str, delta: int = 1, *, now: datetime | None = None,
) -> bool:
    if not account_id or delta <= 0:
        return False
    today_iso = _utc_now(now).date().isoformat()
    async with get_session() as s:
        cur = await s.get(ModelCardSnapshot, account_id)
        if cur is None:
            return False
        changed = False
        if cur.active_fans is not None:
            cur.active_fans = int(cur.active_fans) + delta
            changed = True
        if cur.today_day == today_iso and cur.today_new_fans is not None:
            cur.today_new_fans = int(cur.today_new_fans) + delta
            changed = True
        if changed:
            await s.commit()
        return changed


def bump_new_sub_bg(account_id: str | None, delta: int = 1) -> None:
    if not account_id or delta <= 0:
        return
    _spawn(bump_new_sub(account_id, delta))


def capture_active_fans_threadsafe(
    loop: asyncio.AbstractEventLoop | None, account_id: str | None, raw: Any,
) -> None:
    if loop is None or loop.is_closed() or not account_id or extract_active_fans(raw) is None:
        return
    if _claim_capture(account_id, "active"):
        return

    async def _guarded() -> None:
        try:
            await save_active_fans(account_id, raw)
        except Exception:
            log.debug("model_card_snapshot threadsafe capture skipped", exc_info=True)

    try:
        asyncio.run_coroutine_threadsafe(_guarded(), loop)
    except RuntimeError:
        pass


async def window_new_fans(
    account_ids: Sequence[str],
    first: date,
    last: date,
    *,
    today: date | None = None,
    snapshots: dict[str, dict[str, Any]] | None = None,
    unsupported_ids: Collection[str] = (),
) -> dict[str, tuple[int | None, str]]:
    ids = list(dict.fromkeys(a for a in account_ids if a))
    if not ids:
        return {}
    unsup = set(unsupported_ids)
    cur_day = today or datetime.now(timezone.utc).date()
    if last < first:
        return {aid: ((None, "unsupported") if aid in unsup else (0, "complete")) for aid in ids}

    supported = [aid for aid in ids if aid not in unsup]
    need_today = first <= cur_day <= last
    hist_last = min(last, cur_day - timedelta(days=1))
    hist_days = (hist_last - first).days + 1 if first <= hist_last else 0

    hist_rows: dict[str, tuple[int, int]] = {}
    if supported and hist_days > 0:
        async with get_session() as s:
            rows = (await s.execute(
                select(
                    OfStatsDaily.account_id,
                    func.count(OfStatsDaily.new_fans),
                    func.coalesce(func.sum(OfStatsDaily.new_fans), 0),
                )
                .where(
                    OfStatsDaily.account_id.in_(supported),
                    OfStatsDaily.day >= first.isoformat(),
                    OfStatsDaily.day <= hist_last.isoformat(),
                    OfStatsDaily.new_fans.is_not(None),
                )
                .group_by(OfStatsDaily.account_id)
            )).all()
        hist_rows = {aid: (int(cnt), int(tot)) for aid, cnt, tot in rows}

    snaps = snapshots if snapshots is not None else (await load_snapshots(supported) if need_today and supported else {})
    today_iso = cur_day.isoformat()
    out: dict[str, tuple[int | None, str]] = {}
    for aid in ids:
        if aid in unsup:
            out[aid] = (None, "unsupported")
            continue
        total = 0
        if hist_days > 0:
            cnt, tot = hist_rows.get(aid, (0, 0))
            if cnt < hist_days:
                out[aid] = (None, "missing")
                continue
            total += tot
        if need_today:
            snap = snaps.get(aid)
            if not snap or snap.get("today_day") != today_iso or snap.get("today_new_fans") is None:
                out[aid] = (None, "missing")
                continue
            total += int(snap["today_new_fans"])
        out[aid] = (total, "complete")
    return out
