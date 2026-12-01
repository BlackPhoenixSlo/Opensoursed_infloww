from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict
from collections.abc import Iterable
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictStr

import accounts
import cell_mode
from send_ops import cells

log = logging.getLogger("of-relay.leak_cells")

CALL_TIMEOUT_S = 10.0
REMOVAL_TTL_S = 300
_removals: dict[tuple[str, str], float] = {}
AUD = "leak-creator"
router = APIRouter()
cell_router = APIRouter()


class CellDown(Exception):
    error = "cell_unavailable"


class PlacementDown(CellDown):
    error = "placement_unavailable"


def here() -> bool:
    return not cells() or cell_mode.is_control()


def data_cell() -> bool:
    return cells() and not cell_mode.is_control()


def placed(account_id: str) -> str | None:
    try:
        keys = cell_mode.read_placement()["accounts"].keys()
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        raise PlacementDown("Placement unreadable") from None
    return next((k.partition(":")[0] for k in keys if k.partition(":")[2] == account_id), None)


def removal_pending(platform: str, account_id: str) -> bool:
    return _removals.get((platform, account_id), 0) > time.monotonic()


def _available_here(account_id: str) -> bool:
    import leak_tracker
    return not leak_tracker.removing(account_id) and accounts.is_account(account_id)


async def drop_on_control(account_id: str) -> None:
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    platform = cell_mode._owned_platforms().get(account_id)
    if not url or platform is None:
        raise cell_mode.refusal(503, "control_unreachable", account_id=account_id)
    try:
        async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S) as c:
            r = await c.post(f"{url}/fleet/leak-watches/drop", json={"platform": platform, "account_id": account_id},
                             headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"})
    except httpx.HTTPError as e:
        log.error("Cells: Leak watches of %s not dropped, Control unreachable: %s", account_id, e)
        raise cell_mode.refusal(503, "control_unreachable", account_id=account_id) from None
    if r.status_code == 409:
        raise HTTPException(status_code=409, detail="This Creator is already being removed")
    if r.status_code != 200:
        log.error("Cells: Control answered %d to the Leak watch drop of %s", r.status_code, account_id)
        raise cell_mode.refusal(503, "control_unreachable", account_id=account_id, status=r.status_code)


class _Drop(BaseModel):
    platform: StrictStr
    account_id: StrictStr


@router.post("/fleet/leak-watches/drop")
async def take_drop(body: _Drop, authorization: Annotated[str | None, Header()] = None):
    from agency_copy import caller
    cell = caller(authorization)
    if cell is None:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        assigned = cell_mode.read_placement()["accounts"].get(f"{body.platform}:{body.account_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    if assigned != cell:
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    import leak_tracker
    async with leak_tracker.removing_watches(body.account_id):
        now = time.monotonic()
        for key, expiry in list(_removals.items()):
            if expiry <= now:
                del _removals[key]
        _removals[body.platform, body.account_id] = now + REMOVAL_TTL_S
    return {"dropped": True}


def _owner(platform: str, account_id: str) -> str | None:
    try:
        cell = cell_mode.read_placement()["accounts"].get(f"{platform}:{account_id}")
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        raise PlacementDown(f"Placement unreadable for {platform}:{account_id}") from None
    return cell if isinstance(cell, str) else None


async def _ask(cell: str, path: str, params: dict[str, str] | None = None) -> Any:
    import actor_token
    try:
        placement = cell_mode.read_placement()
    except (KeyError, OSError, ValueError):
        raise PlacementDown("Placement unreadable") from None
    try:
        relay = placement["cells"][cell]["relay"]
        token = actor_token.mint_call(AUD)
    except (KeyError, OSError, ValueError, TypeError, RuntimeError) as e:
        log.error("Cells: Control cannot call Cell %s for the Leak tracker: %s", cell, e)
        raise CellDown(cell) from None
    base = relay if "://" in relay else f"http://{relay}"
    try:
        async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S) as c:
            r = await c.get(f"{base.rstrip('/')}{path}", params=params, headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            raise CellDown(f"{cell} answered {r.status_code}")
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Cells: Cell %s did not answer the Leak tracker (%s)", cell, e)
        raise CellDown(cell) from None


async def identity(platform: str, account_id: str) -> dict[str, Any] | None:
    cell = _owner(platform, account_id)
    if cell is None:
        return None
    body = await _ask(cell, f"/fleet/leak-creators/{account_id}", {"platform": platform})
    me = body.get("me") if isinstance(body, dict) else None
    return me if isinstance(me, dict) else None


async def deactivated(keys: Iterable[tuple[str, str]]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    by_cell: dict[str, set[tuple[str, str]]] = defaultdict(set)
    unknown: set[tuple[str, str]] = set()
    for key in keys:
        if (cell := _owner(*key)) is None:
            unknown.add(key)
        else:
            by_cell[cell].add(key)
    cells_asked = sorted(by_cell)
    answers = await asyncio.gather(*(_ask(c, "/fleet/leak-creators") for c in cells_asked), return_exceptions=True)
    off: set[tuple[str, str]] = set()
    for cell, got in zip(cells_asked, answers):
        if not isinstance(got, dict):
            unknown |= by_cell[cell]
            continue
        deactivated = _status_keys(got.get("deactivated"))
        active = _status_keys(got.get("active"))
        off |= by_cell[cell] & deactivated
        unknown |= by_cell[cell] - deactivated - active
    return off, unknown


def _status_keys(rows: object) -> set[tuple[str, str]]:
    if not isinstance(rows, list):
        return set()
    return {(p, a) for row in rows if isinstance(row, dict)
            and isinstance(p := row.get("platform"), str) and isinstance(a := row.get("account_id"), str)}


def _caller_ok(authorization: str | None) -> bool:
    import actor_token
    return actor_token.call_ok(authorization, AUD)


@cell_router.get("/fleet/leak-creators")
async def deactivated_here(authorization: Annotated[str | None, Header()] = None):
    if not _caller_ok(authorization):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    import account_health
    off = await account_health.deactivated_ids()
    result = {"deactivated": [], "active": []}
    for aid, platform in sorted(cell_mode._owned_platforms().items()):
        status = "deactivated" if aid in off or not _available_here(aid) else "active"
        result[status].append({"platform": platform, "account_id": aid})
    return result


@cell_router.get("/fleet/leak-creators/{account_id}")
async def identity_here(account_id: str, platform: str, authorization: Annotated[str | None, Header()] = None):
    if not _caller_ok(authorization):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if not cell_mode.owned(platform, account_id):
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=409)
    if platform != "onlyfans" or not _available_here(account_id):
        return {"me": None}
    import account_page
    seen = await account_page.of_me(account_id)
    return {"me": {k: seen.get(k) for k in ("username", "name")} if seen else None}
