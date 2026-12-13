#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event

import llm_client
from automations import send_followup
from db.engine import engine, get_session, init_db
from db.models import Account, AccountAiConfig, Base, Fan, FollowupState, Message

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0166_ndb_customs_indexes"
REV = "0167_ndb_followup_state_indexes"
MARKED_IX = "ix_followup_state_marked"
COOLDOWN_IX = "ix_followup_state_cooldown"


def _seed() -> str:
    aid = "ndb_fu_whale"
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="FU Whale"))
            s.add(AccountAiConfig(account_id=aid))
            for i in range(1, 251):
                s.add(Fan(
                    account_id=aid, fan_id=i, of_display_name=f"Fan {i}",
                    of_username=f"fan_{i}", lifetime_spend_cents=500 if i <= 5 else 0,
                    total_likes=1,
                ))
                phase = "tracking"
                cd = None
                sent_at = None
                if i == 10:
                    phase = "reply_cooldown"
                    cd = now - timedelta(hours=2)
                elif i == 11:
                    phase = "restart_cooldown"
                    cd = now - timedelta(hours=1)
                elif i == 12:
                    phase = "reply_cooldown"
                    cd = now + timedelta(hours=12)
                elif i == 13:
                    phase = "reply_cooldown"
                    cd = now - timedelta(hours=1)
                    sent_at = now - timedelta(seconds=30)
                s.add(FollowupState(
                    account_id=aid, fan_id=i, phase=phase, cycle=1,
                    cooldown_until=cd, sending_at=sent_at,
                    messages_sent=json.dumps({"1": now.isoformat()}) if i == 11 else "{}",
                ))
            for i in range(1, 6):
                s.add(Message(
                    account_id=aid, fan_id=i, message_id=9000 + i, direction="out",
                    body="hey", created_at=now - timedelta(hours=3),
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
    return aid


AID = _seed()


def _plan(sql: str, params=()) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_marked_and_cooldown_queries_use_partial_indexes():
    marked_sql: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        s = " ".join(stmt.split())
        if s.upper().startswith("SELECT") and "FROM followup_state" in s:
            marked_sql.append((s, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        asyncio.run(send_followup.marked_sends(AID))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert len(marked_sql) == 1, marked_sql
    p_marked = _plan(*marked_sql[0])
    assert any(MARKED_IX in line for line in p_marked), (marked_sql[0][0], p_marked)
    assert not any("TEMP B-TREE" in line for line in p_marked), (marked_sql[0][0], p_marked)


def case_run_loads_only_due_cooldowns_and_eligible_fans():
    fu_selects: list[tuple[str, object]] = []

    def _capture(_conn, _cur, stmt, params, _ctx, _em):
        s = " ".join(stmt.split())
        if s.upper().startswith("SELECT") and "FROM followup_state" in s:
            fu_selects.append((s, params))

    async def _has_key(*_a, **_k):
        return True

    event.listen(engine.sync_engine, "before_cursor_execute", _capture)
    try:
        with patch.object(llm_client, "llm_key_available", _has_key):
            res = asyncio.run(send_followup.run(AID, {"with_image": False, "dry_run": True}, run_id=1))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture)

    assert res["transitioned"] == 2, res
    assert res["eligible"] == 5, res
    assert len(fu_selects) >= 2, fu_selects
    saw_due = False
    saw_fans = False
    for sql, params in fu_selects:
        where = sql.split(" WHERE ", 1)[1] if " WHERE " in sql else ""
        if "cooldown_until" in where:
            saw_due = True
            p_cd = _plan(sql, params)
            assert any(COOLDOWN_IX in line for line in p_cd), (sql, p_cd)
        elif "fan_id IN" in where:
            saw_fans = True
        elif "sending_at IS NOT NULL" in where:
            p_marked = _plan(sql, params)
            assert any(MARKED_IX in line for line in p_marked), (sql, p_marked)
        else:
            raise AssertionError(f"unfiltered full followup_state scan: {sql}")
    assert saw_due and saw_fans, fu_selects

    async def _check_rows():
        async with get_session() as s:
            r10 = await s.get(FollowupState, (AID, 10))
            r11 = await s.get(FollowupState, (AID, 11))
            r12 = await s.get(FollowupState, (AID, 12))
            r13 = await s.get(FollowupState, (AID, 13))
            return r10, r11, r12, r13

    r10, r11, r12, r13 = asyncio.run(_check_rows())
    assert r10.phase == "tracking" and r10.cooldown_until is None, r10.phase
    assert r11.phase == "tracking" and r11.cycle == 2 and r11.messages_sent == "{}", (r11.phase, r11.cycle)
    assert r12.phase == "reply_cooldown" and r12.cooldown_until is not None, r12.phase
    assert r13.phase == "reply_cooldown" and r13.sending_at is not None, r13.phase


def case_boot_adds_indexes():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {MARKED_IX}")
        c.execute(f"DROP INDEX IF EXISTS {COOLDOWN_IX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        ix = {r[1] for r in c.execute("PRAGMA index_list(followup_state)")}
    finally:
        c.close()
    assert MARKED_IX in ix and COOLDOWN_IX in ix, ix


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
    with tempfile.TemporaryDirectory(prefix="ndb_fu_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {MARKED_IX}"))
            con.execute(sa.text(f"DROP INDEX {COOLDOWN_IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        names = {i["name"] for i in insp.get_indexes("followup_state")}
        assert MARKED_IX in names and COOLDOWN_IX in names, names
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        names = {i["name"] for i in insp.get_indexes("followup_state")}
        assert MARKED_IX not in names and COOLDOWN_IX not in names, names
        eng.dispose()


def case_migration_upgrades_legacy_table_without_marker_columns():
    with tempfile.TemporaryDirectory(prefix="ndb_fu_legacy_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'legacy.db'}"
        eng = sa.create_engine(url)
        with eng.begin() as con:
            con.execute(sa.text(
                "CREATE TABLE followup_state ("
                "account_id VARCHAR NOT NULL, "
                "fan_id BIGINT NOT NULL, "
                "phase VARCHAR NOT NULL, "
                "cycle INTEGER NOT NULL, "
                "cooldown_until DATETIME, "
                "messages_sent TEXT NOT NULL, "
                "completed BOOLEAN NOT NULL, "
                "PRIMARY KEY (account_id, fan_id))"
            ))
            con.execute(sa.text(
                "INSERT INTO followup_state (account_id, fan_id, phase, cycle, messages_sent, completed) "
                "VALUES ('legacy_acct', 42, 'tracking', 1, '{}', 0)"
            ))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        cols = {c["name"] for c in insp.get_columns("followup_state")}
        assert "sending_at" in cols and "unconfirmed_at" in cols, cols
        names = {i["name"] for i in insp.get_indexes("followup_state")}
        assert MARKED_IX in names and COOLDOWN_IX in names, names
        with eng.connect() as con:
            row = con.execute(sa.text(
                "SELECT account_id, fan_id, sending_at, unconfirmed_at FROM followup_state"
            )).one()
            assert tuple(row) == ("legacy_acct", 42, None, None), row
        _alembic(url, command.downgrade, PREV)
        names = {i["name"] for i in sa.inspect(eng).get_indexes("followup_state")}
        assert MARKED_IX not in names and COOLDOWN_IX not in names, names
        eng.dispose()


_harness.run()
