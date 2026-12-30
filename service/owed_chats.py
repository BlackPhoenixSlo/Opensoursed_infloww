from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import aliased

from automations._skiplist import OF_RESTRICTED_REASON
from db.models import Chat, Fan, Message, SkipList

OWED_WINDOW = timedelta(days=7)
RECENT_IN_SLACK = timedelta(days=1)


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


async def owed_counts(account_id: str, split: dict[str, Any] | None = None) -> tuple[int, dict[int, int]]:
    import split_inbox
    from db.engine import get_session
    group = split_inbox.group_sql(Chat.fan_id, split) if split is not None else None
    cols = (group.label("g"), func.count()) if group is not None else (func.count(),)
    q = _owed_of(select(*cols), account_id, datetime.utcnow())
    if group is not None:
        q = q.group_by("g")
    async with get_session() as s:
        rows = (await s.execute(q)).all()
    if group is None:
        return int(rows[0][0]), {}
    by_group = {int(g): int(n) for g, n in rows}
    return sum(by_group.values()), by_group
