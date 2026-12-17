# Counts cleared AND pending: a tip is written pending and clears ~7 days later (owner rule).
from __future__ import annotations

import copy
import itertools
import logging
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, select, tuple_

import csv_export
import read_cache
import tx_rollup
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from db.models import Employee, Fan, Message, Transaction
from stats import _parse_date
from auth import assert_employee_filter_owned
from stats_window import report_scope_ids


log = logging.getLogger("of-relay.transactions")
router = APIRouter()

_TIPS_CSV_HEADER = (
    "transaction_id", "occurred_at", "account_id", "fan_id", "fan_username", "fan_display_name",
    "amount_cents", "message_id", "tip_note", "attributed_employee_id", "attributed_employee_name",
    "attribution_source",
)
_TOP_TIPPERS_CSV_HEADER = (
    "rank", "account_id", "fan_id", "fan_username", "fan_display_name", "total_cents", "currency", "tip_count",
    "last_tip_at",
)


def _csv_filename(name: str, from_: str, to: str) -> str:
    return f"{name}_{csv_export.safe_filename_part(from_)}_to_{csv_export.safe_filename_part(to)}.csv"


def _attribution_source(r: Any) -> str | None:
    return "tip_message" if r.message_id is not None and r.attributed_employee_id is not None else None


async def _hydrate_tips_from_tx_cache(s: Any, tx_rows: tuple[tuple, ...]) -> list[Any]:
    fan_keys = sorted({(r[1], int(r[2])) for r in tx_rows if r[2] is not None})
    msg_keys = sorted({(r[1], int(r[2]), int(r[5])) for r in tx_rows if r[2] is not None and r[5] is not None})
    fans_by_key: dict[tuple[str, int], tuple] = {}
    if fan_keys:
        for a, f, u, d, av in (await s.execute(
            select(Fan.account_id, Fan.fan_id, Fan.of_username, Fan.of_display_name, Fan.avatar_url)
            .where(tuple_(Fan.account_id, Fan.fan_id).in_(fan_keys))
        )).all():
            fans_by_key[(a, int(f))] = (u, d, av)
    msgs_by_key: dict[tuple[str, int, int], tuple] = {}
    if msg_keys:
        for a, f, mid, note, eid, ename in (await s.execute(
            select(
                Message.account_id, Message.fan_id, Message.message_id,
                func.substr(Message.body, 1, 200), Message.sent_by_employee_id, Employee.display_name,
            )
            .outerjoin(Employee, Employee.id == Message.sent_by_employee_id)
            .where(tuple_(Message.account_id, Message.fan_id, Message.message_id).in_(msg_keys))
        )).all():
            msgs_by_key[(a, int(f), int(mid))] = (note, eid, ename)
    out = []
    for tid, aid, fid, amt, occ, mid in tx_rows:
        u, d, av = fans_by_key.get((aid, int(fid)), (None, None, None)) if fid is not None else (None, None, None)
        note, eid, ename = (
            msgs_by_key.get((aid, int(fid), int(mid)), (None, None, None))
            if fid is not None and mid is not None else (None, None, None)
        )
        out.append(SimpleNamespace(
            transaction_id=tid, account_id=aid, fan_id=fid, amount_cents=amt,
            occurred_at=occ, message_id=mid, tip_note=note,
            attributed_employee_id=eid, attributed_employee_name=ename,
            fan_username=u, fan_display_name=d, fan_avatar_url=av,
        ))
    return out


async def _hydrate_tippers_from_tx_cache(s: Any, agg_tx: tuple[tuple, ...]) -> list[Any]:
    fan_keys = sorted({(r[1], int(r[0])) for r in agg_tx})
    fans_by_key: dict[tuple[str, int], tuple] = {}
    if fan_keys:
        for a, f, u, d, av in (await s.execute(
            select(Fan.account_id, Fan.fan_id, Fan.of_username, Fan.of_display_name, Fan.avatar_url)
            .where(tuple_(Fan.account_id, Fan.fan_id).in_(fan_keys))
        )).all():
            fans_by_key[(a, int(f))] = (u, d, av)
    out = []
    for fid, aid, total_cents, tip_count, last_tip_at in agg_tx:
        u, d, av = fans_by_key.get((aid, int(fid)), (None, None, None))
        out.append(SimpleNamespace(
            fan_id=fid, account_id=aid, total_cents=total_cents,
            tip_count=tip_count, last_tip_at=last_tip_at,
            fan_username=u, fan_display_name=d, fan_avatar_url=av,
        ))
    return out



@router.get("/admin/tips-list", response_model=None)
async def tips_list(
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    account_id: str | None = Query(None),
    employee_id: int | None = Query(None),
    fan_query: str | None = Query(None, description="username/display substring (≥2 chars)"),
    limit: int = Query(50, ge=1, le=100),
    before_id: int | None = Query(
        None, description="Keyset cursor: return transactions with id < this"
    ),
    format: str = Query("json", pattern="^(json|csv)$"),
) -> dict[str, Any] | StreamingResponse:
    """Paginated tips list, newest-first by transaction_id (DESC).

    Attribution is derived per-row from the linked message: if the tip
    has a `message_id` AND that message has a `sent_by_employee_id`, we
    surface the employee + tag the row "tip_message". Standalone tips
    (no `message_id`, or the linked message exists but has no
    `sent_by_employee_id`) return `attribution_source = null` — there is
    no 7-day lookback here; it ships in Phase F if needed.
    """
    if from_ is None or to is None:
        raise HTTPException(status_code=400, detail="`from` and `to` are required")
    start = _parse_date(from_, field="from")
    end = _parse_date(to, field="to")
    account_ids, _ = await report_scope_ids(account_id)
    # Cross-employee leak guard: an arbitrary employee_id must not pull tips attributed to someone the caller cannot read.
    await assert_employee_filter_owned(employee_id)

    fan_q_pattern: str | None = None
    if fan_query is not None:
        fq = fan_query.strip()
        if len(fq) < 2:
            raise HTTPException(
                status_code=400,
                detail="fan_query must be at least 2 characters",
            )
        fan_q_pattern = f"%{fq}%"

    tips_cache_info: tuple[tuple[str, ...], tuple, tuple, str | None] | None = None
    scope_aid: str | None = None
    tx_key: tuple | None = None
    if format != "csv" and employee_id is None and fan_q_pattern is None:
        scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
        scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
        tips_tables = ("transactions.core", "messages", "employees", "fans")
        tips_key = ("tips_list", scoped_ids, start, end, limit, before_id)
        hit, cached = read_cache.get(tips_tables, tips_key, account_id=scope_aid)
        if hit:
            return copy.deepcopy(cached)
        tips_st = read_cache.stamp(tips_tables, account_id=scope_aid)
        tips_cache_info = (tips_tables, tips_key, tips_st, scope_aid)
        tx_key = ("tips_list_tx", scoped_ids, start, end, limit, before_id)

    inner = (
        select(
            Transaction.id.label("transaction_id"),
            Transaction.account_id.label("account_id"),
            Transaction.fan_id.label("fan_id"),
            Transaction.amount_cents.label("amount_cents"),
            Transaction.occurred_at.label("occurred_at"),
            Transaction.message_id.label("message_id"),
        )
        .where(Transaction.kind.in_(("tip", "tip_post", "tip_stream")))
        .where(func.coalesce(Transaction.status, "").in_(TRACKED_STATUSES))
    )
    if start:
        inner = inner.where(Transaction.occurred_at >= start)
    if end:
        inner = inner.where(Transaction.occurred_at <= end)
    if account_ids is not None:
        inner = inner.where(Transaction.account_id.in_(account_ids))
    if before_id is not None and format != "csv":
        inner = inner.where(Transaction.id < before_id)
    if format == "json" and employee_id is None and fan_q_pattern is None:
        inner = inner.order_by(Transaction.id.desc()).limit(limit)
    top = inner.subquery()
    q = (
        select(
            *top.c,
            func.substr(Message.body, 1, 200).label("tip_note"),
            Message.sent_by_employee_id.label("attributed_employee_id"),
            Employee.display_name.label("attributed_employee_name"),
            Fan.of_username.label("fan_username"),
            Fan.of_display_name.label("fan_display_name"),
            Fan.avatar_url.label("fan_avatar_url"),
        )
        .select_from(top)
        .outerjoin(
            Message,
            and_(
                Message.account_id == top.c.account_id,
                # Full messages PK: one seek per tip. A NULL-fan tip gets no note / Employee.
                Message.fan_id == top.c.fan_id,
                Message.message_id == top.c.message_id,
            ),
        )
        .outerjoin(Employee, Employee.id == Message.sent_by_employee_id)
        .outerjoin(Fan, and_(Fan.account_id == top.c.account_id, Fan.fan_id == top.c.fan_id))
    )
    if employee_id is not None:
        q = q.where(Message.sent_by_employee_id == employee_id)
    if fan_q_pattern is not None:
        q = q.where(Fan.of_username.like(fan_q_pattern) | Fan.of_display_name.like(fan_q_pattern))
    q = q.order_by(top.c.transaction_id.desc())

    if format == "csv":
        return csv_export.download(
            _csv_filename("tips", from_, to), lambda s: csv_export.query_rows(s, q), _TIPS_CSV_HEADER,
            lambda r: [
                r.transaction_id, r.occurred_at.isoformat() if r.occurred_at else "",
                r.account_id, r.fan_id, r.fan_username or "", r.fan_display_name or "",
                r.amount_cents or 0, r.message_id or "", r.tip_note or "",
                r.attributed_employee_id or "", r.attributed_employee_name or "",
                _attribution_source(r) or "",
            ],
        )
    if tx_key is not None:
        tx_hit, tx_cached = read_cache.get(("transactions.core",), tx_key, account_id=scope_aid)
        if tx_hit:
            async with get_session() as s:
                rows = await _hydrate_tips_from_tx_cache(s, tx_cached)
        else:
            tx_st = read_cache.stamp(("transactions.core",), account_id=scope_aid)
            async with get_session() as s:
                rows = (await s.execute(q.limit(limit))).all()
            tx_snap = tuple(
                (r.transaction_id, r.account_id, r.fan_id, r.amount_cents, r.occurred_at, r.message_id)
                for r in rows
            )
            read_cache.store(("transactions.core",), tx_key, tx_snap, tx_st, account_id=scope_aid)
    else:
        async with get_session() as s:
            rows = (await s.execute(q.limit(limit))).all()

    items: list[dict[str, Any]] = []
    for r in rows:
        emp_id = r.attributed_employee_id
        attribution_source = _attribution_source(r)
        items.append(
            {
                "transaction_id": int(r.transaction_id),
                "account_id": r.account_id,
                "fan_id": int(r.fan_id) if r.fan_id is not None else None,
                "fan": {
                    "username": r.fan_username,
                    "display_name": r.fan_display_name,
                    "avatar_url": r.fan_avatar_url,
                },
                "amount_cents": int(r.amount_cents or 0),
                "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
                "message_id": int(r.message_id) if r.message_id is not None else None,
                "tip_note": r.tip_note,
                "attributed_employee_id": int(emp_id) if emp_id is not None else None,
                "attributed_employee_name": r.attributed_employee_name,
                "attribution_source": attribution_source,
            }
        )

    next_before_id = items[-1]["transaction_id"] if len(items) == limit else None

    out = {
        "rows": items,
        "limit": limit,
        "next_before_id": next_before_id,
    }
    if tips_cache_info is not None:
        t_tables, t_key, t_st, t_aid = tips_cache_info
        read_cache.store(t_tables, t_key, copy.deepcopy(out), t_st, account_id=t_aid)
    return out



@router.get("/admin/top-tippers", response_model=None)
async def top_tippers(
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    account_id: str | None = Query(None),
    employee_id: str | None = Query(
        None,
        description=(
            "Optional employee id to scope to that op's chat-linked tips. "
            "Explicit `null`/`unattributed` rejected — see endpoint docs."
        ),
    ),
    limit: int = Query(20, ge=1, le=100),
    format: str = Query("json", pattern="^(json|csv)$"),
) -> dict[str, Any] | StreamingResponse:
    """Top tippers leaderboard, ranked by SUM(amount_cents) DESC.

    When `employee_id` is OMITTED: aggregate every tip in window. When
    given a numeric employee id: inner-join messages so only tips tied
    to that op's outbound messages count. We reject explicit
    `null`/`unattributed` because standalone tips have no employee by
    definition — the only honest answer is "filter on a specific op or
    pass nothing."
    """
    if from_ is None or to is None:
        raise HTTPException(status_code=400, detail="`from` and `to` are required")
    start = _parse_date(from_, field="from")
    end = _parse_date(to, field="to")
    account_ids, _ = await report_scope_ids(account_id)

    emp_filter: int | None = None
    if employee_id is not None:
        raw = employee_id.strip().lower()
        if raw in ("null", "unattributed", ""):
            raise HTTPException(
                status_code=400,
                detail=(
                    "filter on a specific employee or omit the param; "
                    "standalone tips don't have an employee"
                ),
            )
        if not raw.isdigit():
            raise HTTPException(
                status_code=400,
                detail="employee_id must be a positive integer",
            )
        emp_filter = int(raw)
        if emp_filter <= 0:
            raise HTTPException(
                status_code=400,
                detail="employee_id must be positive",
            )
        # Same cross-employee leak guard as /admin/tips-list.
        await assert_employee_filter_owned(emp_filter)

    scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
    scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
    cache_tables = ("transactions.core", "fans.identity", "accounts", *(() if emp_filter is None else ("messages",)))
    cache_key = ("top_tippers", scoped_ids, start, end, emp_filter, limit)
    if format != "csv":
        hit, cached = read_cache.get(cache_tables, cache_key, account_id=scope_aid)
        if hit:
            return copy.deepcopy(cached)
        st = read_cache.stamp(cache_tables, account_id=scope_aid)

        if emp_filter is None:
            tx_tables = ("transactions.core", "accounts")
            tx_key = ("top_tippers_tx", scoped_ids, start, end, limit)
            tx_hit, tx_cached = read_cache.get(tx_tables, tx_key, account_id=scope_aid)
            if tx_hit:
                agg_tx, cur, by_cur = tx_cached
                async with get_session() as s:
                    agg_rows = await _hydrate_tippers_from_tx_cache(s, agg_tx)
                out_rows: list[dict[str, Any]] = []
                for rank, r in enumerate(agg_rows, start=1):
                    out_rows.append(
                        {
                            "rank": rank,
                            "fan_id": int(r.fan_id),
                            "account_id": r.account_id,
                            "fan": {
                                "username": r.fan_username,
                                "display_name": r.fan_display_name,
                                "avatar_url": r.fan_avatar_url,
                            },
                            "total_cents": int(r.total_cents or 0),
                            "currency": cur,
                            "tip_count": int(r.tip_count or 0),
                            "last_tip_at": r.last_tip_at.isoformat() if r.last_tip_at else None,
                        }
                    )
                out = {"rows": out_rows, "currency": cur, "subtotals": tx_rollup.subtotals(by_cur)}
                read_cache.store(cache_tables, cache_key, copy.deepcopy(out), st, account_id=scope_aid)
                return out
            tx_st = read_cache.stamp(tx_tables, account_id=scope_aid)

    def scoped(*cols: Any):
        q = (select(*cols)
             .where(Transaction.kind.in_(("tip", "tip_post", "tip_stream")))
             .where(func.coalesce(Transaction.status, "").in_(TRACKED_STATUSES))
             .where(Transaction.fan_id.is_not(None)))
        if start:
            q = q.where(Transaction.occurred_at >= start)
        if end:
            q = q.where(Transaction.occurred_at <= end)
        if account_ids is not None:
            q = q.where(Transaction.account_id.in_(account_ids))
        if emp_filter is not None:
            q = q.join(
                Message,
                and_(
                    Message.account_id == Transaction.account_id,
                    Message.fan_id == Transaction.fan_id,
                    Message.message_id == Transaction.message_id,
                ),
            ).where(Message.sent_by_employee_id == emp_filter)
        return q

    async with get_session() as s:
        book = await tx_rollup.ledger(s, account_ids)
    cur = book.scope(account_ids)
    agg = (
        scoped(
            Transaction.fan_id.label("fan_id"),
            Transaction.account_id.label("account_id"),
            func.sum(Transaction.amount_cents).label("total_cents"),
            func.count().label("tip_count"),
            func.max(Transaction.occurred_at).label("last_tip_at"),
        )
        .where(book.column(Transaction.account_id) == cur)
        .group_by(Transaction.fan_id, Transaction.account_id)
        .order_by(func.sum(Transaction.amount_cents).desc())
    )

    def _with_fan(sub):
        return (
            select(
                sub.c.fan_id,
                sub.c.account_id,
                sub.c.total_cents,
                sub.c.tip_count,
                sub.c.last_tip_at,
                Fan.of_username.label("fan_username"),
                Fan.of_display_name.label("fan_display_name"),
                Fan.avatar_url.label("fan_avatar_url"),
            )
            .select_from(sub)
            .outerjoin(Fan, and_(Fan.account_id == sub.c.account_id, Fan.fan_id == sub.c.fan_id))
            .order_by(sub.c.total_cents.desc())
        )

    if format == "csv":
        rank = itertools.count(1)
        q_csv = _with_fan(agg.subquery())
        return csv_export.download(
            _csv_filename("top-tippers", from_, to), lambda s: csv_export.query_rows(s, q_csv),
            _TOP_TIPPERS_CSV_HEADER, lambda r: [
                next(rank), r.account_id, r.fan_id, r.fan_username or "", r.fan_display_name or "",
                r.total_cents or 0, cur, r.tip_count, r.last_tip_at.isoformat() if r.last_tip_at else "",
            ],
        )

    q_json = _with_fan(agg.limit(limit).subquery())
    async with get_session() as s:
        agg_rows = (await s.execute(q_json)).all()
        by_cur = dict((await s.execute(scoped(book.column(Transaction.account_id), func.sum(Transaction.amount_cents))
                                       .group_by(book.column(Transaction.account_id)))).all())

    out_rows: list[dict[str, Any]] = []
    for rank, r in enumerate(agg_rows, start=1):
        out_rows.append(
            {
                "rank": rank,
                "fan_id": int(r.fan_id),
                "account_id": r.account_id,
                "fan": {
                    "username": r.fan_username,
                    "display_name": r.fan_display_name,
                    "avatar_url": r.fan_avatar_url,
                },
                "total_cents": int(r.total_cents or 0),
                "currency": cur,
                "tip_count": int(r.tip_count or 0),
                "last_tip_at": r.last_tip_at.isoformat() if r.last_tip_at else None,
            }
        )

    out = {"rows": out_rows, "currency": cur, "subtotals": tx_rollup.subtotals(by_cur)}
    if emp_filter is None:
        agg_snap = tuple((r.fan_id, r.account_id, r.total_cents, r.tip_count, r.last_tip_at) for r in agg_rows)
        read_cache.store(
            ("transactions.core", "accounts"), ("top_tippers_tx", scoped_ids, start, end, limit),
            (agg_snap, cur, dict(by_cur)), tx_st, account_id=scope_aid,
        )
    read_cache.store(cache_tables, cache_key, copy.deepcopy(out), st, account_id=scope_aid)
    return out

