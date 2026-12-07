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


def patch_window(aid: str, changes: dict[int, Callable[[dict], dict]]) -> None:
    def patch(extras: tuple, value: Any) -> Any:
        if extras != unread_total_decide.WINDOW_KEY:
            return None
        if not isinstance(value, dict):
            return value
        key = "list" if "list" in value else "chats"
        rows = []
        for row in unread_total_decide.window_rows(value):
            change = changes.get(unread_total_decide.window_fan_id(row))
            rows.append(change(row) if change is not None else row)
        return {**value, key: rows}

    relay_cache.patch("list_chats", aid, patch)
