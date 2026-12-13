from __future__ import annotations

import asyncio
import json
import time
import uuid
import weakref
from collections import deque
from datetime import datetime

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

import platforms
import push_decide as pd
import push_native
import push_send
from db.engine import get_session
from db.models import PushSent, PushSubscription

router = APIRouter(prefix="/push", tags=["push"])

MAX_PER_PRINCIPAL = 10
RATE_PUT = 20
RATE_TEST = 5
MAX_TESTS_IN_FLIGHT = 16
SIGNED_OUT_S = 600
TYPE_KEYS = frozenset({"message", "purchases", "tip", "subscribed", "commented", "mentioned", "favorited"})
_puts: dict[tuple[str, str], deque] = {}
_test_requests: dict[tuple[str, str], deque] = {}
_tests_in_flight: set[tuple[str, str]] = set()
_endpoint_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_signed_out: dict[tuple[str, str, int], float] = {}


def _cookie_principals(request: Request) -> list[tuple[str, str, int]]:
    import auth
    import chatters
    out = []
    for kind, name, parse in (("user", auth.COOKIE_NAME, auth.parse_cookie_issued),
                              ("chatter", chatters.COOKIE_NAME, chatters.parse_cookie_issued)):
        raw = request.cookies.get(name)
        parsed = parse(raw) if raw else None
        if parsed:
            out.append((kind, parsed[0], int(parsed[1])))
    return out


def _principal(request: Request) -> tuple[str, str, int]:
    import auth
    import chatters
    if auth.get_impersonation() is not None:
        raise HTTPException(status_code=403, detail="push is off while impersonating")
    actor = chatters.current_actor()
    if actor is None:
        raise HTTPException(status_code=401, detail="sign in required")
    for kind, pid, issued in _cookie_principals(request):
        if kind == actor.kind and pid == actor.id:
            return kind, pid, issued
    raise HTTPException(status_code=401, detail="sign in required")


def _rate(kind: str, pid: str, requests: dict[tuple[str, str], deque] = _puts,
          limit: int = RATE_PUT, detail: str = "too many subscription updates") -> None:
    now = time.monotonic()
    q = requests.setdefault((kind, pid), deque())
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(status_code=429, detail=detail)
    q.append(now)
    if len(requests) > 10_000:
        requests.clear()


def _live() -> None:
    if push_send.disabled():
        raise HTTPException(status_code=503, detail={"reason": push_send.disabled()})


def _key_ok(s: str, n: int) -> bool:
    try:
        return len(push_send.b64d(s)) == n
    except (ValueError, TypeError):
        return False


async def _ensure_started() -> None:
    import boot_defer
    if push_send._inbox is None and boot_defer.is_pending():
        await push_send.start()


@router.get("/key")
async def get_key(request: Request) -> dict:
    _principal(request)
    await _ensure_started()
    native = push_native.status()
    why = push_send.disabled()
    if why is None:
        return {"key": push_send.public_key(), "native": native}
    if not any(native.values()):
        raise HTTPException(status_code=503, detail={"reason": why})
    return {"key": None, "native": native, "reason": why}


class _Keys(BaseModel):
    p256dh: str = Field(..., min_length=1, max_length=pd.KEY_MAX)
    auth: str = Field(..., min_length=1, max_length=pd.KEY_MAX)


class _SubBody(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=pd.ENDPOINT_MAX)
    keys: _Keys
    types: list[str] = Field(default_factory=list, max_length=32)
    platforms: dict[str, bool] = Field(default_factory=dict)


@router.put("/subscription")
async def put_subscription(request: Request, body: _SubBody = Body(...)) -> dict:
    kind, pid, issued = _principal(request)
    await _ensure_started()
    _live()
    if not pd.endpoint_allowed(body.endpoint, push_send.HOSTS):
        raise HTTPException(status_code=400, detail="push endpoint not allowed")
    if not (_key_ok(body.keys.p256dh, 65) and _key_ok(body.keys.auth, 16)):
        raise HTTPException(status_code=400, detail="bad subscription keys")
    _rate(kind, pid)
    return {"id": await _save(kind, pid, issued, body.endpoint, body.keys.p256dh, body.keys.auth, body.types,
                              body.platforms)}


class _NativeBody(BaseModel):
    provider: str = ""
    topic: str = ""
    token: str = ""
    types: list[str] = Field(default_factory=list)
    platforms: dict[str, bool] = Field(default_factory=dict)


@router.put("/native")
async def put_native(request: Request, body: _NativeBody = Body(...)) -> dict:
    kind, pid, issued = _principal(request)
    if len(body.types) > 32:
        raise HTTPException(status_code=422, detail="at most 32 types")
    if body.provider not in push_native.PROVIDERS:
        raise HTTPException(status_code=400, detail="unknown push provider")
    if not push_native.enabled(body.provider):
        raise HTTPException(status_code=400, detail=f"{body.provider} push is not configured on this relay")
    if body.topic not in push_native.TOPICS:
        raise HTTPException(status_code=400, detail="push topic not allowed")
    token = push_native.clean_token(body.provider, body.token)
    if token is None:
        raise HTTPException(status_code=400, detail="bad device token")
    endpoint = push_native.endpoint(body.provider, body.topic, token)
    if len(endpoint) > pd.ENDPOINT_MAX:
        raise HTTPException(status_code=400, detail="push endpoint too long")
    _rate(kind, pid)
    return {"id": await _save(kind, pid, issued, endpoint, "", "", body.types, body.platforms)}


async def _save(kind: str, pid: str, issued: int, endpoint: str, p256dh: str, auth: str, types: list[str],
                platforms: dict[str, bool]) -> str:
    args = (kind, pid, issued, endpoint, p256dh, auth, types, platforms)
    principal = (kind, pid, issued)
    native = push_native.parse(endpoint)
    lock = f"native:fcm::{native[2]}" if native is not None and native[0] == "fcm" else endpoint
    async with _endpoint_locks.setdefault(lock, asyncio.Lock()):
        if native is not None and principal in _signed_out:
            raise HTTPException(status_code=401, detail="signed out meanwhile")
        try:
            sub, evicted, previous = await _store(*args)
        except (IntegrityError, StaleDataError):
            sub, evicted, previous = await _store(*args)
        for sid in evicted:
            push_send.forget(sid)
        if principal in _signed_out:
            await _remove_binding(sub.id, principal, previous)
            raise HTTPException(status_code=401, detail="signed out meanwhile")
        push_send.upsert(sub)
    return sub.id


async def _remove_binding(sid: str, principal: tuple[str, str, int],
                          previous: PushSubscription | None = None) -> None:
    kind, pid, issued = principal
    prior = (previous.principal_kind, previous.principal_id, previous.issued_ms) if previous is not None else None
    async with get_session() as s:
        await s.execute(delete(PushSubscription).where(
            PushSubscription.id == sid, PushSubscription.principal_kind == kind,
            PushSubscription.principal_id == pid, PushSubscription.issued_ms == issued))
        if previous is not None and prior not in _signed_out:
            s.add(previous)
    if previous is not None and prior is not None:
        if prior in _signed_out:
            await _remove_binding(sid, prior)
        else:
            push_send.upsert(push_send.sub_from_row(previous))
    else:
        push_send.forget(sid)


async def _store(kind: str, pid: str, issued: int, endpoint: str, p256dh: str, auth: str, types: list[str],
                 prefs: dict[str, bool]) -> tuple[push_send.Sub, list[str], PushSubscription | None]:
    types_json = json.dumps(sorted(set(types) & TYPE_KEYS))
    prefs_json = json.dumps({k: bool(v) for k, v in prefs.items() if k in platforms.KEYS})
    now = datetime.utcnow()
    native = push_native.parse(endpoint) is not None
    previous = None
    async with get_session() as s:
        row = (await s.execute(select(PushSubscription).where(
            PushSubscription.endpoint == endpoint))).scalar_one_or_none()
        if row is None:
            row = PushSubscription(id=uuid.uuid4().hex, endpoint=endpoint, created_at=now)
            s.add(row)
        elif (row.principal_kind, row.principal_id) != (kind, pid):
            if (row.p256dh, row.auth) != (p256dh, auth):
                raise HTTPException(status_code=409, detail="endpoint bound to another session")
            if native:
                previous = PushSubscription(**{c.key: getattr(row, c.key) for c in PushSubscription.__table__.columns})
            await s.execute(delete(PushSent).where(PushSent.sub_id == row.id))
        row.p256dh, row.auth = p256dh, auth
        row.principal_kind, row.principal_id, row.issued_ms = kind, pid, issued
        row.types, row.platforms, row.updated_at = types_json, prefs_json, now
        await s.flush()
        await s.refresh(row)
        moved = await _other_fcm_topics(s, endpoint, row.id)
        if moved:
            await s.execute(delete(PushSubscription).where(PushSubscription.id.in_(moved)))
        mine = (await s.execute(select(PushSubscription).where(
            PushSubscription.principal_kind == kind, PushSubscription.principal_id == pid,
        ).order_by(PushSubscription.updated_at.desc(), PushSubscription.created_at.desc()))).scalars().all()
        evicted = [r.id for r in mine[MAX_PER_PRINCIPAL:] if r.id != row.id]
        if evicted:
            await s.execute(delete(PushSubscription).where(PushSubscription.id.in_(evicted)))
        if native and (kind, pid, issued) in _signed_out:
            raise HTTPException(status_code=401, detail="signed out meanwhile")
        return push_send.sub_from_row(row), moved + evicted, previous


async def _other_fcm_topics(s, endpoint: str, keep: str) -> list[str]:
    native = push_native.parse(endpoint)
    if native is None or native[0] != "fcm":
        return []
    rows = (await s.execute(select(PushSubscription.id, PushSubscription.endpoint).where(
        PushSubscription.endpoint.startswith("native:fcm:", autoescape=True),
        PushSubscription.endpoint.endswith(f":{native[2]}", autoescape=True),
        PushSubscription.id != keep))).all()
    return [r.id for r in rows if (push_native.parse(r.endpoint) or ("", "", ""))[2] == native[2]]


class _DelBody(BaseModel):
    endpoint: str | None = Field(None, min_length=1, max_length=pd.ENDPOINT_MAX)
    id: str | None = Field(None, min_length=1, max_length=64)


@router.delete("/subscription")
async def delete_subscription(request: Request, body: _DelBody = Body(...)) -> dict:
    kind, pid, _ = _principal(request)
    if body.id is not None and body.endpoint is None:
        match = PushSubscription.id == body.id
        match &= PushSubscription.endpoint.startswith("native:")
    elif body.endpoint is not None and body.id is None:
        match = PushSubscription.endpoint == body.endpoint
    else:
        raise HTTPException(status_code=422, detail="provide exactly one of id or endpoint")
    async with get_session() as s:
        ids = (await s.execute(delete(PushSubscription).where(
            match, PushSubscription.principal_kind == kind,
            PushSubscription.principal_id == pid).returning(PushSubscription.id))).scalars().all()
    for sid in ids:
        push_send.forget(sid)
    return {"deleted": len(ids)}


class _TestBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    delay_s: float = Field(0, ge=0, le=15)


async def _unloaded_web_row(sub_id: str, kind: str, pid: str) -> bool:
    async with get_session() as s:
        ep = (await s.execute(select(PushSubscription.endpoint).where(
            PushSubscription.id == sub_id, PushSubscription.principal_kind == kind,
            PushSubscription.principal_id == pid))).scalar_one_or_none()
    return ep is not None and push_native.parse(ep) is None


@router.post("/test")
async def post_test(request: Request, body: _TestBody = Body(...)) -> dict:
    kind, pid, _ = _principal(request)
    sub = push_send.owned(body.id, kind, pid)
    if sub is None:
        if await _unloaded_web_row(body.id, kind, pid):
            _live()
        raise HTTPException(status_code=404, detail="no such subscription")
    if sub.provider is None:
        _live()
        return await push_send.send_test(body.id, body.delay_s, kind, pid)
    principal = (kind, pid)
    if principal in _tests_in_flight or len(_tests_in_flight) >= MAX_TESTS_IN_FLIGHT:
        raise HTTPException(status_code=429, detail="too many test pushes in flight")
    _rate(kind, pid, _test_requests, RATE_TEST, "too many test pushes")
    _tests_in_flight.add(principal)
    try:
        return await push_send.send_test(body.id, body.delay_s, kind, pid)
    finally:
        _tests_in_flight.remove(principal)


async def forget_cookies(request: Request) -> int:
    n = 0
    try:
        now = time.monotonic()
        for k, t in list(_signed_out.items()):
            if now - t > SIGNED_OUT_S:
                del _signed_out[k]
        for kind, pid, issued in _cookie_principals(request):
            _signed_out[(kind, pid, issued)] = now
            async with get_session() as s:
                ids = (await s.execute(delete(PushSubscription).where(
                    PushSubscription.principal_kind == kind, PushSubscription.principal_id == pid,
                    PushSubscription.issued_ms == issued).returning(PushSubscription.id))).scalars().all()
            for sid in ids:
                push_send.forget(sid)
            n += len(ids)
    except Exception:
        import logging
        logging.getLogger("of-relay.push").exception("push forget on logout failed")
    return n
