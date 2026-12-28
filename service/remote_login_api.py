from __future__ import annotations

import importlib.util
import os
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field, StrictStr

import accounts
import auth
import cell_mode
import chatters
import login_paste
import login_queue
import platforms
import proxies as proxy_registry
import remote_login
from brand import BRAND_NAME
from platform_metadata import ADMITTED_PLATFORMS
from proxies_admin_api import _assert_proxy_assignable

router = APIRouter()


class _StartBody(BaseModel):
    # Defaults, not required fields: a 422 echoes the request body, sending the password into an error message.
    email: str = ""
    password: str = ""
    proxy: str = Field("", description=(
        '"infloww" (Inflowwww proxy), "none" (server IP) or "custom" (proxy_label); bound to the account after the '
        'login. Default: "custom" when proxy_label is given, else the Inflowwww proxy when the relay has one, else none; '
        'either default leaves a custom proxy the account is on bound, and the job reports that proxy. '
        'Fansly, Privacy and LoyalFans accept proxy selection during Cell intake'))
    proxy_label: str = Field("", description="Registry label of a custom proxy")
    nickname: str | None = None
    make_active: bool = True
    backend: str = Field(
        remote_login.BACKEND_LOCAL,
        description='"local" (not available in this build) or "browserbase"',
    )
    platform: StrictStr = Field(platforms.ONLYFANS.key, description="The Platform key to sign in to")
    expected_account_id: StrictStr | None = None


def _principal() -> str | None:
    u = auth.get_request_user()
    return u.id if u is not None else None


_NO_JOB = "no such login job (expired?)"


def _require_job(job_id: str) -> remote_login.RemoteLoginJob:
    job = remote_login.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=_NO_JOB)
    if _principal() != job.principal:
        raise HTTPException(status_code=403, detail="not your login job")
    return job


def _resolve_proxy(choice: str, label: str) -> tuple[str, str]:
    has_pool = bool(proxy_registry.pool_entries())
    choice = choice or (remote_login.PROXY_CUSTOM if label else
                        remote_login.PROXY_INFLOWWW if has_pool else remote_login.PROXY_NONE)
    if choice not in remote_login.PROXY_CHOICES:
        raise HTTPException(status_code=400, detail=(
            f"unknown proxy {choice!r} (expected one of {remote_login.PROXY_CHOICES})"))
    if choice == remote_login.PROXY_CUSTOM:
        if not label:
            raise HTTPException(status_code=400, detail="a custom proxy needs proxy_label")
        return choice, _assert_proxy_assignable(label)["label"]
    if choice == remote_login.PROXY_INFLOWWW and not has_pool:
        raise HTTPException(status_code=409, detail=f"no {BRAND_NAME} proxies are set up on this relay")
    return choice, ""


def _login_platform(key: str) -> str:
    if key not in platforms.KEYS:
        raise HTTPException(status_code=400, detail=f"unknown platform (expected one of {platforms.KEYS})")
    try:
        remote_login.driver(key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return key


def _require_playwright() -> None:
    if importlib.util.find_spec("playwright") is None:
        raise HTTPException(status_code=501, detail=(
            "Browserbase login needs the playwright Python package on the relay"))


def _require_account_grant(aid: str | None, *, in_cells: bool, platform: str = "") -> None:
    if not aid:
        return
    actor = auth.get_request_user() or chatters.get_request_chatter()
    if actor is None or aid in actor.account_ids:
        return
    if in_cells:
        import left_creators
        user = auth.get_request_user()
        if left_creators.readding(aid, platform, user.id if user is not None else None):
            return
    if in_cells or accounts.is_account(aid):
        raise HTTPException(status_code=403, detail="not your account")


@router.post("/admin/login/remote/start")
def remote_login_start(request: Request, body: _StartBody = Body(...)) -> dict[str, Any]:
    if not body.email.strip() or not body.password:
        raise HTTPException(status_code=400, detail="email and password are required")
    if body.backend not in remote_login.BACKENDS:
        raise HTTPException(status_code=400, detail=(
            f"unknown backend {body.backend!r} (expected one of {remote_login.BACKENDS})"))
    platform = _login_platform(body.platform)
    spec = platforms.get(platform)
    expected = body.expected_account_id
    in_cells = bool(os.environ.get("OI_CELL_MAP"))
    if in_cells:
        named = request.headers.get("x-account-id")
        if expected and named and expected != named:
            raise cell_mode.refusal(400, "account_conflict", accounts=sorted({expected, named}))
        expected = expected or named
        if not expected and not cell_mode.is_intake():
            raise cell_mode.refusal(400, "account_required", why="a new Creator signs in on the intake Cell")
        if platform not in ADMITTED_PLATFORMS:
            raise cell_mode.refusal(409, "platform_not_admitted", platform=platform)
    _require_account_grant(expected, in_cells=in_cells, platform=platform)
    if expected and spec.needs_bound_proxy_after_login:
        proxy_registry.require_proxy(expected, "remote login")
    if in_cells and expected:
        import creator_reservations
        creator_reservations.admit(expected, platform)
    if body.backend == remote_login.BACKEND_BROWSERBASE:
        _require_playwright()

    proxy_defaulted = not body.proxy and not body.proxy_label
    intake_proxy = in_cells and expected is None and spec.needs_bound_proxy_after_login
    if spec.bind_login_proxy or intake_proxy:
        proxy, label = _resolve_proxy(body.proxy, body.proxy_label)
        if (in_cells and spec.requires_proxy and proxy == remote_login.PROXY_NONE
                and (intake_proxy or body.backend == remote_login.BACKEND_BROWSERBASE)):
            if not expected:
                raise HTTPException(409, "proxy_binding_required")
            try:
                latest = accounts.latest_session_path(expected)
                proxy_registry.require_proxy(expected, "remote login",
                                             session_filename=latest.name if latest is not None else None)
            except proxy_registry.NoProxyRefused:
                raise HTTPException(409, "proxy_binding_required") from None
    else:
        if (body.proxy_label or "proxy" in body.model_fields_set) and body.proxy != remote_login.PROXY_NONE:
            raise HTTPException(status_code=400, detail=f"{platform} does not support login proxies")
        proxy, label, proxy_defaulted = remote_login.PROXY_NONE, "", False
    try:
        job = remote_login.start_login(
            email=body.email.strip(), password=body.password,
            proxy=proxy, proxy_label=label,
            # No choice sent: the relay's default, which keeps a custom proxy the account is already on.
            proxy_defaulted=proxy_defaulted,
            principal=_principal(), nickname=(body.nickname or "").strip() or None,
            make_active=body.make_active, backend=body.backend, platform=platform,
            expected_account_id=expected,
        )
    except remote_login.BackendUnavailable as e:
        raise HTTPException(status_code=501, detail=str(e))
    except remote_login.RemoteLoginConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return job.public()


MAX_PASTE = 64 * 1024
_NO_QUEUE = "this login queue is no longer on the relay (it restarted, or a newer paste replaced it)"


def _bad(bad: list[login_paste.BadLine]) -> list[dict[str, Any]]:
    return [{"line": b.line, "reason": b.reason} for b in bad]


def _require_queue(queue_id: str) -> login_queue.Queue:
    q = login_queue.get(_principal() or "", queue_id)
    if q is None:
        raise HTTPException(status_code=404, detail=_NO_QUEUE)
    return q


@router.post("/admin/login/remote/queue")
async def remote_login_queue(body: Any = Body(None)) -> dict[str, Any]:
    # Any, checked by hand: a pydantic 422 would echo the body (the passwords) back.
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str):
        raise HTTPException(status_code=400, detail='the body is {"text": "<email:password per line>"}')
    if body.get("platform", platforms.ONLYFANS.key) != platforms.ONLYFANS.key:
        raise HTTPException(status_code=400, detail="the login queue only supports OnlyFans")
    if len(text) > MAX_PASTE:
        raise HTTPException(status_code=413, detail=f"paste over {MAX_PASTE // 1024} KB")
    logins, bad = login_paste.parse(text)
    if not logins:
        raise HTTPException(status_code=400, detail={
            "message": "no email<separator>password line to log in", "bad_lines": _bad(bad)})
    _require_playwright()
    try:
        remote_login.bb_env()
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    proxy, _ = _resolve_proxy("", "")
    owner = _principal()
    if owner is None:
        raise HTTPException(status_code=401, detail="sign in required")
    try:
        q = login_queue.start(owner, [(x.email, x.password) for x in logins], proxy)
    except login_queue.QueueBusy as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {**q.public(), "bad_lines": _bad(bad)}


@router.get("/admin/login/remote/queue")
async def remote_login_queue_current() -> dict[str, Any]:
    q = login_queue.current(_principal() or "")
    if q is None:
        raise HTTPException(status_code=404, detail="no login queue on the relay")
    return q.public()


@router.get("/admin/login/remote/queue/{queue_id}")
async def remote_login_queue_status(queue_id: str) -> dict[str, Any]:
    return _require_queue(queue_id).public()


@router.post("/admin/login/remote/queue/{queue_id}/cancel")
async def remote_login_queue_cancel(queue_id: str) -> dict[str, Any]:
    q = _require_queue(queue_id)
    login_queue.cancel(q)
    return q.public()


@router.get("/admin/login/remote/{job_id}")
def remote_login_status(job_id: str) -> dict[str, Any]:
    return _require_job(job_id).public()


@router.post("/admin/login/remote/{job_id}/cancel")
def remote_login_cancel(job_id: str) -> dict[str, Any]:
    remote_login.cancel(_require_job(job_id))
    return {"ok": True}


@router.post("/admin/login/remote/{job_id}/retry")
def remote_login_retry(job_id: str, body: Any = Body(None)) -> dict[str, Any]:
    job = _require_job(job_id)
    mode = body.get("mode") if isinstance(body, dict) else None
    if mode is not None and not isinstance(mode, str):
        raise HTTPException(status_code=400, detail="retry mode must be 'fill' or 'check'")
    try:
        job.ask_retry(mode)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except remote_login.RemoteLoginConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return job.public()


@router.post("/admin/login/remote/{job_id}/otp")
def remote_login_otp(job_id: str, body: Any = Body(None)) -> dict[str, Any]:
    # Any, checked by hand: a pydantic 422 would echo the body (the code) back.
    job = _require_job(job_id)
    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, str):
        raise HTTPException(status_code=400, detail='the body is {"code": "<6 to 8 digits>"}')
    try:
        job.submit_otp(code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except remote_login.RemoteLoginExpired:
        raise HTTPException(status_code=404, detail=_NO_JOB)
    except remote_login.RemoteLoginConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return job.public()
