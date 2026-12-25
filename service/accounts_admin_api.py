from __future__ import annotations

import asyncio
import json
import logging
import os
import time as _time_mod
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import account_health
import accounts as account_registry
import cell_mode
import client_pool
import etag_wire
import leak_cells
import left_creators
import live_rev
import proxies as proxy_registry
import proxy_health
import relay_cache
import sales_archive
import shared_refresher
import side_effect_gate
import sign_rules
import split_inbox
import unread_total_decide
import watch_decide
from audit_log import credential_write
from auth import assert_account_owned, get_request_token, require_actor_account_ids
from chat_window import held_window as held_window, patch_window as patch_window, provisional_window
from chatters import get_request_chatter as _get_request_chatter
from db import account_purge
from relay_host import assemble_chats_page as _assemble_chats_page
from relay_host import chats_window_fetched_at as _chats_window_fetched_at
from relay_host import get_request_user as _get_request_user
from relay_host import flag_dead_session as _flag_dead_session
from relay_host import invalidate_client as _invalidate_client
from relay_host import kick_db_sync as _kick_db_sync
from relay_host import list_chats_ttl
from relay_host import load_client as _load_client
from relay_host import post_bootstrap_hooks
from relay_host import roster_window_max_age_s
from relay_host import server_module_name
from relay_host import spawn_bg as _spawn_bg
from relay_host import stop_account_pump as _stop_account_pump
from tenant_keys import owners_of

log = logging.getLogger("of-relay")

router = APIRouter()

_CELLS = bool(os.environ.get("OI_CELL_MAP"))



def owned_account_ids() -> list[str]:
    ids = require_actor_account_ids()
    if ids is None:
        return []
    return [str(a["id"]) for a in account_registry.list_accounts() if a.get("id") in ids]


@router.post("/admin/reload-session")
def reload_session(account_id: str | None = Query(None)) -> dict[str, Any]:
    """Hot-swap an account's OFClient (re-read its latest session from disk).
    `account_id` defaults to the currently-active account."""
    aid = account_id or account_registry.get_active_account_id()
    if not aid:
        raise HTTPException(status_code=503, detail="no active account")
    # The resolved id, not just the query's: the default is relay-wide and may be another Agency's Creator.
    assert_account_owned(aid)
    _invalidate_client(aid)
    c = _load_client(aid)
    return {"ok": True, "account_id": aid, "user_id": c.user_id, "x_of_rev": c.x_of_rev}


@router.get("/admin/rev/live")
def admin_rev_live() -> dict[str, Any]:
    """OF's live build (`x-of-rev`) as the relay last saw it on OF's own API
    responses (live_rev.py), plus the last central sign-rule refresh. The
    founder's OF Manager mirror-freshness banner reads `live_rev`. A session
    captured at an older build keeps working, so nothing here flags sessions."""
    live_snap = live_rev.get()
    return {
        "live_rev": live_snap.get("rev"),
        "live_fetched_at": live_snap.get("fetched_at"),
        "sign_rules": sign_rules.last(),
    }


class _BootstrapBody(BaseModel):
    mode: str = Field(..., description="'paste-curl'")
    curl: str | None = Field(None, description="Required for mode=paste-curl — `curl …` from DevTools")
    static_param_override: str | None = Field(None, description="Optional override for an unfamiliar OF revision")
    account_id: str | None = Field(None, description="Hint: re-capture for this account (uses its stored proxy)")
    nickname: str | None = Field(None, description="Friendly label persisted to the account meta")
    make_active: bool = Field(True, description="Flip the relay's active account to the newly-captured one")


@router.post("/admin/session/bootstrap")
def bootstrap_session(request: Request, body: _BootstrapBody = Body(...)) -> dict[str, Any]:
    """Set up an OF session. Mode:

    - **paste-curl**: paste a `curl ...` command copied from DevTools
      (right-click a `/api2/v2/*` request → Copy as cURL). We extract
      cookies + signed-header sample, fetch 2313.js, derive rules.

    Each captured session is written into its account's directory
    (sessions/accounts/<user_id>/). Pass `account_id` to re-capture an
    existing one.
    `nickname` is the friendly label shown in the UI switcher."""
    import session_bootstrap
    try:
        if body.mode == "paste-curl":
            if not body.curl:
                raise HTTPException(status_code=400, detail="curl text required for paste-curl")
            parsed = session_bootstrap.parse_curl(body.curl)
            parsed_uid = parsed["headers"].get("user-id")
            named = request.headers.get("x-account-id")
            if parsed_uid and named and str(parsed_uid) != str(named):
                raise HTTPException(status_code=403, detail="not your account")
            if parsed_uid and body.account_id and str(parsed_uid) != str(body.account_id):
                raise HTTPException(status_code=400, detail="curl account_id does not match requested account_id")
            _assert_paste_allowed(parsed_uid, platform="onlyfans")
            uid = str(parsed_uid) if parsed_uid else ""
            intake_of = (
                bool(uid)
                and bool(os.environ.get("OI_CELL_MAP"))
                and cell_mode.is_intake()
                and _first_login(uid, "onlyfans")
                and (proxy_registry.get_for_account(uid) is not None or bool(proxy_registry.pool_entries()))
            )
            if intake_of:
                import creator_reservations
                import proxy_health
                import remote_login
                reserved = False
                saved = False
                try:
                    with remote_login.hold_proven(uid):
                        creator_reservations.admit(uid, "onlyfans")
                        reserved = True
                        with (
                            account_registry.platform_admission(uid, "onlyfans"),
                            proxy_registry.provisional_binding(uid, "onlyfans"),
                        ):
                            with proxy_registry.check_intake_binding(uid):
                                if proxy_registry.get_for_account(uid) is None:
                                    proxy_health.assign_pool(uid)
                            with proxy_registry.hold_intake_binding(uid):
                                path = session_bootstrap.from_request(
                                    parsed,
                                    static_param_override=body.static_param_override,
                                    account_id=body.account_id, nickname=body.nickname,
                                    make_active=body.make_active,
                                )
                                saved = True
                except (remote_login.RemoteLoginConflict, proxy_registry.BindingConflict, LookupError) as e:
                    raise HTTPException(status_code=409, detail=str(e))
                finally:
                    if reserved and not saved:
                        creator_reservations.release_on_control("onlyfans", uid)
            else:
                path = session_bootstrap.from_request(
                    parsed,
                    static_param_override=body.static_param_override,
                    account_id=body.account_id, nickname=body.nickname,
                    make_active=body.make_active,
                )
        else:
            raise HTTPException(status_code=400, detail=f"unknown mode: {body.mode}")
    except session_bootstrap.CurlParseError as e:
        raise HTTPException(status_code=400, detail=f"curl parse error: {e}")
    except account_registry.AccountConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except (HTTPException, account_purge.AccountWriteConflict, proxy_registry.NoProxyRefused):
        raise
    except Exception as e:
        log.exception("bootstrap failed")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")

    actual_aid = path.parent.name
    c = post_bootstrap_hooks(actual_aid)
    return {
        "ok": True,
        "session_file": path.name,
        "account_id": actual_aid,
        "user_id": c.user_id,
        "x_of_rev": c.x_of_rev,
    }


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


@router.post("/admin/session/fansly", dependencies=[Depends(credential_write)])
def bootstrap_fansly_session(body: _FanslySessionBody = Body(...)) -> dict[str, Any]:
    """Register a Fansly account from a captured session blob.

    The Fansly twin of /admin/session/bootstrap's paste-curl mode — but there
    is no curl and no signing to derive: the session is a small JSON blob the
    extension lifts out of the fansly.com tab. Nothing is written until the
    token's own `me()` answers as `accountId` (else 400) and the id is no other
    Platform's Creator (else 409); then the blob lands beside the OF accounts,
    the meta gets platform="fansly" + the creator's display name, and the same
    post_bootstrap_hooks the OF path runs evict, reload and restart the pump."""
    import fansly_backend

    account_id = str(body.accountId)
    session = fansly_backend.session_blob(
        token=body.token, session_id=body.id, account_id=account_id, device_id=body.device_id,
        user_agent=body.user_agent, accept_language=body.accept_language, check_key=body.check_key,
    )
    return _link_pasted("fansly", fansly_backend, session, account_id,
                        nickname=body.nickname, make_active=body.make_active)


def _assert_paste_allowed(account_id: str | None, *, platform: str = "onlyfans") -> None:
    if not account_id:
        return
    import auth
    user = auth.get_request_user()
    if user is None or user.is_admin:
        return
    aid = str(account_id)
    import creator_takeover
    from agency_copy import db_path
    from db.engine import sync_database_url
    db_file = db_path(sync_database_url())
    if os.environ.get("OI_CELL_MAP"):
        if aid in user.account_ids:
            return
        import left_creators
        if left_creators.readding(aid, platform, user.id):
            return
        if creator_takeover.holders_of(db_file, aid):
            raise HTTPException(status_code=403, detail="not your account")
        return
    if not creator_takeover.can_paste(db_file, aid, user.id):
        raise HTTPException(status_code=403, detail="not your account")


def _first_login(account_id: str, platform_key: str) -> bool:
    return not account_registry.is_account(account_id) or (
        account_registry.get_platform(account_id) == platform_key
        and account_registry.session_saved_at(account_id, platform_key) is None)


def _link_pasted(platform_key: str, backend, session: dict, account_id: str, *, nickname: str | None,
                 make_active: bool) -> dict[str, Any]:
    import creator_reservations
    import proxy_health
    import remote_login

    _assert_paste_allowed(account_id, platform=platform_key)
    intake_bind = (
        bool(os.environ.get("OI_CELL_MAP"))
        and cell_mode.is_intake()
        and _first_login(account_id, platform_key)
        and (proxy_registry.get_for_account(account_id) is not None or bool(proxy_registry.pool_entries()))
    )
    if not intake_bind and cell_mode.cells_on():
        proxy_registry.require_proxy(account_id, "session ingest")
    reserved = False
    saved = False
    try:
        if intake_bind:
            with remote_login.hold_proven(account_id):
                creator_reservations.admit(account_id, platform_key)
                reserved = True
                with (
                    account_registry.platform_admission(account_id, platform_key),
                    proxy_registry.provisional_binding(account_id, platform_key),
                ):
                    with proxy_registry.check_intake_binding(account_id):
                        if proxy_registry.get_for_account(account_id) is None:
                            proxy_health.assign_pool(account_id)
                    me, session = backend.prove(session)
                    with proxy_registry.hold_intake_binding(account_id):
                        backend.save(session, me, nickname=nickname, make_active=make_active)
                        saved = True
        else:
            me, session = backend.prove(session)
            with remote_login.hold_proven(account_id):
                backend.save(session, me, nickname=nickname, make_active=make_active)
                saved = True
    except account_registry.NotAnAccountId as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (account_registry.AccountConflict, remote_login.RemoteLoginConflict,
            proxy_registry.BindingConflict, LookupError) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except backend.SessionRefused as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        if reserved and not saved:
            creator_reservations.release_on_control(platform_key, account_id)

    post_bootstrap_hooks(account_id)

    return {"ok": True, "account_id": account_id, "platform": platform_key,
            "name": me.get("name") or me.get("username")}


class _PrivacySessionBody(BaseModel):
    token: str = Field(..., description="privacy.com.br session JWT")
    accountId: str = Field(..., description="the creator account id (ours)")
    user_agent: str = Field(..., description="the capturing browser's user agent")
    nickname: str | None = Field(None, description="friendly label for the switcher")
    make_active: bool = Field(True)


@router.post("/admin/session/privacy", dependencies=[Depends(credential_write)])
def bootstrap_privacy_session(body: _PrivacySessionBody = Body(...)) -> dict[str, Any]:
    import privacy_backend

    account_id = str(body.accountId)
    session = privacy_backend.session_blob(token=body.token)
    try:
        token_id = privacy_backend.creator_id(session)
    except privacy_backend.SessionRefused as e:
        raise HTTPException(status_code=400, detail=str(e))
    if token_id != account_id:
        raise HTTPException(status_code=400,
                            detail=f"this session belongs to privacy.com.br account {token_id}, not {account_id}")
    return _link_pasted(privacy_backend.KEY, privacy_backend, session, account_id,
                        nickname=body.nickname, make_active=body.make_active)



@router.get("/admin/accounts")
async def admin_accounts_list(response: Response) -> dict[str, Any]:
    """List every account the signed-in user owns + the currently-active one
    (clamped to the user's set). The UI populates its switcher from this.

    Account lists are PER-PRINCIPAL and must never be cached — a response
    fetched in one auth state must not be replayed in another — hence
    `no-store`. An UNauthenticated caller gets an EMPTY list, never the full
    multi-tenant registry: that fallback used to leak every owner's models,
    get cached by the client, and then 403 on save ("account X is not one of
    yours"). Sign in to get the real, `user_accounts`-scoped list.

    `watchers`: the caller's watcher accounts (`role` "watcher", a fan account
    that reads what the Creators send), never in `accounts` (every sending / automation
    surface reads `accounts`), with the same fields as a Creator so Manage
    creators can edit one and OF Manager can browse as it. A watcher is never
    `active_account_id`."""
    response.headers["Cache-Control"] = "no-store"
    user = _get_request_user()
    if user is None:
        # Anonymous: expose nothing; leaking the registry here poisoned client caches across owners.
        return {"accounts": [], "active_account_id": None, "watchers": []}
    tok = get_request_token()
    ro = (tok is not None and tok[2] != "full") or cell_mode.front()
    mine = [a for a in account_registry.list_accounts(include_watchers=True) if a.get("id") in user.account_ids]
    all_accounts = [a for a in mine if a.get("role") != account_registry.ROLE_WATCHER]
    watchers = [a for a in mine if a.get("role") == account_registry.ROLE_WATCHER]
    try:
        dead = await account_health.dead_session_map()
        off = await account_health.deactivated_ids()
    except Exception:
        log.exception("dead_session_map failed")
        dead, off = {}, set()
    bad = proxy_health.bad_reasons()
    for a in all_accounts + watchers:
        health = dead.get(a.get("id"), account_health.NO_DEAD_SESSION)
        a["session_dead_at"] = health.at
        a["session_dead_reason"] = health.reason
        a["is_active"] = a.get("id") not in off
        a["in_reports"] = account_registry.in_reports(a, off, dead)
        reason = bad.get((proxy_registry.get_for_account(a["id"]) or {}).get("label")) if bad else None
        a["proxy_down"] = reason is not None
        if reason:
            a["proxy_bad_reason"] = reason
    if shared_refresher.ENABLED:
        for a in all_accounts:
            a["freshness"] = shared_refresher.snapshot(a["id"])
    for a in all_accounts:
        if granted := side_effect_gate.granted_live_checks(a["id"]):
            a["live_check"] = granted
    active = account_registry.get_stored_active_account_id() if ro else account_registry.get_active_account_id()
    if active not in {a.get("id") for a in all_accounts}:
        active = all_accounts[0]["id"] if all_accounts else None
    return {
        "accounts": all_accounts,
        "active_account_id": active,
        "watchers": watchers,
    }


# Badge window must equal the inbox first page (same list_chats entry); local chats (phantom rows, drifting unread_count), deep scans and filter=unread all disagreed.
ROSTER_COUNT_TTL_S = 300.0
_roster_last: dict[str, dict[str, int]] = {}


def _roster_counts_from_rows(
    rows: list[dict[str, Any]], exclude: frozenset[int] | set[int] = frozenset(),
) -> dict[str, int]:
    # Excluded chat still occupies a window slot (badge parity with the first page) but never counts unread.
    return _window_roster_counts(_window_chats(rows), exclude)


def _window_roster_counts(
    window: list[tuple[Any, dict[str, Any]]], exclude: frozenset[int] | set[int],
) -> dict[str, int]:
    blue = counted = 0
    for fid, ch in window:
        if unread_total_decide.excluded_from_badges(fid, ch, exclude):
            continue
        counted += 1
        if int(ch.get("unreadMessagesCount") or 0) > 0 and ch.get("isMutedNotifications") is not True:
            blue += 1
    out = {"unread": blue}
    if len(window) >= unread_total_decide.WINDOW and blue > 0 and blue == counted:
        out["unread_capped"] = True
    return out


def _window_chats(rows: list[dict[str, Any]]) -> list[tuple[Any, dict[str, Any]]]:
    out: list[tuple[Any, dict[str, Any]]] = []
    seen: set[Any] = set()
    for ch in rows:
        fid = (ch.get("withUser") or {}).get("id")
        if fid is None or fid in seen:
            continue
        if len(seen) >= unread_total_decide.WINDOW:
            break
        seen.add(fid)
        out.append((fid, ch))
    return out


async def _compute_roster_count_of(account_id: str, *, bypass: bool = False) -> dict[str, int]:
    client = await asyncio.to_thread(_load_client, account_id)
    if not bypass:
        # Never fold a window older than the re-read cadence: near-expiry plus the 300s roster TTL serves ~900s-old counts on a WS-dead account.
        fetched_at = _chats_window_fetched_at().get(account_id)
        from of_ws import connected_since
        live_since = connected_since(account_id)
        ws_kept = fetched_at is not None and live_since is not None and fetched_at >= live_since
        if fetched_at is None or (
            not ws_kept and _time_mod.monotonic() - fetched_at > roster_window_max_age_s()
        ):
            bypass = True

    fetched_at = None

    def _fetch_window() -> dict[str, Any]:
        nonlocal fetched_at
        value = _assemble_chats_page(
            client, limit=unread_total_decide.WINDOW, offset=0, order="recent",
        )
        fetched_at = _time_mod.monotonic()
        return {**value, "fetched_at": int(_time_mod.time() * 1000)}

    resp = await relay_cache.get_or_fetch(
        "list_chats", account_id, unread_total_decide.WINDOW_KEY,
        ttl_seconds=list_chats_ttl(),
        fetcher=_fetch_window,
        bypass=bypass,
    )
    if fetched_at is not None and held_window(account_id) is resp:
        _chats_window_fetched_at()[account_id] = fetched_at
    counts = await fold_held_roster_window(account_id, str(client.user_id))
    if counts is None:
        # An invalidation during the list read must also fence the roster cache write-back.
        relay_cache.invalidate("roster_count", account_id)
        return _roster_last.get(account_id, {"unread": 0, "owe_reply": 0, "as_of": 0})
    return counts


async def _window_fold_inputs(aid: str, restored: bool = False,
                              ) -> tuple[frozenset[int], dict | None, list[dict] | None, int]:
    from automations._common import load_of_restricted_ids

    exclude = frozenset(await load_of_restricted_ids(aid))
    resp = held_window(aid) or (provisional_window(aid) if restored else None)
    if resp is None:
        return exclude, None, None, 0
    import read_flip
    resp = await read_flip.mirror_unread(aid, resp)
    return exclude, resp, unread_total_decide.window_rows(resp), resp.get("fetched_at") or 0


async def fold_held_roster_window(account_id: str, me: str, restored: bool = False) -> dict[str, int] | None:
    exclude, resp, rows, as_of = await _window_fold_inputs(account_id, restored)
    if resp is None:
        return None
    window = _fold_registry(account_id, rows, as_of, exclude, me)
    out = {**_window_roster_counts(window, exclude), "owe_reply": await _amber_set(account_id), "as_of": as_of}
    _roster_last[account_id] = out
    return out


OWED_TTL_S = 5.0
AMBER_SETTLE_S = 1.0
_owed_memo: dict[str, tuple[float, int, dict[int, int], str]] = {}
_owe_shown: dict[str, int] = {}
_owed_good: dict[str, tuple[int, dict[int, int], str]] = {}


async def owed_counts(aid: str) -> tuple[int, dict[int, int]]:
    import owed_chats
    cfg = await split_inbox.config(aid)
    split = cfg if cfg["group_count"] > 1 else None
    key = json.dumps(split, sort_keys=True)
    held = _owed_memo.get(aid)
    if held is not None and held[3] == key and _time_mod.monotonic() - held[0] < OWED_TTL_S:
        return held[1], held[2]
    _owed_memo[aid] = token = (float("-inf"), 0, {}, key)
    try:
        n, by_group = await owed_chats.owed_counts(aid, split)
    except Exception:  # noqa: BLE001 — the badge keeps its last count; the next read recounts
        log.warning("owe_db_failed account=%s", aid, exc_info=True)
        good = _owed_good.get(aid)
        if _owed_memo.get(aid) is token:
            _owed_memo.pop(aid, None)
        if good is None or good[2] != key:
            raise
        return good[0], good[1]
    if _owed_memo.get(aid) is token:
        _owed_good[aid] = (n, by_group, key)
        _owed_memo[aid] = (_time_mod.monotonic(), n, by_group, key)
    return n, by_group


async def _amber_set(aid: str) -> int:
    import unread_total
    try:
        n, _ = await owed_counts(aid)
    except Exception:  # noqa: BLE001 — never counted: keep the last shown count, publish nothing
        return int((_roster_last.get(aid) or {}).get("owe_reply") or 0)
    if _owe_shown.get(aid) != n:
        _owe_shown[aid] = n
        log.info("owe_db_count account=%s n=%d", aid, n)
    if unread_total.ENABLED:
        unread_total.set_amber(aid, n, int(_time_mod.time() * 1000))
    return n


_amber_ctx: dict[str, tuple[str, frozenset[int]]] = {}
_amber_due: set[str] = set()


def amber_creator_id(aid: str) -> str | None:
    ctx = _amber_ctx.get(aid)
    return None if ctx is None else ctx[0]


def amber_refresh(account_id: str) -> None:
    import unread_total
    aid = str(account_id)
    _owed_memo.pop(aid, None)
    if aid in _amber_due or aid not in _amber_ctx or not unread_total.ENABLED:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _amber_due.add(aid)
    loop.create_task(_amber_refresh(aid))


async def _amber_refresh(aid: str) -> int | None:
    try:
        try:
            await asyncio.sleep(AMBER_SETTLE_S)
        finally:
            _amber_due.discard(aid)
        _owed_memo.pop(aid, None)
        n = await _amber_set(aid)
        held = relay_cache.peek("roster_count", aid, ())
        if isinstance(held, dict) and held.get("owe_reply") != n:
            relay_cache.patch("roster_count", aid, lambda _ex, v: {**v, "owe_reply": n} if isinstance(v, dict) else v)
        if aid in _roster_last:
            _roster_last[aid] = {**_roster_last[aid], "owe_reply": n}
        return n
    except Exception:  # noqa: BLE001 — the change already happened; the next fold recounts
        log.warning("owe_db_failed account=%s", aid, exc_info=True)
        return None


async def fold_restored_windows() -> int:
    from automations._common import warm_of_restricted_ids
    candidates = [
        str(a["id"]) for a in account_registry.list_accounts()
        if provisional_window(str(a["id"])) is not None and str(a["id"]) not in _amber_ctx
    ]
    if candidates:
        await warm_of_restricted_ids(candidates)
    n = 0
    for aid in candidates:
        if provisional_window(aid) is None or aid in _amber_ctx:
            continue
        try:
            n += await fold_held_roster_window(aid, aid, restored=True) is not None
        except Exception:  # noqa: BLE001 — that Creator's badges wait for its first list read
            log.warning("restored_fold_failed account=%s", aid, exc_info=True)
    return n


def _fold_registry(
    aid: str, rows: list[dict[str, Any]] | None, as_of: int, exclude: frozenset[int], me: str | None = None,
) -> list[tuple[Any, dict[str, Any]]]:
    import badge_reads
    window = _window_chats(rows) if rows is not None else []
    badge_reads.rescore(aid, rows, exclude, as_of)
    if me is not None:
        _amber_ctx[aid] = (me, exclude)
    elif aid in _amber_ctx:
        _amber_ctx[aid] = (_amber_ctx[aid][0], exclude)
    return window


async def restrict_refresh(account_id: str) -> None:
    aid = str(account_id)
    try:
        exclude, _, rows, as_of = await _window_fold_inputs(aid)
        _fold_registry(aid, rows, as_of, exclude)
    except Exception:  # noqa: BLE001 — the restrict already landed; the next fold re-reads the registry
        log.warning("restrict_refresh_failed account=%s", aid, exc_info=True)
    amber_refresh(aid)


async def _held_roster_count(account_id: str) -> dict[str, int] | None:
    resp = held_window(account_id)
    if resp is not None and resp.get("fetched_at") is not None:
        try:
            client = await asyncio.to_thread(_load_client, account_id)
            counts = await fold_held_roster_window(account_id, str(client.user_id))
            if counts is not None:
                return counts
        except Exception:  # noqa: BLE001 — no client to fold with: the last-known count
            log.debug("roster-counts: held window not folded for %s", account_id, exc_info=True)
    return _roster_last.get(account_id)


def _principal() -> tuple[str, Any, list[str]] | None:
    user = _get_request_user()
    if user is not None:
        return "user", user, list(user.account_ids or ())
    chatter = _get_request_chatter()
    if chatter is not None:
        return "chatter", chatter, list(chatter.account_ids or ())
    return None


_NOBODY_AFTER_MS = 5 * 60_000


def _roster_etag(out: dict[str, Any]) -> str:
    now = out.get("now")
    watch = out.get("watch")
    basis: dict[str, Any] = {"counts": out.get("counts")}
    if watch is not None:
        basis["watch"] = watch
        if isinstance(now, int):
            nobody = [
                aid for aid, w in sorted(watch.items())
                if w.get("state") == "none" and w.get("waiting_since") is not None
                and now - w["waiting_since"] >= _NOBODY_AFTER_MS
            ]
            if nobody:
                basis["nobody"] = nobody
    if "full_ai" in out:
        basis["full_ai"] = out["full_ai"]
    return etag_wire.weak_etag(json.dumps(basis, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _roster_answer(counts: dict[str, Any], grouped: dict[str, dict[str, Any]] | None = None,
                   watch: dict[str, dict[str, Any]] | None = None,
                   full_ai: list[str] | None = None,
                   response: Response | None = None) -> dict[str, Any]:
    grouped = grouped or {}
    out: dict[str, Any] = {"counts": {aid: grouped[aid] if aid in grouped else _red(aid, c) for aid, c in counts.items()},
                           "now": int(_time_mod.time() * 1000)}
    if watch is not None:
        out["watch"] = watch
    if full_ai is not None:
        out["full_ai"] = full_ai
    if response is not None:
        response.headers["ETag"] = _roster_etag(out)
    return out


async def _full_ai_active_ids(ids: list[str]) -> list[str] | None:
    owned = cell_mode.owned_ids() if _CELLS else None
    scoped = [a for a in ids if owned is None or a in owned]
    if not scoped:
        return []
    try:
        from datetime import datetime
        from sqlalchemy import select
        from ai_reply_inbox import ai_reply_where
        from automation_registry import kind_family
        from db.engine import get_session
        from db.models import AutomationRule, Message
        async with get_session() as s:
            enabled = (await s.execute(select(AutomationRule.account_id).distinct().where(
                AutomationRule.account_id.in_(scoped),
                AutomationRule.kind.in_(kind_family("full_ai_chat")),
                AutomationRule.is_enabled.is_(True),
            ))).scalars().all()
            recent = (await s.execute(select(Message.account_id).distinct().where(
                *ai_reply_where(datetime.utcnow()), Message.account_id.in_(scoped),
            ))).scalars().all()
        return sorted({str(a) for a in enabled} | {str(a) for a in recent})
    except Exception:  # noqa: BLE001 — extra flag must not fail roster counts
        log.warning("roster-counts: full_ai check failed", exc_info=True)
        return None


async def _watch(ids: list[str], principal: tuple[str, Any, list[str]] | None,
                 dead: set[str]) -> dict[str, dict[str, Any]] | None:
    import badge_reads
    import events
    owned = cell_mode.owned_ids() if _CELLS else None
    ids = [a for a in ids if a not in dead and (owned is None or a in owned)]
    try:
        chatter_id = split_inbox.acting_chatter_id()
        kind, who = (principal[0], getattr(principal[1], "id", None)) if principal is not None else (None, None)
        tabs = events.tab_scopes(who if kind == "user" else None, who if kind == "chatter" else None)
        out: dict[str, dict[str, Any]] = {}
        for aid, state in watch_decide.states(tabs, ids).items():
            out[aid] = {"state": state}
            resp = held_window(aid)
            if resp is None:
                continue
            rows = unread_total_decide.window_rows(resp)
            keep = await split_inbox.filter_for(chatter_id, aid)
            if keep is not None:
                rows = [r for r in rows if keep((r.get("withUser") or {}).get("id"))]
            ctx = _amber_ctx.get(aid)
            since = watch_decide.waiting_since(rows, badge_reads.arrivals(aid), resp.get("asked_at"),
                                               ctx[1] if ctx is not None else frozenset())
            if since is not None:
                out[aid]["waiting_since"] = since
        if kind == "user":
            for aid in await _no_chatter(ids):
                out[aid]["no_chatter"] = True
        return out
    except Exception:  # noqa: BLE001 — the marks are extra; the counts must still answer
        log.warning("roster-counts: watch marks failed", exc_info=True)
        return None


async def _no_chatter(ids: list[str]) -> list[str]:
    from datetime import datetime, timedelta
    from sqlalchemy import select
    import read_cache
    from db.engine import get_session
    from db.models import Chatter, ChatterAccountAccess as Grant, ChatterUser, Message, UserAccount
    utables = ("user_accounts", "chatter_users", "chatters", "chatter_account_access")
    ukey = ("no_chatter_unreached", tuple(sorted(set(ids))))
    hit, unreached = read_cache.get(utables, ukey)
    if not hit:
        st = read_cache.stamp(utables)
        async with get_session() as s:
            owners = (await s.execute(select(UserAccount.user_id, UserAccount.account_id)
                                      .where(UserAccount.account_id.in_(ids)))).all()
            links = (await s.execute(select(ChatterUser.chatter_id, ChatterUser.user_id)
                                     .join(Chatter, Chatter.id == ChatterUser.chatter_id)
                                     .where(ChatterUser.user_id.in_({u for u, _ in owners}),
                                            Chatter.is_active.is_(True)))).all()
            grants = (await s.execute(select(Grant.chatter_id, Grant.user_id, Grant.account_id)
                                      .where(Grant.chatter_id.in_({c for c, _ in links})))).all()
        unreached = tuple(sorted(watch_decide.unreached(owners, links, grants)))
        read_cache.store(utables, ukey, unreached, st)
    if not unreached:
        return []
    since = datetime.utcnow() - timedelta(hours=24)
    out = []
    async with get_session() as s:
        for aid in unreached:
            hit = (await s.execute(select(Message.message_id).where(
                Message.account_id == aid, Message.direction == "in", Message.created_at >= since).limit(1))).first()
            if hit is not None:
                out.append(aid)
    return out


async def _group_counts(counts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    chatter_id = split_inbox.acting_chatter_id()
    for aid, count in counts.items():
        cfg = await split_inbox.config(aid)
        if cfg["group_count"] <= 1:
            continue
        resp = held_window(aid)
        ctx = _amber_ctx.get(aid)
        if resp is not None and ctx is not None:
            import read_flip
            resp = await read_flip.mirror_unread(aid, resp)
        window = _window_chats(unread_total_decide.window_rows(resp)) if resp is not None and ctx is not None else None
        exclude = ctx[1] if ctx is not None else frozenset()
        try:
            _, owed = await owed_counts(aid)
        except Exception:  # noqa: BLE001 — never counted: the chip shows unknown, not 0
            owed = None
        groups = {}
        for g in range(1, cfg["group_count"] + 1):
            red = {"unread": None} if window is None else _window_roster_counts(
                [(f, ch) for f, ch in window if split_inbox.group_of(f, cfg) == g], exclude)
            groups[str(g)] = {**red, "owe_reply": None if owed is None else owed.get(g, 0)}
        keep = await split_inbox.filter_for(chatter_id, aid)
        if keep is None:
            out[aid] = {**_red(aid, count), "groups": groups}
            continue
        mine = groups[str(keep.group)]
        out[aid] = {**mine, "as_of": (resp or {}).get("fetched_at") or 0, "groups": {str(keep.group): mine}}
    return out


def _red(account_id: str, count: dict[str, Any]) -> dict[str, Any]:
    import unread_total
    slot = unread_total.snapshot(account_id)
    if slot is None or slot.get("grey") or slot.get("n") is None:
        return count
    return {**{k: v for k, v in count.items() if k != "unread_capped"}, "unread": slot["n"], "as_of": slot["at"]}


@router.get("/admin/accounts/roster-counts")
async def admin_accounts_roster_counts(
    response: Response, bust: str | None = None
) -> dict[str, Any]:
    """Per-model inbox badge counts for the left roster strip.

    Two colors, both straight from OF's live chat list (see
    `_compute_roster_count_of`) so the badge always agrees with the model's own
    inbox header:

      • unread    — OF reports the conversation unread (blue: "fans waiting to be
                    read").
      • owe_reply — read, but the fan spoke last (orange: "seen, not answered").

    Scoped to the signed-in principal's accounts (never the full registry, same as
    /admin/accounts). The principal may be a User (owner) OR a Chatter — a
    chatter sees the badges for the SET UNION of every linked owner's accounts,
    exactly the set its roster strip already renders. Without `bust` every count
    is folded from the Relay's held chat window (kept current by the OF socket),
    so the app's 30 s poll makes no OF call; a model with no held window yet is
    left out until a read (inbox open, App-open warm, refresher, bust) holds one.

    `?bust=<account_id>` force-recomputes ONE model (the just-swapped-to / just-read
    one) so its badge is authoritative the instant the user touches it, instead of
    up to the 5-min cache TTL stale. Only that account re-reads OF; every other
    model still serves from cache, so a swap/hover costs the same one bounded burst
    a cold miss would — not a full-strip rescan. The bust is scoped to the
    principal's own accounts: an id outside `ids` is ignored (no cross-tenant cache
    poisoning), and the path is unchanged so the chatter admin allow-list still
    matches (chatters.py permits GET /admin/accounts/roster-counts)."""
    principal = _principal()
    ids = principal[2] if principal is not None else []
    # Watcher is never read here: a dead-session mark would pause it.
    ids = [a for a in ids if not account_registry.is_watcher(a)]
    if not ids:
        return _roster_answer({}, full_ai=[], response=response)

    async def _one(aid: str, *, bypass: bool = False) -> tuple[str, dict[str, int]]:
        client = client_pool.peek(aid)
        try:
            # Named async closure, not a lambda: get_or_fetch threads sync fetchers and a lambda's coroutine would go unawaited.
            async def _fetch() -> dict[str, int]:
                return await _compute_roster_count_of(aid, bypass=bypass)
            value = await relay_cache.get_or_fetch(
                "roster_count", aid, (),
                ttl_seconds=ROSTER_COUNT_TTL_S,
                fetcher=_fetch,
            )
            return aid, value
        except Exception as e:  # noqa: BLE001 — one bad model must not blank the strip
            log.warning("roster-counts: OF read failed for %s", aid, exc_info=True)
            await _flag_dead_session(aid, e, "roster-counts", client)
            return aid, {"unread": 0, "owe_reply": 0, "as_of": 0}

    dead = set(await account_health.dead_session_map())

    async def _served(aid: str) -> tuple[str, dict[str, int] | None]:
        return aid, await _held_roster_count(aid)

    # Ownership-gated: a crafted bust can't evict another tenant's entry; bypass=True forces a live read and rewarms list_chats page 0.
    if bust and bust in ids:
        if bust in dead:
            held = await _held_roster_count(bust)
            counts = {bust: held} if held is not None else {}
            return _roster_answer(counts, await _group_counts(counts), response=response)
        async def _rewarm() -> dict[str, int]:
            relay_cache.invalidate("roster_count", bust)
            return (await _one(bust, bypass=True))[1]

        import badge_reads
        value = await badge_reads.hover(bust, _rewarm, lambda: _held_roster_count(bust))
        counts = {bust: value} if value is not None else {}
        return _roster_answer(counts, await _group_counts(counts), response=response)

    from automations._common import warm_of_restricted_ids
    await warm_of_restricted_ids(ids)
    pairs = await asyncio.gather(*[_served(a) for a in ids])
    counts = {aid: c for aid, c in pairs if c is not None}
    return _roster_answer(counts, await _group_counts(counts),
                          await _watch(ids, principal, dead),
                          await _full_ai_active_ids(ids), response=response)


async def rewarm_roster_count(account_id: str) -> dict[str, int]:
    relay_cache.invalidate("roster_count", account_id)

    async def _fetch() -> dict[str, int]:
        return await _compute_roster_count_of(account_id, bypass=True)
    return await relay_cache.get_or_fetch("roster_count", account_id, (), ttl_seconds=ROSTER_COUNT_TTL_S,
                                          fetcher=_fetch)


_VIEW_LEASE_MAX_IDS = 200


async def _select_refresh(account_id: str) -> None:
    import of_call_counter
    import purchase_poll
    with of_call_counter.caller("select_refresh"):
        await purchase_poll.poll_now(account_id)


class _ViewLeaseBody(BaseModel):
    tab: str = Field(min_length=1, max_length=64)
    account_ids: list[str] = Field(max_length=_VIEW_LEASE_MAX_IDS)
    selected: str | None = None
    opened: bool = False


@router.post("/admin/view-lease")
async def admin_view_lease(body: _ViewLeaseBody = Body(...)) -> dict[str, Any]:
    """Renew this tab's View lease: the Creators it shows now (`view_lease`). Owner or chatter
    session, no X-Account-Id. Ids outside the principal's Creators, and watchers, are dropped
    silently (as roster-counts), re-filtered on every renewal; `selected` is leased too; no ids and
    no `selected` releases the tab; no wildcard. A changed `selected`, or one nobody leased before, gets one purchases
    poll now (`purchase_poll.poll_now`, Caller kind `select_refresh`), in the background, unless a poll started
    within SELECT_MIN_AGE_S (ok or not); its exit's next paced read waits GAP_S (`app_open_warm.note_read`). Any other
    Creator nobody leased before gets the same poll through `app_open_warm`'s one per-exit gate (`pace`, shared with
    every renewal and warm), unless `app_open_warm.current` (a poll started within PURCHASES_POLL_FAST_S or warmed
    within APP_OPEN_WARM_REUSE_S) or the post is `opened` (the warm reads it, leased first, same gate)
    (`view_lease.refresh_plan`).
    `opened` (a document load's first renewal) also starts the App-open warm of every Creator the
    principal can access (`app_open_warm.start`; the Select-refreshed ones count as warmed); `warm` answers
    started | reused | none, "none" unless `opened`. Not audited (audit_log skip list)."""
    import app_open_warm
    import view_lease

    principal = _principal()
    if principal is None:
        raise HTTPException(status_code=401, detail="sign in required")
    kind, who, order = principal
    pid = str(who.id)
    allowed = set(order)
    if _CELLS:
        allowed &= cell_mode.owned_ids()

    def ok(a: str | None) -> bool:
        return a is not None and a in allowed and not account_registry.is_watcher(a)

    selected = body.selected if ok(body.selected) else None
    ids = [a for a in dict.fromkeys([*body.account_ids, *([selected] if selected else [])]) if ok(a)]
    refreshed, paced = view_lease.refresh_plan(view_lease.renew((kind, pid, body.tab), ids, selected), selected,
                                               opened=body.opened, current=app_open_warm.current,
                                               fresh=app_open_warm.just_polled)
    for aid in refreshed:
        app_open_warm.note_read(aid)
        _spawn_bg(_select_refresh(aid), f"select-refresh:{aid}")
    if paced:
        app_open_warm.pace(paced, _select_refresh)
    warm = "none"
    if body.opened:
        got = await app_open_warm.start((kind, pid), [a for a in order if ok(a)], view_lease.leased_ids(),
                                        refreshed=refreshed)
        warm = app_open_warm.summary(got)
    return {"leased": ids, "ttl_s": view_lease.TTL_S, "warm": warm}


class _ActivateBody(BaseModel):
    __module__ = server_module_name()  # keeps its OpenAPI name (server___ActivateBody): account_security_api has one too
    account_id: str | None


@router.post("/admin/accounts/active")
def admin_accounts_activate(body: _ActivateBody = Body(...)) -> dict[str, Any]:
    """Flip which account is the default (no X-Account-Id header → this one)."""
    # Body-carried id: the isolation middleware never sees it.
    assert_account_owned(body.account_id if body.account_id is not None
                         else account_registry.get_stored_active_account_id())
    if body.account_id is not None and account_registry.get_account(body.account_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown account {body.account_id!r}")
    if not account_registry.set_active_account_id(body.account_id):
        raise HTTPException(status_code=400, detail="a watcher account cannot be the default")
    _kick_db_sync("accounts-active")
    return {"ok": True, "active_account_id": body.account_id}


CHATTER_TRANSLATE_DAYS = 3


class _AccountUpdateBody(BaseModel):
    nickname: str | None = None
    color: str | None = None
    translate: bool | None = None
    translate_days: int | None = Field(default=None, ge=1, le=365)


@router.patch("/admin/accounts/{account_id}")
def admin_accounts_update(account_id: str, body: _AccountUpdateBody = Body(...)) -> dict[str, Any]:
    """Rename / recolor / Translation switch. Doesn't touch sessions.

    A chatter principal may only recolor, and turn an off Translation switch on for
    `CHATTER_TRANSLATE_DAYS` (owner 2026-12-16); it can never rename, turn it off or
    extend it. Owners and unauthed internal
    callers (curl/setup flows) keep the full field set. The chatter-allowed-admin
    gate already restricts chatters here to PATCH-only."""
    if account_registry.get_account(account_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown account {account_id!r}")
    # Assert ownership here: the isolation middleware only checks numeric path segments.
    assert_account_owned(account_id)
    nickname, translate, days = body.nickname, body.translate, body.translate_days
    if _get_request_user() is None and _get_request_chatter() is not None:
        nickname = None
        chatter_on = translate is True and not account_registry.translate_on(account_id)
        translate, days = (True, CHATTER_TRANSLATE_DAYS) if chatter_on else (None, None)
    meta = account_registry.upsert_account(
        account_id,
        nickname=nickname,
        color=body.color,
        translate=translate,
        translate_days=days,
    )
    _kick_db_sync(f"accounts-update-{account_id}")
    return {"ok": True, "account": meta}


async def _leaving_platform(account_id: str, user_id: str, *, placeholder: bool) -> str:
    if any(owner != user_id for owner in await owners_of(account_id)):
        raise cell_mode.refusal(409, "held_elsewhere", message="This Creator is held by another Agency")
    if account_registry.get_account(account_id) is not None:
        return account_registry.get_platform(account_id)
    if placeholder and (platform := cell_mode.owned_platform(account_id)):
        return platform
    raise HTTPException(status_code=404, detail=f"unknown account {account_id!r}")


async def _fenced_delete(account_id: str) -> bool:
    import platforms

    p = platforms.for_account(account_id)
    if not p.fenced_delete:
        return True
    return await asyncio.to_thread(p.backend.delete, account_id, p.backend.grant_fence(account_id))


@router.delete("/admin/accounts/{account_id}")
async def admin_accounts_remove(account_id: str) -> dict[str, Any]:
    user = _get_request_user()
    if user is None:
        if _get_request_chatter() is not None:
            raise HTTPException(status_code=403, detail="owner required")
        raise HTTPException(status_code=401, detail="sign in required")
    assert_account_owned(account_id)
    if leak_cells.data_cell():
        account_purge.check_write(account_id, require_registered=False)
        platform = await _leaving_platform(account_id, user.id, placeholder=True)
        leave = await left_creators.leave_via_control(account_id, platform, user.id)
        await leave.finish()
    else:
        spawn_purge = False
        async with account_purge.purge_lock(account_id):
            async with account_purge.write_guard(account_id, require_registered=False):
                platform = await _leaving_platform(account_id, user.id, placeholder=False)
                sales = await left_creators.build_sales(account_id, with_watermark=True) if sales_archive.enabled() else None
                leave = await left_creators.begin(
                    account_id, platform, user.id, sales,
                    before_mark=lambda: _fenced_delete(account_id),
                )
                if leave is None:
                    return {"ok": False}
            spawn_purge = await leave.finish(defer_purge=True)
        if spawn_purge:
            account_registry.spawn_removal(account_id)
    if platform == "fanvue":
        import fanvue_webhook_api
        try:
            await fanvue_webhook_api.forget(account_id)
        except Exception as e:  # noqa: BLE001
            log.warning("fanvue webhook: forget-on-delete failed for %s: %s", account_id, e)
    _kick_db_sync(f"accounts-delete-{account_id}")
    return {"ok": True}


async def _repark(step, account_id: str) -> None:
    try:
        await asyncio.to_thread(step, account_id)
    except Exception:
        log.exception("proxy %s failed for %s", step.__name__, account_id)


class _AccountActiveBody(BaseModel):
    active: bool


@router.post("/admin/accounts/{account_id}/active")
async def admin_accounts_set_active(
    account_id: str, body: _AccountActiveBody = Body(...),
) -> dict[str, Any]:
    """Creators › ⋮ › Deactivate / Activate.

    Owner-only, like Delete: a chatter session never reaches a POST under
    /admin/accounts (`chatters._chatter_allowed_admin`), so the owner and the
    Master hold this and no role grants it.

    Deactivate stops the Creator's work: its WS pump and pooled OF client now;
    the ledger polls, the chat-link seed and the automation executor on their
    next pass (each subtracts `account_health.deactivated_ids()`); OF-proxy
    writes to it answer 409 (`_deactivated_write_guard`). Every listing keeps
    it, stamped `is_active: false`. Its Inflowwww proxy moves to a `slow`-marked
    one (reads and carrier cleanup keep a proxy), or to none when no slow one
    is usable; a custom proxy stays. Billing and seat counts do not change —
    Infloww's own warning: fees still apply.

    Activate first moves a parked Creator (slow proxy or none on a pool relay)
    to a fresh Inflowwww proxy, then clears it; the pump supervisor restarts
    the pump within 15s.
    Jobs that fell due while it was off are cancelled as missed
    (`automation_executor.cancel_jobs_missed_while_off`), and a gap longer than
    the ledger's recent window is backfilled
    (`transaction_ingest.backfill_after_reactivation`).

    The default (no-header) account is left alone, even when it is this
    Creator: that file is shared across agencies. The 409 guard covers
    writes that fall back to it."""
    if account_registry.get_account(account_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown account {account_id!r}")
    assert_account_owned(account_id)
    if not body.active:
        await account_health.deactivate(account_id)
        _stop_account_pump(account_id)
        _invalidate_client(account_id)
        await _repark(proxy_health.park_deactivated, account_id)
        return {"ok": True, "account_id": account_id, "is_active": False}
    # Cancel jobs that fell due while off before activate(), while the flag still holds the executor off them.
    off_since = await account_health.deactivated_since(account_id)
    if off_since is not None:
        from automation_executor import cancel_jobs_missed_while_off
        await cancel_jobs_missed_while_off(account_id, off_since)
    if off_since is not None:
        await _repark(proxy_health.unpark, account_id)
    since = await account_health.activate(account_id)
    if since is not None:
        from transaction_ingest import backfill_after_reactivation
        await backfill_after_reactivation(account_id, since)
    return {"ok": True, "account_id": account_id, "is_active": True}
