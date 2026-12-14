from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import sqlite3
import sys
import time
from collections.abc import Iterable
from typing import Literal

log = logging.getLogger(__name__)
Outcome = Literal["held", "moved", "refused"]
proven_login: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("proven_login", default=None)
# Owner decision 2026-12-13: a proven platform login takes the Creator; every other Agency's access to it is dropped.
_ACCESS = ("user_accounts", "chatter_account_access", "chatter_folder_access", "employee_account_access",
           "shift_assignments")


class CreatorMoved(RuntimeError):
    def __init__(self, message: str, account_id: str, *, ready: bool = True):
        super().__init__(message)
        self.account_id = account_id
        self.ready = ready


def set_proven(platform: str, account_id: str) -> contextvars.Token[tuple[str, str] | None]:
    return proven_login.set((platform, str(account_id)))


def is_proven(platform: str, account_id: str) -> bool:
    return proven_login.get() == (platform, str(account_id))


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
    if "employee_account_access" in tables:
        if keep_owner is not None and "employees" in tables:
            db.execute(
                'DELETE FROM "employee_account_access" WHERE account_id = ?'
                ' AND employee_id NOT IN (SELECT id FROM employees WHERE user_id = ?)',
                (account_id, keep_owner),
            )
        else:
            db.execute('DELETE FROM "employee_account_access" WHERE account_id = ?', (account_id,))
    if "shift_assignments" in tables:
        if keep_owner is not None and "shifts" in tables:
            db.execute(
                'DELETE FROM "shift_assignments" WHERE account_id = ?'
                ' AND shift_id NOT IN (SELECT id FROM shifts WHERE agency_user_id = ?)',
                (account_id, keep_owner),
            )
        else:
            db.execute('DELETE FROM "shift_assignments" WHERE account_id = ?', (account_id,))
    if "link_shares" in tables:
        now_iso = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        if keep_owner is None:
            db.execute(
                'UPDATE "link_shares" SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL',
                (now_iso, account_id),
            )
        else:
            db.execute(
                'UPDATE "link_shares" SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL'
                ' AND (created_by IS NULL OR created_by != ?)',
                (now_iso, account_id, keep_owner),
            )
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


def holders_of(path: str, account_id: str) -> set[str]:
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "user_accounts" not in tables:
            return set()
        return {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}


def can_paste(path: str, account_id: str, user_id: str | None) -> bool:
    if not user_id:
        return True
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "users" not in tables or "user_accounts" not in tables:
            return True
        holders = {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}
        if not holders or user_id in holders:
            return True
        row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and row[0])


def transfer_displaced(db: sqlite3.Connection, account_id: str, user_id: str | None,
                       *, take_held: bool) -> tuple[Outcome, list[str]]:
    if not user_id:
        return "refused", []
    row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return "refused", []
    is_admin = bool(row[0])
    holders = {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}
    others = sorted(holders - {user_id})
    if user_id in holders:
        if not others or is_admin or not take_held:
            return "held", []
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        db.execute('DELETE FROM "user_accounts" WHERE account_id = ? AND user_id != ?', (account_id, user_id))
        _drop_access_rows(db, tables, account_id, keep_owner=user_id)
        return "moved", others
    if holders and (is_admin or not take_held):
        return "refused", []
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "user_accounts" in tables:
        db.execute('DELETE FROM "user_accounts" WHERE account_id = ?', (account_id,))
    _drop_access_rows(db, tables, account_id, keep_owner=user_id)
    db.execute("INSERT INTO accounts (id, is_active_default) SELECT ?, 0"
               " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = ?)", (account_id, account_id))
    db.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, ?)",
               (user_id, account_id, time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())))
    return "moved", others


def transfer(db: sqlite3.Connection, account_id: str, user_id: str | None, *, take_held: bool) -> Outcome:
    return transfer_displaced(db, account_id, user_id, take_held=take_held)[0]


def link_or_takeover(path: str, account_id: str, user_id: str,
                     *, proven: bool) -> tuple[Outcome, list[str], bool]:
    with contextlib.closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                db.execute("ROLLBACK")
                return "refused", [], False
            holders = {r[0] for r in db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (account_id,))}
            if row[0]:
                newly_linked = user_id not in holders
                if newly_linked:
                    db.execute("INSERT INTO accounts (id, is_active_default) SELECT ?, 0"
                               " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = ?)", (account_id, account_id))
                    db.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, ?)",
                               (user_id, account_id, time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())))
                    db.execute("COMMIT")
                else:
                    db.execute("ROLLBACK")
                return "held", [], newly_linked
            was_holder = user_id in holders
            outcome, displaced = transfer_displaced(db, account_id, user_id, take_held=proven)
            if outcome == "moved":
                db.execute("COMMIT")
                return "moved", displaced, not was_holder
            db.execute("ROLLBACK")
            return outcome, [], False
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def drop_others(path: str, account_id: str, user_id: str) -> bool:
    displaced: list[str] = []
    with contextlib.closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None or row[0] or db.execute("SELECT 1 FROM user_accounts WHERE user_id = ? AND account_id = ?",
                                                   (user_id, account_id)).fetchone() is None:
                db.execute("ROLLBACK")
                return False
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            displaced = [r[0] for r in db.execute(
                "SELECT user_id FROM user_accounts WHERE account_id = ? AND user_id != ?",
                (account_id, user_id),
            ).fetchall()]
            dropped = db.execute("DELETE FROM user_accounts WHERE account_id = ? AND user_id != ?",
                                 (account_id, user_id)).rowcount
            _drop_access_rows(db, tables, account_id, keep_owner=user_id)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    changed(displaced=displaced)
    return dropped > 0


def changed(*, displaced: Iterable[str] = (), linked_user: str | None = None) -> None:
    import chatter_identity_cache
    import permission_cache
    permission_cache.invalidate()
    chatter_identity_cache.invalidate()
    out = [u for u in dict.fromkeys(displaced) if u]
    if not out and not linked_user:
        return
    try:
        import events
    except Exception:  # noqa: BLE001
        return
    for uid in out:
        events.publish_state("assignment_changed", agency=uid)
        events.publish_state("permissions_changed", agency=uid)
    if linked_user:
        events.publish_state("assignment_changed", agency=linked_user)


async def cleanup_displaced(account_id: str, displaced: Iterable[str]) -> None:
    out = [u for u in dict.fromkeys(displaced) if u]
    if not out:
        return
    import leak_tracker
    import notifications_api
    import split_inbox
    for uid in out:
        try:
            async with leak_tracker.removing_watches(account_id, uid, tell_control=False):
                pass
        except Exception:
            log.exception("takeover leak watch cleanup failed account=%s agency=%s", account_id, uid)
    try:
        await notifications_api.drop_pinned(account_id, out)
    except Exception:
        log.exception("takeover pinned notice cleanup failed account=%s", account_id)
    try:
        await split_inbox.owner_link_changed(account_id)
    except Exception:
        log.exception("takeover split inbox reload failed account=%s", account_id)


def schedule_cleanup(account_id: str, displaced: Iterable[str]) -> None:
    out = [u for u in dict.fromkeys(displaced) if u]
    if not out:
        return
    srv = sys.modules.get("service.server") or sys.modules.get("server")
    loop = getattr(srv, "_main_loop", None) if srv is not None else None
    if loop is None or loop.is_closed():
        return
    try:
        loop.call_soon_threadsafe(
            lambda: asyncio.create_task(cleanup_displaced(account_id, out), name=f"takeover-cleanup-{account_id}")
        )
    except Exception:
        log.exception("takeover cleanup scheduling failed account=%s", account_id)
