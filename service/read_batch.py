from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import Select, literal_column, union_all
from sqlalchemy.exc import TimeoutError as DbTimeout

from db.engine import get_session

log = logging.getLogger(__name__)

MAX_PARTS = 50

_Read = tuple[Select, asyncio.Future]
_lanes: dict[tuple[asyncio.AbstractEventLoop, str], list[_Read]] = {}
_tasks: set[asyncio.Task[None]] = set()


async def rows(name: str, stmt: Select) -> list[Any]:
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    lane = _lanes.get((loop, name))
    if lane is None:
        _lanes[(loop, name)] = [(stmt, fut)]
        task = loop.create_task(_drain((loop, name)))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    else:
        lane.append((stmt, fut))
    return await fut


async def _drain(key: tuple[asyncio.AbstractEventLoop, str]) -> None:
    lane = _lanes[key]
    batch: list[_Read] = []
    try:
        while lane:
            batch = [r for r in lane[:MAX_PARTS] if not r[1].done()]
            del lane[:MAX_PARTS]
            if batch:
                await _answer(key[1], batch)
    finally:
        del _lanes[key]
        for _, fut in (*batch, *lane):
            if not fut.done():
                fut.cancel()


async def _answer(name: str, batch: list[_Read]) -> None:
    try:
        found = await _read([stmt for stmt, _ in batch])
    except Exception as exc:  # noqa: BLE001
        if len(batch) == 1 or isinstance(exc, DbTimeout):
            for _, fut in batch:
                if not fut.done():
                    fut.set_exception(exc)
            return
        log.warning("shared %s read of %d failed, reading each alone: %s", name, len(batch), type(exc).__name__)
        await asyncio.gather(*(_answer(name, [read]) for read in batch))
        return
    for (_, fut), part in zip(batch, found):
        if not fut.done():
            fut.set_result(part)


async def _read(stmts: list[Select]) -> list[list[Any]]:
    async with get_session() as s:
        if len(stmts) == 1:
            return [[tuple(r) for r in (await s.execute(stmts[0])).all()]]
        out: list[list[Any]] = [[] for _ in stmts]
        parts = (stmt.add_columns(literal_column(str(i)).label("part")) for i, stmt in enumerate(stmts))
        for r in (await s.execute(union_all(*parts))).all():
            out[r[-1]].append(tuple(r[:-1]))
        return out
