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


def _plan(sql: str, params=()) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def _capture_selects(fn):
    seen: list[tuple[str, object]] = []

    def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
        s = " ".join(stmt.split())
        if s.upper().startswith("SELECT"):
            seen.append((s, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        res = fn()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)
    return res, seen


def case_owed_fans_uses_partial_index():
    import read_cache
    read_cache.invalidate_all()
    owed_ids, inbox_sql = _capture_selects(lambda: asyncio.run(_customs.owed_fan_ids(ACCT)))
    assert owed_ids == {1}, owed_ids
    fan_inbox = [(s, p) for s, p in inbox_sql if "FROM fans" in s]
    assert len(fan_inbox) == 1, fan_inbox
    p_inbox = _plan(*fan_inbox[0])
    assert any(FANS_IX in line and "COVERING" in line for line in p_inbox), (fan_inbox[0][0], p_inbox)

    with sa.create_engine(f"sqlite:///{_harness.DB_PATH}").connect() as con:
        con.execute(sa.text("PRAGMA analysis_limit=400"))

    async def _call_list():
        orig = customs_api.report_scope_ids

        async def _scope(_aid):
            return [ACCT], False

        customs_api.report_scope_ids = _scope
        try:
            return await customs_api.list_customs(ACCT)
        finally:
            customs_api.report_scope_ids = orig

    _res, list_sql = _capture_selects(lambda: asyncio.run(_call_list()))
    owed_q = [(s, p) for s, p in list_sql if "FROM fans" in s and "customs_owed_at IS NOT NULL" in s]
    assert len(owed_q) == 1, list_sql
    p_list = _plan(*owed_q[0])
    assert any(FANS_IX in line for line in p_list), (owed_q[0][0], p_list)


def case_tips_queries_use_covering_index():
    accts = [ACCT] + [f"ndb_other_{i}" for i in range(1, 10)]
    _unm, unm_sql = _capture_selects(lambda: asyncio.run(customs_api._unmarked(accts, {(ACCT, 1)})))
    qual_q = [(s, p) for s, p in unm_sql if "FROM transactions" in s and "GROUP BY" in s]
    assert len(qual_q) == 1, unm_sql
    p_qual = _plan(*qual_q[0])
    assert any(TX_IX in line and "COVERING" in line for line in p_qual), (qual_q[0][0], p_qual)

    _unt, unt_sql = _capture_selects(lambda: asyncio.run(customs_api._untracked(accts)))
    unt_q = [(s, p) for s, p in unt_sql if "FROM transactions" in s and "GROUP BY" in s]
    assert len(unt_q) == 1, unt_sql
    p_untracked = _plan(*unt_q[0])
    assert any(TX_IX in line and "COVERING" in line for line in p_untracked), (unt_q[0][0], p_untracked)


def case_unmarked_filters_fans_and_preserves_burst_semantics():
    now = datetime.utcnow()
    other = "ndb_other_1"

    async def _seed_neg():
        async with get_session() as s:
            s.add(Fan(account_id=ACCT, fan_id=301, of_display_name="Fan 301", of_username="fan_301", lifetime_spend_cents=6000))
            s.add(Fan(account_id=ACCT, fan_id=302, of_display_name="Fan 302", of_username="fan_302", lifetime_spend_cents=6000))
            s.add(Fan(account_id=other, fan_id=302, of_display_name="Fan 302 Other", of_username="fan_302", lifetime_spend_cents=0))
            s.add(Transaction(
                account_id=ACCT, fan_id=301, kind="tip", status="cleared",
                amount_cents=6_000, occurred_at=now - timedelta(hours=4), message_id=201,
            ))
            s.add(Transaction(
                account_id=ACCT, fan_id=301, kind="tip", status="cleared",
                amount_cents=-2_000, occurred_at=now - timedelta(hours=1), message_id=202,
            ))
            s.add(Transaction(
                account_id=ACCT, fan_id=302, kind="tip", status="cleared",
                amount_cents=6_000, occurred_at=now - timedelta(hours=3), message_id=203,
            ))
            s.add(Transaction(
                account_id=other, fan_id=302, kind="tip", status="cleared",
                amount_cents=-2_000, occurred_at=now - timedelta(hours=1), message_id=204,
            ))
            await s.commit()

    asyncio.run(_seed_neg())

    unmarked, seen = _capture_selects(lambda: asyncio.run(customs_api._unmarked([ACCT, other], {(ACCT, 1)})))
    by_fid = {r["fan_id"]: r for r in unmarked}
    assert set(by_fid) == {2, 301, 302}, unmarked
    assert by_fid[2]["tip_cents"] == 6_000, by_fid[2]
    assert by_fid[2]["display_name"] == "Fan 2", by_fid[2]
    assert by_fid[2]["of_username"] == "fan_2", by_fid[2]
    assert by_fid[301]["tip_cents"] == 6_000, by_fid[301]
    assert by_fid[302]["tip_cents"] == 6_000, by_fid[302]

    seen_fan_sql = [(s, p) for s, p in seen if "FROM fans" in s]
    assert len(seen_fan_sql) == 1, seen_fan_sql
    stmt, params = seen_fan_sql[0]
    assert "raw_json" not in stmt, stmt
    where = stmt.split(" WHERE ", 1)[1]
    assert "fans.account_id" in where and "fans.fan_id" in where and "IN" in where, stmt
    p = _plan(stmt, params)
    assert any("sqlite_autoindex_fans_1" in line for line in p), (stmt, p)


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
