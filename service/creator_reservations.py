from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictInt, StrictStr

from sqlalchemy import text

import creator_links
import creator_takeover
import left_creators
from agency_copy import caller, db_path, matching_digest
from cell_mode import refusal, read_placement

log = logging.getLogger(__name__)

PENDING_TTL_S = 15 * 60
CALL_TIMEOUT_S = 5.0
ADMITTED_PLATFORMS = frozenset({"onlyfans"})
router = APIRouter()
_activation_lock = threading.Lock()
_reseed_activations = threading.Event()
_pending_activation: set[tuple[str, str]] = set()
_refused_intake: set[str] = set()
_LIVE = "NOT (state = 'pending' AND expires_at IS NOT NULL AND expires_at <= :now)"


def refused_intake_ids() -> frozenset[str]:
    with _activation_lock:
        return frozenset(_refused_intake)


@contextlib.contextmanager
def _immediate(path: str):
    with contextlib.closing(creator_links.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")


def install(sync_url: str) -> None:
    creator_links.install(sync_url)
    with contextlib.closing(creator_links.connect(db_path(sync_url))) as db:
        db.execute("CREATE TABLE IF NOT EXISTS creator_reservations (account_id TEXT PRIMARY KEY,"
                   " platform TEXT NOT NULL, cell TEXT NOT NULL,"
                   " state TEXT CHECK (state IN ('pending','active')), expires_at REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS creator_handoff_ops (op TEXT PRIMARY KEY, batch TEXT NOT NULL)")
        _ensure_intake_claims(db)
        have = {r[1] for r in db.execute("PRAGMA table_info(creator_reservations)")}
        for col, kind in (("handoff_op", "TEXT"), ("handoff_batch", "TEXT"), ("readd_by", "TEXT")):
            if col not in have:
                db.execute(f"ALTER TABLE creator_reservations ADD COLUMN {col} {kind}")
        db.execute("INSERT OR IGNORE INTO creator_handoff_ops (op, batch)"
                   " SELECT handoff_op, handoff_batch FROM creator_reservations"
                   " WHERE handoff_op IS NOT NULL AND handoff_batch IS NOT NULL")


async def live_claim(conn, account_id: str) -> bool:
    return (await conn.execute(text(f"SELECT 1 FROM creator_reservations WHERE account_id = :a AND {_LIVE}"),
                               {"a": account_id, "now": time.time()})).first() is not None


async def drop_claim(conn, account_id: str, platform: str) -> None:
    await conn.execute(text("DELETE FROM creator_reservations WHERE account_id = :a AND platform = :p"),
                       {"a": account_id, "p": platform})
    if (await conn.execute(text(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'creator_intake_claims'"))).first():
        await conn.execute(text("DELETE FROM creator_intake_claims WHERE account_id = :a"), {"a": account_id})


async def placed_with_intake(session, doc: dict) -> dict[str, str]:
    placed = dict(doc.get("accounts") or {})
    intake = doc.get("intake")
    cells = doc.get("cells") or {}
    if isinstance(intake, str) and intake in cells:
        for platform, aid in (await session.execute(text(
                "SELECT platform, account_id FROM creator_reservations WHERE cell = :c AND state = 'active'"),
                {"c": intake})).all():
            placed.setdefault(f"{platform}:{aid}", intake)
    return placed


async def cell_owns_on_control(session, doc: dict, cell: str, platform: str, account_id: str) -> bool:
    assigned = (doc.get("accounts") or {}).get(f"{platform}:{account_id}")
    if assigned is not None:
        return assigned == cell
    if doc.get("intake") != cell:
        return False
    return (await session.execute(text(
        "SELECT 1 FROM creator_reservations WHERE account_id = :a AND platform = :p AND cell = :c"
        " AND state = 'active'"), {"a": account_id, "p": platform, "c": cell})).first() is not None


class CreatorLeft(HTTPException):
    def __init__(self, account_id: str, message: str):
        super().__init__(409, {"error": "left", "account_id": account_id, "message": message})


def _ensure_intake_claims(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS creator_intake_claims (account_id TEXT PRIMARY KEY,"
               " cell TEXT NOT NULL, user_id TEXT NOT NULL, proven INTEGER NOT NULL DEFAULT 0,"
               " expires_at REAL)")
    cols = {r[1] for r in db.execute("PRAGMA table_info(creator_intake_claims)")}
    if "expires_at" not in cols:
        db.execute("ALTER TABLE creator_intake_claims ADD COLUMN expires_at REAL")


def reserve(path: str, cell: str, platform: str, account_id: str, state: str,
            now: float | None = None, *, link_gen: int | None = None,
            by_user_id: str | None = None, grant_mode: Literal["intake", "intake_placed"] | None = None,
            proven: bool = False) -> tuple[int, dict]:
    from db import account_purge
    now = time.time() if now is None else now
    moved = False
    with _immediate(path) as db:
        if account_purge.running(account_id) or account_purge.pending(account_id) or account_purge.has_mark(db, account_id):
            return 409, {"error": "purge_running", "account_id": account_id}
        creator_links.raise_to(account_id, link_gen, db)
        row = db.execute(f"SELECT platform, cell, state, {_LIVE}, readd_by FROM creator_reservations"
                         " WHERE account_id = :a", {"a": account_id, "now": now}).fetchone()
        live = row is not None and bool(row[3])
        held = row[4] if row is not None and row[1] == cell and (live or state == "active") else None
        readd_by = (by_user_id if state == "pending" else None) or held
        tomb = left_creators.tombstone(db, account_id, platform)
        if left_creators.blocks_claim(db, account_id, tomb, state, link_gen, readd_by):
            return 409, {"error": "left", "account_id": account_id, "message": left_creators.READD_MESSAGE}
        if live and row[1] != cell:
            return 409, {"error": "lives_in_cell", "cell": row[1], "platform": row[0]}
        if live and row[0] != platform:
            return 409, {"error": "PlatformCollision", "cell": row[1], "platform": row[0],
                         "message": f"account {account_id} is already a {row[0]} Creator;"
                                    f" a {platform} session can't be linked to it"}
        if grant_mode is not None:
            _ensure_intake_claims(db)
            db.execute(
                "DELETE FROM creator_intake_claims WHERE account_id = ? AND expires_at IS NOT NULL AND expires_at <= ?",
                (account_id, now),
            )
            live_here = live and row[1] == cell
            saved = (db.execute(
                "SELECT user_id, proven FROM creator_intake_claims WHERE account_id = ? AND cell = ?",
                (account_id, cell),
            ).fetchone() if live_here else None)
            if not live_here:
                db.execute("DELETE FROM creator_intake_claims WHERE account_id = ?", (account_id,))
            if state == "pending":
                if grant_mode == "intake" or by_user_id is not None:
                    cur_claim = db.execute(
                        "SELECT user_id FROM creator_intake_claims WHERE account_id = ?", (account_id,),
                    ).fetchone()
                    if cur_claim is not None and cur_claim[0] != by_user_id:
                        return 403, {"error": "not_owner"}
                    if not creator_takeover.can_take(db, account_id, by_user_id, take_held=proven):
                        return 403, {"error": "not_owner"}
                    db.execute(
                        "INSERT INTO creator_intake_claims (account_id, cell, user_id, proven, expires_at)"
                        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id) DO UPDATE SET"
                        " cell = excluded.cell, user_id = excluded.user_id, proven = excluded.proven,"
                        " expires_at = excluded.expires_at",
                        (account_id, cell, by_user_id, int(bool(proven)), now + PENDING_TTL_S),
                    )
            else:
                eff_user = by_user_id if by_user_id is not None else (saved[0] if saved else None)
                eff_proven = bool(proven) if by_user_id is not None else (bool(saved[1]) if saved else False)
                already_active = live_here and row[2] == "active"
                if eff_user is not None:
                    outcome = creator_takeover.transfer(db, account_id, eff_user, take_held=eff_proven)
                    if outcome == "refused":
                        return 403, {"error": "not_owner"}
                    moved = outcome == "moved"
                    db.execute("DELETE FROM creator_intake_claims WHERE account_id = ?", (account_id,))
                elif grant_mode == "intake":
                    has_holder = db.execute(
                        "SELECT 1 FROM user_accounts WHERE account_id = ? LIMIT 1", (account_id,),
                    ).fetchone() is not None
                    if not (already_active and has_holder):
                        return 403, {"error": "not_owner"}
        active = state == "active" or (live and row[2] == "active")
        got = "active" if active else "pending"
        expires = None if active else now + PENDING_TTL_S
        readd_by = readd_by if tomb.left else None
        db.execute("INSERT INTO creator_reservations (account_id, platform, cell, state, expires_at, readd_by)"
                   " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (account_id) DO UPDATE SET platform = excluded.platform,"
                   " cell = excluded.cell, state = excluded.state, expires_at = excluded.expires_at,"
                   " readd_by = excluded.readd_by",
                   (account_id, platform, cell, got, expires, readd_by))
        rejoined = False
        if state == "pending":
            creator_links.bump(db, account_id)
        elif tomb.left:
            left_creators.rejoin(db, account_id, platform, readd_by)
            rejoined = True
        gen = creator_links.get(account_id, db)
        db.execute("COMMIT")
    if rejoined or moved:
        creator_takeover.changed()
    return 200, {"account_id": account_id, "platform": platform, "cell": cell, "state": got, "expires_at": expires,
                 "link_gen": gen}


def _batch_sha(from_cell: str, to_cell: str, accounts: list[tuple[str, str]], gen: int) -> str:
    doc = {"from": from_cell, "to": to_cell, "accounts": sorted(f"{p}:{a}" for p, a in accounts), "gen": gen}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def handoff(path: str, op: str, from_cell: str, to_cell: str, accounts: list[tuple[str, str]],
            expect_gen: int, placement_gen: int | None) -> tuple[int, dict]:
    batch = _batch_sha(from_cell, to_cell, accounts, expect_gen)
    ok = {"op": op, "to_cell": to_cell, "accounts": sorted(f"{p}:{a}" for p, a in accounts)}
    with _immediate(path) as db:
        receipt = db.execute("SELECT batch FROM creator_handoff_ops WHERE op = ?", (op,)).fetchone()
        if receipt:
            if receipt[0] == batch:
                return 200, {**ok, "status": "already_applied"}
            return 409, {"error": "op_batch_mismatch", "op": op}
        if placement_gen != expect_gen:
            return 409, {"error": "placement_gen_mismatch", "expected": expect_gen, "have": placement_gen}
        for platform, aid in accounts:
            row = db.execute("SELECT platform, cell, state FROM creator_reservations WHERE account_id = ?",
                             (aid,)).fetchone()
            if row is None or row != (platform, from_cell, "active"):
                return 409, {"error": "not_held_by_source", "account": f"{platform}:{aid}",
                             **dict(zip(("platform", "cell", "state"), row or (None, None, None)))}
        db.executemany("UPDATE creator_reservations SET cell = ?, handoff_op = ?, handoff_batch = ?"
                       " WHERE account_id = ?", [(to_cell, op, batch, aid) for _p, aid in accounts])
        db.execute("INSERT INTO creator_handoff_ops (op, batch) VALUES (?, ?)", (op, batch))
        db.execute("COMMIT")
    return 200, {**ok, "status": "applied"}


class _Handoff(BaseModel):
    op: StrictStr
    from_cell: StrictStr
    to_cell: StrictStr
    accounts: list[StrictStr]
    expect_placement_gen: StrictInt


def _placement_gen() -> int | None:
    try:
        gen = read_placement().get("generation")
    except (KeyError, OSError, ValueError, AttributeError):
        return None
    return gen if isinstance(gen, int) and not isinstance(gen, bool) else None


@router.post("/api/cell/reservations/handoff")
def take_handoff(body: _Handoff, authorization: Annotated[str | None, Header()] = None):
    import platforms
    token = (authorization or "").removeprefix("Bearer ").strip()
    keys = os.environ.get("OI_CELL_HANDOFF_KEYS", "").split(",")
    if (matching_digest(token, keys) is None
            or hmac.compare_digest(token.encode(), os.environ.get("FLEET_SECRET", "").strip().encode())
            or caller(authorization) is not None):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    parsed = [tuple(a.split(":", 1)) for a in body.accounts]
    if (not body.op or not body.from_cell or not body.to_cell or body.from_cell == body.to_cell or not parsed
            or any(len(p) != 2 or p[0] not in platforms.KEYS or not p[1] for p in parsed)
            or len({p[1] for p in parsed}) != len(parsed)):
        return JSONResponse({"detail": {"error": "bad_handoff"}}, status_code=422)
    from db.engine import sync_database_url
    status, out = handoff(db_path(sync_database_url()), body.op, body.from_cell, body.to_cell, parsed,
                          body.expect_placement_gen, _placement_gen())
    log.log(logging.INFO if status == 200 else logging.WARNING, "Cells: reservation hand-off %s %s -> %s (%d): %s",
            body.op, body.from_cell, body.to_cell, status, out)
    return JSONResponse(out if status == 200 else {"detail": out}, status_code=status)


class _Claim(BaseModel):
    creator_id: StrictStr
    platform: StrictStr
    state: Literal["pending", "active"]
    link_gen: creator_links.LinkGen | None = None
    by_user_id: StrictStr | None = None
    proven: bool = False


@router.post("/fleet/reservations")
def take(body: _Claim, authorization: Annotated[str | None, Header()] = None):
    import platforms
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if not body.creator_id or body.platform not in platforms.KEYS:
        return JSONResponse({"detail": {"error": "bad_reservation"}}, status_code=422)
    if body.platform not in ADMITTED_PLATFORMS:
        return JSONResponse({"detail": {"error": "platform_not_admitted"}}, status_code=403)
    try:
        placement = read_placement()
        placed = placement["accounts"]
        assigned = placed.get(f"{body.platform}:{body.creator_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    intake_cell = placement.get("intake") if isinstance(placement.get("intake"), str) and placement.get("intake") else None
    intake = assigned is None and intake_cell == cell
    if intake:
        for k, owner_cell in placed.items():
            p, sep, aid = k.partition(":")
            if sep and aid == body.creator_id and p != body.platform:
                return JSONResponse({"detail": {
                    "error": "PlatformCollision", "cell": owner_cell, "platform": p,
                    "message": f"account {body.creator_id} is already a {p} Creator;"
                               f" a {body.platform} session can't be linked to it",
                }}, status_code=409)
    if assigned != cell and not intake:
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    from db.engine import sync_database_url
    path = db_path(sync_database_url())
    grant_mode: Literal["intake", "intake_placed"] | None = (
        "intake" if intake else "intake_placed" if intake_cell == cell else None
    )
    status, out = reserve(path, cell, body.platform, body.creator_id,
                          body.state, link_gen=body.link_gen, by_user_id=body.by_user_id,
                          grant_mode=grant_mode, proven=body.proven)
    if status != 200:
        log.warning("Cells: reservation %s:%s for %s refused: %s", body.platform, body.creator_id, cell, out)
    return JSONResponse(out if status == 200 else {"detail": out}, status_code=status)


class _Takeover(BaseModel):
    creator_id: StrictStr
    platform: StrictStr
    by_user_id: StrictStr


@router.post("/fleet/reservations/takeover")
def take_over(body: _Takeover, authorization: Annotated[str | None, Header()] = None):
    cell = caller(authorization)
    if cell is None or cell != _intake_cell():
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        home = read_placement()["accounts"].get(f"{body.platform}:{body.creator_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    if home is None or home == cell:
        return JSONResponse({"detail": {"error": "not_placed"}}, status_code=409)
    from db import account_purge
    from db.engine import sync_database_url
    with _immediate(db_path(sync_database_url())) as db:
        if (account_purge.running(body.creator_id) or account_purge.pending(body.creator_id)
                or account_purge.has_mark(db, body.creator_id)):
            return JSONResponse({"detail": {"error": "purge_running", "account_id": body.creator_id}}, status_code=409)
        tomb = left_creators.tombstone(db, body.creator_id, body.platform)
        if tomb.left:
            return JSONResponse({"detail": {"error": "left", "account_id": body.creator_id,
                                            "message": left_creators.READD_MESSAGE}}, status_code=409)
        outcome = creator_takeover.transfer(db, body.creator_id, body.by_user_id, take_held=True)
        if outcome == "moved":
            db.execute("COMMIT")
    if outcome == "refused":
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    if outcome == "moved":
        creator_takeover.changed()
    log.warning("Cells: %s:%s %s by user %s (lives on Cell %s)", body.platform, body.creator_id, outcome,
                body.by_user_id, home)
    return {"outcome": outcome, "cell": home}


class CreatorMoved(RuntimeError):
    def __init__(self, message: str, account_id: str):
        super().__init__(message)
        self.account_id = account_id


def take_over_on_control(platform: str, account_id: str) -> None:
    import httpx

    import auth
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    user = auth.get_request_user()
    if not url or user is None:
        raise refusal(409, "not_owner", account_id=account_id)
    try:
        r = httpx.post(f"{url}/fleet/reservations/takeover", timeout=CALL_TIMEOUT_S,
                       json={"creator_id": account_id, "platform": platform, "by_user_id": user.id},
                       headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"})
    except httpx.HTTPError as e:
        log.error("Cells: control unreachable for the takeover of %s: %s", account_id, e)
        raise refusal(503, "control_unreachable", account_id=account_id) from None
    if r.status_code != 200:
        raise refusal(409, "not_owner", account_id=account_id)
    raise CreatorMoved("This creator is now in your agency. Signing in again on its own server to finish.", account_id)


def _intake_cell() -> str | None:
    try:
        cell = read_placement().get("intake")
    except (KeyError, OSError, ValueError, AttributeError):
        return None
    return cell if isinstance(cell, str) and cell else None


def claim_on_control(platform: str, account_id: str, state: str) -> dict:
    import httpx

    import accounts
    import auth
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    if not url:
        raise refusal(503, "control_unreachable", account_id=account_id, why="OI_CELL_CONTROL_URL unset")
    user = auth.get_request_user()
    body = {"creator_id": account_id, "platform": platform, "state": state, "link_gen": creator_links.get(account_id),
            "by_user_id": user.id if user is not None else None, "proven": creator_takeover.proven_login.get()}
    try:
        r = httpx.post(f"{url}/fleet/reservations", timeout=CALL_TIMEOUT_S, json=body,
                       headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"})
    except httpx.HTTPError as e:
        log.error("Cells: control unreachable for the %s reservation of %s: %s", state, account_id, e)
        raise refusal(503, "control_unreachable", account_id=account_id) from None
    if r.status_code == 200:
        out = r.json()
        creator_links.raise_to(account_id, out.get("link_gen") if isinstance(out, dict) else None)
        return out
    detail = None
    with contextlib.suppress(ValueError, AttributeError):
        detail = r.json().get("detail")
    detail = detail if isinstance(detail, dict) else {}
    error = detail.get("error")
    if r.status_code == 403 and error in ("platform_not_admitted", "not_owner"):
        raise refusal(409, error, account_id=account_id)
    if r.status_code == 409 and error == "PlatformCollision":
        raise accounts.PlatformCollision(f"{detail.get('message')} (Cell {detail.get('cell')})")
    if r.status_code == 409 and error == "left":
        raise CreatorLeft(account_id, str(detail.get("message") or left_creators.READD_MESSAGE))
    if r.status_code == 409 and error == "purge_running":
        raise refusal(409, error, account_id=account_id)
    if r.status_code == 409 and error == "lives_in_cell":
        raise refusal(409, "lives_in_cell", cell=detail.get("cell"), account_id=account_id)
    log.error("Cells: control answered %d to the %s reservation of %s", r.status_code, state, account_id)
    raise refusal(503, "control_unreachable", account_id=account_id, status=r.status_code)


def admit(account_id: str, platform: str) -> None:
    import cell_mode
    aid = str(account_id)
    if platform not in ADMITTED_PLATFORMS:
        raise refusal(409, "platform_not_admitted", platform=platform, account_id=aid)
    if not cell_mode.owned(platform, aid):
        if cell_mode.is_intake() and creator_takeover.proven_login.get():
            take_over_on_control(platform, aid)
        raise refusal(409, "not_owner", account_id=aid)
    claim_on_control(platform, aid, "pending")
    with _activation_lock:
        _refused_intake.discard(aid)


_TERMINAL_ERRORS = frozenset({"not_owner", "platform_not_admitted", "lives_in_cell"})


def _is_terminal_activation_error(exc: Exception) -> bool:
    import accounts
    if isinstance(exc, (CreatorLeft, accounts.PlatformCollision)):
        return True
    if isinstance(exc, HTTPException) and exc.status_code == 409 and isinstance(exc.detail, dict):
        return exc.detail.get("error") in _TERMINAL_ERRORS
    return False


def activate(account_id: str) -> None:
    import accounts

    _activate(accounts.get_platform(account_id), str(account_id), raise_terminal=True)


def _activate(platform: str, account_id: str, *, raise_terminal: bool = False) -> bool:
    key = platform, account_id
    with _activation_lock:
        _pending_activation.discard(key)
    try:
        claim_on_control(platform, account_id, "active")
    except Exception as e:
        if _is_terminal_activation_error(e):
            with _activation_lock:
                _refused_intake.add(account_id)
            log.warning("Cells: stopped reservation activation for %s:%s (%s: %s)",
                        platform, account_id, type(e).__name__, getattr(e, "detail", e))
            if raise_terminal:
                raise
            return False
        with _activation_lock:
            _pending_activation.add(key)
        log.error("Cells: Creator reservation activation for %s:%s failed; queued for retry (%s: %s)",
                  platform, account_id, type(e).__name__, getattr(e, "detail", e))
        return False
    with _activation_lock:
        _refused_intake.discard(account_id)
    return True


def _is_connected(platform: str, account_id: str) -> bool:
    import accounts
    import cell_mode

    return (platform in ADMITTED_PLATFORMS and cell_mode.owned(platform, account_id)
            and accounts.latest_session_path(account_id) is not None and not accounts.is_watcher(account_id))


def _connected_owned() -> set[tuple[str, str]]:
    import accounts
    import cell_mode

    connected = set()
    for aid in cell_mode.owned_ids():
        platform = None
        try:
            platform = accounts.get_platform(aid)
            if _is_connected(platform, aid):
                connected.add((platform, aid))
        except Exception:
            log.exception("Cells: could not inspect Creator %s:%s during reservation discovery", platform, aid)
            if platform in ADMITTED_PLATFORMS:
                connected.add((platform, aid))
    return connected


def reseed_activations() -> None:
    _reseed_activations.set()


def _retry_activation(platform: str, account_id: str) -> bool:
    try:
        if _is_connected(platform, account_id):
            ok = _activate(platform, account_id)
            with _activation_lock:
                requeued = (platform, account_id) in _pending_activation
            return ok or not requeued
        with _activation_lock:
            _pending_activation.discard((platform, account_id))
        return True
    except Exception:
        log.exception("Cells: could not inspect Creator %s:%s; retrying reservation activation", platform, account_id)
        return False


async def retry_activations() -> None:
    reseed_activations()
    seed_backoff = backoff = 1
    while True:
        if _reseed_activations.is_set():
            _reseed_activations.clear()
            try:
                connected = await asyncio.to_thread(_connected_owned)
                with _activation_lock:
                    _pending_activation.update(connected)
                seed_backoff = 1
            except Exception:
                log.exception("Cells: could not seed reservation activation retries")
                reseed_activations()
                await asyncio.sleep(seed_backoff)
                seed_backoff = min(seed_backoff * 2, 30)
        with _activation_lock:
            pending = list(_pending_activation)
        if not pending:
            backoff = 1
            await asyncio.sleep(1)
        for start in range(0, len(pending), 8):
            results = [await asyncio.to_thread(_retry_activation, *key) for key in pending[start:start + 8]]
            await asyncio.sleep(1 if all(results) else backoff)
            backoff = 1 if all(results) else min(backoff * 2, 30)
