from __future__ import annotations

import asyncio
import itertools
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

import client_addr
import proxies as proxy_registry
import relay_host
import token_bucket
from token_bucket import Buckets

if TYPE_CHECKING:
    from chatters import CurrentActor

log = logging.getLogger("of-relay.diag_api")

router = APIRouter()



_APP_ERROR_CONTEXT_MAX = 16384
_APP_ERROR_MAX_BYTES = 256 * 1024
_APP_ERROR_CLIENT = (30, 10.0)
_app_error_buckets = Buckets(10_000)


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
async def admin_errors_create(request: Request) -> Any:
    """Persist a single error report under the reporter's own Creator/Employee
    (`owned_attribution`). Never raises — if we can't write we still 200 so the
    reporter loop doesn't error-on-error."""
    import audit_log
    from db.engine import get_session
    from db.models import AppError
    # The Master reads every row: no pool proxy secrets in it.
    scrub = proxy_registry.scrub_pool_secrets
    from chatters import current_actor
    actor = current_actor()
    now = time.monotonic()
    who = f"{actor.kind}:{actor.id}" if actor else token_bucket.bucket_key(client_addr.client_address(request))
    store = _app_error_buckets._store
    if who not in store and len(store) >= _app_error_buckets.max_keys:
        while store and len(store) >= _app_error_buckets.max_keys:
            head = next(iter(store))
            if store[head][2] > now:
                break
            del store[head]
        if len(store) >= _app_error_buckets.max_keys:
            who = "__overflow__"
    if _app_error_buckets.take(who, *_APP_ERROR_CLIENT, now) is not None:
        audit_log.skip(request)
        return {"ok": False, "limited": True}
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype != "application/json" and not ctype.endswith("+json"):
        return JSONResponse({"ok": False}, status_code=415)
    try:
        raw = await _read_capped_body(request, _APP_ERROR_MAX_BYTES)
    except ClientDisconnect:
        request.state.client_gone = True
        return JSONResponse({"ok": False}, status_code=499)
    if raw is None:
        return JSONResponse({"ok": False, "too_big": True}, status_code=413)
    try:
        body = _AppErrorBody.model_validate(json.loads(raw))
    except (ValueError, RecursionError):
        return JSONResponse({"ok": False}, status_code=422)
    if actor is not None:
        import error_groups
        error_groups.capture_browser(body.kind, body.message, body.stack)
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


@router.get("/admin/errors/groups")
async def admin_error_groups(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    from fastapi import HTTPException
    if not _principal()[1]:
        raise HTTPException(status_code=403, detail="master only")
    return {"list": await read_error_groups(limit)}


async def read_error_groups(limit: int = 100) -> list[dict[str, Any]]:
    from db.engine import get_session
    from db.models import ErrorGroup
    from sqlalchemy import select
    async with get_session() as s:
        rows = (await s.execute(select(ErrorGroup).order_by(ErrorGroup.last_seen.desc()).limit(limit))).scalars().all()
    return [{"fingerprint": g.fingerprint, "source": g.source, "kind": g.kind, "frame": g.frame,
             "message": g.message, "count": g.count, "first_seen": g.first_seen.isoformat() + "Z",
             "last_seen": g.last_seen.isoformat() + "Z", "sample": g.sample} for g in rows]


_PERFLOG_RETAIN_S = int(os.environ.get("PERFLOG_RETAIN_S", str(7 * 24 * 60 * 60)))
_PERFLOG_BULK_RETAIN_S = 72 * 60 * 60
_PERFLOG_EVICT_INTERVAL_S = 10 * 60
_PERFLOG_EVICT_CHUNK = 5000
_PERFLOG_ROW_CAP = 2_500_000
_PERFLOG_BATCH_MAX = 500
_PERFLOG_MAX_BYTES = 256 * 1024
_PERFLOG_RETRY_S = 30
_PERFLOG_ACTOR_REQS = (120, 60 / 120)
_PERFLOG_ACTOR_EVENTS = (12_000, 600 / 12_000)
_PERFLOG_ALL_EVENTS = (3_000, 1 / 60)
_perflog_buckets = Buckets(100_000)
_perflog_clock = time.monotonic
_PERFLOG_META_MAX_BYTES = 4 * 1024
_PERF_KINDS = json.loads(Path(__file__).resolve().with_name("perf_kinds.json").read_text())
_PERFLOG_BULK_KINDS = tuple(k for k, c in _PERF_KINDS["class"].items() if c == "bulk")
_PERFLOG_KIND = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_PERFLOG_PHASES = frozenset(_PERF_KINDS["phases"])
_PERFLOG_TAB_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|t-\d{1,16}-[a-z0-9]{0,8}")
_PERFLOG_OP_ID = re.compile(r"[a-z][a-z0-9_.]{0,63}:\d{1,12}:[a-z0-9]{0,8}")
_PERFLOG_ROUTES = frozenset(_PERF_KINDS["routes"])
_PERFLOG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_PERFLOG_RID = re.compile(r"(?=[0-9a-f]*[a-f])(?:[0-9a-f]{10}|[0-9a-f]{16})")
_PERFLOG_V2_OP_ID = re.compile(r"([a-z][a-z0-9_.]{0,63}):\d{1,12}:[a-z0-9]{0,4}")
_PERFLOG_APP_VERSION = re.compile(r"[0-9a-z]{8}")
_PERFLOG_BUILD_FLOOR_MS = 1_735_689_600_000
_PERFLOG_V2_BATCH_KEYS = frozenset({"v", "docId", "principal", "sentAt", "appVersion"})
_PERFLOG_V2_EVENT_KEYS = frozenset({"v", "seq", "fgMs", "startMs", "trigger", "cell", "rid", "accountId"})
_PERFLOG_CELL = re.compile(r"[a-z0-9-]{1,32}")
_PERFLOG_JSFILE = re.compile(r"[A-Za-z0-9_.$-]+\.(?:js|mjs|cjs)")
_PERFLOG_FNNAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,63}")
_PERFLOG_TRIGGERS = frozenset({"click", "key", "hover", "focus", "press", "stream", "auto"})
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
        return _perflog_int(v) or (isinstance(v, float) and math.isfinite(v) and abs(v) < 2**53)
    if spec == "id":
        return _perflog_int(v) or (isinstance(v, str) and bool(_PERFLOG_ID.fullmatch(v)))
    if spec == "uuid":
        return isinstance(v, str) and bool(_PERFLOG_TAB_ID.fullmatch(v))
    if spec == "rid":
        return isinstance(v, str) and bool(_PERFLOG_RID.fullmatch(v))
    if spec == "jsfile":
        return isinstance(v, str) and len(v) <= 64 and bool(_PERFLOG_JSFILE.fullmatch(v))
    if spec == "fnname":
        return isinstance(v, str) and bool(_PERFLOG_FNNAME.fullmatch(v))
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


def _perflog_num(v: Any, hi: int) -> bool:
    return (_perflog_int(v) or (isinstance(v, float) and math.isfinite(v))) and 0 <= v < hi


def _perflog_str(rx: re.Pattern, v: Any) -> bool:
    return isinstance(v, str) and bool(rx.fullmatch(v))


def _perflog_meta_poisoned(kind: str, meta: dict[str, Any]) -> bool:
    allowed = _PERF_KINDS["kinds"][kind]
    for k, v in meta.items():
        spec = allowed.get(k, _PERF_KINDS["global"].get(k))
        if spec not in (None, "account", "route", "rid") and not _perflog_fits(spec, v, frozenset()):
            return True
    return False


def _perflog_app_version(v: Any) -> bool:
    return _perflog_str(_PERFLOG_APP_VERSION, v) and (
        _PERFLOG_BUILD_FLOOR_MS <= int(v, 36) <= time.time() * 1000 + 86_400_000)


def _perflog_v2_op_id(op: Any, tab: str) -> bool:
    if not isinstance(op, str):
        return False
    m = _PERFLOG_V2_OP_ID.fullmatch(op)
    return op == tab or (m is not None and m[1] in _PERF_KINDS["kinds"])


def _perflog_is_v2(data: dict[str, Any]) -> bool:
    return not _PERFLOG_V2_BATCH_KEYS.isdisjoint(data) or any(
        isinstance(e, dict) and not _PERFLOG_V2_EVENT_KEYS.isdisjoint(e) for e in data["events"])


def _perflog_cells() -> frozenset[str]:
    import cell_activity
    try:
        return frozenset(cell_activity.placement_data_cells())
    except KeyError:
        return frozenset()


def _perflog_reply(status: int, body: dict[str, Any], retry_s: int | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Retry-After": str(retry_s)} if retry_s else None)


def _perflog_throttle(actor_key: str, n: int) -> JSONResponse | None:
    now = _perflog_clock()
    checks = ((("req", actor_key), *_PERFLOG_ACTOR_REQS, 1, 429),
              (("ev", actor_key), *_PERFLOG_ACTOR_EVENTS, n, 429),
              (("all",), *_PERFLOG_ALL_EVENTS, n, 503))
    levels = []
    for key, cap, refill, need, status in checks:
        level = _perflog_buckets.level(key, cap, refill, now)
        if level < need:
            return _perflog_reply(status, {"ok": False}, max(1, math.ceil((need - level) * refill)))
        levels.append(level)
    for (key, cap, refill, need, _), level in zip(checks, levels):
        _perflog_buckets.put(key, level - need, now, cap, refill)
    return None


async def _read_capped_body(request: Request, max_bytes: int) -> bytes | None:
    try:
        if int(request.headers.get("content-length") or 0) > max_bytes:
            return None
    except ValueError:
        return None
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > max_bytes:
            return None
    return bytes(raw)


@router.post("/admin/perflog/ingest")
async def admin_perflog_ingest(request: Request) -> Any:
    """Persist a batch of client-side perf events, meta cut to the `perf_kinds.json` allowlist. Over 256 KB or
    500 events answers 413 before parsing; per-actor buckets answer 429, the all-actor bucket 503, both with
    `Retry-After`. `PERF_CAPTURE_OFF` set: nothing stored, answers ok.

    v2 batch (`docId`/`principal`): needs a session whose `u:<id>`/`c:<id>` is the batch `principal`, else it
    is acked `dropped:"principal"` and stored nowhere. Bad events are dropped and counted `rejected`; a Creator
    the session cannot see is stored NULL and counted `unscoped`; one INSERT … ON CONFLICT(doc_id, seq) DO NOTHING
    + one commit, so a resend counts `dup`. 503 + `Retry-After` while the unique index is missing or the write fails.

    Legacy batch: unregistered kind keeps the row with meta `{}`; `actor` (`user:<id>`/`chatter:<id>`) not the
    session's drops the batch; no actor takes the session's chatter."""
    from chatters import current_actor

    too_big = {"ok": False, "maxEvents": _PERFLOG_BATCH_MAX, "maxBytes": _PERFLOG_MAX_BYTES}
    try:
        raw = await _read_capped_body(request, _PERFLOG_MAX_BYTES)
    except ClientDisconnect:
        request.state.client_gone = True
        return _perflog_reply(499, {"ok": False})
    if raw is None:
        return _perflog_reply(413, too_big)
    try:
        data = json.loads(raw)
    except ValueError:
        return _perflog_reply(422, {"ok": False})
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        return _perflog_reply(422, {"ok": False})
    events = data["events"]
    if len(events) > _PERFLOG_BATCH_MAX:
        return _perflog_reply(413, too_big)
    v2 = _perflog_is_v2(data)
    if os.environ.get("PERF_CAPTURE_OFF", "").strip().lower() in ("1", "true", "yes", "on"):
        return _perflog_v2_counts(capture=False) if v2 else {"ok": True, "inserted": 0}
    if not v2 and not events:
        return {"ok": True, "inserted": 0}
    actor = current_actor()
    if v2 and actor is None:
        return _perflog_reply(401, {"ok": False})
    foreign = v2 and data.get("principal") != _perflog_principal(actor)
    limited = _perflog_throttle(f"{actor.kind}:{actor.id}" if actor is not None else "anon",
                                0 if foreign else len(events))
    if limited is not None:
        return limited
    if v2:
        return await _perflog_ingest_v2(request, data, actor)
    try:
        body = _PerfLogIngestBody.model_validate(data)
    except ValueError:
        return _perflog_reply(422, {"ok": False})
    return await _perflog_ingest_v1(request, body, actor)


def _perflog_v2_counts(accepted: int = 0, dup: int = 0, rejected: int = 0, unscoped: int = 0,
                       capture: bool = True) -> dict[str, Any]:
    return {"ok": True, "v": 2, "accepted": accepted, "dup": dup, "rejected": rejected, "unscoped": unscoped,
            "capture": capture}


def _perflog_principal(actor: "CurrentActor | None") -> str | None:
    return f"{'u' if actor.kind == 'user' else 'c'}:{actor.id}" if actor is not None else None


_PERFLOG_SENT_MAX = 8192
_perflog_sent: dict[tuple[str | None, int | None], None] = {}
_perflog_storing = asyncio.Lock()


def _perflog_remember(rows: list[dict[str, Any]]) -> None:
    for r in rows:
        if r["doc_id"] is not None:
            _perflog_sent[(r["doc_id"], r["seq"])] = None
    for key in list(itertools.islice(_perflog_sent, max(0, len(_perflog_sent) - _PERFLOG_SENT_MAX))):
        _perflog_sent.pop(key, None)


async def _senders_if_all_stored(rows: list[dict[str, Any]]) -> list[Any] | None:
    from db.engine import get_session
    from db.models import PerfEventRow
    from sqlalchemy import select

    keys = {(r["doc_id"], r["seq"]) for r in rows}
    if not keys or not keys <= _perflog_sent.keys() or len({doc for doc, _ in keys}) != 1:
        return None
    t = PerfEventRow.__table__.c
    async with get_session() as s:
        held = (await s.execute(select(t.chatter_id, t.employee_id).where(
            t.doc_id == rows[0]["doc_id"], t.seq.in_([seq for _, seq in keys])))).all()
    return list(held) if len(held) == len(keys) else None


async def _perflog_ingest_v2(request: Request, data: dict[str, Any], actor: "CurrentActor") -> Any:
    from chatters import owned_account
    from db.engine import get_session, perf_doc_seq_index
    from db.models import PerfEventRow
    from sqlalchemy import func, select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    events = data["events"]
    if data.get("principal") != _perflog_principal(actor):
        return {"ok": True, "v": 2, "dropped": "principal", "droppedPrincipal": len(events), "capture": True}
    if not perf_doc_seq_index:
        return _perflog_reply(503, {"ok": False}, _PERFLOG_RETRY_S)
    tab, doc, app = data.get("tabId"), data.get("docId"), data.get("appVersion")
    if not (_perflog_str(_PERFLOG_TAB_ID, tab) and _perflog_str(_PERFLOG_TAB_ID, doc)
            and (app is None or _perflog_app_version(app))):
        return _perflog_v2_counts(rejected=len(events))
    sent = data.get("sentAt")
    skew = int(time.time() * 1000) - int(sent) if _perflog_num(sent, 2 ** 53) else None
    skew = skew if skew is not None and abs(skew) < 2 ** 31 else None
    parent = data.get("parentTabId")
    parent = parent if _perflog_str(_PERFLOG_TAB_ID, parent) else None
    visible = frozenset(actor.account_ids)
    chatter_id = actor.id if actor.kind == "chatter" else None
    rows: list[dict[str, Any]] = []
    rejected = unscoped = 0
    try:
        cells = _perflog_cells()
        h_account, h_employee = header_attribution(request)
        _, employee_id = await owned_attribution(h_account, h_employee)
        for e in events:
            meta = e.get("meta") if isinstance(e, dict) else None
            if not (isinstance(e, dict) and e.get("v") == 2 and _perflog_int(e.get("v"))
                    and isinstance(e.get("kind"), str) and e["kind"] in _PERF_KINDS["kinds"]
                    and isinstance(e.get("phase"), str) and e["phase"] in _PERFLOG_PHASES
                    and _perflog_v2_op_id(e.get("opId"), tab)
                    and _perflog_num(e.get("ts"), 2 ** 53) and _perflog_int(e.get("seq")) and 0 <= e["seq"] < 2 ** 31
                    and (e.get("fgMs") is None or _perflog_num(e["fgMs"], 2 ** 31))
                    and (e.get("startMs") is None or _perflog_num(e["startMs"], 2 ** 53))
                    and (e.get("trigger") is None or (isinstance(e["trigger"], str) and e["trigger"] in _PERFLOG_TRIGGERS))
                    and (e.get("cell") is None or _perflog_str(_PERFLOG_CELL, e["cell"]))
                    and (e.get("accountId") is None or isinstance(e["accountId"], str))
                    and (meta is None or (isinstance(meta, dict) and not _perflog_meta_poisoned(e["kind"], meta)))):
                rejected += 1
                continue
            claimed = e.get("accountId")
            if claimed is None and meta is not None and isinstance(meta.get("accountId"), str):
                claimed = meta["accountId"]
            account = owned_account(actor, claimed)
            cell = e.get("cell") if e.get("cell") in cells else None
            unscoped += (claimed is not None and account is None) or cell != e.get("cell")
            rows.append({
                "tab_id": tab, "parent_tab_id": parent, "op_id": e["opId"], "kind": e["kind"], "phase": e["phase"],
                "client_ts_ms": int(e["ts"]), "employee_id": employee_id,
                "chatter_id": chatter_id, "account_id": account[:64] if account else None,
                "meta_json": perflog_meta_json(e["kind"], meta, visible) if meta is not None else None,
                "v": 2, "doc_id": doc, "seq": e["seq"],
                "fg_ms": round(e["fgMs"]) if e.get("fgMs") is not None else None,
                "start_ms": int(e["startMs"]) if e.get("startMs") is not None else None,
                "trigger": e.get("trigger"), "cell": cell, "app_version": app, "skew_ms": skew,
                "rid": e["rid"] if _perflog_str(_PERFLOG_RID, e.get("rid")) else None,
            })
        async with _perflog_storing:
            if (held := await _senders_if_all_stored(rows)) is not None:
                foreign = sum(tuple(h) != (chatter_id, employee_id) for h in held)
                return _perflog_v2_counts(0, len(rows) - foreign, rejected + foreign, unscoped)
            accepted = foreign = 0
            async with get_session() as s:
                if rows:
                    stmt = sqlite_insert(PerfEventRow.__table__).on_conflict_do_nothing(index_elements=["doc_id", "seq"])
                    accepted = (await s.execute(stmt, rows)).rowcount
                if accepted < len(rows):
                    t = PerfEventRow.__table__.c
                    foreign = (await s.execute(select(func.count()).where(
                        t.doc_id == doc, t.seq.in_([r["seq"] for r in rows]),
                        t.chatter_id.is_distinct_from(chatter_id) | t.employee_id.is_distinct_from(employee_id)))).scalar_one()
            _perflog_remember(rows)
    except Exception:
        log.exception("perflog v2 ingest failed")
        return _perflog_reply(503, {"ok": False}, _PERFLOG_RETRY_S)
    return _perflog_v2_counts(accepted, len(rows) - accepted - foreign, rejected + foreign, unscoped)


async def _perflog_ingest_v1(request: Request, body: _PerfLogIngestBody, actor: "CurrentActor | None") -> Any:
    from chatters import owned_account
    from db.engine import get_session, perf_doc_seq_index
    from db.models import PerfEventRow
    from sqlalchemy import insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    events = body.events
    try:
        h_account, h_employee = header_attribution(request)
        account_id, employee_id = await owned_attribution(
            body.accountId or h_account, body.employeeId if body.employeeId is not None else h_employee)
        if body.actor is not None and body.actor != (f"{actor.kind}:{actor.id}" if actor is not None else None):
            return {"ok": True, "inserted": 0}
        visible = frozenset(actor.account_ids) if actor is not None else frozenset()
        chatter_id = actor.id if actor is not None and actor.kind == "chatter" else None
        parent = body.parentTabId if body.parentTabId and _PERFLOG_TAB_ID.fullmatch(body.parentTabId) else None
        rows: list[dict[str, Any]] = []
        for e in events:
            tab_id = e.tabId or body.tabId
            if not (_PERFLOG_TAB_ID.fullmatch(tab_id) and (e.opId == tab_id or _PERFLOG_OP_ID.fullmatch(e.opId))
                    and _PERFLOG_KIND.fullmatch(e.kind) and e.phase in _PERFLOG_PHASES):
                continue
            meta = e.meta if isinstance(e.meta, dict) else {}
            raw_account = meta.get("accountId")
            event_account = owned_account(actor, raw_account if isinstance(raw_account, str) else None) or account_id
            doc, seq = meta.get("docId"), meta.get("seq")
            keyed = (perf_doc_seq_index and _perflog_str(_PERFLOG_TAB_ID, doc)
                     and _perflog_int(seq) and 0 <= seq < 2 ** 31)
            rows.append({
                "tab_id": tab_id, "parent_tab_id": parent, "op_id": e.opId, "kind": e.kind, "phase": e.phase,
                "client_ts_ms": int(e.ts), "employee_id": employee_id, "chatter_id": chatter_id,
                "account_id": event_account[:64] if event_account else None,
                "meta_json": perflog_meta_json(e.kind, e.meta, visible) if e.meta is not None else None,
                "doc_id": doc if keyed else None, "seq": seq if keyed else None,
            })
        async with _perflog_storing:
            if await _senders_if_all_stored(rows) is not None:
                return {"ok": True, "inserted": 0, "dup": len(rows)}
            inserted = 0
            async with get_session() as s:
                if rows:
                    stmt = (sqlite_insert(PerfEventRow.__table__).on_conflict_do_nothing(index_elements=["doc_id", "seq"])
                            if perf_doc_seq_index else insert(PerfEventRow.__table__))
                    inserted = (await s.execute(stmt, rows)).rowcount
                await s.commit()
            _perflog_remember(rows)
        return {"ok": True, "inserted": inserted, "dup": len(rows) - inserted}
    except Exception:
        log.exception("perflog ingest failed")
        return _perflog_reply(503, {"ok": False}, _PERFLOG_RETRY_S)


@router.get("/admin/perflog/recent")
async def admin_perflog_recent(
    limit: int = Query(200, ge=1, le=2000),
    since_minutes: int | None = Query(None, ge=1, le=24 * 60 * 7, description="Default 60 without from_ms/to_ms"),
    kind: str | None = Query(None, description="Filter by event kind (exact match)"),
    tab_id: str | None = Query(None, description="Filter to a single tab session"),
    op_id: str | None = Query(None, description="Filter to a single op id (all phases)"),
    chatter_id: str | None = Query(None, max_length=64),
    employee_id: int | None = Query(None, ge=0, le=2 ** 53),
    account_id: str | None = Query(None, max_length=64),
    from_ms: int | None = Query(None, ge=0, le=2 ** 53, description="client_ts_ms lower bound (inclusive)"),
    to_ms: int | None = Query(None, ge=0, le=2 ** 53, description="client_ts_ms upper bound (exclusive)"),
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

    if since_minutes is None and from_ms is None and to_ms is None:
        since_minutes = 60
    async with get_session() as s:
        stmt = select(PerfEventRow)
        if since_minutes is not None:
            stmt = stmt.where(PerfEventRow.received_at >= datetime.utcnow() - timedelta(minutes=since_minutes))
        if kind:
            stmt = stmt.where(PerfEventRow.kind == kind)
        if tab_id:
            stmt = stmt.where(PerfEventRow.tab_id == tab_id)
        if op_id:
            stmt = stmt.where(PerfEventRow.op_id == op_id)
        if chatter_id:
            stmt = stmt.where(PerfEventRow.chatter_id == chatter_id)
        if employee_id is not None:
            stmt = stmt.where(PerfEventRow.employee_id == employee_id)
        if account_id:
            stmt = stmt.where(PerfEventRow.account_id == account_id)
        if from_ms is not None:
            stmt = stmt.where(PerfEventRow.client_ts_ms >= from_ms)
        if to_ms is not None:
            stmt = stmt.where(PerfEventRow.client_ts_ms < to_ms)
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
                    "chatter_id": r.chatter_id,
                    "account_id": r.account_id,
                    "meta": _perflog_meta(r.meta_json),
                }
                for r in rows
            ],
        }


async def _perflog_delete(pick: Any, limit: int | None = None) -> int:
    from db.engine import get_session
    from db.models import PerfEventRow
    from sqlalchemy import delete as sa_delete
    deleted = 0
    while limit is None or deleted < limit:
        n = _PERFLOG_EVICT_CHUNK if limit is None else min(_PERFLOG_EVICT_CHUNK, limit - deleted)
        async with get_session() as s:
            ids = await pick(s, n)
        if not ids:
            break
        async with get_session() as s:
            deleted += (await s.execute(sa_delete(PerfEventRow).where(PerfEventRow.id.in_(ids)))).rowcount or 0
            await s.commit()
        if len(ids) < n:
            break
        await asyncio.sleep(0)
    return deleted


def _perflog_pick(*where: Any, order: Any = None) -> Any:
    from db.models import PerfEventRow
    from sqlalchemy import select

    async def pick(s: Any, n: int) -> list[int]:
        stmt = select(PerfEventRow.id).where(*where)
        if order is not None:
            stmt = stmt.order_by(order, PerfEventRow.id)
        return list((await s.execute(stmt.limit(n))).scalars())
    return pick


def _perflog_pick_oldest_bulk(newest: int) -> Any:
    from db.models import PerfEventRow
    from sqlalchemy import select

    async def pick(s: Any, n: int) -> list[int]:
        rows = []
        for kind in _PERFLOG_BULK_KINDS:
            rows += (await s.execute(
                select(PerfEventRow.received_at, PerfEventRow.id)
                .where(PerfEventRow.kind == kind, PerfEventRow.id < newest)
                .order_by(PerfEventRow.received_at, PerfEventRow.id).limit(n))).all()
        return [r[1] for r in sorted(rows)[:n]]
    return pick


# The evictor never deletes the newest row, so ids only grow and the sweep's id cursor never goes back.
async def _perflog_sweep() -> None:
    from db.engine import get_session
    from db.models import PerfEventRow
    from sqlalchemy import func, select
    async with get_session() as s:
        newest = (await s.execute(select(func.max(PerfEventRow.id)))).scalar()
    if newest is None:
        return
    now = datetime.utcnow()
    bulk = PerfEventRow.kind.in_(_PERFLOG_BULK_KINDS)
    not_newest = PerfEventRow.id != newest
    pruned = await _perflog_delete(_perflog_pick(
        not_newest, bulk, PerfEventRow.received_at < now - timedelta(seconds=_PERFLOG_BULK_RETAIN_S)))
    pruned += await _perflog_delete(_perflog_pick(
        not_newest, ~bulk, PerfEventRow.received_at < now - timedelta(seconds=_PERFLOG_RETAIN_S),
        order=PerfEventRow.received_at))
    async with get_session() as s:
        size = (await s.execute(select(func.count()).select_from(PerfEventRow))).scalar() or 0
    capped = 0
    if size > _PERFLOG_ROW_CAP:
        capped = await _perflog_delete(_perflog_pick_oldest_bulk(newest), limit=size - _PERFLOG_ROW_CAP)
        if size - capped > _PERFLOG_ROW_CAP:
            capped += await _perflog_delete(_perflog_pick(PerfEventRow.id < newest, order=PerfEventRow.received_at),
                                            limit=size - capped - _PERFLOG_ROW_CAP)
    if pruned or capped:
        log.info("perflog evictor deleted %d rows (retention %d, cap %d), table now %d rows",
                 pruned + capped, pruned, capped, size - capped)


async def _perflog_evictor_loop() -> None:
    await relay_host.periodic("perflog evictor", _PERFLOG_EVICT_INTERVAL_S, _perflog_sweep)
