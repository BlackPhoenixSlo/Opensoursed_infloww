from __future__ import annotations

import json
import re
from typing import Any

import events_decide as ed
from js_safe_json import js_safe_dumps

CONNECTED = b": connected\n\n"
_COMPACT = (",", ":")

_MSG_SCALAR_KEYS = (
    "id", "text", "createdAt", "mediaCount", "price", "isFree", "isTip",
    "tipAmount", "tipText", "isOpened", "isLiked", "isPinned", "canBePinned",
    "chatUserId", "isFromQueue", "giphyId",
)
_USER_SLIM_KEYS = ("id", "name", "displayName", "username", "avatar")
_MEDIA_SCALAR_KEYS = ("id", "type", "canView", "isReady", "hasError", "duration", "url")
_TOAST_SCALAR_KEYS = ("id", "type", "text", "description", "title", "createdAt", "replacePairs", "subType")
_CHAT_MSG_LINK_RE = re.compile(r"/chats/chat/\d+/?\?(?:[^\s\"'<>#]*&(?:amp;)?)?firstId=(\d+)")


def _pick(src: dict, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src[k] for k in keys if k in src and src[k] is not None}


def _slim_file_variant(
    v: Any, *, keep_options: bool = False, keep_duration: bool = False,
) -> dict[str, Any] | None:
    if not isinstance(v, dict):
        return None
    out: dict[str, Any] = {}
    if v.get("url"):
        out["url"] = v["url"]
    if keep_duration and v.get("duration") is not None:
        out["duration"] = v["duration"]
    if keep_options and isinstance(v.get("options"), list) and v["options"]:
        opts = [{"url": o["url"]} for o in v["options"] if isinstance(o, dict) and o.get("url")]
        if opts:
            out["options"] = opts
    return out or None


def slim_media(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    out = _pick(item, _MEDIA_SCALAR_KEYS)
    files = item.get("files")
    if isinstance(files, dict):
        sf: dict[str, Any] = {}
        thumb = _slim_file_variant(files.get("thumb"))
        preview = _slim_file_variant(files.get("preview"), keep_options=True)
        full = _slim_file_variant(files.get("full"), keep_duration=True)
        src = _slim_file_variant(files.get("source"))
        if thumb:
            sf["thumb"] = thumb
        if preview:
            sf["preview"] = preview
        if not (thumb and thumb.get("url")) and not (preview and preview.get("url")):
            sq = _slim_file_variant(files.get("squarePreview"))
            if sq:
                sf["squarePreview"] = sq
        if full:
            sf["full"] = full
        if src:
            sf["source"] = src
        drm = files.get("drm")
        if isinstance(drm, dict) and isinstance(drm.get("manifest"), dict):
            man = {k: drm["manifest"][k] for k in ("hls", "dash") if drm["manifest"].get(k)}
            if man:
                sf["drm"] = {"manifest": man}
        if sf:
            out["files"] = sf
    vs = item.get("videoSources")
    if isinstance(vs, dict):
        kept_vs = {k: v for k, v in vs.items() if k in ("240", "720") and v}
        if kept_vs:
            out["videoSources"] = kept_vs
    return out


def _slim_chat_message(msg: Any) -> Any:
    if not isinstance(msg, dict):
        return msg
    out = _pick(msg, _MSG_SCALAR_KEYS)
    fu = msg.get("fromUser")
    if isinstance(fu, dict):
        out["fromUser"] = _pick(fu, _USER_SLIM_KEYS)
    tu = msg.get("toUser")
    if isinstance(tu, dict) and tu.get("id") is not None:
        out["toUser"] = {"id": tu["id"]}
    media = msg.get("media")
    if isinstance(media, list):
        out["media"] = [slim_media(m) for m in media]
    reply = msg.get("replyToMessage")
    if isinstance(reply, dict):
        r_out = _pick(reply, ("id", "text", "mediaCount"))
        rfu = reply.get("fromUser")
        if isinstance(rfu, dict):
            r_out["fromUser"] = _pick(rfu, ("id", "name", "username"))
        out["replyToMessage"] = r_out
    return out


def _slim_toast(t: Any) -> Any:
    if not isinstance(t, dict):
        return t
    out = _pick(t, _TOAST_SCALAR_KEYS)
    fu = t.get("fromUser")
    if isinstance(fu, dict):
        out["fromUser"] = _pick(fu, ("id", "name", "username", "avatar"))
    ru = t.get("user")
    if isinstance(ru, dict):
        out["user"] = _pick(ru, ("id", "name", "username"))
    data = t.get("data")
    if isinstance(data, dict):
        d_out: dict[str, Any] = {}
        rel = data.get("relatedUser")
        if isinstance(rel, dict):
            r_slim = _pick(rel, ("id", "name", "username", "avatar"))
            thumbs = rel.get("avatarThumbs")
            if isinstance(thumbs, dict):
                st = {k: thumbs[k] for k in ("c50", "c144") if thumbs.get(k)}
                if st:
                    r_slim["avatarThumbs"] = st
            d_out["relatedUser"] = r_slim
        if isinstance(data.get("replacements"), dict):
            d_out["replacements"] = data["replacements"]
        if d_out:
            out["data"] = d_out
        # Live WS toasts carry the subtype only as data.code.
        if "subType" not in out and isinstance(data.get("code"), str):
            out["subType"] = data["code"]
    if t.get("type") in ("tip", "tips"):
        mid = _chat_tip_message_id(t)
        if mid is not None:
            out["messageId"] = mid
    return out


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


def slim_sse_event(event: dict) -> dict:
    kind = ed.first_key(event)
    if kind == "api2_chat_message" and isinstance(event.get(kind), dict):
        return {**event, kind: _slim_chat_message(event[kind])}
    if kind == "toasts" and isinstance(event.get(kind), list):
        return {**event, kind: [_slim_toast(t) for t in event[kind]]}
    if kind in ("chat_queue_update", "chat_queue_finish") and isinstance(event.get(kind), dict):
        return {**event, kind: _pick(event[kind], ("id", "isCanceled", "total", "pending", "isDone"))}
    return event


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
