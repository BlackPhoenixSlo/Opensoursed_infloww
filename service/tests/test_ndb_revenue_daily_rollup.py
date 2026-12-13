from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import event

_ROOT = Path(__file__).resolve().parents[2]
_SERVICE = _ROOT / "service"
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_SERVICE))

_TMP = tempfile.TemporaryDirectory()
_DB = Path(_TMP.name) / "ndb_rev_daily.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Transaction  # noqa: E402
import stats  # noqa: E402
import tx_rollup  # noqa: E402


def _explain(sql: str, params) -> list[str]:
    con = sqlite3.connect(_DB)
    try:
        return [r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        con.close()


async def _run() -> None:
    await init_db()
    aid = "acct_ndb_rev"
    async with get_session() as s:
        s.add(Account(id=aid, nickname="NDB Rev"))
        s.add_all([
            Transaction(
                account_id=aid, fan_id=1, kind="ppv_message", amount_cents=1000, net_cents=800,
                currency="USD", occurred_at=datetime(2026, 11, 13, 0, 15, 0),
                status="cleared", source="ledger",
            ),
            Transaction(
                account_id=aid, fan_id=2, kind="tip", amount_cents=2500, net_cents=2000,
                currency="USD", occurred_at=datetime(2026, 11, 13, 23, 30, 0),
                status="cleared", source="ledger",
            ),
            Transaction(
                account_id=aid, fan_id=3, kind="tip", amount_cents=1500, net_cents=1200,
                currency="USD", occurred_at=datetime(2026, 11, 14, 12, 0, 0),
                status="pending", source="ledger",
            ),
            Transaction(
                account_id=aid, fan_id=4, kind="ppv_message", amount_cents=500, net_cents=400,
                currency="USD", occurred_at=datetime(2026, 11, 15, 23, 59, 0),
                status="cleared", source="ledger",
            ),
        ])

    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cursor, stmt, params, _ctx, _em):
        if "tx_daily" in stmt or "tx_hourly" in stmt or "FROM transactions" in stmt:
            if stmt.lstrip().upper().startswith("SELECT"):
                captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        async with get_session() as s:
            led = await tx_rollup.ledger(s, [aid])
            scope = {
                "account_ids": [aid],
                "start": datetime(2026, 11, 13, 0, 0, 0),
                "end": datetime(2026, 11, 15, 23, 59, 59, 999999),
                "where": {"status": ("cleared", "pending")},
                "ledger": led,
                "currency": tx_rollup.USD,
            }
            captured.clear()
            rows_utc = await stats._day_sums(s, ("kind",), None, **scope)
            assert len(captured) == 1, captured
            sql, params = captured[0]
            plan = _explain(sql, params)
            joined = " | ".join(plan)
            assert "tx_daily" in joined, plan
            assert "tx_hourly" not in joined, plan
            assert "transactions" not in joined, plan
            assert "TEMP B-TREE" not in joined, plan

            by_key = {(r["day"], r["kind"]): r["gross_cents"] for r in rows_utc}
            assert by_key == {
                ("2026-11-13", "ppv_message"): 1000,
                ("2026-11-13", "tip"): 2500,
                ("2026-11-14", "tip"): 1500,
                ("2026-11-15", "ppv_message"): 500,
            }, by_key

            mid_scope = {
                **scope,
                "start": datetime(2026, 11, 13, 0, 10, 0),
                "end": datetime(2026, 11, 15, 23, 59, 30),
            }
            mid_daily = await stats._day_sums(s, ("kind",), None, **mid_scope)
            mid_tz = await stats._day_sums(s, ("kind",), ZoneInfo("America/New_York"), **mid_scope)
            assert sum(r["gross_cents"] for r in mid_daily) == 5500
            assert sum(r["gross_cents"] for r in mid_tz) == 5500

        mixed_case_aid = "acct_ndb_case"
        multi_cur_aid = "acct_ndb_multi"
        async with get_session() as s:
            s.add_all([
                Account(id=mixed_case_aid, nickname="Case USD"),
                Account(id=multi_cur_aid, nickname="Multi Cur"),
                Transaction(
                    account_id=mixed_case_aid, fan_id=10, kind="tip", amount_cents=1000, net_cents=800,
                    currency="USD", occurred_at=datetime(2026, 11, 16, 10, 10, 0),
                    status="cleared", source="ledger",
                ),
                Transaction(
                    account_id=mixed_case_aid, fan_id=11, kind="tip", amount_cents=700, net_cents=560,
                    currency="usd", occurred_at=datetime(2026, 11, 16, 10, 20, 0),
                    status="cleared", source="ledger",
                ),
                Transaction(
                    account_id=multi_cur_aid, fan_id=12, kind="tip", amount_cents=900, net_cents=720,
                    currency="USD", occurred_at=datetime(2026, 11, 16, 10, 15, 0),
                    status="cleared", source="ledger",
                ),
                Transaction(
                    account_id=multi_cur_aid, fan_id=13, kind="tip", amount_cents=400, net_cents=320,
                    currency="EUR", occurred_at=datetime(2026, 11, 16, 10, 25, 0),
                    status="cleared", source="ledger",
                ),
            ])
        async with get_session() as s:
            led_case = tx_rollup.Ledger({}, frozenset({mixed_case_aid}))
            rows_case = await tx_rollup.window_sums(
                s, ("kind",),
                account_ids=[mixed_case_aid],
                start=datetime(2026, 11, 16, 10, 5, 0),
                end=datetime(2026, 11, 16, 10, 30, 0),
                ledger=led_case,
                currency=tx_rollup.SPLIT,
                where={"status": ("cleared", "pending")},
            )
            assert len(rows_case) == 1, rows_case
            assert rows_case[0].currency == "USD" and rows_case[0].gross_cents == 1700, rows_case

            led_mix = await tx_rollup.ledger(s, [mixed_case_aid, multi_cur_aid])
            led_mix = tx_rollup.Ledger({**led_mix.codes, mixed_case_aid: "USD"}, frozenset({mixed_case_aid}))
            rows_mix = await tx_rollup.window_sums(
                s, ("kind",),
                account_ids=[mixed_case_aid, multi_cur_aid],
                start=datetime(2026, 11, 16, 10, 5, 0),
                end=datetime(2026, 11, 16, 10, 30, 0),
                ledger=led_mix,
                currency=tx_rollup.SPLIT,
                where={"status": ("cleared", "pending")},
            )
            by_cur = {r.currency: r.gross_cents for r in rows_mix}
            assert len(rows_mix) == len(by_cur), rows_mix
            assert by_cur == {"USD": 1700, None: 1300}, by_cur
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)


def main() -> None:
    asyncio.run(_run())
    print("test_ndb_revenue_daily_rollup: all cases passed")


if __name__ == "__main__":
    main()
