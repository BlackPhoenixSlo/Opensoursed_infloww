import _harness
_harness.bootstrap()

import asyncio
import sqlite3
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import event

import accounts as account_registry
from db.engine import engine, get_session, optimize
from db.models import Account, Employee, Fan, Transaction, User, UserAccount

_harness.make_client()
import server
from _pre_enforcement import seed_pre_enforcement_install

OWNER_ID = uuid.uuid4().hex
AIDS = ["acct_ndb_srm_1", "acct_ndb_srm_2", "acct_ndb_srm_3"]
PW = "ndb-pw"


async def _seed() -> None:
    base = datetime(2026, 11, 20, 12, 0, 0)
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_srm_owner", password=PW))
        emp = Employee(display_name="Bob", color="#00ff00", is_active=True, user_id=OWNER_ID)
        s.add(emp)
        await s.flush()
        for idx, aid in enumerate(AIDS):
            s.add(Account(id=aid, nickname=f"Model {idx}", color="#aaaaaa"))
            s.add(UserAccount(user_id=OWNER_ID, account_id=aid))
            s.add(Fan(account_id=aid, fan_id=100 + idx, of_username=f"fan{idx}", of_display_name=f"Fan {idx}"))
            for j in range(40):
                s.add(Transaction(
                    account_id=aid,
                    fan_id=100 + idx,
                    kind="ppv_message",
                    amount_cents=1000 + j * 10,
                    currency="USD",
                    occurred_at=base + timedelta(minutes=j * 3 + idx),
                    status="cleared",
                    source="ledger",
                    credit_employee_id=emp.id,
                    credit_rule="message",
                ))
    for idx, aid in enumerate(AIDS):
        d = account_registry.ACCOUNTS_DIR / aid
        d.mkdir(exist_ok=True)
        account_registry.upsert_account(aid, nickname=f"Model {idx}")
        (d / "latest.json").write_text('{"session": "s.json"}')
    await seed_pre_enforcement_install()


asyncio.run(_seed())


def _client() -> TestClient:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": "ndb_srm_owner", "password": PW})
    assert r.status_code == 200, r.text
    return c


def case_multi_account_sales_records_uses_bounded_union_merge_and_post_limit_join():
    c = _client()
    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM transactions" in stmt and "FROM actions" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        r1 = c.get("/admin/stats/sales-records?from=2026-11-19&to=2026-11-22&limit=10")
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert len(b1["rows"]) == 10 and b1["next_before_id"] is not None, b1
        r2 = c.get(f"/admin/stats/sales-records?from=2026-11-19&to=2026-11-22&limit=10&before_id={b1['next_before_id']}")
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert len(b2["rows"]) == 10, b2
        assert b1["rows"][-1]["occurred_at"] >= b2["rows"][0]["occurred_at"]
        assert {x["tx_id"] for x in b1["rows"]}.isdisjoint({x["tx_id"] for x in b2["rows"]})
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert len(captured) == 2, len(captured)
    sql, params = captured[0]
    assert "LIMIT" in sql and "UNION ALL" in sql, sql
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [row[3] for row in con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        con.close()
    assert any("MERGE (UNION ALL)" in p for p in plan), plan
    assert any("ix_tx_account_time" in p for p in plan), plan
    assert not any("ix_tx_status_occurred" in p for p in plan), plan
    top_idx = next(i for i, p in enumerate(plan) if "SCAN top" in p)
    fan_idx = next(i for i, p in enumerate(plan) if "SEARCH fans" in p)
    assert top_idx < fan_idx, plan


def case_cursor_page_uses_row_value_without_multi_index_or():
    async def _add_ties() -> None:
        tie_at = datetime(2026, 11, 21, 15, 0, 0)
        async with get_session() as s:
            eid = (await s.execute(Transaction.__table__.select().limit(1))).first().credit_employee_id
            s.add_all([
                Transaction(
                    account_id=AIDS[0],
                    fan_id=100,
                    kind="ppv_message",
                    amount_cents=1500 + k,
                    currency="USD",
                    occurred_at=tie_at,
                    status="cleared",
                    source="ledger",
                    credit_employee_id=eid,
                    credit_rule="message",
                )
                for k in range(3)
            ])
        await optimize()

    asyncio.run(_add_ties())
    c = _client()
    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM transactions" in stmt and "FROM actions" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        seen_ids: list[int] = []
        cursor = None
        for _ in range(4):
            q = f"/admin/stats/sales-records?from=2026-11-20&to=2026-11-22&account_id={AIDS[0]}&limit=1"
            if cursor is not None:
                q += f"&before_id={cursor}"
            r = c.get(q)
            assert r.status_code == 200, r.text
            body = r.json()
            assert len(body["rows"]) == 1, body
            seen_ids.append(body["rows"][0]["tx_id"])
            cursor = body["next_before_id"]
        assert len(set(seen_ids)) == 4 and seen_ids[:3] == sorted(seen_ids[:3], reverse=True), seen_ids
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert len(captured) == 4, len(captured)
    sql, params = captured[1]
    assert "(transactions.occurred_at, transactions.id) < (?, ?)" in sql, sql
    assert " OR " not in sql.split("FROM transactions", 1)[1], sql
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [row[3] for row in con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        con.close()
    assert not any("MULTI-INDEX OR" in p for p in plan), plan
    assert not any("USE TEMP B-TREE FOR ORDER BY" in p for p in plan), plan


if __name__ == "__main__":
    _harness.run(
        case_multi_account_sales_records_uses_bounded_union_merge_and_post_limit_join,
        case_cursor_page_uses_row_value_without_multi_index_or,
    )
