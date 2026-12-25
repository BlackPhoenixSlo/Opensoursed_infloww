from __future__ import annotations

from typing import Any

_AVATAR_THUMBS = ("c50", "c144")
_NOTIF_KEYS = ("id", "type", "subType", "text", "description", "createdAt", "price", "amount", "isRead", "respondedBy", "replacePairs",
               "cents", "currency")
_TX_KEYS = ("id", "amount", "net", "fee", "currency", "status", "description", "createdAt", "payoutPendingDays")
_USER_MINI_KEYS = ("id", "name", "displayName", "username", "customNickname", "avatar", "isDeleted", "isActive")
_USER_LIST_KEYS = (
    "id", "name", "displayName", "username", "customNickname", "avatar",
    "notice", "isVerified", "isRestricted", "canRestrict", "canReceiveChatMessage",
    "isBlocked", "canTrialSend", "isActive", "isDeleted", "lastSeen",
    "subscribedOn", "subscribedBy", "subscribedOnExpire", "subscribedOnExpiredNow",
    "subscribedByExpire", "subscribedIsExpiredNow",
)
_USER_PROFILE_KEYS = _USER_LIST_KEYS + (
    "header", "about", "rawAbout", "location", "website", "wishlist",
    "postsCount", "mediasCount", "photosCount", "videosCount",
    "favoritedCount", "subscribersCount", "subscribePrice",
    "isPerformer", "canChat", "isFree",
)
_SUB_ON_DATA_KEYS = (
    "price", "newPrice", "regularPrice", "subscribePrice", "subscribeAt",
    "expiredAt", "renewedAt", "status", "isMuted", "unsubscribeReason",
    "duration", "tipsSumm", "subscribesSumm", "messagesSumm", "postsSumm",
    "streamsSumm", "totalSumm", "discountPercent", "discountPeriod", "currency",
)
_LIST_STATE_KEYS = ("id", "type", "name", "hasUser", "canAddUser", "cannotAddUserReason")
_IDENTITY_ME_KEYS = (
    "id", "username", "name", "avatar", "subscribePrice", "isFree", "tipsEnabled", "chatMessagesCount",
)


def _pick(src: dict, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src[k] for k in keys if k in src and src[k] is not None}


def _pick_present(src: dict, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src[k] for k in keys if k in src}


def _slim_thumbs(v: Any) -> dict[str, str] | None:
    if not isinstance(v, dict):
        return None
    out = {k: v[k] for k in _AVATAR_THUMBS if isinstance(v.get(k), str) and v[k]}
    return out or None


def _keep_null_avatar(src: dict, out: dict) -> dict:
    for k in ("avatar", "avatarThumbs"):
        if k in src and src[k] is None:
            out[k] = None
    return out


def _slim_user_mini(u: Any) -> Any:
    if not isinstance(u, dict):
        return u
    out = _pick_present(u, _USER_MINI_KEYS)
    thumbs = _slim_thumbs(u.get("avatarThumbs"))
    if thumbs:
        out["avatarThumbs"] = thumbs
        if not out.get("avatar"):
            out["avatar"] = thumbs.get("c144") or thumbs.get("c50")
    if isinstance(u.get("listsStates"), list):
        out["listsStates"] = [_pick(ls, _LIST_STATE_KEYS) for ls in u["listsStates"] if isinstance(ls, dict)]
    return out


def slim_notification_list(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    rows = resp.get("list")
    if not isinstance(rows, list):
        return resp
    slim_rows = []
    for item in rows:
        if not isinstance(item, dict):
            slim_rows.append(item)
            continue
        row = _pick_present(item, _NOTIF_KEYS)
        if "user" in item:
            row["user"] = _slim_user_mini(item["user"]) if item["user"] is not None else None
        if "fromUser" in item:
            row["fromUser"] = _slim_user_mini(item["fromUser"]) if item["fromUser"] is not None else None
        slim_rows.append(row)
    return {**resp, "list": slim_rows}


def slim_transactions(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    rows = resp.get("list")
    if not isinstance(rows, list):
        return resp
    slim_rows = []
    for item in rows:
        if not isinstance(item, dict):
            slim_rows.append(item)
            continue
        row = _pick(item, _TX_KEYS)
        if "user" in item and item["user"] is not None:
            row["user"] = _slim_user_mini(item["user"])
        slim_rows.append(row)
    out = {k: resp[k] for k in ("hasMore", "marker", "nextMarker") if k in resp}
    out["list"] = slim_rows
    return out


def slim_identity_me(me: Any) -> Any:
    if not isinstance(me, dict) or "id" not in me:
        return me
    out = _keep_null_avatar(me, _pick(me, _IDENTITY_ME_KEYS))
    thumbs = _slim_thumbs(me.get("avatarThumbs"))
    if thumbs:
        out["avatarThumbs"] = thumbs
    return out


def slim_sub_counts(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    subs = resp.get("subscribers")
    if not isinstance(subs, dict):
        return resp
    return {"subscribers": {k: subs[k] for k in ("active", "all", "expired") if k in subs}}


def slim_new_fans(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    if isinstance(resp.get("subscribers"), (int, float)) and not isinstance(resp["subscribers"], bool):
        return {"subscribers": resp["subscribers"]}
    arr = resp.get("subscribes")
    if isinstance(arr, list):
        total = sum(int(pt.get("count") or 0) for pt in arr if isinstance(pt, dict))
        return {"subscribers": total}
    return resp


def _slim_user_entry(u: Any, keys: tuple[str, ...], *, include_lists: bool) -> Any:
    if not isinstance(u, dict):
        return u
    out = _keep_null_avatar(u, _pick(u, keys))
    thumbs = _slim_thumbs(u.get("avatarThumbs"))
    if thumbs:
        out["avatarThumbs"] = thumbs
    sub = u.get("subscribedOnData")
    if isinstance(sub, dict):
        s_out = _pick(sub, _SUB_ON_DATA_KEYS)
        if s_out:
            out["subscribedOnData"] = s_out
    if include_lists and isinstance(u.get("listsStates"), list):
        out["listsStates"] = [_pick(ls, _LIST_STATE_KEYS) for ls in u["listsStates"] if isinstance(ls, dict)]
    return out


def slim_user_profile(resp: Any) -> Any:
    return _slim_user_entry(resp, _USER_PROFILE_KEYS, include_lists=True)


def slim_users_list(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    return {k: _slim_user_entry(v, _USER_LIST_KEYS, include_lists=True) for k, v in resp.items()}
