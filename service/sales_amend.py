from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any, NamedTuple

from fastapi import APIRouter, Body, HTTPException, Request
from sqlalchemy import select, update

import audit_log
from attribution_backfill import REVENUE_KINDS, TRACKED_STATUSES
from auth import _actor_account_ids
from clock_api import _sweep_callers_agencies
from db.engine import get_session
from db.models import Action, ClockEvent, Employee, Transaction, UserAccount
from employees import owner_context
from sales_attribution import NO_ONE, NonbillableClock, credit_context, credit_sales_rows, event_sales
from route_wire import parse_utc, wire
from shift_time import creator_spans, peer_spans
from shifts_common import own_agency_row as _own_row

router = APIRouter(tags=["sales"])
log = logging.getLogger("of-relay")

MAX_BATCH = 500
_MISSING = object()


def parse_employee(payload: dict[str, Any]) -> int | None:
    raw = payload.get("employee_id", _MISSING)
    if raw is _MISSING:
        raise HTTPException(status_code=400, detail='employee_id required (an id, "no_one" or null)')
    if raw is None:
        return None
    if raw == "no_one":
        return NO_ONE
    try:
        employee_id = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail='employee_id must be an int, "no_one" or null') from None
    if employee_id == NO_ONE or isinstance(raw, bool):
        raise HTTPException(status_code=400, detail='employee_id must be an int, "no_one" or null')
    return employee_id


def parse_account(payload: dict[str, Any]) -> str | None:
    raw = payload.get("account_id")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise HTTPException(status_code=400, detail="account_id must be a Creator id string")
    return raw


def parse_expect(payload: dict[str, Any]) -> dict[int, int | None]:
    raw = payload.get("expect")
    if raw is None:
        return {}
    bad = HTTPException(status_code=400, detail="expect must map sale ids to an Employee id, 0 or null")
    if not isinstance(raw, dict) or len(raw) > MAX_BATCH:
        raise bad
    out: dict[int, int | None] = {}
    for key, value in raw.items():
        if not str(key).isdigit() or not (value is None or (type(value) is int and value >= 0)):
            raise bad
        out[int(key)] = value
    return out


class Moves(NamedTuple):
    rows: list[Any]
    moved: list[int]
    already: list[int]
    superseded: list[int]


async def _attribution_scope(request: Request, payload: dict, cells: bool) -> str | None:
    account_id = parse_account(payload)
    if not cells:
        return account_id
    from cell_mode import route_creator

    creator = await route_creator(request) or account_id
    if not creator:
        raise HTTPException(400, detail={"error": "account_required"})
    return creator


async def reassign(s, ctx, tx_ids: list[int], employee_id: int | None,
                   account_id: str | None = None, expect: dict[int, int | None] | None = None) -> Moves:

    t = Transaction
    found = {r.id: r for r in (await s.execute(
        select(t.id, t.kind, t.account_id, t.amount_cents, t.attributed_employee_id,
               t.credit_employee_id,
               (t.status.in_(TRACKED_STATUSES) & t.kind.in_(REVENUE_KINDS)).label("in_view"))
        .where(t.id.in_(tx_ids))
    )).all()}
    owned = _actor_account_ids() or ()
    if any(tid not in found or found[tid].account_id not in owned
           or (account_id is not None and found[tid].account_id != account_id) for tid in tx_ids):
        raise HTTPException(status_code=404, detail="sale not found")

    if employee_id not in (None, NO_ONE):
        agency_of: dict[str, set[str]] = {}
        for aid in {found[tid].account_id for tid in tx_ids}:
            agency_of[aid] = {ctx.agency_user_id} if not ctx.is_master else set((await s.execute(
                select(UserAccount.user_id).where(UserAccount.account_id == aid))).scalars().all())
        home = (await s.execute(select(Employee.user_id).where(Employee.id == employee_id))).scalar()
        if home is None or any(home not in agencies for agencies in agency_of.values()):
            raise HTTPException(status_code=400, detail="employee not in this sale's agency")

    expect = expect or {}
    before = {tid: expect.get(tid, found[tid].attributed_employee_id) for tid in tx_ids}
    moved: set[int] = set()
    for frm in set(before.values()):
        group = [tid for tid in tx_ids if before[tid] == frm]
        moved.update((await s.execute(
            update(t).where(t.id.in_(group), t.attributed_employee_id.is_not_distinct_from(frm),
                            t.attributed_employee_id.is_distinct_from(employee_id))
            .values(attributed_employee_id=employee_id).returning(t.id)
            .execution_options(synchronize_session=False))).scalars().all())
    rest = [tid for tid in tx_ids if tid not in moved]
    now_at = dict((await s.execute(select(t.id, t.attributed_employee_id).where(t.id.in_(rest)))).all()) if rest else {}
    actor = f"{'master' if ctx.is_master else 'owner'}:{ctx.agency_user_id}"
    now = datetime.utcnow()
    for tid in tx_ids:
        if tid not in moved:
            continue
        tx = found[tid]
        shown_before = (tx.credit_employee_id or None) if tx.in_view else None
        s.add(Action(
            employee_id=None,
            account_id=tx.account_id,
            action="sales.reassign",
            target_type="transaction",
            target_id=str(tid),
            payload_json=json.dumps({"actor": actor,
                                     "before": {"employee_id": before[tid]},
                                     "after": {"employee_id": employee_id},
                                     "shown_before": {"employee_id": shown_before}}),
            at=now,
        ))
    return Moves([found[tid] for tid in tx_ids], [tid for tid in tx_ids if tid in moved],
                 [tid for tid in rest if now_at[tid] == employee_id],
                 [tid for tid in rest if now_at[tid] != employee_id])


class ClockWindow(NamedTuple):
    employee_id: int
    spans: list[tuple[datetime, datetime]]
    clock: list[tuple[int, datetime, datetime]]


def _window_spans(raw: Any, account_id: str | None) -> ClockWindow:
    bad = HTTPException(status_code=400, detail="Invalid clock window. Refresh Shift records and try again.")
    if not isinstance(raw, dict):
        raise bad
    emp = raw.get("employee_id")
    if type(emp) is not int:
        raise bad

    def bounds(pieces):
        if not isinstance(pieces, list) or len(pieces) > MAX_BATCH:
            raise bad
        for sp in pieces:
            if not isinstance(sp, dict) or sp.get("account_id") != account_id:
                raise bad
            lo, hi = parse_utc(sp.get("from"), "from", 400), parse_utc(sp.get("to"), "to", 400)
            if lo >= hi:
                raise bad
            yield sp, lo, hi

    spans = [(lo, hi) for _, lo, hi in bounds(raw.get("spans"))]
    clock = [(emp, lo, hi) for lo, hi in spans]
    for sp, lo, hi in bounds(raw.get("clock")):
        peer = sp.get("employee_id")
        if type(peer) is not int:
            raise bad
        clock.append((peer, lo, hi))
    return ClockWindow(emp, spans, clock)


async def _window_sales(s, account_id: str, window: ClockWindow, agency: str | None) -> tuple[list[int], set[int]]:
    if not window.spans:
        return [], set()
    start, end = min(lo for lo, _ in window.spans), max(hi for _, hi in window.spans)
    home = await s.scalar(select(Employee.user_id).where(Employee.id == window.employee_id))
    if home is None or (agency is not None and home != agency):
        raise HTTPException(422, detail="Clock window employee must belong to the requesting Agency.")
    try:
        ctx = await credit_context(s, [account_id], start, end, clock=(home, {account_id: window.clock}))
    except NonbillableClock:
        raise HTTPException(422, detail="Clock window must belong to the Creator's billable Agency.") from None
    ids, split = [], set()
    for sale in await credit_sales_rows(s, ctx, [account_id], start, end):
        if sale.employee_id != window.employee_id or not any(lo <= sale.occurred_at < hi for lo, hi in window.spans):
            continue
        if sale.split:
            split.add(sale.tx_id)
        else:
            ids.append(sale.tx_id)
    return ids, split


@router.get("/admin/shifts/clock-events/{clock_event_id}/sales-window")
async def clock_event_sales_window(clock_event_id: str) -> dict[str, Any]:
    """Where a Clock event's sales are, for a Clock event's reassign in
    Cell mode: `{clock_event_id, employee_id, spans[{account_id, from,
    to}]}`, its time on each Creator after the Auto clock-out sweep (an open
    event runs to now). The app sends each Creator's spans to its Cell as
    `clock_window`. Owner and Master only, like the reassign."""
    ctx = await owner_context(None, "only the agency owner reassigns a sale")
    await _sweep_callers_agencies()
    async with get_session() as s:
        ev = await _own_row(s, ctx, ClockEvent, clock_event_id, "clock event")
        now = datetime.utcnow()
        spans = [(acc, lo, hi) for _, acc, lo, hi in await creator_spans(s, [ev], now) if lo < hi]
        out = {"clock_event_id": ev.id, "employee_id": ev.employee_id,
               "spans": [{"account_id": acc, "from": wire(lo), "to": wire(hi)} for acc, lo, hi in spans]}
        if os.environ.get("OI_CELL_MAP"):
            out["clock"] = [{"employee_id": peer.employee_id, "account_id": acc, "from": wire(lo), "to": wire(hi)}
                            for peer, acc, lo, hi in await peer_spans(s, ev, spans, now)]
        return out



@router.post("/admin/ingest/transactions/attribute")
async def reassign_batch(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Reassign many sales at once: `tx_ids` (Sales records' batch select) or
    one Clock event's sales (`clock_event_id`, Shift records), to an
    Employee, "no_one" or null (see the module docstring). The Auto
    clock-out sweep runs before a Clock event is read, so an overdue open
    event's sales stop at its auto clock-out, as Shift records show them.

    Each sale moves only if its override still holds the value expected
    (Sales records' `expect: {tx_id: attributed_employee_id}`, else the value
    read in this request) and differs from the target, checked inside the
    UPDATE, so a repeat or a concurrent twin moves nothing twice. The answer
    lists `moved`, `already` (holds the target) and `superseded` (changed by
    someone else since), `tx_accounts` names each sale's Creator; `updated`
    counts `moved`. Nothing moved writes no
    audit row at all.

    ASSUMPTION: a Clock event's sales are read when the request runs (a
    `clock_window` stays the one the app first sent), so a sale whose credit
    the write moves away from the event's Employee is no longer that event's;
    repeating the request finds fewer (or none) and answers `updated: 0`,
    never an error. A sale ingested into the window since does move on a
    repeat. Rung 5. Overturned if Shift records should remember which sales
    a shift once had.

    ASSUMPTION: a split sale (Shift schedule credits its shares to several
    Employees on the clock) is skipped by a Clock event's reassign, since an
    override moves the whole sale and would take the other Employees' shares
    too; Sales records' `tx_ids` batch still moves a split sale the owner
    picked. Owner decision (W6 review). Overturned if a shift's reassign
    should move only its own share."""

    ctx = await owner_context(None, "only the agency owner reassigns a sale")
    employee_id = parse_employee(payload)
    expect = parse_expect(payload)
    cells = bool(os.environ.get("OI_CELL_MAP"))
    account_id = await _attribution_scope(request, payload, cells)
    modes = [key for key in ("tx_ids", "clock_event_id") if key in payload]
    if "clock_window" in payload and os.environ.get("OI_LEGACY_CELL"):
        raise HTTPException(422, detail="Shift reassignment is unavailable for Creators on the legacy Cell.")
    if cells and "clock_window" in payload:
        modes.append("clock_window")
    if len(modes) != 1:
        raise HTTPException(status_code=400, detail="send tx_ids or clock_event_id")
    mode = modes[0]
    if mode != "tx_ids" and payload.get("expect") is not None:
        raise HTTPException(status_code=400, detail="expect goes with tx_ids only")
    split: set[int] = set()
    if mode == "clock_event_id":
        await _sweep_callers_agencies()
    async with get_session() as s:
        if mode == "clock_window":
            agency = None if ctx.is_master else ctx.agency_user_id
            tx_ids, split = await _window_sales(s, account_id, _window_spans(payload[mode], account_id), agency)
        elif mode == "clock_event_id":
            ev = await _own_row(s, ctx, ClockEvent, str(payload[mode]), "clock event")
            shares = (await event_sales(s, [ev], datetime.utcnow()))[ev.id]
            split = {c.tx_id for c in shares if c.split}
            tx_ids = [tid for tid in dict.fromkeys(c.tx_id for c in shares) if tid not in split]
        else:
            raw = payload["tx_ids"]
            if (not isinstance(raw, list) or not raw or len(raw) > MAX_BATCH
                    or not all(isinstance(v, int) and not isinstance(v, bool) for v in raw)):
                raise HTTPException(status_code=400, detail=f"tx_ids: 1 to {MAX_BATCH} sale ids")
            tx_ids = list(dict.fromkeys(raw))
        moves = Moves([], [], [], [])
        if tx_ids:
            scope = None if mode == "clock_event_id" and not cells else account_id
            moves = await reassign(s, ctx, tx_ids, employee_id, scope, expect if mode == "tx_ids" else None)
    if not moves.moved:
        audit_log.skip(request)
    return {"updated": len(moves.moved), "attributed_employee_id": employee_id, "tx_ids": tx_ids,
            "moved": moves.moved, "already": moves.already, "superseded": moves.superseded,
            "tx_accounts": {r.id: r.account_id for r in moves.rows}, "skipped_split": len(split)}


@router.post("/admin/ingest/transactions/{tx_id}/attribute")
async def reassign_one(tx_id: int, request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Manually assign, set to "No one", or clear the employee one sale
    counts toward (Sales records' Reassign, the orphan lists). Pass
    `{"employee_id": <int>}` to assign, `{"employee_id": "no_one"}` for "No
    one" or `{"employee_id": null}` to clear; the override wins over the
    Sales Settings rules.

    Reassign (docs/spec/phase-05-remaining-parity-gaps.md, item 3; ticket
    34): an owner session or the Master only (a chatter 403, even under Role
    enforcement; no session 401); a sale outside the caller's Creators is
    404; an Employee outside the sale's Agency (an owner of its Creator, and
    the caller's own Agency for an owner session) is 400. A body `account_id`
    (both routes, not with `clock_event_id`) scopes the ids to that Creator, as
    tx ids are per-Cell and two Cells can share one: another Creator's sale is
    404. The write adds one
    `sales.reassign` action in the same commit (`reassign`) plus the audit
    middleware's generic row; Sales records' "Assigned by" reads only
    `sales.reassign` rows. A sale already on that Employee writes neither and
    answers `moved: false`; one changed by someone else between the read and
    the write is 409, as is an `expect: {tx_id: attributed_employee_id}`
    (Sales records sends the value it showed) that no longer holds."""

    ctx = await owner_context(None, "only the agency owner reassigns a sale")
    employee_id = parse_employee(payload)
    expect = parse_expect(payload)
    cells = bool(os.environ.get("OI_CELL_MAP"))
    account_id = await _attribution_scope(request, payload, cells)
    async with get_session() as s:
        moves = await reassign(s, ctx, [tx_id], employee_id, account_id, expect)
    [tx] = moves.rows
    if moves.superseded:
        raise HTTPException(status_code=409, detail="Sale changed since — refresh")
    if not moves.moved:
        audit_log.skip(request)
    log.info("admin_ingest_tx_attribute tx=%d employee=%s kind=%s account=%s amount=%d",
             tx_id, employee_id, tx.kind, tx.account_id, tx.amount_cents)
    return {
        "id": tx_id,
        "account_id": tx.account_id,
        "kind": tx.kind,
        "amount_cents": int(tx.amount_cents or 0),
        "attributed_employee_id": employee_id,
        "moved": bool(moves.moved),
    }
