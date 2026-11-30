#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import platforms  # noqa: E402
import stats_window  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message, Transaction, UserAccount  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER = fx.login_owner("agency_a_owner")
LIVE, DEAD, OFF, GONE = "7700001", "7700002", "7700003", "7700004"
CENTS = {LIVE: 1_000, DEAD: 2_000, OFF: 4_000, GONE: 8_000}
WINDOW = {"from": "2026-10-01", "to": "2026-10-31"}
FAN = 880001


def _seed() -> None:
    for aid in (LIVE, DEAD, OFF):
        account_registry.save_meta(aid, {"id": aid})
        (account_registry.ACCOUNTS_DIR / aid / platforms.SESSION_FILES[0]).write_text("{}")

    async def go():
        async with get_session() as s:
            for aid in CENTS:
                s.add(Account(id=aid, nickname=f"n{aid}"))
        async with get_session() as s:
            for i, (aid, cents) in enumerate(CENTS.items()):
                s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=aid))
                at = datetime(2026, 10, 10, 12, i)
                s.add(Fan(account_id=aid, fan_id=FAN, of_username=f"fan{aid}", customs_owed_at=at))
                s.add(Transaction(account_id=aid, fan_id=FAN, kind="tip", amount_cents=cents, status="cleared",
                                  occurred_at=at, currency="USD", source="ledger"))
                s.add(Message(account_id=aid, fan_id=FAN, message_id=9_100_000 + i, direction="out", body="x",
                              price_cents=cents, is_paid=True, created_at=at, ingested_at=at))
    asyncio.run(go())
    asyncio.run(account_health.mark_session_dead(DEAD, "test"))
    asyncio.run(account_health.deactivate(OFF))


_seed()


def _get(path: str, **params) -> dict:
    r = OWNER.get(path, params={**WINDOW, **params})
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    return r.json()


def _revenue(**p) -> int:
    return sum(r["total_cents"] for r in _get("/admin/stats/revenue", group_by="kind", **p)["rows"])


def _per_model(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/stats/per-model", **p)["per_model"]}


def _sales_records(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/stats/sales-records", **p)["rows"]}


def _per_employee() -> int:
    return sum(e["revenue_cents"] for e in _get("/admin/stats/per-employee")["employees"])


def _paid_messages(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/paid-messages", collapse_mass="false", **p)["rows"]}


def _tips(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/tips-list", **p)["rows"]}


def _top_tippers(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/top-tippers", **p)["rows"]}


def _fan_report(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/stats/fan-report", **p)["top_fans"]}


def _customs(**p) -> set[str]:
    r = OWNER.get("/admin/customs", params=p)
    assert r.status_code == 200, r.text[:300]
    return {c["account_id"] for c in r.json()["customs"]}


def _needing_attribution(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/ingest/transactions/sales-needing-attribution", **p)["rows"]}


def _coverage(**p) -> set[str]:
    return {r["account_id"] for r in _get("/admin/stats/attribution-coverage", **p)["per_account"]}


def case_dead_deactivated_and_removed_creators_leave_every_report():
    assert _revenue() == CENTS[LIVE], _revenue()
    assert _per_model() == {LIVE}, _per_model()
    assert _sales_records() == {LIVE}, _sales_records()
    assert _per_employee() == CENTS[LIVE], _per_employee()
    assert _paid_messages() == {LIVE}, _paid_messages()
    assert _tips() == {LIVE}, _tips()
    assert _top_tippers() == {LIVE}, _top_tippers()
    assert _fan_report() == {LIVE}, _fan_report()
    assert _customs() == {LIVE}, _customs()
    assert _needing_attribution() == {LIVE}, _needing_attribution()
    assert _coverage() == {LIVE}, _coverage()


def case_a_hidden_creator_asked_for_by_name_is_empty_not_everything():
    for aid in (DEAD, OFF, GONE):
        assert _revenue(account_id=aid) == 0, aid
        assert _per_model(account_id=aid) == set(), aid
        assert _sales_records(account_id=aid) == set(), aid
        assert _paid_messages(account_id=aid) == set(), aid
        assert _tips(account_id=aid) == set(), aid
        assert _top_tippers(account_id=aid) == set(), aid
        assert _fan_report(account_id=aid) == set(), aid
        assert _customs(account_id=aid) == set(), aid
        assert _needing_attribution(account_id=aid) == set(), aid
        assert _coverage(account_id=aid) == set(), aid
    assert _revenue(account_id=f"{LIVE},{DEAD}") == CENTS[LIVE]


def case_a_reconnected_creator_comes_back():
    asyncio.run(account_health.clear_session_dead(DEAD))
    try:
        assert _revenue() == CENTS[LIVE] + CENTS[DEAD], _revenue()
        assert _per_model() == {LIVE, DEAD}, _per_model()
        assert _sales_records() == {LIVE, DEAD}, _sales_records()
        assert _per_employee() == CENTS[LIVE] + CENTS[DEAD], _per_employee()
        assert _paid_messages() == {LIVE, DEAD}, _paid_messages()
        assert _tips() == {LIVE, DEAD}, _tips()
    finally:
        asyncio.run(account_health.mark_session_dead(DEAD, "test"))


async def case_scope_ids_unscoped_is_the_live_list_and_a_foreign_id_is_still_403():
    assert await stats_window.report_scope_ids(None) == ([LIVE], None)
    assert await stats_window.report_scope_ids(DEAD) == ([], DEAD)
    real = auth._actor_account_ids
    auth._actor_account_ids = lambda: frozenset({LIVE})  # type: ignore[assignment]
    try:
        assert await stats_window.report_scope_ids(None) == ([LIVE], None)
        try:
            await stats_window.report_scope_ids(OFF)
        except HTTPException as e:
            assert e.status_code == 403, e
        else:
            raise AssertionError("a foreign Creator passed the clamp")
    finally:
        auth._actor_account_ids = real


_harness.run()
