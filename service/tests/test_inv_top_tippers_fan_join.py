#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os
import sqlite3

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()
_harness.reports_see_db_accounts()

from datetime import datetime

from sqlalchemy import event

from db.engine import engine, get_session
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


def _explain(sql: str, params: object) -> list[str]:
    conn = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        conn.close()


async def case_top_tippers_employee_join_uses_messages_pk() -> None:
    aid = "inv_top_tippers_pk_acc"
    now = datetime(2026, 12, 16, 11, 0, 0)
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        emp = Employee(display_name="Chatter PK")
        s.add(emp)
        await s.flush()
        emp_id = emp.id
        for fid in range(1, 21):
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"pkfan{fid}"))
            for j in range(10):
                s.add(Message(
                    account_id=aid,
                    fan_id=fid,
                    message_id=fid * 1000 + j,
                    direction="out",
                    body="hi",
                    sent_by_employee_id=emp_id,
                    created_at=now,
                ))
        s.add(Transaction(
            account_id=aid,
            provider_transaction_id="tx_inv_pk_tip_1",
            kind="tip",
            status="cleared",
            fan_id=5,
            message_id=5001,
            amount_cents=2500,
            net_cents=2000,
            occurred_at=now,
        ))

    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM transactions" in stmt and "JOIN messages" in stmt:
            captured.append((stmt, params))

    client = _harness.make_client()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r = client.get(f"/admin/top-tippers?from=2026-12-15&to=2026-12-17&account_id={aid}&employee_id={emp_id}")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert r.status_code == 200, r.text
    assert len(captured) == 2, captured
    for stmt, params in captured:
        plan = _explain(stmt, params)
        assert any(
            "SEARCH messages" in line and "fan_id=?" in line and "message_id=?" in line
            for line in plan
        ), (stmt, plan)


if __name__ == "__main__":
    _harness.run()
