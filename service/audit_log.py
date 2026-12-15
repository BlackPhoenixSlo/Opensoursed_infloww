from __future__ import annotations

import asyncio
import json
import logging
import functools
from datetime import datetime
from typing import NamedTuple

from fastapi import Request
from sqlalchemy import insert, select
from starlette.background import BackgroundTask

import notifications_api
import request_failures
from auth import get_request_user, request_via
from db.engine import get_session
from db.models import Action, Employee

# employees' name: log continuity
log = logging.getLogger("of-relay.employees")


_AUDIT_SKIP_PREFIXES = (
    "/health",
    "/events",
    "/ws/",
    "/admin/audit",
    "/admin/rev/",
    "/docs",
    "/openapi.json",
    "/app/",
    "/admin/shifts/clock-heartbeat",
    "/admin/agency-notifications",
    # Browserbase login start body carries the OnlyFans PASSWORD: never write it to actions.
    "/admin/login",
    "/admin/ultra/plans",
    "/push",
    "/t/",
    "/admin/view-lease",
    # A chatter's note to the product team must not land in the agency's own audit log; the hub and /database login bodies are passwords.
    "/admin/support/",
    "/support/",
    "/database/",
    "/admin/perflog/",
    "/img/",
    "/admin/vault/sends/backfill",
)
# Exact paths skipped (not prefixes: a new route under one stays audited). The MCP host route
# (mcp_api.PATH): its body may carry tool args with secrets under any name, which `_safe_snapshot`
# (by name) would keep; each tool's own inner request is the audited write. The MCP sign-in (mcp_oauth): its
# form bodies (code, code_verifier, CSRF value) are not JSON, so `_safe_snapshot` would store them
# as plain text; the token's mint is its own audited inner request.
_AUDIT_SKIP_PATHS = frozenset({"/admin/mcp", "/auth/oauth/register", "/auth/oauth/authorize", "/auth/oauth/token",
                               "/webhooks/fanvue"})
_AUDIT_NO_BODY_PREFIXES = ("/admin/fanvue/",)
_AUDIT_NO_BODY_PATHS = frozenset({"/admin/errors", "/auth/system-diagnostics"})
# Note: do NOT include "/" here — every absolute path starts with "/", so
# `startswith("/")` would silently skip every endpoint. The root path is
# handled by the static-UI mount which only serves GET anyway.

BACKGROUND_WRITES = request_failures.BACKGROUND_WRITES

AUDIT_ACCOUNT = "audit_account_id"

AUDIT_KEYS_ONLY = "audit_keys_only"

AUDIT_AFTER_REPLY = "audit_after_reply"

AUDIT_SKIP = "audit_skip"


def credential_write(request: Request) -> None:
    setattr(request.state, AUDIT_KEYS_ONLY, True)


def after_reply(request: Request | None) -> None:
    if request is not None:
        setattr(request.state, AUDIT_AFTER_REPLY, True)


def skip(request: Request | None) -> None:
    if request is not None:
        setattr(request.state, AUDIT_SKIP, True)


def audit_action(method: str, path: str) -> str:
    return f"{method} {path}"


def audited(method: str, path: str, skip: tuple[str, ...]) -> bool:
    return (method in ("POST", "PATCH", "PUT", "DELETE") and path not in _AUDIT_SKIP_PATHS
            and not any(path.startswith(p) for p in skip))


def audit_decision(method: str, path: str, status: int, *, should_audit: bool) -> str | None:
    return audit_action(method, path) if should_audit and 200 <= status < 300 else None


async def audit_middleware(request: Request, call_next):
    # lazy: employees re-exports this module
    import employees
    method = request.method
    path = request.url.path
    # Read from employees at call time: slop/lib/relay.py reassigns employees._AUDIT_SKIP_PREFIXES.
    should_audit = audited(method, path, employees._AUDIT_SKIP_PREFIXES)

    body_bytes = b""
    binary_payload_snapshot: str | None = None
    if should_audit and path not in _AUDIT_NO_BODY_PATHS and not path.startswith(_AUDIT_NO_BODY_PREFIXES):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith(("multipart/", "application/octet-stream")):
            binary_payload_snapshot = (
                f"<binary upload, {request.headers.get('content-length', '?')} bytes>"
            )
        else:
            try:
                body_bytes = await request.body()
            except Exception:
                body_bytes = b""

            async def _receive() -> dict:
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            request._receive = _receive  # type: ignore[attr-defined]

    notice_step = await notifications_api.audit_snapshot(method, path) if should_audit else None
    response = await call_next(request)

    action = audit_decision(method, path, response.status_code, should_audit=should_audit)
    if action is None or getattr(request.state, AUDIT_SKIP, False):
        return response
    from chatters import get_request_chatter
    # Inline, not in the deferred write: identity and `via` are request contextvars, reset once the hooks return.
    who = (get_request_user(), get_request_chatter(), request_via())
    write = functools.partial(_write_audit, request, path, action, who, notice_step, body_bytes, binary_payload_snapshot)
    if getattr(request.state, AUDIT_AFTER_REPLY, False):
        response.background = BackgroundTask(write)
    else:
        await write()
    return response


async def _write_audit(request: Request, path: str, action: str, who: tuple, notice_step, body_bytes: bytes,
                       binary_payload_snapshot: str | None) -> None:
    user, chatter, via = who
    try:
        account_id = _request_account(request)
        emp_id = await _actor_employee_id(request, path, account_id, user, chatter)
        await _write_action(
            employee_id=emp_id,
            account_id=account_id,
            action=action,
            payload_json=binary_payload_snapshot if binary_payload_snapshot is not None else _safe_snapshot(
                body_bytes, keys_only=getattr(request.state, AUDIT_KEYS_ONLY, False)),
            target_type=None,
            target_id=_extract_target_id(path),
            via=via,
        )
        if notice_step is not None:
            await notice_step(body_bytes, emp_id, account_id)
    except Exception:
        log.exception("audit write failed (path=%s)", path)


def _request_account(request: Request) -> str | None:
    if hasattr(request.state, AUDIT_ACCOUNT):
        return getattr(request.state, AUDIT_ACCOUNT)
    return request.headers.get("x-account-id") or request.query_params.get("account_id")


async def _actor_employee_id(request: Request, path: str, account_id: str | None, user, chatter) -> int | None:
    import employees
    emp_id_raw = request.headers.get("x-employee-id")
    emp_id: int | None = None
    if emp_id_raw and emp_id_raw.isdigit():
        emp_id = int(emp_id_raw)
    if user is None:
        if chatter is not None:
            if emp_id is not None:
                employees._warn_chatter_header_ignored_once()
                emp_id = None
            emp_id = employees.remembered_chatter_employee(request, chatter, account_id)
            if emp_id is None:
                emp_id = await employees.resolve_chatter_employee_id(
                    chatter_id=chatter.id,
                    owner_user_ids=chatter.owner_user_ids,
                    account_id=account_id,
                    display_name=chatter.display_name or chatter.username,
                    color=chatter.color,
                )
    # Spoof guard: a signed-in friend's X-Employee-Id must be their own Employee (admins: any).
    if emp_id is not None and user is not None:
        async with get_session() as _vs:
            owned = await _vs.get(Employee, emp_id)
        if owned is None or (owned.user_id != user.id and not user.is_admin):
            log.warning(
                "x-employee-id=%s rejected: not owned by user=%s (path=%s)",
                emp_id, user.id, path,
            )
            emp_id = None
    if emp_id is None and user is not None:
        emp_id = await employees.get_owner_employee_id(user)
    # Header-less OF proxy writes (mass, scheduled) go to Automation; /admin/* stays NULL to surface a misconfigured client.
    if emp_id is None and path.startswith("/api/of/"):
        try:
            emp_id = await employees.get_automation_employee_id()
        except LookupError:
            employees._warn_automation_missing_once()
    return emp_id


_FAILURE_BODY_MAX = 16384


async def failure_middleware(request: Request, call_next):
    try:
        response = await call_next(request)
    except Exception as exc:
        await _note_failure(request, None, 500, type(exc).__name__)
        raise
    if response.status_code >= 400:
        await _note_failure(request, response, response.status_code, None)
    try:
        request_failures.maybe_flush()
    except Exception:
        log.exception("request_failures flush scheduling failed")
    return response


# Owner limit (no typed text, ids or free-text errors): string details can echo input, and 422 loc carries caller keys; only 422 error types are kept.
_PYDANTIC_TYPES = frozenset({
    "missing", "extra_forbidden", "value_error", "assertion_error", "json_invalid", "json_type",
    "string_type", "string_too_short", "string_too_long", "string_pattern_mismatch",
    "int_type", "int_parsing", "int_from_float", "float_type", "float_parsing", "bool_type", "bool_parsing",
    "greater_than", "greater_than_equal", "less_than", "less_than_equal", "multiple_of",
    "list_type", "dict_type", "model_type", "model_attributes_type", "too_short", "too_long",
    "literal_error", "enum", "union_tag_invalid", "union_tag_not_found", "uuid_parsing", "uuid_type",
    "datetime_parsing", "datetime_type", "date_parsing", "date_type", "url_parsing", "url_type",
    "missing_argument", "unexpected_keyword_argument", "none_required", "is_instance_of",
})


def _failure_detail(body: bytes) -> str | None:
    try:
        data = json.loads(body)
    except ValueError:
        return None
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, list):
        types = sorted({t if t in _PYDANTIC_TYPES else "other" for d in detail
                        if isinstance(d, dict) and (t := d.get("type"))})
        return ",".join(types) or None
    return None


def _json_body_small(response) -> bool:
    size = response.headers.get("content-length") or ""
    return (response.headers.get("content-type", "").startswith("application/json")
            and size.isdigit() and int(size) <= _FAILURE_BODY_MAX)


# call_next hands back a stream (no .body): the error body is teed as it goes out, never held back or altered.
def _tee_detail(response, done) -> None:
    src = response.body_iterator

    async def tee():
        buf = bytearray()
        over = False
        detail = None
        try:
            async for chunk in src:
                if not over:
                    buf += chunk if isinstance(chunk, (bytes, bytearray, memoryview)) else chunk.encode()
                    over = len(buf) > _FAILURE_BODY_MAX
                yield chunk
            if not over:
                detail = _failure_detail(bytes(buf))
        finally:
            done(detail)
    response.body_iterator = tee()


async def _note_failure(request: Request, response, status: int, detail: str | None) -> None:
    import employees
    from chatters import current_actor, get_request_chatter, owned_account
    try:
        method, path = request.method, request.url.path
        actor = current_actor()
        if not request_failures.wanted(method, path, status, has_actor=actor is not None):
            return
        account_id = owned_account(actor, _request_account(request))
        user = get_request_user()
        chatter = get_request_chatter() if user is None else None
        who: request_failures.FailureActor | None = None
        if user is not None:
            who = request_failures.FailureActor(None, employees.owner_employee_key(user.id), (user.id,), None)
        elif chatter is not None:
            noted = employees.remembered_chatter_employee(request, chatter, account_id)
            who = request_failures.FailureActor(noted, chatter.id, tuple(sorted(chatter.owner_user_ids)), chatter.id)
        route = request_failures.route_key(request.scope)

        def done(d: str | None) -> None:
            try:
                request_failures.record(who, account_id, method, route, status, d)
            except Exception:
                log.exception("request failure record failed (path=%s)", path)
        if response is None or not _json_body_small(response):
            done(detail)
        elif getattr(response, "body", None) is not None:
            done(_failure_detail(bytes(response.body)))
        elif hasattr(response, "body_iterator"):
            _tee_detail(response, done)
        else:
            done(None)
    except Exception:
        log.exception("request failure record failed (path=%s)", request.url.path)


_ACTION_BATCH_MAX = 100


class _Pending(NamedTuple):
    row: dict
    fut: asyncio.Future
    unsure: bool


_action_pending: list[_Pending] = []
_action_drainer: asyncio.Task | None = None


async def _commit_actions(rows: list[dict]) -> None:
    async with get_session() as s:
        await s.execute(insert(Action).values(rows))


# A cancel can land after aiosqlite already committed; such rows are re-queued as unsure and checked before re-insert.
async def _drop_written(chunk: list[_Pending]) -> list[_Pending]:
    if not any(p.unsure for p in chunk):
        return chunk
    keep = []
    async with get_session() as s:
        for p in chunk:
            row = p.row
            if p.unsure and (await s.execute(select(Action.id).where(
                    Action.at == row["at"], Action.action == row["action"],
                    Action.employee_id.is_not_distinct_from(row["employee_id"]),
                    Action.account_id.is_not_distinct_from(row["account_id"]),
                    Action.target_id.is_not_distinct_from(row["target_id"])).limit(1))).first() is not None:
                if not p.fut.done():
                    p.fut.set_result(None)
                continue
            keep.append(p)
    return keep


def _requeue(entries: list[_Pending]) -> None:
    _action_pending[:0] = [p._replace(unsure=True) for p in entries]


def _resolve(entries: list[_Pending], exc: BaseException | None = None) -> None:
    for p in entries:
        if not p.fut.done():
            if exc is None:
                p.fut.set_result(None)
            else:
                p.fut.set_exception(exc)


async def _drain_actions(own: asyncio.Future | None = None, *, yield_once: bool = False) -> None:
    global _action_drainer
    try:
        if yield_once:
            await asyncio.sleep(0)
        while _action_pending and not (own is not None and own.done()):
            chunk = _action_pending[:_ACTION_BATCH_MAX]
            del _action_pending[:_ACTION_BATCH_MAX]
            try:
                chunk = await _drop_written(chunk)
                if chunk:
                    await _commit_actions([p.row for p in chunk])
            except asyncio.CancelledError:
                _requeue(chunk)
                raise
            except Exception as exc:  # noqa: BLE001
                if len(chunk) == 1:
                    _resolve(chunk, exc)
                    continue
                for idx, p in enumerate(chunk):
                    try:
                        await _commit_actions([p.row])
                    except asyncio.CancelledError:
                        _requeue(chunk[idx:])
                        raise
                    except Exception as row_exc:  # noqa: BLE001
                        _resolve([p], row_exc)
                    else:
                        _resolve([p])
                continue
            _resolve(chunk)
    finally:
        if _action_drainer is asyncio.current_task():
            _action_drainer = None
            if _action_pending:
                loop = asyncio.get_running_loop()
                if not loop.is_closed():
                    _action_drainer = loop.create_task(_drain_actions(), name="audit-log-writer")


async def _write_action(
    *, employee_id: int | None, account_id: str | None,
    action: str, payload_json: str | None,
    target_type: str | None, target_id: str | None, via: str | None,
) -> None:
    global _action_drainer
    row = {
        "employee_id": employee_id,
        "account_id": account_id,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "payload_json": payload_json,
        "at": datetime.utcnow(),
        "via": via,
    }
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _action_pending.append(_Pending(row, fut, False))
    try:
        d = _action_drainer
        if d is None or d.done() or d.get_loop() is not loop:
            _action_drainer = asyncio.current_task()
            await _drain_actions(fut, yield_once=True)
        await fut
    except asyncio.CancelledError:
        fut.cancel()
        raise


# `code`/`ticket` are secret only at top level (2FA sign-in); a nested `code` is an OF country code.
_SECRET_KEY_PARTS = ("password", "token", "secret", "api_key", "cookie", "curl")
_SECRET_KEYS = ("code", "ticket")


def _is_secret_key(k: str, top: bool) -> bool:
    k = k.lower()
    return (top and k in _SECRET_KEYS) or k.endswith("_key") or any(s in k for s in _SECRET_KEY_PARTS)


def _redact(v, keys_only: bool, top: bool = True):
    if isinstance(v, dict):
        return {k: "***" if not keys_only and _is_secret_key(str(k), top) else _redact(x, keys_only, False)
                for k, x in v.items()}
    if isinstance(v, list):
        return [_redact(x, keys_only, False) for x in v]
    if keys_only:
        return "cleared" if v in ("", None) else "set"
    return v


def _safe_snapshot(body_bytes: bytes, *, keys_only: bool) -> str | None:
    if not body_bytes:
        return None
    try:
        text = body_bytes.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text)
        except Exception:
            return None if keys_only else text[:4096]
        return json.dumps(_redact(parsed, keys_only))[:4096]
    except Exception:
        return None


def _extract_target_id(path: str) -> str | None:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None
    last = parts[-1]
    if last in {"active", "bootstrap", "assign", "test", "reload-session",
                "status", "events", "audit", "employees", "accounts",
                "proxies", "sessions"}:
        return None
    return last
