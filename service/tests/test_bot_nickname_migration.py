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
from db.models import Base, Fan  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
REV = "0148_bot_nickname"
COLS = (("fans", "nickname_for_bot"), ("account_ai_config", "default_fan_name"))


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


PREV = ScriptDirectory.from_config(_cfg()).get_revision(REV).down_revision


def _alembic(url: str, fn, rev: str) -> None:
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(_cfg(), rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def _shape(path: Path) -> tuple[bool, ...]:
    con = sqlite3.connect(path)
    try:
        return tuple(c in {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t, c in COLS)
    finally:
        con.close()


def _old_shape(path: Path) -> str:
    url = f"sqlite:///{path}"
    engine = sa.create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Fan(account_id="a", fan_id=1, custom_nickname="Tobi"))
        s.commit()
    with engine.begin() as con:
        for t, c in COLS:
            con.execute(sa.text(f"ALTER TABLE {t} DROP COLUMN {c}"))
    engine.dispose()
    _alembic(url, command.stamp, PREV)
    return url


def case_single_head():
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert isinstance(PREV, str), PREV


def case_upgrade_adds_both_columns_then_downgrade_drops_them():
    with tempfile.TemporaryDirectory(prefix="bot_nickname_migration_") as tmp:
        path = Path(tmp) / "old.db"
        url = _old_shape(path)
        assert _shape(path) == (False, False), _shape(path)
        _alembic(url, command.upgrade, REV)
        assert _shape(path) == (True, True), _shape(path)
        _alembic(url, command.downgrade, PREV)
        assert _shape(path) == (False, False), _shape(path)


def case_startup_catch_up_adds_columns_to_existing_db_keeping_rows():
    path = _harness.DB_PATH
    url = _old_shape(path)
    asyncio.run(init_db())
    assert _shape(path) == (True, True), _shape(path)
    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT custom_nickname, nickname_for_bot FROM fans WHERE fan_id = 1").fetchone()
    finally:
        con.close()
    assert row == ("Tobi", None), row
    _alembic(url, command.upgrade, REV)
    assert _shape(path) == (True, True), _shape(path)


if __name__ == "__main__":
    _harness.run()
