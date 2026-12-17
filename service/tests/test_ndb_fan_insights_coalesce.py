#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import auth  # noqa: E402
import fan_insights_api  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Transaction  # noqa: E402

A1, A2 = "ndb_coal_a", "ndb_coal_b"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add_all([Account(id=A1, nickname="Coal A"), Account(id=A2, nickname="Coal B")])
            for i in range(1, 25):
                s.add(Transaction(
                    account_id=A1 if i % 2 else A2,
                    fan_id=70000 + i,
                    kind="ppv_message",
                    amount_cents=1000 + i * 100,
                    currency="USD",
                    status="cleared",
                    occurred_at=now - timedelta(days=1),
                ))
            await s.commit()

    asyncio.run(go())


_seed()


def case_concurrent_cold_spend_hist_coalesces_to_one_query():
    fan_insights_api.reset_spend_cache()
    hist_sql: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        norm = " ".join(stmt.split())
        if "FROM transactions" in norm and "GROUP BY transactions.fan_id" in norm:
            hist_sql.append(norm)

    orig_tx_version = fan_insights_api._tx_version
    arrived = 0
    gate = asyncio.Event()

    async def _synced_tx_version(s):
        nonlocal arrived
        res = await orig_tx_version(s)
        arrived += 1
        if arrived >= 4:
            gate.set()
        await gate.wait()
        return res

    async def _go():
        tok = auth._request_user.set(auth.AuthedUser("u-coal", "coal", frozenset({A1, A2})))
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        fan_insights_api._tx_version = _synced_tx_version
        try:
            results = await asyncio.gather(
                fan_insights_api.fan_insights(A1, 70001),
                fan_insights_api.fan_insights(A1, 70003),
                fan_insights_api.fan_insights(A2, 70002),
                fan_insights_api.fan_insights(A2, 70004),
            )
            return results
        finally:
            fan_insights_api._tx_version = orig_tx_version
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
            auth._request_user.reset(tok)

    results = asyncio.run(_go())
    assert all(r["spending_power"]["population"] == 24 for r in results), results
    assert len(hist_sql) == 1, f"expected 1 coalesced spend-hist GROUP BY, got {len(hist_sql)}"


_harness.run(case_concurrent_cold_spend_hist_coalesces_to_one_query)
