#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, event as sa_event, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import fan_reply_control as frc  # noqa: E402
import read_cache  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import FanReplyControl  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
B = IDS["creator_b"]

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _selects(substr: str = "fan_reply_controls") -> list[str]:
    return [s for s in _sql if s.lstrip().upper().startswith("SELECT") and substr in s.lower()]


async def case_reply_stop_and_helpers_hit_read_cache_with_zero_sql():
    now = datetime.utcnow().replace(microsecond=0)
    read_cache.invalidate_all()

    assert await frc.reply_stop(A, 50001, now) is None
    _sql.clear()
    for fid in (50001, 50002, 50003):
        assert await frc.reply_stop(A, fid, now) is None
    assert await frc.controls_map(A, [50001, 50002]) == {}
    assert await frc.stopped_fans(A, [50001, 50002]) == set()
    assert await frc.stopped_anchors(A, {50001: now, 50002: now}) == set()
    assert _selects() == [], ("warm fan_reply_controls cache must issue 0 SQL queries", _selects())


async def case_writes_invalidate_immediately_including_uncommitted_session():
    t0 = datetime.utcnow().replace(microsecond=0)
    read_cache.invalidate_all()
    assert await frc.reply_stop(A, 50101, t0) is None

    async with get_session() as s:
        s.add(FanReplyControl(account_id=A, fan_id=50101, mode="human", version=1, changed_at=t0))
        await s.flush()
        assert await frc.reply_stop(A, 50101, t0, session=s) == "human_only"

    assert await frc.reply_stop(A, 50101, t0) == "human_only"
    assert 50101 in await frc.stopped_fans(A, [50101])

    async with get_session() as s:
        await s.execute(update(FanReplyControl).where(
            FanReplyControl.account_id == A, FanReplyControl.fan_id == 50101,
        ).values(mode="ai", changed_at=t0 + timedelta(seconds=10)))
    assert await frc.reply_stop(A, 50101, t0) == "awaiting_new_message"
    assert await frc.reply_stop(A, 50101, t0 + timedelta(seconds=20)) is None

    async with get_session() as s:
        await s.execute(delete(FanReplyControl).where(
            FanReplyControl.account_id == A, FanReplyControl.fan_id == 50101))
    assert await frc.reply_stop(A, 50101, t0) is None


async def case_agency_isolation_across_cached_accounts():
    t0 = datetime.utcnow().replace(microsecond=0)
    read_cache.invalidate_all()
    async with get_session() as s:
        s.add(FanReplyControl(account_id=A, fan_id=50201, mode="human", version=1, changed_at=t0))

    assert await frc.reply_stop(A, 50201, t0) == "human_only"
    assert await frc.reply_stop(B, 50201, t0) is None
    assert 50201 in await frc.controls_map(A, [50201])
    assert await frc.controls_map(B, [50201]) == {}


_harness.run()
