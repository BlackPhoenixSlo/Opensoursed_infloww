#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event

import customs_api
from automations import _customs
from db.engine import engine, get_session, init_db
from db.models import Account, Base, Fan, Transaction

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0165_request_failures_chatter"
REV = "0166_ndb_customs_indexes"
FANS_IX = "ix_fans_customs_owed"
TX_IX = "ix_tx_kind_occ_cov"


def _seed_sample() -> str:
    acct = "ndb_customs_acct"
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=acct, nickname="Customs Whale"))
            for i in range(1, 201):
                s.add(Fan(
                    account_id=acct,
                    fan_id=i,
                    of_display_name=f"Fan {i}",
                    of_username=f"fan_{i}",
                    lifetime_spend_cents=i * 100,
                    customs_owed_at=now - timedelta(hours=2) if i == 1 else None,
                    customs_cleared_at=now if i == 4 else None,
                ))
            s.add(Transaction(
                account_id=acct, fan_id=1, kind="tip", status="cleared",
                amount_cents=10_000, occurred_at=now - timedelta(hours=2), message_id=101,
            ))
            s.add(Transaction(
                account_id=acct, fan_id=2, kind="tip", status="cleared",
                amount_cents=3_000, occurred_at=now - timedelta(hours=1), message_id=102,
            ))
            s.add(Transaction(
                account_id=acct, fan_id=2, kind="tip", status="cleared",
                amount_cents=3_000, occurred_at=now - timedelta(minutes=50), message_id=103,
            ))
            s.add(Transaction(
                account_id=acct, fan_id=3, kind="tip", status="cleared",
                amount_cents=1_000, occurred_at=now - timedelta(hours=1), message_id=104,
            ))
            s.add(Transaction(
                account_id=acct, fan_id=4, kind="tip", status="cleared",
                amount_cents=10_000, occurred_at=now - timedelta(hours=3), message_id=105,
            ))
            s.add(Transaction(
                account_id=acct, fan_id=5, kind="tip", status="refunded",
                amount_cents=20_000, occurred_at=now - timedelta(hours=1), message_id=106,
            ))
            for a_idx in range(1, 10):
                s.add(Account(id=f"ndb_other_{a_idx}", nickname=f"Other {a_idx}"))
            for k in range(6, 606):
                aid = acct if k < 460 else f"ndb_other_{(k % 9) + 1}"
                s.add(Transaction(
                    account_id=aid, fan_id=k, kind="ppv_message", status="cleared",
                    amount_cents=2_000, occurred_at=now - timedelta(minutes=k),
                ))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()
    return acct


ACCT = _seed_sample()


def _plan(sql: str, params: tuple = ()) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        c.close()


def case_owed_fans_uses_partial_index():
    p_inbox = _plan(
        "SELECT fan_id FROM fans WHERE account_id = ? AND customs_owed_at IS NOT NULL",
        (ACCT,),
    )
    assert any(FANS_IX in line and "COVERING" in line for line in p_inbox), p_inbox

    p_list = _plan(
        "SELECT account_id, fan_id, customs_owed_at, of_display_name, of_username, lifetime_spend_cents "
        "FROM fans WHERE customs_owed_at IS NOT NULL AND account_id IN (?)",
        (ACCT,),
    )
    assert any(FANS_IX in line for line in p_list), p_list


def case_tips_queries_use_covering_index():
    since = (datetime.utcnow() - timedelta(days=60)).isoformat(sep=" ")
    accts = [ACCT] + [f"ndb_other_{i}" for i in range(1, 10)]
    ph = ",".join("?" * len(accts))
    p_qual = _plan(
        f"SELECT fan_id FROM transactions "
        f"WHERE kind IN (?) AND status IN (?, ?) AND occurred_at >= ? "
        f"AND fan_id IS NOT NULL AND account_id IN ({ph}) "
        f"GROUP BY fan_id HAVING sum(amount_cents) >= 5000",
        ("tip", "cleared", "pending", since, *accts),
    )
    assert any(TX_IX in line and "COVERING" in line for line in p_qual), p_qual

    p_untracked = _plan(
        f"SELECT account_id, count(*), max(amount_cents) FROM transactions "
        f"WHERE kind IN (?) AND amount_cents >= ? AND status IN (?, ?) "
        f"AND occurred_at >= ? AND account_id IN ({ph}) GROUP BY account_id",
        ("tip", 5000, "cleared", "pending", since, *accts),
    )
    assert any(TX_IX in line and "COVERING" in line for line in p_untracked), p_untracked


def case_unmarked_filters_fans_and_preserves_burst_semantics():
    seen_fan_sql: list[tuple[str, object]] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        if "FROM fans" in statement:
            seen_fan_sql.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", _capture)
    try:
        unmarked = asyncio.run(customs_api._unmarked([ACCT], {(ACCT, 1)}))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture)

    assert [r["fan_id"] for r in unmarked] == [2], unmarked
    assert unmarked[0]["tip_cents"] == 6_000, unmarked[0]
    assert unmarked[0]["display_name"] == "Fan 2", unmarked[0]
    assert unmarked[0]["of_username"] == "fan_2", unmarked[0]
    assert len(seen_fan_sql) == 1, seen_fan_sql
    stmt, _params = seen_fan_sql[0]
    assert "raw_json" not in stmt, stmt
    assert "fans.fan_id" in stmt and "IN" in stmt, stmt
    p = _plan(
        "SELECT account_id, fan_id, customs_cleared_at, of_display_name, of_username, lifetime_spend_cents "
        "FROM fans WHERE (account_id, fan_id) IN (VALUES (?, ?))",
        (ACCT, 2),
    )
    assert any("sqlite_autoindex_fans_1" in line for line in p), p


def case_boot_adds_indexes():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {FANS_IX}")
        c.execute(f"DROP INDEX IF EXISTS {TX_IX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        fan_ix = {r[1] for r in c.execute("PRAGMA index_list(fans)")}
        tx_ix = {r[1] for r in c.execute("PRAGMA index_list(transactions)")}
    finally:
        c.close()
    assert FANS_IX in fan_ix, fan_ix
    assert TX_IX in tx_ix, tx_ix


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _alembic(url: str, fn, rev: str) -> None:
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(_cfg(), rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def case_migration_single_head():
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV


def case_migration_upgrade_and_downgrade():
    with tempfile.TemporaryDirectory(prefix="ndb_customs_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {FANS_IX}"))
            con.execute(sa.text(f"DROP INDEX {TX_IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        assert FANS_IX in {i["name"] for i in insp.get_indexes("fans")}
        assert TX_IX in {i["name"] for i in insp.get_indexes("transactions")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        assert FANS_IX not in {i["name"] for i in insp.get_indexes("fans")}
        assert TX_IX not in {i["name"] for i in insp.get_indexes("transactions")}
        eng.dispose()


_harness.run()
