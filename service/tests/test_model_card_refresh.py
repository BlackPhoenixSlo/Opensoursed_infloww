#!/usr/bin/env python3
import _harness  # noqa: F401

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import account_health  # noqa: E402
import model_card_refresh as mcr  # noqa: E402
import model_card_snapshot as mcs  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account  # noqa: E402

LIVE, DEAD, FANSLY = "8200001", "8200002", "8200003"
T0 = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=LIVE, nickname="live_c"))
        s.add(Account(id=DEAD, nickname="dead_c"))
        s.add(Account(id=FANSLY, nickname="fansly_c"))
        await s.commit()


asyncio.run(_seed())


def case_dedupes_100_simultaneous_refreshes_and_skips_dead_and_unsupported():
    calls: list[tuple[str, str]] = []

    class _FakeClient:
        def __init__(self, aid: str):
            self.aid = aid

        def me(self):
            calls.append((self.aid, "profile"))
            return {"id": self.aid, "name": f"Name {self.aid}", "username": f"u{self.aid}", "subscribePrice": 0}

        def subscription_counts_all(self):
            calls.append((self.aid, "active"))
            return {"subscribers": {"active": 55, "all": 60, "expired": 5}}

        def subscribers_chart(self, start=None, end=None, by=None):
            calls.append((self.aid, "new_fans"))
            return {
                "subscribers": 9,
                "subscribes": [
                    {"date": "2026-12-16T00:00:00+00:00", "count": 4},
                    {"date": "2026-12-17T00:00:00+00:00", "count": 5},
                ],
            }

    async def _is_dead(aid: str) -> bool:
        return aid == DEAD

    async def _is_deact(_aid: str) -> bool:
        return False

    async def go():
        with patch.object(account_health, "is_session_dead", side_effect=_is_dead), \
             patch.object(account_health, "is_deactivated", side_effect=_is_deact), \
             patch.object(mcr.platforms, "lacks_reason", side_effect=lambda aid, name: "not_built" if aid == FANSLY and name == "subscribers_chart" else None), \
             patch.object(mcr.client_pool, "get", side_effect=lambda aid: _FakeClient(aid)):
            await asyncio.gather(*(mcr.enqueue_stale([LIVE, DEAD, FANSLY], now=T0.replace(tzinfo=None)) for _ in range(100)))
            pending = [t for t in list(mcr._INFLIGHT.values()) if not t.done()]
            if pending:
                await asyncio.gather(*pending)

    asyncio.run(go())
    assert calls.count((LIVE, "profile")) == 1, calls
    assert calls.count((LIVE, "active")) == 1, calls
    assert calls.count((LIVE, "new_fans")) == 1, calls
    assert not any(aid == DEAD for aid, _ in calls), calls
    assert (FANSLY, "new_fans") not in calls, calls
    snap = asyncio.run(mcs.load_snapshots([LIVE]))[LIVE]
    assert snap["active_fans"] == 55
    assert snap["profile"]["username"] == f"u{LIVE}"


def case_live_new_subscriber_toast_bumps_active_and_today_counts():
    asyncio.run(mcs.save_active_fans(LIVE, {"subscribers": {"active": 100}}, now=T0))
    asyncio.run(mcs.save_today_new_fans(LIVE, "2026-12-17", 4, now=T0))
    assert asyncio.run(mcs.bump_new_sub(LIVE, 2, now=T0)) is True
    snap = asyncio.run(mcs.load_snapshots([LIVE]))[LIVE]
    assert snap["active_fans"] == 102
    assert snap["today_new_fans"] == 6
    assert snap["active_at"] == "2026-12-17T12:00:00Z"

    next_day = T0 + timedelta(days=1)
    assert asyncio.run(mcs.bump_new_sub(LIVE, 1, now=next_day)) is True
    snap2 = asyncio.run(mcs.load_snapshots([LIVE]))[LIVE]
    assert snap2["active_fans"] == 103
    assert snap2["today_new_fans"] == 6


def case_fresh_and_retry_blocked_accounts_are_skipped():
    now_naive = T0.replace(tzinfo=None)
    fresh_snap = {
        "profile_at": "2026-12-17T11:55:00Z",
        "active_at": "2026-12-17T11:55:00Z",
        "today_day": "2026-12-17",
        "today_at": "2026-12-17T11:55:00Z",
        "retry_after": None,
    }
    assert mcr.stale_fields(fresh_snap, chart_supported=True, now=now_naive) == ()
    blocked_snap = {**fresh_snap, "active_at": "2026-12-17T09:00:00Z", "retry_after": "2026-12-17T12:10:00Z"}
    assert mcr.stale_fields(blocked_snap, chart_supported=True, now=now_naive) == ()
    assert "active" in mcr.stale_fields(blocked_snap, chart_supported=True, now=now_naive, force=True)


_harness.run()
