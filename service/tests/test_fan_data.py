#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime  # noqa: E402

import fan_data  # noqa: E402 — module under test
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, FanProfile, Transaction  # noqa: E402



async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _seed_fan(aid: str, fan_id: int, *, name: str = "Bob", **facts) -> None:
    async with get_session() as s:
        if await s.get(Fan, (aid, fan_id)) is None:
            s.add(Fan(account_id=aid, fan_id=fan_id, of_display_name=name,
                      of_username=name.lower(), **facts))


async def _seed_profile(aid: str, fan_id: int, **cols) -> None:
    async with get_session() as s:
        s.add(FanProfile(account_id=aid, fan_id=fan_id, **cols))


async def _seed_txn(aid: str, fan_id: int | None, cents: int, *,
                    status: str = "cleared", kind: str = "tip", currency: str = "USD") -> None:
    async with get_session() as s:
        s.add(Transaction(
            account_id=aid, fan_id=fan_id, kind=kind, amount_cents=cents, currency=currency,
            status=status, occurred_at=datetime(2026, 6, 1, 12, 0, 0),
        ))



async def case_build_fan_data():
    aid, fan = "acc_fd_build", 5001
    await _seed_account(aid)
    await _seed_fan(aid, fan, name="Bob", occupation="Dev", hobbies="gaming, hiking",
                    relationship_status="single", fetishes="feet",
                    recent_events='["new job", "puppy"]',
                    notes="Recent: new job; puppy")
    await _seed_profile(
        aid, fan, nickname="Bobby", short_bio="likes cars", bullet_points="b1; b2",
        q1="Q1?", q2="Q2?", q3="Q3?", tease1="T1", tease2="T2", tease3="T3",
        message_count_at_gen=42, last_generated_at=datetime(2026, 6, 2, 8, 0, 0),
    )
    await _seed_txn(aid, fan, 1000)
    await _seed_txn(aid, fan, 2000)
    # Pending sales count in the total, like cleared ones; chargedback and fan-less rows do not.
    await _seed_txn(aid, fan, 9999, status="pending")
    await _seed_txn(aid, fan, 7777, status="chargedback")
    await _seed_txn(aid, None, 5000)

    rows = await fan_data.build_fan_data(aid)
    assert len(rows) == 1, rows
    r = rows[0]
    assert r["account_id"] == aid, r
    assert r["fan_name"] == "Bob", r
    assert r["fan_id"] == fan and r["chat_id"] == fan, r
    assert r["nickname"] == "Bobby", r
    assert r["short_bio"] == "likes cars", r
    assert r["bullet_points"] == (
        "Recent: new job; puppy\nIntr: gaming, hiking\nJob: Dev\n"
        "Rel: single\nKinks: feet\nlikes cars"
    ), r["bullet_points"]
    assert (r["q1"], r["tease1"]) == ("Q1?", "T1"), r
    assert r["total_spend"] == 129.99, r
    assert r["message_count"] == 42, r
    assert r["last_updated"] == "2026-06-02T08:00:00", r
    assert r["note_on_of"] == "added", r


async def case_a_fan_who_paid_in_two_currencies_has_no_total():
    aid = "acc_fd_mixed"
    await _seed_account(aid)
    for fid in (8001, 8002):
        await _seed_fan(aid, fid, name=f"F{fid}")
        await _seed_profile(aid, fid, nickname=f"N{fid}")
    await _seed_txn(aid, 8001, 1000)
    await _seed_txn(aid, 8001, 2000, currency="EUR")
    await _seed_txn(aid, 8002, 3000, currency="EUR")
    rows = {r["fan_id"]: r["total_spend"] for r in await fan_data.build_fan_data(aid)}
    assert rows == {8001: None, 8002: 30.0}, rows


async def case_limit_caps_profiles():
    aid = "acc_fd_limit"
    await _seed_account(aid)
    for fid in (7001, 7002, 7003):
        await _seed_fan(aid, fid, name=f"F{fid}")
        await _seed_profile(aid, fid, nickname=f"N{fid}")
    rows = await fan_data.build_fan_data(aid, 2)
    assert [r["fan_id"] for r in rows] == [7001, 7002], rows



def case_build_rows_fallbacks():
    pa = FanProfile(account_id="a", fan_id=1, nickname="NickA",
                    short_bio="A bio", q1="qa", bullet_points="legacy A",
                    message_count_at_gen=7,
                    last_generated_at=datetime(2026, 1, 2, 3, 4, 5))
    fa = Fan(account_id="a", fan_id=1, of_display_name="DisplayA",
             of_username="usera", occupation="Dev", hobbies="gym", notes="on OF")
    pb = FanProfile(account_id="a", fan_id=2, nickname=None, short_bio="B's bio",
                    original_name="OrigB", message_count_at_gen=0)
    pc = FanProfile(account_id="a", fan_id=3, nickname=None,
                    message_count_at_gen=0)

    rows = fan_data._build_rows([pa, pb, pc], {1: fa}, {1: 250, 2: 0})
    assert rows[0].fan_name == "DisplayA", rows[0].fan_name
    assert rows[0].nickname == "NickA", rows[0].nickname
    assert rows[0].last_updated == "2026-01-02T03:04:05", rows[0].last_updated
    assert rows[0].bullet_points == "Intr: gym\nJob: Dev\nA bio", rows[0].bullet_points
    assert rows[0].note_on_of == "added", rows[0].note_on_of
    assert rows[1].fan_name == "OrigB", rows[1].fan_name
    assert rows[1].bullet_points == "B's bio", rows[1].bullet_points
    assert rows[2].note_on_of == "not added", rows[2].note_on_of
    assert rows[2].fan_name == "3", rows[2].fan_name

    assert [r.total_spend_cents for r in rows] == [250, 0, 0], rows
    assert fan_data._HEADER == [
        "fan_name", "fan_id", "chat_id", "nickname", "short_bio", "bullet_points",
        "Q1", "Q2", "Q3", "Tease1", "Tease2", "Tease3",
        "total_spend", "message_count", "last_updated", "note_on_of",
    ], fan_data._HEADER


async def case_pagination_orders_by_spend_and_scopes_spend_query():
    import stats_fans

    aid = "acc_fd_page"
    await _seed_account(aid)
    for fid, cents in ((9001, 100), (9002, 5000), (9003, 300), (9004, 9000)):
        await _seed_fan(aid, fid, name=f"F{fid}", lifetime_spend_cents=cents)
        await _seed_profile(aid, fid, nickname=f"N{fid}")
        await _seed_txn(aid, fid, cents)
    await _seed_txn(aid, 9099, 7700)

    p1 = await fan_data.build_fan_data(aid, limit=2, offset=0)
    p2 = await fan_data.build_fan_data(aid, limit=2, offset=2)
    assert [r["fan_id"] for r in p1] == [9004, 9002], p1
    assert [r["fan_id"] for r in p2] == [9003, 9001], p2

    scoped = await fan_data._load_spend(aid, [9004])
    assert scoped == {9004: 9000}, scoped

    orig = stats_fans.report_scope_ids
    async def _scope(account_id=None):
        return ([aid], None)
    stats_fans.report_scope_ids = _scope
    try:
        r1 = await stats_fans.per_fan_data(account_id=aid, limit=2, offset=0, q="")
        r2 = await stats_fans.per_fan_data(account_id=aid, limit=2, offset=2, q="")
    finally:
        stats_fans.report_scope_ids = orig
    assert r1["has_more"] is True and [r["fan_id"] for r in r1["rows"]] == [9004, 9002], r1
    assert r2["has_more"] is False and [r["fan_id"] for r in r2["rows"]] == [9003, 9001], r2


async def case_search_q_finds_fan_past_first_page():
    import stats_fans

    aid = "acc_fd_search"
    await _seed_account(aid)
    await _seed_fan(aid, 9101, name="Whale", lifetime_spend_cents=9000)
    await _seed_profile(aid, 9101, nickname="BigW", short_bio="top spender")
    await _seed_fan(aid, 9102, name="Zelda", lifetime_spend_cents=100)
    await _seed_profile(aid, 9102, nickname="Zee", short_bio="loves hiking", q1="mountain trip?")

    orig = stats_fans.report_scope_ids
    async def _scope(account_id=None):
        return ([aid], None)
    stats_fans.report_scope_ids = _scope
    try:
        by_name = await stats_fans.per_fan_data(account_id=aid, limit=1, offset=0, q="zelda")
        by_bio = await stats_fans.per_fan_data(account_id=aid, limit=1, offset=0, q="hiking")
        by_id = await stats_fans.per_fan_data(account_id=aid, limit=1, offset=0, q="9102")
    finally:
        stats_fans.report_scope_ids = orig
    assert [r["fan_id"] for r in by_name["rows"]] == [9102] and by_name["has_more"] is False, by_name
    assert [r["fan_id"] for r in by_bio["rows"]] == [9102], by_bio
    assert [r["fan_id"] for r in by_id["rows"]] == [9102], by_id


async def _per_fan(ids, **kw):
    import stats_fans
    orig = stats_fans.report_scope_ids
    async def _scope(account_id=None):
        return (list(ids), None)
    stats_fans.report_scope_ids = _scope
    try:
        return await stats_fans.per_fan_data(**{"account_id": None, "q": "", **kw})
    finally:
        stats_fans.report_scope_ids = orig


async def case_pages_follow_lifetime_order_not_ledger_spend():
    a, b = "acc_fd_ord_a", "acc_fd_ord_b"
    for aid, fid, lifetime, ledger in ((a, 9201, 100, 50), (b, 9202, 90, 40), (a, 9203, 10, 1000), (b, 9204, 5, 2000)):
        await _seed_account(aid)
        await _seed_fan(aid, fid, name=f"F{fid}", lifetime_spend_cents=lifetime)
        await _seed_profile(aid, fid, nickname=f"N{fid}")
        await _seed_txn(aid, fid, ledger)
    pages = [await _per_fan([a, b], limit=1, offset=o) for o in range(4)]
    assert [r["fan_id"] for p in pages for r in p["rows"]] == [9201, 9202, 9203, 9204], pages
    assert [p["has_more"] for p in pages] == [True, True, True, False], pages
    assert all("_rank" not in r for p in pages for r in p["rows"]), pages

    one = await _per_fan([a], limit=2, offset=0)
    assert [r["fan_id"] for r in one["rows"]] == [9201, 9203] and one["has_more"] is False, one


_harness.run(
    case_build_fan_data,
    case_a_fan_who_paid_in_two_currencies_has_no_total,
    case_limit_caps_profiles,
    case_build_rows_fallbacks,
    case_pagination_orders_by_spend_and_scopes_spend_query,
    case_search_q_finds_fan_past_first_page,
    case_pages_follow_lifetime_order_not_ledger_spend,
)
