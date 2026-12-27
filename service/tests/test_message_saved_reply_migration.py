#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from db.engine import init_db  # noqa: E402
from db.models import Base  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0145_account_purges", "0146_message_saved_reply"
INDEX = "ix_messages_saved_reply"
MODEL_INDEX = "ix_messages_script_sales"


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


def _shape(path: Path) -> tuple[bool, str | None]:
    con = sqlite3.connect(path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(messages)")}
        row = con.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (INDEX,)).fetchone()
        return "saved_reply_id" in cols, None if row is None else " ".join(row[0].split())
    finally:
        con.close()


def _old_shape(path: Path) -> str:
    url = f"sqlite:///{path}"
    engine = sa.create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as con:
        con.execute(sa.text(f"DROP INDEX {MODEL_INDEX}"))
        con.execute(sa.text("ALTER TABLE messages DROP COLUMN saved_reply_id"))
    engine.dispose()
    _alembic(url, command.stamp, PREV)
    return url


def _assert_upgraded(path: Path) -> None:
    has_col, index_sql = _shape(path)
    assert has_col, index_sql
    assert index_sql is not None and "(account_id, saved_reply_id)" in index_sql \
        and index_sql.endswith("WHERE saved_reply_id IS NOT NULL"), index_sql


def case_single_head():
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV


def case_upgrade_adds_column_and_partial_index_then_downgrade_drops_both():
    with tempfile.TemporaryDirectory(prefix="message_saved_reply_migration_") as tmp:
        path = Path(tmp) / "old.db"
        url = _old_shape(path)
        assert _shape(path) == (False, None), _shape(path)
        _alembic(url, command.upgrade, REV)
        _assert_upgraded(path)
        _alembic(url, command.downgrade, PREV)
        assert _shape(path) == (False, None), _shape(path)


def _has_model_index(path: Path) -> bool:
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (MODEL_INDEX,)).fetchone() is not None
    finally:
        con.close()


def case_startup_catch_up_swaps_the_narrow_index_then_downgrade_drops_all():
    path = _harness.DB_PATH
    url = _old_shape(path)
    _alembic(url, command.upgrade, REV)
    _assert_upgraded(path)
    asyncio.run(init_db())
    assert _shape(path) == (True, None), _shape(path)
    assert _has_model_index(path)
    _alembic(url, command.upgrade, REV)
    _alembic(url, command.downgrade, PREV)
    assert _shape(path) == (False, None), _shape(path)
    assert not _has_model_index(path)


if __name__ == "__main__":
    _harness.run()
