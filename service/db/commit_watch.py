from __future__ import annotations

import functools
import os
import re
import sqlite3
from collections.abc import Callable
from typing import Any

ANY = ("*", True)
_COMMIT = object()
_ROLLBACK = object()
_NAME = r"[\"`\[]?([A-Za-z_]\w*)[\"`\]]?"
_DML = re.compile(rf"(INSERT|UPDATE|DELETE|REPLACE)(\s+OR\s+\w+)?(?:\s+INTO|\s+FROM)?\s+(?:{_NAME}\s*\.\s*)?(?!SET\b){_NAME}", re.I)
_DML_WORD = re.compile(r"\b(?:INSERT|UPDATE|DELETE|REPLACE)\b", re.I)
_READS = ("SELECT", "PRAGMA", "EXPLAIN", "BEGIN", "SAVEPOINT", "RELEASE", "VALUES")

on_commit: Callable[["Connection", frozenset, Callable[[], Any]], Any] | None = None


def dml_targets(sql: str) -> frozenset[tuple[str, bool]]:
    return frozenset((m[4].lower(), _deletes(m)) for m in _DML.finditer(sql) if (m[3] or "main").lower() == "main")


def _deletes(m: re.Match) -> bool:
    return m[1].upper() in ("DELETE", "REPLACE") or "REPLACE" in (m[2] or "").upper()


@functools.lru_cache(maxsize=4096)
def classify(sql: str):
    """None: writes no main table. `ANY` when the target is not certain."""
    head = sql.lstrip()
    word = re.match(r"[A-Za-z]*", head)[0].upper()
    if word in _READS or (word == "WITH" and not _DML_WORD.search(head)):
        return None
    if word in ("COMMIT", "END"):
        return _COMMIT
    if word == "ROLLBACK":
        return None if re.match(r"ROLLBACK\s+(TRANSACTION\s+)?TO\b", head, re.I) else _ROLLBACK
    m = _DML.match(head)
    if m is None:
        return frozenset((ANY,))
    if m[3] and m[3].lower() != "main":
        return None
    return frozenset(((m[4].lower(), _deletes(m)),))


class Cursor(sqlite3.Cursor):
    def execute(self, sql, *a):
        return self.connection.watched(super().execute, sql, *a)

    def executemany(self, sql, *a):
        return self.connection.watched(super().executemany, sql, *a)

    def executescript(self, sql):
        self.connection.wrote.add(ANY)
        return super().executescript(sql)


class Connection(sqlite3.Connection):
    def __init__(self, database, *a, **k):
        super().__init__(database, *a, **k)
        self.wrote: set[tuple[str, bool]] = set()
        try:
            self.file = (str(database), os.stat(database).st_ino)
        except (OSError, TypeError, ValueError):
            self.file = None

    def cursor(self, factory=Cursor):
        return super().cursor(factory)

    def data_version(self) -> int:
        return self.execute("PRAGMA main.data_version").fetchone()[0]

    def watched(self, real, sql, *a):
        what = classify(sql)
        if what is None:
            return real(sql, *a)
        if what is _ROLLBACK:
            out = real(sql, *a)
            self.wrote.clear()
            return out
        if what is not _COMMIT:
            self.wrote |= what
            if self.in_transaction or self.isolation_level is not None:
                out = real(sql, *a)
                if not self.in_transaction:
                    self.wrote.clear()
                return out
            if "RETURNING" in sql.upper():
                # SQLite commits this one only once its rows are fetched, after this call.
                self.wrote.add(ANY)
                return real(sql, *a)
        return self._committing(lambda: real(sql, *a))

    def commit(self):
        return self._committing(super().commit)

    def rollback(self):
        super().rollback()
        self.wrote.clear()

    def close(self):
        # A cancelled task's cursor keeps the handle open, and with it the write lock, until gc: end the transaction here.
        try:
            if self.in_transaction:
                self.rollback()
        except sqlite3.Error:
            pass
        finally:
            super().close()

    def _committing(self, run):
        if on_commit is None or self.file is None or not self.wrote or ANY in self.wrote:
            out = run()
        else:
            out = on_commit(self, frozenset(self.wrote), run)
        self.wrote.clear()
        return out
