#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "loyalfans"))

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import events  # noqa: E402
import loyalfans_backend  # noqa: E402
import loyalfans_ids  # noqa: E402
import loyalfans_revenue as revenue  # noqa: E402
import platforms  # noqa: E402
import revenue_tick  # noqa: E402
import transaction_ingest  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message, Transaction, TransactionScanHistory  # noqa: E402
from test_loyalfans_backend import SLUG, _patched, _token, _world  # noqa: E402
from test_loyalfans_client import UA, Site  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "loyalfans" / "fixtures"
RECEIPTS, *ITEM_RECEIPTS = (json.loads((FIXTURES / f"{name}_synthetic.json").read_text())
                            for name in ("receipts", "receipts_store", "receipts_post"))
FOUR, STORE, POST = (page["transactions"][0]["transactions"] for page in (RECEIPTS, *ITEM_RECEIPTS))
FAN = FOUR[0]["member"]["uid"]
SALES = "POST /api/v2/funds/transactions-history/list"
LINKED = "2026-01-02T00:00:00+00:00"
_n = iter(range(16, 256))


class Receipts:
    def __init__(self, rows=FOUR) -> None:
        self.rows = copy.deepcopy(list(rows))
        self.fail = None
        self.fail_when = lambda _body: False
        self.lose = lambda _body: False
        self.asked: list[dict] = []
        self.answered: list[list[dict]] = []
        self.before_page = None

    def __call__(self, request):
        body = json.loads(request.body)
        self.asked.append(body)
        if self.before_page:
            self.before_page(body["page"])
        if self.fail is not None:
            return self.fail
        if self.fail_when(body):
            return 500, {}
        rows = [] if self.lose(body) else [r for r in self.rows if not isinstance(r.get("created_at"), str)
                or body["date_from"] <= r["created_at"][:10] <= body["date_to"]]
        at = (body["page"] - 1) * body["limit"]
        page = rows[at:at + body["limit"]]
        self.answered.append(copy.deepcopy(page))
        return 200, {"success": True, "httpCode": 200, "page_meta": {"total": len(rows)},
                     "transactions": [{"dateKey": "x", "transactions": page}] if page else []}


@contextlib.asynccontextmanager
async def _creator(rows=FOUR, *, linked: str | None = LINKED, min_scan_s: float = 0):
    import requests

    aid, up = f"SYNTHETIC-creator-uid-0000000000000000000000{next(_n):02x}", Receipts(rows)
    site = Site({SALES: up})
    real = requests.Session

    def session():
        http = real()
        http.mount("https://", site)
        return http

    with _world(), _patched(requests, Session=session), patch.object(revenue, "MIN_SCAN_S", min_scan_s), \
            patch.object(revenue.loyalfans_poll, "wait_for_room", lambda _client: None):
        blob = loyalfans_backend.session_blob(token=_token(), user_agent=UA, uid=aid, slug=SLUG)
        loyalfans_backend.save(blob, {"id": aid, "name": "Synthetic Creator"}, nickname=None, make_active=False)
        _link_time(aid, linked)
        async with get_session() as s:
            s.add(Account(id=aid, nickname="Synthetic Creator"))
        yield aid, up


def _link_time(aid: str, at: str | None) -> None:
    meta = {**account_registry.load_meta(aid), "created_at": at}
    account_registry.save_meta(aid, meta)


def _restart() -> None:
    for kept in (revenue._uncounted, revenue._full_due, revenue._last_seen, revenue._read_at, revenue._woken, revenue_tick._uncounted,
                 revenue._empty, revenue_tick._whole):
        kept.clear()
    loyalfans_backend.drop()


async def _rows(aid: str) -> list[Transaction]:
    async with get_session() as s:
        return list((await s.execute(select(Transaction).where(Transaction.account_id == aid)
                                     .order_by(Transaction.occurred_at))).scalars())


async def _spend(aid: str, fan: str = FAN) -> int | None:
    async with get_session() as s:
        row = await s.get(Fan, (aid, int(loyalfans_ids.fan_alias(aid, fan))))
        return row and row.lifetime_spend_cents


async def _marks(aid: str):
    async with get_session() as s:
        m = await s.get(TransactionScanHistory, aid)
        return m and (m.last_scan_at, m.last_full_at)


def _uncounted(aid: str) -> list[str]:
    return sorted(row[1] for row in revenue_tick._uncounted[aid][1])


def _row(n: int, **over) -> dict:
    return {**copy.deepcopy(FOUR[0]), "id": f"695735a50000000000000{n:03x}", **over}


def _at(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _linked_ago(days: int) -> str:
    return f"{(datetime.utcnow() - timedelta(days=days)).isoformat()}+00:00"


def _today(rows=FOUR) -> list[dict]:
    return [dict(copy.deepcopy(r), created_at=_at(datetime.utcnow())) for r in rows]


async def _raises(aid: str) -> Exception:
    try:
        await revenue.run_one_tick(aid)
    except Exception as e:  # noqa: BLE001
        return e
    raise AssertionError("nothing was raised")


async def case_the_four_receipts_become_four_rows_through_the_shared_tick():
    async with _creator() as (aid, up):
        tick = await transaction_ingest.run_one_tick(aid)
        assert (tick["rows_inserted"], tick["error"]) == (4, None), tick
        got = await _rows(aid)
        assert [(t.kind, t.amount_cents, t.fee_cents, t.net_cents, t.occurred_at.isoformat()) for t in got] == [
            ("subscription", 699, 140, 559, "2026-01-02T11:01:26"), ("tip", 100, 20, 80, "2026-01-02T11:05:56"),
            ("custom", 50, 10, 40, "2026-01-02T11:06:38"), ("ppv_message", 100, 20, 80, "2026-01-02T11:07:13")]
        assert (sum(t.amount_cents for t in got), sum(t.net_cents for t in got)) == (949, 759)
        fan_id = int(loyalfans_ids.fan_alias(aid, FAN))
        assert {(t.currency, t.status, t.source, t.message_id, t.fan_id) for t in got} == {
            ("USD", "cleared", "ledger", None, fan_id)}
        assert [t.provider_transaction_id for t in got] == [f"lf:{r['id']}" for r in reversed(FOUR)]
        assert await _spend(aid) == 949
        assert up.asked[-1]["date_from"] == "2026-01-02"
        assert up.asked[0] == {"page": 1, "limit": 100, "date_from": up.asked[0]["date_from"], "timezone": "UTC",
                               "date_to": (datetime.utcnow().date() + timedelta(days=1)).isoformat()}
    assert platforms.LOYALFANS.usd_ledger


async def case_a_store_sale_a_post_unlock_and_a_post_tip_stay_the_same_after_the_item_is_taken_down():
    def stored(rows):
        return sorted((t.description, t.kind, t.amount_cents, t.fee_cents, t.net_cents, t.raw_json) for t in rows)

    async with _creator(_today([*STORE, *POST]), linked=_linked_ago(1)) as (aid, up):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 7
        booked = stored(await _rows(aid))
        assert [row[:5] for row in booked] == [
            ("Audio post", "ppv_post", 100, 20, 80), ("Photo post", "ppv_post", 100, 20, 80),
            ("Picture set", "ppv_post", 100, 20, 80), ("Store audio", "ppv_post", 100, 20, 80),
            ("Store video", "ppv_post", 100, 20, 80), ("Tip on post", "tip_post", 100, 20, 80),
            ("Video post", "ppv_post", 100, 20, 80)]
        kept = {r["type"]: r["attached_to"] for r in (json.loads(row[5]) for row in booked)}
        assert kept == {r["type"]: {k: r["attached_to"][k] for k in ("uid", "title")} for r in [*STORE, *POST]}
        for row in up.rows:
            row["attached_to"] = {"title": "synthetic title"}
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert len(up.answered) == 2 and [r["attached_to"] for r in up.answered[1]] == [{"title": "synthetic title"}] * 7
        assert stored(await _rows(aid)) == booked and await _spend(aid) == 700
        assert not any(revenue._last_seen.get(aid, {}).values()) and _uncounted(aid) == []


async def case_an_odd_attached_item_never_costs_the_sale_and_is_not_stored():
    link = "https://example.invalid/x?Signature=1"
    for odd, kept in ((None, {}), ([link], {}), (link, {}), ({}, {}), ({"uid": None, "title": [link]}, {}),
                      ({"uid": {"a": link}, "title": "t", "video": link}, {"title": "t"})):
        sale = revenue.parse(_row(1, type="clip_store", attached_to=odd))
        assert isinstance(sale, revenue.Receipt) and json.loads(sale.raw_json)["attached_to"] == kept, odd
    assert "attached_to" not in json.loads(revenue.parse(_row(1)).raw_json)


async def case_a_post_tip_first_read_after_the_post_is_gone_is_still_a_post_tip_and_a_plain_tip_is_not():
    gone = [{**r, "attached_to": {"title": "synthetic title"}} for r in _today(POST)]
    async with _creator([*gone, *_today(FOUR)]) as (aid, _):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 8
        assert sorted((t.kind, t.description, t.net_cents) for t in await _rows(aid) if t.kind.startswith("tip")) == [
            ("tip", "Tip", 80), ("tip_post", "Tip on post", 80)]
    for none in ({}, {"attached_to": None}, {"attached_to": {}}):
        assert revenue.parse(_row(1, type="offline_tip", **none)).kind == "tip", none


async def case_polls_a_restart_and_a_relink_add_nothing():
    async with _creator() as (aid, up):
        await revenue.run_one_tick(aid)
        for again in (lambda: None, _restart, lambda: _link_time(aid, "2026-01-02T11:06:00+00:00")):
            again()
            assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert len(await _rows(aid)) == 4 and await _spend(aid) == 949


async def case_a_second_process_that_read_before_the_first_wrote_books_nothing_twice():
    async def nothing_yet(_aid):
        return {}

    told = []

    async def announced(*_a, **kw):
        told.append(kw["kind"])

    async with _creator() as (aid, _):
        await revenue_tick.mark_scanned(aid, inserted=0)
        with patch.object(revenue, "_banked", nothing_yet), patch.object(events, "announce_transaction", announced):
            got = await asyncio.gather(revenue.run_one_tick(aid), revenue.run_one_tick(aid))
        assert sorted(t.rows_inserted for t in got) == [0, 4], got
        assert len(await _rows(aid)) == 4 and await _spend(aid) == 949 and len(told) == 4, told


async def case_a_changed_or_vanished_receipt_keeps_its_row_and_is_counted():
    async with _creator(_today()) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows[0].update(charge=2, fee=0.4, payout=1.6)
        del up.rows[3]
        await revenue.run_one_tick(aid)
        assert revenue._last_seen[aid] == {"changed": 1, "vanished": 1}
        assert sum(t.amount_cents for t in await _rows(aid)) == 949 and await _spend(aid) == 949


async def case_any_other_type_books_nothing_and_is_counted_by_name():
    odd = [_row(i, type=t) for i, t in enumerate(("chargeback", "chargeback", "private", "Made Up 123", "tip"))]
    async with _creator([*FOUR, *odd, _row(99, type=None)]) as (aid, _):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 4
        assert revenue._last_seen[aid] == {"type_chargeback": 2, "type_private": 1, "type_other": 1, "type_tip": 1,
                                           "unreadable": 1}
        assert _uncounted(aid) == ["type_chargeback"] * 2 + ["type_other", "type_private", "type_tip", "unreadable"]


async def case_a_receipt_that_does_not_add_up_is_skipped_and_counted():
    bad = [{"fee": 0.3}, {"charge": "1"}, {"charge": None}, {"payout": True}, {"charge": 1.005, "payout": 0.805},
           {"charge": -1, "payout": -1.2}, {"charge": 0.2, "payout": 0}, {"charge": float("inf")}, {"id": None},
           {"id": 7}, {"id": "a b"}, {"id": ""}, {"created_at": None}, {"created_at": "2026-01-02 11:00:00"},
           {"created_at": "2026-01-32T11:00:00.000000Z"}, {"member": None}, {"member": {}}, {"member": {"uid": "a/b"}}]
    rows = [_row(i, **over) for i, over in enumerate(bad)]
    for over, row in zip(bad, rows):
        assert revenue.parse(row) == "unreadable", over
    async with _creator(rows) as (aid, _):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert _uncounted(aid) == ["unreadable"] * len(rows) and await _rows(aid) == []


async def case_cents_are_exact_for_every_price():
    for cents in range(1, 20000):
        fee = cents // 5
        got = revenue.parse(_row(1, charge=cents / 100, fee=fee / 100, payout=(cents - fee) / 100))
        assert (got.gross, got.net) == (cents, cents - fee), cents


async def case_history_from_before_the_link_books_nothing_and_the_link_second_does():
    async with _creator(linked="2026-01-02T12:05:56.900000+01:00") as (aid, _):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 3
        assert [t.kind for t in await _rows(aid)] == ["tip", "custom", "ppv_message"]
        _restart()
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert revenue._last_seen.get(aid, {}) == {}


async def case_without_a_saved_link_time_nothing_is_read_or_booked():
    for at in (None, "", "yesterday", "2026-01-02T00:00:00", 5):
        async with _creator(linked=at) as (aid, up):
            assert "link time" in str(await _raises(aid)), at
            assert up.asked == [] and await _rows(aid) == []


async def case_a_link_time_that_moved_past_a_booked_sale_is_noticed():
    async with _creator() as (aid, _):
        await revenue.run_one_tick(aid)
        _link_time(aid, "2026-01-03T00:00:00+00:00")
        await revenue.run_one_tick(aid)
        assert revenue._last_seen[aid].get("link_time_moved") == 1 and len(await _rows(aid)) == 4


async def case_the_first_read_goes_back_to_the_link_however_long_ago():
    async with _creator([_row(1, created_at="2024-02-01T00:00:00.000000Z")],
                        linked="2024-01-31T10:00:00+00:00") as (aid, up):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 1
        assert min(a["date_from"] for a in up.asked) == "2024-01-31"
        await revenue.run_one_tick(aid)
        today = datetime.utcnow().date()
        assert date.fromisoformat(up.asked[-1]["date_from"]) >= today - timedelta(days=4)


async def case_a_failed_answer_changes_nothing_and_an_empty_one_takes_nothing_away():
    async with _creator() as (aid, up):
        await revenue.run_one_tick(aid)
        marks = await _marks(aid)
        for fail in ((500, {}), (200, {}), (200, "<html>"), (200, {**RECEIPTS, "success": False})):
            up.fail = fail
            assert isinstance(await _raises(aid), loyalfans_backend.APIError), fail
            assert await _marks(aid) == marks and len(await _rows(aid)) == 4
        up.fail = None
        up.rows.clear()
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert len(await _rows(aid)) == 4 and await _spend(aid) == 949


async def case_a_first_read_of_a_creator_without_sales_is_done_and_the_next_full_read_still_books_old_ones():
    async with _creator([]) as (aid, up):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        assert (await _marks(aid))[1] is not None and _uncounted(aid) == [] and not _unchecked(aid)
        up.rows[:] = copy.deepcopy(FOUR)
        _restart()
        assert (await revenue.run_one_tick(aid)).rows_inserted == 4
        assert up.asked[-1]["date_from"] == "2026-01-02"


async def case_an_empty_answer_forgets_no_uncounted_receipt():
    async with _creator([*FOUR, _row(9, type="mystery")]) as (aid, up):
        await revenue.run_one_tick(aid)
        assert _uncounted(aid) == ["type_mystery"]
        up.rows.clear()
        await revenue.run_one_tick(aid)
        assert _uncounted(aid) == ["type_mystery"]


async def case_an_unbookable_receipt_at_midnight_is_listed_once():
    midnight = (datetime.utcnow() - revenue.OVERLAP).replace(hour=0, minute=0, second=0)
    async with _creator([_row(9, type="mystery", created_at=_at(midnight))]) as (aid, _):
        for _ in range(3):
            await revenue.run_one_tick(aid)
        assert _uncounted(aid) == ["type_mystery"]


async def case_all_pages_are_read_and_a_sale_between_two_pages_loses_no_row():
    now = _at(datetime.utcnow())
    async with _creator([_row(i, created_at=now) for i in range(250)], linked=_linked_ago(1)) as (aid, up):
        def one_more(page: int) -> None:
            if page == 2 and len(up.rows) == 250:
                up.rows.insert(0, _row(900, created_at=now))

        up.before_page = one_more
        assert (await revenue.run_one_tick(aid)).rows_inserted == 251
        assert [a["page"] for a in up.asked] == [1, 2, 1, 2, 3]


async def case_a_list_that_never_stands_still_books_nothing_and_fails_like_any_other_read():
    now = _at(datetime.utcnow())
    async with _creator([_row(i, created_at=now) for i in range(150)], linked=_linked_ago(1)) as (aid, up):
        up.before_page = lambda page: up.rows.insert(0, _row(1000 + len(up.asked), created_at=now))
        try:
            await transaction_ingest.run_one_tick(aid)
        except loyalfans_backend.APIError:
            pass
        else:
            raise AssertionError("the supervisor was told nothing")
        assert await _rows(aid) == [] and await _marks(aid) is None and len(up.asked) == 2 * revenue.TRIES


async def case_a_receipt_listed_twice_is_shown_and_every_other_sale_still_books():
    refund = {"charge": -1, "fee": -0.2, "payout": -0.8}
    for name, extra in (("the same row", {}), ("a refund under the sale's id", refund)):
        for filler in (0, 120):
            new = [_row(100 + i, created_at=_at(datetime.utcnow())) for i in range(filler)]
            twice = _row(9, created_at=_at(datetime.utcnow()))
            async with _creator([*_today(), twice]) as (aid, up):
                await revenue.run_one_tick(aid)
                up.rows += [dict(twice, **extra), _row(10, created_at=_at(datetime.utcnow())), *new]
                assert await _signs_through_reads_and_a_restart(aid) == [_off(1, 100)] * 5, (name, filler)
                assert len(await _rows(aid)) == 6 + filler, (name, filler)
            async with _creator([*_today(), twice, dict(twice, **extra), *new]) as (aid, up):
                sign = {"receipts": [{"type": "lcm", "events": 1, "cents": 100}, {"type": "lcm", "events": 1, "cents": -100}]
                        if extra else [{"type": "lcm", "events": 2, "cents": 200}]}
                assert await _signs_through_reads_and_a_restart(aid) == [sign] * 5, (name, filler)
                assert len(await _rows(aid)) == 4 + filler, (name, filler)
                up.rows.remove(dict(twice, **extra))
                await _day_passes(aid)
                assert (await revenue.run_one_tick(aid)).rows_inserted == 1 and _sign(aid) == {}, (name, filler)


async def case_an_old_refund_under_the_sales_id_is_shown_when_the_sale_is_too_old_for_the_short_read():
    async with _creator([*_today(), _row(9, created_at=_at(datetime.utcnow() - timedelta(days=100)))]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows.append(_row(9, created_at=_at(datetime.utcnow()), charge=-1, fee=-0.2, payout=-0.8))
        assert await _signs_through_reads_and_a_restart(aid) == [_off(1, 100)] * 5


async def case_two_equal_sales_of_one_fan_are_two_rows():
    async with _creator([_row(1), _row(2)]) as (aid, _):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 2 and await _spend(aid) == 200


async def case_a_tick_soon_after_another_asks_nothing_and_a_new_message_asks_once():
    async with _creator(_today(), linked=_linked_ago(1), min_scan_s=300) as (aid, up):
        with patch.multiple(revenue, SOON_S=0.0, SOON_GAP_S=0.0):
            await revenue.run_one_tick(aid)
            assert (await revenue.run_one_tick(aid)).rows_inserted == 0 and len(up.asked) == 1
            up.rows.insert(0, _row(1, created_at=_at(datetime.utcnow())))
            for _ in range(5):
                revenue.read_soon(aid)
            await revenue._soon[aid]
            assert len(up.asked) == 2 and len(await _rows(aid)) == 5
            await revenue.run_one_tick(aid)
            assert len(up.asked) == 2


async def case_the_early_read_waits_out_its_gap_skips_a_paused_creator_and_fails_quietly():
    async with _creator(_today(), linked=_linked_ago(1), min_scan_s=300) as (aid, up):
        naps = []

        async def nap(s):
            naps.append(s)

        await revenue.run_one_tick(aid)
        with patch.object(revenue.asyncio, "sleep", nap):
            await revenue._read_soon(aid)
        assert 50 < naps[0] <= revenue.SOON_GAP_S and len(up.asked) == 2, naps

        async def paused(_aid):
            return True

        with patch.multiple(revenue, SOON_S=0.0, SOON_GAP_S=0.0):
            with patch.object(transaction_ingest, "_is_paused", paused):
                await revenue._read_soon(aid)
            assert len(up.asked) == 2
            up.fail = (500, {})
            await revenue._read_soon(aid)
            assert len(up.asked) >= 3 and len(await _rows(aid)) == 4


def _sign(aid: str, *window) -> dict:
    entry = revenue_tick.uncounted_sales(aid, *window)
    return {k: entry[k] for k in ("receipts", "booked_off") if k in entry}


def _off(events: int, high: int, low: int = 0) -> dict:
    return {"booked_off": {"events": events, "high_cents": high, "low_cents": low}}


def _receipt(kind: str, cents: int | None, events: int = 1) -> dict:
    return {"receipts": [{"type": kind, "events": events, "cents": cents}]}


async def _day_passes(aid: str) -> None:
    revenue._full_due.pop(aid, None)


async def _signs_through_reads_and_a_restart(aid: str) -> list[dict]:
    signs = []
    for before in (lambda: _day_passes(aid), None, None, _restart, None):
        if before and (wait := before()):
            await wait
        await revenue.run_one_tick(aid)
        signs.append(_sign(aid))
    return signs


async def case_an_unproved_new_receipt_books_nothing_and_shows_its_type_and_amount_until_it_is_gone():
    for name, over, sign in (
            ("unknown type", {"type": "gift_card", "charge": 5, "fee": 1, "payout": 4}, _receipt("gift_card", 500)),
            ("negative amount", {"charge": -5, "fee": -1, "payout": -4}, _receipt("lcm", -500)),
            ("negative payout only", {"payout": -0.8}, _receipt("lcm", 100)),
            ("looks like a refund", {"type": "refund", "charge": -1, "fee": -0.2, "payout": -0.8}, _receipt("refund", -100)),
            ("refund without a minus", {"type": "refund"}, _receipt("refund", 100)),
            ("status", {"status": "held"}, _receipt("lcm", 100)),
            ("odd status", {"status": {"a": 1}}, _receipt("lcm", 100)),
            ("refunded flag", {"refunded": True}, _receipt("lcm", 100)),
            ("state", {"state": "on_hold"}, _receipt("lcm", 100)),
            ("refund time", {"refunded_at": "2026-01-02T11:00:00.000000Z"}, _receipt("lcm", 100)),
            ("not released", {"released": False}, _receipt("lcm", 100)),
            ("known flag, unproved value", {"is_referral": True}, _receipt("lcm", 100)),
            ("no readable amount", {"type": "call", "charge": "5"}, _receipt("call", None)),
            ("odd type", {"type": "Synthetic User"}, _receipt("other", 100))):
        for days in (0, 10, 100):
            when = _at(datetime.utcnow() - timedelta(days=days))
            async with _creator(_today()) as (aid, up):
                assert (await revenue.run_one_tick(aid)).rows_inserted == 4
                up.rows.append(_row(9, created_at=when, **over))
                assert await _signs_through_reads_and_a_restart(aid) == [sign] * 5, (name, days)
                assert len(await _rows(aid)) == 4 and await _spend(aid) == 949, (name, days)
                up.rows.pop()
                for _ in range(2):
                    await _day_passes(aid)
                    await revenue.run_one_tick(aid)
                assert _sign(aid) == {}, (name, days)


async def case_a_booked_receipt_that_changed_or_vanished_says_how_far_earnings_may_be_off_until_it_is_normal():
    for name, over, sign in (
            ("smaller", {"charge": 0.5, "fee": 0.1, "payout": 0.4}, _off(1, 50)),
            ("gross and net part ways", {"charge": 0.99, "fee": 0.98, "payout": 0.01}, _off(1, 79)),
            ("gross up, net down", {"charge": 1.05, "fee": 0.35, "payout": 0.7}, _off(1, 10, 5)),
            ("refunded flag", {"refunded": True}, _off(1, 100)),
            ("state", {"state": "on_hold"}, _off(1, 100)),
            ("known flag, unproved value", {"anonymous": True}, _off(1, 100)),
            ("bigger", {"charge": 2, "fee": 0.4, "payout": 1.6}, _off(1, 0, 100)),
            ("fee only", {"fee": 0.3, "payout": 0.7}, _off(1, 10)),
            ("negative", {"charge": -1, "fee": -0.2, "payout": -0.8}, _off(1, 100)),
            ("payout gone", {"payout": 0}, _off(1, 100)),
            ("status", {"status": "refunded"}, _off(1, 100)),
            ("other type", {"type": "chargeback"}, _off(1, 100)),
            ("other time", {"created_at": _at(datetime.utcnow() - timedelta(days=1))}, _off(1, 0)),
            ("vanished", None, _off(1, 100))):
        for days in (0, 10, 100):
            when = _at(datetime.utcnow() - timedelta(days=days))
            async with _creator([*_today(), _row(9, created_at=when)]) as (aid, up):
                assert (await revenue.run_one_tick(aid)).rows_inserted == 5
                booked, normal = [t.amount_cents for t in await _rows(aid)], copy.deepcopy(up.rows)
                if over is None:
                    up.rows.pop()
                else:
                    up.rows[-1].update(over)
                up.rows.insert(0, _row(10, created_at=_at(datetime.utcnow())))
                assert await _signs_through_reads_and_a_restart(aid) == [sign] * 5, (name, days)
                assert sorted(t.amount_cents for t in await _rows(aid)) == sorted([*booked, 100]), (name, days)
                assert await _spend(aid) == 1149 and revenue_tick.uncounted_sales(aid)["events"] == 0, (name, days)
                up.rows[:] = [up.rows[0], *normal]
                await _day_passes(aid)
                await revenue.run_one_tick(aid)
                assert _sign(aid) == {}, (name, days)


async def case_a_list_that_answers_empty_puts_every_counted_sale_in_doubt_until_it_is_back():
    async with _creator(_today()) as (aid, up):
        await revenue.run_one_tick(aid)
        kept = up.rows[:]
        up.rows.clear()
        assert await _signs_through_reads_and_a_restart(aid) == [_off(4, 949)] * 5
        assert len(await _rows(aid)) == 4 and await _spend(aid) == 949
        up.rows[:] = kept
        await revenue.run_one_tick(aid)
        assert _sign(aid) == {}


async def case_a_sign_seen_only_on_a_short_read_outlives_its_three_days_and_an_empty_answer():
    for gone in (False, True):
        async with _creator(_today()) as (aid, up):
            await revenue.run_one_tick(aid)
            up.rows[0]["status"] = "held"
            up.rows.append(_row(9, type="gift_card", created_at=_at(datetime.utcnow())))
            await revenue.run_one_tick(aid)
            sign = {**_receipt("gift_card", 100), **_off(1, 100)}
            assert _sign(aid) == sign
            up.rows[:] = [] if gone else [_row(10, created_at=_at(datetime.utcnow() + timedelta(days=5)))]
            later = datetime.utcnow() + timedelta(days=5)

            class Later(datetime):
                @classmethod
                def utcnow(cls):
                    return later

            async with get_session() as s:
                marks = await s.get(TransactionScanHistory, aid)
                marks.last_scan_at = marks.last_full_at = later
            with patch.object(revenue, "datetime", Later):
                await revenue.run_one_tick(aid)
            assert _sign(aid) == sign, gone


async def case_a_booked_sale_moved_into_the_short_read_is_raised_once():
    async with _creator([*_today(), _row(9, created_at=_at(datetime.utcnow() - timedelta(days=10)))]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows[-1]["created_at"] = _at(datetime.utcnow())
        for _ in range(3):
            await revenue.run_one_tick(aid)
            assert _sign(aid) == _off(1, 0)


async def case_receipts_without_an_id_or_a_time_are_counted_once_each():
    odd = [_row(1, id=None), _row(2, id=None), _row(3, created_at=None), _row(4, created_at=None, id=None)]
    async with _creator([*_today(), *odd]) as (aid, _):
        assert await _signs_after_the_first(aid) == [_receipt("lcm", 400, events=4)] * 5


async def _signs_after_the_first(aid: str) -> list[dict]:
    await revenue.run_one_tick(aid)
    return await _signs_through_reads_and_a_restart(aid)


async def case_a_full_read_goes_back_to_the_link_in_few_calls_and_books_a_very_late_receipt():
    linked = datetime.utcnow() - timedelta(days=400)
    async with _creator(_today(), linked=f"{linked.isoformat()}+00:00") as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows.append(_row(9, created_at=_at(datetime.utcnow() - timedelta(days=300))))
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0
        await _day_passes(aid)
        up.asked.clear()
        assert (await revenue.run_one_tick(aid)).rows_inserted == 1
        spans = [(date.fromisoformat(a["date_from"]), date.fromisoformat(a["date_to"])) for a in up.asked]
        assert len(spans) == 6 and spans[-1][0] == linked.date(), spans
        assert all(older[1] + timedelta(days=1) == newer[0] for newer, older in zip(spans, spans[1:])), spans
        assert (await revenue.run_one_tick(aid)).rows_inserted == 0 and len(up.asked) == 7


def _full_walk_failures(aid: str):
    async def read():
        async with get_session() as s:
            return (await s.get(TransactionScanHistory, aid)).full_walk_failures or 0

    return read()


async def case_an_old_span_that_fails_keeps_its_signs_and_new_sales_still_book():
    def days_ago(n: int) -> str:
        return _at(datetime.utcnow() - timedelta(days=n))

    rows = [*_today(), _row(9, created_at=days_ago(100)), _row(8, created_at=days_ago(110)),
            _row(7, created_at=days_ago(300)), _row(6, type="gift_card", created_at=days_ago(120)),
            _row(5, created_at=days_ago(115)), _row(4, created_at=days_ago(310))]
    old = (datetime.utcnow() - timedelta(days=30)).date().isoformat()
    older = (datetime.utcnow() - timedelta(days=50)).date().isoformat()
    async with _creator(rows, linked=_linked_ago(400)) as (aid, up):
        assert (await revenue.run_one_tick(aid)).rows_inserted == 9
        full_at = (await _marks(aid))[1]
        assert full_at is not None
        up.rows = [r for r in up.rows if r["id"] != _row(9)["id"]]
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        sign, full_at = {**_receipt("gift_card", 100), **_off(1, 100)}, (await _marks(aid))[1]
        assert _sign(aid) == sign
        up.fail_when = lambda body: older < body["date_to"] < old
        up.rows = [r for r in up.rows if r["id"] not in (_row(8)["id"], _row(7)["id"], _row(6)["id"])]
        up.rows.insert(0, _row(10, created_at=days_ago(0)))
        await _day_passes(aid)
        assert (await revenue.run_one_tick(aid)).rows_inserted == 1
        assert _sign(aid) == {**_receipt("gift_card", 100), **_off(2, 200)}
        assert (await _marks(aid))[1] == full_at and await _full_walk_failures(aid) == 1
        up.asked.clear()
        up.rows.insert(0, _row(11, created_at=days_ago(0)))
        assert (await revenue.run_one_tick(aid)).rows_inserted == 1 and len(up.asked) == 1
        assert 0 < revenue._full_due[aid] - revenue.time.monotonic() <= revenue.FULL_RETRY_S < revenue.FULL_EVERY_S
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == _off(3, 300)
        assert (await _marks(aid))[1] > full_at and await _full_walk_failures(aid) == 0


async def case_an_old_span_that_wrongly_answers_empty_drops_no_sign_and_is_not_a_good_full_read():
    when = _at(datetime.utcnow() - timedelta(days=100))
    old = (datetime.utcnow() - timedelta(days=80)).date().isoformat()
    async with _creator([*_today(), _row(9, created_at=when), _row(8, created_at=when)]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows += [_row(7, type="refund", created_at=when, charge=-1, fee=-0.2, payout=-0.8)]
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        full_at = (await _marks(aid))[1]
        assert _sign(aid) == _receipt("refund", -100)
        up.lose = lambda body: body["date_to"] < old
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == {**_receipt("refund", -100), **_off(2, 200)} and (await _marks(aid))[1] == full_at
        up.lose = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == _receipt("refund", -100) and (await _marks(aid))[1] > full_at


def _days_ago(n: float) -> str:
    return _at(datetime.utcnow() - timedelta(days=n))


def _older_than(days: int):
    return lambda body: body["date_from"] < _days_ago(days)[:10]


def _unchecked(aid: str, *window) -> bool:
    return revenue_tick.uncounted_sales(aid, *window).get("unchecked", False)


async def case_an_old_part_that_fails_never_blocks_a_new_sale_and_is_not_asked_again_every_tick():
    for linked, rows in ((400, [_row(9, created_at=_days_ago(100))]), (30, [])):
        async with _creator([*_today(), *rows], linked=_linked_ago(linked)) as (aid, up):
            up.fail_when = _older_than(4)
            for n in range(3):
                up.rows.append(_row(20 + n, created_at=_days_ago(0)))
                assert (await revenue.run_one_tick(aid)).rows_inserted == (5 if n == 0 else 1), (linked, n)
                up.asked.clear() if n == 0 else None
            assert len(up.asked) == 2 and await _full_walk_failures(aid) == 1, (linked, len(up.asked))
            assert 0 < revenue._full_due[aid] - revenue.time.monotonic() <= revenue.FULL_RETRY_S
            up.fail_when = lambda _body: False
            await _day_passes(aid)
            assert (await revenue.run_one_tick(aid)).rows_inserted == len(rows)
            assert await _full_walk_failures(aid) == 0


async def case_the_page_says_not_checked_yet_from_a_start_until_every_part_was_read():
    async with _creator([*_today(), _row(9, created_at=_days_ago(100))], linked=_linked_ago(400)) as (aid, up):
        assert _unchecked(aid)
        await revenue.run_one_tick(aid)
        assert not _unchecked(aid)
        _restart()
        past = datetime.utcnow() - timedelta(days=120), datetime.utcnow() - timedelta(days=80)
        assert _unchecked(aid) and _unchecked(aid, *past)
        up.fail_when = _older_than(4)
        for _ in range(3):
            await revenue.run_one_tick(aid)
            assert _unchecked(aid) and _unchecked(aid, *past)
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert not _unchecked(aid) and not _unchecked(aid, *past)
        up.fail_when = _older_than(4)
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _unchecked(aid) and _unchecked(aid, *past)
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert not _unchecked(aid)


async def case_an_empty_part_we_hold_only_a_sign_in_keeps_it_until_the_second_empty_answer():
    for days in (0, 10, 100):
        async with _creator(_today() if days else [], linked=_linked_ago(200)) as (aid, up):
            up.rows.append(_row(7, type="refund", created_at=_days_ago(days), charge=-1, fee=-0.2, payout=-0.8))
            await revenue.run_one_tick(aid)
            full_at = (await _marks(aid))[1]
            gone = up.rows.pop()
            await _day_passes(aid)
            await revenue.run_one_tick(aid)
            assert _sign(aid) == _receipt("refund", -100) and (await _marks(aid))[1] == full_at, days
            up.rows.append(gone)
            await _day_passes(aid)
            await revenue.run_one_tick(aid)
            up.rows.pop()
            await _day_passes(aid)
            await revenue.run_one_tick(aid)
            assert _sign(aid) == _receipt("refund", -100), days
            await _day_passes(aid)
            await revenue.run_one_tick(aid)
            assert _sign(aid) == {} and (await _marks(aid))[1] > full_at, days
            assert await _full_walk_failures(aid) == 0, days


async def _booked_ids(aid: str) -> set[str]:
    return {t.provider_transaction_id.removeprefix("lf:") for t in await _rows(aid)}


def _in_days(days: int):
    class Later(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.utcnow() + timedelta(days=days)

    return patch.object(revenue, "datetime", Later)


FIVE = {"charge": 5, "fee": 1, "payout": 4}


async def case_an_id_listed_twice_never_books_while_one_copy_is_out_of_the_short_read():
    both = {"receipts": [{"type": "lcm", "events": 2, "cents": 600}]}
    for name, old, sign in (("sale", {}, both), ("refund", {"charge": -1, "fee": -0.2, "payout": -0.8}, None)):
        async with _creator([*_today(), _row(9, created_at=_days_ago(10), **old), _row(9, created_at=_days_ago(0), **FIVE)]) as (aid, _):
            await revenue.run_one_tick(aid)
            sign = sign or _sign(aid)
            assert sum(r["events"] for r in sign["receipts"]) == 2, name
            for before in (None, None, _day_passes, None):
                if before:
                    await before(aid)
                await revenue.run_one_tick(aid)
                assert _sign(aid) == sign and len(await _rows(aid)) == 4, name


async def case_an_id_listed_twice_keeps_its_sign_while_the_days_go_by():
    for name, one, two, day in (("two equal sales", {}, {}, 0), ("two days", {}, {}, 1), ("held and clean", {"status": "held"}, {}, 1)):
        rows = [_row(9, created_at=_days_ago(2 + day), **one), _row(9, created_at=_days_ago(2 if day else 0), **two)]
        async with _creator([*_today(), *rows]) as (aid, _):
            for days in range(4):
                with _in_days(days):
                    for before in (None, None, _day_passes, None):
                        if before:
                            await before(aid)
                        await revenue.run_one_tick(aid)
                        assert _sign(aid) == _receipt("lcm", 200, events=2) and len(await _rows(aid)) == 4, (name, days)


async def case_a_changed_sign_stays_when_the_recent_copy_was_booked_before_the_old_one_was_read():
    async with _creator([*_today(), _row(9, created_at=_days_ago(10)), _row(9, created_at=_days_ago(0))]) as (aid, up):
        up.fail_when = _older_than(4)
        assert (await revenue.run_one_tick(aid)).rows_inserted == 5 and _sign(aid) == {} and _unchecked(aid)
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        for before in (None, None, None, _day_passes, None):
            if before:
                await before(aid)
            await revenue.run_one_tick(aid)
            assert _sign(aid) == _off(1, 100)


async def case_a_copy_that_is_only_missing_from_a_wrongly_empty_part_or_from_before_the_link_keeps_the_sign():
    async with _creator([*_today(), _row(9, created_at=_days_ago(100)), _row(9, created_at=_days_ago(0))],
                        linked=_linked_ago(120)) as (aid, up):
        await revenue.run_one_tick(aid)
        up.lose = _older_than(4)
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == _receipt("lcm", 200, events=2) and len(await _rows(aid)) == 4
    noon = (datetime.utcnow() - timedelta(days=10)).replace(hour=12, minute=0, second=0, microsecond=0)
    async with _creator([*_today(), _row(9, created_at=_at(noon - timedelta(hours=1))), _row(9, created_at=_days_ago(0))],
                        linked=f"{noon.isoformat()}+00:00") as (aid, _):
        for _ in range(3):
            await revenue.run_one_tick(aid)
            assert _sign(aid) == _receipt("lcm", 100) and len(await _rows(aid)) == 4


async def case_a_receipt_with_a_sign_books_once_every_date_it_had_is_read():
    for name, over in (("held", {"status": "held"}), ("no time", {"created_at": None}), ("odd type", {"type": "x"}),
                       ("held and undated", {"status": "held", "created_at": None})):
        for before in (0, 10, 100):
            async with _creator([*_today(), {**_row(9, created_at=_days_ago(before)), **over}],
                                linked=_linked_ago(200)) as (aid, up):
                assert (await revenue.run_one_tick(aid)).rows_inserted == 4 and _sign(aid) != {}, (name, before)
                up.fail_when, sign = _older_than(4), _sign(aid)
                up.rows[-1] = _row(9, created_at=_days_ago(0))
                up.rows.append(_row(8, created_at=_days_ago(before)))
                if before or "created_at" in over:
                    for wait in (None, _day_passes):
                        if wait:
                            await wait(aid)
                        await revenue.run_one_tick(aid)
                        assert _sign(aid) == sign and _row(9)["id"] not in await _booked_ids(aid), (name, before)
                    up.fail_when = lambda _body: False
                    await _day_passes(aid)
                await revenue.run_one_tick(aid)
                assert _sign(aid) == {} and _row(9)["id"] in await _booked_ids(aid), (name, before)
                assert (await revenue.run_one_tick(aid)).rows_inserted == 0 and len(await _rows(aid)) == 6
    async with _creator([*_today(), _row(9, created_at=_days_ago(10))]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows[-1]["status"] = "held"
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == _off(1, 100)
        del up.rows[-1]["status"]
        up.fail_when = _older_than(100)
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == {}


async def case_a_sign_without_a_time_goes_only_when_every_part_was_read():
    async with _creator([*_today(), _row(9, created_at=None)], linked=_linked_ago(200)) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows.pop()
        await revenue.run_one_tick(aid)
        up.fail_when = _older_than(4)
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == _receipt("lcm", 100)
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert _sign(aid) == {}


async def case_a_good_full_read_ends_the_failing_state_even_when_nothing_is_listed():
    async with _creator([], linked=_linked_ago(200)) as (aid, up):
        up.fail_when = _older_than(4)
        await revenue.run_one_tick(aid)
        assert await _full_walk_failures(aid) == 1 and (await _marks(aid))[1] is None
        up.fail_when = lambda _body: False
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        assert await _full_walk_failures(aid) == 0 and (await _marks(aid))[1] is not None
        assert revenue._full_due[aid] - revenue.time.monotonic() > revenue.FULL_RETRY_S


async def case_a_day_costs_about_292_calls():
    async with _creator(_today(), linked=_linked_ago(350)) as (aid, up):
        await revenue.run_one_tick(aid)
        full = len(up.asked)
        await revenue.run_one_tick(aid)
        assert (full, len(up.asked) - full) == (5, 1) and 86400 // 300 - 1 + full == 292


async def case_a_sale_whose_date_moved_is_flagged_where_it_was_and_where_it_went():
    now = datetime.utcnow()
    was, went = now - timedelta(days=20), now - timedelta(days=10)
    async with _creator([*_today(), _row(9, created_at=_at(was))]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows[-1]["created_at"] = _at(went)
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        day = timedelta(days=1)
        assert _sign(aid) == _off(1, 0)
        assert _sign(aid, was - day, went + day) == _off(1, 0)
        assert _sign(aid, was - day, was + day) == _off(1, 100)
        assert _sign(aid, went - day, went + day) == _off(1, 0, 100)
        assert _sign(aid, was + day, went - day) == _sign(aid, went + day, None) == {}


async def case_a_refund_and_a_sale_of_one_type_never_cancel_out():
    rows = _today([_row(8, type="gift_card", charge=5), _row(9, type="gift_card", charge=-5)])
    async with _creator([*_today(), *rows]) as (aid, _):
        await revenue.run_one_tick(aid)
        got = _sign(aid)["receipts"]
        assert sorted((r["type"], r["events"], r["cents"]) for r in got) == [("gift_card", 1, -500), ("gift_card", 1, 500)]


async def case_every_real_receipt_shape_books_and_any_field_it_never_had_does_not():
    real = [*FOUR, *STORE, *POST]
    assert len(real) == 11
    for row in real:
        assert isinstance(revenue.parse(row), revenue.Receipt), row["type"]
        for empty in (None, "", [], {}):
            assert isinstance(revenue.parse({**row, "note": empty}), revenue.Receipt), (row["type"], empty)
        for value in (True, False, 0, 1, "x", ["x"], {"a": 1}):
            assert revenue.parse({**row, "Secret Note": value}) == "field_other", (row["type"], value)
            assert revenue.parse({**row, "refunded": value}) == "field_refunded", (row["type"], value)
        for flag in ("anonymous", "is_affiliate", "is_referral", "is_referred"):
            for value in (True, 0, 1, "no"):
                assert revenue.parse({**row, flag: value}) == f"field_{flag}", (row["type"], flag, value)


async def case_the_sign_names_no_one_and_shows_only_where_the_sale_is():
    old = datetime.utcnow() - timedelta(days=10)
    rows = [_row(8, type="Synthetic User"), _row(9, type="gift_card", attached_to={"title": "synthetic title"}, status="x y")]
    async with _creator([*_today(), *_today(rows), _row(10, created_at=_at(old))]) as (aid, up):
        await revenue.run_one_tick(aid)
        up.rows.pop()
        await _day_passes(aid)
        await revenue.run_one_tick(aid)
        told = json.dumps(revenue_tick.uncounted_sales(aid))
        assert not [x for x in (FAN, "ynthetic", up.rows[0]["id"], "x y") if x in told], told
        assert _sign(aid, old - timedelta(days=1), old + timedelta(days=1)) == _off(1, 100)
        assert set(_sign(aid, old + timedelta(days=1), None)) == {"receipts"}


async def case_the_log_names_counts_only():
    lines: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    h = _H()
    revenue.log.addHandler(h)
    try:
        async with _creator(_today([*FOUR, _row(9, type="private")])) as (aid, _):
            await revenue.run_one_tick(aid)
            await revenue.run_one_tick(aid)
    finally:
        revenue.log.removeHandler(h)
    assert sum(line.startswith("loyalfans_revenue_unbooked_seen") for line in lines) == 1, lines
    assert not [line for line in lines if FAN in line or "Synthetic User" in line], lines


async def case_a_tip_message_books_nothing_and_its_receipt_does():
    import event_transcoder

    for platform, booked in ((platforms.LOYALFANS.key, 0), (platforms.ONLYFANS.key, 1)):
        async with _creator() as (aid, _):
            frame = {"api2_chat_message": {
                "id": 900001 + booked, "text": "", "createdAt": "2026-01-02T03:09:05+00:00", "isTip": True,
                "tipAmount": 1, "fromUser": {"id": 4242, "name": "Fan", "username": "fan"}}}
            with patch.object(account_registry, "get_platform", lambda _a, p=platform: p):
                await event_transcoder.transcode({"__account_id": aid, **frame})
            async with get_session() as s:
                m = (await s.execute(select(Message).where(Message.account_id == aid))).scalar_one()
            assert m.is_tip and len(await _rows(aid)) == booked, platform


if __name__ == "__main__":
    _harness.run()
