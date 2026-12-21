from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Header
from fastapi.responses import JSONResponse, Response
from sqlalchemy import and_, or_, select, text, update
from starlette.concurrency import iterate_in_threadpool

import cell_mode
import send_ops
from db.engine import get_session
from db.models import Post, S4SMedia, S4SPost, S4SProfile, S4SRequest, S4SSlot

log = logging.getLogger("of-relay.s4s_cells")
router = APIRouter()
cell_router = APIRouter()

SYNC = "/fleet/s4s/sync"
CLAIM = "/fleet/s4s/claim"
STILL_AUD = "s4s-still"
MEDIA_AUD = "s4s-media"
MEDIA_CHUNK = 256 * 1024
MEDIA_TIMEOUT_S = 60.0
MEDIA_MAX_S = 2 * 3600.0
TICK_S = 3.0
IDLE_TICK_S = 30.0
CALL_TIMEOUT_S = 10.0
CLAIM_TIMEOUT_S = 5.0
RETRY_S = 60
PUBLICATION_UNCERTAIN = "uncertain"
POST_REMOVED = "post_removed"
WINDOW = timedelta(hours=25)
PROFILE_FIELDS = ("opted_in", "discovery_visible", "daily_limit", "display_name", "username", "avatar_url")
SLOT_FIELDS = ("status", "reason", "of_post_id", "posted_at", "remove_at")
# A Cell's report only moves Control's order forward; canceled and failed are both final.
_RANK = {"scheduled": 0, "posting": 1, "posted": 2, "canceled": 3, "failed": 3}
UNPLACED = "S4S media needs both Creators placed on a Cell"


def data_cell() -> bool:
    return bool(os.environ.get("OI_CELL_MAP")) and cell_mode.role() == "data"


def control() -> bool:
    return bool(os.environ.get("OI_CELL_MAP")) and cell_mode.is_control()


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"}


def _url(route: str) -> str:
    return os.environ["OI_CELL_CONTROL_URL"].rstrip("/") + route


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else None


def _dt(v: object) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def cell_of(account_id: str) -> str | None:
    try:
        keys = cell_mode.read_placement()["accounts"]
    except (KeyError, OSError, ValueError, TypeError):
        return None
    return next((c for k, c in keys.items() if k.partition(":")[2] == account_id), None)


def media_unplaced(poster: str, partner: str) -> str | None:
    if not control():
        return None
    a, b = cell_of(poster), cell_of(partner)
    return UNPLACED if a is None or b is None else None


async def _stub_accounts(s, ids) -> None:
    for aid in ids:
        await s.execute(text("INSERT INTO accounts (id, is_active_default) SELECT :a, 0"
                             " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = :a)"), {"a": aid})



async def _summaries(s) -> list[dict[str, Any]]:
    from s4s_media import post_media
    plat = cell_mode._owned_platforms()
    ids = list(plat)
    if not ids:
        return []
    profiles = {p.account_id: p for p in (await s.execute(
        select(S4SProfile).where(S4SProfile.account_id.in_(ids)))).scalars()}
    primary: dict[str, S4SPost] = {}
    for p in (await s.execute(select(S4SPost).where(S4SPost.account_id.in_(ids))
                              .order_by(S4SPost.is_primary.desc(), S4SPost.id))).scalars():
        primary.setdefault(p.account_id, p)
    media = await post_media(s, [p.id for p in primary.values()])
    out = []
    for aid in ids:
        p, post = profiles.get(aid), primary.get(aid)
        out.append({
            "platform": plat[aid], "account_id": aid,
            "profile": None if p is None else {k: getattr(p, k) for k in PROFILE_FIELDS},
            "primary": None if post is None else {
                "caption": post.caption,
                "media": [{"vault_media_id": m["vault_media_id"], "media_type": m["media_type"]}
                          for m in media.get(post.id, [])]},
        })
    return out


async def _statuses(s, now: datetime) -> list[dict[str, Any]]:
    ids = list(cell_mode.owned_ids())
    rows = (await s.execute(select(S4SSlot).where(
        S4SSlot.poster_account_id.in_(ids), S4SSlot.slot_at >= now - WINDOW,
        or_(S4SSlot.status.in_(("posted", "canceled", "failed")),
            and_(S4SSlot.status == "posting", S4SSlot.reason == PUBLICATION_UNCERTAIN))))).scalars().all()
    post_ids = {r.post_id for r in rows if r.post_id is not None}
    deleted = set((await s.scalars(select(Post.id).where(
        Post.id.in_(post_ids), Post.status == "deleted"))).all()) if post_ids else set()
    return [{"id": r.id, "request_id": r.request_id, "status": r.status,
             "reason": POST_REMOVED if r.status == "posted" and r.post_id in deleted else r.reason,
             "of_post_id": r.of_post_id,
             "posted_at": _iso(r.posted_at), "remove_at": _iso(r.remove_at)} for r in rows]


# Control's media ids are its mirror's; a Cell keeps the owner's own rows, so they map back by vault id.
async def _local_media(s, account_id: str, entries: list[dict[str, Any]]) -> str:
    vault = [int(m["vault_media_id"]) for m in entries]
    by_vault = {v: i for i, v in (await s.execute(select(S4SMedia.id, S4SMedia.vault_media_id).where(
        S4SMedia.account_id == account_id, S4SMedia.vault_media_id.in_(vault)))).all()} if vault else {}
    for vid, entry in zip(vault, entries):
        if vid not in by_vault:
            row = S4SMedia(account_id=account_id, vault_media_id=vid, media_type=entry["media_type"])
            s.add(row)
            await s.flush()
            by_vault[vid] = row.id
    return json.dumps([{"id": by_vault[v], "media_type": m["media_type"]} for v, m in zip(vault, entries)])


async def _materialize(o: dict[str, Any]) -> str:
    from automation_executor import enqueue_job
    from s4s_schedule_api import move_slot
    rq = o["request"]
    poster, partner = str(o["poster_account_id"]), str(o["partner_account_id"])
    if poster not in cell_mode.owned_ids():
        return "not_owned"
    async with get_session() as s:
        have = await s.get(S4SSlot, o["id"])
        if have is not None:
            if (have.request_id, have.poster_account_id) != (rq["id"], poster):
                log.error("Cells: S4S order %s clashes with a different local slot; not taken", o["id"])
                return "clash"
            if o["status"] == "canceled" and have.status == "scheduled":
                await move_slot(s, have, "scheduled", {"status": "canceled", "reason": o.get("reason") or "canceled"},
                                action="s4s.slot_cancel", audit={"actor": "control", "reason": o.get("reason")},
                                agency_user_id=None, employee_id=None)
                return "canceled"
            return "kept"
        if o["status"] != "scheduled":
            return "skipped"
        await _stub_accounts(s, (rq["from_account_id"], rq["to_account_id"]))
        r = await s.get(S4SRequest, rq["id"])
        if r is None:
            s.add(S4SRequest(
                id=rq["id"], from_account_id=rq["from_account_id"], to_account_id=rq["to_account_id"],
                slot_at=_dt(rq["slot_at"]), from_caption=rq["from_caption"], to_caption=rq["to_caption"],
                from_projection_json=rq["from_projection_json"], to_projection_json=rq["to_projection_json"],
                from_media_json=await _local_media(s, rq["from_account_id"], rq["from_media"]),
                to_media_json=await _local_media(s, rq["to_account_id"], rq["to_media"]),
                status=rq["status"], created_at=_dt(rq["created_at"]), answered_at=_dt(rq["answered_at"])))
            await s.flush()
        elif (r.from_account_id, r.to_account_id) != (rq["from_account_id"], rq["to_account_id"]):
            log.error("Cells: S4S request %s clashes with a different local request; order %s not taken",
                      rq["id"], o["id"])
            return "clash"
        slot = S4SSlot(id=o["id"], request_id=rq["id"], poster_account_id=poster, partner_account_id=partner,
                       text=o["text"], slot_at=_dt(o["slot_at"]), status="scheduled")
        s.add(slot)
        await s.flush()
        slot.job_id = await enqueue_job(poster, "s4s_post", payload={"slot_id": slot.id}, run_at=slot.slot_at,
                                        session=s)
        return "added"


async def sync_once(client) -> dict[str, int]:
    now = datetime.utcnow()
    async with get_session() as s:
        body = {"profiles": await _summaries(s), "slots": await _statuses(s, now)}
    r = await client.post(_url(SYNC), json=body)
    r.raise_for_status()
    out: dict[str, int] = {}
    for o in r.json().get("orders") or []:
        try:
            got = await _materialize(o)
        except Exception:  # noqa: BLE001 — one bad order never stops the others; the next tick retries it
            log.exception("Cells: S4S order %s not taken", o.get("id"))
            got = "error"
        out[got] = out.get(got, 0) + 1
    return out


def next_sleep(result: dict[str, int]) -> float:
    return TICK_S if any(result.get(k) for k in ("added", "canceled", "error")) else IDLE_TICK_S


async def sync_forever() -> None:
    import httpx
    down_since: float | None = None
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S, headers=_headers()) as client:
        while True:
            pause = TICK_S
            try:
                pause = next_sleep(await sync_once(client))
                if down_since is not None:
                    log.warning("Cells: S4S sync reaches Control again after %.0f s", time.monotonic() - down_since)
                    down_since = None
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — Control down: orders and reports wait for the next tick
                if down_since is None:
                    down_since = time.monotonic()
                    log.error("Cells: S4S sync with Control failed (%s: %s); retrying every %.0f s",
                              type(e).__name__, e, TICK_S)
            await asyncio.sleep(pause)


class ControlDown(Exception):
    pass


async def claim(account_id: str, slot_id: int) -> str | None:
    import httpx
    body = {"platform": cell_mode._owned_platforms().get(account_id, ""), "account_id": account_id,
            "slot_id": slot_id}
    if not os.environ.get("OI_CELL_CONTROL_URL"):
        raise ControlDown("OI_CELL_CONTROL_URL unset")
    try:
        async with httpx.AsyncClient(timeout=CLAIM_TIMEOUT_S, headers=_headers()) as client:
            r = await client.post(_url(CLAIM), json=body)
    except httpx.HTTPError as e:
        raise ControlDown(f"{type(e).__name__}: {e}") from None
    try:
        out = r.json()
    except ValueError:
        out = None
    if r.status_code not in (200, 404) or not isinstance(out, dict) or "claimed" not in out:
        raise ControlDown(f"HTTP {r.status_code}")
    reason = str(out.get("reason") or "canceled")
    if out.get("claimed"):
        return None
    if reason == "writes_paused":
        raise send_ops.SendRefused(503, reason)
    if reason == "not_placed":
        raise ControlDown(reason)
    return reason


async def media_from_control(slot_id: int, vault_media_id: int, folder: Path) -> Path:
    from public_links import _media_client
    from s4s_media import _EXT_OF, MediaMissing
    if not os.environ.get("OI_CELL_CONTROL_URL"):
        raise ControlDown("OI_CELL_CONTROL_URL unset")
    client = _media_client()
    req = client.build_request("GET", _url(f"/fleet/s4s/slots/{slot_id}/media/{vault_media_id}"),
                               timeout=MEDIA_TIMEOUT_S, headers={**_headers(), "Accept-Encoding": "identity"})
    dest: Path | None = None
    try:
        async with asyncio.timeout(MEDIA_MAX_S):
            r = await client.send(req, stream=True)
            try:
                if r.status_code == 404:
                    raise MediaMissing(vault_media_id)
                if r.status_code != 200:
                    raise ControlDown(f"HTTP {r.status_code}")
                ct = r.headers.get("content-type", "").partition(";")[0].strip().lower()
                ext = _EXT_OF.get(ct)
                if ext is None:
                    raise ControlDown(f"not media: {ct or 'no content type'}")
                want = _exact_length(r.headers.get("content-length"), r.headers.get("content-encoding"))
                dest, got = folder / f"{vault_media_id}{ext}", 0
                with dest.open("wb") as f:
                    async for chunk in r.aiter_bytes(MEDIA_CHUNK):
                        await asyncio.to_thread(f.write, chunk)
                        got += len(chunk)
                if not got:
                    raise ControlDown("empty media body")
                if "Content-Length" in want and got != int(want["Content-Length"]):
                    raise ControlDown(f"media cut short at {got} of {want['Content-Length']} bytes")
            finally:
                await r.aclose()
    except BaseException:
        if dest is not None:
            dest.unlink(missing_ok=True)
        raise
    return dest



def _placed(cell: str) -> dict[str, str]:
    return {k.partition(":")[2]: k.partition(":")[0]
            for k, c in cell_mode.read_placement()["accounts"].items() if c == cell}


def _clean_profile(p: object) -> dict[str, Any] | None:
    if not isinstance(p, dict):
        return None
    limit = p.get("daily_limit")
    name, user, avatar = p.get("display_name"), p.get("username"), p.get("avatar_url")
    if (not isinstance(p.get("opted_in"), bool) or not isinstance(p.get("discovery_visible"), bool)
            or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 3
            or not isinstance(name, str) or not isinstance(user, str)
            or not (avatar is None or isinstance(avatar, str))):
        return None
    return {"opted_in": p["opted_in"], "discovery_visible": p["discovery_visible"], "daily_limit": limit,
            "display_name": name[:64], "username": user[:64], "avatar_url": avatar}


def _clean_primary(p: object) -> dict[str, Any] | None:
    if not isinstance(p, dict) or not isinstance(p.get("caption"), str):
        return None
    media = [m for m in p.get("media") or [] if isinstance(m, dict) and isinstance(m.get("vault_media_id"), int)
             and not isinstance(m.get("vault_media_id"), bool) and isinstance(m.get("media_type"), str)]
    return {"caption": p["caption"], "media": media}


async def _apply_profile(account_id: str, prof: dict[str, Any] | None, prim: dict[str, Any] | None) -> None:
    from agency_context import AgencyContext
    from s4s_schedule_api import opt_out_cascade
    from tenant_keys import owners_of
    now = datetime.utcnow()
    async with get_session() as s:
        row = (await s.execute(select(S4SProfile).where(S4SProfile.account_id == account_id))).scalar_one_or_none()
        if prof is None and row is not None:
            prof = {k: getattr(row, k) for k in PROFILE_FIELDS} | {"opted_in": False}
        was_on = row is not None and bool(row.opted_in)
        if prof is not None:
            if row is None:
                await _stub_accounts(s, (account_id,))
                row = S4SProfile(account_id=account_id, **prof)
                s.add(row)
            else:
                for k, v in prof.items():
                    if getattr(row, k) != v:
                        setattr(row, k, v)
        posts = (await s.execute(select(S4SPost).where(S4SPost.account_id == account_id)
                                 .order_by(S4SPost.id))).scalars().all()
        mirror = posts[0] if posts else None
        for extra in posts[1:]:
            await s.delete(extra)
        if prim is None:
            if mirror is not None:
                await s.execute(update(S4SMedia).where(S4SMedia.post_id == mirror.id).values(post_id=None))
                await s.delete(mirror)
        else:
            if mirror is None:
                mirror = S4SPost(account_id=account_id, caption=prim["caption"], is_primary=True)
                s.add(mirror)
                await s.flush()
            elif mirror.caption != prim["caption"] or not mirror.is_primary:
                mirror.caption, mirror.is_primary = prim["caption"], True
            have = {m.vault_media_id: m for m in (await s.execute(
                select(S4SMedia).where(S4SMedia.post_id == mirror.id))).scalars()}
            want = {m["vault_media_id"]: m["media_type"] for m in prim["media"]}
            for vid, m in have.items():
                if vid not in want:
                    m.post_id = None
            for vid, kind in want.items():
                if vid not in have:
                    s.add(S4SMedia(account_id=account_id, post_id=mirror.id, vault_media_id=vid, media_type=kind))
        await s.flush()
        if was_on and row is not None and not row.opted_in:
            agency = next(iter(await owners_of(account_id)), "")
            await opt_out_cascade(s, AgencyContext(agency_user_id=agency, employee_id=None, is_owner=True,
                                                   is_master=False), account_id, now)


async def _media_of(s, raw: str | None) -> list[dict[str, Any]]:
    ids = [int(m["id"]) for m in json.loads(raw)] if raw else []
    if not ids:
        return []
    rows = {i: (v, t) for i, v, t in (await s.execute(
        select(S4SMedia.id, S4SMedia.vault_media_id, S4SMedia.media_type).where(S4SMedia.id.in_(ids)))).all()}
    return [{"vault_media_id": rows[i][0], "media_type": rows[i][1]} for i in ids if i in rows]


async def _apply_status(s, slot: S4SSlot, st: dict[str, Any]) -> bool:
    new = st.get("status")
    reason = st.get("reason")
    confirmed = {"posting": PUBLICATION_UNCERTAIN, "posted": POST_REMOVED}
    same_status_update = (new == slot.status and reason is not None and
                          reason == confirmed.get(new) and reason != slot.reason)
    if new not in _RANK or (_RANK[new] <= _RANK.get(slot.status, 0) and not same_status_update):
        return False
    values: dict[str, Any] = {"status": new, "reason": st.get("reason") if isinstance(st.get("reason"), str) else None}
    if isinstance(st.get("of_post_id"), int):
        values["of_post_id"] = st["of_post_id"]
    for k in ("posted_at", "remove_at"):
        if (v := _dt(st.get(k))) is not None:
            values[k] = v
    moved = await s.execute(update(S4SSlot).where(S4SSlot.id == slot.id, S4SSlot.status == slot.status)
                            .values(**values).execution_options(synchronize_session=False))
    return moved.rowcount == 1


async def _orders(s, ids: list[str], now: datetime) -> list[dict[str, Any]]:
    slots = (await s.execute(select(S4SSlot).where(
        S4SSlot.poster_account_id.in_(ids), S4SSlot.slot_at >= now - WINDOW).order_by(S4SSlot.id))).scalars().all()
    requests = {r.id: r for r in (await s.execute(
        select(S4SRequest).where(S4SRequest.id.in_({sl.request_id for sl in slots})))).scalars()} if slots else {}
    out = []
    for sl in slots:
        r = requests[sl.request_id]
        out.append({
            "id": sl.id, "poster_account_id": sl.poster_account_id, "partner_account_id": sl.partner_account_id,
            "text": sl.text, "slot_at": _iso(sl.slot_at), "status": sl.status, "reason": sl.reason,
            "request": {
                "id": r.id, "from_account_id": r.from_account_id, "to_account_id": r.to_account_id,
                "slot_at": _iso(r.slot_at), "from_caption": r.from_caption, "to_caption": r.to_caption,
                "from_projection_json": r.from_projection_json, "to_projection_json": r.to_projection_json,
                "from_media": await _media_of(s, r.from_media_json), "to_media": await _media_of(s, r.to_media_json),
                "status": r.status, "created_at": _iso(r.created_at), "answered_at": _iso(r.answered_at)},
        })
    return out


def _cell_or_403(authorization: str | None) -> str | JSONResponse:
    from agency_copy import caller
    cell = caller(authorization)
    return JSONResponse({"detail": "forbidden"}, status_code=403) if cell is None else cell


@router.post(SYNC)
async def take_sync(body: Annotated[dict, Body()], authorization: Annotated[str | None, Header()] = None):
    cell = _cell_or_403(authorization)
    if isinstance(cell, JSONResponse):
        return cell
    try:
        placed = _placed(cell)
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    refused = 0
    for p in body.get("profiles") if isinstance(body.get("profiles"), list) else []:
        aid = p.get("account_id") if isinstance(p, dict) else None
        if not isinstance(aid, str) or not placed.get(aid) or placed[aid] != p.get("platform"):
            refused += 1
            continue
        await _apply_profile(aid, _clean_profile(p.get("profile")), _clean_primary(p.get("primary")))
    moved = 0
    reports = {st["id"]: st for st in body.get("slots") or [] if isinstance(st, dict) and isinstance(st.get("id"), int)}
    now = datetime.utcnow()
    async with get_session() as s:
        if reports:
            for slot in (await s.execute(select(S4SSlot).where(S4SSlot.id.in_(list(reports))))).scalars().all():
                if slot.poster_account_id not in placed or reports[slot.id].get("request_id") != slot.request_id:
                    refused += 1
                    continue
                moved += await _apply_status(s, slot, reports[slot.id])
        orders = await _orders(s, list(placed), now)
    if refused:
        log.warning("Cells: S4S sync from %s: %d item(s) name a Creator not placed there", cell, refused)
    return {"orders": orders, "moved": moved, "refused": refused}


async def _partner_reason(s, slot: S4SSlot) -> str | None:
    from s4s_requests_api import _linked
    p = slot.partner_account_id
    opted = (await s.execute(select(S4SProfile.opted_in).where(S4SProfile.account_id == p))).scalar_one_or_none()
    return None if opted and p in await _linked(s, {p}) else "partner_opted_out"


@router.post(CLAIM)
async def take_claim(body: Annotated[dict, Body()], authorization: Annotated[str | None, Header()] = None):
    from s4s_api import live_posting
    from s4s_schedule_api import claim_slot, move_slot
    cell = _cell_or_403(authorization)
    if isinstance(cell, JSONResponse):
        return cell
    try:
        placed = _placed(cell)
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    aid, sid = body.get("account_id"), body.get("slot_id")
    if (not isinstance(aid, str) or not placed.get(aid) or placed[aid] != body.get("platform")
            or not isinstance(sid, int)):
        return JSONResponse({"claimed": False, "reason": "not_placed"}, status_code=404)
    async with get_session() as s:
        slot = await s.get(S4SSlot, sid)
        if slot is None or slot.poster_account_id != aid:
            return JSONResponse({"claimed": False, "reason": "no_order"}, status_code=404)
        if slot.status == "posting" and slot.reason == PUBLICATION_UNCERTAIN:
            return {"claimed": False, "reason": PUBLICATION_UNCERTAIN}
        if not live_posting():
            return {"claimed": False, "reason": "writes_paused"}
        if slot.status in ("scheduled", "posting") and (reason := await _partner_reason(s, slot)) is not None:
            await move_slot(s, slot, slot.status, {"status": "canceled", "reason": reason}, action="s4s.slot_cancel",
                            audit={"actor": "system", "reason": reason}, agency_user_id=None, employee_id=None)
            await s.refresh(slot)
        elif slot.status == "scheduled" and await claim_slot(s, slot, "scheduled", {"status": "posting"}):
            return {"claimed": True}
        else:
            await s.refresh(slot)
        if slot.status == "posting":
            return {"claimed": True}
        return {"claimed": False, "reason": slot.reason or slot.status}


async def still_from_cell(account_id: str, vault_media_id: int) -> tuple[bytes, str] | None:
    from public_links import call_cell
    r = await call_cell(cell_of(account_id), STILL_AUD, f"/fleet/s4s/stills/{account_id}/{vault_media_id}")
    return (r.content, r.headers.get("content-type") or "image/jpeg") if r.status_code == 200 else None


@cell_router.get("/fleet/s4s/stills/{account_id}/{vault_media_id}")
async def still_here(account_id: str, vault_media_id: int, authorization: Annotated[str | None, Header()] = None):
    import actor_token
    from s4s_media import _still
    if not actor_token.call_ok(authorization, STILL_AUD):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if account_id not in cell_mode.owned_ids():
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=409)
    try:
        still = await asyncio.to_thread(_still, account_id, vault_media_id)
    except Exception:  # noqa: BLE001
        log.warning("s4s_cells: still %s/%s could not be read", account_id, vault_media_id, exc_info=True)
        still = None
    if still is None:
        return JSONResponse({"detail": "media not found"}, status_code=404)
    return Response(content=still[0], media_type=still[1])


def _of_transient(cause: BaseException | None) -> bool:
    from of_client import OFAPIError
    if not isinstance(cause, OFAPIError):
        return False
    status = getattr(cause.response, "status_code", None)
    return status is None or status == 429 or status >= 500


def _exact_length(length: str | None, encoding: str | None) -> dict[str, str]:
    return {"Content-Length": length} if length and (encoding or "identity").lower() == "identity" else {}


async def _cut_marked(chunks, headers: dict[str, str], what: str):
    from cut_short import mark_cut
    try:
        async for chunk in chunks:
            yield chunk
    except Exception:  # noqa: BLE001
        log.warning("s4s_cells: media %s cut mid-stream", what, exc_info=True)
        mark_cut(headers)


def _streamed(chunks, close, headers: dict[str, str], content_type: str | None, what: str):
    from vault_download_api import ClosingStream
    return ClosingStream(_cut_marked(chunks, headers, what), close, deadline_s=MEDIA_MAX_S, headers=headers,
                         media_type=content_type or "application/octet-stream")


@cell_router.get("/fleet/s4s/media/{account_id}/{vault_media_id}")
async def media_here(account_id: str, vault_media_id: int, authorization: Annotated[str | None, Header()] = None):
    import actor_token
    import s4s_media
    if not actor_token.call_ok(authorization, MEDIA_AUD):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    from s4s_requests_api import _linked
    if account_id not in cell_mode.owned_ids():
        return JSONResponse({"detail": {"error": "not_owner"}}, status_code=409)
    async with get_session() as s:
        opted = await s.scalar(select(S4SProfile.opted_in).where(S4SProfile.account_id == account_id))
        if not opted or account_id not in await _linked(s, {account_id}):
            return JSONResponse({"detail": {"error": "partner_opted_out"}}, status_code=409)
    try:
        r, url, kind = await asyncio.to_thread(s4s_media.open_media, account_id, vault_media_id,
                                               accept_encoding="identity")
    except s4s_media.MediaMissing as e:
        if not _of_transient(e.__cause__):
            return JSONResponse({"detail": "media not found"}, status_code=404)
        log.warning("s4s_cells: media %s/%s lookup failed", account_id, vault_media_id, exc_info=True)
        return JSONResponse({"detail": "media unavailable"}, status_code=502)
    except Exception:  # noqa: BLE001
        log.warning("s4s_cells: media %s/%s could not be read", account_id, vault_media_id, exc_info=True)
        return JSONResponse({"detail": "media unavailable"}, status_code=502)
    headers = _exact_length(r.headers.get("Content-Length"), r.headers.get("Content-Encoding"))
    return _streamed(iterate_in_threadpool(r.iter_content(chunk_size=MEDIA_CHUNK)),
                     functools.partial(asyncio.to_thread, s4s_media._close, r), headers,
                     s4s_media._EXTS[Path(s4s_media.file_name(vault_media_id, url, kind)).suffix],
                     f"{account_id}/{vault_media_id}")


@router.get("/fleet/s4s/slots/{slot_id}/media/{vault_media_id}")
async def relay_media(slot_id: int, vault_media_id: int, authorization: Annotated[str | None, Header()] = None):
    import httpx

    from public_links import stream_cell
    from s4s_media import MediaMissing, slot_vault_ids
    cell = _cell_or_403(authorization)
    if isinstance(cell, JSONResponse):
        return cell
    try:
        placed = _placed(cell)
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        return JSONResponse({"detail": {"error": "placement_unavailable"}}, status_code=503)
    async with get_session() as s:
        slot = await s.get(S4SSlot, slot_id)
        if slot is None or slot.poster_account_id not in placed:
            return JSONResponse({"detail": {"error": "not_placed"}}, status_code=404)
        try:
            ids = await slot_vault_ids(s, slot) if slot.status == "posting" else []
        except MediaMissing:
            ids = []
        partner = slot.partner_account_id
    if vault_media_id not in ids:
        return JSONResponse({"detail": "media not found"}, status_code=404)
    owner = cell_of(partner)
    try:
        if owner is None:
            raise KeyError(partner)
        r = await stream_cell(owner, MEDIA_AUD, f"/fleet/s4s/media/{partner}/{vault_media_id}", MEDIA_TIMEOUT_S)
    except (httpx.HTTPError, KeyError, OSError, ValueError, TypeError):
        log.warning("Cells: S4S media %s/%s: owner Cell %s unreachable", partner, vault_media_id, owner,
                    exc_info=True)
        return JSONResponse({"detail": "owner cell unavailable"}, status_code=502)
    if r.status_code != 200:
        await r.aclose()
        return JSONResponse({"detail": "media not found" if r.status_code == 404 else "owner cell unavailable"},
                            status_code=404 if r.status_code == 404 else 502)
    headers = _exact_length(r.headers.get("content-length"), r.headers.get("content-encoding"))
    return _streamed(r.aiter_bytes(MEDIA_CHUNK), r.aclose, headers, r.headers.get("content-type"),
                     f"{partner}/{vault_media_id}")
