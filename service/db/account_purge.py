from __future__ import annotations

import asyncio
import contextlib
import contextvars
import fcntl
import hashlib
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import Table, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url

from .engine import engine, sidecar_path, sync_database_url
from .models import AccountPurge, Base

log = logging.getLogger("of-relay.account_purge")

CHUNK = 5000
TOMBSTONE = "account_purges"
_MARKED = f"EXISTS (SELECT 1 FROM {TOMBSTONE} WHERE account_id = :a)"

NULL: dict[str, tuple[str, ...]] = {
    table.name: tuple(
        col.name for col in table.columns
        if col.name not in table.info.get("purge_account_cols", ())
        and any(fk.column.table.name == "accounts" and fk.ondelete == "SET NULL" for fk in col.foreign_keys)
    )
    for table in Base.metadata.sorted_tables
}
NULL = {name: cols for name, cols in NULL.items() if cols}
KEEP: dict[str, tuple[str, ...]] = {
    # Pending deletes at the Leak tracker; leak_tracker.tombstone_loop drains them after the Creator is gone.
    "leak_watch_tombstone": ("account_id",),
    "left_creators": ("account_id",),
    "creator_sales_archive": ("account_id",),
}
RAW_PURGE: dict[str, tuple[str, ...]] = {
    "send_ops": ("account",),
    "reconcile_peeks": ("account",),
    "creator_intake_claims": ("account_id",),
}
RAW_KEEP: dict[str, tuple[str, ...]] = {
    "cell_holds": ("account",),
    "creator_reservations": ("account_id",),
    "creator_links": ("account_id",),
}

_NAMED: dict[str, tuple[str, ...]] = {
    "s4s_requests": ("from_account_id", "to_account_id"),
    "s4s_schedule": ("poster_account_id", "partner_account_id"),
}


def _purge_map() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for t in Base.metadata.sorted_tables:
        if t.name in KEEP or t.name == TOMBSTONE:
            continue
        cols = t.info.get("purge_account_cols") or _NAMED.get(t.name) or (
            ("account_id",) if "account_id" in t.c and "account_id" not in NULL.get(t.name, ()) else ()
        )
        if cols:
            out[t.name] = tuple(cols)
    return out


PURGE = _purge_map()

account_write_lock = asyncio.Lock()
_pending: set[str] = set()
_running: set[str] = set()


def pending(account_id: str) -> bool:
    return str(account_id) in _pending


def running(account_id: str) -> bool:
    return str(account_id) in _running


class AccountWriteConflict(Exception):
    pass


def check_registered(account_id: str) -> None:
    from accounts import is_account

    if not is_account(account_id):
        raise AccountWriteConflict("This Creator is no longer registered")


def _marked_in_db(account_id: str) -> bool:
    url = sync_database_url()
    if not url.startswith("sqlite"):
        return False
    with contextlib.closing(sqlite3.connect(make_url(url).database or ":memory:", timeout=5)) as db:
        return has_mark(db, account_id)


def check_write(account_id: str, *, require_registered: bool = True, resume: bool = False) -> None:
    if (running(account_id) or (not resume and pending(account_id))
            or (not resume and not require_registered and _marked_in_db(account_id))):
        raise AccountWriteConflict("This Creator's data is still being cleared. Try again after cleanup finishes.")
    if require_registered:
        check_registered(account_id)


@asynccontextmanager
async def write_guard(account_id: str, *, require_registered: bool = True, resume: bool = False):
    async with account_write_lock:
        check_write(account_id, require_registered=require_registered, resume=resume)
        yield


@asynccontextmanager
async def marking(account_id: str):
    async with engine.begin() as conn:
        await conn.execute(sqlite_insert(AccountPurge).values(account_id=account_id, requested_at=datetime.utcnow())
                           .on_conflict_do_nothing(index_elements=["account_id"]))
        yield conn
    _pending.add(account_id)


async def mark(account_id: str) -> None:
    async with marking(account_id):
        pass


_ANY = object()


async def clear_mark(account_id: str, requested_at: object = _ANY) -> None:
    same = "" if requested_at is _ANY else " AND requested_at IS :r"
    async with engine.begin() as conn:
        await conn.execute(text(f"DELETE FROM {TOMBSTONE} WHERE account_id = :a{same}"),
                           {"a": account_id, "r": requested_at if same else None})
        left = (await conn.execute(text(f"SELECT 1 FROM {TOMBSTONE} WHERE account_id = :a"), {"a": account_id})).first()
    if left is None:
        _pending.discard(account_id)


async def _mark_stamp(account_id: str) -> object:
    async with engine.connect() as conn:
        return (await conn.execute(text(f"SELECT requested_at FROM {TOMBSTONE} WHERE account_id = :a"),
                                   {"a": account_id})).scalar()


async def _flock(path: str) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                await asyncio.sleep(0.05)
    except BaseException:
        os.close(fd)
        raise


def lock_path(account_id: str) -> str | None:
    side = sidecar_path(".account-purge")
    return None if side is None else str(side / f"{hashlib.sha256(str(account_id).encode()).hexdigest()[:32]}.lock")


_held: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar("purge_locks_held", default=frozenset())


@asynccontextmanager
async def purge_lock(account_id: str):
    aid = str(account_id)
    held = _held.get()
    if aid in held or (path := lock_path(aid)) is None:
        yield
        return
    # flock is per open file: a second fd in this process would wait on our own lock forever.
    fd = await _flock(path)
    token = _held.set(held | {aid})
    try:
        yield
    finally:
        _held.reset(token)
        os.close(fd)


async def still_marked(account_id: str) -> bool:
    async with engine.connect() as conn:
        row = (await conn.execute(text(f"SELECT 1 FROM {TOMBSTONE} WHERE account_id = :a"), {"a": account_id})).first()
    if row is None:
        _pending.discard(account_id)
    return row is not None


def unmarked_sql() -> str:
    return f"account_id NOT IN (SELECT account_id FROM {TOMBSTONE})"


def has_mark(db, account_id: str) -> bool:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TOMBSTONE,)).fetchone():
        return False
    return db.execute(f"SELECT 1 FROM {TOMBSTONE} WHERE account_id = ?", (account_id,)).fetchone() is not None


async def load_pending() -> list[str]:
    async with engine.connect() as conn:
        ids = [r[0] for r in await conn.execute(text(f"SELECT account_id FROM {TOMBSTONE} ORDER BY requested_at"))]
    _pending.update(ids)
    return ids


async def reload_pending() -> list[str]:
    before = set(_pending)
    ids = await load_pending()
    _pending.difference_update(before - set(ids))
    return ids


def _scoped(table: Table, memo: dict[str, str | None]) -> str | None:
    if table.name in memo:
        return memo[table.name]
    memo[table.name] = None
    if table.name in PURGE:
        where = " OR ".join(f'"{c}" = :a' for c in PURGE[table.name])
    else:
        parts = []
        for fk in table.foreign_key_constraints:
            if len(fk.elements) != 1 or fk.ondelete == "SET NULL":
                continue
            parent = fk.referred_table
            if parent is table or (inner := _scoped(parent, memo)) is None:
                continue
            el = fk.elements[0]
            parts.append(f'"{el.parent.name}" IN (SELECT "{el.column.name}" FROM "{parent.name}" WHERE {inner})')
        where = " OR ".join(parts) or None
    memo[table.name] = where
    return where


def plan() -> list[tuple[str, str]]:
    memo: dict[str, str | None] = {}
    out = []
    for t in reversed(Base.metadata.sorted_tables):
        if t.name in KEEP or t.name == TOMBSTONE:
            continue
        if (where := _scoped(t, memo)) is not None:
            out.append((t.name, where))
    return out


def _self_refs(table: str) -> list[str]:
    t = Base.metadata.tables[table]
    return [fk.parent.name for fk in t.foreign_keys
            if fk.column.table is t and fk.ondelete not in ("CASCADE", "SET NULL")]


async def _chunked(table: str, where: str, aid: str, write: str) -> int:
    total = 0
    act = text(f'{write} WHERE rowid IN (SELECT rowid FROM "{table}" WHERE {where} LIMIT :n)')
    while True:
        async with engine.begin() as conn:
            result = await conn.execute(act, {"a": aid, "n": CHUNK})
        total += result.rowcount
        if result.rowcount < CHUNK:
            return total
        await asyncio.sleep(0)


async def _live() -> tuple[set[str], set[str]]:
    async with engine.connect() as conn:
        schemas = [r[1] for r in await conn.execute(text("PRAGMA database_list")) if r[1] != "temp"]
        tables = {r[0] for s in schemas
                  for r in await conn.execute(text(f'SELECT name FROM "{s}".sqlite_master WHERE type=\'table\''))}
        frozen = {r[0] for r in await conn.execute(text(
            "SELECT tbl_name FROM sqlite_master WHERE type='trigger' AND name LIKE 'cell\\_copy\\_ro\\_%\\_delete'"
            " ESCAPE '\\'"))}
    return tables, frozen


async def _pass(aid: str, tables: set[str], frozen: set[str], counts: dict[str, int]) -> None:
    for table, where in plan():
        if table not in tables or table in frozen:
            continue
        where = f"({where}) AND {_MARKED}"
        for col in _self_refs(table) if table in PURGE else ():
            await _chunked(table, f'({where}) AND "{col}" IS NOT NULL', aid, f'UPDATE "{table}" SET "{col}" = NULL')
        if n := await _chunked(table, where, aid, f'DELETE FROM "{table}"'):
            counts[table] = counts.get(table, 0) + n
    for table, cols in {**NULL, **RAW_PURGE}.items():
        if table not in tables or table in frozen:
            continue
        for col in cols:
            write = f'UPDATE "{table}" SET "{col}" = NULL' if table in NULL else f'DELETE FROM "{table}"'
            if n := await _chunked(table, f'"{col}" = :a AND {_MARKED}', aid, write):
                counts[table] = counts.get(table, 0) + n


async def _held_by_copy(aid: str, frozen: set[str]) -> bool:
    async with engine.connect() as conn:
        for table in sorted(frozen & (PURGE.keys() | NULL.keys())):
            where = " OR ".join(f'"{c}" = :a' for c in PURGE.get(table, ()) + NULL.get(table, ()))
            if (await conn.execute(text(f'SELECT 1 FROM "{table}" WHERE {where} LIMIT 1'), {"a": aid})).first():
                return True
    return False


async def _drop_account_row(aid: str, frozen: set[str]) -> str:
    if await _held_by_copy(aid, frozen):
        cols = [c.name for c in Base.metadata.tables["accounts"].columns
                if c.nullable and not c.primary_key]
        sets = ", ".join(f'"{c}" = NULL' for c in cols)
        async with engine.begin() as conn:
            await conn.execute(text(f"UPDATE accounts SET {sets}, is_active_default = 0 WHERE id = :a AND {_MARKED}"),
                               {"a": aid})
        return "kept_for_agency_copy"
    async with engine.begin() as conn:
        await conn.execute(text(f"DELETE FROM accounts WHERE id = :a AND {_MARKED}"), {"a": aid})
    return "deleted"


async def purge_account(account_id: str, *, final_sweep_delay: float) -> dict[str, int] | None:
    aid = str(account_id)
    if aid in _running:
        return None
    _running.add(aid)
    try:
        async with purge_lock(aid):
            return await _purge(aid, final_sweep_delay)
    finally:
        _running.discard(aid)


async def _purge(aid: str, final_sweep_delay: float) -> dict[str, int]:
    stamp = await _mark_stamp(aid)
    tables, frozen = await _live()
    counts: dict[str, int] = {}
    await _pass(aid, tables, frozen, counts)
    await _drop_account_row(aid, frozen)
    if final_sweep_delay and pending(aid):
        await asyncio.sleep(final_sweep_delay)
    await _pass(aid, tables, frozen, counts)
    row = await _drop_account_row(aid, frozen)
    import platforms
    await asyncio.to_thread(platforms.forget_account, aid)
    await clear_mark(aid, stamp)
    if counts:
        import chatter_identity_cache
        import permission_cache
        permission_cache.invalidate()
        chatter_identity_cache.invalidate()
    log.info("account purge of %s done: %d row(s) over %d table(s), accounts row %s",
             aid, sum(counts.values()), len(counts), row)
    return counts
