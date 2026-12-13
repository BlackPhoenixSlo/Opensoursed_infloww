#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import automation_executor as ax  # noqa: E402
from automation_executor import run_once  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account  # noqa: E402
import relay_cache  # noqa: E402


class _CountingFollowOF:
    def __init__(self, expired: list[dict], users: dict[int, dict]):
        self.expired = expired
        self.users = users
        self.get_user_calls = 0
        self.followed: list[int] = []
        self.resubscribed: list[int] = []

    def recent_expired_subscribers(self):
        return {"list": self.expired, "hasMore": False}

    def get_user(self, user_id):
        self.get_user_calls += 1
        return self.users.get(int(user_id), {})

    def follow_user(self, user_id):
        self.followed.append(int(user_id))
        return {"success": True}

    def resubscribe_user(self, user_id):
        self.resubscribed.append(int(user_id))
        return {"success": True}


async def _seed(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def case_reuses_complete_expired_rows_for_skips_and_rechecks_before_write():
    relay_cache._cache.clear()
    aid = "nau_af_expired"
    await _seed(aid)
    expired = [
        {"id": 91000 + i, "subscribePrice": 0 if i % 5 != 0 else 9.99,
         "subscribedBy": False, "subscribedByExpireDate": None}
        for i in range(20)
    ]
    fake = _CountingFollowOF(expired, {u["id"]: u for u in expired})
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "auto_follow", payload={
        "action": "follow", "dry_run": False, "daily_cap": 15,
        "targets": {"source": "expired"}, "money_gate": True,
    })
    assert res["followed"] == 15 and res["paid_profile_skipped"] == 4, res
    assert len(fake.followed) == 15, fake.followed
    assert fake.get_user_calls == 15, f"expected 0 get_user calls for 4 paid skips and live recheck on 15 writes, got {fake.get_user_calls}"


async def case_mid_batch_price_increase_blocked_by_live_recheck():
    relay_cache._cache.clear()
    aid = "nau_af_price_flip"
    await _seed(aid)
    expired = [
        {"id": 94001, "subscribePrice": 0, "subscribedBy": False, "subscribedByExpireDate": None},
        {"id": 94002, "subscribePrice": 0, "subscribedBy": False, "subscribedByExpireDate": None},
    ]
    relay_cache.put("get_user", aid, ("94001",), dict(expired[0]), ttl_seconds=120.0)
    users = {
        94001: {"id": 94001, "subscribePrice": 14.99, "subscribedBy": False, "subscribedByExpireDate": None},
        94002: {"id": 94002, "subscribePrice": 0, "subscribedBy": False, "subscribedByExpireDate": None},
    }
    fake = _CountingFollowOF(expired, users)
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "auto_follow", payload={
        "action": "follow", "dry_run": False, "daily_cap": 5,
        "targets": {"source": "expired"}, "money_gate": True,
    })
    assert res["paid_profile_skipped"] == 1 and res["followed"] == 1, res
    assert fake.followed == [94002], fake.followed
    assert fake.get_user_calls == 2, fake.get_user_calls


async def case_incomplete_rows_still_fallback_to_get_user_for_money_gate():
    relay_cache._cache.clear()
    aid = "nau_af_fallback"
    await _seed(aid)
    expired = [
        {"id": 92001, "subscribePrice": 0, "subscribedBy": False},
        {"id": 92002, "subscribePrice": False, "subscribedBy": False, "subscribedByExpireDate": None},
    ]
    users = {
        92001: {"id": 92001, "subscribePrice": 12.99, "subscribedBy": False, "subscribedByExpireDate": None},
        92002: {"id": 92002, "subscribePrice": 0, "subscribedBy": False, "subscribedByExpireDate": "2026-01-01"},
    }
    fake = _CountingFollowOF(expired, users)
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "auto_follow", payload={
        "action": "follow", "dry_run": False, "daily_cap": 10,
        "targets": {"source": "expired"}, "money_gate": True,
    })
    assert fake.get_user_calls == 2, fake.get_user_calls
    assert res["paid_profile_skipped"] == 1 and res["refollowed"] == 1, res
    assert fake.followed == [] and fake.resubscribed == [92002], (fake.followed, fake.resubscribed)


async def case_dry_run_preview_reuses_prefetched_expired_rows():
    relay_cache._cache.clear()
    aid = "nau_af_preview"
    await _seed(aid)
    expired = [
        {"id": 93000 + i, "subscribePrice": 0, "subscribedBy": False, "subscribedByExpireDate": None}
        for i in range(5)
    ]
    fake = _CountingFollowOF(expired, {})
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "auto_follow", payload={
        "action": "follow", "dry_run": True, "daily_cap": 5,
        "targets": {"source": "expired"}, "money_gate": True,
    })
    assert len(res["would_follow"]) == 5 and fake.get_user_calls == 0, (res, fake.get_user_calls)


if __name__ == "__main__":
    _harness.run(
        case_reuses_complete_expired_rows_for_skips_and_rechecks_before_write,
        case_mid_batch_price_increase_blocked_by_live_recheck,
        case_incomplete_rows_still_fallback_to_get_user_for_money_gate,
        case_dry_run_preview_reuses_prefetched_expired_rows,
    )
