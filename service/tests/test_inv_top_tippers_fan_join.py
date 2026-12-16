#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()
_harness.reports_see_db_accounts()

from datetime import datetime

from db.engine import get_session
from db.models import Account, Employee, Fan, Message, Transaction


async def case_top_tippers_does_not_multiply_mass_placeholder_tips() -> None:
    aid = "inv_top_tippers_acc"
    msg_id = 5_000_000_000_000_123
    now = datetime(2026, 12, 16, 10, 0, 0)
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        emp = Employee(display_name="Chatter One")
        s.add(emp)
        await s.flush()
        emp_id = emp.id
        for fid in (101, 102, 103):
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"fan{fid}"))
            s.add(Message(
                account_id=aid,
                fan_id=fid,
                message_id=msg_id,
                direction="out",
                body="mass offer",
                sent_by_employee_id=emp_id,
                created_at=now,
            ))
        s.add(Transaction(
            account_id=aid,
            provider_transaction_id="tx_inv_mass_tip_1",
            kind="tip",
            status="cleared",
            fan_id=101,
            message_id=msg_id,
            amount_cents=5000,
            net_cents=4000,
            occurred_at=now,
        ))

    client = _harness.make_client()
    r = client.get(f"/admin/top-tippers?from=2026-12-15&to=2026-12-17&accounts={aid}&employee_id={emp_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    rows = body["rows"]
    assert len(rows) == 1, rows
    assert rows[0]["fan_id"] == 101
    assert rows[0]["total_cents"] == 5000, rows[0]
    assert rows[0]["tip_count"] == 1, rows[0]
    assert body["subtotals"] == [{"currency": "USD", "cents": 5000}], body["subtotals"]


if __name__ == "__main__":
    _harness.run()
