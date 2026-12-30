#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

import fan_lease  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, FanLease  # noqa: E402


class _Clock:
    def __init__(self, start: datetime):
        self.now = start

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


_CLK = _Clock(datetime(2026, 3, 5, 15, 0, 0))


class _VDateTime(datetime):
    @classmethod
    def utcnow(cls) -> datetime:
        n = _CLK.now
        return datetime(n.year, n.month, n.day, n.hour, n.minute, n.second, n.microsecond)


async def _seed(*aids: str) -> None:
    async with get_session() as s:
        for aid in aids:
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid, nickname=aid))


async def case_cooldown_never_shortens_longer_pause_and_isolates_accounts():
    acct_a, acct_b, fan_id = "nac3_cd_a", "nac3_cd_b", 1001
    await _seed(acct_a, acct_b)
    _CLK.now = datetime(2026, 3, 5, 15, 0, 0)
    with patch.object(fan_lease, "datetime", _VDateTime):
        long_until = await fan_lease.start_fan_cooldown(acct_a, fan_id, cooldown_s=3600)
        _CLK.advance(5)
        after_short = await fan_lease.start_fan_cooldown(acct_a, fan_id, cooldown_s=10)
        async with get_session() as s:
            fa = await s.get(Fan, (acct_a, fan_id))
            fb = await s.get(Fan, (acct_b, fan_id))
        assert fa is not None and fa.automation_paused_until == long_until, (
            f"short cooldown wiped longer pause: expected {long_until}, got {fa.automation_paused_until}"
        )
        assert after_short == long_until, (after_short, long_until)
        assert fb is None, "cross-account leak: acct_b must remain untouched"
        assert await fan_lease.fan_on_cooldown(acct_b, fan_id) is False
        _CLK.advance(20)
        assert await fan_lease.fan_on_cooldown(acct_a, fan_id) is True

        extended = await fan_lease.start_fan_cooldown(acct_a, fan_id, cooldown_s=7200)
        assert extended > long_until, (extended, long_until)
        async with get_session() as s:
            fa2 = await s.get(Fan, (acct_a, fan_id))
        assert fa2.automation_paused_until == extended

        await fan_lease.start_fan_cooldown(acct_a, fan_id, cooldown_s=-5)
        assert await fan_lease.fan_on_cooldown(acct_a, fan_id) is False


async def case_stale_release_never_steals_live_lease_cross_or_same_kind():
    acct_a, acct_b, fan_id = "nac3_ls_a", "nac3_ls_b", 1002
    await _seed(acct_a, acct_b)
    _CLK.now = datetime(2026, 3, 5, 16, 0, 0)
    with patch.object(fan_lease, "datetime", _VDateTime):
        entered_a = asyncio.Event()
        proceed_a = asyncio.Event()

        async def _stalled_send_welcome():
            assert await fan_lease.acquire_fan_lease(acct_a, fan_id, "send_welcome", ttl_s=900)
            entered_a.set()
            await proceed_a.wait()
            await fan_lease.release_fan_lease(acct_a, fan_id)

        task_a = asyncio.create_task(_stalled_send_welcome())
        await entered_a.wait()
        assert await fan_lease.acquire_fan_lease(acct_b, fan_id, "send_welcome", ttl_s=900)

        _CLK.advance(905)
        entered_b = asyncio.Event()
        proceed_b = asyncio.Event()

        async def _live_full_ai():
            assert await fan_lease.acquire_fan_lease(acct_a, fan_id, "full_ai_chat", ttl_s=900)
            entered_b.set()
            await proceed_b.wait()
            await fan_lease.release_fan_lease(acct_a, fan_id, holder="full_ai_chat")

        task_b = asyncio.create_task(_live_full_ai())
        await entered_b.wait()

        proceed_a.set()
        await task_a

        stolen_cross = await fan_lease.acquire_fan_lease(acct_a, fan_id, "send_followup", ttl_s=900)
        assert stolen_cross is False, "stale send_welcome release stole full_ai_chat's live lease"

        async with get_session() as s:
            row = await s.get(FanLease, (acct_a, fan_id))
        assert row is not None and row.automation_kind == "full_ai_chat", row

        _CLK.advance(905)
        entered_b2 = asyncio.Event()
        proceed_b2 = asyncio.Event()

        async def _live_full_ai_second():
            assert await fan_lease.acquire_fan_lease(acct_a, fan_id, "full_ai_chat", ttl_s=900)
            entered_b2.set()
            await proceed_b2.wait()
            await fan_lease.release_fan_lease(acct_a, fan_id, holder="full_ai_chat")

        task_b2 = asyncio.create_task(_live_full_ai_second())
        await entered_b2.wait()

        proceed_b.set()
        await task_b

        stolen_same = await fan_lease.acquire_fan_lease(acct_a, fan_id, "autoreply", ttl_s=900)
        assert stolen_same is False, "stale full_ai_chat release stole newer same-kind live lease"

        proceed_b2.set()
        await task_b2
        assert await fan_lease.acquire_fan_lease(acct_a, fan_id, "autoreply", ttl_s=900) is True
        await fan_lease.release_fan_lease(acct_a, fan_id)
        await fan_lease.release_fan_lease(acct_b, fan_id)


_harness.run(
    case_cooldown_never_shortens_longer_pause_and_isolates_accounts,
    case_stale_release_never_steals_live_lease_cross_or_same_kind,
)
