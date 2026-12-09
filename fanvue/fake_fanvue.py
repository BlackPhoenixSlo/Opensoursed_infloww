from __future__ import annotations

import base64
import hashlib
import json as jsonlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit
from uuid import uuid4

from fake_fanvue_account import AccountFakeMixin
from fake_fanvue_automated import AutomatedFakeMixin
from fake_fanvue_chats import FakeChatsMixin
from fake_fanvue_earnings import EarningsFakeMixin
from fake_fanvue_vault import FakeVaultMixin
from fanvue_client import API_VERSION, SCOPES, StaticGrant
from fake_fanvue_notes import NICKNAME_MAX, NotesFakeMixin
from fake_fanvue_promos import PromosFakeMixin
from fake_fanvue_subscribers import SubscribersFakeMixin
from fanvue_shim import FanvueShimClient
from fake_fanvue_base import PAGE_MAX, _Response, iso, q_size
from fake_fanvue_lists import SMART_LISTS, ListsMixin, mass_lists

NOTIFICATION_PAGE_MAX = 100
MESSAGE_MEDIA_MAX = 20
_MEDIA_LIST_PARAMS = {"cursor", "size", "mediaType", "folderName", "usage", "name", "startDate", "endDate",
                      "purchasedBy", "status", "variants"}
_MEDIA_ONE_PARAMS = {"purchasedBy", "variants"}
_MEDIA_STATUS = {"created", "processing", "ready", "error"}
_MEDIA_TYPES = {"image", "video", "audio", "document"}
_VARIANT_TYPES = {"blurred", "main", "thumbnail", "thumbnail_gallery"}
_BATCH_SHARED = ("uuid", "text", "sentAt", "sender", "recipient", "gif", "type", "sentByUserId", "appUuid",
                 "isRead")
_THREAD_DAY = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
_TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1xeXBk"
    "eFxlZ2P/2wBDARESEhgVGC8aGi9jQjhCY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAARCAAMABAD"
    "ASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAwT/xAAZEAACAwEAAAAAAAAAAAAAAAAAAgMEUWH/xAAUAQEAAAAAAAAAAAAAAAAAAAAD/8QA"
    "FxEAAwEAAAAAAAAAAAAAAAAAAAEDBP/aAAwDAQACEQMRAD8ARK3B0rcLUjXB0jXAb1Y2a7P/2Q==")
_SUMMARY_BUCKET = {"subscription": "subs", "renewal": "renewals", "message": "messages", "post": "posts", "tip": "tips",
                   "referral": "referrals"}
_REVERSALS = ("refund", "chargeback")
_RETENTION_FIELDS = (
    "paidActiveFansCount", "prevPaidActiveFansCount", "paidChurnedFansCount", "paidRetainedFansCount",
    "paidNewFansCount", "paidReactivatedFansCount", "paidFanChurnRate", "paidFanNrr", "paidReactivationRate",
    "revenueCurrent", "revenuePrevious", "revenueRetained", "revenueLost", "revenueNewFans", "revenueReactivatedFans",
    "ltvSimple", "ltvWeighted", "totalUniqueFans", "freeActiveFansCount", "freeRetainedFansCount", "freeNewFansCount",
    "freeReactivatedFansCount", "freeChurnedFansCount", "freeFanChurnRate", "freeToPaidConversionCount",
    "totalActiveFansCount", "weeklyPostCount", "weeklyPostingDays", "weeklySubscriberOnlyPosts", "weeklyFreePosts",
    "weeklyPpvPosts", "weeklyAvgMediaPerPost", "weeklyPctPostsWithMedia", "weeklyAvgLikesPerPost",
    "weeklyAvgCommentsPerPost", "weeklySingleMessagesSent", "weeklyBroadcastMessagesSent", "weeklyUniqueFansMessaged",
    "weeklyAvgResponseTimeHours", "weeklyPctRespondedWithin1h", "weeklyPctRespondedWithin4h",
    "weeklyPctRespondedWithin12h", "weeklyFansRespondedCount", "weeklyFanResponseRate")
_VARIANT_SIZES = {"main": (1080, 1350), "thumbnail": (300, 300), "thumbnail_gallery": (480, 480), "blurred": (300, 300)}


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _uuid(group: int, n: int) -> str:
    return f"00000000-0000-4000-8000-{group:04x}{n:08x}"


def _many(value: Any) -> list[str]:
    return [] if value is None else str(value).split(",")


def _sent_as_repeated_keys(query: dict[str, Any]) -> bool:
    return any(isinstance(v, (list, tuple)) for v in query.values())


def _bad_media_query(q: dict[str, Any], allowed: set[str]) -> bool:
    return (bool(set(q) - allowed) or not set(_many(q.get("variants"))) <= _VARIANT_TYPES
            or not set(_many(q.get("status"))) <= _MEDIA_STATUS or q.get("mediaType") not in (None, *_MEDIA_TYPES))


def _jpeg(label: str) -> bytes:
    tag = label.encode()
    return _TINY_JPEG[:2] + b"\xff\xfe" + (len(tag) + 2).to_bytes(2, "big") + tag + _TINY_JPEG[2:]


def _variants(media: dict, q: dict[str, Any]) -> dict:
    asked = set(_many(q.get("variants")))
    return {**media, "variants": [v for v in media["variants"] if v["variantType"] in asked]}


@dataclass
class _Creator:
    uuid: str
    handle: str
    display_name: str
    email: str
    roles: tuple[str, ...] = ("creator",)
    fans: dict[str, dict] = field(default_factory=dict)
    messages: dict[str, list[dict]] = field(default_factory=dict)
    media: dict[str, list[dict]] = field(default_factory=dict)
    posts: list[dict] = field(default_factory=list)
    promotions: list[dict] = field(default_factory=list)
    masses: list[dict] = field(default_factory=list)
    notifications: list[dict] = field(default_factory=list)
    vault: list[dict] = field(default_factory=list)
    folders: dict[str, dict] = field(default_factory=dict)
    custom_lists: dict[str, dict] = field(default_factory=dict)
    smart_lists: dict[str, list[str]] = field(default_factory=lambda: {slug: [] for slug in SMART_LISTS})
    dynamic_lists: dict[str, dict] = field(default_factory=dict)
    top_spenders: list[dict] = field(default_factory=list)
    earnings: list[dict] = field(default_factory=list)
    subscriber_days: list[dict] = field(default_factory=list)
    subscriptions: dict[str, dict] = field(default_factory=dict)
    retention: list[dict] = field(default_factory=list)
    spending: list[dict] = field(default_factory=list)
    tracking_links: list[dict] = field(default_factory=list)
    link_users: dict[str, list[str]] = field(default_factory=dict)
    summary: dict | None = None
    subscription_price: int | None = None
    muted: set[str] = field(default_factory=set)
    marked_unread: set[str] = field(default_factory=set)
    mass_keys: dict[str, tuple[dict, dict]] = field(default_factory=dict)


class _Transport:
    def __init__(self, fake: FakeFanvue) -> None:
        self._fake = fake

    def request(self, method: str, url: str, *, json: Any = None, params: Any = None, data: Any = None,
                headers: Any = None, **_kw: Any) -> _Response:
        raw = data if isinstance(data, bytes) else None
        if raw is not None:
            json, data = jsonlib.loads(raw), None
        return self._fake.handle(method.upper(), url, json=json, params=params, data=data, headers=headers, raw=raw)


class _Cdn:
    def __init__(self, fake: FakeFanvue) -> None:
        self._fake = fake
        self.headers: dict[str, str] = {}

    def get(self, url: str, *, headers: Any = None, **_kw: Any) -> _Response:
        sent = {**self.headers, **dict(headers or {})}
        self._fake.cdn_requests.append({"url": url, "headers": sent})
        if (failed := self._fake.take_fail(urlsplit(url).path, any_path=False)) is not None:
            return failed
        body = self._fake.cdn_files.get(url)
        if body is None:
            return _Response(404, raw=b"")
        return _Response(200, raw=body, headers={"Content-Type": "image/jpeg", "Content-Length": str(len(body))})

    def put(self, url: str, **kw: Any) -> _Response:
        return self._fake._signed_put(url, **kw)

class FakeFanvue(FakeChatsMixin, ListsMixin, NotesFakeMixin, PromosFakeMixin, SubscribersFakeMixin, FakeVaultMixin,
                 AccountFakeMixin, EarningsFakeMixin, AutomatedFakeMixin):
    client_id = "fake-client"
    client_secret = "fake-client-secret"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self.unmodelled: list[str] = []
        self.cdn_requests: list[dict[str, Any]] = []
        self.cdn_files: dict[str, bytes] = {}
        self.creators: dict[str, _Creator] = {}
        self._access: dict[str, str] = {}
        self._refresh: dict[str, tuple[str, bool]] = {}
        self._codes: dict[str, tuple[str, str, str, dict[str, Any]]] = {}
        self._fails: list[tuple[str | None, _Response | Exception, bool]] = []
        self.mass_recipients: dict[str, list[str]] = {}
        self.cdn = _Cdn(self)
        self.uploads: dict[str, dict] = {}
        self._ripening: dict[str, int] = {}

    def transport(self) -> _Transport:
        return _Transport(self)

    def client(self, account_id: str) -> FanvueShimClient:
        return FanvueShimClient(account_id, transport=self.transport(), http=self.cdn,
                                grant_store=StaticGrant(self._issue(account_id)["access_token"], self.client_id))

    def add_creator(self, uuid: str, handle: str, display_name: str, email: str,
                    roles: tuple[str, ...] = ("creator",)) -> _Creator:
        self.creators[uuid] = c = _Creator(uuid, handle, display_name, email, roles)
        return c

    def add_fan(self, creator: str, uuid: str, handle: str, display_name: str, nickname: str | None = None) -> None:
        c = self.creators[creator]
        c.fans[uuid] = {"uuid": uuid, "handle": handle, "displayName": display_name, "nickname": nickname,
                        "isTopSpender": False, "avatarUrl": None, "registeredAt": "2026-01-02T03:04:05.000Z"}
        c.messages.setdefault(uuid, [])
        c.media.setdefault(uuid, [])

    def add_message(self, creator: str, fan: str, uuid: str, sent_at: datetime, *, from_creator: bool,
                    text: str, type: str = "SINGLE_RECIPIENT", extra: dict | None = None) -> None:
        self._append(creator, fan, uuid, sent_at, from_creator=from_creator, text=text, type=type, extra=extra)
        if from_creator:
            self._read_all(self.creators[creator], fan)

    def _append(self, creator: str, fan: str, uuid: str, sent_at: datetime, *, from_creator: bool,
                text: str, type: str = "SINGLE_RECIPIENT", extra: dict | None = None) -> None:
        c = self.creators[creator]
        sender, recipient = (c.uuid, fan) if from_creator else (fan, c.uuid)
        c.messages[fan].append({"uuid": uuid, "text": text, "sentAt": iso(sent_at), "type": type,
                                "sender": sender, "recipient": recipient, "isRead": from_creator,
                                "extra": dict(extra or {})})

    def buy(self, creator: str, fan: str, message_uuid: str, at: datetime) -> None:
        c = self.creators[creator]
        for m in c.messages[fan]:
            if m["uuid"] == message_uuid:
                m["extra"]["purchasedAt"] = iso(at)
        for item in c.media[fan]:
            if item["messageUuid"] == message_uuid:
                item["purchasedAt"] = iso(at)

    def add_chat_media(self, creator: str, fan: str, uuid: str, message_uuid: str, owner: str, sent_at: datetime,
                       *, media_type: str = "image", price_cents: int | None = None,
                       purchased: bool = False) -> str:
        url = f"https://media.fanvue.com/fake/{len(self.cdn_files) + 1}.jpg"
        self.cdn_files[url] = _jpeg(f"fake-media-{len(self.cdn_files) + 1}")
        self.creators[creator].media[fan].append({
            "uuid": uuid, "messageUuid": message_uuid, "mediaType": media_type, "created_at": iso(sent_at),
            "sentAt": iso(sent_at), "ownerUuid": owner, "name": None,
            "variants": [{"variantType": v, "displayPosition": 0, "url": url, "width": 640, "height": 480,
                          "lengthMs": None} for v in ("main", "thumbnail", "thumbnail_gallery")],
            "purchasedAt": iso(sent_at + timedelta(minutes=5)) if purchased else None,
            "pricing": {"USD": {"price": price_cents}} if price_cents else None,
            "amountPaid": {"USD": {"price": price_cents}} if purchased and price_cents else None})
        return url

    def add_post(self, creator: str, uuid: str, created_at: datetime, *, text: str,
                 publish_at: datetime | None = None, published_at: datetime | None = None,
                 price_cents: int | None = None, media: int = 0, pinned: bool = False) -> None:
        self.creators[creator].posts.append({
            "uuid": uuid, "createdAt": iso(created_at), "text": text, "price": price_cents,
            "mediaPreviewUuid": None, "audience": "subscribers", "publishAt": iso(publish_at) if publish_at else None,
            "publishedAt": iso(published_at) if published_at else None, "expiresAt": None,
            "mediaUuids": [_uuid(0x6, len(self.creators[creator].posts) * 10 + i) for i in range(media)],
            "isPinned": pinned, "likesCount": 0, "commentsCount": 0,
            "tips": {"count": 0, "totalGross": 0, "totalNet": 0}, "collections": [], "poll": None})

    def add_mass(self, creator: str, uuid: str, created_at: datetime, *, text: str, status: str = "SENT",
                 scheduled_at: datetime | None = None, price_cents: int | None = None, media: int = 0,
                 included: dict[str, list[str]] | None = None, excluded: dict[str, list[str]] | None = None) -> None:
        sent = status != "SCHEDULED"
        self.creators[creator].masses.append({
            "uuid": uuid, "text": text, "status": status, "price": price_cents, "createdAt": iso(created_at),
            "publishedAt": iso(created_at + timedelta(seconds=1)) if sent else None,
            "scheduledAt": iso(scheduled_at) if scheduled_at else None, "recipientCount": 1 if sent else 0,
            "viewCount": 0, "purchaseCount": 0, "totalRevenue": 0,
            "mediaUuids": [_uuid(0x6, 500 + len(self.creators[creator].masses) * 10 + i) for i in range(media)],
            "includedLists": mass_lists({"smartListIds": ["subscribers"]} if included is None else included),
            "excludedLists": mass_lists(excluded or {})})

    def add_notification(self, creator: str, uuid: str, at: datetime, event_type: int, *,
                         originator: str | None = None, data: dict | None = None, is_read: bool = True) -> None:
        c = self.creators[creator]
        who = None
        if originator is not None:
            fan = c.fans[originator]
            who = {"uuid": fan["uuid"], "handle": fan["handle"], "displayName": fan["displayName"],
                   "avatarUrl": fan["avatarUrl"], "isCreator": False}
        payload = dict(data or {})
        if who is not None:
            payload |= {"originator": {k: who[k] for k in ("displayName", "handle", "isCreator", "uuid")},
                        "originatorHandle": who["handle"]}
        c.notifications.append({"uuid": uuid, "createdAt": iso(at), "eventType": event_type, "isRead": is_read,
                                "data": payload, "originator": who, "receiverUuid": c.uuid})

    def add_vault_folder(self, creator: str, name: str, created_at: datetime) -> None:
        self.creators[creator].folders[name] = {"name": name, "createdAt": iso(created_at), "media": []}

    def add_vault_media(self, creator: str, uuid: str, created_at: datetime, *, media_type: str = "image",
                        status: str = "ready", length_ms: int | None = None, folders: tuple[str, ...] = (),
                        name: str | None = None) -> None:
        c = self.creators[creator]
        variants = []
        for kind, (w, h) in _VARIANT_SIZES.items():
            url = f"https://media.fanvue.com/fake/vault/{uuid[-8:]}/{kind}.jpg"
            self.cdn_files[url] = _jpeg(f"fake-vault-{uuid[-8:]}-{kind}")
            variants.append({"uuid": _uuid(0x2, len(self.cdn_files)), "variantType": kind, "displayPosition": 0,
                             "url": url, "width": w, "height": h, "lengthMs": length_ms if kind == "main" else None})
        c.vault.append({"uuid": uuid, "status": status, "createdAt": iso(created_at), "caption": None,
                        "description": None, "name": name or f"upload-{uuid[-4:]}.jpg", "mediaType": media_type,
                        "recommendedPrice": None, "variants": variants})
        for name in folders:
            c.folders[name]["media"].append(uuid)

    def add_custom_list(self, creator: str, uuid: str, name: str, created_at: datetime,
                        members: tuple[str, ...] = ()) -> None:
        self.creators[creator].custom_lists[uuid] = {"uuid": uuid, "name": name, "createdAt": iso(created_at),
                                                     "updatedAt": iso(created_at), "members": list(members)}

    def add_dynamic_list(self, creator: str, uuid: str, name: str, members: tuple[str, ...] = ()) -> None:
        self.creators[creator].dynamic_lists[uuid] = {"uuid": uuid, "name": name, "members": list(members),
                                                      "unavailable": False}

    def add_top_spender(self, creator: str, uuid: str, handle: str, display_name: str, gross: int, net: int,
                        messages: int = 0, nickname: str | None = None) -> None:
        self.creators[creator].top_spenders.append({
            "gross": gross, "net": net, "messages": messages,
            "user": {"uuid": uuid, "handle": handle, "displayName": display_name, "nickname": nickname,
                     "isTopSpender": True, "avatarUrl": None, "registeredAt": "2026-01-02T03:04:05.000Z"}})

    def add_earning(self, creator: str, at: datetime, source: str, gross: int, net: int,
                    fan: str | None = None, total: int | None = None) -> None:
        c = self.creators[creator]
        user = None
        if fan is not None:
            f = c.fans[fan]
            user = {k: f[k] for k in ("uuid", "handle", "displayName", "nickname", "isTopSpender")}
        c.earnings.append({"date": iso(at), "gross": gross, "net": net, "total": net if total is None else total,
                           "currency": "USD", "source": source, "transactionOrderId": f"order-{len(c.earnings) + 1}",
                           "transactionOrderStatus": "availableForPayout", "user": user})

    def add_subscriber_day(self, creator: str, day: datetime, new: int, cancelled: int) -> None:
        days = self.creators[creator].subscriber_days
        total = (days[-1]["total"] if days else 10) + new - cancelled
        days.append({"date": iso(day), "total": total, "newSubscribersCount": new,
                     "cancelledSubscribersCount": cancelled})

    def add_retention_week(self, creator: str, week: datetime, **values: float) -> None:
        self.creators[creator].retention.append({k: 0 for k in _RETENTION_FIELDS} | {"periodStart": iso(week)} | values)

    def add_spending(self, creator: str, at: datetime, source: str, gross: int, net: int, total: int, fan: str,
                     post: str | None = None, message: str | None = None) -> None:
        c = self.creators[creator]
        f = c.fans[fan]
        c.spending.append({"date": iso(at), "gross": gross, "net": net, "total": total, "currency": "USD",
                           "source": source, "messageUuid": message, "postUuid": post,
                           "user": {k: f[k] for k in ("uuid", "handle", "displayName", "nickname", "isTopSpender")}})

    def add_tracking_link(self, creator: str, uuid: str, name: str, link_url: str, created: datetime, clicks: int,
                          gross: int, net: int, users: tuple[str, ...] = ()) -> None:
        c = self.creators[creator]
        c.tracking_links.append({
            "uuid": uuid, "name": name, "linkUrl": link_url, "externalSocialPlatform": "instagram",
            "createdAt": iso(created), "clicks": clicks,
            "engagement": {"acquiredSubscribers": len(users), "acquiredFollowers": 0, "totalSubscribers": len(users),
                           "totalFollowers": 0},
            "earnings": {"totalGross": gross, "totalNet": net, "firstPaymentGross": gross, "renewalGross": 0,
                         "otherSpendGross": 0}})
        c.link_users[uuid] = list(users)

    def expire(self, creator: str) -> None:
        self._access = {t: c for t, c in self._access.items() if c != creator}

    def revoke(self, creator: str) -> None:
        self._access = {t: c for t, c in self._access.items() if c != creator}
        self._refresh = {t: (c, True if c == creator else used) for t, (c, used) in self._refresh.items()}

    def fail(self, status: int | Exception, body: Any = None, *, path: str | None = None,
             headers: dict[str, str] | None = None, times: int = 1, after: bool = False) -> None:
        answer = status if isinstance(status, Exception) else _Response(status, body, headers=headers)
        self._fails += [(path, answer, after)] * times

    def take_fail(self, path: str, *, any_path: bool = True, after: bool = False) -> _Response | None:
        failed = next((f for f in self._fails if f[2] is after and (f[0] == path or (any_path and f[0] is None))),
                      None)
        if failed is None:
            return None
        self._fails.remove(failed)
        if isinstance(failed[1], Exception):
            raise failed[1]
        return failed[1]

    def consent(self, creator: str, code_challenge: str, redirect_uri: str,
                granted: dict[str, Any] | None = None) -> str:
        code = secrets.token_urlsafe(16)
        self._codes[code] = (creator, code_challenge, redirect_uri, dict(granted or {}))
        return code

    def effect(self, call: tuple[str, str, Any, Any]) -> str:
        method, path, _body, query = call
        if path == "/oauth2/token":
            return "auth"
        if method == "GET":
            marks = (query or {}).get("markAsRead", "true" if re.fullmatch(r"/v1/chats/[0-9a-f-]{36}/messages", path) else "")
            return "write" if str(marks).lower() == "true" else "read"
        if (method, path) in (("POST", "/v1/chats/messages/batch"), ("POST", "/v1/insights/fans/profiles")):
            return "read"
        return "write"

    def handle(self, method: str, url: str, *, json: Any, params: Any, data: Any, headers: Any,
               raw: bytes | None = None) -> _Response:
        parts = urlsplit(url)
        query = {**dict(parse_qsl(parts.query)), **{k: v for k, v in dict(params or {}).items() if v is not None}}
        headers = dict(headers or {})
        self.calls.append((method, parts.path, json if data is None else dict(data), query))
        self.requests.append({"method": method, "host": parts.hostname, "path": parts.path, "headers": headers,
                              "query": query, "body": raw})
        if parts.hostname == "auth.fanvue.com" and (method, parts.path) == ("POST", "/oauth2/token"):
            return self._token(dict(data or {}), headers.get("Authorization", ""))
        if parts.hostname != "api.fanvue.com":
            return self._unmodelled(method, parts.path)
        if headers.get("X-Fanvue-API-Version") != API_VERSION:
            return _Response(400, {"error": "missing_api_version"})
        if _sent_as_repeated_keys(query):
            return _Response(400, {"error": "invalid_query"})
        creator = self.creators.get(self._access.get(headers.get("Authorization", "").removeprefix("Bearer "), ""))
        if creator is None:
            return _Response(401, {"error": "unauthorized"})
        if (failed := self.take_fail(parts.path)) is not None:
            return failed
        if parts.path.startswith("/v1/creators/"):
            return self._creator_route(creator, method, parts.path, json, query)
        if (method, parts.path) == ("POST", "/v1/chats/messages/batch"):
            return self._batch(creator, json if isinstance(json, dict) else {})
        if method == "POST" and (m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/message", parts.path)):
            return self._send(creator, m[1], json if isinstance(json, dict) else {}, parts.path)
        if (method, parts.path) == ("POST", "/v1/chats/mass-messages"):
            return self._mass(creator, json if isinstance(json, dict) else {}, headers.get("Idempotency-Key"),
                              parts.path)
        if method == "POST" and (m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/typing", parts.path)):
            return self._typing(creator, m[1], json, parts.path)
        if method in ("GET", "PUT") and (m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/notes", parts.path)):
            return self._notes(creator, m[1], method, json)
        if method == "PATCH" and (m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})", parts.path)):
            return self._update_chat(creator, m[1], json, parts.path)
        if method == "DELETE" and (m := re.fullmatch(r"/v1/chats/mass-messages/([0-9a-f-]{36})", parts.path)):
            return self._delete_mass(creator, m[1])
        if method == "DELETE" and (m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/messages/([0-9a-f-]{36})",
                                                       parts.path)):
            return self._delete_message(creator, m[1], m[2])
        if method != "GET" and parts.path.startswith("/v1/chats/lists/custom"):
            return self._list_write(creator, method, parts.path, json if isinstance(json, dict) else {})
        if method != "GET":
            return self._unmodelled(method, parts.path)
        if parts.path == "/v1/users/me":
            return _Response(200, self._me(creator))
        if parts.path == "/v1/chats":
            return self._chats(creator, query)
        if parts.path == "/v1/chats/unread":
            return self._unread_counts(creator)
        if m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})", parts.path):
            return self._chat(creator, m[1])
        if parts.path == "/v1/chats/mass-messages":
            return self._cursor_page(creator.masses, q_size(query), query, key=lambda r: r["createdAt"])
        if parts.path == "/v1/posts":
            return self._posts_page(creator, query)
        if parts.path == "/v1/notifications":
            return self._notifications(creator, query)
        if parts.path == "/v1/media":
            return self._vault_media(creator, query)
        if m := re.fullmatch(r"/v1/media/([0-9a-f-]{36})", parts.path):
            self._ripen(creator, m[1])
            if _bad_media_query(query, _MEDIA_ONE_PARAMS):
                return _Response(400, {"error": "invalid_query"})
            hit = next((v for v in creator.vault if v["uuid"] == m[1]), None)
            return _Response(404, {"error": "not_found"}) if hit is None else _Response(200, _variants(hit, query))
        if parts.path == "/v1/vault/folders":
            rows = sorted(({"name": f["name"], "createdAt": f["createdAt"]} for f in creator.folders.values()),
                          key=lambda f: f["createdAt"])
            return self._offset_page(rows, q_size(query), query)
        if m := re.fullmatch(r"/v1/vault/folders/([^/]+)", parts.path):
            folder = creator.folders.get(unquote(m[1]))
            if folder is None:
                return _Response(404, {"error": "not_found"})
            return _Response(200, {"name": folder["name"], "createdAt": folder["createdAt"],
                                   "mediaCount": len(folder["media"])})
        if parts.path.startswith("/v1/chats/lists") and (
                listed := self._list_read(creator, parts.path, query)) is not None:
            return listed
        if parts.path == "/v1/insights/earnings":
            return self._earnings(creator, query)
        if parts.path == "/v1/insights/earnings/summary":
            return self._summary(creator, query)
        if parts.path == "/v1/subscribers":
            return self._subscribers(creator, query)
        if parts.path == "/v1/insights/subscribers":
            return self._offset_page(self._dated(creator.subscriber_days, query), q_size(query), query)
        if parts.path == "/v1/insights/fan-retention-summary":
            weeks = sorted(creator.retention, key=lambda r: r["periodStart"], reverse=True)
            return _Response(200, {"snapshots": weeks[:int(query.get("periods") or 6)]})
        if parts.path == "/v1/insights/spending":
            rows = sorted(self._dated(creator.spending, query), key=lambda r: r["date"], reverse=True)
            return self._offset_page(rows, q_size(query), query)
        if parts.path == "/v1/tracking-links":
            rows = sorted(creator.tracking_links, key=lambda r: r["createdAt"], reverse=True)
            return self._offset_page(rows, int(query.get("limit") or 20), query)
        if (m := re.fullmatch(r"/v1/tracking-links/([0-9a-f-]{36})/users", parts.path)) and m[1] in creator.link_users:
            users = [{**creator.fans[u], "status": "subscriber"} for u in creator.link_users[m[1]]]
            return self._offset_page(users, int(query.get("limit") or 20), query)
        if parts.path == "/v1/insights/top-spenders":
            rows = sorted(creator.top_spenders, key=lambda r: (r["gross"], r["user"]["uuid"]), reverse=True)
            return self._offset_page(rows, q_size(query), query, total=len(rows))
        if m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/messages", parts.path):
            return self._messages(creator, m[1], query)
        if m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/media", parts.path):
            return self._media(creator, m[1], query)
        if m := re.fullmatch(r"/v1/chats/([0-9a-f-]{36})/messages/([0-9a-f-]{36})/media", parts.path):
            return self._message_media(creator, m[1], m[2], query)
        return self._unmodelled(method, parts.path)

    def _unmodelled(self, method: str, path: str) -> _Response:
        self.unmodelled.append(f"{method} {path}")
        raise RuntimeError(f"FakeFanvue does not model {method} {path}")

    def _issue(self, creator: str) -> dict[str, Any]:
        access, refresh = f"fake-at-{secrets.token_hex(8)}", f"fake-rt-{secrets.token_hex(8)}"
        self._access[access] = creator
        self._refresh[refresh] = (creator, False)
        return {"access_token": access, "refresh_token": refresh, "expires_in": 3600, "token_type": "Bearer",
                "scope": " ".join(SCOPES)}

    def _token(self, form: dict[str, str], authorization: str) -> _Response:
        basic = "Basic " + base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        if authorization != basic or "client_secret" in form:
            return _Response(401, {"error": "invalid_client"})
        grant = form.get("grant_type")
        if grant == "authorization_code":
            creator, challenge, redirect_uri, granted = self._codes.pop(form.get("code", ""), (None, None, None, {}))
            verifier = form.get("code_verifier", "").encode()
            expect = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).decode().rstrip("=")
            if creator is None or expect != challenge or form.get("redirect_uri") != redirect_uri:
                return _Response(400, {"error": "invalid_grant"})
            issued = {**self._issue(creator), **granted}
            return _Response(200, {k: v for k, v in issued.items() if v is not None})
        if grant == "refresh_token":
            creator, used = self._refresh.get(form.get("refresh_token", ""), (None, True))
            if creator is None or used:
                return _Response(400, {"error": "invalid_grant"})
            self._refresh[form["refresh_token"]] = (creator, True)
            return _Response(200, self._issue(creator))
        return _Response(400, {"error": "unsupported_grant_type"})

    @staticmethod
    def _me(c: _Creator) -> dict[str, Any]:
        return {"uuid": c.uuid, "email": c.email, "handle": c.handle, "bio": f"{c.display_name} bio",
                "displayName": c.display_name, "isCreator": "creator" in c.roles, "isAiCreator": False, "roles": list(c.roles),
                "isDiscoverable": True, "isInCuratedSection": False, "createdAt": "2025-05-01T00:00:00.000Z",
                "updatedAt": None, "avatarUrl": None, "bannerUrl": None, "likesCount": 0,
                "fanCounts": {"followersCount": 4, "subscribersCount": 3},
                "contentCounts": {"imageCount": 0, "videoCount": 0, "audioCount": 0, "postCount": 0,
                                  "payToViewPostCount": 0}}

    def _row(self, c: _Creator, m: dict) -> dict[str, Any]:
        handle = c.handle if m["sender"] == c.uuid else c.fans[m["sender"]]["handle"]
        to = c.handle if m["recipient"] == c.uuid else c.fans[m["recipient"]]["handle"]
        return {"uuid": m["uuid"], "text": m["text"], "gif": None, "sentAt": m["sentAt"],
                "sender": {"uuid": m["sender"], "handle": handle}, "recipient": {"uuid": m["recipient"], "handle": to},
                "type": m["type"], "status": "SENT", "isRead": m["isRead"], "isSubscribed": True,
                "isFollowing": True, "followForFreeEnabled": False, "repliedMessage": None, "sentByUserId": None,
                "appUuid": None, **m.get("extra", {})}

    def _batch_row(self, c: _Creator, m: dict) -> dict[str, Any]:
        thread = self._row(c, m)
        return {**{k: thread[k] for k in _BATCH_SHARED}, "mediaPreviewUuid": None, "pricing": None,
                "purchasedAt": None, "tipSource": None, **self._attached(c, m), **m.get("extra", {})}

    @staticmethod
    def _attached(c: _Creator, m: dict) -> dict[str, Any]:
        fan = m["recipient"] if m["sender"] == c.uuid else m["sender"]
        items = [i for i in c.media.get(fan, ()) if i["messageUuid"] == m["uuid"]]
        return {"hasMedia": bool(items), "mediaType": items[0]["mediaType"] if items else None,
                "mediaUuids": [i["uuid"] for i in items]}

    def chat_read(self, creator: str, fan: str) -> bool:
        c = self.creators[creator]
        return fan not in c.marked_unread and not any(m["sender"] == fan and not m["isRead"] for m in c.messages[fan])

    def unread_count(self, creator: str, fan: str) -> int:
        return sum(m["sender"] == fan and not m["isRead"] for m in self.creators[creator].messages[fan])

    def _read_all(self, c: _Creator, fan: str) -> None:
        c.marked_unread.discard(fan)
        for m in c.messages[fan]:
            if m["sender"] == fan:
                m["isRead"] = True

    def _update_chat(self, c: _Creator, fan: str, body: Any, path: str) -> _Response:
        if not isinstance(body, dict) or not body or set(body) - {"isRead", "isMuted", "nickname"}:
            return self._unmodelled("PATCH", path)
        if not all(isinstance(body.get(k, False), bool) for k in ("isRead", "isMuted")):
            return _Response(400, {"error": "validation_failed"})
        if not isinstance(nick := body.get("nickname", ""), str) or len(nick) > NICKNAME_MAX:
            return _Response(400, {"error": "validation_failed"})
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        if "nickname" in body:
            c.fans[fan]["nickname"] = nick or None
        if "isMuted" in body:
            (c.muted.add if body["isMuted"] else c.muted.discard)(fan)
        if body.get("isRead"):
            self._read_all(c, fan)
        elif "isRead" in body:
            c.marked_unread.add(fan)
        return _Response(204)

    def _send(self, c: _Creator, fan: str, body: dict[str, Any], path: str) -> _Response:
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        if set(body) - {"text", "mediaUuids", "mediaPreviewUuid", "price"}:
            return self._unmodelled("POST", path)
        media, preview, price = (body.get(k) for k in ("mediaUuids", "mediaPreviewUuid", "price"))
        text = body.get("text")
        if text is None and media:
            text = ""
        elif not isinstance(text, str) or not 1 <= len(text) <= 5000:
            return _Response(400, {"error": "invalid_text"})
        vault = {v["uuid"]: v for v in c.vault}
        if media is not None and (not isinstance(media, list) or not 1 <= len(media) <= 2000
                                  or any(vault.get(u, {}).get("status") != "ready" for u in media)):
            return _Response(400, {"error": "invalid_media"})
        if price is not None and (not isinstance(price, int) or price < 300 or not media):
            return _Response(400, {"error": "invalid_price"})
        if preview is not None and (price is None or preview not in media):
            return _Response(400, {"error": "invalid_preview"})
        uuid, now = str(uuid4()), datetime.now(timezone.utc)
        self.add_message(c.uuid, fan, uuid, now, from_creator=True, text=text,
                         extra={k: v for k, v in (("pricing", price and {"USD": {"price": price}}),
                                                  ("mediaPreviewUuid", preview)) if v})
        for u in media or ():
            self.add_chat_media(c.uuid, fan, u, uuid, c.uuid, now, media_type=vault[u]["mediaType"],
                                price_cents=None if u == preview else price)
        return _Response(201, {"messageUuid": uuid})

    def _delete_message(self, c: _Creator, fan: str, uuid: str) -> _Response:
        hit = next((m for m in c.messages.get(fan, []) if m["uuid"] == uuid), None)
        if hit is None:
            return _Response(404, {"error": "not_found"})
        bought = hit.get("extra", {}).get("purchasedAt") or any(
            i["messageUuid"] == uuid and i["purchasedAt"] for i in c.media.get(fan, ()))
        if hit["sender"] != c.uuid or hit["type"] == "BROADCAST" or bought:
            return _Response(400, {"error": "message_cannot_be_deleted"})
        c.messages[fan].remove(hit)
        return _Response(204, None)

    def _typing(self, c: _Creator, fan: str, body: Any, path: str) -> _Response:
        if not isinstance(body, dict) or set(body) - {"isTyping"} or not isinstance(body.get("isTyping", True), bool):
            return self._unmodelled("POST", path)
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        return _Response(202, {"success": True})

    def _messages(self, c: _Creator, fan: str, q: dict[str, Any]) -> _Response:
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        limit = int(q.get("limit", 20))
        if not 1 <= limit <= PAGE_MAX:
            return _Response(400, {"error": "invalid_limit"})
        sent_before, received_before = q.get("sentBefore"), q.get("receivedBefore")
        rows = []
        for m in c.messages[fan]:
            at, mine = _parse(m["sentAt"]), m["sender"] == c.uuid
            if sent_before is None and received_before is None:
                rows.append(m)
            elif mine and sent_before is not None and at < _parse(sent_before):
                rows.append(m)
            elif not mine and received_before is not None and at < _parse(received_before):
                rows.append(m)
        rows.sort(key=lambda m: (m["sentAt"], m["uuid"]), reverse=True)
        page, more = rows[:limit], len(rows) > limit
        if str(q.get("markAsRead", "true")).lower() == "true":
            self._read_all(c, fan)
        date_filter = None
        if more:
            oldest = page[-1]["sentAt"]
            sent = [m["sentAt"] for m in page if m["sender"] == c.uuid]
            got = [m["sentAt"] for m in page if m["sender"] != c.uuid]
            date_filter = {"sentBefore": min(sent, default=oldest), "receivedBefore": min(got, default=oldest)}
        return _Response(200, {"data": [self._row(c, m) for m in page], "dateFilter": date_filter})

    def _batch(self, c: _Creator, body: dict[str, Any]) -> _Response:
        chats, limit, since = body.get("chatUuids"), body.get("limit", 20), body.get("sinceMessageUuid")
        if not isinstance(chats, list) or not 1 <= len(chats) <= PAGE_MAX or not isinstance(limit, int) \
                or not 1 <= limit <= PAGE_MAX:
            return _Response(400, {"error": "invalid_body"})
        floor = None
        if since is not None:
            anchor = next((m for ms in c.messages.values() for m in ms if m["uuid"] == since), None)
            if anchor is None:
                return _Response(400, {"error": "invalid_since"})
            floor = (anchor["sentAt"], anchor["uuid"])
        by_chat: dict[str, Any] = {}
        for fan in chats:
            if fan not in c.fans:
                by_chat[fan] = {"error": "not_found"}
                continue
            rows = sorted((m for m in c.messages[fan] if m["type"] not in ("BROADCAST", "GHOST_PROMOTION")
                           and (floor is None or (m["sentAt"], m["uuid"]) > floor)),
                          key=lambda m: (m["sentAt"], m["uuid"]), reverse=True)
            page = rows[:limit]
            by_chat[fan] = {"messages": [self._batch_row(c, m) for m in page], "hasMore": len(rows) > limit,
                            "oldestMessageUuid": page[-1]["uuid"] if page else None}
        return _Response(200, {"byChat": by_chat})

    @staticmethod
    def _cursor_page(rows: list[dict], size: int | None, q: dict[str, Any], *, key, total: bool = False) -> _Response:
        if size is None:
            return _Response(400, {"error": "invalid_size"})
        ordered = sorted(rows, key=lambda r: (key(r), r["uuid"]), reverse=True)
        start = int(q.get("cursor") or 0)
        more = start + size < len(ordered)
        body: dict[str, Any] = {"data": ordered[start:start + size], "nextCursor": str(start + size) if more else None}
        if total:
            body["total"] = len(ordered)
        return _Response(200, body)

    @staticmethod
    def _offset_page(rows: list[dict], size: int | None, q: dict[str, Any], **extra: Any) -> _Response:
        if size is None:
            return _Response(400, {"error": "invalid_size"})
        start = int(q.get("cursor") or 0)
        more = start + size < len(rows)
        return _Response(200, {"data": rows[start:start + size], "nextCursor": str(start + size) if more else None,
                               **extra})

    def _summary(self, c: _Creator, q: dict[str, Any]) -> _Response:
        if c.summary is not None:
            return _Response(200, c.summary)
        buckets = {k: {"gross": 0, "net": 0} for k in ("subs", "messages", "posts", "tips", "referrals", "renewals",
                                                       "other")}
        days: dict[str, dict] = {}
        for r in self._dated(c.earnings, q):
            if r["source"] in _REVERSALS:
                continue
            day = r["date"][:10] + "T00:00:00.000Z"
            for into in (buckets[_SUMMARY_BUCKET.get(r["source"], "other")],
                         days.setdefault(day, {"periodStart": day, "gross": 0, "net": 0})):
                into["gross"] += r["gross"]
                into["net"] += r["net"]
        kept = [r for r in c.earnings if r["source"] not in _REVERSALS]
        return _Response(200, {
            "totals": {"allTime": {"gross": sum(r["gross"] for r in kept), "net": sum(r["net"] for r in kept)},
                       "thisMonth": {"gross": 0, "net": 0, "previousMonthGross": 0, "previousMonthNet": 0,
                                     "grossChangePercentage": 0, "netChangePercentage": 0}},
            "breakdownBySource": buckets,
            "earningsByType": {k: buckets[k] for k in ("renewals", "messages", "tips", "subs")},
            "overTime": [days[k] for k in sorted(days)],
            "averageByDayOfWeek": {str(d): 0 for d in range(1, 8)},
            "averageByHourOfDay": {str(h): 0 for h in range(24)},
            "period": {"startDate": q.get("startDate"), "endDate": q.get("endDate"),
                       "granularity": q.get("granularity") or "day", "timezone": q.get("timezone") or "UTC"}})

    @staticmethod
    def _dated(rows: list[dict], q: dict[str, Any]) -> list[dict]:
        start, end = q.get("startDate"), q.get("endDate")
        return [r for r in rows if (start is None or _parse(r["date"]) >= _parse(start))
                and (end is None or _parse(r["date"]) < _parse(end))]

    def _vault_media(self, c: _Creator, q: dict[str, Any]) -> _Response:
        if _bad_media_query(q, _MEDIA_LIST_PARAMS):
            return _Response(400, {"error": "invalid_query"})
        statuses = _many(q.get("status"))
        folder = q.get("folderName")
        inside = set(c.folders[folder]["media"]) if folder in c.folders else set() if folder else None
        rows = sorted((v for v in c.vault if (not statuses or v["status"] in statuses)
                       and q.get("mediaType") in (None, v["mediaType"]) and (inside is None or v["uuid"] in inside)),
                      key=lambda v: (v["createdAt"], v["uuid"]), reverse=True)
        return self._offset_page([_variants(v, q) for v in rows], q_size(q), q)

    def _notifications(self, c: _Creator, q: dict[str, Any]) -> _Response:
        limit = int(q.get("limit", 20))
        if not 1 <= limit <= NOTIFICATION_PAGE_MAX:
            return _Response(400, {"error": "invalid_limit"})
        rows = [n for n in c.notifications if "eventType" not in q or str(q["eventType"]) == str(n["eventType"])]
        return self._cursor_page(rows, limit, q, key=lambda r: r["createdAt"])

    def _media(self, c: _Creator, fan: str, q: dict[str, Any]) -> _Response:
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        limit = int(q.get("limit", 20))
        if not 1 <= limit <= PAGE_MAX:
            return _Response(400, {"error": "invalid_limit"})
        rows = sorted((r for r in c.media[fan] if q.get("mediaType") in (None, r["mediaType"])),
                      key=lambda r: (r["sentAt"] or "", r["uuid"]), reverse=True)
        start = int(q.get("cursor") or 0)
        more = start + limit < len(rows)
        return _Response(200, {"data": rows[start:start + limit], "nextCursor": str(start + limit) if more else None})

    @staticmethod
    def _message_media(c: _Creator, fan: str, message: str, q: dict[str, Any]) -> _Response:
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        asked = _many(q.get("mediaUuids"))
        if not 1 <= len(asked) <= MESSAGE_MEDIA_MAX:
            return _Response(400, {"error": "invalid_media_uuids"})
        items = {i["uuid"]: i for i in c.media[fan] if i["messageUuid"] == message}
        results = {u: {k: v for k, v in _variants(items[u], q).items() if k in ("uuid", "status", "mediaType", "variants")}
                   if u in items else None for u in asked}
        errors = [{"mediaUuid": u, "code": "NOT_IN_MESSAGE", "message": "Media not in message"}
                  for u in asked if u not in items]
        return _Response(200, {"results": results, "errors": errors})

    @classmethod
    def seeded(cls) -> FakeFanvue:
        fake = cls()
        a, b = _uuid(0xA, 1), _uuid(0xB, 1)
        fake.add_creator(a, "nova_rae", "Nova Rae", "nova.rae@example.invalid").subscription_price = 999
        fake.add_creator(b, "lumen_sky", "Lumen Sky", "lumen.sky@example.invalid")
        fan1, fan2, fan3 = _uuid(0xF, 1), _uuid(0xF, 2), _uuid(0xF, 3)
        fake.add_fan(a, fan1, "orchid_fan", "Orchid Wanderer")
        fake.add_fan(a, fan2, "quartz_fan", "Quartz Pilot", nickname="QP")
        fake.add_fan(b, fan3, "cedar_fan", "Cedar Echo")
        ties = {13: 14, 53: 54}
        for i in range(64):
            at = _THREAD_DAY + timedelta(minutes=ties.get(i, i))
            if i % 7 == 0:
                fake._append(a, fan1, _uuid(0xE, i), at, from_creator=True, text=f"broadcast {i}",
                                 type="BROADCAST")
            else:
                fake._append(a, fan1, _uuid(0xE, i), at, from_creator=i % 3 == 0, text=f"message {i}")
        day2 = _THREAD_DAY + timedelta(hours=3)
        fake._append(a, fan2, _uuid(0xD, 1), day2, from_creator=False, text="hey there")
        fake._append(a, fan2, _uuid(0xD, 2), day2 + timedelta(minutes=1), from_creator=True, text="hi QP",
                         type="TIP")
        fake._append(b, fan3, _uuid(0xD, 3), day2, from_creator=False, text="other agency fan")
        tie = _THREAD_DAY + timedelta(hours=1)
        for i in range(13):
            fake._append(b, fan3, _uuid(0x7, i), tie, from_creator=i % 2 == 0, text=f"tie {i}")
        for i in (1, 2, 3):
            fake._append(b, fan3, _uuid(0x7, 100 + i), tie - timedelta(minutes=i), from_creator=False,
                             text=f"before tie {i}")
        fake.add_chat_media(a, fan1, _uuid(0xC, 1), _uuid(0xE, 60), a, _THREAD_DAY + timedelta(minutes=60),
                            price_cents=1500, purchased=True)
        fake.add_chat_media(a, fan1, _uuid(0xC, 2), _uuid(0xE, 60), a, _THREAD_DAY + timedelta(minutes=60),
                            price_cents=1500, purchased=True)
        fake.add_chat_media(a, fan1, _uuid(0xC, 3), _uuid(0xE, 61), fan1, _THREAD_DAY + timedelta(minutes=61))
        far = datetime(2099, 3, 10, 17, 0, tzinfo=timezone.utc)
        fake.add_post(a, _uuid(0x9, 1), _THREAD_DAY - timedelta(days=1), text="published post",
                      published_at=_THREAD_DAY - timedelta(days=1), media=1, pinned=True)
        fake.add_post(a, _uuid(0x9, 2), _THREAD_DAY, text="scheduled post", publish_at=far, price_cents=1000, media=2)
        fake.add_post(a, _uuid(0x9, 3), _THREAD_DAY - timedelta(days=30), text="missed post",
                      publish_at=_THREAD_DAY - timedelta(days=19))
        fake.add_post(a, _uuid(0x9, 4), _THREAD_DAY, text="published scheduled post",
                      publish_at=_THREAD_DAY + timedelta(days=1), published_at=_THREAD_DAY + timedelta(days=1))
        fake.add_post(a, _uuid(0x9, 5), _THREAD_DAY + timedelta(hours=2), text="draft post")
        fake.add_mass(a, _uuid(0x8, 1), _THREAD_DAY + timedelta(hours=1), text="sent mass")
        fake.add_mass(a, _uuid(0x8, 2), _THREAD_DAY + timedelta(hours=2), text="scheduled mass", status="SCHEDULED",
                      scheduled_at=far + timedelta(days=2) - timedelta(hours=8), price_cents=500, media=1)
        fake.add_mass(a, _uuid(0x8, 3), _THREAD_DAY + timedelta(hours=3), text="month edge mass", status="SCHEDULED",
                      scheduled_at=datetime(2099, 3, 31, 23, 30, tzinfo=timezone.utc),
                      included={"customListUuids": [_uuid(0x5, 1)], "dynamicSmartListUuids": [_uuid(0x5, 2)]},
                      excluded={"customListUuids": [_uuid(0x5, 3)]})
        sold = {2: datetime(2026, 11, 5, 18, tzinfo=timezone.utc), 4: datetime(2026, 10, 28, 14, tzinfo=timezone.utc),
                11: datetime(2026, 11, 2, 12, tzinfo=timezone.utc)}
        events = ((6, fan1, {"post_uuid": _uuid(0x9, 1), "text": "love it"}), (7, fan1, {"post_uuid": _uuid(0x9, 1)}),
                  (9, fan2, {"price": 2000, "purchase_type": "message"}), (10, fan2, {}), (11, fan1, {"price": 300}), (12, fan2, {}), (14, None, {}),
                  (19, None, {}), (26, None, {}), (27, None, {"post_uuid": _uuid(0x9, 1)}), (28, None, {}),
                  (11, fan2, {"price": 500}))
        for n, (code, who, data) in enumerate(events):
            fake.add_notification(a, _uuid(0x4, n), sold.get(n, _THREAD_DAY + timedelta(hours=5) - timedelta(minutes=n)),
                                  code, originator=who, data=data, is_read=n not in (0, 4, 6, 11))
        for n, name in enumerate(("Beach day", "Outfits", "Empty shoot")):
            fake.add_vault_folder(a, name, _THREAD_DAY - timedelta(days=10 - n))
        fake.add_vault_media(a, _uuid(0x3, 1), _THREAD_DAY - timedelta(days=1), folders=("Beach day",))
        fake.add_vault_media(a, _uuid(0x3, 2), _THREAD_DAY - timedelta(days=2), folders=("Beach day",))
        fake.add_vault_media(a, _uuid(0x3, 3), _THREAD_DAY - timedelta(days=3), media_type="video", length_ms=33400,
                             folders=("Outfits",))
        fake.add_vault_media(a, _uuid(0x3, 4), _THREAD_DAY, status="processing", folders=("Beach day",))
        fake.add_vault_media(a, _uuid(0x3, 5), _THREAD_DAY - timedelta(hours=12), media_type="document",
                             folders=("Beach day",))
        fake.add_custom_list(a, _uuid(0x5, 1), "VIP whales", _THREAD_DAY - timedelta(days=5), (fan1, fan2))
        fake.add_custom_list(a, _uuid(0x5, 3), "Do not message", _THREAD_DAY - timedelta(days=4), (fan2,))
        fake.add_dynamic_list(a, _uuid(0x5, 2), "Big spenders", (fan1,))
        fake.creators[a].smart_lists |= {"subscribers": [fan1, fan2], "non_renewing": [fan2]}
        fake.subscribe(a, fan1, _THREAD_DAY - timedelta(days=60), _THREAD_DAY - timedelta(days=30))
        fake.renew(a, fan1, _THREAD_DAY, _THREAD_DAY + timedelta(days=30))
        fake.subscribe(a, fan2, _THREAD_DAY + timedelta(days=8), _THREAD_DAY + timedelta(days=38), auto_renew=False,
                       status="cancelled")
        fake.add_top_spender(a, fan1, "orchid_fan", "Orchid Wanderer", 4999, 3999, messages=12)
        fake.add_top_spender(a, fan2, "quartz_fan", "Quartz Pilot", 2500, 2000, messages=3, nickname="QP")
        for i in range(1, 11):
            fake.add_top_spender(a, _uuid(0x10, i), f"spender_{i}", f"Spender {i}", 1100 - 50 * i, 880 - 40 * i)
        for at, source, gross, net, who in (
                ((10, 28, 14), "tip", 300, 240, fan1), ((11, 2, 10), "subscription", 999, 799, fan1),
                ((11, 2, 12), "tip", 500, 400, fan2), ((11, 3, 9), "message", 1500, 1200, fan1),
                ((11, 3, 15), "renewal", 999, 799, fan2), ((11, 4, 8), "post", 1000, 800, fan1),
                ((11, 4, 20), "referral", 250, 250, None), ((11, 5, 18), "message", 2000, 1600, fan2)):
            fake.add_earning(a, datetime(2026, *at, tzinfo=timezone.utc), source, gross, net, who)
        for day, (new, cancelled) in enumerate(((1, 0), (0, 1), (2, 0), (1, 0)), start=2):
            fake.add_subscriber_day(a, datetime(2026, 11, day, tzinfo=timezone.utc), new, cancelled)
        fake.add_retention_week(a, datetime(2026, 11, 9, tzinfo=timezone.utc), paidActiveFansCount=11,
                                revenueCurrent=9000, ltvSimple=4000)
        fake.add_retention_week(a, datetime(2026, 11, 23, tzinfo=timezone.utc), paidActiveFansCount=14,
                                paidFanChurnRate=0.125, revenueCurrent=12345, revenuePrevious=9800,
                                revenueRetained=8050, revenueLost=1750, revenueNewFans=3000,
                                revenueReactivatedFans=1295, ltvSimple=4567, ltvWeighted=5001)
        fake.add_retention_week(a, datetime(2026, 11, 16, tzinfo=timezone.utc), paidActiveFansCount=12,
                                revenueCurrent=9800, ltvSimple=4400)
        fake.add_spending(a, datetime(2026, 11, 5, 11, tzinfo=timezone.utc), "refund", -1500, -1200, -1650, fan1,
                          message=_uuid(0xE, 60))
        fake.add_spending(a, datetime(2026, 11, 6, 9, tzinfo=timezone.utc), "chargeback", -999, -799, -1099, fan2,
                          post=_uuid(0x9, 1))
        fake.add_spending(a, datetime(2026, 10, 20, tzinfo=timezone.utc), "refund", -300, -240, -330, fan1)
        fake.add_tracking_link(a, _uuid(0x1, 1), "Instagram bio", "fv-1001", datetime(2026, 10, 26, 12, tzinfo=timezone.utc),
                               1284, 61450, 49160, users=(fan1, fan2))
        fake.add_tracking_link(a, _uuid(0x1, 2), "TikTok bio", "fv-1002", datetime(2026, 10, 6, 12, tzinfo=timezone.utc),
                               563, 0, 0)
        return fake
