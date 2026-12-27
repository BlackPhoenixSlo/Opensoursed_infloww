#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
from unittest.mock import patch  # noqa: E402

import badge_reads  # noqa: E402
import push_send  # noqa: E402
import relay_leader  # noqa: E402
import server  # noqa: E402
import shared_refresher  # noqa: E402
import vault_upload  # noqa: E402
from automations import _common  # noqa: E402


def _hook(name: str):
    return next(h for h in server.app.router.on_startup if h.__name__ == name)


async def _cancel_diff(before: set[asyncio.Task]) -> None:
    tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t not in before]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _asgi_get(path: str, on_start=None, hold: asyncio.Event | None = None) -> int:
    status = 0

    async def inner(scope, receive, send):
        if on_start is not None:
            on_start()
        if hold is not None:
            await hold.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    mw = server._CutShortStreams(inner)

    async def recv():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]

    await mw({"type": "http", "method": "GET", "path": path, "headers": []}, recv, send)
    return status


def case_boot_defer_defaults_on():
    import boot_defer
    assert boot_defer.enabled() is True
    assert boot_defer.MAX_WAIT_S > 0


def case_no_pump_or_warmer_starts_before_first_screen():
    async def run():
        events: list[str] = []
        pumps_started = asyncio.Event()
        push_started = asyncio.Event()
        promo_started = asyncio.Event()
        refresher_ticked = asyncio.Event()
        sweep_ran = asyncio.Event()
        before = set(asyncio.all_tasks())

        def fake_start_pump(aid: str):
            events.append(f"pump:{aid}")
            pumps_started.set()

        async def fake_push_start():
            events.append("push")
            push_started.set()

        async def fake_fence():
            events.append("promo")
            promo_started.set()

        async def fake_dup():
            return None

        async def fake_refresher_tick():
            events.append("refresher")
            refresher_ticked.set()

        async def fake_badge_tick():
            events.append("badge")

        def fake_sweep(_):
            events.append("vault_sweep")
            sweep_ran.set()
            return {}

        async def fake_noop(*_a, **_kw):
            return None

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(_common, "test_mode", lambda: False))
            stack.enter_context(patch.object(relay_leader, "lock_path", lambda _url: None))
            stack.enter_context(patch.object(server, "_sync_proxy_pool", lambda: None))
            stack.enter_context(patch.object(server.account_registry, "list_accounts",
                                             lambda include_watchers=False: [{"id": "acc1", "has_session": True}]))
            stack.enter_context(patch.object(server, "_start_account_pump", fake_start_pump))
            stack.enter_context(patch.object(push_send, "start", fake_push_start))
            import promo_create_guard
            stack.enter_context(patch.object(promo_create_guard, "fence_notices", fake_fence))
            stack.enter_context(patch.object(promo_create_guard, "duplicate_notices", fake_dup))
            stack.enter_context(patch.object(shared_refresher, "tick", fake_refresher_tick))
            stack.enter_context(patch.object(shared_refresher, "_task", None))
            stack.enter_context(patch.object(badge_reads, "tick", fake_badge_tick))
            stack.enter_context(patch.object(badge_reads, "_task", None))
            stack.enter_context(patch.object(vault_upload, "sweep", fake_sweep))
            stack.enter_context(patch.object(server.live_rev, "refresh", lambda: events.append("live_rev")))
            stack.enter_context(patch.object(server.sign_rules, "enable_background", lambda: events.append("sign_rules")))
            stack.enter_context(patch.object(server.proxy_health, "probe_loop", fake_noop))
            stack.enter_context(patch.object(server.proxy_health, "rebalance_loop", fake_noop))
            stack.enter_context(patch.object(server, "_proxy_external_loop", fake_noop))
            import transaction_ingest
            import purchase_poll
            import automation_executor
            import of_stats_daily
            from automations import full_ai_catchup
            stack.enter_context(patch.object(transaction_ingest, "start_supervisor", fake_noop))
            stack.enter_context(patch.object(purchase_poll, "start_fast_poll", fake_noop))
            stack.enter_context(patch.object(automation_executor, "automation_supervisor", fake_noop))
            stack.enter_context(patch.object(of_stats_daily, "run_loop", fake_noop))
            stack.enter_context(patch.object(full_ai_catchup, "boot", fake_noop))

            try:
                await _hook("_start_event_pumps")()
                await asyncio.sleep(0.05)

                assert events == [], f"background work ran before first screen: {events}"

                await _asgi_get("/livez")
                await asyncio.sleep(0.05)
                assert events == [], f"/livez released background work: {events}"

                hold = asyncio.Event()
                started = asyncio.Event()
                t_inbox = asyncio.create_task(_asgi_get("/admin/screens/inbox", on_start=started.set, hold=hold))
                await started.wait()
                await _asgi_get("/admin/screens/chat")
                await asyncio.sleep(0.08)
                assert events == [], f"background started while inbox still in flight: {events}"

                hold.set()
                await t_inbox

                await asyncio.wait_for(
                    asyncio.gather(pumps_started.wait(), push_started.wait(), promo_started.wait(),
                                   refresher_ticked.wait(), sweep_ran.wait()),
                    timeout=2.0,
                )
                assert "pump:acc1" in events
                assert "live_rev" in events and "sign_rules" in events
            finally:
                with contextlib.suppress(ImportError):
                    import boot_defer
                    await boot_defer.stop()
                await _cancel_diff(before)

    asyncio.run(run())


def case_fallback_timer_starts_background_when_idle():
    async def run():
        import boot_defer
        fired = asyncio.Event()
        hook_ran = asyncio.Event()
        with patch.object(boot_defer, "MAX_WAIT_S", 0.06):
            boot_defer.arm()
            try:
                task = asyncio.create_task(boot_defer.after_ready(fired.set))
                boot_defer.on_ready("idle-hook", hook_ran.set)
                await asyncio.sleep(0.1)
                assert not fired.is_set() and not hook_ran.is_set(), "fallback clock ran before startup finished"
                boot_defer.start_clock()
                await asyncio.sleep(0.01)
                assert not fired.is_set() and not hook_ran.is_set()
                await asyncio.wait_for(asyncio.gather(fired.wait(), hook_ran.wait()), timeout=1.0)
                await task
            finally:
                await boot_defer.stop()

    asyncio.run(run())


def case_lazy_preload_starts_after_release_and_stop_cancels_it():
    async def run():
        import boot_defer
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def fake_preload():
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        async def noop():
            pass

        import relay_events
        import throughput
        with patch.object(_common, "test_mode", lambda: False), \
                patch.object(server.app, "preload_remaining", fake_preload), \
                patch.object(push_send, "start", noop), \
                patch.object(relay_events, "start", lambda _kind: None), \
                patch.object(throughput, "start", lambda: None), \
                patch.object(boot_defer, "MAX_WAIT_S", 0.05):
            boot_defer.arm()
            try:
                await server._start_side_loops(at_boot=True)
                await _hook("_start_boot_clock")()
                await asyncio.sleep(0.01)
                assert not started.is_set()
                await asyncio.wait_for(started.wait(), timeout=1.0)
            finally:
                await boot_defer.stop()
        assert cancelled.is_set()

    asyncio.run(run())


def case_stop_before_release_does_not_wake_waiters():
    async def run():
        import boot_defer
        fired = asyncio.Event()
        boot_defer.arm()
        waiter = asyncio.create_task(boot_defer.after_ready(fired.set))
        try:
            await asyncio.sleep(0.01)
            assert not fired.is_set()
            await boot_defer.stop()
            await asyncio.sleep(0.02)
            assert not fired.is_set(), "stop() must not wake after_ready waiters mid-shutdown"
        finally:
            waiter.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await waiter

    asyncio.run(run())


def case_concurrent_push_start_runs_once():
    async def run():
        import httpx
        await push_send.stop()
        clients: list[object] = []
        orig_client = httpx.AsyncClient

        def counted_client(*a, **kw):
            c = orig_client(*a, **kw)
            clients.append(c)
            return c

        async def slow_prune():
            await asyncio.sleep(0.03)

        try:
            with patch.object(httpx, "AsyncClient", counted_client), patch.object(push_send, "_prune_sent", slow_prune):
                await asyncio.gather(push_send.start(), push_send.start())
            assert len(clients) == 1, f"expected 1 httpx client, got {len(clients)}"
            assert len(push_send._tasks) == push_send.N_WORKERS + 2, len(push_send._tasks)
        finally:
            await push_send.stop()

    asyncio.run(run())


def case_deferred_hooks_never_see_the_first_requests_context():
    async def run():
        import boot_defer
        import contextvars
        who = contextvars.ContextVar("who", default="boot")
        seen: dict[str, str] = {}

        async def note(name: str):
            seen[name] = who.get()
            await asyncio.sleep(0)
            seen[name + " after await"] = who.get()

        async def first_request():
            await _asgi_get("/admin/screens/chat", on_start=lambda: who.set("first request"))

        boot_defer.arm()
        try:
            boot_defer.on_ready("async", lambda: note("async"))
            boot_defer.on_ready("sync", lambda: seen.update(sync=who.get()))
            await boot_defer.run_or_defer("run_or_defer", lambda: note("run_or_defer"))
            assert seen == {}, seen
            await asyncio.create_task(first_request())
            await asyncio.wait_for(boot_defer.wait_ready(), 2.0)
            await asyncio.wait_for(asyncio.gather(*boot_defer._hook_tasks), 2.0)
            assert len(seen) == 5 and set(seen.values()) == {"boot"}, seen
        finally:
            await boot_defer.stop()

    asyncio.run(run())


_harness.run()
