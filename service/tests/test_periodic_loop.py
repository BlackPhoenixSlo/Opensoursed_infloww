#!/usr/bin/env python3
import _harness

import asyncio  # noqa: E402
import importlib  # noqa: E402
import os  # noqa: E402
from unittest.mock import patch  # noqa: E402

import server  # noqa: E402
import db_retention  # noqa: E402
import diag_api  # noqa: E402
import img_api  # noqa: E402

db_engine = importlib.import_module("db.engine")


# BaseException: _periodic swallows Exception and handles CancelledError, so only this ends the fake loop
class _StopLoop(BaseException):
    pass


async def _drive(coro_factory, *, ticks: int):
    slept: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(d, *a, **kw):
        slept.append(d)
        if len(slept) > ticks:
            raise _StopLoop
        await real_sleep(0)

    asyncio.sleep = fake_sleep       # type: ignore[assignment]
    try:
        try:
            await coro_factory()
        except _StopLoop:
            pass
    finally:
        asyncio.sleep = real_sleep   # type: ignore[assignment]
    return slept


def case_first_pass_waits_a_full_interval_by_default() -> None:
    calls = []

    async def work():
        calls.append(1)

    slept = asyncio.run(_drive(
        lambda: server._periodic("t", 3600, work), ticks=3,
    ))
    assert slept[:3] == [3600, 3600, 3600], f"expected a steady interval, got {slept[:3]}"
    assert len(calls) == 3, f"work ran {len(calls)} times, expected 3"


def case_first_after_s_moves_only_the_first_pass() -> None:
    async def work():
        return None

    slept = asyncio.run(_drive(
        lambda: server._periodic("t", 86_400, work, first_after_s=300), ticks=3,
    ))
    assert slept[0] == 300, f"first pass should wait the grace, waited {slept[0]}"
    assert slept[1:3] == [86_400, 86_400], (
        f"after the first pass it must settle onto the interval, got {slept[1:3]}"
    )


def case_a_failing_cycle_does_not_kill_the_sweeper() -> None:
    calls = []

    async def work():
        calls.append(1)
        raise RuntimeError("boom")

    slept = asyncio.run(_drive(
        lambda: server._periodic("t", 60, work), ticks=3,
    ))
    assert len(calls) == 3, f"loop stopped after {len(calls)} failures, expected to keep going"
    assert slept[:3] == [60, 60, 60], f"cadence should be unaffected by failures, got {slept[:3]}"


def case_cancellation_returns_cleanly() -> None:
    async def work():
        return None

    async def scenario():
        task = asyncio.create_task(server._periodic("t", 0.01, work))
        await asyncio.sleep(0)
        task.cancel()
        await task
        return task

    task = asyncio.run(scenario())
    assert task.done() and not task.cancelled(), (
        "_periodic should swallow its cancellation and return, so shutdown is quiet"
    )
    assert task.exception() is None, f"cancellation raised {task.exception()!r}"


def case_the_real_sweepers_ask_for_the_right_first_delay() -> None:
    grace = db_retention._EVICT_BOOT_GRACE_S
    expectations = [
        (db_retention, "_audit_retention_evictor_loop", grace, "_audit_retention_sweep"),
        (img_api, "_img_cache_evictor_loop", img_api._IMG_CACHE_EVICT_INTERVAL_S, "_img_cache_sweep"),
        (diag_api, "_perflog_evictor_loop", diag_api._PERFLOG_EVICT_INTERVAL_S, "_perflog_sweep"),
    ]

    async def _noop() -> None:
        return None

    for mod, name, want_first, sweep_attr in expectations:
        original = getattr(mod, sweep_attr)
        setattr(mod, sweep_attr, _noop)
        try:
            slept = asyncio.run(_drive(getattr(mod, name), ticks=1))
        finally:
            setattr(mod, sweep_attr, original)
        assert slept[0] == want_first, (
            f"{name} waits {slept[0]}s before its first sweep, expected "
            f"{want_first}s. A daily sweeper that opens with its full interval "
            f"never runs at all on a relay that restarts more often than that."
        )
    assert grace < db_retention._AUDIT_EVICT_INTERVAL_S, (
        "the boot grace must be shorter than the interval it front-runs, or it "
        "is not a grace"
    )


def case_retention_sweeps_stagger_deterministically_per_cell() -> None:
    async def _noop(*_a, **_kw) -> None:
        return None

    cells = [f"s0{i}" for i in range(1, 9)]
    loops = [
        ("_audit_retention_evictor_loop", db_retention._EVICT_BOOT_GRACE_S, db_retention._AUDIT_EVICT_INTERVAL_S, True),
        ("_db_optimize_loop", db_retention._DB_OPTIMIZE_INTERVAL_S, db_retention._DB_OPTIMIZE_INTERVAL_S, False),
        ("_wal_trim_loop", db_retention._WAL_TRIM_INTERVAL_S, db_retention._WAL_TRIM_INTERVAL_S, False),
        ("_payload_size_cap_loop", db_retention._PAYLOAD_CAP_INTERVAL_S, db_retention._PAYLOAD_CAP_INTERVAL_S, False),
    ]

    with (
        patch.object(db_retention, "_audit_retention_sweep", _noop),
        patch.object(db_engine, "optimize", _noop),
        patch.object(db_engine, "trim_wal", _noop),
        patch.object(db_retention, "_maybe_convert_to_incremental_autovacuum", _noop),
        patch.object(db_retention, "_payload_size_cap_sweep", _noop),
    ):
        for name, base, interval, has_grace in loops:
            fn = getattr(db_retention, name)
            with patch.dict(os.environ, {}, clear=False):
                for k in ("OI_CELL_ID", "OI_SHARD", "OI_ORIGIN"):
                    os.environ.pop(k, None)
                plain = asyncio.run(_drive(fn, ticks=2))
            assert plain[:2] == [base, interval], (name, plain)

            firsts: list[float] = []
            for cid in cells:
                with patch.dict(os.environ, {"OI_CELL_ID": cid}, clear=False):
                    slept1 = asyncio.run(_drive(fn, ticks=2))
                    slept2 = asyncio.run(_drive(fn, ticks=2))
                assert slept1 == slept2, f"{name} stagger not deterministic for {cid}: {slept1} vs {slept2}"
                assert slept1[1] == interval, f"{name} second tick must equal interval: {slept1}"
                if has_grace:
                    assert base <= slept1[0] < interval, f"{name} first tick {slept1[0]} outside [{base}, {interval})"
                else:
                    floor = min(300.0, interval * 0.25)
                    assert floor < slept1[0] <= interval, f"{name} first tick {slept1[0]} outside ({floor}, {interval}]"
                firsts.append(slept1[0])
            assert len(set(firsts)) == len(cells), f"{name} collided across cells: {firsts}"

        with patch.dict(os.environ, {"OI_SHARD": "s04"}, clear=False):
            os.environ.pop("OI_CELL_ID", None)
            os.environ.pop("OI_ORIGIN", None)
            by_shard = asyncio.run(_drive(db_retention._wal_trim_loop, ticks=1))[0]
        with patch.dict(os.environ, {"OI_ORIGIN": "https://s04.example.com"}, clear=False):
            os.environ.pop("OI_CELL_ID", None)
            os.environ.pop("OI_SHARD", None)
            by_origin = asyncio.run(_drive(db_retention._wal_trim_loop, ticks=1))[0]
        assert 150.0 < by_shard < db_retention._WAL_TRIM_INTERVAL_S, by_shard
        assert by_origin == db_retention._WAL_TRIM_INTERVAL_S, by_origin


_harness.run(
    case_first_pass_waits_a_full_interval_by_default,
    case_first_after_s_moves_only_the_first_pass,
    case_a_failing_cycle_does_not_kill_the_sweeper,
    case_cancellation_returns_cleanly,
    case_the_real_sweepers_ask_for_the_right_first_delay,
    case_retention_sweeps_stagger_deterministically_per_cell,
)
