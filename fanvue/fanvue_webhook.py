from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime
from hmac import compare_digest
from typing import Any

TOLERANCE_S = 300
PROBE = "fanvue.webhook.verification"
PROBE_SNIFF_MAX = 512
MACS_MAX = 4
EVENT_ID_MAX = 128
RECEIVED, SENT = "creator.message.received", "creator.message.sent"
MESSAGE_TYPES = frozenset({RECEIVED, SENT})
KNOWN_TYPES = MESSAGE_TYPES | frozenset({
    "creator.payment.succeeded", "creator.payment.pending", "creator.payment.failed",
    "creator.reward.created", "creator.reward.reversed",
    "creator.subscription.activated", "creator.subscription.renewed", "creator.subscription.deactivated",
    "creator.subscription.cancel_at_period_end_changed",
    "creator.experience_subscription.activated", "creator.experience_subscription.deactivated",
    "creator.message.mass_sent", "creator.message.read", "creator.message.read_by_fan",
    "creator.message.deleted", "creator.message.reaction", "creator.chat.marked_unread",
    "creator.follow.created", "creator.post.liked", "creator.post.commented",
    "creator.refund.created", "creator.dispute.flagged", "creator.dispute.created",
    "creator.fan.status_changed", "creator.fan.presence_changed",
})
DELETED, MASS_SENT = "creator.message.deleted", "creator.message.mass_sent"
READ, MARKED_UNREAD = "creator.message.read", "creator.chat.marked_unread"
MONEY_TYPES = frozenset(t for t in KNOWN_TYPES if t.split(".")[1] in {"payment", "refund", "dispute", "reward"})
BY_ID_TYPES = frozenset({"creator.payment.succeeded", "creator.refund.created", "creator.dispute.created"})
WAKE_TYPES = MONEY_TYPES - {"creator.dispute.flagged"}
LEGACY_TYPES = frozenset({
    "follow.new", "purchase.new", "tip.new", "subscription.new", "subscription.renewed", "subscription.cancelled",
    "subscription.expired", "message.received", "message.read", "message.reaction", "post.like", "post.comment",
})

_T = re.compile(r"[0-9]{1,12}")
_MAC = re.compile(r"[0-9a-fA-F]{64}")


@dataclass(frozen=True)
class Delivery:
    event_id: str
    type: str
    creator: str
    data: dict


@dataclass(frozen=True)
class Msg:
    uuid: str
    fan: str
    created_at: str
    inbound: bool
    text: str
    price_cents: int
    has_media: bool
    name: str | None
    username: str | None
    avatar: str | None


def parse_signature(header: str | None) -> tuple[str, list[str]] | None:
    if not header:
        return None
    t: str | None = None
    macs: list[str] = []
    key = None
    for field in header.split(","):
        k, eq, v = field.strip().partition("=")
        if not eq:
            k, v = key, k
        if k == "t":
            if t is not None or not eq:
                return None
            t = v
        elif k == "v0":
            macs.append(v)
        key = k
    if t is None or not _T.fullmatch(t) or not macs or len(macs) > MACS_MAX:
        return None
    if not all(_MAC.fullmatch(m) for m in macs):
        return None
    return t, [m.lower() for m in macs]


def verify(raw: bytes, header: str | None, secrets: list[str], now: float) -> bool:
    parsed = parse_signature(header)
    if parsed is None or not secrets:
        return False
    t, macs = parsed
    if abs(now - int(t)) > TOLERANCE_S:
        return False
    signed = f"{t}.".encode() + raw
    ok = False
    for secret in secrets:
        expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        for mac in macs:
            ok |= compare_digest(expected, mac)
    return ok


def _loads(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


def is_probe(raw: bytes) -> bool:
    if len(raw) > PROBE_SNIFF_MAX:
        return False
    body = _loads(raw)
    return isinstance(body, dict) and body.get("type") == PROBE


def envelope(raw: bytes) -> Delivery | str:
    body = _loads(raw)
    if not isinstance(body, dict):
        return "malformed"
    kind = body.get("type")
    if kind is None and "eventId" in body:
        return "legacy"
    if not isinstance(kind, str):
        return "unknown_type"
    if kind in LEGACY_TYPES:
        return "legacy"
    if kind not in KNOWN_TYPES:
        return "unknown_type"
    event_id = body.get("id")
    if not isinstance(event_id, str) or not 0 < len(event_id) <= EVENT_ID_MAX:
        return "bad_id"
    data = body.get("data")
    creator = data.get("creator") if isinstance(data, dict) else None
    uuid = creator.get("uuid") if isinstance(creator, dict) else None
    if not isinstance(uuid, str) or not uuid:
        return "malformed"
    return Delivery(event_id, kind, uuid.strip().lower(), data)


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _aware(v: Any) -> str | None:
    text = _str(v)
    try:
        return text if text and datetime.fromisoformat(text.replace("Z", "+00:00")).tzinfo is not None else None
    except ValueError:
        return None


def _fan(data: dict) -> str | None:
    fan = data.get("fan")
    return _str(fan.get("uuid")) if isinstance(fan, dict) else None


def message(d: Delivery) -> Msg | None:
    data = d.data
    fan = data.get("fan")
    uuid, created, fan_uuid = _str(data.get("uuid")), _aware(data.get("created_at")), _fan(data)
    if d.type not in MESSAGE_TYPES or not (uuid and created and fan_uuid):
        return None
    price = data.get("price")
    return Msg(uuid=uuid, fan=fan_uuid, created_at=created, inbound=d.type == RECEIVED,
               text=data.get("text") if isinstance(data.get("text"), str) else "",
               price_cents=price if isinstance(price, int) and not isinstance(price, bool) and price > 0 else 0,
               has_media=bool(data.get("media_uuids")) or bool(data.get("gif")),
               name=_str(fan.get("display_name")), username=_str(fan.get("handle")),
               avatar=_str(fan.get("avatar_url")))


def rest_row(account_id: str, fan: int, alias: int, m: Msg) -> dict:
    cents = m.price_cents
    return {"id": alias, "text": m.text, "fromUser": {"id": fan, "username": m.username} if m.inbound else {"id": account_id},
            "createdAt": m.created_at, "isFree": not cents, "price": cents / 100 if cents else 0,
            "isOpened": not cents, "isTip": False, "isFromQueue": False, "media": [], "mediaCount": 0, "previews": []}


def deleted(d: Delivery) -> tuple[str, str, str | None] | None:
    uuid, fan = _str(d.data.get("uuid")), _fan(d.data)
    return (uuid, fan, _aware(d.data.get("deleted_at"))) if d.type == DELETED and uuid and fan else None


def read_state(d: Delivery) -> tuple[str, int, str] | None:
    count = d.data.get("unread_messages_count")
    fan = _fan(d.data)
    at = _aware(d.data.get("read_at" if d.type == READ else "marked_at"))
    if d.type not in (READ, MARKED_UNREAD) or not fan or not at:
        return None
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    # Fanvue reports 0 on a marked-unread chat; the poll counts `isRead: false` as 1, so the badge must agree.
    return fan, count if d.type == READ else max(count, 1), at


def wake_ids(d: Delivery) -> tuple[str, ...]:
    if d.type not in BY_ID_TYPES:
        return ()
    data = d.data
    payment = data.get("payment")
    ids = (None if d.type == "creator.dispute.created" else data.get("id"), data.get("payment_id"),
           data.get("source_payment_id"), payment.get("id") if isinstance(payment, dict) else None)
    return tuple(dict.fromkeys(i for i in map(_str, ids) if i))
