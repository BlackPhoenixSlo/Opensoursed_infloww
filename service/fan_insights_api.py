from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
import time
from typing import Any, NamedTuple

from fastapi import APIRouter
from sqlalchemy import case, func, select

import accounts
import cell_mode
import tx_rollup
from auth import assert_account_owned, require_actor_account_ids
from db.engine import get_session
from db.models import Transaction
from manual_ppv import automation_emp, manual_ppv_stats, unbought_streak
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
_SPEND_INFLIGHT: dict[tuple, asyncio.Future[_SpendEntry]] = {}
_SPEND_TASKS: set[asyncio.Task[None]] = set()


def reset_spend_cache() -> None:
    _SPEND_CACHE.clear()
    _SPEND_INFLIGHT.clear()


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


def chargeback_pct(paid: int, reversed_: int) -> float | None:
    return round(100 * reversed_ / paid, 1) if paid else None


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


def _spend_cents(ledger_ids: frozenset[str]):
    return func.sum(case((Transaction.account_id.in_(ledger_ids), refund_adjusted_cents()),
                         else_=Transaction.amount_cents) if ledger_ids else Transaction.amount_cents)


async def _spend_hist(s, actor: frozenset[str] | None) -> _SpendEntry:
    import read_cache
    org = _org_filter(actor)
    ledger_ids = _ledger_ids(actor)
    cents = _spend_cents(ledger_ids)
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
        async def _build(sess) -> _SpendEntry:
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
            rows = (await sess.execute(
                select(per_fan.c.s, func.count()).group_by(per_fan.c.s)
            )).all()
            hist = {int(total or 0): int(cnt) for total, cnt in rows}
            built = _SpendEntry(
                built_at=time.monotonic(),
                since=since,
                max_id=cur_max_id,
                non_rev=cur_non_rev,
                mut_gen=cur_mut_gen,
                hist=hist,
            )
            if (
                not read_cache.session_dirty(sess, ("transactions",))
                and read_cache.stamp(("transactions.core",), mutation_only=True) == cur_mut_gen
            ):
                _SPEND_CACHE.put(key, built)
            return built

        if read_cache.session_dirty(s, ("transactions",)):
            entry = await _build(s)
        else:
            flight_key = (key, cur_mut_gen, cur_max_id, cur_non_rev)
            existing = _SPEND_INFLIGHT.get(flight_key)
            if existing is not None:
                entry = await asyncio.shield(existing)
            else:
                fut: asyncio.Future[_SpendEntry] = asyncio.get_running_loop().create_future()
                _SPEND_INFLIGHT[flight_key] = fut

                async def _run() -> None:
                    try:
                        async with get_session() as rs:
                            built = await _build(rs)
                        if not fut.done():
                            fut.set_result(built)
                    except BaseException as exc:
                        if not fut.done():
                            fut.set_exception(exc)
                    finally:
                        if _SPEND_INFLIGHT.get(flight_key) is fut:
                            _SPEND_INFLIGHT.pop(flight_key, None)

                task = asyncio.create_task(_run())
                _SPEND_TASKS.add(task)
                task.add_done_callback(_SPEND_TASKS.discard)
                entry = await asyncio.shield(fut)
    return _SpendEntry(entry.built_at, entry.since, entry.max_id, entry.non_rev, entry.mut_gen, entry.hist)


class _FanPart(NamedTuple):
    mine: int
    held: bool
    has_history: bool
    hist: dict[int, int]


async def _fan_part(s, fan_id: int, actor: frozenset[str] | None, currency: str | None) -> _FanPart:
    if currency != tx_rollup.USD:
        return _FanPart(0, False, True, {})
    entry = await _spend_hist(s, actor)
    org, cents = _org_filter(actor), _spend_cents(_ledger_ids(actor))
    mine_where = (*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
                  Transaction.currency == tx_rollup.USD, Transaction.status.notin_(_NON_REVENUE),
                  Transaction.occurred_at >= entry.since, Transaction.id <= entry.max_id)
    total, rows = (await s.execute(select(cents, func.count()).where(*mine_where))).one()
    mine = int(total or 0)
    has_history = mine > 0 or (await s.execute(
        select(Transaction.id)
        .where(*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
               Transaction.status.notin_(_NON_REVENUE))
        .limit(1))).first() is not None
    return _FanPart(mine, bool(rows), has_history, entry.hist)


def _above(hist: dict[int, int], total: int) -> int:
    return sum(cnt for t, cnt in hist.items() if t > total)


async def _spending_power(s, fan_id: int, actor: frozenset[str] | None, currency: str | None) -> dict[str, Any]:
    p = await _fan_part(s, fan_id, actor, currency)
    population = sum(p.hist.values())
    return {
        "label": spending_power_label(p.mine, _above(p.hist, p.mine) + 1, population, p.has_history),
        "spend_30d_cents": p.mine,
        "population": population,
    }


async def _chargeback_totals(s, fan_id: int, org: tuple, currency: str | None) -> tuple[int, int]:
    paid, reversed_ = (await s.execute(
        select(func.coalesce(func.sum(Transaction.amount_cents), 0),
               func.coalesce(func.sum(case(
                   (Transaction.status.in_(_REVERSED), Transaction.amount_cents), else_=0)), 0))
        .where(*org, Transaction.fan_id == fan_id, Transaction.amount_cents > 0,
               Transaction.status != "failed", Transaction.currency == currency)
    )).one()
    return int(paid), int(reversed_)


async def _chargeback_risk(s, fan_id: int, org: tuple, currency: str | None) -> dict[str, Any]:
    paid, reversed_ = await _chargeback_totals(s, fan_id, org, currency)
    pct = chargeback_pct(paid, reversed_)
    return {"label": chargeback_label(pct), "pct": pct, "currency": currency,
            "paid_cents": paid, "reversed_cents": reversed_}


async def _ppv_recent(s, account_id: str, fan_id: int, emp: int | None) -> dict[str, Any]:
    st = (await manual_ppv_stats(s, account_id, [fan_id], emp)).get(fan_id)
    if st is None:
        return {"count": 0, "bought": 0, "unbought_streak": 0,
                "buy_rate_pct": None, "highest_cents": None, "lowest_cents": None}
    streak = st.sent if st.bought == 0 else await unbought_streak(s, account_id, fan_id, emp)
    return {
        "count": st.sent,
        "bought": st.bought,
        "unbought_streak": streak,
        "buy_rate_pct": (100 * st.bought + st.sent // 2) // st.sent,
        "highest_cents": st.highest_cents,
        "lowest_cents": st.lowest_cents,
    }


@router.get("/admin/fans/{account_id}/{fan_id}/insights")
async def fan_insights(account_id: str, fan_id: int) -> dict[str, Any]:
    assert_account_owned(account_id)
    actor = cell_mode.read_scope(require_actor_account_ids())
    org = _org_filter(actor)
    emp = await automation_emp()
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        ledger = platforms.for_account(account_id).spend_from_ledger
        out: dict[str, Any] = {
            "spending_power": await _spending_power(s, fan_id, actor, currency),
            "chargeback_risk": await _chargeback_risk(s, fan_id, org, currency),
            "ppv_recent": {**await _ppv_recent(s, account_id, fan_id, emp), "currency": currency},
        }
        if ledger:
            out["total_spend_cents"] = (await ledger_spend_cents(s, account_id, [fan_id], {}))[fan_id]
        return out


@router.get("/admin/fan-insights/{fan_id}")
async def fan_insights_part(fan_id: int, currency: str | None = None, total: int | None = None) -> dict[str, Any]:
    actor = cell_mode.read_scope(require_actor_account_ids())
    async with get_session() as s:
        if total is not None:
            hist = (await _spend_hist(s, actor)).hist if currency == tx_rollup.USD else {}
            return {"above": _above(hist, total)}
        p = await _fan_part(s, fan_id, actor, currency)
        paid, reversed_ = await _chargeback_totals(s, fan_id, _org_filter(actor), currency)
    return {"spend_30d_cents": p.mine, "held": p.held, "population": sum(p.hist.values()),
            "has_history": p.has_history, "paid_cents": paid, "reversed_cents": reversed_}
