from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

from loyalfans_ids import born_ms, message_key, millis
from loyalfans_session import LoyalFansAPIError


class ThreadIncomplete(LoyalFansAPIError):
    pass


class Walk(NamedTuple):
    rows: list[dict[str, Any]]
    ended: bool


def sent_ms(row: dict[str, Any]) -> int:
    created = row.get("created_at")
    return born_ms(row.get("uid"), millis(created.get("timestamp") if isinstance(created, dict) else None))


def _order(row: dict[str, Any]) -> tuple[int, str]:
    return sent_ms(row), message_key(row.get("uid"))


def _newest_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=_order, reverse=True)


def _listed_ms(row: dict[str, Any]) -> int:
    return millis(row["created_at"]["timestamp"])


# The site may list an unlocked message by its unlock time: it says nothing of how far down the pages reach.
def _in_place(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if sent_ms(r) // 1000 == _listed_ms(r) // 1000]


def _above_oldest_second(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    oldest = min((sent_ms(r) for r in _in_place(rows) or rows), default=0) // 1000
    return [r for r in rows if sent_ms(r) // 1000 > oldest]


def _reached(rows: list[dict[str, Any]], ms: int) -> bool:
    return any(sent_ms(r) // 1000 < ms // 1000 for r in _in_place(rows))


def _after(rows: list[dict[str, Any]], since_ms: int | None) -> list[dict[str, Any]]:
    return [r for r in rows if since_ms is None or sent_ms(r) // 1000 >= since_ms // 1000]


def _before(rows: Iterable[dict[str, Any]], start: tuple[str, int] | None) -> list[dict[str, Any]]:
    return [r for r in rows if start is None or _order(r) < (start[1], start[0])]


def walk(page_of: Callable[[str | None], dict[str, Any]], *, since_ms: int | None = None,
         rows: int | None = None, start: tuple[str, int] | None = None, known: bool = False) -> Walk:
    met: dict[str, dict[str, Any]] = {}
    mid = None if start is None else start[0]
    while True:
        first = not met
        try:
            body = page_of(mid)
        except LoyalFansAPIError as e:
            if e.status_code != 404 or (first and start is None and not known):
                raise
            if first and start is None:
                raise ThreadIncomplete("LoyalFans thread: no first page for a known chat", status_code=404) from None
            break
        page = _newest_first(body["messages"])
        if first and start is not None and any(r["uid"] >= start[0] for r in page):
            raise ThreadIncomplete("LoyalFans thread: the page did not start at its anchor")
        if first and known and not page:
            raise ThreadIncomplete("LoyalFans thread: empty first page for a known chat")
        new = [r for r in page if r["uid"] not in met]
        met.update((r["uid"], r) for r in new)
        token = body.get("mid_token")
        if token is None:
            break
        if not new:
            raise ThreadIncomplete("LoyalFans thread: a page brought nothing new before the end")
        found = _before(met.values(), start)
        if since_ms is not None and _reached(found, since_ms):
            return Walk(_after(_newest_first(found), since_ms), False)
        whole = _above_oldest_second(found)
        if rows is not None and whole and len(found) >= rows:
            return Walk(_newest_first(whole), False)
        mid = min((r["uid"] for r in _above_oldest_second(page) or _in_place(page)), default=None) or message_key(token)
    return Walk(_after(_newest_first(_before(met.values(), start)), since_ms), True)
