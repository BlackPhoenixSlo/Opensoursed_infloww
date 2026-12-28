from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import unquote, urljoin, urlsplit

import accounts as account_registry
import cell_mode
import proxies
from platform_metadata import LOYALFANS
from side_effect_gate import WRITE_REFUSED_STATUS

_HERE = Path(__file__).resolve().parent
for _pkg in ("fanvue", "loyalfans"):
    if (_dir := str(_HERE.parent / _pkg)) not in sys.path:
        sys.path.insert(0, _dir)

import loyalfans_ids  # noqa: E402
import loyalfans_poll  # noqa: E402
import loyalfans_session  # noqa: E402
from loyalfans_client import CREATOR_RULE, LoyalFansClient  # noqa: E402
from loyalfans_poll import LoyalFansPoller, frame_of  # noqa: E402
from loyalfans_session import LoyalFansAPIError, LoyalFansSession, SessionDeadError, SessionFileError  # noqa: E402
from loyalfans_shim import LoyalFansBlocked, LoyalFansShimClient, check_sendable  # noqa: E402,F401
from loyalfans_socket import LoyalFansSocket  # noqa: E402

if TYPE_CHECKING:
    from revenue_tick import TickResult

log = logging.getLogger("of-relay")

APIError = LoyalFansAPIError
ERRORS = (LoyalFansAPIError, SessionDeadError, SessionFileError)
Shim = LoyalFansShimClient
PRE_SEND_REFUSALS = (LoyalFansBlocked,)

KEY = LOYALFANS.key
SESSION_FILENAME = LOYALFANS.session_file
POLL_FILENAME = "loyalfans_poll.json"
CREATOR = "model"
MEDIA_HOSTS = frozenset({"public-cdn2.loyalfans.com", "lcm-cdn2.loyalfans.com"})
PUBLIC_MEDIA_HOSTS: frozenset[str] = frozenset()
AUTH_HOST = ""
MAX_MEDIA_REDIRECTS = 3
_MEDIA_TYPE = re.compile(r"image/(?!svg)|video/|audio/|(application|binary)/octet-stream", re.I)
_BLANK = re.compile(r"[\x00-\x20\x7f]")
REAUTH_REQUIRED = {"error": "reauth_required", "message": "Reconnect LoyalFans"}

_lock = threading.Lock()
_pool: dict[str, LoyalFansShimClient] = {}
_linked_at: dict[str, float] = {}
_pollers: weakref.WeakKeyDictionary[LoyalFansPoller, asyncio.AbstractEventLoop] = weakref.WeakKeyDictionary()


FAN_ACCOUNT = "this is a LoyalFans fan account; sign in with the creator's own account"


class SessionRefused(ValueError):
    pass


def session_path(account_id: str) -> Path:
    return account_registry.account_dir(account_id) / SESSION_FILENAME


def is_own_refresh(account_id: str, _stamp: object) -> bool:
    aid = str(account_id)
    try:
        doc = LoyalFansSession(session_path(aid)).read()
    except ERRORS:
        return False
    return doc["refreshed_at"] is not None and doc["captured_at"] == _linked_at.get(aid)


def get_client(account_id: str) -> LoyalFansShimClient:
    aid = str(account_id)
    with _lock:
        cached = _pool.get(aid)
        if cached is not None:
            if cell_mode.cells_on() and not cached.proxy_url:
                raise proxies.no_proxy(aid, "LoyalFans client")
            return cached
        route = proxies.provider_client_proxy(aid, "LoyalFans client")
        session = LoyalFansSession(session_path(aid))
        try:
            doc = session.read()
        except SessionFileError as e:
            if e.problem != "missing" or e.field != "file":
                raise
            raise FileNotFoundError(f"account {aid} has no LoyalFans session at {SESSION_FILENAME}") from None
        if doc["uid"] != aid:
            raise SessionFileError("uid", "another creator's")
        client = _pool[aid] = _on_route(LoyalFansShimClient, session, route)
        client.proxy_label = route.get("proxy_label")
        _linked_at[aid] = doc["captured_at"]
        return client


def _on_route(build, session, route: dict[str, Any]):
    return build(session, proxy_url=(route.get("proxies") or {}).get("https"))


def drop(account_id: str | None = None, *, only: LoyalFansShimClient | None = None) -> bool:
    with _lock:
        if account_id is None:
            retired = list(_pool.values())
            _pool.clear()
        elif only is not None and _pool.get(account_id) not in (None, only):
            return False
        else:
            old = _pool.pop(account_id, None)
            retired = [old] if old is not None else []
        pollers = [(p, loop) for p, loop in _pollers.items() if any(p.client is c for c in retired)]
        for poller, _ in pollers:
            del _pollers[poller]
    for poller, loop in pollers:
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(poller.stop)
    for client in retired:
        client._client.http.close()
    return True


def forget_account(account_id: str) -> None:
    loyalfans_ids.forget(account_id)
    loyalfans_poll.forget(account_registry.account_dir(account_id) / POLL_FILENAME)


def write_refused(exc: BaseException) -> bool:
    return isinstance(exc, LoyalFansBlocked) or (
        isinstance(exc, LoyalFansAPIError) and exc.status_code in WRITE_REFUSED_STATUS)


def _refusal(exc: BaseException) -> SessionDeadError | None:
    seen: BaseException | None = exc
    while seen is not None and not isinstance(seen, SessionDeadError):
        seen = seen.__cause__
    return seen


def session_dead(exc: BaseException) -> bool:
    return _refusal(exc) is not None


def superseded(exc: BaseException) -> bool:
    refused = _refusal(exc)
    return refused is not None and refused.uid is not None and _captured_at(refused.uid) != refused.captured_at


def session_dead_reason(exc: BaseException) -> str | None:
    return "session_expired" if session_dead(exc) and not superseded(exc) else None


def http_error(exc: Exception) -> tuple[int, dict[str, Any], dict[str, str]]:
    if superseded(exc):
        return 409, {"detail": {"error": "session_changed", "message": "LoyalFans session changed; retry"}}, {}
    if session_dead(exc):
        return 401, {"detail": REAUTH_REQUIRED}, {}
    status = getattr(exc, "status_code", None) or 502
    return 502 if status == 401 else status, {"ok": False, "error": KEY, "detail": str(exc)}, {}


def ws(client: LoyalFansShimClient) -> LoyalFansPoller:
    import events_persist
    import loyalfans_revenue

    aid = client.account_id
    poller = LoyalFansPoller(
        client, state_path=account_registry.account_dir(aid) / POLL_FILENAME,
        dead_error=_dead, committed=lambda ids: events_persist.committed(aid, ids),
        in_flight=lambda: events_persist.queued_message_ids(aid),
        history=lambda fan, rows: _hand_over(aid, fan, rows),
        heard=lambda: loyalfans_revenue.read_soon(aid),
        listen=LoyalFansSocket(client.session, lambda: client.proxy_url).listen)
    with _lock:
        _pollers[poller] = asyncio.get_running_loop()
        if _pool.get(aid) is not client:
            poller.stop()
    return poller


def settled_before(account_id: str) -> int | None:
    return loyalfans_poll.settled_before(account_registry.account_dir(account_id) / POLL_FILENAME, account_id)


def _dead(exc: BaseException) -> BaseException | None:
    from of_ws import SessionDead

    if not session_dead(exc):
        return None
    return SessionDead("session_expired", lambda: not superseded(exc))


def _captured_at(account_id: str) -> float | None:
    try:
        return LoyalFansSession(session_path(account_id)).read()["captured_at"]
    except ERRORS:
        return None


# The queue already dropped this message twice, and a plain history save would leave it out of the unread count.
async def _hand_over(account_id: str, fan_id: int, rows: list[dict[str, Any]]) -> None:
    import event_transcoder
    from event_transcode_decide import REPLAY

    for row in rows:
        frame = frame_of(row["fromUser"]["id"] == account_id, {"id": fan_id}, row)
        await event_transcoder.transcode({"__account_id": account_id, **frame, REPLAY: True})


async def revenue_tick(account_id: str) -> TickResult:
    import loyalfans_revenue

    return await loyalfans_revenue.run_one_tick(account_id)


def session_blob(*, token: str, user_agent: str, uid: str, slug: str, **_ignored: Any) -> dict[str, str]:
    return {"token": token, "user_agent": user_agent, "uid": uid, "slug": slug}


class _Unsaved:
    def __init__(self, token: str, user_agent: str) -> None:
        self.data = {"token": token, "user_agent": user_agent}

    def fresh(self, *_a: Any) -> dict[str, str]:
        return self.data

    def refresh(self, *_a: Any) -> NoReturn:
        raise SessionDeadError("token_refused")


@contextlib.contextmanager
def _unsaved_client(session: dict[str, str], route: dict[str, Any]):
    client = _on_route(LoyalFansClient, _Unsaved(session["token"], session["user_agent"]), route)
    try:
        yield client
    finally:
        client.http.close()


@contextlib.contextmanager
def _failure_is_refusal():
    try:
        yield
    except (proxies.NoProxyRefused, proxies.EgressRefused):
        raise
    except Exception as e:  # noqa: BLE001 — any failure means the token is not proven
        log.warning("LoyalFans session not proven: %s", type(e).__name__)
        raise SessionRefused(f"LoyalFans did not accept this session: {type(e).__name__}") from None


def _require_creator_id(uid: Any) -> None:
    if not isinstance(uid, str) or re.fullmatch(CREATOR_RULE, uid) is None:
        raise SessionRefused("LoyalFans gave an account id no creator has; nothing saved")


def creator_of(session: dict[str, str], route: dict[str, Any]) -> str:
    with _failure_is_refusal(), _unsaved_client(session, route) as client:
        user = client.identity()
    if user["user_type"] != CREATOR:
        raise SessionRefused(FAN_ACCOUNT)
    _require_creator_id(user["uid"])
    return user["uid"]


def identify(session: dict[str, str], account_id: str = "") -> tuple[dict[str, Any], dict[str, str]]:
    route = proxies.provider_client_proxy(account_id, "LoyalFans session proof") if account_id else {}
    with _unsaved_client(session, route) as client:
        user = client.identity()
        if user["user_type"] == CREATOR:
            client.inbox()
    given = (user.get("display_name"), user.get("name"))
    name = next((" ".join(n.split()) for n in given if isinstance(n, str) and n.strip()), "")
    return ({"id": user["uid"], "name": name[:80],
             "username": user["slug"], "user_type": user["user_type"]},
            session_blob(token=session["token"], user_agent=session["user_agent"], uid=user["uid"], slug=user["slug"]))


def prove(session: dict[str, str], account_id: str = "") -> tuple[dict[str, Any], dict[str, str]]:
    with _failure_is_refusal():
        me, proven = identify(session, account_id)
    if me["user_type"] != CREATOR:
        raise SessionRefused(FAN_ACCOUNT)
    _require_creator_id(me["id"])
    account_registry.ensure_platform(me["id"], KEY)
    return me, proven


def save(session: dict[str, str], me: dict[str, Any], *, nickname: str | None, make_active: bool) -> Path:
    import platforms
    from db import account_purge

    aid = session["uid"]
    _require_creator_id(aid)
    if cell_mode.cells_on():
        proxies.require_proxy(aid, "LoyalFans session ingest")
        account_purge.check_write(aid, require_registered=False)
    if me.get("id") != aid:
        raise SessionRefused(f"proof did not return creator {aid}; nothing written")
    account_registry.ensure_platform(aid, KEY)
    platforms.require_account(aid)
    name = me.get("name") or me.get("username")
    path = session_path(aid)
    with _lock:
        first = not path.parent.exists()
        try:
            with account_registry.session_metadata(aid, platform=KEY, name=name,
                                                   nickname=nickname or name or f"LoyalFans {aid}"):
                loyalfans_session.save(path, **session_blob(**session), now=time.time())
        except BaseException:
            if first:
                with contextlib.suppress(OSError):
                    path.parent.rmdir()
            raise
    drop(aid)
    if make_active:
        account_registry.set_active_account_id(aid)
    return path


class MediaRefused(LoyalFansAPIError):
    pass


def names_media_host(text: str) -> bool:
    plain = _BLANK.sub("", unquote(text)).lower()
    return any(host in plain for host in MEDIA_HOSTS)


def media_url_ok(url: str) -> bool:
    if _BLANK.search(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc in MEDIA_HOSTS


def fetch_media(client: LoyalFansShimClient, url: str, *, timeout: float, headers: dict[str, str] | None = None) -> Any:
    for _ in range(MAX_MEDIA_REDIRECTS + 1):
        if not media_url_ok(url):
            raise MediaRefused("LoyalFans picture redirected to a url not allowed")
        r = client.picture(url, timeout=timeout, headers=headers)
        if not r.is_redirect:
            if r.status_code in (200, 206) and not _MEDIA_TYPE.match(r.headers.get("Content-Type", "")):
                r.close()
                raise MediaRefused("LoyalFans answered something that is no picture")
            return r
        r.close()
        url = urljoin(url, r.headers["Location"])
    raise MediaRefused("LoyalFans picture redirected too many times")
