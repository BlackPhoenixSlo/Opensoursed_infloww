from __future__ import annotations

import contextlib
import contextvars
import sqlite3
import time
from typing import Literal

Outcome = Literal["held", "moved", "refused"]
proven_login: contextvars.ContextVar[bool] = contextvars.ContextVar("proven_login", default=False)
# Owner decision 2026-12-13: a proven platform login takes the Creator; every other Agency's access to it is dropped.
_ACCESS = ("user_accounts", "chatter_account_access", "chatter_folder_access", "employee_account_access",
           "shift_assignments")


def _drop_access_rows(db: sqlite3.Connection, tables: set[str], account_id: str,
                      *, keep_owner: str | None = None) -> None:
    affected: list[tuple[str, str]] = []
    if "chatter_account_access" in tables:
        if keep_owner is None:
            affected = db.execute(
                "SELECT DISTINCT chatter_id, user_id FROM chatter_account_access WHERE account_id = ?",
                (account_id,),
            ).fetchall()
            db.execute('DELETE FROM "chatter_account_access" WHERE account_id = ?', (account_id,))
        else:
            affected = db.execute(
                "SELECT DISTINCT chatter_id, user_id FROM chatter_account_access"
                " WHERE account_id = ? AND user_id != ?",
                (account_id, keep_owner),
            ).fetchall()
            db.execute('DELETE FROM "chatter_account_access" WHERE account_id = ? AND user_id != ?',
                       (account_id, keep_owner))
    if "chatter_folder_access" in tables:
        if keep_owner is not None and "chatter_users" in tables:
            db.execute(
                'DELETE FROM "chatter_folder_access" WHERE account_id = ?'
                ' AND chatter_id NOT IN (SELECT chatter_id FROM chatter_users WHERE user_id = ?)',
                (account_id, keep_owner),
            )
        else:
            db.execute('DELETE FROM "chatter_folder_access" WHERE account_id = ?', (account_id,))
    for t in _ACCESS[3:]:
        if t in tables:
            db.execute(f'DELETE FROM "{t}" WHERE account_id = ?', (account_id,))
    if affected and "chatter_users" in tables:
        for chatter_id, owner_id in affected:
            if db.execute(
                "SELECT 1 FROM chatter_account_access WHERE chatter_id = ? AND user_id = ? LIMIT 1",
                (chatter_id, owner_id),
            ).fetchone() is None:
                db.execute("DELETE FROM chatter_users WHERE chatter_id = ? AND user_id = ?",
                           (chatter_id, owner_id))


def can_take(db: sqlite3.Connection, account_id: str, user_id: str | None, *, take_held: bool) -> bool:
    if not user_id:
        return False
    row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return False
    holders = {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}
    if user_id in holders:
        return True
    return not (holders and (row[0] or not take_held))


def transfer(db: sqlite3.Connection, account_id: str, user_id: str | None, *, take_held: bool) -> Outcome:
    if not user_id:
        return "refused"
    row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return "refused"
    holders = {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}
    if user_id in holders:
        return "held"
    if holders and (row[0] or not take_held):
        return "refused"
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "user_accounts" in tables:
        db.execute('DELETE FROM "user_accounts" WHERE account_id = ?', (account_id,))
    _drop_access_rows(db, tables, account_id, keep_owner=user_id)
    db.execute("INSERT INTO accounts (id, is_active_default) SELECT ?, 0"
               " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = ?)", (account_id, account_id))
    db.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, ?)",
               (user_id, account_id, time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())))
    return "moved"


def drop_others(path: str, account_id: str, user_id: str) -> bool:
    with contextlib.closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None or row[0] or db.execute("SELECT 1 FROM user_accounts WHERE user_id = ? AND account_id = ?",
                                                   (user_id, account_id)).fetchone() is None:
                db.execute("ROLLBACK")
                return False
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            dropped = db.execute("DELETE FROM user_accounts WHERE account_id = ? AND user_id != ?",
                                 (account_id, user_id)).rowcount
            _drop_access_rows(db, tables, account_id, keep_owner=user_id)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    changed()
    return dropped > 0


def changed() -> None:
    import chatter_identity_cache
    import permission_cache
    permission_cache.invalidate()
    chatter_identity_cache.invalidate()
