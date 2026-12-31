#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402
from sqlalchemy import text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import clock_api  # noqa: E402
import employees  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, UserAccount  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER_A_ID = IDS["agency_a_owner"]
CHATTER_A_ID = IDS["chatter_a"]
AID1 = IDS["creator_a"]
AID2 = "8800002"
account_registry.upsert_account(AID1, nickname="Alpha")
account_registry.upsert_account(AID2, nickname="Beta")


async def _seed_extra_account() -> None:
    async with get_session() as s:
        s.add(Account(id=AID2, nickname="Beta"))
        s.add(UserAccount(user_id=OWNER_A_ID, account_id=AID2))


asyncio.run(_seed_extra_account())
CHATTER_A = fx.login_chatter("chatter_a")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _selects(stmts: list[str]) -> list[str]:
    return [q for q in stmts if q.lstrip().upper().startswith("SELECT")]


def _db_path() -> str:
    return engine.url.database


async def _touch_user_accounts() -> None:
    async with get_session() as s:
        await s.execute(text("UPDATE user_accounts SET account_id = account_id"))


def case_cold_chatter_me_and_accounts_read_identity_listing_and_roles_once_with_zero_lag_restrictions():
    assert CHATTER_A.get("/chatter/me").status_code == 200
    assert CHATTER_A.get("/chatter/me/accounts").status_code == 200

    asyncio.run(_touch_user_accounts())
    _sql.clear()
    r_me = CHATTER_A.get("/chatter/me")
    me_selects = _selects(_sql)
    assert r_me.status_code == 200
    assert len(me_selects) == 3, f"expected 3 SELECTs on /chatter/me, got {len(me_selects)}: {me_selects}"
    owner_entry = next(o for o in r_me.json()["owners"] if o["user_id"] == OWNER_A_ID)
    assert {a["account_id"] for a in owner_entry["accounts"]} == {AID1, AID2}

    asyncio.run(_touch_user_accounts())
    _sql.clear()
    r_accts = CHATTER_A.get("/chatter/me/accounts")
    acct_selects = _selects(_sql)
    assert r_accts.status_code == 200
    assert len(acct_selects) == 3, f"expected 3 SELECTs on /chatter/me/accounts, got {len(acct_selects)}: {acct_selects}"
    assert {a["account_id"] for a in r_accts.json()} == {AID1, AID2}

    con = sqlite3.connect(_db_path())
    try:
        con.execute(
            "INSERT INTO chatter_account_access (chatter_id, user_id, account_id, created_at) "
            "VALUES (?, ?, ?, datetime('now'))",
            (CHATTER_A_ID, OWNER_A_ID, AID1),
        )
        con.commit()

        r_me2 = CHATTER_A.get("/chatter/me")
        owner2 = next(o for o in r_me2.json()["owners"] if o["user_id"] == OWNER_A_ID)
        assert [a["account_id"] for a in owner2["accounts"]] == [AID1], owner2
        assert [a["account_id"] for a in CHATTER_A.get("/chatter/me/accounts").json()] == [AID1]

        con.execute(
            "UPDATE chatter_account_access SET account_id = ? WHERE chatter_id = ? AND user_id = ?",
            (IDS["creator_b"], CHATTER_A_ID, OWNER_A_ID),
        )
        con.commit()

        r_me3 = CHATTER_A.get("/chatter/me")
        owner3 = next(o for o in r_me3.json()["owners"] if o["user_id"] == OWNER_A_ID)
        assert owner3["accounts"] == [], owner3
        assert CHATTER_A.get("/chatter/me/accounts").json() == []
    finally:
        con.execute("DELETE FROM chatter_account_access WHERE chatter_id = ?", (CHATTER_A_ID,))
        con.commit()
        con.close()


def case_owner_my_employees_runs_one_uncached_query_with_zero_lag_deactivate():
    owner = SimpleNamespace(id=OWNER_A_ID, username="agency_a_owner")

    async def _setup() -> int:
        return await employees.get_owner_employee_id(owner)

    emp_id = asyncio.run(_setup())

    async def _fetch():
        async with get_session() as s:
            return await clock_api._my_employees(s, owner, None)

    _sql.clear()
    res = asyncio.run(_fetch())
    sels = _selects(_sql)
    assert len(sels) == 1, f"expected 1 SELECT in owner _my_employees, got {len(sels)}: {sels}"
    assert OWNER_A_ID in res and res[OWNER_A_ID].id == emp_id and res[OWNER_A_ID].is_active is True

    con = sqlite3.connect(_db_path())
    try:
        con.execute("UPDATE employees SET is_active = 0 WHERE id = ?", (emp_id,))
        con.commit()
        res2 = asyncio.run(_fetch())
        assert res2[OWNER_A_ID].is_active is False
    finally:
        con.execute("UPDATE employees SET is_active = 1 WHERE id = ?", (emp_id,))
        con.commit()
        con.close()


_harness.run()
