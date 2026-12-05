from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import not_, select

import platforms
from db.engine import read_only_sync_engine
from db.models import Message
from jsonsafe import load_dict
from of_coerce import json_list


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _of_row(account_id: str, fan_id: int, r: Any) -> dict:
    m = {k: v for k, v in load_dict(r.raw_json).items() if k not in ("_dropped", "_bytes")}
    media = m.get("media") if isinstance(m.get("media"), list) else [{"id": i} for i in json_list(r.media_ids)]
    m.update(id=int(r.message_id), text=r.body or "",
             fromUser={"id": int(fan_id) if r.direction == "in" else account_id},
             createdAt=_iso(r.created_at), price=(r.price_cents or 0) / 100,
             media=media, mediaCount=int(r.media_count or 0), isTip=bool(r.is_tip))
    return m


class LocalThread:

    def __init__(self, account_id: str):
        self.account_id = str(account_id)

    def get_messages(self, chat_id: int | str, *, limit: int, peek: bool = False) -> dict:
        from attribution import synthetic_msg_id_clause
        fan_id = int(chat_id)
        q = (select(Message.message_id, Message.direction, Message.body, Message.media_ids, Message.media_count,
                    Message.price_cents, Message.is_tip, Message.raw_json, Message.created_at)
             .where(Message.account_id == self.account_id, Message.fan_id == fan_id,
                    Message.is_unsent.is_(False), not_(synthetic_msg_id_clause(Message.message_id)))
             .order_by(Message.created_at.desc(), Message.message_id.desc())
             .limit(int(limit)))
        with read_only_sync_engine().connect() as conn:
            rows = conn.execute(q).all()
        return {"list": [_of_row(self.account_id, fan_id, r) for r in rows]}


def thread_reader(account_id: str, client: Any) -> Any:
    return LocalThread(account_id) if platforms.lacks_for_account(str(account_id), platforms.Lack.THREAD_PEEK) else client
