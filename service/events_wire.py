from __future__ import annotations

import json
import re
from typing import Any

import events_decide as ed
from js_safe_json import js_safe_dumps
from wire_shape import VIDEO_SOURCES, filled, media_files, obj, rows

CONNECTED = b": connected\n\n"
_COMPACT = (",", ":")

_MSG_SCALAR_KEYS = (
    "id", "text", "createdAt", "mediaCount", "price", "isFree", "isTip",
    "tipAmount", "currency", "tipText", "isOpened", "isLiked", "isPinned", "canBePinned",
    "chatUserId", "isFromQueue", "giphyId",
)
_USER_SLIM_KEYS = ("id", "name", "displayName", "username", "avatar")
_MEDIA_SCALAR_KEYS = ("id", "type", "canView", "isReady", "hasError", "duration", "url")
_TOAST_SCALAR_KEYS = ("id", "type", "text", "description", "title", "createdAt", "replacePairs", "subType")
_CHAT_MSG_LINK_RE = re.compile(r"/chats/chat/\d+/?\?(?:[^\s\"'<>#]*&(?:amp;)?)?firstId=(\d+)")


_files = media_files()


def _first_picture(files: Any) -> Any:
    out = _files(files)
    if out and "squarePreview" in out and ("thumb" in out or "url" in out.get("preview", ())):
        del out["squarePreview"]
    return out


slim_media = obj(*_MEDIA_SCALAR_KEYS, nulls=False, files=_first_picture, videoSources=VIDEO_SOURCES)
_message = obj(
    *_MSG_SCALAR_KEYS, nulls=False,
    fromUser=obj(*_USER_SLIM_KEYS, nulls=False),
    toUser=obj("id", nulls=False, keep_empty=False),
    media=rows(slim_media, keep_others=True),
    replyToMessage=obj("id", "text", "mediaCount", nulls=False, fromUser=obj("id", "name", "username", nulls=False)),
)
_toast_fields = obj(
    *_TOAST_SCALAR_KEYS, nulls=False,
    fromUser=obj("id", "name", "username", "avatar", nulls=False),
    user=obj("id", "name", "username", nulls=False),
    data=obj(
        keep_empty=False,
        relatedUser=obj("id", "name", "username", "avatar", nulls=False, avatarThumbs=filled("c50", "c144")),
        replacements=lambda pairs: pairs if isinstance(pairs, dict) else None,
    ),
)


def _chat_tip_message_id(t: dict) -> int | None:
    data = t.get("data")
    texts = [t.get("text")]
    for pairs in (t.get("replacePairs"), data.get("replacements") if isinstance(data, dict) else None):
        if isinstance(pairs, dict):
            texts.extend(pairs.values())
    for s in texts:
        m = _CHAT_MSG_LINK_RE.search(s) if isinstance(s, str) else None
        if m:
            return int(m.group(1))
    return None


def _toast(t: Any) -> Any:
    out = _toast_fields(t)
    data = t.get("data")
    # Live WS toasts carry the subtype only as data.code.
    if "subType" not in out and isinstance(data, dict) and isinstance(data.get("code"), str):
        out["subType"] = data["code"]
    if t.get("type") in ("tip", "tips") and (mid := _chat_tip_message_id(t)) is not None:
        out["messageId"] = mid
    return out


_queue = obj("id", "isCanceled", "total", "pending", "isDone", nulls=False)
_CUTS = {"api2_chat_message": _message, "toasts": rows(_toast, keep_others=True), "chat_queue_update": _queue, "chat_queue_finish": _queue}


def slim_sse_event(event: dict) -> dict:
    kind = ed.first_key(event)
    cut = _CUTS.get(kind)
    slim = cut(event[kind]) if cut else None
    return event if slim is None else {**event, kind: slim}


class Frame(dict):
    __slots__ = ("eid", "json", "t")


def frame_json(frame: dict, event_type: str) -> str:
    data = getattr(frame, "json", None)
    if data is not None:
        return data
    try:
        data = js_safe_dumps(frame, separators=_COMPACT, default=str).decode("utf-8")
    except Exception:
        data = json.dumps({"error": "serialize_failed", "type": event_type}, separators=_COMPACT)
    if isinstance(frame, Frame):
        frame.json = data
    return data


def _id_line(eid: str | None) -> str:
    return f"id: {eid}\n" if eid else ""


def sse_frame(frame: dict) -> bytes:
    event_type = ed.first_key(frame) or "event"
    data = frame_json(frame, event_type)
    return f"{_id_line(getattr(frame, 'eid', None))}event: {event_type}\ndata: {data}\n\n".encode("utf-8")


def sse_out(frames: list) -> bytes:
    if len(frames) == 1:
        return sse_frame(frames[0])
    members = []
    for f in frames:
        # Type is on the SSE_TYPES allow-list and id is `<hex epoch>.<seq>`: plain tokens, no JSON escaping needed.
        event_type = ed.first_key(f) or "event"
        members.append(f'{{"id":"{getattr(f, "eid", None) or ""}","type":"{event_type}",'
                       f'"data":{frame_json(f, event_type)}}}')
    last = next((f.eid for f in reversed(frames) if getattr(f, "eid", None)), None)
    return f"{_id_line(last)}event: batch\ndata: [{','.join(members)}]\n\n".encode("utf-8")


def head(eid: str, st: int) -> bytes:
    data = json.dumps({"id": eid, "__st": st}, separators=_COMPACT)
    return f"event: ping\ndata: {data}\n{_id_line(eid)}\n".encode("utf-8")


def resync(cell: dict | None, accounts: list[str], st: int) -> bytes:
    data = {"__st": st} if cell is None else {"accounts": accounts, **cell, "__st": st}
    return f"event: resync\ndata: {json.dumps(data, separators=_COMPACT)}\n\n".encode("utf-8")


def ping(ts: float, fresh: dict[str, int] | None = None, badge: dict[str, int] | None = None,
         eid: str | None = None) -> bytes:
    data: dict = {"ts": ts}
    if fresh is not None:
        data["fresh"] = fresh
    if badge is not None:
        data["badge"] = badge
    if eid:
        data["id"] = eid
    data["__st"] = int(ts * 1000)
    return b": ping\n\n" + f"event: ping\ndata: {json.dumps(data, separators=_COMPACT)}\n{_id_line(eid)}\n".encode("utf-8")
