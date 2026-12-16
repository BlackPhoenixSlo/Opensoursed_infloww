#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from db.models import Base  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0195_funnel_user_id", "0196_login_sessions"


def _shape(path):
    con = sqlite3.connect(path)
    try:
        cols = tuple((r[1], r[2], r[3], r[5]) for r in con.execute("PRAGMA table_info(login_sessions)"))
        idx = tuple(sorted((r[1], r[2]) for r in con.execute("PRAGMA index_list(login_sessions)")))
        uniq = tuple(r[2] for r in con.execute("PRAGMA index_info(uq_login_sessions_principal_issued)"))
        actors = tuple(
            [(r[1], r[2], r[3]) for r in con.execute(f"PRAGMA table_info({t})") if r[1] == "actors_valid_after"]
            for t in ("users", "chatters")
        )
        return cols, idx, uniq, actors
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
    with tempfile.TemporaryDirectory(prefix="login_sessions_migration_") as tmp:
        old, fresh = Path(tmp) / "old.db", Path(tmp) / "fresh.db"
        url = f"sqlite:///{old}"
        engine = sa.create_engine(url)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            con.execute(sa.text("CREATE TABLE chatters (id VARCHAR PRIMARY KEY)"))
            con.execute(sa.text("INSERT INTO users VALUES ('u1')"))
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
        _alembic(url, command.upgrade, REV)
        full = sa.create_engine(f"sqlite:///{fresh}")
        Base.metadata.create_all(full)
        got, want = _shape(old), _shape(fresh)
        assert got == want, (got, want)
        assert want[2] == ("kind", "principal_id", "issued_ms"), want[2]
        assert ("uq_login_sessions_principal_issued", 1) in want[1], want[1]
        assert want[3] == ([("actors_valid_after", "DATETIME", 0)],) * 2, want[3]
        names = [c[0] for c in want[0]]
        for col in ("sid", "kind", "principal_id", "issued_ms", "created_at", "last_seen_at",
                    "ip", "country", "user_agent", "revoked_at"):
            assert col in names, (col, names)
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT COUNT(*) FROM login_sessions")).scalar() == 0
            assert con.execute(sa.text("SELECT actors_valid_after FROM users")).scalar() is None
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(engine)
        assert "login_sessions" not in insp.get_table_names()
        for t in ("users", "chatters"):
            assert "actors_valid_after" not in {c["name"] for c in insp.get_columns(t)}, t
        engine.dispose()
        full.dispose()


def case_skips_existing():
    with tempfile.TemporaryDirectory(prefix="login_sessions_exists_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'a.db'}"
        engine = sa.create_engine(url)
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
        _alembic(url, command.upgrade, REV)
        engine.dispose()


_harness.run()
