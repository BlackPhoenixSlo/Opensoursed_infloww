from typing import Any, Callable

import relay_cache
import unread_total_decide


def held_window(aid: str) -> dict | None:
    value = relay_cache.peek("list_chats", aid, unread_total_decide.WINDOW_KEY)
    return value if isinstance(value, dict) else None


def drop_chat_window(aid: str) -> None:
    relay_cache.invalidate("list_chats", aid, match=lambda key: key == unread_total_decide.WINDOW_KEY, keep_held=True)


def drop_other_chat_lists(aid: str) -> None:
    relay_cache.invalidate("list_chats", aid, match=lambda key: key != unread_total_decide.WINDOW_KEY, keep_held=True)


def _map_rows(value: Any, changes: dict[int, Callable[[dict], dict]]) -> Any:
    if not isinstance(value, dict):
        return value
    rows = unread_total_decide.window_rows(value)
    if not any(unread_total_decide.window_fan_id(row) in changes for row in rows):
        return value
    key = "list" if "list" in value else "chats"
    return {**value, key: [
        change(row) if (change := changes.get(unread_total_decide.window_fan_id(row))) is not None else row
        for row in rows
    ]}


def patch_window(aid: str, changes: dict[int, Callable[[dict], dict]]) -> None:
    relay_cache.patch(
        "list_chats", aid,
        lambda extras, value: _map_rows(value, changes) if extras == unread_total_decide.WINDOW_KEY else None,
    )


def bump_pinned_count(aid: str, fan_id: int, delta: int) -> None:
    def bump(row: dict) -> dict:
        n = row.get("countPinnedMessages")
        if not isinstance(n, int) or isinstance(n, bool):
            return row
        return {**row, "countPinnedMessages": max(0, n + delta)}

    relay_cache.patch("list_chats", aid, lambda _extras, value: _map_rows(value, {fan_id: bump}))
