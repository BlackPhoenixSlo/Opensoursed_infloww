from datetime import datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from automations._skiplist import OF_RESTRICTED_REASON
from db.models import Chat, Fan, Message, SkipList

OWED_WINDOW = timedelta(days=7)


def owed_filter(stmt, now: datetime):
    muted = aliased(Fan)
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
        ~exists(select(muted.fan_id).where(
            muted.account_id == Chat.account_id, muted.fan_id == Chat.fan_id,
            muted.is_muted.is_(True) | muted.of_gone_at.isnot(None),
        ).correlate(Chat)),
        ~exists(select(SkipList.fan_id).where(
            SkipList.account_id == Chat.account_id, SkipList.fan_id == Chat.fan_id,
            SkipList.reason == OF_RESTRICTED_REASON,
        ).correlate(Chat)),
    )
