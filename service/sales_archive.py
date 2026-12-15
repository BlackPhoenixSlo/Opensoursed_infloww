from __future__ import annotations

import contextlib
import csv
import gzip
import io
import json
import os
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Iterator
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

import sales_attribution
from attribution_backfill import PPV_KINDS, TIP_KINDS, TRACKED_STATUSES
from csv_export import safe_cell
from sales_attribution import CREDITED_KINDS

UNASSIGNED = "Unassigned"
PREFIX = ["account_id", "name", "platform", "state", "left_at"]
MONEY = ["sales", "revenue_cents", "gross_cents", "net_cents", "fee_cents", "net_missing_count", "fee_missing_count"]
OF = ["of_net_cents", "of_gross_cents", "of_sales"]
CHATTER = ["employee_id", "employee_name", "sales", "gross_cents", "net_cents", "net_missing_count"]
_CHATTER_MONEY = ["sales", "gross_cents", "net_cents", "net_missing_count"]
_USD = "USD"


def enabled() -> bool:
    return os.environ.get("LEFT_CREATOR_SALES", "").strip().lower() in ("1", "true", "on", "yes")  ##ae_only


def _zero(keys: list[str]) -> dict:
    return dict.fromkeys(keys, 0)


def _add(into: dict, src: dict) -> None:
    for k in into:
        if k in src:
            into[k] += src[k]


def _norm_currency(raw: str | None) -> str:
    code = (raw or "").strip().upper()
    return code or _USD


@contextlib.asynccontextmanager
async def _one_read_snapshot(conn):
    if conn.in_transaction():
        if not (await conn.get_raw_connection()).driver_connection.in_transaction:
            await conn.exec_driver_sql("BEGIN")
        yield
        return
    await conn.exec_driver_sql("BEGIN")
    try:
        yield
    finally:
        await conn.rollback()


async def sales_watermark(conn, account_id: str) -> tuple[int, ...]:
    from db.models import OfEarningsDaily, Transaction as T

    tx_row = (await conn.execute(
        select(
            func.count(),
            func.coalesce(func.max(T.id), 0),
            func.coalesce(func.sum(T.amount_cents), 0),
            func.coalesce(func.sum(T.net_cents), 0),
            func.coalesce(func.sum(case((T.status == "cleared", 1), else_=0)), 0),
            func.coalesce(func.sum(case((T.status == "pending", 1), else_=0)), 0),
            func.coalesce(func.sum(case((T.status == "refunded", 1), else_=0)), 0),
            func.coalesce(func.sum(case((T.status == "chargedback", 1), else_=0)), 0),
        )
        .where(T.account_id == account_id)
    )).one()
    of_row = (await conn.execute(
        select(func.count(), func.coalesce(func.sum(OfEarningsDaily.net_cents), 0))
        .where(OfEarningsDaily.account_id == account_id)
    )).one()
    return tuple(int(v or 0) for v in (*tx_row, *of_row))


async def build(conn, account_id: str, now: datetime | None = None, include_csv: bool = True,
                *, with_watermark: bool = False) -> dict:
    async with _one_read_snapshot(conn):
        res = await _build(conn, account_id, now or datetime.utcnow(), include_csv=include_csv)
        if with_watermark:
            res["_watermark"] = await sales_watermark(conn, account_id)
        return res


async def _chatter_rows(conn, account_id: str, now: datetime) -> dict[tuple[str, str, int | None], dict]:
    from db.models import Transaction as T

    chat: dict[tuple[str, str, int | None], dict] = defaultdict(lambda: _zero(_CHATTER_MONEY))
    bind = getattr(conn, "conn", conn)
    ctx = None
    async with AsyncSession(bind=bind, expire_on_commit=False) as s:
        ctx = await sales_attribution.credit_context(s, [account_id], None, now)
    if account_id in ctx.rules:
        q = (
            select(
                T.id, T.account_id, T.kind, T.message_id, T.credit_employee_id, T.credit_rule,
                T.credit_automation_kind, T.credit_sender_id, T.credit_converter_id,
                T.credit_converter_at, T.amount_cents, T.net_cents, T.currency, T.occurred_at,
            )
            .where(T.account_id == account_id, T.status.in_(TRACKED_STATUSES), T.kind.in_(CREDITED_KINDS),
                   T.occurred_at <= now)
            .order_by(T.id)
        )
        for r in (await conn.execute(q)).all():
            shares = sales_attribution.credit_row(ctx, r)
            if not shares:
                continue
            month = r.occurred_at.strftime("%Y-%m")
            cur = _norm_currency(r.currency)
            missing = 1 if r.net_cents is None else 0
            eids = [eid for eid, _, _ in shares]
            if len(eids) == 1:
                _add(chat[(month, cur, eids[0])], {
                    "sales": 1, "gross_cents": int(r.amount_cents or 0),
                    "net_cents": int(r.net_cents or 0), "net_missing_count": missing,
                })
            else:
                gross_splits = dict(sales_attribution.split_evenly(int(r.amount_cents or 0), eids))
                net_splits = (dict(sales_attribution.split_evenly(int(r.net_cents), eids))
                              if r.net_cents is not None else None)
                for eid in eids:
                    _add(chat[(month, cur, eid)], {
                        "sales": 1, "gross_cents": gross_splits[eid],
                        "net_cents": net_splits[eid] if net_splits is not None else 0,
                        "net_missing_count": missing,
                    })
        return chat

    month_col = func.strftime("%Y-%m", T.occurred_at)
    emp_col = func.nullif(T.credit_employee_id, 0)
    cur_col = func.coalesce(T.currency, _USD)
    rows = (await conn.execute(
        select(month_col, cur_col, emp_col, func.count(), func.sum(T.amount_cents), func.sum(T.net_cents),
               func.sum(case((T.net_cents.is_(None), 1), else_=0)))
        .where(T.account_id == account_id, T.status.in_(TRACKED_STATUSES), T.kind.in_(CREDITED_KINDS),
               T.occurred_at <= now)
        .group_by(month_col, cur_col, emp_col)
    )).all()
    for month, cur, emp, n, gross, net, net_missing in rows:
        _add(chat[(str(month), _norm_currency(cur), emp)], {
            "sales": n, "gross_cents": gross or 0, "net_cents": net or 0,
            "net_missing_count": net_missing or 0,
        })
    return chat


async def _build(conn, account_id: str, now: datetime, include_csv: bool = True) -> dict:
    from db.models import Account, Employee, OfEarningsDaily, Transaction as T

    current = now.strftime("%Y-%m")
    name = (await conn.execute(select(Account.nickname).where(Account.id == account_id))).scalar()
    day = func.date(T.occurred_at)
    cur_col = func.coalesce(T.currency, _USD)
    tx = (await conn.execute(
        select(day, cur_col, func.count(), func.sum(T.amount_cents), func.sum(T.net_cents),
               func.sum(T.fee_cents), func.sum(case((T.net_cents.is_(None), 1), else_=0)),
               func.sum(case((T.fee_cents.is_(None), 1), else_=0)))
        .where(T.account_id == account_id, T.status.in_(TRACKED_STATUSES), T.kind.in_(CREDITED_KINDS),
               T.occurred_at <= now)
        .group_by(day, cur_col))).all()
    of = (await conn.execute(
        select(OfEarningsDaily.day, OfEarningsDaily.net_cents, OfEarningsDaily.gross_cents, OfEarningsDaily.sales)
        .where(OfEarningsDaily.account_id == account_id, OfEarningsDaily.category == "total",
               OfEarningsDaily.day <= now.date().isoformat()))).all()
    chat = await _chatter_rows(conn, account_id, now)
    emp_ids = {k[2] for k in chat if k[2] is not None}
    names = dict((await conn.execute(
        select(Employee.id, Employee.display_name).where(Employee.id.in_(emp_ids)))).all()) if emp_ids else {}

    days: dict[tuple[str, str], dict] = defaultdict(lambda: _zero(MONEY + OF))
    for d, cur, n, gross, net, fee, net_missing, fee_missing in tx:
        m = {"sales": n, "revenue_cents": gross or 0, "gross_cents": gross or 0, "net_cents": net or 0,
             "fee_cents": fee or 0, "net_missing_count": net_missing or 0, "fee_missing_count": fee_missing or 0}
        _add(days[(str(d), _norm_currency(cur))], m)
    for d, net, gross, sales in of:
        _add(days[(d, _USD)], {"of_net_cents": net, "of_gross_cents": gross, "of_sales": sales})

    active_currencies = sorted({c for _, c in days})
    primary_currency: str | None = (
        active_currencies[0] if len(active_currencies) == 1 else (None if len(active_currencies) > 1 else _USD)
    )

    months: dict[tuple[str, str], dict] = defaultdict(lambda: _zero(MONEY + OF))
    for cur in (active_currencies or [_USD]):
        months[(current, cur)] = _zero(MONEY + OF)
    for (d, cur), v in days.items():
        _add(months[(d[:7], cur)], v)

    by_currency_map: dict[str, dict] = defaultdict(lambda: _zero(MONEY + OF))
    for (_, cur), v in months.items():
        _add(by_currency_map[cur], v)
    by_currency = [{"currency": cur, **by_currency_map[cur]} for cur in sorted(by_currency_map)]

    if primary_currency is not None:
        totals = _zero(MONEY + OF)
        _add(totals, by_currency_map[primary_currency])
    else:
        totals = _zero(MONEY + OF)
        for cur, v in by_currency_map.items():
            totals["sales"] += v["sales"]
            totals["net_missing_count"] += v["net_missing_count"]
            totals["fee_missing_count"] += v["fee_missing_count"]
            if cur == _USD:
                totals["of_net_cents"] += v["of_net_cents"]
                totals["of_gross_cents"] += v["of_gross_cents"]
                totals["of_sales"] += v["of_sales"]

    res = {
        "account_id": account_id,
        "name": name,
        "currency": primary_currency,
        "built_at": now.isoformat(),
        "totals": totals,
        "by_currency": by_currency,
        "days": [{"day": d, "currency": cur, **days[(d, cur)]} for d, cur in sorted(days)],
        "months": [{"month": m, "mtd": m == current, "currency": cur, **months[(m, cur)]}
                   for m, cur in sorted(months)],
        "chatters": [{"month": m, "mtd": m == current, "currency": cur, "employee_id": e,
                      "employee_name": UNASSIGNED if e is None else names.get(e), **chat[(m, cur, e)]}
                     for m, cur, e in sorted(chat, key=lambda k: (k[0], k[1], k[2] is None, k[2] or 0))],
    }
    if include_csv:
        res["csv_gz"] = await _sales_csv_gz(conn, account_id, now)
    return res


def _sale_columns():
    from db.models import Transaction

    return [c for c in Transaction.__table__.columns if c.name != "raw_json"]


async def _sales_csv_gz(conn, account_id: str, now: datetime) -> bytes:
    from db.models import Transaction as T

    cols = _sale_columns()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, io.TextIOWrapper(gz, "utf-8", newline="") as text:
        out = csv.writer(text)
        out.writerow([c.name for c in cols])
        async for row in await conn.stream(select(*cols).where(
                T.account_id == account_id, T.kind.in_(PPV_KINDS + TIP_KINDS),
                T.occurred_at <= now).order_by(T.occurred_at, T.id)):
            out.writerow([safe_cell(v) for v in row])
    return buf.getvalue()


async def stream_live_sales_rows(conn, account_id: str, now: datetime, prefix: list) -> AsyncIterator[list]:
    from db.models import Transaction as T

    cols = [c for c in _sale_columns() if c.name != "account_id"]
    async for row in await conn.stream(select(*cols).where(
            T.account_id == account_id, T.kind.in_(PPV_KINDS + TIP_KINDS),
            T.occurred_at <= now).order_by(T.occurred_at, T.id)):
        yield prefix + list(row)


def _built_at(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


async def store(conn, archive: dict, platform: str, agency_user_id: str | None, left_at: datetime,
                *, only_if_newer: bool = False) -> None:
    from db.models import CreatorSalesArchive

    summary = {k: v for k, v in archive.items() if k not in ("csv_gz", "_watermark")}
    row = {"account_id": archive["account_id"], "left_at": left_at, "platform": platform,
           "agency_user_id": agency_user_id, "name": archive["name"], "tx_count": archive["totals"]["sales"],
           "gross_cents": archive["totals"]["gross_cents"], "net_cents": archive["totals"]["net_cents"],
           "summary_json": json.dumps(summary, default=str), "csv_gz": archive["csv_gz"]}
    if only_if_newer:
        existing = (await conn.execute(
            select(CreatorSalesArchive.tx_count, CreatorSalesArchive.summary_json)
            .where(CreatorSalesArchive.account_id == archive["account_id"], CreatorSalesArchive.left_at == left_at)
        )).first()
        if existing is not None:
            ex_count, ex_json = existing
            ex_summary = json.loads(ex_json) if ex_json else {}
            ex_at = _built_at(ex_summary.get("built_at"))
            new_at = _built_at(archive.get("built_at"))
            if ex_at is not None and (new_at is None or new_at <= ex_at):
                return
            if (ex_count or 0) > 0 and (archive["totals"]["sales"] or 0) == 0:
                return
            await conn.execute(
                CreatorSalesArchive.__table__.update()
                .where(CreatorSalesArchive.account_id == archive["account_id"], CreatorSalesArchive.left_at == left_at)
                .values(**{k: v for k, v in row.items() if k not in ("account_id", "left_at")})
            )
            return
    stmt = sqlite_insert(CreatorSalesArchive).values(**row).on_conflict_do_nothing(
        index_elements=["account_id", "left_at"])
    await conn.execute(stmt)


def _prefix(a: dict) -> list:
    left_at = a.get("left_at")
    return [a["account_id"], a.get("name"), a.get("platform"), a.get("state", "live"),
            left_at.isoformat() if isinstance(left_at, datetime) else (left_at or "")]


def csv_creator_months(archives: list[dict]) -> list[list]:
    keys = MONEY + OF
    return [PREFIX + ["month", "mtd", "currency", *keys],
            *[_prefix(a) + [m["month"], m["mtd"], m.get("currency") or "", *(m.get(k, 0) for k in keys)]
              for a in archives for m in a["months"]]]


def csv_chatter_months(archives: list[dict]) -> list[list]:
    def cell(c: dict, k: str):
        if k == "net_missing_count":
            return "" if c.get(k) is None else c[k]
        return c.get(k, 0)

    return [PREFIX + ["month", "mtd", "currency", *CHATTER],
            *[_prefix(a) + [c["month"], c["mtd"], c.get("currency") or "", *(cell(c, k) for k in CHATTER)]
              for a in archives for c in a["chatters"]]]


def csv_sales(archives: Iterable[dict]) -> Iterator[list]:
    header = [c.name for c in _sale_columns() if c.name != "account_id"]
    yield PREFIX + header
    for a in archives:
        with gzip.open(io.BytesIO(a["csv_gz"]), "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                yield _prefix(a) + [r.get(k, "") for k in header]


def to_csv(rows: Iterable[list]) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    for row in rows:
        out.writerow([safe_cell(v) for v in row])
    return buf.getvalue()
