from __future__ import annotations

import asyncio
import bisect
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select

import cell_mode
import msg_stats
import stats_window
import tx_rollup
from agency_context import agency_context
from attribution_backfill import PPV_KINDS, TIP_KINDS
from auth import get_request_user
from db.engine import get_session
from db.models import Account, ClockEvent, Employee, Message
from route_wire import parse_utc
from permissions import scoped_employee_ids
from sales_attribution import billable_owner_of, credited_sales, event_sales
from shift_time import creator_spans, minutes_up
from shifts_common import agency_account_ids, agency_employee_ids, json_body, shift_owner_context
from stats_window import parse_date as _parse_date, stats_guard

router = APIRouter(dependencies=[Depends(stats_guard)])

_UNATTRIBUTED_BUCKET = "Unattributed"


async def _only_chatters(own: set[int] | None, chatter_only: bool) -> set[int] | None:
    if not chatter_only:
        return own
    from permissions import role_holders
    chatters = await role_holders("chatter")
    return chatters if own is None else own & chatters


# Keep in sync with app/components/home/DashboardHeader.tsx CHANNEL_KINDS so the Messages/Tips cards on one page agree.
SERIES_MESSAGE_KINDS: tuple[str, ...] = ("ppv_message", "custom")
SERIES_TIP_KINDS: tuple[str, ...] = ("tip", "tip_post")


def _query_zone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def bucket_of(edges: list[datetime], at: datetime) -> int:
    return max(0, bisect.bisect_right(edges, at) - 1)


def _empty_employee_row(eid: int | None, display_name: str | None) -> dict[str, Any]:
    return {
        "employee_id": eid,
        "display_name": display_name,
        "messages_sent": 0,
        "ppv_conversions": 0,
        "revenue_cents": 0,
        "revenue_by_kind": {"ppv": 0, "tip": 0},
    }


@router.get("/admin/stats/per-employee")
async def per_employee(
    request: Request,
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    by_account: bool = Query(False),
    include_series: bool = Query(False),
    chatter_only: bool = Query(False),
    tz: str | None = Query(None),
) -> dict[str, Any]:
    """Per-employee revenue rollup. Each sale is credited by its Creator's
    Agency's Sales Settings rules (`sales_attribution.credited_sales`), whose
    Converters rule credits the last human chatter who messaged the fan within
    the Agency's window of the sale (1 h by default, materialised on the row);
    summed from the hourly rollup (`grouped=True`).

    Numbers per employee:
      • messages_sent     — count of outbound messages this op wrote by hand
                             in window, no mass or automated ones (S4)
      • ppv_conversions   — PPV sales credited to the op
      • revenue_cents     — SUM(amount_cents) of the sales credited to the op

    Special bucket: a sale credited to no one (no human chatter messaged the
    fan within the Converters window, no manual assignment, or a sale a rule
    leaves Unattributed) lands in an
    "Unattributed" synthetic bucket so the revenue stays visible in the
    per-employee total. `attribution_fallback` carries
    `sales_attribution.FALLBACK_LINE` when an Agency in scope has Shift
    schedule credited by Converters because its Time tracking is off, else null.

    ``by_account=true`` adds a `per_account[]` breakdown per employee.
    ``chatter_only=true`` keeps the Employees holding the Chatter role
    (`permissions.role_holders`), no Unattributed bucket.

    Under Role enforcement a chatter whose Data scope is not "all" gets only
    the rows its scope reaches (`permissions.scoped_employee_ids`), no Unattributed bucket.

    ``include_series=true`` (the Dashboard's Employee sales card) adds
    `series`: one point per local day of [from, to] (both required, else 422),
    `start` its date ("YYYY-MM-DD"). Each point sums the same credited sales
    as the `employees` rows, Unattributed included and the Data scope applied,
    so the points add up to the rows' revenue. `messages_cents` and
    `tips_cents` sum the kinds the Dashboard header's Messages and Tips tiles
    count (`SERIES_MESSAGE_KINDS`, `SERIES_TIP_KINDS`).

    ``tz`` (an IANA zone, the browser's) cuts the days, and reads date-only
    bounds, only when no report time zone resolves (`stats._report_zone` is
    None: none saved, or a chatter of several Agencies); a resolved report
    zone always wins. An unknown or malformed ``tz`` is ignored (UTC days)."""
    account_ids, _ = await stats_window.report_scope_ids(None)
    return await per_employee_rollup(
        from_, to, by_account, include_series, chatter_only, tz, account_ids=account_ids,
        own=await scoped_employee_ids(request.url.path),
    )


async def per_employee_rollup(from_: str | None, to: str | None, by_account: bool, include_series: bool,
                              chatter_only: bool, tz: str | None, *, account_ids: list[str] | None,
                              own: set[int] | None) -> dict[str, Any]:
    import stats
    own = await _only_chatters(own, chatter_only)
    zone = await stats._report_zone(None) or _query_zone(tz)
    start = _parse_date(from_, field="from", zone=zone)
    end = _parse_date(to, field="to", zone=zone)
    series_bucket = None
    if include_series:
        if start is None or end is None:
            raise HTTPException(status_code=422, detail="include_series needs both from and to")
        series_bucket = "hour" if tx_rollup.whole_hours(zone, start, end) else "minute"

    mq = (
        select(
            Message.sent_by_employee_id.label("employee_id"),
            Message.account_id.label("account_id"),
            func.count().label("messages_sent"),
        )
        .where(*await msg_stats.chatter_sends())
    )
    if account_ids is not None:
        mq = mq.where(Message.account_id.in_(account_ids))
    if start:
        mq = mq.where(Message.created_at >= start)
    if end:
        mq = mq.where(Message.created_at <= end)
    if by_account:
        mq = mq.group_by(Message.sent_by_employee_id, Message.account_id)
    else:
        mq = mq.group_by(Message.sent_by_employee_id)


    async def _run(stmt: Any) -> list[Any]:
        # Each task opens its own AsyncSession: one is not safe for concurrent execute() under asyncio.gather.
        async with get_session() as ss:
            return (await ss.execute(stmt)).all()

    # Unfiltered by user_id on purpose: data isolation is already account-scoped, and filtering this lookup showed bare "Employee #N" labels for chatter mirror Employees under a co-owner.
    emp_lookup_q = select(Employee.id, Employee.display_name)
    if by_account:
        acct_lookup_q = select(Account.id, Account.nickname)
        if account_ids is not None:
            acct_lookup_q = acct_lookup_q.where(Account.id.in_(account_ids))
        msg_rows, (credited, fallback), emp_rows, acct_rows = await asyncio.gather(
            _run(mq), credited_sales(account_ids, start, end, grouped=True, bucket=series_bucket),
            _run(emp_lookup_q), _run(acct_lookup_q),
        )
        account_labels: dict[str, str | None] = {aid: nick for aid, nick in acct_rows}
    else:
        msg_rows, (credited, fallback), emp_rows = await asyncio.gather(
            _run(mq), credited_sales(account_ids, start, end, grouped=True, bucket=series_bucket),
            _run(emp_lookup_q),
        )
        account_labels = {}

    names: dict[int, str | None] = {eid: dname for eid, dname in emp_rows}

    by_emp: dict[int | None, dict[str, Any]] = {}

    def _bucket(eid: int | None) -> dict[str, Any]:
        if eid in by_emp:
            return by_emp[eid]
        if eid is None:
            row = _empty_employee_row(None, _UNATTRIBUTED_BUCKET)
        else:
            row = _empty_employee_row(eid, names.get(eid))
        if by_account:
            row["per_account"] = {}
        by_emp[eid] = row
        return row

    def _acct_sub(emp_row: dict[str, Any], aid: str | None) -> dict[str, Any]:
        sub_map: dict[str | None, dict[str, Any]] = emp_row["per_account"]
        if aid in sub_map:
            return sub_map[aid]
        sub_map[aid] = {
            "account_id": aid,
            "account_nickname": account_labels.get(aid) if aid else None,
            "messages_sent": 0,
            "ppv_conversions": 0,
            "revenue_cents": 0,
            "revenue_by_kind": {"ppv": 0, "tip": 0},
        }
        return sub_map[aid]

    for r in msg_rows:
        eid = int(r.employee_id)
        emp_row = _bucket(eid)
        emp_row["messages_sent"] += int(r.messages_sent or 0)
        if by_account:
            aid = r.account_id
            sub = _acct_sub(emp_row, aid)
            sub["messages_sent"] += int(r.messages_sent or 0)

    by_cur: dict[tuple, dict[str | None, int]] = {}
    for c in credited:
        targets = [_bucket(c.employee_id)]
        keys = [(c.employee_id,)]
        if by_account:
            targets.append(_acct_sub(targets[0], c.account_id))
            keys.append((c.employee_id, c.account_id))
        for key in keys:
            tx_rollup.add(by_cur.setdefault(key, {}), c.currency, c.amount_cents)
        if c.currency != tx_rollup.USD:
            continue
        is_ppv = c.kind in PPV_KINDS
        ppv_c = c.amount_cents if is_ppv else 0
        tip_c = c.amount_cents if c.kind in TIP_KINDS else 0
        for row in targets:
            row["revenue_cents"] += c.amount_cents
            row["ppv_conversions"] += c.sales if is_ppv else 0
            row["revenue_by_kind"]["ppv"] += ppv_c
            row["revenue_by_kind"]["tip"] += tip_c

    for eid, emp_row in by_emp.items():
        emp_row["subtotals"] = tx_rollup.subtotals(by_cur.get((eid,), {}))
        for aid, sub in emp_row.get("per_account", {}).items():
            sub["subtotals"] = tx_rollup.subtotals(by_cur.get((eid, aid), {}))
    if by_account:
        for emp_row in by_emp.values():
            sub_map: dict[str | None, dict[str, Any]] = emp_row["per_account"]
            emp_row["per_account"] = sorted(
                sub_map.values(),
                key=lambda x: x["revenue_cents"],
                reverse=True,
            )

    rows = [r for r in by_emp.values() if own is None or r["employee_id"] in own]
    out = sorted(rows, key=lambda x: x["revenue_cents"], reverse=True)
    result = {"employees": out, "attribution_fallback": fallback,
              "subtotals": tx_rollup.merge(*(r["subtotals"] for r in out))}
    if include_series:
        edges = stats_window.bucket_edges("day", start, end, zone, "monday")
        points = [{"start": edge.replace(tzinfo=timezone.utc).astimezone(zone or timezone.utc).strftime("%Y-%m-%d"),
                   "revenue_cents": 0, "messages_cents": 0, "tips_cents": 0} for edge in edges]
        for sale in credited:
            if sale.occurred_at is None or (own is not None and sale.employee_id not in own) \
                    or sale.currency != tx_rollup.USD:
                continue
            point = points[bucket_of(edges, sale.occurred_at)]
            point["revenue_cents"] += sale.amount_cents
            if sale.kind in SERIES_MESSAGE_KINDS:
                point["messages_cents"] += sale.amount_cents
            if sale.kind in SERIES_TIP_KINDS:
                point["tips_cents"] += sale.amount_cents
        result["series"] = points
    return result


_CHAT_COUNTS = ("direct_messages_sent", "direct_ppvs_sent", "ppvs_unlocked", "character_count", "fans_chatted",
                "sales_cents", "ppv_sales_cents", "tip_sales_cents", "direct_message_sales_cents",
                "mass_message_sales_cents", "priority_mass_message_sales_cents", "fans_who_spent", "replies")


def _shown(eid: int | None, auto: int | None, own: set[int] | None) -> bool:
    return eid is not None and eid != auto and (own is None or eid in own)


def _pct(num: float, den: float) -> float | None:
    return round(num * 100.0 / den, 2) if den else None


async def _clocked_minutes(employee_ids: list[int], start: datetime, end: datetime) -> dict[int, int]:
    if not employee_ids:
        return {}
    now = datetime.utcnow()
    async with get_session() as s:
        events = (await s.execute(
            select(ClockEvent.employee_id, ClockEvent.in_utc, ClockEvent.out_utc)
            .where(ClockEvent.employee_id.in_(employee_ids), ClockEvent.in_utc <= end,
                   or_(ClockEvent.out_utc.is_(None), ClockEvent.out_utc > start)))).all()
    seconds: dict[int, float] = {}
    for eid, lo, hi in events:
        worked = (min(hi or now, end) - max(lo, start)).total_seconds()
        if worked > 0:
            seconds[eid] = seconds.get(eid, 0.0) + worked
    return {eid: minutes_up(sec) for eid, sec in seconds.items()}


@router.get("/admin/stats/chatting-stats")
async def chatting_stats(
    request: Request,
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    chatter_only: bool = Query(False),
    bucket: str | None = Query(None, pattern="^(hour|day|week|month)$"),
    clocked_only: bool = Query(False),
) -> dict[str, Any]:
    """Employee reports' Chatting statistics (roadmap W5 5.2): one row per
    Employee, with the Creators it worked on (`per_account[]`), of Infloww's
    chatting metrics over the window (the last 30 days when unbounded).

      • sales_cents, ppv_sales_cents, tip_sales_cents — the sales credited
        by the Sales Settings rules, as `per_employee`'s revenue
      • direct_message_sales_cents, mass_message_sales_cents,
        priority_mass_message_sales_cents — the sales of the messages
        credited to the Employee, direct, in a mass message or in a Priority
        mass message (`msg_stats.channel_sales`), USD-ledger Creators only
      • direct_messages_sent, direct_ppvs_sent, ppvs_unlocked,
        character_count, fans_chatted — its own sends (`msg_stats.send_stats`);
        fans chatted add up each Creator's distinct fans
      • fans_who_spent, avg_spend_per_fan_cents — the fans who paid its
        direct messages or tipped in its chats, and their direct and tip spend
      • replies, avg_reply_seconds — `msg_stats.reply_stats`
      • golden_ratio, unlock_rate, fan_cvr — percentages, null on a zero base
      • clocked_minutes and the per-clocked-hour rates of direct and tip
        sales, messages and fans chatted: null with no clocked time, and
        always null for a chatter, as the Timesheet refuses chatters

    The Automation sentinel and the Unattributed sales get no row. Under
    Role enforcement a chatter whose Data scope is not "all" gets only the
    rows its scope reaches (`permissions.scoped_employee_ids`), as `per_employee`, and
    ``chatter_only=true`` keeps the Chatter role's (`permissions.role_holders`)
    and answers that roster as `chatter_ids` (an owner session; else null).

    `bucket` (hour, day, week or month) answers the charts instead: the
    window's time series (`_chatting_series`), of every Employee in scope
    and of each.

    ``clocked_only=true`` answers only ``{"clocked": {employee_id: minutes}}``
    of every clocked Employee of the caller's Agency (every Agency's for a
    master), for the app to join with the Data Cells' rows; ``clocked`` is
    null where clocked time is unavailable (a chatter, a Data Cell)."""
    import stats
    from chatters import get_request_chatter
    own = await _only_chatters(await scoped_employee_ids(request.url.path), chatter_only)
    is_chatter = get_request_user() is None and get_request_chatter() is not None
    clock_unavailable = is_chatter or (cell_mode.cells_on() and not cell_mode.is_control())
    zone, week_start = await stats._report_prefs(None)
    end = _parse_date(to, field="to", zone=zone) or datetime.utcnow()
    start = _parse_date(from_, field="from", zone=zone) or end - timedelta(days=30)
    if clocked_only:
        if clock_unavailable:
            return {"clocked": None}
        auto = await msg_stats.automation_id()
        ctx = await agency_context()
        q = select(ClockEvent.employee_id).distinct().where(
            ClockEvent.employee_id.is_not(None), ClockEvent.in_utc <= end,
            or_(ClockEvent.out_utc.is_(None), ClockEvent.out_utc > start))
        if not ctx.is_master:
            q = q.where(ClockEvent.agency_user_id == ctx.agency_user_id)
        async with get_session() as s:
            ids = (await s.execute(q)).scalars().all()
        return {"clocked": await _clocked_minutes(sorted(e for e in ids if _shown(e, auto, own)), start, end)}
    account_ids, _ = await stats_window.report_scope_ids(None)
    if bucket is not None:
        return await _chatting_series(bucket, start=start, end=end, zone=zone, week_start=week_start, own=own,
                                      account_ids=account_ids)

    async def _read(fn: Any) -> Any:
        async with get_session() as ss:
            return await fn(ss, account_ids=account_ids, start=start, end=end)

    async def _ledger() -> tx_rollup.Ledger:
        async with get_session() as ss:
            return await tx_rollup.ledger(ss, account_ids)

    sends, replies, channels, (credited, fallback), auto, book = await asyncio.gather(
        _read(msg_stats.send_stats), _read(msg_stats.reply_stats), _read(msg_stats.channel_sales),
        credited_sales(account_ids, start, end, grouped=True), msg_stats.automation_id(),
        _ledger())

    cells: dict[tuple[int, str], dict[str, Any]] = {}

    def _cell(eid: int | None, aid: str) -> dict[str, Any] | None:
        if not _shown(eid, auto, own):
            return None
        return cells.setdefault((int(eid), aid), {**dict.fromkeys(_CHAT_COUNTS, 0), "chat_tip_cents": 0,
                                                  "reply_seconds": 0.0, "usd_fans_chatted": 0})

    for r in sends:
        if (c := _cell(r.employee_id, r.account_id)) is not None:
            c.update(direct_messages_sent=int(r.messages), direct_ppvs_sent=int(r.ppvs or 0),
                     ppvs_unlocked=int(r.unlocked or 0), character_count=int(r.chars or 0),
                     fans_chatted=int(r.fans),
                     usd_fans_chatted=int(r.fans) if book.of(r.account_id) == tx_rollup.USD else 0)
    for r in replies:
        if (c := _cell(r.employee_id, r.account_id)) is not None:
            c.update(replies=int(r.replies), reply_seconds=float(r.reply_seconds or 0))
    for r in channels:
        if book.of(r.account_id) == tx_rollup.USD and (c := _cell(r.employee_id, r.account_id)) is not None:
            c.update(direct_message_sales_cents=r.direct_cents, mass_message_sales_cents=r.mass_cents,
                     priority_mass_message_sales_cents=r.priority_cents, chat_tip_cents=r.tip_cents,
                     fans_who_spent=r.spenders)
    by_cur: dict[int, dict[str | None, int]] = {}
    for cs in credited:
        if (c := _cell(cs.employee_id, cs.account_id)) is not None:
            tx_rollup.add(by_cur.setdefault(int(cs.employee_id), {}), cs.currency, cs.amount_cents)
            if cs.currency != tx_rollup.USD:
                continue
            c["sales_cents"] += cs.amount_cents
            c["ppv_sales_cents"] += cs.amount_cents if cs.kind in PPV_KINDS else 0
            c["tip_sales_cents"] += cs.amount_cents if cs.kind in TIP_KINDS else 0

    emp_ids = sorted({eid for eid, _ in cells})
    async with get_session() as s:
        names = dict((await s.execute(select(Employee.id, Employee.display_name)
                                      .where(Employee.id.in_(emp_ids)))).all()) if emp_ids else {}
        nicks = dict((await s.execute(select(Account.id, Account.nickname)
                                      .where(Account.id.in_({aid for _, aid in cells})))).all()) if cells else {}
    clocked = {} if clock_unavailable else await _clocked_minutes(emp_ids, start, end)

    by_emp: dict[int, dict[str, Any]] = {}
    for (eid, aid), c in sorted(cells.items(), key=lambda kv: -kv[1]["sales_cents"]):
        row = by_emp.setdefault(eid, {"employee_id": eid, "display_name": names.get(eid), "per_account": [],
                                      **dict.fromkeys(c, 0)})
        for k, v in c.items():
            row[k] += v
        row["per_account"].append({"account_id": aid, "account_nickname": nicks.get(aid)})
    out = []
    take = dict.get if cell_mode.cells_on() else dict.pop
    for eid, row in by_emp.items():
        tips, seconds = take(row, "chat_tip_cents"), take(row, "reply_seconds")
        usd_chatted = take(row, "usd_fans_chatted")
        spent = row["direct_message_sales_cents"] + tips
        minutes = None if clock_unavailable else clocked.get(eid, 0)
        subs = tx_rollup.subtotals(by_cur.get(eid, {}))
        mixed = any(x["currency"] != tx_rollup.USD and x["cents"] for x in subs)

        def hourly(n: float, minutes: int | None = minutes) -> float | None:
            return round(n * 60 / minutes, 2) if minutes else None
        out.append({
            **row,
            "subtotals": subs,
            "golden_ratio": _pct(row["direct_ppvs_sent"], row["direct_messages_sent"]),
            "unlock_rate": _pct(row["ppvs_unlocked"], row["direct_ppvs_sent"]),
            "fan_cvr": _pct(row["fans_who_spent"], usd_chatted),
            "avg_spend_per_fan_cents": spent // row["fans_who_spent"] if row["fans_who_spent"] else None,
            "avg_reply_seconds": round(seconds / row["replies"]) if row["replies"] else None,
            "clocked_minutes": minutes,
            "sales_per_clocked_hour_cents": int(spent * 60 // minutes) if minutes and not mixed else None,
            "messages_per_clocked_hour": hourly(row["direct_messages_sent"]),
            "fans_chatted_per_clocked_hour": hourly(row["fans_chatted"]),
        })
    out.sort(key=lambda x: x["sales_cents"], reverse=True)
    roster = sorted(own) if chatter_only and own is not None and not is_chatter else None
    return {"employees": out, "attribution_fallback": fallback, "chatter_ids": roster,
            "subtotals": tx_rollup.merge(*(r["subtotals"] for r in out))}


_SERIES = ("sales_cents", "direct_messages_sent", "direct_ppvs_sent", "ppvs_unlocked", "fans_chatted")


async def _chatting_series(bucket: str, *, start: datetime, end: datetime, zone: ZoneInfo | None,
                           week_start: str, own: set[int] | None, account_ids: list[str] | None) -> dict[str, Any]:
    days = stats_window.range_days(start, end)
    if not stats_window.bucket_allowed(bucket, days):
        raise HTTPException(status_code=400, detail=f"Shown by {bucket} does not fit a {days}-day range")
    edges = stats_window.bucket_edges(bucket, start, end, zone, week_start)
    by = "hour" if tx_rollup.whole_hours(zone, start, end) else "minute"

    async def _sends() -> list[Any]:
        async with get_session() as ss:
            return await msg_stats.send_stats(ss, account_ids=account_ids, start=start, end=end, edges=edges)

    sends, (credited, fallback), auto = await asyncio.gather(
        _sends(), credited_sales(account_ids, start, end, grouped=True, bucket=by), msg_stats.automation_id())
    tz = zone or timezone.utc
    by_cur: dict[str | None, int] = {}
    usd = []
    for cs in credited:
        if _shown(cs.employee_id, auto, own) and cs.occurred_at is not None:
            tx_rollup.add(by_cur, cs.currency, cs.amount_cents)
            if cs.currency == tx_rollup.USD:
                usd.append(cs)
    points, by_employee = fold_series(edges, sends, usd, auto, own, tz)
    return {"bucket": bucket, "series": points, "by_employee": by_employee, "attribution_fallback": fallback,
            "subtotals": tx_rollup.subtotals(by_cur)}


def fold_series(edges: list[datetime], sends: list[Any], credited: list[Any], auto: int | None,
                own: set[int] | None, tz: tzinfo) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, int]]]]:
    points = [{"start": e.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%Y-%m-%dT%H:%M"),
               **dict.fromkeys(_SERIES, 0)} for e in edges]
    by_emp: dict[int, list[dict[str, int]]] = {}

    def _add(eid: int, i: int, **figures: int) -> None:
        own_points = by_emp.setdefault(eid, [dict.fromkeys(_SERIES, 0) for _ in edges])
        for k, v in figures.items():
            own_points[i][k] += v
            points[i][k] += v
    for r in sends:
        if _shown(r.employee_id, auto, own):
            _add(int(r.employee_id), r.bucket, direct_messages_sent=int(r.messages), direct_ppvs_sent=int(r.ppvs or 0),
                 ppvs_unlocked=int(r.unlocked or 0), fans_chatted=int(r.fans))
    for cs in credited:
        if _shown(cs.employee_id, auto, own) and cs.occurred_at is not None:
            _add(int(cs.employee_id), bucket_of(edges, cs.occurred_at), sales_cents=cs.amount_cents)
    return points, {str(k): v for k, v in sorted(by_emp.items())}


_CELL_SALES_MAX = 5000


def _posted_event(raw: Any, agency_user_id: str) -> ClockEvent:
    if not isinstance(raw, dict):
        raise HTTPException(status_code=422, detail="each event must be an object")
    try:
        ev_id, emp = int(raw["clock_event_id"]), raw.get("employee_id")
        emp = None if emp is None else int(emp)
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="clock_event_id and employee_id must be integers") from None
    acc = raw.get("account_id")
    out = raw.get("out_utc")
    return ClockEvent(id=ev_id, agency_user_id=agency_user_id, employee_id=emp,
                      account_id=None if acc is None else str(acc), in_utc=parse_utc(raw.get("in_utc"), "in_utc"),
                      out_utc=None if out is None else parse_utc(out, "out_utc"))


shift_sales_router = APIRouter()


@shift_sales_router.post("/admin/stats/shift-sales")
async def shift_sales(request: Request) -> dict[str, Any]:
    ctx = await shift_owner_context()
    body = await json_body(request)
    raw = body.get("events")
    if not isinstance(raw, list) or len(raw) > _CELL_SALES_MAX:
        raise HTTPException(status_code=422, detail=f"events must be a list of at most {_CELL_SALES_MAX}")
    lo = parse_utc(body["from"], "from") if body.get("from") is not None else None
    hi = parse_utc(body["to"], "to") if body.get("to") is not None else None
    now = datetime.utcnow()
    stop = min(hi, now) if hi is not None else None
    async with get_session() as s:
        events = [_posted_event(r, ctx.agency_user_id) for r in raw]
        known = await agency_employee_ids(s, ctx.agency_user_id, list({e.employee_id for e in events
                                                                        if e.employee_id is not None}))
        events = [e for e in events if e.employee_id in known]
        mine = await agency_account_ids(s, ctx.agency_user_id)
        owned = cell_mode.owned_set()
        spans = [(ev, aid, start, end) for ev, aid, start, end in await creator_spans(s, events, now)
                 if aid in mine and (owned is None or aid in owned) and ev.employee_id is not None and start < end]
        owner = await billable_owner_of(s, sorted({aid for _, aid, _, _ in spans}))
        spans = [span for span in spans if owner.get(span[1]) == ctx.agency_user_id]
        sales = await event_sales(s, events, now, spans, clock_agency=ctx.agency_user_id)
    shares: dict[tuple[int, int, str, str | None], tuple[int, set[str]]] = {}
    for ev_id, credited in sales.items():
        for c in credited:
            if (lo is not None and c.occurred_at < lo) or (stop is not None and c.occurred_at >= stop):
                continue
            key = (ev_id, c.employee_id, c.account_id, c.currency)
            cents, txs = shares.get(key, (0, set()))
            shares[key] = (cents + c.amount_cents, txs | {c.tx_id})
    return {"shares": [{"clock_event_id": ev_id, "employee_id": emp, "account_id": acc,
                        "cents": int(cents), "currency": cur, "sales": len(txs)}
                       for (ev_id, emp, acc, cur), (cents, txs) in shares.items()]}
