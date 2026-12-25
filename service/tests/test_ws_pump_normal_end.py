#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import types  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
from of_ws import SessionDead  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID = "acc_normal_end"
SPIN_LIMIT = 200


class _Done(asyncio.CancelledError):
    pass


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.pauses: list[float] = []
        self.on_sleep = None

    async def sleep(self, delay: float) -> None:
        self.pauses.append(delay)
        self.now += delay
        if self.on_sleep is not None:
            await self.on_sleep()

    def __getattr__(self, name: str):
        return getattr(asyncio, name)


class _Socket:
    def __init__(self, clock: _Clock, run) -> None:
        self.clock, self.run = clock, run

    async def events(self):
        if isinstance(self.run, BaseException):
            raise self.run
        self.clock.now += self.run
        return
        yield


@contextlib.contextmanager
def _pump(clock: _Clock, runs, off=lambda: False):
    connects: list[float] = []
    todo = iter(runs)

    def ws(_client):
        connects.append(clock.now)
        if len(connects) > SPIN_LIMIT:
            raise _Done()
        run = next(todo, None)
        if run is None:
            raise _Done()
        return _Socket(clock, run)

    async def is_deactivated(_aid):
        return off()

    backend = types.SimpleNamespace(ws=ws)
    platform = types.SimpleNamespace(backend=backend, label="Test")
    with patch.multiple(platforms, for_account=lambda aid: platform, unknown_refusal=lambda aid: None), \
            patch.object(account_registry, "get_account", lambda aid: {"id": aid, "nickname": aid}), \
            patch.object(account_health, "is_deactivated", is_deactivated), \
            patch.multiple(server, asyncio=clock, _load_client=lambda aid: object(),
                           _time_mod=types.SimpleNamespace(monotonic=lambda: clock.now)):
        yield connects


async def _run(runs) -> tuple[list[float], list[float]]:
    clock = _Clock()
    with _pump(clock, runs) as connects:
        with contextlib.suppress(_Done):
            await server._ws_pump_for_account(AID)
    return connects, clock.pauses


async def case_a_socket_that_always_ends_at_once_connects_a_bounded_number_of_times() -> None:
    clock = _Clock()

    async def stop_after_an_hour():
        if clock.now >= 1000 + 3600:
            raise _Done()

    clock.on_sleep = stop_after_an_hour
    with _pump(clock, iter(lambda: 0.0, None)) as connects:
        with contextlib.suppress(_Done):
            await server._ws_pump_for_account(AID)
    assert len(connects) <= 130, f"{len(connects)} connects, {len(clock.pauses)} pauses in one hour"


async def case_a_lone_end_rebuilds_quickly_and_fast_ends_back_off_to_a_ceiling() -> None:
    connects, pauses = await _run([0.0] * 9)
    assert len(connects) == 10 and len(pauses) == 9, (connects, pauses)
    assert 0 < pauses[0] <= 3, pauses
    assert pauses == sorted(pauses) and pauses[1] > pauses[0], pauses
    assert pauses[-3:] == [30.0] * 3, pauses


async def case_a_socket_that_stayed_up_resets_the_wait() -> None:
    _, pauses = await _run([0.0] * 8 + [3600.0, 0.0])
    assert pauses[7] == 30.0, pauses
    assert pauses[8] == pauses[0], pauses
    assert pauses[9] == pauses[1], pauses


async def case_error_waits_between_fast_ends_do_not_reset_the_wait() -> None:
    _, pauses = await _run([0.0] * 8 + [HTTPException(503, "no session")] * 2 + [0.0])
    assert pauses[7:] == [30.0, 30, 30, 30.0], pauses


async def case_cancelling_during_the_wait_ends_the_pump_at_once() -> None:
    clock, waiting = _Clock(), asyncio.Event()

    async def hang():
        waiting.set()
        await asyncio.Future()

    clock.on_sleep = hang
    with _pump(clock, [0.0] * 5) as connects:
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            await asyncio.wait_for(waiting.wait(), 5)
        finally:
            task.cancel()
            await asyncio.wait({task}, timeout=5)
    assert task.cancelled(), task
    assert len(connects) == 1, connects


async def case_a_creator_deactivated_during_the_wait_is_not_reconnected() -> None:
    clock, off = _Clock(), []

    async def deactivate():
        off.append(True)

    clock.on_sleep = deactivate
    with _pump(clock, [0.0] * 5, off=lambda: bool(off)) as connects:
        try:
            result = await server._ws_pump_for_account(AID)
        except _Done:
            result = "reconnected"
    assert result is False, result
    assert len(connects) == 1, connects


async def case_the_error_branches_keep_their_waits_and_a_dead_session_parks() -> None:
    _, pauses = await _run([HTTPException(503, "no session"), RuntimeError("boom"), HTTPException(503, "no session")])
    assert pauses == [30, 10, 30], pauses

    clock, marked = _Clock(), []

    async def mark(aid, reason, *, current=None):
        marked.append((aid, reason))
        return True

    with _pump(clock, [SessionDead("session_expired")]) as connects, \
            patch.object(account_health, "mark_session_dead", mark), \
            patch.object(server, "_invalidate_client", lambda aid: None):
        assert await server._ws_pump_for_account(AID) is True
    assert (marked, clock.pauses, len(connects)) == ([(AID, "session_expired")], [], 1), (marked, clock.pauses)


_harness.run()
