from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from collections.abc import Awaitable, Callable, Hashable
from typing import Any, TypeVar

from db import commit_watch
from db import engine as db_engine
from db.commit_watch import dml_targets

T = TypeVar("T")

MAX_ENTRIES = 4096
_MISS = object()

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_file: tuple[str, int] | None = None
_opened = 0
_version: tuple[int, int] | None = None
_entries: dict[Hashable, tuple[tuple, Any]] = {}
_loading: dict[Hashable, asyncio.Future] = {}
_epoch = 0
_writes: dict[str, int] = {}
_effects: tuple[tuple, dict[str, list], dict[str, list]] | None = None
_reach: dict[tuple[str, bool], frozenset[str]] = {}


def _handle() -> sqlite3.Connection | None:
    global _conn, _file, _opened
    url = db_engine.engine.url
    path = url.database
    if not url.drivername.startswith("sqlite") or not path or path == ":memory:" or path.startswith("file:"):
        return None
    file = (path, os.stat(path).st_ino)
    if _conn is None or _file != file:
        if _conn is not None:
            _conn.close()
            _conn = None
        _conn = sqlite3.connect(path, timeout=0, isolation_level=None, check_same_thread=False)
        _file = file
        _opened += 1
    return _conn


def _peek() -> tuple[int, int] | None:
    try:
        conn = _handle()
        return None if conn is None else (_opened, conn.execute("PRAGMA main.data_version").fetchone()[0])
    except (OSError, sqlite3.Error):
        return None


def version() -> tuple[int, int] | None:
    """Changes with every commit to the main DB by any connection in any process. None: unknown, read the DB."""
    global _version, _epoch
    with _lock:
        now = _peek()
        if now != _version:
            _entries.clear()
            _epoch += 1
            _version = now
        return now


def _load_effects() -> None:
    global _effects
    schema = (_opened, _conn.execute("PRAGMA main.schema_version").fetchone()[0])
    if _effects is not None and _effects[0] == schema:
        return
    names = {n.lower() for n, in _conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
    on_write: dict[str, list] = {n: [] for n in names}
    on_delete: dict[str, list] = {n: [] for n in names}
    for t, body in _conn.execute("SELECT tbl_name, sql FROM main.sqlite_master WHERE type = 'trigger'"):
        on_write.setdefault(t.lower(), []).extend(dml_targets(body[body.upper().index("BEGIN"):]))
    for child in names:
        for fk in _conn.execute(f'PRAGMA main.foreign_key_list("{child}")').fetchall():
            parent, updates, deletes = fk[2].lower(), fk[5], fk[6]
            if parent in names and updates not in ("NO ACTION", "RESTRICT"):
                on_write[parent].append((child, False))
            if parent in names and deletes not in ("NO ACTION", "RESTRICT"):
                on_delete[parent].append((child, deletes == "CASCADE"))
    _reach.clear()
    _effects = (schema, on_write, on_delete)


def _reached(wrote: frozenset[tuple[str, bool]]) -> frozenset[str] | None:
    """Every table those writes can change, through triggers and foreign keys too. None: a table this file has not got."""
    _load_effects()
    _, on_write, on_delete = _effects
    out: set[str] = set()
    for start in wrote:
        found = _reach.get(start)
        if found is None:
            seen, todo = {start}, [start]
            while todo:
                table, deletes = todo.pop()
                if table not in on_write:
                    return None
                for step in (*on_write[table], *(on_delete[table] if deletes else ())):
                    if step not in seen:
                        seen.add(step)
                        todo.append(step)
            found = _reach[start] = frozenset(t for t, _ in seen)
        out |= found
    return frozenset(out)


def _own_commit(conn: commit_watch.Connection, wrote: frozenset[tuple[str, bool]], commit: Callable[[], T]) -> T:
    # SQLite moves a connection's data_version for others' commits only: unchanged, nobody else wrote from `before` to `after`.
    global _version
    held = _held(conn) if conn.file == _file else None
    if held is None:
        return commit()
    with _lock:
        before = _peek()
    out = commit()
    with _lock:
        after = _peek()
        if before is None or after is None or before != _version or _held(conn) != held:
            return out
        try:
            tables = _reached(wrote)
        except Exception:  # noqa: BLE001 — the commit is done; an error here would read as a failed write
            return out
        if tables is not None:
            for t in tables:
                _writes[t] = _writes.get(t, 0) + 1
            _version = after
    return out


def _held(conn: commit_watch.Connection) -> int | None:
    try:
        return conn.data_version()
    except sqlite3.Error:
        return None


commit_watch.on_commit = _own_commit


def _stamp(tables: tuple[str, ...]) -> tuple:
    return (_epoch, *(_writes.get(t, 0) for t in tables))


async def read(key: Hashable, load: Callable[[], Awaitable[T]], tables: tuple[str, ...]) -> T:
    """`load()`'s value, never older than a fresh SELECT: reused until a commit that can change `tables` (every table
    `load` reads). `load` opens its own session."""
    if version() is None:
        return await load()
    stamp = _stamp(tables)
    hit = _entries.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    loop = asyncio.get_running_loop()
    slot = (stamp, key)
    running = _loading.get(slot)
    if running is not None and running.get_loop() is loop:
        value = await asyncio.shield(running)
        if value is not _MISS:
            return value
        return await load()
    mine = _loading[slot] = loop.create_future()
    value = _MISS
    try:
        value = await load()
        with _lock:
            if stamp == _stamp(tables):
                if len(_entries) >= MAX_ENTRIES:
                    _entries.clear()
                _entries[key] = (stamp, value)
        return value
    finally:
        if _loading.get(slot) is mine:
            del _loading[slot]
        mine.set_result(value)
