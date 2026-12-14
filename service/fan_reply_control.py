from __future__ import annotations

import contextlib
from collections.abc import Iterable
from datetime import datetime, timezone

from sqlalchemy import func, select

from db.engine import get_session
from db.models import FanReplyControl, Message

GENUINE_INBOUND = (Message.direction == "in", Message.is_unsent.is_(False), Message.is_tip.is_(False))


def _naive_utc(anchor: datetime) -> datetime:
    return anchor.astimezone(timezone.utc).replace(tzinfo=None) if anchor.tzinfo is not None else anchor


def stop_reason(control: FanReplyControl | None, anchor: datetime | object | None) -> str | None:
    if control is None:
        return None
    if control.mode == "human":
        return "human_only"
    if not isinstance(anchor, datetime):
        return "awaiting_new_message"
    return "awaiting_new_message" if _naive_utc(anchor) <= control.changed_at else None


async def reply_stop(account_id: str, fan_id: int, anchor: datetime | None, *, session=None) -> str | None:
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        control = await s.get(FanReplyControl, (str(account_id), int(fan_id)))
    return stop_reason(control, anchor)


async def controls_map(account_id: str, fan_ids: Iterable[int], *, session=None) -> dict[int, FanReplyControl]:
    ids = {int(f) for f in fan_ids}
    if not ids:
        return {}
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        rows = (await s.scalars(select(FanReplyControl).where(
            FanReplyControl.account_id == str(account_id), FanReplyControl.fan_id.in_(ids)))).all()
    return {int(row.fan_id): row for row in rows}


async def latest_inbound_at(account_id: str, fan_id: int, *, session=None) -> datetime | None:
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        return (await s.execute(select(func.max(Message.created_at)).where(
            Message.account_id == str(account_id), Message.fan_id == int(fan_id), *GENUINE_INBOUND))).scalar()


async def latest_inbound_map(account_id: str, fan_ids: Iterable[int], *, session=None) -> dict[int, datetime | None]:
    ids = {int(f) for f in fan_ids}
    if not ids:
        return {}
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        rows = (await s.execute(select(Message.fan_id, func.max(Message.created_at)).where(
            Message.account_id == str(account_id), Message.fan_id.in_(ids), *GENUINE_INBOUND,
        ).group_by(Message.fan_id))).all()
    return {int(fid): ts for fid, ts in rows}


async def stopped_fans(account_id: str, fan_ids: Iterable[int] | None = None, *, session=None) -> set[int]:
    ids = None if fan_ids is None else {int(f) for f in fan_ids}
    if ids is not None and not ids:
        return set()
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        stmt = select(FanReplyControl.fan_id, FanReplyControl.mode, FanReplyControl.changed_at).where(
            FanReplyControl.account_id == str(account_id))
        if ids is not None:
            stmt = stmt.where(FanReplyControl.fan_id.in_(ids))
        rows = (await s.execute(stmt)).all()
        resumed = [int(row.fan_id) for row in rows if row.mode != "human"]
        inbound = await latest_inbound_map(account_id, resumed, session=s) if resumed else {}
    return {int(row.fan_id) for row in rows if stop_reason(row, inbound.get(int(row.fan_id))) is not None}


async def stopped_anchors(account_id: str, anchors: dict[int, datetime | None], *, session=None) -> set[int]:
    if not anchors:
        return set()
    async with contextlib.nullcontext(session) if session is not None else get_session() as s:
        controls = await controls_map(account_id, anchors.keys(), session=s)
        if not controls:
            return set()
        stopped: set[int] = set()
        check_genuine: list[tuple[int, FanReplyControl, datetime]] = []
        for fid, control in controls.items():
            anchor = anchors.get(fid)
            if stop_reason(control, anchor) is not None:
                stopped.add(fid)
            elif control.mode != "human" and isinstance(anchor, datetime):
                check_genuine.append((fid, control, _naive_utc(anchor)))
        if check_genuine:
            bounds = await latest_inbound_map(account_id, [fid for fid, _, _ in check_genuine], session=s)
            for fid, control, anchor_dt in check_genuine:
                latest = bounds.get(fid)
                if latest is None or latest <= control.changed_at:
                    stopped.add(fid)
                elif latest > anchor_dt:
                    found = (await s.execute(select(Message.message_id).where(
                        Message.account_id == str(account_id), Message.fan_id == fid, *GENUINE_INBOUND,
                        Message.created_at > control.changed_at, Message.created_at <= anchor_dt,
                    ).limit(1))).scalar()
                    if found is None:
                        stopped.add(fid)
    return stopped
