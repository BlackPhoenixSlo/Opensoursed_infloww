from __future__ import annotations

from bisect import bisect_right
from collections import OrderedDict
from datetime import datetime, timedelta
import time
from typing import Any

from fastapi import APIRouter
from sqlalchemy import case, func, select

import accounts
import tx_rollup
from auth import assert_account_owned, require_actor_account_ids
from db.engine import get_session
from db.models import Message, Transaction
import platforms
# Never-landed or taken-back money is excluded; cleared and pending are spend.
from fans import _NON_REVENUE_STATUSES as _NON_REVENUE, ledger_spend_cents, refund_adjusted_cents

router = APIRouter()

_REVERSED = ("chargedback", "refunded", "refund_pending")

_SPEND_WINDOW = timedelta(days=30)
# Fewer org spenders than this and a percentile means nothing.
_MIN_POPULATION = 20
_TIERS = ((0.01, "Top 1%"), (0.05, "Top 5%"), (0.10, "Top 10%"),
          (0.25, "Top 25%"), (0.50, "Top 50%"))
_PPV_WINDOW = 30
_SPEND_CACHE_TTL_S = 30.0
_SPEND_CACHE_MAX = 64


_SpendDist = tuple[list[int], dict[int, int]]


class _VersionedTtlLru:
    def __init__(self, ttl_s: float, max_keys: int):
        self._ttl, self._max = ttl_s, max_keys
        self._d: OrderedDict[tuple, tuple[float, int | None, _SpendDist]] = OrderedDict()

    def get(self, key: tuple, version: int | None) -> _SpendDist | None:
        hit = self._d.get(key)
        if hit is None or hit[1] != version or time.monotonic() - hit[0] >= self._ttl:
            return None
        self._d.move_to_end(key)
        return hit[2]

    def put(self, key: tuple, version: int | None, value: _SpendDist) -> None:
        self._d[key] = (time.monotonic(), version, value)
        self._d.move_to_end(key)
        while len(self._d) > self._max:
            self._d.popitem(last=False)

    def clear(self) -> None:
        self._d.clear()


_SPEND_CACHE = _VersionedTtlLru(_SPEND_CACHE_TTL_S, _SPEND_CACHE_MAX)


def reset_spend_cache() -> None:
    _SPEND_CACHE.clear()


def _org_filter(account_ids: frozenset[str] | None):
    return () if account_ids is None else (Transaction.account_id.in_(account_ids),)


def spending_power_label(spend_cents: int, rank: int, population: int,
                         has_history: bool) -> str:
    if not has_history:
        return "No Spending History"
    if population < _MIN_POPULATION:
        return "Insufficient Data"
    if spend_cents <= 0:
        return "Bottom"
    share = rank / population
    for cut, label in _TIERS:
        if share <= cut:
            return label
    return "Bottom"


def chargeback_label(pct: float | None) -> str | None:
    if pct is None:
        return None
    if pct > 66:
        return "High"
    if pct > 33:
        return "Medium"
    return "Low"


def _ledger_ids(account_ids: frozenset[str] | None) -> frozenset[str]:
    return frozenset(a for a in (accounts.account_ids() if account_ids is None else account_ids)
                     if platforms.for_account(a).spend_from_ledger)


async def _spending_power(s, fan_id: int, actor: frozenset[str] | None, currency: str | None) -> dict[str, Any]:
    mine = population = above = 0
    has_history = True
    org = _org_filter(actor)
    if currency == tx_rollup.USD:
        ledger_ids = _ledger_ids(actor)
        cents = func.sum(case((Transaction.account_id.in_(ledger_ids), refund_adjusted_cents()),
                              else_=Transaction.amount_cents) if ledger_ids else Transaction.amount_cents)
        # refund_pending is still spend here: pending sales always count.
        spend_where = (*org, Transaction.fan_id.is_not(None), Transaction.amount_cents > 0,
                       Transaction.currency == tx_rollup.USD, Transaction.status.notin_(_NON_REVENUE),
                       Transaction.occurred_at >= datetime.utcnow() - _SPEND_WINDOW)
        mine = int((await s.execute(select(cents).where(*spend_where, Transaction.fan_id == fan_id))).scalar() or 0)
        key = (None if actor is None else tuple(sorted(actor)), tuple(sorted(ledger_ids)))
        version = (await s.execute(select(func.max(Transaction.id)).where(*org))).scalar()
        dist = _SPEND_CACHE.get(key, version)
        if dist is None:
            rows = (await s.execute(
                select(Transaction.fan_id, cents).where(*spend_where).group_by(Transaction.fan_id))).all()
            by_fan = {int(fid): int(c or 0) for fid, c in rows}
            dist = (sorted(by_fan.values()), by_fan)
            _SPEND_CACHE.put(key, version, dist)
        sorted_cents, by_fan = dist
        population = len(sorted_cents)
        own_stale_total_above = by_fan.get(fan_id, 0) > mine
        above = population - bisect_right(sorted_cents, mine) - own_stale_total_above
        has_history = mine > 0 or (await s.execute(
            select(Transaction.id)
            .where(*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
                   Transaction.status.notin_(_NON_REVENUE))
            .limit(1))).first() is not None
    return {
        "label": spending_power_label(mine, int(above) + 1, int(population), has_history),
        "spend_30d_cents": mine,
        "population": int(population),
    }


async def _chargeback_risk(s, fan_id: int, org: tuple, currency: str | None) -> dict[str, Any]:
    paid, reversed_ = (await s.execute(
        select(func.coalesce(func.sum(Transaction.amount_cents), 0),
               func.coalesce(func.sum(case(
                   (Transaction.status.in_(_REVERSED), Transaction.amount_cents), else_=0)), 0))
        .where(*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
               Transaction.status != "failed", Transaction.currency == currency)
    )).one()
    pct = round(100 * int(reversed_) / int(paid), 1) if paid else None
    return {"label": chargeback_label(pct), "pct": pct, "currency": currency,
            "paid_cents": int(paid), "reversed_cents": int(reversed_)}


async def _ppv_recent(s, account_id: str, fan_id: int) -> dict[str, Any]:
    rows = (await s.execute(
        select(Message.price_cents, Message.is_paid)
        .where(Message.account_id == account_id, Message.fan_id == fan_id,
               Message.direction == "out", Message.price_cents > 0,
               Message.is_unsent.is_(False))
        .order_by(Message.created_at.desc())
        .limit(_PPV_WINDOW)
    )).all()
    prices = [int(r.price_cents) for r in rows]
    bought = sum(1 for r in rows if r.is_paid)
    return {
        "count": len(rows),
        "bought": bought,
        "buy_rate_pct": round(100 * bought / len(rows)) if rows else None,
        "highest_cents": max(prices) if prices else None,
        "lowest_cents": min(prices) if prices else None,
    }


@router.get("/admin/fans/{account_id}/{fan_id}/insights")
async def fan_insights(account_id: str, fan_id: int) -> dict[str, Any]:
    assert_account_owned(account_id)
    actor = require_actor_account_ids()
    org = _org_filter(actor)
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        ledger = platforms.for_account(account_id).spend_from_ledger
        out: dict[str, Any] = {
            "spending_power": await _spending_power(s, fan_id, actor, currency),
            "chargeback_risk": await _chargeback_risk(s, fan_id, org, currency),
            "ppv_recent": {**await _ppv_recent(s, account_id, fan_id), "currency": currency},
        }
        if ledger:
            out["total_spend_cents"] = (await ledger_spend_cents(s, account_id, [fan_id], {}))[fan_id]
        return out
