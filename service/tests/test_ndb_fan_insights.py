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

import auth
import fan_insights_api
from db.engine import engine, get_session, init_db
from db.models import Account, Base, Transaction

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0167_ndb_followup_state_indexes"
REV = "0168_ndb_tx_spend_index"
INDEX = "ix_tx_acct_occ_spend"
A1, A2 = "ndb_ins_a", "ndb_ins_b"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add_all([Account(id=A1, nickname="Ins A"), Account(id=A2, nickname="Ins B")])
            for i in range(1, 25):
                s.add(Transaction(
                    account_id=A1 if i % 2 else A2,
                    fan_id=50000 + i,
                    kind="ppv_message",
                    amount_cents=1000 + i * 100,
                    currency="USD",
                    status="cleared",
                    occurred_at=now - timedelta(days=1),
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


_seed()


def _plan(sql: str, params: tuple = ()) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        c.close()


async def _as_org(fn):
    tok = auth._request_user.set(auth.AuthedUser("u-ndb-ins", "ndb_ins", frozenset({A1, A2})))
    try:
        return await fn()
    finally:
        auth._request_user.reset(tok)


def case_cold_histogram_and_version_plans():
    since = (datetime.utcnow() - timedelta(days=30)).isoformat(sep=" ")
    p_hist = _plan(
        "SELECT s, count(*) FROM ("
        "SELECT sum(amount_cents) AS s FROM transactions "
        "WHERE account_id IN (?, ?) AND fan_id IS NOT NULL AND amount_cents > 0 "
        "AND currency = ? AND status NOT IN (?, ?, ?) AND occurred_at >= ? "
        "GROUP BY fan_id"
        ") GROUP BY s",
        (A1, A2, "USD", "chargedback", "refunded", "failed", since),
    )
    assert any(INDEX in line and "COVERING" in line for line in p_hist), p_hist

    p_ver = _plan(
        "SELECT (SELECT max(id) FROM transactions), "
        "(SELECT count(*) FROM transactions WHERE status IN (?, ?, ?))",
        ("chargedback", "refunded", "failed"),
    )
    assert not any("ix_tx_account_time" in line for line in p_ver), p_ver


def case_warm_and_delta_refresh_avoid_full_scans():
    fan_insights_api.reset_spend_cache()
    r0 = asyncio.run(_as_org(lambda: fan_insights_api.fan_insights(A1, 50001)))
    assert r0["spending_power"]["population"] == 24, r0

    seen: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        s = " ".join(stmt.split())
        if "FROM transactions" in s:
            seen.append(s)

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r_warm = asyncio.run(_as_org(lambda: fan_insights_api.fan_insights(A1, 50001)))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert r_warm["spending_power"] == r0["spending_power"]
    assert not any("max(transactions.id)" in q and "account_id IN" in q for q in seen), seen
    assert not any("GROUP BY" in q for q in seen), seen

    async def _add_sales():
        async with get_session() as s:
            s.add(Transaction(
                account_id=A1, fan_id=50001, kind="tip", amount_cents=50_000,
                currency="USD", status="cleared", occurred_at=datetime.utcnow(),
            ))
            s.add(Transaction(
                account_id=A2, fan_id=59999, kind="tip", amount_cents=500,
                currency="USD", status="cleared", occurred_at=datetime.utcnow(),
            ))
            await s.commit()

    asyncio.run(_add_sales())
    seen.clear()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r_delta = asyncio.run(_as_org(lambda: fan_insights_api.fan_insights(A1, 50001)))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert r_delta["spending_power"]["population"] == 25, r_delta
    assert r_delta["spending_power"]["spend_30d_cents"] == 51_100, r_delta
    assert r_delta["spending_power"]["label"] == "Top 5%", r_delta
    assert any("transactions.id >" in q for q in seen), seen
    assert not any("GROUP BY" in q and "fan_id IN" not in q for q in seen), seen

    fan_insights_api.reset_spend_cache()
    r_fresh = asyncio.run(_as_org(lambda: fan_insights_api.fan_insights(A1, 50001)))
    assert r_fresh["spending_power"] == r_delta["spending_power"], (r_fresh, r_delta)

    async def _concurrent_delta():
        actor = frozenset({A1, A2})
        key = (tuple(sorted(actor)), ())
        entry = fan_insights_api._SPEND_CACHE.get(key)
        assert entry is not None
        async with get_session() as s:
            tx = Transaction(
                account_id=A2, fan_id=60001, kind="tip", amount_cents=700,
                currency="USD", status="cleared", occurred_at=datetime.utcnow(),
            )
            s.add(tx)
            await s.commit()
            cur_max_id = tx.id
        org = fan_insights_api._org_filter(actor)
        cents = sa.func.sum(Transaction.amount_cents)

        async def _one():
            async with get_session() as s:
                await fan_insights_api._apply_spend_delta(s, entry, cur_max_id, actor, org, cents)

        await asyncio.gather(_one(), _one())
        got_hist = dict(entry.hist)
        fan_insights_api.reset_spend_cache()
        await _as_org(lambda: fan_insights_api.fan_insights(A1, 50001))
        fresh_entry = fan_insights_api._SPEND_CACHE.get(key)
        assert fresh_entry is not None
        return got_hist, dict(fresh_entry.hist)

    got_hist, fresh_hist = asyncio.run(_concurrent_delta())
    assert sum(got_hist.values()) == 26, got_hist
    assert got_hist == fresh_hist, (got_hist, fresh_hist)


def case_boot_adds_index():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        ix = {r[1] for r in c.execute("PRAGMA index_list(transactions)")}
    finally:
        c.close()
    assert INDEX in ix, ix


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
    with tempfile.TemporaryDirectory(prefix="ndb_ins_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {INDEX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        assert INDEX in {i["name"] for i in insp.get_indexes("transactions")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        assert INDEX not in {i["name"] for i in insp.get_indexes("transactions")}
        eng.dispose()


_harness.run()
