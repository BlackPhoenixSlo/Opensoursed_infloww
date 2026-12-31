from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Mapping

import requests

import accounts as account_registry
import cell_mode
from platform_metadata import FANVUE
import proxies
import secrets_store
from revenue_tick import TickResult
from side_effect_gate import PLATFORM_LACKS_PREFIX, WRITE_REFUSED_STATUS

_HERE = Path(__file__).resolve().parent
_FANVUE_PKG = _HERE.parent / "fanvue"
if str(_FANVUE_PKG) not in sys.path:
    sys.path.insert(0, str(_FANVUE_PKG))

from fanvue_client import FanvueAPIError as APIError  # noqa: E402,F401
from fanvue_client import (P0, P1, P3, FanvueAppConfigError, FanvueAuthDead, FanvueBlocked, FanvueConflict,  # noqa: E402,F401
                           FanvueCursorLost, FanvueClient, FanvueGrantBusy, FanvueInProgress, FanvueNotFound, FanvueNoteConflict,
                           FanvueRateLimited,
                           FanvueRefused, FanvueUnavailable, FanvueUnreachable, StaticGrant, retry_after, safe_code)
import fanvue_ids  # noqa: E402
from fanvue_ids import UnknownAlias  # noqa: E402
from fanvue_promos import promo_body  # noqa: E402
from fanvue_grant import GrantStore, fence, grant_lock, superseded, token_key_configured  # noqa: E402,F401
from fanvue_poll import CURSOR_FILENAME, FanvuePoller  # noqa: E402
from fanvue_dm import DM_PATH, FanvueMediaNotReady  # noqa: E402,F401
from fanvue_mass import MASS_PATH  # noqa: E402
from fanvue_shim import FanvueShimClient  # noqa: E402,F401
from fanvue_subscribers import renewal_withheld, shown_subscribers  # noqa: E402,F401

Shim = FanvueShimClient

SESSION_FILENAME = FANVUE.session_file
CDN_SUFFIXES = (".fanvue.com",)

transport: Any = None
cdn: Any = None
clock = time.monotonic
sleep = time.sleep
poll_sleep = asyncio.sleep
PRIORITY: contextvars.ContextVar[int] = contextvars.ContextVar("fanvue_admission_priority", default=P1)

_lock = threading.RLock()
_pool: dict[str, FanvueShimClient] = {}

REFRESH_FLOOR_S = 10.0
_refreshed_at: dict[tuple[str, str], float] = {}


def session_path(account_id: str) -> Path:
    return account_registry.account_dir(account_id) / SESSION_FILENAME


def app_keys() -> tuple[str, str] | None:
    if os.environ.get("OI_CELL_MAP") and not token_key_configured():
        return None
    cid, secret = secrets_store.get("FANVUE_CLIENT_ID"), secrets_store.get("FANVUE_CLIENT_SECRET")
    return (cid, secret) if cid and secret else None


@contextlib.contextmanager
def _refresh_scope(account_id: str) -> Iterator[Callable[[], None] | None]:
    if not cell_mode.cells_on() and not os.environ.get("OI_LEGACY_CELL"):
        yield None
        return

    def check_owner() -> None:
        owned = (cell_mode.live_legacy_owner(FANVUE.key, account_id) if os.environ.get("OI_LEGACY_CELL")
                 else cell_mode.live_owner(FANVUE.key, account_id))
        if not owned:
            raise FanvueGrantBusy("POST", "/oauth2/token", None, "not_owner")
        if cell_mode.writes_paused():
            raise FanvueGrantBusy("POST", "/oauth2/token", None, "cell_held")

    with cell_mode.track_writes():
        check_owner()
        yield check_owner


def get_client(account_id: str) -> FanvueShimClient:
    with _lock:
        cached = _pool.get(account_id)
        if cached is not None:
            return cached
        if not session_path(account_id).exists():
            raise FanvueAuthDead("load", "grant", None, "no_grant")
        route = transport if transport is not None else CreatorHTTP(account_id)
        store = GrantStore(session_path(account_id), transport=route, app_keys=app_keys,
                           refresh_scope=lambda: _refresh_scope(account_id))
        client = FanvueShimClient(account_id, transport=route, grant_store=store, http=cdn, clock=clock,
                                  sleep=sleep, priority=PRIORITY.get)
        _pool[account_id] = client
        return client


_session: requests.Session | None = None


class CreatorHTTP(requests.Session):
    def __init__(self, account_id: str):
        super().__init__()
        self.trust_env = False
        self.account_id = account_id

    def request(self, method, url, **kwargs):
        route = proxies.egress(proxies.registry(), self.account_id, platform=FANVUE.key)
        if isinstance(route, proxies.Refuse):
            raise requests.ConnectTimeout("Fanvue egress unavailable")
        kwargs["proxies"] = proxies.proxies_dict_for_requests(route.entry) if isinstance(route, proxies.Proxy) else {}
        try:
            return super().request(method, url, **kwargs)
        except requests.ConnectTimeout:
            raise requests.ConnectTimeout("Fanvue egress connect timed out") from None
        except requests.RequestException:
            raise requests.ConnectionError("Fanvue egress request failed") from None


def http() -> Any:
    global _session
    with _lock:
        if transport is not None:
            return transport
        if _session is None:
            _session = requests.Session()
        return _session


def prove(tokens: Mapping[str, Any], client_id: str) -> dict[str, str]:
    api = FanvueClient(StaticGrant(str(tokens["access_token"]), client_id), http(), creator="consent-link",
                       clock=clock, sleep=sleep, priority=lambda: P0)
    me = api.request("GET", "/v1/users/me")
    uid = str(me.get("uuid") or "")
    if not account_registry.UUID_SHAPE.fullmatch(uid) or uid != uid.lower():
        raise ValueError("Fanvue answered a creator id that is not a canonical uuid")
    roles = me.get("roles", ["creator"])
    if me.get("isCreator") is not True or not isinstance(roles, list) or "creator" not in roles:
        raise NotACreator("the consenting Fanvue account is not a creator")
    return {"uuid": uid, "handle": str(me.get("handle") or "")}


class NotACreator(Exception):
    pass


class RelinkRaced(RuntimeError):
    pass


ANY_FENCE = object()


def save(tokens: Mapping[str, Any], me: Mapping[str, str], *, client_id: str, make_active: bool = True,
         expect: object = ANY_FENCE, check_owner: Callable[[], None] | None = None) -> Path:
    account_id = me["uuid"]
    path = session_path(account_id)
    adir = account_registry.account_dir(account_id)
    with grant_lock(path):
        if check_owner is not None:
            check_owner()
        if expect is not ANY_FENCE and grant_fence(account_id) != expect:
            raise RelinkRaced("the creator was relinked or deleted while this consent was open")
        new_dir = not adir.exists()
        meta = adir / "meta.json"
        fresh = not meta.exists()
        prior = None if fresh else meta.read_bytes()
        named = account_registry.load_meta(account_id) is not None
        try:
            if fresh:
                adir.mkdir(parents=True, exist_ok=True)
                os.close(os.open(meta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            account_registry.upsert_account(account_id, platform="fanvue", name=me["handle"] or None,
                                            nickname=None if named else me["handle"] or f"Fanvue {account_id}")
            os.chmod(meta, 0o600)
            written = GrantStore(path).write_next(dict(tokens), client_id)
            saved = GrantStore(path).load()
            if saved.generation != written.generation or saved.tokens.refresh_token != tokens["refresh_token"]:
                raise RuntimeError("the saved Fanvue grant did not read back")
        except BaseException:
            if new_dir:
                shutil.rmtree(adir, ignore_errors=True)
            elif fresh:
                meta.unlink(missing_ok=True)
            else:
                meta.write_bytes(prior)
            raise
        if make_active:
            account_registry.set_active_account_id(account_id)
    return path


def set_admission_priority(lane: str) -> Callable[[], None]:
    token = PRIORITY.set({"user": P0, "automation": P1, "background": P3}[lane])
    return lambda: PRIORITY.reset(token)


def pre_send_refused(exc: BaseException) -> bool:
    return (isinstance(exc, FanvueRateLimited) and exc.status is None and exc.code in ("admission", "admission_shed")) or (
        isinstance(exc, FanvueUnreachable) and isinstance(exc.__cause__, requests.ConnectTimeout)
    )


def refresh_honoured(account_id: str, path: str) -> float | None:
    now = clock()
    with _lock:
        last = _refreshed_at.get((account_id, path))
        if last is not None and now - last < REFRESH_FLOOR_S:
            return None
        if len(_refreshed_at) >= 4096:
            for key in [k for k, at in _refreshed_at.items() if now - at >= REFRESH_FLOOR_S]:
                del _refreshed_at[key]
        _refreshed_at[(account_id, path)] = now
        return now


def refresh_forget(account_id: str, path: str, at: float | None = None) -> None:
    with _lock:
        if at is None or _refreshed_at.get((account_id, path)) == at:
            _refreshed_at.pop((account_id, path), None)


def drop(account_id: str | None = None, *, only: FanvueShimClient | None = None) -> bool:
    with _lock:
        if account_id is None:
            _pool.clear()
        elif only is not None and _pool.get(account_id) not in (None, only):
            return False
        else:
            _pool.pop(account_id, None)
    return True


def forget_account(account_id: str) -> None:
    fanvue_ids.forget(account_id)


KEY_LOSS = frozenset({"unknown_key", "decrypt_failed"})


def key_restored(account_id: str) -> bool:
    try:
        return GrantStore(session_path(account_id)).load().dead_at is None
    except Exception:  # noqa: BLE001
        return False


@contextlib.asynccontextmanager
async def _grant_held(account_id: str) -> AsyncIterator[None]:
    held, release, failed = threading.Event(), threading.Event(), []

    def hold() -> None:
        try:
            with grant_lock(session_path(account_id)):
                held.set()
                release.wait()
        except BaseException as e:  # noqa: BLE001
            failed.append(e)
            held.set()

    threading.Thread(target=hold, daemon=True, name=f"fanvue-grant-held-{account_id}").start()
    try:
        await asyncio.to_thread(held.wait)
        if failed:
            raise failed[0]
        yield
    finally:
        release.set()


async def clear_key_loss(account_id: str) -> bool:
    import account_health

    async with _grant_held(account_id):
        return await asyncio.to_thread(key_restored, account_id) and \
            await account_health.clear_session_dead(account_id, reasons=KEY_LOSS)


def grant_fence(account_id: str) -> tuple[str, int] | None:
    return fence(session_path(account_id))


def delete(account_id: str, held: tuple[str, int] | None) -> bool:
    with grant_lock(session_path(account_id)):
        gone = not account_registry.account_dir(account_id).exists()
        if not gone and grant_fence(account_id) != held:
            return False
        drop(account_id)
        return gone or account_registry.delete_account(account_id)


FANVUE_FIELD_GAPS = frozenset(f"{PLATFORM_LACKS_PREFIX}{name}" for name in (
    "dynamic_lists", "chat_row_price", "send_eligibility", "message_price", "verified_badge", "profile_location",
    "profile_website", "online_visibility", "tips_toggle", "can_earn"))

ERRORS: tuple[type[Exception], ...] = (APIError, UnknownAlias)
PRE_SEND_REFUSALS: tuple[type[Exception], ...] = (FanvueRefused, UnknownAlias, FanvueMediaNotReady)

NATIVE_TRIGGERS: Mapping[tuple[str, str | None], tuple[str, ...]] = {
    ("send_welcome", "subscribed"): ("new_subscriber", "new_free_trial"),
    ("send_welcome", "followed"): ("new_follower",),
    ("resubscribe_message", None): ("re_subscribed",),
    ("expiry_message", None): ("subscription_canceled", "free_trial_ending"),
    ("purchase_followup", None): ("new_purchase",),
}

_RETRY_AFTER_MAX_S = 120

REAUTH_REQUIRED = {"error": "reauth_required", "message": "Reconnect Fanvue"}
UNREACHABLE = {"error": "fanvue_unreachable", "message": "Can't reach Fanvue right now"}


_BUSY_MEDIA = "Fanvue is still processing this media, try again in a minute"
_PARTIAL_LIST = "Couldn't read the whole list on Fanvue. Try again."
_NOT_PREPARED = "Couldn't prepare this message. Nothing was sent."
_MESSAGES = {
    "rate_limited": "Fanvue is busy, try again in a minute",
    "unavailable": "Fanvue is unavailable right now, try again soon",
    "note_moving": "The fan's note keeps changing on Fanvue, try again",
    "media_created": _BUSY_MEDIA,
    "media_processing": _BUSY_MEDIA,
    "media_error": "Fanvue couldn't process this media",
    "unknown_alias": "This isn't on this creator's Fanvue anymore. Refresh the page.",
    "not_found": "Not found on Fanvue",
    "upstream_error": "Fanvue returned an error",
    "no_message_uuid": "Fanvue may have sent this. Check the chat before sending again.",
    "no_mass_uuid": "Fanvue may have sent this. Check sent mass messages before sending again.",
    "dynamic_list_unavailable": _PARTIAL_LIST,
    "subscriber_page_incomplete": _PARTIAL_LIST,
    "subscriber_without_uuid": _PARTIAL_LIST,
    "walk_cursor_cycle": "Couldn't read all of it from Fanvue. Try again.",
    "walk_page_cap": "This is too much to read from Fanvue in one go.",
    "preparation_failed": _NOT_PREPARED,
    "op_body_mismatch": _NOT_PREPARED,
}
_MAY_HAVE_SENT = {DM_PATH: "no_message_uuid", MASS_PATH: "no_mass_uuid"}


def _upstream(status: int | None, code: str | None, fallback: str) -> dict[str, Any]:
    body = code or fallback
    return {"upstream_status": status, "upstream_body": body, "message": _MESSAGES.get(body, _MESSAGES[fallback])}


def retry_after_s(raw: object) -> int:
    return max(1, min(_RETRY_AFTER_MAX_S, int(retry_after(raw))))


def _send_error(exc: Any, code: str | None) -> dict[str, Any] | None:
    accepted = _MAY_HAVE_SENT.get(exc.path_template) if exc.method == "POST" else None
    if accepted is None:
        return None
    unreachable = isinstance(exc, FanvueUnreachable)
    if unreachable and pre_send_refused(exc):
        return {**UNREACHABLE, "upstream_status": "proxy_unreachable"}
    if unreachable or isinstance(exc, FanvueInProgress) or code == accepted or (
            isinstance(exc.status, int) and exc.status >= 500):
        return {**_upstream(exc.status, code, "upstream_error"), "message": _MESSAGES[accepted],
                "op_state": "uncertain"}
    return None


def http_error(exc: Exception) -> tuple[int, dict[str, Any], dict[str, str]]:
    if isinstance(exc, FanvueRefused):
        return exc.status_code, {"detail": exc.reason}, {}
    if isinstance(exc, FanvueConflict):
        return exc.status_code, {"detail": {"error": exc.error, "message": exc.message}}, {}
    if isinstance(exc, UnknownAlias):
        return 404, {"detail": _upstream(404, None, "unknown_alias")}, {}
    if isinstance(exc, FanvueAuthDead):
        return 502, {"detail": REAUTH_REQUIRED}, {}
    if isinstance(exc, FanvueAppConfigError):
        return 503, {"detail": {"error": "fanvue_app_not_configured",
                                "message": "The Fanvue app is not configured on this Relay"}}, {}
    code = safe_code(getattr(exc, "code", None))
    if (detail := _send_error(exc, code)) is not None:
        return 502, {"detail": detail}, {}
    if isinstance(exc, FanvueUnreachable):
        return 502, {"detail": UNREACHABLE}, {}
    if isinstance(exc, (FanvueRateLimited, FanvueUnavailable)):
        fallback = "rate_limited" if isinstance(exc, FanvueRateLimited) else "unavailable"
        dm_not_sent = (exc.method, exc.path_template) == ("POST", DM_PATH) and pre_send_refused(exc)
        return 503, {"detail": _upstream(429 if dm_not_sent else exc.status, code, fallback)}, \
            {"Retry-After": str(retry_after_s(exc.retry_after))}
    if isinstance(exc, FanvueNotFound):
        return 404, {"detail": _upstream(404, code, "not_found")}, {}
    status = getattr(exc, "status", None)
    return 502, {"detail": _upstream(status if isinstance(status, int) else None, code, "upstream_error")}, {}


def promo_terms_refusal(terms: Mapping[str, Any]) -> str | None:
    try:
        promo_body(**terms)
    except FanvueRefused as e:
        return e.reason
    except (TypeError, ValueError):
        return None
    return None


def rejected(exc: BaseException) -> tuple[str, float | None] | None:
    if not isinstance(exc, APIError) or isinstance(exc, (FanvueInProgress, FanvueRefused, FanvueConflict)):
        return None
    status = exc.status
    if pre_send_refused(exc):
        return "not_sent", retry_after_s(exc.retry_after) if exc.retry_after else None
    if isinstance(status, int) and 400 <= status < 500:
        return f"http_{status}", retry_after_s(exc.retry_after) if status == 429 else None
    return None


def poller(account_id: str) -> FanvuePoller | None:
    from of_ws import _LIVE_PUMPS

    p = _LIVE_PUMPS.get(account_id)
    return p if isinstance(p, FanvuePoller) else None


def write_refused(exc: BaseException) -> bool:
    return isinstance(exc, (FanvueRefused, FanvueNoteConflict, UnknownAlias)) or (
        isinstance(exc, APIError) and exc.status in WRITE_REFUSED_STATUS)


def ws(client: FanvueShimClient) -> FanvuePoller:
    import events_persist
    import read_flip

    aid = client.account_id
    return FanvuePoller(client, clock=clock, sleep=poll_sleep, priority=PRIORITY, dead_error=_session_dead,
                        cursor_path=account_registry.account_dir(aid) / CURSOR_FILENAME,
                        committed=lambda ids: events_persist.committed(aid, ids),
                        in_flight=lambda: events_persist.queued_message_ids(aid),
                        history=lambda fan, rows: save_history(aid, fan, rows),
                        read_state=lambda: read_flip.snapshot(aid), gone=lambda fans: unsend_gone(aid, fans),
                        retry=lambda: retry_unapplied(aid))


async def retry_unapplied(account_id: str) -> int:
    import fanvue_webhook_api

    return await fanvue_webhook_api.retry_unapplied(account_id)


async def unsend_gone(account_id: str, fans: dict[int, int]) -> None:
    import fanvue_webhook_api

    await fanvue_webhook_api.unsend_gone(account_id, fans)


async def save_history(account_id: str, fan_id: int, rows: list[dict]) -> None:
    from automations.scrape_chats import save_thread_page

    await save_thread_page(account_id, fan_id, account_id, rows)


def session_dead_reason(exc: BaseException) -> str | None:
    if not isinstance(exc, FanvueAuthDead) or superseded(exc):
        return None
    return safe_code(exc.code) or "reauth_required"


def _session_dead(exc: BaseException) -> BaseException | None:
    import account_health
    from of_ws import SessionDead

    reason = account_health.is_session_dead_error(exc)
    return SessionDead(reason, account_health.still_current(exc)) if reason else None


async def revenue_tick(account_id: str) -> TickResult:
    import fanvue_revenue

    return await fanvue_revenue.run_one_tick(account_id)


def check_fan(account_id: str, fan_id: int) -> None:
    fanvue_ids.to_uuid(account_id, "fan", fan_id)


def check_sendable(*, media_files: Any = None, price: Any = 0, previews: Any = None) -> None:
    if reason := Shim.paid_refusal(media_files, price, previews):
        raise FanvueRefused(reason.removeprefix(FanvueRefused.prefix))
