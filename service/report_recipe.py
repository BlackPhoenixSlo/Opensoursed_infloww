from __future__ import annotations

import contextlib
import csv
import io
import os
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, AsyncIterator, Awaitable, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

import cell_mode
import csv_export
import msg_stats
import of_stats_daily
import report_files
import report_recipe_decide as rd
import tx_rollup
import xlsx_io
from agency_context import AgencyContext
from agency_scope import agency_account_ids
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from db.models import Account, Employee, Fan, User, UserAccount
from stats_employees import bucket_of
from stats_window import bucket_edges, live_only, parse_bound
from tenant_keys import billable_owners

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_running: set[str] = set()
MAX_FILE_BYTES = report_files.MAX_BYTES_PER_USER


class RecipeError(Exception):

    def __init__(self, errors: dict[str, str], status: int = 400):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors
        self.status = status


@dataclass
class Table:
    columns: list[str]
    rows: list[list[Any]]
    frm: date
    to: date
    tz: str
    dataset: str
    notes: list[str]
    currency: str = tx_rollup.USD
    subtotals: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class AgencyScope:
    nicknames: dict[str, str]
    co_owned: frozenset[str]
    employees: dict[int, str]
    zone: ZoneInfo | None
    week_start: str
    today: date


@dataclass
class _Scope:
    ids: list[str]
    start: datetime
    end: datetime
    zone: ZoneInfo | None
    week_start: str
    employees: dict[int, str]
    book: tx_rollup.Ledger
    currency: str
    merge: bool = False


@dataclass
class Parts:
    recipe: rd.Recipe
    frm: date
    to: date
    tz: str
    ids: list[str]
    currency: str
    mixed: bool
    cells: list[dict[str, Any]]
    names: dict[str, dict[Any, str]]
    notes: list[str]
    subtotals: list[dict[str, Any]] | None
    native_currency: str = tx_rollup.USD


def _zone(name: Any) -> ZoneInfo | None:
    try:
        return ZoneInfo(name) if name else None
    except (ValueError, KeyError):
        return None


async def agency_scope(s: AsyncSession, user_id: str, now: datetime) -> AgencyScope:
    from settings_api import applied_blob
    prefs = await applied_blob(s, user_id, "preferences")
    owned = sorted(await agency_account_ids(s, user_id))
    links: dict[str, list[tuple[str, bool]]] = {}
    if owned:
        for aid, uid, is_admin in (await s.execute(
                select(UserAccount.account_id, UserAccount.user_id, User.is_admin)
                .join(User, User.id == UserAccount.user_id).where(UserAccount.account_id.in_(owned)))).all():
            links.setdefault(aid, []).append((uid, bool(is_admin)))
    co_owned = frozenset(a for a, ls in links.items() if any(o != user_id for o in billable_owners(ls)))
    nick = dict((await s.execute(
        select(Account.id, Account.nickname).where(Account.id.in_(owned)))).all()) if owned else {}
    emps = (await s.execute(select(Employee.id, Employee.display_name).where(Employee.user_id == user_id))).all()
    zone = _zone(prefs.get("report_tz"))
    return AgencyScope(nicknames={a: nick.get(a) or a for a in owned}, co_owned=co_owned,
                       employees={int(i): nm or f"Employee {i}" for i, nm in emps}, zone=zone,
                       week_start=prefs.get("week_start") or "monday", today=rd.today_in(zone, now))


Cells = tuple[list[dict[str, Any]], dict[str, dict[Any, str]], list[str], list[dict[str, Any]] | None]


def history_note(gaps: int) -> str:
    return (f"{gaps} Creator-day{'' if gaps == 1 else 's'} before a Creator was added have no OnlyFans figure "
            "stored: totals there are our ledger's only and may be low")


def _money_notes(currency: str, mixed: bool, subtotals: list[dict[str, Any]] | None) -> list[str]:
    notes = [f"{s['currency']} {s['cents'] / 100:.2f} is left out: report money is {currency} only"
             for s in subtotals or [] if s["currency"] != currency]
    if mixed:
        notes.append("Creators banking more than one currency are left out")
    return notes


def _money_source(r: rd.Recipe) -> str:
    return next(m.source[0] for m in rd.CATALOGUE[r.dataset].metrics.values() if m.unit == "money")


def _subtotals(r: rd.Recipe, sc: _Scope, cells: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    if len(sc.ids) == 1 and not sc.merge:
        return None
    by: dict[str | None, int] = {}
    for c in cells:
        tx_rollup.add(by, c["currency"], int(c.get(_money_source(r)) or 0))
    return tx_rollup.subtotals(by)


async def _sales(r: rd.Recipe, sc: _Scope) -> Cells:
    import stats
    of_cells, gaps = await of_stats_daily.earnings_window(sc.ids, sc.start, sc.end)
    async with get_session() as s:
        cells = await stats._day_sums(s, ("account_id", "kind", "currency"), sc.zone, account_ids=sc.ids, start=sc.start,
                                      end=sc.end, ledger=sc.book, currency=tx_rollup.SPLIT,
                                      where={"status": TRACKED_STATUSES})
        top = await stats._of_top_ups(s, of_cells, ("account_id", "day"))
    if top:
        cells = stats._plus(cells, [{**t, "currency": tx_rollup.USD} for t in top],
                            ("day", "account_id", "kind", "currency"))
    unit = rd.time_unit(r.group_by)
    out = []
    for c in cells:
        kind = rd.sales_kind(c["kind"])
        if r.kinds and kind not in r.kinds:
            continue
        cell = {**c, "creator": c["account_id"], "kind": kind}
        if unit:
            cell[unit] = rd.period_label(c["day"], unit, sc.week_start)
        out.append(cell)
    return out, {}, [history_note(gaps)] if gaps else [], _subtotals(r, sc, out)


async def _employee_sales(r: rd.Recipe, sc: _Scope) -> Cells:
    from sales_attribution import credited_sales
    bucket = "hour" if tx_rollup.whole_hours(sc.zone, sc.start, sc.end) else "minute"
    sales, fallback = await credited_sales(sc.ids, sc.start, sc.end, grouped=True, bucket=bucket)
    unit = rd.time_unit(r.group_by)
    edges = bucket_edges(unit, sc.start, sc.end, sc.zone, sc.week_start) if unit else []
    out = []
    for c in sales:
        eid = c.employee_id or None
        if eid is not None and eid not in sc.employees:
            continue
        if r.employees and eid not in r.employees:
            continue
        kind = rd.ledger_kind(c.kind)
        if r.kinds and kind not in r.kinds:
            continue
        cell = {"employee": eid, "creator": c.account_id, "kind": kind, "amount_cents": c.amount_cents,
                "sales": c.sales, "currency": c.currency}
        if unit:
            if c.occurred_at is None:
                continue
            cell[unit] = rd.edge_label(edges[bucket_of(edges, c.occurred_at)], sc.zone, unit)
        out.append(cell)
    return out, {}, [fallback] if fallback else [], _subtotals(r, sc, out)


async def _chat_activity(r: rd.Recipe, sc: _Scope) -> Cells:
    unit = rd.time_unit(r.group_by)
    edges = bucket_edges(unit, sc.start, sc.end, sc.zone, sc.week_start) if unit else None
    async with get_session() as s:
        rows = await msg_stats.send_stats(s, account_ids=sc.ids, start=sc.start, end=sc.end, edges=edges)
    out = []
    for row in rows:
        if row.employee_id not in sc.employees or (r.employees and row.employee_id not in r.employees):
            continue
        cell = {"employee": row.employee_id, "creator": row.account_id, "messages": int(row.messages or 0),
                "ppvs": int(row.ppvs or 0), "unlocked": int(row.unlocked or 0), "chars": int(row.chars or 0)}
        if unit:
            cell[unit] = rd.edge_label(edges[int(row.bucket)], sc.zone, unit)
        out.append(cell)
    return out, {}, [], None


async def _fan_spend(r: rd.Recipe, sc: _Scope) -> Cells:
    from stats_fans import fan_spend_q
    ds = rd.CATALOGUE["fan_spend"]
    kinds = rd.ledger_kinds(r.kinds) if r.kinds else None
    spend = fan_spend_q(sc.ids, sc.start, sc.end, book=sc.book, currency=sc.currency, kinds=kinds).subquery()
    by = rd.sort_key(r)
    q = (select(spend, Fan.of_display_name, Fan.of_username)
         .outerjoin(Fan, and_(Fan.account_id == spend.c.account_id, Fan.fan_id == spend.c.fan_id))
         .order_by(spend.c[ds.metrics[by].source[0]].desc(), spend.c.total_cents.desc(), spend.c.fan_id)
         .limit(min(r.limit or rd.MAX_LIMIT + 1, rd.MAX_LIMIT + 1)))
    async with get_session() as s:
        rows = (await s.execute(q)).all()
        totals = [] if len(sc.ids) == 1 and not sc.merge else [
            {"currency": code, "total_cents": (await s.execute(select(func.sum(t.c.total_cents)))).scalar() or 0}
            for code in sorted({tx_rollup.USD, *filter(None, sc.book.codes.values())})
            for t in [fan_spend_q(sc.ids, sc.start, sc.end, book=sc.book, currency=code, kinds=kinds).subquery()]]
    out, fans = [], {}
    for row in rows:
        key = (row.account_id, int(row.fan_id))
        fans[key] = row.of_display_name or (f"@{row.of_username}" if row.of_username else f"fan {row.fan_id}")
        out.append({"creator": row.account_id, "fan": key, "currency": sc.currency,
                    **{k: int(getattr(row, k) or 0) for k in
                       ("total_cents", "net_or_80_cents", "tips_cents", "ppv_cents", "subs_cents")}})
    return out, {"fan": fans}, [], _subtotals(r, sc, totals)


ENGINES: dict[str, Callable[[rd.Recipe, _Scope], Awaitable[Cells]]] = {
    "sales": _sales, "employee_sales": _employee_sales, "chat_activity": _chat_activity, "fan_spend": _fan_spend}


async def table(ctx: AgencyContext, raw: Any, *, now: datetime | None = None) -> Table:
    import cell_fanout
    if cell_fanout.on():
        import report_cells
        return finish(await report_cells.merged(raw, ctx, now=now))
    return finish(await parts(ctx, raw, now=now))


def parse(raw: Any) -> rd.Recipe:
    recipe, errors = rd.parse_recipe(raw)
    if recipe is None:
        raise RecipeError(errors)
    return recipe


def allowed_creators(nicknames: dict[str, str]) -> set[str]:
    import auth
    allowed = set(nicknames)
    user = auth.get_request_user()
    if user is not None and (cell_mode.front() or not user.is_admin):
        allowed &= set(user.account_ids)
    return allowed


async def parts(ctx: AgencyContext, raw: Any, *, now: datetime | None = None, merge: bool = False,
                tz_override: str | None = None, week_start_override: str | None = None,
                local_only: bool = False) -> Parts:
    recipe = parse(raw)
    when = now or datetime.utcnow()
    async with get_session() as s:
        ag = await agency_scope(s, ctx.agency_user_id, when)
    zone = _zone(None if tz_override == "UTC" else tz_override) if tz_override is not None else ag.zone
    week_start = week_start_override if week_start_override is not None else ag.week_start
    today = rd.today_in(zone, when) if tz_override is not None else ag.today
    days, err = rd.resolve_window(recipe, today, week_start)
    if days is None:
        raise RecipeError({"window": err})
    ids, err = rd.clamp_creators(recipe.creators, allowed_creators(ag.nicknames), co_owned=ag.co_owned,
                                 refuse_co_owned=rd.CATALOGUE[recipe.dataset].refuses_co_owned)
    if ids is None:
        raise RecipeError({"creators": err})
    ids = await live_only(ids)
    if (owned := cell_mode.owned_set()) is not None and (local_only or not cell_mode.is_control()):
        ids = [a for a in ids if a in owned]
    if foreign := [e for e in recipe.employees if e not in ag.employees]:
        raise RecipeError({"employees": f"not one of your Employees: {foreign[0]}"})
    frm, to = days
    async with get_session() as s:
        book = await tx_rollup.ledger(s, ids) if ids else tx_rollup.Ledger({})
    native = book.scope(ids)
    sc = _Scope(ids=ids, start=parse_bound(frm.isoformat(), "from", zone), end=parse_bound(to.isoformat(), "to", zone),
                zone=zone, week_start=week_start, employees=ag.employees, book=book,
                currency=tx_rollup.USD if merge else native, merge=merge)
    names: dict[str, dict[Any, str]] = {
        "creator": {a: ag.nicknames[a] for a in ids if a in ag.nicknames},
        "employee": dict(ag.employees),
    }
    cells: list[dict[str, Any]] = []
    notes: list[str] = []
    subtotals = None
    if ids:
        cells, more, notes, subtotals = await ENGINES[recipe.dataset](recipe, sc)
        names.update(more)
    return Parts(recipe=recipe, frm=frm, to=to, tz=zone.key if zone else "UTC", ids=ids, currency=sc.currency,
                 mixed=any(book.of(a) is None for a in ids), cells=cells, names=names, notes=notes,
                 subtotals=subtotals, native_currency=native)


def finish(p: Parts) -> Table:
    cells, notes = p.cells, p.notes
    if any(m.unit == "money" for m in rd.CATALOGUE[p.recipe.dataset].metrics.values()):
        cells = [c for c in cells if c["currency"] == p.currency]
        notes = _money_notes(p.currency, p.mixed, p.subtotals) + notes
    cols, rows = rd.shape(p.recipe, cells, p.names)
    if p.currency != tx_rollup.USD:
        cols = [c.replace("($)", f"({p.currency})") for c in cols]
    return Table(columns=cols, rows=rows, frm=p.frm, to=p.to, tz=p.tz, dataset=p.recipe.dataset, notes=notes,
                 currency=p.currency, subtotals=p.subtotals)


async def _aiter(rows: list[list[Any]]) -> AsyncIterator[list[Any]]:
    for row in rows:
        yield row


def _cell(v: Any) -> Any:
    return "" if v is None else v


def _note_rows(t: Table) -> list[list[Any]]:
    return [[f"# {n}"] + [""] * (len(t.columns) - 1) for n in t.notes]


@dataclass(frozen=True)
class ReportFile:
    filename: str
    media_type: str
    body: bytes


@contextlib.asynccontextmanager
async def _run_slot(agency_user_id: str) -> AsyncIterator[None]:
    cid = os.environ.get("OI_CELL_ID", "")
    key = f"{cid}:{agency_user_id}" if cid else agency_user_id
    if key in _running:
        raise RecipeError({"run": "a report is already running for your Agency; try again when it ends"}, 429)
    _running.add(key)
    try:
        yield
    finally:
        _running.discard(key)


async def _guarded_table(ctx: AgencyContext, recipe: Any, now: datetime | None) -> Table:
    async with _run_slot(ctx.agency_user_id):
        return await table(ctx, recipe, now=now)


async def guarded_parts(ctx: AgencyContext, raw: Any, *, now: datetime | None = None, merge: bool = False,
                        tz_override: str | None = None, week_start_override: str | None = None) -> Parts:
    async with _run_slot(ctx.agency_user_id):
        return await parts(ctx, raw, now=now, merge=merge, tz_override=tz_override,
                           week_start_override=week_start_override)


async def build_file(ctx: AgencyContext, recipe: Any, fmt: str, *, now: datetime | None = None) -> ReportFile:
    t = await _guarded_table(ctx, recipe, now)
    name = rd.filename(t.dataset, t.frm, t.to, fmt)
    if fmt == "csv":
        # A POST's StreamingResponse trips the middleware stack (it listens for a disconnect on a consumed body).
        chunks, size = [], 0
        async for c in csv_export.stream_csv(_aiter(t.rows), t.columns, lambda r: [_cell(v) for v in r]):
            size += len(c)
            if size > MAX_FILE_BYTES:
                raise _too_large()
            chunks.append(c)
        body = b"".join(chunks)
        if t.notes:
            buf = io.StringIO()
            csv.writer(buf).writerows(_note_rows(t))
            body += buf.getvalue().encode("utf-8")
    else:
        cap = csv_export.CSV_MAX_ROWS
        rows = [[_cell(v) for v in r] for r in t.rows[:cap]]
        if len(t.rows) > cap:
            rows.append([csv_export.TRUNCATED_LINE] + [""] * (len(t.columns) - 1))
        body = xlsx_io.write_xlsx([t.columns, *rows, *_note_rows(t)], "Report")
    if len(body) > MAX_FILE_BYTES:
        raise _too_large()
    return ReportFile(name, "text/csv" if fmt == "csv" else XLSX_TYPE, body)


def _too_large() -> RecipeError:
    return RecipeError({"file": f"report file over {MAX_FILE_BYTES // (1024 * 1024)} MB; narrow the window, "
                                "the Creators or the rows"}, 413)


async def run(ctx: AgencyContext, recipe: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """The recipe's report as json `{columns, rows (at most 200), row_count, truncated,
    window{from,to,tz}, notes}`; files: `build_file`."""
    t = await _guarded_table(ctx, recipe, now)
    return {"columns": t.columns, "rows": t.rows[:rd.JSON_MAX_ROWS], "row_count": len(t.rows),
            "truncated": len(t.rows) > rd.JSON_MAX_ROWS,
            "window": {"from": t.frm.isoformat(), "to": t.to.isoformat(), "tz": t.tz}, "notes": t.notes,
            "currency": t.currency, **({"subtotals": t.subtotals} if t.subtotals is not None else {})}
