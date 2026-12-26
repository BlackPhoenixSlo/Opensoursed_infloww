from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

import accounts as account_registry
import cell_mode
import proxies
from atomic_json import write_atomic
from of_ws import stop_evicted
from platform_metadata import FANSLY
from side_effect_gate import WRITE_REFUSED_STATUS

_HERE = Path(__file__).resolve().parent
_FANSLY_PKG = _HERE.parent / "fansly"
if str(_FANSLY_PKG) not in sys.path:
    sys.path.insert(0, str(_FANSLY_PKG))

from fansly_client import FanslyAPIError as APIError  # noqa: E402,F401
from fansly_client import FanslySession  # noqa: E402
from fansly_shim import FanslyBlocked, FanslyInputRefused, FanslyShimClient, FanslyUnsupported  # noqa: E402
from fansly_shim import check_sendable  # noqa: E402,F401
from fansly_ws import FanslyWebSocket  # noqa: E402

if TYPE_CHECKING:
    from revenue_tick import TickResult

log = logging.getLogger("of-relay")

Shim = FanslyShimClient
PRE_SEND_REFUSALS = (FanslyUnsupported, FanslyBlocked, FanslyInputRefused)

SESSION_FILENAME = FANSLY.session_file
CDN_SUFFIXES = (".fansly.com",)

_lock = threading.Lock()
_pool: dict[str, FanslyShimClient] = {}
_saves: dict[str, int] = {}
_loaded_at: weakref.WeakKeyDictionary[FanslyShimClient, tuple[str, int]] = weakref.WeakKeyDictionary()
_sockets: weakref.WeakKeyDictionary[FanslyWebSocket, asyncio.AbstractEventLoop] = weakref.WeakKeyDictionary()


def session_path(account_id: str) -> Path:
    return account_registry.account_dir(account_id) / SESSION_FILENAME


def get_client(account_id: str) -> FanslyShimClient:
    with _lock:
        cached = _pool.get(account_id)
        if cached is not None:
            if cell_mode.cells_on() and not cached.proxy_url:
                raise proxies.no_proxy(account_id, "Fansly client")
            return cached

        proxy = proxies.provider_client_proxy(account_id, "Fansly client")
        path = session_path(account_id)
        if not path.exists():
            raise FileNotFoundError(
                f"account {account_id} has no Fansly session at {path.name} — "
                f"capture one with the login extension (Fansly tab)"
            )

        data = json.loads(path.read_text())
        session = FanslySession(data, path)
        client = FanslyShimClient(session, **proxy)
        if not session.device_id:
            client.ensure_device_id()
        _loaded_at[client] = (account_id, _saves.get(account_id, 0))
        client.is_current = lambda: _current(client, pooled=True)
        _pool[account_id] = client
        return client


def _current(client: Any, *, pooled: bool = False) -> bool:
    with _lock:
        loaded = _loaded_at.get(client) if isinstance(client, FanslyShimClient) else None
        if loaded is None:
            return True
        if _saves.get(loaded[0], 0) != loaded[1] or (pooled and _pool.get(loaded[0]) not in (None, client)):
            return False
    try:
        return json.loads(session_path(loaded[0]).read_text()).get("token") == client.session.token
    except (OSError, ValueError, AttributeError):
        return True


def identify(session: dict) -> tuple[dict, dict]:
    s = FanslySession(dict(session))
    client = FanslyShimClient(s, **proxies.provider_client_proxy(s.account_id, "Fansly session proof"))
    fetched = {}
    if not s.device_id:
        client.ensure_device_id()
        fetched = {"device_id": s.device_id, "device_id_ts": s.device_id_ts}
    return client.me(), {**session, **fetched}


class SessionRefused(ValueError):
    pass


class _FanslySessionBody(BaseModel):
    """The Fansly session blob the login-capture extension copies to the
    clipboard (see loginExtensionMulti/fansly_bridge.js)."""
    token: str = Field(..., description="Fansly authorization token")
    id: str | None = Field(None, description="fansly-session-id")
    accountId: str = Field(..., description="the creator account id (ours)")
    device_id: str | None = Field(None, description="fansly-client-id")
    user_agent: str = Field(..., description="must match the capturing browser")
    accept_language: str | None = None
    check_key: str | None = None
    nickname: str | None = Field(None, description="friendly label for the switcher")
    make_active: bool = Field(True)


PasteBody = _FanslySessionBody


def paste_session(body: PasteBody) -> tuple[str, dict]:
    """Register a Fansly account from a captured session blob.

    The Fansly twin of /admin/session/bootstrap's paste-curl mode — but there
    is no curl and no signing to derive: the session is a small JSON blob the
    extension lifts out of the fansly.com tab. Nothing is written until the
    token's own `me()` answers as `accountId` (else 400) and the id is no other
    Platform's Creator (else 409); then the blob lands beside the OF accounts,
    the meta gets platform="fansly" + the creator's display name, and the same
    post_bootstrap_hooks the OF path runs evict, reload and restart the pump."""
    account_id = str(body.accountId)
    return account_id, session_blob(
        token=body.token, session_id=body.id, account_id=account_id, device_id=body.device_id,
        user_agent=body.user_agent, accept_language=body.accept_language, check_key=body.check_key,
    )


def session_blob(*, token: str, session_id: str | None, account_id: str, device_id: str | None,
                 user_agent: str, accept_language: str | None = None,
                 check_key: str | None = None) -> dict:
    return {
        "token": token,
        "id": session_id,
        "accountId": account_id,
        "device_id": device_id,
        "user_agent": user_agent,
        "accept_language": accept_language or "en-US,en;q=0.9",
        "check_key": check_key,
    }


def prove(session: dict) -> tuple[dict, dict]:
    import platforms

    account_id = str(session.get("accountId") or "")
    account_registry.account_dir(account_id)
    account_registry.ensure_platform(account_id, platforms.FANSLY.key)
    try:
        me, session = identify(session)
    except proxies.NoProxyRefused:
        raise
    except Exception as e:  # noqa: BLE001 — any failure means the token is not proven
        why = type(e).__name__ if isinstance(e, OSError) else f"{type(e).__name__}: {e}"
        token = session.get("token")
        if token:
            why = why.replace(token, "***")
        log.warning("fansly session for %s not proven: %s", account_id, why)
        raise SessionRefused(f"Fansly did not accept this session: {why}") from None
    me_id = str(me.get("id") or "")
    if me_id != account_id:
        raise SessionRefused(
            f"this session signs in as Fansly account {me_id or '(none)'}, not {account_id}")
    account_registry.ensure_platform(account_id, platforms.FANSLY.key)
    return me, session


def save(session: dict, me: dict, *, nickname: str | None, make_active: bool) -> Path:
    import platforms
    from db import account_purge

    account_id = str(session["accountId"])
    if cell_mode.cells_on():
        proxies.require_proxy(account_id, "Fansly session ingest")
    account_registry.ensure_platform(account_id, platforms.FANSLY.key)
    platforms.require_account(account_id)
    name = me.get("name") or me.get("username")
    session_file = session_path(account_id)
    if cell_mode.cells_on():
        account_purge.check_write(account_id, require_registered=False)
    with _lock, account_registry.session_metadata(
        account_id,
        platform=platforms.FANSLY.key,
        name=name,
        nickname=nickname or name or f"Fansly {account_id}",
    ):
        write_atomic(session_file, session)
        _saves[account_id] = _saves.get(account_id, 0) + 1
    if make_active:
        account_registry.set_active_account_id(account_id)
    return session_file


def drop(account_id: str | None = None, *, only: FanslyShimClient | None = None) -> bool:
    """Evict a cached client (e.g. after a fresh capture is written).

    `None` evicts every account, matching client_pool.evict — which is what
    calls this, so one invalidation covers both platforms' pools."""
    with _lock:
        if account_id is None:
            retired = list(_pool.values())
            _pool.clear()
        elif only is not None and _pool.get(account_id) not in (None, only):
            return False
        else:
            old = _pool.pop(account_id, None)
            retired = [old] if old is not None else []
        for client in retired:
            client.retire_http()
        stop_evicted(_sockets, _pool.values())
    return True


def _status(exc: APIError) -> int | None:
    return getattr(getattr(exc, "response", None), "status_code", None)


def _json_body(response) -> bool:
    try:
        response.json()
    except ValueError:
        return False
    return True


def write_refused(exc: BaseException) -> bool:
    if isinstance(exc, PRE_SEND_REFUSALS):
        return True
    if not isinstance(exc, APIError):
        return False
    status = _status(exc)
    return status in WRITE_REFUSED_STATUS or (isinstance(status, int) and status < 300 and _json_body(exc.response))


def session_dead_reason(exc: BaseException) -> str | None:
    client = getattr(exc, "of_client", None)
    dead = isinstance(exc, APIError) and exc.session_refused and _current(client)
    return "session_expired" if dead else None


def http_error(exc: Exception) -> tuple[int, dict[str, Any], dict[str, str]] | None:
    if session_dead_reason(exc):
        return 401, {"detail": {"error": "reauth_required", "message": "Reconnect Fansly"}}, {}
    client = getattr(exc, "of_client", None)
    if isinstance(exc, APIError) and _status(exc) == 401 and isinstance(client, FanslyShimClient) and not _current(
            client, pooled=True):
        return 409, {"detail": {"error": "session_changed", "message": "Fansly session changed; retry"}}, {}
    return None


def ws(client: FanslyShimClient) -> FanslyWebSocket:
    sock = FanslyWebSocket(client, is_current=lambda: _current(client))
    if client in _loaded_at:
        with _lock:
            _sockets[sock] = asyncio.get_running_loop()
            stop_evicted(_sockets, _pool.values())
    return sock


async def revenue_tick(account_id: str) -> TickResult:
    # Circular: fansly_revenue imports this module at load.
    import fansly_revenue

    return await fansly_revenue.run_one_tick(account_id)
