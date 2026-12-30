import asyncio
import contextlib
import json
import logging
import math
import time
from pathlib import Path
from typing import Any, Callable

import relay_cache
import unread_total_decide

log = logging.getLogger("of-relay.chat_window")

_SNAPSHOT_V = 2
_SNAPSHOT_MAX_BYTES = 32 << 20


def held_window(aid: str) -> dict | None:
    if relay_cache.is_unconfirmed("list_chats", aid, unread_total_decide.WINDOW_KEY):
        return None
    value = relay_cache.peek("list_chats", aid, unread_total_decide.WINDOW_KEY)
    return value if isinstance(value, dict) else None


def provisional_window(aid: str) -> dict | None:
    value = relay_cache.peek("list_chats", aid, unread_total_decide.WINDOW_KEY)
    return value if isinstance(value, dict) else None


def live_chat_row(aid: str, chat_id: int) -> dict | None:
    import of_ws
    import platforms
    import relay_host
    if platforms.for_account(aid) is not platforms.ONLYFANS:
        return None
    ws_since = of_ws.connected_since(aid)
    srv = relay_host.loaded_server()
    fetched_at = srv._chats_window_fetched_at.get(aid) if srv is not None else None
    if ws_since is None or fetched_at is None or fetched_at < ws_since:
        return None
    if relay_cache.is_unconfirmed("list_chats", aid, unread_total_decide.WINDOW_KEY):
        return None
    window = relay_cache.peek_fresh("list_chats", aid, unread_total_decide.WINDOW_KEY)
    if not isinstance(window, dict) or relay_cache.is_get_chat_dirty(aid, chat_id):
        return None
    row = next(
        (r for r in unread_total_decide.window_rows(window)
         if isinstance(r, dict) and unread_total_decide.window_fan_id(r) == chat_id),
        None,
    )
    if row is None or not isinstance(lm := row.get("lastMessage"), dict):
        return None
    from_id = (lm.get("fromUser") or {}).get("id") if isinstance(lm.get("fromUser"), dict) else None
    msg_id = lm.get("id")
    if from_id is None or msg_id is None or isinstance(msg_id, bool):
        return None
    if str(from_id) == str(aid):
        read_id = row.get("lastReadMessageId")
        if read_id is None or isinstance(read_id, bool):
            return None
        try:
            if int(read_id) <= 0 or int(read_id) < int(msg_id):
                return None
        except (TypeError, ValueError):
            return None
    return dict(row)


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


def refreshing_page(page: dict) -> dict:
    def offline(row: Any) -> Any:
        if not isinstance(row, dict):
            return row
        row = {k: v for k, v in row.items() if k != "isOnline"}
        if isinstance(row.get("withUser"), dict):
            row["withUser"] = {k: v for k, v in row["withUser"].items() if k != "isOnline"}
        return row
    key = "list" if "list" in page else "chats"
    return {**page, key: [offline(r) for r in page.get(key) or []], "refreshing": True}


def snapshot_path() -> Path | None:
    from db.engine import sidecar_path
    return sidecar_path(".list_windows.json")


def save_windows(grace: float, path: Path | None = None) -> int:
    import accounts
    import cell_mode
    from atomic_json import write_atomic
    path = path or snapshot_path()
    if path is None:
        return 0
    try:
        windows = []
        owned = cell_mode.owned_set()
        for aid, value, expires_wall in ([] if cell_mode.is_control() else
                                         relay_cache.export_live("list_chats", unread_total_decide.WINDOW_KEY, grace)):
            if (owned is not None and aid not in owned) or not isinstance(value, dict) or \
                    relay_cache.is_unconfirmed("list_chats", aid, unread_total_decide.WINDOW_KEY):
                continue
            created = (accounts.get_account(aid) or {}).get("created_at")
            if isinstance(created, str) and created:
                windows.append({"aid": aid, "created_at": created, "expires_wall": expires_wall, "value": value})
        payload = {"v": _SNAPSHOT_V, "windows": windows}
        size = len(json.dumps(payload, separators=(",", ":")).encode())
        if not windows or size > _SNAPSHOT_MAX_BYTES:
            if windows:
                log.warning("chat list windows not saved: %d bytes over the %d cap", size, _SNAPSHOT_MAX_BYTES)
            path.unlink(missing_ok=True)
            return 0
        write_atomic(path, payload, compact=True)
        return len(windows)
    except Exception:
        log.warning("chat list windows not saved to %s", path, exc_info=True)
        return 0


def _drop_temps(path: Path) -> None:
    for tmp in path.parent.glob(f".{path.name}.*"):
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def drop_snapshot(path: Path | None = None) -> None:
    path = path or snapshot_path()
    try:
        if path is not None:
            path.unlink(missing_ok=True)
            _drop_temps(path)
    except OSError:
        log.warning("chat list window snapshot not removable: %s", path, exc_info=True)


def _consume(path: Path) -> Any:
    try:
        if path.stat().st_size > _SNAPSHOT_MAX_BYTES:
            log.warning("chat list window snapshot over the %d byte cap, cold start", _SNAPSHOT_MAX_BYTES)
            raw = None
        else:
            raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning("chat list window snapshot unreadable, cold start: %s", path, exc_info=True)
        raw = None
    try:
        path.unlink(missing_ok=True)
        _drop_temps(path)
    except OSError:
        log.warning("chat list window snapshot not removable, nothing restored: %s", path, exc_info=True)
        return None
    return raw


async def _live_accounts() -> dict[str, dict]:
    import account_health
    import accounts
    off = await account_health.deactivated_ids()
    dead = await account_health.dead_session_map()
    return {m["id"]: m for m in accounts.list_accounts(include_watchers=True) if accounts.session_live(m, off, dead)}


def _expiry(entry: dict) -> float | None:
    wall = entry.get("expires_wall")
    if isinstance(wall, bool) or not isinstance(wall, (int, float)) or not math.isfinite(wall):
        return None
    return float(wall)


async def restore_windows(grace: float, path: Path | None = None) -> int:
    import cell_mode
    path = path or snapshot_path()
    if path is None:
        return 0
    raw = await asyncio.to_thread(_consume, path)
    if not isinstance(raw, dict) or raw.get("v") != _SNAPSHOT_V or not isinstance(raw.get("windows"), list):
        return 0
    if cell_mode.is_control():
        return 0
    try:
        live = await _live_accounts()
    except Exception:
        log.warning("chat list windows not restored: live Creators unknown", exc_info=True)
        return 0
    owned = cell_mode.owned_set()
    relay_cache.retain("list_chats", expired_for=grace)
    restored = 0
    for entry in raw["windows"]:
        if not isinstance(entry, dict):
            continue
        aid, value, created, wall = entry.get("aid"), entry.get("value"), entry.get("created_at"), _expiry(entry)
        meta = live.get(aid) if isinstance(aid, str) else None
        if (meta is None or (owned is not None and aid not in owned) or not isinstance(value, dict)
                or wall is None or not isinstance(created, str) or not created or meta.get("created_at") != created):
            continue
        left = wall - time.time()
        if left + grace <= 0 or relay_cache.peek("list_chats", aid, unread_total_decide.WINDOW_KEY) is not None:
            continue
        restored += relay_cache.put("list_chats", aid, unread_total_decide.WINDOW_KEY, value,
                                    ttl_seconds=min(left, 0.0), unconfirmed=True)
    log.info("chat list windows restored=%d of %d", restored, len(raw["windows"]))
    return restored
