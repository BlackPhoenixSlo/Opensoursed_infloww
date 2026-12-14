#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401  # MUST be first — binds a throwaway DB (prod-fallback guard)

import asyncio
import sqlite3

_harness.bootstrap()

from db.engine import init_db  # noqa: E402


def _db() -> sqlite3.Connection:
    return sqlite3.connect(str(_harness.DB_PATH))


def _cols() -> set[str]:
    c = _db()
    try:
        return {r[1] for r in c.execute("pragma table_info(owner_tokens)")}
    finally:
        c.close()


def case_startup_adds_access_to_a_live_table_and_old_keys_stay_full() -> None:
    asyncio.run(init_db())
    c = _db()
    try:
        c.execute("ALTER TABLE owner_tokens DROP COLUMN access")
        c.execute("INSERT INTO users (id, username, password) VALUES (990001, 'startup-add', 'x')")
        c.execute(
            "INSERT INTO owner_tokens (user_id, name, token_sha256, hint, created_at, expires_at) "
            "VALUES (990001, 'old key', 'f' || hex(randomblob(31)), 'ifw_...', CURRENT_TIMESTAMP, '2099-01-01 00:00:00')"
        )
        c.commit()
    finally:
        c.close()
    assert "access" not in _cols(), "setup failed: access column survived the DROP"

    asyncio.run(init_db())

    assert "access" in _cols(), "init_db did not add owner_tokens.access to the live table"
    c = _db()
    try:
        got = c.execute("SELECT access FROM owner_tokens WHERE name = 'old key'").fetchone()
    finally:
        c.close()
    assert got == ("full",), f"an existing key must read access 'full', got {got!r}"


def case_a_second_boot_changes_nothing() -> None:
    asyncio.run(init_db())
    assert "access" in _cols()


def case_legacy_read_tokens_revoked_on_startup() -> None:
    c = _db()
    try:
        c.execute(
            "INSERT INTO owner_tokens (user_id, name, token_sha256, hint, created_at, expires_at, access) VALUES "
            "(990001, 'legacy ro', 'a' || hex(randomblob(31)), 'ifw_…1234', CURRENT_TIMESTAMP, '2099-01-01 00:00:00', 'read'),"
            "(990001, 'new ro', 'b' || hex(randomblob(31)), 'ifw_r_…5678', CURRENT_TIMESTAMP, '2099-01-01 00:00:00', 'read'),"
            "(990001, 'full key', 'c' || hex(randomblob(31)), 'ifw_…9999', CURRENT_TIMESTAMP, '2099-01-01 00:00:00', 'full')"
        )
        c.commit()
    finally:
        c.close()

    asyncio.run(init_db())
    c = _db()
    try:
        rows = dict(c.execute("SELECT name, revoked_at IS NOT NULL FROM owner_tokens WHERE user_id = 990001").fetchall())
    finally:
        c.close()
    assert rows["legacy ro"] == 1, rows
    assert rows["new ro"] == 0, rows
    assert rows["full key"] == 0, rows


_harness.run()
