import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, literal, select, union_all
from sqlalchemy.orm import aliased

from automations._skiplist import OF_RESTRICTED_REASON
from db.models import Chat, Fan, Message, SkipList

OWED_WINDOW = timedelta(days=7)
RECENT_IN_SLACK = timedelta(days=1)
OWED_TABLES = ("chats", "messages", "fans", "skip_list")


def owed_filter(stmt, now: datetime):
    muted = aliased(Fan)
    later = aliased(Message)
    return stmt.join(
        Message,
        (Message.account_id == Chat.account_id) & (Message.fan_id == Chat.fan_id)
        & (Message.message_id == Chat.last_message_id),
    ).where(
        Chat.unread_count == 0,
        Chat.hidden_locally == False,  # noqa: E712
        Chat.last_message_at >= now - OWED_WINDOW,
        Message.direction == "in",
        Message.is_unsent.is_(False),
        Message.is_tip.is_(False),
        # The exclusions read messages.*, not chats.*: SQLite then runs them only for chats whose last message is the fan's.
        # A reply sent from the OF app while our socket was down lands later without moving last_message_id.
        ~exists(select(later.message_id).where(
            later.account_id == Message.account_id, later.fan_id == Message.fan_id,
            later.created_at >= Chat.last_message_at, later.message_id > Message.message_id,
            later.direction == "out", later.is_unsent.is_(False),
        ).correlate(Chat, Message)),
        ~exists(select(muted.fan_id).where(
            muted.account_id == Message.account_id, muted.fan_id == Message.fan_id,
            muted.is_muted.is_(True) | muted.of_gone_at.isnot(None),
        ).correlate(Message)),
        ~exists(select(SkipList.fan_id).where(
            SkipList.account_id == Message.account_id, SkipList.fan_id == Message.fan_id,
            SkipList.reason == OF_RESTRICTED_REASON,
        ).correlate(Message)),
    )


_OWED_BATCH = 50


def _owed_of(stmt, account_id: str, now: datetime):
    recent = aliased(Message)
    return owed_filter(stmt.select_from(Chat).where(
        Chat.account_id == str(account_id),
        Chat.fan_id.in_(select(recent.fan_id).where(
            recent.account_id == str(account_id), recent.direction == "in",
            recent.created_at >= now - OWED_WINDOW - RECENT_IN_SLACK)),
    ), now)


def owed_fans_stmt(account_id: str, now: datetime):
    return _owed_of(select(Chat.fan_id), account_id, now)


def _owed_select(account_id: str, split: dict[str, Any] | None, now: datetime):
    import split_inbox
    group = split_inbox.group_sql(Chat.fan_id, split) if split is not None else literal(0)
    q = _owed_of(select(
        literal(account_id).label("aid"), group.label("g"), func.count().label("n"),
        func.min(Chat.last_message_at).label("last_at"), func.min(Message.created_at).label("in_at"),
    ), account_id, now)
    return q.group_by("g") if split is not None else q


async def owed_counts_many(splits: dict[str, dict[str, Any] | None]) -> dict[str, tuple[int, dict[int, int]]]:
    import read_cache
    from db.engine import get_session
    now = datetime.utcnow()
    keys = {aid: ("owed_counts", aid, json.dumps(split, sort_keys=True)) for aid, split in splits.items()}
    out: dict[str, tuple[int, dict[int, int]]] = {}
    for aid, key in keys.items():
        hit, held = read_cache.get(OWED_TABLES, key, account_id=aid)
        if hit and now < held[0]:
            out[aid] = held[1]
    miss = [aid for aid in splits if aid not in out]
    for i in range(0, len(miss), _OWED_BATCH):
        batch = miss[i:i + _OWED_BATCH]
        stamps = {aid: read_cache.stamp(OWED_TABLES, account_id=aid) for aid in batch}
        async with get_session() as s:
            rows = (await s.execute(union_all(*(_owed_select(aid, splits[aid], now) for aid in batch)))).all()
        for aid in batch:
            mine = [r for r in rows if r.aid == aid and r.n]
            first_leaves_window = min((min(r.last_at + OWED_WINDOW, r.in_at + OWED_WINDOW + RECENT_IN_SLACK) for r in mine),
                                      default=datetime.max)
            by_group = {int(r.g): int(r.n) for r in mine} if splits[aid] is not None else {}
            out[aid] = sum(int(r.n) for r in mine), by_group
            read_cache.store(OWED_TABLES, keys[aid], (first_leaves_window, out[aid]), stamps[aid], account_id=aid)
    return out


async def owed_counts(account_id: str, split: dict[str, Any] | None = None) -> tuple[int, dict[int, int]]:
    aid = str(account_id)
    return (await owed_counts_many({aid: split}))[aid]
