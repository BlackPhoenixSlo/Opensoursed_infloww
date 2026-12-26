from __future__ import annotations

from typing import Any

from wire_shape import Cut, avatar_thumbs, obj, page, rows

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
_SUB_COUNTS = obj("active", "all", "expired")

_lists = rows(obj(*_LIST_STATE_KEYS, nulls=False))
_mini = obj(*_USER_MINI_KEYS, avatarThumbs=avatar_thumbs, listsStates=_lists)


def _user_mini(u: Any) -> Any:
    out = _mini(u)
    if out and not out.get("avatar") and (thumbs := out.get("avatarThumbs")):
        out["avatar"] = thumbs.get("c144") or thumbs.get("c50")
    return out


slim_notification_list = page(obj(*_NOTIF_KEYS, "user", "fromUser", user=_user_mini, fromUser=_user_mini), "list")
_transactions = page(obj(*_TX_KEYS, "user", nulls=False, user=_user_mini), "list")


def slim_transactions(resp: Any) -> Any:
    out = _transactions(resp)
    return out if out is resp else {k: out[k] for k in ("hasMore", "marker", "nextMarker", "list") if k in out}


def _user(*keys: str, **nested: Cut) -> Cut:
    fields = obj(*keys, nulls=False, avatarThumbs=avatar_thumbs, **nested)

    def cut(u: Any) -> Any:
        if not isinstance(u, dict):
            return u
        return fields(u) | {k: None for k in ("avatar", "avatarThumbs") if k in u and u[k] is None}
    return cut


_fan = {"subscribedOnData": obj(*_SUB_ON_DATA_KEYS, nulls=False, keep_empty=False), "listsStates": _lists}
slim_user_profile = _user(*_USER_PROFILE_KEYS, **_fan)
_listed_user = _user(*_USER_LIST_KEYS, **_fan)
_me = _user(*_IDENTITY_ME_KEYS)


def slim_users_list(resp: Any) -> Any:
    return {k: _listed_user(u) for k, u in resp.items()} if isinstance(resp, dict) else resp


def slim_identity_me(me: Any) -> Any:
    return _me(me) if isinstance(me, dict) and "id" in me else me


def slim_sub_counts(resp: Any) -> Any:
    subs = resp.get("subscribers") if isinstance(resp, dict) else None
    return {"subscribers": _SUB_COUNTS(subs)} if isinstance(subs, dict) else resp


def slim_new_fans(resp: Any) -> Any:
    if not isinstance(resp, dict):
        return resp
    if type(total := resp.get("subscribers")) in (int, float):
        return {"subscribers": total}
    if isinstance(days := resp.get("subscribes"), list):
        return {"subscribers": sum(int(d.get("count") or 0) for d in days if isinstance(d, dict))}
    return resp
