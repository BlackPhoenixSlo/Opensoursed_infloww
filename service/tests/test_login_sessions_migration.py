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
PREV, MID, REV = "0195_funnel_user_id", "0196_login_sessions", "0197_login_sessions_drop_ip"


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
                    "country", "user_agent", "revoked_at"):
            assert col in names, (col, names)
        assert "ip" not in names, names
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT COUNT(*) FROM login_sessions")).scalar() == 0
            assert con.execute(sa.text("SELECT actors_valid_after FROM users")).scalar() is None
        _alembic(url, command.downgrade, MID)
        assert "ip" in {c["name"] for c in sa.inspect(engine).get_columns("login_sessions")}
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


def case_drops_ip_keeps_rows():
    with tempfile.TemporaryDirectory(prefix="login_sessions_drop_ip_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'a.db'}"
        engine = sa.create_engine(url)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            con.execute(sa.text("CREATE TABLE chatters (id VARCHAR PRIMARY KEY)"))
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
        _alembic(url, command.upgrade, MID)
        with engine.begin() as con:
            con.execute(sa.text("INSERT INTO login_sessions (sid, kind, principal_id, issued_ms, ip, country) "
                                "VALUES ('s1', 'user', 'u1', 1, '203.0.113.9', 'XX')"))
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(engine)
        assert "ip" not in {c["name"] for c in insp.get_columns("login_sessions")}
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT sid, country FROM login_sessions")).all() == [("s1", "XX")]
        assert "uq_login_sessions_principal_issued" in {i["name"] for i in insp.get_indexes("login_sessions")}
        engine.dispose()


def case_boot_catchup_drops_ip_without_alembic():
    from db.schema_catchup import catch_up_schema

    with tempfile.TemporaryDirectory(prefix="login_sessions_catchup_") as tmp:
        engine = sa.create_engine(f"sqlite:///{Path(tmp) / 'a.db'}")
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            con.execute(sa.text("ALTER TABLE login_sessions ADD COLUMN ip VARCHAR"))
            con.execute(sa.text("INSERT INTO login_sessions (sid, kind, principal_id, issued_ms, ip, country) "
                                "VALUES ('s1', 'user', 'u1', 1, '203.0.113.9', 'XX')"))
        catch_up_schema(engine, perf=False)
        insp = sa.inspect(engine)
        assert "ip" not in {c["name"] for c in insp.get_columns("login_sessions")}
        assert "uq_login_sessions_principal_issued" in {i["name"] for i in insp.get_indexes("login_sessions")}
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT sid, principal_id, country FROM login_sessions")).all() == [
                ("s1", "u1", "XX")]
            before = con.execute(sa.text("SELECT sql FROM sqlite_master WHERE tbl_name = 'login_sessions'")).all()
        catch_up_schema(engine, perf=False)
        with engine.connect() as con:
            assert con.execute(sa.text("SELECT sql FROM sqlite_master WHERE tbl_name = 'login_sessions'")).all() == before
            assert con.execute(sa.text("SELECT sid, country FROM login_sessions")).all() == [("s1", "XX")]
        engine.dispose()


_harness.run()
