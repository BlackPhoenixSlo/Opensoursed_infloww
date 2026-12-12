#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import os
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
CLIENT = _harness.make_client()
import of_pacing  # noqa: E402
import online_ids  # noqa: E402
import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import server  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from of_reads import ReadsMixin  # noqa: E402

BIG = 900000000000000320


class _Fake(ReadsMixin):
    def __init__(self, online: int):
        self.online = [{"id": BIG + i, "name": f"Fan {i}", "username": f"u{i}", "avatar": f"https://a/{i}.jpg",
                        "subscribedOnData": {"totalSumm": 9}} for i in range(online)]
        self.pages = 0
        self.fail = False

    def subscribers(self, *, limit=10, offset=0, online=None, **_k):
        assert online is True
        self.pages += 1
        if self.fail:
            raise HTTPException(status_code=429, detail="Too many requests")
        page = self.online[offset:offset + min(limit, 20)]
        return {"list": page, "hasMore": offset + len(page) < len(self.online)}


def _use(fake: _Fake, aid: str = "7001") -> None:
    relay_cache._cache.clear()
    relay_cache._failed.clear()
    relay_coalesce.reset_for_tests()
    online_ids._warmed_period.clear()
    online_ids._t0 = -1e9
    of_pacing._gates.clear()
    server._current_aid = lambda: aid
    server._get_client = lambda *_a, **_k: fake


async def _finish_refreshes():
    async with asyncio.timeout(5):
        while relay_cache._revalidating:
            await asyncio.sleep(0)


def _read() -> dict:
    async def go():
        r = await server.of_subscribers_online_ids()
        await _finish_refreshes()
        return r
    return asyncio.run(go())


def case_pages_to_cap_and_flags_capped():
    fake = _Fake(500)
    _use(fake)
    r = asyncio.run(server.of_subscribers_online_ids())
    assert len(r["ids"]) == online_ids.CAP, len(r["ids"])
    assert r["capped"] is True
    assert r["ids"][0] == str(BIG), r["ids"][0]
    assert [f["id"] for f in r["fans"]] == r["ids"], r["fans"][:2]
    assert fake.pages == (online_ids.CAP + 1 + 19) // 20, fake.pages


def case_under_cap_not_capped():
    fake = _Fake(45)
    _use(fake)
    r = asyncio.run(server.of_subscribers_online_ids())
    assert 0 <= r.pop("age_s") < 5
    assert r == {"ids": [str(BIG + i) for i in range(45)], "capped": False,
                 "fans": [{"id": str(BIG + i), "name": f"Fan {i}", "username": f"u{i}", "avatar": f"https://a/{i}.jpg"}
                          for i in range(45)]}, r
    assert fake.pages == 3, fake.pages


def case_cache_hit_within_ttl():
    fake = _Fake(5)
    _use(fake)

    async def go():
        return await asyncio.gather(*(server.of_subscribers_online_ids() for _ in range(4)))
    rs = asyncio.run(go())
    assert all(r["ids"] == rs[0]["ids"] for r in rs)
    assert fake.pages == 1, fake.pages
    asyncio.run(server.of_subscribers_online_ids())
    assert fake.pages == 1, fake.pages


def case_cache_is_per_account():
    a, b = _Fake(2), _Fake(3)
    _use(a, "7001")
    asyncio.run(server.of_subscribers_online_ids())
    server._current_aid = lambda: "7002"
    server._get_client = lambda *_a, **_k: b
    r = asyncio.run(server.of_subscribers_online_ids())
    assert len(r["ids"]) == 3 and b.pages == 1, (r, b.pages)


def _expire(aid: str = "7001") -> None:
    key = (online_ids.NS, aid, ())
    value, _ = relay_cache._cache[key]
    now = online_ids.time.monotonic()
    relay_cache._cache[key] = ({**value, "written_at": now - online_ids.TTL_S - 1}, now - 1)


def case_startup_spreads_first_reads_and_never_calls_of():
    fake = _Fake(5)
    _use(fake)
    online_ids._t0 = online_ids.time.monotonic()
    slots = {online_ids._startup_slot(str(a)) for a in range(7000, 7050)}
    assert len(slots) > 20 and max(slots) < online_ids.STARTUP_SPREAD_S, slots
    aid = next(str(a) for a in range(7000, 8000) if online_ids._startup_slot(str(a)) > 5)
    server._current_aid = lambda: aid
    r = asyncio.run(server.of_subscribers_online_ids())
    assert r["pending"] and r["fans"] == [] and r["retry_after_s"] == online_ids._startup_slot(aid), r
    assert fake.pages == 0, fake.pages
    online_ids._t0 -= online_ids.STARTUP_SPREAD_S
    r = asyncio.run(server.of_subscribers_online_ids())
    assert len(r["ids"]) == 5 and fake.pages == 1, (r, fake.pages)


def case_a_failed_refresh_keeps_the_last_list_and_holds_off():
    fake = _Fake(3)
    _use(fake)
    good = _read()
    _expire()
    fake.fail = True
    r = _read()
    assert r["ids"] == good["ids"] and r["fans"] == good["fans"] and r["stale"] and r["age_s"] < online_ids.MAX_AGE_S, r
    assert fake.pages == 2, fake.pages
    r = _read()
    assert r["stale"] is True and "refreshing" not in r and fake.pages == 2, (r, fake.pages)
    relay_cache._failed.clear()
    fake.fail = False
    assert _read()["refreshing"] is True
    r = _read()
    assert "stale" not in r and len(r["ids"]) == 3 and fake.pages == 3, (r, fake.pages)


def case_a_failed_first_read_errors():
    fake = _Fake(3)
    _use(fake)
    fake.fail = True
    try:
        _read()
    except HTTPException:
        pass
    else:
        raise AssertionError("expected the route to error")
    pages = fake.pages
    with patch.object(relay_cache.relay_coalesce, "priority_class", return_value="background"):
        r = _read()
    assert r.get("pending") is True and fake.pages == pages, (r, fake.pages)


def case_a_cooling_gate_skips_the_read():
    fake = _Fake(4)
    _use(fake)
    good = _read()
    _expire()
    of_pacing._gates["7001"] = of_pacing._Gate(closed=True, cool_until=online_ids.time.monotonic() + 60)
    r = _read()
    assert r["ids"] == good["ids"] and r["stale"] and "refreshing" not in r and fake.pages == 1, (r, fake.pages)
    of_pacing._gates["7001"].cool_until = 0
    _read()
    assert fake.pages == 2, fake.pages


def case_cold_cooling_roster_tells_the_popup_to_retry():
    fake = _Fake(4)
    _use(fake)
    of_pacing._gates["7001"] = of_pacing._Gate(closed=True, cool_until=online_ids.time.monotonic() + 60)
    reply = _read()
    assert reply["pending"] and 0 < reply.get("retry_after_s", 0) <= online_ids.TTL_S
    assert fake.pages == 0


def case_old_roster_expires_and_invalidation_clears_the_hold():
    fake = _Fake(3)
    _use(fake)
    _read()
    _expire()
    fake.fail = True
    assert _read()["stale"]
    key = (online_ids.NS, "7001", ())
    value, expires_at = relay_cache._cache[key]
    relay_cache._cache[key] = ({**value, "written_at": value["written_at"] - online_ids.MAX_AGE_S},
                               expires_at - online_ids.MAX_AGE_S)
    assert _read()["pending"]
    relay_cache.invalidate_account("7001")
    fake.fail = False
    assert _read()["ids"] == [str(BIG + i) for i in range(3)]


def case_kept_list_answers_at_once_and_refreshes_in_the_background():
    fake = _Fake(30)
    _use(fake)
    online_ids.store("7001", fake.online[:5], has_more=False)
    _expire()

    async def go():
        a = await server.of_subscribers_online_ids()
        b = await server.of_subscribers_online_ids()
        assert fake.pages == 0, fake.pages
        await _finish_refreshes()
        return a, b
    a, b = asyncio.run(go())
    assert a["ids"] == [str(BIG + i) for i in range(5)], a
    assert a["stale"] and a["refreshing"] and a["retry_after_s"] == online_ids.REFRESH_RETRY_S, a
    assert online_ids.TTL_S <= a["age_s"] < online_ids.TTL_S + 5, a
    assert b["refreshing"] and fake.pages == 2, (b, fake.pages)
    r = _read()
    assert len(r["ids"]) == 30 and "stale" not in r and "partial" not in r and fake.pages == 2, (r, fake.pages)


def case_a_partial_list_is_never_fresh():
    fake = _Fake(30)
    _use(fake)
    online_ids.store("7001", fake.online[:20], has_more=True)
    assert relay_cache.peek_fresh(online_ids.NS, "7001", ()) is None
    assert online_ids.written_age("7001") < 5
    r = _read()
    assert r["partial"] and r["stale"] and r["refreshing"] and len(r["ids"]) == 20 and r["age_s"] < 5, r
    r = _read()
    assert "partial" not in r and len(r["ids"]) == 30, r


def case_kept_window_and_fresh_ttl():
    assert online_ids.MAX_AGE_S == 1200 and online_ids.TTL_S == 120
    fake = _Fake(2)
    _use(fake)
    online_ids.store("7001", fake.online, has_more=True)
    key = (online_ids.NS, "7001", ())
    value, expires_at = relay_cache._cache[key]
    age = online_ids.MAX_AGE_S - 30
    relay_cache._cache[key] = ({**value, "written_at": value["written_at"] - age}, expires_at - age)
    relay_cache._next_sweep_at = 0
    relay_cache._maintain(keep=("x", "x", ()))
    assert key in relay_cache._cache
    r = _read()
    assert r["stale"] and r["partial"] and fake.pages == 1, r


def case_shape():
    rows = [{"id": i, "name": f"n{i}", "username": f"u{i}", "avatar": None, "extra": 1} for i in range(online_ids.CAP + 2)]
    out = online_ids.shape([{"name": "x"}, *rows])
    assert out["ids"] == [str(i) for i in range(online_ids.CAP)] and out["capped"] is True, out["ids"][:3]
    assert out["fans"][0] == {"id": "0", "name": "n0", "username": "u0", "avatar": None}
    assert "partial" not in out
    assert online_ids.shape(rows[:3], partial=True)["partial"] is True
    assert online_ids.shape(None) == {"ids": [], "fans": [], "capped": False}


def _warm(fake: _Fake, aid: str = "7001") -> str:
    with patch.object(online_ids.relay_host, "load_client", return_value=fake):
        return asyncio.run(online_ids.warm_one(aid))


def case_warm_reads_one_page_and_stores_it_partial_and_stale():
    fake = _Fake(50)
    _use(fake)
    assert _warm(fake) == "warmed" and fake.pages == 1, fake.pages
    assert relay_cache.peek_fresh(online_ids.NS, "7001", ()) is None
    value, _ = relay_cache.peek_with_expiry(online_ids.NS, "7001", ())
    assert value["partial"] is True and len(value["ids"]) == 20, value


class _BareList(_Fake):
    def subscribers(self, **kw):
        return super().subscribers(**kw)["list"]


def case_warm_stores_a_bare_list_page():
    full = _BareList(50)
    _use(full)
    assert _warm(full) == "warmed", "OF answers /subscriptions/subscribers with a bare list"
    value, _ = relay_cache.peek_with_expiry(online_ids.NS, "7001", ())
    assert value["partial"] is True and len(value["ids"]) == 20, value
    short = _BareList(3)
    _use(short)
    assert _warm(short) == "warmed"
    assert relay_cache.peek_fresh(online_ids.NS, "7001", ())["ids"] == [str(BIG + i) for i in range(3)]


def case_warm_never_stores_an_unreadable_page_as_nobody_online():
    for answer in (None, {"hasMore": False}, "x"):
        fake = _Fake(3)
        fake.subscribers = lambda _a=answer, **_k: _a
        _use(fake)
        assert _warm(fake) == "failed", answer
        assert relay_cache.peek(online_ids.NS, "7001", ()) is None, answer


def case_fenced_provisional_put_normalizes_extras_and_is_expired():
    _use(_Fake(0))
    with relay_cache.write_fence(online_ids.NS, "7001", ["roster"]) as fence:
        assert relay_cache.put(online_ids.NS, "7001", ("roster",), "hint", online_ids.TTL_S,
                               provisional=True, fence=fence)
    assert relay_cache.peek(online_ids.NS, "7001", ("roster",)) == "hint"
    assert relay_cache.peek_fresh(online_ids.NS, "7001", ("roster",)) is None


def case_read_uses_cache_expiration_for_kept_roster():
    fake = _Fake(4)
    _use(fake)
    online_ids.store("7001", fake.online, has_more=False)
    key = (online_ids.NS, "7001", ())
    value, _ = relay_cache._cache[key]
    relay_cache._cache[key] = (value, online_ids.time.monotonic() - 1)
    reply = _read()
    assert reply["stale"] and reply["refreshing"]


def case_warm_short_page_with_more_is_partial():
    fake = _Fake(50)
    _use(fake)
    subscribers = fake.subscribers

    def short_page(**kwargs):
        return subscribers(**{**kwargs, "limit": 10})

    fake.subscribers = short_page
    assert _warm(fake) == "warmed"
    assert fake.pages == 1
    assert relay_cache.peek(online_ids.NS, "7001", ())["partial"] is True


def case_warm_with_every_fan_on_one_page_is_the_full_list():
    fake = _Fake(4)
    _use(fake)
    assert _warm(fake) == "warmed"
    assert relay_cache.peek_fresh(online_ids.NS, "7001", ())["ids"] == [str(BIG + i) for i in range(4)]


def case_warm_429_cools_without_a_second_page_attempt():
    fake = _Fake(4)
    _use(fake)

    def throttled(**_kwargs):
        fake.pages += 1
        raise OFAPIError("429", response=SimpleNamespace(status_code=429, text="", headers={"Retry-After": "30"}))

    fake.subscribers = throttled
    assert _warm(fake) == "failed"
    assert of_pacing.cooling("7001")
    assert _warm(fake) == "cooling"
    assert fake.pages == 1


def case_warm_short_429_retries_once_per_period_and_cools():
    fake = _Fake(4)
    _use(fake)
    clock = online_ids.time.monotonic()
    start = clock
    absorb_429 = of_pacing.absorb_429

    def sleep(delay):
        nonlocal clock
        clock += delay

    def throttle(**_kwargs):
        fake.pages += 1
        retry = "1" if fake.pages == 1 else "30"
        raise OFAPIError("429", response=SimpleNamespace(status_code=429, text="", headers={"Retry-After": retry}))

    fake.subscribers = throttle
    with patch.object(of_pacing, "_wall", side_effect=lambda: of_pacing.CF_WINDOW_S - 0.5 + clock - start), \
         patch.object(of_pacing, "absorb_429", side_effect=lambda *a, **k: absorb_429(
             *a, **k, sleep=sleep, clock=lambda: clock)), \
         patch.object(online_ids.relay_host, "load_client", return_value=fake), \
         patch.object(online_ids.transaction_ingest, "live_account_ids", return_value=["7001"]):
        asyncio.run(online_ids.warm_tick())
        asyncio.run(online_ids.warm_tick())
    assert fake.pages == 2, fake.pages
    assert of_pacing.cooling("7001", clock=lambda: clock)


def case_warm_tick_logs_timeout_and_returns():
    async def live_accounts():
        await asyncio.sleep(10)

    with patch.object(online_ids, "WARM_TICK_S", 0), \
         patch.object(online_ids.transaction_ingest, "live_account_ids", live_accounts), \
         patch.object(online_ids.log, "info") as info:
        asyncio.run(online_ids.warm_tick())
    assert info.call_count == 1 and "timed_out" in info.call_args.args[0]


def case_cancelling_a_warm_tick_stops_dispatch_after_lane_wait():
    fake = _Fake(4)
    _use(fake)
    release_lane = Event()

    async def go():
        entered_lane = asyncio.Event()
        loop = asyncio.get_running_loop()

        @contextmanager
        def lane(_aid):
            loop.call_soon_threadsafe(entered_lane.set)
            assert release_lane.wait(timeout=5)
            yield

        with patch.object(online_ids.relay_host, "priority_lane_background", lane), \
             patch.object(online_ids.relay_host, "load_client", return_value=fake), \
             patch.object(online_ids.transaction_ingest, "live_account_ids", return_value=["7001", "7002"]):
            tick = asyncio.create_task(online_ids.warm_tick())
            try:
                await asyncio.wait_for(entered_lane.wait(), timeout=5)
                tick.cancel()
                await asyncio.gather(tick, return_exceptions=True)
            finally:
                release_lane.set()

    asyncio.run(go())
    assert fake.pages == 0
    assert "7002" not in online_ids._warmed_period


def case_warm_dead_session_is_excluded_from_the_next_period():
    import notifications_api

    fake = _Fake(4)
    aid = "7011"
    _use(fake, aid)

    def wrong_user(**_kwargs):
        raise OFAPIError("401 Wrong user")

    fake.subscribers = wrong_user
    with patch.object(online_ids.transaction_ingest.account_registry, "list_accounts",
                      return_value=[{"id": aid, "has_session": True}]), \
         patch.object(notifications_api, "notify_session_dead"):
        assert aid in asyncio.run(online_ids.transaction_ingest.live_account_ids())
        assert _warm(fake, aid) == "failed"
        assert aid not in asyncio.run(online_ids.transaction_ingest.live_account_ids())


def case_warm_skips():
    fake = _Fake(50)
    _use(fake)
    online_ids.store("7001", fake.online[:3], has_more=False)
    assert _warm(fake) == "recent"
    key = (online_ids.NS, "7001", ())
    value, expires_at = relay_cache._cache[key]
    value = {**value, "written_at": value["written_at"] - online_ids.WARM_S}
    relay_cache._cache[key] = (value, expires_at - online_ids.WARM_S)
    of_pacing._gates["7001"] = of_pacing._Gate(closed=True, cool_until=online_ids.time.monotonic() + 60)
    assert _warm(fake) == "cooling"
    of_pacing._gates.clear()
    with patch.object(relay_cache, "last_failure_at", return_value=online_ids.time.monotonic()):
        assert _warm(fake) == "held"
    with patch.object(online_ids.platforms, "lack_refusal", return_value="no online list"):
        assert _warm(fake) == "lacks"
    assert fake.pages == 0, fake.pages
    fake.fail = True
    assert _warm(fake) == "failed"
    assert relay_cache._cache[key][0] == value


def case_warm_never_overwrites_a_newer_list():
    fake = _Fake(50)
    _use(fake)
    real = fake.subscribers

    def racing(**kw):
        online_ids.store("7001", fake.online[:40], has_more=False)
        return real(**kw)
    fake.subscribers = racing
    assert _warm(fake) == "overtaken"
    assert len(relay_cache.peek_fresh(online_ids.NS, "7001", ())["ids"]) == 40


def case_warm_cannot_repopulate_an_invalidated_account():
    fake = _Fake(4)
    _use(fake)
    subscribers = fake.subscribers

    def invalidate(**kwargs):
        relay_cache.invalidate_account("7001")
        return subscribers(**kwargs)

    fake.subscribers = invalidate
    assert _warm(fake) == "overtaken"
    assert relay_cache.peek(online_ids.NS, "7001", ()) is None


def case_partial_write_does_not_fence_a_full_fill():
    fake = _Fake(30)
    _use(fake)

    async def fetch_rows():
        online_ids.store("7001", fake.online[:20], has_more=True)
        return fake.online

    asyncio.run(online_ids.read("7001", fetch_rows))
    assert len(relay_cache.peek_fresh(online_ids.NS, "7001", ())["ids"]) == 30
    online_ids.store("7001", fake.online[:10], has_more=True)
    assert len(relay_cache.peek_fresh(online_ids.NS, "7001", ())["ids"]) == 30


def case_warm_tick_spreads_creators_over_the_period_once_each():
    fake = _Fake(50)
    _use(fake)
    aid = next(str(a) for a in range(7000, 9000) if online_ids._slot(str(a), online_ids.WARM_S) > 100)
    slot = online_ids._slot(aid, online_ids.WARM_S)
    calls = []

    async def warm_one(a):
        calls.append(a)
        return "warmed"

    async def live():
        return [aid]
    now = online_ids.time.monotonic()
    with patch.object(online_ids, "warm_one", warm_one), \
         patch.object(online_ids.transaction_ingest, "live_account_ids", live):
        online_ids._t0 = now - slot + 5
        asyncio.run(online_ids.warm_tick())
        assert calls == [], calls
        online_ids._t0 = now - slot - 1
        asyncio.run(online_ids.warm_tick())
        asyncio.run(online_ids.warm_tick())
        assert calls == [aid], calls
        online_ids._t0 -= online_ids.WARM_S
        asyncio.run(online_ids.warm_tick())
        assert calls == [aid, aid], calls


def case_fansly_route_refuses_before_creating_a_client():
    with patch.object(server.platforms.accounts, "get_platform", return_value="fansly"), \
         patch.object(server, "_get_client", side_effect=AssertionError("client reached")):
        result = CLIENT.get("/api/of/v2/subscribers/online-ids", headers={"X-Account-Id": "7001"})
    assert result.status_code == 501, result.text


def case_http_filters_the_shared_roster_for_split_inbox():
    fake = _Fake(3)
    _use(fake)
    headers = {"X-Account-Id": "7001"}
    with patch.object(server.split_inbox, "chatter_inbox_filter", return_value=lambda fid: fid == str(BIG + 1)):
        chatter = CLIENT.get("/api/of/v2/subscribers/online-ids", headers=headers)
    owner = CLIENT.get("/api/of/v2/subscribers/online-ids", headers=headers)
    assert chatter.status_code == owner.status_code == 200
    assert chatter.json()["ids"] == [str(BIG + 1)]
    assert [fan["id"] for fan in chatter.json()["fans"]] == [str(BIG + 1)]
    assert owner.json()["ids"] == [str(BIG + i) for i in range(3)]
    assert fake.pages == 1


def case_http_ignores_user_priority_header():
    fake = _Fake(2)
    _use(fake)
    with patch.object(server, "_get_client", side_effect=lambda: fake if server._current_priority() == "background" else None):
        result = CLIENT.get("/api/of/v2/subscribers/online-ids",
                            headers={"X-Account-Id": "7001", "X-Priority": "user"})
    assert result.status_code == 200 and result.json()["ids"] == [str(BIG), str(BIG + 1)], result.text


if __name__ == "__main__":
    _harness.run()
