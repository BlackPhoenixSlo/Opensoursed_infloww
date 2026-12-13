#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402

import db_retention  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, Action, AiDecision, AutomationRun, Base, FanvueWebhookEvent, GrokCall, ScheduledJob,
)

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0182_ndb_vault_items_active_order_index"
REV = "0184_ndb_audit_retention_indexes"
AID = "acct_ndb_audit_ret"

EXPECTED_INDEXES = (
    ("ai_decisions", "ix_ai_decisions_parent"),
    ("ai_decisions", "ix_ai_decisions_test_created"),
    ("fanvue_webhook_events", "ix_fanvue_webhook_applied"),
)


def _plan(sql: str, params=()) -> list[str]:
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def _seed_tables() -> None:
    now = datetime.utcnow()
    old_95 = now - timedelta(days=95)
    old_40 = now - timedelta(days=40)
    old_20 = now - timedelta(days=20)
    old_10 = now - timedelta(days=10)
    fresh = now - timedelta(hours=1)
    async with get_session() as s:
        for m in (AiDecision, GrokCall, Action, AutomationRun, ScheduledJob, FanvueWebhookEvent):
            await s.execute(m.__table__.delete())
        if not await s.get(Account, AID):
            s.add(Account(id=AID))
        await s.flush()

        s.add_all([
            AutomationRun(account_id=AID, kind="gen_info", started_at=old_20 if i < 10 else fresh, status="ok")
            for i in range(500)
        ])
        s.add_all([
            GrokCall(purpose="gen_info", model="m", endpoint="/chat", prompt_json="{}",
                     called_at=old_40 if i < 10 else fresh)
            for i in range(500)
        ])
        s.add_all([
            Action(account_id=AID, action="send", at=old_95 if i < 10 else fresh)
            for i in range(500)
        ])
        s.add_all([
            ScheduledJob(account_id=AID, kind="x", payload_json="{}",
                         run_at=old_10 if i < 10 else fresh, status="done",
                         created_at=old_10 if i < 10 else fresh)
            for i in range(500)
        ])
        s.add_all([
            FanvueWebhookEvent(event_id=f"ev_{i}", account_id=AID, type="msg", raw=b"{}",
                               received_at=old_10 if i < 10 else fresh,
                               applied_at=old_10 if i < 10 else fresh)
            for i in range(500)
        ])

        prev_id = None
        for i in range(10):
            row = AiDecision(
                account_id=AID, fan_id=100 + i, mode="test", trigger_kind="test", trigger_key=f"t_{i}",
                parent_id=prev_id, route="chat", heat=1, route_row="otherwise", question_version="v",
                status="sent", created_at=old_10, updated_at=old_10,
            )
            s.add(row)
            await s.flush()
            prev_id = row.id

        s.add_all([
            AiDecision(
                account_id=AID, fan_id=200 + i, mode="live", trigger_kind="inbound", trigger_key=f"l_old_{i}",
                route="chat", heat=1, route_row="otherwise", question_version="v", status="sent",
                jev_json='{"a":1}', reply_json='{"parts":["hi"]}',
                created_at=old_95 if i < 8 else fresh, updated_at=old_95 if i < 8 else fresh,
            )
            for i in range(500)
        ])
        s.add_all([
            AiDecision(
                account_id=AID, fan_id=200 + i, mode="live", trigger_kind="inbound", trigger_key=f"l_new_{i}",
                route="chat", heat=1, route_row="otherwise", question_version="v", status="sent",
                jev_json='{"a":2}', reply_json='{"parts":["yo"]}', created_at=fresh, updated_at=fresh,
            )
            for i in range(8)
        ])
        await s.commit()

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute("ANALYZE")
        con.commit()
    finally:
        con.close()


async def case_audit_retention_uses_indexes_and_batches():
    await _seed_tables()
    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cursor, statement, parameters, _context, _executemany):
        if statement.lstrip().upper().startswith(("DELETE ", "UPDATE ")):
            captured.append((statement, parameters))

    sync_engine = engine.sync_engine
    sa.event.listen(sync_engine, "before_cursor_execute", _on_exec)
    prev_audit_batch = getattr(db_retention, "_AUDIT_EVICT_BATCH", None)
    prev_json_batch = db_retention._FULL_AI_JSON_BATCH
    if prev_audit_batch is not None:
        db_retention._AUDIT_EVICT_BATCH = 3
    db_retention._FULL_AI_JSON_BATCH = 3
    try:
        res = await db_retention.evict_audit_logs_once()
    finally:
        sa.event.remove(sync_engine, "before_cursor_execute", _on_exec)
        if prev_audit_batch is not None:
            db_retention._AUDIT_EVICT_BATCH = prev_audit_batch
        db_retention._FULL_AI_JSON_BATCH = prev_json_batch

    assert res["automation_runs"] == 10, res
    assert res["grok_calls"] == 10, res
    assert res["scheduled_jobs"] == 10, res
    assert res["actions"] == 10, res
    assert res["ai_decisions"] == 10, res
    assert res["fanvue_webhook_events"] == 10, res
    assert res["ai_decisions_json"] == 8, res

    by_stmt: dict[str, list[tuple[str, object]]] = {}
    for stmt, params in captured:
        head = " ".join(stmt.split()[:3])
        by_stmt.setdefault(head, []).append((stmt, params))

    for tbl in ("automation_runs", "grok_calls", "scheduled_jobs", "actions", "ai_decisions", "fanvue_webhook_events"):
        key = f"DELETE FROM {tbl}"
        assert len(by_stmt.get(key, [])) == 4, (key, len(by_stmt.get(key, [])))
    assert len(by_stmt.get("UPDATE ai_decisions SET", [])) == 3, by_stmt.keys()

    want_ix = {
        "DELETE FROM scheduled_jobs": ("ix_jobs_status_created",),
        "DELETE FROM ai_decisions": ("ix_ai_decisions_test_created", "ix_ai_decisions_parent"),
        "DELETE FROM fanvue_webhook_events": ("ix_fanvue_webhook_applied",),
    }
    for key, needed in want_ix.items():
        stmt, params = by_stmt[key][0]
        plan = _plan(stmt, params)
        joined = " | ".join(plan)
        for ix in needed:
            assert ix in joined, f"{key} missed {ix}: {plan}"
        assert "SCAN " not in joined, f"{key} scanned table: {plan}"
        assert "ANY(" not in joined, f"{key} skip-scanned: {plan}"
        assert "TEMP B-TREE" not in joined, f"{key} built temp b-tree: {plan}"


def _alembic_cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def case_migration_roundtrip_and_single_head():
    script = ScriptDirectory.from_config(_alembic_cfg())
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert script.get_revision(REV).down_revision == PREV

    with tempfile.TemporaryDirectory(prefix="ndb_audit_ret_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'm.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            for tbl, name in EXPECTED_INDEXES:
                con.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))
            con.execute(sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text("DELETE FROM alembic_version"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))

        prior = os.environ.get("CHATTERLY_DB_URL")
        os.environ["CHATTERLY_DB_URL"] = url
        try:
            command.upgrade(_alembic_cfg(), REV)
            insp = sa.inspect(eng)
            for tbl, name in EXPECTED_INDEXES:
                assert name in {i["name"] for i in insp.get_indexes(tbl)}, (tbl, name)
            command.stamp(_alembic_cfg(), PREV)
            command.upgrade(_alembic_cfg(), REV)
            command.downgrade(_alembic_cfg(), PREV)
            insp = sa.inspect(eng)
            for tbl, name in EXPECTED_INDEXES:
                assert name not in {i["name"] for i in insp.get_indexes(tbl)}, (tbl, name)
        finally:
            if prior is None:
                os.environ.pop("CHATTERLY_DB_URL", None)
            else:
                os.environ["CHATTERLY_DB_URL"] = prior
            eng.dispose()


_harness.run(
    case_audit_retention_uses_indexes_and_batches,
    case_migration_roundtrip_and_single_head,
)
