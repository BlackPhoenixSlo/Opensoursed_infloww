from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import exists, select, update

import split_inbox
import unread_total_decide as utd
from db.models import Chat, Fan, Message

log = logging.getLogger("of-relay.chat_tabs")

TABS = ("priority", "who_tipped", "pinned", "unread_tips")
TTL_S = 5.0
_NO_TIP_RECHECK_S = 300.0
_SEEN_MAX = 50_000
_CHUNK = 80

_memo: dict[str, tuple[float, Any, dict[int, dict[str, int]]]] = {}
_seen: dict[tuple[str, int], tuple[bool | None, bool]] = {}
_tip_scan: dict[tuple[str, int], tuple[int, float, bool]] = {}


def _pins(row: dict | None) -> bool | None:
    n = row.get("countPinnedMessages") if isinstance(row, dict) else None
    return n > 0 if isinstance(n, int) and not isinstance(n, bool) else None


def page_flags(rows: list[dict], tab: str | None) -> dict[int, tuple[bool | None, bool]]:
    return {fan: (_pins(row), tab == "who_tipped") for row in rows
            if (fan := utd.window_fan_id(row)) is not None}


async def note_page(aid: str, rows: list[dict], tab: str | None) -> None:
    from db import of_writer
    changed: dict[int, tuple[bool | None, bool]] = {}
    for fan, (pinned, tipped) in page_flags(rows, tab).items():
        was = _seen.get((aid, fan), (None, False))
        now = (was[0] if pinned is None else pinned, was[1] or tipped)
        if now != was:
            changed[fan] = now
    if not changed:
        return
    try:
        stored = await of_writer.write(_write_flags, (aid, changed))
    except Exception:  # noqa: BLE001 — best-effort copy of OF; the next list read retries
        log.warning("chat_tabs_note_failed account=%s", aid, exc_info=True)
        return
    if len(_seen) > _SEEN_MAX:
        _seen.clear()
    _seen.update({(aid, fan): now for fan, now in changed.items() if fan in stored})


async def _write_flags(conn: Any, items: list) -> list[set[int]]:
    out: list[set[int]] = []
    for aid, changed in items:
        stored: set[int] = set()
        every = list(changed)
        for i in range(0, len(every), _CHUNK):
            stored.update((await conn.execute(select(Chat.fan_id).where(
                Chat.account_id == aid, Chat.fan_id.in_(every[i:i + _CHUNK])))).scalars())
        out.append(stored)
        for col, value, fans in (
            (Chat.is_pinned, True, [f for f, (p, _) in changed.items() if p is True]),
            (Chat.is_pinned, False, [f for f, (p, _) in changed.items() if p is False]),
            (Chat.has_tipped, True, [f for f, (_, t) in changed.items() if t]),
        ):
            for i in range(0, len(fans), _CHUNK):
                await conn.execute(update(Chat).where(
                    Chat.account_id == aid, Chat.fan_id.in_(fans[i:i + _CHUNK]), col.is_not(value),
                ).values({col: value}))
    return out


def tabs_of(row: dict | None, unread: bool, *, pinned: bool, tipped: bool, performer: bool) -> list[str]:
    # OF's Priority tab lists unread chats only, other creators' left out (measured 2026-12-28).
    live = _pins(row)
    return [tab for tab, on in (
        ("priority", unread and not performer),
        ("who_tipped", tipped),
        ("pinned", pinned if live is None else live),
        ("unread_tips", unread and isinstance(row, dict) and row.get("hasUnreadTips") is True),
    ) if on]


async def _unread_rows(aid: str) -> dict[int, dict | None] | None:
    import badge_reads
    from automations._common import load_of_restricted_ids
    from chat_window import held_window
    held = badge_reads.counted_unread(aid)
    if held is not None:
        return held
    window = held_window(aid)
    if window is None:
        return None
    restricted = frozenset(await load_of_restricted_ids(aid))
    return {fan: row for row in utd.window_rows(window)
            if (fan := utd.window_fan_id(row)) is not None and utd.of_counts(row)
            and not utd.excluded_from_badges(fan, row, restricted)}


async def _short(aid: str) -> bool:
    import badge_reads
    import unread_total
    from automations._common import load_of_restricted_ids
    from chat_window import held_window
    from mass_excludes import unread_chat_db_fan_ids
    slot = unread_total.snapshot(aid)
    n = None if slot is None or slot["grey"] else slot["n"]
    listed = badge_reads.listed_unread(aid)
    if listed is None:
        window = held_window(aid) or {}
        fans, cut = {utd.window_fan_id(row) for row in utd.window_rows(window)}, window.get("hasMore") is True
    else:
        fans, cut = listed
    if not cut:
        return False
    if n is None:
        return bool(await unread_chat_db_fan_ids(aid) - fans - await load_of_restricted_ids(aid))
    missed = n - len(await _unread_rows(aid) or ())
    if missed <= 0:
        return False
    restricted_not_held = await load_of_restricted_ids(aid) - fans
    return missed > len(await unread_chat_db_fan_ids(aid, fan_ids=restricted_not_held))


async def _tippers(s: Any, aid: str, heads: dict[int, int]) -> set[int]:
    now = time.monotonic()
    tipped: set[int] = set()
    ask: list[int] = []
    for fan, head in heads.items():
        at_head, at, was_tipped = _tip_scan.get((aid, fan), (None, 0.0, False))
        if was_tipped:
            tipped.add(fan)
        elif at_head != head or now - at >= _NO_TIP_RECHECK_S:
            ask.append(fan)
    for i in range(0, len(ask), _CHUNK):
        chunk = ask[i:i + _CHUNK]
        hit = {int(f) for f in (await s.execute(select(Chat.fan_id).where(
            Chat.account_id == aid, Chat.fan_id.in_(chunk),
            exists(select(Message.message_id).where(
                Message.account_id == Chat.account_id, Message.fan_id == Chat.fan_id,
                Message.message_id > 0, Message.is_tip.is_(True),
            )),
        ))).scalars()}
        tipped |= hit
        if len(_tip_scan) + len(chunk) > _SEEN_MAX:
            _tip_scan.clear()
        _tip_scan.update({(aid, fan): (heads[fan], now, fan in hit) for fan in chunk})
    return tipped


async def _flags(aid: str, unread: dict[int, dict | None]) -> dict[int, tuple[bool, bool, bool]]:
    import owed_chats
    from db.engine import get_session
    async with get_session() as s:
        owed = (await s.execute(owed_chats.owed_fans_stmt(aid, datetime.utcnow()))).scalars().all()
        fans = [*unread, *(f for f in owed if f not in unread)]
        rows: list[Any] = []
        for i in range(0, len(fans), _CHUNK):
            rows += (await s.execute(
                select(Chat.fan_id, Chat.is_pinned, Chat.has_tipped, Fan.is_performer, Chat.last_message_id)
                .outerjoin(Fan, (Fan.account_id == Chat.account_id) & (Fan.fan_id == Chat.fan_id))
                .where(Chat.account_id == aid, Chat.fan_id.in_(fans[i:i + _CHUNK]))
            )).all()
        tippers = await _tippers(s, aid, {int(r.fan_id): int(r.last_message_id or 0) for r in rows if not r.has_tipped})
    known = {int(r.fan_id): (bool(r.is_pinned), bool(r.has_tipped) or int(r.fan_id) in tippers, bool(r.is_performer))
             for r in rows}
    return {fan: known.get(fan, (False, False, False)) for fan in fans}


async def counts(aid: str) -> dict[int, dict[str, int]] | None:
    unread = await _unread_rows(aid)
    if unread is None:
        return None
    cfg = await split_inbox.config(aid)
    key = (repr(sorted(cfg["assignments"].items())), cfg["group_count"],
           tuple(sorted((f, _pins(r), bool(r and r.get("hasUnreadTips"))) for f, r in unread.items())))
    held = _memo.get(aid)
    if held is not None and held[1] == key and time.monotonic() - held[0] < TTL_S:
        return held[2]
    out = {g: dict.fromkeys(TABS, 0) for g in range(1, max(1, cfg["group_count"]) + 1)}
    for fan, (pinned, tipped, performer) in (await _flags(aid, unread)).items():
        group = split_inbox.group_of(fan, cfg) if cfg["group_count"] > 1 else 1
        for tab in tabs_of(unread.get(fan), fan in unread, pinned=pinned, tipped=tipped, performer=performer):
            out[group][tab] += 1
    _memo[aid] = (time.monotonic(), key, out)
    return out


async def with_tabs(answers: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out = {}
    for aid, answer in answers.items():
        try:
            by_group = await counts(aid)
        except Exception:  # noqa: BLE001 — the tabs are extra; the counts must still answer
            log.warning("chat_tabs_count_failed account=%s", aid, exc_info=True)
            by_group = None
        if by_group is None:
            out[aid] = answer
            continue
        shown = {g: by_group.get(int(g)) or dict.fromkeys(TABS, 0) for g in answer.get("groups") or ()}
        mine = shown or by_group
        out[aid] = {**answer, "tabs": {tab: sum(c[tab] for c in mine.values()) for tab in TABS}}
        try:
            if await _short(aid):
                out[aid]["tabs_short"] = True
        except Exception:  # noqa: BLE001 — the counts stand without their mark
            log.warning("chat_tabs_short_failed account=%s", aid, exc_info=True)
        if shown:
            out[aid]["groups"] = {g: {**v, "tabs": shown[g]} for g, v in answer["groups"].items()}
    return out
