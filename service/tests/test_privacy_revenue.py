#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import copy  # noqa: E402
import math  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402
from urllib.parse import parse_qs, urlsplit  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))

from sqlalchemy import select  # noqa: E402

import events  # noqa: E402
import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import privacy_revenue  # noqa: E402
import purchase_poll  # noqa: E402
import transaction_ingest  # noqa: E402
import tx_rollup  # noqa: E402
from attribution_backfill import REVERSED_STATUSES, TRACKED_STATUSES  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction, TransactionScanHistory  # noqa: E402
from privacy_client import API_BASE, PrivacySession  # noqa: E402
from privacy_shim import PrivacyShimClient  # noqa: E402
from test_client import Resp, jwt  # noqa: E402

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "privacy" / "fixtures" / "creator_sales.json").read_text())
ITEMS = FIXTURE["statement"]["items"]
FAN_ID = FIXTURE["rooms"]["rooms"][0]["recipient"]["id"]
SPEND = 500
STATEMENT = "/financial/api/creatorsalesstatement/"
SUMMARY = "/financial/api/creatorstats/statsSummaryMp"
_next_aid = iter(range(10000101, 10000999))


class Upstream:
    def __init__(self, items, *, code="EUR", symbol="€", rooms=None, fail=False, total=..., rooms_fail=False,
                 raw=None, later_total=None, filter_dates=False):
        self.raw = raw
        self.later_total = later_total
        self.filter_dates = filter_dates
        self.items = copy.deepcopy(items)
        self.total = len(self.items) if total is ... else total
        self.rooms_fail = rooms_fail
        self.code = code
        self.symbol = symbol
        self.rooms = copy.deepcopy(FIXTURE["rooms"]["rooms"] if rooms is None else rooms)
        self.fail = fail
        self.calls: list[str] = []

    def request(self, method, url, headers=None, timeout=None, **_):
        assert method == "GET" and url.startswith(API_BASE), url
        path = url[len(API_BASE):]
        self.calls.append(path)
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            return Resp(500, {"code": 500})
        parts = urlsplit(path)
        if parts.path.startswith(STATEMENT):
            page, n = map(int, parts.path[len(STATEMENT):].split("/"))
            if self.raw is not None:
                return Resp(200, json.loads(self.raw), text=self.raw)
            if self.filter_dates:
                dates = parse_qs(parts.query)
                start = datetime.fromisoformat(dates["startDate"][0])
                end = datetime.fromisoformat(dates["endDate"][0])
                items = [row for row in self.items if start <= datetime.fromisoformat(row["chargeDate"]) <= end]
                return Resp(200, {"items": items[page * n:(page + 1) * n], "total": len(items)})
            if page and self.later_total is not None:
                return Resp(200, {"items": self.items[page * n:(page + 1) * n], "lastItem": [],
                                  "total": self.later_total})
            return Resp(200, {"items": self.items[page * n:(page + 1) * n], "lastItem": [],
                              "total": self.total})
        if parts.path == SUMMARY:
            return Resp(200, {"currencyCode": self.code, "currencySymbol": self.symbol})
        if parts.path == "/chat/rooms":
            if self.rooms_fail:
                return Resp(500, {"code": 500})
            page = int(parse_qs(parts.query)["page"][0])
            return Resp(200, {"rooms": self.rooms if page == 1 else []})
        raise AssertionError(f"unexpected upstream call {path}")

    def reads(self, prefix: str) -> int:
        return sum(1 for c in self.calls if c.startswith(prefix))


def _client(aid: str, up: Upstream) -> PrivacyShimClient:
    return PrivacyShimClient(PrivacySession({"token": jwt({"uid": int(aid), "iat": 1, "exp": 21601})}), http=up,
                             check_send_route=lambda: None)


async def _seed(aid: str) -> None:
    async with get_session() as s:
        s.add(Account(id=aid, nickname=f"pv {aid}"))
        s.add(Fan(account_id=aid, fan_id=FAN_ID, lifetime_spend_cents=SPEND))


@contextlib.contextmanager
def _linked(aid: str, up: Upstream, *, bank: frozenset = privacy_revenue.BANKABLE_CURRENCIES):
    client = _client(aid, up)
    with patch.object(privacy_backend, "get_client", lambda a: client), \
            patch.object(privacy_revenue, "MIN_SCAN_S", 0), \
            patch.object(privacy_revenue, "BANKABLE_CURRENCIES", bank):
        yield client


async def _new(up: Upstream | None = None) -> tuple[str, Upstream]:
    aid = str(next(_next_aid))
    await _seed(aid)
    return aid, up or Upstream(ITEMS)


async def _rows(aid: str) -> list[Transaction]:
    async with get_session() as s:
        return list((await s.execute(
            select(Transaction).where(Transaction.account_id == aid).order_by(Transaction.occurred_at)
        )).scalars().all())


async def _spend(aid: str) -> int:
    async with get_session() as s:
        return (await s.get(Fan, (aid, FAN_ID))).lifetime_spend_cents


@contextlib.contextmanager
def _seen_log(prefix: str = "privacy_revenue_unbanked_seen"):
    lines: list[tuple[int, str]] = []

    class _H(logging.Handler):
        def emit(self, record):
            msg = record.getMessage()
            if msg.startswith(prefix):
                lines.append((record.levelno, msg))

    lg = logging.getLogger("of-relay.privacy_revenue")
    h, level = _H(), lg.level
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        yield lines
    finally:
        lg.removeHandler(h)
        lg.setLevel(level)


def _seen(lines) -> list[dict]:
    return [json.loads(m.split("counts=", 1)[1]) for _, m in lines]


async def case_the_real_fixture_banks_one_row_per_purchase_once_eur_is_bankable():
    aid, up = await _new()
    with _linked(aid, up):
        res = await privacy_revenue.run_one_tick(aid)
    assert res == privacy_revenue.TickResult(rows_inserted=3), res
    got = [(t.kind, t.amount_cents, t.net_cents, t.fee_cents, t.currency, t.occurred_at, t.status,
            t.payout_pending_days, t.cleared_at, t.fan_id, t.source, t.message_id) for t in await _rows(aid)]
    assert got == [
        ("subscription", 270, 216, 54, "EUR", datetime(2026, 11, 30, 20, 45, 1, 227000), "pending", 14, None,
         FAN_ID, "ledger", None),
        ("tip", 80, 64, 16, "EUR", datetime(2026, 12, 2, 9, 30, 28, 927000), "pending", 14, None, FAN_ID,
         "ledger", None),
        ("ppv_message", 261, 209, 52, "EUR", datetime(2026, 12, 2, 9, 35, 44, 697000), "pending", 14, None,
         FAN_ID, "ledger", None),
    ], got
    for t in await _rows(aid):
        assert t.provider_transaction_id.startswith("pv:") and len(t.provider_transaction_id) == 43, \
            t.provider_transaction_id
        assert "Fan Alpha" not in t.provider_transaction_id and t.kind in (t.description or ""), t.description
        assert json.loads(t.raw_json)["chargeDate"], t.raw_json
    assert await _spend(aid) == SPEND, "a privacy.com.br row bumped lifetime spend"


async def case_window_pages_and_currency_reads_follow_the_capture():
    aid, up = await _new(Upstream([dict(ITEMS[0], buyerName=f"Fan {i}") for i in range(45)]))
    with _linked(aid, up, bank=frozenset({"USD"})):
        await privacy_revenue.run_one_tick(aid)
    pages = [c for c in up.calls if c.startswith(STATEMENT)]
    assert [urlsplit(c).path for c in pages] == [f"{STATEMENT}{p}/20" for p in range(3)], pages
    q = parse_qs(urlsplit(pages[0]).query)
    assert q["retCount"] == ["true"] and q["startDate"][0].endswith("T00:00:00") \
        and q["endDate"][0].endswith("T23:59:59"), q
    assert up.reads(SUMMARY) == 1 and up.reads("/chat/rooms") == 0, up.calls


def _sale_at(utc: datetime, **changes) -> dict:
    return dict(ITEMS[1], chargeDate=(utc - privacy_revenue.BRT_BEHIND_UTC).isoformat(), **changes)


async def case_second_tick_reads_one_statement_page():
    now = datetime.utcnow()
    recent = _sale_at(now - timedelta(hours=6))
    history = [_sale_at(now - timedelta(days=10, minutes=i)) for i in range(40)]
    aid, up = await _new(Upstream([recent, *history], filter_dates=True))
    with _linked(aid, up):
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 41
        assert up.reads(STATEMENT) == 3
        up.calls.clear()
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 0
    assert up.reads(STATEMENT) == 1, up.calls


async def case_overlap_banks_a_late_pending_sale():
    now = datetime.utcnow()
    recent = _sale_at(now - timedelta(days=2))
    late = _sale_at(now - timedelta(days=2, hours=12))
    older = _sale_at(now - timedelta(days=10))
    aid, up = await _new(Upstream([recent], filter_dates=True))
    with _linked(aid, up):
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 1
        up.items.extend([late, older])
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 1
    assert [(json.loads(t.raw_json)["chargeDate"], t.status) for t in await _rows(aid)] == [
        (late["chargeDate"], "pending"), (recent["chargeDate"], "pending"),
    ]


async def case_daily_full_walk_banks_an_older_missed_sale_and_repairs_a_refund():
    now = datetime.utcnow()
    recent = _sale_at(now - timedelta(hours=6))
    old = _sale_at(now - timedelta(days=10))
    missed = _sale_at(now - timedelta(days=12))
    aid, up = await _new(Upstream([recent, old], filter_dates=True))
    with _linked(aid, up):
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 2
        up.items = [recent, dict(old, situation="REVERSED"), missed]
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 0
        assert [t.status for t in await _rows(aid)] == ["pending", "pending"]
        async with get_session() as s:
            (await s.get(TransactionScanHistory, aid)).last_full_at = now - timedelta(days=1)
        assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 1
    assert [t.status for t in await _rows(aid)] == ["pending", "refunded", "pending"]
    async with get_session() as s:
        assert (await s.get(TransactionScanHistory, aid)).last_full_at >= now


def case_window_spans_thirty_days_or_back_over_an_outage_or_a_pending_sale_in_brt():
    now = datetime(2026, 12, 3, 2, 0, 0)
    w = privacy_revenue.window
    end = "2026-12-02T23:59:59"
    assert w(now, None, None) == ("2026-11-02T00:00:00", end, False)
    assert w(now, now - timedelta(hours=1), None) == ("2026-11-02T00:00:00", end, False)
    assert w(now, now - timedelta(days=40), None) == ("2026-10-22T00:00:00", end, False)
    assert w(now, now - timedelta(hours=1), now - timedelta(days=45)) == ("2026-10-17T00:00:00", end, False)
    assert w(now, now - timedelta(hours=1), now - timedelta(days=2)) == ("2026-11-02T00:00:00", end, False)
    assert w(now, now - timedelta(days=89), None) == ("2026-09-03T00:00:00", end, False)


def case_an_outage_past_ninety_days_clamps_the_window_and_warns():
    now = datetime(2026, 12, 3, 2, 0, 0)
    assert privacy_revenue.window(now, now - timedelta(days=200), None) == (
        "2026-09-03T00:00:00", "2026-12-02T23:59:59", True)


def case_window_days_are_brt_days_between_utc_and_brt_midnight():
    now = datetime(2026, 12, 4, 1, 30, 0)
    w = privacy_revenue.window
    assert w(now, None, None) == ("2026-11-03T00:00:00", "2026-12-03T23:59:59", False)
    assert w(now, now - timedelta(days=200), None) == ("2026-09-04T00:00:00", "2026-12-03T23:59:59", True)
    assert w(now + timedelta(hours=2), None, None) == ("2026-11-04T00:00:00", "2026-12-04T23:59:59", False)


async def case_a_clamped_window_is_counted_as_a_warning():
    aid, up = await _new()
    async with get_session() as s:
        s.add(TransactionScanHistory(account_id=aid, last_scan_at=datetime.utcnow() - timedelta(days=200)))
    def brt_floor(t: datetime) -> str:
        return (t - privacy_revenue.BRT_BEHIND_UTC - privacy_revenue.MAX_LOOKBACK).replace(
            hour=0, minute=0, second=0, microsecond=0).isoformat()

    before = brt_floor(datetime.utcnow())
    with _linked(aid, up), _seen_log() as lines:
        res = await privacy_revenue.run_one_tick(aid)
    start = parse_qs(urlsplit(next(c for c in up.calls if c.startswith(STATEMENT))).query)["startDate"][0]
    assert start in (before, brt_floor(datetime.utcnow())), start
    assert res.rows_inserted == 3 and lines[0][0] == logging.WARNING \
        and _seen(lines) == [{"window_clamped": 1}], lines


async def case_a_still_pending_sale_older_than_the_lookback_stays_in_the_window():
    aid, up = await _new()
    old = datetime.utcnow() - timedelta(days=45)
    async with get_session() as s:
        s.add(Transaction(account_id=aid, fan_id=FAN_ID, kind="tip", amount_cents=80, currency="EUR",
                          occurred_at=old, provider_transaction_id="pv:old", status="pending",
                          source="ledger"))
        s.add(TransactionScanHistory(account_id=aid, last_scan_at=datetime.utcnow() - timedelta(hours=1)))
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
    start = parse_qs(urlsplit(next(c for c in up.calls if c.startswith(STATEMENT))).query)["startDate"][0]
    assert datetime.fromisoformat(start) <= old - timedelta(days=1, hours=3), (start, old)


async def case_an_old_refund_pending_sale_stays_in_the_window_until_refunded():
    old = datetime.utcnow() - timedelta(days=45)
    tip = dict(_TIP, chargeDate=(old - timedelta(hours=3)).isoformat(), situation="TO_REFUND")
    aid, first = await _new(Upstream([tip]))
    with _linked(aid, first):
        await privacy_revenue.run_one_tick(aid)
    assert [t.status for t in await _rows(aid)] == ["refund_pending"]
    async with get_session() as s:
        (await s.get(TransactionScanHistory, aid)).last_full_at = datetime.utcnow() - timedelta(days=1)

    second = Upstream([dict(tip, situation="REVERSED")])
    with _linked(aid, second):
        result = await privacy_revenue.run_one_tick(aid)
    start = parse_qs(urlsplit(next(c for c in second.calls if c.startswith(STATEMENT))).query)["startDate"][0]
    assert datetime.fromisoformat(start) <= old - timedelta(days=1, hours=3), (start, old)
    assert result.rows_inserted == 0
    assert [t.status for t in await _rows(aid)] == ["refunded"]


async def case_a_pending_sale_past_the_anchor_bound_is_stranded_and_does_not_widen_the_window():
    aid, up = await _new()
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Transaction(account_id=aid, fan_id=FAN_ID, kind="tip", amount_cents=80, currency="EUR",
                          occurred_at=now - timedelta(days=120), provider_transaction_id="pv:stranded",
                          status="pending", source="ledger"))
        s.add(Transaction(account_id=aid, fan_id=FAN_ID, kind="tip", amount_cents=80, currency="EUR",
                          occurred_at=now - timedelta(days=120), provider_transaction_id="pv:stranded_refund",
                          status="refund_pending", source="ledger"))
        s.add(TransactionScanHistory(account_id=aid, last_scan_at=now - timedelta(hours=1)))
    with _linked(aid, up), _seen_log() as lines:
        await privacy_revenue.run_one_tick(aid)
    start = parse_qs(urlsplit(next(c for c in up.calls if c.startswith(STATEMENT))).query)["startDate"][0]
    assert start == privacy_revenue.window(now, now - timedelta(hours=1), None)[0], start
    assert lines[0][0] == logging.WARNING and _seen(lines) == [{"stranded_pending": 2}], lines


async def case_retick_and_fresh_process_reread_bank_nothing_new():
    aid, up = await _new()
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
        again = await privacy_revenue.run_one_tick(aid)
    privacy_revenue._last_seen.clear()
    with _linked(aid, Upstream(ITEMS)):
        restarted = await privacy_revenue.run_one_tick(aid)
    assert again.rows_inserted == 0 and restarted.rows_inserted == 0, (again, restarted)
    assert len(await _rows(aid)) == 3, await _rows(aid)
    assert await _spend(aid) == SPEND


async def case_a_known_page_does_not_walk_rooms():
    aid, up = await _new()
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
        walks = up.reads("/chat/rooms?page=1&")
        await privacy_revenue.run_one_tick(aid)
    assert walks == 1 and up.reads("/chat/rooms?page=1&") == 1, up.calls


async def case_eur_banks_by_default_and_an_unbankable_proven_currency_counts_not_banked():
    assert privacy_revenue.BANKABLE_CURRENCIES == frozenset({"USD", "EUR"})
    assert privacy_revenue.PROVEN_SYMBOLS == {"EUR": "€"}
    aid, up = await _new(Upstream(ITEMS))
    with _linked(aid, up, bank=privacy_revenue.BANKABLE_CURRENCIES):
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 3 and [(t.amount_cents, t.net_cents, t.currency, t.status) for t in await _rows(aid)] == [
        (270, 216, "EUR", "pending"), (80, 64, "EUR", "pending"), (261, 209, "EUR", "pending")], await _rows(aid)
    assert await _spend(aid) == SPEND
    aid, up = await _new(Upstream(ITEMS))
    with _linked(aid, up, bank=frozenset({"USD"})), _seen_log() as lines:
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 0 and await _rows(aid) == [], res
    assert lines[0][0] == logging.INFO and _seen(lines) == [{"EUR_not_banked": 3}], lines
    assert up.reads("/chat/rooms") == 0, up.calls


async def case_a_second_currency_on_one_creator_is_held_as_a_conflict():
    aid, up = await _new(Upstream(ITEMS))
    async with get_session() as s:
        s.add(Transaction(account_id=aid, kind="tip", amount_cents=100, currency="USD", status="cleared",
                          occurred_at=datetime.utcnow() - timedelta(days=1), provider_transaction_id="pv:usd-1"))
    with _linked(aid, up), _seen_log() as lines:
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 0 and [t.currency for t in await _rows(aid)] == ["USD"], res
    assert lines[0][0] == logging.WARNING and _seen(lines) == [{"currency_conflict": 3}], lines


async def case_a_symbol_mismatch_or_missing_currency_is_unproven():
    for up in (Upstream(ITEMS, code="USD"), Upstream(ITEMS, symbol="$"), Upstream(ITEMS, code=None),
               Upstream(ITEMS, code="eur"), Upstream(ITEMS, code="GBP", symbol="£"),
               Upstream([dict(r, currencySymbol="£") for r in ITEMS], code="GBP", symbol="£"),
               Upstream([dict(r, currencySymbol=None) for r in ITEMS]),
               Upstream([dict(r, currencySymbol="$") for r in ITEMS])):
        aid, up = await _new(up)
        with _linked(aid, up), _seen_log() as lines:
            await privacy_revenue.run_one_tick(aid)
        assert await _rows(aid) == [], up.code
        assert lines and lines[0][0] == logging.WARNING and _seen(lines) == [{"unproven_currency": 3}], lines


async def case_reversals_first_seen_bank_out_of_earnings_and_unknown_types_bank_nothing():
    items = [dict(ITEMS[0], situation="REVERSED"), dict(ITEMS[1], isChargeBack=True),
             dict(ITEMS[2], situation="TO_REFUND"), dict(ITEMS[0], type="Pack", buyerName="x")]
    aid, up = await _new(Upstream(items))
    with _linked(aid, up), _seen_log() as lines:
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 3 and sorted(t.status for t in await _rows(aid)) == [
        "chargedback", "refund_pending", "refunded"], res
    assert _seen(lines) == [{"unknown_type_unbanked": 1}] and lines[0][0] == logging.INFO, lines
    assert await _totals(aid) == ({}, {"EUR": 270 + 80 + 261}), await _totals(aid)
    assert await _spend(aid) == SPEND


async def case_a_chargeback_or_reversal_of_an_unknown_type_still_warns():
    items = [dict(ITEMS[0], type="Pack", isChargeBack=True), dict(ITEMS[0], type="Pack", situation="REVERSED"),
             dict(ITEMS[0], type=None, situation="TO_REFUND")]
    aid, up = await _new(Upstream(items))
    with _linked(aid, up), _seen_log() as lines:
        await privacy_revenue.run_one_tick(aid)
    assert lines[0][0] == logging.WARNING and _seen(lines) == [
        {"chargeback": 1, "REVERSED": 1, "TO_REFUND": 1}], lines


async def case_buyer_text_in_situation_type_or_an_error_never_reaches_the_logs():
    pii = "Fan Alpha"
    items = [dict(ITEMS[0], situation=f"{pii} REVERSED"), dict(ITEMS[1], type=f"{pii} Pack"), ITEMS[2]]
    aid, up = await _new(Upstream(items, rooms_fail=True))
    with _linked(aid, up), _seen_log("") as lines:
        await privacy_revenue.run_one_tick(aid)
    aid2, up2 = await _new(Upstream(ITEMS, fail=RuntimeError(f"buyerName={pii}")))
    with _linked(aid2, up2), _seen_log("") as lines2:
        try:
            await privacy_revenue.run_one_tick(aid2)
        except privacy_backend.APIError:
            pass
    assert lines and lines2 and not [m for _, m in lines + lines2 if pii in m], lines + lines2
    assert {"unknown_situation": 1, "unknown_type_unbanked": 1} in _seen(
        [x for x in lines if x[1].startswith("privacy_revenue_unbanked_seen")]), lines


async def _totals(aid: str) -> tuple[dict[str, int], dict[str, int]]:
    out: list[dict[str, int]] = []
    async with get_session() as s:
        with patch.object(platforms, "for_account", lambda a: platforms.PRIVACY):
            book = await tx_rollup.ledger(s, [aid])
        for statuses in (TRACKED_STATUSES, REVERSED_STATUSES):
            by: dict[str | None, int] = {}
            for r in await tx_rollup.window_sums(
                    s, (), account_ids=[aid], start=datetime(2026, 11, 1), end=datetime(2026, 12, 31),
                    ledger=book, currency=tx_rollup.SPLIT, where={"status": statuses}):
                tx_rollup.add(by, r.currency, int(r.gross_cents or 0))
            out.append({c: v for c, v in by.items() if v})
    return out[0], out[1]


_TIP = ITEMS[1]
_REFUND_CASES = [
    ("refund_before_bank", [], [dict(_TIP, situation="REVERSED")], "refunded", []),
    ("refund_after_bank", [_TIP], [dict(_TIP, situation="REVERSED")], "refunded", ["refunded"]),
    ("refund_after_release", [dict(_TIP, released=True)],
     [dict(_TIP, released=True, situation="REVERSED")], "refunded", ["refunded"]),
    ("to_refund_after_bank", [_TIP], [dict(_TIP, situation="TO_REFUND")], "refund_pending", ["refund_pending"]),
    ("to_refund_then_reversed", [dict(_TIP, situation="TO_REFUND")], [dict(_TIP, situation="REVERSED")],
     "refunded", ["refunded"]),
    ("chargeback_before_bank", [], [dict(_TIP, isChargeBack=True)], "chargedback", []),
    ("chargeback_after_bank", [_TIP], [dict(_TIP, isChargeBack=True)], "chargedback", ["chargedback"]),
    ("chargeback_after_release", [dict(_TIP, released=True)],
     [dict(_TIP, released=True, isChargeBack=True)], "chargedback", ["chargedback"]),
    ("refunded_stays_refunded", [dict(_TIP, situation="REVERSED")], [_TIP], "refunded", []),
]

async def case_refunds_and_chargebacks_leave_earnings_before_or_after_bank():
    for name, first, then, status, want_flips in _REFUND_CASES:
        aid, _ = await _new()
        sent: list[dict] = []

        async def capture(account_id, fan_id, **kw):
            sent.append(kw)

        with patch.object(events, "announce_transaction", capture):
            for tick, items in enumerate((first, then, then)):
                with _linked(aid, Upstream([ITEMS[0], *items])), _seen_log() as lines:
                    await privacy_revenue.run_one_tick(aid)
                warnings = [line for line in lines if line[0] >= logging.WARNING]
                expected = [{"reversal_reverted": 1}] if name == "refunded_stays_refunded" and tick == 1 else []
                assert _seen(warnings) == expected, (name, tick, lines)
        rows = await _rows(aid)
        assert [t.status for t in rows] == [status, "pending"], (name, [t.status for t in rows])
        assert rows[0].amount_cents == 80 and rows[0].currency == "EUR", name
        assert await _totals(aid) == ({"EUR": 261}, {"EUR": 80}), (name, await _totals(aid))
        flips = [e["status"] for e in sent if e["reason"] == "status_flip"]
        assert flips == want_flips, (name, sent)
        assert await _spend(aid) == SPEND, name


def case_sale_status_moves_follow_the_ledger_order():
    statuses = ("pending", "cleared", "refund_pending", "refunded", "chargedback")
    allowed = {
        "pending": {"cleared", "refund_pending", "refunded", "chargedback"},
        "cleared": {"refund_pending", "refunded", "chargedback"},
        "refund_pending": {"refunded", "chargedback"},
        "refunded": set(),
        "chargedback": set(),
    }
    for held in statuses:
        for seen in statuses:
            assert privacy_revenue._moves(held, seen) == (seen in allowed[held]), (held, seen)


async def case_pending_sales_still_count_toward_earnings():
    aid, up = await _new()
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
    assert await _totals(aid) == ({"EUR": 270 + 80 + 261}, {}), await _totals(aid)


async def case_malformed_rows_are_counted_not_guessed_and_never_kill_the_tick():
    bad = [dict(ITEMS[0], saleValue=0), dict(ITEMS[0], commissionValue=None), dict(ITEMS[0], commissionValue=9.99),
           dict(ITEMS[0], chargeDate="soon"), dict(ITEMS[0], released=None),
           dict(ITEMS[0], released=True, releasedDate=None), dict(ITEMS[0], saleValue=2.614),
           dict(ITEMS[0], commissionValue=2.091), dict(ITEMS[0], released=0), dict(ITEMS[0], released=1),
           dict(ITEMS[0], type=[]), dict(ITEMS[0], type=None), dict(ITEMS[0], chargeDate="9999-12-31T23:59:59"),
           dict(ITEMS[0], released=True, releasedDate="9999-12-31T23:59:59"), dict(ITEMS[0], saleValue=True),
           dict(ITEMS[0], saleValue="NaN"), dict(ITEMS[0], saleValue=1e300), dict(ITEMS[0], chargeDate="2026-12-02"),
           dict(ITEMS[0], chargeDate="2026-12-02T06:35:44.697+00:00"), dict(ITEMS[0], chargeDate=1764657344),
           dict(ITEMS[0], released=True, releasedDate="2026-12-16"),
           dict(ITEMS[0], saleValue="2.61000000000000000000000000001"), "row", None, 5, []]
    aid, up = await _new(Upstream([*bad, ITEMS[1]]))
    with _linked(aid, up), _seen_log() as lines:
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 1 and [t.kind for t in await _rows(aid)] == ["tip"], res
    assert _seen(lines) == [{"malformed": len(bad)}] and lines[0][0] == logging.WARNING, lines


def case_exact_minor_units_only():
    cents = privacy_revenue._minor
    assert [cents(v) for v in (2.61, 0.8, 2.7, "2.610", "2.6100000000000000000000000000000", 100, 1)] == [
        261, 80, 270, 261, 261, 10000, 100]
    assert [cents(v) for v in (2.614, 0.005, 0, -1, None, True, "x", float("inf"), 1e300,
                               "2.61000000000000000000000000001")] == [None] * 10


async def case_a_backlog_over_a_thousand_rows_banks_every_row():
    base = datetime(2026, 12, 2, 6, 0, 0)
    items = [dict(ITEMS[1], chargeDate=(base - timedelta(seconds=i)).isoformat(timespec="milliseconds"))
             for i in range(1001)]
    aid, up = await _new(Upstream(items))
    with _linked(aid, up):
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 1001 and len(await _rows(aid)) == 1001, res
    assert up.reads(STATEMENT) == math.ceil(1001 / privacy_revenue.PAGE_SIZE), up.reads(STATEMENT)


async def case_a_backlog_past_the_page_cap_raises_without_marking_the_scan():
    aid, up = await _new(Upstream([dict(ITEMS[0], buyerName=f"Fan {i}") for i in range(45)]))
    with _linked(aid, up), patch.object(privacy_revenue, "MAX_PAGES", 2):
        try:
            await privacy_revenue.run_one_tick(aid)
        except privacy_backend.APIError:
            pass
        else:
            raise AssertionError("a backlog past the page cap returned cleanly")
    assert up.reads(STATEMENT) == 1 and await _rows(aid) == [], up.calls
    async with get_session() as s:
        assert await s.get(TransactionScanHistory, aid) is None


async def case_an_incomplete_statement_raises_banks_nothing_and_keeps_the_watermark():
    last = datetime.utcnow() - timedelta(hours=1)
    many = [dict(ITEMS[1], chargeDate=f"2026-12-01T06:00:{i:02d}.000") for i in range(30)]
    for up in (Upstream(many[:20], total=41), Upstream(many, total=41), Upstream(ITEMS, total="3"),
               Upstream(ITEMS, total=None), Upstream(ITEMS, total=2)):
        aid, up = await _new(up)
        async with get_session() as s:
            s.add(TransactionScanHistory(account_id=aid, last_scan_at=last))
        with _linked(aid, up):
            try:
                await privacy_revenue.run_one_tick(aid)
            except privacy_backend.APIError as e:
                assert str(e) == "statement incomplete", (e, up.total)
            else:
                raise AssertionError(f"an incomplete statement returned cleanly: total={up.total!r}")
        assert await _rows(aid) == [], up.total
        async with get_session() as s:
            assert (await s.get(TransactionScanHistory, aid)).last_scan_at == last, up.total


async def case_a_sale_landing_mid_walk_makes_the_statement_incomplete():
    last = datetime.utcnow() - timedelta(hours=1)
    many = [dict(ITEMS[1], chargeDate=f"2026-12-01T06:00:{i:02d}.000") for i in range(40)]
    aid, up = await _new(Upstream(many, later_total=41))
    async with get_session() as s:
        s.add(TransactionScanHistory(account_id=aid, last_scan_at=last))
    with _linked(aid, up):
        try:
            await privacy_revenue.run_one_tick(aid)
        except privacy_backend.APIError as e:
            assert str(e) == "statement incomplete", e
        else:
            raise AssertionError("a total that moved mid-walk returned cleanly")
    assert await _rows(aid) == []
    async with get_session() as s:
        assert (await s.get(TransactionScanHistory, aid)).last_scan_at == last


async def case_a_sub_cent_json_number_is_malformed_not_rounded_by_the_decoder():
    row = json.dumps(dict(ITEMS[1], saleValue=0, commissionValue=0.64))
    raw = '{"items": [' + row.replace('"saleValue": 0', '"saleValue": 0.80000000000000000000000000001') + \
        '], "lastItem": [], "total": 1}'
    aid, up = await _new(Upstream([ITEMS[1]], raw=raw))
    with _seen_log() as lines, _linked(aid, up):
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 0 and await _rows(aid) == [], res
    assert _seen(lines)[-1] == {"malformed": 1}, _seen(lines)


async def case_same_ms_type_and_price_collapse_and_a_renamed_buyer_banks_no_second_row():
    aid, up = await _new(Upstream([ITEMS[0], dict(ITEMS[0], buyerName="Fan Beta"), ITEMS[1]]))
    with _linked(aid, up):
        first = await privacy_revenue.run_one_tick(aid)
    with _linked(aid, Upstream([dict(r, buyerName="Fan Renamed") for r in ITEMS])):
        renamed = await privacy_revenue.run_one_tick(aid)
    rows = await _rows(aid)
    assert first.rows_inserted == 2 and renamed.rows_inserted == 1, (first, renamed)
    assert [(t.kind, t.fan_id) for t in rows] == [("subscription", None), ("tip", FAN_ID),
                                                   ("ppv_message", FAN_ID)], rows


async def case_reversals_apply_only_to_the_matching_statement_key():
    for changes, expected in (
        ({}, ({}, {"EUR": 80})),
        ({"chargeDate": "2026-12-02T06:30:29"}, ({"EUR": 80}, {"EUR": 80})),
        ({"saleValue": 0.4, "commissionValue": 0.32}, ({"EUR": 80}, {"EUR": 40})),
    ):
        aid, first = await _new(Upstream([_TIP, dict(_TIP, buyerName="Fan Beta")]))
        with _linked(aid, first):
            assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == 1
        with _linked(aid, Upstream([dict(_TIP, situation="REVERSED", **changes)])):
            assert (await privacy_revenue.run_one_tick(aid)).rows_inserted == bool(changes)
        assert await _totals(aid) == expected, changes


async def case_a_null_fan_is_filled_once_the_buyer_name_maps_uniquely():
    aid, up = await _new(Upstream(ITEMS, rooms=[]))
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
    assert [t.fan_id for t in await _rows(aid)] == [None] * 3
    up = Upstream(ITEMS)
    with _linked(aid, up):
        soon = await privacy_revenue.run_one_tick(aid)
        assert up.reads("/chat/rooms") == 0 and [t.fan_id for t in await _rows(aid)] == [None] * 3, up.calls
        privacy_revenue._last_walk[aid] -= privacy_revenue.WALK_GAP_S
        res = await privacy_revenue.run_one_tick(aid)
        await privacy_revenue.run_one_tick(aid)
    assert soon.rows_inserted == res.rows_inserted == 0 and [t.fan_id for t in await _rows(aid)] == [FAN_ID] * 3
    assert up.reads("/chat/rooms?page=1&") == 1, up.calls


async def case_a_failed_room_walk_still_banks_with_a_null_fan():
    aid, up = await _new(Upstream(ITEMS, rooms_fail=True))
    with _linked(aid, up), _seen_log("privacy_revenue_room_walk_failed") as lines:
        res = await privacy_revenue.run_one_tick(aid)
    assert res.rows_inserted == 3 and [t.fan_id for t in await _rows(aid)] == [None] * 3, res
    assert up.reads("/chat/rooms") >= 1 and lines and lines[0][0] == logging.WARNING, lines


async def case_an_unattributed_reversal_updates_the_ledger_without_an_event():
    aid, first = await _new(Upstream([_TIP], rooms=[]))
    with _linked(aid, first):
        await privacy_revenue.run_one_tick(aid)
    assert [(t.fan_id, t.status) for t in await _rows(aid)] == [(None, "pending")]
    seq = events.ring_mark()[1]
    with _linked(aid, Upstream([dict(_TIP, situation="REVERSED")], rooms=[])):
        await privacy_revenue.run_one_tick(aid)
    assert [(t.fan_id, t.status) for t in await _rows(aid)] == [(None, "refunded")]
    assert events.ring_mark()[1] == seq


async def case_a_release_flips_pending_to_cleared_without_a_second_row_and_announces_it():
    aid, up = await _new()
    sent: list[dict] = []

    async def capture(account_id, fan_id, **kw):
        sent.append(dict(kw, fan_id=fan_id))

    with patch.object(events, "announce_transaction", capture):
        with _linked(aid, up):
            await privacy_revenue.run_one_tick(aid)
        with _linked(aid, Upstream([dict(r, released=True) for r in ITEMS])):
            res = await privacy_revenue.run_one_tick(aid)
            await privacy_revenue.run_one_tick(aid)
    assert [(e["reason"], e["status"], e["capped"]) for e in sent] == (
        [("insert", "pending", True)] * 3 + [("status_flip", "cleared", False)] * 3), sent
    assert all(e["fan_id"] == FAN_ID for e in sent), sent
    rows = await _rows(aid)
    assert res.rows_inserted == 0 and len(rows) == 3, (res, rows)
    assert [(t.status, t.cleared_at) for t in rows] == [
        ("cleared", datetime(2026, 12, 14, 3, 0)), ("cleared", datetime(2026, 12, 16, 3, 0)),
        ("cleared", datetime(2026, 12, 16, 3, 0))], [(t.status, t.cleared_at) for t in rows]
    assert await _spend(aid) == SPEND


async def case_a_sale_first_seen_released_banks_cleared():
    aid, up = await _new(Upstream([dict(ITEMS[1], released=True)]))
    with _linked(aid, up):
        await privacy_revenue.run_one_tick(aid)
    (t,) = await _rows(aid)
    assert (t.status, t.cleared_at, t.payout_pending_days) == ("cleared", datetime(2026, 12, 16, 3, 0), 14), t


async def case_an_ambiguous_or_unknown_buyer_name_leaves_fan_id_null():
    twin = {"recipient": {"id": 900000002, "name": "Fan Alpha", "profileName": "fanalpha2"}}
    for rooms in ([*FIXTURE["rooms"]["rooms"], twin], []):
        aid, up = await _new(Upstream(ITEMS, rooms=rooms))
        with _linked(aid, up):
            res = await privacy_revenue.run_one_tick(aid)
        assert res.rows_inserted == 3 and [t.fan_id for t in await _rows(aid)] == [None] * 3, rooms


async def case_no_session_is_reported_not_raised():
    aid, _ = await _new()

    def gone(_a):
        raise FileNotFoundError("no session")

    with patch.object(privacy_backend, "get_client", gone):
        res = await privacy_revenue.run_one_tick(aid)
    assert res == privacy_revenue.TickResult(rows_inserted=0, error="no_session"), res


async def case_a_transport_error_is_reraised_without_its_text():
    aid, up = await _new(Upstream(ITEMS, fail=RuntimeError("leak eyJhbGciOiJIUzI1NiJ9.secret")))
    with _linked(aid, up):
        try:
            await privacy_revenue.run_one_tick(aid)
        except privacy_backend.APIError as e:
            assert "leak" not in repr(e) and "eyJ" not in repr(e) and e.__cause__ is None \
                and e.__suppress_context__, repr(e)
        else:
            raise AssertionError("a transport error returned cleanly")


def case_shim_money_reads_return_validated_types():
    up = Upstream(ITEMS, code=978, symbol=["€"])
    client = _client("10000100", up)
    assert client.sales_currency("a", "b") == (None, None)
    assert _client("10000100", Upstream(ITEMS)).sales_currency("a", "b") == ("EUR", "€")
    assert client.room_buyers() == {"Fan Alpha": FAN_ID} and isinstance(FAN_ID, int)


async def case_a_feed_failure_raises_without_marking_the_scan():
    aid, up = await _new(Upstream(ITEMS, fail=True))
    with _linked(aid, up):
        try:
            await privacy_revenue.run_one_tick(aid)
        except privacy_backend.APIError as e:
            assert e.status_code == 500 and str(e) == "status=500", (e, e.status_code)
        else:
            raise AssertionError("a failed statement read returned cleanly")
    async with get_session() as s:
        assert await s.get(TransactionScanHistory, aid) is None


async def case_a_stale_401_on_a_refreshed_token_stays_superseded_after_sanitizing():
    client = _client("10000100", Upstream(ITEMS))

    def fail(replaced, owner):
        def read():
            e = privacy_backend.APIError("GET /x: HTTP 401", status_code=401)
            e.token_replaced = replaced
            if owner:
                e.of_client = client
            raise e
        return read

    for replaced, owner, want in ((True, True, None), (False, False, "session_expired")):
        try:
            await privacy_revenue._read("10000100", fail(replaced, owner))
        except privacy_backend.APIError as e:
            assert e.status_code == 401 and privacy_backend.session_dead_reason(e) == want, (replaced, owner, e)
        else:
            raise AssertionError("a 401 returned cleanly")


async def case_a_recent_scan_skips_the_upstream_read():
    aid, up = await _new()
    client = _client(aid, up)
    with patch.object(privacy_backend, "get_client", lambda a: client):
        await privacy_revenue.run_one_tick(aid)
        calls = len(up.calls)
        skipped = await privacy_revenue.run_one_tick(aid)
        async with get_session() as s:
            (await s.get(TransactionScanHistory, aid)).last_scan_at = datetime.utcnow() - timedelta(
                seconds=privacy_revenue.MIN_SCAN_S + 1)
        await privacy_revenue.run_one_tick(aid)
    assert calls and skipped == privacy_revenue.TickResult(rows_inserted=0), skipped
    assert up.reads(STATEMENT) == 2, up.calls


async def case_the_backend_tick_and_fast_poll_reach_this_lane():
    aid, up = await _new()
    with _linked(aid, up), patch.object(platforms, "for_account", lambda a: platforms.PRIVACY):
        tick = await transaction_ingest.run_one_tick(aid)
        fast = await purchase_poll.run_fast_tick(aid)
    assert tick["rows_inserted"] == 3 and tick["error"] is None, tick
    assert fast == {"rows_inserted": 0, "rows_patched": 0, "error": None}, fast
    assert len(await _rows(aid)) == 3


_harness.run()
