from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictStr
from sqlalchemy import text

import accounts
import cell_mode
from db.engine import get_session

log = logging.getLogger(__name__)
router = APIRouter()

ROUTE = "/fleet/creator-names"
TICK_S = 5.0
RESYNC_S = 60.0
CALL_TIMEOUT_S = 10.0


def install(path: str) -> None:
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS cell_creator_roles (account_id TEXT PRIMARY KEY, role TEXT NOT NULL)")


async def watchers(s, ids: list[str]) -> set[str]:
    if not ids or not cell_mode.is_control():
        return set()
    rows = await s.execute(text("SELECT account_id FROM cell_creator_roles WHERE role = :r AND account_id IN ("
                                + ",".join(f":a{i}" for i in range(len(ids))) + ")"),
                           {"r": accounts.ROLE_WATCHER, **{f"a{i}": a for i, a in enumerate(ids)}})
    return {r[0] for r in rows}


def _local() -> list[dict]:
    out = []
    for aid, platform in sorted(cell_mode._owned_platforms().items()):
        meta = accounts.load_meta(aid)
        if meta is not None:
            role = meta.get("role")
            out.append({"platform": platform, "account_id": aid, "nickname": meta.get("nickname"),
                        "role": role if role in accounts.ROLES else None})
    return out


async def push_forever() -> None:
    import httpx
    url = os.environ["OI_CELL_CONTROL_URL"].rstrip("/") + ROUTE
    headers = {"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"}
    sent, sent_at, failing = None, 0.0, None
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S, headers=headers) as client:
        while True:
            try:
                rows = await asyncio.to_thread(_local)
                if rows != sent or time.monotonic() - sent_at >= RESYNC_S:
                    r = await client.post(url, json={"creators": rows})
                    if r.status_code == 404:
                        if failing != 404:
                            log.warning("Cells: Control has no %s yet (older Control?); Creator names retry every"
                                        " %.0f s", ROUTE, TICK_S)
                        failing = 404
                    else:
                        r.raise_for_status()
                        refused = r.json().get("refused")
                        if refused:
                            if failing != "refused":
                                log.warning("Cells: Control refused %d Creator name(s): not placed on this Cell",
                                            refused)
                            failing = "refused"
                        else:
                            sent, sent_at = rows, time.monotonic()
                            if failing is not None:
                                log.warning("Cells: Creator names reach Control again")
                            failing = None
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if failing is None:
                    log.error("Cells: Creator names not sent to Control (%s: %s); retrying every %.0f s",
                              type(e).__name__, e, TICK_S)
                failing = "error"
            await asyncio.sleep(TICK_S)


class _Creator(BaseModel):
    platform: StrictStr
    account_id: StrictStr
    nickname: StrictStr | None = None
    role: StrictStr | None = None


class _Names(BaseModel):
    creators: list[_Creator]


@router.post(ROUTE)
async def take(body: _Names, authorization: Annotated[str | None, Header()] = None):
    from agency_copy import caller
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        doc = cell_mode.read_placement()
        _ = doc["accounts"]
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    named = refused = 0
    async with get_session() as s:
        import creator_reservations
        placed = await creator_reservations.placed_with_intake(s, doc)
        for c in body.creators:
            if placed.get(f"{c.platform}:{c.account_id}") != cell:
                refused += 1
                continue
            if c.nickname and c.nickname.strip():
                named += (await s.execute(
                    text("UPDATE accounts SET nickname = :n WHERE id = :a AND nickname IS NOT :n"),
                    {"a": c.account_id, "n": c.nickname})).rowcount
            if c.role in accounts.ROLES:
                await s.execute(text("INSERT INTO cell_creator_roles (account_id, role) VALUES (:a, :r)"
                                     " ON CONFLICT(account_id) DO UPDATE SET role = excluded.role"
                                     " WHERE role IS NOT excluded.role"), {"a": c.account_id, "r": c.role})
            else:
                await s.execute(text("DELETE FROM cell_creator_roles WHERE account_id = :a"), {"a": c.account_id})
    return {"named": named, "refused": refused}
