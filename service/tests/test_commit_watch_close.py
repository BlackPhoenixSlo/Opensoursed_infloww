#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import gc
import os
import sqlite3
import sys
import tempfile

import _harness

from db import commit_watch  # noqa: E402

INSERT = "INSERT INTO t (v) VALUES ('x') RETURNING id"


def _fresh(tmp: str) -> str:
    path = os.path.join(tmp, "x.db")
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    db.close()
    return path


def _rows_once_writable(path: str) -> int:
    other = sqlite3.connect(path, timeout=0.2, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        n = other.execute("SELECT count(*) FROM t").fetchone()[0]
        other.execute("ROLLBACK")
        return n
    finally:
        other.close()


def case_close_frees_the_write_lock_while_a_cursor_is_held(tmp):
    path = _fresh(tmp)
    conn = sqlite3.connect(path, factory=commit_watch.Connection)
    held = conn.execute(INSERT)
    conn.close()
    assert _rows_once_writable(path) == 0
    del held


def case_close_twice_is_quiet(tmp):
    conn = sqlite3.connect(_fresh(tmp), factory=commit_watch.Connection)
    conn.execute(INSERT)
    conn.close()
    conn.close()


def case_a_failed_rollback_still_closes(tmp):
    class Broken(commit_watch.Connection):
        def rollback(self):
            raise sqlite3.OperationalError("disk I/O error")

    conn = sqlite3.connect(_fresh(tmp), factory=Broken)
    conn.execute(INSERT).fetchall()
    conn.close()
    try:
        conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return
    raise AssertionError("still open")


def case_committed_rows_survive_close(tmp):
    path = _fresh(tmp)
    conn = sqlite3.connect(path, factory=commit_watch.Connection)
    conn.execute(INSERT).fetchall()
    conn.commit()
    conn.close()
    assert _rows_once_writable(path) == 1


def case_cancelled_session_writes_free_the_lock_without_gc(tmp):
    from sqlalchemy import text

    from db.engine import engine

    async def write(started: asyncio.Event) -> None:
        async with engine.connect() as c:
            await c.execute(text("SELECT 1"))
            started.set()
            for _ in range(50):
                await c.execute(text(INSERT))

    async def go() -> int:
        stuck = 0
        async with engine.begin() as c:
            await c.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)"))
        for i in range(60):
            started = asyncio.Event()
            task = asyncio.create_task(write(started))
            await started.wait()
            for _ in range(i % 12):
                await asyncio.sleep(0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            del task
            try:
                await asyncio.to_thread(_rows_once_writable, str(_harness.DB_PATH))
            except sqlite3.OperationalError:
                stuck += 1
                gc.collect()
        await engine.dispose()
        return stuck

    gc.disable()
    try:
        stuck = asyncio.run(go())
    finally:
        gc.enable()
    assert stuck == 0, f"{stuck} of 60 cancelled writes kept the lock"


CASES = [v for k, v in list(globals().items()) if k.startswith("case_")]

if __name__ == "__main__":
    bad = 0
    for case in CASES:
        try:
            with tempfile.TemporaryDirectory() as d:
                case(d)
            print(f"[ok] {case.__name__}")
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"[FAIL] {case.__name__}: {type(e).__name__}: {e}")
    sys.exit(1 if bad else 0)
