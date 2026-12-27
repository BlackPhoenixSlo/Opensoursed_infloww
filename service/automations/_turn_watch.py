from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypeVar

from sqlalchemy import and_, case, false, func, literal, or_, select, tuple_, union_all

from automations._human_outbound import CopyRules, manual_outbound_since
from db.engine import get_session
from db.models import Message

POLL_S = 2.0

Phase = Literal["settle", "hold", "burst"]
Key = tuple[datetime, int]
L = TypeVar("L")


@dataclass(frozen=True)
class Events:
    now: datetime
    fan_count: int
    fan_first_at: datetime | None
    fan_newest_at: datetime | None
    fan_money: bool
    fan_words: bool
    operator: bool
    turn_unsent: bool
    ours_unsent: bool
    purchased: bool = False
    last_worded_unsent: bool = False
    before_ours: bool = False


@dataclass(frozen=True)
class Policy:
    burst: Literal["stop", "finish"]
    quiet_s: float = 8.0
    cap_s: float = 45.0
    replan_cap: int = 3


WELCOME = Policy(burst="stop")
FULL_AI = Policy(burst="finish")


@dataclass(frozen=True)
class Wait:
    s: float


GO, REPLAN, FINISH, YIELD = "go", "replan", "finish", "yield"
Verdict = Literal["go", "replan", "finish", "yield"] | Wait


def settle_wait(first: datetime, newest: datetime, now: datetime, policy: Policy) -> float:
    return min(policy.quiet_s - (now - newest).total_seconds(), policy.cap_s - (now - first).total_seconds())


def decide(phase: Phase, events: Events, policy: Policy, replans: int) -> Verdict:
    if events.operator:
        return YIELD
    if events.turn_unsent and events.before_ours:
        return REPLAN
    if replans >= policy.replan_cap:
        return FINISH
    if phase == "settle":
        if events.turn_unsent:
            return REPLAN
        if events.fan_newest_at is None:
            return GO
        left = settle_wait(events.fan_first_at or events.fan_newest_at, events.fan_newest_at, events.now, policy)
        return GO if left <= 0 else Wait(left)
    if events.last_worded_unsent or events.fan_money or events.purchased:
        return REPLAN
    if not events.fan_count:
        return GO
    if phase == "burst" and policy.burst == "finish":
        return FINISH
    return REPLAN


def _query(account_id: str, fan_id: int, anchor_key: Key | None, own_kind: str | None,
           sent_ids: Collection[int | str], operator_after: Key | None, turn_ids: Collection[int],
           purchase_after: datetime | None):
    cols = (Message.created_at, Message.message_id, Message.direction, Message.is_unsent, Message.body,
            Message.is_tip, Message.price_cents, Message.purchased_at, Message.automation_kind,
            Message.mass_run_id)
    chat = select(*cols).where(Message.account_id == account_id, Message.fan_id == fan_id)
    row_key = tuple_(Message.created_at, Message.message_id)
    # Separate arms, not one OR: an OR with the id lookups makes SQLite drop the anchor range and scan the chat.
    main = chat.add_columns(literal(True).label("main"))
    side = chat.add_columns(literal(False).label("main"))
    arms = [main.where(row_key > anchor_key) if anchor_key is not None else main]
    ids = [*sent_ids, *turn_ids]
    if anchor_key is not None and ids:
        arms.append(side.where(Message.message_id.in_(ids)))
    if purchase_after is not None:
        # No direction term here: with it SQLite picks ix_messages_dir_created_fan and walks every outbound row of the account.
        arms.append(side.where(Message.price_cents > 0, Message.purchased_at > purchase_after))
    m = union_all(*arms).subquery() if len(arms) > 1 else arms[0].subquery()

    key = tuple_(m.c.created_at, m.c.message_id)
    live = m.c.is_unsent.is_(False)
    after = and_(m.c.main.is_(True), key > anchor_key) if anchor_key is not None else m.c.main.is_(True)
    fan = and_(m.c.direction == "in", live, after)
    operator = and_(m.c.direction == "out", live, after, m.c.automation_kind.is_(None),
                    m.c.mass_run_id.is_(None))
    if sent_ids:
        operator = and_(operator, m.c.message_id.notin_(sent_ids))
    if operator_after is not None:
        operator = and_(operator, key > operator_after)
    turn_worded = and_(m.c.direction == "in", m.c.message_id.in_(turn_ids),
                       m.c.body != "") if turn_ids else false()
    turn_unsent = and_(m.c.direction == "in", m.c.is_unsent.is_(True),
                       m.c.message_id.in_(turn_ids)) if turn_ids else false()
    ours = m.c.message_id.in_(sent_ids) if sent_ids else false()
    if own_kind is not None:
        ours = or_(ours, and_(m.c.automation_kind == own_kind, after))
    ours_unsent = and_(m.c.direction == "out", m.c.is_unsent.is_(True), ours)
    purchased = and_(m.c.direction == "out", m.c.price_cents > 0,
                     m.c.purchased_at > purchase_after) if purchase_after is not None else false()

    def any_(cond):
        return func.coalesce(func.max(case((cond, 1), else_=0)), 0)

    return select(
        func.count(case((fan, 1))),
        func.min(case((fan, m.c.created_at))),
        func.max(case((fan, m.c.created_at))),
        any_(and_(fan, or_(m.c.is_tip.is_(True), m.c.price_cents > 0))),
        any_(and_(fan, m.c.body != "")),
        any_(operator), any_(turn_unsent), any_(ours_unsent), any_(purchased),
        func.max(case((and_(turn_worded, live), m.c.created_at))),
        func.max(case((and_(turn_worded, m.c.is_unsent.is_(True)), m.c.created_at))),
    )


async def probe(account_id: str, fan_id: int, anchor_key: Key | None, own_kind: str | None,
                sent_ids: Collection[int | str], *, operator_after: Key | None = None,
                turn_ids: Collection[int] = (), purchase_after: datetime | None = None) -> Events:
    q = _query(account_id, fan_id, anchor_key, own_kind, sent_ids, operator_after, turn_ids, purchase_after)
    async with get_session() as s:
        n, first, newest, money, words, op, t_unsent, o_unsent, paid, live_w, gone_w = (await s.execute(q)).one()
    live_w, gone_w = _dt(live_w), _dt(gone_w)
    # Same-second tie between a live and an unsent worded bubble counts as removed: replanning is the safe side.
    last_gone = gone_w is not None and (live_w is None or gone_w >= live_w)
    return Events(datetime.utcnow(), int(n), _dt(first), _dt(newest), bool(money), bool(words),
                  bool(op), bool(t_unsent), bool(o_unsent), bool(paid), last_gone, not sent_ids)


async def newest_in(account_id: str, fan_id: int) -> Key | None:
    async with get_session() as s:
        r = (await s.execute(
            select(Message.created_at, Message.message_id)
            .where(Message.account_id == account_id, Message.fan_id == fan_id, Message.direction == "in",
                   Message.is_unsent.is_(False))
            .order_by(Message.created_at.desc(), Message.message_id.desc()).limit(1))).first()
    return None if r is None else (_dt(r[0]), int(r[1]))


async def walk_loss(account_id: str, fan_id: int, in_key: Key | None, began: datetime, *,
                    operator_since: datetime, rules: CopyRules) -> Verdict | None:
    if await manual_outbound_since(account_id, fan_id, operator_since, rules):
        return YIELD
    ev = await probe(account_id, fan_id, in_key, None, (), purchase_after=began)
    return REPLAN if ev.fan_count or ev.purchased else None


def _dt(v) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    return datetime.fromisoformat(str(v))


async def watch_hold(hold: Callable[..., Awaitable[None]], account_id: str, fan_id: int,
                     delay: float, quiet: float, *, check: Callable[[], Awaitable[L | None]],
                     typing_indicator: bool = False, clock: Callable[[], float] = time.monotonic,
                     poll_s: float = POLL_S) -> L | None:
    pending: asyncio.Task[L | None] | None = None
    loss = None
    next_poll = float("-inf")

    def cut() -> bool:
        nonlocal pending, loss, next_poll
        if pending is not None:
            if not pending.done():
                return False
            loss = pending.result()
            pending = None
            if loss is not None:
                return True
        now = clock()
        if now >= next_poll:
            next_poll = now + poll_s
            pending = asyncio.create_task(check())
        return False

    try:
        await hold(account_id, fan_id, quiet + delay, typing_indicator=typing_indicator, quiet_s=quiet, cut=cut)
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    return loss
