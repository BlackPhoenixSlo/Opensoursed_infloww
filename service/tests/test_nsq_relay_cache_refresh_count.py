#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
from contextlib import ExitStack  # noqa: E402
from unittest.mock import patch  # noqa: E402

import relay_cache  # noqa: E402
import server  # noqa: E402
import split_inbox  # noqa: E402

ME = {"id": 1, "name": "me"}


def _ns(ns: str) -> dict[str, int]:
    return relay_cache.stats()["namespaces"].get(ns, {})


class _Client:
    def __init__(self):
        self.calls = 0

    def me(self):
        self.calls += 1
        return dict(ME)


def _users_me_patches(stack: ExitStack, aid: str, client: _Client) -> None:
    def warm_fetch(_ck, _aid, read):
        async def _fetch():
            return read(client)
        return _fetch

    async def no_filter(_aid):
        return None
    stack.enter_context(patch.object(server, "_current_aid", lambda: aid))
    stack.enter_context(patch.object(server, "_users_me_read", client.me))
    stack.enter_context(patch.object(server, "_warm_fetch", warm_fetch))
    stack.enter_context(patch.object(split_inbox, "chatter_inbox_filter", no_filter))


def _reset() -> None:
    relay_cache._hits.clear()
    relay_cache._misses.clear()
    for d in ("_stale_hits", "_refreshes"):
        getattr(relay_cache, d, {}).clear()


async def case_bypass_reads_count_as_refreshes_not_misses():
    aid, client = "acct-rc1", _Client()
    relay_cache.invalidate("users_me", aid)
    _reset()
    with ExitStack() as stack:
        _users_me_patches(stack, aid, client)
        await server.users_me()
        for _ in range(3):
            assert await server._users_me_bypass(aid) is True
        for _ in range(4):
            assert await server.users_me() == ME
    assert client.calls == 4, client.calls
    assert _ns("users_me") == {"hits": 4, "stale_hits": 0, "misses": 1, "refreshes": 3}, _ns("users_me")


async def case_max_age_read_uses_the_plain_entry_then_its_own_key():
    aid, client = "acct-rc2", _Client()
    relay_cache.invalidate("users_me", aid)
    _reset()
    with ExitStack() as stack:
        _users_me_patches(stack, aid, client)
        await server._users_me_bypass(aid)
        await server.users_me(max_age=300)
        assert client.calls == 1 and _ns("users_me")["misses"] == 0, ("fresh plain entry serves max_age", _ns("users_me"))
        relay_cache.invalidate("users_me", aid)
        await server.users_me(max_age=300)
        await server.users_me(max_age=300)
        await server.users_me()
    assert relay_cache.peek_fresh("users_me", aid, ("users_me", "max_age", 300)) is not None
    assert client.calls == 3, client.calls
    assert _ns("users_me") == {"hits": 1, "stale_hits": 0, "misses": 2, "refreshes": 1}, _ns("users_me")


async def case_swr_serve_is_a_stale_hit_and_its_revalidation_a_refresh():
    ns, aid = "rc_swr", "acct-rc3"
    _reset()
    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        return calls
    assert await relay_cache.get_or_fetch(ns, aid, (), 60, fetch, stale_while_revalidate=600) == 1
    key = (ns, aid, ())
    relay_cache._cache[key] = (1, relay_cache.time.monotonic() - 1)
    assert await relay_cache.get_or_fetch(ns, aid, (), 60, fetch, stale_while_revalidate=600) == 1
    for _ in range(50):
        if key not in relay_cache._revalidating:
            break
        await asyncio.sleep(0.01)
    assert calls == 2 and relay_cache.peek_fresh(ns, aid, ()) == 2
    assert await relay_cache.get_or_fetch(ns, aid, (), 60, fetch, stale_while_revalidate=600) == 2
    assert _ns(ns) == {"hits": 2, "stale_hits": 1, "misses": 1, "refreshes": 1}, _ns(ns)


_harness.run()
