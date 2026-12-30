#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

from unread_total_decide import WINDOW_KEY  # noqa: E402

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import logging  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from unittest.mock import patch  # noqa: E402

import account_health  # noqa: E402
import accounts  # noqa: E402
import app_open_warm as aow  # noqa: E402
import client_pool  # noqa: E402
import events  # noqa: E402
import of_call_counter  # noqa: E402
import purchase_poll_decide as decide  # noqa: E402
import purchase_poll as pp  # noqa: E402
import transaction_ingest as ti  # noqa: E402
import view_lease  # noqa: E402
from fastapi import HTTPException  # noqa: E402

P1A, P1B, P1C, P2A, P2B, D1, DEAD, OFF, WATCH, NOSESS = (f"77{i:02d}" for i in range(10))
PROXY = {P1A: "socks5://u:pw@10.0.0.1:1080", P1B: "socks5://10.0.0.1:1080", P1C: "socks5://10.0.0.1:1080",
         P2A: "http://10.0.0.2:3128", P2B: "http://10.0.0.2:3128", D1: None}
LIVE = [P1A, P1B, P1C, P2A, P2B, D1]
ALL = LIVE + [DEAD, OFF, WATCH, NOSESS]
GAP = 0.15
READ_S = 0.03
STEP_S = 0.02
READS: list[tuple[str, float, str]] = []
STEPS: list[tuple[str, float, str]] = []
PUBLISHED: list[dict] = []
CLOCK = [1000.0]
FLAG_DEAD: set[str] = set()
WS_SINCE: dict[str, float] = {}


REFUSED: set[str] = set()
PLATFORM_REFUSED: set[str] = set()


async def _steps(aid):
    STEPS.append((aid, time.monotonic(), of_call_counter.caller_kind()))
    if aid in REFUSED:
        raise HTTPException(503, {"error": "bad_session"})
    if aid in PLATFORM_REFUSED:
        from fanvue_backend import FanvueBlocked
        raise FanvueBlocked("list_chats")
    await asyncio.sleep(STEP_S)


SERVER = types.SimpleNamespace(app_open_warm_reads=_steps, app_open_warm_values=lambda _aid: {})


DEAD_NOW: set[str] = set()


def _warmed_ids() -> list[str]:
    out = []
    for e in PUBLISHED:
        assert list(e) == ["creator_warmed", "__account_id"], e
        assert e["creator_warmed"]["account_id"] == e["__account_id"] and e["creator_warmed"]["at"], e
        out.append(e["__account_id"])
    return out


@contextlib.contextmanager
def _patched():
    async def _tick(aid):
        READS.append((aid, time.monotonic(), of_call_counter.caller_kind()))
        await asyncio.sleep(READ_S)
        if aid in FLAG_DEAD:
            DEAD_NOW.add(aid)
        return {"rows_inserted": 0, "rows_patched": 0, "error": None}

    async def _off():
        return {OFF}

    async def _dead():
        return {a: object() for a in {DEAD} | DEAD_NOW}

    async def _false(_aid):
        return False

    saved = [(pp, "run_fast_tick", _tick), (ti, "_is_paused", _false),
             (accounts, "list_accounts",
              lambda include_watchers=False: [{"id": a, "has_session": a != NOSESS} for a in ALL
                                              if include_watchers or a != WATCH]),
             (account_health, "deactivated_ids", _off), (account_health, "dead_session_map", _dead),
             (client_pool, "get", lambda a: types.SimpleNamespace(proxy_url=PROXY.get(a), proxy_label=None)),
             (events, "publish", PUBLISHED.append),
             (aow, "GAP_S", GAP), (aow, "_clock", lambda: CLOCK[0]), (aow, "_server", lambda: SERVER),
             (aow, "_ws_since", WS_SINCE.get)]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    READS.clear()
    STEPS.clear()
    PUBLISHED.clear()
    FLAG_DEAD.clear()
    DEAD_NOW.clear()
    WS_SINCE.clear()
    aow._warmed_at.clear()
    aow._failed_at.clear()
    aow._pending.clear()
    aow._exits.clear()
    view_lease._holders.clear()
    pp._poll_state.clear()
    pp._poll_inflight.clear()
    try:
        yield
    finally:
        for m, k, v in old:
            setattr(m, k, v)


async def _drain():
    while aow._tasks:
        await asyncio.gather(*list(aow._tasks))


def _starts(aid_list):
    return [t for a, t, _ in READS if a in aid_list]


async def case_every_creator_once():
    with _patched():
        got = await aow.start(("user", "u1"), ALL, leased_first={P1C, P2B})
        assert got == {a: "started" for a in LIVE}, got
        await _drain()
    read = [a for a, _, _ in READS]
    assert sorted(read) == sorted(LIVE), f"each live Creator once, none of dead/off/watcher/no-session: {read}"
    assert {k for _, _, k in READS} == {"walk:app_open_warm"}, READS
    p1 = [a for a in read if a in (P1A, P1B, P1C)]
    p2 = [a for a in read if a in (P2A, P2B)]
    assert p1 == [P1C, P1A, P1B] and p2 == [P2B, P2A], f"leased first, then the caller's order: {p1} {p2}"
    for grp in ((P1A, P1B, P1C), (P2A, P2B)):
        ts = _starts(grp)
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        assert all(g >= GAP for g in gaps), f"same proxy: starts >= {GAP} s apart: {gaps}"
    firsts = [_starts(g)[0] for g in ((P1A, P1B, P1C), (P2A, P2B), (D1,))]
    assert max(firsts) - min(firsts) < GAP / 2, f"proxies in parallel: first starts {firsts}"
    assert sorted(a for a, _, _ in STEPS) == sorted(LIVE), f"steps 2-4 once per live Creator: {STEPS}"
    assert {k for _, _, k in STEPS} == {"walk:app_open_warm"}, STEPS
    feed_at = {a: t for a, t, _ in READS}
    assert all(t >= feed_at[a] + READ_S for a, t, _ in STEPS), "steps 2-4 after the Creator's feed read"
    assert sorted(_warmed_ids()) == sorted(LIVE), f"creator_warmed once per Creator: {PUBLISHED}"


async def case_refused_read_is_one_line():
    records: list[logging.LogRecord] = []
    h = logging.Handler(); h.emit = records.append
    lg = logging.getLogger("of-relay.app_open_warm"); lg.addHandler(h); old = lg.level; lg.setLevel(logging.INFO)
    REFUSED.add(P1A)
    try:
        with _patched():
            await aow.start(("user", "u1"), ALL, leased_first=set())
            await _drain()
    finally:
        REFUSED.discard(P1A); lg.removeHandler(h); lg.setLevel(old)
    msgs = [r.getMessage() for r in records]
    assert any(m.startswith("app_open_warm_skipped account=%s" % P1A) for m in msgs), msgs
    assert not any("app_open_warm_failed" in m for m in msgs) and not any(r.exc_info for r in records), msgs
    assert sorted(_warmed_ids()) == sorted(a for a in LIVE if a != P1A), PUBLISHED


async def case_platform_refused_warm_is_one_line_without_a_traceback():
    records: list[logging.LogRecord] = []
    h = logging.Handler(); h.emit = records.append
    lg = logging.getLogger("of-relay.app_open_warm"); lg.addHandler(h); old = lg.level; lg.setLevel(logging.INFO)
    PLATFORM_REFUSED.add(P1A)
    try:
        with _patched():
            await aow.start(("user", "u1"), [P1A, P1B], leased_first=set())
            await _drain()
    finally:
        PLATFORM_REFUSED.discard(P1A); lg.removeHandler(h); lg.setLevel(old)
    mine = [r for r in records if P1A in r.getMessage()]
    assert [r.getMessage() for r in mine] == [
        f"app_open_warm_refused account={P1A} proxy={mine[0].args[1]} reason=not_built:list_chats"], mine
    assert not any(r.exc_info for r in records), [r.getMessage() for r in records]


async def case_reuse():
    with _patched():
        CLOCK[0] = 2000.0
        got = await aow.start(("user", "u1"), LIVE, leased_first=())
        assert set(got.values()) == {"started"}, got
        again = await aow.start(("chatter", "c1"), LIVE, leased_first=())
        assert again == {a: "reused" for a in LIVE}, again
        assert PUBLISHED == [], "a Creator still queued publishes when its reads land, not at the reuse"
        await _drain()
        n = len(READS)
        assert n == len(LIVE) and len(STEPS) == n, (READS, STEPS)
        assert sorted(_warmed_ids()) == sorted(LIVE), PUBLISHED
        PUBLISHED.clear()
        CLOCK[0] = 2000.0 + aow.REUSE_S - 1
        assert await aow.start(("user", "u2"), LIVE, leased_first=()) == {a: "reused" for a in LIVE}
        await _drain()
        assert len(READS) == n and len(STEPS) == n, "inside the reuse window: no read"
        assert sorted(_warmed_ids()) == sorted(LIVE), f"a reuse publishes at once: {PUBLISHED}"
        CLOCK[0] = 2000.0 + aow.REUSE_S + 1
        pp._poll_state.clear()
        assert await aow.start(("user", "u2"), LIVE, leased_first=()) == {a: "started" for a in LIVE}
        await _drain()
        assert len(READS) == 2 * n, READS


def case_reuse_decision_table():
    R, F = 30.0, 300.0
    rows = [
        ("queued or reading (concurrent opens)", True, None, None, False, "reused"),
        ("queued, an old failure too", True, None, 5.0, False, "reused"),
        ("inside REUSE_S, WS down", False, 10.0, None, False, "reused"),
        ("fresh + WS kept", False, 120.0, None, True, "reused"),
        ("fresh + WS down / reconnected", False, 120.0, None, False, "start"),
        ("stale, WS kept", False, F + 1, None, True, "start"),
        ("stale", False, F + 1, None, False, "start"),
        ("never warmed, WS up", False, None, None, True, "start"),
        ("failed just now, WS up", False, None, 5.0, True, "skip"),
        ("failed past REUSE_S", False, None, R + 1, True, "start"),
    ]
    for name, pending, wa, fa, kept, want in rows:
        got = aow.reuse_decision(pending=pending, warmed_age=wa, failed_age=fa, ws_kept=kept, reuse_s=R, fresh_s=F)
        assert got == want, (name, got, want)


async def case_shared_refresher_reuses_only_a_fresh_chats_window():
    import relay_cache
    import server
    import shared_refresher as sr
    saved = (sr.ENABLED, sr.last_refresh, sr.cycle_for)
    sr.ENABLED, sr.cycle_for = True, (lambda _a: 600.0)
    sr.last_refresh = lambda _a: CLOCK[0] - 10.0
    try:
        with _patched(), patch.object(SERVER, "chats_window_fresh", server.chats_window_fresh, create=True):
            relay_cache.invalidate("list_chats", P1A)
            relay_cache.put("list_chats", P1A, WINDOW_KEY, {"list": []}, 600.0)
            relay_cache.invalidate("list_chats", P1B)
            relay_cache.put("list_chats", P1B, WINDOW_KEY, {"list": []}, -1.0)
            relay_cache.invalidate("list_chats", P2A)
            got = await aow.start(("user", "u1"), [P1A, P1B, P2A], leased_first=())
            assert got == {P1A: "reused", P1B: "started", P2A: "started"}, \
                f"a refresher cycle that skipped the window read is no warm of the inbox: {got}"
            await _drain()
    finally:
        sr.ENABLED, sr.last_refresh, sr.cycle_for = saved
        for a in (P1A, P1B, P2A):
            relay_cache.invalidate("list_chats", a)


async def case_ws_kept_reuse():
    import server  # noqa: F401 — first: accounts_admin_api is imported by server.py, never first
    import accounts_admin_api
    assert aow.FRESH_MAX_S == accounts_admin_api.ROSTER_COUNT_TTL_S, "FRESH_S never outlives the roster count's TTL"
    assert aow.REUSE_S <= aow.FRESH_S <= min(aow.FRESH_MAX_S, decide.SLOW_S), aow.FRESH_S
    with _patched():
        CLOCK[0] = 5000.0
        WS_SINCE.update({P1A: 4000.0, P1B: 4000.0})
        assert set((await aow.start(("user", "u1"), LIVE, leased_first=())).values()) == {"started"}
        await _drain()
        n = len(READS)
        PUBLISHED.clear()
        WS_SINCE[P1B] = 5000.0 + 1
        CLOCK[0] = 5000.0 + aow.REUSE_S + 1
        pp._poll_state.clear()
        got = await aow.start(("chatter", "c1"), LIVE, leased_first=())
        assert got == {a: ("reused" if a == P1A else "started") for a in LIVE}, got
        await _drain()
        assert sorted(a for a, _, _ in READS[n:]) == sorted(a for a in LIVE if a != P1A), READS[n:]
        assert P1A in _warmed_ids(), f"a reused Creator publishes at once: {PUBLISHED}"
        CLOCK[0] = 5000.0 + aow.FRESH_S + 1
        pp._poll_state.clear()
        assert (await aow.start(("user", "u2"), [P1A], leased_first=())) == {P1A: "started"}
        await _drain()


async def case_recently_polled_no_read():
    with _patched():
        now = time.monotonic()
        pp._poll_state[P1A] = decide.PollState(last_started_s=now - (decide.FAST_S - 5))
        pp._poll_state[P1B] = decide.PollState(last_ok_s=now - (decide.FAST_S - 5),
                                               last_started_s=now - (decide.FAST_S + 5))
        t0 = time.monotonic()
        got = await aow.start(("user", "u1"), [P1A, P1B, P1C], leased_first=())
        assert got == {P1A: "started", P1B: "started", P1C: "started"}, got
        await _drain()
    assert [a for a, _, _ in READS] == [P1B, P1C], READS
    assert [a for a, _, _ in STEPS] == [P1A, P1B, P1C], f"steps 2-4 still run for the current Creator: {STEPS}"
    assert STEPS[0][1] - t0 < GAP / 2, f"P1A first, at once (no feed read before it): {STEPS}"
    assert sorted(_warmed_ids()) == [P1A, P1B, P1C], PUBLISHED
    assert P1A in aow._warmed_at, "a current Creator counts as warmed: a second open reuses it"


async def case_refreshed_first():
    with _patched():
        t0 = time.monotonic()
        aow.note_read(P1A)
        got = await aow.start(("user", "u1"), [P1A, P1B, P2A], leased_first=(), refreshed=[P1A])
        assert got == {P1A: "started", P1B: "started", P2A: "started"}, got
        assert aow.current(P1A), "the Select-refreshed Creator counts as warmed (no second Select refresh)"
        await _drain()
        again = await aow.start(("user", "u2"), [P1A], leased_first=())
    assert again == {P1A: "reused"}, again
    assert sorted(a for a, _, _ in READS) == [P1B, P2A], f"the Select-refreshed Creator's feed is not read here: {READS}"
    steps = {a: t - t0 for a, t, _ in STEPS}
    at = {a: t - t0 for a, t, _ in READS}
    assert set(steps) == {P1A, P1B, P2A}, STEPS
    assert GAP <= steps[P1A] < at[P1B], f"its steps 2-4 first on its proxy, one GAP after the Select refresh: {steps}"
    assert at[P1B] >= steps[P1A] + STEP_S + GAP, f"then one GAP to the next Creator: {at} {steps}"
    assert at[P2A] < GAP / 2, f"another proxy's group starts at once: {at}"


async def case_pace_lease_gains():
    polled: list[tuple[str, float]] = []

    async def poll(aid):
        polled.append((aid, time.monotonic()))
        await asyncio.sleep(READ_S)

    with _patched():
        view_lease.renew(("user", "u1", "t1"), [P1A, P1B, P1C, P2A, D1], P2B)
        pp._poll_state[P1C] = decide.PollState(last_ok_s=time.monotonic(), last_started_s=time.monotonic())
        t0 = time.monotonic()
        aow.note_read(P2B)
        aow.pace([P1A, P1B, P1C, P2A, D1], poll)
        await _drain()
    at = {a: t - t0 for a, t in polled}
    assert set(at) == {P1A, P1B, D1, P2A} and len(polled) == 4, f"each once, the current one skipped: {polled}"
    assert at[P1A] < GAP / 2 and at[D1] < GAP / 2, f"groups in parallel, at once: {at}"
    assert at[P1B] - at[P1A] >= GAP, f"same proxy: GAP_S apart: {at}"
    assert at[P2A] >= GAP, f"the selection reads on P2's proxy now: one GAP_S first: {at}"
    assert STEPS == [] and PUBLISHED == [] and aow._warmed_at == {} and aow._pending == set(), (STEPS, PUBLISHED)


async def case_one_gate_per_exit():
    polled: list[tuple[str, float]] = []

    async def poll(aid):
        polled.append((aid, time.monotonic()))
        await asyncio.sleep(READ_S)

    with _patched():
        view_lease.renew(("user", "u1", "t1"), [P1A, P1B, P1C, P2A, P2B], None)
        aow.pace([P1A], poll)
        aow.pace([P1B], poll)
        aow.pace([P1A], poll)
        await aow.start(("user", "u1"), [P1C], leased_first=())
        aow.pace([P2B, P2A], poll)
        view_lease.renew(("user", "u1", "t1"), [P1A, P1B, P1C, P2B], None)
        await _drain()
    p1 = sorted([(t, a) for a, t in polled if a in (P1A, P1B)] + [(t, a) for a, t, _ in READS if a == P1C])
    assert [a for _, a in p1] == [P1A, P1B, P1C], f"each once, in arrival order: {p1} {polled}"
    gaps = [b[0] - a[0] for a, b in zip(p1, p1[1:])]
    assert all(g >= GAP for g in gaps), f"one exit: every read GAP_S apart across callers: {gaps}"
    assert [a for a, _ in polled if a in (P2A, P2B)] == [P2B], f"no longer leased at its turn: skipped: {polled}"


async def case_overlapping_refreshed_coalesce():
    with _patched():
        got = [await aow.start(("user", f"u{i}"), [P1A], leased_first=(), refreshed=[P1A]) for i in range(3)]
        await _drain()
    assert got == [{P1A: "started"}, {P1A: "reused"}, {P1A: "reused"}], got
    assert [a for a, _, _ in STEPS] == [P1A], f"three tabs opening on one selection: one warm job: {STEPS}"
    assert READS == [], "the Select refresh reads its feed, not the warm"
    assert _warmed_ids() == [P1A], PUBLISHED


async def case_failed_warm_not_reused():
    REFUSED.add(P1A)
    try:
        with _patched():
            CLOCK[0] = 3000.0
            await aow.start(("user", "u1"), [P1A, P1B], leased_first=())
            await _drain()
            assert _warmed_ids() == [P1B], PUBLISHED
            PUBLISHED.clear()
            n = len(STEPS)
            CLOCK[0] = 3000.0 + aow.REUSE_S - 1
            again = await aow.start(("user", "u2"), [P1A, P1B], leased_first=())
            await _drain()
            assert again == {P1B: "reused"}, f"a failed warm is never reused: {again}"
            assert _warmed_ids() == [P1B], f"nothing announced for the failed one: {PUBLISHED}"
            assert len(STEPS) == n, "inside the window the failed one is not read again"
            pp._poll_state.clear()
            assert not aow.current(P1A) and aow.current(P1B)
            CLOCK[0] = 3000.0 + aow.REUSE_S + 1
            pp._poll_state.clear()
            assert await aow.start(("user", "u3"), [P1A], leased_first=()) == {P1A: "started"}
            await _drain()
            assert [a for a, _, _ in STEPS[n:]] == [P1A], STEPS
    finally:
        REFUSED.discard(P1A)


async def case_failed_poll_counts_as_attempt():
    with _patched():
        assert not aow.just_polled(P1A)
        await pp.poll_now(P1A)
        n = len(READS)
        assert n == 1, READS
        assert aow.just_polled(P1A), "a poll that started now counts for the selection floor, ok or not"
        await aow.start(("user", "u1"), [P1A], leased_first=())
        await _drain()
        assert len(READS) == n, f"the warm reads no feed a poll just tried: {READS}"


async def case_dead_after_feed_read():
    with _patched():
        FLAG_DEAD.add(P1A)
        got = await aow.start(("user", "u1"), [P1A, P1B], leased_first=())
        assert got == {P1A: "started", P1B: "started"}, got
        await _drain()
    assert [a for a, _, _ in READS] == [P1A, P1B], READS
    assert [a for a, _, _ in STEPS] == [P1B], f"a Creator flagged dead by its feed read reads nothing more: {STEPS}"
    assert _warmed_ids() == [P1B], PUBLISHED


def _refresher(log: list, hold_s: float = READ_S, landed: list | None = None):
    async def run(aid):
        log.append((aid, time.monotonic()))
        await asyncio.sleep(hold_s)
        if landed is not None:
            landed.append(aid)
    return run


async def _yes(_aid):
    return True


async def case_refresh_job_on_exit_gate():
    ran: list[tuple[str, float]] = []
    with _patched():
        t0 = time.monotonic()
        await aow.start(("user", "u1"), [P1A], leased_first=())
        assert aow.refresh(P1B, _refresher(ran), wanted=_yes) is True
        assert aow.refresh(P2A, _refresher(ran), wanted=_yes) is True
        assert aow.pending(P1A) and not aow.pending(P1B) and not aow.pending(P2A), aow._pending
        await _drain()
        assert not aow.pending(P1A), "pending ends with the warm"
    at = {a: t - t0 for a, t in ran}
    assert set(at) == {P1B, P2A} and len(ran) == 2, ran
    steps_end = STEPS[0][1] - t0 + STEP_S
    assert at[P1B] >= steps_end + GAP, f"same exit: one GAP after the warm's reads ended: {at} {steps_end}"
    assert at[P2A] < GAP / 2, f"another exit: at once: {at}"
    assert [a for a, _, _ in READS] == [P1A] and [a for a, _, _ in STEPS] == [P1A], (READS, STEPS)
    assert _warmed_ids() == [P1A], PUBLISHED


async def case_warm_absorbs_refresh():
    ran: list[tuple[str, float]] = []
    with _patched():
        await aow.start(("user", "u1"), [P1A], leased_first=())
        assert aow.refresh(P1B, _refresher(ran), wanted=_yes) is True
        got = await aow.start(("user", "u2"), [P1B, P1C], leased_first=())
        assert got == {P1B: "started", P1C: "started"}, got
        assert aow.refresh(P1C, _refresher(ran), wanted=_yes) is False, "a queued warm absorbs the refresh"
        await _drain()
    assert ran == [], f"no refresh ran: the warms read more: {ran}"
    assert [a for a, _, _ in STEPS] == [P1A, P1B, P1C], f"each Creator one warm, in order: {STEPS}"
    assert sorted(_warmed_ids()) == [P1A, P1B, P1C], PUBLISHED


async def case_refresh_recheck_at_turn():
    ran: list[tuple[str, float]] = []
    asked: list[tuple[str, float]] = []
    gone: set[str] = set()

    async def wanted(aid):
        asked.append((aid, time.monotonic()))
        return aid not in gone

    with _patched():
        t0 = time.monotonic()
        assert aow.refresh(P1A, _refresher(ran), wanted=wanted)
        assert aow.refresh(P1B, _refresher(ran), wanted=wanted)
        assert aow.refresh(P1C, _refresher(ran), wanted=wanted)
        assert asked == [], "not asked at enqueue"
        gone.add(P1B)
        await _drain()
    at = {a: t - t0 for a, t in ran}
    assert set(at) == {P1A, P1C} and len(ran) == 2, f"P1B dropped unread: {ran}"
    assert [a for a, _ in asked] == [P1A, P1B, P1C], asked
    assert dict(asked)[P1B] - t0 >= READ_S + GAP, f"P1B asked at its turn: {asked}"
    assert GAP <= at[P1C] - (at[P1A] + READ_S) < 2 * GAP, f"no GAP for the dropped job: {at}"


async def case_refresh_deadline_frees_exit():
    assert aow.JOB_DEADLINE_S == 30.0, aow.JOB_DEADLINE_S
    deadline, hang = 0.2, 0.8
    ran: list[tuple[str, float]] = []
    landed: list[str] = []
    records: list[logging.LogRecord] = []
    h = logging.Handler(); h.emit = records.append
    lg = logging.getLogger("of-relay.app_open_warm"); lg.addHandler(h)
    old = aow.JOB_DEADLINE_S
    aow.JOB_DEADLINE_S = deadline
    try:
        with _patched():
            t0 = time.monotonic()
            aow.refresh(P1A, _refresher(ran, hang, landed), wanted=_yes)
            aow.refresh(P1B, _refresher(ran, READ_S, landed), wanted=_yes)
            await _drain()
    finally:
        aow.JOB_DEADLINE_S = old
        lg.removeHandler(h)
    at = {a: t - t0 for a, t in ran}
    assert deadline + GAP <= at[P1B] < hang, f"the exit serves P1B after the deadline, before P1A's walk ends: {at}"
    assert landed == [P1B, P1A], f"the hung walk was not cancelled: its late result landed: {landed}"
    msgs = [r.getMessage() for r in records]
    assert any(m.startswith("shared_refresher_job_timeout account=%s" % P1A) for m in msgs), msgs
    assert not any(P1B in m for m in msgs if "timeout" in m), msgs


async def case_refresh_429_holds_the_exit():
    wait = 0.5
    ran: list[tuple[str, float]] = []

    def hot(hold_s):
        async def run(aid):
            ran.append((aid, time.monotonic()))
            await asyncio.sleep(READ_S)
            aow.hold(aid, hold_s)
        return run

    with _patched():
        t0 = time.monotonic()
        aow.refresh(P1A, hot(wait), wanted=_yes)
        aow.refresh(P1B, _refresher(ran), wanted=_yes)
        aow.refresh(P2A, _refresher(ran), wanted=_yes)
        await _drain()
        at = {a: t - t0 for a, t in ran}
        assert at[P2A] < GAP / 2, f"another exit: at once: {at}"
        assert wait + READ_S <= at[P1B] < wait + READ_S + GAP, f"same exit: held OF's wait, not GAP: {at}"
        aow.refresh(P1B, hot(wait), wanted=_yes)
        await _drain()
        t1 = time.monotonic()
        await aow.start(("user", "u1"), [P1C], leased_first=())
        await _drain()
        assert wait - 0.05 <= STEPS[-1][1] - t1, f"the warm waits out the hold: {STEPS[-1][1] - t1}"
        ran.clear()
        t2 = time.monotonic()
        aow.refresh(P2A, hot(GAP / 3), wanted=_yes)
        aow.refresh(P2B, _refresher(ran), wanted=_yes)
        await _drain()
    at = {a: t - t2 for a, t in ran}
    assert READ_S + GAP <= at[P2B] < READ_S + 2 * GAP, f"a hold under GAP keeps GAP: {at}"


async def case_refresh_dropped_at_turn_when_no_longer_wanted():
    import shared_refresher as sr
    import shared_refresher_decide as srd
    clock = [1000.0]
    read: list[str] = []

    async def _reads(aid, window=None):
        read.append(aid)
        return True

    saved = (sr._state, sr._clock, sr._server, dict(sr._at_ms), dict(sr._seq), dict(sr._live_since_ms),
             accounts.is_watcher, accounts.get_platform)
    sr._state, sr._clock = srd.State(), (lambda: clock[0])
    sr._server = lambda: types.SimpleNamespace(shared_refresher_reads=_reads)
    accounts.is_watcher, accounts.get_platform = (lambda _a: False), (lambda _a: "onlyfans")
    tab_a = await events.subscribe("all", accounts=frozenset({P1A}), tab=True)
    tab_rest = await events.subscribe("all", accounts=frozenset({P1B, P1C, P2A}), tab=True)
    try:
        with _patched():
            await sr.tick()
            aow.hold(P1A, 0.3)
            aow.hold(P2A, 0.3)
            clock[0] += 61.0
            await sr.tick()
            queued = sorted(a for ex in aow._exits.values() for a in ex.jobs)
            assert queued == [P1A, P1B, P1C, P2A], queued
            await events.unsubscribe("all", tab_a)
            DEAD_NOW.add(P1B)
            sr._state = srd.after_read(sr._state, P1C, True, clock[0])
            await _drain()
            assert read == [P2A], f"only the still-wanted job read: {read}"
            assert sr._in_flight == set(), sr._in_flight
    finally:
        await events.unsubscribe("all", tab_a)
        await events.unsubscribe("all", tab_rest)
        (sr._state, sr._clock, sr._server, at_ms, seq, live_since, accounts.is_watcher, accounts.get_platform) = saved
        for d, v in ((sr._at_ms, at_ms), (sr._seq, seq), (sr._live_since_ms, live_since)):
            d.clear()
            d.update(v)


class _OF:

    def __init__(self):
        self.user_id = 4242
        self.calls: list[tuple] = []

    def list_chats(self, *, limit=10, offset=0, order="recent", **_kw):
        self.calls.append(("chats", limit, offset))
        return {"list": [{"withUser": {"id": 5}, "unreadMessagesCount": 1, "lastMessage": {"fromUser": {"id": 5}}}],
                "hasMore": False}

    def notifications(self, *, limit=10, offset=0, type=None, **_kw):
        self.calls.append(("notifications", limit, offset, type))
        return {"list": [{"id": f"{type}-1", "type": type}], "hasMore": False}

    def notifications_count(self):
        self.calls.append(("count",))
        return {"all": 3, "tip": 1, "purchases": 1}


async def case_read_set_on_the_real_routes():
    import server
    import accounts_admin_api
    import relay_cache
    import relay_coalesce

    of = _OF()
    now = [5000.0]
    saved = [(server, "_load_client", lambda _aid: of), (server, "_resolve_account_id", lambda _req=None: P1A),
             (relay_cache, "time", types.SimpleNamespace(monotonic=lambda: now[0])),
             (aow, "_server", aow._server)]
    with _patched():
        old = [(m, k, getattr(m, k)) for m, k, _ in saved]
        for m, k, v in saved:
            setattr(m, k, v)
        try:
            for ns in ("notifications", "notifications_count", "roster_count", "list_chats"):
                relay_cache.invalidate(ns, P1A)
            relay_coalesce.reset_for_tests()
            got = await aow.start(("user", "u1"), [P1A], leased_first=())
            assert got == {P1A: "started"}, got
            await _drain()
            assert [a for a, _, _ in READS] == [P1A], f"step 1: the purchases poll: {READS}"
            kinds = [c[0] for c in of.calls]
            assert kinds == ["chats", "notifications", "notifications", "count"], f"steps 2-4 in order: {of.calls}"
            assert len(READS) + len(of.calls) <= 5, "at most 5 reads per Creator"
            assert sorted(c[3] for c in of.calls if c[0] == "notifications") == ["purchases", "tip"], of.calls
            assert all(c[1:3] == (20, 0) for c in of.calls if c[0] == "notifications"), \
                f"the rail's page (app/lib/notifText.ts NOTIF_PAGE_SIZE 20, offset 0): {of.calls}"
            assert _warmed_ids() == [P1A], PUBLISHED
            warmed = PUBLISHED[0]["creator_warmed"]
            assert {k: warmed["roster"][k] for k in ("unread", "owe_reply")} == {"unread": 1, "owe_reply": 0}, warmed
            assert warmed["roster"]["as_of"] > 0 and warmed["notif_count"] == 3 and warmed["now"] > 0, warmed
            assert warmed["notif_counts"] == {"all": 3, "tip": 1, "purchases": 1}, warmed
            n = len(of.calls)
            now[0] += 25.0
            for typ in ("tip", "purchases"):
                body = await server.of_notifications(limit=20, offset=0, type=typ, related_user=None, refresh=False)
                assert body["list"][0]["id"] == f"{typ}-1", body
            assert (await server.of_notifications_count(refresh=False))["all"] == 3
            fake_user = types.SimpleNamespace(id="u1", account_ids=[P1A])
            real_user, real_chatter = accounts_admin_api._get_request_user, accounts_admin_api._get_request_chatter
            accounts_admin_api._get_request_user = lambda: fake_user
            accounts_admin_api._get_request_chatter = lambda: None
            try:
                counts = await accounts_admin_api.admin_accounts_roster_counts(types.SimpleNamespace(headers={}))
            finally:
                accounts_admin_api._get_request_user, accounts_admin_api._get_request_chatter = real_user, real_chatter
            got = counts["counts"][P1A]
            assert {k: got[k] for k in ("unread", "owe_reply")} == {"unread": 1, "owe_reply": 0}, counts
            assert got["as_of"] > 0, counts
            page0 = relay_cache._cache.get(("list_chats", P1A, WINDOW_KEY))
            assert page0 is not None, "the Fan List's page-0 window is warm"
            assert len(of.calls) == n, f"a pass-through read 25 s after the warm makes no OF call: {of.calls[n:]}"
            # 31 s: past the 30 s TTL, inside the hot-feed grace: the old body now, one OF read behind it
            now[0] += 6.0
            body = await server.of_notifications(limit=20, offset=0, type="tip", related_user=None, refresh=False)
            assert body["list"][0]["id"] == "tip-1", body
            for _ in range(400):
                if not relay_cache._revalidating:
                    break
                await asyncio.sleep(0.005)
            assert len(of.calls) == n + 1, of.calls
            assert "notif_count" not in server.app_open_warm_values(P1A), server.app_open_warm_values(P1A)
            bare = {k: v for k, v in got.items() if k not in ("groups", "tabs")}
            assert server.app_open_warm_values(P1A)["roster"] == bare, "the roster entry (300 s) still carried"
        finally:
            for m, k, v in old:
                setattr(m, k, v)
            for ns in ("notifications", "notifications_count", "roster_count", "list_chats"):
                relay_cache.invalidate(ns, P1A)


async def case_shared_warm_without_a_window_reader_fills_the_window():
    import server
    import relay_cache
    import relay_coalesce
    import shared_refresher as sr

    class _MeOF(_OF):
        def me(self):
            self.calls.append(("me",))
            return {"id": 4242, "username": "c"}

    of = _MeOF()
    saved = [(server, "_load_client", lambda _aid: of), (server, "_resolve_account_id", lambda _req=None: P1A),
             (aow, "_server", aow._server), (sr, "ENABLED", True), (sr, "_window_reader", None),
             (sr, "cycle_for", lambda _a: 600.0)]
    with _patched():
        old = [(m, k, getattr(m, k)) for m, k, _ in saved]
        for m, k, v in saved:
            setattr(m, k, v)
        try:
            for ns in ("notifications", "notifications_count", "roster_count", "list_chats", "users_me"):
                relay_cache.invalidate(ns, P1A)
            relay_coalesce.reset_for_tests()
            assert await aow.start(("user", "u1"), [P1A], leased_first=()) == {P1A: "started"}
            await _drain()
            assert ("me",) in of.calls and ("chats", 25, 0) in of.calls, f"the shared warm read the window: {of.calls}"
            assert relay_cache.peek_fresh("list_chats", P1A, WINDOW_KEY) is not None
            n = len(of.calls)
            aow._warmed_at.clear()
            CLOCK[0] += aow.REUSE_S + 1
            assert await aow.start(("user", "u2"), [P1A], leased_first=()) == {P1A: "reused"}
            await _drain()
            assert len(of.calls) == n, of.calls[n:]
        finally:
            for m, k, v in old:
                setattr(m, k, v)
            for ns in ("notifications", "notifications_count", "roster_count", "list_chats", "users_me"):
                relay_cache.invalidate(ns, P1A)


async def case_shared_warm_rereads_a_cached_window_older_than_the_floor():
    import relay_cache
    import relay_coalesce
    import server
    import shared_refresher as sr
    import shared_refresher_decide

    class _MeOF(_OF):
        def me(self):
            return {"id": 4242, "username": "c"}

    windows: list[str] = []

    async def _window(aid):
        windows.append(aid)

    saved = [(server, "_load_client", lambda _aid: _MeOF()), (sr, "ENABLED", True), (sr, "_window_reader", _window)]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    try:
        for age, reads in ((5.0, []), (shared_refresher_decide.FLOOR_S + 1, [P1A])):
            for ns in ("notifications", "notifications_count", "list_chats", "users_me"):
                relay_cache.invalidate(ns, P1A)
            relay_coalesce.reset_for_tests()
            relay_cache.put("list_chats", P1A, WINDOW_KEY, {"list": []}, 600.0)
            server._chats_window_fetched_at[P1A] = time.monotonic() - age
            windows.clear()
            await server.app_open_warm_reads(P1A)
            assert windows == reads, (age, windows)
    finally:
        for m, k, v in old:
            setattr(m, k, v)
        server._chats_window_fetched_at.pop(P1A, None)
        for ns in ("notifications", "notifications_count", "list_chats", "users_me"):
            relay_cache.invalidate(ns, P1A)


async def case_warm_refreshes_stale_rail_and_count_before_marking_warmed():
    import relay_cache
    import relay_coalesce
    import server
    import shared_refresher as sr

    class _MeOF(_OF):
        def me(self):
            return {"id": 4242, "username": "c"}

    async def _window(_aid):
        return None

    keys = [("notifications", (server._RAIL_PAGE_SIZE, 0, t)) for t in server._RAIL_MONEY_TYPES]
    keys.append(("notifications_count", ()))
    saved = [(server, "_load_client", lambda _aid: _MeOF()), (sr, "ENABLED", True), (sr, "_window_reader", _window)]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    try:
        for ns in ("notifications", "notifications_count", "list_chats", "users_me"):
            relay_cache.invalidate(ns, P1A)
        relay_coalesce.reset_for_tests()
        for ns, extras in keys:
            relay_cache._cache[(ns, P1A, extras)] = ({"stale": True}, time.monotonic() - 1.0)
        await server.app_open_warm_reads(P1A)
        for ns, extras in keys:
            got = relay_cache.peek_fresh(ns, P1A, extras)
            assert got is not None and "stale" not in got, (ns, extras, got)
    finally:
        for m, k, v in old:
            setattr(m, k, v)
        server._chats_window_fetched_at.pop(P1A, None)
        for ns in ("notifications", "notifications_count", "list_chats", "users_me"):
            relay_cache.invalidate(ns, P1A)


def case_hold_is_capped():
    for asked, lo, hi in ((float("inf"), 899.0, 900.0), (86400.0, 899.0, 900.0), (float("nan"), 899.0, 900.0),
                          (-5.0, 899.0, 900.0), (30.0, 29.0, 30.0)):
        aow.hold("hold-cap", asked)
        ex = aow._gate("hold-cap")[1]
        left = ex.free_at - time.monotonic()
        assert lo < left <= hi, (asked, left)
        ex.free_at = 0.0


async def case_poll_purchases_primes_warm_and_sets_has_more_on_cut():
    import server
    import purchase_notifications as pn
    import purchase_poll as pp
    import relay_cache
    import relay_coalesce
    import shared_refresher as sr

    class _CountingOF(_OF):
        def __init__(self, rows=None):
            super().__init__()
            self._rows = rows

        def get_json(self, path, **_kw):
            self.calls.append(("get_json", path))
            rows = self._rows if self._rows is not None else [{"id": "p-1", "type": "paided_message"}]
            return {"list": rows, "hasMore": False}

        def me(self):
            self.calls.append(("me",))
            return {"id": 4242, "username": "c", "notificationsCount": 0}

    of = _CountingOF()
    assert pp._FAST_PAGE_LIMIT == 20, pp._FAST_PAGE_LIMIT
    saved = [(server, "_load_client", lambda _aid: of), (sr, "ENABLED", True)]
    old = [(m, k, getattr(m, k)) for m, k, _ in saved]
    for m, k, v in saved:
        setattr(m, k, v)
    try:
        for ns in ("notifications", "notifications_count", "roster_count", "list_chats", "users_me"):
            relay_cache.invalidate(ns, P1A)
        relay_coalesce.reset_for_tests()
        relay_cache.put("list_chats", P1A, WINDOW_KEY, {"list": []}, 60.0)
        server._chats_window_fetched_at[P1A] = time.monotonic()
        await pn.poll_purchases(P1A, of, limit=pp._FAST_PAGE_LIMIT, pages=1, urgent=True)
        await server.app_open_warm_reads(P1A)
        assert [c for c in of.calls if c[0] == "notifications" and c[3] == "purchases"] == [], of.calls
        assert [c for c in of.calls if c[0] == "count"] == [("count",)], of.calls
        assert [c for c in of.calls if c[0] == "chats"] == [], of.calls
        assert [c for c in of.calls if c[0] == "me"] == [("me",)], of.calls
        assert [c for c in of.calls if c[0] == "notifications" and c[3] == "tip"] == [("notifications", 20, 0, "tip")], of.calls
        assert server.app_open_warm_values(P1A)["notif_count"] == 3

        big_of = _CountingOF([{"id": f"p-{i}", "type": "paided_message"} for i in range(25)])
        await pn.poll_purchases(P1A, big_of, limit=50, pages=1, urgent=False)
        cached = relay_cache.peek_fresh("notifications", P1A, (20, 0, "purchases"))
        assert cached is not None and len(cached["list"]) == 20 and cached["hasMore"] is True, cached

        relay_cache.invalidate("notifications", P1A)

        class _InvalidatingOF(_CountingOF):
            def get_json(self, path, **_kw):
                relay_cache.invalidate("notifications", P1A)
                return super().get_json(path, **_kw)

        await pn.poll_purchases(P1A, _InvalidatingOF(), limit=20, pages=1, urgent=True)
        assert relay_cache.peek_fresh("notifications", P1A, (20, 0, "purchases")) is None
    finally:
        for m, k, v in old:
            setattr(m, k, v)
        server._chats_window_fetched_at.pop(P1A, None)
        for ns in ("notifications", "notifications_count", "roster_count", "list_chats", "users_me"):
            relay_cache.invalidate(ns, P1A)


_harness.run()
