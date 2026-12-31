from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import String, and_, case, cast, exists, func, not_, or_, select, text
from sqlalchemy.orm import aliased

from db.models import (
    MANUAL_PPV_WHERE, QUEUE_PPV_WHERE, MassBroadcastCache, MassRun, Message, from_queue_text, queue_id_text,
)


def levels_enabled() -> bool:
    return os.environ.get("MANUAL_PPV_LEVELS", "").strip().lower() in ("1", "true", "on", "yes")  ##ae_only


@dataclass(frozen=True)
class Stats:
    sent: int
    bought: int
    highest_cents: int
    lowest_cents: int


def bought_clause(m=Message):
    return or_(m.is_paid.is_(True), m.purchased_at.is_not(None))


def _bought_n():
    return func.sum(case((bought_clause(), 1), else_=0))


async def automation_emp() -> int | None:
    from employees import get_automation_employee_id
    try:
        return await get_automation_employee_id()
    except LookupError:
        return None


def _has_json_key(m, key: str, dialect: str):
    return m.raw_json.op("GLOB")(f"*{key}*") if dialect == "sqlite" else m.raw_json.like(f"%{key}%")


# As _human_outbound.is_broadcast_copy: OF stamps queueId on 1:1 sends too, so only isFromQueue, a mass_run or another fan's row sharing it makes a copy. The `c` self-join keeps the outer scan index-only and keeps named-human rows off queueId ambiguity.
def queue_copy_clause(dialect: str, automation_emp_id: int | None):
    m, c, o = Message, aliased(Message, name="c"), aliased(Message, name="o")
    qid = queue_id_text(c.raw_json)
    run_qid = MassRun.queue_id if dialect == "sqlite" else cast(MassRun.queue_id, String)
    cache_qid = MassBroadcastCache.queue_id if dialect == "sqlite" else cast(MassBroadcastCache.queue_id, String)
    unattributed = m.sent_by_employee_id.is_(None)
    if automation_emp_id is not None:
        unattributed = or_(unattributed, m.sent_by_employee_id == automation_emp_id)
    return exists().where(
        c.account_id == m.account_id, c.fan_id == m.fan_id, c.message_id == m.message_id,
        or_(
            and_(_has_json_key(c, "isFromQueue", dialect), from_queue_text(c.raw_json).in_(("1", "true"))),
            and_(unattributed, _has_json_key(c, "queueId", dialect), qid.is_not(None),
                 or_(exists().where(MassRun.account_id == c.account_id, run_qid == qid),
                     exists().where(MassBroadcastCache.account_id == c.account_id, cache_qid == qid),
                     exists().where(o.account_id == c.account_id, queue_id_text(o.raw_json) == qid,
                                    o.fan_id != c.fan_id, text(QUEUE_PPV_WHERE[dialect])))),
        ),
    )


def _manual_where(account_id: str, fan_ids: Iterable[int] | None, dialect: str, automation_emp_id: int | None):
    where = [text(MANUAL_PPV_WHERE), Message.account_id == account_id,
             not_(queue_copy_clause(dialect, automation_emp_id))]
    if fan_ids is not None:
        where.append(Message.fan_id.in_(list(fan_ids)))
    return where


def manual_ppv_stmt(account_id: str, fan_ids: Iterable[int] | None, dialect: str, automation_emp_id: int | None):
    return (
        select(Message.fan_id,
               func.count().label("sent"),
               _bought_n().label("bought"),
               func.max(Message.price_cents).label("highest_cents"),
               func.min(Message.price_cents).label("lowest_cents"))
        .where(*_manual_where(account_id, fan_ids, dialect, automation_emp_id))
        .group_by(Message.fan_id)
    )


def never_bought_stmt(account_id: str, dialect: str, automation_emp_id: int | None, min_sent: int):
    return (manual_ppv_stmt(account_id, None, dialect, automation_emp_id)
            .having(func.count() >= min_sent, _bought_n() == 0))


async def manual_ppv_stats(s, account_id: str, fan_ids: Iterable[int], automation_emp_id: int | None) -> dict[int, Stats]:
    ids = list(fan_ids)
    if not ids:
        return {}
    stmt = manual_ppv_stmt(account_id, ids, s.get_bind().dialect.name, automation_emp_id)
    rows = (await s.execute(stmt)).all()
    return {int(r.fan_id): Stats(int(r.sent), int(r.bought), int(r.highest_cents), int(r.lowest_cents))
            for r in rows}


async def manual_ppv_recent(s, account_id: str, fan_id: int, automation_emp_id: int | None) -> tuple[Stats, int] | None:
    bought = case((bought_clause(), 1), else_=0)
    rows = (
        select(Message.price_cents.label("price"), bought.label("bought"),
               func.sum(bought).over(order_by=(Message.created_at.desc(), Message.message_id.desc()),
                                     rows=(None, 0)).label("bought_since"))
        .where(*_manual_where(account_id, [fan_id], s.get_bind().dialect.name, automation_emp_id))
        .subquery()
    )
    c = rows.c
    r = (await s.execute(select(
        func.count(), func.sum(c.bought), func.max(c.price), func.min(c.price),
        func.sum(case((c.bought_since == 0, 1), else_=0)),
    ))).one()
    if not r[0]:
        return None
    return Stats(*(int(v) for v in r[:4])), int(r[4])
