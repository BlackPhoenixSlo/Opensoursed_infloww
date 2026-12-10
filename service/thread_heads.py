from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Iterable

from sqlalchemy import or_, select, union_all

from db.engine import get_session
from db.models import Message
from events import js_safe_id

log = logging.getLogger(__name__)

HEAD_CHATS = 15
HEAD_MESSAGES = 4

_COLS = (Message.account_id, Message.fan_id, Message.message_id, Message.direction, Message.sender_name,
         Message.body, Message.media_count, Message.price_cents, Message.is_tip, Message.is_paid, Message.created_at)


def _fan_id(ch: dict) -> int | None:
    try:
        return int((ch.get("withUser") or {}).get("id"))
    except (TypeError, ValueError):
        return None


def _unread(ch: dict) -> bool:
    return (bool(ch.get("hasUnread")) or (ch.get("unreadMessagesCount") or 0) > 0) \
        and not (ch.get("withUser") or {}).get("badgeExcluded")


def top_unread(rows: Iterable[tuple[str, dict]], k: int = HEAD_CHATS) -> list[tuple[str, int]]:
    picked = [(str((ch.get("lastMessage") or {}).get("createdAt") or ""), (aid, fid)) for aid, ch in rows
              if isinstance(ch, dict) and _unread(ch) and (fid := _fan_id(ch)) is not None]
    picked.sort(key=lambda p: p[0], reverse=True)
    out: list[tuple[str, int]] = []
    for _, pair in picked:
        if pair not in out:
            out.append(pair)
        if len(out) >= k:
            break
    return out


def _row(r: Any) -> dict[str, Any]:
    return {
        "message_id": js_safe_id(r.message_id),
        "direction": r.direction,
        "sender_name": r.sender_name,
        "body": r.body,
        "media_count": r.media_count,
        "price_cents": r.price_cents,
        "is_tip": r.is_tip,
        "is_paid": r.is_paid,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


async def load(pairs: list[tuple[str, int]], per_chat: int = HEAD_MESSAGES) -> dict[tuple[str, int], list[dict]]:
    if not pairs:
        return {}
    from attribution import _MASS_PLACEHOLDER_BASE
    from transaction_ingest import _TIP_MSG_ID_BASE
    floor = datetime.utcnow() - timedelta(hours=1)
    parts = [
        select(*_COLS)
        .where(Message.account_id == aid, Message.fan_id == fid)
        .where(or_(Message.message_id < _MASS_PLACEHOLDER_BASE, Message.message_id >= _TIP_MSG_ID_BASE,
                   Message.created_at >= floor))
        .where(Message.is_unsent.is_(False))
        .order_by(Message.created_at.desc(), Message.message_id.desc())
        .limit(per_chat)
        .subquery()
        for aid, fid in pairs
    ]
    q = union_all(*(select(p) for p in parts)) if len(parts) > 1 else select(parts[0])
    async with get_session() as s:
        rows = (await s.execute(q)).all()
    rows.sort(key=lambda r: (r.created_at, r.message_id), reverse=True)
    out: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        out.setdefault((r.account_id, r.fan_id), []).append(_row(r))
    return out


async def readable(aids: Iterable[str]) -> set[str]:
    import permissions
    aids = set(aids)
    pages = permissions.route_pages("/admin/messages/0/0", "GET") or ()

    async def ok(some: list[str]) -> bool:
        return (await permissions.route_refusal(pages, "GET", f"/admin/messages/{some[0]}/0", some))[0] is None
    if not aids or await ok(sorted(aids)):
        return aids
    return {a for a in aids if await ok([a])}


def _heads_for(aid: str, pairs: list[tuple[str, int]], heads: dict[tuple[str, int], list[dict]]) -> list[dict]:
    return [{"fan_id": js_safe_id(f), "messages": heads[(a, f)]} for a, f in pairs if a == aid and (a, f) in heads]


def _rows_of(resp: Any) -> list:
    return (resp.get("list") or resp.get("chats") or []) if isinstance(resp, dict) else []


async def with_heads(aid: str, resp: dict[str, Any]) -> dict[str, Any]:
    try:
        if aid not in await readable([aid]):
            return resp
        pairs = top_unread((aid, ch) for ch in _rows_of(resp))
        got = _heads_for(aid, pairs, await load(pairs))
    except Exception:
        log.warning("thread heads skipped account=%s", aid, exc_info=True)
        return resp
    return {**resp, "threadHeads": got} if got else resp


async def screen_heads(answers: list[dict],
                       fetch: Callable[[list[tuple[str, int]]], Awaitable[dict]] = load) -> None:
    chats = [i for i, a in enumerate(answers) if a.get("read") == "chats" and isinstance(a.get("body"), dict)]
    try:
        ok = await readable(answers[i]["accountId"] for i in chats)
        chats = [i for i in chats if answers[i]["accountId"] in ok]
        pairs = top_unread((answers[i]["accountId"], ch) for i in chats for ch in _rows_of(answers[i]["body"]))
        heads = await fetch(pairs) if pairs else {}
    except Exception:
        log.warning("thread heads skipped for the inbox screen", exc_info=True)
        return
    for i in chats:
        a = answers[i]
        got = _heads_for(a["accountId"], pairs, heads)
        if got:
            answers[i] = {**a, "body": {**a["body"], "threadHeads": got}}
