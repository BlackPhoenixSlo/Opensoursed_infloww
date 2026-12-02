#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402

_harness.make_client()
import relay_cache  # noqa: E402
import server  # noqa: E402
from of_reads import ReadsMixin  # noqa: E402

BIG = 900000000000000320


class _Fake(ReadsMixin):
    def __init__(self, online: int):
        self.online = [{"id": BIG + i} for i in range(online)]
        self.pages = 0

    def subscribers(self, *, limit=10, offset=0, online=None, **_k):
        assert online is True
        self.pages += 1
        page = self.online[offset:offset + min(limit, 20)]
        return {"list": page, "hasMore": offset + len(page) < len(self.online)}


def _use(fake: _Fake, aid: str = "7001") -> None:
    relay_cache._cache.clear()
    server._current_aid = lambda: aid
    server._get_client = lambda *_a, **_k: fake


def case_pages_to_cap_and_flags_capped():
    fake = _Fake(500)
    _use(fake)
    r = asyncio.run(server.of_subscribers_online_ids())
    assert len(r["ids"]) == server.ONLINE_IDS_CAP, len(r["ids"])
    assert r["capped"] is True
    assert r["ids"][0] == str(BIG), r["ids"][0]
    assert fake.pages == (server.ONLINE_IDS_CAP + 1 + 19) // 20, fake.pages


def case_under_cap_not_capped():
    fake = _Fake(45)
    _use(fake)
    r = asyncio.run(server.of_subscribers_online_ids())
    assert r == {"ids": [str(BIG + i) for i in range(45)], "capped": False}, r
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


if __name__ == "__main__":
    _harness.run()
