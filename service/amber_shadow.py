import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable
from typing import Any, AbstractSet, NamedTuple

from sqlalchemy import and_, select

import unread_total_decide as d

log = logging.getLogger("of-relay.amber_shadow")

GAP_S = 15.0
TALLY_S = 3600.0
MISSING_MAX = 5

Inputs = tuple[list[dict], Any, AbstractSet[int], AbstractSet[int] | None]

_dirty: dict[str, Callable[[], Inputs | None]] = {}
_tally: dict[str, Counter] = {}
_tally_at: dict[str, float] = {}


class Head(NamedTuple):
    fan: int
    unread: int
    last_id: int | None
    direction: str | None
    unsent: bool | None
    muted: bool | None


def mark(aid: str, inputs: Callable[[], Inputs | None]) -> None:
    _dirty[aid] = inputs


def db_owed(heads: list[Head], restricted: AbstractSet[int]) -> tuple[set[int], int]:
    owed, missing = set(), 0
    for h in heads:
        if h.direction is None:
            missing += 1
        elif h.unread == 0 and h.direction == "in" and not h.unsent and not h.muted and h.fan not in restricted:
            owed.add(h.fan)
    return owed, missing


def reasons(rows: list[dict], heads: list[Head], window: set[int], db: set[int],
            unread_fans: AbstractSet[int] | None) -> dict[int, str]:
    by_row: dict[int, dict] = {}
    for r in rows:
        fan = d.window_fan_id(r)
        if fan is not None and fan not in by_row and len(by_row) < d.WINDOW:
            by_row[fan] = r
    by_head = {h.fan: h for h in heads}
    out = {}
    for fan in sorted(window ^ db):
        h, r = by_head.get(fan), by_row.get(fan)
        lm = (r or {}).get("lastMessage") or {}
        if h is None:
            why = "db_not_top"
        elif r is None:
            why = "window_not_top"
        elif h.direction is None:
            why = "db_head_missing"
        elif str(lm.get("id")) != str(h.last_id):
            why = "head_differs"
        elif (int(r.get("unreadMessagesCount") or 0) == 0) != (h.unread == 0):
            why = "unread_differs"
        elif (r.get("isMutedNotifications") is True) != bool(h.muted):
            why = "mute_differs"
        elif h.unsent:
            why = "unsent"
        elif r.get("canSendMessage") is False:
            why = "unsendable"
        elif unread_fans is not None and fan in unread_fans:
            why = "unread_view"
        else:
            why = "other"
        out[fan] = why
    return out


async def db_heads(aid: str) -> list[Head]:
    from db.engine import get_session
    from db.models import Chat, Fan, Message
    q = (select(Chat.fan_id, Chat.unread_count, Chat.last_message_id, Message.direction, Message.is_unsent,
                Fan.is_muted)
         .outerjoin(Message, and_(Message.account_id == Chat.account_id, Message.fan_id == Chat.fan_id,
                                  Message.message_id == Chat.last_message_id))
         .outerjoin(Fan, and_(Fan.account_id == Chat.account_id, Fan.fan_id == Chat.fan_id))
         .where(Chat.account_id == aid, Chat.hidden_locally == False)  # noqa: E712
         .order_by(Chat.last_message_at.desc())
         .limit(d.WINDOW))
    async with get_session() as s:
        return [Head(*r) for r in (await s.execute(q)).all()]


async def compare(aid: str, inputs: Inputs) -> None:
    rows, me, restricted, unread_fans = inputs
    window = d.amber_fans(rows, me, restricted, unread_fans)
    heads = await db_heads(aid)
    db, missing = db_owed(heads, restricted)
    t = _tally.setdefault(aid, Counter())
    t["compares"] += 1
    if missing > MISSING_MAX:
        t["unknown"] += 1
    elif window == db:
        t["agree"] += 1
    else:
        t["diff"] += 1
    if window != db:
        why = reasons(rows, heads, window, db, unread_fans)
        log.info("amber_shadow_diff account=%s window=%d db=%s missing=%d fans=%s", aid, len(window),
                 "unknown" if missing > MISSING_MAX else len(db), missing,
                 ",".join(f"{f}:{w}" for f, w in why.items()))
    now = time.monotonic()
    if now - _tally_at.setdefault(aid, now) >= TALLY_S:
        log.info("amber_shadow_tally account=%s compares=%d agree=%d diff=%d unknown=%d", aid,
                 t["compares"], t["agree"], t["diff"], t["unknown"])
        _tally.pop(aid, None)
        _tally_at[aid] = now


async def tick() -> None:
    for aid in list(_dirty):
        inputs = _dirty.pop(aid)()
        if inputs is None:
            continue
        try:
            await compare(aid, inputs)
        except Exception:  # noqa: BLE001 — shadow only; the badge never reads it
            log.warning("amber_shadow_failed account=%s", aid, exc_info=True)


async def loop() -> None:
    while True:
        await asyncio.sleep(GAP_S)
        await tick()
