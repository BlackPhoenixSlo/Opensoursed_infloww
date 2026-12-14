from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from auth import assert_account_owned
from chatters import assert_owner, current_actor
from db.engine import get_session
from db.models import LinkShare
from isotime import iso_z
from of_promos import safe_int
import public_links

log = logging.getLogger("of-relay.link_share_api")

router = APIRouter()

KINDS = ("trial", "campaign")
TTL = timedelta(days=7)
MAX_ACTIVE = 50
MAX_LINKS = 100


def _now() -> datetime:
    return datetime.utcnow()


def _refuse_chatter() -> None:
    if current_actor() is not None:
        assert_owner()



def _text(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _count(v: Any) -> int | None:
    return None if v is None else safe_int(v)


# Whitelisted: no fan, account id, link URL, promo cost, source or tag may reach the public report.
def public_row(kind: str, r: dict, include_earnings: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"name": _text(r.get("name")) or "", "created_at": _text(r.get("created_at"))}
    if kind == "trial":
        out.update(claims=_count(r.get("claim_counts")), clicks=_count(r.get("clicks_count")))
        fig = r.get("metrics") or {}
    else:
        out.update(clicks=_count(r.get("clicks")), subscribers=_count(r.get("subscribers")))
        fig = r
    if include_earnings:
        out.update(earnings_cents=_count(fig.get("earnings_net_cents")),
                   fans_who_spent=_count(fig.get("fans_who_spent")),
                   fans_counted=_count(fig.get("fans_counted")))
        if kind == "campaign":
            cov = r.get("coverage") if isinstance(r.get("coverage"), dict) else {}
            out.update(pre_ledger=bool(r.get("pre_ledger")),
                       coverage={"since": _text(cov.get("since")), "incomplete": bool(cov.get("incomplete"))})
    return out


async def _issuer_holds_account(s, account_id: str, created_by: str | None) -> bool:
    if not created_by:
        return True
    from db.models import User, UserAccount
    holders = set((await s.execute(
        select(UserAccount.user_id).where(UserAccount.account_id == account_id)
    )).scalars().all())
    if not holders or created_by in holders:
        return True
    is_admin = (await s.execute(select(User.is_admin).where(User.id == created_by))).scalar_one_or_none()
    return bool(is_admin)


async def revoke_unheld_shares() -> int:
    now = _now()
    revoked = 0
    async with get_session() as s:
        shares = (await s.execute(
            select(LinkShare).where(LinkShare.revoked_at.is_(None), LinkShare.expires_at > now)
        )).scalars().all()
        for sh in shares:
            if not await _issuer_holds_account(s, sh.account_id, sh.created_by):
                sh.revoked_at = now
                revoked += 1
    return revoked


# Never raises: the owner's read must not fail on a share.
async def refresh_shares(account_id: str, kind: str, rows: dict[int, dict]) -> None:
    try:
        now = _now()
        async with get_session() as s:
            shares = (await s.execute(select(LinkShare).where(
                LinkShare.account_id == account_id, LinkShare.kind == kind,
                LinkShare.revoked_at.is_(None), LinkShare.expires_at > now))).scalars().all()
            for sh in shares:
                if not await _issuer_holds_account(s, account_id, sh.created_by):
                    sh.revoked_at = now
                    continue
                ids = json.loads(sh.of_ids_json)
                old = json.loads(sh.rows_json)
                if not any(o in rows for o in ids):
                    continue
                sh.rows_json = json.dumps([public_row(kind, rows[o], sh.include_earnings) if o in rows else prev
                                           for o, prev in zip(ids, old)])
                sh.snapshot_at = now
    except Exception:
        log.warning("link share refresh failed account=%s kind=%s", account_id, kind, exc_info=True)



def _status(row: LinkShare, now: datetime) -> str:
    if row.expires_at <= now:
        return "expired"
    return "active" if row.snapshot_at is not None else "preparing"


def _out(row: LinkShare, now: datetime) -> dict[str, Any]:
    return {"id": row.id, "name": row.name, "kind": row.kind, "path": f"/share/{row.id}.{row.secret}",
            "of_ids": json.loads(row.of_ids_json), "include_earnings": bool(row.include_earnings),
            "created_at": iso_z(row.created_at), "expires_at": iso_z(row.expires_at),
            "updated_at": iso_z(row.snapshot_at), "status": _status(row, now)}


@router.get("/admin/link-shares")
async def list_link_shares(account_id: str = Query(...),
                           kind: str = Query(..., pattern="^(trial|campaign)$")) -> dict[str, Any]:
    """The Creator's share links of the kind, newest first; expired ones too
    (status "expired"), revoked ones not."""
    assert_account_owned(account_id)
    _refuse_chatter()
    now = _now()
    async with get_session() as s:
        rows = (await s.execute(select(LinkShare).where(
            LinkShare.account_id == account_id, LinkShare.kind == kind, LinkShare.revoked_at.is_(None))
            .order_by(LinkShare.created_at.desc(), LinkShare.id.desc()))).scalars().all()
    return {"shares": [_out(r, now) for r in rows], "limit": MAX_ACTIVE}


class _CreateBody(BaseModel):
    account_id: str
    kind: str = Field(..., pattern="^(trial|campaign)$")
    name: str = Field(..., max_length=100)
    of_ids: list[int] = Field(..., min_length=1, max_length=MAX_LINKS)
    include_earnings: bool = False


@router.post("/admin/link-shares")
async def create_link_share(body: _CreateBody = Body(...)) -> dict[str, Any]:
    """A share link on the picked links, viewable for 7 days. Its rows are
    pending until the owner's next read of the links (the page makes it at once)."""
    assert_account_owned(body.account_id)
    _refuse_chatter()
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "This is a required field")
    ids = list(dict.fromkeys(body.of_ids))
    if any(i < 1 for i in ids):
        raise HTTPException(422, "of_ids: OnlyFans link ids")
    now = _now()
    async with get_session() as s:
        live = (await s.execute(select(func.count()).select_from(LinkShare).where(
            LinkShare.account_id == body.account_id, LinkShare.revoked_at.is_(None),
            LinkShare.expires_at > now))).scalar_one()
    if live >= MAX_ACTIVE:
        raise HTTPException(422, f"At most {MAX_ACTIVE} share links at a time. Delete one first")
    actor = current_actor()
    secret = secrets.token_urlsafe(24)
    try:
        await public_links.claim("share", public_links.share_key(secret), body.account_id)
    except public_links.Taken:
        raise HTTPException(409, "Could not make a share link. Try again") from None
    try:
        async with get_session() as s:
            row = LinkShare(
                secret=secret, account_id=body.account_id, kind=body.kind, name=name,
                of_ids_json=json.dumps(ids), include_earnings=body.include_earnings,
                rows_json=json.dumps([None] * len(ids)), snapshot_at=None,
                created_by=actor.id if actor is not None else None,
                created_at=now, expires_at=now + TTL)
            s.add(row)
            await s.flush()
            out = _out(row, now)
    except Exception:
        await public_links.release("share", public_links.share_key(secret), body.account_id)
        raise
    log.info("link share created account=%s kind=%s id=%s links=%s earnings=%s", body.account_id, body.kind,
             out["id"], len(ids), body.include_earnings)
    return out


@router.delete("/admin/link-shares/{share_id}")
async def revoke_link_share(share_id: int, account_id: str = Query(...)) -> dict[str, Any]:
    """Revoke: the report answers 410 from now on, and the share leaves the list."""
    assert_account_owned(account_id)
    _refuse_chatter()
    async with get_session() as s:
        row = await s.get(LinkShare, share_id)
        if row is None or row.account_id != account_id or row.revoked_at is not None:
            raise HTTPException(404, "share link not found")
        row.revoked_at = _now()
        secret = row.secret
    await public_links.release("share", public_links.share_key(secret), account_id)
    log.info("link share revoked account=%s id=%s", account_id, share_id)
    return {"revoked": share_id}



# No rate limit on purpose: one primary-key read, never OF or the ledger.
@router.get("/share/{key}/data", response_model=dict[str, Any])
async def share_data(key: str, request: Request, response: Response) -> Response | dict[str, Any]:
    """The report behind a share link, for anyone holding the URL: 404 unless
    the id and secret match, 410 once revoked or expired. `ready` false: no
    read of the links has filled it yet."""
    sid, _, secret = key.partition(".")
    if not (sid.isascii() and sid.isdigit()) or len(sid) > 12 or not secret or len(secret) > 64:
        raise HTTPException(404, "Not found")

    async def load() -> LinkShare | None:
        async with get_session() as s:
            row = await s.get(LinkShare, int(sid))
            if row is None or not secrets.compare_digest(row.secret.encode(), secret.encode()):
                return None
            if row.revoked_at is None and not await _issuer_holds_account(s, row.account_id, row.created_by):
                s.expunge(row)
                row.revoked_at = _now()
            return row

    async def serve(row: LinkShare) -> dict[str, Any]:
        if row.revoked_at is not None or row.expires_at <= _now():
            raise HTTPException(410, "This share link has expired")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex"
        return {"name": row.name, "kind": row.kind, "include_earnings": bool(row.include_earnings),
                "updated_at": iso_z(row.snapshot_at), "expires_at": iso_z(row.expires_at),
                "ready": row.snapshot_at is not None, "links": [r for r in json.loads(row.rows_json) if r]}

    return await public_links.resolve(request, "share", public_links.share_key(secret), load, serve, response=response)
