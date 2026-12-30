from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select, update

import automation_executor as ax
from audit_log import AUDIT_ACCOUNT
from auth import assert_account_owned
from automations import priority_mass as pm
from automations._wordfilter import banned_hit_summary, filter_banned, load_banned_words, sensitive_hits
from db.engine import get_session
from db.models import PriorityMassRecipient, PriorityMassRun, ScheduledJob, SensitiveWord
from employees import agency_contexts, json_object, resolve_outbound_employee_id
from of_coerce import cents_or_zero
from side_effect_gate import raise_if_refused, refuse_if_platform_lacks

log = logging.getLogger("of-relay.priority_mass_api")

router = APIRouter(prefix="/admin/priority-mass")

_TEXT_MAX = 2000
_MEDIA_MAX = 20
_PRICE_MIN, _PRICE_MAX = 3, 200
_REPEAT_S = 120
_LIST_LIMIT = 50
SENSITIVE_BLOCK_MESSAGE = "Please check the contents of the messages"


async def _sensitive_words(account_id: str) -> list[str]:
    agencies = [c.agency_user_id for c in await agency_contexts(account_id=account_id)]
    async with get_session() as s:
        return list((await s.execute(select(SensitiveWord.word).where(
            SensitiveWord.agency_user_id.in_(agencies)))).scalars())


def _id_list(v: Any, field: str) -> list[int]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise HTTPException(422, f"{field} must be a list")
    out: list[int] = []
    for x in v:
        if isinstance(x, bool) or not (isinstance(x, int) or (isinstance(x, str) and x.isdigit())):
            raise HTTPException(422, f"{field} holds ids only")
        if int(x) <= 0:
            raise HTTPException(422, f"{field} holds ids only")
        out.append(int(x))
    return list(dict.fromkeys(out))


def _audience_list(v: list, field: str) -> list[str]:
    out: list[str] = []
    for x in v:
        name = str(x).strip().lower() if isinstance(x, (str, int)) and not isinstance(x, bool) else ""
        if name not in ("fans", "following") and not (name.isdigit() and int(name) > 0):
            raise HTTPException(422, f'{field} holds "fans", "following" or list ids')
        out.append(name)
    return list(dict.fromkeys(out))


def _validate(body: dict) -> dict:
    account_id = body.get("account_id")
    if not isinstance(account_id, str) or not account_id:
        raise HTTPException(422, "account_id is required")
    text = body.get("text", "")
    if not isinstance(text, str):
        raise HTTPException(422, "text must be a string")
    text = text.strip()
    if len(text) > _TEXT_MAX:
        raise HTTPException(422, f"text is at most {_TEXT_MAX} characters")
    media = _id_list(body.get("media_files"), "media_files")
    if len(media) > _MEDIA_MAX:
        raise HTTPException(422, f"at most {_MEDIA_MAX} media")
    previews = _id_list(body.get("previews"), "previews")
    if not set(previews) <= set(media):
        raise HTTPException(422, "previews must be attached media")
    if not text and not media:
        raise HTTPException(422, "add a text or media")
    price = body.get("price", 0) or 0
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        raise HTTPException(422, "price must be a number")
    if price and not _PRICE_MIN <= price <= _PRICE_MAX:
        raise HTTPException(422, f"price is 0 or ${_PRICE_MIN} to ${_PRICE_MAX}")
    if price and not media:
        raise HTTPException(422, "a priced message needs media")
    user_lists = body.get("user_lists")
    if not isinstance(user_lists, list) or not user_lists:
        raise HTTPException(422, "pick at least one list to include")
    lists = _audience_list(user_lists, "user_lists")
    raw_excluded = body.get("excluded_user_lists")
    if raw_excluded is None:
        excluded: list[str | int] = []
    elif not isinstance(raw_excluded, list):
        raise HTTPException(422, "excluded_user_lists must be a list")
    else:
        excluded = [n if n in ("fans", "following") else int(n)
                    for n in _audience_list(raw_excluded, "excluded_user_lists")]
    locked = body.get("locked_text", False)
    if not isinstance(locked, bool):
        raise HTTPException(422, "locked_text must be true or false")
    return {"account_id": account_id, "text": text, "media": media, "previews": previews,
            "price_cents": cents_or_zero(price), "locked_text": bool(locked and price),
            "audience": {"user_lists": lists,
                         "excluded_user_lists": excluded}}


async def _stalled(runs: list[PriorityMassRun]) -> set[int]:
    live = [r for r in runs if r.status in pm.LIVE]
    if not live:
        return set()
    async with get_session() as s:
        queued = set((await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.kind == pm.KIND,
            ScheduledJob.account_id.in_({r.account_id for r in live}),
            ScheduledJob.status.in_(["pending", "running"])))).scalars())
    return {r.id for r in live if pm.leg_payload(r.id) not in queued}


async def _public(runs: list[PriorityMassRun]) -> list[dict[str, Any]]:
    counts = await pm.counts([r.id for r in runs])
    stalled = await _stalled(runs)
    out = []
    for r in runs:
        c = counts.get(r.id, {})
        out.append({
            "id": r.id, "account_id": r.account_id, "status": r.status,
            "text": r.text, "media_count": len(pm._ids(r.media_json)),
            "price": r.price_cents / 100, "created_at": r.created_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "last_error": r.last_error, "resolved": r.resolved_count,
            "excluded": r.excluded_count, "capped": r.capped_count,
            "total": sum(c.values()), "counts": c, "stalled": r.id in stalled,
        })
    return out


async def _get_run(run_id: int, request: Request | None = None) -> PriorityMassRun:
    scope = request.headers.get("x-account-id") if request is not None else None
    if request is not None and os.environ.get("OI_CELL_MAP"):
        from cell_mode import route_creator

        scope = await route_creator(request)
        if not scope:
            raise HTTPException(400, detail={"error": "account_required"})
    async with get_session() as s:
        row = await s.get(PriorityMassRun, int(run_id))
        if row is not None:
            s.expunge(row)
    if row is None or (scope and row.account_id != scope):
        raise HTTPException(404, "no such run")
    assert_account_owned(row.account_id)
    if request is not None:
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
    return row


@router.post("/runs")
async def create_run(request: Request) -> dict[str, Any]:
    body = await json_object(request, 422)
    v = _validate(body)
    aid = v["account_id"]
    if os.environ.get("OI_CELL_MAP"):
        from cell_mode import route_creator

        if await route_creator(request) != aid:
            raise HTTPException(400, detail={"error": "account_conflict"})
    assert_account_owned(aid)
    setattr(request.state, AUDIT_ACCOUNT, aid)
    refuse_if_platform_lacks(aid, "send_message", "priority mass")
    refuse_if_platform_lacks(aid, "list_users_in", "priority mass")
    media_json = json.dumps(v["media"])
    row = PriorityMassRun(
        account_id=aid, status=pm.RESOLVING, text=v["text"], media_json=media_json,
        previews_json=json.dumps(v["previews"]), price_cents=v["price_cents"],
        locked_text=v["locked_text"], audience_json=json.dumps(v["audience"]))
    raise_if_refused(await pm.refusal(row), "priority mass", account_id=row.account_id)
    if v["text"]:
        if sensitive_hits(v["text"], await _sensitive_words(aid)):
            raise HTTPException(422, SENSITIVE_BLOCK_MESSAGE)
        words, mode = await load_banned_words(aid)
        scanned, hits = filter_banned([v["text"]], words, mode)
        if scanned is None:
            raise HTTPException(422, f"banned word: {', '.join(banned_hit_summary(hits))}")
    employee_id = await resolve_outbound_employee_id(request, aid)
    async with get_session() as s:
        repeat = (await s.execute(select(PriorityMassRun.id).where(
            PriorityMassRun.account_id == aid, PriorityMassRun.text == v["text"],
            PriorityMassRun.media_json == media_json,
            PriorityMassRun.status.in_(pm.LIVE),
            PriorityMassRun.created_at >= datetime.utcnow() - timedelta(seconds=_REPEAT_S),
        ).limit(1))).first()
        if repeat is not None:
            raise HTTPException(409, "this message is already being sent")
        row.created_by_employee_id, row.created_at = employee_id, datetime.utcnow()
        s.add(row)
        await s.flush()
        run_id = int(row.id)
        # The first leg commits with the run: no run is ever left without one.
        await ax.enqueue_job(aid, pm.KIND, payload={"run_id": run_id}, session=s,
                             created_by_employee_id=employee_id)
    log.info("priority_mass_created run=%s account=%s lists=%s price_cents=%s media=%d",
             run_id, aid, v["audience"]["user_lists"], v["price_cents"], len(v["media"]))
    return (await _public([await _get_run(run_id)]))[0]


@router.get("/runs")
async def list_runs(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    async with get_session() as s:
        runs = list((await s.execute(select(PriorityMassRun).where(
            PriorityMassRun.account_id == account_id)
            .order_by(PriorityMassRun.created_at.desc(), PriorityMassRun.id.desc())
            .limit(_LIST_LIMIT))).scalars())
        s.expunge_all()
    return {"runs": await _public(runs), "max_recipients": pm.MAX_RECIPIENTS,
            "hourly_rate": pm.HOURLY_RATE}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: int, request: Request) -> dict[str, Any]:
    row = await _get_run(run_id, request)
    if not await pm._set_status(row.id, pm.CANCELLED):
        raise HTTPException(409, f"the run is {row.status}")
    async with get_session() as s:
        await s.execute(update(PriorityMassRecipient).where(
            PriorityMassRecipient.run_id == row.id,
            PriorityMassRecipient.status == pm.PENDING,
        ).values(status=pm.SKIPPED, reason="cancelled", updated_at=datetime.utcnow()))
    log.info("priority_mass_cancelled run=%s account=%s", row.id, row.account_id)
    return (await _public([await _get_run(run_id, request)]))[0]


@router.post("/runs/{run_id}/resume")
async def resume_run(run_id: int, request: Request) -> dict[str, Any]:
    row = await _get_run(run_id, request)
    if row.status not in pm.LIVE:
        raise HTTPException(409, f"the run is {row.status}")
    refuse_if_platform_lacks(row.account_id, "send_message", "priority mass")
    refuse_if_platform_lacks(row.account_id, "list_users_in", "priority mass")
    raise_if_refused(await pm.refusal(row), "priority mass", account_id=row.account_id)
    await pm.ensure_leg(row.account_id, row.id, include_running=True)
    return (await _public([row]))[0]
