#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from db.models import Base  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0117_full_ai_decisions", "0118_owner_tokens"
LATER = ("access",)


def _shape(path):
    con = sqlite3.connect(path)
    try:
        cols = tuple(r[1] for r in con.execute("PRAGMA table_info(owner_tokens)"))
        idx = tuple(sorted(r[1] for r in con.execute("PRAGMA index_list(owner_tokens)")))
        via = [r for r in con.execute("PRAGMA table_info(actions)") if r[1] == "via"]
        return cols, idx, [(r[1], r[2], r[3]) for r in via]
    finally:
        con.close()


def _alembic(url: str, fn, rev: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(cfg, rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def case_upgrade_and_downgrade():
    with tempfile.TemporaryDirectory(prefix="owner_tokens_migration_") as tmp:
        old, fresh = Path(tmp) / "old.db", Path(tmp) / "fresh.db"
        url = f"sqlite:///{old}"
        engine = sa.create_engine(url)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            con.execute(sa.text("CREATE TABLE actions (id INTEGER PRIMARY KEY, action VARCHAR NOT NULL)"))
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
        _alembic(url, command.upgrade, REV)
        full = sa.create_engine(f"sqlite:///{fresh}")
        Base.metadata.create_all(full)
        got, want = _shape(old), _shape(fresh)
        want = (tuple(c for c in want[0] if c not in LATER), *want[1:])
        assert got[0] == want[0] and got[1] == want[1], (got, want)
        assert got[2] == [("via", "VARCHAR", 0)] == want[2], (got[2], want[2])
        _alembic(url, command.downgrade, PREV)
        assert "owner_tokens" not in sa.inspect(engine).get_table_names()
        assert "via" not in {c["name"] for c in sa.inspect(engine).get_columns("actions")}
        with engine.begin() as con:
            con.execute(sa.text("DROP TABLE actions"))
            con.execute(sa.text("DROP TABLE users"))
        Base.metadata.create_all(engine)
        _alembic(url, command.upgrade, REV)
        assert _shape(old)[0] == want[0] + LATER
        engine.dispose()
        full.dispose()


def case_access_column():
    with tempfile.TemporaryDirectory(prefix="owner_token_access_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'a.db'}"
        engine = sa.create_engine(url)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE owner_tokens (id INTEGER PRIMARY KEY, name VARCHAR(64) NOT NULL)"))
            con.execute(sa.text("INSERT INTO owner_tokens (id, name) VALUES (1, 'old')"))
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text("INSERT INTO alembic_version VALUES ('0185_ndb_funnel_state_fan_index')"))
        _alembic(url, command.upgrade, "0186_owner_token_access")
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT access FROM owner_tokens WHERE id = 1")).scalar() == "full"
        _alembic(url, command.upgrade, "0186_owner_token_access")
        with engine.begin() as con:
            con.execute(sa.text("INSERT INTO owner_tokens (id, name, access) VALUES (2, 'ro', 'read')"))
            con.execute(sa.text("CREATE TABLE ot_null (id INTEGER PRIMARY KEY, name VARCHAR(64) NOT NULL, access VARCHAR(8))"))
            con.execute(sa.text("INSERT INTO ot_null VALUES (1, 'old', 'full'), (2, 'ro', 'read'), (3, 'null_ro', NULL)"))
            con.execute(sa.text("DROP TABLE owner_tokens"))
            con.execute(sa.text("ALTER TABLE ot_null RENAME TO owner_tokens"))
        _alembic(url, command.downgrade, "0185_ndb_funnel_state_fan_index")
        cols = {c["name"] for c in sa.inspect(engine).get_columns("owner_tokens")}
        assert "access" not in cols and "name" in cols, cols
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT id FROM owner_tokens")).scalars().all() == [1], "read-only or NULL key outlived its scope"
        engine.dispose()


_harness.run()
