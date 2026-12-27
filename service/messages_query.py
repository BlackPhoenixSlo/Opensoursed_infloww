from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Row, Select, and_, case, func, literal_column, or_, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from of_rich_text import of_plain
from db.models import Account, Employee, Fan, MassBroadcastCache, MassMessageFunnel, MassRun, Message


_WALK_ROWS_PER_RUN = 170
_WALK_WINDOW_AGE = timedelta(days=1)
_WALK_MAX_LOOKED_PER_KEPT = 2
_UNION_TERMS = 200

_RunMeta = dict[int, tuple[datetime | None, int | None]]


def _message_columns(*, for_csv: bool) -> tuple[Any, ...]:
    base_cols = (
        Message.account_id,
        Message.fan_id,
        Message.message_id,
        Message.body,
        Message.media_count,
        Message.price_cents,
        Message.is_paid,
        Message.direction,
        Message.is_tip,
        Message.created_at,
        Message.purchased_at,
        Message.sent_by_employee_id,
        Message.automation_kind,
        Message.mass_run_id,
    )
    if for_csv:
        return (*base_cols, Fan.of_username, Fan.of_display_name, Employee.display_name.label("employee_name"))
    prev = aliased(Message)
    prev_in_at = (
        select(case((prev.direction == "in", prev.created_at)))
        .where(
            prev.account_id == Message.account_id,
            prev.fan_id == Message.fan_id,
            prev.created_at < Message.created_at,
            prev.direction.in_(("in", "out")),
            prev.mass_run_id.is_(None),
        )
        .order_by(prev.created_at.desc())
        .limit(1)
        .correlate(Message)
        .scalar_subquery()
    )
    return (
        *base_cols,
        Message.is_unsent,
        Message.unsent_at,
        Message.unsent_reason,
        case((and_(Message.direction == "out", Message.mass_run_id.is_(None)), prev_in_at)).label("reply_to_at"),
        Fan.of_username,
        Fan.of_display_name,
        Fan.avatar_url,
        Employee.display_name.label("employee_name"),
    )


def _with_people(q):
    return (
        q.outerjoin(Fan, and_(Fan.account_id == Message.account_id, Fan.fan_id == Message.fan_id))
        .outerjoin(Employee, Employee.id == Message.sent_by_employee_id)
    )


def _csv_query(**filters: Any):
    q = _message_filters(_with_people(select(*_message_columns(for_csv=True)).select_from(Message)), **filters)
    return q.order_by(Message.created_at.desc(), Message.message_id.desc())


def _page_query(
    *, accounts: list[str], direction: str, fan_query: str | None, limit: int, skip_mass: bool,
    before: tuple[datetime, int] | None, before_id: int | None, **filters: Any,
):
    walks = []
    for aid in accounts:
        for way in ("out", "in") if direction == "any" else (direction,):
            q = select(Message.account_id, Message.fan_id, Message.message_id, Message.created_at)
            if fan_query:
                q = _with_people(q.select_from(Message))
            q = _message_filters(q, account_ids=[aid], direction=way, fan_query=fan_query, **filters)
            if skip_mass:
                q = q.where(Message.mass_run_id.is_(None))
            walks.append(_keyset_where(q, before=before, before_id=before_id))
    keys = _newest_first(walks, limit, "message_id").subquery()
    return _with_people(
        select(*_message_columns(for_csv=False)).select_from(keys).join(Message, and_(
            Message.account_id == keys.c.account_id, Message.fan_id == keys.c.fan_id,
            Message.message_id == keys.c.message_id,
        ))
    ).order_by(keys.c.created_at.desc(), keys.c.message_id.desc())


def _newest_first(walks: list[Any], limit: int, *ties: str):
    if len(walks) > _UNION_TERMS:
        walks = [
            select(_newest_first(walks[i:i + _UNION_TERMS], limit, *ties).subquery())
            for i in range(0, len(walks), _UNION_TERMS)
        ]
    q = walks[0] if len(walks) == 1 else union_all(*walks)
    return q.order_by(*(literal_column(c).desc() for c in ("created_at", *ties))).limit(limit)


def _message_filters(
    q,
    *,
    start: datetime | None,
    end: datetime | None,
    account_ids: list[str] | None,
    employee_id: int | None,
    status: str,
    type_: str,
    direction: str,
    fan_query: str | None,
    fan_id: int | None,
    text_query: str | None = None,
    min_price_cents: int | None = None,
    max_price_cents: int | None = None,
    unsent_only: bool = False,
    sender_type: str = "any",
    kind: str = "all",
):
    if direction == "out" and type_ == "paid":
        q = q.where(text("messages.direction = 'out' AND messages.price_cents > 0"))
    else:
        if direction in ("in", "out"):
            q = q.where(Message.direction == direction)
        if type_ == "paid":
            q = q.where(Message.price_cents > 0)
        elif type_ == "free":
            q = q.where(Message.price_cents == 0)
    if start is not None:
        q = q.where(Message.created_at >= start)
    if end is not None:
        q = q.where(Message.created_at <= end)
    if account_ids is not None:
        q = q.where(Message.account_id.in_(account_ids))
    if employee_id is not None:
        q = q.where(Message.sent_by_employee_id == employee_id)
    if fan_id is not None:
        q = q.where(Message.fan_id == fan_id)
    if status == "paid" and type_ != "free":
        q = q.where(Message.is_paid.is_(True))
    # NULL is_paid coexists with price_cents>0 on legacy rows (OF didn't always echo the flag): NULL counts as unpaid.
    elif status == "unpaid" and type_ != "free":
        q = q.where(or_(Message.is_paid.is_(False), Message.is_paid.is_(None)))
    if fan_query:
        like = f"%{fan_query}%"
        q = q.where(or_(Fan.of_username.like(like), Fan.of_display_name.like(like)))
    if kind == "direct":
        q = q.where(Message.mass_run_id.is_(None))
    elif kind == "mass":
        q = q.where(Message.mass_run_id.is_not(None))

    return _apply_dashboard_filters(
        q, text_query=text_query, min_price_cents=min_price_cents,
        max_price_cents=max_price_cents, unsent_only=unsent_only,
        sender_type=sender_type,
    )


def _apply_dashboard_filters(
    q,
    *,
    text_query: str | None,
    min_price_cents: int | None,
    max_price_cents: int | None,
    unsent_only: bool,
    sender_type: str,
):
    if text_query:
        # autoescape: a typed % or _ is a character to find, not a wildcard.
        q = q.where(Message.body.contains(text_query, autoescape=True))
    if min_price_cents is not None:
        q = q.where(Message.price_cents >= min_price_cents)
    if max_price_cents is not None:
        q = q.where(Message.price_cents <= max_price_cents)
    if unsent_only:
        q = q.where(Message.is_unsent.is_(True))
    if sender_type == "crm":
        q = q.where(Message.direction == "out", or_(
            Message.sent_by_employee_id.is_not(None), Message.automation_kind.is_not(None)))
    elif sender_type == "employee":
        q = q.where(Message.direction == "out", Message.sent_by_employee_id.is_not(None),
                    Message.automation_kind.is_(None))
    elif sender_type == "automation":
        q = q.where(Message.direction == "out", Message.automation_kind.is_not(None))
    return q


def _keyset_where(q, *, before: tuple[datetime, int] | None, before_id: int | None):
    if before is not None:
        b_at, b_id = before
        return q.where(
            or_(
                Message.created_at < b_at,
                and_(Message.created_at == b_at, Message.message_id < b_id),
            )
        )
    if before_id is not None:
        return q.where(Message.message_id < before_id)
    return q


def _paid_row(r: Any, body_cap: int) -> dict[str, Any]:
    body = r.body or ""
    return {
        "account_id": r.account_id,
        "fan_id": r.fan_id,
        "message_id": r.message_id,
        "fan": {
            "username": r.of_username,
            "display_name": r.of_display_name,
            "avatar_url": r.avatar_url,
        },
        "body": body[:body_cap],
        "body_truncated": len(body) > body_cap,
        "media_count": r.media_count,
        "price_cents": r.price_cents,
        "is_paid": bool(r.is_paid) if r.is_paid is not None else False,
        "direction": r.direction,
        "is_tip": bool(r.is_tip),
        "sent_at": r.created_at.isoformat() if r.created_at else None,
        "purchased_at": r.purchased_at.isoformat() if r.purchased_at else None,
        "sent_by_employee_id": r.sent_by_employee_id,
        "employee_name": r.employee_name,
        "automation_kind": r.automation_kind,
        "mass_run_id": r.mass_run_id,
        "is_unsent": bool(r.is_unsent),
        "unsent_at": r.unsent_at.isoformat() if r.unsent_at else None,
        "unsent_reason": r.unsent_reason,
        "reply_seconds": (
            int((r.created_at - r.reply_to_at).total_seconds())
            if r.created_at is not None and r.reply_to_at is not None else None
        ),
        "is_mass_summary": False,
    }


def _newest_key(r: dict[str, Any]) -> tuple[str, int]:
    return r["sent_at"] or "", r["message_id"]


def _page(
    items: list[dict[str, Any]], mass_rows: list[dict[str, Any]], limit: int,
) -> dict[str, Any]:
    if mass_rows:
        items.extend(mass_rows)
        items.sort(key=_newest_key, reverse=True)
        items = items[:limit]

    if len(items) == limit:
        last = items[-1]
        next_before_id = last["message_id"]
        next_before_sent_at = last["sent_at"]
    else:
        next_before_id = None
        next_before_sent_at = None
    return {
        "rows": items,
        "next_before_id": next_before_id,
        "next_before_sent_at": next_before_sent_at,
    }


_CSV_HEADER = [
    "message_id",
    "account_id",
    "account_nickname",
    "fan_id",
    "fan_username",
    "fan_display_name",
    "direction",
    "sent_at_iso",
    "body",
    "media_count",
    "price_cents",
    "is_paid",
    "is_tip",
    "purchased_at_iso",
    "sent_by_employee_id",
    "employee_name",
    "automation_kind",
]


def _csv_row(row: Any, account_nicknames: dict[str, str]) -> list[Any]:
    return [
        row.message_id,
        row.account_id,
        account_nicknames.get(row.account_id, ""),
        row.fan_id,
        row.of_username or "",
        row.of_display_name or "",
        row.direction,
        row.created_at.isoformat() if row.created_at else "",
        of_plain(row.body)[:2000],
        row.media_count,
        row.price_cents,
        "" if row.is_paid is None else ("true" if row.is_paid else "false"),
        "true" if row.is_tip else "false",
        row.purchased_at.isoformat() if row.purchased_at else "",
        row.sent_by_employee_id or "",
        row.employee_name or "",
        row.automation_kind or "",
    ]


async def _runs_newest_first(
    s: AsyncSession, accounts, start: datetime | None, batch: int,
) -> AsyncIterator[tuple[list[int], datetime | None]]:
    # The walk ignores the page filters: a run's shown time counts all its messages, so a filtered walk could stop too early.
    seen: set[int] = set()
    upto: datetime | None = None
    size = batch * _WALK_ROWS_PER_RUN
    while accounts:
        walks = []
        for aid in accounts:
            q = select(Message.mass_run_id, Message.created_at).where(
                Message.account_id == aid, Message.direction == "out", Message.mass_run_id.is_not(None))
            walks.append(q if upto is None else q.where(Message.created_at <= upto))
        walk = _newest_first(walks, size).subquery()
        newest = func.max(walk.c.created_at).label("newest")
        got = (await s.execute(select(
            walk.c.mass_run_id, newest, func.min(walk.c.created_at).label("oldest"), func.count().label("n"),
        ).group_by(walk.c.mass_run_id).order_by(newest.desc()))).all()
        upto = min(r.oldest for r in got) if sum(r.n for r in got) == size else None
        if upto is not None and start is not None and upto < start:
            upto = None
        fresh = [r for r in got if r.mass_run_id not in seen and (start is None or r.newest >= start)]
        for i in range(0, len(fresh), batch):
            rest = fresh[i + batch].newest if i + batch < len(fresh) else upto
            yield [int(r.mass_run_id) for r in fresh[i:i + batch]], rest
        if upto is None:
            return
        seen.update(r.mass_run_id for r in got)
        size *= 4


async def _walk_mass_rows(
    s: AsyncSession, accounts, start: datetime | None, limit: int,
    build_query: Callable[[list[int]], Select[Any]],
    add_runs: Callable[[Sequence[Row[Any]], list[dict[str, Any]], _RunMeta], None],
) -> tuple[list[dict[str, Any]], _RunMeta] | None:
    rows_out: list[dict[str, Any]] = []
    meta: _RunMeta = {}
    looked = 0
    async for run_ids, older in _runs_newest_first(s, accounts, start, limit + 10):
        add_runs((await s.execute(build_query(run_ids))).all(), rows_out, meta)
        rows_out.sort(key=_newest_key, reverse=True)
        if older is not None and len(rows_out) >= limit and rows_out[limit - 1]["sent_at"] > older.isoformat():
            break
        looked += len(run_ids)
        if older is not None and len(meta) * _WALK_MAX_LOOKED_PER_KEPT < looked:
            return None
    return rows_out, meta


async def _collapsed_mass_rows(
    *,
    s: AsyncSession,
    start: datetime | None,
    end: datetime | None,
    account_ids: list[str] | None,
    employee_id: int | None,
    type_: str,
    before: tuple[datetime, int] | None,
    limit: int,
    text_query: str | None = None,
    min_price_cents: int | None = None,
    max_price_cents: int | None = None,
    unsent_only: bool = False,
    sender_type: str = "any",
) -> list[dict[str, Any]]:
    import read_cache
    import read_cache_load
    from attribution import mass_placeholder_message_id
    from db.engine import get_session
    from messages import local_mass_sales

    scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
    scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
    agg_tables = ("messages", "employees", "mass_runs", "mass_message_funnels", "mass_broadcast_cache")
    agg_key = (
        "collapsed_mass_agg", scoped_ids, start, end, employee_id, type_, before, limit,
        text_query, min_price_cents, max_price_cents, unsent_only, sender_type,
    )

    def _wanted(q):
        q = q.where(Message.mass_run_id.is_not(None), Message.direction == "out")
        if start is not None:
            q = q.where(Message.created_at >= start)
        if end is not None:
            q = q.where(Message.created_at <= end)
        if account_ids is not None:
            q = q.where(Message.account_id.in_(account_ids))
        if employee_id is not None:
            q = q.where(Message.sent_by_employee_id == employee_id)
        if type_ == "paid":
            q = q.where(Message.price_cents > 0)
        elif type_ == "free":
            q = q.where(Message.price_cents == 0)
        return _apply_dashboard_filters(
            q, text_query=text_query, min_price_cents=min_price_cents,
            max_price_cents=max_price_cents, unsent_only=unsent_only,
            sender_type=sender_type,
        )

    def _build_agg_query(run_ids: list[int] | None = None):
        wanted = _wanted(select(Message.mass_run_id))
        agg = (
            select(
                Message.account_id.label("account_id"),
                Message.mass_run_id.label("mass_run_id"),
                func.count(func.distinct(Message.fan_id)).label("recipient_count"),
                func.max(Message.body).label("body"),
                func.max(Message.price_cents).label("price_cents"),
                func.max(Message.media_count).label("media_count"),
                func.coalesce(
                    func.max(case((Message.funnel_step.is_(None), Message.created_at))),
                    func.max(Message.created_at),
                ).label("created_at"),
                func.min(Message.created_at).label("first_at"),
                func.max(Message.sent_by_employee_id).label("sent_by_employee_id"),
                func.max(Message.automation_kind).label("automation_kind"),
                func.max(Message.sender_name).label("sender_name"),
                func.max(Employee.display_name).label("employee_name"),
            )
            .select_from(Message)
            .outerjoin(Employee, Employee.id == Message.sent_by_employee_id)
            .where(Message.direction == "out")
            .group_by(Message.account_id, Message.mass_run_id)
        )
        if run_ids is None:
            agg = agg.where(Message.mass_run_id.in_(wanted))
        else:
            agg = agg.where(Message.mass_run_id.in_(run_ids)).having(func.max(case((wanted.whereclause, 1))) == 1)
        agg = agg.subquery()

        return (
            select(
                agg.c.account_id,
                agg.c.mass_run_id,
                agg.c.recipient_count,
                agg.c.body,
                agg.c.price_cents,
                agg.c.media_count,
                agg.c.created_at,
                agg.c.first_at,
                agg.c.sent_by_employee_id,
                agg.c.automation_kind,
                agg.c.sender_name,
                agg.c.employee_name,
                MassMessageFunnel.name.label("funnel_name"),
                MassRun.recipient_count.label("run_recipient_count"),
                MassRun.queue_id.label("queue_id"),
                MassBroadcastCache.sent_count.label("cache_sent"),
                MassBroadcastCache.viewed_count.label("cache_viewed"),
                MassRun.unsent_at.label("run_unsent_at"),
                MassBroadcastCache.is_canceled.label("cache_canceled"),
            )
            .select_from(agg)
            .outerjoin(MassRun, MassRun.id == agg.c.mass_run_id)
            .outerjoin(MassMessageFunnel, MassMessageFunnel.id == MassRun.funnel_id)
            .outerjoin(
                MassBroadcastCache,
                and_(
                    MassBroadcastCache.account_id == MassRun.account_id,
                    MassBroadcastCache.queue_id == MassRun.queue_id,
                ),
            )
        )

    def _add_runs(grouped, rows_out, meta) -> None:
        for g in grouped:
            rid = int(g.mass_run_id)
            meta[rid] = (g.first_at, int(g.queue_id) if g.queue_id is not None else None)
            synth_id = mass_placeholder_message_id(rid)
            created_at = g.created_at
            if before is not None and created_at is not None:
                b_at, b_id = before
                if not (created_at < b_at or (created_at == b_at and synth_id < b_id)):
                    continue
            body = g.body or ""
            rows_out.append({
                "account_id": g.account_id,
                "fan_id": 0,
                "message_id": synth_id,
                "fan": {"username": None, "display_name": None, "avatar_url": None},
                "body": body[:2000],
                "body_truncated": len(body) > 2000,
                "media_count": int(g.media_count or 0),
                "price_cents": int(g.price_cents or 0),
                "is_paid": False,
                "direction": "out",
                "is_tip": False,
                "sent_at": created_at.isoformat() if created_at else None,
                "purchased_at": None,
                "is_unsent": g.run_unsent_at is not None or bool(g.cache_canceled),
                "sent_by_employee_id": g.sent_by_employee_id,
                "employee_name": g.employee_name,
                "sender_name": g.sender_name,
                "automation_kind": g.automation_kind,
                "is_mass_summary": True,
                "mass_run_id": rid,
                "recipient_count": int(
                    g.cache_sent or g.run_recipient_count or g.recipient_count or 0
                ),
                "viewed_count": int(g.cache_viewed or 0),
                "purchased_count": 0,
                "earnings_cents": 0,
                "reply_seconds": None,
                "funnel_name": g.funnel_name,
            })

    async def _compute_base(sess: AsyncSession) -> tuple[list[dict[str, Any]], _RunMeta]:
        walked = None
        if end is None or end >= datetime.utcnow() - _WALK_WINDOW_AGE:
            accounts = scoped_ids if scoped_ids is not None else (await sess.execute(select(Account.id))).scalars().all()
            walked = await _walk_mass_rows(sess, accounts, start, limit, _build_agg_query, _add_runs)
        if walked is None:
            rows_out, meta = [], {}
            _add_runs((await sess.execute(_build_agg_query())).all(), rows_out, meta)
        else:
            rows_out, meta = walked
        rows_out.sort(key=_newest_key, reverse=True)
        rows_out = rows_out[:limit]
        keep = {r["mass_run_id"] for r in rows_out}
        return rows_out, {k: v for k, v in meta.items() if k in keep}

    if read_cache.session_dirty(s, agg_tables):
        base_out, run_meta = await _compute_base(s)
    else:
        async def _fresh():
            async with get_session() as s2:
                return await _compute_base(s2)

        agg_rows, agg_meta = await read_cache_load.load(agg_tables, agg_key, _fresh, account_id=scope_aid)
        base_out, run_meta = [{**r, "fan": dict(r["fan"])} for r in agg_rows], dict(agg_meta)

    out = base_out
    by_account: dict[str, list[int]] = {}
    for row in out:
        by_account.setdefault(row["account_id"], []).append(row["mass_run_id"])
    for aid, run_ids in by_account.items():
        firsts = [run_meta[r][0] for r in run_ids if run_meta[r][0] is not None]
        sales = await local_mass_sales(
            s, aid,
            runs={r: r for r in run_ids},
            queues={run_meta[r][1]: r for r in run_ids if run_meta[r][1] is not None},
            since=min(firsts) - timedelta(days=1) if firsts else None,
        )
        for row in out:
            if row["account_id"] == aid:
                row["purchased_count"], row["earnings_cents"] = sales.get(
                    row["mass_run_id"], (0, 0))
    return out
