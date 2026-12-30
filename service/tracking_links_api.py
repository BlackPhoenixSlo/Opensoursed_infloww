from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import secrets
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.background import BackgroundTask
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

import client_addr
import tracking_stats
import click_classify
import public_links
import token_bucket
import turnstile
from audit_log import AUDIT_ACCOUNT
from auth import assert_account_owned
from db.engine import get_session
from db.models import TrackingClick, TrackingLink

log = logging.getLogger("of-relay.tracking_links_api")

router = APIRouter()

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_MAX_SLUG = 48


def _slugify(text: str) -> str:
    base = _SLUG_RE.sub("-", (text or "").strip().lower()).strip("-")
    return base[:_MAX_SLUG] or "link"


_BARE_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*:(?!\d)", re.I)


def _normalize_target(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > 2000 or any(c.isspace() for c in url):
        return None
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url:
        if _BARE_SCHEME_RE.match(url):
            return None
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018 — raises on a malformed port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or "." not in host.strip("."):
        return None
    return url if len(url) <= 2000 else None




# Sized for many fans behind one carrier NAT in a click burst; garbage-token scripts are held to ~30/min per address. Plain GET is not throttled.
VERIFY_CAPACITY = 30
VERIFY_REFILL_S = 2.0
_verify_buckets = token_bucket.Buckets(max_keys=10_000)
_clock = time.monotonic


def _verify_wait(request: Request) -> int | None:
    key = token_bucket.bucket_key(client_addr.client_address(request))
    return _verify_buckets.take(key, VERIFY_CAPACITY, VERIFY_REFILL_S, _clock())


# Must never hold the target URL: a bot reading the HTML would skip the check.
_GATE_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>&#8203;</title>
<style nonce="{nonce}">html,body{{margin:0;height:100%;background:#0b0b0f;color:#9a9aa5;
font:14px system-ui,sans-serif}}body{{display:flex;align-items:center;justify-content:center}}
#m{{display:flex;flex-direction:column;align-items:center;gap:12px}}#r{{display:none}}
button{{background:#1d1d25;color:#e5e5ea;border:1px solid #33333d;border-radius:8px;padding:6px 14px;
cursor:pointer}}</style>
<script nonce="{nonce}">
function okTs(t){{fetch(location.pathname.replace(/[/]+$/,"")+"/verify",{{method:"POST",
headers:{{"content-type":"application/json"}},body:JSON.stringify({{token:t,ref:{ref}}})}})
.then(function(r){{return r.ok?r.json():Promise.reject(r.status)}})
.then(function(j){{location.replace(j.url)}}).catch(failTs)}}
function failTs(){{document.getElementById("r").style.display="block"}}
function retryTs(){{document.getElementById("r").style.display="none";
if(window.turnstile)turnstile.reset("#w")}}
document.addEventListener("DOMContentLoaded",function(){{
document.getElementById("rb").addEventListener("click",retryTs)}})
</script>
<script nonce="{nonce}" src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
</head><body><div id="m">
<div id="w" class="cf-turnstile" data-sitekey="{site_key}" data-theme="dark" data-appearance="interaction-only"
 data-callback="okTs" data-error-callback="failTs" data-expired-callback="retryTs"></div>
<div id="r"><button id="rb" type="button">Retry</button></div>
</div></body></html>
"""


def _gate_page(site_key: str, ref: str) -> HTMLResponse:
    nonce = secrets.token_urlsafe(16)
    body = _GATE_PAGE.format(nonce=nonce, site_key=html.escape(site_key, quote=True), ref=json.dumps(ref))
    return HTMLResponse(body, headers={
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}' https://challenges.cloudflare.com; "
            f"style-src 'nonce-{nonce}'; frame-src https://challenges.cloudflare.com; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'"),
    })


def _serialize(row: TrackingLink) -> dict:
    return {
        "id": row.id,
        "account_id": row.account_id,
        "name": row.name,
        "slug": row.slug,
        "target_url": row.target_url,
        "click_count": row.click_count,
        "bot_check": bool(row.bot_check),
        "path": f"/t/{row.slug}",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }



_write_lock: tuple[Any, asyncio.Lock] | None = None


def _record_click(link_id: int, slug: str, request: Request, *, gate_ref: str | None = None,
                  verified: bool = False) -> BackgroundTask:
    addr = None
    referer = request.headers.get("referer") or None
    try:
        addr, country = client_addr.edge(request)
        cls = click_classify.classify(request.headers.get("user-agent"), referer)
        if gate_ref is not None:
            # Forgeable by the fan: affects only analytics labels, never access or redirect.
            cls = cls._replace(ref=gate_ref if gate_ref in click_classify.REF_FAMILIES else "")
    except Exception as e:
        log.warning("tracking click classify failed slug=%s: %r", slug, e)
        country = None
        cls = click_classify.ClickClass(None, None)
    row = dict(tracking_link_id=link_id, clicked_at=tracking_stats.utcnow().replace(tzinfo=None), referer=referer,
               user_agent=request.headers.get("user-agent"), ip=str(addr) if request.client else None,
               country=country, in_app=cls.in_app, ref=cls.ref, verified=verified)
    return BackgroundTask(_write_click, link_id, slug, row)

async def _write_click(link_id: int, slug: str, row: dict[str, Any]) -> None:
    global _write_lock
    loop = asyncio.get_running_loop()
    if not _write_lock or _write_lock[0] is not loop:
        _write_lock = (loop, asyncio.Lock())
    try:
        async with _write_lock[1], get_session() as s2:
            s2.add(TrackingClick(**row))
            await s2.execute(update(TrackingLink).where(TrackingLink.id == link_id)
                             .values(click_count=TrackingLink.click_count + 1))
    except Exception:
        log.warning("tracking click record failed slug=%s", slug, exc_info=True)


async def _lookup(slug: str) -> TrackingLink | None:
    async with get_session() as s:
        row = (await s.execute(select(TrackingLink).where(TrackingLink.slug == slug))).scalar_one_or_none()
        return row


@router.get("/t/{slug}")
async def follow_tracking_link(slug: str, request: Request, response: Response):
    """Record a click and 302 to the target. An unknown slug 404s; a known slug
    ALWAYS redirects — or, with bot_check on and Turnstile keys set, answers the
    check page (no click yet; POST /t/{slug}/verify counts it).

    The click write is deliberately kept OUT of the lookup's transaction. It
    used to share it, and the try/except around it could not deliver on
    "best-effort": `s.execute(update(...))` triggers autoflush, so the INSERT is
    what raises, the swallow leaves the transaction poisoned, and the auto-commit
    in get_session.__aexit__ — which is OUTSIDE the try — then raises
    PendingRollbackError. The fan got `Internal Server Error` instead of their
    redirect, and the click wasn't recorded either. Any write failure did it:
    disk-full, corruption, a constraint, or simply another writer holding
    SQLite's write lock past busy_timeout.

    This is the one URL a real fan touches — it goes in the creator's bio — so
    resolve the target, leave the session, and only then attempt the write.
    """
    async def serve(link: TrackingLink) -> Response:
        keys = turnstile.keys()
        if link.bot_check and keys:
            try:
                ref = click_classify.ref_family(request.headers.get("referer"))
            except Exception as e:
                log.warning("tracking gate referer classify failed slug=%s: %r", slug, e)
                ref = ""
            return _gate_page(keys[0], ref)
        # 302 so the browser doesn't cache the hop: each click must re-record.
        return RedirectResponse(url=link.target_url, status_code=302, background=_record_click(link.id, slug, request))

    return await public_links.resolve(request, "slug", slug, lambda: _lookup(slug), serve, response=response)


class _VerifyBody(BaseModel):
    token: str = ""
    ref: str = ""


@router.post("/t/{slug}/verify")
async def verify_tracking_link(slug: str, request: Request, response: Response, body: _VerifyBody = Body(...)):
    """The gate page's widget callback: Cloudflare's siteverify on the token, then
    the click and the target. A link that is not gated (or keys unset) passes as
    its GET would. Fail → 403 (rejected) / 503 (Cloudflare unreachable): the page
    shows Retry. A client past its verify budget gets 429 + Retry-After first."""
    wait = _verify_wait(request)
    if wait is not None:
        log.info("tracking verify throttled slug=%s retry_after=%ss", slug, wait)
        return JSONResponse({"detail": "too many checks, retry shortly"}, status_code=429,
                            headers={"Cache-Control": "no-store", "Retry-After": str(wait)})
    async def serve(link: TrackingLink) -> Response:
        gate = bool(link.bot_check and turnstile.keys())
        if gate:
            ip = str(client_addr.client_address(request)) if request.client else None
            ok = await turnstile.check(body.token, ip)
            if not ok:
                log.info("tracking bot check failed slug=%s verdict=%s", slug, ok)
                return JSONResponse({"detail": "bot check failed"}, status_code=503 if ok is None else 403,
                                    headers={"Cache-Control": "no-store"})
        return JSONResponse({"url": link.target_url}, headers={"Cache-Control": "no-store"},
                            background=_record_click(link.id, slug, request, gate_ref=body.ref if gate else None, verified=gate))

    return await public_links.resolve(request, "slug", slug, lambda: _lookup(slug), serve, response=response)



@router.get("/admin/tracking-links")
async def list_tracking_links(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    async with get_session() as s:
        rows = (await s.execute(
            select(TrackingLink).where(TrackingLink.account_id == account_id)
            .order_by(TrackingLink.created_at.desc())
        )).scalars().all()
    return {"links": [_serialize(r) for r in rows], "bot_check_available": turnstile.available()}


class _CreateBody(BaseModel):
    account_id: str
    name: str
    target_url: str
    slug: str | None = None
    bot_check: bool = False


@router.post("/admin/tracking-links")
async def create_tracking_link(request: Request, body: _CreateBody = Body(...)) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    setattr(request.state, AUDIT_ACCOUNT, body.account_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(422, "name is required")
    target = _normalize_target(body.target_url)
    if target is None:
        raise HTTPException(422, "Target must be a web address, e.g. ofl.ink/name.")
    base = _slugify(body.slug) if body.slug else _slugify(name)
    now = datetime.utcnow()

    # The try/except MUST sit OUTSIDE `async with`: inside, get_session's success-path commit runs on a dead transaction after the UNIQUE collision (PendingRollbackError -> 500, retry never fires).
    last_err: Exception | None = None
    for attempt in range(6):
        slug = base if (attempt == 0 and body.slug) else f"{base}-{secrets.token_hex(3)}"
        try:
            await public_links.claim("slug", slug, body.account_id)
        except public_links.Taken as e:
            last_err = e
            continue
        try:
            async with get_session() as s:
                row = TrackingLink(account_id=body.account_id, name=name, slug=slug,
                                   target_url=target, click_count=0, bot_check=body.bot_check,
                                   created_at=now)
                s.add(row)
                await s.flush()
                out = _serialize(row)
            log.info("tracking_link_created id=%s account=%s slug=%s",
                     out["id"], body.account_id, slug)
            return out
        except IntegrityError as e:
            await public_links.release("slug", slug, body.account_id)
            last_err = e
            continue
    raise HTTPException(409, f"could not allocate a unique slug: {repr(last_err)[:120]}")


class _PatchBody(BaseModel):
    bot_check: bool


@router.patch("/admin/tracking-links/{link_id}")
async def patch_tracking_link(link_id: int, request: Request, body: _PatchBody = Body(...)) -> dict[str, Any]:
    async with get_session() as s:
        row = await s.get(TrackingLink, link_id)
        if row is None:
            raise HTTPException(404, "tracking link not found")
        assert_account_owned(row.account_id)
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
        row.bot_check = body.bot_check
        await s.flush()
        out = _serialize(row)
    log.info("tracking_link_patched id=%s bot_check=%s", link_id, body.bot_check)
    return out


@router.delete("/admin/tracking-links/{link_id}")
async def delete_tracking_link(link_id: int, request: Request) -> dict[str, Any]:
    async with get_session() as s:
        row = await s.get(TrackingLink, link_id)
        if row is None:
            raise HTTPException(404, "tracking link not found")
        assert_account_owned(row.account_id)
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
        slug, account_id = row.slug, row.account_id
        await s.delete(row)
    await public_links.release("slug", slug, account_id)
    log.info("tracking_link_deleted id=%s", link_id)
    return {"deleted": link_id}
