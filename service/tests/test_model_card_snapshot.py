#!/usr/bin/env python3
import _harness  # noqa: F401

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete  # noqa: E402

import model_card_snapshot as mcs  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account  # noqa: E402

A1, A2, A3 = "8100001", "8100002", "8100003"
T1 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 12, 17, 10, 20, tzinfo=timezone.utc)


async def _seed() -> None:
    async with get_session() as s:
        for aid in (A1, A2, A3):
            s.add(Account(id=aid, nickname=f"creator_{aid}"))
        await s.commit()


asyncio.run(_seed())


def case_profile_allowlist_and_null_avatar_semantics():
    raw = {
        "id": A1,
        "name": "Creator One",
        "username": "creator1",
        "avatar": None,
        "avatarThumbs": None,
        "subscribePrice": 0,
        "isFree": True,
        "email": "secret@example.invalid",
        "authToken": "never-store",
        "chatMessagesCount": 99,
    }
    ok = asyncio.run(mcs.save_profile(A1, raw, now=T1))
    assert ok is True
    snap = asyncio.run(mcs.load_snapshots([A1]))[A1]
    assert snap["profile"] == {
        "id": A1,
        "name": "Creator One",
        "username": "creator1",
        "avatar": None,
        "avatarThumbs": None,
        "subscribePrice": 0,
        "isFree": True,
    }, snap["profile"]
    assert snap["profile_at"] == "2026-12-17T10:00:00Z"
    assert snap["active_fans"] is None


def case_active_fans_zero_and_independent_upserts():
    assert asyncio.run(mcs.save_active_fans(A1, {"subscribers": {"active": 0, "all": 5}}, now=T1)) is True
    snap = asyncio.run(mcs.load_snapshots([A1]))[A1]
    assert snap["active_fans"] == 0
    assert snap["profile"]["username"] == "creator1"

    assert asyncio.run(mcs.save_active_fans(A1, {"subscribers": {"active": "bad"}}, now=T2)) is False
    assert asyncio.run(mcs.save_active_fans(A1, {"subscribers": {"active": True}}, now=T2)) is False
    assert asyncio.run(mcs.save_active_fans(A1, {"subscribers": {"active": -3}}, now=T2)) is False
    assert asyncio.run(mcs.save_profile(A1, {"not_a_profile": True}, now=T2)) is False

    after = asyncio.run(mcs.load_snapshots([A1]))[A1]
    assert after["active_fans"] == 0
    assert after["active_at"] == "2026-12-17T10:00:00Z"
    assert after["profile"]["username"] == "creator1"


def case_today_new_fans_rejects_older_day_and_tracks_retry_after():
    assert asyncio.run(mcs.save_today_new_fans(A2, "2026-12-17", 4, now=T1)) is True
    assert asyncio.run(mcs.save_today_new_fans(A2, "2026-12-16", 99, now=T2)) is False
    assert asyncio.run(mcs.save_today_new_fans(A2, "2026-12-17", 0, now=T2)) is True
    asyncio.run(mcs.record_attempt(A2, retry_after=T2, now=T1))

    snap = asyncio.run(mcs.load_snapshots([A2]))[A2]
    assert snap["today_day"] == "2026-12-17"
    assert snap["today_new_fans"] == 0
    assert snap["attempted_at"] == "2026-12-17T10:00:00Z"
    assert snap["retry_after"] == "2026-12-17T10:20:00Z"


def case_account_delete_cascades_and_batch_load_scopes():
    assert asyncio.run(mcs.save_active_fans(A3, {"subscribers": {"active": 77}}, now=T1)) is True
    batch = asyncio.run(mcs.load_snapshots([A1, A3]))
    assert set(batch.keys()) == {A1, A3}
    assert batch[A3]["active_fans"] == 77

    async def drop_a3() -> None:
        async with get_session() as s:
            await s.execute(delete(Account).where(Account.id == A3))
            await s.commit()

    asyncio.run(drop_a3())
    assert A3 not in asyncio.run(mcs.load_snapshots([A1, A3]))


def case_t3_window_new_fans_history_today_zero_missing_and_unsupported():
    from datetime import date
    import of_stats_daily as osd

    d1, d2, d3 = date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)
    asyncio.run(osd.save_new_fans_days(A1, {"2026-12-15": 4, "2026-12-16": 6}, now=T1))
    asyncio.run(osd.save_new_fans_days(A2, {"2026-12-15": 0, "2026-12-16": 0}, now=T1))
    asyncio.run(mcs.save_today_new_fans(A1, "2026-12-17", 3, now=T2))
    asyncio.run(mcs.save_today_new_fans(A2, "2026-12-17", 0, now=T2))

    got = asyncio.run(mcs.window_new_fans([A1, A2, "fl-unsup"], d1, d3, today=d3, unsupported_ids={"fl-unsup"}))
    assert got == {A1: (13, "complete"), A2: (0, "complete"), "fl-unsup": (None, "unsupported")}, got

    hist = asyncio.run(mcs.window_new_fans([A1, A2], d1, d2, today=d3))
    assert hist == {A1: (10, "complete"), A2: (0, "complete")}, hist

    only_today = asyncio.run(mcs.window_new_fans([A1, A2], d3, d3, today=d3))
    assert only_today == {A1: (3, "complete"), A2: (0, "complete")}, only_today

    missing_day = asyncio.run(mcs.window_new_fans([A1], date(2026, 12, 14), d3, today=d3))
    assert missing_day == {A1: (None, "missing")}, missing_day

    stale = asyncio.run(mcs.window_new_fans([A1], d1, date(2026, 12, 18), today=date(2026, 12, 18)))
    assert stale == {A1: (None, "missing")}, stale


def case_t5_per_model_cards_enriches_after_ledger_cache_hit():
    from unittest.mock import patch
    import model_card_refresh as mcr
    import stats_per_model

    _harness.reports_see_db_accounts()
    with patch.object(mcr, "enabled", return_value=False):
        plain = asyncio.run(stats_per_model.per_model(
            from_="2026-12-15", to="2026-12-16", account_id=A1, engagement=False, cards=False, refresh=False,
        ))
        assert "card" not in plain["per_model"][0]

        first = asyncio.run(stats_per_model.per_model(
            from_="2026-12-15", to="2026-12-16", account_id=A1, engagement=False, cards=True, refresh=False,
        ))
        c1 = first["per_model"][0]["card"]
        assert c1["active_fans"] == 0
        assert c1["new_fans"] == 10
        assert c1["coverage"] == "complete"
        assert c1["profile"]["username"] == "creator1"

        asyncio.run(mcs.save_active_fans(A1, {"subscribers": {"active": 88}}, now=T2))
        second = asyncio.run(stats_per_model.per_model(
            from_="2026-12-15", to="2026-12-16", account_id=A1, engagement=False, cards=True, refresh=False,
        ))
        assert second["per_model"][0]["card"]["active_fans"] == 88


def case_passive_capture_writes_once_per_five_minutes_per_kind():
    writes: list[tuple[str, str]] = []

    async def _prof(aid, _raw, **_kw):
        writes.append((aid, "profile"))
        return True

    async def _act(aid, _raw, **_kw):
        writes.append((aid, "active"))
        return True

    async def go():
        getattr(mcs, "_captured_at", {}).clear()
        with patch.object(mcs, "save_profile", _prof), patch.object(mcs, "save_active_fans", _act):
            for _ in range(2):
                mcs.capture_profile_bg(A3, {"id": 1, "name": "x"})
                mcs.capture_active_fans_bg(A3, {"subscribers": {"active": 4}})
            await asyncio.gather(*list(mcs._BG_TASKS))
        getattr(mcs, "_captured_at", {}).clear()

    asyncio.run(go())
    assert sorted(writes) == [(A3, "active"), (A3, "profile")], writes


_harness.run()
