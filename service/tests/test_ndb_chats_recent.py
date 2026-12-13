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
import server
from db.engine import engine, get_session, init_db
from db.models import Account, Base, Chat, Fan

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0168_ndb_tx_spend_index"
REV = "0169_ndb_chats_recent_index"
INDEX = "ix_chats_account_last_msg"
OLD_INDEX = "ix_chats_last_msg"
ACCTS = [f"ndb_cr_{i}" for i in range(1, 6)]


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            for a_i, aid in enumerate(ACCTS):
                s.add(Account(id=aid, nickname=f"Recent {a_i}"))
                for j in range(1, 121):
                    fid = a_i * 10000 + j
                    s.add(Fan(account_id=aid, fan_id=fid, of_display_name=f"Fan {fid}", of_username=f"u{fid}"))
                    s.add(Chat(
                        account_id=aid,
                        fan_id=fid,
                        last_message_id=fid * 10,
                        last_message_at=None if j == 120 else now - timedelta(minutes=j * 5 + a_i),
                        last_message_preview=f"hi {fid}",
                        unread_count=1 if j <= 3 else 0,
                        hidden_locally=(j == 1),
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


def case_single_and_multi_account_plans_use_partial_index_without_temp_sort():
    p_single = _plan(
        "SELECT chats.account_id, chats.fan_id, chats.last_message_id, chats.last_message_at "
        "FROM chats LEFT OUTER JOIN fans ON fans.account_id = chats.account_id AND fans.fan_id = chats.fan_id "
        "WHERE chats.hidden_locally = 0 AND chats.account_id = ? "
        "ORDER BY chats.last_message_at DESC NULLS LAST LIMIT 25",
        (ACCTS[0],),
    )
    assert any(INDEX in line for line in p_single), p_single
    assert not any("TEMP B-TREE FOR ORDER BY" in line for line in p_single), p_single

    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM chats" in stmt or "chats.last_message_at" in stmt:
            captured.append((stmt, params))

    tok = auth._request_user.set(auth.AuthedUser("u-cr", "cr_owner", frozenset(ACCTS)))
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res_one = asyncio.run(server.admin_chats_recent(limit=10, account_id=ACCTS[0]))
        res_all = asyncio.run(server.admin_chats_recent(limit=15, account_id=None))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        auth._request_user.reset(tok)

    assert len(res_one["list"]) == 10, len(res_one["list"])
    assert all(r["__accountId"] == ACCTS[0] for r in res_one["list"])
    assert not any(int(r["withUser"]["id"]) == 1 for r in res_one["list"]), "hidden chat leaked"
    ts_one = [r["lastMessage"]["createdAt"] for r in res_one["list"]]
    assert ts_one == sorted(ts_one, reverse=True), ts_one

    assert len(res_all["list"]) == 15, len(res_all["list"])
    ts_all = [r["lastMessage"]["createdAt"] for r in res_all["list"]]
    assert ts_all == sorted(ts_all, reverse=True), ts_all
    assert len({r["__accountId"] for r in res_all["list"]}) == 5

    assert len(captured) == 2, captured
    p_one = _plan(captured[0][0], tuple(captured[0][1]) if isinstance(captured[0][1], (list, tuple)) else ())
    assert any(INDEX in line for line in p_one), p_one
    assert not any("TEMP B-TREE FOR ORDER BY" in line for line in p_one), p_one

    p_all = _plan(captured[1][0], tuple(captured[1][1]) if isinstance(captured[1][1], (list, tuple)) else ())
    assert sum(1 for line in p_all if INDEX in line) == len(ACCTS), p_all
    assert not any("sqlite_autoindex_chats_1" in line for line in p_all), p_all


def case_boot_adds_index():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.execute(f"CREATE INDEX IF NOT EXISTS {OLD_INDEX} ON chats (last_message_at)")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        ix = {r[1] for r in c.execute("PRAGMA index_list(chats)")}
    finally:
        c.close()
    assert INDEX in ix and OLD_INDEX not in ix, ix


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
    with tempfile.TemporaryDirectory(prefix="ndb_cr_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {INDEX}"))
            con.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {OLD_INDEX} ON chats (last_message_at)"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        ixs = {i["name"] for i in insp.get_indexes("chats")}
        assert INDEX in ixs and OLD_INDEX not in ixs, ixs
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        ixs = {i["name"] for i in insp.get_indexes("chats")}
        assert INDEX not in ixs and OLD_INDEX in ixs, ixs
        eng.dispose()


_harness.run()
