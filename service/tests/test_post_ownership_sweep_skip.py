#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select  # noqa: E402

import ownership  # noqa: E402
import purchase_notifications as pn  # noqa: E402
import transaction_ingest as ti  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    Fan,
    Transaction,
    TransactionScanHistory,
    VaultSend,
)

ti._PAGE_SLEEP_S = 0.0

_FAN_A = 310001
_FAN_B = 310002
_POST_A = 990001
_POST_B = 990002
_TICKS_PER_HOUR = int(round(3600.0 / ti._DEFAULT_TICK_INTERVAL_S))


def _post_notif(notif_id: int, fan_id: int, post_id: int, at: datetime, price: str = "$10.00") -> dict:
    return {
        "id": notif_id,
        "type": "paided_post",
        "createdAt": at.isoformat() + "+00:00",
        "isRead": True,
        "text": f"has purchased your <a href=https://onlyfans.com/{post_id}/creator>post</a> for {price}!",
        "replacePairs": {
            "{POST_URL}": f"https://onlyfans.com/{post_id}/creator",
            "{PRICE}": price,
        },
        "subType": "your_post_purchased",
        "canGoToProfile": True,
        "user": {"id": fan_id, "name": "Fan", "username": f"fan{fan_id}"},
    }


class _MockOFClient:
    def __init__(self, notifs: list[dict], post_media: dict[int, list[int]] | None = None, fail_notifs: bool = False):
        self.notifs = list(notifs)
        self.post_media = dict(post_media or {})
        self.fail_notifs = fail_notifs
        self.poll_calls = 0
        self.post_calls: list[int] = []

    def transactions(self, **kw) -> dict:
        return {"list": [], "hasMore": False}

    def get_json(self, path: str) -> dict:
        assert "type=purchases" in path, path
        self.poll_calls += 1
        if self.fail_notifs:
            raise RuntimeError("OF 500")
        return {"list": list(self.notifs)}

    def get_post(self, post_id: int) -> dict:
        self.post_calls.append(int(post_id))
        media = self.post_media.get(int(post_id), [])
        return {"id": int(post_id), "media": [{"id": int(m), "type": "video"} for m in media]}


async def _seed_creator(aid: str, fans: tuple[int, ...] = (_FAN_A,)) -> None:
    oldest = datetime.utcnow() - timedelta(days=30)
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid, nickname=aid))
        for fid in fans:
            if await s.get(Fan, (aid, fid)) is None:
                s.add(Fan(account_id=aid, fan_id=fid))
        row = await s.get(TransactionScanHistory, aid)
        if row is None:
            row = TransactionScanHistory(account_id=aid)
            s.add(row)
        row.fully_backfilled = True
        row.backfill_floor = oldest
        row.oldest_seen_occurred_at = oldest
        row.newest_seen_occurred_at = datetime.utcnow() - timedelta(hours=1)
        row.current_status = "ok"
        row.consecutive_failures = 0
        row.paused_until = None
        row.last_full_at = datetime.utcnow()
        row.full_walk_failures = 0
        row.last_error = None
        await s.commit()


async def _add_ppv_post_tx(aid: str, fan_id: int, occurred_at: datetime, pid: str, cents: int = 1000) -> int:
    async with get_session() as s:
        tx = Transaction(
            account_id=aid,
            fan_id=fan_id,
            kind="ppv_post",
            amount_cents=cents,
            currency="USD",
            occurred_at=occurred_at,
            provider_transaction_id=pid,
            status="cleared",
            source="ledger",
        )
        s.add(tx)
        await s.commit()
        return int(tx.id)


async def _run_ticks(aid: str, client: _MockOFClient, n: int) -> None:
    orig = ti._client_for
    ti._client_for = lambda _aid: client
    try:
        for _ in range(n):
            await ti.run_one_tick(aid, mode="recent")
    finally:
        ti._client_for = orig


async def _owned_media(aid: str, fan_id: int) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(
            select(VaultSend.media_id).where(
                VaultSend.account_id == aid,
                VaultSend.fan_id == fan_id,
                VaultSend.was_purchased.is_(True),
            )
        )).scalars().all()
    return {int(m) for m in rows}


def _reset_caches() -> None:
    pn._DONE_NOTIFS.clear()
    ownership._post_media_cache.clear()
    if hasattr(ti, "_post_ownership_swept_tx_id"):
        ti._post_ownership_swept_tx_id.clear()


def case_stamped_ppv_post_polls_once_per_boot_over_simulated_hour() -> None:
    aid = "acc_nbl3_stamped"

    async def go() -> None:
        _reset_caches()
        now = datetime.utcnow()
        bought_at = now - timedelta(days=2)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, bought_at, "tx-stamped-1")
        async with get_session() as s:
            s.add(VaultSend(
                account_id=aid,
                fan_id=_FAN_A,
                media_id=7001,
                message_id=None,
                price_cents=1000,
                sent_at=bought_at + timedelta(seconds=30),
                was_purchased=True,
            ))
            await s.commit()

        client = _MockOFClient([_post_notif(1001, _FAN_A, _POST_A, bought_at)], {_POST_A: [7001]})
        await _run_ticks(aid, client, _TICKS_PER_HOUR)
        print(f"measured poll_purchases calls/hr (1 creator, stamped ppv_post): {client.poll_calls}")
        assert client.poll_calls == 1, f"expected 1 call/hr for stamped ppv_post, got {client.poll_calls}"

        _reset_caches()
        await _run_ticks(aid, client, _TICKS_PER_HOUR)
        assert client.poll_calls == 2, f"expected 1 more call/hr after restart, got {client.poll_calls}"

    asyncio.run(go())
    print("[ok] case_stamped_ppv_post_polls_once_per_boot_over_simulated_hour")


def case_unstamped_ppv_post_polls_once_and_stamps_then_skips() -> None:
    aid = "acc_nbl3_unstamped"

    async def go() -> None:
        _reset_caches()
        now = datetime.utcnow()
        bought_at = now - timedelta(hours=1)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, bought_at, "tx-unstamped-1")

        client = _MockOFClient([_post_notif(2001, _FAN_A, _POST_A, bought_at)], {_POST_A: [8001, 8002]})
        await _run_ticks(aid, client, _TICKS_PER_HOUR)
        assert client.poll_calls == 1, f"expected 1 poll on unstamped post then skip, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_A) == {8001, 8002}

    asyncio.run(go())
    print("[ok] case_unstamped_ppv_post_polls_once_and_stamps_then_skips")


def case_new_ppv_post_sale_picked_up_after_prior_stamp() -> None:
    aid = "acc_nbl3_new_sale"

    async def go() -> None:
        _reset_caches()
        now = datetime.utcnow()
        t1 = now - timedelta(days=2)
        t2 = now - timedelta(minutes=10)
        await _seed_creator(aid, fans=(_FAN_A, _FAN_B))
        await _add_ppv_post_tx(aid, _FAN_A, t1, "tx-old-1")
        async with get_session() as s:
            s.add(VaultSend(
                account_id=aid,
                fan_id=_FAN_A,
                media_id=9001,
                message_id=None,
                price_cents=1000,
                sent_at=t1 + timedelta(seconds=20),
                was_purchased=True,
            ))
            await s.commit()

        client = _MockOFClient([], {})
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 1

        await _add_ppv_post_tx(aid, _FAN_A, t2, "tx-new-same-fan")
        client.notifs = [_post_notif(3001, _FAN_A, _POST_B, t2)]
        client.post_media = {_POST_B: [9002]}
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 2, f"expected 1 poll for new sale by same fan, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_A) == {9001, 9002}

        await _add_ppv_post_tx(aid, _FAN_B, now - timedelta(minutes=5), "tx-new-fan-b")
        client.notifs = [_post_notif(3002, _FAN_B, _POST_B, now - timedelta(minutes=5))]
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 3, f"expected 1 poll for new sale by fan B, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_B) == {9002}

    asyncio.run(go())
    print("[ok] case_new_ppv_post_sale_picked_up_after_prior_stamp")


def case_failed_poll_retries_next_tick() -> None:
    aid = "acc_nbl3_retry"

    async def go() -> None:
        _reset_caches()
        bought_at = datetime.utcnow() - timedelta(minutes=30)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, bought_at, "tx-retry-1")

        client = _MockOFClient([_post_notif(4001, _FAN_A, _POST_A, bought_at)], {_POST_A: [9101]}, fail_notifs=True)
        await _run_ticks(aid, client, 1)
        assert client.poll_calls == 1
        assert await _owned_media(aid, _FAN_A) == set()

        client.fail_notifs = False
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 2, f"expected retry then skip, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_A) == {9101}

    asyncio.run(go())
    print("[ok] case_failed_poll_retries_next_tick")


def case_unresolvable_post_does_not_spin() -> None:
    aid = "acc_nbl3_scrolled"

    async def go() -> None:
        _reset_caches()
        bought_at = datetime.utcnow() - timedelta(hours=3)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, bought_at, "tx-scrolled-1")

        client = _MockOFClient([], {})
        await _run_ticks(aid, client, _TICKS_PER_HOUR)
        assert client.poll_calls == 1, f"expected 1 poll for scrolled-off post then skip, got {client.poll_calls}"

    asyncio.run(go())
    print("[ok] case_unresolvable_post_does_not_spin")


def case_ok_poll_with_unresolved_post_retries_next_tick() -> None:
    aid = "acc_nbl3_unresolved"

    async def go() -> None:
        _reset_caches()
        bought_at = datetime.utcnow() - timedelta(minutes=20)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, bought_at, "tx-unresolved-1")

        client = _MockOFClient([_post_notif(6001, _FAN_A, _POST_A, bought_at)], {})
        await _run_ticks(aid, client, 1)
        assert client.poll_calls == 1
        assert await _owned_media(aid, _FAN_A) == set()

        ownership._post_media_cache.clear()
        client.post_media = {_POST_A: [9301]}
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 2, f"expected retry after unresolved stamp then skip, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_A) == {9301}

    asyncio.run(go())
    print("[ok] case_ok_poll_with_unresolved_post_retries_next_tick")


def case_later_stamp_of_other_post_does_not_hide_unstamped_sale() -> None:
    aid = "acc_nbl3_two_posts"

    async def go() -> None:
        _reset_caches()
        now = datetime.utcnow()
        t_a = now - timedelta(minutes=40)
        t_b = now - timedelta(minutes=30)
        await _seed_creator(aid)
        await _add_ppv_post_tx(aid, _FAN_A, t_a, "tx-two-a")
        await _add_ppv_post_tx(aid, _FAN_A, t_b, "tx-two-b")
        async with get_session() as s:
            s.add(VaultSend(
                account_id=aid,
                fan_id=_FAN_A,
                media_id=9401,
                message_id=None,
                price_cents=1000,
                sent_at=now - timedelta(minutes=10),
                was_purchased=True,
            ))
            await s.commit()

        client = _MockOFClient(
            [_post_notif(7002, _FAN_A, _POST_B, t_b), _post_notif(7001, _FAN_A, _POST_A, t_a)],
            {_POST_A: [9401], _POST_B: [9402]},
        )
        await _run_ticks(aid, client, 2)
        assert client.poll_calls == 1, f"expected 1 poll, got {client.poll_calls}"
        assert await _owned_media(aid, _FAN_A) == {9401, 9402}

    asyncio.run(go())
    print("[ok] case_later_stamp_of_other_post_does_not_hide_unstamped_sale")


if __name__ == "__main__":
    case_stamped_ppv_post_polls_once_per_boot_over_simulated_hour()
    case_unstamped_ppv_post_polls_once_and_stamps_then_skips()
    case_new_ppv_post_sale_picked_up_after_prior_stamp()
    case_failed_poll_retries_next_tick()
    case_unresolvable_post_does_not_spin()
    case_ok_poll_with_unresolved_post_retries_next_tick()
    case_later_stamp_of_other_post_does_not_hide_unstamped_sale()
    print("all cases passed")
