#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import inspect  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import server  # noqa: E402
import split_inbox  # noqa: E402

AID = "8805001"


class _FakeOF:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail = False
        self.block_at: int | None = None
        self.fail_at: int | None = None
        self.release = threading.Event()

    def _hit(self, name: str) -> dict:
        self.calls.append(name)
        n = len(self.calls)
        if n == self.block_at:
            self.release.wait(5)
        if self.fail or n == self.fail_at:
            raise HTTPException(401, {"upstream_status": 401, "upstream_body": "session dead"})
        return {"n": n}

    def me(self):
        return self._hit("me")

    def notifications(self, *, limit=10, offset=0, type=None):
        return {"list": [{"id": f"n{len(self.calls)}"}], **self._hit("notifications")}

    def notifications_count(self):
        return self._hit("notifications_count")

    def payout_balances(self):
        return self._hit("payout_balances")

    def payout_check_receive(self):
        return self._hit("payout_check_receive")

    def payout_requests(self, *, limit=10, offset=0, start=None, end=None, marker=None):
        return self._hit("payout_requests")


_fake = _FakeOF()


async def _no_filter(_aid):
    return None


def _users_me_read():
    return _fake.me()


server._resolve_account_id = lambda _req=None: AID  # type: ignore[assignment]
server._load_client = lambda _aid: _fake  # type: ignore[assignment]
server._users_me_read = _users_me_read  # type: ignore[assignment]
split_inbox.chatter_inbox_filter = _no_filter  # type: ignore[assignment]

READS = {
    "users_me": (lambda: server.users_me(), ("users_me",)),
    "notifications": (lambda: server._notifications_read(AID, 20, 0, "tip", None, False), (20, 0, "tip")),
    "notifications_count": (lambda: server.of_notifications_count(refresh=False), ()),
    "payouts": (lambda: server.of_payout_requests(limit=10, offset=0, start=None, end=None, marker=None),
                ("of_payout_requests", ("end", None), ("limit", 10), ("marker", None), ("offset", 0), ("start", None))),
}


def _reset() -> None:
    _fake.release.set()
    _fake.calls.clear()
    _fake.fail = False
    _fake.block_at = _fake.fail_at = None
    _fake.release = threading.Event()
    relay_coalesce.reset_for_tests()
    relay_cache.invalidate_account(AID)
    for d in (relay_cache._hits, relay_cache._misses, relay_cache._stale_hits, relay_cache._refreshes):
        d.clear()


def _age(ns: str, extras: tuple, past_ttl_s: float) -> None:
    key = (ns, AID, extras)
    value, _exp = relay_cache._cache[key]
    relay_cache._cache[key] = (value, time.monotonic() - past_ttl_s)


async def _settle() -> None:
    for _ in range(200):
        if not relay_cache._revalidating:
            break
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.01)


def _ns(ns: str) -> dict[str, int]:
    return relay_cache.stats()["namespaces"].get(ns, {})


async def _wait_inflight(ns: str) -> None:
    for _ in range(400):
        if any(k[0] == ns for k in relay_coalesce._inflight):
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"{ns}: no OF read in flight")


async def _boom():
    raise HTTPException(401, {"upstream_status": 401, "upstream_body": "session dead"})


def case_serve_stale_is_one_switch():
    assert not hasattr(relay_cache, "_drop_on_failure")
    assert list(inspect.signature(relay_cache.serve_stale).parameters) == ["namespace", "grace"]


def case_grace_is_at_most_ten_minutes():
    assert 0 < server._HOT_FEED_GRACE_S <= 600, server._HOT_FEED_GRACE_S


async def case_within_grace_serves_old_body_and_refetches_once_in_background():
    for ns, (read, extras) in READS.items():
        _reset()
        first = await read()
        _age(ns, extras, 30)
        t0 = time.monotonic()
        stale = await read()
        assert time.monotonic() - t0 < 0.5
        assert stale == first, (ns, stale, first)
        await read()
        await _settle()
        assert len(_fake.calls) == 2, (ns, _fake.calls)
        assert _ns(ns)["stale_hits"] == 2 and _ns(ns)["refreshes"] == 1 and _ns(ns)["misses"] == 1, (ns, _ns(ns))
        assert await read() != first, (ns, "revalidated body not written back")
        assert len(_fake.calls) == 2, (ns, _fake.calls)


async def case_every_read_of_the_four_namespaces_serves_stale_without_a_per_call_arg():
    assert {ns: relay_cache._serve_stale.get(ns) for ns in READS} == {ns: server._HOT_FEED_GRACE_S for ns in READS}
    _reset()
    calls = []

    async def fetch():
        calls.append(1)
        return len(calls)

    key = ("referrals", "2026-12-01", "2026-12-17")
    assert await relay_cache.get_or_fetch("payouts", AID, key, 300.0, fetch) == 1
    _age("payouts", key, 30)
    assert await relay_cache.get_or_fetch("payouts", AID, key, 300.0, fetch) == 1
    await _settle()
    assert calls == [1, 1]
    _age("payouts", key, 30)
    assert await relay_cache.get_or_fetch("payouts", AID, key, 300.0, fetch, stale_while_revalidate=0.0) == 3, \
        "an explicit caller grace wins over the registered one"


async def case_past_grace_is_a_blocking_fetch():
    for ns, (read, extras) in READS.items():
        _reset()
        first = await read()
        _age(ns, extras, server._HOT_FEED_GRACE_S + 1)
        assert await read() != first, ns
        assert _ns(ns)["stale_hits"] == 0 and _ns(ns)["misses"] == 2, (ns, _ns(ns))


async def case_money_event_after_expiry_means_a_fresh_read():
    for ns in ("notifications", "notifications_count", "payouts"):
        read, extras = READS[ns]
        _reset()
        first = await read()
        _age(ns, extras, 30)
        relay_cache.invalidate_money_feeds(AID)
        assert relay_cache.peek(ns, AID, extras) is None, ns
        assert await read() != first, ns
        assert _ns(ns)["stale_hits"] == 0 and _ns(ns)["misses"] == 2, (ns, _ns(ns))


async def case_users_me_write_after_expiry_means_a_fresh_read():
    read, extras = READS["users_me"]
    _reset()
    first = await read()
    _age("users_me", extras, 30)
    relay_cache.invalidate("users_me", AID)
    assert await read() != first
    assert _ns("users_me")["stale_hits"] == 0 and _ns("users_me")["misses"] == 2, _ns("users_me")


async def case_refresh_bypasses_stale():
    _reset()
    first = await server._notifications_read(AID, 20, 0, "tip", None, False)
    _age("notifications", (20, 0, "tip"), 30)
    forced = await server._notifications_read(AID, 20, 0, "tip", None, True)
    assert forced != first
    assert _ns("notifications")["stale_hits"] == 0 and _ns("notifications")["refreshes"] == 1, _ns("notifications")


async def case_failed_revalidate_stops_stale_serving():
    for ns, (read, extras) in READS.items():
        _reset()
        await read()
        _age(ns, extras, 30)
        _fake.fail = True
        await read()
        await _settle()
        assert relay_cache._ns_grace[ns] > 0
        try:
            await read()
        except HTTPException as e:
            assert e.status_code == 401, (ns, e.status_code)
        else:
            raise AssertionError(f"{ns}: a dead session kept serving the stale body")
        assert _ns(ns)["stale_hits"] == 1 and _ns(ns)["misses"] == 2, (ns, _ns(ns))


async def case_failed_bypass_read_stops_stale_serving():
    for ns, (read, extras) in READS.items():
        _reset()
        await read()
        try:
            await relay_cache.get_or_fetch(ns, AID, extras, 30.0, _boom, bypass=True)
        except HTTPException:
            pass
        assert relay_cache.peek(ns, AID, extras) is not None, (ns, "a failed refresh dropped a fresh entry")
        _age(ns, extras, 30)
        try:
            await relay_cache.get_or_fetch(ns, AID, extras, 30.0, _boom, bypass=True)
        except HTTPException as e:
            assert e.status_code == 401, (ns, e.status_code)
        else:
            raise AssertionError(ns)
        assert relay_cache.peek(ns, AID, extras) is None, (ns, "a failed refresh left the expired body servable")
        await read()
        assert _ns(ns)["stale_hits"] == 0 and _ns(ns)["misses"] == 2, (ns, _ns(ns))


async def case_dead_session_on_the_users_me_refresh_stops_stale_serving():
    read, extras = READS["users_me"]
    _reset()
    await read()
    _age("users_me", extras, 30)
    _fake.fail = True
    try:
        await server._users_me_bypass(AID)
    except HTTPException as e:
        assert e.status_code == 401, e.status_code
    else:
        raise AssertionError("the users_me refresh did not fail")
    assert relay_cache.peek("users_me", AID, extras) is None
    try:
        await read()
    except HTTPException:
        pass
    else:
        raise AssertionError("a dead session kept serving the stale users_me body")
    assert _ns("users_me")["stale_hits"] == 0, _ns("users_me")


def _count_warm():
    return server._warm_fetch(("notifications_count", AID), AID, lambda c: c.notifications_count())


async def case_background_read_after_money_event_never_joins_the_pre_event_revalidation():
    _reset()
    await server.of_notifications_count(refresh=False)
    _age("notifications_count", (), 30)
    _fake.block_at = 2
    assert (await server.of_notifications_count(refresh=False))["n"] == 1
    await _wait_inflight("notifications_count")
    relay_cache.invalidate_money_feeds(AID)
    with server._background_reads(AID):
        bg = asyncio.create_task(relay_cache.get_or_fetch("notifications_count", AID, (), 30.0, _count_warm()))
    await asyncio.sleep(0.05)
    _fake.release.set()
    got = await bg
    await _settle()
    assert got["n"] == 3, f"a post-event read got the pre-event count: {got}"
    assert relay_cache.peek("notifications_count", AID, ())["n"] == 3, relay_cache.peek("notifications_count", AID, ())
    assert len(_fake.calls) == 3, _fake.calls


async def case_pre_event_failure_is_not_handed_to_a_post_event_caller():
    _reset()
    _fake.block_at = _fake.fail_at = 1
    first = asyncio.create_task(server.of_notifications_count(refresh=False))
    await _wait_inflight("notifications_count")
    relay_cache.invalidate_money_feeds(AID)
    later = asyncio.create_task(server.of_notifications_count(refresh=False))
    await asyncio.sleep(0.05)
    _fake.release.set()
    try:
        await first
    except HTTPException:
        pass
    else:
        raise AssertionError("the pre-event read was meant to fail")
    got = await later
    assert got["n"] == 2, got
    assert relay_cache.peek("notifications_count", AID, ())["n"] == 2


async def case_withdrawal_gates_never_serve_past_ttl():
    for read, extras in ((server.of_payout_balances, ("of_payout_balances",)),
                         (server.of_payout_check_receive, ("of_payout_check_receive",))):
        _reset()
        first = await read()
        _age("payouts", extras, 30)
        assert await read() != first, extras
        assert _ns("payouts")["stale_hits"] == 0 and _ns("payouts")["misses"] == 2, (extras, _ns("payouts"))


_harness.run()
