#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import contextlib
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_fanvue_webhook as w
from sqlalchemy import delete, func, select

import _harness
import fanvue_backend
import fanvue_ids
import fanvue_revenue
import fanvue_revenue_decide as decide
import fanvue_shim
import fanvue_webhook as fw
import fanvue_webhook_api as api
import purchase_poll
import side_effect_gate as gate
import transaction_ingest
from db.engine import get_session
from db.models import Fan, Transaction
from fake_fanvue import _uuid

A, FAN1, FAKE = w.A, w.FAN1, w.FAKE
_EARNINGS = "/v1/insights/earnings"
_BANKING = frozenset({"subscription", "ppv_message", "tip"})
_polled: list[str] = []


async def _record_poll(aid: str) -> None:
    _polled.append(aid)


purchase_poll.poll_now = _record_poll
fanvue_revenue.BANKING_SOURCES = _BANKING


async def _fresh() -> None:
    await w._ensure_account()
    FAKE.creators[A].earnings.clear()
    fanvue_revenue._windows.pop(A, None)
    fanvue_revenue._last_seen.pop(A, None)
    _polled.clear()
    async with get_session() as s:
        await s.execute(delete(Transaction).where(Transaction.account_id == A))
        await s.execute(delete(Fan).where(Fan.account_id == A))


def _sale(at: datetime, source: str = "subscription", gross: int = 999) -> dict:
    FAKE.add_earning(A, at, source, gross, gross - 200, fan=FAN1, total=gross + 100)
    row = FAKE.creators[A].earnings[-1]
    row["transactionOrderId"] = f"FV-{len(FAKE.creators[A].earnings):05d}-{int(at.timestamp())}"
    return row


def _reversal(parent: dict, source: str, order_id: str, at: datetime) -> dict:
    row = {**parent, "date": w._iso(at), "source": source, "gross": -parent["gross"], "net": -parent["net"],
           "total": -parent["total"], "transactionOrderId": order_id,
           "reversedTransactionOrderId": parent["transactionOrderId"]}
    FAKE.creators[A].earnings.append(row)
    return row


async def _deliver(kind: str, data: dict) -> None:
    api._woke_at.clear()
    body = w._env(kind, data)
    assert (await w._deliver(body)).status_code == 200
    await asyncio.gather(*api._waking.values())
    assert (await w._stored(body["id"])).applied_at is not None, kind


async def _tick() -> tuple[dict, list[dict]]:
    start = len(FAKE.requests)
    w.CLOCK.next_window()
    res = await transaction_ingest.run_one_tick(A, mode="recent")
    assert res["error"] is None, res
    return res, [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]


def _by_id(reqs: list[dict]) -> list[list[str]]:
    return [q["transactionOrderIds"].split(",") for q in reqs if "transactionOrderIds" in q]


async def _rows() -> dict[str, Transaction]:
    async with get_session() as s:
        return {t.provider_transaction_id: t for t in (await s.execute(
            select(Transaction).where(Transaction.account_id == A))).scalars()}


async def _tx_count() -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count()).select_from(Transaction).where(
            Transaction.account_id == A))).scalar_one()


async def _lifetime() -> int:
    async with get_session() as s:
        fan = await s.get(Fan, (A, w._fan(FAN1)))
        return 0 if fan is None else fan.lifetime_spend_cents


def case_the_wake_queue_is_bounded_goes_first_and_drains_only_after_its_last_page():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    win = decide.Windows.first(now)
    decide.note(win, [f"w{i}" for i in range(decide.IDS_MAX + 5)] + ["w0"])
    assert list(win.woken) == [f"w{i}" for i in range(decide.IDS_MAX)], len(win.woken)
    assert not decide.pending_turn(win, now), "pending ids read while woken ids wait"
    win.parents = {"parent": None}
    walk = decide.next_walk(win, "by_id", now, ["pend"])
    assert walk.woken and not walk.pending and walk.ids == tuple(win.woken), walk
    decide.note(win, ["late"])
    assert "late" not in win.woken, "the bound let a 101st id in"
    assert decide.answered(win, "by_id", now, "1", {"w1"}) == 0 and len(win.woken) == decide.IDS_MAX
    assert decide.next_walk(win, "by_id", now).cursor == "1"
    assert decide.answered(win, "by_id", now, None, {"w2"}) == decide.IDS_MAX - 2 and win.woken == {}
    assert win.by_id_at is None and win.missed == set(), "a woken query moved the pending or parent clocks"
    assert decide.next_walk(win, "by_id", now, ["pend"]).ids == ("parent",)


def case_a_rejected_woken_query_is_dropped_without_a_miss_and_a_cursor_reject_restarts_it():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    win = decide.Windows.first(now)
    decide.note(win, ["a", "b"])
    decide.next_walk(win, "by_id", now)
    decide.answered(win, "by_id", now, "1", {"a"})
    decide.note(win, ["a"])
    assert decide.rejected(win, "by_id", now, 400) == "cursor_rejected" and win.woken == {"a": True, "b": False}
    assert decide.next_walk(win, "by_id", now).cursor is None
    assert decide.rejected(win, "by_id", now, 400) == "by_id_dropped" and win.woken == {} and win.suspect == {}
    assert decide.next_walk(win, "by_id", now) is None


def case_sustained_wakes_still_give_parents_and_pending_every_other_by_id_turn():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    win, kinds = decide.Windows.first(now), []
    for i in range(6):
        decide.note(win, [f"w{i}"])
        win.parents[f"p{i}"] = None
        kinds.append("woken" if decide.next_walk(win, "by_id", now).woken else "parents")
        decide.answered(win, "by_id", now, None, ())
    assert kinds == ["woken", "parents"] * 3, kinds
    win, kinds = decide.Windows.first(now), []
    for i in range(4):
        decide.note(win, [f"w{i}"])
        turn = decide.pending_turn(win, now)
        walk = decide.next_walk(win, "by_id", now, ["pend"] if turn else [])
        kinds.append("pending" if walk.pending else "woken" if walk.woken else walk)
        decide.answered(win, "by_id", now, None, ())
    assert kinds == ["woken", "pending", "woken", "woken"], kinds
    win = decide.Windows.first(now)
    decide.note(win, ["w"])
    win.suspect["s"] = 0
    assert decide.next_walk(win, "by_id", now).woken
    decide.answered(win, "by_id", now, None, ())
    decide.note(win, ["w2"])
    assert decide.next_walk(win, "by_id", now).ids == ("s",), "a suspect starved behind sustained wakes"


def case_only_a_woken_walk_failing_past_auth_and_rate_limits_is_dropped():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    win = decide.Windows.first(now)
    decide.note(win, ["w"])
    woken = decide.next_walk(win, "by_id", now)
    recent = decide.next_walk(win, "recent", now)
    for status in (401, 403, 429):
        assert decide.failed(win, "by_id", status) == 0 and win.open["by_id"] == woken and "w" in win.woken
    assert decide.failed(win, "recent", 500) == 0 and win.open["recent"] == recent
    win.parents["p"] = None
    decide.answered(win, "by_id", now, None, ("w",))
    win.woken_last = True
    decide.next_walk(win, "by_id", now)
    assert decide.failed(win, "by_id", 500) == 0 and win.open["by_id"].ids == ("p",)
    win.open.clear()
    decide.note(win, ["w"])
    win.woken_last = False
    decide.next_walk(win, "by_id", now)
    assert decide.failed(win, "by_id", None) == 1 and "by_id" not in win.open and not win.woken


async def case_each_by_id_delivery_makes_one_by_id_request_with_its_id_and_banks_or_reverses_once():
    await _fresh()
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    held, disputed = _sale(old), _sale(old + timedelta(minutes=1))
    res, _ = await _tick()
    assert res["rows_inserted"] == 2 and await _lifetime() == 2 * 999, res
    paid = _sale(old + timedelta(minutes=2), "message", 1500)
    refund = _reversal(held, "refund", "FVC-0001", old + timedelta(minutes=3))
    steps = [
        ("creator.payment.succeeded", {"id": paid["transactionOrderId"], "amount": 1500},
         [paid["transactionOrderId"]], (1, 0), {paid["transactionOrderId"]: "cleared"}, 2 * 999 + 1500),
        ("creator.refund.created", {"id": "FVC-0001", "payment_id": held["transactionOrderId"]},
         ["FVC-0001", held["transactionOrderId"]], (0, 1), {held["transactionOrderId"]: "refunded"}, 999 + 1500),
        ("creator.dispute.created", {"id": "dp_0001", "payment": {"id": disputed["transactionOrderId"]}},
         [disputed["transactionOrderId"]], (0, 1), {disputed["transactionOrderId"]: "chargedback"}, 1500),
    ]
    for kind, data, ids, moved, status, lifetime in steps:
        if kind == "creator.dispute.created":
            _reversal(disputed, "chargeback", "CB-0001", datetime.now(timezone.utc) - timedelta(minutes=1))
        before = await _tx_count()
        await _deliver(kind, data)
        assert _polled[-1:] == [A] and await _tx_count() == before, (kind, "the receiver banked or skipped the wake")
        res, reqs = await _tick()
        assert _by_id(reqs) == [ids] and "transactionOrderIds" in reqs[0], (kind, reqs)
        assert (res["rows_inserted"], res["rows_patched"]) == moved, (kind, res)
        rows = await _rows()
        assert {k: rows[k].status for k in status} == status and await _lifetime() == lifetime, (kind, rows)
        assert fanvue_revenue.seen(A).get("wake:miss") is None and fanvue_revenue._windows[A].woken == {}
    assert not {refund["transactionOrderId"], "CB-0001"} & set(await _rows())
    for kind, data, *_ in steps:
        await _deliver(kind, data)
    res, reqs = await _tick()
    assert len(_by_id(reqs)) == 1 and (res["rows_inserted"], res["rows_patched"]) == (0, 0), (res, reqs)
    assert await _tx_count() == 3 and await _lifetime() == 1500


async def case_a_woken_id_on_page_two_banks_and_a_miss_counts_only_after_the_last_page():
    await _fresh()
    await _tick()
    old = datetime.now(timezone.utc) - timedelta(days=100)
    newer, older = _sale(old), _sale(old - timedelta(days=1))
    for oid in (older["transactionOrderId"], "FV-gone", newer["transactionOrderId"]):
        await _deliver("creator.payment.succeeded", {"id": oid})
    with patch.object(fanvue_shim, "PAGE_MAX", 1):
        res, reqs = await _tick()
        assert _by_id(reqs) == [[older["transactionOrderId"], "FV-gone", newer["transactionOrderId"]]], reqs
        assert res["rows_inserted"] == 1 and set(await _rows()) == {newer["transactionOrderId"]}, res
        assert "wake:miss" not in fanvue_revenue.seen(A) and "FV-gone" in fanvue_revenue._windows[A].woken
        res, reqs = await _tick()
    assert reqs[0].get("cursor") == "1" and len(_by_id(reqs)) == 1, reqs
    assert res["rows_inserted"] == 1 and older["transactionOrderId"] in await _rows(), res
    assert fanvue_revenue.seen(A)["wake:miss"] == 1 and fanvue_revenue._windows[A].woken == {}
    res, reqs = await _tick()
    assert _by_id(reqs) == [] and "wake:miss" not in fanvue_revenue.seen(A), reqs


async def case_a_woken_refund_on_page_one_reverses_its_sale_from_page_two():
    await _fresh()
    await _tick()
    old = datetime.now(timezone.utc) - timedelta(days=100)
    sale = _sale(old - timedelta(hours=1))
    _reversal(sale, "refund", "FVC-0002", old)
    await _deliver("creator.refund.created", {"id": "FVC-0002", "payment_id": sale["transactionOrderId"]})
    with patch.object(fanvue_shim, "PAGE_MAX", 1):
        res, reqs = await _tick()
        assert _by_id(reqs) == [["FVC-0002", sale["transactionOrderId"]]] and await _tx_count() == 0, (res, reqs)
        res, reqs = await _tick()
    assert reqs[0].get("cursor") == "1" and len(_by_id(reqs)) == 1, reqs
    rows = await _rows()
    assert list(rows) == [sale["transactionOrderId"]] and rows[sale["transactionOrderId"]].status == "refunded", rows
    assert await _lifetime() == 0 and fanvue_revenue._windows[A].parents == {}, fanvue_revenue._windows[A]
    assert not {"wake:miss", "reversal:orphan"} & set(fanvue_revenue.seen(A)), fanvue_revenue.seen(A)
    res, reqs = await _tick()
    assert _by_id(reqs) == [] and res["rows_inserted"] == res["rows_patched"] == 0, (res, reqs)


async def case_a_failing_woken_request_is_dropped_counted_and_never_stalls_the_windows():
    await _fresh()
    await _tick()
    fresh = _sale(datetime.now(timezone.utc) - timedelta(minutes=5))
    await _deliver("creator.payment.succeeded", {"id": "FV-down"})
    FAKE.fail(500, {"error": "boom"}, path=_EARNINGS)
    res, reqs = await _tick()
    assert _by_id(reqs) == [["FV-down"]] and res["rows_inserted"] == 1, (res, reqs)
    assert fanvue_revenue.seen(A).get("wake:dropped") == 1 and fanvue_revenue._windows[A].woken == {}
    await _deliver("creator.payment.succeeded", {"id": "FV-down2"})
    FAKE.fail(500, {"error": "boom"}, path=_EARNINGS, times=2)
    try:
        w.CLOCK.next_window()
        await transaction_ingest.run_one_tick(A, mode="recent")
        raise AssertionError("the recent window's 500 did not fail the tick")
    except fanvue_backend.APIError as exc:
        assert exc.status == 500 and fanvue_revenue._windows[A].woken == {}, exc
    later = _sale(datetime.now(timezone.utc) - timedelta(minutes=1))
    res, reqs = await _tick()
    assert _by_id(reqs) == [] and res["rows_inserted"] == 1 and later["transactionOrderId"] in await _rows(), (res, reqs)
    await _deliver("creator.payment.succeeded", {"id": "FV-bad"})
    FAKE.fail(400, {"error": "bad_request"}, path=_EARNINGS)
    res, reqs = await _tick()
    assert _by_id(reqs) == [["FV-bad"]] and fanvue_revenue.seen(A).get("wake:dropped") == 1, (res, reqs)
    assert fresh["transactionOrderId"] in await _rows() and fanvue_revenue._windows[A].woken == {}


async def case_ids_past_the_bound_are_counted_dropped_on_the_next_call():
    await _fresh()
    fanvue_revenue.note_order_ids(A, tuple(f"w{i}" for i in range(decide.IDS_MAX + 3)) + ("w0",))
    assert fanvue_revenue._windows[A].woken_lost == 3
    res, reqs = await _tick()
    assert len(_by_id(reqs)[0]) == decide.IDS_MAX and fanvue_revenue.seen(A)["wake:dropped"] == 3, reqs
    res, reqs = await _tick()
    assert "wake:dropped" not in fanvue_revenue.seen(A) and fanvue_revenue._windows[A].woken_lost == 0

async def case_a_wake_whose_id_is_not_in_the_feed_counts_a_miss_and_polling_still_banks_the_row():
    await _fresh()
    sale = _sale(datetime.now(timezone.utc) - timedelta(minutes=5))
    await _deliver("creator.payment.succeeded", {"id": "FV-12345"})
    res, reqs = await _tick()
    assert _by_id(reqs) == [["FV-12345"]] and res["rows_inserted"] == 1, (res, reqs)
    assert list(await _rows()) == [sale["transactionOrderId"]]
    assert fanvue_revenue.seen(A)["wake:miss"] == 1


async def case_dispute_flagged_wakes_nothing_and_other_money_deliveries_wake_without_ids():
    await _fresh()
    _sale(datetime.now(timezone.utc) - timedelta(minutes=5))
    start = len(FAKE.requests)
    await _deliver("creator.dispute.flagged", {"id": "dp_flag", "payment": {"id": "FV-1"}})
    assert _polled == [] and A not in fanvue_revenue._windows, "a flagged dispute woke the lane"
    assert not [r for r in FAKE.requests[start:] if r["path"] == _EARNINGS] and await _tx_count() == 0
    for kind in ("creator.reward.created", "creator.payment.pending"):
        await _deliver(kind, {"id": "RW-9", "source_payment_id": "FV-1"})
    assert _polled == [A, A] and A not in fanvue_revenue._windows, "a plain wake queued ids"
    assert not [r for r in FAKE.requests[start:] if r["path"] == _EARNINGS] and await _tx_count() == 0


@contextlib.contextmanager
def _media_granted(fan: int):
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:send_media_message:fan={fan}"}):
        yield


async def case_poller_frames_every_webhook_type_and_free_actions_bank_nothing():
    await _fresh()
    for n, kind in enumerate(sorted(fw.KNOWN_TYPES | fw.LEGACY_TYPES)):
        data = w._msg_data(_uuid(0x8, 0x10 + n), w._day(30)) if kind in fw.MESSAGE_TYPES else {
            "id": f"FV-{kind}", "payment_id": "FV-1", "amount": 1000, "price": 1000,
            "fan": {"uuid": FAN1, "display_name": "Orchid", "handle": "orchid_fan"}}
        await _deliver(kind, data) if kind in fw.KNOWN_TYPES else await w._deliver(w._env(kind, data))
    assert await _tx_count() == 0
    async with w._pumping() as ticker:
        await ticker.tick()
        await ticker.tick()
    assert await _tx_count() == 0, "a poller frame banked money"
    client = fanvue_backend.get_client(A)
    fan = w._fan(FAN1)
    await asyncio.to_thread(client.send_message, fan, "free hello")
    with _media_granted(fan):
        await asyncio.to_thread(client.send_media_message, fan, "free pic",
                                media_files=[fanvue_ids.to_alias(A, "media", _uuid(0x3, 1))])
    await w._deliver(w._env("creator.follow.created", {"fan": {"uuid": FAN1}}))
    assert FAKE.creators[A].earnings == [], "a free action made an earning on the fake"
    fanvue_revenue._windows.pop(A, None)
    res, reqs = await _tick()
    assert reqs and res["rows_inserted"] == 0 and await _tx_count() == 0, (res, reqs)


_harness.run()
