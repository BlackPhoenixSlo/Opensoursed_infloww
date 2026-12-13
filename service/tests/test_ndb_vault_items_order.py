from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

import accounts as account_registry  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Base, User, UserAccount, VaultItem  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"
PREV = "0181_ndb_paid_messages_nonmass_index"
REV = "0182_ndb_vault_items_active_order_index"
IX = "ix_vault_acct_active_created"

OWNER_ID = uuid.uuid4().hex
AID = "acct_ndb_vi"
PW = "ndb-pw"


async def _seed() -> None:
    stamp = datetime(2026, 12, 1, 0, 0, 0)
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_vi_owner", password=PW))
        s.add(Account(id=AID, nickname="VI Whale", color="#aaaaaa"))
        await s.flush()
        s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
        for i in range(120):
            s.add(VaultItem(
                account_id=AID, media_id=5000 + i, kind="photo",
                tags="[]", send_count=0, created_at=stamp,
            ))
    d = account_registry.ACCOUNTS_DIR / AID
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(AID, nickname="VI Whale")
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


def case_vault_items_uses_active_ordered_index_without_temp_sort() -> None:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": "ndb_vi_owner", "password": PW})
    assert r.status_code == 200, r.text

    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM vault_items" in stmt and "ORDER BY vault_items.created_at DESC, vault_items.media_id DESC" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        resp = c.get(f"/admin/vault-ai/items?account_id={AID}&limit=24")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    assert resp.status_code == 200, resp.text
    items = resp.json()["list"]
    assert len(items) == 24, len(items)
    mids = [int(it["id"]) for it in items]
    assert mids == list(range(5119, 5095, -1)), mids[:5]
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

    with tempfile.TemporaryDirectory(prefix="ndb_vi_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        assert IX in {i["name"] for i in sa.inspect(eng).get_indexes("vault_items")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        assert IX not in {i["name"] for i in sa.inspect(eng).get_indexes("vault_items")}
        eng.dispose()


_harness.run()
