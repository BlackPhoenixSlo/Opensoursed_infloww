from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_SERVICE = str(Path(__file__).resolve().parents[2] / "service")
if _SERVICE not in sys.path:
    sys.path.append(_SERVICE)

import unread_total_decide as decide  # noqa: E402
import watch_decide  # noqa: E402


def roster_count(rows: list[dict[str, Any]], me: str) -> dict[str, int]:
    unread = 0
    for r in rows:
        fan = (r.get("withUser") or {}).get("id")
        if not decide.excluded_from_badges(fan, r, frozenset()) and decide.of_counts(r):
            unread += 1
    owe = sum(1 for r in rows if not int(r.get("unreadMessagesCount") or 0)
              and str(((r.get("lastMessage") or {}).get("fromUser") or {}).get("id")) not in ("None", str(me))
              and r.get("isMutedNotifications") is not True
              and not decide.excluded_from_badges((r.get("withUser") or {}).get("id"), r, frozenset()))
    return {"unread": unread, "owe_reply": owe}


def waiting_since(rows: list[dict[str, Any]]) -> int | None:
    return watch_decide.waiting_since(rows, None, None, frozenset())
