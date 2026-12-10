from __future__ import annotations

from datetime import datetime, timedelta
from typing import AbstractSet, Any

from isotime import parse_iso

ROWS = 10
OVERLAP = 2
MAX_PAGES = 5
WINDOW_OVERLAP = timedelta(minutes=5)


def skip(*, enabled: bool, deactivated: bool, session_dead: bool) -> str | None:
    if not enabled:
        return "off"
    if deactivated:
        return "account_deactivated"
    if session_dead:
        return "session_dead"
    return None


def _last(ch: Any) -> tuple[int, int, dict] | None:
    if not isinstance(ch, dict):
        return None
    fan = (ch.get("withUser") or {}).get("id")
    lm = ch.get("lastMessage") or {}
    try:
        return (int(fan), int(lm["id"]), lm) if fan is not None and lm.get("id") is not None else None
    except (TypeError, ValueError):
        return None


def last_ids(rows: list) -> dict[int, int]:
    return {mid: fan for fan, mid, _ in filter(None, map(_last, rows))}


def missing(rows: list, have: AbstractSet[tuple[int, int]]) -> list[int]:
    out: list[int] = []
    for fan, mid, _ in filter(None, map(_last, rows)):
        if (fan, mid) not in have and fan not in out:
            out.append(fan)
    return out


def more(rows: list, anchor: datetime | None) -> bool:
    if anchor is None:
        return False
    floor = anchor - WINDOW_OVERLAP
    for fan, _, lm in filter(None, map(_last, rows)):
        at = parse_iso(lm.get("createdAt"))
        if from_fan((lm.get("fromUser") or {}).get("id"), fan) and at is not None and at > floor:
            return True
    return False


def next_offset(offset: int, n: int) -> int:
    return offset + max(1, n - OVERLAP)


def from_fan(sender: Any, fan: Any) -> bool:
    return sender is not None and fan is not None and str(sender) == str(fan)


def bumps(rows: list, have: AbstractSet[tuple[int, int]], anchor: datetime | None,
          *, watcher: bool) -> list[dict]:
    if watcher or anchor is None:
        return []
    out, seen = [], set()
    for ch in rows:
        got = _last(ch)
        if got is None:
            continue
        fan, mid, lm = got
        sender = (lm.get("fromUser") or {}).get("id")
        at = parse_iso(lm.get("createdAt"))
        if (fan, mid) in have or fan in seen or not from_fan(sender, fan) \
                or at is None or at <= anchor \
                or int(ch.get("unreadMessagesCount") or 0) <= 0:
            continue
        seen.add(fan)
        out.append(lm)
    return out
