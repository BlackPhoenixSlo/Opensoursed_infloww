from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import read_cache
from attribution_backfill import REVENUE_KINDS, TRACKED_STATUSES
from db.engine import get_session
from db.models import SubCohort, Transaction

EVENT = "subscribed"
WINDOWS: tuple[tuple[str, timedelta], ...] = (
    ("24h", timedelta(hours=24)), ("48h", timedelta(hours=48)),
    ("7d", timedelta(days=7)), ("30d", timedelta(days=30)),
)
# A sub's own payment can land in transactions a little before OF's WS event; it must not make the fan "returning".
SAME_SUB_SLACK = timedelta(hours=1)
_TABLES = ("sub_cohort", "transactions.core")
_CACHE_TTL_S = 60.0
_CHUNK = 400


def _when(v: Any, fallback: datetime) -> datetime:
    at: datetime | None = None
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        try:
            at = datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
        except (OverflowError, OSError, ValueError):
            at = None
    elif isinstance(v, str) and v.strip():
        try:
            at = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError:
            at = None
    if at is None:
        return fallback.replace(microsecond=0)
    return (at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at).replace(microsecond=0)


def cohort_row(account_id: Any, payload: Any, seen_at: datetime) -> dict[str, Any] | None:
    body = payload.get(EVENT) if isinstance(payload, dict) else None
    user = body.get("user") if isinstance(body, dict) else None
    fan = user.get("id") if isinstance(user, dict) else None
    if not account_id or isinstance(fan, bool) or not isinstance(fan, (int, str)):
        return None
    try:
        fan = int(fan)
    except ValueError:
        return None
    if fan <= 0:
        return None
    return {"account_id": str(account_id), "fan_id": fan, "subscribe_at": _when(body.get("timestamp"), seen_at)}


def inbox_rows(values: Iterable[dict[str, Any]], seen_at: datetime | None = None) -> list[dict[str, Any]]:
    now = seen_at or datetime.utcnow()
    out = []
    for v in values:
        if v.get("event_type") != EVENT:
            continue
        try:
            payload = json.loads(v.get("payload_json") or "null")
        except ValueError:
            continue
        if (row := cohort_row(v.get("account_id"), payload, now)) is not None:
            out.append(row)
    return out


def insert(rows: list[dict[str, Any]]) -> Any:
    return sqlite_insert(SubCohort).values(rows).on_conflict_do_nothing(
        index_elements=["account_id", "fan_id", "subscribe_at"])


OF_CHART_WINDOWS = ("7d", "30d")


@dataclass
class _Cohort:
    rows: list[tuple[int, datetime]]
    covered_since: datetime | None
    first_seen: dict[int, datetime]
    spend: dict[int, list[tuple[datetime, int]]]


def _money_since(spend: list[tuple[datetime, int]], at: datetime) -> int:
    return sum(c for t, c in spend if t >= at)


def window_figures(c: _Cohort, since: datetime, of_subs: int, source: str, partial: bool) -> dict[str, Any]:
    latest: dict[int, datetime] = {}
    for fan, at in c.rows:
        if at >= since and at > latest.get(fan, since - timedelta(seconds=1)):
            latest[fan] = at
    returning = spent = cents = 0
    for fan, at in latest.items():
        seen = c.first_seen.get(fan)
        returning += int(seen is not None and seen < at)
        money = _money_since(c.spend.get(fan, []), at)
        spent += int(money > 0)
        cents += money
    return {"of_subs": of_subs, "source": source, "seen": len(latest), "deleted": max(0, of_subs - len(latest)),
            "new_fans": len(latest) - returning, "returning": returning, "spent": spent,
            "usd": round(cents / 100, 2), "partial": partial}


def summarize(c: _Cohort, now: datetime, of_counts: dict[str, int]) -> dict[str, Any]:
    out: dict[str, Any] = {"covered_since": c.covered_since.isoformat() if c.covered_since else None}
    for key, span in WINDOWS:
        since = now - span
        covered = c.covered_since is not None and c.covered_since <= since
        if key in of_counts and (key in OF_CHART_WINDOWS or not covered):
            out[key] = window_figures(c, since, of_counts[key], "of_chart", not covered)
        elif covered:
            out[key] = window_figures(c, since, sum(1 for _, at in c.rows if at >= since), "ws", False)
        else:
            out[key] = None
    return out


def without_money(nss: dict[str, Any]) -> dict[str, Any]:
    return {k: {**v, "usd": None} if isinstance(v, dict) else v for k, v in nss.items()}


async def covered_since(account_ids: list[str]) -> dict[str, datetime]:
    if not account_ids:
        return {}
    async with get_session() as s:
        return {aid: at for aid, at in (await s.execute(
            select(SubCohort.account_id, func.min(SubCohort.subscribe_at))
            .where(SubCohort.account_id.in_(account_ids)).group_by(SubCohort.account_id))).all()}


async def _load(s: Any, aid: str, now: datetime) -> _Cohort:
    C, T = SubCohort, Transaction
    since = now - WINDOWS[-1][1]
    covered = (await s.execute(select(func.min(C.subscribe_at)).where(C.account_id == aid))).scalar()
    rows = [(int(f), at) for f, at in (await s.execute(
        select(C.fan_id, C.subscribe_at).where(C.account_id == aid, C.subscribe_at >= since))).all()]
    fans = sorted({f for f, _ in rows})
    first_seen: dict[int, datetime] = {}
    spend: dict[int, list[tuple[datetime, int]]] = {}
    for i in range(0, len(fans), _CHUNK):
        chunk = fans[i:i + _CHUNK]
        for f, at in (await s.execute(select(C.fan_id, func.min(C.subscribe_at)).where(
                C.account_id == aid, C.fan_id.in_(chunk)).group_by(C.fan_id))).all():
            first_seen[int(f)] = at
        for f, at in (await s.execute(select(T.fan_id, func.min(T.occurred_at)).where(
                T.account_id == aid, T.fan_id.in_(chunk)).group_by(T.fan_id))).all():
            if at is not None:
                t = at + SAME_SUB_SLACK
                first_seen[int(f)] = min(first_seen.get(int(f), t), t)
        for f, at, cents in (await s.execute(select(T.fan_id, T.occurred_at, T.amount_cents).where(
                T.account_id == aid, T.fan_id.in_(chunk), T.occurred_at >= since,
                T.kind.in_(REVENUE_KINDS), T.status.in_(TRACKED_STATUSES), T.amount_cents > 0))).all():
            spend.setdefault(int(f), []).append((at, int(cents)))
    return _Cohort(rows, covered, first_seen, spend)


async def for_accounts(account_ids: list[str], of_counts: Callable[[str], dict[str, int]],
                       now: datetime | None = None) -> dict[str, dict[str, Any]]:
    now = now or datetime.utcnow()
    cohorts: dict[str, _Cohort] = {}
    miss: list[str] = []
    for aid in dict.fromkeys(account_ids):
        hit, val = read_cache.get(_TABLES, ("sub_cohort", aid), account_id=aid, ttl_s=_CACHE_TTL_S)
        if hit:
            cohorts[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(_TABLES, account_id=aid) for aid in miss}
        async with get_session() as s:
            for aid in miss:
                cohorts[aid] = await _load(s, aid, now)
                read_cache.store(_TABLES, ("sub_cohort", aid), cohorts[aid], stamps[aid], account_id=aid,
                                 ttl_s=_CACHE_TTL_S)
    return {aid: summarize(c, now, of_counts(aid)) for aid, c in cohorts.items()}
