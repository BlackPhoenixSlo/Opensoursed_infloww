#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402

from db.engine import trim_wal_sync  # noqa: E402


@contextlib.contextmanager
def _big_wal():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "c.db")
        keep = sqlite3.connect(path, isolation_level=None)
        keep.execute("PRAGMA journal_mode=WAL")
        keep.execute("CREATE TABLE t (x)")
        keep.execute("BEGIN")
        keep.executemany("INSERT INTO t VALUES (randomblob(4000))", [()] * 600)
        keep.execute("COMMIT")
        keep.execute("PRAGMA wal_checkpoint(PASSIVE)")
        keep.execute("INSERT INTO t VALUES (1)")
        try:
            yield path
        finally:
            keep.close()


def case_raw_writer_leaves_big_wal_and_trim_truncates_it():
    with _big_wal() as db:
        assert os.path.getsize(db + "-wal") > 2_000_000
        assert trim_wal_sync(db, limit=1_000_000) == (0, 0, 0)
        assert os.path.getsize(db + "-wal") == 0


def case_under_limit_is_left_alone():
    with _big_wal() as db:
        before = os.path.getsize(db + "-wal")
        assert trim_wal_sync(db, limit=before) is None
        assert os.path.getsize(db + "-wal") == before


def case_open_reader_reports_busy_without_waiting():
    with _big_wal() as db, contextlib.closing(sqlite3.connect(db, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM t").fetchone()
        busy, _, _ = trim_wal_sync(db, limit=1_000_000, tries=2)
        assert busy == 1
        assert os.path.getsize(db + "-wal") > 0


_harness.run(
    case_raw_writer_leaves_big_wal_and_trim_truncates_it,
    case_under_limit_is_left_alone,
    case_open_reader_reports_busy_without_waiting,
)
