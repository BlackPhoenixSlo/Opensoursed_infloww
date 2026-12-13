from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

import accounts as account_registry  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Action, Account, Base, Employee, Fan, Transaction, User, UserAccount  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"
PREV = "0178_ndb_messages_queue_unsent_index"
REV = "0180_ndb_sales_records_reassign_index"
IX = "ix_actions_sales_reassign"

OWNER_ID = uuid.uuid4().hex
AID = "acct_ndb_sr"
PW = "ndb-pw"


async def _seed() -> None:
    base = datetime(2026, 11, 20, 12, 0, 0)
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_sr_owner", password=PW))
        s.add(Account(id=AID, nickname="SR Whale", color="#aaaaaa"))
        emp = Employee(display_name="Alice", color="#ff0000", is_active=True, user_id=OWNER_ID)
        s.add(emp)
        await s.flush()
        s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
        s.add(Fan(account_id=AID, fan_id=201, of_username="fan201", of_display_name="Fan 201"))
        tx = Transaction(
            account_id=AID, fan_id=201, kind="ppv_message", amount_cents=2500, currency="USD",
            occurred_at=base, status="cleared", source="ledger", attributed_employee_id=emp.id,
        )
        s.add(tx)
        await s.flush()
        for i in range(100):
            s.add(Action(
                account_id=AID, employee_id=emp.id, action="send_message",
                target_type="fan", target_id=str(i), at=base + timedelta(seconds=i),
            ))
        s.add(Action(
            account_id=AID, employee_id=emp.id, action="sales.reassign",
            target_type="transaction", target_id=str(tx.id),
            payload_json=json.dumps({"actor": f"owner:{OWNER_ID}", "after": {"employee_id": emp.id}}),
            at=base + timedelta(minutes=5),
        ))
    d = account_registry.ACCOUNTS_DIR / AID
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(AID, nickname="SR Whale")
    (d / "latest.json").write_text('{"session": "s.json"}')
    await seed_pre_enforcement_install()


asyncio.run(_seed())


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _alembic(url: str, fn, rev: str) -> None:
    prior = os.environ.get("CHATTERLY_DB_URL")
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(_cfg(), rev)
    finally:
        if prior is None:
            os.environ.pop("CHATTERLY_DB_URL", None)
        else:
            os.environ["CHATTERLY_DB_URL"] = prior


def case_sales_records_reassign_subquery_uses_partial_index() -> None:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": "ndb_sr_owner", "password": PW})
    assert r.status_code == 200, r.text

    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM transactions" in stmt and "FROM actions" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        resp = c.get(f"/admin/stats/sales-records?account_id={AID}&from=2026-11-13&to=2026-12-14&limit=50")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert len(rows) == 1 and rows[0]["assigned_by"] == "Owner", rows
    assert len(captured) == 1, captured

    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [row[3] for row in con.execute(f"EXPLAIN QUERY PLAN {captured[0][0]}", captured[0][1]).fetchall()]
    finally:
        con.close()
    joined = " | ".join(plan)
    assert IX in joined, plan
    assert "TEMP B-TREE FOR ORDER BY" not in joined, plan


def case_migration_roundtrip() -> None:
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV

    with tempfile.TemporaryDirectory(prefix="ndb_sr_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        assert IX in {i["name"] for i in sa.inspect(eng).get_indexes("actions")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        assert IX not in {i["name"] for i in sa.inspect(eng).get_indexes("actions")}
        eng.dispose()


_harness.run()
