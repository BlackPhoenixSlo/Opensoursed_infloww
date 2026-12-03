from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated

import httpx
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictStr
from sqlalchemy import text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import cell_mode

log = logging.getLogger(__name__)

TABLE = "left_creators"
PENDING = "left_pending"
CALL_TIMEOUT_S = 5.0
CLAIM_CLOCK_MARGIN_S = 30
RESEND_IDLE_S = 60.0
RESEND_MAX_S = 1800.0
router = APIRouter()
_sweep: asyncio.Task | None = None
_again = False
_sweep_retry: set[str] = set()
_LEGACY = bool(os.environ.get("OI_LEGACY_CELL"))


def _naive_utc(at: datetime) -> datetime:
    return at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at


async def _record(conn, account_id: str, platform: str, by_user_id: str | None, left_at: datetime) -> None:
    from db.models import LeftCreator

    row = {"account_id": account_id, "platform": platform, "left_at": left_at, "by_user_id": by_user_id}
    ins = sqlite_insert(LeftCreator).values(**row)
    await conn.execute(ins.on_conflict_do_update(
        index_elements=["account_id"], set_={k: v for k, v in row.items() if k != "account_id"},
        where=LeftCreator.left_at < ins.excluded.left_at))


async def record(account_id: str, platform: str, by_user_id: str | None, left_at: datetime | None = None) -> None:
    from db.engine import engine

    async with engine.begin() as conn:
        await _record(conn, account_id, platform, by_user_id, _naive_utc(left_at) if left_at else datetime.utcnow())


def forget(db: sqlite3.Connection, account_id: str, platform: str) -> None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone():
        db.execute(f"DELETE FROM {TABLE} WHERE account_id = ? AND platform = ?", (account_id, platform))


def _local() -> sqlite3.Connection:
    from agency_copy import db_path
    from db.engine import sync_database_url
    return sqlite3.connect(db_path(sync_database_url()), timeout=30, isolation_level=None)


def linked(account_id: str, platform: str) -> None:
    from leak_cells import data_cell

    try:
        with contextlib.closing(_local()) as db:
            if data_cell():
                db.execute(f"DELETE FROM {PENDING} WHERE account_id = ? AND platform = ?", (account_id, platform))
            else:
                forget(db, account_id, platform)
    except sqlite3.Error:
        log.exception("Could not clear the leave of relinked Creator %s:%s", platform, account_id)


@dataclass(frozen=True)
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
        if self.data_cell:
            if not self.here:
                from relay_host import spawn_bg

                spawn_bg(tell_control(self.account_id), f"creator-left:{self.account_id}")
        elif not _LEGACY:
            try:
                await record(self.account_id, self.platform, self.by_user_id)
            except Exception:
                log.exception("Could not record departure of Creator %s:%s", self.platform, self.account_id)


async def begin(account_id: str, platform: str, by_user_id: str, *, here: bool) -> Leave:
    from db import account_purge
    from db.engine import engine
    from leak_cells import data_cell

    on_data = data_cell()
    if here:
        async with account_purge.marking(account_id) as conn:
            if on_data:
                await _save_pending(conn, account_id, platform, by_user_id)
    elif on_data:
        async with engine.begin() as conn:
            await _save_pending(conn, account_id, platform, by_user_id)
    return Leave(account_id, platform, by_user_id, here, on_data)


async def _save_pending(conn, account_id: str, platform: str, by_user_id: str) -> None:
    await conn.execute(text(f"INSERT INTO {PENDING} (account_id, platform, left_at, by_user_id) VALUES (:a, :p, :t, :u)"
                            " ON CONFLICT (account_id) DO UPDATE SET platform = excluded.platform,"
                            " left_at = excluded.left_at, by_user_id = excluded.by_user_id, failure = NULL"),
                       {"a": account_id, "p": platform, "t": datetime.utcnow().isoformat(sep=" "), "u": by_user_id})


def _ready() -> str:
    from db.account_purge import unmarked_sql
    return f"failure IS NULL AND {unmarked_sql()}"


def _pending(account_id: str) -> tuple[str, str, str | None] | None:
    with contextlib.closing(_local()) as db:
        return db.execute(f"SELECT platform, left_at, by_user_id FROM {PENDING} WHERE account_id = ? AND {_ready()}",
                          (account_id,)).fetchone()


def _answered(account_id: str, left_at: str, failure: str | None) -> None:
    with contextlib.closing(_local()) as db:
        if failure is None:
            db.execute(f"DELETE FROM {PENDING} WHERE account_id = ? AND left_at = ?", (account_id, left_at))
        else:
            db.execute(f"UPDATE {PENDING} SET failure = ? WHERE account_id = ? AND left_at = ?",
                       (failure, account_id, left_at))


def _pending_ids() -> list[str]:
    with contextlib.closing(_local()) as db:
        return [r[0] for r in db.execute(f"SELECT account_id FROM {PENDING} WHERE {_ready()} ORDER BY left_at")]


async def resend_forever(idle_s: float = RESEND_IDLE_S, max_s: float = RESEND_MAX_S) -> None:
    wait = idle_s
    while True:
        try:
            ids = await asyncio.to_thread(_pending_ids)
            for aid in ids:
                await tell_control(aid)
            wait = min(wait * 2, max_s) if await asyncio.to_thread(_pending_ids) else idle_s
        except Exception:
            log.exception("Cells: resending pending Creator leaves failed; retried")
            wait = min(wait * 2, max_s)
        await asyncio.sleep(wait)


class _Left(BaseModel):
    platform: StrictStr
    account_id: StrictStr
    left_at: datetime
    by_user_id: StrictStr | None = None


class _StaleLeave(Exception):
    pass


@router.post("/fleet/accounts/left")
async def take_left(body: _Left, authorization: Annotated[str | None, Header()] = None):
    from agency_copy import caller
    from db import account_purge
    from tenant_keys import owners_of
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        assigned = cell_mode.read_placement()["accounts"].get(f"{body.platform}:{body.account_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    if assigned != cell:
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    import accounts
    import platforms
    from creator_reservations import claimed_after, drop_claim

    aid, at = body.account_id, _naive_utc(body.left_at)
    try:
        async with account_purge.write_guard(aid, require_registered=False, resume=True):
            if accounts.is_account(aid) and platforms.for_account(aid).key != platforms.get(body.platform).key:
                return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
            if account_purge.pending(aid):
                if not await asyncio.to_thread(_accepted, aid, body.platform, body.by_user_id, at):
                    return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)
            else:
                if any(owner != body.by_user_id for owner in await owners_of(aid)):
                    return JSONResponse({"detail": {"error": "held_elsewhere"}}, status_code=409)
                async with account_purge.marking(aid) as conn:
                    stamp = _stamp(at)
                    if await claimed_after(conn, aid, body.platform, stamp):
                        raise _StaleLeave("stale")
                    if await claimed_after(conn, aid, body.platform, stamp - CLAIM_CLOCK_MARGIN_S):
                        raise _StaleLeave("stale_margin")
                    await _record(conn, aid, body.platform, body.by_user_id, at)
                    await drop_claim(conn, aid, body.platform)
    except _StaleLeave as e:
        log.warning("Cells: refused leave of %s:%s at %s: %s", body.platform, aid, at, e)
        return JSONResponse({"detail": {"error": str(e)}}, status_code=409)
    except account_purge.AccountWriteConflict:
        return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)

    import leak_tracker
    async with leak_tracker.removing_watches(aid, tell_control=False):
        if await account_purge.purge_account(aid, final_sweep_delay=0) is None:
            return JSONResponse({"detail": {"error": "purge_running"}}, status_code=409)
    log.info("Cells: Creator %s:%s left the Agency (Cell %s); purged on Control, tombstoned",
             body.platform, body.account_id, cell)
    return {"left": True}


def _accepted(account_id: str, platform: str, user_id: str | None, at: datetime) -> bool:
    with contextlib.closing(_local()) as db:
        return db.execute(f"SELECT 1 FROM {TABLE} WHERE account_id = ? AND platform = ?"
                          " AND by_user_id IS ? AND left_at = ?",
                          (account_id, platform, user_id, at.isoformat(sep=" ", timespec="microseconds"))).fetchone() is not None


def _refusal(r: httpx.Response) -> str | None:
    try:
        return (r.json().get("detail") or {}).get("error")
    except (ValueError, AttributeError):
        return None


_sending: set[str] = set()


async def tell_control(account_id: str) -> bool:
    if account_id in _sending:
        return False
    _sending.add(account_id)
    try:
        return await _send(account_id)
    finally:
        _sending.discard(account_id)


async def _send(account_id: str) -> bool:
    row = await asyncio.to_thread(_pending, account_id)
    if row is None:
        return False
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    if not url:
        log.error("Cells: Creator %s left but OI_CELL_CONTROL_URL is unset", account_id)
        return False
    platform, left_at, by_user_id = row
    headers = {"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"}
    body = {"platform": platform, "account_id": account_id, "left_at": left_at, "by_user_id": by_user_id}
    try:
        async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S) as c:
            r = await c.post(f"{url}/fleet/accounts/left", json=body, headers=headers)
    except httpx.HTTPError as e:
        log.warning("Cells: Control unreachable for the leave of %s:%s: %s", platform, account_id, e)
        return False
    refusal = _refusal(r)
    if r.status_code == 200 or (r.status_code == 409 and refusal == "stale"):
        await asyncio.to_thread(_answered, account_id, left_at, None)
    elif (r.status_code == 422 or (r.status_code == 403 and refusal == "not_owner")
          or (r.status_code == 409 and refusal in ("held_elsewhere", "stale_margin"))):
        await asyncio.to_thread(_answered, account_id, left_at, refusal or str(r.status_code))
        log.error("Cells: Control refused the leave of %s:%s (%d): %s", platform, account_id, r.status_code, r.text[:200])
    else:
        log.warning("Cells: Control answered %d to the leave of %s:%s", r.status_code, platform, account_id)
    return r.status_code == 200


def _stamp(v: object) -> float:
    try:
        return _naive_utc(datetime.fromisoformat(str(v))).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return float("-inf")


def _here(path: str) -> list[tuple[str, str, float]]:
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone():
            return []
        left = db.execute(f"SELECT account_id, platform, left_at FROM {TABLE}").fetchall()
        rows = {r[0] for r in db.execute(f"SELECT id FROM accounts WHERE id IN (SELECT account_id FROM {TABLE})")}
    import accounts
    return [(aid, platform, _stamp(at)) for aid, platform, at in left
            if aid in rows or aid in _sweep_retry or accounts.is_account(aid)]


def _readded(account_id: str, left_at: float) -> bool:
    import accounts
    import platforms
    if left_at == float("-inf"):
        return True
    if not accounts.is_account(account_id):
        return False
    adir = accounts.account_dir(account_id)
    for name in platforms.SESSION_FILES:
        with contextlib.suppress(OSError):
            if (adir / name).stat().st_mtime > left_at:
                return True
    return False


async def sweep(path: str) -> list[str]:
    import accounts
    import platforms
    from db import account_purge
    gone = []
    candidates = await asyncio.to_thread(_here, path)
    _sweep_retry.intersection_update(aid for aid, _, _ in candidates)
    for aid, platform, left_at in candidates:
        try:
            resuming = aid in _sweep_retry
            async with account_purge.write_guard(aid, require_registered=False, resume=resuming):
                if not resuming:
                    if platforms.for_account(aid).key != platforms.get(platform).key or _readded(aid, left_at):
                        continue
                    await account_purge.mark(aid)
        except account_purge.AccountWriteConflict:
            continue
        try:
            await accounts.tear_down(aid, wait=True, tell_control=False, keep_mark=True)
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
    wait = RESEND_IDLE_S
    while True:
        _again = False
        try:
            await sweep(path)
        except Exception:
            log.exception("Cells: sweep of Creators that left failed; retried at the next sweep")
        if _sweep_retry:
            await asyncio.sleep(wait)
            wait = min(wait * 2, RESEND_MAX_S)
        elif not _again:
            return


def kick(path: str) -> None:
    global _sweep, _again
    if _sweep is not None and not _sweep.done():
        _again = True
        return
    _sweep = asyncio.get_running_loop().create_task(_sweep_until_quiet(path))
