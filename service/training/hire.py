from __future__ import annotations

import hashlib
import logging
import random
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from db.engine import get_session
from db.training_models import TrainingConfig

from . import api, catalog, store
from .api import Actor

log = logging.getLogger("of-relay.training.hire")
router = APIRouter(dependencies=[Depends(api.gate)])


def _skip_audit(request: Request) -> None:
    import audit_log
    audit_log.skip(request)


public_router = APIRouter(dependencies=[Depends(_skip_audit)])

LINK_DAYS = 7
LINK_PRUNE_DAYS = 30
STARTS_DEFAULT, STARTS_MAX = 20, 100
LIVE_LINKS_MAX = 10
MSG_CAP = 80
CAP_DETAIL = f"That's the {MSG_CAP}-message limit for this test. Finish it when you're ready"
IP_STARTS, IP_WINDOW_S = 3, 3600
IP_DAY_STARTS, KEY_DAY_STARTS, DAY_S = 8, 20, 24 * 3600
MISS_LIMIT, MISS_WINDOW_S, MISS_KEYS_MAX = 20, 300, 2000
LABEL_MAX, NAME_MAX, CONTACT_MAX = 80, 64, 120
COOKIE = "hire_"
_KEY = re.compile(r"^([0-9a-f]{10})\.([A-Za-z0-9_-]{20,64})$")
_link_index: dict[str, str] = {}
_resolve_misses: dict[str, list[float]] = {}


def _now() -> datetime:
    return datetime.utcnow()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _utc(text: str) -> datetime:
    d = datetime.fromisoformat(text)
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _status(link: dict, now: datetime) -> str:
    if link.get("revoked_at"):
        return "revoked"
    if _utc(link["expires_at"]) <= now:
        return "expired"
    return "full" if link.get("starts", 0) >= link["max_starts"] else "open"


def _link_out(link: dict, now: datetime) -> dict:
    return {"id": link["id"], "label": link.get("label") or "", "path": f"/hire/{link['id']}.{link['secret']}",
            "created_at": link["created_at"] + "Z", "expires_at": _utc(link["expires_at"]).isoformat(timespec="seconds") + "Z",
            "max_starts": link["max_starts"], "starts": link.get("starts", 0), "status": _status(link, now)}


class _LinkBody(BaseModel):
    label: str = ""
    max_starts: int = STARTS_DEFAULT


@router.post("/admin/training/hiring/links")
async def create_link(body: _LinkBody = Body(...)) -> dict[str, Any]:
    """Trainers: a public link to the hiring test, open for LINK_DAYS days, for up to `max_starts` applicants."""
    a = await api.actor()
    api._need_trainer(a)
    if not 1 <= body.max_starts <= STARTS_MAX:
        raise HTTPException(422, f"a link takes 1 to {STARTS_MAX} applicants")
    now = _now()
    link = {"id": f"{random.randrange(16**10):010x}", "secret": secrets.token_urlsafe(24),
            "label": body.label.strip()[:LABEL_MAX], "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(days=LINK_DAYS)).isoformat(timespec="seconds"),
            "max_starts": body.max_starts, "starts": 0, "revoked_at": None, "created_by": a.key}

    def add(data: dict) -> bool:
        cutoff = now - timedelta(days=LINK_PRUNE_DAYS)
        used_links = {x.get("via") for x in _entries(data) if x.get("via")}
        links = [x for x in (data.get("hiring_links") or [])
                 if not _link_ok(x) or x["id"] in used_links or _status(x, now) == "open"
                 or _utc(x["expires_at"]) > cutoff]
        if sum(1 for x in links if _link_ok(x) and _status(x, now) == "open") >= LIVE_LINKS_MAX:
            return False
        links.append(link)
        data["hiring_links"] = links
        return True
    if not await store.edit(a.agency, add):
        raise HTTPException(422, f"at most {LIVE_LINKS_MAX} open hiring links: revoke one first")
    _link_index[link["id"]] = a.agency
    log.info("hiring link made agency=%s id=%s max=%s", a.agency, link["id"], body.max_starts)
    return {"link": _link_out(link, now)}


@router.get("/admin/training/hiring/links")
async def list_links() -> dict[str, Any]:
    """Trainers: the Agency's hiring links, newest first (revoked ones left out)."""
    a = await api.actor()
    api._need_trainer(a)
    now = _now()
    links = [x for x in (await store.read(a.agency)).get("hiring_links") or [] if not x.get("revoked_at")]
    return {"links": [_link_out(x, now) for x in reversed(links)], "max_starts": STARTS_MAX, "days": LINK_DAYS}


@router.delete("/admin/training/hiring/links/{link_id}")
async def revoke_link(link_id: str) -> dict[str, Any]:
    """Trainers: the link stops at once (no new applicant; a test already started can still finish)."""
    a = await api.actor()
    api._need_trainer(a)

    def revoke(data: dict) -> bool:
        x = next((x for x in data.get("hiring_links") or [] if x["id"] == link_id and not x.get("revoked_at")), None)
        if x is None:
            return False
        x["revoked_at"] = _now().isoformat(timespec="seconds")
        return True
    if not await store.edit(a.agency, revoke):
        raise HTTPException(404, "no such hiring link")
    return {"revoked": link_id}


def _reserve_miss(ip: str) -> float:
    now = time.monotonic()
    hits = [t for t in _resolve_misses.get(ip, ()) if now - t < MISS_WINDOW_S]
    if len(hits) >= MISS_LIMIT:
        _resolve_misses[ip] = hits
        raise HTTPException(429, "Too many requests. Try again later")
    if len(_resolve_misses) >= MISS_KEYS_MAX and ip not in _resolve_misses:
        for k in list(_resolve_misses):
            if not any(now - t < MISS_WINDOW_S for t in _resolve_misses[k]):
                _resolve_misses.pop(k, None)
        if len(_resolve_misses) >= MISS_KEYS_MAX:
            _resolve_misses.pop(next(iter(_resolve_misses)), None)
    hits.append(now)
    _resolve_misses[ip] = hits
    return now


def _refund_miss(ip: str, stamp: float) -> None:
    hits = _resolve_misses.get(ip)
    if not hits:
        return
    try:
        hits.remove(stamp)
    except ValueError:
        return
    if not hits:
        _resolve_misses.pop(ip, None)


def _match_link(r: TrainingConfig, lid: str, secret: str) -> tuple[str, dict, dict] | None:
    try:
        data = store.parse(r)
    except store.BadConfig as e:
        log.warning("hiring link lookup: skipping %s", e)
        return None
    links = data.get("hiring_links")
    for x in links if isinstance(links, list) else ():
        if _link_ok(x) and x["id"] == lid and secrets.compare_digest(x["secret"].encode(), secret.encode()):
            return r.agency_user_id, x, data
    return None


async def _resolve(key: str, request: Request | None = None) -> tuple[str, dict, dict]:
    from client_addr import client_address
    ip = str(client_address(request)) if request is not None else ""
    stamp = _reserve_miss(ip) if ip else None
    m = _KEY.match(key or "")
    if not m:
        raise HTTPException(404, "Not found")
    lid, secret = m.groups()
    cached_agency = _link_index.get(lid)
    if cached_agency:
        async with get_session() as s:
            row = await s.get(TrainingConfig, cached_agency)
        if row is not None and (hit := _match_link(row, lid, secret)) is not None:
            if ip and stamp is not None:
                _refund_miss(ip, stamp)
            return hit
        _link_index.pop(lid, None)
    async with get_session() as s:
        rows = (await s.execute(select(TrainingConfig).where(TrainingConfig.config_json.like(f'%"{lid}"%')))).scalars().all()
    for r in rows:
        if (hit := _match_link(r, lid, secret)) is not None:
            _link_index[lid] = hit[0]
            if ip and stamp is not None:
                _refund_miss(ip, stamp)
            return hit
    raise HTTPException(404, "Not found")


def _link_ok(x: Any) -> bool:
    try:
        _utc(x["expires_at"])
        return (isinstance(x["id"], str) and isinstance(x["secret"], str) and isinstance(x["max_starts"], int)
                and isinstance(x.get("starts", 0), int))
    except (KeyError, TypeError, ValueError):
        return False


def _entries(data: dict) -> list[dict]:
    rows = data.get("hiring")
    return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []


def _mine(request: Request, link: dict, data: dict) -> dict | None:
    raw = request.cookies.get(COOKIE + link["id"]) or ""
    hid, _, tok = raw.partition(".")
    if not hid or not tok:
        return None
    e = next((x for x in _entries(data) if x.get("id") == hid and x.get("via") == link["id"]), None)
    if e is None or not isinstance(e.get("token_sha"), str) or not secrets.compare_digest(e["token_sha"], _sha(tok)):
        return None
    return e


def _as(agency_id: str, e: dict):
    return api.applicant.set(Actor(agency_id, e["trainee_key"], e["name"], "trainee"))


_DROP = ("score", "evaluations", "fan_state", "meter", "goal", "assignment_id")


def _public(w: dict) -> dict:
    out = {k: v for k, v in w.items() if k not in _DROP}
    out.update(score=None, mine=True, done=w["status"] == "scored")
    return out


def _recent(data: dict, seconds: int, **match: str) -> int:
    since, n = _now() - timedelta(seconds=seconds), 0
    for x in _entries(data):
        if any(x.get(k) != v for k, v in match.items()):
            continue
        try:
            n += _utc(str(x["created_at"]).rstrip("Z")) > since
        except (KeyError, ValueError):
            continue
    return n


def _closed_reason(status: str) -> str:
    return {"revoked": "This hiring link was switched off.", "expired": "This hiring link has expired.",
            "full": "This hiring link has had all its applicants."}.get(status, "")


@public_router.get("/hire/{key}/api/info")
async def hire_info(key: str, request: Request) -> dict[str, Any]:
    """What the link page shows before the test: open or not, the minutes, and this browser's own test if any."""
    agency_id, link, data = await _resolve(key, request)
    try:
        await api._training_on(agency_id)
    except HTTPException:
        return {"label": "", "minutes": api.HIRING_MINUTES, "open": False,
                "reason": "Training is not available for this account.", "applicant": None}
    status = _status(link, _now())
    e = _mine(request, link, data)
    return {"label": link.get("label") or "", "minutes": api.HIRING_MINUTES, "open": status == "open",
            "reason": _closed_reason(status) or None,
            "applicant": {"name": e["name"], "session_id": e.get("session_id")} if e else None}


class _StartBody(BaseModel):
    name: str
    contact: str = ""


@public_router.post("/hire/{key}/api/start")
async def hire_start(key: str, request: Request, response: Response, body: _StartBody = Body(...)) -> dict[str, Any]:
    """Start this browser's test (once). Name required; a way to reach them optional."""
    agency_id, link, data = await _resolve(key, request)
    mine = _mine(request, link, data)
    if mine is not None and mine.get("session_id"):
        tok = _as(agency_id, mine)
        try:
            return {"session": _public(await api.get_one(mine["session_id"]))}
        finally:
            api.applicant.reset(tok)
    name, contact = body.name.strip()[:NAME_MAX], body.contact.strip()[:CONTACT_MAX]
    if not name:
        raise HTTPException(422, "Type your name first")
    if _status(link, _now()) != "open":
        raise HTTPException(410, _closed_reason(_status(link, _now())))
    from client_addr import client_address
    hid = f"h{random.randrange(16**8):08x}"
    e = {"id": hid, "trainee_key": f"applicant:{hid}", "name": name, "contact": contact,
         "created_at": api._iso(_now()), "session_id": None, "via": link["id"],
         "ip_sha": _sha(str(client_address(request)))}
    tok = _as(agency_id, e)
    claimed = False
    try:
        await api.actor()
        api._need_full()
        token = secrets.token_urlsafe(24)
        e["token_sha"] = _sha(token)

        def claim(d: dict) -> bool:
            x = next((x for x in d.get("hiring_links") or [] if _link_ok(x) and x["id"] == link["id"]), None)
            if x is None or _status(x, _now()) != "open":
                return False
            if (_recent(d, DAY_S, ip_sha=e["ip_sha"]) >= IP_DAY_STARTS
                    or _recent(d, IP_WINDOW_S, ip_sha=e["ip_sha"]) >= IP_STARTS):
                raise HTTPException(429, "Too many tests from this connection. Try again later")
            if _recent(d, DAY_S, via=x["id"]) >= KEY_DAY_STARTS:
                raise HTTPException(429, "This hiring link has had enough tests today. Try again tomorrow")
            x["starts"] = x.get("starts", 0) + 1
            d.setdefault("hiring", []).append(e)
            return True
        if not await store.edit(agency_id, claim):
            raise HTTPException(410, "This hiring link is closed.")
        claimed = True
        w = await api.begin_hiring_session(e)

        def keep(d: dict) -> None:
            for x in _entries(d):
                if x.get("id") == hid:
                    x["session_id"] = w["id"]
        await store.edit(agency_id, keep)
        claimed = False
    except BaseException:
        if claimed:
            def unclaim(d: dict) -> None:
                hiring = d.get("hiring") or []
                removed = [x for x in hiring if isinstance(x, dict) and x.get("id") == hid and not x.get("session_id")]
                if removed:
                    d["hiring"] = [x for x in hiring if not (isinstance(x, dict) and x.get("id") == hid and not x.get("session_id"))]
                    for x in d.get("hiring_links") or []:
                        if _link_ok(x) and x["id"] == link["id"] and x.get("starts", 0) > 0:
                            x["starts"] = x["starts"] - 1
            try:
                await store.edit(agency_id, unclaim)
            except Exception:
                log.exception("hire_start: failed to rollback claim (link=%s applicant=%s)", link["id"], hid)
        raise
    finally:
        api.applicant.reset(tok)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE + link["id"], f"{hid}.{token}", max_age=2 * 24 * 3600, path="/hire/",
                        httponly=True, samesite="lax", secure=secure)
    log.info("hiring link test started agency=%s link=%s applicant=%s session=%s", agency_id, link["id"], hid, w["id"])
    return {"session": _public(w)}


async def _applicant(key: str, request: Request) -> tuple[str, dict]:
    agency_id, link, data = await _resolve(key, request)
    e = _mine(request, link, data)
    if e is None or not e.get("session_id"):
        raise HTTPException(404, "No test here yet")
    return agency_id, e


@public_router.get("/hire/{key}/api/catalog")
async def hire_catalog(key: str, request: Request) -> dict[str, Any]:
    """The practice creator and vault for the test: no scripts, no other scenarios or fans."""
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        c = await api.get_catalog()
    finally:
        api.applicant.reset(tok)
    keep_sc, keep_fan = api.HIRING_SETUP["scenario"], api.HIRING_SETUP["fan_type"]
    c.update(scripts=[], scenarios=[x for x in c["scenarios"] if x["id"] == keep_sc],
             fan_types=[x for x in c["fan_types"] if x["id"] == keep_fan],
             situations=[x for x in catalog.situations(None)
                         if (x["options"][0]["scenario"], x["options"][0]["fan_type"]) == (keep_sc, keep_fan)])
    return c


@public_router.get("/hire/{key}/api/session")
async def hire_session(key: str, request: Request) -> dict[str, Any]:
    """The applicant's test. Read-only; expired sessions are finished via POST /end."""
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        w = await api.get_one(e["session_id"])
        ends = (w.get("shift") or {}).get("ends_at")
        out = _public(w)
        out["expired"] = bool(w["status"] == "active" and ends and _now() > datetime.fromisoformat(ends.rstrip("Z")))
        return out
    finally:
        api.applicant.reset(tok)


@public_router.post("/hire/{key}/api/session/messages")
async def hire_message(key: str, request: Request, body: api._MsgBody = Body(...)) -> dict[str, Any]:
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        return await api.add_message(e["session_id"], body)
    finally:
        api.applicant.reset(tok)


@public_router.post("/hire/{key}/api/session/fan-turn")
async def hire_fan_turn(key: str, request: Request) -> dict[str, Any]:
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        return await api.fan_turn(e["session_id"])
    finally:
        api.applicant.reset(tok)


@public_router.post("/hire/{key}/api/session/skip-wait")
async def hire_skip_wait(key: str, request: Request) -> dict[str, Any]:
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        return _public(await api.skip_wait(e["session_id"]))
    finally:
        api.applicant.reset(tok)


@public_router.post("/hire/{key}/api/session/end")
async def hire_end(key: str, request: Request) -> dict[str, Any]:
    """Finish the test: it is scored for the Agency; the applicant sees that it is in, not the score."""
    agency_id, e = await _applicant(key, request)
    tok = _as(agency_id, e)
    try:
        return _public(await api.end_session(e["session_id"]))
    finally:
        api.applicant.reset(tok)
