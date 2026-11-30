from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import datetime
from pathlib import Path

from sqlalchemy import Table, bindparam, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .engine import engine
from .models import AccountPurge, Base

log = logging.getLogger("of-relay.account_purge")

CHUNK = 5000
TOMBSTONE = "account_purges"

NULL: dict[str, tuple[str, ...]] = {
    "proxies": ("assigned_account_id",),
}
KEEP: dict[str, tuple[str, ...]] = {
    # Pending deletes at the Leak tracker; leak_tracker.tombstone_loop drains them after the Creator is gone.
    "leak_watch_tombstone": ("account_id",),
}
RAW_PURGE: dict[str, tuple[str, ...]] = {
    "send_ops": ("account",),
    "reconcile_peeks": ("account",),
}
RAW_KEEP: dict[str, tuple[str, ...]] = {
    "cell_holds": ("account",),
    "creator_reservations": ("account_id",),
}

_NAMED: dict[str, tuple[str, ...]] = {
    "s4s_requests": ("from_account_id", "to_account_id"),
    "s4s_schedule": ("poster_account_id", "partner_account_id"),
}


def _purge_map() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for t in Base.metadata.sorted_tables:
        if t.name in NULL or t.name in KEEP or t.name == TOMBSTONE:
            continue
        cols = t.info.get("purge_account_cols") or _NAMED.get(t.name) or (("account_id",) if "account_id" in t.c else ())
        if cols:
            out[t.name] = tuple(cols)
    return out


PURGE = _purge_map()

_pending: set[str] = set()
_running: set[str] = set()


def pending(account_id: str) -> bool:
    return str(account_id) in _pending


async def mark(account_id: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(sqlite_insert(AccountPurge).values(account_id=account_id, requested_at=datetime.utcnow())
                           .on_conflict_do_nothing(index_elements=["account_id"]))
    _pending.add(account_id)


async def load_pending() -> list[str]:
    async with engine.connect() as conn:
        ids = [r[0] for r in await conn.execute(text(f"SELECT account_id FROM {TOMBSTONE} ORDER BY requested_at"))]
    _pending.update(ids)
    return ids


async def resume(ids: list[str] | None = None) -> None:
    for aid in ids if ids is not None else await load_pending():
        try:
            await purge_account(aid)
        except Exception:
            log.exception("account purge of %s failed: its rows stay until the next start", aid)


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
        if t.name in NULL or t.name in KEEP or t.name == TOMBSTONE:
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
    pick = text(f'SELECT rowid FROM "{table}" WHERE {where} LIMIT :n')
    act = text(f'{write} WHERE rowid IN :ids').bindparams(bindparam("ids", expanding=True))
    while True:
        async with engine.connect() as conn:
            ids = [r[0] for r in await conn.execute(pick, {"a": aid, "n": CHUNK})]
        if not ids:
            return total
        async with engine.begin() as conn:
            await conn.execute(act, {"ids": ids})
        total += len(ids)
        if len(ids) < CHUNK:
            return total
        await asyncio.sleep(0)


async def _live() -> tuple[set[str], set[str]]:
    async with engine.connect() as conn:
        tables = {r[0] for r in await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        frozen = {r[0] for r in await conn.execute(text(
            "SELECT tbl_name FROM sqlite_master WHERE type='trigger' AND name LIKE 'cell\\_copy\\_ro\\_%\\_delete'"
            " ESCAPE '\\'"))}
    return tables, frozen


async def _pass(aid: str, tables: set[str], frozen: set[str], counts: dict[str, int]) -> None:
    for table, where in plan():
        if table not in tables or table in frozen:
            continue
        for col in _self_refs(table) if table in PURGE else ():
            await _chunked(table, f'({where}) AND "{col}" IS NOT NULL', aid, f'UPDATE "{table}" SET "{col}" = NULL')
        if n := await _chunked(table, where, aid, f'DELETE FROM "{table}"'):
            counts[table] = counts.get(table, 0) + n
    for table, cols in {**NULL, **RAW_PURGE}.items():
        if table not in tables:
            continue
        for col in cols:
            write = f'UPDATE "{table}" SET "{col}" = NULL' if table in NULL else f'DELETE FROM "{table}"'
            if n := await _chunked(table, f'"{col}" = :a', aid, write):
                counts[table] = counts.get(table, 0) + n


async def _held_by_copy(aid: str, frozen: set[str]) -> bool:
    async with engine.connect() as conn:
        for table in sorted(frozen & PURGE.keys()):
            where = " OR ".join(f'"{c}" = :a' for c in PURGE[table])
            if (await conn.execute(text(f'SELECT 1 FROM "{table}" WHERE {where} LIMIT 1'), {"a": aid})).first():
                return True
    return False


async def _drop_account_row(aid: str, frozen: set[str]) -> str:
    if await _held_by_copy(aid, frozen):
        cols = [c.name for c in Base.metadata.tables["accounts"].columns
                if c.nullable and not c.primary_key]
        sets = ", ".join(f'"{c}" = NULL' for c in cols)
        async with engine.begin() as conn:
            await conn.execute(text(f"UPDATE accounts SET {sets}, is_active_default = 0 WHERE id = :a"), {"a": aid})
        return "kept_for_agency_copy"
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM accounts WHERE id = :a"), {"a": aid})
    return "deleted"


def _clear_files(aid: str) -> None:
    if Path(aid).name != aid or aid in ("", ".", ".."):
        return
    import proxies as proxy_registry
    for _ in range(64):
        entry = proxy_registry.get_for_account(aid)
        if entry is None:
            break
        proxy_registry.unbind_account(entry["label"], aid)
    import vault_stills
    for root in (vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR):
        shutil.rmtree(root / aid, ignore_errors=True)


async def _clear_bio_files(aid: str) -> None:
    async with engine.connect() as conn:
        pids = [r[0] for r in await conn.execute(text("SELECT id FROM bio_profiles WHERE account_id = :a"), {"a": aid})]
        lids = [r[0] for r in await conn.execute(
            text("SELECT id FROM bio_links WHERE profile_id IN :p").bindparams(bindparam("p", expanding=True)),
            {"p": pids})] if pids else []
    from bio_pages import files
    for collection, ids in (("profiles", pids), ("links", lids)):
        for rid in ids:
            await files.discard(collection, rid)


async def purge_account(account_id: str) -> dict[str, int] | None:
    aid = str(account_id)
    if aid in _running:
        return None
    _running.add(aid)
    try:
        await asyncio.to_thread(_clear_files, aid)
        await _clear_bio_files(aid)
        tables, frozen = await _live()
        counts: dict[str, int] = {}
        await _pass(aid, tables, frozen, counts)
        await _drop_account_row(aid, frozen)
        # second pass: writers already in flight at removal can land rows after the first
        await _pass(aid, tables, frozen, counts)
        row = await _drop_account_row(aid, frozen)
        async with engine.begin() as conn:
            await conn.execute(text(f"DELETE FROM {TOMBSTONE} WHERE account_id = :a"), {"a": aid})
        _pending.discard(aid)
        log.info("account purge of %s done: %d row(s) over %d table(s), accounts row %s",
                 aid, sum(counts.values()), len(counts), row)
        return counts
    finally:
        _running.discard(aid)
