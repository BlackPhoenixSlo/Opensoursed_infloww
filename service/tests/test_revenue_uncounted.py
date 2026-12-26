#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import contextlib  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import fansly_backend  # noqa: E402
import privacy_backend  # noqa: E402
import privacy_revenue  # noqa: E402
import read_cache  # noqa: E402
import revenue_tick  # noqa: E402
import stats  # noqa: E402
import stats_per_model  # noqa: E402
import transaction_ingest  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Transaction, TransactionScanHistory  # noqa: E402
from fansly_shim import FanslyShimClient  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="revenue_uncounted_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

NOW = datetime.utcnow()


def _charged(ago: timedelta) -> str:
    return (NOW - ago - privacy_revenue.BRT_BEHIND_UTC).isoformat(timespec="seconds")


EUR_ROWS = [{**row, "chargeDate": _charged(timedelta(hours=1 + i))} for i, row in enumerate(json.loads(
    (Path(__file__).resolve().parents[2] / "privacy" / "fixtures" / "creator_sales.json").read_text()
)["statement"]["items"])]
EUR_CENTS = 270 + 80 + 261
WINDOW = {"from_": f"{NOW - timedelta(days=40):%Y-%m-%d}", "to": f"{NOW + timedelta(days=1):%Y-%m-%d}"}
NOT_READ_YET = {"state": "not_read_yet", "as_of": None, "events": None, "reasons": {}}
_ids = iter(range(900000000000001001, 900000000000001999))


async def _creator(platform: str) -> str:
    aid = str(next(_ids))
    account_registry.save_meta(aid, {"id": aid, "nickname": aid, "platform": platform})
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
    return aid


def _row(nid: int, code: int, meta: dict | None = None) -> dict:
    return {"id": str(nid), "type": code, "correlationId": f"g{nid}", "correlationGroupId": "900604711209099264",
            "createdAt": int(time.time()) - 3600, "metadata": json.dumps(meta) if meta is not None else None}


FANSLY_PAGE = [_row(1, 2007, {"accountMediaPrice": 3000}), _row(2, 7001), _row(3, 7001), _row(4, 15006),
               _row(5, 15016, {"subscriptionStreak": 0}), _row(6, 3003)]


class _Feed(FanslyShimClient):
    def __init__(self, aid: str, rows: list):
        self.rows = rows
        self.session = type("_S", (), {"account_id": aid})()

    def _request(self, method, path, **_kw):
        assert (method, path) == ("GET", "/notifications"), (method, path)
        return {"notifications": self.rows}


class _Statement:
    def __init__(self, rows: list, currency: tuple[str, str]):
        self.rows, self.currency = rows, currency

    def sales_statement(self, page, size, start, end):
        rows = [r for r in self.rows if r["chargeDate"] is None or start <= r["chargeDate"] <= end]
        return {"items": rows[page * size:(page + 1) * size], "total": len(rows)}

    def sales_currency(self, _start, _end):
        return self.currency

    def room_buyers(self):
        return {}


async def _fansly_tick(aid: str, rows: list) -> dict:
    with patch.object(fansly_backend, "get_client", lambda _aid: _Feed(aid, rows)):
        return await transaction_ingest.run_one_tick(aid)


async def _privacy_tick(aid: str, rows: list, currency: tuple[str, str] = ("EUR", "€")) -> dict:
    with patch.object(privacy_backend, "get_client", lambda _aid: _Statement(rows, currency)), \
            patch.object(privacy_revenue, "MIN_SCAN_S", 0):
        return await transaction_ingest.run_one_tick(aid)


def _reais(n: int, days_ago: int = 0, **changes) -> list[dict]:
    return [{**EUR_ROWS[0], "currencySymbol": "R$", "saleValue": 10 + i,
             "chargeDate": _charged(timedelta(days=days_ago, hours=1)), **changes} for i in range(n)]


def _restart() -> None:
    revenue_tick._uncounted.clear()
    privacy_revenue._held.clear()


async def _revenue(account_id: str | None, status: str = "tracked") -> dict:
    return await stats.revenue(account_id=account_id, group_by="day", include_net=False, by_kind=False,
                               status=status, **WINDOW)


async def _per_model(account_id: str | None = None) -> dict[str, dict]:
    out = await stats_per_model.per_model(account_id=account_id, engagement=False, cards=False, refresh=False, **WINDOW)
    return {r["account_id"]: r for r in out["per_model"]}


async def _entry(aid: str) -> dict | None:
    by_row = (await _per_model(aid))[aid].get("uncounted")
    by_map = (await _revenue(aid)).get("uncounted", {}).get(aid)
    assert by_row == by_map, (by_row, by_map)
    return by_row


def _total(body: dict) -> int:
    return sum(r["total_cents"] for r in body["rows"])


@contextlib.contextmanager
def _signed_in(*account_ids: str):
    token = auth._request_user.set(auth.AuthedUser("u1", "chatter", frozenset(account_ids), False))
    try:
        yield
    finally:
        auth._request_user.reset(token)


async def case_fansly_sales_without_a_known_amount_are_reported_not_added():
    aid = await _creator("fansly")
    assert (await _fansly_tick(aid, FANSLY_PAGE))["rows_inserted"] == 1
    entry = await _entry(aid)
    assert entry["state"] == "read" and entry["events"] == 3, entry
    assert entry["reasons"] == {"unknown_amount": 3}, entry
    assert _total(await _revenue(aid)) == 300
    assert (await _per_model(aid))[aid]["total_revenue_cents"] == 300


async def case_fansly_reasons_tell_unpriced_from_unreadable_count_unknown_types_and_skip_free_rows():
    aid = await _creator("fansly")
    no_buyer = {**_row(11, 2007, {"accountMediaPrice": 3000}), "correlationGroupId": None}
    await _fansly_tick(aid, [no_buyer, _row(12, 2007), _row(13, 2007, {"accountMediaPrice": 0}), _row(14, 45012),
                             _row(15, 32007), _row(16, 2008), {"type": "junk"}])
    entry = await _entry(aid)
    assert entry["reasons"] == {"unreadable": 2, "unknown_amount": 4} and entry["events"] == 6, entry


async def case_a_free_trial_alone_is_a_read_with_zero_events():
    aid = await _creator("fansly")
    await _fansly_tick(aid, [_row(21, 15016, {"subscriptionStreak": 0})])
    entry = await _entry(aid)
    assert (entry["state"], entry["events"], entry["reasons"]) == ("read", 0, {}), entry


async def case_privacy_reais_rows_bank_nothing_and_are_reported():
    aid = await _creator("privacy")
    res = await _privacy_tick(aid, _reais(4), ("BRL", "R$"))
    assert res["rows_inserted"] == 0 and res["error"] is None, res
    entry = await _entry(aid)
    assert entry["reasons"] == {"unproven_currency": 4} and entry["events"] == 4, entry
    assert _total(await _revenue(aid)) == 0


async def case_privacy_euro_rows_still_bank_with_pending_counted():
    aid = await _creator("privacy")
    assert not any(r["released"] for r in EUR_ROWS)
    assert (await _privacy_tick(aid, [*EUR_ROWS, *_reais(2)]))["rows_inserted"] == 3
    entry = await _entry(aid)
    assert entry["reasons"] == {"unproven_currency": 2}, entry
    assert _total(await _revenue(aid)) == EUR_CENTS


async def case_privacy_reversed_rows_are_not_uncounted_sales():
    aid = await _creator("privacy")
    rows = [*_reais(1), *_reais(1, situation="REVERSED"), *_reais(1, situation="TO_REFUND"),
            *_reais(1, isChargeBack=True), *_reais(1, situation="REVERSED", type="Novo"), *_reais(1, type="Novo")]
    await _privacy_tick(aid, rows, ("BRL", "R$"))
    entry = await _entry(aid)
    assert entry["reasons"] == {"unproven_currency": 1, "unreadable": 1}, entry


async def case_privacy_old_rows_stay_counted_on_a_short_read_and_after_a_restart():
    aid = await _creator("privacy")
    rows = [*_reais(1, days_ago=10), *_reais(1), *_reais(1, chargeDate=None)]
    for step in ("full", "short", "short again", "restart", "short after restart"):
        if step == "restart":
            _restart()
        await _privacy_tick(aid, rows, ("BRL", "R$"))
        entry = await _entry(aid)
        assert entry["reasons"] == {"unproven_currency": 3}, (step, entry)


async def case_privacy_undated_rows_first_seen_on_a_short_read_are_counted_once():
    aid = await _creator("privacy")
    await _privacy_tick(aid, _reais(1, days_ago=10), ("BRL", "R$"))
    for undated, events in ((0, 1), (1, 2), (1, 2), (3, 4), (0, 4)):
        await _privacy_tick(aid, _reais(undated, chargeDate=None), ("BRL", "R$"))
        entry = await _entry(aid)
        assert entry["events"] == events, (undated, entry)


async def case_privacy_a_refund_leaves_the_count_when_its_day_is_read_again():
    aid = await _creator("privacy")
    await _privacy_tick(aid, [*_reais(1, days_ago=10), *_reais(1)], ("BRL", "R$"))
    assert (await _entry(aid))["events"] == 2
    refunded = [*_reais(1, days_ago=10, situation="REVERSED"), *_reais(1, situation="REVERSED")]
    await _privacy_tick(aid, refunded, ("BRL", "R$"))
    assert (await _entry(aid))["events"] == 1
    async with get_session() as s:
        (await s.get(TransactionScanHistory, aid)).last_full_at = datetime.utcnow() - timedelta(days=1)
    await _privacy_tick(aid, refunded, ("BRL", "R$"))
    assert (await _entry(aid))["events"] == 0


async def case_a_second_currency_on_one_creator_is_reported():
    aid = await _creator("privacy")
    async with get_session() as s:
        s.add(Transaction(account_id=aid, kind="tip", amount_cents=500, currency="USD", status="cleared",
                          source="ledger", occurred_at=datetime(2026, 12, 1)))
    refunded = {**EUR_ROWS[1], "situation": "REVERSED"}
    assert (await _privacy_tick(aid, [EUR_ROWS[0], refunded]))["rows_inserted"] == 0
    entry = await _entry(aid)
    assert entry["reasons"] == {"unproven_currency": 1}, entry
    old = {**EUR_ROWS[2], "chargeDate": _charged(timedelta(days=10))}
    _restart()
    for _ in range(2):
        await _privacy_tick(aid, [EUR_ROWS[0], refunded, old])
        assert (await _entry(aid))["reasons"] == {"unproven_currency": 2}


async def case_before_the_first_tick_and_after_a_restart_nothing_is_read_yet():
    fansly, privacy = await _creator("fansly"), await _creator("privacy")
    assert [await _entry(a) for a in (fansly, privacy)] == [NOT_READ_YET, NOT_READ_YET]
    await _fansly_tick(fansly, FANSLY_PAGE)
    await _privacy_tick(privacy, _reais(1), ("BRL", "R$"))
    assert [(await _entry(a))["events"] for a in (fansly, privacy)] == [3, 1]
    _restart()
    assert [await _entry(a) for a in (fansly, privacy)] == [NOT_READ_YET, NOT_READ_YET]


async def case_every_good_tick_moves_the_time_and_a_failed_one_does_not():
    fansly, privacy = await _creator("fansly"), await _creator("privacy")
    ticks = {fansly: lambda rows: _fansly_tick(fansly, rows),
             privacy: lambda rows: _privacy_tick(privacy, rows, ("BRL", "R$"))}
    for aid, page in ((fansly, FANSLY_PAGE), (privacy, _reais(2))):
        await ticks[aid](page)
        first = await _entry(aid)
        await ticks[aid](page)
        second = await _entry(aid)
        assert second["as_of"] > first["as_of"] and second["as_of"].endswith("Z"), (first, second)
        assert {**second, "as_of": None} == {**first, "as_of": None}, (first, second)
        try:
            await ticks[aid](None)
        except Exception:
            pass
        else:
            raise AssertionError("a broken feed did not fail the tick")
        assert await _entry(aid) == second
        await ticks[aid]([])
        empty = await _entry(aid)
        assert empty["as_of"] > second["as_of"] and (empty["state"], empty["events"]) == ("read", 0), empty


async def case_a_mixed_report_carries_entries_only_where_the_platform_reports_them():
    fansly, privacy, of = await _creator("fansly"), await _creator("privacy"), await _creator("onlyfans")
    fanvue = await _creator("fanvue")
    every = ",".join((fansly, privacy, of, fanvue))
    bare = await _revenue(every)
    bare_rows = await _per_model(every)
    with patch.object(revenue_tick, "uncounted_sales", lambda *_a: None):
        old, old_rows = await _revenue(every), await _per_model(every)
    assert "uncounted" not in old and {**old, "uncounted": bare["uncounted"]} == bare, (old, bare)
    assert old_rows == {a: {k: v for k, v in r.items() if k != "uncounted"} for a, r in bare_rows.items()}

    await _fansly_tick(fansly, FANSLY_PAGE[1:])
    await _privacy_tick(privacy, _reais(2), ("BRL", "R$"))
    body, rows = await _revenue(every), await _per_model(every)
    assert {a: e["events"] for a, e in body["uncounted"].items()} == {fansly: 3, privacy: 2}, body
    assert {a: r["uncounted"]["events"] for a, r in rows.items() if "uncounted" in r} == {fansly: 3, privacy: 2}
    assert "uncounted" not in await _revenue(of)
    agency = (await _revenue(None))["uncounted"]
    assert {a: agency[a]["events"] for a in (fansly, privacy)} == {fansly: 3, privacy: 2}, agency
    assert of not in agency and fanvue not in agency, agency


async def case_counts_cover_only_the_asked_range():
    fansly, privacy = await _creator("fansly"), await _creator("privacy")
    await _fansly_tick(fansly, [{**_row(31, 7001), "createdAt": int(time.time()) - 10 * 86400}, _row(32, 7001)])
    await _privacy_tick(privacy, [*_reais(1, days_ago=10), *_reais(2), *_reais(1, chargeDate=None)], ("BRL", "R$"))
    every = f"{fansly},{privacy}"
    old = {"from_": f"{NOW - timedelta(days=12):%Y-%m-%d}", "to": f"{NOW - timedelta(days=8):%Y-%m-%d}"}
    for window, want in ((WINDOW, {fansly: 2, privacy: 4}), ({"from_": f"{NOW - timedelta(days=1):%Y-%m-%d}", "to": f"{NOW:%Y-%m-%d}"},
                         {fansly: 1, privacy: 3}), (old, {fansly: 1, privacy: 1})):
        body = await stats.revenue(account_id=every, group_by="day", include_net=False, by_kind=False,
                                   status="tracked", **window)
        rows = await stats_per_model.per_model(account_id=every, engagement=False, cards=False, refresh=False, **window)
        assert {a: e["events"] for a, e in body["uncounted"].items()} == want, (window, body["uncounted"])
        assert {r["account_id"]: r["uncounted"]["events"] for r in rows["per_model"]} == want, (window, rows)


async def case_a_cached_answer_still_shows_the_newest_count():
    aid = await _creator("fansly")
    read_cache.invalidate_all()
    await _fansly_tick(aid, FANSLY_PAGE[1:3])
    assert (await _entry(aid))["events"] == 2
    await _fansly_tick(aid, FANSLY_PAGE[1:4])

    async def recomputed(**_kw):
        raise AssertionError("the revenue read was not cached")

    def repivoted(**_kw):
        raise AssertionError("the per-model read was not cached")

    with patch.object(stats, "_revenue_uncached", recomputed), patch.object(stats_per_model, "pivot_models", repivoted):
        assert (await _entry(aid))["events"] == 3


async def case_a_chatter_gets_no_entry_for_a_creator_out_of_reach():
    mine, other = await _creator("fansly"), await _creator("fansly")
    for aid in (mine, other):
        await _fansly_tick(aid, FANSLY_PAGE[1:])
    with _signed_in(mine):
        assert set(await _per_model()) == {mine}
        assert set((await _revenue(mine))["uncounted"]) == {mine}
        for read in (_revenue, _per_model):
            for asked in (other, f"{mine},{other}"):
                try:
                    got = await read(asked)
                except HTTPException as e:
                    assert e.status_code == 403, e
                else:
                    raise AssertionError(f"{asked} answered {got}")


_harness.run()
