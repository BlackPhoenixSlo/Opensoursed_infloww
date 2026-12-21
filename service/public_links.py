from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import Enum, auto
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Annotated, Any, Protocol, TypeVar

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, StrictStr

import cell_mode

log = logging.getLogger("of-relay.public_links")

KINDS = frozenset({"slug", "share"})
CALL_TIMEOUT_S = 10.0
POLL_S = 300.0
AUD = "public-links"
VAULT_AUD = "vault-still"
router = APIRouter()
cell_router = APIRouter()
_scanned: dict[str, tuple[str, int | None, frozenset[str]]] = {}
_OWNER_VERIFIED = "X-Public-Link-Owner-Verified"
_DROP = frozenset({"host", "cookie", "authorization", "content-length", "connection", "keep-alive", "te", "upgrade",
                   "transfer-encoding", "proxy-authorization", "accept-encoding", "x-cell-expect", "x-cell-id",
                   "x-account-id", "x-cell-gen", "x-public-link-owner", _OWNER_VERIFIED.lower()})
_KEEP = frozenset({"content-type", "location", "cache-control", "x-robots-tag", "referrer-policy",
                   "content-security-policy", "retry-after"})
_DOWN_PAGE = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"robots\" "
              "content=\"noindex,nofollow\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
              "<title>Try again</title></head><body style=\"font:15px system-ui,sans-serif;text-align:center;"
              "padding:3em\">This link is not available right now. Try again in a minute.</body></html>")


class Taken(Exception):
    pass


class Conflict(Exception):
    pass


class Pending(Exception):
    pass


class Reservation(Enum):
    CREATED = auto()
    HELD = auto()
    TAKEN = auto()
    CONFLICT = auto()


def cells() -> bool:
    return bool(os.environ.get("OI_CELL_MAP"))


def resolves_here() -> bool:
    return cells() and cell_mode.is_control()


def share_key(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _db_path() -> str:
    from agency_copy import db_path
    from db.engine import sync_database_url
    return db_path(sync_database_url())


_DB_LOCAL = threading.local()
_http: tuple[Any, httpx.AsyncClient] | None = None
_media_http: tuple[Any, httpx.AsyncClient] | None = None
MEDIA_CONNECTIONS = 16


def _pooled(cached: tuple[Any, httpx.AsyncClient] | None, connections: int) -> tuple[Any, httpx.AsyncClient]:
    loop = asyncio.get_running_loop()
    if cached and cached[0] is loop and not cached[1].is_closed:
        return cached
    return (loop, httpx.AsyncClient(
        timeout=CALL_TIMEOUT_S, limits=httpx.Limits(max_connections=connections, max_keepalive_connections=connections // 2),
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))))


def _http_client() -> httpx.AsyncClient:
    global _http
    _http = _pooled(_http, 64)
    return _http[1]


def _media_client() -> httpx.AsyncClient:
    global _media_http
    _media_http = _pooled(_media_http, MEDIA_CONNECTIONS)
    return _media_http[1]


def _ino(path: str) -> int | None:
    try:
        return os.stat(path).st_ino
    except FileNotFoundError:
        return None

@contextlib.contextmanager
def _db(path: str):
    conns = _DB_LOCAL.__dict__.setdefault("conns", {})
    ino = _ino(path)
    cached = conns.get(path)
    if not cached or cached[0] != ino or ino is None:
        if cached:
            with contextlib.suppress(Exception): cached[1].close()
        db = sqlite3.connect(path, timeout=30, isolation_level=None)
        db.execute("PRAGMA busy_timeout=30000")
        conns[path] = (ino, db)
    db = conns[path][1]
    try:
        yield db
    finally:
        if db.in_transaction:
            with contextlib.suppress(sqlite3.Error): db.rollback()


def install(sync_url: str) -> None:
    from agency_copy import db_path
    with _db(db_path(sync_url)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS public_keys (kind TEXT NOT NULL, key TEXT NOT NULL,"
                   " platform TEXT NOT NULL, account_id TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0,"
                   " PRIMARY KEY (kind, key))")
        if "confirmed" not in {row[1] for row in db.execute("PRAGMA table_info(public_keys)")}:
            db.execute("ALTER TABLE public_keys ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0")

        db.execute("CREATE TABLE IF NOT EXISTS public_key_conflicts (kind TEXT NOT NULL, key TEXT NOT NULL,"
                   " PRIMARY KEY (kind, key))")


def take(path: str, kind: str, key: str, platform: str, account_id: str, *,
         seeding: bool = False) -> Reservation:
    with _db(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM public_key_conflicts WHERE kind = ? AND key = ?", (kind, key)).fetchone():
            db.execute("ROLLBACK")
            return Reservation.CONFLICT
        row = db.execute("SELECT platform, account_id FROM public_keys WHERE kind = ? AND key = ?",
                         (kind, key)).fetchone()
        if row is not None and row != (platform, account_id):
            if seeding:
                db.execute("INSERT OR IGNORE INTO public_key_conflicts VALUES (?, ?)", (kind, key))
            db.execute("COMMIT")
            if seeding:
                log.error("Cells: conflicted public %s key for %s:%s and %s:%s", kind, platform, account_id, *row)
            return Reservation.TAKEN
        if row is None:
            db.execute("INSERT INTO public_keys VALUES (?, ?, ?, ?, ?)",
                       (kind, key, platform, account_id, not seeding))
        db.execute("COMMIT")
        return Reservation.CREATED if row is None else Reservation.HELD


def drop(path: str, kind: str, key: str, platform: str, account_id: str) -> None:
    with _db(path) as db:
        db.execute("DELETE FROM public_keys WHERE kind = ? AND key = ? AND platform = ? AND account_id = ?",
                   (kind, key, platform, account_id))


def holder(path: str, kind: str, key: str, *, confirmed_only: bool = False) -> tuple[str, str] | None:
    with _db(path) as db:
        row = db.execute(
            "SELECT p.platform, p.account_id, c.key IS NOT NULL, p.confirmed FROM (SELECT ? AS kind, ? AS key) k"
            " LEFT JOIN public_keys p USING (kind, key) LEFT JOIN public_key_conflicts c USING (kind, key)",
            (kind, key),
        ).fetchone()
    if row[2]:
        raise Conflict(key)
    if confirmed_only and row[3] == 0:
        raise Pending(key)
    return (row[0], row[1]) if row[0] is not None else None


def seed(path: str, cell: str, keys: list[dict], placed: dict[str, str]) -> tuple[int, int]:
    took = lost = 0
    for k in keys:
        if placed.get(f"{k['platform']}:{k['account_id']}") != cell:
            continue
        won = take(path, k["kind"], k["key"], k["platform"], k["account_id"], seeding=True)
        if won in (Reservation.CREATED, Reservation.HELD):
            took += 1
            continue
        lost += 1
    return took, lost


class _Key(BaseModel):
    kind: StrictStr
    key: StrictStr
    platform: StrictStr
    account_id: StrictStr


def _asker(body: _Key, authorization: str | None) -> tuple[str | None, JSONResponse | None]:
    from agency_copy import caller
    cell = caller(authorization)
    if cell is None:
        return None, JSONResponse({"detail": "forbidden"}, status_code=403)
    if body.kind not in KINDS or not body.key or len(body.key) > 128 or not body.account_id:
        return None, JSONResponse({"detail": {"error": "bad_public_key"}}, status_code=422)
    try:
        placed = cell_mode.read_placement()["accounts"]
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return None, JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    if placed.get(f"{body.platform}:{body.account_id}") != cell:
        return None, JSONResponse({"detail": {"error": "not_owner"}}, status_code=403)
    return cell, None


@router.post("/fleet/public-keys")
def take_key(body: _Key, authorization: Annotated[str | None, Header()] = None):
    cell, denied = _asker(body, authorization)
    if cell is None:
        return denied
    won = take(_db_path(), **body.model_dump())
    if won is not Reservation.CREATED:
        return JSONResponse({"detail": {"error": f"{body.kind}_taken"}}, status_code=409)
    return {"held": True, "created": True}


@router.post("/fleet/public-keys/release")
def release_key(body: _Key, authorization: Annotated[str | None, Header()] = None):
    cell, denied = _asker(body, authorization)
    if cell is None:
        return denied
    drop(_db_path(), body.kind, body.key, body.platform, body.account_id)
    return {"released": True}


def _owned_platforms() -> dict[str, str]:
    return cell_mode._owned_platforms()


def _platform(account_id: str) -> str:
    platform = _owned_platforms().get(str(account_id))
    if platform is None:
        raise cell_mode.refusal(409, "not_owner", account_id=str(account_id))
    return platform


async def _to_control(path: str, body: dict) -> httpx.Response:
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    if not url:
        raise cell_mode.refusal(503, "control_unreachable", account_id=body["account_id"])
    try:
        return await _http_client().post(f"{url}{path}", json=body, headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"})
    except httpx.HTTPError as e:
        log.error("Cells: Control unreachable for public key %s of %s: %s", body["kind"], body["account_id"], e)
        raise cell_mode.refusal(503, "control_unreachable", account_id=body["account_id"]) from None


async def claim(kind: str, key: str, account_id: str) -> None:
    if not cells():
        return
    body = {"kind": kind, "key": key, "platform": _platform(account_id), "account_id": str(account_id)}
    if cell_mode.is_control():
        placed = cell_mode.read_placement()["accounts"]
        if placed.get(f"{body['platform']}:{body['account_id']}") != os.environ.get("OI_CELL_ID"):
            raise cell_mode.refusal(409, "not_owner", account_id=str(account_id))
        won = await asyncio.to_thread(take, _db_path(), **body)
        if won is not Reservation.CREATED:
            raise Taken(key)
        return
    r = await _to_control("/fleet/public-keys", body)
    if r.status_code == 409:
        raise Taken(key)
    if r.status_code != 200:
        log.error("Cells: Control answered %d to public key %s of %s", r.status_code, kind, account_id)
        raise cell_mode.refusal(503, "control_unreachable", account_id=str(account_id), status=r.status_code)
    try:
        created = r.json().get("created")
    except (ValueError, AttributeError):
        created = None
    if created is not True:
        log.error("Cells: Control did not report reservation ownership for %s of %s", kind, account_id)
        raise cell_mode.refusal(503, "public_keys_protocol_mismatch", account_id=str(account_id))


async def release(kind: str, key: str, account_id: str) -> None:
    if not cells():
        return
    try:
        body = {"kind": kind, "key": key, "platform": _platform(account_id), "account_id": str(account_id)}
        if cell_mode.is_control():
            await asyncio.to_thread(drop, _db_path(), **body)
            return
        r = await _to_control("/fleet/public-keys/release", body)
        r.raise_for_status()
    except Exception as e:
        log.warning("Cells: public key %s of %s not released on Control (%s)",
                    kind, account_id, getattr(e, "detail", e))


def _miss(kind: str) -> HTTPException:
    return HTTPException(404, "unknown link" if kind == "slug" else "Not found")


def _down(request: Request, kind: str, why: str) -> Response:
    log.warning("Cells: public %s link not served: %s", kind, why)
    headers = {"Cache-Control": "no-store", "Retry-After": "30"}
    if kind == "slug" and request.method == "GET":
        return HTMLResponse(_DOWN_PAGE, status_code=503, headers=headers)
    return JSONResponse({"detail": "This link is not available right now. Try again in a minute."},
                        status_code=503, headers=headers)


def _relay_base(c: dict) -> str:
    relay = c["relay"]
    return (relay if "://" in relay else f"http://{relay}").rstrip("/")


class _OwnedRow(Protocol):
    account_id: str


_Row = TypeVar("_Row", bound=_OwnedRow)
_Result = TypeVar("_Result")


async def resolve(request: Request, kind: str, key: str, load: Callable[[], Awaitable[_Row | None]],
                  serve: Callable[[_Row], Awaitable[_Result]], *, response: Response) -> Response | _Result:
    async def local(owner: str | None = None) -> _Result:
        row = await load()
        if row is None or (owner is not None and row.account_id != owner):
            raise _miss(kind)
        return await serve(row)

    if not resolves_here():
        expected = request.headers.get("x-public-link-owner") if cell_mode.cells_on() else None
        if expected is None:
            return await local()
        platform, sep, account_id = expected.partition(":")
        if not sep or _owned_platforms().get(account_id) != platform:
            raise _miss(kind)
        result = await local(account_id)
        reply = result if isinstance(result, Response) else response
        reply.headers[_OWNER_VERIFIED] = expected
        return result
    try:
        held = await asyncio.to_thread(holder, _db_path(), kind, key, confirmed_only=True)
    except Conflict:
        return _down(request, kind, "conflicting owners")
    except Pending:
        return _down(request, kind, "index backfill incomplete")
    try:
        placement = cell_mode.read_placement()
        if held is None:
            if not _inventory_complete(placement):
                return _down(request, kind, "index backfill incomplete")
            raise _miss(kind)
        cell = placement["accounts"].get(f"{held[0]}:{held[1]}")
        c = placement["cells"].get(cell) if cell else None
    except (KeyError, OSError, ValueError, AttributeError, TypeError) as e:
        return _down(request, kind, f"Placement unreadable ({e})")
    if cell is None:
        raise _miss(kind)
    if cell == os.environ.get("OI_CELL_ID"):
        return await local(held[1])
    if not isinstance(c, dict) or c.get("state", "live") != "live" or "relay" not in c:
        return _down(request, kind, f"Cell {cell} is not live")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP}
    headers["X-Public-Link-Owner"] = f"{held[0]}:{held[1]}"
    headers["X-Cell-Expect"] = f"{cell}.{c.get('epoch')}"
    if "x-forwarded-for" not in request.headers and request.client:
        headers["X-Forwarded-For"] = request.client.host
    try:
        r = await _http_client().request(request.method, _relay_base(c) + request.url.path, params=request.url.query, content=await request.body(), headers=headers)
    except httpx.HTTPError as e:
        return _down(request, kind, f"Cell {cell} did not answer ({type(e).__name__})")
    if r.status_code == 409:
        return _down(request, kind, f"Cell {cell} is not epoch {c.get('epoch')}")
    if r.status_code < 400 and r.headers.get(_OWNER_VERIFIED) != headers["X-Public-Link-Owner"]:
        return _down(request, kind, f"Cell {cell} did not verify the public link owner")
    return Response(r.content, status_code=r.status_code,
                    headers={k: v for k, v in r.headers.items() if k.lower() in _KEEP})


async def held_here() -> list[dict[str, str]]:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import LinkShare, TrackingLink
    plat = _owned_platforms()
    async with get_session() as s:
        links = (await s.execute(select(TrackingLink.slug, TrackingLink.account_id))).all()
        shares = (await s.execute(select(LinkShare.secret, LinkShare.account_id).where(
            LinkShare.revoked_at.is_(None), LinkShare.expires_at > datetime.utcnow()))).all()
    return ([{"kind": "slug", "key": k, "platform": plat[a], "account_id": a} for k, a in links if a in plat]
            + [{"kind": "share", "key": share_key(k), "platform": plat[a], "account_id": a}
               for k, a in shares if a in plat])


@cell_router.get("/fleet/public-keys/held")
async def held(authorization: Annotated[str | None, Header()] = None):
    import actor_token
    if not actor_token.call_ok(authorization, AUD):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    return {"keys": await held_here()}


async def call_cell(cell: str, aud: str, path: str) -> httpx.Response:
    import actor_token
    c = cell_mode.read_placement()["cells"][cell]
    return await _http_client().get(_relay_base(c) + path, headers={"Authorization": f"Bearer {actor_token.mint_call(aud)}"})


async def stream_cell(cell: str, aud: str, path: str, timeout: float) -> httpx.Response:
    import actor_token
    c = cell_mode.read_placement()["cells"][cell]
    client = _media_client()
    req = client.build_request("GET", _relay_base(c) + path, timeout=timeout, headers={
        "Authorization": f"Bearer {actor_token.mint_call(aud)}", "Accept-Encoding": "identity"})
    return await client.send(req, stream=True)


def _scan_target(placement: dict, cell: str) -> tuple[str, int | None, frozenset[str]]:
    target = placement["cells"][cell]
    accounts = frozenset(key for key, owner in placement["accounts"].items() if owner == cell)
    return target.get("relay", ""), target.get("epoch"), accounts


def _inventory_complete(placement: dict) -> bool:
    return all(_scanned.get(cid) == _scan_target(placement, cid) for cid in _inventory_cells(placement))


def _confirm_seeded(path: str) -> None:
    with _db(path) as db:
        db.execute("UPDATE public_keys SET confirmed = 1 WHERE confirmed = 0")


def _inventory_cells(placement: dict) -> set[str]:
    return {cid for cid, c in placement["cells"].items() if c.get("state", "live") == "live"} | (
        set(placement["accounts"].values()) & placement["cells"].keys())


async def backfill_once() -> dict[str, Any]:
    placement = cell_mode.read_placement()
    me, path, out = os.environ.get("OI_CELL_ID"), _db_path(), {}
    wanted = _inventory_cells(placement)
    for cell in _scanned.keys() - wanted:
        del _scanned[cell]
    for cell in sorted(wanted):
        try:
            if cell == me:
                keys = await held_here()
            else:
                r = await call_cell(cell, AUD, "/fleet/public-keys/held")
                r.raise_for_status()
                keys = r.json()["keys"]
                if not isinstance(keys, list) or not all(
                    isinstance(k, dict) and k.get("kind") in KINDS
                    and all(isinstance(k.get(f), str) and k[f] for f in ("key", "platform", "account_id"))
                    for k in keys
                ):
                    raise ValueError("invalid public-key inventory")
            out[cell] = await asyncio.to_thread(seed, path, cell, keys, placement["accounts"])
            _scanned[cell] = _scan_target(placement, cell)
        except Exception as e:
            out[cell] = f"{type(e).__name__}: {e}"[:200]
            log.warning("Cells: public link backfill from %s failed (%s)", cell, out[cell])
    if _inventory_complete(cell_mode.read_placement()):
        await asyncio.to_thread(_confirm_seeded, path)
    return out


async def backfill_forever() -> None:
    backoff = 2.0
    while True:
        try:
            got = await backfill_once()
            log.info("Cells: public link backfill %s", got)
            missed = any(isinstance(v, str) for v in got.values())
        except Exception:
            log.exception("Cells: public link backfill failed")
            missed = True
        backoff = min(backoff * 2, POLL_S) if missed else POLL_S
        await asyncio.sleep(backoff)


def _cell_of(account_id: str) -> str | None:
    accounts = cell_mode.read_placement()["accounts"]
    return next((cell for k, cell in accounts.items() if k.partition(":")[2] == account_id), None)


async def vault_still(account_id: str, media_id: int) -> bytes | None:
    if not resolves_here() or str(account_id) in cell_mode.owned_ids():
        return None
    try:
        cell = _cell_of(str(account_id))
        if cell is None:
            raise HTTPException(404, "That vault item is gone.")
        r = await call_cell(cell, VAULT_AUD, f"/fleet/vault-stills/{account_id}/{media_id}")
    except (KeyError, OSError, ValueError, TypeError, RuntimeError, httpx.HTTPError) as e:
        log.warning("Cells: vault still %s/%s: the Creator's Cell did not answer (%s)", account_id, media_id,
                    type(e).__name__)
        raise HTTPException(503, "The Creator's Cell is not answering. Try again in a minute.") from None
    if r.status_code == 200:
        return r.content
    detail = "Couldn't fetch that photo from OnlyFans. Try again."
    with contextlib.suppress(ValueError, AttributeError):
        got = r.json().get("detail")
        detail = got if isinstance(got, str) else detail
    raise HTTPException(r.status_code if r.status_code in (404, 415, 502) else 503, detail)


@cell_router.get("/fleet/vault-stills/{account_id}/{media_id}")
async def vault_still_here(account_id: str, media_id: int, authorization: Annotated[str | None, Header()] = None):
    import actor_token
    if not actor_token.call_ok(authorization, VAULT_AUD):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if account_id not in cell_mode.owned_ids():
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=409)
    from bio_pages.admin import vault_still_bytes
    return Response(await vault_still_bytes(account_id, media_id), media_type="application/octet-stream")
