from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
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
_SPEND_CACHE_TTL_S = 300.0
_SPEND_CACHE_MAX = 64
_DELTA_MAX_ROWS = 500


@dataclass
class _SpendEntry:
    built_at: float
    since: datetime
    max_id: int
    non_rev: int
    mut_gen: tuple
    hist: dict[int, int]


class _SpendHistLru:
    def __init__(self, ttl_s: float, max_keys: int):
        self._ttl, self._max = ttl_s, max_keys
        self._d: OrderedDict[tuple, _SpendEntry] = OrderedDict()

    def get(self, key: tuple) -> _SpendEntry | None:
        hit = self._d.get(key)
        if hit is None or time.monotonic() - hit.built_at >= self._ttl:
            return None
        self._d.move_to_end(key)
        return hit

    def put(self, key: tuple, entry: _SpendEntry) -> None:
        self._d[key] = entry
        self._d.move_to_end(key)
        while len(self._d) > self._max:
            self._d.popitem(last=False)

    def clear(self) -> None:
        self._d.clear()


_SPEND_CACHE = _SpendHistLru(_SPEND_CACHE_TTL_S, _SPEND_CACHE_MAX)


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


async def _tx_version(s) -> tuple[int, int]:
    max_id, non_rev = (await s.execute(select(
        select(func.max(Transaction.id)).scalar_subquery(),
        select(func.count()).select_from(Transaction).where(
            Transaction.status.in_(_NON_REVENUE)
        ).scalar_subquery(),
    ))).one()
    return int(max_id or 0), int(non_rev or 0)


async def _apply_spend_delta(
    s,
    entry: _SpendEntry,
    cur_max_id: int,
    actor: frozenset[str] | None,
    org: tuple,
    cents,
    *,
    cur_mut_gen: tuple | None = None,
) -> bool:
    import read_cache
    base = entry.max_id
    new_rows = (await s.execute(
        select(
            Transaction.account_id,
            Transaction.fan_id,
            Transaction.amount_cents,
            Transaction.occurred_at,
            Transaction.currency,
            Transaction.status,
        ).where(Transaction.id > base, Transaction.id <= cur_max_id)
    )).all()
    deltas: dict[int, int] = {}
    for aid, fid, amt, occ, cur, st in new_rows:
        if (
            fid is None
            or not amt
            or amt <= 0
            or cur != tx_rollup.USD
            or st in _NON_REVENUE
            or occ is None
            or occ < entry.since
            or (actor is not None and aid not in actor)
        ):
            continue
        fid_i = int(fid)
        deltas[fid_i] = deltas.get(fid_i, 0) + int(amt)

    prior_rows = []
    if deltas:
        prior_rows = (await s.execute(
            select(Transaction.fan_id, cents)
            .where(
                *org,
                Transaction.fan_id.is_not(None),
                Transaction.fan_id.in_(list(deltas.keys())),
                Transaction.amount_cents > 0,
                Transaction.currency == tx_rollup.USD,
                Transaction.status.notin_(_NON_REVENUE),
                Transaction.occurred_at >= entry.since,
                Transaction.id <= base,
            )
            .group_by(Transaction.fan_id)
        )).all()
    if entry.max_id != base:
        return entry.max_id >= cur_max_id
    if cur_mut_gen is not None and read_cache.stamp(("transactions.core",), mutation_only=True) != cur_mut_gen:
        return False
    if deltas:
        prior = {int(fid): int(c or 0) for fid, c in prior_rows}
        hist = dict(entry.hist)
        for fid_i, add in deltas.items():
            old = prior.get(fid_i, 0)
            if old > 0:
                rem = hist.get(old, 0) - 1
                if rem < 0:
                    return False
                if rem == 0:
                    hist.pop(old, None)
                else:
                    hist[old] = rem
            new_tot = old + add
            hist[new_tot] = hist.get(new_tot, 0) + 1
        entry.hist = hist
    entry.max_id = cur_max_id
    return True


async def _spending_power(s, fan_id: int, actor: frozenset[str] | None, currency: str | None) -> dict[str, Any]:
    mine = population = above = 0
    has_history = True
    org = _org_filter(actor)
    if currency == tx_rollup.USD:
        import read_cache
        ledger_ids = _ledger_ids(actor)
        cents = func.sum(case((Transaction.account_id.in_(ledger_ids), refund_adjusted_cents()),
                              else_=Transaction.amount_cents) if ledger_ids else Transaction.amount_cents)
        key = (None if actor is None else tuple(sorted(actor)), tuple(sorted(ledger_ids)))
        cur_mut_gen = read_cache.stamp(("transactions.core",), mutation_only=True)
        cur_max_id, cur_non_rev = await _tx_version(s)
        entry = _SPEND_CACHE.get(key)
        need_rebuild = True
        if (
            entry is not None
            and entry.mut_gen == cur_mut_gen
            and entry.non_rev == cur_non_rev
            and cur_max_id == entry.max_id
        ):
            need_rebuild = False
        elif (
            entry is not None
            and not ledger_ids
            and entry.mut_gen == cur_mut_gen
            and entry.non_rev == cur_non_rev
            and entry.max_id < cur_max_id <= entry.max_id + _DELTA_MAX_ROWS
        ):
            need_rebuild = not await _apply_spend_delta(
                s, entry, cur_max_id, actor, org, cents, cur_mut_gen=cur_mut_gen,
            )
        if need_rebuild:
            since = datetime.utcnow() - _SPEND_WINDOW
            # refund_pending is still spend here: pending sales always count.
            spend_where = (*org, Transaction.fan_id.is_not(None), Transaction.amount_cents > 0,
                           Transaction.currency == tx_rollup.USD, Transaction.status.notin_(_NON_REVENUE),
                           Transaction.occurred_at >= since, Transaction.id <= cur_max_id)
            per_fan = (
                select(cents.label("s"))
                .where(*spend_where)
                .group_by(Transaction.fan_id)
                .subquery()
            )
            rows = (await s.execute(
                select(per_fan.c.s, func.count()).group_by(per_fan.c.s)
            )).all()
            hist = {int(total or 0): int(cnt) for total, cnt in rows}
            entry = _SpendEntry(
                built_at=time.monotonic(),
                since=since,
                max_id=cur_max_id,
                non_rev=cur_non_rev,
                mut_gen=cur_mut_gen,
                hist=hist,
            )
            if read_cache.stamp(("transactions.core",), mutation_only=True) == cur_mut_gen:
                _SPEND_CACHE.put(key, entry)
        hist_ref = entry.hist
        since_ref = entry.since
        max_id_ref = entry.max_id
        mine_where = (*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
                      Transaction.currency == tx_rollup.USD, Transaction.status.notin_(_NON_REVENUE),
                      Transaction.occurred_at >= since_ref, Transaction.id <= max_id_ref)
        mine = int((await s.execute(select(cents).where(*mine_where))).scalar() or 0)
        population = sum(hist_ref.values())
        above = sum(cnt for total, cnt in hist_ref.items() if total > mine)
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
