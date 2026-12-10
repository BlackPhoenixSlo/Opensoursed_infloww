from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import proxies as proxy_registry
import relay_host

log = logging.getLogger("of-relay.diag_api")

router = APIRouter()



_APP_ERROR_CONTEXT_MAX = 16384


# A raw slice of the JSON text would not parse and GET /admin/errors would 500 on it.
def _app_error_context_json(text: str) -> str:
    if len(text) <= _APP_ERROR_CONTEXT_MAX:
        return text
    return json.dumps({"truncated": text[:_APP_ERROR_CONTEXT_MAX - 64]})


def _app_error_context(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"unparsed": raw}


class _AppErrorBody(BaseModel):
    source: str = "browser"
    kind: str = "error"
    message: str
    stack: str | None = None
    url: str | None = None
    account_id: str | None = None
    employee_id: int | None = None
    user_agent: str | None = None
    context: dict[str, Any] | None = None


def _employee_ids_of(actor):
    from sqlalchemy import select
    from db.models import Employee
    if actor.kind == "user":
        return select(Employee.id).where(Employee.user_id == actor.id)
    return select(Employee.id).where(Employee.chatter_id == actor.id, Employee.is_active.is_(True))


# Bound to the REPORTER, never the Creator a row names: a shared or transferred Creator would leak one Agency's reports to another.
def _errors_where(actor, is_master: bool, *, since_hours: int | None, source: str | None) -> list:
    from db.models import AppError
    conds = []
    if since_hours is not None:
        conds.append(AppError.occurred_at >= datetime.utcnow() - timedelta(hours=since_hours))
    if source:
        conds.append(AppError.source == source)
    if not is_master:
        conds.append(AppError.employee_id.in_(_employee_ids_of(actor)))
    return conds


def _principal():
    from fastapi import HTTPException
    from auth import get_request_user
    from chatters import current_actor
    actor = current_actor()
    if actor is None:
        raise HTTPException(status_code=401, detail="sign in required")
    user = get_request_user()
    return actor, bool(user is not None and user.is_admin)


def header_attribution(request: Request) -> tuple[str | None, int | None]:
    try:
        employee_id = int(request.headers.get("x-employee-id") or "") or None
    except ValueError:
        employee_id = None
    return request.headers.get("x-account-id") or None, employee_id


# Out-of-reach Creator/Employee is dropped so no session can file a row into another Agency's list.
async def owned_attribution(
    account_id: str | None, employee_id: int | None,
) -> tuple[str | None, int | None]:
    from auth import get_request_user
    from chatters import current_actor, get_request_chatter, owned_account
    from db.engine import get_session
    from db.models import Employee
    import employees
    actor = current_actor()
    if actor is None:
        return None, None
    user = get_request_user()
    account_id = owned_account(actor, account_id)
    if employee_id is not None and not (user is not None and user.is_admin):
        async with get_session() as s:
            mine = (await s.execute(_employee_ids_of(actor).where(Employee.id == employee_id))).first()
        employee_id = employee_id if mine else None
    if employee_id is None and user is not None:
        employee_id = await employees.get_owner_employee_id(user)
    elif employee_id is None:
        chatter = get_request_chatter()
        if chatter is not None:
            async with get_session() as s:
                employee_id = await employees.existing_employee_id(
                    s, chatter.id, chatter.owner_user_ids, account_id)
    return (account_id[:64] if account_id else None), employee_id


@router.post("/admin/errors")
async def admin_errors_create(request: Request, body: _AppErrorBody = Body(...)) -> dict[str, Any]:
    """Persist a single error report under the reporter's own Creator/Employee
    (`owned_attribution`). Never raises — if we can't write we still 200 so the
    reporter loop doesn't error-on-error."""
    from db.engine import get_session
    from db.models import AppError
    # The Master reads every row: no pool proxy secrets in it.
    scrub = proxy_registry.scrub_pool_secrets
    try:
        h_account, h_employee = header_attribution(request)
        account_id, employee_id = await owned_attribution(
            body.account_id or h_account, body.employee_id if body.employee_id is not None else h_employee)
        async with get_session() as s:
            row = AppError(
                source=(body.source or "browser")[:32],
                kind=(body.kind or "error")[:64],
                message=scrub(body.message or "")[:4096],
                stack=scrub(body.stack)[:16384] if body.stack else None,
                url=scrub(body.url)[:1024] if body.url else None,
                account_id=account_id,
                employee_id=employee_id,
                user_agent=body.user_agent[:512] if body.user_agent else None,
                context_json=_app_error_context_json(scrub(json.dumps(body.context))) if body.context else None,
            )
            s.add(row)
            await s.commit()
            return {"ok": True, "id": row.id}
    except Exception:
        log.exception("failed to persist app_error")
        return {"ok": False}


_ERRORS_OWNER_ONLY = "owner-only — chatter sessions cannot clear the error log"


@router.delete("/admin/errors")
async def admin_errors_clear(
    since_hours: int | None = Query(None, ge=1, le=720, description="Only clear rows within this window; omit to clear all"),
    source: str | None = Query(None, description="Filter by 'browser' or 'server'"),
) -> dict[str, Any]:
    """Dismiss errors — used by the TopNav badge's Clear button. Owner-only
    (`owner_context`: a chatter session 403s). Deletes only the rows the
    caller's GET shows (`_errors_where`), matching its filter so the badge
    count drops to zero immediately."""
    from agency_context import owner_context
    from db.engine import get_session
    from db.models import AppError
    from sqlalchemy import delete as sa_delete
    await owner_context(None, _ERRORS_OWNER_ONLY)
    actor, is_master = _principal()
    stmt = sa_delete(AppError).where(*_errors_where(actor, is_master, since_hours=since_hours, source=source))
    async with get_session() as s:
        result = await s.execute(stmt.execution_options(synchronize_session=False))
        await s.commit()
        return {"ok": True, "deleted": result.rowcount or 0}


@router.get("/admin/errors")
async def admin_errors_list(
    limit: int = Query(50, ge=1, le=500),
    since_hours: int = Query(24, ge=1, le=720),
    source: str | None = Query(None, description="Filter by 'browser' or 'server'"),
) -> dict[str, Any]:
    """Recent errors the caller may see (`_errors_where`), newest first.
    `since_hours` defaults to 24h so the TopNav badge can count today's errors
    cheaply; `count` is every matching row, `list` at most `limit` of them."""
    from db.engine import get_session
    from db.models import AppError
    from sqlalchemy import func, select
    actor, is_master = _principal()
    conds = _errors_where(actor, is_master, since_hours=since_hours, source=source)
    async with get_session() as s:
        total = (await s.execute(select(func.count(AppError.id)).where(*conds))).scalar_one()
        stmt = select(AppError).where(*conds).order_by(AppError.occurred_at.desc()).limit(limit)
        rows = (await s.execute(stmt)).scalars().all()
        return {
            "count": total,
            "since_hours": since_hours,
            "list": [
                {
                    "id": r.id,
                    "occurred_at": r.occurred_at.isoformat() + "Z",
                    "source": r.source,
                    "kind": r.kind,
                    "message": r.message,
                    "stack": r.stack,
                    "url": r.url,
                    "account_id": r.account_id,
                    "employee_id": r.employee_id,
                    "user_agent": r.user_agent,
                    "context": _app_error_context(r.context_json),
                }
                for r in rows
            ],
        }



_PERFLOG_RETAIN_S = int(os.environ.get("PERFLOG_RETAIN_S", str(7 * 24 * 60 * 60)))
_PERFLOG_EVICT_INTERVAL_S = 60 * 60
_PERFLOG_BATCH_MAX = 500
_PERFLOG_META_MAX_BYTES = 4 * 1024
_PERF_KINDS = json.loads(Path(__file__).resolve().with_name("perf_kinds.json").read_text())
_PERFLOG_KIND = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_PERFLOG_PHASES = frozenset(_PERF_KINDS["phases"])
_PERFLOG_TAB_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|t-\d{1,16}-[a-z0-9]{0,8}")
_PERFLOG_OP_ID = re.compile(r"[a-z][a-z0-9_.]{0,63}:\d{1,12}:[a-z0-9]{0,8}")
_PERFLOG_ROUTES = frozenset(_PERF_KINDS["routes"])
_PERFLOG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_PERFLOG_ERR_NAMES = tuple((name, re.compile(rx, re.I)) for name, rx in _PERF_KINDS["errName"].items())
_PERFLOG_ERR_VALUES = frozenset({n for n, _ in _PERFLOG_ERR_NAMES} | {"other"})


def perflog_err_name(message: Any) -> str:
    if isinstance(message, str):
        for name, rx in _PERFLOG_ERR_NAMES:
            if rx.search(message):
                return name
    return "other"


def _perflog_route(route: Any) -> str | None:
    if not isinstance(route, str) or not route.startswith("/"):
        return None
    segs = route.split("?", 1)[0].split("#", 1)[0].split("/")[1:]
    if segs == [""]:
        return "/"
    head = segs[0] if segs[0] in _PERFLOG_ROUTES else "{id}"
    return "/" + "/".join([head] + ["{id}"] * (len(segs) - 1))


def _perflog_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and abs(v) < 2 ** 53


def _perflog_fits(spec: Any, v: Any, visible: frozenset[str]) -> bool:
    if v is None:
        return True
    if isinstance(spec, list):
        return isinstance(v, str) and v in spec
    if spec == "bool":
        return isinstance(v, bool)
    if spec == "int":
        return _perflog_int(v)
    if spec == "num":
        return _perflog_int(v) or (isinstance(v, float) and math.isfinite(v))
    if spec == "id":
        return _perflog_int(v) or (isinstance(v, str) and bool(_PERFLOG_ID.fullmatch(v)))
    if spec == "uuid":
        return isinstance(v, str) and bool(_PERFLOG_TAB_ID.fullmatch(v))
    if spec == "account":
        return isinstance(v, str) and v in visible
    if spec == "route":
        return isinstance(v, str)
    return False


def perflog_clean_meta(kind: str, meta: dict[str, Any], visible: frozenset[str] = frozenset()) -> dict[str, Any]:
    allowed = _PERF_KINDS["kinds"].get(kind)
    if allowed is None:
        return {}
    clean = {}
    for k, v in meta.items():
        spec = allowed.get(k, _PERF_KINDS["global"].get(k))
        if spec is None:
            continue
        if spec == "route":
            v = _perflog_route(v)
        if _perflog_fits(spec, v, visible):
            clean[k] = v
    if "message" in meta or "errName" in meta:
        name, sent = perflog_err_name(meta.get("message")), meta.get("errName")
        if name == "other" and isinstance(sent, str) and sent in _PERFLOG_ERR_VALUES:
            name = sent
        clean = {"errName": name, **clean}
    return clean


def perflog_meta_json(kind: str, meta: dict[str, Any], visible: frozenset[str] = frozenset()) -> str:
    out: dict[str, Any] = {}
    size = 2
    for k, v in perflog_clean_meta(kind, meta, visible).items():
        part = len(json.dumps({k: v}, separators=(",", ":"))) - 2 + (1 if out else 0)
        if size + part <= _PERFLOG_META_MAX_BYTES:
            out[k] = v
            size += part
    return json.dumps(out, separators=(",", ":"))


def _perflog_meta(raw: str | None) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


class _PerfLogEventBody(BaseModel):
    opId: str
    kind: str
    phase: str
    ts: float
    tabId: str | None = None
    meta: dict[str, Any] | None = None


class _PerfLogIngestBody(BaseModel):
    tabId: str
    parentTabId: str | None = None
    employeeId: int | None = None
    accountId: str | None = None
    actor: str | None = None
    events: list[_PerfLogEventBody]


@router.post("/admin/perflog/ingest")
async def admin_perflog_ingest(request: Request, body: _PerfLogIngestBody = Body(...)) -> Any:
    """Persist a batch of client-side perf events, meta cut to the
    `perf_kinds.json` allowlist (unregistered kind: row kept, meta `{}`); an event whose ids or names are not the shapes
    app/lib/perfLog.ts builds is dropped. A failed write answers 503. Sent via
    `fetch(..., referrerPolicy: "no-referrer")` (keepalive when the chunk fits the 64 KiB budget); 429/5xx re-queues, other 4xx drops.

    Rows carry the session's own employee (`owned_attribution`), the signed-in
    chatter's id (NULL for owner sessions) and, per event, `meta.accountId` when
    the actor may see that Creator. `PERF_CAPTURE_OFF` set: nothing stored, answers ok.
    `actor` is who was signed in when the events were emitted (`user:<id>`/`chatter:<id>`): a batch whose
    actor is not the session's is dropped, so a sign-in change before the flush never files it under the
    next chatter; no actor (old client, identity not yet known) takes the session's chatter."""
    from chatters import current_actor
    from db.engine import get_session
    from db.models import PerfEventRow

    if not body.events or os.environ.get("PERF_CAPTURE_OFF", "").strip().lower() in ("1", "true", "yes", "on"):
        return {"ok": True, "inserted": 0}
    events = body.events[:_PERFLOG_BATCH_MAX]

    try:
        h_account, h_employee = header_attribution(request)
        account_id, employee_id = await owned_attribution(
            body.accountId or h_account, body.employeeId if body.employeeId is not None else h_employee)
        actor = current_actor()
        if body.actor is not None and body.actor != (f"{actor.kind}:{actor.id}" if actor is not None else None):
            return {"ok": True, "inserted": 0}
        visible = frozenset(actor.account_ids) if actor is not None else frozenset()
        chatter_id = actor.id if actor is not None and actor.kind == "chatter" else None
        parent = body.parentTabId if body.parentTabId and _PERFLOG_TAB_ID.fullmatch(body.parentTabId) else None
        inserted = 0
        async with get_session() as s:
            for e in events:
                tab_id = e.tabId or body.tabId
                if not (_PERFLOG_TAB_ID.fullmatch(tab_id) and (e.opId == tab_id or _PERFLOG_OP_ID.fullmatch(e.opId))
                        and _PERFLOG_KIND.fullmatch(e.kind) and e.phase in _PERFLOG_PHASES):
                    continue
                event_account = e.meta.get("accountId") if isinstance(e.meta, dict) else None
                if not (isinstance(event_account, str) and event_account in visible):
                    event_account = account_id
                inserted += 1
                s.add(PerfEventRow(
                    tab_id=tab_id,
                    parent_tab_id=parent,
                    op_id=e.opId,
                    kind=e.kind,
                    phase=e.phase,
                    client_ts_ms=int(e.ts),
                    employee_id=employee_id,
                    chatter_id=chatter_id,
                    account_id=event_account[:64] if event_account else None,
                    meta_json=perflog_meta_json(e.kind, e.meta or {}, visible)
                    if e.meta is not None or e.kind not in _PERF_KINDS["kinds"] else None,
                ))
            await s.commit()
        return {"ok": True, "inserted": inserted}
    except Exception:
        log.exception("perflog ingest failed")
        return JSONResponse({"ok": False}, status_code=503)


@router.get("/admin/perflog/recent")
async def admin_perflog_recent(
    limit: int = Query(200, ge=1, le=2000),
    since_minutes: int = Query(60, ge=1, le=24 * 60 * 7),
    kind: str | None = Query(None, description="Filter by event kind (exact match)"),
    tab_id: str | None = Query(None, description="Filter to a single tab session"),
    op_id: str | None = Query(None, description="Filter to a single op id (all phases)"),
) -> dict[str, Any]:
    """Recent perfLog events, newest first. Powers ad-hoc inspection of
    timing across chatters — e.g. histogram of `vault.media` request→
    delivered deltas, or per-tab "open → first useful paint" times. Every
    Agency's rows, so the Master's alone (`auth.require_master`)."""
    from auth import require_master
    require_master()
    from db.engine import get_session
    from db.models import PerfEventRow
    from sqlalchemy import select

    cutoff = datetime.utcnow() - timedelta(minutes=since_minutes)
    async with get_session() as s:
        stmt = select(PerfEventRow).where(PerfEventRow.received_at >= cutoff)
        if kind:
            stmt = stmt.where(PerfEventRow.kind == kind)
        if tab_id:
            stmt = stmt.where(PerfEventRow.tab_id == tab_id)
        if op_id:
            stmt = stmt.where(PerfEventRow.op_id == op_id)
        stmt = stmt.order_by(PerfEventRow.received_at.desc()).limit(limit)
        rows = (await s.execute(stmt)).scalars().all()
        return {
            "count": len(rows),
            "since_minutes": since_minutes,
            "list": [
                {
                    "id": r.id,
                    "tab_id": r.tab_id,
                    "parent_tab_id": r.parent_tab_id,
                    "op_id": r.op_id,
                    "kind": r.kind,
                    "phase": r.phase,
                    "client_ts_ms": r.client_ts_ms,
                    "received_at": r.received_at.isoformat() + "Z",
                    "employee_id": r.employee_id,
                    "account_id": r.account_id,
                    "meta": _perflog_meta(r.meta_json),
                }
                for r in rows
            ],
        }


async def _perflog_sweep() -> None:
    from db.engine import get_session
    from db.models import PerfEventRow
    from sqlalchemy import delete as sa_delete
    cutoff = datetime.utcnow() - timedelta(seconds=_PERFLOG_RETAIN_S)
    async with get_session() as s:
        res = await s.execute(
            sa_delete(PerfEventRow).where(PerfEventRow.received_at < cutoff)
        )
        await s.commit()
        if (res.rowcount or 0) > 0:
            log.info("perflog evictor pruned %d rows (retain=%ds)", res.rowcount, _PERFLOG_RETAIN_S)


async def _perflog_evictor_loop() -> None:
    await relay_host.periodic("perflog evictor", _PERFLOG_EVICT_INTERVAL_S, _perflog_sweep)
