from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from privacy_client import PrivacyAPIError, PrivacyClient

log = logging.getLogger("of-relay.privacy.shim")

INT64_MAX = 2**63 - 1
_OBJECT_ID = re.compile(r"[0-9a-fA-F]{24}")
_MEDIA_TYPES = {"image": "photo", "video": "video", "audio": "audio"}


class PrivacyUnsupported(PrivacyAPIError):
    status_code = 501

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class PrivacyBlocked(PrivacyAPIError):
    status_code = 501

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


_REFUSAL_LOGGED: set[str] = set()


def _refusing_marker(attr: str, error_cls: type[PrivacyAPIError], log_fn, phrase: str):
    def marker(reason: str):
        def decorate(fn):
            @functools.wraps(fn)
            def wrapper(*_args: Any, **_kwargs: Any) -> Any:
                if fn.__name__ not in _REFUSAL_LOGGED:
                    _REFUSAL_LOGGED.add(fn.__name__)
                    log_fn("privacy: %s %s — %s", fn.__name__, phrase, reason)
                raise error_cls(f"{fn.__name__}: {reason}")
            setattr(wrapper, attr, reason)
            return wrapper
        return decorate
    marker.__name__ = marker.__qualname__ = attr
    return marker


platform_unsupported = _refusing_marker("platform_unsupported", PrivacyUnsupported, log.info, "has no equivalent")
platform_blocked = _refusing_marker("platform_blocked", PrivacyBlocked, log.warning, "is not wired yet")


def wide_id(raw: Any) -> int:
    s = str(raw).strip()
    if s.isascii() and s.isdigit() and int(s) <= INT64_MAX:
        return int(s)
    if _OBJECT_ID.fullmatch(s):
        return int(s[0:8] + s[16:24], 16) & INT64_MAX
    return int.from_bytes(hashlib.sha256(s.encode()).digest()[:8], "big") & INT64_MAX


def _id(raw: Any) -> str:
    return "" if raw is None or raw == "" or isinstance(raw, bool) else str(wide_id(raw))


def _iso(raw: Any) -> str | None:
    try:
        when = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def _derived_cursor(before_id: str) -> str | None:
    if not (before_id.isascii() and before_id.isdigit()) or int(before_id) > INT64_MAX:
        return None
    return datetime.fromtimestamp((int(before_id) >> 32) + 1, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def of_media(f: dict) -> dict:
    kind = f.get("type")
    return {"id": wide_id(f["mediaId"]), "type": _MEDIA_TYPES.get(kind, kind or "photo")}


def of_message(m: dict) -> dict:
    media = [of_media(f) for f in m.get("files") or [] if isinstance(f, dict) and f.get("mediaId")]
    return {
        "id": _id(m.get("_id")),
        "text": m.get("content") or "",
        "fromUser": {"id": _id(m.get("senderId"))},
        "createdAt": _iso(m.get("sentAt")),
        "media": media,
        "mediaCount": len(media),
    }


def of_user(u: dict) -> dict:
    status = u.get("status") if isinstance(u.get("status"), dict) else {}
    avatar = u.get("avatar")
    return {
        "id": _id(u.get("id")),
        "name": u.get("name") or u.get("nickName") or u.get("profileName") or "",
        "username": u.get("profileName") or "",
        "avatar": avatar if isinstance(avatar, str) else None,
        "isOnline": status.get("state") == "online" or None,
    }


def _recipient(room: dict) -> dict:
    return room.get("recipient") if isinstance(room.get("recipient"), dict) else {}


def _has_id(m: Any) -> bool:
    return isinstance(m, dict) and bool(_id(m.get("_id")))


def is_chat(m: Any) -> bool:
    return _has_id(m) and m.get("type") == "default"


def of_chat_row(room: dict) -> dict:
    recipient = _recipient(room)
    last = room.get("lastMessage")
    unread = int(room.get("unreadCount") or 0)
    return {
        "id": _id(recipient.get("id")),
        "withUser": of_user(recipient),
        "lastMessage": of_message(last) if is_chat(last) else None,
        "unreadMessagesCount": unread,
        "hasUnreadMessages": unread > 0,
        "canSendMessage": bool(room.get("canSendMsg")),
        "isMutedNotifications": bool(room.get("isSilenced")),
        "isPinned": bool(room.get("isPinned")),
    }


class PrivacyShimClient(PrivacyClient):
    SEND_REFUSALS = {f: f"platform_lacks:{f}" for f in (
        "price", "locked_text", "media_files", "previews", "tagged_users", "giphy_id", "reply_to_message_id",
        "is_forward", "rf_guest", "rf_partner", "accept_consent")}
    MAX_ROOM_PAGES = 50
    MESSAGE_PAGE = 10
    SENT_AT_MAX = 4096
    LIST_ADD_BATCH = 100

    x_of_rev = None

    def __init__(self, session, *, check_send_route: Callable[[], None], **kw: Any) -> None:
        super().__init__(session, **kw)
        self.check_send_route = check_send_route
        self._room_of: dict[str, tuple[str, str]] = {}
        self._sent_at: OrderedDict[str, str] = OrderedDict()

    @classmethod
    def send_refusal(cls, asked: Mapping[str, Any]) -> str | None:
        return next((r for f, r in cls.SEND_REFUSALS.items() if asked.get(f)), None)

    @property
    def user_id(self) -> str:
        return self.session.account_id

    @property
    def account_id(self) -> str:
        return self.session.account_id

    @property
    def timeout_s(self):
        return self.timeout

    def egress_ip(self) -> None:
        return None

    def me(self) -> dict:
        return of_user(self.get_profile())

    def _request(self, *args: Any, **kw: Any) -> Any:
        try:
            return super()._request(*args, **kw)
        except PrivacyAPIError as e:
            e.of_client = self
            raise

    def _remember(self, m: Any) -> None:
        if isinstance(m, dict) and m.get("_id") and m.get("sentAt"):
            key = _id(m["_id"])
            self._sent_at[key] = str(m["sentAt"])
            self._sent_at.move_to_end(key)
            while len(self._sent_at) > self.SENT_AT_MAX:
                self._sent_at.popitem(last=False)

    def _walk_rooms(self, *, want: int | None = None, fan: str | None = None) -> list[dict]:
        rows: list[dict] = []
        prev: int | None = None
        for page in range(1, self.MAX_ROOM_PAGES + 1):
            body = self._request("GET", "/chat/rooms",
                                 [("page", page), ("filter", "all"), ("sort", "newest"), ("online", "false")])
            got = body.get("rooms") if isinstance(body, dict) else None
            if not isinstance(got, list):
                raise PrivacyAPIError("GET /chat/rooms: no rooms list")
            for r in got:
                raw = _recipient(r).get("id") if isinstance(r, dict) else None
                if not (uid := _id(raw)):
                    continue
                if r.get("roomId"):
                    self._room_of[uid] = (str(r["roomId"]), str(raw))
                self._remember(r.get("lastMessage"))
                rows.append(r)
            if (not got or (prev is not None and len(got) < prev)
                    or (want is not None and len(rows) >= want) or (fan is not None and fan in self._room_of)):
                return rows
            prev = len(got)
        raise PrivacyAPIError(f"GET /chat/rooms: no last page within {self.MAX_ROOM_PAGES} pages")

    def sales_statement(self, page: int, n: int, start: str, end: str) -> dict:
        path = f"/financial/api/creatorsalesstatement/{int(page)}/{int(n)}"
        body = self._request("GET", path, [("startDate", start), ("endDate", end), ("retCount", "true")],
                             exact=True)
        if not isinstance(body, dict) or not isinstance(body.get("items"), list):
            raise PrivacyAPIError("GET /financial/api/creatorsalesstatement: no items list")
        return body

    def sales_currency(self, start: str, end: str) -> tuple[str | None, str | None]:
        body = self._request("GET", "/financial/api/creatorstats/statsSummaryMp",
                             [("startDate", start), ("endDate", end)])
        if not isinstance(body, dict):
            raise PrivacyAPIError("GET /financial/api/creatorstats/statsSummaryMp: not an object")
        code, symbol = body.get("currencyCode"), body.get("currencySymbol")
        return (code if isinstance(code, str) else None, symbol if isinstance(symbol, str) else None)

    def room_buyers(self) -> dict[str, int]:
        ids: dict[str, set[int]] = {}
        for r in self._walk_rooms():
            recipient = _recipient(r)
            name, uid = recipient.get("name"), _id(recipient.get("id"))
            if isinstance(name, str) and name and uid:
                ids.setdefault(name, set()).add(int(uid))
        return {name: next(iter(uids)) for name, uids in ids.items() if len(uids) == 1}

    def list_chats(self, *, limit: int = 10, offset: int = 0, order: str = "recent", filter: str | None = None,
                   list_id: int | str | None = None, query: str | None = None,
                   skip_users: str | None = "all") -> dict:
        asked = {"filter": filter not in (None, "all"), "order": order != "recent", "list_id": list_id is not None,
                 "query": bool(query)}
        if unproven := next((k for k, v in asked.items() if v), None):
            raise PrivacyBlocked(f"list_chats: privacy.com.br {unproven} not captured",
                                 reason=f"platform_lacks:list_chats:{unproven}")
        rooms = self._walk_rooms(want=offset + limit + 1)
        return {"list": [of_chat_row(r) for r in rooms[offset:offset + limit]],
                "hasMore": len(rooms) > offset + limit}

    def _room(self, fan: str) -> tuple[str, str]:
        if fan not in self._room_of:
            self._walk_rooms(fan=fan)
        if fan not in self._room_of:
            raise PrivacyAPIError("no privacy.com.br room for this chat", status_code=404)
        return self._room_of[fan]

    def send_message(self, chat_id: str | int, text: str, **kwargs: Any) -> dict:
        import relay_shim
        import send_tripwire
        from privacy_ws import PrivacySendRefused, PrivacyWebSocket

        text = relay_shim.outbound_text(text)
        check_sendable(**kwargs)
        budget = send_tripwire.budget()
        if budget is None:
            raise send_tripwire.UnclaimedSend("send_message")
        budget.ensure_open()
        self.check_send_route()
        try:
            room_id, recipient = self._room(str(chat_id))
        except PrivacyAPIError as e:
            raise PrivacySendRefused(str(e), status_code=e.status_code) from e
        message = asyncio.run(PrivacyWebSocket(self).send_message(room_id, int(recipient), text, budget=budget))
        self._remember(message)
        return of_message(message)

    def send_mass_message(self, *, text: str, included_users: Iterable[int], excluded_users: Iterable[int] = (),
                          **kwargs: Any) -> dict:
        import relay_shim
        import send_ops
        import send_tripwire
        from privacy_ws import PrivacySendRefused, PrivacyWebSocket
        from side_effect_gate import broadcast_branch_refusal, broadcast_cell_refusal

        method = "send_mass_message"
        if refused := broadcast_cell_refusal(method):
            raise send_ops.SendRefused(503, refused)
        if refused := broadcast_branch_refusal(kwargs, None, method=method, fan_ids=True):
            raise PrivacyBlocked(refused, reason=refused)
        text = relay_shim.outbound_text(text)
        budget = send_tripwire.budget()
        if budget is None:
            raise send_tripwire.UnclaimedSend(method)
        budget.ensure_open()
        recipients = sorted(set(included_users) - set(excluded_users))
        if not recipients or any(fan <= 0 or fan == int(self.account_id) for fan in recipients):
            raise PrivacySendRefused("privacy.com.br needs valid fan IDs for mass send", status_code=422)
        send_ops.check_privacy_mass_quota(self.account_id)
        self.check_send_route()
        message = asyncio.run(PrivacyWebSocket(self).send_text(
            None, recipients, text, budget=budget, before_emit=lambda: send_ops.reserve_privacy_mass(self.account_id)))
        return {"id": wide_id(message["_id"]), "createdAt": message.get("sentAt"), "recipients": recipients}

    def _page(self, room: tuple[str, str], cursor: str | None) -> tuple[list[dict], bool, str | None]:
        room_id, recipient = room
        params: list[tuple[str, Any]] = [("roomId", room_id), ("usersId[]", self.account_id),
                                         ("usersId[]", recipient)]
        if cursor is not None:
            params.append(("minorSentAt", cursor))
        raw = self._request("GET", "/chat/messages", params)
        if not isinstance(raw, list):
            raise PrivacyAPIError("GET /chat/messages: not a list")
        rows = [m for m in raw if is_chat(m)]
        for m in rows:
            self._remember(m)
        edge = raw[0].get("sentAt") if raw and isinstance(raw[0], dict) else None
        return rows, len(raw) >= self.MESSAGE_PAGE, edge

    def get_messages(self, chat_id: str | int, *, limit: int = 25, order: str = "desc",
                     before_id: str | int | None = None, offset: int | None = None, peek: bool = False) -> dict:
        if peek:
            raise PrivacyUnsupported("privacy.com.br thread reads mark the chat read; peek unavailable",
                                     reason="peek_marks_read")
        asked = {"order": order != "desc", "offset": bool(offset)}
        if unproven := next((k for k, v in asked.items() if v), None):
            raise PrivacyBlocked(f"get_messages: privacy.com.br {unproven} not captured",
                                 reason=f"platform_lacks:get_messages:{unproven}")
        before = None if before_id is None else str(before_id)
        cursor = None if before is None else self._sent_at.get(before)
        derived = None
        if before is not None and cursor is None and (derived := _derived_cursor(before)) is None:
            raise PrivacyAPIError("before_id is neither a read message nor an ObjectId-mapped id", status_code=404)
        room = self._room(str(chat_id))
        if derived is not None:
            cursor = next((str(m["sentAt"]) for m in self._page(room, derived)[0]
                           if _id(m["_id"]) == before and m.get("sentAt")), None)
            if cursor is None:
                raise PrivacyAPIError("before_id is not in its derived page", status_code=404)
        elif before is not None:
            self._sent_at.move_to_end(before)
        rows, saturated, edge = self._page(room, cursor)
        for _ in range(self.MAX_ROOM_PAGES - 1):
            if rows or not saturated or not edge:
                break
            rows, saturated, edge = self._page(room, str(edge))
        if saturated and not rows:
            raise PrivacyAPIError(f"GET /chat/messages: no chat row within {self.MAX_ROOM_PAGES} pages")
        newest = rows[::-1]
        if saturated and newest and newest[0].get("sentAt") != newest[-1].get("sentAt"):
            edge = newest[-1].get("sentAt")
            newest = [m for m in newest if m.get("sentAt") != edge]
        cut = limit
        while 0 < cut < len(newest) and newest[cut].get("sentAt") == newest[cut - 1].get("sentAt"):
            cut += 1
        return {"list": [of_message(m) for m in newest[:cut]], "hasMore": saturated or cut < len(newest)}


def check_sendable(**asked: Any) -> None:
    if reason := PrivacyShimClient.send_refusal(asked):
        raise PrivacyBlocked(f"privacy.com.br cannot send this yet ({reason})", reason=reason)


_CHAT_WRITE = "privacy.com.br chat writes are socket emits; none of these recorded"
_READ_STATE = "privacy.com.br marks read by socket emit; the Relay never changes read state"
_MONEY = "privacy.com.br money stays off until the paid sitting"
_LISTS = "privacy.com.br has fixed chat segments only; Favorite toggle proven, not wired (RECIPES 5.list_add)"
_NO_LISTS = "privacy.com.br has no custom fan lists (RECIPES 5.list_create, 5.list_rename, 5.list_delete)"
_BLOCK = "privacy.com.br restrict and unrestrict proven, not wired (RECIPES 6.block, 6.unblock)"
_FOLLOW = "privacy.com.br follow state is read-only on rooms; unfollow = cancelling the sub (money, RECIPES 2.follow)"
_NO_FOLLOW = "privacy.com.br has no free follow write on a paid creator (RECIPES 2.follow)"
_SEARCH = "privacy.com.br creator search proven, not wired (RECIPES 7.search)"
_VAULT = "privacy.com.br media library not captured"
_UNCAPTURED = "privacy.com.br has no capture for this yet"

UNBUILT: dict[str, str] = {
    **dict.fromkeys((
        "post_message", "prepare_message", "schedule_message", "schedule_mass_message",
        "cancel_scheduled_mass_message", "unsend_mass_message", "unsend_message",
        "edit_queued_message", "queued_message", "scheduled_messages", "upload_media", "upload_claim",
        "materialize_via_message", "materialize_to_vault", "gif_search", "gif_trending", "like_message",
        "unlike_message", "pin_message", "unpin_message", "unpin_all_messages", "hide_message",
        "bookmark_message", "delete_chat", "hide_chat", "unhide_chat", "mute_chat", "unmute_chat",
        "set_fan_custom_name", "set_fan_note", "get_pinned_messages", "message_templates"), _CHAT_WRITE),
    **dict.fromkeys(("mark_chat_read", "mark_all_chats_read", "mark_chat_unread"), _READ_STATE),
    **dict.fromkeys((
        "transactions", "earning_stats", "earnings_chart", "chargebacks", "chargebacks_chart", "chargebacks_ratio",
        "mass_message_buyers", "payout_balances", "payout_check_receive", "payout_invoice", "payout_requests",
        "payouts_chart", "request_payout", "update_withdrawal_period", "referral_payouts", "referrals",
        "referrals_balance", "referrals_chart", "resubscribe_user", "set_subscription_discount", "create_promo",
        "delete_promo", "finish_promo", "promotions", "promotions_chart", "promotions_stats", "create_bundle",
        "delete_bundle", "edit_bundle", "subscription_bundles", "update_subscription", "offer_claims",
        "create_trial_link", "delete_trial_link", "trial_links", "trial_links_sorted", "trials_chart",
        "trials_shared_with_me", "trials_stats", "share_trial_stats"), _MONEY),
    **dict.fromkeys((
        "add_user_to_list", "add_users_to_lists", "remove_user_from_list", "get_lists", "get_list", "list_users_in", "clear_list", "list_posts_in",
        "set_list_pinned_to_chat", "add_link_claimers_to_list", "chat_folders"), _LISTS),
    **dict.fromkeys(("block_user", "unblock_user", "restrict_user", "unrestrict_user"), _BLOCK),
    **dict.fromkeys(("unfollow_user", "following"), _FOLLOW),
    **dict.fromkeys(("search_users", "performers_search"), _SEARCH),
    **dict.fromkeys((
        "vault_lists", "vault_media", "vault_media_by_id", "vault_media_lookup_hash", "vault_media_processing",
        "add_media_to_vault_list", "remove_media_from_vault_list", "create_vault_list", "delete_vault_list",
        "rename_vault_list", "sort_vault_lists", "set_vault_lists_custom_order", "hide_vault_media",
        "chat_media"), _VAULT),
    "search_chat": _UNCAPTURED,
    **dict.fromkeys((
        "add_social_button", "add_users_link", "archive_post", "block_stream_viewer", "bookmarks_all",
        "campaign_claimers", "campaigns_chart", "campaigns_stats", "cancel_scheduled", "close_all_sessions",
        "comment_on_post", "countries", "create_guest", "create_label", "create_post", "create_story",
        "create_tracking_link", "delete_post", "delete_social_button", "delete_story", "delete_tracking_link",
        "delete_users_link", "edit_post", "engagement_messages", "fans_activity", "get_chat", "get_post",
        "get_user", "highlight", "iter_online_subscribers", "labels", "like_post", "list_posts", "list_users",
        "mass_message_history", "messages_chart", "my_profile_stats", "my_settings", "my_start_date",
        "my_stats_overview", "my_stats_top_posts", "my_stories_archive", "notification_settings", "notifications",
        "notifications_count", "notifications_read", "patch_notification_settings", "patch_security_settings",
        "patch_story_settings", "pin_post", "post_comments", "post_stats", "post_story", "post_story_from_url",
        "post_users", "posts_chart", "posts_top", "publish_schedule", "put_security_settings", "qr_views",
        "recent_expired_subscribers", "release_form_mentions", "release_forms", "reset_stream_key",
        "save_queued_post", "schedule_stream", "schedules", "schedules_later_chat", "schedules_later_post",
        "search_posts", "sessions", "set_reply_on_subscribe", "settings_story", "share_campaign_stats",
        "social_buttons", "social_media_providers", "sort_labels", "stats_top", "stories_chart", "stories_feed",
        "stories_top", "story_viewers", "streaks", "streaks_top", "stream_blocked_users", "stream_viewers",
        "streams_chart", "streams_feed", "streams_top", "subscribers", "subscribers_chart", "subscribers_latest",
        "subscribers_top", "subscription_counts_all", "tagged_friend_users", "today_activity",
        "toggle_release_form", "tracking_links", "tracking_links_shared_with_me", "tracking_links_sorted",
        "unblock_stream_viewer", "unlike_post", "unpin_post", "unshare_campaign_stats", "update_profile",
        "user_highlights", "user_photos", "user_posts", "user_stories", "user_streams", "user_videos",
        "users_links"), _UNCAPTURED),
}

UNSUPPORTED: dict[str, str] = {
    **dict.fromkeys(("create_list", "rename_list", "delete_list"), _NO_LISTS),
    "follow_user": _NO_FOLLOW,
}


def _marked(name: str, reason: str, marker):
    def stub(self, *_a: Any, **_k: Any) -> Any: ...
    stub.__name__ = stub.__qualname__ = name
    return marker(reason)(stub)


for _table, _marker in ((UNBUILT, platform_blocked), (UNSUPPORTED, platform_unsupported)):
    for _name, _reason in _table.items():
        if hasattr(PrivacyShimClient, _name):
            raise RuntimeError(f"{_name} is marked twice or defined on PrivacyShimClient")
        setattr(PrivacyShimClient, _name, _marked(_name, _reason, _marker))
