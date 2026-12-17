#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402

import account_health  # noqa: E402
import accounts  # noqa: E402
import app_open_warm as aow  # noqa: E402
import client_pool  # noqa: E402
import events  # noqa: E402
import of_pacing  # noqa: E402
import platforms  # noqa: E402
import relay_cache  # noqa: E402
import shared_refresher as sr  # noqa: E402
import shared_refresher_decide as decide  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

A1, A2, A3, DEAD, OFF, WATCH, COLD, LACKS = (f"bw-{i}" for i in range(8))
ALL = [A1, A2, A3, DEAD, OFF, WATCH, COLD, LACKS]
RESTORED = [a for a in ALL if a != COLD]
PAGE_GAP = 0.2
CLOCK = [5000.0]
REQS: list[tuple[str, str, float]] = []
DEAD_NOW: set[str] = set()
TABS: set[str] = set()


def _of(aid: str, what: str) -> None:
    def call():
        REQS.append((aid, what, time.monotonic()))
    of_pacing.paced(aid, call, lambda: aow.DIRECT)


async def _shared_refresher_reads(aid: str, window=None, reuse_me=False) -> bool:
    if not (reuse_me and relay_cache.peek_fresh("users_me", aid, ("users_me",)) is not None):
        await asyncio.to_thread(_of, aid, "users_me")
        relay_cache.put("users_me", aid, ("users_me",), {"id": 1}, 60.0)
    if window is not None:
        await window()
    return True


async def _window_read(aid: str) -> dict:
    await asyncio.to_thread(_of, aid, "list_chats")
    relay_cache.put("list_chats", aid, WINDOW_KEY, {"list": [], "hasMore": False}, 600.0)
    return {}


async def _app_open_warm_reads(aid: str) -> None:
    asked = sr.ask_time()
    await asyncio.to_thread(_of, aid, "users_me")
    sr.note_refresh(aid, asked)


SERVER = types.SimpleNamespace(shared_refresher_reads=_shared_refresher_reads,
                               app_open_warm_reads=_app_open_warm_reads, app_open_warm_values=lambda _a: {})
LACKING = types.SimpleNamespace(lacks=frozenset({platforms.Lack.SHARED_REFRESH}))


@contextlib.contextmanager
def _patched(on: bool = True, refresher: bool = True):
    async def _off():
        return {OFF}

    async def _dead():
        return {a: object() for a in {DEAD} | DEAD_NOW}

    saved = [(accounts, "list_accounts",
              lambda include_watchers=False: [{"id": a, "has_session": True} for a in ALL
                                              if include_watchers or a != WATCH]),
             (accounts, "is_watcher", lambda a: a == WATCH),
             (account_health, "deactivated_ids", _off), (account_health, "dead_session_map", _dead),
             (platforms, "for_account", lambda a: LACKING if a == LACKS else platforms.ONLYFANS),
             (client_pool, "get", lambda _a: types.SimpleNamespace(proxy_url=None, proxy_label=None)),
             (of_pacing, "PAGE_GAP_S", PAGE_GAP), (of_pacing, "JITTER_S", 0.0),
             (aow, "GAP_S", 0.05), (aow, "JOB_DEADLINE_S", aow.JOB_DEADLINE_S), (aow, "_server", lambda: SERVER),
             (sr, "_server", lambda: SERVER), (sr, "_window_reader", _window_read),
             (sr, "_clock", lambda: CLOCK[0]), (sr, "BOOT_WARM", on), (sr, "ENABLED", refresher),
             (events, "open_tab_accounts", lambda: frozenset(TABS)),
             (events, "badge_tab_accounts", lambda: frozenset())]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    REQS.clear()
    DEAD_NOW.clear()
    TABS.clear()
    CLOCK[0] = 5000.0
    relay_cache._cache.clear()
    relay_cache._unconfirmed.clear()
    of_pacing._next_at.clear()
    of_pacing._gates.clear()
    aow._exits.clear()
    aow._pending.clear()
    aow._warmed_at.clear()
    aow._failed_at.clear()
    sr._state = decide.State()
    sr._in_flight.clear()
    sr._boot_in_flight.clear()
    sr._window_asked.clear()
    for a in RESTORED:
        relay_cache.put("list_chats", a, WINDOW_KEY, {"list": [], "hasMore": True}, 0.0, unconfirmed=True)
    try:
        yield
    finally:
        for m, k, v in old:
            setattr(m, k, v)


async def _drain() -> None:
    while aow._tasks:
        await asyncio.gather(*list(aow._tasks))


def _by_account() -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = {}
    for aid, what, at in REQS:
        out.setdefault(aid, []).append((what, at))
    return out


async def case_restored_live_accounts_get_one_paced_window_and_users_me_read():
    with _patched():
        assert sorted(await sr.boot_warm()) == [A1, A2, A3]
        await _drain()
        got = _by_account()
        assert sorted(got) == [A1, A2, A3], f"dead, deactivated, Watcher, unrestored, lacking: no read {got}"
        for aid, reqs in got.items():
            assert [w for w, _ in reqs] == ["users_me", "list_chats"], reqs
            assert reqs[1][1] - reqs[0][1] >= PAGE_GAP * 0.95, f"{aid} paced one request per gap: {reqs}"
            assert relay_cache.peek_fresh("users_me", aid, ("users_me",)) is not None
            assert not relay_cache.is_unconfirmed("list_chats", aid, WINDOW_KEY), "window confirmed"
            assert sr.last_refresh(aid) == CLOCK[0]
        assert relay_cache.is_unconfirmed("list_chats", WATCH, WINDOW_KEY), "the Watcher is never read"


async def case_session_dead_after_queueing_is_dropped():
    with _patched():
        queued = await sr.boot_warm()
        DEAD_NOW.add(queued[-1])
        await _drain()
        assert queued[-1] not in _by_account(), REQS


async def case_knob_off_reads_nothing():
    with _patched(on=False):
        assert await sr.boot_warm() == []
        await _drain()
        assert REQS == []


async def case_refresher_off_reads_nothing():
    with _patched(refresher=False):
        assert await sr.boot_warm() == []
        await _drain()
        assert REQS == []


async def case_fresh_users_me_is_not_read_again():
    with _patched():
        relay_cache.put("users_me", A1, ("users_me",), {"id": 1}, 60.0)
        await sr.boot_warm()
        await _drain()
        assert [w for w, _ in _by_account()[A1]] == ["list_chats"], REQS
        assert not relay_cache.is_unconfirmed("list_chats", A1, WINDOW_KEY)


async def case_app_open_during_boot_read_is_not_doubled():
    with _patched():
        await sr.boot_warm()
        for _ in range(400):
            if sr.boot_in_flight(A1):
                break
            await asyncio.sleep(0.005)
        assert (await aow.start(("agency", "x"), [A1]))[A1] == "reused"
        await _drain()
        assert [w for w, _ in _by_account()[A1]] == ["users_me", "list_chats"], REQS


async def case_app_open_during_normal_refresher_job_is_not_reused():
    with _patched():
        sr._in_flight.add(A1)
        assert (await aow.start(("agency", "x"), [A1], refreshed=[A1]))[A1] == "started"
        await _drain()
        assert [w for w, _ in _by_account()[A1]] == ["users_me"], REQS


async def case_inflight_refresh_or_app_open_warm_is_not_doubled():
    with _patched():
        sr._in_flight.add(A1)
        sr._state = decide.after_read(sr._state, A2, True, CLOCK[0])
        aow._pending.add(A3)
        aow._enqueue(A3, aow._Job(False, None))
        await sr.boot_warm()
        await _drain()
        got = _by_account()
        assert A1 not in got and A2 not in got, got
        assert [w for w, _ in got[A3]] == ["users_me"], f"the app-open warm reads it once, the boot job not: {got}"


async def case_boot_burst_with_tabs_reconnecting_stays_one_request_per_gap_per_account():
    with _patched():
        aow.GAP_S, aow.JOB_DEADLINE_S = PAGE_GAP, PAGE_GAP / 4
        t0 = CLOCK[0]
        await sr.boot_warm()
        TABS.update({A1, A2, A3})
        for t in range(0, 61, int(sr.TICK_S)):
            CLOCK[0] = t0 + t
            await sr.tick()
            await asyncio.sleep(PAGE_GAP / 4)
        await _drain()
        got = _by_account()
        assert {a: [w for w, _ in r] for a, r in got.items()} == {
            a: ["users_me", "list_chats"] for a in (A1, A2, A3)}, f"one boot read each, no refresher read on top: {got}"
        gaps = [b[1] - a[1] for r in got.values() for a, b in zip(r, r[1:])]
        assert min(gaps) >= PAGE_GAP * 0.95, f"one OF request per gap per Creator: {gaps}"
        print(f"boot burst first 60 s, tabs reconnecting: {len(REQS)} OF requests, "
              f"min gap per Creator {min(gaps):.2f}s (gap scaled to {PAGE_GAP}s), refresher reads 0")


if __name__ == "__main__":
    _harness.run()
