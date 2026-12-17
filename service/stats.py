from __future__ import annotations

import asyncio
import copy
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

import csv_export
import of_stats_daily
from db.engine import get_session
import of_top_up
import stats_chat_export
import stats_employees
import stats_fans
import stats_ops
import stats_per_model
import stats_sales_records
import stats_window
import tx_rollup
import xlsx_io
from attribution_backfill import REVERSED_STATUSES, TRACKED_STATUSES



stats_guard = stats_window.stats_guard
_parse_date = stats_window.parse_date
scope_ids = stats_window.scope_ids
_bucket_allowed = stats_window.bucket_allowed
_range_days = stats_window.range_days
_bucket_edges = stats_window.bucket_edges
per_model = stats_per_model.per_model
_kind_bucket = stats_per_model._kind_bucket
per_automation = stats_ops.per_automation


router = APIRouter(dependencies=[Depends(stats_guard)])




async def _report_zone(account_id: str | None) -> ZoneInfo | None:
    return (await _report_prefs(account_id))[0]


async def _report_prefs(account_id: str | None) -> tuple[ZoneInfo | None, str]:
    from employees import agency_contexts
    from settings_api import applied_blob
    try:
        contexts = await agency_contexts(account_id=account_id)
    except HTTPException:
        return None, "monday"
    if len(contexts) != 1:
        return None, "monday"
    async with get_session() as s:
        prefs = await applied_blob(s, contexts[0].agency_user_id, "preferences")
    return (ZoneInfo(prefs["report_tz"]) if prefs.get("report_tz") else None), prefs.get("week_start") or "monday"


async def _day_sums(s, dims: tuple[str, ...], zone: ZoneInfo | None, *, fmt: str = "%Y-%m-%d",
                    **scope: Any) -> list[Any]:
    if fmt == "%Y-%m-%d" and (zone is None or getattr(zone, "key", None) in ("UTC", "Etc/UTC")):
        rows = await tx_rollup.window_sums(s, dims, bucket="day", **scope)
        return [
            {"day": r.bucket, **{d: getattr(r, d) for d in dims},
             **{m: int(getattr(r, m) or 0) for m in tx_rollup.MEASURES}}
            for r in rows if r.bucket
        ]
    days = None
    if tx_rollup.whole_hours(zone, scope.get("start"), scope.get("end")):
        rows = await tx_rollup.window_sums(s, dims, bucket="hour", **scope)
        days = tx_rollup.local_days({r.bucket for r in rows}, zone, fmt=fmt)
    if days is None:
        rows = await tx_rollup.window_sums(s, dims, bucket="minute", **scope)
        days = tx_rollup.local_days({r.bucket for r in rows}, zone, hourly=False, fmt=fmt)
    out: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        if (day := days.get(r.bucket)) is None:
            continue
        key = (day, *(getattr(r, d) for d in dims))
        acc = out.setdefault(key, {"day": day, **dict(zip(dims, key[1:])), **{m: 0 for m in tx_rollup.MEASURES}})
        for m in tx_rollup.MEASURES:
            acc[m] += int(getattr(r, m) or 0)
    return list(out.values())



_WEEK_SLOT = "%u %H"


def _week_slot(slot: str) -> dict[str, int]:
    weekday, hour = slot.split()
    return {"weekday": int(weekday), "hour": int(hour)}


_of_top_up_rows = of_top_up.rows_sql
# revenue and stats_per_model call `_of_top_ups` through this module global at call time: slop faults patch it here, so keep the alias.
_of_top_ups = of_top_up.top_ups
_plus = of_top_up.plus


_REVENUE_TABLES = ("transactions.core", "tx_daily", "tx_hourly", "of_earnings_daily", "accounts")
_REVENUE_INFLIGHT: dict[Any, asyncio.Task[dict[str, Any]]] = {}


@router.get("/admin/stats/revenue")
async def revenue(
    account_id: str | None = Query(None),
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    group_by: str = Query("day", pattern="^(day|hour|kind|hour_of_week)$"),
    include_net: bool = Query(False),
    by_kind: bool = Query(False),
    status: str = Query("tracked", pattern="^(tracked|reversed)$"),
) -> dict[str, Any]:
    """Sum + count of `transactions.amount_cents` bucketed by `day` (UTC, or
    the caller's Agency's report time zone, `_report_zone`), by `hour` (the
    local hour, as 'YYYY-MM-DDTHH:00' under `day`; Creator reports' "Hour",
    roadmap W5 5.4) or by `kind` (ppv / tip / subscription / rebill /
    custom). When grouping by day or hour, `kind` is null in the response;
    when grouping by kind, `day` is null.
    Both filters (account_id, from/to) are optional and AND-ed together.
    `account_id` takes several comma-separated Creators in one call, summed
    (roadmap 2.8); the report zone is the first one's Agency's.

    Read from the rollups (`tx_rollup.window_sums`: whole UTC days, else
    hours, the partial hours at a window's edges from the ledger rows); by
    day, each hour lands on its local day by the zone's offset at that hour
    (`_day_sums`).

    Rows are restricted to `TRACKED_STATUSES` ("cleared", "pending"), matching
    /admin/stats/per-model. Before 2026-08-29 this endpoint applied NO status
    predicate while per-model did, so the two surfaces summed different row sets
    and the dashboard's KPI card could never reconcile with its own creators
    table. `chargedback` / `refund_pending` is money leaving and is not revenue;
    `pending` IS counted, because the ledger writes rows pending and clears them
    ~7 days later — a cleared-only filter renders the current week $0.00.

    Two opt-in flags extend the response. Both default False and, when False,
    create no keys at all — the day/kind responses are byte-identical to what
    every existing caller already parses (locked by
    service/tests/test_stats_revenue.py):

    * `include_net=true` adds `net_cents` (OF's own post-fee figure, summed from
      `transactions.net_cents`) and `net_missing_count` to every row. Null nets
      — a WS-pumped row the ledger has not backfilled yet — are counted, never
      imputed: COALESCE-ing them to `amount_cents` would silently label gross as
      net. Note `net = gross - fee`; VAT is tracked separately and NOT deducted.
      It adds `fee_cents` and `vat_cents` too (OF's own per-row fee and VAT,
      summed; a row with no net has none either, so the same count discloses it).
    * `by_kind=true` (valid only with `group_by=day` or `hour`) nests a `by_kind[]` array
      of per-kind rows under each day. Nested rather than flat on purpose: the
      day-series callers consume with plain assignment (`byDay[r.day] = …`), not
      accumulation, so a flat day-x-kind list would make them silently keep only
      the last kind per day. Mirrors /admin/stats/per-employee's `per_account[]`.

    `status=reversed` reads the reversals (`REVERSED_STATUSES`) in place of the
    earnings, grouped and flagged the same way: Creator reports' Chargebacks
    chart. A reversal is dated by its sale (`occurred_at`; the ledger keeps no
    reversal time), where Infloww dates a refund by its credit date.

    OnlyFans fills in what the ledger missed: grouped by `day` or `kind`
    (earnings, not reversals), each complete (Creator, UTC day) whose own OF
    Statistics figure is stored (`of_earnings_daily`, of_stats_daily.py) reads
    the larger of OF's and the ledger's per category (`_of_top_ups`: OF's net
    over the ledger's is added, a derived gross, fee = gross - net, no VAT; a
    sale the ledger holds is never taken away). Today, and any day not read
    from OF yet, stay the ledger's. The response then adds `history_missing_days`: the
    (Creator, day) pairs before the Creator was added with neither, which a
    growth against the window must read as unknown.

    `group_by=hour_of_week` folds the window into the report zone's weekday
    and hour (Creator reports' Earnings heatmap): rows `{weekday, hour,
    total_cents, count}` (ISO weekday, 1 = Monday; hour 0-23), only the slots
    with a sale, each UTC hour of `tx_hourly` at the zone's wall clock then.
    """
    by_time = group_by in ("day", "hour")
    if by_kind and not by_time:
        raise HTTPException(
            status_code=400,
            detail="by_kind requires group_by=day or hour (it nests kinds inside each bucket)",
        )

    import read_cache

    account_ids, zone_id = await stats_window.report_scope_ids(account_id)
    zone = await _report_zone(zone_id)
    start = _parse_date(from_, field="from", zone=zone)
    end = _parse_date(to, field="to", zone=zone)
    statuses = REVERSED_STATUSES if status == "reversed" else TRACKED_STATUSES
    scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
    scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
    ckey = (
        "stats_revenue", scoped_ids, zone.key if zone is not None else None,
        start, end, group_by, bool(include_net), bool(by_kind), status, datetime.utcnow().date(),
    )
    hit, cached = read_cache.get(_REVENUE_TABLES, ckey, account_id=scope_aid)
    if hit:
        return copy.deepcopy(cached)

    st = read_cache.stamp(_REVENUE_TABLES, account_id=scope_aid)
    flight_key = (read_cache.db_engine.engine.url, ckey, scope_aid, st)
    task = _REVENUE_INFLIGHT.get(flight_key)
    if task is None:
        async def _run() -> dict[str, Any]:
            resp = await _revenue_uncached(
                account_ids=account_ids, zone=zone, start=start, end=end,
                group_by=group_by, by_time=by_time, include_net=include_net,
                by_kind=by_kind, status=status, statuses=statuses,
            )
            read_cache.store(_REVENUE_TABLES, ckey, copy.deepcopy(resp), st, account_id=scope_aid)
            return resp

        task = asyncio.create_task(_run())
        _REVENUE_INFLIGHT[flight_key] = task

        def _done(t: asyncio.Task[dict[str, Any]], k=flight_key) -> None:
            if _REVENUE_INFLIGHT.get(k) is t:
                _REVENUE_INFLIGHT.pop(k, None)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(_done)
    return copy.deepcopy(await asyncio.shield(task))


async def _revenue_uncached(
    *,
    account_ids: list[str] | None,
    zone: ZoneInfo | None,
    start: Any,
    end: Any,
    group_by: str,
    by_time: bool,
    include_net: bool,
    by_kind: bool,
    status: str,
    statuses: tuple[str, ...],
) -> dict[str, Any]:
    scope: dict[str, Any] = {"account_ids": account_ids, "start": start, "end": end, "where": {"status": statuses}}

    of_cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    gaps = None
    if status == "tracked" and group_by in ("day", "kind"):
        of_cells, gaps = await of_stats_daily.earnings_window(account_ids, start, end)

    async with get_session() as s:
        scope["ledger"] = await tx_rollup.ledger(s, account_ids)
        cur = scope["currency"] = scope["ledger"].scope(account_ids)
        if by_time:
            unit = "%Y-%m-%dT%H:00" if group_by == "hour" else "%Y-%m-%d"
            cells = await _day_sums(s, ("kind",), zone, fmt=unit, **scope)
        elif group_by == "hour_of_week":
            cells = await _day_sums(s, (), zone, fmt=_WEEK_SLOT, **scope)
        else:
            cells = [{"day": None, **r._asdict()}
                     for r in await tx_rollup.window_sums(s, ("kind",), **scope)]
        top = await _of_top_ups(s, of_cells, ("day",) if by_time else ())
        by_cur = await tx_rollup.window_sums(s, (), **{**scope, "currency": tx_rollup.SPLIT})
    if top:
        cells = _plus(cells, top if by_time else [{**c, "day": None} for c in top], ("day", "kind"))

    def _sum(group: list[dict[str, Any]], **keys: Any) -> SimpleNamespace:
        return SimpleNamespace(**keys, total_cents=sum(c["gross_cents"] for c in group),
                               count=sum(c["sales"] for c in group),
                               net_cents=sum(c["net_cents"] for c in group),
                               net_missing=sum(c["net_missing"] for c in group),
                               fee_cents=sum(c["fee_cents"] for c in group),
                               vat_cents=sum(c["vat_cents"] for c in group))

    grouped: dict[Any, list[dict[str, Any]]] = {}
    for c in cells:
        grouped.setdefault(c["kind"] if group_by == "kind" else c["day"], []).append(c)
    if group_by != "kind":
        rows = [_sum(grouped[d], day=d, kind=None) for d in sorted(grouped)]
    else:
        rows = sorted((_sum(g, day=None, kind=k) for k, g in grouped.items()),
                      key=lambda r: (-r.total_cents, r.kind))
    kind_rows = sorted((_sum([c], day=c["day"], kind=c["kind"]) for c in cells),
                       key=lambda r: (r.day or "", -r.total_cents, r.kind)) if by_kind else []

    def _base(r) -> dict[str, Any]:
        if group_by == "hour_of_week":
            d: dict[str, Any] = _week_slot(r.day)
        else:
            d = {"day": r.day if by_time else None,
                 "kind": r.kind if group_by == "kind" else None}
        d.update(total_cents=int(r.total_cents or 0), count=int(r.count or 0))
        if include_net:
            d["net_cents"] = int(r.net_cents or 0)
            d["net_missing_count"] = int(r.net_missing or 0)
            d["fee_cents"] = int(r.fee_cents or 0)
            d["vat_cents"] = int(r.vat_cents or 0)
        return d

    out = [_base(r) for r in rows]

    if by_kind:
        children: dict[str, list[dict[str, Any]]] = {}
        for r in kind_rows:
            c = {"kind": r.kind, "total_cents": int(r.total_cents or 0),
                 "count": int(r.count or 0)}
            if include_net:
                c["net_cents"] = int(r.net_cents or 0)
                c["net_missing_count"] = int(r.net_missing or 0)
            children.setdefault(r.day, []).append(c)
        for row in out:
            row["by_kind"] = children.get(row["day"], [])

    resp: dict[str, Any] = {"rows": out, "currency": cur}
    own = {"gross_cents": sum(r["total_cents"] for r in out), "net_cents": sum(r.net_cents or 0 for r in rows)}
    money = {r.currency: r._asdict() for r in by_cur if r.currency != cur} | {cur: own}
    resp["subtotals"] = tx_rollup.subtotals({c: int(m["gross_cents"] or 0) for c, m in money.items()})
    if include_net:
        for sub in resp["subtotals"]:
            sub["net_cents"] = int(money.get(sub["currency"], {}).get("net_cents") or 0)
    if gaps is not None:
        resp["history_missing_days"] = gaps
    return resp


router.include_router(stats_ops.router)


router.include_router(stats_fans.router)


router.include_router(stats_chat_export.router)


router.include_router(stats_ops.runs_router)


router.include_router(stats_employees.router)


router.include_router(stats_ops.coverage_router)


router.include_router(stats_per_model.router)


router.include_router(stats_sales_records.router)



XLSX_MAX_CELLS = 1_000_000


class XlsxExport(BaseModel):
    sheet: str = "Report"
    rows: list[list[str | int | float | None]]


@router.post("/admin/stats/xlsx", response_model=None)
async def xlsx_export(body: XlsxExport) -> Response:
    """The reports' Excel export (roadmap W5 5.9): Creator reports and
    Employee reports build the rows from the reads already on screen
    (app/lib/reportExport.ts) and this writes them as a one-sheet .xlsx with
    the standard library (`xlsx_io.write_xlsx`), so the app ships no Excel
    library. It reads nothing: the answer holds only the rows sent. Numbers
    stay number cells; an empty cell is null. Behind the reports' page grant
    and the "export" Function permission (permissions.py)."""
    if len(body.rows) > csv_export.CSV_MAX_ROWS:
        raise HTTPException(status_code=413, detail=f"at most {csv_export.CSV_MAX_ROWS} rows")
    if any(len(row) > xlsx_io.MAX_COLS for row in body.rows):
        raise HTTPException(status_code=413, detail=f"at most {xlsx_io.MAX_COLS} cells a row")
    if sum(len(row) for row in body.rows) > XLSX_MAX_CELLS:
        raise HTTPException(status_code=413, detail=f"at most {XLSX_MAX_CELLS} cells")
    data = xlsx_io.write_xlsx([["" if v is None else v for v in row] for row in body.rows], body.sheet)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="report.xlsx"', "Cache-Control": "no-store"})
