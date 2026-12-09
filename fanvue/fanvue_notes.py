from __future__ import annotations

import json
import logging
import threading
import weakref

import fanvue_ids
from fanvue_client import FanvueNoteConflict, FanvueUnavailable, FanvueUnsupported

NOTES_PATH = "/v1/chats/{user_uuid}/notes"
CHAT_PATH = "/v1/chats/{user_uuid}"
NOTES_MAX = 5000
NICKNAME_MAX = 30
NOTE_TRIES = 3
BEGIN, END, SEP = "[team notes]", "[/team notes]", "\n\n"
log = logging.getLogger("of-relay.fanvue.notes")
_guard = threading.Lock()
_fan_locks: weakref.WeakValueDictionary[tuple[str, str], threading.Lock] = weakref.WeakValueDictionary()


class _NoteMoved(Exception):
    def __init__(self, now: str) -> None:
        self.now = now


# Fanvue keeps one note per Fan and PUT replaces it whole: only the exact block Relay last wrote is ever replaced.
def merged_note(current: str | None, ours: str, last: str | None) -> tuple[str, str | None]:
    current, text = current or "", (ours or "").strip()
    unit = f"{BEGIN}\n{text}\n{END}" if text else None
    at = current.rfind(last) if last else -1
    if at < 0:
        return current + (SEP if current and unit else "") + (unit or ""), unit
    head = current[:at] if unit else current[:at].removesuffix(SEP)
    return head + (unit or "") + current[at + len(last):], unit


# Pointer = one bare block (never valid JSON), or JSON [new, old] while a PUT is unconfirmed, so a retry finds either.
def _blocks(pointer: str | None) -> list[str]:
    if not pointer:
        return []
    try:
        blocks = json.loads(pointer)
    except ValueError:
        blocks = [pointer]
    return [b.lstrip("\n") for b in blocks]


def _pointer(*blocks: str | None) -> str | None:
    kept = list(dict.fromkeys(b for b in blocks if b))
    return json.dumps(kept) if len(kept) > 1 else (kept or [None])[0]


class NotesMixin:

    def _note(self, fan: str) -> str:
        return self._get(NOTES_PATH, user_uuid=fan).get("notes") or ""

    def _point(self, fan: str, stored: str | None, want: str | None) -> bool:
        return want == stored or fanvue_ids.set_note_block(self._account_id, fan, want, expect=stored)

    def set_fan_note(self, user_id: str | int, note: str) -> dict:
        fan = self._fan_uuid(user_id)
        with _guard:
            lock = _fan_locks.setdefault((self._account_id, fan), threading.Lock())
        with lock:
            return self._set_note(fan, note)

    def _set_note(self, fan: str, note: str) -> dict:
        stored = fanvue_ids.note_block(self._account_id, fan)
        seen = self._note(fan)
        for _ in range(NOTE_TRIES):
            live = [b for b in _blocks(stored) if b in seen]
            last = live[0] if live else None
            want, unit = merged_note(seen, note, last)
            if len(want) > NOTES_MAX:
                raise FanvueUnsupported("note_length")
            if (last and seen.count(last) > 1) or (unit and want.count(unit) > 1):
                log.warning("fanvue_note_skipped reason=note_block_twice account=%s", self._account_id)
                raise FanvueNoteConflict(NOTES_PATH, "Our notes block is in the note twice; remove one copy", "PUT")
            if want == seen:
                break
            pending = _pointer(unit, *live)
            if not self._point(fan, stored, pending):
                raise FanvueUnavailable("PUT", NOTES_PATH, None, "note_moving")
            prior, stored = stored, pending

            def unmoved(seen: str = seen) -> None:
                if (now := self._note(fan)) != seen:
                    raise _NoteMoved(now)

            try:
                self._request("PUT", NOTES_PATH, path_params={"user_uuid": fan}, json={"notes": want},
                              before_attempt=unmoved)
            except _NoteMoved as moved:
                if not self._point(fan, stored, prior):
                    raise FanvueUnavailable("PUT", NOTES_PATH, None, "note_moving") from None
                seen, stored = moved.now, prior
                continue
            break
        else:
            raise FanvueUnavailable("PUT", NOTES_PATH, None, "note_moving")
        if not self._point(fan, stored, _pointer(unit)):
            for _ in range(NOTE_TRIES):
                now = fanvue_ids.note_block(self._account_id, fan)
                if self._point(fan, now, _pointer(unit, *_blocks(now))):
                    break
        return {"success": True}

    def set_fan_custom_name(self, user_id: str | int, name: str) -> dict:
        if len(name or "") > NICKNAME_MAX:
            raise FanvueUnsupported("nickname_length")
        self._request("PATCH", CHAT_PATH, path_params={"user_uuid": self._fan_uuid(user_id)},
                      json={"nickname": name or ""})
        return {"success": True}
