from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from urllib.parse import urlencode

import anyio
import requests
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, StrictStr
from sqlalchemy import select

import accounts as account_registry
import auth
import cell_mode
import creator_reservations
import fanvue_backend
from db.engine import get_session
from db.models import UserAccount
from audit_log import credential_write
from fanvue_client import AUTHORIZE_URL, SCOPES, SYSTEM_SCOPES, FanvueAPIError, expires_in, token_post, token_shaped
from platform_metadata import FANVUE as _FANVUE
from relay_host import post_bootstrap_hooks
from toolbox_decide import public_base

log = logging.getLogger("of-relay.fanvue.link")

router = APIRouter(dependencies=[Depends(credential_write)])

CALLBACK_PATH = "/admin/fanvue/oauth/callback"
LINK_TTL_S = 600.0
RETURN_PATH = "/creators"
TOKEN_TIMEOUT_S = 30
NOT_CONFIGURED = "not_configured"

clock = time.monotonic

_lock = threading.Lock()
_creator_locks: dict[str, threading.Lock] = {}


@dataclass
class _Link:
    link_id: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    redirect_uri: str
    principal: str | None
    expected: str | None
    at: float
    fence: object = fanvue_backend.ANY_FENCE
    result: dict[str, str] = field(default_factory=lambda: {"state": "pending"})


_by_state: dict[str, _Link] = {}
_by_id: dict[str, _Link] = {}


class _StartBody(BaseModel):
    expected_account_id: StrictStr | None = None


def anonymous_surface(method: str, path: str) -> bool:
    return method == "GET" and path == CALLBACK_PATH


def _principal() -> str | None:
    u = auth.get_request_user()
    return f"user:{u.id}" if u is not None else None


async def _agency_sees(user_id: str, is_admin: bool, account_id: str) -> bool:
    async with get_session() as s:
        return account_id in await auth.account_ids_for(s, user_id, is_admin)


def _creator_lock(account_id: str) -> threading.Lock:
    with _lock:
        return _creator_locks.setdefault(account_id, threading.Lock())


async def _held(user_id: str, is_admin: bool, account_id: str) -> tuple[bool, bool]:
    async with get_session() as s:
        if account_id in await auth.account_ids_for(s, user_id, is_admin):
            return True, True
        row = await s.scalar(select(UserAccount.user_id).where(UserAccount.account_id == account_id).limit(1))
    return False, row is not None


def _ownership(link: _Link, account_id: str) -> None:
    if (u := auth.get_request_user()) is None:
        if auth.allow_anonymous_account_access():
            return
        raise _Refused("sign_in_required", 401)
    mine, linked = anyio.from_thread.run(_held, u.id, u.is_admin, account_id)
    if mine:
        return
    if link.expected is not None:
        raise _Refused("not_your_creator", 403)
    if linked:
        raise _Refused("creator_taken", 409)
    if fanvue_backend.session_path(account_id).exists():
        raise _Refused("creator_unowned", 409)


def _after_save(link: _Link, account_id: str) -> str | None:
    try:
        post_bootstrap_hooks(account_id)
    except Exception:  # noqa: BLE001
        log.exception("fanvue link %s saved, post-link hooks failed", link.link_id)
        return "post_link_hooks_failed"
    if (u := auth.get_request_user()) is None:
        return None
    try:
        if anyio.from_thread.run(_agency_sees, u.id, u.is_admin, account_id):
            return None
        log.warning("fanvue link %s saved, but the starting agency cannot see %s", link.link_id, account_id)
    except Exception:  # noqa: BLE001
        log.exception("fanvue link %s saved, agency read-back failed", link.link_id)
    return "agency_link_missing"


def _allowed_redirects() -> set[str]:
    raw = os.environ.get("FANVUE_REDIRECT_URIS", "")
    return {u.strip().rstrip("/") for u in raw.replace(",", " ").split() if u.strip()}


def _redirect_uri(request: Request) -> str:
    h = request.headers
    base = (public_base(h.get("x-forwarded-host") or h.get("host"), h.get("x-forwarded-proto") or request.url.scheme)
            or public_base(None, None, os.environ.get("APP_PUBLIC_URL")))
    if base is None:
        raise HTTPException(status_code=503, detail={
            "error": "no_public_host", "message": "No request host resolves: set APP_PUBLIC_URL"})
    uri = base + CALLBACK_PATH
    if uri not in _allowed_redirects():
        raise HTTPException(status_code=400, detail={
            "error": "redirect_not_allowed", "redirect_uri": uri,
            "message": "Open the app on a host listed in FANVUE_REDIRECT_URIS (the Fanvue app's redirect URIs)"})
    return uri


def _purge(now: float) -> None:
    for state, link in list(_by_state.items()):
        if now - link.at > LINK_TTL_S:
            _by_state.pop(state, None)
            _finish(link, error="expired")
    for link_id, link in list(_by_id.items()):
        if now - link.at > 2 * LINK_TTL_S:
            _by_id.pop(link_id, None)


def _finish(link: _Link, *, account_id: str | None = None, error: str | None = None,
            warning: str | None = None, status: int | None = None) -> None:
    out = {"state": "error", "error": error} if error else {"state": "linked", "account_id": account_id}
    if warning:
        out["warning"] = warning
    if status:
        out["status"] = status
    link.result = out


def _expected_fence(account_id: str | None) -> object:
    if account_id is None:
        return fanvue_backend.ANY_FENCE
    try:
        return fanvue_backend.grant_fence(account_id)
    except account_registry.NotAnAccountId:
        return fanvue_backend.ANY_FENCE


def _cell_prefix() -> str:
    return os.environ["OI_CELL_ID"] + "." if os.environ.get("OI_CELL_MAP") or os.environ.get("OI_LEGACY_CELL") else ""


def _placed_here(account_id: str | None) -> bool:
    if os.environ.get("OI_LEGACY_CELL"):
        return account_id is not None and cell_mode.live_legacy_owner(_FANVUE.key, account_id)
    return cell_mode.live_owner(_FANVUE.key, account_id) if account_id is not None else cell_mode.live_intake()


@router.post("/admin/fanvue/link/start")
def fanvue_link_start(request: Request, body: _StartBody = Body(default_factory=_StartBody)) -> dict[str, Any]:
    keys = fanvue_backend.app_keys()
    if keys is None:
        raise HTTPException(status_code=503, detail={
            "error": "fanvue_app_not_configured", "state": NOT_CONFIGURED,
            "message": "Fanvue app not configured: set its client ID and secret in Setup → Keys"})
    expected = body.expected_account_id
    prefix = _cell_prefix()
    if prefix:
        if (named := request.headers.get("x-account-id")) and named != expected:
            raise cell_mode.refusal(400, "account_conflict")
        if not _placed_here(expected):
            raise cell_mode.refusal(409, "not_owner")
    elif cell_mode.front():
        raise cell_mode.refusal(409, "not_owner")
    u = auth.get_request_user()
    if os.environ.get("OI_LEGACY_CELL") and u is None:
        raise HTTPException(status_code=401, detail={"error": "sign_in_required"})
    if expected is not None and u is not None and expected not in u.account_ids:
        raise HTTPException(status_code=403, detail={
            "error": "not_your_creator", "message": "Only the agency that owns this creator can relink it"})
    redirect_uri = _redirect_uri(request)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    link = _Link(link_id=prefix + secrets.token_urlsafe(16), state=prefix + secrets.token_urlsafe(32), verifier=verifier,
                 redirect_uri=redirect_uri, principal=_principal(), expected=expected, at=clock(),
                 fence=_expected_fence(expected))
    with _lock:
        _purge(link.at)
        _by_state[link.state] = link
        _by_id[link.link_id] = link
    query = {"response_type": "code", "client_id": keys[0], "redirect_uri": redirect_uri, "scope": " ".join(SCOPES),
             "state": link.state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return {"link_id": link.link_id, "authorize_url": f"{AUTHORIZE_URL}?{urlencode(query)}"}


def _back(link: _Link | None, error: str | None = None) -> RedirectResponse:
    to = f"{RETURN_PATH}?{urlencode({'fanvue_link': link.link_id} if link else {'fanvue_link_error': error})}"
    return RedirectResponse(to, status_code=303, headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


def _exchange(link: _Link, code: str, keys: tuple[str, str]) -> dict[str, Any]:
    try:
        reply = token_post(fanvue_backend.http(), keys, {
            "grant_type": "authorization_code", "code": code, "code_verifier": link.verifier,
            "redirect_uri": link.redirect_uri}, TOKEN_TIMEOUT_S)
    except requests.RequestException as e:
        raise _Refused("fanvue_unreachable") from e
    tokens = reply.body
    if reply.status != 200 or tokens is None:
        raise _Refused(f"token_exchange:{reply.code or reply.status}")
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise _Refused("no_refresh_token")
    if not token_shaped(tokens["access_token"]) or not token_shaped(tokens["refresh_token"]):
        raise _Refused("malformed_token")
    if expires_in(tokens) is None:
        raise _Refused("no_expiry")
    if not set(SCOPES).difference(SYSTEM_SCOPES) <= set(str(tokens.get("scope") or "").split()):
        raise _Refused("missing_scope")
    return tokens


class _Refused(Exception):
    def __init__(self, reason: str, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason, self.status = reason, status


def _complete(link: _Link, code: str) -> tuple[str, str | None]:
    in_cells = bool(_cell_prefix())
    if in_cells and not _placed_here(link.expected):
        raise _Refused("not_owner", 409)
    if os.environ.get("OI_LEGACY_CELL"):
        u = auth.get_request_user()
        if u is None or link.expected not in u.account_ids:
            raise _Refused("not_your_creator", 403)
    keys = fanvue_backend.app_keys()
    if keys is None:
        raise _Refused(NOT_CONFIGURED)
    tokens = _exchange(link, code, keys)
    try:
        me = fanvue_backend.prove(tokens, keys[0])
    except fanvue_backend.NotACreator as e:
        raise _Refused("not_a_creator", 400) from e
    except (FanvueAPIError, ValueError) as e:
        raise _Refused("prove_failed") from e
    if link.expected is not None and me["uuid"] != link.expected:
        raise _Refused("account_mismatch")
    account_id = me["uuid"]
    with _creator_lock(account_id), cell_mode.track_writes():
        _ownership(link, account_id)
        if os.environ.get("OI_CELL_MAP") and cell_mode.role() == "data":
            _check_grant_placement(link, account_id)
            try:
                creator_reservations.admit(account_id, _FANVUE.key)
            except HTTPException as e:
                raise _Refused(e.detail["error"], e.status_code) from e
            except account_registry.PlatformCollision as e:
                raise _Refused("platform_collision", 409) from e
        check_owner = partial(_check_grant_placement, link, account_id) if in_cells else None
        try:
            fanvue_backend.save(tokens, me, client_id=keys[0], expect=link.fence, check_owner=check_owner)
        except fanvue_backend.RelinkRaced as e:
            raise _Refused("relink_raced") from e
        return account_id, _after_save(link, account_id)


def _check_grant_placement(link: _Link, account_id: str) -> None:
    if clock() - link.at > LINK_TTL_S:
        raise _Refused("expired")
    if not _placed_here(link.expected) or not _placed_here(account_id):
        raise _Refused("not_owner", 409)
    if cell_mode.writes_paused():
        raise _Refused("cell_held", 409)


@router.get(CALLBACK_PATH, include_in_schema=False)
def fanvue_oauth_callback(state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    prefix = _cell_prefix()
    if (cell_mode.front() and not prefix) or not state.startswith(prefix):
        return _back(None, "expired")
    with _lock:
        _purge(clock())
        link = _by_state.pop(state, None) if state else None
    if link is None:
        return _back(None, "expired")
    principal = _principal()
    if principal is None and link.principal is not None:
        _finish(link, error="session_expired")
        return _back(None, "session_expired")
    if link.principal != principal:
        _finish(link, error="principal_mismatch")
        return _back(None, "principal_mismatch")
    if error or not code:
        _finish(link, error=f"consent:{fanvue_backend.safe_code(error) or 'no_code'}")
        return _back(link)
    try:
        account_id, warning = _complete(link, code)
    except _Refused as e:
        _finish(link, error=e.reason, status=e.status)
        return _back(link)
    except Exception:  # noqa: BLE001
        log.exception("fanvue link %s failed to save", link.link_id)
        _finish(link, error="save_failed")
        return _back(link)
    _finish(link, account_id=account_id, warning=warning)
    return _back(link)


@router.get("/admin/fanvue/link/{link_id}")
def fanvue_link_status(link_id: str) -> dict[str, Any]:
    with _lock:
        _purge(clock())
        link = _by_id.get(link_id)
    prefix = _cell_prefix()
    if link is None or not link_id.startswith(prefix) or (cell_mode.front() and not prefix):
        raise HTTPException(status_code=404, detail="no such Fanvue link (expired?)")
    if link.principal != _principal():
        raise HTTPException(status_code=403, detail="not your Fanvue link")
    return dict(link.result)

