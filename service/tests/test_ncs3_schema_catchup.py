#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import create_engine, event, inspect  # noqa: E402

from db.engine import PERF_DOC_SEQ_INDEX, attach_perf, perf_db_path, perf_doc_seq_index_ok  # noqa: E402
from db.models import Base  # noqa: E402
from db.schema_catchup import catch_up_schema, model_tables, perf_table  # noqa: E402


def _make_seeded_engine():
    path = Path(tempfile.gettempdir()) / f"ncs3_catchup_{uuid.uuid4().hex}.db"
    url = f"sqlite:///{path}"
    perf_db = perf_db_path(url)
    eng = create_engine(url)
    event.listen(eng, "connect", lambda c, _: attach_perf(c, perf_db))
    Base.metadata.create_all(bind=eng, tables=model_tables(True))
    perf_table().metadata.create_all(bind=eng)
    return path, perf_db, eng


def _count_queries(eng, fn):
    n = [0]
    def on_exec(*_a):
        n[0] += 1
    event.listen(eng, "before_cursor_execute", on_exec)
    try:
        res = fn()
    finally:
        event.remove(eng, "before_cursor_execute", on_exec)
    return n[0], res


def case_sqlite_catchup_reflects_in_single_pass_not_per_table():
    path, perf_db, eng = _make_seeded_engine()
    try:
        n_full, added = _count_queries(eng, lambda: catch_up_schema(eng, perf=True))
        n_pre, _ = _count_queries(eng, lambda: catch_up_schema(eng, perf=True, prebuild=True))
        assert added == set(), added
        assert n_full <= 25, f"expected <=25 SQL statements on up-to-date DB, got {n_full}"
        assert n_pre <= 10, f"expected <=10 SQL statements in prebuild mode, got {n_pre}"
    finally:
        eng.dispose()
        _harness.cleanup_db(path)
        if perf_db is not None:
            _harness.cleanup_db(perf_db)


def case_sqlite_catchup_still_repairs_missing_table_column_index_and_drops_retired():
    path, perf_db, eng = _make_seeded_engine()
    try:
        with sqlite3.connect(path) as c:
            c.execute("DROP INDEX IF EXISTS ix_relay_events_at")
            c.execute("ALTER TABLE relay_events DROP COLUMN deadline_at")
            c.execute("DROP TABLE focus_marks")
            c.execute("CREATE INDEX ix_chats_last_msg ON chats (last_message_at)")
            c.commit()
        added = catch_up_schema(eng, perf=True)
        assert ("relay_events", "deadline_at") in added, added
        with sqlite3.connect(path) as c:
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            ixs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            cols = {r[1] for r in c.execute("PRAGMA table_info(relay_events)")}
        assert "focus_marks" in tables
        assert "deadline_at" in cols
        assert "ix_relay_events_at" in ixs
        assert "ix_chats_last_msg" not in ixs, "retired index was not dropped"
    finally:
        eng.dispose()
        _harness.cleanup_db(path)
        if perf_db is not None:
            _harness.cleanup_db(perf_db)


def case_wrong_shape_perf_index_is_rebuilt_when_the_dedupe_fails():
    path, perf_db, eng = _make_seeded_engine()
    failed: list[str] = []

    def _fail_first_dedupe(_conn, _cur, statement, *_a):
        if statement.startswith("DELETE FROM perf_events") and not failed:
            failed.append(statement)
            raise RuntimeError("dedupe failed")

    try:
        with sqlite3.connect(perf_db) as c:
            c.execute(f"DROP INDEX {PERF_DOC_SEQ_INDEX}")
            c.execute(f"CREATE INDEX {PERF_DOC_SEQ_INDEX} ON perf_events (doc_id, seq)")
        assert not perf_doc_seq_index_ok(inspect(eng), "perf")
        event.listen(eng, "before_cursor_execute", _fail_first_dedupe)
        catch_up_schema(eng, perf=True)
        assert len(failed) == 1, "the dedupe never ran"
        assert perf_doc_seq_index_ok(inspect(eng), "perf"), "dropped index was not rebuilt in the same call"
    finally:
        eng.dispose()
        _harness.cleanup_db(path)
        if perf_db is not None:
            _harness.cleanup_db(perf_db)


_harness.run()
