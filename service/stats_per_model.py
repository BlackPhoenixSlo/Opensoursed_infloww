from __future__ import annotations

import asyncio
import copy
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, literal, or_, select, text, union_all

import msg_stats
import of_stats_daily
import read_cache
import tx_rollup
from attribution_backfill import PPV_KINDS, REVENUE_KINDS, REVERSED_STATUSES, TRACKED_STATUSES
from db.engine import get_session
from db.models import Account, Fan, Message, Transaction
from stats_window import parse_date as _parse_date, report_scope_ids, stats_guard

log = logging.getLogger("of-relay.stats")

router = APIRouter(dependencies=[Depends(stats_guard)])




def _kind_bucket(kind: str | None) -> str:
    if not kind:
        return "custom"
    if kind in ("ppv_post", "tip_post"):
        return "post"
    if kind.startswith("ppv"):
        return "ppv"
    if kind.startswith("tip"):
        return "tip"
    if kind == "subscription":
        return "subscription"
    if kind == "rebill":
        return "rebill"
    return "custom"


def _off_channel(kind: str | None) -> bool:
    b = _kind_bucket(kind)
    return (b == "tip" and kind != "tip") or (b == "ppv" and kind == "ppv_stream") or (b == "custom" and kind != "custom")


def _safe_div(num: int, den: int) -> int | None:
    if den <= 0:
        return None
    return int(num // den)


_BUCKETS = ("ppv", "post", "tip", "subscription", "rebill", "custom")


def empty_model_row(aid: str, *, engagement: bool, active_subs_known: bool) -> dict[str, Any]:
    row: dict[str, Any] = {
        "account_id": aid,
        "display_name": None,
        "revenue_by_kind": {
            "ppv": 0,
            "post": 0,
            "tip": 0,
            "subscription": 0,
            "rebill": 0,
            "custom": 0,
        },
        "pending_by_kind": {
            "ppv": 0,
            "post": 0,
            "tip": 0,
            "subscription": 0,
            "rebill": 0,
            "custom": 0,
        },
        "net_revenue_by_kind": {
            "ppv": 0,
            "post": 0,
            "tip": 0,
            "subscription": 0,
            "rebill": 0,
            "custom": 0,
        },
        "other_by_kind": dict.fromkeys(_BUCKETS, 0),
        "net_other_by_kind": dict.fromkeys(_BUCKETS, 0),
        "total_revenue_cents": 0,
        "total_net_revenue_cents": 0,
        "net_missing_count": 0,
        "messages_sent": 0,
        "ppv_conversions": 0,
        "new_subs_count": 0,
        "active_subs_count": 0 if active_subs_known else None,
        "ltv_cents": None,
        "arpu_cents": None,
        "pending_revenue_cents": 0,
        "pending_clears_by": None,
        "refunded_cents": 0,
        "refunded_net_cents": 0,
        "spenders_count": 0,
        "avg_spend_per_spender_cents": None,
        "avg_spend_per_transaction_cents": None,
        "of_visitors": None,
        "of_renewals": None,
        "of_new_sub_conversion_pct": None,
        "of_renew_on": None,
        "of_renew_on_pct": None,
    }
    if engagement:
        row.update(ppvs_sent=0, fans_chatted=0, avg_reply_seconds=None)
    return row


ActiveSubsSource = Literal["subscription_expires_at", "transactions_31d", "unavailable"]


def pick_active_subs_source(r_act: list[Any], r_act_tx: list[Any]) -> ActiveSubsSource:
    if any(int(r.active_subs or 0) > 0 for r in r_act):
        return "subscription_expires_at"
    if any(int(r.active_subs or 0) > 0 for r in r_act_tx):
        return "transactions_31d"
    return "unavailable"


def pivot_models(*, acct_rows: list[Any], r_sums: list[Any], top: list[dict[str, Any]], r_new: list[Any],
                 r_act: list[Any], r_msg: list[Any], r_reply: list[Any], r_pending: list[Any],
                 r_spend: list[Any], r_of: dict[str, dict[str, Any]], active_subs_source: str,
                 engagement: bool) -> list[dict[str, Any]]:
    by_acct: dict[str, dict[str, Any]] = {}

    def _ensure(aid: str) -> dict[str, Any]:
        if aid in by_acct:
            return by_acct[aid]
        row = empty_model_row(aid, engagement=engagement,
                              active_subs_known=active_subs_source != "unavailable")
        by_acct[aid] = row
        return row

    nickname_by_id: dict[str, str | None] = {aid: nick for aid, nick in acct_rows}
    for aid in nickname_by_id:
        row = _ensure(aid)
        row["display_name"] = nickname_by_id[aid]

    for r in r_sums:
        row = _ensure(r.account_id)
        bucket = _kind_bucket(r.kind)
        amount = int(r.gross_cents or 0)
        if r.status in TRACKED_STATUSES:
            row["revenue_by_kind"][bucket] += amount
            row["total_revenue_cents"] += amount
            row["total_net_revenue_cents"] += int(r.net_cents or 0)
            row["net_revenue_by_kind"][bucket] += int(r.net_cents or 0)
            row["net_missing_count"] += int(r.net_missing or 0)
            if _off_channel(r.kind):
                row["other_by_kind"][bucket] += amount
                row["net_other_by_kind"][bucket] += int(r.net_cents or 0)
            if r.kind in PPV_KINDS:
                row["ppv_conversions"] += int(r.sales or 0)
        if r.status == "pending":
            row["pending_revenue_cents"] += amount
            row["pending_by_kind"][bucket] += amount
        if r.status in REVERSED_STATUSES:
            row["refunded_cents"] += amount
            row["refunded_net_cents"] += int(r.net_cents or 0)

    for c in top:
        row = _ensure(c["account_id"])
        row["revenue_by_kind"][_kind_bucket(c["kind"])] += c["gross_cents"]
        row["net_revenue_by_kind"][_kind_bucket(c["kind"])] += c["net_cents"]
        if _off_channel(c["kind"]):
            row["other_by_kind"][_kind_bucket(c["kind"])] += c["gross_cents"]
            row["net_other_by_kind"][_kind_bucket(c["kind"])] += c["net_cents"]
        row["total_revenue_cents"] += c["gross_cents"]
        row["total_net_revenue_cents"] += c["net_cents"]

    for r in r_new:
        row = _ensure(r.account_id)
        row["new_subs_count"] = int(r.new_subs or 0)

    if active_subs_source != "unavailable":
        for r in r_act:
            row = _ensure(r.account_id)
            row["active_subs_count"] = int(r.active_subs or 0)

    for r in r_msg:
        if engagement:
            _ensure(r.account_id).update(messages_sent=int(r.messages), ppvs_sent=int(r.ppvs or 0),
                                         fans_chatted=int(r.fans))
        else:
            _ensure(r.account_id)["messages_sent"] = int(r.messages_sent or 0)

    replies: dict[str, list[float]] = {}
    for r in r_reply:
        acc = replies.setdefault(r.account_id, [0, 0.0])
        acc[0] += int(r.replies)
        acc[1] += float(r.reply_seconds or 0)
    for aid, (n, seconds) in replies.items():
        if n:
            _ensure(aid)["avg_reply_seconds"] = round(seconds / n)

    for r in r_pending:
        if r.clears is not None:
            _ensure(r.account_id)["pending_clears_by"] = r.clears[:10]

    for r in r_spend:
        row = _ensure(r.account_id)
        row["spenders_count"] = int(r.spenders)
        row["avg_spend_per_spender_cents"] = _safe_div(int(r.cents or 0), int(r.spenders))
        row["avg_spend_per_transaction_cents"] = _safe_div(int(r.cents or 0), int(r.sales))

    for aid, figures in r_of.items():
        _ensure(aid).update(figures)

    for row in by_acct.values():
        row["ltv_cents"] = _safe_div(row["total_revenue_cents"], row["new_subs_count"])
        active = row["active_subs_count"]
        row["arpu_cents"] = (
            _safe_div(row["total_revenue_cents"], active)
            if isinstance(active, int) else None
        )

    return sorted(
        by_acct.values(),
        key=lambda x: x["total_revenue_cents"],
        reverse=True,
    )


def _new_subs_by_acct_q(account_ids: list[str] | None, start: datetime, end: datetime) -> Any:
    b = tx_rollup.Binds()
    acct_in = "" if account_ids is None else " AND " + b.in_("account_id", account_ids)
    s_, e_ = b.bind(start.strftime(tx_rollup.TS_FORMAT)), b.bind(end.strftime(tx_rollup.TS_FORMAT))
    return text(
        "SELECT account_id, COUNT(*) AS new_subs FROM ("
        "SELECT account_id, fan_id FROM transactions WHERE kind = 'subscription' "
        f"AND fan_id IS NOT NULL AND {b.in_('status', TRACKED_STATUSES)} "
        f"AND occurred_at >= {s_} AND occurred_at <= {e_}{acct_in} "
        "UNION SELECT account_id, fan_id FROM subscriber_snapshot "
        f"WHERE subscribe_at >= {s_} AND subscribe_at <= {e_}{acct_in}"
        ") GROUP BY account_id"
    ).bindparams(**b)


def _spenders_select(aid: str | None, account_ids: list[str] | None, start: datetime, end: datetime) -> Any:
    stmt = select(
        (literal(aid) if aid is not None else Transaction.account_id).label("account_id"),
        func.count(func.distinct(Transaction.fan_id)).label("spenders"),
        func.sum(Transaction.amount_cents).label("cents"),
        func.count().label("sales"),
    ).where(
        Transaction.kind.in_(REVENUE_KINDS),
        Transaction.status.in_(TRACKED_STATUSES),
        Transaction.fan_id.is_not(None),
        Transaction.occurred_at >= start,
        Transaction.occurred_at <= end,
    )
    if aid is not None:
        return stmt.where(Transaction.account_id == aid).having(func.count() > 0)
    if account_ids is not None:
        stmt = stmt.where(Transaction.account_id.in_(account_ids))
    return stmt.group_by(Transaction.account_id)


def _build_spenders_q(account_ids: list[str] | None, start: datetime, end: datetime) -> Any:
    if account_ids is not None and 1 <= len(account_ids) <= 50:
        if len(account_ids) == 1:
            return _spenders_select(account_ids[0], None, start, end)
        return union_all(*(_spenders_select(aid, None, start, end) for aid in account_ids))
    return _spenders_select(None, account_ids, start, end)


_PER_MODEL_BASE_TABLES = (
    "transactions.core",
    "tx_daily",
    "tx_hourly",
    "subscriber_snapshot",
    "fans.subscription",
    "employees",
    "of_stats_daily",
    "of_earnings_daily",
    "accounts",
)
_PER_MODEL_TABLES = (*_PER_MODEL_BASE_TABLES, "messages.chatter_send")
_PER_MODEL_ENGAGEMENT_TABLES = (*_PER_MODEL_BASE_TABLES, "messages")
_DEFAULT_WINDOW_BUCKET_S = 60.0


_PER_MODEL_INFLIGHT: dict[Any, asyncio.Task[dict[str, Any]]] = {}


def _fan_sub_tables() -> tuple[str, ...]:
    if "fans.subscription" in read_cache._VIRTUAL_ALL.get("fans", ()):
        return ("fans.subscription",)
    return ("fans",)


def _msg_send_tables() -> tuple[str, ...]:
    if "messages.chatter_send" in read_cache._VIRTUAL_ALL.get("messages", ()):
        return ("messages.chatter_send",)
    return ("messages",)


async def _cached_active_subs(
    account_ids: list[str], end: datetime, end_key: Any, ttl_s: float | None,
) -> list[Any]:
    tables = _fan_sub_tables()
    uniq = list(dict.fromkeys(account_ids))
    vals: dict[str, int] = {}
    miss: list[str] = []
    for aid in uniq:
        hit, val = read_cache.get(tables, ("pm_act_sub", aid, end_key), account_id=aid, ttl_s=ttl_s)
        if hit:
            vals[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(tables, account_id=aid) for aid in miss}
        q = select(
            Fan.account_id.label("account_id"),
            func.count().label("active_subs"),
        ).where(
            Fan.account_id.in_(miss),
            Fan.subscription_expires_at.is_not(None),
            Fan.subscription_expires_at > end,
            or_(Fan.subscribed_at.is_(None), Fan.subscribed_at <= end),
        ).group_by(Fan.account_id)
        async with get_session() as s:
            rows = (await s.execute(q)).all()
        found = {r.account_id: int(r.active_subs or 0) for r in rows}
        for aid in miss:
            cnt = found.get(aid, 0)
            read_cache.store(tables, ("pm_act_sub", aid, end_key), cnt, stamps[aid], account_id=aid, ttl_s=ttl_s)
            vals[aid] = cnt
    return [SimpleNamespace(account_id=aid, active_subs=vals[aid]) for aid in uniq if vals.get(aid, 0) > 0]


async def _cached_new_subs(
    account_ids: list[str], start: datetime, end: datetime,
    start_key: Any, end_key: Any, ttl_s: float | None,
) -> list[Any]:
    tables = ("transactions.core", "subscriber_snapshot")
    uniq = list(dict.fromkeys(account_ids))
    vals: dict[str, int] = {}
    miss: list[str] = []
    for aid in uniq:
        hit, val = read_cache.get(tables, ("pm_new_sub", aid, start_key, end_key), account_id=aid, ttl_s=ttl_s)
        if hit:
            vals[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(tables, account_id=aid) for aid in miss}
        async with get_session() as s:
            rows = (await s.execute(_new_subs_by_acct_q(miss, start, end))).all()
        found = {r.account_id: int(r.new_subs or 0) for r in rows}
        for aid in miss:
            cnt = found.get(aid, 0)
            read_cache.store(
                tables, ("pm_new_sub", aid, start_key, end_key), cnt, stamps[aid], account_id=aid, ttl_s=ttl_s,
            )
            vals[aid] = cnt
    return [SimpleNamespace(account_id=aid, new_subs=vals[aid]) for aid in uniq if vals.get(aid, 0) > 0]


async def _cached_spenders(
    account_ids: list[str], start: datetime, end: datetime,
    start_key: Any, end_key: Any, ttl_s: float | None,
) -> list[Any]:
    tables = ("transactions.core",)
    uniq = list(dict.fromkeys(account_ids))
    vals: dict[str, tuple[int, int, int] | None] = {}
    miss: list[str] = []
    for aid in uniq:
        hit, val = read_cache.get(tables, ("pm_spend", aid, start_key, end_key), account_id=aid, ttl_s=ttl_s)
        if hit:
            vals[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(tables, account_id=aid) for aid in miss}
        async with get_session() as s:
            rows = (await s.execute(_build_spenders_q(miss, start, end))).all()
        found = {r.account_id: (int(r.spenders), int(r.cents or 0), int(r.sales)) for r in rows}
        for aid in miss:
            val = found.get(aid)
            read_cache.store(
                tables, ("pm_spend", aid, start_key, end_key), val, stamps[aid], account_id=aid, ttl_s=ttl_s,
            )
            vals[aid] = val
    out: list[Any] = []
    for aid in uniq:
        v = vals.get(aid)
        if v is not None:
            out.append(SimpleNamespace(account_id=aid, spenders=v[0], cents=v[1], sales=v[2]))
    return out


async def _cached_chatter_msgs(
    account_ids: list[str], start: datetime, end: datetime,
    start_key: Any, end_key: Any, ttl_s: float | None,
) -> list[Any]:
    tables = (*_msg_send_tables(), "employees")
    uniq = list(dict.fromkeys(account_ids))
    vals: dict[str, int] = {}
    miss: list[str] = []
    for aid in uniq:
        hit, val = read_cache.get(tables, ("pm_msg", aid, start_key, end_key), account_id=aid, ttl_s=ttl_s)
        if hit:
            vals[aid] = val
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(tables, account_id=aid) for aid in miss}
        chatter_pred = await msg_stats.chatter_sends()
        q = select(
            Message.account_id.label("account_id"),
            func.count().label("messages_sent"),
        ).where(
            *chatter_pred,
            Message.account_id.in_(miss),
            Message.created_at >= start,
            Message.created_at <= end,
        ).group_by(Message.account_id)
        async with get_session() as s:
            rows = (await s.execute(q)).all()
        found = {r.account_id: int(r.messages_sent or 0) for r in rows}
        for aid in miss:
            cnt = found.get(aid, 0)
            read_cache.store(
                tables, ("pm_msg", aid, start_key, end_key), cnt, stamps[aid], account_id=aid, ttl_s=ttl_s,
            )
            vals[aid] = cnt
    return [SimpleNamespace(account_id=aid, messages_sent=vals[aid]) for aid in uniq if vals.get(aid, 0) > 0]


@router.get("/admin/stats/per-model")
async def per_model(
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    account_id: str | None = Query(None),
    engagement: bool = Query(False),
    cards: bool = Query(False),
    refresh: bool = Query(False),
) -> dict[str, Any]:
    """Per-OF-model KPIs for the stats dashboard. Returns one row per
    account in the window (defaults: last 30 days UTC), sorted by total
    revenue descending.

    Per-model fields:
      • account_id / display_name
      • revenue_by_kind   — {ppv, tip, subscription, rebill, custom}
      • net_revenue_by_kind — the same buckets in OF's net
      • other_by_kind / net_other_by_kind — the part of each bucket Creator
                             reports' channels leave out (`_off_channel`)
      • total_revenue_cents
      • messages_sent     — an Employee's own sends, no mass or automated ones
                             (`msg_stats.chatter_sends`)
      • ppvs_sent, fans_chatted — with ``engagement=true`` only (Creator
                             reports): the priced ones among them, and the
                             fans they went to, each once
                             (`msg_stats.creator_sends`)
      • avg_reply_seconds — with ``engagement=true`` only: the Employees'
                             replies' average wait, null with none
                             (`msg_stats.reply_stats`)
      • ppv_conversions
      • new_subs_count    — DISTINCT fans whose subscription began in window,
                             free and trial ones included (see _new_subs_q)
      • active_subs_count — subscribers as of the window's end via
                             subscription_expires_at (see top-level
                             `active_subs_source`)
      • ltv_cents         — total / new_subs OR null
      • arpu_cents        — total / active OR null
      • refunded_cents    — gross of the window's reversals (REVERSED_STATUSES),
                             dated by their sale, as `status=reversed` on the
                             revenue read dates them; refunded_net_cents their
                             OF net
      • spenders_count, avg_spend_per_spender_cents,
        avg_spend_per_transaction_cents — see spenders_q
      • of_visitors, of_renewals, of_new_sub_conversion_pct, of_renew_on,
        of_renew_on_pct   — OnlyFans' Statistics over the window's UTC days
                             (`of_stats_daily.window_figures`), null unless
                             every day is stored

    The heavy sub-queries (money, new-subs, active-subs, messages, spenders)
    are sub-cached per account and missed branches run batched concurrently via
    asyncio.gather (coalesced across concurrent cold callers).

    Caveat: `fans.subscription_status` is currently never populated, so we
    fall back to `subscription_expires_at > end`. If THAT column is also
    empty (nothing writes it today), the 31-day transactions fallback
    applies, else `active_subs_count` and `arpu_cents` are null for every
    model and the top-level `active_subs_source` is "unavailable"."""
    import stats
    account_ids, _ = await report_scope_ids(account_id)
    zone = await stats._report_zone(account_id)
    now = datetime.utcnow()
    if from_:
        start = _parse_date(from_, field="from", zone=zone)
    else:
        start = now - timedelta(days=30)
    if to:
        end = _parse_date(to, field="to", zone=zone)
    else:
        end = now

    scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
    scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
    bucket = now.replace(second=0, microsecond=0)
    ttl_s = _DEFAULT_WINDOW_BUCKET_S if (not from_ or not to) else None
    start_key = ("exact", start) if from_ else ("default", bucket)
    end_key = ("exact", end) if to else ("default", bucket)
    cache_key = (
        "stats_per_model",
        scoped_ids,
        zone.key if zone is not None else None,
        start_key,
        end_key,
        bool(engagement),
        now.date(),
    )
    tables = _PER_MODEL_ENGAGEMENT_TABLES if engagement else _PER_MODEL_TABLES
    want_cards = cards is True
    want_refresh = refresh is True
    hit, cached = read_cache.get(tables, cache_key, account_id=scope_aid, ttl_s=ttl_s)
    if hit:
        out = copy.deepcopy(cached)
        await _attach_extras(out, start.date(), end.date(), want_cards, want_refresh)
        return out

    st = read_cache.stamp(tables, account_id=scope_aid)
    flight_key = (read_cache.db_engine.engine.url, tables, cache_key, scope_aid, st)
    task = _PER_MODEL_INFLIGHT.get(flight_key)
    if task is not None:
        out = copy.deepcopy(await asyncio.shield(task))
        await _attach_extras(out, start.date(), end.date(), want_cards, want_refresh)
        return out

    async def _compute() -> dict[str, Any]:
        use_per_acct = account_ids is not None and 1 <= len(account_ids) <= 50

        window = tx_rollup.Binds()
        acct_in = "" if account_ids is None else " AND " + window.in_("account_id", account_ids)
        s_, e_ = window.bind(start.strftime(tx_rollup.TS_FORMAT)), window.bind(end.strftime(tx_rollup.TS_FORMAT))
        pending_q = text(
            "SELECT account_id, MAX(datetime(occurred_at, printf('%+d days', COALESCE(payout_pending_days, 0)))) "
            f"AS clears FROM transactions WHERE status = 'pending' AND occurred_at >= {s_} AND occurred_at <= {e_}{acct_in} "
            "GROUP BY account_id").bindparams(**window)

        tx_active_subs_q = select(
            Transaction.account_id.label("account_id"),
            func.count(func.distinct(Transaction.fan_id)).label("active_subs"),
        ).where(
            Transaction.kind.in_(("subscription", "rebill")),
            Transaction.status.in_(TRACKED_STATUSES),
            Transaction.fan_id.is_not(None),
            # 31 days is the period a standard monthly OF sub covers; yearly subscribers under-report.
            Transaction.occurred_at >= end - timedelta(days=31),
            Transaction.occurred_at <= end,
        )
        if account_ids is not None:
            tx_active_subs_q = tx_active_subs_q.where(Transaction.account_id.in_(account_ids))
        tx_active_subs_q = tx_active_subs_q.group_by(Transaction.account_id)

        async with get_session() as s:
            book = await tx_rollup.ledger(s, account_ids)
            acct_q = select(Account.id, Account.nickname)
            if account_ids is not None:
                acct_q = acct_q.where(Account.id.in_(account_ids))
            acct_rows = (await s.execute(acct_q)).all()

        async def _run(stmt: Any) -> list[Any]:
            async with get_session() as ss:
                return (await ss.execute(stmt)).all()

        async def _run_sums() -> list[Any]:
            sums_tables = ("transactions.core", "tx_daily", "tx_hourly", "accounts")
            sums_key = ("pm_sums", scoped_ids, start_key, end_key)
            sums_hit, sums_cached = read_cache.get(sums_tables, sums_key, account_id=scope_aid, ttl_s=ttl_s)
            if sums_hit:
                return list(sums_cached)
            sums_st = read_cache.stamp(sums_tables, account_id=scope_aid)
            async with get_session() as ss:
                rows = await tx_rollup.window_sums(
                    ss, ("account_id", "kind", "status"), account_ids=account_ids,
                    start=start, end=end, ledger=book, currency=tx_rollup.SPLIT,
                )
            read_cache.store(sums_tables, sums_key, tuple(rows), sums_st, account_id=scope_aid, ttl_s=ttl_s)
            return rows

        async def _run_act() -> list[Any]:
            if use_per_acct:
                assert account_ids is not None
                return await _cached_active_subs(account_ids, end, end_key, ttl_s)
            active_subs_q = select(
                Fan.account_id.label("account_id"),
                func.count().label("active_subs"),
            ).where(
                Fan.subscription_expires_at.is_not(None),
                Fan.subscription_expires_at > end,
                or_(Fan.subscribed_at.is_(None), Fan.subscribed_at <= end),
            )
            if account_ids is not None:
                active_subs_q = active_subs_q.where(Fan.account_id.in_(account_ids))
            return await _run(active_subs_q.group_by(Fan.account_id))

        async def _run_new() -> list[Any]:
            if use_per_acct:
                assert account_ids is not None
                return await _cached_new_subs(account_ids, start, end, start_key, end_key, ttl_s)
            return await _run(_new_subs_by_acct_q(account_ids, start, end))

        async def _run_spend() -> list[Any]:
            if use_per_acct:
                assert account_ids is not None
                return await _cached_spenders(account_ids, start, end, start_key, end_key, ttl_s)
            if account_ids is not None and not account_ids:
                return []
            return await _run(_build_spenders_q(account_ids, start, end))

        async def _run_msg() -> list[Any]:
            if engagement:
                async with get_session() as ss:
                    return await msg_stats.creator_sends(ss, account_ids=account_ids, start=start, end=end)
            if use_per_acct:
                assert account_ids is not None
                return await _cached_chatter_msgs(account_ids, start, end, start_key, end_key, ttl_s)
            messages_q = select(
                Message.account_id.label("account_id"),
                func.count().label("messages_sent"),
            ).where(
                *await msg_stats.chatter_sends(),
                Message.created_at >= start,
                Message.created_at <= end,
            )
            if account_ids is not None:
                messages_q = messages_q.where(Message.account_id.in_(account_ids))
            return await _run(messages_q.group_by(Message.account_id))

        async def _run_reply() -> list[Any]:
            if not engagement:
                return []
            async with get_session() as ss:
                return await msg_stats.reply_stats(ss, account_ids=account_ids, start=start, end=end)

        pending_failed = False

        async def _run_pending() -> list[Any]:
            nonlocal pending_failed
            pend_key = ("pm_pending", scoped_ids, start_key, end_key)
            pend_hit, pend_cached = read_cache.get(("transactions.core",), pend_key, account_id=scope_aid, ttl_s=ttl_s)
            if pend_hit:
                return list(pend_cached)
            pend_st = read_cache.stamp(("transactions.core",), account_id=scope_aid)
            try:
                rows = await _run(pending_q)
                read_cache.store(("transactions.core",), pend_key, tuple(rows), pend_st, account_id=scope_aid, ttl_s=ttl_s)
                return rows
            except Exception:
                # A failing pending query must not 500 the dashboard.
                pending_failed = True
                log.warning("per-model pending_q failed; reporting 0 pending", exc_info=True)
                return []

        r_sums, r_new, r_act, r_msg, r_reply, r_pending, r_spend, r_of, (of_cells, _) = await asyncio.gather(
            _run_sums(),
            _run_new(),
            _run_act(),
            _run_msg(),
            _run_reply(),
            _run_pending(),
            _run_spend(),
            of_stats_daily.window_figures(account_ids, start, end),
            of_stats_daily.earnings_window(account_ids, start, end),
        )

        r_act_tx: list[Any] = (
            [] if any(int(r.active_subs or 0) > 0 for r in r_act)
            else await _run(tx_active_subs_q)
        )

        active_subs_source = pick_active_subs_source(r_act, r_act_tx)
        if active_subs_source == "transactions_31d":
            r_act = r_act_tx

        top: list[dict[str, Any]] = []
        if of_cells:
            async with get_session() as ss:
                top = await stats._of_top_ups(ss, of_cells, ("account_id",))
        per_model_rows = pivot_models(acct_rows=acct_rows, r_sums=r_sums, top=top, r_new=r_new, r_act=r_act,
                                      r_msg=r_msg, r_reply=r_reply, r_pending=r_pending, r_spend=r_spend, r_of=r_of,
                                      active_subs_source=active_subs_source, engagement=engagement)
        for row in per_model_rows:
            row["currency"] = book.of(row["account_id"])
        per_model_rows.sort(key=lambda r: (r["currency"] != tx_rollup.USD, r["currency"] is None, r["currency"] or ""))

        out = {
            "from": start.strftime("%Y-%m-%d"),
            "to": end.strftime("%Y-%m-%d"),
            "active_subs_source": active_subs_source,
            "per_model": per_model_rows,
        }
        if not pending_failed:
            read_cache.store(tables, cache_key, out, st, account_id=scope_aid, ttl_s=ttl_s)
        return out

    task = asyncio.create_task(_compute())
    _PER_MODEL_INFLIGHT[flight_key] = task

    def _done(t: asyncio.Task[dict[str, Any]], k=flight_key) -> None:
        if _PER_MODEL_INFLIGHT.get(k) is t:
            _PER_MODEL_INFLIGHT.pop(k, None)
        if not t.cancelled():
            t.exception()

    task.add_done_callback(_done)
    out = copy.deepcopy(await asyncio.shield(task))
    await _attach_extras(out, start.date(), end.date(), want_cards, want_refresh)
    return out


async def _attach_extras(out: dict[str, Any], first: Any, last: Any, cards: bool, refresh: bool) -> None:
    if cards:
        await _attach_cards(out, first, last, force_refresh=refresh)
    import settings_api
    if settings_api.spenders_pct_enabled():
        await _attach_of_subs(out)
        await _attach_new_subs_spent(out)


async def _attach_new_subs_spent(out: dict[str, Any]) -> None:
    import sub_cohort

    rows = [r for r in out.get("per_model") or [] if r.get("account_id")]
    got = await sub_cohort.for_accounts([r["account_id"] for r in rows])
    for row in rows:
        nss = got[row["account_id"]]
        row["new_subs_spent"] = nss if row.get("currency") == tx_rollup.USD else sub_cohort.without_money(nss)


async def _attach_of_subs(out: dict[str, Any]) -> None:
    import model_card_snapshot

    rows = [r for r in out.get("per_model") or [] if r.get("account_id")]
    snaps = await model_card_snapshot.load_snapshots([r["account_id"] for r in rows])
    for row in rows:
        snap = snaps.get(row["account_id"])
        row["of_active_fans"] = snap["active_fans"] if snap else None


async def _attach_cards(
    out: dict[str, Any], first: Any, last: Any, *, force_refresh: bool = False,
) -> None:
    import model_card_refresh
    import model_card_snapshot
    import platforms

    rows = out.get("per_model") or []
    row_ids = [r["account_id"] for r in rows if r.get("account_id")]
    if not row_ids:
        return
    snaps = await model_card_snapshot.load_snapshots(row_ids)
    unsup = {aid for aid in row_ids if platforms.lacks_reason(aid, "subscribers_chart") is not None}
    nf_map = await model_card_snapshot.window_new_fans(
        row_ids, first, last, snapshots=snaps, unsupported_ids=unsup,
    )
    await model_card_refresh.enqueue_stale(row_ids, snapshots=snaps, force=force_refresh)
    for row in rows:
        aid = row["account_id"]
        snap = snaps.get(aid)
        nf_val, cov = nf_map.get(aid, (None, "missing"))
        row["card"] = {
            "profile": snap["profile"] if snap else None,
            "active_fans": snap["active_fans"] if snap else None,
            "new_fans": nf_val,
            "profile_at": snap["profile_at"] if snap else None,
            "active_at": snap["active_at"] if snap else None,
            "new_fans_at": snap["today_at"] if snap else None,
            "coverage": cov,
            "refreshing": model_card_refresh.is_refreshing(aid),
        }
