from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable, Iterable
from typing import Any

import read_cache
from db import engine as db_engine

_flights: dict[Hashable, asyncio.Task[Any]] = {}


async def single_flight(key: Hashable, fetch: Callable[[], Awaitable[Any]]) -> Any:
    task = _flights.get(key)
    if task is None:
        task = asyncio.ensure_future(fetch())
        _flights[key] = task

        def _done(t: asyncio.Task[Any]) -> None:
            if _flights.get(key) is t:
                _flights.pop(key, None)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(_done)
    return await asyncio.shield(task)


async def load(
    tables: tuple[str, ...],
    key: Hashable,
    fetch: Callable[[], Awaitable[Any]],
    *,
    account_id: str | None = None,
    ttl_s: float | None = None,
    cacheable: Callable[[Any], bool] | None = None,
) -> Any:
    hit, value = read_cache.get(tables, key, account_id=account_id, ttl_s=ttl_s)
    if hit:
        return value
    st = read_cache.stamp(tables, account_id=account_id)

    async def _run() -> Any:
        value = await fetch()
        if cacheable is None or cacheable(value):
            read_cache.store(tables, key, value, st, account_id=account_id, ttl_s=ttl_s)
        return value

    return await single_flight((db_engine.engine.url, tables, account_id, key, st), _run)


async def load_per_account(
    tables: tuple[str, ...],
    account_ids: Iterable[str],
    key: Callable[[str], Hashable],
    fetch: Callable[[list[str]], Awaitable[dict[str, Any]]],
    *,
    default: Any = None,
    ttl_s: float | None = None,
) -> dict[str, Any]:
    uniq = list(dict.fromkeys(account_ids))
    vals: dict[str, Any] = {}
    miss: list[str] = []
    for aid in uniq:
        hit, value = read_cache.get(tables, key(aid), account_id=aid, ttl_s=ttl_s)
        if hit:
            vals[aid] = value
        else:
            miss.append(aid)
    if miss:
        stamps = {aid: read_cache.stamp(tables, account_id=aid) for aid in miss}
        found = await fetch(miss)
        for aid in miss:
            vals[aid] = found.get(aid, default)
            read_cache.store(tables, key(aid), vals[aid], stamps[aid], account_id=aid, ttl_s=ttl_s)
    return {aid: vals[aid] for aid in uniq}
