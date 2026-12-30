from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable

from sqlalchemy import DateTime, bindparam, text

from db.engine import get_session
from events import js_safe_id
from messages import SEED_WHERE_SQL, has_expiring_placeholder, seed_where_params

log = logging.getLogger(__name__)

HEAD_CHATS = 15
HEAD_MESSAGES = 4
HEADS_WAIT_S = 0.3

_SQL_COLS = (
    "account_id, fan_id, message_id, direction, sender_name, body, "
    "media_count, price_cents, is_tip, is_paid, created_at"
)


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


def _at_dt(v: Any) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(v)


def _opt_bool(v: Any) -> bool | None:
    return None if v is None else bool(v)


def _row(r: Any) -> dict[str, Any]:
    at = r.created_at
    return {
        "message_id": js_safe_id(r.message_id), "direction": r.direction, "sender_name": r.sender_name,
        "body": r.body, "media_count": r.media_count, "price_cents": r.price_cents,
        "is_tip": _opt_bool(r.is_tip), "is_paid": _opt_bool(r.is_paid),
        "created_at": _at_dt(at).isoformat() if at is not None else None,
    }


def _copy_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(it) for it in items]


async def load(pairs: list[tuple[str, int]], per_chat: int = HEAD_MESSAGES) -> dict[tuple[str, int], list[dict]]:
    if not pairs:
        return {}
    import read_cache
    tables = ("messages",)
    out: dict[tuple[str, int], list[dict]] = {}
    missing: list[tuple[str, int]] = []
    stamps: dict[tuple[str, int], tuple] = {}
    seen: set[tuple[str, int]] = set()
    for aid, fid in pairs:
        pair = (aid, fid)
        if pair in seen:
            continue
        seen.add(pair)
        ckey = ("thread_head", aid, fid, per_chat)
        hit, cached = read_cache.get(tables, ckey, account_id=aid, fan_id=fid)
        if hit:
            if cached:
                out[pair] = _copy_items(cached)
        else:
            stamps[pair] = read_cache.stamp(tables, account_id=aid, fan_id=fid)
            missing.append(pair)
    if not missing:
        return out
    params: dict[str, Any] = {**seed_where_params(), "lim": per_chat}
    parts = []
    for i, (aid, fid) in enumerate(missing):
        params[f"a{i}"] = aid
        params[f"f{i}"] = fid
        parts.append(
            f"SELECT * FROM (SELECT {_SQL_COLS} FROM messages "
            f"WHERE account_id = :a{i} AND fan_id = :f{i} AND {SEED_WHERE_SQL} "
            f"ORDER BY created_at DESC, message_id DESC LIMIT :lim) AS t{i}"
        )
    q = text(" UNION ALL ".join(parts)).bindparams(bindparam("floor", type_=DateTime))
    async with get_session() as s:
        rows = (await s.execute(q, params)).all()
    rows.sort(key=lambda r: (_at_dt(r.created_at), r.message_id), reverse=True)
    by_pair_rows: dict[tuple[str, int], list[Any]] = {}
    for r in rows:
        by_pair_rows.setdefault((r.account_id, r.fan_id), []).append(r)
    for pair in missing:
        aid, fid = pair
        pair_rows = by_pair_rows.get(pair, [])
        items = [_row(r) for r in pair_rows]
        if items:
            out[pair] = items
        if not has_expiring_placeholder(pair_rows):
            read_cache.store(
                tables,
                ("thread_head", aid, fid, per_chat),
                _copy_items(items),
                stamps[pair],
                account_id=aid,
                fan_id=fid,
            )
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


async def with_heads(aid: str, resp: dict[str, Any], wait_s: float = HEADS_WAIT_S) -> dict[str, Any]:
    answers = [{"accountId": aid, "read": "chats", "body": resp}]
    await bounded(answers, wait_s)
    return answers[0]["body"]


async def bounded(answers: list[dict], wait_s: float,
                  fetch: Callable[[list[tuple[str, int]]], Awaitable[dict]] | None = None) -> None:
    try:
        await asyncio.wait_for(screen_heads(answers, fetch), wait_s)
    except asyncio.TimeoutError:
        log.info("thread heads skipped: past %.2fs", wait_s)


async def screen_heads(answers: list[dict],
                       fetch: Callable[[list[tuple[str, int]]], Awaitable[dict]] | None = None) -> None:
    chats = [i for i, a in enumerate(answers) if a.get("read") == "chats" and isinstance(a.get("body"), dict)]
    try:
        ok = await readable(answers[i]["accountId"] for i in chats)
        chats = [i for i in chats if answers[i]["accountId"] in ok]
        pairs = top_unread((answers[i]["accountId"], ch) for i in chats for ch in _rows_of(answers[i]["body"]))
        heads = await (fetch or load)(pairs) if pairs else {}
    except Exception:
        log.warning("thread heads skipped for the inbox screen", exc_info=True)
        return
    for i in chats:
        a = answers[i]
        got = _heads_for(a["accountId"], pairs, heads)
        if got:
            answers[i] = {**{k: v for k, v in a.items() if k != "etag"}, "body": {**a["body"], "threadHeads": got}}
