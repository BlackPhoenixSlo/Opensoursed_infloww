from __future__ import annotations

import os
import time
from collections.abc import Hashable
from itertools import chain
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause

from db import engine as db_engine

TTL_S = float(os.environ.get("CHATTERLY_PERMISSION_CACHE_TTL_S", "15"))
MAX_ENTRIES = 4096
TABLES = frozenset({"user_settings", "settings_versions", "employees", "user_accounts", "chatter_account_access"})

_entries: dict[Hashable, tuple[float, Any]] = {}
_gen = 0


def invalidate() -> None:
    global _gen
    _gen += 1
    _entries.clear()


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


def _mark(session: Session) -> None:
    session.info["permission_cache_stale"] = True
    invalidate()


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:
    if any(getattr(o, "__tablename__", None) in TABLES
           for o in chain(session.new, session.dirty, session.deleted)):
        _mark(session)


@event.listens_for(Session, "do_orm_execute")
def _do_orm_execute(state) -> None:
    if state.is_select:
        return
    stmt = state.statement
    if isinstance(stmt, TextClause):
        sql = stmt.text.lstrip().lower()
        if sql.startswith(("insert", "update", "delete", "replace")) and any(t in sql for t in TABLES):
            _mark(state.session)
    elif getattr(getattr(stmt, "table", None), "name", None) in TABLES:
        _mark(state.session)


# Again after commit: a read between the write and its commit saw the old rows
@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    if session.info.pop("permission_cache_stale", False):
        invalidate()
