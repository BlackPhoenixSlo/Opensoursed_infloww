from __future__ import annotations

import asyncio
from asyncio import Event as _Event, wait_for as _wait_for
import contextlib
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Header
from fastapi.responses import JSONResponse
from sqlalchemy import String, case, cast, delete, literal, select, tuple_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import cell_mode
from agency_copy import caller
from db.engine import get_session
from db.models import AgencyNotification, Employee, UserAccount
from notifications_api import PINNED_KIND, RETENTION, push_unread

log = logging.getLogger(__name__)
router = APIRouter()

TICK_S = 2.0
IDLE_TICK_S = 60.0
BATCH = 200
CALL_TIMEOUT_S = 10.0
MAX_DEFERRAL_S = 600
DEFERRED_HEADER = "X-Cell-Notices-Deferred"
# A day short of Control's retention so a replay never re-files a row Control's tick just aged out.
CUTOFF = RETENTION - timedelta(days=1)
_wake_events: set[asyncio.Event] = set()


def wake() -> None:
    for ev in tuple(_wake_events):
        ev.set()


@contextlib.asynccontextmanager
async def _wake_slot():
    ev = _Event()
    _wake_events.add(ev)
    try:
        yield ev
    finally:
        _wake_events.discard(ev)


async def _wait_idle(ev: asyncio.Event, delay: float) -> None:
    try:
        await _wait_for(ev.wait(), timeout=delay)
    except TimeoutError:
        pass


async def _outbox(after: int, anchor: tuple[int, str] | None) -> tuple[int, list, list, tuple[int, str] | None]:
    # ids are not AUTOINCREMENT: compare the anchor in the same SQLite snapshot as the batch.
    created_at = cast(AgencyNotification.created_at, String).label("outbox_stamp")
    position = literal(after)
    if anchor is not None:
        stamp = select(AgencyNotification.created_at).where(AgencyNotification.id == anchor[0]).scalar_subquery()
        position = case((cast(stamp, String) == anchor[1], after), else_=0)
    cursor = select(position.label("after")).subquery()
    ids = select(AgencyNotification.id).where(
        AgencyNotification.id > position, AgencyNotification.account_id.is_not(None),
        AgencyNotification.created_at > datetime.utcnow() - CUTOFF
    ).order_by(AgencyNotification.id).limit(BATCH)
    async with get_session() as s:
        batch = (await s.execute(select(cursor.c.after, AgencyNotification, created_at).select_from(cursor)
                                 .outerjoin(AgencyNotification, AgencyNotification.id.in_(ids))
                                 .order_by(AgencyNotification.id))).all()
        # Read after the rows: a pin filed in between is then in the snapshot, never deleted on Control unsent.
        pins = sorted(set((await s.execute(select(AgencyNotification.agency_user_id, AgencyNotification.account_id)
                                           .where(AgencyNotification.kind == PINNED_KIND,
                                                  AgencyNotification.account_id.is_not(None)))).all()))
    _, last, stamp = batch[-1]
    next_anchor = (last.id, stamp) if last is not None else None
    return batch[0][0], [row for _, row, _ in batch if row is not None], pins, next_anchor


def _wire(n: AgencyNotification, platform: str) -> dict[str, Any]:
    return {"id": n.id, "agency_user_id": n.agency_user_id, "kind": n.kind, "text": n.text, "platform": platform,
            "account_id": n.account_id, "employee_id": n.employee_id, "data_json": n.data_json,
            "dedupe_key": n.dedupe_key, "created_at": n.created_at.isoformat()}


async def forward_forever() -> None:
    import httpx
    url = os.environ["OI_CELL_CONTROL_URL"].rstrip("/") + "/fleet/notices"
    headers = {"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"}
    cursor, anchor, sent_pins, down_since, deferred_since = 0, None, None, None, None
    async with _wake_slot() as ev, httpx.AsyncClient(timeout=CALL_TIMEOUT_S, headers=headers) as client:
        while True:
            ev.clear()
            more = False
            busy = False
            try:
                after, rows, pins, next_anchor = await _outbox(cursor, anchor)
                if after != cursor:
                    cursor, anchor, deferred_since = after, None, None
                if rows or pins != sent_pins:
                    busy = True
                    plat = cell_mode._owned_platforms()
                    send = [_wire(n, plat[n.account_id]) for n in rows if n.account_id in plat]
                    if len(send) < len(rows):
                        log.warning("Cells: %d bell notice(s) name a Creator this Cell no longer owns; not sent",
                                    len(rows) - len(send))
                    r = await client.post(url, json={"rows": send,
                                                     "pinned": [[u, plat[a], a] for u, a in pins if a in plat]})
                    deferred = bool(rows) and r.status_code == 503 and r.headers.get(DEFERRED_HEADER) == "1"
                    if deferred and deferred_since is None:
                        deferred_since = time.monotonic()
                    if deferred and time.monotonic() - deferred_since >= MAX_DEFERRAL_S:
                        log.warning("Cells: Placement still defers delivery, advancing past bell notice rows %s",
                                    [row.id for row in rows])
                    else:
                        r.raise_for_status()
                        sent_pins = pins
                    if rows:
                        cursor, anchor, deferred_since = rows[-1].id, next_anchor, None
                    more = len(rows) == BATCH
                if down_since is not None:
                    log.warning("Cells: bell notices reach Control again after %.0f s", time.monotonic() - down_since)
                    down_since = None
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if down_since is None:
                    down_since = time.monotonic()
                    log.error("Cells: bell notices not delivered to Control (%s: %s); kept on this Cell, retrying"
                              " every %.0f s", type(e).__name__, e, TICK_S)
            if not more:
                if down_since is not None or deferred_since is not None:
                    await asyncio.sleep(TICK_S)
                else:
                    await _wait_idle(ev, TICK_S if busy else IDLE_TICK_S)


def _stamp(raw: object) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def _row(r: object) -> dict[str, Any] | None:
    if not isinstance(r, dict):
        return None
    rid, user, kind, text, aid = r.get("id"), r.get("agency_user_id"), r.get("kind"), r.get("text"), r.get("account_id")
    at = _stamp(r.get("created_at"))
    if (not isinstance(rid, int) or not isinstance(user, str) or not isinstance(kind, str) or not isinstance(text, str)
            or at is None or not isinstance(aid, str) or not isinstance(r.get("platform"), str)):
        return None
    emp, data, key = r.get("employee_id"), r.get("data_json"), r.get("dedupe_key")
    if not isinstance(key, str) or not key:
        source = json.dumps([user, r["platform"], aid, rid, kind, text, at.isoformat()], separators=(",", ":"))
        key = "cell:" + hashlib.sha256(source.encode()).hexdigest()
    return dict(agency_user_id=user, kind=kind, text=text, account_id=aid,
                employee_id=emp if isinstance(emp, int) else None, data_json=data if isinstance(data, str) else None,
                dedupe_key=key, created_at=at)


@router.post("/fleet/notices")
async def take(body: Annotated[dict, Body()], authorization: Annotated[str | None, Header()] = None):
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        doc = cell_mode.read_placement()
        _ = doc["accounts"]
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)

    raw = body.get("rows") if isinstance(body.get("rows"), list) else []
    rows = [(r["platform"], row) for r in raw if (row := _row(r)) is not None]
    filed: set[str] = set()
    n = 0
    async with get_session() as s:
        import creator_reservations
        placed = {k: c for k, c in (await creator_reservations.placed_with_intake(s, doc)).items() if c == cell}

        def mine(platform: object, aid: object) -> bool:
            return isinstance(platform, str) and isinstance(aid, str) and f"{platform}:{aid}" in placed

        pinned = {(p[0], p[2]) for p in body.get("pinned") or []
                  if isinstance(p, list) and len(p) == 3 and isinstance(p[0], str) and mine(p[1], p[2])}
        grants = set((await s.execute(select(UserAccount.user_id, UserAccount.account_id).where(
            tuple_(UserAccount.user_id, UserAccount.account_id).in_(
                {(v["agency_user_id"], v["account_id"]) for _, v in rows})))).all())
        emps = set((await s.execute(select(Employee.id).where(
            Employee.id.in_({v["employee_id"] for _, v in rows if v["employee_id"] is not None})))).scalars().all())
        granted = [(platform, v) for platform, v in rows if (v["agency_user_id"], v["account_id"]) in grants]
        kept = [v for platform, v in granted if mine(platform, v["account_id"])]
        for v in kept:
            if v["employee_id"] not in emps:
                v["employee_id"] = None
            if (await s.execute(sqlite_insert(AgencyNotification).values(v).on_conflict_do_nothing())).rowcount:
                filed.add(v["agency_user_id"])
                n += 1
        held = (await s.execute(select(AgencyNotification.id, AgencyNotification.agency_user_id,
                                       AgencyNotification.account_id).where(
            AgencyNotification.kind == PINNED_KIND,
            AgencyNotification.account_id.in_({k.partition(":")[2] for k in placed})))).all()
        gone = [(i, u) for i, u, a in held if (u, a) not in pinned]
        if gone:
            await s.execute(delete(AgencyNotification).where(AgencyNotification.id.in_([i for i, _ in gone])))
    skipped, deferred = len(raw) - len(granted), len(granted) - len(kept)
    if skipped or deferred:
        log.warning("Cells: %d bell notice(s) from %s refused, %d deferred due to Placement", skipped, cell, deferred)
    await push_unread(sorted(filed | {u for _, u in gone}))
    report = {"filed": n, "dropped": len(gone), "skipped": skipped, "deferred": deferred}
    return JSONResponse(report, status_code=503, headers={DEFERRED_HEADER: "1"}) if deferred else report
