#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import os
from unittest.mock import patch

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
CLIENT = _harness.make_client()
import of_pacing  # noqa: E402
import online_ids  # noqa: E402
import relay_cache  # noqa: E402
import server  # noqa: E402
from fastapi import HTTPException  # noqa: E402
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
    online_ids._t0 = -1e9
    of_pacing._gates.clear()
    server._current_aid = lambda: aid
    server._get_client = lambda *_a, **_k: fake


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
    relay_cache._cache[key] = (value, online_ids.time.monotonic() - 1)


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


def case_a_failed_read_keeps_the_last_list_and_holds_off():
    fake = _Fake(3)
    _use(fake)
    good = asyncio.run(server.of_subscribers_online_ids())
    _expire()
    fake.fail = True
    r = asyncio.run(server.of_subscribers_online_ids())
    assert r["ids"] == good["ids"] and r["fans"] == good["fans"] and r["stale"] and r["age_s"] < online_ids.MAX_AGE_S, r
    pages = fake.pages
    _expire()
    r = asyncio.run(server.of_subscribers_online_ids())
    assert r["stale"] is True and fake.pages == pages, (r, fake.pages)
    relay_cache._failed.clear()
    fake.fail = False
    r = asyncio.run(server.of_subscribers_online_ids())
    assert "stale" not in r and len(r["ids"]) == 3, r


def case_a_failed_first_read_errors():
    fake = _Fake(3)
    _use(fake)
    fake.fail = True
    try:
        asyncio.run(server.of_subscribers_online_ids())
    except HTTPException:
        pass
    else:
        raise AssertionError("expected the route to error")
    pages = fake.pages
    with patch.object(relay_cache.relay_coalesce, "priority_class", return_value="background"):
        r = asyncio.run(server.of_subscribers_online_ids())
    assert r.get("pending") is True and fake.pages == pages, (r, fake.pages)


def case_a_cooling_gate_skips_the_read():
    fake = _Fake(4)
    _use(fake)
    good = asyncio.run(server.of_subscribers_online_ids())
    _expire()
    of_pacing._gates["7001"] = of_pacing._Gate(closed=True, cool_until=online_ids.time.monotonic() + 60)
    r = asyncio.run(server.of_subscribers_online_ids())
    assert r["ids"] == good["ids"] and r["stale"] and fake.pages == 1, (r, fake.pages)
    of_pacing._gates["7001"].cool_until = 0
    asyncio.run(server.of_subscribers_online_ids())
    assert fake.pages == 2, fake.pages


def case_old_roster_expires_and_invalidation_clears_the_hold():
    fake = _Fake(3)
    _use(fake)
    asyncio.run(server.of_subscribers_online_ids())
    _expire()
    fake.fail = True
    assert asyncio.run(server.of_subscribers_online_ids())["stale"]
    key = (online_ids.NS, "7001", ())
    value, expires_at = relay_cache._cache[key]
    relay_cache._cache[key] = (value, expires_at - online_ids.MAX_AGE_S)
    assert asyncio.run(server.of_subscribers_online_ids())["pending"]
    relay_cache.invalidate_account("7001")
    fake.fail = False
    assert asyncio.run(server.of_subscribers_online_ids())["ids"] == [str(BIG + i) for i in range(3)]


def case_fansly_route_refuses_before_creating_a_client():
    with patch.object(server.platforms.accounts, "get_platform", return_value="fansly"), \
         patch.object(server, "_get_client", side_effect=AssertionError("client reached")):
        result = CLIENT.get("/api/of/v2/subscribers/online-ids", headers={"X-Account-Id": "7001"})
    assert result.status_code == 501, result.text


def case_http_ignores_user_priority_header():
    fake = _Fake(2)
    _use(fake)
    with patch.object(server, "_get_client", side_effect=lambda: fake if server._current_priority() == "background" else None):
        result = CLIENT.get("/api/of/v2/subscribers/online-ids",
                            headers={"X-Account-Id": "7001", "X-Priority": "user"})
    assert result.status_code == 200 and result.json()["ids"] == [str(BIG), str(BIG + 1)], result.text


if __name__ == "__main__":
    _harness.run()
