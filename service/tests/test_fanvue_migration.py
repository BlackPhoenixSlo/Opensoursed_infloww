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
from alembic.script import ScriptDirectory  # noqa: E402
from db.models import Base  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0156_employee_deleted_at", "0157_fanvue_ids"
HEAD = "head"
TABLES = ("fanvue_ids", "fanvue_webhook_events")


def _shape(path):
    con = sqlite3.connect(path)
    try:
        out = {}
        for t in TABLES:
            cols = tuple((r[1], r[2].upper(), r[3], r[5]) for r in con.execute(f"PRAGMA table_info({t})"))
            idx = sorted(
                (r[2], tuple(c[2] for c in con.execute(f"PRAGMA index_info('{r[1]}')")))
                for r in con.execute(f"PRAGMA index_list({t})"))
            out[t] = (cols, idx)
        return out
    finally:
        con.close()


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _alembic(url: str, fn, rev: str) -> None:
    cfg = _cfg()
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(cfg, rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def case_single_head():
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV


def case_upgrade_to_head_matches_create_all_and_downgrades():
    with tempfile.TemporaryDirectory(prefix="fanvue_migration_") as tmp:
        old, fresh = Path(tmp) / "old.db", Path(tmp) / "fresh.db"
        url = f"sqlite:///{old}"
        engine = sa.create_engine(url)
        with engine.begin() as con:
            con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
        _alembic(url, command.upgrade, HEAD)
        full = sa.create_engine(f"sqlite:///{fresh}")
        Base.metadata.create_all(full)
        got, want = _shape(old), _shape(fresh)
        assert got == want, (got, want)
        ids_cols, ids_idx = got["fanvue_ids"]
        assert [c[0] for c in ids_cols] == ["account_id", "kind", "uuid", "alias", "tombstoned_at", "note_block"], ids_cols
        assert [c for c in ids_cols if c[0] == "alias"] == [("alias", "BIGINT", 1, 0)], ids_cols
        assert {cols for unique, cols in ids_idx if unique} == {
            ("account_id", "kind", "uuid"), ("account_id", "kind", "alias"), ("account_id", "alias")}, ids_idx
        ev_cols, _ = got["fanvue_webhook_events"]
        assert [(c[0], c[3]) for c in ev_cols] == [
            ("event_id", 1), ("account_id", 0), ("type", 0), ("raw", 0), ("received_at", 0), ("applied_at", 0)], ev_cols
        _alembic(url, command.downgrade, PREV)
        assert not set(TABLES) & set(sa.inspect(engine).get_table_names())
        Base.metadata.create_all(engine)
        _alembic(url, command.upgrade, HEAD)
        assert _shape(old) == want
        engine.dispose()
        full.dispose()


_harness.run()
