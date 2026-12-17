#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

import server  # noqa: E402  (before accounts_admin_api: server loads it)
import accounts  # noqa: E402
import app_open_warm as aow  # noqa: E402
import chat_window  # noqa: E402
import client_pool  # noqa: E402
import platforms  # noqa: E402
import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import shared_refresher as sr  # noqa: E402
import shared_refresher_decide as decide  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

SWR = 600.0
A1, A2, WATCH = "rc-a1", "rc-a2", "rc-watch"
HOT = ("users_me", "notifications", "notifications_count", "payouts")
ROOT = Path(tempfile.mkdtemp(prefix="restart_cold_cache_"))
SNAP = ROOT / "chatterly.list_windows.json"
accounts.SESSIONS_DIR = ROOT / "sessions"
accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
accounts.MIGRATED_MARKER = accounts.SESSIONS_DIR / ".migrated"
for _aid in (A1, A2, WATCH):
    accounts.upsert_account(_aid)
    (accounts.ACCOUNTS_DIR / _aid / platforms.SESSION_FILES[0]).write_text("{}")
accounts.set_role(WATCH, accounts.ROLE_WATCHER)

CALLS: list[tuple[str, str]] = []


def _window(aid: str) -> dict:
    return {"list": [{"withUser": {"id": 11}, "unreadMessagesCount": 1,
                      "lastMessage": {"fromUser": {"id": 11}}}], "hasMore": False, "asked_at": 1, "fetched_at": 2}


class _Client:
    user_id = 999

    def __init__(self, aid: str) -> None:
        self.aid = aid

    def me(self):
        CALLS.append((self.aid, "users_me"))
        return {"id": 999, "username": self.aid}

    def list_chats(self, **_k):
        CALLS.append((self.aid, "list_chats"))
        return {k: v for k, v in _window(self.aid).items() if k in ("list", "hasMore")}


def _restart() -> None:
    for store in (relay_cache._cache, relay_cache._held, relay_cache._locks, relay_cache._written,
                  relay_cache._failed, relay_cache._ns_grace):
        store.clear()
    relay_cache._revalidating.clear()
    relay_cache._unconfirmed.clear()
    relay_coalesce.reset_for_tests()


def _state(aid: str) -> dict[str, str]:
    out = {"list_chats window": "cold" if relay_cache.peek("list_chats", aid, WINDOW_KEY) is None
           else "unconfirmed" if chat_window.held_window(aid) is None else "warm"}
    for ns in HOT:
        out[ns] = "warm" if any(k[0] == ns and k[1] == aid for k in relay_cache._cache) else "cold"
    return out


async def _boot() -> None:
    _restart()
    for aid in (A1, A2, WATCH):
        relay_cache.put("list_chats", aid, WINDOW_KEY, _window(aid), 600.0)
    assert chat_window.save_windows(SWR, SNAP) == 3
    _restart()
    assert await chat_window.restore_windows(SWR, SNAP) == 3


async def _drain() -> None:
    while aow._tasks:
        await asyncio.gather(*list(aow._tasks))


def _patched():
    saved = [(server, "_load_client", lambda aid, *_a, **_k: _Client(aid)),
             (client_pool, "get", lambda _a: types.SimpleNamespace(proxy_url=None, proxy_label=None)),
             (aow, "GAP_S", 0.0), (sr, "ENABLED", True)]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    return old


def _restore(old) -> None:
    for m, k, v in old:
        setattr(m, k, v)


async def case_restart_leaves_window_unconfirmed_and_hot_namespaces_cold():
    CALLS.clear()
    await _boot()
    for aid in (A1, A2):
        assert _state(aid) == {"list_chats window": "unconfirmed", **{ns: "cold" for ns in HOT}}, _state(aid)
    assert CALLS == []
    print("restart (no warm): " + ", ".join(f"{k}={v}" for k, v in _state(A1).items()))


def _reads(eff) -> list:
    return [e for e in eff if isinstance(e, decide.Read)]


def case_no_tab_no_refresher_read_and_a_new_tab_waits_its_spread():
    empty = decide.plan(decide.State(), decide.Inputs(now=0.0, tracked=frozenset()), decide.Knobs())[1]
    assert empty == [], "no open tab: the refresher reads nothing after a restart"
    for aid in (A1, A2):
        first_s = decide.h(aid) * decide.FLOOR_S
        inp = decide.Inputs(now=0.0, tracked=frozenset({aid}), readable=frozenset({aid}))
        st, eff = decide.plan(decide.State(), inp, decide.Knobs())
        assert bool(_reads(eff)) == (first_s <= 0.0), eff
        _, eff = decide.plan(st, dataclasses.replace(inp, now=first_s), decide.Knobs())
        assert _reads(eff) == [decide.Read(aid)], eff
        print(f"refresher first read after tab reconnect: {aid} +{first_s:.1f}s")


async def case_boot_warm_confirms_window_and_warms_users_me():
    CALLS.clear()
    sr._state = decide.State()
    sr._in_flight.clear()
    await _boot()
    old = _patched()
    try:
        assert sorted(await sr.boot_warm()) == [A1, A2], "the Watcher is never read"
        await _drain()
    finally:
        _restore(old)
    assert sorted(CALLS) == sorted([(a, n) for a in (A1, A2) for n in ("users_me", "list_chats")]), CALLS
    for aid in (A1, A2):
        got = _state(aid)
        assert got["list_chats window"] == "warm" and got["users_me"] == "warm", got
        assert sr.last_refresh(aid) is not None, "the refresher counts the boot warm as its read"
    assert _state(WATCH)["list_chats window"] == "unconfirmed"
    print("restart + boot warm: " + ", ".join(f"{k}={v}" for k, v in _state(A1).items()))


async def case_boot_warm_skips_users_me_a_click_already_fetched():
    CALLS.clear()
    sr._state = decide.State()
    sr._in_flight.clear()
    await _boot()
    relay_cache.put("users_me", A1, ("users_me",), {"id": 999}, 60.0)
    old = _patched()
    try:
        await sr.boot_warm()
        await _drain()
    finally:
        _restore(old)
    assert [n for a, n in CALLS if a == A1] == ["list_chats"], CALLS
    assert _state(A1)["list_chats window"] == "warm"


async def case_boot_warm_reuses_an_avatar_users_me_under_a_minute_old():
    CALLS.clear()
    sr._state = decide.State()
    sr._in_flight.clear()
    await _boot()
    relay_cache.put("users_me", A1, ("users_me", "max_age", 1800), {"id": 999}, 1800.0)
    relay_cache.put("users_me", A2, ("users_me", "max_age", 1800), {"id": 999}, 1800.0 - 61)
    old = _patched()
    try:
        await sr.boot_warm()
        await _drain()
    finally:
        _restore(old)
    assert [n for a, n in CALLS if a == A1] == ["list_chats"], CALLS
    assert sorted(n for a, n in CALLS if a == A2) == ["list_chats", "users_me"], CALLS


async def case_knob_off_reads_nothing():
    CALLS.clear()
    await _boot()
    old = _patched()
    prev = sr.BOOT_WARM
    sr.BOOT_WARM = False
    try:
        assert await sr.boot_warm() == []
        await _drain()
    finally:
        sr.BOOT_WARM = prev
        _restore(old)
    assert CALLS == [] and _state(A1)["users_me"] == "cold"


if __name__ == "__main__":
    _harness.run()
