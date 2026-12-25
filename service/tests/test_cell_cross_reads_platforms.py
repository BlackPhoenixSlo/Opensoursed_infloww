from __future__ import annotations

import os

os.environ["XREAD_ACCOUNTS"] = ("fansly:900539700124344320,fanvue:0b9c7a5e-3f41-4d62-8a17-6c2f9e0d4b11,"
                                "privacy:4417702")

import _harness  # noqa: E402

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import _cell_cross_reads as x  # noqa: E402
from _cell_cross_reads import A, B, C, OWNER, _cell, _env, _get, _own_and_other  # noqa: E402
import platforms  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Transaction, UserAccount  # noqa: E402

FAN = 1001


def _seed() -> None:
    async def go():
        async with get_session() as s:
            s.add(UserAccount(user_id=OWNER, account_id=C))
            for aid, cents in ((A, 6000), (B, 8000), (C, 4000)):
                s.add(Transaction(account_id=aid, fan_id=FAN, kind="tip", amount_cents=cents, status="cleared",
                                  occurred_at=datetime.utcnow() - timedelta(days=2), currency="USD", source="ledger"))
    asyncio.run(go())


_seed()


def case_the_creators_are_on_three_platforms():
    assert [platforms.for_account(a).key for a in (A, B, C)] == ["fansly", "fanvue", "privacy"]


def case_every_cross_cell_read_answers_only_its_own_creators():
    for key in x.ROUTE_CASES:
        _own_and_other(key)


def case_the_drawer_counts_one_platform_only():
    with _env():
        for aid, cents in ((A, 6000), (B, 8000), (C, 4000)):
            body = _get(f"/admin/fans/{aid}/{FAN}/insights", OWNER)
            assert body["platform"] == platforms.for_account(aid).key, body
            assert body["spending_power"]["spend_30d_cents"] == cents, (aid, body)
            assert body["chargeback_risk"]["paid_cents"] == cents, (aid, body)


def case_the_cells_parts_add_up_to_the_same_platform():
    for aid, cents in ((A, 6000), (B, 8000), (C, 4000)):
        spend = paid = 0
        for sid in x.CELLS:
            with _cell(sid):
                part = _get(f"/admin/fan-insights/{FAN}?currency=USD&platform={platforms.for_account(aid).key}", OWNER)
            spend, paid = spend + part["spend_30d_cents"], paid + part["paid_cents"]
        assert (spend, paid) == (cents, cents), (aid, spend, paid)


_harness.run()
