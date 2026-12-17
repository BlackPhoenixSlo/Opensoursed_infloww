#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import event  # noqa: E402

import automation_executor  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, AutomationRun, Base  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0201_ndb_fans_spend_order_index"
REV = "0202_ndb_retention_boot_indexes"
INDEX = "ix_automation_runs_running"
AID = "ndb_rb_a"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="RB A"))
            for i in range(60):
                s.add(AutomationRun(
                    account_id=AID, kind="scrape_chats",
                    started_at=now - timedelta(hours=i),
                    completed_at=now - timedelta(hours=i) if i > 0 else None,
                    status="running" if i == 0 else "ok",
                    stats_json='{"full_sweep": true}',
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


def case_boot_orphan_reconcile_uses_running_partial_index():
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        asyncio.run(automation_executor._reconcile_orphans())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    run_upd = [(q, p) for q, p in captured if "UPDATE automation_runs" in q and "error_text" in q]
    assert run_upd, captured
    p_run = _plan(run_upd[0][0], run_upd[0][1])
    assert any(INDEX in line for line in p_run), p_run


def case_boot_adds_index_and_migration_roundtrip():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        got = {r[1] for r in c.execute("PRAGMA index_list(automation_runs)")}
        assert INDEX in got, got
    finally:
        c.close()

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads

    with tempfile.TemporaryDirectory(prefix="ndb_rb_mig_") as td:
        url = f"sqlite:///{Path(td) / 'old.db'}"
        e = sa.create_engine(url)
        Base.metadata.create_all(e)
        with e.begin() as conn:
            conn.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX}"))

        prev_url = os.environ.get("CHATTERLY_DB_URL")
        os.environ["CHATTERLY_DB_URL"] = url
        try:
            command.stamp(cfg, PREV)
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("automation_runs")}
            command.downgrade(cfg, PREV)
            assert INDEX not in {i["name"] for i in sa.inspect(e).get_indexes("automation_runs")}
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("automation_runs")}
        finally:
            if prev_url is None:
                os.environ.pop("CHATTERLY_DB_URL", None)
            else:
                os.environ["CHATTERLY_DB_URL"] = prev_url
        e.dispose()


_harness.run(
    case_boot_orphan_reconcile_uses_running_partial_index,
    case_boot_adds_index_and_migration_roundtrip,
)
