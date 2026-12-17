from __future__ import annotations

import os
import re
import time
from collections.abc import Hashable
from itertools import chain
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause

from db import engine as db_engine

TTL_S = min(45.0, float(os.environ.get("CHATTERLY_PERMISSION_CACHE_TTL_S", "45")))
SEND_GATE_TTL_S = min(120.0, float(os.environ.get("CHATTERLY_SEND_GATE_CACHE_TTL_S", "60")))
MAX_ENTRIES = 4096
TABLES = frozenset({
    "user_settings",
    "settings_versions",
    "employees",
    "user_accounts",
    "chatter_account_access",
})
_LEAD_SQL = re.compile(r"^(?:--[^\n]*\n|/\*.*?\*/|\s)*", re.DOTALL)
_SQL_NOISE = re.compile(
    r'"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/|\'(?:\'\'|[^\'])*\'',
    re.DOTALL,
)


def _strip_sql_noise(sql: str) -> str:
    return _SQL_NOISE.sub(lambda m: m.group(0) if m.group(0)[0] in ('"', "`", "[") else " ", sql)
_WITH_DML_RE = re.compile(r"\b(?:INSERT|UPDATE|DELETE|REPLACE\s+INTO)\b", re.IGNORECASE)
_WRITE_TABLE_RE = re.compile(
    r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+(?:main\.)?[\"`\[]?(\w+)",
    re.IGNORECASE,
)
_WRITE_START = frozenset({"I", "i", "U", "u", "D", "d", "R", "r"})
_ROLLBACK_TO_RE = re.compile(r"ROLLBACK\s+(?:TRANSACTION\s+)?TO\b", re.IGNORECASE)

_entries: dict[Hashable, tuple[float, Any]] = {}
_gen = 0
_full_reset_gen = 0
_caches: list["TableCache"] = []
_watched_tables: set[str] = set(TABLES)
_conn_stale: dict[int, set[str]] = {}
_observers: list[Any] = []


def register_write_observer(observer: Any) -> None:
    if observer not in _observers:
        _observers.append(observer)


class TableCache:
    __slots__ = ("tables", "max_entries", "ttl_s", "_entries", "_gen")

    def __init__(self, tables: frozenset[str], max_entries: int = MAX_ENTRIES, ttl_s: Any = None):
        self.tables = tables
        self.max_entries = max_entries
        self.ttl_s = ttl_s
        self._entries: dict[Hashable, tuple[float, Any]] = {}
        self._gen = 0
        _caches.append(self)
        _watched_tables.update(tables)

    def _effective_ttl(self) -> float:
        if TTL_S <= 0:
            return 0.0
        if self.ttl_s is None:
            return TTL_S
        val = self.ttl_s() if callable(self.ttl_s) else self.ttl_s
        return float(val) if val and val > 0 else 0.0

    def invalidate(self) -> None:
        self._gen += 1
        self._entries.clear()

    def generation(self) -> int:
        return self._gen

    def get(self, key: tuple) -> Any | None:
        ttl = self._effective_ttl()
        if ttl <= 0:
            return None
        hit = self._entries.get((db_engine.engine.url, *key))
        if hit is None or time.monotonic() - hit[0] >= ttl:
            return None
        return hit[1]

    def store(self, key: tuple, value: Any, gen: int) -> None:
        if self._effective_ttl() <= 0:
            return
        full = (db_engine.engine.url, *key)
        if len(self._entries) >= self.max_entries:
            self._entries.clear()
        self._entries[full] = (time.monotonic(), value)
        if gen != self._gen:
            self._entries.pop(full, None)


def invalidate_local() -> None:
    global _gen
    _gen += 1
    _entries.clear()
    for cache in _caches:
        cache.invalidate()


def invalidate() -> None:
    global _full_reset_gen
    _full_reset_gen += 1
    invalidate_local()
    for obs in _observers:
        if hasattr(obs, "on_invalidate_all"):
            obs.on_invalidate_all()


def invalidate_tables(tables: set[str] | frozenset[str], *, notify_observers: bool = True) -> None:
    global _gen
    if tables & TABLES:
        _gen += 1
        _entries.clear()
    for cache in _caches:
        if tables & cache.tables:
            cache.invalidate()
    if notify_observers:
        for obs in _observers:
            if hasattr(obs, "on_tables_invalidated"):
                obs.on_tables_invalidated(tables)


def full_reset_generation() -> int:
    return _full_reset_gen


def get(key: tuple) -> Any | None:
    if TTL_S <= 0:
        return None
    hit = _entries.get((db_engine.engine.url, *key))
    if hit is None or time.monotonic() - hit[0] >= TTL_S:
        return None
    return hit[1]


def generation() -> int:
    return _gen


# Write first, then re-check generation: an invalidate() during the load must not pin pre-write rows
def store(key: tuple, value: Any, gen: int) -> None:
    if TTL_S <= 0:
        return
    full = (db_engine.engine.url, *key)
    if len(_entries) >= MAX_ENTRIES:
        _entries.clear()
    _entries[full] = (time.monotonic(), value)
    if gen != _gen:
        _entries.pop(full, None)


def session_dirty(session: Session | None, tables: frozenset[str]) -> bool:
    if session is None:
        return False
    for obj in (session, getattr(session, "sync_session", None)):
        if obj is None:
            continue
        info = getattr(obj, "info", None)
        if info:
            stale = info.get("permission_cache_stale_tables")
            if stale and (stale & tables):
                return True
            if (tables & TABLES) and info.get("permission_cache_stale"):
                return True
        if any(
            getattr(o, "__tablename__", None) in tables
            for o in chain(getattr(obj, "new", ()), getattr(obj, "dirty", ()), getattr(obj, "deleted", ()))
        ):
            return True
    return False


def _mark(session: Session, tables: set[str]) -> None:
    stale = session.info.setdefault("permission_cache_stale_tables", set())
    stale.update(tables)
    invalidate_tables(tables, notify_observers=False)


def _mark_conn(conn, tables: set[str]) -> None:
    _conn_stale.setdefault(id(conn), set()).update(tables)
    invalidate_tables(tables, notify_observers=False)


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:
    hit = {t for o in chain(session.new, session.dirty, session.deleted)
           if (t := getattr(o, "__tablename__", None)) in _watched_tables}
    if hit:
        _mark(session, hit)
    for obs in _observers:
        obs.on_after_flush(session)


@event.listens_for(Session, "do_orm_execute")
def _do_orm_execute(state) -> None:
    if state.is_select:
        return
    stmt = state.statement
    if isinstance(stmt, TextClause):
        sql = _LEAD_SQL.sub("", stmt.text, count=1)
        low_head = sql[:8].lower()
        if low_head.startswith(("insert", "update", "delete", "replace")):
            low = sql.lower()
            hit = {t for t in _watched_tables if t in low}
            if hit:
                _mark(state.session, hit)
        elif low_head.startswith("with"):
            cleaned = _strip_sql_noise(sql)
            if _WITH_DML_RE.search(cleaned) is not None:
                low = cleaned.lower()
                hit = {t for t in _watched_tables if t in low}
                if hit:
                    _mark(state.session, hit)
    elif (t := getattr(getattr(stmt, "table", None), "name", None)) in _watched_tables:
        _mark(state.session, {t})
    for obs in _observers:
        obs.on_do_orm_execute(state)


# Again after commit: a read between the write and its commit saw the old rows
@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    if (stale := session.info.pop("permission_cache_stale_tables", None)):
        invalidate_tables(stale, notify_observers=False)
    for obs in _observers:
        obs.on_after_commit(session)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    info = session.info
    nested = session.in_nested_transaction()
    if (stale := info.get("permission_cache_stale_tables") if nested else info.pop("permission_cache_stale_tables", None)):
        invalidate_tables(stale, notify_observers=False)
    for obs in _observers:
        obs.on_after_rollback(session)


@event.listens_for(Engine, "before_cursor_execute")
def _before_cursor_execute(conn, _cursor, statement: str, params, _ctx, many) -> None:
    s = statement.lstrip()
    if not s:
        return
    if s[0] in ("-", "/"):
        s = _LEAD_SQL.sub("", s, count=1)
        if not s:
            return
    c0 = s[0]
    if c0 in _WRITE_START:
        m = _WRITE_TABLE_RE.match(s)
        target = m.group(1).lower() if m is not None else None
        if target is not None and target in _watched_tables:
            _mark_conn(conn, {target})
        for obs in _observers:
            obs.on_before_write_sql(conn, s, target, params, many)
    elif c0 in ("W", "w"):
        cleaned = _strip_sql_noise(s)
        if _WITH_DML_RE.search(cleaned) is not None:
            low = cleaned.lower()
            hit = {t for t in _watched_tables if t in low}
            if hit:
                _mark_conn(conn, hit)
            for obs in _observers:
                obs.on_before_write_sql(conn, s, None, params, many)


@event.listens_for(Engine, "after_cursor_execute")
def _after_cursor_execute(conn, cursor, statement: str, _params, _ctx, _many) -> None:
    cid = id(conn)
    has_pc = cid in _conn_stale
    has_obs = any(obs.has_pending(cid) for obs in _observers)
    if not has_pc and not has_obs:
        return
    s = statement.lstrip()
    if s and s[0] in ("-", "/"):
        s = _LEAD_SQL.sub("", s, count=1)
    head = s[:10].upper()
    is_commit = head.startswith("COMMIT")
    is_rollback = head.startswith("ROLLBACK")
    to_savepoint = is_rollback and _ROLLBACK_TO_RE.match(s) is not None
    if to_savepoint:
        is_rollback = False
    if has_pc and (is_commit or is_rollback or to_savepoint):
        if (stale := _conn_stale.get(cid) if to_savepoint else _conn_stale.pop(cid, None)):
            invalidate_tables(stale, notify_observers=False)
    if has_obs:
        for obs in _observers:
            obs.on_after_cursor_execute(
                conn, cursor, is_commit=is_commit, is_rollback=is_rollback, to_savepoint=to_savepoint,
            )


@event.listens_for(Engine, "commit")
def _on_engine_commit(conn) -> None:
    if (stale := _conn_stale.pop(id(conn), None)):
        invalidate_tables(stale, notify_observers=False)
    for obs in _observers:
        obs.on_engine_commit(conn)


@event.listens_for(Engine, "rollback")
def _on_engine_rollback(conn) -> None:
    if (stale := _conn_stale.pop(id(conn), None)):
        invalidate_tables(stale, notify_observers=False)
    for obs in _observers:
        obs.on_engine_rollback(conn)
