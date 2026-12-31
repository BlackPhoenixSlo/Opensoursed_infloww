from __future__ import annotations

import hmac
import json
import logging
import os

import secrets_store
from dotenv import dotenv_values
import re
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("of-relay.auth")

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

import cell_mode
import commit_cache
import events
import login_sessions
import login_throttle
import owner_tokens
from boot_defer import PROBE_PATHS
import token_auth
from account_security import TwoFactorChallenge, password_sign_in
from agency_scope import account_ids_json, agency_account_ids
from db.engine import get_session
from db.of_writer import immediate_session
import session_stamps
import signed_cookie
import split_inbox
from session_stamps import now_ms, session_verdict
from db.models import (
    Account,
    LeftCreator,
    MassMessageFunnel,
    MassRun,
    User,
    UserAccount,
)



COOKIE_NAME = "chatterly_session"
COOKIE_MAX_AGE_SECONDS = 30 * 24 * 3600
SESSION_INACTIVITY_SECONDS = 30 * 24 * 3600
LAST_SEEN_TOUCH_S = 300

# Short-lived so a forgotten "view as" session can't persist; 1h is plenty for a support call.
IMPERSONATE_COOKIE_NAME = "chatterly_impersonate"
IMPERSONATE_TTL_SECONDS = 60 * 60

_ACTOR = None
if os.environ.get("OI_CELL_MAP") or os.environ.get("OI_LEGACY_CELL"):
    import actor_token as _ACTOR

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
RESERVED_USERNAMES = frozenset({"admin", "root", "system", "chatterly", "founder"})


_request_user: ContextVar["AuthedUser | None"] = ContextVar(
    "chatterly_request_user", default=None
)


class AuthedUser:

    __slots__ = ("id", "username", "account_ids", "is_admin", "created_at")

    def __init__(
        self, id_: str, username: str, account_ids: frozenset[str],
        is_admin: bool = False, created_at: datetime | None = None,
    ):
        self.id = id_
        self.username = username
        self.account_ids = cell_mode.clamp(account_ids)
        self.is_admin = is_admin
        self.created_at = created_at


_request_token: ContextVar["tuple[int, str, str] | None"] = ContextVar(
    "chatterly_request_token", default=None
)


def get_request_token() -> "tuple[int, str, str] | None":
    return _request_token.get()


def request_via() -> str | None:
    tok = _request_token.get()
    return f"token {tok[1]}" if tok else None


def get_request_user() -> AuthedUser | None:
    return _request_user.get()


def require_user(*, detail: str) -> AuthedUser:
    user = _request_user.get()
    if user is None:
        raise HTTPException(status_code=401, detail=detail)
    return user



class Impersonation:
    __slots__ = ("real_user_id", "real_username",
                 "impersonated_user_id", "impersonated_username")

    def __init__(
        self,
        real_user_id: str, real_username: str,
        impersonated_user_id: str, impersonated_username: str,
    ):
        self.real_user_id = real_user_id
        self.real_username = real_username
        self.impersonated_user_id = impersonated_user_id
        self.impersonated_username = impersonated_username


_impersonation: ContextVar["Impersonation | None"] = ContextVar(
    "chatterly_impersonation", default=None,
)


def get_impersonation() -> "Impersonation | None":
    return _impersonation.get()


def _actor_account_ids() -> frozenset[str] | None:
    user = _request_user.get()
    if user is not None:
        return user.account_ids
    try:
        from chatters import get_request_chatter
    except ImportError:
        return None
    chatter = get_request_chatter()
    if chatter is not None:
        return chatter.account_ids
    return None


async def assert_employee_filter_owned(employee_id: int | None) -> None:
    if employee_id is None:
        return
    from db.engine import get_session
    from db.models import Employee
    async with get_session() as s:
        row = await s.get(Employee, employee_id)
    if row is None:
        raise HTTPException(status_code=403, detail="not your employee")
    user = _request_user.get()
    if user is not None:
        if user.is_admin:
            return
        if row.user_id != user.id:
            raise HTTPException(status_code=403, detail="not your employee")
        return
    try:
        from chatters import get_request_chatter
    except ImportError:
        return
    chatter = get_request_chatter()
    if chatter is not None:
        if row.user_id in chatter.owner_user_ids:
            return
        if row.chatter_id == chatter.id:
            return
        raise HTTPException(status_code=403, detail="not your employee")


def allow_anonymous_account_access() -> bool:
    # Escape hatch: a lockout from the fail-closed gate is a one-line revert plus restart, never a redeploy.
    return os.environ.get("ALLOW_ANONYMOUS_ADMIN", "0").strip().lower() \
        in ("1", "true", "yes", "on")


def require_actor_account_ids() -> frozenset[str] | None:
    ids = _actor_account_ids()
    if ids is None and not allow_anonymous_account_access():
        raise HTTPException(status_code=401, detail="sign in required")
    return ids


def assert_account_owned(account_id: str | None) -> None:
    # Fail closed: abstaining for anonymous callers once let unauthenticated requests through every account gate.
    if not account_id:
        return
    ids = require_actor_account_ids()
    if ids is None:
        return
    if account_id not in ids:
        raise HTTPException(status_code=403, detail="not your account")


def clamp_account_filter(account_id: str | None) -> list[str] | None:
    ids = _actor_account_ids()
    if account_id:
        if ids is not None and account_id not in ids:
            raise HTTPException(status_code=403, detail="not your account")
        return [account_id]
    ids = cell_mode.read_scope(ids)
    if ids is None:
        return None
    return list(ids)


def split_account_ids(*raw: str | None) -> list[str]:
    return list(dict.fromkeys(a.strip() for one in raw for a in (one or "").split(",") if a.strip()))



def _make_cookie(user_id: str, issued_ms: int | None = None) -> str:
    return signed_cookie.make(session_stamps.SESSION_SECRET, user_id, str(now_ms() if issued_ms is None else issued_ms))


def _parse_cookie(value: str) -> str | None:
    parsed = parse_cookie_issued(value)
    return parsed[0] if parsed else None


def parse_cookie_issued(value: str) -> tuple[str, int] | None:
    """`(user_id, issued_ms)` if the cookie's HMAC verifies, else None."""
    return signed_cookie.parse_issued(session_stamps.SESSION_SECRET, value)


def _make_impersonate_cookie(impersonated_user_id: str, founder_user_id: str) -> str:
    # Bound to the founder id: a leaked impersonate cookie alone is useless.
    issued = str(int(datetime.utcnow().timestamp()))
    return signed_cookie.make(
        session_stamps.SESSION_SECRET, impersonated_user_id, founder_user_id, issued,
    )


def _parse_impersonate_cookie(value: str) -> tuple[str, str, int] | None:
    fields = signed_cookie.parse(session_stamps.SESSION_SECRET, value, 3)
    if fields is None:
        return None
    imp, founder, issued = fields
    try:
        issued_int = int(issued)
    except ValueError:
        return None
    return imp, founder, issued_int



def _normalize_username(raw: str) -> str:
    return (raw or "").strip().lower()


def _validate_username(username: str) -> None:
    if not USERNAME_RE.fullmatch(username):
        raise HTTPException(
            status_code=400,
            detail="username must be 3-32 chars, lowercase a-z 0-9 . _ -",
        )
    if username in RESERVED_USERNAMES:
        raise HTTPException(status_code=400, detail=f"username {username!r} is reserved")


def _validate_password(password: str) -> None:
    if not password or len(password) < 6:
        raise HTTPException(status_code=400, detail="password must be at least 6 chars")
    if len(password) > 256:
        raise HTTPException(status_code=400, detail="password too long")


def cookie_secure() -> bool:
    return os.environ.get("SESSION_COOKIE_SECURE", "").lower() in {"1", "true", "yes"}


async def _set_session_cookie(request: Request, response: Response, user_id: str) -> None:
    issued = now_ms()
    response.set_cookie(
        COOKIE_NAME,
        _make_cookie(user_id, issued),
        max_age=COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
    )
    if _ACTOR is not None:
        _ACTOR.clear(response)
    await login_sessions.signed_in("user", user_id, issued, request)


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, samesite="lax")


def _set_impersonate_cookie(
    response: Response, impersonated_user_id: str, founder_user_id: str,
) -> None:
    response.set_cookie(
        IMPERSONATE_COOKIE_NAME,
        _make_impersonate_cookie(impersonated_user_id, founder_user_id),
        max_age=IMPERSONATE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
    )
    if _ACTOR is not None:
        _ACTOR.clear(response)


def _clear_impersonate_cookie(response: Response) -> None:
    response.delete_cookie(IMPERSONATE_COOKIE_NAME, samesite="lax")
    if _ACTOR is not None:
        _ACTOR.clear(response)


def clear_all_principal_cookies(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, samesite="lax")
    response.delete_cookie(IMPERSONATE_COOKIE_NAME, samesite="lax")
    if _ACTOR is not None:
        _ACTOR.clear(response)
    try:
        from chatters import COOKIE_NAME as _CHATTER_COOKIE_NAME
        response.delete_cookie(_CHATTER_COOKIE_NAME, samesite="lax")
    except ImportError:
        pass



router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterBody(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class LoginBody(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class ImpersonatingResp(BaseModel):
    real_user_id: str
    real_username: str


class AuthResp(BaseModel):
    user_id: str
    username: str
    impersonating: ImpersonatingResp | None = None
    is_admin: bool = False
    # When this user registered (UTC). The UI counts the 7-day free trial
    # from it. While impersonating, the impersonated user's.
    created_at: datetime | None = None


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc)


@router.post("/register", response_model=AuthResp)
async def register(request: Request, response: Response, body: RegisterBody = Body(...)) -> AuthResp:
    username = _normalize_username(body.username)
    _validate_username(username)
    _validate_password(body.password)
    login_throttle.take_register(request)

    new_id = uuid.uuid4().hex
    async with get_session() as s:
        s.add(User(
            id=new_id,
            username=username,
            # plaintext per owner decision
            password=body.password,
        ))
        try:
            await s.flush()
        except IntegrityError:
            raise HTTPException(status_code=409, detail="username already taken")
    if cell_mode.is_control():
        from employees import seed_agency_rows
        try:
            await seed_agency_rows(new_id, username)
        except Exception:
            log.exception("Cells: owner %s has no Mirror Employee or role presets until the next start", new_id)

    await _set_session_cookie(request, response, new_id)
    return AuthResp(user_id=new_id, username=username, created_at=_utc(datetime.utcnow()))


@router.post("/login", response_model=AuthResp | TwoFactorChallenge)
async def login(
    request: Request, response: Response, body: LoginBody = Body(...),
) -> AuthResp | TwoFactorChallenge:
    """Owner sign-in, for scripts; the sign-in form uses `POST /auth/sign-in`
    (account_security_api), which also signs employees in. 401 wrong password,
    429 past the sign-in throttle. With 2FA on the answer is a
    `TwoFactorChallenge` and no cookie: the code goes to `POST /auth/2fa/login`."""
    username = _normalize_username(body.username)
    if not username:
        raise HTTPException(status_code=400, detail="username required")
    result = await password_sign_in(request, username, body.password, ("user",))
    if isinstance(result, TwoFactorChallenge):
        return result
    _, row = result
    await _set_session_cookie(request, response, row.id)
    return AuthResp(user_id=row.id, username=row.username, is_admin=bool(row.is_admin),
                    created_at=_utc(row.created_at))


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    import push_api
    await push_api.forget_cookies(request)
    await login_sessions.signed_out(request)
    clear_all_principal_cookies(response)
    return {"ok": True}


@router.get("/me", response_model=AuthResp | None)
async def me() -> AuthResp | None:
    """Who is signed in on this request (or None). Used by the Next app
    shell to decide between rendering the app or redirecting to /login.

    When impersonating, `user_id`/`username` reflect the IMPERSONATED user
    (matches the rest of the app's view) and `impersonating` carries the
    founder's real identity for the banner."""
    u = get_request_user()
    if u is None:
        return None
    imp = get_impersonation()
    created = u.created_at
    if created is None:
        async with get_session() as s:
            created = (await s.execute(
                select(User.created_at).where(User.id == u.id)
            )).scalar_one_or_none()
    return AuthResp(
        user_id=u.id,
        username=u.username,
        is_admin=bool(u.is_admin),
        created_at=_utc(created) if created is not None else None,
        impersonating=ImpersonatingResp(
            real_user_id=imp.real_user_id,
            real_username=imp.real_username,
        ) if imp is not None else None,
    )



async def _master_account_ids(s) -> frozenset[str]:
    # Union registry + user_accounts: each holds accounts the other lacks; registry alone made master weaker than an owner.
    # account_ids(), not list_accounts(): the listing reads a meta.json per account on every master request.
    import accounts as _registry
    rows = (await s.execute(select(UserAccount.account_id).distinct())).all()
    return _registry.account_ids() | frozenset(str(r[0]) for r in rows)


async def account_ids_for(s, user_id: str, is_admin: bool) -> frozenset[str]:
    if is_admin:
        return await _master_account_ids(s)
    return frozenset(await agency_account_ids(s, user_id))


async def _touch_last_seen(user_id: str, now: datetime) -> None:
    # Own session and swallowed: a failed cosmetic stamp must never fail the request (a lock timeout once 500'd real API calls).
    try:
        async with get_session() as s:
            await s.execute(update(User).where(User.id == user_id).values(last_seen_at=now))
    except Exception:
        log.debug("last_seen_at bump skipped (non-fatal)", exc_info=True)


from typing import NamedTuple  # noqa: E402  (used by this region only)


class _OwnerSession(NamedTuple):
    id: str
    username: str
    is_admin: bool
    sessions_valid_after: datetime | None
    actors_valid_after: datetime | None
    last_seen_at: datetime
    created_at: datetime | None
    db_account_ids: frozenset[str]
    device_revoked: bool


def _owner_account_ids(entry: _OwnerSession) -> frozenset[str]:
    if entry.is_admin:
        import accounts as _registry
        return _registry.account_ids() | entry.db_account_ids
    return entry.db_account_ids


OWNER_SESSION_TABLES = ("users", "user_accounts", "login_sessions", "agency_copy_missing_owners")


async def _get_owner_session(user_id: str, issued: int | None = None, copied: bool = False) -> _OwnerSession | None:
    key = ("owner_session", user_id, issued, login_sessions.enabled(), copied)
    return await commit_cache.read(key, lambda: _load_owner_session(user_id, issued, copied),
                                   OWNER_SESSION_TABLES)


async def _load_owner_session(user_id: str, issued: int | None, copied: bool = False) -> _OwnerSession | None:
    import agency_copy
    all_accounts_sq = select(func.json_group_array(UserAccount.account_id)).scalar_subquery()
    on = issued is not None and login_sessions.enabled()
    async with get_session() as s:
        row = (await s.execute(
            select(
                User.id,
                User.username,
                User.is_admin,
                User.sessions_valid_after,
                User.actors_valid_after,
                User.last_seen_at,
                User.created_at,
                case((User.is_admin.is_(True), all_accounts_sq), else_=account_ids_json(User.id)).label("accounts_json"),
                *([login_sessions.revoked_exists("user", User.id, issued).label("device_revoked")]
                  if on else []),
            ).where(User.id == user_id, *([agency_copy.owner_listed(User.id)] if copied else []))
        )).first()
    if row is None:
        return None
    raw_ids = json.loads(row.accounts_json) if row.accounts_json else ()
    return _OwnerSession(
        id=row.id,
        username=row.username,
        is_admin=bool(row.is_admin),
        sessions_valid_after=row.sessions_valid_after,
        actors_valid_after=row.actors_valid_after,
        last_seen_at=row.last_seen_at,
        created_at=row.created_at,
        db_account_ids=frozenset(str(a) for a in raw_ids if a is not None),
        device_revoked=bool(on and row.device_revoked),
    )


class _CookieClears(NamedTuple):
    session: bool = False
    impersonate: bool = False


async def _resolve_session(request: Request) -> _CookieClears:
    cookie = request.cookies.get(COOKIE_NAME)
    parsed = parse_cookie_issued(cookie) if cookie else None
    if not parsed:
        return _CookieClears()
    user_id, issued = parsed
    entry = await _get_owner_session(user_id, issued)
    if entry is None:
        return _CookieClears()
    now = datetime.utcnow()
    verdict = session_verdict(
        issued, entry.sessions_valid_after, entry.last_seen_at, now,
        max_idle_s=SESSION_INACTIVITY_SECONDS, touch_s=LAST_SEEN_TOUCH_S,
        device_revoked=entry.device_revoked,
    )
    if verdict == "expired":
        return _CookieClears(session=True)
    if verdict == "touch":
        await _touch_last_seen(user_id, now)
    await login_sessions.touched("user", user_id, issued, request)
    _request_user.set(AuthedUser(
        entry.id, entry.username, _owner_account_ids(entry), entry.is_admin, entry.created_at,
    ))
    imp_cookie = request.cookies.get(IMPERSONATE_COOKIE_NAME)
    return _CookieClears(impersonate=await _apply_impersonation(imp_cookie, entry, now))


async def _apply_impersonation(imp_cookie: str | None, entry: _OwnerSession, now: datetime) -> bool:
    if not imp_cookie:
        return False
    parsed = _parse_impersonate_cookie(imp_cookie)
    verdict = session_stamps.impersonation_verdict(
        parsed, now, entry.id, ttl=IMPERSONATE_TTL_SECONDS,
    )
    if verdict == "clear" or parsed is None:
        return True
    imp_uid = parsed[0]
    imp_entry = await _get_owner_session(imp_uid)
    if imp_entry is None:
        return True
    _request_user.set(AuthedUser(
        imp_entry.id, imp_entry.username, _owner_account_ids(imp_entry),
        imp_entry.is_admin, imp_entry.created_at,
    ))
    _impersonation.set(Impersonation(
        real_user_id=entry.id,
        real_username=entry.username,
        impersonated_user_id=imp_entry.id,
        impersonated_username=imp_entry.username,
    ))
    return False


async def apply_actor(claims) -> bool:
    copied = not cell_mode.front()
    real = await _get_owner_session(claims.id, copied=copied)
    eff = real if claims.eff_id == claims.id else await _get_owner_session(claims.eff_id, copied=copied)
    if real is None or eff is None or session_stamps.actor_revoked(
            claims.iat_ms, real.sessions_valid_after, real.actors_valid_after):
        return False
    ids = _owner_account_ids(eff)
    _request_user.set(AuthedUser(
        eff.id, eff.username, ids if copied else ids & claims.accounts, eff.is_admin, eff.created_at,
    ))
    if claims.ro:
        _impersonation.set(Impersonation(real.id, real.username, eff.id, eff.username))
    return True


def impersonation_expires(request: Request) -> int | None:
    parsed = _parse_impersonate_cookie(request.cookies.get(IMPERSONATE_COOKIE_NAME) or "")
    if not parsed:
        return None
    # The cookie's clock is naive utcnow().timestamp(); carry only the time left onto the epoch clock.
    left = parsed[2] + IMPERSONATE_TTL_SECONDS - int(datetime.utcnow().timestamp())
    return int(datetime.now(timezone.utc).timestamp()) + left


async def _token_request(request: Request, call_next, token: str):
    if any(h.decode() in request.headers for h in token_auth.STRIPPED):
        raise RuntimeError("bearer request still carries a cookie: token_auth.StripCookieIdentities missing")
    owner = await token_auth.resolve(token)
    if owner is None:
        return Response(
            "invalid, expired or revoked access token", status_code=401,
            headers={"Cache-Control": "no-store",
                     "WWW-Authenticate": token_auth.challenge(request.headers, request.url.scheme)},
        )
    return await _token_call(request, call_next, owner)


async def _token_call(request: Request, call_next, owner):
    template, params = token_auth.matched(request.scope, request.app.router.routes)
    if not token_auth.allowed(request.method, template, owner.access):
        return JSONResponse({"detail": token_auth.REFUSED}, status_code=403,
                            headers={"Cache-Control": "no-store"})
    if why := await token_auth.write_refusal(request, template, params):
        return JSONResponse({"detail": f"{token_auth.WRITE_REFUSED}: {why}"}, status_code=403,
                            headers={"Cache-Control": "no-store"})
    if why := await token_auth.read_refusal(request, template, owner.access):
        return JSONResponse({"detail": f"{token_auth.READ_REFUSED}: {why}"}, status_code=403,
                            headers={"Cache-Control": "no-store"})
    _request_user.set(AuthedUser(owner.user_id, owner.username, owner.account_ids, is_admin=False))
    _request_token.set((owner.token_id, owner.token_name, owner.access))
    return await call_next(request)


async def session_middleware(request: Request, call_next):
    _request_user.set(None)
    _impersonation.set(None)
    _request_token.set(None)
    if request.url.path in PROBE_PATHS:
        return await call_next(request)
    request.state.ring_mark_before_identity = events.ring_mark()
    if _ACTOR is not None and (aged := _ACTOR.aged_refusal(request)):
        return aged
    token = owner_tokens.bearer(request.headers.get("authorization"))
    if token is not None:
        if _ACTOR is not None and cell_mode.front():
            return _ACTOR.refusal_response("actor_missing")
        return await _token_request(request, call_next, token)
    clears = _CookieClears() if _ACTOR is not None and _ACTOR.data() else await _resolve_session(request)
    if (_ACTOR is not None and cell_mode.cells_on() and _request_user.get() is None
            and (refused := await _ACTOR.resolve(request))):
        return refused
    if (tok := getattr(getattr(request.state, "oi_actor", None), "tok", None)) is not None:
        user = _request_user.get()
        return await _token_call(request, call_next, token_auth.Owner(user.id, user.username, user.account_ids, *tok))

    if session_stamps.blocks_write(
        request.method, request.url.path, _impersonation.get() is not None,
    ):
        return Response(
            "read-only while impersonating — exit impersonation to mutate",
            status_code=403,
        )

    response = await call_next(request)
    if clears.session and not session_stamps.sets_cookie(response, COOKIE_NAME):
        _clear_session_cookie(response)
    if clears.impersonate:
        _clear_impersonate_cookie(response)
    return response



admin_router = APIRouter(prefix="/admin/users", tags=["admin-users"])

ADMIN_PASSWORD_ENV = "ADMIN_PASSWORD"
DEFAULT_ADMIN_PASSWORD = "velvetvoice"
_ENV_FILE = Path(__file__).resolve().parent / ".env"


def _configured_admin_password() -> str:
    env = (os.environ.get(ADMIN_PASSWORD_ENV) or "").strip()
    if not env:
        # service/.env directly, not just os.environ, for a NATIVE run
        # (scripts/start.sh), where the process reads that file and this must
        # not depend on which other module happened to call load_dotenv first.
        #
        # In the CONTAINER this file does not exist — the Dockerfile COPY is a
        # .py allow-list and nothing mounts it — so the container path is the
        # `environment:` entry in docker-compose.yml, fed from the compose-level
        # the compose-level .env. Both are covered here, which is the point: getting it
        # wrong reads as an empty password, i.e. a 503 on all five founder
        # writes that looks like a relay fault rather than a config gap.
        env = (dotenv_values(_ENV_FILE).get(ADMIN_PASSWORD_ENV) or "").strip()
    if env:
        return env
    secrets_store.clear_read_error()
    val = secrets_store.stored(ADMIN_PASSWORD_ENV)
    if not val and secrets_store.read_failed():
        raise secrets_store.SecretsStoreReadError("secrets.json could not be read")
    return val


def _read_admin_password() -> str:
    return _configured_admin_password() or DEFAULT_ADMIN_PASSWORD


class AdminUserRow(BaseModel):
    id: str
    username: str
    created_at: datetime
    last_seen_at: datetime
    account_count: int


@admin_router.get("", response_model=list[AdminUserRow])
async def admin_list_users() -> list[AdminUserRow]:
    """Every user on the deployment (every Agency's username and model count):
    a roster of other tenants, so master-only like llm-key-status beside it."""
    require_master()
    async with get_session() as s:
        rows = (await s.execute(
            select(
                User.id, User.username, User.created_at, User.last_seen_at,
                func.count(UserAccount.account_id).label("account_count"),
            )
            .join(UserAccount, UserAccount.user_id == User.id, isouter=True)
            .group_by(User.id)
            .order_by(User.created_at.desc())
        )).all()
    return [
        AdminUserRow(
            id=r.id, username=r.username,
            created_at=r.created_at, last_seen_at=r.last_seen_at,
            account_count=r.account_count or 0,
        )
        for r in rows
    ]


class DeleteUserBody(BaseModel):
    confirm: str = Field(..., description="must equal the literal string 'delete'")
    admin_password: str = Field(..., min_length=1, max_length=512)


def require_master() -> AuthedUser:
    user = get_request_user()
    if user is None:
        raise HTTPException(
            status_code=401, detail="sign in as the master account")
    if not user.is_admin:
        raise HTTPException(
            status_code=403, detail="master account required")
    return user


def _assert_admin_password(supplied: str) -> None:
    if _request_token.get() is not None:
        raise HTTPException(status_code=403, detail="not allowed with an access token")
    try:
        expected = _read_admin_password()
    except secrets_store.SecretsStoreReadError:
        raise HTTPException(status_code=503, detail="secrets store is unreadable") from None
    if not expected:
        raise HTTPException(
            status_code=503,
            detail=(
                f"{ADMIN_PASSWORD_ENV} is not configured on this relay — set it "
                f"in the relay's environment (the compose-level .env, beside "
                f"docker-compose.yml) and restart, or once from Setup → Server keys"
            ),
        )
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=403, detail="wrong admin password")


@admin_router.delete("/{user_id}")
async def admin_delete_user(user_id: str, body: DeleteUserBody = Body(...)) -> dict:
    if body.confirm != "delete":
        raise HTTPException(status_code=400, detail="confirm must equal 'delete'")
    require_master()
    _assert_admin_password(body.admin_password)
    import leak_tracker
    await leak_tracker.before_user_delete(user_id)
    async with immediate_session() as s:
        row = (await s.execute(
            select(User).where(User.id == user_id)
        )).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail=f"unknown user {user_id!r}")
        if await leak_tracker.has_stones(s, user_id) or await leak_tracker.has_watches(s, user_id):
            raise leak_tracker.user_delete_pending()
        events.on_commit(s, "assignment_changed", agency=user_id)
        await s.execute(update(MassRun).where(MassRun.funnel_id.in_(
            select(MassMessageFunnel.id).where(MassMessageFunnel.user_id == user_id))).values(funnel_id=None))
        await s.execute(delete(User).where(User.id == user_id))
    return {"ok": True, "deleted_user_id": user_id}



class GrantAccountBody(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=64)
    admin_password: str = Field(..., min_length=1, max_length=512)


class RevokeAccountBody(BaseModel):
    admin_password: str | None = Field(None, min_length=1, max_length=512)
    only_if_shared: bool = False


def _is_self_revoke(user_id: str) -> bool:
    from chatters import get_request_chatter
    me = _request_user.get()
    return (_request_token.get() is None and get_request_chatter() is None
            and me is not None and me.id == user_id)


def self_revoke_surface(method: str, path: str) -> bool:
    if method != "DELETE":
        return False
    parts = path.split("/")
    return (len(parts) == 6 and parts[1:3] == ["admin", "users"] and parts[4] == "accounts"
            and _is_self_revoke(parts[3]))


class GrantedAccount(BaseModel):
    account_id: str
    nickname: str | None = None
    color: str | None = None


class GrantOverview(BaseModel):
    granted: list[GrantedAccount]
    available: list[GrantedAccount]


@admin_router.get("/{user_id}/accounts", response_model=GrantOverview)
async def admin_list_user_accounts(user_id: str) -> GrantOverview:
    """Founder UI populates its grant picker from this. `granted` is the
    friend's current set; `available` is every other OF account on the
    relay (so the founder can click one to grant). Master-only, as the
    /admin/users list: it names every OF account on the relay. The POST/DELETE
    mutators carry the admin_password gate on top."""
    require_master()
    from accounts import list_accounts

    async with get_session() as s:
        u = (await s.execute(
            select(User.id).where(User.id == user_id)
        )).scalar_one_or_none()
        if u is None:
            raise HTTPException(status_code=404, detail=f"unknown user {user_id!r}")
        granted_ids = await agency_account_ids(s, user_id)

    all_accounts = list_accounts()
    granted: list[GrantedAccount] = []
    available: list[GrantedAccount] = []
    for a in all_accounts:
        aid = str(a.get("id") or "")
        if not aid:
            continue
        item = GrantedAccount(
            account_id=aid,
            nickname=a.get("nickname"),
            color=a.get("color"),
        )
        (granted if aid in granted_ids else available).append(item)
    granted.sort(key=lambda x: (x.nickname or x.account_id).lower())
    available.sort(key=lambda x: (x.nickname or x.account_id).lower())
    return GrantOverview(granted=granted, available=available)


@admin_router.post("/{user_id}/accounts")
async def admin_grant_user_account(
    user_id: str, body: GrantAccountBody = Body(...),
) -> dict:
    require_master()
    _assert_admin_password(body.admin_password)
    from accounts import get_account as _get_account
    from db import account_purge

    async with account_purge.write_guard(body.account_id, require_registered=False), get_session() as s:
        known = _get_account(body.account_id) is not None
        if not known and cell_mode.is_control():
            import creator_reservations
            placed = await creator_reservations.placed_with_intake(s, cell_mode.read_placement())
            matched = [k.partition(":")[0] for k in placed if k.partition(":")[2] == body.account_id]
            if matched:
                tomb = await s.get(LeftCreator, body.account_id)
                if tomb is not None and tomb.platform in matched:
                    matched = [p for p in matched if p != tomb.platform]
                    if not matched:
                        raise HTTPException(
                            status_code=409,
                            detail={"error": "creator_left", "account_id": body.account_id},
                        )
                known = True
        if not known:
            raise HTTPException(status_code=404, detail=f"unknown account {body.account_id!r}")
        u = (await s.execute(
            select(User.id).where(User.id == user_id)
        )).scalar_one_or_none()
        if u is None:
            raise HTTPException(status_code=404, detail=f"unknown user {user_id!r}")
        if cell_mode.is_control():
            await s.execute(
                sqlite_insert(Account)
                .values(id=body.account_id, is_active_default=False)
                .on_conflict_do_nothing(index_elements=["id"])
            )
        res = await s.execute(
            sqlite_insert(UserAccount)
            .values(user_id=user_id, account_id=body.account_id)
            .on_conflict_do_nothing(index_elements=["user_id", "account_id"])
        )
        if res.rowcount:
            events.on_commit(s, "assignment_changed", agency=user_id)
    await split_inbox.owner_link_changed(body.account_id)
    return {"ok": True, "user_id": user_id, "account_id": body.account_id}


async def _refuse_last_owner(s, user_id: str, account_id: str) -> None:
    other = (await s.execute(
        select(UserAccount.user_id)
        .join(User, User.id == UserAccount.user_id)
        .where(UserAccount.account_id == account_id,
               UserAccount.user_id != user_id, User.is_admin.is_(False))
        .limit(1)
    )).first()
    if other is None:
        raise cell_mode.refusal(409, "last_owner", message="This Agency is the last owner")


@admin_router.delete("/{user_id}/accounts/{account_id}")
async def admin_revoke_user_account(
    user_id: str, account_id: str, body: RevokeAccountBody = Body(...),
) -> dict:
    self_revoke = body.only_if_shared and _is_self_revoke(user_id)
    if body.admin_password is not None or not self_revoke:
        require_master()
        _assert_admin_password(body.admin_password or "")
    import leak_tracker
    import notifications_api
    from db import account_purge

    async def clean_up() -> None:
        async with leak_tracker.removing_watches(account_id, user_id):
            await notifications_api.drop_pinned(account_id, [user_id])

    # Shared revoke cleans up only after the last-owner check commits; a plain revoke cleans up first so a
    # failed cleanup leaves the grant in place and the retry finds it.
    if not body.only_if_shared:
        await clean_up()
    async with account_purge.account_write_lock:
        async with immediate_session() as s:
            result = await s.execute(
                delete(UserAccount).where(UserAccount.user_id == user_id, UserAccount.account_id == account_id)
            )
            if result.rowcount:
                if body.only_if_shared:
                    await _refuse_last_owner(s, user_id, account_id)
                events.on_commit(s, "assignment_changed", agency=user_id)
            elif not self_revoke:
                raise HTTPException(
                    status_code=404, detail=f"user {user_id!r} does not hold account {account_id!r}"
                )
    if body.only_if_shared:
        await clean_up()
    await split_inbox.owner_link_changed(account_id)
    return {"ok": True, "user_id": user_id, "account_id": account_id}



impersonate_router = APIRouter(prefix="/admin/impersonate", tags=["admin-impersonate"])


class ImpersonateStartBody(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    admin_password: str = Field(..., min_length=1, max_length=512)


@impersonate_router.post("")
async def admin_start_impersonate(
    response: Response, body: ImpersonateStartBody = Body(...),
) -> dict:
    me = require_master()
    _assert_admin_password(body.admin_password)
    if body.user_id == me.id:
        raise HTTPException(status_code=400, detail="cannot impersonate yourself")
    async with get_session() as s:
        target = (await s.execute(
            select(User).where(User.id == body.user_id)
        )).scalar_one_or_none()
        if target is None:
            raise HTTPException(status_code=404, detail=f"unknown user {body.user_id!r}")
        target_username = target.username
    _set_impersonate_cookie(response, body.user_id, me.id)
    log.warning(
        "impersonate START: founder=%s (id=%s) -> user=%s (id=%s)",
        me.username, me.id, target_username, body.user_id,
    )
    return {
        "ok": True,
        "impersonating": {"user_id": body.user_id, "username": target_username},
        "ttl_seconds": IMPERSONATE_TTL_SECONDS,
    }


@impersonate_router.delete("")
async def admin_stop_impersonate(response: Response) -> dict:
    imp = _impersonation.get()
    if imp is not None:
        log.warning(
            "impersonate STOP: founder=%s (id=%s) -> user=%s (id=%s)",
            imp.real_username, imp.real_user_id,
            imp.impersonated_username, imp.impersonated_user_id,
        )
    _clear_impersonate_cookie(response)
    return {"ok": True}
