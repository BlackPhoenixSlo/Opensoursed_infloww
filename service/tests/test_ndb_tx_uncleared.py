#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import event  # noqa: E402

import fan_insights_api  # noqa: E402
import stats_per_model as spm  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Transaction  # noqa: E402

A, B = "ndb_unclr_a", "ndb_unclr_b"
T0 = datetime(2026, 12, 1, 12, 0, 0)


async def case_only_uncleared_money_is_read():
    async with get_session() as s:
        s.add_all([Account(id=A), Account(id=B)])
        await s.flush()
        s.add_all([Transaction(account_id=a, fan_id=i % 9, kind="tip", status="cleared", amount_cents=500,
                               occurred_at=T0 + timedelta(minutes=i)) for a in (A, B) for i in range(400)])
        s.add_all([Transaction(account_id=A, fan_id=1, kind="tip", status="pending", amount_cents=500,
                               payout_pending_days=7, occurred_at=T0),
                   Transaction(account_id=A, fan_id=1, kind="tip", status="pending", amount_cents=500,
                               occurred_at=T0 + timedelta(days=2)),
                   Transaction(account_id=B, fan_id=1, kind="tip", status="refunded", amount_cents=500,
                               occurred_at=T0)])

    seen: list[tuple] = []

    def before(_conn, _cursor, statement, params, *_):
        if "status != 'cleared'" in statement:
            seen.append((statement, params))

    async def scope(_aid):
        return [A, B], None

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        async with get_session() as s:
            assert (await fan_insights_api._tx_version(s))[1] == 1
        with patch.object(spm, "report_scope_ids", scope):
            body = await spm.per_model(from_="2026-11-20", to="2026-12-20", account_id=None, engagement=False)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)
    clears = {r["account_id"]: r["pending_clears_by"] for r in body["per_model"]}
    assert clears == {A: "2026-12-08", B: None}, clears

    assert len(seen) == 2, [q for q, _ in seen]
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        for q, params in seen:
            plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q, params)]
            assert any("COVERING INDEX ix_tx_uncleared (status=?" in p for p in plan), (q, plan)
        names = {r[1] for r in con.execute("PRAGMA index_list(transactions)")}
    finally:
        con.close()
    assert "ix_tx_uncleared" in names and "ix_tx_status_occurred" not in names, names


if __name__ == "__main__":
    _harness.run()
