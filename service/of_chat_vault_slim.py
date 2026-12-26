from __future__ import annotations

from typing import Any

from wire_shape import VIDEO_SOURCES, Cut, avatar_thumbs, media_files, obj, page, rows

_MEDIA_SCALAR_KEYS = (
    "id", "type", "canView", "isReady", "hasError", "duration", "url",
    "width", "height", "createdAt", "hasPosts", "vaultMediaId", "grantBought",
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

_FAN = obj("id", "name", "username")
_PERSON = obj("id", "name", "username", "displayName", "customNickname", "avatar")
_FOLDER = obj(*_LIST_STATE_KEYS)
_FOLDER_MEDIA = obj("id", "type", "url")


def _folders(v: Any) -> Any:
    return [_FOLDER(f) for f in v if isinstance(f, dict) and f.get("hasMedia")] if isinstance(v, list) else None


def _folder_medias(v: Any) -> Any:
    return [m for r in v if (m := _FOLDER_MEDIA(r))] or None if isinstance(v, list) else None


def _media_cut(files: Cut) -> Cut:
    return obj(*_MEDIA_SCALAR_KEYS, listStates=_folders, files=files, videoSources=VIDEO_SOURCES)


_media = _media_cut(media_files("width", "height"))
_media_with_still = _media_cut(media_files("width", "height", thumbs=False))

_message = obj(
    *_MSG_SCALAR_KEYS,
    fromUser=_PERSON,
    toUser=_PERSON,
    media=rows(_media, keep_others=True),
    replyToMessage=obj("id", "text", "createdAt", "mediaCount", fromUser=_FAN),
)
slim_messages_page = page(_message, "list")

_chat_row = obj(
    *_CHAT_ROW_KEYS,
    withUser=obj(*_CHAT_USER_KEYS, avatarThumbs=avatar_thumbs),
    lastMessage=obj(*_LAST_MSG_KEYS, fromUser=_FAN),
)
slim_chats_page = page(_chat_row, "list", "chats")


def slim_chat_row(row: Any) -> Any:
    return _chat_row(row) if isinstance(row, dict) else row


def slim_media(item: Any, *, has_stable_thumb: bool = False) -> Any:
    if not isinstance(item, dict):
        return item
    return _media_with_still(item) if has_stable_thumb else _media(item)


_vault_page = page(_media, "list")


def slim_vault_media(resp: Any) -> Any:
    listing = isinstance(resp, dict) and isinstance(resp.get("list"), list)
    return _vault_page(resp) if listing else slim_media(resp)


_vault_lists = page(obj(*_VAULT_LIST_KEYS, medias=_folder_medias), "list")
_vault_all = obj(*_VAULT_ALL_KEYS, medias=_folder_medias)


def slim_vault_lists(resp: Any) -> Any:
    out = _vault_lists(resp)
    if out is not resp and isinstance(resp.get("all"), dict):
        out["all"] = _vault_all(resp["all"])
    return out
