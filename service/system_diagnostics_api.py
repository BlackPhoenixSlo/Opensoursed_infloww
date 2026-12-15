from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import time
from hashlib import sha256
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

import actor_token
import auth
import cell_mode
import chatters
import client_addr
import secrets_store
import session_stamps
import signed_cookie
import throughput
from capped_body import capped_body
from diag_api import read_error_groups
from token_bucket import Buckets, bucket_key

router = APIRouter()
log = logging.getLogger("of-relay.system_diagnostics_api")

PATH = "/auth/system-diagnostics"
CELL_PATH = "/fleet/system-diagnostics"
COOKIE = "oi_system_diagnostics"
TTL_S = 15 * 60
_attempts = Buckets(10_000)


def _session(request: Request) -> str:
    if cell_mode.role() == "data":
        raise HTTPException(404)
    if auth.get_request_token() is not None or auth.get_impersonation() is not None:
        raise HTTPException(401, "Sign in to open system diagnostics.")
    user = auth.get_request_user()
    if user is None:
        if chatters.get_request_chatter() is not None:
            raise HTTPException(403, "Owner account required for system diagnostics.")
        raise HTTPException(401, "Sign in to open system diagnostics.")
    cookie = request.cookies.get(auth.COOKIE_NAME)
    if not cookie:
        raise HTTPException(401, "Sign in to open system diagnostics.")
    return sha256(f"user:{user.id}:{cookie}".encode()).hexdigest()


def _password() -> bytes:
    try:
        password = auth._configured_admin_password()
    except secrets_store.SecretsStoreReadError:
        raise HTTPException(503, "The deployment admin password is unavailable.") from None
    if not password:
        raise HTTPException(503, "The deployment admin password is unavailable.")
    return password.encode()


def _key(password: bytes) -> bytes:
    return hmac.digest(session_stamps.SESSION_SECRET, b"system-diagnostics:" + password, "sha256")


@router.post("/auth/system-diagnostics")
async def unlock_diagnostics(request: Request, response: Response) -> dict:
    session = _session(request)
    raw = await capped_body(request, 4096)
    try:
        body = json.loads(raw or b"null")
    except (ValueError, RecursionError):
        body = None
    supplied = body.get("password") if isinstance(body, dict) else None
    if not isinstance(supplied, str) or not 1 <= len(supplied) <= 512:
        raise HTTPException(400, "Enter the admin password.")
    now = time.monotonic()
    ip = bucket_key(client_addr.client_address(request))
    for key, capacity, refill in ((ip, 5, 60), (None, 30, 20)):
        if (wait := _attempts.take(key, capacity, refill, now)) is not None:
            raise HTTPException(429, "Too many password attempts. Try again shortly.",
                                headers={"Retry-After": str(wait)})
    password = _password()
    if not hmac.compare_digest(supplied.encode(errors="surrogatepass"), password):
        raise HTTPException(403, "Incorrect admin password.")
    token = signed_cookie.make(_key(password), session, str(int(time.time()) + TTL_S))
    response.set_cookie(COOKIE, token, max_age=TTL_S, path=PATH, httponly=True,
                        secure=auth.cookie_secure(), samesite="strict")
    return {"ok": True}


async def _snapshot(hours: int) -> dict:
    stats, errors = await asyncio.gather(throughput.view(hours), read_error_groups())
    return {"throughput": stats, "errors": errors}


def _audience(cell: str, epoch: str) -> str:
    return f"system-diagnostics:{cell}:{epoch}"


@router.get("/fleet/system-diagnostics")
async def cell_diagnostics(request: Request, hours: Literal["1", "24"] = "1") -> dict:
    if cell_mode.role() != "data":
        raise HTTPException(404)
    audience = _audience(os.environ["OI_CELL_ID"], os.environ["OI_EPOCH"])
    if not actor_token.call_ok(request.headers.get("authorization"), audience):
        raise HTTPException(403)
    return await _snapshot(int(hours))


async def _read_cell(client: httpx.AsyncClient, cell: str, target: dict, hours: int) -> dict | None:
    try:
        relay = target["relay"]
        base = relay if "://" in relay else f"http://{relay}"
        epoch = str(target["epoch"])
        token = actor_token.mint_call(_audience(cell, epoch))
        response = await client.get(base.rstrip("/") + CELL_PATH, params={"hours": hours}, headers={
            "Authorization": f"Bearer {token}", "X-Cell-Expect": f"{cell}.{epoch}",
        })
        response.raise_for_status()
        return {**response.json(), "cell": cell}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, RuntimeError) as exc:
        log.info("System diagnostics unavailable on %s (%s)", cell, type(exc).__name__)
        return None


@router.get("/auth/system-diagnostics")
async def diagnostics(request: Request, hours: Literal["1", "24"] = "1") -> dict:
    session = _session(request)
    token = request.cookies.get(COOKIE, "")
    fields = signed_cookie.parse(_key(_password()), token, 2) if token.isascii() else None
    if fields is None or fields[0] != session or not fields[1].isdigit() or int(fields[1]) <= time.time():
        raise HTTPException(403, "Enter the admin password to open system diagnostics.")
    window = int(hours)
    if not cell_mode.is_control():
        return {"parts": [{"cell": None, **await _snapshot(window)}], "missing": []}
    try:
        targets = cell_mode.read_placement()["cells"]
        data_cells = [(cell, target) for cell, target in sorted(targets.items()) if target["role"] == "data"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, "Cell placement is unavailable.") from None
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        local, *remote = await asyncio.gather(
            _snapshot(window), *(_read_cell(client, cell, target, window) for cell, target in data_cells)
        )
    return {
        "parts": [{"cell": os.environ.get("OI_CELL_ID"), **local}, *[part for part in remote if part is not None]],
        "missing": [cell for (cell, _), part in zip(data_cells, remote) if part is None],
    }
