from datetime import datetime, timedelta

from sqlalchemy import String, func, literal_column, select, text

from db.models import Chat, Message


AI_REPLY_WINDOW = timedelta(hours=24)


def ai_reply_where(now: datetime) -> tuple:
    return (
        text("messages.direction = 'out'"),
        text("messages.automation_kind = 'full_ai_chat'"),
        Message.mass_run_id.is_(None),
        Message.is_unsent.is_(False),
        Message.created_at >= now - AI_REPLY_WINDOW,
    )


def recent_ai_threads(stmt, account_ids: list[str] | None, now: datetime):
    latest = select(
        Message.account_id, Message.fan_id, func.max(Message.created_at).label("ai_reply_at"),
    ).where(*ai_reply_where(now))
    if account_ids is not None:
        account_id_off_index = literal_column("+messages.account_id", String)
        latest = latest.where(account_id_off_index.in_(account_ids))
    latest = latest.group_by(Message.account_id, Message.fan_id).subquery()
    return stmt.join(
        latest, (latest.c.account_id == Chat.account_id) & (latest.c.fan_id == Chat.fan_id),
    ).add_columns(latest.c.ai_reply_at).order_by(None).order_by(
        latest.c.ai_reply_at.desc(), Chat.account_id, Chat.fan_id,
    )
