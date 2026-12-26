from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import threading
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, Field

import accounts as account_registry
import cell_mode
import proxies
import relay_hooks
from of_ws import stop_evicted
from platform_metadata import PRIVACY
from atomic_json import write_atomic
from side_effect_gate import WRITE_REFUSED_STATUS

_HERE = Path(__file__).resolve().parent
_PRIVACY_PKG = _HERE.parent / "privacy"
if str(_PRIVACY_PKG) not in sys.path:
    sys.path.insert(0, str(_PRIVACY_PKG))

from privacy_client import API_BASE, PrivacyAPIError, PrivacySession  # noqa: E402
from privacy_shim import PrivacyBlocked, PrivacyShimClient, PrivacyUnsupported  # noqa: E402
from privacy_shim import check_sendable  # noqa: E402,F401
from privacy_ws import PrivacySendRefused, PrivacyWebSocket  # noqa: E402

if TYPE_CHECKING:
    from fansly_revenue import TickResult

log = logging.getLogger("of-relay")

APIError = PrivacyAPIError
Shim = PrivacyShimClient

KEY = "privacy"
SESSION_FILENAME = PRIVACY.session_file

# Exact names from privacy/RECIPES.md `Media hosts:`; the API host gets the Bearer, so only its captured media routes are fetchable.
MEDIA_HOSTS = frozenset({"image.privacy.com.br", "service.privacy.com.br", "cdn.privacy.com.br"})
AUTH_HOST = urlsplit(API_BASE).hostname
PUBLIC_MEDIA_HOSTS = MEDIA_HOSTS - {AUTH_HOST}
_AUTH_MEDIA_PATH = re.compile(r"/media/(?:avatar|cover|image/chat/view)/[A-Za-z0-9_-]+")
MAX_MEDIA_REDIRECTS = 3
_REDIRECTS = (301, 302, 303, 307, 308)

_lock = threading.Lock()
_pool: dict[str, PrivacyShimClient] = {}
_sessions: weakref.WeakValueDictionary[str, PrivacySession] = weakref.WeakValueDictionary()
_saves: dict[str, int] = {}
_loaded_at: weakref.WeakKeyDictionary[PrivacyShimClient, tuple[str, int]] = weakref.WeakKeyDictionary()
_sockets: weakref.WeakKeyDictionary[PrivacyWebSocket, asyncio.AbstractEventLoop] = weakref.WeakKeyDictionary()
_own_refresh_stamp: dict[str, tuple[int, int]] = {}
_disk_stamp: dict[str, tuple[int, int]] = {}


def is_own_refresh(account_id: str, stamp: tuple[int, int]) -> bool:
    return _own_refresh_stamp.get(str(account_id)) == stamp


class SessionRefused(ValueError):
    pass


def session_path(account_id: str) -> Path:
    return account_registry.account_dir(account_id) / SESSION_FILENAME


def get_client(account_id: str) -> PrivacyShimClient:
    with _lock:
        cached = _pool.get(account_id)
        if cached is not None:
            if cell_mode.cells_on() and not cached.proxy_url:
                raise proxies.no_proxy(account_id, "Privacy client")
            return cached

        proxy = proxies.provider_client_proxy(account_id, "Privacy client")
        path = session_path(account_id)
        if not path.exists():
            raise FileNotFoundError(f"account {account_id} has no privacy.com.br session at {path.name}")

        loaded = PrivacySession(json.loads(path.read_text()))
        try:
            st0 = path.stat()
            _disk_stamp[str(account_id)] = (st0.st_mtime_ns, st0.st_size)
        except OSError:
            pass
        current = _sessions.get(account_id)
        session = current if current is not None and current.token == loaded.token else loaded

        def persist(token: str) -> None:
            with _lock:
                if _sessions.get(account_id) is session and path.exists():
                    try:
                        st_now = path.stat()
                        expected = _disk_stamp.get(str(account_id))
                        if expected is not None and (st_now.st_mtime_ns, st_now.st_size) != expected:
                            _pool.pop(account_id, None)
                            return
                    except OSError:
                        return
                    write_atomic(path, session_blob(token=token))
                    try:
                        st = path.stat()
                        stamp = (st.st_mtime_ns, st.st_size)
                        _own_refresh_stamp[str(account_id)] = stamp
                        _disk_stamp[str(account_id)] = stamp
                    except OSError:
                        pass

        def check_send_route() -> None:
            with _lock:
                if _pool.get(account_id) is not client:
                    raise PrivacySendRefused("privacy.com.br send session or proxy changed before dispatch")

        client = PrivacyShimClient(session, on_refresh=persist, check_send_route=check_send_route, **proxy)
        _sessions[account_id] = session
        _pool[account_id] = client
        _loaded_at[client] = (account_id, _saves.get(account_id, 0))
        return client


def _current(client: PrivacyShimClient) -> bool:
    with _lock:
        loaded = _loaded_at.get(client)
        return loaded is None or _saves.get(loaded[0], 0) == loaded[1]


def drop(account_id: str | None = None, *, only: PrivacyShimClient | None = None) -> bool:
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


def write_refused(exc: BaseException) -> bool:
    return isinstance(exc, (PrivacyUnsupported, PrivacyBlocked)) or (
        isinstance(exc, PrivacyAPIError) and exc.status_code in WRITE_REFUSED_STATUS)


PRE_SEND_REFUSALS = (PrivacySendRefused, PrivacyBlocked, PrivacyUnsupported)


def session_dead_reason(exc: BaseException) -> str | None:
    dead = isinstance(exc, PrivacyAPIError) and exc.status_code == 401 and not superseded(exc)
    return "session_expired" if dead else None


def superseded(exc: BaseException) -> bool:
    issued = exc if hasattr(exc, "of_client") else exc.__cause__
    client = getattr(issued, "of_client", None)
    return isinstance(client, PrivacyShimClient) and (not _current(client) or issued.token_replaced)


def http_error(exc: Exception) -> tuple[int, dict[str, Any], dict[str, str]]:
    if isinstance(exc, PrivacyAPIError) and exc.status_code == 401:
        if superseded(exc):
            return 409, {"detail": {"error": "session_changed", "message": "privacy.com.br session changed; retry"}}, {}
        return 401, {"detail": {"error": "reauth_required", "message": "Reconnect privacy.com.br"}}, {}
    return getattr(exc, "status_code", None) or 502, {"ok": False, "error": "privacy", "detail": str(exc)}, {}


def ws(client: PrivacyShimClient) -> PrivacyWebSocket:
    if client not in _loaded_at:
        raise PrivacyAPIError("privacy.com.br client is not from the pool; no socket", status_code=503)
    account_id = _loaded_at[client][0]
    sock = PrivacyWebSocket(client, is_current=lambda: _current(client),
                            on_missed=lambda: relay_hooks.fire_messages_missed(account_id))
    with _lock:
        _sockets[sock] = asyncio.get_running_loop()
        stop_evicted(_sockets, _pool.values())
    return sock


async def revenue_tick(account_id: str) -> TickResult:
    import privacy_revenue

    return await privacy_revenue.run_one_tick(account_id)


def session_blob(*, token: str, **_ignored) -> dict:
    return {"token": token}


def identify(session: dict) -> tuple[dict, dict]:
    parsed = PrivacySession(session)

    def refuse_send() -> None:
        raise PrivacySendRefused("privacy.com.br session proof cannot send messages")

    client = PrivacyShimClient(parsed, check_send_route=refuse_send,
                               **proxies.provider_client_proxy(parsed.account_id, "Privacy session proof"))
    return client.me(), {"token": client.session.token}


def _refused(e: Exception) -> SessionRefused:
    return SessionRefused(f"privacy.com.br did not accept this session: {type(e).__name__}")


def creator_id(session: dict) -> str:
    try:
        return PrivacySession(session).account_id
    except PrivacyAPIError as e:
        raise _refused(e) from None


class _PrivacySessionBody(BaseModel):
    token: str = Field(..., description="privacy.com.br session JWT")
    accountId: str = Field(..., description="the creator account id (ours)")
    user_agent: str = Field(..., description="the capturing browser's user agent")
    nickname: str | None = Field(None, description="friendly label for the switcher")
    make_active: bool = Field(True)


PasteBody = _PrivacySessionBody


def paste_session(body: PasteBody) -> tuple[str, dict]:
    account_id = str(body.accountId)
    session = session_blob(token=body.token)
    token_id = creator_id(session)
    if token_id != account_id:
        raise SessionRefused(f"this session belongs to privacy.com.br account {token_id}, not {account_id}")
    return account_id, session


def prove(session: dict) -> tuple[dict, dict]:
    account_id = creator_id(session)
    account_registry.ensure_platform(account_id, KEY)
    try:
        me, session = identify(session)
    except proxies.NoProxyRefused:
        raise
    except Exception as e:  # noqa: BLE001 — any failure means the token is not proven
        refused = _refused(e)
        log.warning("privacy.com.br session for %s not proven: %s", account_id, type(e).__name__)
        raise refused from None
    me_id = str(me.get("id") or "")
    if me_id != account_id:
        raise SessionRefused(
            f"this session signs in as privacy.com.br account {me_id or '(none)'}, not {account_id}")
    account_registry.ensure_platform(account_id, KEY)
    return me, session


def save(session: dict, me: dict, *, nickname: str | None, make_active: bool) -> Path:
    import platforms

    account_id = creator_id(session)
    if cell_mode.cells_on():
        proxies.require_proxy(account_id, "Privacy session ingest")
    if str(me.get("id") or "") != account_id:
        raise SessionRefused(f"proof did not return creator {account_id}; nothing written")
    account_registry.ensure_platform(account_id, KEY)
    platforms.require_account(account_id)
    name = me.get("name") or me.get("username")
    session_file = session_path(account_id)
    with _lock, account_registry.session_metadata(
        account_id,
        platform=KEY,
        name=name,
        nickname=nickname or name or f"privacy.com.br {account_id}",
    ):
        write_atomic(session_file, session_blob(**session))
        _saves[account_id] = _saves.get(account_id, 0) + 1
        _sessions.pop(account_id, None)
        _pool.pop(account_id, None)
    if make_active:
        account_registry.set_active_account_id(account_id)
    return session_file


class MediaRefused(PrivacyAPIError):
    pass


def media_url_ok(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or port is not None or "@" in parts.netloc or host not in MEDIA_HOSTS:
        return False
    return host != AUTH_HOST or _AUTH_MEDIA_PATH.fullmatch(parts.path) is not None


def fetch_media(client: PrivacyShimClient, url: str, *, timeout: float, headers: dict[str, str] | None = None) -> Any:
    client.refresh_if_due()
    starts_on_api = urlsplit(url).hostname == AUTH_HOST
    for _ in range(MAX_MEDIA_REDIRECTS + 1):
        on_api = urlsplit(url).hostname == AUTH_HOST
        if not media_url_ok(url) or (on_api and not starts_on_api):
            raise MediaRefused("privacy.com.br media redirected to a url not allowed")
        hdrs = dict(headers or {})
        if on_api:
            hdrs["Authorization"] = f"Bearer {client.session.token}"
        r = client.http.get(url, timeout=timeout, stream=True, headers=hdrs or None, allow_redirects=False)
        location = r.headers.get("Location") if r.status_code in _REDIRECTS else None
        if not location:
            return r
        r.close()
        url = urljoin(url, location)
    raise MediaRefused("privacy.com.br media redirected too many times")
