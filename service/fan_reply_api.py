from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select, text, union, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import load_only

from audience_include import automation_audience
from auth import assert_account_owned, get_request_user
from db.engine import get_session
from db.models import Blacklist, Chat, Fan, FanReplyControl, Message, SkipList
from fan_reply_control import latest_inbound_map
import platforms
from permissions import opt_in_refusal, require_opt_in_kind

router = APIRouter()
log = logging.getLogger(__name__)
MAX_FANS = 200
FanId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]


class Target(BaseModel):
    fan_id: FanId
    version: Annotated[int, Field(strict=True, ge=0, lt=2**31 - 1)]


class Change(BaseModel):
    mode: Literal["rules", "ai", "human"]
    fans: list[Target] = Field(min_length=1, max_length=MAX_FANS)


def fan_ids(values: list[str]) -> set[int]:
    if not values or len(values) > MAX_FANS or len(set(values)) != len(values):
        raise HTTPException(422, "Choose between 1 and 200 distinct fans.")
    if any(not raw.isascii() or not raw.isdecimal() or raw[0] == "0" or len(raw) > 19 for raw in values):
        raise HTTPException(422, "Invalid fan ID.")
    ids = {int(raw) for raw in values}
    if max(ids) >= 2**63:
        raise HTTPException(422, "Invalid fan ID.")
    return ids


async def existing_fans(session, account_id: str, ids: set[int]) -> set[int]:
    present = set(await session.scalars(union(
        select(Fan.fan_id).where(Fan.account_id == account_id, Fan.fan_id.in_(ids)),
        select(Chat.fan_id).where(Chat.account_id == account_id, Chat.fan_id.in_(ids)),
    )))
    missing = ids - present
    if missing:
        present.update(await session.scalars(select(Message.fan_id).where(
            Message.account_id == account_id, Message.fan_id.in_(missing),
        ).distinct()))
    return present


@router.get("/admin/fan-replies/{account_id}")
async def read_controls(account_id: str, ids: Annotated[str, Query(max_length=4000)]):
    from automations import full_ai_owner_io as owner
    assert_account_owned(account_id)
    selected = fan_ids(ids.split(","))
    can_ai = await opt_in_refusal(("/full-ai-chatter",), account_id) is None
    async with get_session() as s:
        selected = await existing_fans(s, account_id, selected)
        if not selected:
            return {"fans": {}, "can_edit": True, "can_ai": can_ai}
        off = await owner._off(account_id, s)
        cfg = await owner._checkpoint(account_id, s)
        controls = {row.fan_id: row for row in (await s.scalars(select(FanReplyControl).where(
            FanReplyControl.account_id == account_id, FanReplyControl.fan_id.in_(selected)))).all()}
        fans = {row.fan_id: row for row in (await s.scalars(select(Fan).options(
            load_only(Fan.fan_id, Fan.lifetime_spend_cents, Fan.is_muted, Fan.source)).where(
            Fan.account_id == account_id, Fan.fan_id.in_(selected)))).all()}
        hard = set(await s.scalars(union(
            select(Blacklist.fan_id).where(Blacklist.fan_id.in_(selected)),
            select(SkipList.fan_id).where(SkipList.account_id == account_id, SkipList.fan_id.in_(selected),
                                         SkipList.reason.in_(owner.HARD_REASONS)),
        )))
        resumed = {fid for fid, row in controls.items() if row.mode != "human"}
        inbound = await latest_inbound_map(account_id, resumed, session=s) if resumed and off is None else {}
    policy = await automation_audience(account_id) if off is None else None
    usd_ledger = await asyncio.to_thread(platforms.usd_ledger, account_id)
    limit = owner._top_spend_cents(cfg)
    out = {}
    for fid in selected:
        row = controls.get(fid)
        mode = row.mode if row else "rules"
        fan = fans.get(fid)
        spend = int(getattr(fan, "lifetime_spend_cents", 0) or 0) if fan is not None and usd_ledger else None
        restricted = fid in hard or owner.should_skip_muted_creator(fan)
        reason = "restricted" if restricted else "human_only" if mode == "human" else off
        state = "off"
        if reason is None:
            listed = (owner.cached_listed(account_id, fid, cfg, enabled=mode == "ai") if cfg is not None
                      else owner.FansRead(False, None, None, True))
            if policy.mode == "enforce" and (policy.paused or not policy.healthy or fid not in policy.member_ids):
                reason = "outside_audience"
            elif limit and spend is not None and spend >= limit:
                reason = "top_spend"
            elif not listed.fresh:
                state, reason = "unknown", "list_unknown"
            elif not listed.listed:
                reason = "not_listed"
            else:
                state = "on"
                if row and (inbound.get(fid) is None or inbound[fid] <= row.changed_at):
                    reason = "awaiting_new_message"
        out[str(fid)] = {"mode": mode, "state": state, "reason": reason, "spend_cents": spend,
                         "version": row.version if row else 0}
    return {"fans": out, "can_edit": True, "can_ai": can_ai}


@router.put("/admin/fan-replies/{account_id}")
async def write_controls(account_id: str, body: Change):
    assert_account_owned(account_id)
    if body.mode == "ai":
        await require_opt_in_kind("full_ai_chat", account_id)
    ids = fan_ids([item.fan_id for item in body.fans])
    async with get_session() as s:
        if s.get_bind().dialect.name == "sqlite":
            await s.execute(text("BEGIN IMMEDIATE"))
        if await existing_fans(s, account_id, ids) != ids:
            raise HTTPException(404, "Some fans are no longer available for this creator.")
        insert = pg_insert if s.get_bind().dialect.name == "postgresql" else sqlite_insert
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        changed = 0
        for item in sorted(body.fans, key=lambda item: int(item.fan_id)):
            fid = int(item.fan_id)
            if item.version == 0:
                if body.mode == "rules":
                    exists = await s.get(FanReplyControl, (account_id, fid))
                    if exists is None:
                        continue
                    raise HTTPException(409, "These settings changed. Refresh and review the selection again.")
                stmt = insert(FanReplyControl).values(
                    account_id=account_id, fan_id=fid, version=1, mode=body.mode, changed_at=now,
                ).on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
            else:
                current = await s.get(FanReplyControl, (account_id, fid), with_for_update=True)
                if current is None or current.version != item.version:
                    raise HTTPException(409, "These settings changed. Refresh and review the selection again.")
                if current.mode == body.mode:
                    continue
                stmt = update(FanReplyControl).where(
                    FanReplyControl.account_id == account_id, FanReplyControl.fan_id == fid,
                    FanReplyControl.version == item.version,
                ).values(mode=body.mode, version=item.version + 1, changed_at=now)
            if (await s.execute(stmt)).rowcount != 1:
                raise HTTPException(409, "These settings changed. Refresh and review the selection again.")
            changed += 1
    actor = get_request_user()
    log.info("fan_reply_controls_changed creator=%s actor=%s mode=%s changed=%d",
             account_id, actor.id if actor else "delegated", body.mode, changed)
    return {"changed": changed}
