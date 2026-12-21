from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

import fanvue_ids
import relay_shim
import sends_inflight
from fanvue_client import FanvueBlocked, FanvueRefused, FanvueUnavailable, FanvueUnsupported, media_status

LIVE_CHECK_WHY = "Fan-facing Fanvue write: refuses until a PLATFORM_LIVE_CHECK grant names the Fan"


class FanvueMediaNotReady(FanvueUnavailable):
    pass


def refusal(reason: str) -> FanvueRefused:
    for cls in (FanvueUnsupported, FanvueBlocked):
        if reason.startswith(cls.prefix):
            return cls(reason.removeprefix(cls.prefix))
    raise ValueError(f"not a Fanvue refusal reason: {reason!r}")


class DmMixin:
    SEND_REFUSALS = {"tagged_users": "platform_lacks:tagged_users",
                     "locked_text": "platform_lacks:locked_text",
                     "reply_to_message_id": "platform_lacks:reply_to_message_id",
                     "is_forward": "platform_lacks:forward_message",
                     "giphy_id": "platform_lacks:gif_lookup",
                     "accept_consent": "platform_lacks:accept_consent"}
    PART_DROPS = frozenset(FanvueUnsupported.prefix + r for r in (
        "send_media_message", "gif_lookup", "message_price", "multiple_previews", "preview_without_price",
        "preview_not_in_media", "no_locked_media", "media_id", "media_alias"))
    TEXT_MAX = 5000
    PRICE_MIN_CENTS = 300

    @classmethod
    def send_refusal(cls, asked: Mapping[str, Any]) -> str | None:
        if refused := next((r for f, r in cls.SEND_REFUSALS.items() if asked.get(f)), None):
            return refused
        media = asked.get("media_files")
        least = 0 if media else 1
        if "text" in asked and not least <= len(relay_shim.plain_text(asked["text"] or "")) <= cls.TEXT_MAX:
            return FanvueUnsupported("text_length").reason
        return cls.paid_refusal(media, asked.get("price"), asked.get("previews"))

    @classmethod
    def paid_refusal(cls, media_files: Any, price: Any, previews: Any) -> str | None:
        cents, media, shown = _price_cents(price), _media_ids(media_files), _media_ids(previews)
        if media is None or shown is None:
            return FanvueUnsupported("media_id").reason
        if cents is None or cents and (cents < cls.PRICE_MIN_CENTS or not media):
            return FanvueUnsupported("message_price").reason
        if shown and not cents:
            return FanvueUnsupported("preview_without_price").reason
        if len(shown) > 1:
            return FanvueUnsupported("multiple_previews").reason
        if shown and shown[0] not in media:
            return FanvueUnsupported("preview_not_in_media").reason
        if cents and not set(media) - set(shown):
            return FanvueUnsupported("no_locked_media").reason
        return None

    @classmethod
    def alias_refusal(cls, account_id: str, asked: Mapping[str, Any]) -> str | None:
        try:
            for m in _media_ids(asked.get("media_files")) or ():
                fanvue_ids.to_uuid(account_id, "media", m)
        except fanvue_ids.UnknownAlias:
            return FanvueUnsupported("media_alias").reason
        return None

    @classmethod
    def dm_method(cls, asked: Mapping[str, Any]) -> str:
        carries = asked.get("media_files") or asked.get("previews") or _price_cents(asked.get("price")) != 0
        return "send_media_message" if carries else "send_message"

    @relay_shim.platform_live_check(LIVE_CHECK_WHY, fan="chat_id")
    def send_media_message(self, chat_id: str | int, text: str = "", *, price: Any = 0, media_files: Any = None,
                           previews: Any = None) -> dict:
        asked = {"text": text, "price": price, "media_files": media_files, "previews": previews}
        if refused := self.send_refusal(asked) or self.alias_refusal(self._account_id, asked):
            raise refusal(refused)
        media, shown, cents = _media_ids(media_files), _media_ids(previews), _price_cents(price)
        items = [self._ready_media(m) for m in media]
        body: dict[str, Any] = {"text": text} if text else {}
        body["mediaUuids"] = [uuid for uuid, _item in items]
        if cents:
            body["price"] = cents
        if shown:
            body["mediaPreviewUuid"] = items[media.index(shown[0])][0]
        return self._post_message(chat_id, body, text, cents=cents, media=[item for _uuid, item in items],
                                  previews=shown)

    def _ready_media(self, media_id: int) -> tuple[str, dict]:
        from fanvue_shim import _OF_MEDIA_TYPE, _VAULT_VARIANTS
        uuid = fanvue_ids.to_uuid(self._account_id, "media", media_id)
        m = self._get("/v1/media/{uuid}", {"variants": _VAULT_VARIANTS}, uuid=uuid)
        if m.get("status") != "ready":
            raise FanvueMediaNotReady("GET", "/v1/media/{uuid}", 200, f"media_{media_status(m.get('status'))}")
        if m.get("mediaType") not in _OF_MEDIA_TYPE:
            raise FanvueUnsupported("media_type", f"Fanvue media type {m.get('mediaType')!r} cannot ride a DM")
        return uuid, self._vault_item(m)

    def _post_message(self, chat_id: str | int, body: dict, text: str, *, cents: int = 0,
                      media: list[dict] | None = None, previews: list[int] | None = None) -> dict:
        import send_tripwire
        from fanvue_shim import _iso
        send_tripwire.check("fanvue.send_message")
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        path = "/v1/chats/{user_uuid}/message"
        started = time.time_ns() // 1_000_000
        state, alias = sends_inflight.begin(self._account_id, chat_id), None
        try:
            sent = self._request("POST", path, path_params={"user_uuid": fan}, json=body, delivery=True)
            uuid = sent.get("messageUuid") if isinstance(sent, dict) else None
            if not isinstance(uuid, str) or not uuid:
                raise FanvueUnavailable("POST", path, 201, "no_message_uuid")
            try:
                sent_at = fanvue_ids.iso_ms(sent["sentAt"]) if isinstance(sent.get("sentAt"), str) else started
            except (TypeError, ValueError):
                sent_at = started
            alias = fanvue_ids.to_alias(self._account_id, "message", uuid, sent_at_ms=sent_at)
        finally:
            sends_inflight.post_finished(self._account_id, chat_id, state, alias)
        return {"id": alias, "text": text, "fromUser": {"id": self._account_id},
                "createdAt": _iso(fanvue_ids.sent_ms(alias)), "isFree": not cents, "price": cents / 100,
                "isOpened": not cents, "isTip": False, "isFromQueue": False, "media": media or [],
                "mediaCount": len(media or ()), "previews": previews or []}


def _price_cents(price: Any) -> int | None:
    try:
        scaled = float(price or 0) * 100
    except (TypeError, ValueError):
        return None
    if not math.isfinite(scaled) or scaled < 0:
        return None
    cents = round(scaled)
    return None if abs(scaled - cents) > 1e-6 or scaled and not cents else cents


def _media_ids(items: Any) -> list[int] | None:
    if items and not isinstance(items, (list, tuple)):
        return None
    ids = [relay_shim.vault_id(m) for m in items or ()]
    return None if None in ids else ids
