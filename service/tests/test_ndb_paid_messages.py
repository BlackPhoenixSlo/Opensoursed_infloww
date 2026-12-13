import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

_tmp = tempfile.mkdtemp(prefix="ndb_paid_msgs_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import messages as msgs  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Account, Fan, MassRun, Message, Transaction  # noqa: E402


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def _seed():
    await init_db()
    aid = "acc_ndb_pm"
    now = datetime(2026, 12, 13, 12, 0, 0)
    run_ids: list[int] = []
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        for i in range(60):
            fid = 70000 + i
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}"))
        for r in range(5):
            mr = MassRun(account_id=aid, status="ok", queue_id=9000 + r, started_at=now - timedelta(days=r + 1))
            s.add(mr)
            await s.flush()
            run_ids.append(int(mr.id))
        mid = 100000
        for i in range(60):
            fid = 70000 + i
            for k in range(10):
                mid += 1
                s.add(Message(
                    account_id=aid, fan_id=fid, message_id=mid, direction="out",
                    body=f"plain {k}", price_cents=0, is_paid=False,
                    created_at=now - timedelta(days=2, minutes=k),
                ))
        mid += 1
        s.add(Message(
            account_id=aid, fan_id=70001, message_id=mid, direction="out",
            mass_run_id=run_ids[0], body="mass ppv", price_cents=1500, is_paid=True,
            created_at=now - timedelta(days=1),
        ))
        mid += 1
        s.add(Message(
            account_id=aid, fan_id=70002, message_id=mid, direction="out",
            mass_run_id=run_ids[0], body="mass ppv refunded", price_cents=1500, is_paid=True,
            created_at=now - timedelta(days=1),
        ))
        s.add(Transaction(
            account_id=aid, fan_id=70002, message_id=mid, kind="ppv",
            status="refunded", amount_cents=1500, occurred_at=now - timedelta(hours=12),
        ))
        mid += 1
        s.add(Message(
            account_id=aid, fan_id=70003, message_id=mid, direction="out",
            mass_run_id=None, body="queue ppv", price_cents=2000, is_paid=True,
            raw_json=json.dumps({"queueId": 9001}),
            created_at=now - timedelta(days=1),
        ))
        mid += 1
        s.add(Message(
            account_id=aid, fan_id=70004, message_id=mid, direction="out",
            mass_run_id=run_ids[1], body="mass unpaid", price_cents=2000, is_paid=False,
            created_at=now - timedelta(days=2),
        ))
    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()
    return aid, run_ids, now


async def case_plans_and_parity():
    aid, run_ids, now = await _seed()
    start = now - timedelta(days=30)
    end = now
    start_s = start.isoformat(sep=" ")
    end_s = end.isoformat(sep=" ")

    p_b1 = _plan(
        "SELECT m.fan_id, m.price_cents, m.mass_run_id FROM messages m "
        "WHERE m.account_id = ? AND m.direction = ? AND m.funnel_step IS NULL "
        "AND (m.is_paid IS 1 OR m.purchased_at IS NOT NULL) "
        "AND m.mass_run_id IS NOT NULL AND m.mass_run_id IN (?, ?) AND m.created_at >= ?",
        (aid, "out", run_ids[0], run_ids[1], start_s),
    )
    assert any("ix_messages_mass_paid" in x for x in p_b1), p_b1

    p_b2 = _plan(
        "SELECT m.fan_id, m.price_cents, m.raw_json FROM messages m "
        "WHERE m.account_id = ? AND m.direction = ? AND m.funnel_step IS NULL "
        "AND (m.is_paid IS 1 OR m.purchased_at IS NOT NULL) "
        "AND m.mass_run_id IS NULL AND m.raw_json GLOB '*queueId*' AND m.created_at >= ?",
        (aid, "out", start_s),
    )
    assert any("ix_messages_queue_paid" in x for x in p_b2), p_b2

    p_picked = _plan(
        "SELECT mass_run_id FROM messages WHERE mass_run_id IS NOT NULL AND direction = ? "
        "AND created_at >= ? AND created_at <= ? AND account_id IN (?) AND price_cents > 0",
        ("out", start_s, end_s, aid),
    )
    assert any("COVERING INDEX ix_messages_mass_created" in x for x in p_picked), p_picked

    async with get_session() as s:
        sales = await msgs.local_mass_sales(
            s, aid,
            runs={run_ids[0]: run_ids[0], run_ids[1]: run_ids[1]},
            queues={9000: run_ids[0], 9001: run_ids[1]},
            since=start,
        )
        assert sales == {run_ids[0]: (1, 1500), run_ids[1]: (1, 2000)}, sales

        collapsed = await msgs._collapsed_mass_rows(
            s=s, start=start, end=end, account_ids=[aid],
            employee_id=None, type_="paid", before=None, limit=50,
        )
    by_run = {r["mass_run_id"]: r for r in collapsed}
    assert by_run[run_ids[0]]["purchased_count"] == 1 and by_run[run_ids[0]]["earnings_cents"] == 1500, by_run[run_ids[0]]
    assert by_run[run_ids[1]]["purchased_count"] == 1 and by_run[run_ids[1]]["earnings_cents"] == 2000, by_run[run_ids[1]]


async def main():
    await case_plans_and_parity()
    print("OK test_ndb_paid_messages")


if __name__ == "__main__":
    asyncio.run(main())
