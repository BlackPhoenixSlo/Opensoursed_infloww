from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from typing import Annotated

from pydantic import Field, StrictInt
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection

TABLE = "creator_links"
LinkGen = Annotated[StrictInt, Field(ge=0, le=2 ** 62)]
_GET = f"SELECT gen FROM {TABLE} WHERE account_id = :a"
_RAISE = (f"INSERT INTO {TABLE} (account_id, gen) VALUES (:a, :g)"
          " ON CONFLICT (account_id) DO UPDATE SET gen = max(gen, excluded.gen)")


def connect(path: str | None = None) -> sqlite3.Connection:
    if path is None:
        from db.engine import sync_database_url
        path = make_url(sync_database_url()).database
    return sqlite3.connect(path, timeout=30, isolation_level=None)


def install(sync_url: str) -> None:
    with contextlib.closing(connect(make_url(sync_url).database)) as db:
        db.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (account_id TEXT PRIMARY KEY, gen INTEGER NOT NULL)")


def as_gen(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def newer_than(gen: int | None, other: int | None) -> bool:
    return gen is not None and (other is None or gen > other)


@contextlib.contextmanager
def _using(db: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if db is not None:
        yield db
        return
    with contextlib.closing(connect()) as own:
        yield own


def get(account_id: str, db: sqlite3.Connection | None = None) -> int | None:
    with _using(db) as db:
        row = db.execute(_GET, {"a": account_id}).fetchone()
    return row[0] if row else None


def bump(db: sqlite3.Connection, account_id: str) -> None:
    db.execute(f"INSERT INTO {TABLE} (account_id, gen) VALUES (?, 1)"
               " ON CONFLICT (account_id) DO UPDATE SET gen = gen + 1", (account_id,))


def raise_to(account_id: str, gen: object, db: sqlite3.Connection | None = None) -> None:
    if (gen := as_gen(gen)) is not None:
        with _using(db) as db:
            db.execute(_RAISE, {"a": account_id, "g": gen})


async def raise_and_get(conn: AsyncConnection, account_id: str, gen: int | None) -> int | None:
    if gen is not None:
        await conn.execute(text(_RAISE), {"a": account_id, "g": gen})
    return (await conn.execute(text(_GET), {"a": account_id})).scalar()
