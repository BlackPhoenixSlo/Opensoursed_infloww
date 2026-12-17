from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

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
PARTS = ("subs", "fans", "new_fans", "returning", "repeat")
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
        return fallback
    return at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at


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


@dataclass
class _Part:
    n: int = 0
    spent: int = 0
    cents: int = 0

    def out(self) -> dict[str, Any]:
        return {"n": self.n, "spent": self.spent, "usd": round(self.cents / 100, 2)}


def _money_since(spend: list[tuple[datetime, int]], at: datetime) -> int:
    return sum(c for t, c in spend if t >= at)


def window_parts(
    rows: list[tuple[int, datetime]], since: datetime,
    first_seen: dict[int, datetime], spend: dict[int, list[tuple[datetime, int]]],
) -> dict[str, dict[str, Any]]:
    by_fan: dict[int, list[datetime]] = {}
    for fan, at in rows:
        if at >= since:
            by_fan.setdefault(fan, []).append(at)
    parts = {k: _Part() for k in PARTS}

    def add(part: str, at: datetime | None, cents: int) -> None:
        p = parts[part]
        p.n += 1
        p.spent += int((cents if at is None else _money_since(money, at)) > 0)
        p.cents += cents

    for fan, ats in by_fan.items():
        ats.sort()
        money = spend.get(fan, [])
        first = ats[0]
        fan_cents = _money_since(money, first)
        for i, at in enumerate(ats):
            add("subs", at, fan_cents if i == 0 else 0)
            if i:
                add("repeat", at, _money_since(money, at) if i == 1 else 0)
        add("fans", None, fan_cents)
        seen = first_seen.get(fan)
        add("returning" if seen is not None and seen < first else "new_fans", None, fan_cents)
    return {k: p.out() for k, p in parts.items()}


def summarize(
    rows: list[tuple[int, datetime]], covered_since: datetime | None, now: datetime,
    first_seen: dict[int, datetime], spend: dict[int, list[tuple[datetime, int]]],
) -> dict[str, Any]:
    out: dict[str, Any] = {"covered_since": covered_since.isoformat() if covered_since else None}
    for key, span in WINDOWS:
        since = now - span
        out[key] = (window_parts(rows, since, first_seen, spend)
                    if covered_since is not None and covered_since <= since else None)
    return out


def without_money(nss: dict[str, Any]) -> dict[str, Any]:
    return {k: v if not isinstance(v, dict) else {p: {**x, "usd": None} for p, x in v.items()} for k, v in nss.items()}


async def _one(s: Any, aid: str, now: datetime) -> dict[str, Any]:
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
    return summarize(rows, covered, now, first_seen, spend)


async def for_accounts(account_ids: list[str], now: datetime | None = None) -> dict[str, dict[str, Any]]:
    now = now or datetime.utcnow()
    out: dict[str, dict[str, Any]] = {}
    miss: list[str] = []
    for aid in dict.fromkeys(account_ids):
        hit, val = read_cache.get(_TABLES, ("sub_cohort", aid), account_id=aid, ttl_s=_CACHE_TTL_S)
        if hit:
            out[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(_TABLES, account_id=aid) for aid in miss}
        async with get_session() as s:
            for aid in miss:
                out[aid] = await _one(s, aid, now)
                read_cache.store(_TABLES, ("sub_cohort", aid), out[aid], stamps[aid], account_id=aid,
                                 ttl_s=_CACHE_TTL_S)
    return out
