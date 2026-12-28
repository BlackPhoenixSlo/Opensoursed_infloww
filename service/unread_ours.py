from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, func, literal, or_, select, update
from sqlalchemy.dialects.sqlite import insert

import accounts
from db.models import CHAT_REV_BUMP, Chat, Fan, Message

_SEEDED = and_(Chat.rev == 0, Chat.last_message_id.is_not(None), ~exists().where(
    Message.account_id == Chat.account_id, Message.fan_id == Chat.fan_id, Message.message_id == Chat.last_message_id))


async def seeded_heads(conn: Any, aid: str, fans: list[int]) -> dict[int, int]:
    return dict((await conn.execute(select(Chat.fan_id, Chat.last_message_id).where(
        Chat.account_id == aid, Chat.fan_id.in_(fans), _SEEDED))).all())


async def unanswered(conn: Any, plans: list, new: list[bool]) -> int:
    from attribution import synthetic_msg_id_clause
    first = plans[0].msg
    answer = (await conn.execute(select(Message.created_at, Message.message_id).where(
        Message.account_id == first["account_id"], Message.fan_id == first["fan_id"], Message.direction == "out",
        Message.is_unsent.is_(False), ~synthetic_msg_id_clause(Message.message_id),
    ).order_by(Message.created_at.desc(), Message.message_id.desc()).limit(1))).first()
    # Without an unread, a fan message stored before this batch was read, and so was all before it.
    read = (await conn.execute(select(Message.created_at, Message.message_id).where(
        Message.account_id == first["account_id"], Message.fan_id == first["fan_id"], Message.direction == "in",
        Message.message_id.not_in([p.msg["message_id"] for p, n in zip(plans, new) if n]),
        ~synthetic_msg_id_clause(Message.message_id), exists().where(
            Chat.account_id == Message.account_id, Chat.fan_id == Message.fan_id, Chat.unread_count == 0),
    ).order_by(Message.created_at.desc(), Message.message_id.desc()).limit(1))).first()
    before = accounts.read_before(first["account_id"])
    marked = None if before is None else (before, 0)
    done = max((tuple(r) for r in (answer, read, marked) if r is not None), default=None)
    return sum(n and (done is None or (p.msg["created_at"], p.msg["message_id"]) > done) for p, n in zip(plans, new))


# A listed message cleared before the poller brings it: its row keeps the poller from counting it as new.
async def _store_heads(conn: Any, *which: Any) -> None:
    await conn.execute(insert(Message).from_select(
        ["account_id", "fan_id", "message_id", "direction", "body", "created_at"],
        select(Chat.account_id, Chat.fan_id, Chat.last_message_id, literal("in"),
               func.coalesce(Chat.last_message_preview, ""), Chat.last_message_at).where(
            *which, _SEEDED, Chat.unread_count > 0, Chat.last_message_at.is_not(None)),
    ).on_conflict_do_nothing())


async def write_read(conn: Any, items: list) -> list[bool]:
    out = []
    for aid, fan_id in items:
        await _store_heads(conn, Chat.account_id == aid, Chat.fan_id == fan_id)
        known = or_(*(exists().where(t.account_id == aid, t.fan_id == fan_id) for t in (Chat, Fan)))
        res = await conn.execute(insert(Chat).from_select(
            ["account_id", "fan_id", "unread_count"], select(literal(aid), literal(fan_id), literal(0)).where(known),
        ).on_conflict_do_update(index_elements=["account_id", "fan_id"],
                                set_={"unread_count": 0, "rev": CHAT_REV_BUMP}, where=Chat.unread_count > 0))
        out.append(res.rowcount > 0)
    return out


async def clear_answered(conn: Any, row: dict) -> bool:
    aid, fan_id, at, mid = (row[k] for k in ("account_id", "fan_id", "created_at", "message_id"))
    newer = select(Message.message_id).where(
        Message.account_id == aid, Message.fan_id == fan_id, Message.direction == "in",
        or_(Message.created_at > at, (Message.created_at == at) & (Message.message_id > mid))).exists()
    res = await conn.execute(update(Chat).where(
        Chat.account_id == aid, Chat.fan_id == fan_id, Chat.unread_count > 0, ~newer,
        or_(~_SEEDED, func.coalesce(Chat.last_message_at <= at, True)),
    ).values(unread_count=0, rev=CHAT_REV_BUMP))
    return res.rowcount > 0


async def write_seen(conn: Any, items: list) -> list[bool]:
    return [await clear_answered(conn, seen) for seen in items]


async def write_all_read(conn: Any, items: list) -> list[bool]:
    out = []
    for aid, at in items:
        cut = datetime.utcfromtimestamp(at / 1000)
        newer = exists().where(Fan.account_id == Chat.account_id, Fan.fan_id == Chat.fan_id,
                               Fan.last_message_received_at > cut)
        which = (Chat.account_id == aid, Chat.unread_count > 0, ~newer, func.coalesce(Chat.last_message_at <= cut, True))
        await _store_heads(conn, *which)
        res = await conn.execute(update(Chat).where(*which).values(unread_count=0, rev=CHAT_REV_BUMP))
        out.append(res.rowcount > 0)
    return out
