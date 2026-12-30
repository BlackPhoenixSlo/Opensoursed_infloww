# ASSUMPTION: OF's chatMessagesCount counts unread chats (parked check C is the proof).
from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

import account_page
import chat_window
import of_call_counter
import of_pacing
import of_ws
import platforms
import relay_cache
import shared_refresher
import unread_total_decide as decide
from env_knob import env_float
from events_decide import InboxRowUnpatched, PriorInboxRow
from of_client import OFAPIError

log = logging.getLogger("of-relay.unread_total")

ENABLED = shared_refresher.ENABLED and env_float("UNREAD_TOTAL", 1.0, 0.0) != 0.0

_ME = re.compile(r"/api2/v2/users/me/?")
_lock = threading.Lock()
_held: dict[str, decide.State] = {}

_r: dict[str, tuple[decide.Restricted, int]] = {}
_v: dict[str, int] = {}
_shown: dict[str, dict] = {}
_cause: dict[str, str] = {}
_amber: dict[str, tuple[int, int | None]] = {}
_NONE_RESTRICTED = (decide.Restricted(0, False, 0), 0)
_UNSEEDED = {**decide.slot(decide.State(), None, None, 0), **decide.amber_slot(None)}


def _clock() -> int:
    return int(time.time() * 1000)


def _up_since(aid: str) -> int | None:
    t = of_ws.connected_since(aid)
    return None if t is None else int(time.time() * 1000 - (time.monotonic() - t) * 1000)


def _restricted(aid: str) -> tuple[decide.Restricted, int] | None:
    return _r.get(aid) or (None if platforms.for_account(aid).restricts_chats else _NONE_RESTRICTED)


def _slot(aid: str) -> dict:
    restricted, now = _restricted(aid), _clock()
    return {**decide.slot(_held.get(aid, decide.State()), restricted[0] if restricted is not None else None,
                          _up_since(aid), now, _cause.get(aid)),
            **decide.amber_slot(_amber.get(aid))}


def _lacks(aid: str) -> bool:
    return platforms.lacks_for_account(aid, platforms.Lack.UNREAD_TOTAL)


def _moved(aid: str) -> bool:
    if _lacks(aid):
        return False
    nxt = _slot(aid)
    was = _shown[aid]["grey"] if aid in _shown else None
    if nxt["grey"] != was:
        with suppress(Exception):
            log.info("badge_grey account=%s state=%s reason=%s", aid, "off" if nxt["grey"] is None else "on",
                     nxt["grey"] or was)
    v = _v.get(aid, 0)
    w = decide.badge_version(_shown.get(aid, _UNSEEDED), nxt, v)
    _shown[aid] = nxt
    if w == v:
        return False
    _v[aid] = w
    return True


def _dash(v: Any) -> Any:
    return "-" if v is None else v


def observe_response(account_id: str, method: str, url: str, r: Any, asked_at: int) -> None:
    if not ENABLED or method != "GET" or not 200 <= int(getattr(r, "status_code", 0) or 0) < 300:
        return
    if not _ME.fullmatch(urlsplit(url).path):
        return
    observe(str(account_id), json.loads(r.text or "null"), asked_at)


def observe(account_id: str, me_body: Any, asked_at: int) -> None:
    # A body without chatMessagesCount confirms nothing: drop the held total so an unconfirmable total never looks fresh.
    if not ENABLED:
        return
    n = decide.count(me_body)
    if n is None:
        with _lock:
            held = _held.get(account_id, decide.State())
            st = decide.unconfirmed(held, asked_at)
            dropped = held.n is not None and st.n is None
            _held[account_id] = st
            moved = _moved(account_id)
        if moved:
            shared_refresher.note_values(account_id)
        if dropped:
            with suppress(Exception):
                log.warning("unread_total_unconfirmed account=%s: a /users/me answer without chatMessagesCount",
                            account_id)
        return
    with _lock:
        held = _held.get(account_id, decide.State())
        want = decide.expected(held, asked_at)
        stale = decide.is_stale(held, asked_at)
        st, actions = decide.reconcile(held, n, asked_at, int(time.time() * 1000))
        _held[account_id] = st
        moved = _moved(account_id)
        restricted, shown = _r.get(account_id), _shown.get(account_id) or {}
    if moved:
        shared_refresher.note_values(account_id)
    with suppress(Exception):
        log.info("unread_total_seen account=%s of=%d asked_at=%d r=%s served=%s grey=%s ru=%d r_at=%s stale=%d src=%s",
                 account_id, n, asked_at, "-" if restricted is None else restricted[0].n, _dash(shown.get("n")),
                 _dash(shown.get("grey")), int(restricted is not None and restricted[0].uncertain),
                 "-" if restricted is None else restricted[1], int(stale), of_call_counter.caller_kind().replace(" ", "_"))
        if decide.LOG_DRIFT in actions:
            log.info("unread_total_drift account=%s dir=%s expected=%s observed=%s",
                     account_id, "down" if n < (want or 0) else "up", want, n)


_ME_TTL_S = 60.0
_ME_MAX_AGE_S = 1800


def socket_opened(client: Any) -> None:
    if not ENABLED:
        return
    aid = client.account_id
    try:
        if aid is None:
            with of_pacing.read_budget(2.0):
                of_pacing.absorb_429(aid, client.me, prio=of_pacing.BACKGROUND)
            return
        aid_s = str(aid)
        with relay_cache.write_fence("users_me", aid_s, ("users_me",)) as fence, \
                relay_cache.write_fence("users_me", aid_s, ("users_me", "max_age", _ME_MAX_AGE_S)) as long_fence, \
                of_pacing.read_budget(2.0):
            me = of_pacing.absorb_429(aid, client.me, prio=of_pacing.BACKGROUND)
            if isinstance(me, dict):
                if relay_cache.put("users_me", aid_s, ("users_me",), me, _ME_TTL_S, fence=fence):
                    account_page.prime(aid_s, me)
                relay_cache.put("users_me", aid_s, ("users_me", "max_age", _ME_MAX_AGE_S), me,
                                float(_ME_MAX_AGE_S), fence=long_fence)
    except (of_pacing.ReadPacingExpired, OFAPIError) as exc:
        if not isinstance(exc, of_pacing.ReadPacingExpired) and of_pacing.retry_after(exc) is None:
            raise
        log.info("unread_total_socket_read_skipped account=%s reason=pacing", aid)


def observe_counter(account_id: str, n: int, at_ms: int) -> None:
    if not ENABLED:
        return
    try:
        aid = str(account_id)
        with _lock:
            st, _ = decide.reconcile(_held.get(aid, decide.State()), int(n), int(at_ms), int(at_ms), via="ws")
            _held[aid] = st
            moved = _moved(aid)
        if moved:
            shared_refresher.note_values(aid)
    except Exception:  # noqa: BLE001 — the pump must not stop on a frame; the next one confirms again
        log.warning("unread_total_counter_failed account=%s", account_id, exc_info=True)


def set_restricted_unread(account_id: str, r: decide.Restricted, at_ms: int) -> None:
    if not ENABLED:
        return
    aid = str(account_id)
    with _lock:
        held = _r.get(aid)
        if held is not None and at_ms < held[1]:
            return
        _r[aid] = (r, at_ms)
        moved = _moved(aid)
    if moved:
        shared_refresher.note_values(aid)


def set_amber(account_id: str, n: int, at_ms: int | None) -> None:
    if not ENABLED:
        return
    aid = str(account_id)
    with _lock:
        _amber[aid] = (int(n), at_ms)
        moved = _moved(aid)
    if moved:
        shared_refresher.note_values(aid)


def observe_poll(account_id: str, n: int, asked_at: int) -> None:
    if not ENABLED:
        return
    aid = str(account_id)
    with _lock:
        _held[aid], _ = decide.reconcile(_held.get(aid, decide.State()), int(n), int(asked_at), _clock(), via="poll")
        moved = _moved(aid)
    if moved:
        shared_refresher.note_values(aid)


def set_grey_cause(account_id: str, cause: str | None) -> None:
    if not ENABLED:
        return
    aid = str(account_id)
    with _lock:
        if _cause.get(aid) == cause:
            return
        if cause is None:
            del _cause[aid]
        else:
            _cause[aid] = cause
        moved = _moved(aid)
    if moved:
        shared_refresher.note_values(aid)


def _window_rows(account_id: str) -> list | None:
    value = chat_window.held_window(account_id)
    return decide.window_rows(value) if value is not None else None


def peek_window_row(account_id: str, fan_id: int) -> dict | None:
    return next((r for r in _window_rows(account_id) or () if decide.window_fan_id(r) == fan_id), None)


_window_row = peek_window_row


def _adjust(account_id: str, fan_id: int | None, event_of, prior_row: PriorInboxRow = InboxRowUnpatched.VALUE) -> None:
    if not ENABLED:
        return
    try:
        aid, fan = str(account_id), None if fan_id is None else int(fan_id)
        row = None if fan is None else peek_window_row(aid, fan) if prior_row is InboxRowUnpatched.VALUE else prior_row
        with _lock:
            st = _held.get(aid, decide.State())
            _held[aid] = decide.adjust(st, event_of(fan, decide.prior_of(st, fan, row)), int(time.time() * 1000))
            moved = _moved(aid)
        if moved:
            shared_refresher.note_values(aid)
    except Exception:  # noqa: BLE001 — the event already happened; a missed move waits for the next confirmation
        log.warning("unread_total_adjust_failed account=%s fan=%s", account_id, fan_id, exc_info=True)


def on_dm_in(account_id: str, fan_id: int, at: int | None = None, prior_row: PriorInboxRow = InboxRowUnpatched.VALUE) -> None:
    _adjust(account_id, fan_id, lambda fan, prior: decide.DmIn(fan, prior, at), prior_row)


def on_read_flip(account_id: str, fan_id: int | None, unread: int, at: int | None) -> None:
    _adjust(account_id, fan_id, lambda fan, prior: decide.ReadFlip(
        fan, int(unread), int(time.time() * 1000) if at is None else int(at), prior))


def on_reply(account_id: str, fan_id: int, at: int) -> None:
    _adjust(account_id, fan_id, lambda fan, prior: decide.Reply(fan, prior, at))


def snapshot(account_id: str) -> dict[str, Any] | None:
    aid = str(account_id)
    if not ENABLED or _lacks(aid):
        return None
    with _lock:
        return {**_shown.get(aid, _UNSEEDED), "v": _v.get(aid, 0)}


def on_tick(account_id: str) -> None:
    if ENABLED and not _lacks(account_id):
        with _lock:
            _moved(account_id)


def badge_versions(account_ids: frozenset[str]) -> dict[str, int]:
    if not ENABLED:
        return {}
    with _lock:
        return {a: _v.get(a, 0) for a in account_ids if a in _shown}


def restricted_unknown(account_id: str) -> bool:
    aid = str(account_id)
    with _lock:
        known = _restricted(aid) is not None
    return ENABLED and not known and not _lacks(aid)


def window_due(account_id: str) -> bool:
    aid = str(account_id)
    with _lock:
        return _held.get(aid, decide.State()).due is not None or _restricted(aid) is None


async def window_read(account_id: str) -> Any:
    import accounts_admin_api  # noqa: PLC0415 — loaded by the server; not at import (it reads the live server)
    import read_flip  # noqa: PLC0415
    aid = str(account_id)
    old = _window_rows(aid)
    with _lock:
        drift = _held.get(aid, decide.State()).due is not None
    asked_at = int(time.time() * 1000)
    out = await accounts_admin_api.rewarm_roster_count(aid)
    try:
        new = _window_rows(aid)
        if new is None:
            return out
        with _lock:
            if aid in _held:
                _held[aid] = decide.read_window(_held[aid], asked_at)
        flipped = decide.flips(old, new, asked_at, drift)
        for fan, unread in flipped:
            read_flip.publish(aid, fan, unread, asked_at)
        if flipped or drift:
            chat_window.drop_other_chat_lists(aid)
    except Exception:  # noqa: BLE001 — the read landed; a missed diff waits for the next window read
        log.warning("unread_total_window_diff_failed account=%s", aid, exc_info=True)
    return out


if ENABLED:
    shared_refresher.register("unread_total", sys.modules[__name__])
    shared_refresher.set_window_reader(window_read)
