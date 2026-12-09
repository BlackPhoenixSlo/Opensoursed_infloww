from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sys
import threading
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

import accounts as account_registry
from atomic_json import write_atomic
from side_effect_gate import WRITE_REFUSED_STATUS

_HERE = Path(__file__).resolve().parent
_PRIVACY_PKG = _HERE.parent / "privacy"
if str(_PRIVACY_PKG) not in sys.path:
    sys.path.insert(0, str(_PRIVACY_PKG))

from privacy_client import API_BASE, PrivacyAPIError, PrivacySession  # noqa: E402
from privacy_shim import PrivacyBlocked, PrivacyShimClient, PrivacyUnsupported  # noqa: E402
from privacy_shim import check_sendable  # noqa: E402,F401
from privacy_ws import PrivacyWebSocket  # noqa: E402

if TYPE_CHECKING:
    from fansly_revenue import TickResult

log = logging.getLogger("of-relay")

APIError = PrivacyAPIError
Shim = PrivacyShimClient

KEY = "privacy"
SESSION_FILENAME = "privacy_session.json"

# Exact names from privacy/RECIPES.md `Media hosts:`; the API host gets the Bearer, so only its captured media routes are fetchable.
MEDIA_HOSTS = frozenset({"image.privacy.com.br", "service.privacy.com.br", "cdn.privacy.com.br"})
AUTH_HOST = urlsplit(API_BASE).hostname
PUBLIC_MEDIA_HOSTS = MEDIA_HOSTS - {AUTH_HOST}
_AUTH_MEDIA_PATH = re.compile(r"/media/(?:avatar|cover|image/chat/view)/[A-Za-z0-9_-]+")
MAX_MEDIA_REDIRECTS = 3
_REDIRECTS = (301, 302, 303, 307, 308)

_lock = threading.Lock()
_pool: dict[str, PrivacyShimClient] = {}
_saves: dict[str, int] = {}
_loaded_at: weakref.WeakKeyDictionary[PrivacyShimClient, tuple[str, int]] = weakref.WeakKeyDictionary()
_sockets: weakref.WeakKeyDictionary[PrivacyWebSocket, asyncio.AbstractEventLoop] = weakref.WeakKeyDictionary()


class SessionRefused(ValueError):
    pass


def session_path(account_id: str) -> Path:
    return account_registry.account_dir(account_id) / SESSION_FILENAME


def get_client(account_id: str) -> PrivacyShimClient:
    with _lock:
        cached = _pool.get(account_id)
        if cached is not None:
            return cached

        path = session_path(account_id)
        if not path.exists():
            raise FileNotFoundError(f"account {account_id} has no privacy.com.br session at {path.name}")

        data = json.loads(path.read_text())

        def persist(token: str) -> None:
            with _lock:
                if _pool.get(account_id) is client and path.exists():
                    write_atomic(path, session_blob(token=token))

        client = PrivacyShimClient(PrivacySession(data), on_refresh=persist)
        _pool[account_id] = client
        _loaded_at[client] = (account_id, _saves.get(account_id, 0))
        return client


def _stop_sockets_on_evicted_clients() -> None:
    pooled = list(_pool.values())
    for sock, loop in list(_sockets.items()):
        if not any(sock.client is c for c in pooled):
            _sockets.pop(sock, None)
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(sock.stop)


def _current(client: PrivacyShimClient) -> bool:
    with _lock:
        loaded = _loaded_at.get(client)
        return loaded is None or _saves.get(loaded[0], 0) == loaded[1]


def drop(account_id: str | None = None) -> None:
    with _lock:
        if account_id is None:
            _pool.clear()
        else:
            _pool.pop(account_id, None)
        _stop_sockets_on_evicted_clients()


def write_refused(exc: BaseException) -> bool:
    return isinstance(exc, (PrivacyUnsupported, PrivacyBlocked)) or (
        isinstance(exc, PrivacyAPIError) and exc.status_code in WRITE_REFUSED_STATUS)


def ws(client: PrivacyShimClient) -> PrivacyWebSocket:
    sock = PrivacyWebSocket(client, is_current=lambda: _current(client))
    with _lock:
        _sockets[sock] = asyncio.get_running_loop()
        _stop_sockets_on_evicted_clients()
    return sock


async def revenue_tick(account_id: str) -> TickResult:
    import privacy_revenue

    return await privacy_revenue.run_one_tick(account_id)


def session_blob(*, token: str, **_ignored) -> dict:
    return {"token": token}


def identify(session: dict) -> tuple[dict, dict]:
    client = PrivacyShimClient(PrivacySession(session))
    return client.me(), {"token": client.session.token}


def _refused(e: Exception) -> SessionRefused:
    return SessionRefused(f"privacy.com.br did not accept this session: {type(e).__name__}")


def creator_id(session: dict) -> str:
    try:
        return PrivacySession(session).account_id
    except PrivacyAPIError as e:
        raise _refused(e) from None


def prove(session: dict) -> tuple[dict, dict]:
    account_id = creator_id(session)
    account_registry.ensure_platform(account_id, KEY)
    try:
        me, session = identify(session)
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
    if str(me.get("id") or "") != account_id:
        raise SessionRefused(f"proof did not return creator {account_id}; nothing written")
    account_registry.ensure_platform(account_id, KEY)
    platforms.require_account(account_id)
    name = me.get("name") or me.get("username")
    session_file = session_path(account_id)
    with _lock:
        write_atomic(session_file, session_blob(**session))
        _saves[account_id] = _saves.get(account_id, 0) + 1
        _pool.pop(account_id, None)
    account_registry.upsert_account(
        account_id,
        platform=KEY,
        name=name,
        nickname=nickname or name or f"privacy.com.br {account_id}",
    )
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
