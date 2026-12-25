from __future__ import annotations

from typing import Any

import vault_cache

_AVATAR_THUMBS = ("c50", "c144")
_MEDIA_SCALAR_KEYS = (
    "id", "type", "canView", "isReady", "hasError", "duration", "url",
    "width", "height", "createdAt", "hasPosts", "vaultMediaId",
)
_LIST_STATE_KEYS = ("id", "type", "name", "hasMedia")
_MSG_SCALAR_KEYS = (
    "id", "text", "createdAt", "changedAt", "mediaCount", "price", "isFree",
    "isOpened", "isPaid", "isTip", "isFundRaisingTip", "tipAmount", "tipText",
    "isLiked", "isPinned", "canBePinned", "isAddedToBookmarks", "canReport",
    "isMediaReady", "giphyId", "isFromQueue", "queueId",
    "canUnsendQueue", "cancelSeconds", "unsendSecondsQueue", "lockedText",
    "canPurchase", "canPurchaseReason", "chatUserId", "chat", "previews",
    "releaseForms", "replyToMessageId", "currency",
)
_CHAT_ROW_KEYS = (
    "id", "hasUnread", "hasUnreadMessages", "unreadMessagesCount", "lastReadMessageId",
    "isMutedNotifications", "canSendMessage", "canNotSendReason",
    "canGoToProfile", "hasUnreadTips", "hasPurchasedFeed",
    "isOnline", "isPinned", "isPriority", "countPinnedMessages",
)
_CHAT_USER_KEYS = (
    "id", "name", "username", "displayName", "customNickname", "avatar",
    "notice", "isVerified", "isRestricted", "isBlocked", "canRestrict",
    "isActive", "isDeleted", "tipsEnabled",
    "lastSeen", "localEnriched", "needsHuman", "autoRenewOff", "badgeExcluded",
    "isOnline", "subscribedOn", "subscribedBy", "subscribedOnExpire",
    "subscribedOnExpiredNow", "subscribedByExpire", "subscribedIsExpiredNow",
    "subscribedOnData",
)
_LAST_MSG_KEYS = (
    "id", "text", "createdAt", "mediaCount", "isFree", "price", "isTip",
    "isOpened", "lockedText", "giphyId", "isFromQueue",
)
_VAULT_LIST_KEYS = (
    "id", "type", "name", "hasMedia", "canDelete", "canUpdate",
    "photosCount", "videosCount", "gifsCount", "audiosCount", "mediaCount",
)
_VAULT_ALL_KEYS = (
    "photosCount", "videosCount", "gifsCount", "audiosCount", "mediaCount",
)


def _pick(src: dict, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src[k] for k in keys if k in src}


def _slim_thumbs(v: Any) -> dict[str, str] | None:
    if not isinstance(v, dict):
        return None
    out = {k: v[k] for k in _AVATAR_THUMBS if isinstance(v.get(k), str) and v[k]}
    return out or None


def _slim_file_variant(
    v: Any, *, keep_options: bool = False, keep_duration: bool = False,
) -> dict[str, Any] | None:
    if not isinstance(v, dict):
        return None
    out: dict[str, Any] = {}
    if v.get("url"):
        out["url"] = v["url"]
    if v.get("width") is not None:
        out["width"] = v["width"]
    if v.get("height") is not None:
        out["height"] = v["height"]
    if keep_duration and v.get("duration") is not None:
        out["duration"] = v["duration"]
    if keep_options and isinstance(v.get("options"), list) and v["options"]:
        opts = [{"url": o["url"]} for o in v["options"] if isinstance(o, dict) and o.get("url")]
        if opts:
            out["options"] = opts
    return out or None


def _slim_list_states(v: Any) -> list[dict[str, Any]] | None:
    if not isinstance(v, list):
        return None
    return [_pick(x, _LIST_STATE_KEYS) for x in v if isinstance(x, dict) and x.get("hasMedia")]


def slim_media(item: Any, *, has_stable_thumb: bool = False) -> Any:
    if not isinstance(item, dict):
        return item
    out = _pick(item, _MEDIA_SCALAR_KEYS)
    ls = _slim_list_states(item.get("listStates"))
    if ls is not None:
        out["listStates"] = ls
    files = item.get("files")
    if isinstance(files, dict):
        sf: dict[str, Any] = {}
        thumb = None if has_stable_thumb else _slim_file_variant(files.get("thumb"))
        preview = _slim_file_variant(files.get("preview"), keep_options=True)
        full = _slim_file_variant(files.get("full"), keep_duration=True)
        src = _slim_file_variant(files.get("source"))
        if thumb:
            sf["thumb"] = thumb
        if preview:
            sf["preview"] = preview
        if not has_stable_thumb:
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


def slim_message(msg: Any) -> Any:
    if not isinstance(msg, dict):
        return msg
    out = _pick(msg, _MSG_SCALAR_KEYS)
    fu = msg.get("fromUser")
    if isinstance(fu, dict):
        out["fromUser"] = _pick(fu, ("id", "name", "username", "displayName", "customNickname", "avatar"))
    tu = msg.get("toUser")
    if isinstance(tu, dict):
        out["toUser"] = _pick(tu, ("id", "name", "username", "displayName", "customNickname", "avatar"))
    media = msg.get("media")
    if isinstance(media, list):
        out["media"] = [slim_media(m) for m in media]
    reply = msg.get("replyToMessage")
    if isinstance(reply, dict):
        r_out = _pick(reply, ("id", "text", "createdAt", "mediaCount"))
        rfu = reply.get("fromUser")
        if isinstance(rfu, dict):
            r_out["fromUser"] = _pick(rfu, ("id", "name", "username"))
        out["replyToMessage"] = r_out
    return out


def slim_messages_page(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    rows = resp.get("list")
    if not isinstance(rows, list):
        return resp
    return {**resp, "list": [slim_message(m) for m in rows]}


def slim_chat_row(row: Any) -> Any:
    if not isinstance(row, dict):
        return row
    out = _pick(row, _CHAT_ROW_KEYS)
    wu = row.get("withUser")
    if isinstance(wu, dict):
        w_out = _pick(wu, _CHAT_USER_KEYS)
        thumbs = _slim_thumbs(wu.get("avatarThumbs"))
        if thumbs:
            w_out["avatarThumbs"] = thumbs
        out["withUser"] = w_out
    lm = row.get("lastMessage")
    if isinstance(lm, dict):
        l_out = _pick(lm, _LAST_MSG_KEYS)
        lfu = lm.get("fromUser")
        if isinstance(lfu, dict):
            l_out["fromUser"] = _pick(lfu, ("id", "name", "username"))
        out["lastMessage"] = l_out
    return out


def slim_chats_page(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    rows_key = "list" if "list" in resp else ("chats" if "chats" in resp else None)
    if rows_key is None or not isinstance(resp.get(rows_key), list):
        return resp
    return {**resp, rows_key: [slim_chat_row(r) for r in resp[rows_key]]}


def slim_vault_media(resp: Any) -> Any:
    compacted = vault_cache._compact(resp)
    if not isinstance(compacted, dict):
        return compacted
    rows = compacted.get("list")
    if isinstance(rows, list):
        return {**compacted, "list": [slim_media(m) for m in rows]}
    return slim_media(compacted)


def _slim_folder_medias(medias: Any) -> list[dict[str, Any]] | None:
    if not isinstance(medias, list):
        return None
    kept = [_pick(m, ("id", "type", "url")) for m in medias if isinstance(m, dict)]
    return [m for m in kept if m] or None


def slim_vault_lists(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    rows = resp.get("list")
    if not isinstance(rows, list):
        return resp
    out_rows = []
    for folder in rows:
        if not isinstance(folder, dict):
            out_rows.append(folder)
            continue
        f_out = _pick(folder, _VAULT_LIST_KEYS)
        medias = _slim_folder_medias(folder.get("medias"))
        if medias:
            f_out["medias"] = medias
        out_rows.append(f_out)
    out = {**resp, "list": out_rows}
    if isinstance(resp.get("all"), dict):
        a_out = _pick(resp["all"], _VAULT_ALL_KEYS)
        a_medias = _slim_folder_medias(resp["all"].get("medias"))
        if a_medias:
            a_out["medias"] = a_medias
        out["all"] = a_out
    return out
