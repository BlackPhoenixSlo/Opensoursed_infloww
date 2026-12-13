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
import vault
from db.engine import engine, get_session, init_db
from db.models import Account, Base, MassRun, Message, VaultSend

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0170_ndb_inbox_lookup_indexes"
REV = "0171_ndb_vault_media_stats_indexes"
MSG_IX = "ix_messages_mass_msg"
VS_IX = "ix_vault_sends_stats"
VS_OLD_IX = "ix_vault_sends_media"
AID = "ndb_vs_whale"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="VS Whale"))
            mr = MassRun(id=99, account_id=AID, status="ok", started_at=now)
            s.add(mr)
            await s.flush()
            for i in range(1, 41):
                mid = 5000 + i
                s.add(Message(
                    account_id=AID, fan_id=i, message_id=mid, direction="out",
                    body="ppv", created_at=now - timedelta(minutes=i),
                    mass_run_id=99 if i <= 10 else None,
                ))
                for m_extra in range(1, 20):
                    s.add(Message(
                        account_id=AID, fan_id=i, message_id=mid * 100 + m_extra, direction="in",
                        body="chat", created_at=now - timedelta(minutes=i + m_extra),
                    ))
                s.add(VaultSend(
                    account_id=AID, fan_id=i, media_id=100 + (i % 5), message_id=mid,
                    price_cents=1500 if i % 2 == 0 else 0,
                    was_purchased=(i % 4 == 0),
                    sent_at=now - timedelta(minutes=i),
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


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_vault_media_stats_uses_covering_and_partial_mass_indexes():
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM vault_sends" in stmt:
            captured.append((stmt, params))

    tok = auth._request_user.set(auth.AuthedUser("u-vs", "vs_owner", frozenset({AID})))
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res = asyncio.run(vault.vault_media_stats(account_id=AID))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        auth._request_user.reset(tok)

    assert len(res["by_media"]) == 5, res
    assert sum(v["sent"] for v in res["by_media"].values()) == 30, res
    assert len(captured) == 1, captured
    plan = _plan(captured[0][0], captured[0][1])
    assert any(VS_IX in line and "COVERING" in line for line in plan), plan
    assert any(MSG_IX in line for line in plan), plan
    assert not any("sqlite_autoindex_messages_1" in line for line in plan), plan


def case_boot_adds_indexes():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {MSG_IX}")
        c.execute(f"DROP INDEX IF EXISTS {VS_IX}")
        c.execute(f"CREATE INDEX IF NOT EXISTS {VS_OLD_IX} ON vault_sends (account_id, media_id, sent_at)")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        assert MSG_IX in {r[1] for r in c.execute("PRAGMA index_list(messages)")}
        vs_ix = {r[1] for r in c.execute("PRAGMA index_list(vault_sends)")}
        assert VS_IX in vs_ix and VS_OLD_IX not in vs_ix, vs_ix
    finally:
        c.close()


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
    with tempfile.TemporaryDirectory(prefix="ndb_vs_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {MSG_IX}"))
            con.execute(sa.text(f"DROP INDEX {VS_IX}"))
            con.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {VS_OLD_IX} ON vault_sends (account_id, media_id, sent_at)"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        assert MSG_IX in {i["name"] for i in insp.get_indexes("messages")}
        vs_ix = {i["name"] for i in insp.get_indexes("vault_sends")}
        assert VS_IX in vs_ix and VS_OLD_IX not in vs_ix, vs_ix
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        assert MSG_IX not in {i["name"] for i in insp.get_indexes("messages")}
        vs_ix = {i["name"] for i in insp.get_indexes("vault_sends")}
        assert VS_IX not in vs_ix and VS_OLD_IX in vs_ix, vs_ix
        eng.dispose()


_harness.run()
