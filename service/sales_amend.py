from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from sqlalchemy import select, update

from attribution_backfill import REVENUE_KINDS, TRACKED_STATUSES
from auth import _actor_account_ids
from clock_api import _sweep_callers_agencies
from db.engine import get_session
from db.models import Action, ClockEvent, Employee, Transaction, UserAccount
from employees import owner_context
from sales_attribution import NO_ONE, event_sales
from route_wire import parse_utc, wire
from shift_time import creator_spans
from shifts_api import _own_row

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
                   account_id: str | None = None) -> list[Any]:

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

    await s.execute(update(t).where(t.id.in_(tx_ids)).values(attributed_employee_id=employee_id))
    actor = f"{'master' if ctx.is_master else 'owner'}:{ctx.agency_user_id}"
    now = datetime.utcnow()
    for tid in tx_ids:
        tx = found[tid]
        shown_before = (tx.credit_employee_id or None) if tx.in_view else None
        s.add(Action(
            employee_id=None,
            account_id=tx.account_id,
            action="sales.reassign",
            target_type="transaction",
            target_id=str(tid),
            payload_json=json.dumps({"actor": actor,
                                     "before": {"employee_id": tx.attributed_employee_id},
                                     "after": {"employee_id": employee_id},
                                     "shown_before": {"employee_id": shown_before}}),
            at=now,
        ))
    return [found[tid] for tid in tx_ids]


def _window_spans(raw: Any, account_id: str | None) -> tuple[ClockEvent, list[tuple[ClockEvent, str, datetime, datetime]]]:
    bad = HTTPException(status_code=400, detail="clock_window: {employee_id, spans: [{account_id, from, to}]}")
    if not isinstance(raw, dict) or not isinstance(raw.get("spans"), list) or len(raw["spans"]) > MAX_BATCH:
        raise bad
    emp = raw.get("employee_id")
    if not isinstance(emp, int) or isinstance(emp, bool):
        raise bad
    ev = ClockEvent(id=0, employee_id=emp)
    spans = []
    for sp in raw["spans"]:
        if not isinstance(sp, dict) or not isinstance(sp.get("account_id"), str):
            raise bad
        if sp["account_id"] == account_id:
            spans.append((ev, sp["account_id"], parse_utc(sp.get("from"), "from", 400), parse_utc(sp.get("to"), "to", 400)))
    return ev, spans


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
        spans = await creator_spans(s, [ev], datetime.utcnow())
    return {"clock_event_id": ev.id, "employee_id": ev.employee_id,
            "spans": [{"account_id": acc, "from": wire(lo), "to": wire(hi)} for _, acc, lo, hi in spans if lo < hi]}


@router.post("/admin/ingest/transactions/attribute")
async def reassign_batch(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Reassign many sales at once: `tx_ids` (Sales records' batch select) or
    one Clock event's sales (`clock_event_id`, Shift records), to an
    Employee, "no_one" or null (see the module docstring). The Auto
    clock-out sweep runs before a Clock event is read, so an overdue open
    event's sales stop at its auto clock-out, as Shift records show them.

    ASSUMPTION: a Clock event's sales are read when the request runs, so a
    sale whose credit the write moves away from the event's Employee is no
    longer that event's; repeating the request then finds fewer (or none)
    and answers `updated: 0`, never an error. Rung 5. Overturned if Shift
    records should remember which sales a shift once had.

    ASSUMPTION: a split sale (Shift schedule credits its shares to several
    Employees on the clock) is skipped by a Clock event's reassign, since an
    override moves the whole sale and would take the other Employees' shares
    too; Sales records' `tx_ids` batch still moves a split sale the owner
    picked. Owner decision (W6 review). Overturned if a shift's reassign
    should move only its own share."""

    ctx = await owner_context(None, "only the agency owner reassigns a sale")
    employee_id = parse_employee(payload)
    cells = bool(os.environ.get("OI_CELL_MAP"))
    account_id = await _attribution_scope(request, payload, cells)
    has_window = cells and "clock_window" in payload
    has_ids, has_event = "tx_ids" in payload, "clock_event_id" in payload or has_window
    if has_ids == has_event or has_window and "clock_event_id" in payload:
        raise HTTPException(status_code=400, detail="send tx_ids or clock_event_id")
    split: set[int] = set()
    if has_event and not has_window:
        await _sweep_callers_agencies()
    async with get_session() as s:
        if has_event:
            if has_window:
                ev, spans = _window_spans(payload["clock_window"], account_id)
            else:
                ev = await _own_row(s, ctx, ClockEvent, str(payload["clock_event_id"]), "clock event")
                spans = None
            shares = (await event_sales(s, [ev], datetime.utcnow(), spans))[ev.id]
            split = {c.tx_id for c in shares if c.split}
            tx_ids = [tid for tid in dict.fromkeys(c.tx_id for c in shares) if tid not in split]
        else:
            raw = payload["tx_ids"]
            if (not isinstance(raw, list) or not raw or len(raw) > MAX_BATCH
                    or not all(isinstance(v, int) and not isinstance(v, bool) for v in raw)):
                raise HTTPException(status_code=400, detail=f"tx_ids: 1 to {MAX_BATCH} sale ids")
            tx_ids = list(dict.fromkeys(raw))
        if tx_ids:
            scope = None if has_event and not cells else account_id
            await reassign(s, ctx, tx_ids, employee_id, scope)
    return {"updated": len(tx_ids), "attributed_employee_id": employee_id, "tx_ids": tx_ids,
            "skipped_split": len(split)}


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
    `sales.reassign` action in the same commit (`reassign`); the audit
    middleware's generic row is still written, and Sales records' "Assigned
    by" reads only `sales.reassign` rows."""

    ctx = await owner_context(None, "only the agency owner reassigns a sale")
    employee_id = parse_employee(payload)
    cells = bool(os.environ.get("OI_CELL_MAP"))
    account_id = await _attribution_scope(request, payload, cells)
    async with get_session() as s:
        [tx] = await reassign(s, ctx, [tx_id], employee_id, account_id)
    log.info("admin_ingest_tx_attribute tx=%d employee=%s kind=%s account=%s amount=%d",
             tx_id, employee_id, tx.kind, tx.account_id, tx.amount_cents)
    return {
        "id": tx_id,
        "account_id": tx.account_id,
        "kind": tx.kind,
        "amount_cents": int(tx.amount_cents or 0),
        "attributed_employee_id": employee_id,
    }
