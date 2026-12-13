from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictStr, ValidationError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import cell_mode
import creator_links

log = logging.getLogger(__name__)

TABLE = "left_creators"
READD_MESSAGE = "This Creator left the Agency. Only the Agency owner who removed it can add it back."
CALL_TIMEOUT_S = 30.0
RETRY_IDLE_S = 60.0
RETRY_MAX_S = 1800.0
router = APIRouter()
_sweep: asyncio.Task | None = None
_again = False
_sweep_retry: set[str] = set()
_LEGACY = bool(os.environ.get("OI_LEGACY_CELL"))


async def _record(conn, account_id: str, platform: str, by_user_id: str | None, link_gen: int | None = None) -> None:
    from db.models import LeftCreator

    row = {"account_id": account_id, "platform": platform, "left_at": datetime.utcnow(), "by_user_id": by_user_id,
           "link_gen": link_gen}
    await conn.execute(sqlite_insert(LeftCreator).values(**row).on_conflict_do_update(
        index_elements=["account_id"], set_={k: v for k, v in row.items() if k != "account_id"}))


async def record(account_id: str, platform: str, by_user_id: str | None) -> None:
    from db.engine import engine

    async with engine.begin() as conn:
        await _record(conn, account_id, platform, by_user_id)


@dataclass(frozen=True)
class Tombstone:
    left: bool
    link_gen: int | None = None
    by_user_id: str | None = None


def tombstone(db: sqlite3.Connection, account_id: str, platform: str) -> Tombstone:
    row = db.execute(f"SELECT link_gen, by_user_id FROM {TABLE} WHERE account_id = ? AND platform = ?",
                     (account_id, platform)).fetchone()
    return Tombstone(left=row is not None, link_gen=row[0] if row else None, by_user_id=row[1] if row else None)


def _granted(db: sqlite3.Connection, account_id: str) -> bool:
    return db.execute("SELECT 1 FROM user_accounts WHERE account_id = ? LIMIT 1", (account_id,)).fetchone() is not None


def removed_by(tomb: Tombstone, user_id: str | None) -> bool:
    return tomb.left and user_id is not None and user_id == tomb.by_user_id


def blocks_claim(db: sqlite3.Connection, account_id: str, tomb: Tombstone,
                 state: str, link_gen: int | None, readd_by: str | None) -> bool:
    if not tomb.left:
        return False
    if state == "active" and not creator_links.newer_than(link_gen, tomb.link_gen):
        return True
    if _granted(db, account_id):
        return False
    return not (removed_by(tomb, readd_by)
                and db.execute("SELECT 1 FROM users WHERE id = ?", (readd_by,)).fetchone() is not None)


def readding(account_id: str, platform: str, user_id: str | None) -> bool:
    with contextlib.closing(creator_links.connect()) as db:
        return removed_by(tombstone(db, account_id, platform), user_id)


def rejoin(db: sqlite3.Connection, account_id: str, platform: str, readd_by: str | None) -> None:
    if readd_by is not None and not _granted(db, account_id):
        db.execute("INSERT INTO accounts (id, is_active_default) SELECT ?, 0"
                   " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = ?)", (account_id, account_id))
        db.execute("INSERT OR IGNORE INTO user_accounts (user_id, account_id) VALUES (?, ?)", (readd_by, account_id))
        import chatter_identity_cache
        import permission_cache
        permission_cache.invalidate()
        chatter_identity_cache.invalidate()
    forget(db, account_id, platform)


def forget(db: sqlite3.Connection, account_id: str, platform: str) -> None:
    db.execute(f"DELETE FROM {TABLE} WHERE account_id = ? AND platform = ?", (account_id, platform))


def linked(account_id: str, platform: str) -> None:
    from leak_cells import data_cell

    if data_cell():
        return
    try:
        with contextlib.closing(creator_links.connect()) as db:
            forget(db, account_id, platform)
    except sqlite3.Error:
        log.exception("Could not clear the leave of relinked Creator %s:%s", platform, account_id)


@dataclass(frozen=True, kw_only=True)
class Leave:
    account_id: str
    platform: str
    by_user_id: str
    here: bool
    data_cell: bool

    async def finish(self) -> None:
        import accounts
        from db import account_purge

        if self.here:
            try:
                await accounts.tear_down(self.account_id, tell_control=not self.data_cell, keep_mark=self.data_cell)
            except Exception:
                if not account_purge.pending(self.account_id):
                    raise
                log.exception("Local cleanup of %s:%s will resume", self.platform, self.account_id)
        if not self.data_cell and not _LEGACY:
            try:
                await record(self.account_id, self.platform, self.by_user_id)
            except Exception:
                log.exception("Could not record departure of Creator %s:%s", self.platform, self.account_id)


async def begin(account_id: str, platform: str, by_user_id: str) -> Leave:
    from db import account_purge

    await account_purge.mark(account_id)
    return Leave(account_id=account_id, platform=platform, by_user_id=by_user_id, here=True, data_cell=False)


async def leave_via_control(account_id: str, platform: str, by_user_id: str) -> Leave:
    import accounts
    from db import account_purge

    await _ask_control(account_id, platform, by_user_id, await asyncio.to_thread(creator_links.get, account_id))
    async with account_purge.write_guard(account_id, require_registered=False):
        here = accounts.get_account(account_id) is not None
        if here:
            await account_purge.mark(account_id)
    return Leave(account_id=account_id, platform=platform, by_user_id=by_user_id, here=here, data_cell=True)


class _Relinked(Exception):
    pass


async def _marked_unless_relinked(account_id: str, gen: int | None) -> bool:
    from db import account_purge

    try:
        async with account_purge.marking(account_id) as conn:
            current = await creator_links.raise_and_get(conn, account_id, None)
            if creator_links.newer_than(current, gen):
                raise _Relinked
    except _Relinked:
        return False
    return True


def _refusal(r: httpx.Response) -> tuple[str | None, object]:
    try:
        detail = r.json().get("detail") or {}
        return detail.get("error"), detail.get("link_gen")
    except (ValueError, AttributeError):
        return None, None


class _LeaveApproval(BaseModel):
    left: Literal[True]
    link_gen: creator_links.LinkGen | None


async def _ask_control(account_id: str, platform: str, by_user_id: str | None, gen: int | None) -> None:
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    if not url:
        raise cell_mode.refusal(503, "control_unreachable", account_id=account_id, why="OI_CELL_CONTROL_URL unset")
    headers = {"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"}
    body = {"platform": platform, "account_id": account_id, "by_user_id": by_user_id, "link_gen": gen}
    try:
        async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S) as c:
            r = await c.post(f"{url}/fleet/accounts/left", json=body, headers=headers)
    except httpx.HTTPError as e:
        log.warning("Cells: Control unreachable for the leave of %s:%s: %s", platform, account_id, e)
        raise cell_mode.refusal(503, "control_unreachable", account_id=account_id) from None
    if r.status_code == 200:
        try:
            _LeaveApproval.model_validate_json(r.content)
        except ValidationError:
            raise cell_mode.refusal(503, "control_unreachable", account_id=account_id) from None
        return
    refusal, current = _refusal(r)
    if refusal == "stale":
        await asyncio.to_thread(creator_links.raise_to, account_id, current)
    if r.status_code in (403, 409) and refusal in ("held_elsewhere", "stale", "purge_running", "not_owner"):
        log.warning("Cells: Control refused the leave of %s:%s: %s", platform, account_id, refusal)
        raise cell_mode.refusal(409, refusal, account_id=account_id)
    log.error("Cells: Control answered %d to the leave of %s:%s: %s", r.status_code, platform, account_id, r.text[:200])
    raise cell_mode.refusal(503, "control_unreachable", account_id=account_id, status=r.status_code)


def _legacy_pending(path: str) -> list[tuple[str, str, str | None, bool, bool]]:
    from db import account_purge

    with contextlib.closing(creator_links.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'left_pending'").fetchone():
            return []
        if not any(r[1] == "failure" for r in db.execute("PRAGMA table_info(left_pending)")):
            db.execute("ALTER TABLE left_pending ADD COLUMN failure TEXT")
        unmarked = account_purge.unmarked_sql()
        return db.execute(f"SELECT account_id, platform, by_user_id, {unmarked},"
                          " COALESCE(julianday(left_at) <= julianday('now', '-7 days'), 1)"
                          " FROM left_pending WHERE failure IS NULL ORDER BY left_at").fetchall()


def _ack_legacy(path: str, aid: str, platform: str) -> None:
    with contextlib.closing(creator_links.connect(path)) as db:
        db.execute("DELETE FROM left_pending WHERE account_id = ? AND platform = ?", (aid, platform))


def _expire_legacy(path: str, aid: str, platform: str) -> None:
    with contextlib.closing(creator_links.connect(path)) as db:
        db.execute("UPDATE left_pending SET failure = 'needs-owner: retry window expired'"
                   " WHERE account_id = ? AND platform = ?", (aid, platform))


async def resend_legacy_once(path: str) -> bool:
    import accounts

    pending = False
    for aid, platform, uid, ready, expired in await asyncio.to_thread(_legacy_pending, path):
        try:
            if not cell_mode.owned(platform, aid):
                await asyncio.to_thread(_ack_legacy, path, aid, platform)
                log.info("Cells: dropped legacy leave of %s:%s (moved to another Cell)", platform, aid)
            elif expired:
                await asyncio.to_thread(_expire_legacy, path, aid, platform)
                log.warning("Cells: legacy leave of %s:%s needs-owner: retry window expired", platform, aid)
            elif not ready:
                pending = True
            elif accounts.is_account(aid):
                await asyncio.to_thread(_ack_legacy, path, aid, platform)
                log.info("Cells: dropped legacy leave of %s:%s (registered again)", platform, aid)
            else:
                await _ask_control(aid, platform, uid, None)
                await asyncio.to_thread(_ack_legacy, path, aid, platform)
        except Exception:
            pending = True
            log.exception("Cells: could not drain legacy leave of %s:%s", platform, aid)
    return pending


async def resend_legacy_leaves(path: str) -> None:
    wait = RETRY_IDLE_S
    while True:
        try:
            if not await resend_legacy_once(path):
                return
        except Exception:
            log.exception("Cells: could not drain legacy Creator leaves")
        await asyncio.sleep(wait)
        wait = min(wait * 2, RETRY_MAX_S)


class _Left(BaseModel):
    platform: StrictStr
    account_id: StrictStr
    by_user_id: StrictStr | None = None
    link_gen: creator_links.LinkGen | None = None


class _StaleLeave(Exception):
    def __init__(self, current: int | None):
        self.current = current


@router.post("/fleet/accounts/left")
async def take_left(body: _Left, authorization: Annotated[str | None, Header()] = None):
    from agency_copy import caller
    from db import account_purge
    from tenant_keys import owners_of
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        doc = cell_mode.read_placement()
        assigned = doc["accounts"].get(f"{body.platform}:{body.account_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    if assigned != cell:
        from creator_reservations import cell_owns_on_control
        from db.engine import get_session
        from sqlalchemy import text as sa_text
        async with get_session() as s:
            ok = await cell_owns_on_control(s, doc, cell, body.platform, body.account_id)
            if not ok and assigned is None and doc.get("intake") == cell:
                ok = account_purge.pending(body.account_id) or (await s.execute(
                    sa_text("SELECT 1 FROM left_creators WHERE account_id = :a AND platform = :p"),
                    {"a": body.account_id, "p": body.platform},
                )).first() is not None
        if not ok:
            return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    import accounts
    import leak_tracker
    import platforms
    from creator_reservations import drop_claim, live_claim

    aid = body.account_id
    with leak_tracker.block_watch_creation(aid):
        try:
            async with account_purge.write_guard(aid, require_registered=False, resume=True):
                if accounts.is_account(aid) and platforms.for_account(aid).key != platforms.get(body.platform).key:
                    return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
                if account_purge.pending(aid):
                    ok, gen = await asyncio.to_thread(_accepted, aid, body.platform, body.by_user_id, body.link_gen)
                    if not ok:
                        return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)
                else:
                    if any(owner != body.by_user_id for owner in await owners_of(aid)):
                        return JSONResponse({"detail": {"error": "held_elsewhere"}}, status_code=409)
                    async with leak_tracker.dropping_watches(account_purge.marking(aid), account_id=aid) as conn:
                        current = await creator_links.raise_and_get(conn, aid, body.link_gen)
                        if body.link_gen != current and await live_claim(conn, aid):
                            raise _StaleLeave(current)
                        gen = current if body.link_gen is None else body.link_gen
                        await _record(conn, aid, body.platform, body.by_user_id, gen)
                        await drop_claim(conn, aid, body.platform)
        except _StaleLeave as e:
            log.warning("Cells: refused stale leave of %s:%s: gen %s, current %s", body.platform, aid, body.link_gen, e.current)
            return JSONResponse({"detail": {"error": "stale", "link_gen": e.current}}, status_code=409)
        except account_purge.AccountWriteConflict:
            return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)

        if await account_purge.purge_account(aid, final_sweep_delay=0) is None:
            return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)
        log.info("Cells: Creator %s:%s left the Agency (Cell %s, gen %s); purged on Control, tombstoned",
                 body.platform, body.account_id, cell, gen)
        return {"left": True, "link_gen": gen}


def _accepted(account_id: str, platform: str, user_id: str | None, gen: int | None) -> tuple[bool, int | None]:
    with contextlib.closing(creator_links.connect()) as db:
        gen = creator_links.get(account_id, db) if gen is None else gen
        found = db.execute(f"SELECT 1 FROM {TABLE} WHERE account_id = ? AND platform = ?"
                           " AND by_user_id IS ? AND link_gen IS ?", (account_id, platform, user_id, gen)).fetchone()
    return found is not None, gen


def _here(path: str) -> list[tuple[str, str, int | None]]:
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)) as db:
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({TABLE})")}
        if not cols:
            return []
        col = "link_gen" if "link_gen" in cols else "NULL"
        left = db.execute(f"SELECT account_id, platform, {col} FROM {TABLE}").fetchall()
        rows = {r[0] for r in db.execute(f"SELECT id FROM accounts WHERE id IN (SELECT account_id FROM {TABLE})")}
    import accounts
    return [(aid, platform, gen) for aid, platform, gen in left
            if aid in rows or aid in _sweep_retry or accounts.is_account(aid)]


async def sweep(path: str) -> list[str]:
    import accounts
    import platforms
    from db import account_purge
    gone = []
    candidates = await asyncio.to_thread(_here, path)
    _sweep_retry.intersection_update(aid for aid, _, _ in candidates)
    for aid, platform, tomb_gen in candidates:
        try:
            resuming = aid in _sweep_retry and account_purge.pending(aid)
            async with account_purge.write_guard(aid, require_registered=False, resume=resuming):
                if not resuming:
                    if platforms.for_account(aid).key != platforms.get(platform).key:
                        continue
                    if not await _marked_unless_relinked(aid, tomb_gen):
                        _sweep_retry.discard(aid)
                        continue
            await accounts.tear_down(aid, wait=True, tell_control=False, keep_mark=True)
        except account_purge.AccountWriteConflict:
            continue
        except Exception:
            _sweep_retry.add(aid)
            log.exception("Cells: purge of %s (left the Agency) failed; retried at the next sweep", aid)
            continue
        _sweep_retry.discard(aid)
        gone.append(aid)
    if gone:
        log.warning("Cells: purged %d Creator(s) that left the Agency: %s", len(gone), ", ".join(gone))
    return gone


async def _sweep_until_quiet(path: str) -> None:
    global _again
    wait = RETRY_IDLE_S
    while True:
        _again = False
        try:
            await sweep(path)
        except Exception:
            log.exception("Cells: sweep of Creators that left failed; retried at the next sweep")
        if _sweep_retry:
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX_S)
        elif not _again:
            return


def kick(path: str) -> None:
    global _sweep, _again
    if _sweep is not None and not _sweep.done():
        _again = True
        return
    _sweep = asyncio.get_running_loop().create_task(_sweep_until_quiet(path))
