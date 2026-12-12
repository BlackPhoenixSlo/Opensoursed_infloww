#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402  (first: temp DB)

import accounts  # noqa: E402
import events  # noqa: E402

A, B, C, W = "9401", "9402", "9403", "9409"


def case_app_tab_mark():
    assert events.is_app_tab("1", None) is True, "the app's marked stream"
    assert events.is_app_tab(None, "https://app.example/inbox") is True, "an unmarked browser page"
    assert events.is_app_tab("1", "https://app.example/inbox") is True
    assert events.is_app_tab(None, None) is False, "the desktop notifier: unmarked, no Referer"
    assert events.is_app_tab(None, "") is False


async def case_union_of_tab_clamps_minus_watchers():
    orig = accounts.is_watcher
    accounts.is_watcher = lambda aid: aid == W
    qs = []
    try:
        qs.append(await events.subscribe("all", accounts=frozenset({A, W}), tab=True))
        qs.append(await events.subscribe(f"model:{B}", accounts=frozenset({B}), tab=True))
        qs.append(await events.subscribe("all", accounts=frozenset({B}), tab=True))
        qs.append(await events.subscribe("all", accounts=None, tab=True))
        qs.append(await events.subscribe("all", accounts=frozenset({C})))
        assert events.open_tab_accounts() == frozenset({A, B}), events.open_tab_accounts()
        for q in qs:
            await events.unsubscribe("all", q)
        assert events.open_tab_accounts() == frozenset(), "empty after the last tab unsubscribes"
    finally:
        accounts.is_watcher = orig
        for q in qs:
            await events.unsubscribe("all", q)


async def case_idle_money_tab_is_no_tab_clamp():
    q = await events.subscribe("money", accounts=frozenset({A}), tab=True)
    try:
        assert events.open_tab_accounts() == frozenset() and events.badge_tab_accounts() == frozenset()
    finally:
        await events.unsubscribe("money", q)


async def case_badges_tab_publishes_but_schedules_no_read():
    scope = "badges"
    import app_open_warm
    import shared_refresher
    import shared_refresher_decide
    import transaction_ingest

    import account_health

    async def _live():
        return [A, B]

    async def _no_dead():
        return {}

    reads, published = [], []
    saved = (app_open_warm.refresh, transaction_ingest.live_account_ids, events.publish, shared_refresher._state,
             accounts.is_watcher, account_health.dead_session_map)
    account_health.dead_session_map = _no_dead
    clock = [1000.0]
    saved_clock = shared_refresher._clock
    shared_refresher._clock = lambda: clock[0]
    app_open_warm.refresh = lambda aid, *_a, **_k: reads.append(aid)
    transaction_ingest.live_account_ids = _live
    events.publish = published.append
    shared_refresher._state = shared_refresher_decide.State()
    accounts.is_watcher = lambda aid: False
    qs = []
    try:
        qs.append(await events.subscribe(scope, accounts=frozenset({A}), tab=True))
        assert events.open_tab_accounts() == frozenset() and events.badge_tab_accounts() == frozenset({A})
        for _ in range(3):
            await shared_refresher.tick()
            clock[0] += 3600.0
        assert reads == [], "a badges-only Creator is never read"
        assert A in shared_refresher._state.shown, "but its snapshot is tracked, so socket-moved values publish"
        assert [e["__account_id"] for e in published if "creator_refreshed" in e] == [A], published
        qs.append(await events.subscribe(f"model:{B}", accounts=frozenset({A, B}), tab=True))
        assert events.badge_tab_accounts() == frozenset() and events.open_tab_accounts() == frozenset({A, B})
        await shared_refresher.tick()
        clock[0] += 3600.0
        await shared_refresher.tick()
        assert set(reads) == {A, B}, "a streamed tab on the same Creators schedules reads as before"
    finally:
        for q in qs:
            await events.unsubscribe(scope, q)
        (app_open_warm.refresh, transaction_ingest.live_account_ids, events.publish, shared_refresher._state,
         accounts.is_watcher, account_health.dead_session_map) = saved
        shared_refresher._clock = saved_clock


_harness.run()
