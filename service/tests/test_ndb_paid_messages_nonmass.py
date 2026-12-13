from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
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
from db.models import Account, Base, Fan, Message, User, UserAccount  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"
PREV = "0180_ndb_sales_records_reassign_index"
REV = "0181_ndb_paid_messages_nonmass_index"
IX = "ix_messages_paid_out_created"

OWNER_ID = uuid.uuid4().hex
AID = "acct_ndb_pmnm"
PW = "ndb-pw"


async def _seed() -> None:
    base = datetime(2026, 11, 20, 12, 0, 0)
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_pmnm_owner", password=PW))
        s.add(Account(id=AID, nickname="PMNM Whale", color="#aaaaaa"))
        await s.flush()
        s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
        s.add(Fan(account_id=AID, fan_id=301, of_username="fan301", of_display_name="Fan 301"))
        for i in range(200):
            s.add(Message(
                account_id=AID, fan_id=301, message_id=1000 + i, direction="out",
                body=f"msg {i}", price_cents=1500 if i % 10 == 0 else 0,
                is_paid=False, created_at=base + timedelta(minutes=i),
            ))
    d = account_registry.ACCOUNTS_DIR / AID
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(AID, nickname="PMNM Whale")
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


def case_paid_messages_nonmass_uses_partial_ordered_index() -> None:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": "ndb_pmnm_owner", "password": PW})
    assert r.status_code == 200, r.text

    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM messages" in stmt and "ORDER BY messages.created_at DESC, messages.message_id DESC" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        resp = c.get(f"/admin/paid-messages?account_id={AID}&from=2026-11-13&to=2026-12-14&limit=10")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert len(rows) == 10 and all(row["price_cents"] == 1500 for row in rows), rows
    assert len(captured) == 1, captured

    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [row[3] for row in con.execute(f"EXPLAIN QUERY PLAN {captured[0][0]}", captured[0][1]).fetchall()]
    finally:
        con.close()
    joined = " | ".join(plan)
    assert IX in joined, plan
    assert "TEMP B-TREE" not in joined, plan


def case_migration_roundtrip() -> None:
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV

    with tempfile.TemporaryDirectory(prefix="ndb_pmnm_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        assert IX in {i["name"] for i in sa.inspect(eng).get_indexes("messages")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        assert IX not in {i["name"] for i in sa.inspect(eng).get_indexes("messages")}
        eng.dispose()


_harness.run()
