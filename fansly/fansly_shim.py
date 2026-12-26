from __future__ import annotations

import contextlib
import queue
import time
import json as _json
import os as _os
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping, Set as AbstractSet
import logging
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Any, TypedDict

import requests

from fansly_client import MEDIA_BASE, FanslyAPIError, FanslyClient
from fansly_vault import VaultMixin
import relay_shim

log = logging.getLogger("of-relay.fansly.shim")


def _guard_outbound(text):
    # Same floor every OFClient send passes: an automation on a Fansly account can't dodge the sensitive-word guard
    try:
        guard = relay_shim.outbound_guard()
    except ImportError:
        return text
    return relay_shim.plain_text(guard(text))

# Peak memory = this x Fansly's server-chosen partSize (20 MiB) regardless of file size; separate from OnlyFans' env var (5 MiB parts)
_UPLOAD_PART_CONCURRENCY = int(_os.environ.get("FANSLY_UPLOAD_PART_CONCURRENCY") or 4)
_UPLOAD_HASH_CHUNK = 1024 * 1024


class FanslyUnsupported(FanslyAPIError):
    status_code = 501

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class FanslyInputRefused(FanslyAPIError):
    status_code = 400


class FanslyBroadcastPreparationFailed(FanslyAPIError, relay_shim.BroadcastPreparationFailed):
    pass


class FanslyPriceRefused(FanslyAPIError):
    reason = "platform_lacks:message_price"


class FanslyBlocked(FanslyAPIError):
    status_code = 501


platform_unsupported = relay_shim.refusing_marker(
    "platform_unsupported", lambda name, why: FanslyUnsupported(f"{name}: {why}"), log.info, "fansly", "is a no-op")
platform_blocked = relay_shim.refusing_marker(
    "platform_blocked", lambda name, why: FanslyBlocked(f"{name}: {why}"), log.warning, "fansly", "is not wired yet")


# 1 USD == 1000 units, anchored on /orders/products wallet names ("$5 Wallet Balance" -> 5000): guessing cents undercharges PPVs 10x
FANSLY_PRICE_UNIT = 1000
_MAX_PURCHASE_UNITS = 10_000_000 * FANSLY_PRICE_UNIT

_UNLOCK_NOTIF_TYPES = {2007, 2008, 32007}
_BANKING_SET = {2007: "accountMediaPrice"}
_UNBANKED_WATCHED = {7001, 15006, 15016, 45012} | (_UNLOCK_NOTIF_TYPES - _BANKING_SET.keys())
_PURCHASE_TTL_S = 60
_PREVIEW_TTL_S = 60
_PREVIEW_MAX = 1000
_DELETED_PAGE_WALK = 3
_PRICE_METADATA_KEYS = ("accountMediaPrice", "price", "amount")


def _fansly_price(usd: Any) -> int:
    return int(round(float(usd or 0) * FANSLY_PRICE_UNIT))



def vault_ids_of(media_files: Any) -> list[str]:
    out: list[str] = []
    for m in list(media_files or []):
        if not m:
            continue
        if isinstance(m, dict):
            mid = m.get("mediaId") or m.get("vault_id") or m.get("id")
            if not mid:
                raise FanslyAPIError(
                    "Fansly attaches VAULT media. This looks like an OF "
                    "fresh-upload claim (processId/host), which Fansly cannot "
                    "consume — run the bytes through upload_media (POST "
                    "/api/of/v2/upload) and attach the vault id it returns."
                )
            out.append(str(mid))
        else:
            out.append(str(m))
    return out


def check_sendable(*, media_files: Any = None, price: Any = 0,
                   previews: Any = None) -> None:
    # Single source for these rules: the relay's schedule route asks it too, so a bad send fails at schedule time, not hours later
    vault_ids = vault_ids_of(media_files)
    price_usd = float(price or 0)
    if price_usd <= 0:
        return
    # Fansly prices the media, not the message: a text-only PPV would go out free
    if not vault_ids:
        raise FanslyPriceRefused(
            "A Fansly PPV price rides on the attached media, so a paid "
            "send needs at least one vault attachment."
        )
    # Every attachment free on a paid send: fan pays nothing, composer reports a sale (reachable via OF's preview counter)
    wanted = {str(v) for v in vault_ids}
    if len(({str(p) for p in (previews or [])} & wanted)) >= len(wanted):
        raise FanslyPriceRefused(
            "Every attachment is marked as a free preview, so a paid send "
            "would deliver all of it for nothing. Leave at least one "
            "attachment locked, or send it free."
        )


# A Fansly GIF is a message whose content is the KLIPY page url (not renderable, 403s on scrape): page<->gif is remembered from /gif-provider and resolved in of_message
_KLIPY_CACHE_PATH = _os.path.join(_os.path.dirname(__file__), ".klipy_urls.json")
_KLIPY_CACHE_MAX = 8000
_KLIPY_API_TIMEOUT_S = 2.0
_KLIPY_PREWARM_CAP = 4
_KLIPY_PREWARM_BUDGET_S = 0.8
_klipy_item2gif: "OrderedDict[str, str]" = OrderedDict()
_klipy_gif2item: dict[str, str] = {}
_klipy_loaded = False
_klipy_lock = threading.Lock()


def _klipy_load() -> None:
    global _klipy_loaded
    if _klipy_loaded:
        return
    _klipy_loaded = True
    try:
        with open(_KLIPY_CACHE_PATH, encoding="utf-8") as fh:
            data = _json.load(fh)
        for item, gif in (data.get("item2gif") or {}).items():
            if item and gif:
                _klipy_item2gif[item] = gif
                _klipy_gif2item[gif] = item
    except (OSError, ValueError):
        pass


def _klipy_save() -> None:
    try:
        tmp = _KLIPY_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            _json.dump({"item2gif": dict(_klipy_item2gif)}, fh)
        _os.replace(tmp, _KLIPY_CACHE_PATH)
    except OSError:
        pass


def _klipy_remember(itemurl: str, gifurl: str) -> None:
    if not itemurl or not gifurl:
        return
    _klipy_load()
    with _klipy_lock:
        if _klipy_item2gif.get(itemurl) == gifurl:
            _klipy_item2gif.move_to_end(itemurl)
            return
        _klipy_item2gif[itemurl] = gifurl
        _klipy_item2gif.move_to_end(itemurl)
        _klipy_gif2item[gifurl] = itemurl
        while len(_klipy_item2gif) > _KLIPY_CACHE_MAX:
            old_item, old_gif = _klipy_item2gif.popitem(last=False)
            _klipy_gif2item.pop(old_gif, None)


def _klipy_render_url(token: str) -> str | None:
    if not token:
        return None
    if "static.klipy.com" in token:
        return token
    if "klipy.com/gifs/" in token:
        _klipy_load()
        return _klipy_item2gif.get(token)
    return None


def _klipy_wire_url(gid: str) -> str:
    if not gid:
        return gid
    if "klipy.com/gifs/" in gid:
        return gid
    if "static.klipy.com" in gid:
        _klipy_load()
        return _klipy_gif2item.get(gid, gid)
    if "/" not in gid and " " not in gid:
        return f"https://klipy.com/gifs/{gid}"
    return gid


_klipy_unresolvable: set[str] = set()


def _klipy_pick_gif(file_obj: Any) -> str | None:
    if isinstance(file_obj, dict):
        for size in ("md", "hd", "sm", "xs", "original"):
            node = file_obj.get(size)
            if isinstance(node, dict):
                for kind in ("gif", "webp"):
                    variant = node.get(kind)
                    url = variant.get("url") if isinstance(variant, dict) else None
                    if url:
                        return url
    found = {"gif": None, "webp": None, "mp4": None}

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            u = o.get("url")
            if isinstance(u, str):
                low = u.lower()
                for ext in found:
                    if low.endswith("." + ext) and not found[ext]:
                        found[ext] = u
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(file_obj)
    return found["gif"] or found["webp"] or found["mp4"]


def _klipy_resolve_via_api(page_url: str) -> str | None:
    if page_url in _klipy_item2gif:
        return _klipy_item2gif[page_url]
    if page_url in _klipy_unresolvable:
        return None
    slug = page_url.rstrip("/").rsplit("/", 1)[-1]
    if not slug:
        return None
    try:
        resp = requests.get(f"https://api.klipy.com/api/v1/gifs/{slug}",
                            timeout=_KLIPY_API_TIMEOUT_S)
        if resp.status_code == 404:
            _klipy_unresolvable.add(page_url)
            return None
        data = (resp.json() or {}).get("data") or {}
    except (requests.RequestException, ValueError):
        return None
    gif = _klipy_pick_gif(data.get("file") or {})
    if not gif:
        _klipy_unresolvable.add(page_url)
        return None
    _klipy_remember(page_url, gif)
    _klipy_save()
    return gif


def _klipy_prewarm(messages: list[dict]) -> None:
    # of_message must never touch the network on the render path: resolve here, bounded and parallel
    pending: list[str] = []
    seen: set[str] = set()
    for m in messages:
        content = m.get("content") or ""
        if "klipy.com/gifs/" not in content:
            continue
        for tok in content.split():
            if ("klipy.com/gifs/" in tok and tok not in seen
                    and tok not in _klipy_unresolvable
                    and _klipy_render_url(tok) is None):
                seen.add(tok)
                pending.append(tok)
    if not pending:
        return
    pending = pending[:_KLIPY_PREWARM_CAP]
    ex = ThreadPoolExecutor(max_workers=len(pending))
    try:
        futures = [ex.submit(_klipy_resolve_via_api, u) for u in pending]
        wait(futures, timeout=_KLIPY_PREWARM_BUDGET_S)
    finally:
        ex.shutdown(wait=False)


def _extract_klipy_gif(content: str) -> tuple[str | None, str]:
    if not content or "klipy.com" not in content:
        return None, content or ""
    render: str | None = None
    kept: list[str] = []
    for tok in content.split():
        url = _klipy_render_url(tok)
        if url is not None:
            if render is None:
                render = url
            continue
        kept.append(tok)
    return render, " ".join(kept)



def _iso(epoch_seconds: Any) -> str | None:
    if epoch_seconds in (None, 0, "0"):
        return None
    try:
        return datetime.fromtimestamp(float(epoch_seconds), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _created_ms(row: dict) -> float:
    v = row.get("createdAt")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _subscriber_id(v: Any) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and v.isascii() and v.isdigit())


def _avatar_url(account: dict) -> str | None:
    return _image_url(account.get("avatar"))


def _image_url(avatar: Any) -> str | None:
    if isinstance(avatar, str):
        return avatar
    if isinstance(avatar, dict):
        locs = avatar.get("locations")
        if isinstance(locs, list) and locs and isinstance(locs[0], dict):
            return locs[0].get("location")
        for variant in avatar.get("variants") or []:
            vlocs = variant.get("locations") if isinstance(variant, dict) else None
            if isinstance(vlocs, list) and vlocs and isinstance(vlocs[0], dict):
                return vlocs[0].get("location")
    return None


def _media_full_url(media: dict) -> str | None:
    locs = media.get("locations")
    if isinstance(locs, list) and locs and isinstance(locs[0], dict):
        if locs[0].get("location"):
            return locs[0]["location"]
    # media["location"] is a bare storage path, never fetchable: only signed locations[]/variant urls count
    for v in media.get("variants") or []:
        vl = v.get("locations") if isinstance(v, dict) else None
        if isinstance(vl, list) and vl and isinstance(vl[0], dict) and vl[0].get("location"):
            return vl[0]["location"]
    return None


def _media_variant_url(media: dict, target_w: int) -> str | None:
    best: tuple[int, str] | None = None
    for v in media.get("variants") or []:
        if not isinstance(v, dict):
            continue
        w = v.get("width") or 0
        vl = v.get("locations")
        url = vl[0].get("location") if isinstance(vl, list) and vl and isinstance(vl[0], dict) else None
        if url and w <= target_w and (best is None or w > best[0]):
            best = (w, url)
    return best[1] if best else None


def of_media(account_media: dict) -> dict:
    media = account_media.get("media") or {}
    full = _media_full_url(media)
    preview = _media_variant_url(media, 640) or full
    thumb = _media_variant_url(media, 320) or preview
    of_type = "photo" if media.get("type") == 1 else "video"

    def _var(u: str | None) -> dict | None:
        return {"url": u} if u else None

    # Id stays a string: snowflakes exceed 2^53 and collapse in JS float64, colliding MediaTile keys
    mid = str(account_media.get("id") or "")
    vault_id = account_media.get("mediaId")
    return {
        "id": mid,
        **({"vaultMediaId": str(vault_id)} if vault_id else {}),
        "type": of_type,
        "url": full,
        "files": {
            "full": _var(full),
            "source": _var(full),
            "preview": _var(preview),
            "squarePreview": _var(preview),
            "thumb": _var(thumb),
        },
        "width": media.get("width"),
        "height": media.get("height"),
        # access=False is a locked PPV with no signed url; the frontend reads canView===false for the lock badge
        "canView": bool(account_media.get("access")),
    }


def _note_overlays(account: dict) -> dict:
    notes = account.get("notes")
    if not isinstance(notes, list):
        return {}
    nickname = ""
    note = ""
    for n in notes:
        if not isinstance(n, dict):
            continue
        if n.get("contentType") == 12002:
            nickname = n.get("note") or ""
        elif n.get("contentType") == 12000:
            note = n.get("note") or ""
    return {"displayName": nickname, "notice": note}


ONLINE_WINDOW_MS = 5 * 60_000


def is_online(account: dict) -> bool:
    seen = account.get("lastSeenAt")
    if not isinstance(seen, int) or isinstance(seen, bool) or seen <= 0:
        return False
    return 0 <= time.time() * 1000 - seen < ONLINE_WINDOW_MS


def of_user(account: dict) -> dict:
    return {
        "id": str(account.get("id") or ""),
        "name": account.get("displayName") or account.get("username") or "",
        "username": account.get("username") or "",
        "avatar": _avatar_url(account),
        "isVerified": bool(account.get("flags", 0) & 16) or None,
        "isOnline": is_online(account) or None,
        **_note_overlays(account),
    }


def of_me(account: dict) -> dict:
    stats = account.get("timelineStats") or {}
    return {
        **of_user(account),
        "header": _image_url(account.get("banner")),
        "about": account.get("about") or "",
        "followersCount": account.get("followCount"),
        "photosCount": stats.get("imageCount"),
        "videosCount": stats.get("videoCount"),
    }


def of_message(msg: dict, *, account_id: str,
               media: list | None = None, price: float = 0.0,
               previews: list | None = None,
               purchased_ids: AbstractSet[str] | None = None) -> dict:
    sender = str(msg.get("senderId") or "")
    tip = msg.get("totalTipAmount") or 0
    attachments = msg.get("attachments") or []
    giphy_render, text = _extract_klipy_gif(msg.get("content") or "")
    out = {
        "id": str(msg.get("id") or ""),
        "text": text,
        "fromUser": {"id": sender},
        "createdAt": _iso(msg.get("createdAt")),
        "isTip": bool(tip),
        "price": price,
        "isFree": not price,
        # Priced = locked until a purchase is evidenced. Never read the grant's `purchased`: it is viewer-relative (true on every grant for us, the owner)
        # Real signal: an _UNLOCK_NOTIF_TYPES notification whose correlationId is the grant id and correlationGroupId the buyer (`purchased_ids`)
        "isOpened": (not price) or _is_purchased(msg, media, purchased_ids),
        "isNew": False,
        "media": media or [],
        "previews": previews or [],
        "mediaCount": len(media) if media else len(attachments),
        # The field is replyToMessageId (what OFMessage declares and the chat reads), a string: snowflakes exceed 2^53
        "replyToMessageId": str(msg["inReplyTo"]) if msg.get("inReplyTo") else None,
    }
    if giphy_render:
        out["giphyId"] = giphy_render
    return out


def of_chat_row(membership: dict, fan: dict | None, last_message: dict | None,
                *, account_id: str) -> dict:
    # Row id is the groupId (thread key get_messages pages on), withUser.id the fan's accountId: they differ from OF on purpose
    unread = int(membership.get("unreadCount") or 0)
    # OF zeroes unread when we reply, Fansly does not: lastMessageId != lastUnreadMessageId means a newer message (ours) exists, so clear; absent pointers keep the unread
    _last_id = str(membership.get("lastMessageId") or "")
    _last_unread_id = str(membership.get("lastUnreadMessageId") or "")
    if unread and _last_id and _last_unread_id and _last_id != _last_unread_id:
        unread = 0
    fan_obj = of_user(fan) if fan else {
        "id": str(membership.get("partnerAccountId") or ""),
        "name": membership.get("partnerUsername") or "",
        "username": membership.get("partnerUsername") or "",
        "avatar": None,
    }
    return {
        "id": str(membership.get("groupId") or ""),
        "withUser": fan_obj,
        "lastMessage": of_message(last_message, account_id=account_id) if last_message and not last_message.get("deletedAt") else None,
        "unreadMessagesCount": unread,
        "hasUnreadMessages": unread > 0,
        "canSendMessage": True,
        "canSendMedia": True,
        "isMutedNotifications": False,
        "isPinned": bool(membership.get("flags", 0) & 4),
    }


def of_chats_page(groups_response: dict, *, account_id: str, limit: int) -> dict:
    data = groups_response.get("data") or []
    agg = groups_response.get("aggregationData") or {}
    accounts_by_id = {str(a.get("id")): a for a in (agg.get("accounts") or [])}
    messages_by_id = {str(m.get("id")): m for m in (agg.get("messages") or [])}

    rows = []
    for membership in data:
        fan = accounts_by_id.get(str(membership.get("partnerAccountId")))
        last = messages_by_id.get(str(membership.get("lastMessageId")))
        rows.append(of_chat_row(membership, fan, last, account_id=account_id))

    return {"list": rows, "hasMore": len(data) >= limit}


def of_broadcast_row(msg: dict) -> dict:
    text = str(msg.get("content") or "")
    return {"id": str(msg["id"]), "text": text, "rawText": text, "date": _iso(msg.get("createdAt")),
            "sentCount": _exact_int(msg["stats"]["delivered"]), "viewedCount": _exact_int(msg["stats"]["read"]),
            "isFree": True, "isTip": False, "isCanceled": False, "canUnsend": False, "unsendSeconds": 0,
            "mediaCount": 0, "media": [], "previews": []}


def of_scheduled_broadcast_row(row: dict) -> dict | None:
    if (_exact_int(row.get("id")) is None or type(row.get("scheduledFor")) not in (int, float)
            or not isinstance(row.get("messageTemplate"), str)):
        return None
    try:
        template = _json.loads(row["messageTemplate"])
    except ValueError:
        return None
    when = _iso(row["scheduledFor"] / 1000.0)
    if not isinstance(template, dict) or when is None:
        return None
    return {"id": str(row["id"]), "text": str(template.get("content") or ""), "scheduledDate": when}


def _broadcast_page(page: Any) -> list[dict]:
    rows = page.get("messages") if isinstance(page, dict) else None
    if not isinstance(rows, list) or not all(
            isinstance(r, dict) and _exact_int(r.get("id")) is not None
            and type(r.get("createdAt")) in (int, float) and isinstance(r.get("stats"), dict)
            and _exact_int(r["stats"].get("delivered")) is not None
            and _exact_int(r["stats"].get("read")) is not None for r in rows):
        raise FanslyAPIError("GET /message/broadcast/stats: malformed page")
    return rows


def _of_epoch(when: str) -> float:
    return datetime.strptime(when, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def _media_indexes(payload: dict) -> tuple[dict, dict]:
    return (
        {str(m.get("id")): m for m in (payload.get("accountMedia") or [])},
        {str(b.get("id")): b for b in (payload.get("accountMediaBundles") or [])},
    )


def _bundle_media_ids(bundle: dict) -> list[str]:
    content = bundle.get("bundleContent")
    if content:
        return [str(x.get("accountMediaId"))
                for x in sorted(content, key=lambda x: x.get("pos") or 0)]
    return [str(x) for x in (bundle.get("accountMediaIds") or [])]


def _price_metadata(row: dict) -> dict:
    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = _json.loads(meta)
        except (ValueError, TypeError):
            return {}
    return meta if isinstance(meta, dict) else {}


def _row_status(row: Any) -> int | None:
    status = row.get("status") if isinstance(row, dict) else None
    return status if type(status) is int else None


def _cancelled_row(row: Any, qid: str) -> bool:
    return _row_status(row) == 3 and row.get("id") == qid


def _exact_int(raw: Any) -> int | None:
    if type(raw) is int:
        return raw
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
        limit = sys.get_int_max_str_digits()
        if not limit or len(raw) <= limit:
            return int(raw)
    return None


def _meta_units(meta: dict, key: str) -> int | None:
    units = _exact_int(meta.get(key))
    return units if units is not None and units >= 0 else None


def _notif_price_usd(row: dict, code: int | None) -> float:
    meta = _price_metadata(row)
    banking_key = _BANKING_SET.get(code)
    keys = (banking_key,) if banking_key is not None else _PRICE_METADATA_KEYS
    # Presence, not truthiness: an explicit price 0 is a free unlock
    for key in keys:
        if key not in meta:
            continue
        units = _meta_units(meta, key)
        return 0.0 if units is None else units / FANSLY_PRICE_UNIT
    return 0.0


def _grant_price_usd(account_media: dict) -> float:
    # Fansly prices the media: /message reports 0, the real figure is the grant's permissions.permissionFlags[].price
    flags = ((account_media or {}).get("permissions") or {}).get("permissionFlags") or []
    amounts = [p.get("price") or 0 for p in flags if isinstance(p, dict)]
    top = max(amounts) if amounts else 0
    return (top / FANSLY_PRICE_UNIT) if top else 0.0


def _purchasable_ids(item: dict, media: list | None) -> set:
    # Index both grant ids and bundle contentIds: a bundle buy's 2007 row may name the bundle (unverified); every id belongs to this message, so no false unlock
    ids = {str(m.get("id")) for m in (media or []) if isinstance(m, dict) and m.get("id")}
    for a in item.get("attachments") or []:
        cid = str(a.get("contentId") or "")
        if cid:
            ids.add(cid)
    return ids


def _is_purchased(item: dict, media: list | None,
                  purchased_ids: AbstractSet[str] | None) -> bool:
    # OF locks per message, Fansly charges per grant: a match on any part opens the bubble
    if not purchased_ids:
        return False
    return bool(_purchasable_ids(item, media) & set(purchased_ids))


def _attachment_price_usd(item: dict, am_by_id: dict, bundle_by_id: dict) -> float:
    # max, not sum: teaser grants are free, so a $20 set with one free preview is $20
    prices = []
    for a in item.get("attachments") or []:
        cid = str(a.get("contentId") or "")
        if a.get("contentType") == 2 and cid in bundle_by_id:
            prices += [_grant_price_usd(am_by_id[m])
                       for m in _bundle_media_ids(bundle_by_id[cid]) if m in am_by_id]
        elif cid in am_by_id:
            prices.append(_grant_price_usd(am_by_id[cid]))
    return max(prices) if prices else 0.0


def _preview_grant_ids(item: dict, am_by_id: dict, bundle_by_id: dict) -> list:
    # Fansly has no previews field: on a priced message an unpriced grant IS the teaser
    ids, any_priced = [], False
    for a in item.get("attachments") or []:
        cid = str(a.get("contentId") or "")
        grants = []
        if a.get("contentType") == 2 and cid in bundle_by_id:
            grants = [am_by_id[m] for m in _bundle_media_ids(bundle_by_id[cid])
                      if m in am_by_id]
        elif cid in am_by_id:
            grants = [am_by_id[cid]]
        for g in grants:
            if _grant_price_usd(g) > 0:
                any_priced = True
            elif g.get("id"):
                ids.append(str(g["id"]))
    return ids if any_priced else []


def _resolve_attachments(item: dict, am_by_id: dict, bundle_by_id: dict) -> list:
    out = []
    for a in item.get("attachments") or []:
        cid = str(a.get("contentId") or "")
        if a.get("contentType") == 2 and cid in bundle_by_id:
            for amid in _bundle_media_ids(bundle_by_id[cid]):
                if amid in am_by_id:
                    out.append(of_media(am_by_id[amid]))
        elif cid in am_by_id:
            out.append(of_media(am_by_id[cid]))
    return out


def of_post(post: dict, *, media: list | None = None) -> dict:
    return {
        "id": str(post.get("id") or ""),
        "text": post.get("content") or "",
        "rawText": post.get("content") or "",
        "price": None,
        "postedAt": _iso(post.get("createdAt")),
        "postedAtPrecise": _iso(post.get("createdAt")),
        "likesCount": post.get("likeCount") or 0,
        "commentsCount": post.get("replyCount") or 0,
        "mediaCount": len(media if media is not None else (post.get("attachments") or [])),
        "media": media or [],
        "previews": [],
    }


def of_posts_page(timeline: dict, *, limit: int) -> dict:
    posts = timeline.get("posts") or []
    am_by_id, bundle_by_id = _media_indexes(timeline)
    rows = [of_post(p, media=_resolve_attachments(p, am_by_id, bundle_by_id))
            for p in posts]
    return {"list": rows, "hasMore": len(posts) >= limit}


def _mark_bought(item: dict, media: list, bundle_by_id: dict,
                 purchased_ids: AbstractSet[str] | None) -> list:
    bought = set(purchased_ids or ())
    for a in item.get("attachments") or []:
        cid = str(a.get("contentId") or "")
        if a.get("contentType") == 2 and cid in bundle_by_id and cid in bought:
            bought.update(_bundle_media_ids(bundle_by_id[cid]))
    return [{**m, "grantBought": m.get("id") in bought} for m in media]


def of_messages_page(message_response: dict, *, account_id: str, limit: int,
                     purchased_ids: AbstractSet[str] | None = None) -> dict:
    raw = message_response.get("messages") or []
    msgs = [m for m in raw if not m.get("deletedAt")]
    _klipy_prewarm(msgs)
    am_by_id, bundle_by_id = _media_indexes(message_response)

    def _of(msg: dict) -> dict:
        media = _resolve_attachments(msg, am_by_id, bundle_by_id)
        price = _attachment_price_usd(msg, am_by_id, bundle_by_id)
        if price:
            media = _mark_bought(msg, media, bundle_by_id, purchased_ids)
        return of_message(msg, account_id=account_id, media=media, price=price,
                          previews=_preview_grant_ids(msg, am_by_id, bundle_by_id),
                          purchased_ids=purchased_ids)

    return {
        "list": [_of(m) for m in msgs],
        "hasMore": len(raw) >= limit,
    }


def _klipy_to_giphy(items: Any, *, offset: int = 0) -> dict:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        itemurl = it.get("itemurl") or ""
        slug = itemurl.rstrip("/").rsplit("/", 1)[-1] if itemurl else ""
        gif = it.get("gifUrl") or ""
        tiny = it.get("tinyGifUrl") or gif
        mp4 = it.get("mp4Url") or ""
        w = str(it.get("width") or "")
        h = str(it.get("height") or "")

        def _v(url: str, with_mp4: bool = False) -> dict:
            v = {"url": url or "", "width": w, "height": h}
            if with_mp4:
                v["mp4"] = mp4
            return v

        _klipy_remember(itemurl, gif)
        out.append({
            # id is the DIRECT gif: the page url is unrenderable; send_message recovers the wire url via the reverse map
            "type": "gif",
            "id": gif or itemurl or slug,
            "url": itemurl,
            "slug": slug,
            "title": it.get("title") or "",
            "images": {
                "original": _v(gif, with_mp4=True),
                "fixed_height": _v(tiny),
                "fixed_height_small": _v(tiny),
                "fixed_width": _v(tiny),
                "downsized": _v(tiny),
                "preview_gif": _v(tiny),
            },
        })
    if out:
        _klipy_save()
    return {
        "data": out,
        "pagination": {"total_count": len(out), "count": len(out), "offset": offset},
    }



class PurchaseFeed(TypedDict):
    sales: list[dict]
    unbanked_seen: dict[str, int]
    unbanked: list[tuple[str, Any]]


def _observed_ignore_state(state: Any) -> bool:
    return (isinstance(state, dict) and state.keys() == {"ignoring", "accounts"}
            and state["accounts"] == [] and isinstance(state["ignoring"], list)
            and all(isinstance(entry, dict) and entry.keys() == {"ignoredId", "ignoreFlags"}
                    and isinstance(entry["ignoredId"], str) and entry["ignoredId"].isascii()
                    and entry["ignoredId"].isdigit()
                    and type(entry["ignoreFlags"]) is int and entry["ignoreFlags"] == 2
                    for entry in state["ignoring"]))


class _PreviewCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: OrderedDict[str, tuple[float, set[str], dict]] = OrderedDict()
        self.dropped_at = float("-inf")

    def get(self, group_id: str, last_id: str) -> dict | None:
        with self._lock:
            row = self._rows.get(group_id)
            if row and last_id in row[1] and time.monotonic() - row[0] < _PREVIEW_TTL_S:
                return row[2]
        return None

    def put(self, group_id: str, asked_at: float, msgs: list[dict]) -> dict | None:
        last = next((m for m in msgs if not m.get("deletedAt")), None)
        with self._lock:
            held = self._rows.get(group_id)
            if held and held[0] > asked_at:
                return last
            self._rows.pop(group_id, None)
            if last and asked_at > self.dropped_at:
                self._rows[group_id] = (asked_at, {str(msgs[0].get("id")), str(last.get("id"))}, last)
                if len(self._rows) > _PREVIEW_MAX:
                    self._rows.popitem(last=False)
        return last

    def drop(self, message_id: str) -> None:
        with self._lock:
            self.dropped_at = time.monotonic()
            for gid in [g for g, row in self._rows.items() if message_id in row[1]]:
                del self._rows[gid]


class FanslyShimClient(VaultMixin, FanslyClient):
    SEND_REFUSALS = {"tagged_users": "platform_lacks:tagged_users",
                     "locked_text": "platform_lacks:locked_text",
                     "accept_consent": "platform_lacks:accept_consent"}
    LIST_PAGE = 50
    LIST_ADD_BATCH = 100

    @classmethod
    def send_refusal(cls, asked: Mapping[str, Any]) -> str | None:
        return next((r for f, r in cls.SEND_REFUSALS.items() if asked.get(f)), None)

    @property
    def user_id(self) -> str:
        return str(self.session.account_id)

    @property
    def account_id(self) -> str:
        return str(self.session.account_id)

    x_of_rev = None

    @property
    def timeout_s(self):
        return self.timeout

    def egress_ip(self) -> None:
        return None


    def me(self) -> dict:  # type: ignore[override]
        account = self._request("GET", "/account/me")["account"]
        return of_me(account)

    def list_chats(self, *, limit: int = 10, offset: int = 0,
                   order: str = "recent", filter: str | None = None,
                   list_id: int | str | None = None,
                   query: str | None = None,
                   skip_users: str | None = "all") -> dict:
        params = {
            "sortOrder": "1",
            "flags": "2" if filter == "unread" else "0",
            "subscriptionTierId": "",
            "listIds": "",
            "search": query or "",
            "limit": str(limit),
            "offset": str(offset),
        }
        groups = self._request("GET", "/messaging/groups", params=params)
        page = of_chats_page(groups, account_id=self.session.account_id, limit=limit)
        self._known_group_ids.update(
            r["id"] for r in page["list"] if r.get("id")
        )
        # The frontend addresses a thread by fan id, not groupId: cache fan->group (find_group_with scans only 100 rows)
        for m in (groups.get("data") or []):
            fan, grp = m.get("partnerAccountId"), m.get("groupId")
            if fan and grp:
                self._fan_to_group[str(fan)] = str(grp)
                self._group_to_fan[str(grp)] = str(fan)
        self._backfill_last_messages(page["list"], groups)
        return page

    def get_messages(self, chat_id: str | int, *, limit: int = 25,
                     order: str = "desc", before_id: str | int | None = None,
                     offset: int | None = None, peek: bool = False) -> dict:
        group_id = self._as_group_id(chat_id)
        params: dict[str, Any] = {"groupId": str(group_id), "limit": str(limit)}
        if before_id is not None:
            params["before"] = str(before_id)
        # Scoped to this thread's fan so one fan's purchase never unlocks another's bubble
        fan_id = self.fan_for_group(group_id)
        purchased = self._purchases_by_fan().get(str(fan_id or ""), frozenset())
        for _ in range(1 + _DELETED_PAGE_WALK):
            asked_at = time.monotonic()
            resp = self._request("GET", "/message", params=params)
            if "before" not in params:
                self._previews.put(str(group_id), asked_at, resp.get("messages") or [])
            page = of_messages_page(resp, account_id=self.session.account_id, limit=limit,
                                    purchased_ids=purchased)
            if page["list"] or not page["hasMore"] or not resp.get("messages"):
                break
            params = {**params, "before": str(min(int(m["id"]) for m in resp["messages"]))}
        else:
            page["nextBeforeId"] = params["before"]
        return page

    def chat_folders(self, *, limit: int = 10, offset: int = 0,
                     filter: str = "can_pin_chat") -> dict:
        return {"list": [], "hasMore": False}

    def get_user(self, who: str | int) -> dict:
        accounts = self._request("GET", "/account", params={"ids": str(who)})
        return of_user(accounts[0]) if accounts else {}

    def list_users(self, ids: Any, *, view: str = "m") -> dict:
        id_list = [str(i) for i in (ids or [])]
        if not id_list:
            return {}
        accounts = self._request("GET", "/account",
                                 params={"ids": ",".join(id_list)}) or []
        out: dict[str, dict] = {}
        for a in accounts:
            u = of_user(a)
            if u.get("id"):
                out[str(u["id"])] = u
        return out

    # notes[]: contentType 12000 is a freeform note, 12002 the singleton Custom Username
    _NOTE_TYPE_FREEFORM = 12000
    _NOTE_TYPE_CUSTOM_NAME = 12002

    def _fan_notes(self, user_id: str | int) -> list:
        accounts = self._request("GET", "/account", params={"ids": str(user_id)}) or []
        notes = accounts[0].get("notes") if accounts else None
        return notes if isinstance(notes, list) else []

    def _upsert_note(self, user_id: str | int, content_type: int,
                     title: str, note: str) -> dict:
        existing = None
        for n in self._fan_notes(user_id):
            if isinstance(n, dict) and n.get("contentType") == content_type and n.get("id"):
                existing = n
        if existing:
            return self._request("POST", "/notes/edit", json_body={
                "id": str(existing["id"]),
                "contentType": content_type,
                "contentId": str(user_id),
                "title": title,
                "note": note,
            })
        return self._request("POST", "/notes", json_body={
            "contentType": content_type,
            "contentId": str(user_id),
            "title": title,
            "note": note,
        })

    def set_fan_custom_name(self, user_id: str | int, name: str) -> dict:
        return self._upsert_note(user_id, self._NOTE_TYPE_CUSTOM_NAME,
                                 "Custom Username", name or "")

    def set_fan_note(self, user_id: str | int, note: str) -> dict:
        text = note or ""
        title = (text.splitlines()[0] if text else "")[:90]
        return self._upsert_note(user_id, self._NOTE_TYPE_FREEFORM, title, text)

    def get_chat(self, chat_id: str | int) -> dict:
        group_id = self._as_group_id(chat_id)
        detail = self._request("GET", f"/group/{group_id}/")
        fan_id = next(
            (str(u.get("userId")) for u in detail.get("users", [])
             if str(u.get("userId")) != str(self.session.account_id)),
            "",
        )
        fan = None
        if fan_id:
            accounts = self._request("GET", "/account", params={"ids": fan_id})
            fan = accounts[0] if accounts else None
        membership = {
            "groupId": str(group_id),
            "partnerAccountId": fan_id,
            "unreadCount": 0,
            "flags": detail.get("groupFlags", 0),
        }
        return of_chat_row(membership, fan, detail.get("lastMessage"),
                           account_id=self.session.account_id)


    def _last_message_for_group(self, group_id: str | int, *, retry: bool = True) -> dict | None:
        # limit=1 answers an EMPTY messages array on Fansly (measured): ask a small page, take the newest
        asked_at = time.monotonic()
        try:
            resp = self._request(
                "GET", "/message",
                params={"groupId": str(group_id), "limit": "25"},
            )
        except Exception as e:
            if getattr(e, "session_refused", False):
                raise
            return None
        last = self._previews.put(str(group_id), asked_at, (resp or {}).get("messages") or [])
        if retry and asked_at <= self._previews.dropped_at:
            return self._last_message_for_group(group_id, retry=False)
        return of_message(last, account_id=self.session.account_id) if last else None

    def _backfill_last_messages(self, rows: list[dict], groups: dict, *, cap: int = 30) -> None:
        deleted = {str(m.get("id")) for m in (groups.get("aggregationData") or {}).get("messages") or []
                   if m.get("deletedAt")}
        for row, membership in zip(rows[:cap], groups.get("data") or []):
            if row.get("lastMessage") is not None:
                continue
            gid = row.get("id")
            if gid:
                held = self._previews.get(gid, str(membership.get("lastMessageId") or ""))
                if held and str(held.get("id")) in deleted:
                    self.forget_preview(held["id"])
                    held = None
                row["lastMessage"] = (of_message(held, account_id=self.session.account_id) if held
                                      else self._last_message_for_group(gid))


    # A vault mediaId is not sendable: mint an accountMedia grant (POST /account/media) and attach its id; the raw mediaId is accepted but delivers a dead attachment
    # Whitelist is [us, recipient]; a PPV's real price lives in permissions.permissionFlags, top-level price stays 0

    _MEDIA_CONTENT_TYPE = 1
    _MEDIA_PERMISSION_FLAGS = 8

    def _price_permissions(self, price_usd: Any) -> dict:
        # metadata is a JSON string holding another JSON string (Fansly's own); separators pinned to match the browser's bytes
        amount = _fansly_price(price_usd)
        if amount <= 0:
            return {"permissionFlags": []}
        inner = _json.dumps({"price": amount}, separators=(",", ":"))
        return {"permissionFlags": [{
            "type": 0,
            "flags": 3,
            "metadata": _json.dumps({"1": inner}, separators=(",", ":")),
            "price": amount,
        }]}

    def _attach_media(self, media_ids: list, *, fan_id: str,
                      price_usd: Any = 0, preview_ids: Any = None) -> list[str]:
        # One POST per media as captured; a media in preview_ids gets a FREE grant, siblings priced: mixed locks on one message
        us = str(self.session.account_id)
        priced = self._price_permissions(price_usd)
        free = {"permissionFlags": []}
        previews = {str(p) for p in (preview_ids or [])}
        content_ids: list[str] = []
        for mid in media_ids:
            body = [{
                "mediaId": str(mid),
                "previewId": None,
                "permissionFlags": self._MEDIA_PERMISSION_FLAGS,
                "price": 0,
                "whitelist": [{"accountId": us, "permissionFlags": 0},
                              {"accountId": str(fan_id), "permissionFlags": 0}],
                "permissions": free if str(mid) in previews else priced,
                "tags": [],
            }]
            resp = self._request("POST", "/account/media", json_body=body)
            row = (resp or [{}])[0] if isinstance(resp, list) and resp else {}
            cid = row.get("id")
            if not cid:
                raise FanslyAPIError(
                    f"/account/media accepted media {mid} but returned no "
                    f"accountMedia id, so there is nothing to attach."
                )
            content_ids.append(str(cid))
        return content_ids

    def send_message(self, chat_id: str | int, text: str | None = None, *,
                     locked_text: str | None = None, price: int = 0,
                     media_files: Any = None, previews: Any = None,
                     is_forward: bool = False,
                     reply_to_message_id: str | int | None = None,
                     tagged_users: Any = None, giphy_id: str | None = None,
                     auto_tag: bool = False, _broadcast: bool = False,
                     _scheduled_for_ms: int = 0, **_ignored: Any) -> dict:
        if _os.environ.get("OI_CELL_MAP"):
            import send_tripwire
            send_tripwire.check("fansly.send_message")
        if not _broadcast:
            text = _guard_outbound(text)
        if refused := self.send_refusal({"tagged_users": tagged_users, "locked_text": locked_text}):
            raise FanslyUnsupported(f"send_message: {refused}")
        media_files = list(media_files or [])
        check_sendable(media_files=media_files, price=price, previews=previews)
        # A broadcast group id is freshly minted and in no DM listing: take it as-is
        group_id = str(chat_id) if _broadcast else self._group_for_send(chat_id)
        vault_ids = vault_ids_of(media_files)
        price_usd = float(price or 0)
        content = text or ""
        if giphy_id:
            gif_url = _klipy_wire_url(str(giphy_id))
            content = f"{content} {gif_url}".strip() if content else gif_url
        attachments = []
        if vault_ids:
            fan_id = self.fan_for_group(group_id)
            if not fan_id:
                raise FanslyAPIError(
                    f"Can't attach media to group {group_id}: its recipient "
                    f"didn't resolve, and Fansly needs the accountId to "
                    f"whitelist who may view the attachment."
                )
            content_ids = self._attach_media(
                vault_ids, fan_id=fan_id, price_usd=price_usd,
                preview_ids=previews if price_usd > 0 else None,
            )
            attachments = [
                {"messageId": None, "pos": i, "contentId": cid,
                 "contentType": self._MEDIA_CONTENT_TYPE}
                for i, cid in enumerate(content_ids)
            ]
        created = super().send_message(
            str(group_id),
            content,
            in_reply_to=str(reply_to_message_id) if reply_to_message_id else None,
            # The web client omits scheduledFor on GIF sends
            scheduled_for=None if giphy_id else _scheduled_for_ms,
            attachments=attachments,
            broadcast=_broadcast,
        )
        # The send response must describe what we sent: Fansly echoes price 0 and no media, and the optimistic reconcile lets the response win (a sent PPV flips to free, tiles vanish)
        if not isinstance(created, dict):
            # /message/broadcast answers the bare string "broadcast sent", which is no message id
            log.info("fansly: send response is a %s, not a message object: %r",
                     type(created).__name__, str(created)[:80])
            created = {"id": None if _broadcast or created in (None, "") else str(created),
                       "content": content, "groupId": str(group_id),
                       "senderId": str(self.session.account_id),
                       "createdAt": time.time()}
        return of_message(
            created,
            account_id=self.session.account_id,
            media=self._of_media_for_ids(vault_ids) if vault_ids else None,
            price=price_usd,
        )

    _UPLOAD_TYPE = 1
    _UPLOAD_STATUS_READY = 6
    # The five formInputs are replayed byte-for-byte; their meaning is not captured
    _UPLOAD_FORM_INPUTS = [
        {"type": 1001, "value": "false"}, {"type": 1002, "value": "false"},
        {"type": 1003, "value": ""}, {"type": 1004, "value": ""},
        {"type": 1005, "value": "\"\""},
    ]

    def _upload_session(self) -> "requests.Session":
        # self.http is not thread-safe and a presigned S3 PUT needs no auth: one bare session per part worker
        return requests.Session()

    def upload_media(self, file_path: Any, *,
                     content_type: str | None = None,
                     check_dedupe: bool = True,
                     watermark_text: str | None = None,
                     poll_timeout_s: float = 120.0,
                     poll_interval_s: float = 1.0) -> dict:
        # Vault uploads are PERMANENT (no delete endpoint): upload once and reuse the vault id
        import hashlib
        import mimetypes
        import time as _time
        from pathlib import Path as _Path
        path = _Path(str(file_path))
        if not path.exists():
            raise FileNotFoundError(str(path))
        ct = content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        # Stream size and md5, never read_bytes: multi-GB videos in the relay that serves every account
        md5 = hashlib.md5()
        size = 0
        with path.open("rb") as fh:
            while chunk := fh.read(_UPLOAD_HASH_CHUNK):
                md5.update(chunk)
                size += len(chunk)
        md5_hex = md5.hexdigest()

        desc = self._request("POST", "/media/upload/create", base=MEDIA_BASE,
                             json_body={
                                 "fileSize": size,
                                 "mimeType": ct,
                                 "fileName": path.name,
                                 "uploadFormData": {
                                     "formInputs": list(self._UPLOAD_FORM_INPUTS)},
                             }) or {}
        upload_id = desc.get("id")
        parts = desc.get("parts") or []
        part_size = int(desc.get("partSize") or 0)
        if not upload_id or not parts or part_size <= 0:
            raise FanslyAPIError(
                f"/media/upload/create returned no upload id / parts for "
                f"{path.name}: {str(desc)[:200]}"
            )
        expected = max(1, -(-size // part_size))
        if len(parts) != expected:
            raise FanslyAPIError(
                f"upload/create returned {len(parts)} part(s) for a {size}-byte "
                f"file at partSize {part_size}, expected {expected}"
            )

        # Parts upload concurrently, each worker reading its own slice off disk; paired with OFClient.upload_media's part loop in service/of_client.py: retry/concurrency changes apply there too
        ordered = sorted(parts, key=lambda p: int(p.get("index", 0)))
        results: list[tuple[int, str] | None] = [None] * len(ordered)
        todo: queue.SimpleQueue[tuple[int, dict]] = queue.SimpleQueue()
        for item in enumerate(ordered):
            todo.put(item)
        proxies = dict(getattr(self.http, "proxies", None) or {})

        def _put_part(sess: Any, slot: int, part: dict) -> None:
            idx = int(part.get("index", 0))
            with path.open("rb") as fh:
                fh.seek(idx * part_size)
                chunk = fh.read(part_size)
            last: Exception | None = None
            for _attempt in range(3):
                try:
                    def upload():
                        return sess.put(part["uploadUrl"], data=chunk, headers={"ngsw-bypass": "true"},
                                        timeout=max(float(self.timeout), 300.0))

                    if _os.environ.get("OI_CELL_MAP"):
                        import send_tripwire
                        put = send_tripwire.leave(upload)
                    else:
                        put = upload()
                    if not put.ok:
                        raise FanslyAPIError(
                            f"S3 PUT part {idx} failed: {put.status_code} "
                            f"{put.text[:200]}", put)
                    etag = put.headers.get("ETag") or put.headers.get("etag")
                    if not etag:
                        raise FanslyAPIError(
                            f"S3 PUT part {idx} returned no ETag; "
                            f"complete needs it")
                    # S3 returns the ETag double-quoted and Fansly wants it echoed exactly that way
                    if not etag.startswith('"'):
                        etag = f'"{etag}"'
                    results[slot] = (idx, etag)
                    return
                except FanslyAPIError:
                    raise
                except Exception as e:
                    last = e
                    time.sleep(0.4)
            raise last or FanslyAPIError(f"S3 PUT part {idx} failed")

        def _worker() -> None:
            with contextlib.closing(self._upload_session()) as sess:
                if proxies:
                    sess.trust_env = False
                sess.proxies.update(proxies)
                while True:
                    try:
                        slot, part = todo.get_nowait()
                    except queue.Empty:
                        return
                    _put_part(sess, slot, part)

        workers = max(1, min(_UPLOAD_PART_CONCURRENCY, len(ordered)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for fut in [pool.submit(_worker) for _ in range(workers)]:
                fut.result()
        if any(r is None for r in results):
            raise FanslyAPIError(
                f"upload {upload_id} finished with missing parts")
        etags: list[tuple[int, str]] = [r for r in results if r is not None]

        self._request("POST", "/media/upload/complete", base=MEDIA_BASE,
                      json_body={
                          "id": str(upload_id),
                          "type": self._UPLOAD_TYPE,
                          "partSize": part_size,
                          "status": 0,
                          "parts": [{"index": i, "eTag": e} for i, e in etags],
                          "waitForComplete": 0,
                      })

        deadline = _time.monotonic() + poll_timeout_s
        state: dict = {}
        while True:
            state = self._request("GET", f"/media/upload/{upload_id}",
                                  base=MEDIA_BASE) or {}
            status = int(state.get("status") or 0)
            if status == self._UPLOAD_STATUS_READY and state.get("mediaId"):
                break
            if status > self._UPLOAD_STATUS_READY:
                raise FanslyAPIError(
                    f"upload {upload_id} ended in status {status} "
                    f"(no mediaId): {str(state)[:200]}")
            if _time.monotonic() >= deadline:
                raise FanslyAPIError(
                    f"upload {upload_id} still status {status} after "
                    f"{poll_timeout_s:.0f}s; not attaching an unfinished upload")
            _time.sleep(poll_interval_s)
        media_id = str(state["mediaId"])

        # /media?ids= returned nothing for a second or two after status 6: retry; an empty readback is reported, not fatal
        media: dict = {}
        for _ in range(4):
            try:
                media = self.vault_media_by_id(media_id) or {}
            except FanslyAPIError:
                media = {}
            if media:
                break
            _time.sleep(poll_interval_s)
        return {
            "ready": True,
            "vault_id": media_id,
            "deduped": False,
            "send_with": [media_id],
            "upload_id": str(upload_id),
            "upload_key": state.get("bucketKey"),
            "etag": etags[0][1].strip('"') if etags else None,
            "md5": md5_hex,
            "size": size,
            "filename": path.name,
            "stored_mime": state.get("mimeType"),
            "media": media,
            "existing": None,
            "note": f"uploaded — vault mediaId {media_id} (permanent; reuse it)",
        }


    def gif_trending(self, *, limit: int = 10, offset: int = 0) -> dict:
        resp = self._request("GET", "/gif-provider/featured")
        return _klipy_to_giphy(resp, offset=offset)

    def gif_search(self, query: str, *, limit: int = 10, offset: int = 0) -> dict:
        resp = self._request("GET", "/gif-provider/search", params={"search": query})
        return _klipy_to_giphy(resp, offset=offset)


    # Unmapped codes keep a fansly:<n> type (the frontend filters them out); metadata is passed through, never synthesized
    _NOTIF_TYPE_MAP = {
        7001: "tip",
        2007: "purchases", 2008: "purchases",
        32007: "purchases", 45012: "purchases",
        3002: "subscribed", 3003: "followed",
        15006: "subscribed", 15016: "subscribed",
        1002: "favorited", 2002: "favorited", 5003: "favorited",
        1004: "commented", 1005: "commented",
    }
    _NOTIF_LABELS = {
        7001: "sent a tip",
        2007: "purchased media", 2008: "purchased media",
        32007: "purchased locked text", 45012: "purchased a stream ticket",
        # A live unfollow DELETES the 3003 row: Fansly never renders an unfollow notification
        3003: "followed you", 3002: "follower update",
        15006: "subscribed", 15016: "subscribed", 15007: "subscription expired",
        15011: "promotion", 24001: "Fansly alert", 24002: "Fansly alert",
        1002: "liked your post", 2002: "liked your media",
        5003: "liked your message",
        1004: "replied to your post", 1005: "quoted your post",
    }

    # Which correlation id names the other account differs per code; None = no account id, skip hydration
    _NOTIF_ACTOR_FIELD = {
        3002: "correlationGroupId", 3003: "correlationGroupId",
        1002: "correlationId", 2002: "correlationId",
        5003: None, 1004: None, 1005: None,
    }

    @classmethod
    def _notif_actor_id(cls, row: dict, code: int | None) -> str:
        field = cls._NOTIF_ACTOR_FIELD.get(code, "correlationGroupId")
        return str(row.get(field) or "") if field else ""

    def _notification_rows(self) -> list:
        resp = self._request(
            "GET", "/notifications",
            params={"before": "0", "after": "0", "type": ""},
        )
        rows = resp.get("notifications") if isinstance(resp, dict) else None
        if not isinstance(rows, list):
            raise FanslyAPIError("GET /notifications: expected a notifications list")
        return rows

    def _of_notification(self, row: dict, users: dict) -> dict:
        code = _exact_int(row.get("type"))
        if code is None:
            code = -1
        who = self._notif_actor_id(row, code)
        user = users.get(who) if who else None
        label = self._NOTIF_LABELS.get(code, "notification")
        name = (user or {}).get("name") or (user or {}).get("username") or ""
        # Money rails read the amount out of the row text: a priced row must say its price
        price = _notif_price_usd(row, code) if code in _UNLOCK_NOTIF_TYPES else 0.0
        if price:
            label = f"{label} for ${price:.2f}"
        return {
            "id": str(row.get("id") or ""),
            # An unmapped code stays namespaced: a mislabeled money event is worse than a hidden one
            "type": self._NOTIF_TYPE_MAP.get(code, f"fansly:{code}"),
            "text": f"{name} {label}".strip() if name else label,
            "createdAt": _iso(row.get("createdAt")),
            "isRead": bool(row.get("acknowledgedAt")),
            "user": user or None,
            "metadata": row.get("metadata"),
            "fanslyType": code,
            "fanslyPriceUsd": price,
        }

    @staticmethod
    def _purchase_row(row: dict) -> tuple[dict | None, list[tuple[str, Any]]]:
        notes: list[tuple[str, Any]] = []
        code = _exact_int(row.get("type"))
        if code is None:
            return None, [("invalid_type", row.get("createdAt"))]
        if code in _UNBANKED_WATCHED:
            notes.append((str(code), row.get("createdAt")))
        key = _BANKING_SET.get(code)
        if key is None:
            return None, notes
        units = _meta_units(_price_metadata(row), key)
        if units == 0:
            return None, notes
        if units is None or units > _MAX_PURCHASE_UNITS:
            return None, [*notes, (f"{code}_unpriced", row.get("createdAt"))]
        nid = row.get("id")
        if not nid or _exact_int(nid) is None:
            return None, [*notes, (f"{code}_malformed", row.get("createdAt"))]
        return {
            "id": str(nid),
            "fan_id": str(row.get("correlationGroupId") or ""),
            "grant_id": str(row.get("correlationId") or ""),
            "price_usd": units / FANSLY_PRICE_UNIT,
            "created_at": row.get("createdAt"),
            "code": code,
        }, notes

    def purchases(self) -> PurchaseFeed:
        by_id: dict[Any, tuple[dict | None, list[tuple[str, Any]]]] = {}
        for i, row in enumerate(self._notification_rows()):
            if not isinstance(row, dict):
                continue
            nid = _exact_int(row.get("id"))
            slot = ("id", nid) if nid is not None else ("row", i)
            got = self._purchase_row(row)
            if slot not in by_id or (got[0] is not None and by_id[slot][0] is None):
                by_id[slot] = got
        sales = [sale for sale, _ in by_id.values() if sale is not None]
        unbanked = [n for sale, notes in by_id.values() if sale is None for n in notes]
        seen: dict[str, int] = {}
        for k, _ in unbanked:
            seen[k] = seen.get(k, 0) + 1
        return PurchaseFeed(sales=sales, unbanked_seen=seen, unbanked=unbanked)

    def notifications(self, *, limit: int = 10, offset: int = 0,
                      type: str | None = None, **_ignored: Any) -> dict:
        rows = self._notification_rows()
        who = {self._notif_actor_id(r, _exact_int(r.get("type")))
               for r in rows if isinstance(r, dict)}
        who.discard("")
        users: dict = {}
        if who:
            try:
                users = self.list_users(sorted(who)) or {}
            except FanslyAPIError:
                # A failing profile lookup must not empty the feed: the row is the notification
                log.warning("notifications: profile hydration failed", exc_info=True)
        items = [self._of_notification(r, users) for r in rows if isinstance(r, dict)]
        if type:
            want = str(type).lower()
            items = [i for i in items if i["type"] == want]
        page = items[offset:offset + limit] if limit else items
        return {"list": page, "hasMore": offset + len(page) < len(items)}

    def notifications_count(self, **_ignored: Any) -> dict:
        totals = self._request("GET", "/notifications/unack")
        if not isinstance(totals, list) or not all(
                isinstance(t, dict) and _exact_int(t.get("type")) is not None
                and type(t.get("total")) is int and t["total"] >= 0 for t in totals):
            raise FanslyAPIError("GET /notifications/unack: expected [{type, total}]")
        buckets = {"subscribes": 0, "tips": 0, "comments": 0, "mentions": 0,
                   "hearts": 0, "gifts": 0, "all": 0}
        by_of_type = {"subscribed": "subscribes", "tip": "tips",
                      "commented": "comments", "favorited": "hearts"}
        for t in totals:
            buckets["all"] += t["total"]
            key = by_of_type.get(self._NOTIF_TYPE_MAP.get(_exact_int(t["type"]), ""))
            if key:
                buckets[key] += t["total"]
        return buckets

    @platform_blocked("bundle-only, never sent")
    def notifications_read(self, **_ignored: Any) -> dict:
        # Body is bundle-derived, not live-captured: re-read the unread totals after the ack so an ignored ack leaves the badge up
        rows = [r for r in self._notification_rows() if isinstance(r, dict)]
        newest = str(rows[0].get("id") or "") if rows else ""
        if not (newest and any(not r.get("acknowledgedAt") for r in rows)):
            return {"counters": {"subscribes": 0, "tips": 0, "comments": 0, "mentions": 0,
                                 "hearts": 0, "gifts": 0, "all": 0}}
        self._request("POST", "/notifications/ack", json_body={"beforeAnd": newest, "type": ""})
        return {"counters": self.notifications_count()}


    def list_posts(self, *, limit: int = 10, offset: int = 0, **_ignored: Any) -> dict:
        return self.user_posts(self.session.account_id, limit=limit, offset=offset)

    def user_posts(self, user_id: str | int, *, limit: int = 10,
                   offset: int = 0, **_ignored: Any) -> dict:
        tl = self._request("GET", f"/timelinenew/{user_id}",
                           params={"before": "0", "after": "0", "wallId": "", "contentSearch": ""}) or {}
        page = of_posts_page(tl, limit=limit)
        rows = page["list"][offset:offset + limit] if limit else page["list"]
        return {"list": rows, "hasMore": offset + len(rows) < len(page["list"])}

    def get_post(self, post_id: int | str) -> dict:
        resp = self._request("GET", "/post", params={"ids": str(post_id)}) or {}
        posts = resp.get("posts") if isinstance(resp, dict) else None
        if not posts:
            return {}
        am_by_id, bundle_by_id = _media_indexes(resp)
        return of_post(posts[0],
                       media=_resolve_attachments(posts[0], am_by_id, bundle_by_id))


    def _subscribers_payload(self, **page: str) -> dict:
        return self._request("GET", "/subscribers", params=page) or {}

    _SUB_STATUS_ACTIVE = 3
    _SUB_STATUS_EXPIRED = 5
    _SUB_ROSTERS = {"active": _SUB_STATUS_ACTIVE, "expired": _SUB_STATUS_EXPIRED}
    ROSTER_INCOMPLETE = "platform_lacks:subscribers:incomplete"

    def _of_subscriber(self, row: dict, users: dict) -> dict:
        sid = str(row.get("subscriberId") or "")
        fan = dict(users.get(sid) or {"id": sid, "name": "", "username": ""})
        # Money is 1/1000-dollar units; times on this object are ms, unlike the seconds on notification rows
        renew = row.get("renewPrice") if row.get("renewPrice") is not None else row.get("price")
        ms = lambda v: _iso(float(v) / 1000.0) if v else None  # noqa: E731
        fan.update({
            "subscribedBy": row.get("status") == self._SUB_STATUS_ACTIVE,
            "subscribedByExpireDate": ms(row.get("endsAt")),
            "subscribedOnData": {"subscribeAt": ms(row.get("createdAt")),
                                 "expiredAt": ms(row.get("endsAt"))},
            "subscribePrice": (renew or 0) / 1000.0,
            "currentSubscribePrice": (row.get("price") or 0) / 1000.0,
            "fanslySubscription": {k: row.get(k) for k in (
                "id", "subscriptionTierId", "subscriptionTierName", "planId",
                "status", "giftCodeId", "autoRenew", "billingCycle", "duration")},
        })
        return fan

    def _subscribers_page(self, **page: str) -> tuple[list[dict] | None, dict]:
        payload = self._subscribers_payload(**page)
        if not isinstance(payload, dict):
            return None, {}
        rows, stats = payload.get("subscriptions"), payload.get("stats")
        valid = isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
        return rows if valid else None, stats if isinstance(stats, dict) else {}

    _SUB_ROWS = 1000

    def _subscriptions(self) -> tuple[list[dict], Any, int]:
        first, stats = self._subscribers_page()
        rows, size = list(first or []), len(first or [])
        total, every = stats.get("totalActive"), stats.get("total")

        def short() -> bool:
            return len({str(r.get("subscriberId")) for r in rows if r.get("status") == self._SUB_STATUS_ACTIVE}) < total

        if not (rows and _count(total) and _count(every) and short()):
            return rows, None if first is None else total, size
        limit = max(size, 2)
        for offset in range(size - 1, every - 1, limit - 1)[:self._SUB_ROWS // (limit - 1)]:
            try:
                page, now = self._subscribers_page(limit=str(limit), offset=str(offset))
            except FanslyAPIError as e:
                if getattr(e.response, "status_code", None) not in (400, 422):
                    raise
                log.warning("subscribers: page at offset %d refused", offset, exc_info=True)
                return rows, None, size
            usable = page is not None and len(page) > 1 and all(_subscriber_id(r.get("id")) for r in page)
            list_moved = now != stats or not usable or page[0]["id"] != rows[-1].get("id")
            if list_moved:
                return rows, None, size
            rows += page[1:]
            if not short():
                break
        again, now = self._subscribers_page()
        same = now == stats and [r.get("id") for r in again or []] == [r.get("id") for r in first]
        return rows, total if same else None, size

    def _roster(self, type: str, online: bool) -> tuple[list[dict], bool]:
        rows, total, size = self._subscriptions()
        want = str(type or "active").lower()
        status = self._SUB_ROSTERS.get(want)
        odd = any(r.get("status") not in self._SUB_ROSTERS.values() for r in rows)
        rows = [r for r in rows if r.get("status") == status
                or (status is None and r.get("status") in self._SUB_ROSTERS.values())]
        ids = {str(sid) for r in rows if _subscriber_id(sid := r.get("subscriberId"))}
        complete = want == "active" and not odd and _count(total) and len(ids) == len(rows) == total
        seen: set[str] = set()
        rows = [r for r in sorted(rows, key=_created_ms, reverse=True)
                if (sid := str(r.get("subscriberId"))) not in seen and not seen.add(sid)]
        users: dict = {}
        wanted = sorted(ids)
        try:
            for i in range(0, len(wanted), size or 1):
                users.update(self.list_users(wanted[i:i + size]) or {})
        except FanslyAPIError as e:
            if e.session_refused:
                raise
            log.warning("subscribers: profile hydration failed", exc_info=True)
        fans = [self._of_subscriber(r, users) for r in rows]
        if online:
            complete = complete and ids <= users.keys()
            fans = [f for f in fans if f.get("isOnline")]
        return fans, not complete

    def subscribers(self, *, type: str = "active", limit: int = 10,
                    offset: int = 0, online: bool = False,
                    **_ignored: Any) -> dict:
        whole_roster_already_answered_at_offset_0 = offset > 0
        if whole_roster_already_answered_at_offset_0:
            return {"list": [], "hasMore": True}
        fans, incomplete = self._roster(type, online)
        return {"list": fans, "hasMore": incomplete}

    def iter_online_subscribers(self, *, type: str = "active",
                                page_size: int = 20, max_fans: int = 1000,
                                **_ignored: Any) -> list[dict]:
        fans, incomplete = self._roster(type, True)
        if incomplete:
            raise FanslyUnsupported(f"iter_online_subscribers: {self.ROSTER_INCOMPLETE}",
                                    reason=self.ROSTER_INCOMPLETE)
        return fans[:max_fans] if max_fans else fans

    def subscription_counts(self, **_ignored: Any) -> dict:
        stats = self._subscribers_payload().get("stats")
        keys = {"active": "totalActive", "expired": "totalExpired", "all": "total"}
        if not isinstance(stats, dict) or not all(_count(stats.get(k)) for k in keys.values()):
            raise FanslyAPIError("GET /subscribers: no stats")
        return {ours: stats[theirs] for ours, theirs in keys.items()}

    def subscription_counts_all(self, **_ignored: Any) -> dict:
        return {"subscribers": self.subscription_counts()}


    # OF's get_pinned_messages returns the ROWS, not an envelope: a {"list": []} would hand callers the string "list"
    @platform_unsupported("Fansly has no message pinning", returns=[])
    def get_pinned_messages(self, *_a: Any, **_k: Any) -> list: ...

    def schedules(self, **_ignored: Any) -> dict:
        resp = self._request("GET", "/post/scheduled") or {}
        rows = resp.get("scheduledPosts") if isinstance(resp, dict) else None
        out = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not row.get("postId") or row.get("status") == 3:
                continue
            try:
                when = _iso(float(row.get("scheduledFor")) / 1000.0)
            except (TypeError, ValueError):
                when = None
            template = row.get("postTemplate") if isinstance(row.get("postTemplate"), dict) else {}
            pid = str(row["postId"])
            out.append({"id": pid, "type": "post", "publishDateTime": when,
                        "entity": {"id": pid, "text": str(template.get("content") or "")}})
        out.sort(key=lambda i: i["publishDateTime"] or "")
        return {"list": out, "hasMore": False}

    _BROADCAST_PAGE = 24
    _BROADCAST_PAGES = 20

    def engagement_messages(self, type: str, *, start_date: str, end_date: str,
                            limit: int = 50, offset: int = 0, query: str | None = None) -> dict:
        if type != "group":
            raise FanslyBlocked(f"engagement_messages: the {type!r} feed is not captured")
        start, end, needle = _of_epoch(start_date), _of_epoch(end_date), (query or "").casefold()
        rows: dict[str, dict] = {}
        skips = {"type": 0, "attachments": 0, "window": 0}
        cursor, used, incomplete = "0", set(), False
        while True:
            used.add(cursor)
            page = _broadcast_page(self._request("GET", "/message/broadcast/stats",
                                                 params={"before": cursor, "limit": str(self._BROADCAST_PAGE)}))
            if not page:
                break
            older = False
            for msg in page:
                if msg["createdAt"] < start:
                    skips["window"] += 1
                    older = True
                    break
                if msg["createdAt"] > end:
                    skips["window"] += 1
                    continue
                if msg.get("type") != 3:
                    skips["type"] += 1
                    continue
                if msg.get("attachments") != []:
                    skips["attachments"] += 1
                    continue
                row = of_broadcast_row(msg)
                if needle in row["text"].casefold():
                    rows.setdefault(row["id"], row)
            cursor = str(page[-1]["id"])
            if older:
                break
            incomplete = cursor in used or len(used) >= self._BROADCAST_PAGES
            if incomplete or len(rows) > offset + limit:
                break
        log.info("fansly: broadcast stats walk, %d pages, skipped type=%d attachments=%d window=%d%s",
                 len(used), skips["type"], skips["attachments"], skips["window"], " (incomplete)" if incomplete else "")
        kept = list(rows.values())
        return {"items": kept[offset:offset + limit], "hasMore": incomplete or len(kept) > offset + limit,
                "incomplete": incomplete}

    def mass_message_history(self, *, start_date: str, end_date: str, limit: int = 50, offset: int = 0) -> dict:
        return self.engagement_messages("group", start_date=start_date, end_date=end_date, limit=limit, offset=offset)

    def _scheduled_read(self) -> dict:
        resp = self._request("GET", "/message/broadcast/scheduled")
        if not isinstance(resp, dict) or not isinstance(resp.get("scheduledBroadcastMessages"), list):
            raise FanslyAPIError("GET /message/broadcast/scheduled: malformed answer")
        return resp

    def _scheduled_rows(self) -> list:
        return self._scheduled_read()["scheduledBroadcastMessages"]

    def scheduled_broadcast_audience(self, queue_id: str | int) -> str | None:
        resp, qid = self._scheduled_read(), str(queue_id)
        rows = [r for r in resp["scheduledBroadcastMessages"] if isinstance(r, dict) and r.get("id") == qid]
        if len(rows) != 1 or rows[0].get("accountId") != str(self.session.account_id) or _row_status(rows[0]) != 1:
            return None
        groups = resp.get("groups")
        gid = rows[0].get("groupId")
        matched = [g for g in groups if isinstance(g, dict) and g.get("id") == gid] \
            if isinstance(groups, list) and isinstance(gid, str) else []
        recipients = matched[0].get("recipients") if len(matched) == 1 else None
        if not isinstance(recipients, list) or len(recipients) != 1 or not isinstance(recipients[0], dict) \
                or type(recipients[0].get("type")) is not int \
                or recipients[0]["type"] != self.RECIPIENT_INCLUDE_LIST:
            return None
        list_id = recipients[0].get("recipientId")
        return list_id if isinstance(list_id, str) and list_id.isdigit() else None

    def scheduled_broadcast_ids(self) -> dict[str, tuple[str, int]]:
        out = {}
        for row in self._scheduled_rows():
            if _row_status(row) != 1:
                continue
            ids = [row.get(k) for k in ("id", "groupId")]
            when = _exact_int(row.get("scheduledFor"))
            if when is not None and all(isinstance(i, (str, int)) and not isinstance(i, bool) for i in ids):
                out[str(ids[0])] = (str(ids[1]), when)
        return out

    def scheduled_messages(self, *, limit: int = 10, offset: int = 0) -> dict:
        kept, skips = [], {"status": 0, "row": 0}
        for row in self._scheduled_rows():
            if _row_status(row) != 1:
                skips["status" if isinstance(row, dict) else "row"] += 1
                continue
            out = of_scheduled_broadcast_row(row)
            if out is None:
                skips["row"] += 1
            else:
                kept.append(out)
        log.info("fansly: scheduled broadcasts, %d pending, skipped status=%d row=%d",
                 len(kept), skips["status"], skips["row"])
        kept.sort(key=lambda r: r["scheduledDate"])
        return {"list": kept[offset:offset + limit], "hasMore": len(kept) > offset + limit}

    # Scan runs to the thread's end: reaching a read message proves nothing about older ones. A partial scan acks nothing; unread older than the newest 200 messages is not seen
    _ACK_PAGE = 50
    _ACK_SCAN_PAGES = 4

    def _unread_message_ids(self, group_id: str) -> tuple[list[str], bool] | None:
        me = str(self.session.account_id)
        out: list[str] = []
        before = ""
        for _ in range(self._ACK_SCAN_PAGES):
            params = {"groupId": str(group_id), "limit": str(self._ACK_PAGE)}
            if before:
                params["before"] = before
            try:
                payload = self._request("GET", "/message", params=params) or {}
            except FanslyAPIError:
                log.warning("unread scan failed for group %s", group_id, exc_info=True)
                return None
            msgs = payload.get("messages") or []
            for msg in msgs:
                if not isinstance(msg, dict) or str(msg.get("senderId") or "") == me:
                    continue
                unread = any(
                    str(i.get("userId") or "") == me and not i.get("readAt")
                    for i in (msg.get("interactions") or [])
                    if isinstance(i, dict)
                )
                if unread and msg.get("id"):
                    out.append(str(msg["id"]))
            if len(msgs) < self._ACK_PAGE:
                return out, True
            before = str(msgs[-1].get("id") or "") if isinstance(msgs[-1], dict) else ""
            if not before:
                break
        return out, not out

    def mark_chat_read(self, chat_id: str | int) -> dict:
        # Ack EVERY unread message id: acking lastUnreadMessageId clears the pointer, not unreadCount (measured). No ack on send: a reply already reads as cleared in of_chat_row
        group_id = self._as_group_id(chat_id)
        scan = self._unread_message_ids(group_id)
        if scan is None:
            return {"success": False, "reason": "scan_failed"}
        message_ids, complete = scan
        if not complete:
            return {"success": False, "reason": "partial"}
        if not message_ids:
            return {"success": True}
        try:
            self._request(
                "POST", "/message/ack",
                json_body={"messageIds": message_ids, "type": 2},
            )
        except FanslyAPIError as e:
            # A stale unread pointer (400 code=99) stays blue in Fansly's own client too: report the miss, don't 502 a chat-open
            log.warning("fansly ack failed for group %s (msgs %s): %s",
                        group_id, message_ids, e)
            return {"success": False, "reason": "ack_rejected"}
        return {"success": True}

    # Fansly's Mark as Unread is client-side only (no server unread state): 501 instead of a success the next read takes back
    @platform_unsupported("Fansly has no server-side unread state")
    def mark_chat_unread(self, *_a: Any, **_k: Any) -> dict: ...

    # Caps threads acked per mark-all so an upstream misread can mis-ack at most this many
    _MARK_ALL_CAP = 50

    def mark_all_chats_read(self, **_ignored: Any) -> dict:
        groups = self._request(
            "GET", "/messaging/groups",
            params={"sortOrder": "1", "flags": "0", "subscriptionTierId": "",
                    "listIds": "", "search": "", "limit": "100", "offset": "0"},
        )
        rows = groups.get("data") or []
        unread = [m for m in rows if isinstance(m, dict) and m.get("groupId")
                  and int(m.get("unreadCount") or 0)]
        partial = len(rows) >= 100 or len(unread) > self._MARK_ALL_CAP
        message_ids: list[str] = []
        acked_fans: list[str] = []
        for m in unread[: self._MARK_ALL_CAP]:
            scan = self._unread_message_ids(str(m["groupId"]))
            if scan is None:
                partial = True
                continue
            ids, complete = scan
            if not complete:
                partial = True
                continue
            message_ids.extend(ids)
            fan = str(m.get("partnerAccountId") or "")
            if fan.isdigit():
                acked_fans.append(fan)
        if message_ids:
            try:
                self._request(
                    "POST", "/message/ack",
                    json_body={"messageIds": message_ids, "type": 2},
                )
            except FanslyAPIError as e:
                log.warning("fansly mark-all ack failed (%d ids across %d threads): %s",
                            len(message_ids), len(unread), e)
                return {"success": False, "reason": "ack_rejected"}
        if partial:
            return {"success": True, "partial": True, "acked_fan_ids": acked_fans}
        return {"success": True}

    @property
    def _known_group_ids(self) -> set[str]:
        cache = self.__dict__.get("_group_id_cache")
        if cache is None:
            cache = set()
            self.__dict__["_group_id_cache"] = cache
        return cache

    @property
    def _previews(self) -> _PreviewCache:
        return self.__dict__.setdefault("_preview_cache", _PreviewCache())

    @property
    def _fan_to_group(self) -> dict[str, str]:
        cache = self.__dict__.get("_fan_group_map")
        if cache is None:
            cache = {}
            self.__dict__["_fan_group_map"] = cache
        return cache

    @property
    def _group_to_fan(self) -> dict[str, str]:
        cache = self.__dict__.get("_group_fan_map")
        if cache is None:
            cache = {}
            self.__dict__["_group_fan_map"] = cache
        return cache

    def _purchases_by_fan(self) -> dict:
        # Keyed by BUYER: the feed is account-wide, so a flat grant set would unlock fan B when fan A bought the same item. Cached as one object, not per fan
        # /notifications is one page, so old purchases scroll off: the unlock survives via db.models.is_paid_ratchet (messages.is_paid); keep in step
        lock = self.__dict__.setdefault("_purchase_lock", threading.Lock())
        # Single-flight: a process-wide singleton on a 64-thread pool; hold the lock across the fetch so losers read the winner's result
        with lock:
            cached = getattr(self, "_purchase_cache", None)
            if cached and (time.time() - cached[0]) < _PURCHASE_TTL_S:
                return cached[1]
            try:
                rows = self._notification_rows()
            except (FanslyAPIError, requests.RequestException):
                # Narrow on purpose: a shape-change TypeError must not become "nothing purchased" (every PPV locked, no log)
                log.warning("purchase_feed_failed account=%s",
                            self.session.account_id, exc_info=True)
                return cached[1] if cached else {}
            by_fan: dict = {}
            for row in rows:
                if not isinstance(row, dict) or _exact_int(row.get("type")) not in _UNLOCK_NOTIF_TYPES:
                    continue
                buyer = str(row.get("correlationGroupId") or "")
                bought = str(row.get("correlationId") or "")
                if buyer and bought:
                    by_fan.setdefault(buyer, set()).add(bought)
            frozen = {k: frozenset(v) for k, v in by_fan.items()}
            self._purchase_cache = (time.time(), frozen)
            return frozen

    def fan_for_group(self, group_id: str | int, *, scan: bool = True) -> str | None:
        gid = str(group_id)
        hit = self._group_to_fan.get(gid)
        if hit or not scan:
            return hit
        offset = 0
        while offset < 200:
            rows = (self.groups(limit=20, offset=offset) or {}).get("data") or []
            for row in rows:
                fan, grp = row.get("partnerAccountId"), row.get("groupId")
                if fan and grp:
                    self._group_to_fan[str(grp)] = str(fan)
                    self._fan_to_group[str(fan)] = str(grp)
            if gid in self._group_to_fan:
                return self._group_to_fan[gid]
            if len(rows) < 20:
                return None
            offset += 20
        return None


    def follow_user(self, user_id: str | int, **_ignored: Any) -> dict:
        # A 422 here is account policy (code 2 system account, code 5 no free follow): return a skip, a retry never succeeds
        try:
            self._request("POST", f"/account/{user_id}/followers")
        except FanslyAPIError as exc:
            if "422" in str(exc):
                log.info("fansly: %s does not accept a free follow (%s)",
                         user_id, exc)
                return {"success": False, "skipped": "not-followable"}
            raise
        return {"success": True}

    def unfollow_user(self, user_id: str | int, **_ignored: Any) -> dict:
        self._request("POST", f"/account/{user_id}/followers/remove")
        return {"success": True}

    # Heart is type 1 (captured) but not the picker index; the other six codes are unknown: do not guess
    _REACTION_HEART = 1

    def like_message(self, message_id: str | int, *_a: Any,
                     **_ignored: Any) -> dict:
        # Only the counterparty's message can be reacted to: skip rather than take down the automation
        try:
            self._request("POST", "/message/like", json_body={
                "messageId": str(message_id), "type": self._REACTION_HEART})
        except FanslyAPIError as exc:
            log.info("fansly: could not react to message %s (%s)",
                     message_id, exc)
            return {"success": False, "skipped": "not-likeable"}
        return {"success": True}

    def unsend_message(self, message_id: str | int, *_a: Any,
                       **_ignored: Any) -> dict:
        try:
            self._request("POST", "/message/delete",
                          json_body={"messageId": str(message_id)})
        finally:
            self.forget_preview(message_id)
        return {"success": True}

    def forget_preview(self, message_id: str | int) -> None:
        self._previews.drop(str(message_id))

    def _main_wall_id(self) -> str | None:
        if self.__dict__.get("_wall_id"):
            return self.__dict__["_wall_id"]
        account = self._request("GET", "/account/me").get("account") or {}
        walls = account.get("walls") or []
        wall = next((w for w in walls if w.get("mainWall")), None) \
            or next((w for w in walls if w.get("defaultWall")), None) \
            or (walls[0] if walls else None)
        wid = str(wall["id"]) if wall and wall.get("id") else None
        self.__dict__["_wall_id"] = wid
        return wid

    def create_post(self, text: str = "", *, media_files: Any = None,
                    scheduled_for: Any = None, posted_at: Any = None,
                    save_for_later: bool = False, expire_days: Any = None,
                    **_ignored: Any) -> dict:
        if save_for_later:
            raise FanslyUnsupported(
                "Saving a draft post for later is not supported on Fansly.",
                reason="platform_lacks:create_post:save_for_later")
        if expire_days is not None:
            raise FanslyUnsupported(
                "Post expiration is not supported on Fansly.",
                reason="platform_lacks:create_post:expire_days")
        if scheduled_for is None and posted_at:
            if isinstance(posted_at, (int, float)) and not isinstance(posted_at, bool):
                scheduled_for = float(posted_at)
            elif isinstance(posted_at, str):
                cleaned = posted_at.strip()
                try:
                    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
                except ValueError as e:
                    raise FanslyInputRefused(f"Invalid posted_at timestamp: {posted_at!r}") from e
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                scheduled_for = dt.timestamp()
            else:
                raise FanslyInputRefused(f"Invalid posted_at timestamp: {posted_at!r}")
            if scheduled_for <= time.time():
                raise FanslyInputRefused(f"posted_at must be in the future: {posted_at!r}")
        if _os.environ.get("OI_CELL_MAP"):
            import send_tripwire
            send_tripwire.check("fansly.create_post")
        # scheduledFor is MILLISECONDS here (seconds in the message lane): a seconds value reads as 1970 and posts immediately
        text = _guard_outbound(text)
        wall_id = self._main_wall_id()
        if not wall_id:
            raise FanslyAPIError(
                "Cannot create a Fansly post: the account exposes no wall to "
                "post to (POST /post requires wallIds).")
        media_files = list(media_files or [])
        if media_files:
            # Wall-post whitelist/pricing is uncaptured: guessing risks publishing paid media free to everyone
            raise FanslyAPIError(
                "Attaching media to a Fansly post is not wired yet — the "
                "post-side grant shape is uncaptured. Post text only.")
        body: dict[str, Any] = {
            "content": text or "",
            "fypFlags": 0,
            "inReplyTo": None,
            "quotedPostId": None,
            "attachments": [],
            "scheduledFor": int(float(scheduled_for) * 1000) if scheduled_for else 0,
            "expiresAt": 0,
            "postReplyPermissionFlags": [],
            "pinned": 0,
            "wallIds": [wall_id],
            "pinWallIds": [],
        }
        # _request already unwraps {success, response}: reading "response" again yields {} and the caller gets id=None, a live post nobody can delete
        post = self._request("POST", "/post", json_body=body) or {}
        post = post if isinstance(post, dict) else {}
        # A scheduled create omits the id (surfaces as postId in the queue): don't invent one
        pid = post.get("id")
        return {"success": True, "id": str(pid) if pid else None,
                "scheduled": bool(body["scheduledFor"])}

    create_post.platform_blocked_branches = {
        "media": "media files, a media folder, preview media or a price: the wall-post grant shape is uncaptured",
        "save_for_later": "saving a draft post for later is not supported on this platform",
        "expire_days": "post expiration is not supported on this platform",
    }

    def delete_post(self, post_id: str | int, **_ignored: Any) -> dict:
        # On a scheduled post this 422s (code 99): use cancel_scheduled
        self._request("POST", f"/post/{post_id}/delete")
        return {"success": True}

    def cancel_scheduled(self, post_id: str | int, **_ignored: Any) -> dict:
        # Alias: the relay's message-queue cancel reaches this with a post id; a scheduled broadcast cancels only through cancel_scheduled_mass_message
        self._request("POST", f"/post/scheduled/{post_id}/cancel")
        return {"success": True}

    def add_user_to_list(self, list_id: str | int, user_id: str | int,
                         **_ignored: Any) -> dict:
        self.add_users_to_lists({list_id: [user_id]})
        return {"success": True}

    def add_users_to_lists(self, users_by_list: dict[str, list[int]],
                           **_ignored: Any) -> dict[str, list[str]]:
        sent = {str(lid): [str(u) for u in users] for lid, users in users_by_list.items()}
        echoed = self._request("POST", "/lists/commands", json_body={"listCommands": [
            {"type": 1, "listItem": {"id": uid, "listId": lid}}
            for lid, uids in sent.items() for uid in uids]})
        if not isinstance(echoed, list):
            raise FanslyAPIError(f"POST /lists/commands echoed {type(echoed).__name__}, not the command array")
        out: dict[str, list[str]] = {lid: [] for lid in sent}
        for cmd in echoed:
            item = cmd.get("listItem") or {}
            if cmd.get("type") == 1 and str(item.get("listId")) in out:
                out[str(item["listId"])].append(str(item["id"]))
        return out

    def remove_user_from_list(self, list_id: str | int, user_id: str | int,
                              **_ignored: Any) -> dict:
        # Add and remove take DIFFERENT payloads: the add shape sent for a remove is accepted and silently does nothing
        lid, uid = str(list_id), str(user_id)
        echoed = self._request("POST", "/lists/commands", json_body={"listCommands": [
            {"type": 2, "listId": lid, "itemIds": [uid]}]})
        if not isinstance(echoed, list) or not any(
                isinstance(c, dict) and c.get("type") == 2 and str(c.get("listId")) == lid
                and uid in [str(i) for i in c.get("itemIds") or []] for c in echoed):
            raise FanslyAPIError(f"POST /lists/commands echoed no remove of {uid} from list {lid}")
        return {"success": True}

    def create_list(self, name: str, description: str = "",
                    **_ignored: Any) -> dict:
        row = self._request("POST", "/lists", json_body={
            "label": name, "description": description or ""}) or {}
        row = row if isinstance(row, dict) else {}
        return {"id": str(row["id"]) if row.get("id") else None,
                "name": row.get("label") or name}

    def get_lists(self, **_ignored: Any) -> dict:
        rows = self._request("GET", "/lists/account",
                             params={"itemId": ""}) or []
        rows = rows if isinstance(rows, list) else []
        return {"list": [{"id": str(r.get("id")), "name": r.get("label") or ""}
                         for r in rows if isinstance(r, dict) and r.get("id")],
                "hasMore": False}

    def _account_list_ids(self) -> set[str]:
        lists = self._request("GET", "/lists/account", params={"itemId": ""})
        if not isinstance(lists, list) or not all(
                isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] for r in lists):
            raise FanslyAPIError(f"GET /lists/account answered {lists!r}, not the account's lists")
        return {r["id"] for r in lists}

    def list_users_in(self, list_id: str | int, limit: int = 50, offset: int = 0,
                      query: str | None = None) -> dict:
        lid = str(list_id)
        if not lid.isdigit() or limit != self.LIST_PAGE or offset or query is not None:
            raise FanslyUnsupported(f"list_users_in({list_id!r}, limit={limit}, offset={offset}, query={query!r}): "
                                    "only one 50-row first page of a created list was observed",
                                    reason="platform_lacks:list_users_in")
        if lid not in self._account_list_ids():
            raise relay_shim.ListGone(f"list {lid} is not on Fansly")
        rows = self._request("GET", "/lists/itemsnew", params={"listId": lid, "limit": "50", "sortMode": "3"})
        if not isinstance(rows, list) or not all(
                isinstance(r, dict) and r.get("type") == 1 and isinstance(r.get("id"), str) and r["id"].isdigit()
                for r in rows):
            raise FanslyAPIError(f"GET /lists/itemsnew for list {lid} answered a row that is not a member")
        return {"list": [{"id": r["id"]} for r in rows], "hasMore": len(rows) >= self.LIST_PAGE}

    def rename_list(self, list_id: str | int, label: str) -> dict:
        lid = str(list_id)
        if not lid.isdigit():
            raise FanslyUnsupported(f"rename_list({list_id!r}): only a created list's numeric id was observed",
                                    reason="platform_lacks:rename_list")
        echo = self._request("POST", "/lists/edit", json_body={
            "id": lid, "accountId": self.user_id, "pos": None, "type": 1, "label": label})
        if not (isinstance(echo, dict) and str(echo.get("id")) == lid and echo.get("label") == label):
            raise FanslyAPIError(f"POST /lists/edit echoed {echo!r}, not list {lid} labelled {label!r}")
        return {"id": lid, "name": label}

    def delete_list(self, list_id: str | int, **_ignored: Any) -> dict:
        lid = str(list_id)
        if not lid.isdigit():
            raise FanslyUnsupported(f"delete_list({lid!r}): platform_lacks:delete_list (not a Creator list)",
                                    reason="platform_lacks:delete_list")
        if lid not in self._account_list_ids():
            raise relay_shim.ListGone(f"list {lid} is not on Fansly")
        out = self._request("POST", "/lists/remove", json_body={"listId": lid})
        if out is not None:
            raise FanslyAPIError(f"POST /lists/remove answered {type(out).__name__}, not null")
        return {"success": True}

    def block_user(self, user_id: str | int, **_ignored: Any) -> dict:
        uid = str(user_id)
        state = self._request("GET", "/ignore", params={"noAggregation": "true"})
        if not _observed_ignore_state(state):
            raise FanslyUnsupported(f"block_user: GET /ignore answered an unobserved block state {state!r}",
                                    reason="platform_lacks:block_user")
        if any(entry["ignoredId"] == uid for entry in state["ignoring"]):
            return {"success": True}
        echo = self._request("POST", "/account/ignore", json_body={"ignoredId": uid, "ignoreFlags": 2})
        if not (isinstance(echo, dict) and str(echo.get("ignoredId")) == uid and echo.get("ignoreFlags") == 2):
            raise FanslyAPIError(f"POST /account/ignore echoed {echo!r}, not a block of {uid}")
        return {"success": True}


    @platform_unsupported("Fansly has no message pinning")
    def pin_message(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_unsupported("Fansly has no message pinning")
    def unpin_message(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_unsupported("Fansly vault media cannot be deleted",
                          returns={"success": False})
    def hide_vault_media(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_unsupported("Fansly has no vault hash lookup", returns=None)
    def vault_media_lookup_hash(self, *_a: Any, **_k: Any) -> None: ...

    @platform_unsupported("Fansly stories cannot be created from the web API",
                          returns={"success": False})
    def post_story_from_url(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_unsupported("Fansly stories are not creatable, so none exist",
                          returns={"success": False})
    def delete_story(self, *_a: Any, **_k: Any) -> dict: ...


    @platform_unsupported(
        "Fansly reports subscriber TOTALS only, with no per-day series; "
        "synthesising one would be invented analytics")
    def subscribers_chart(self, *_a: Any, **_k: Any) -> dict: ...


    # Include/exclude differ by a trailing +1 (30000/30001): inverting it blasts the audience meant to be suppressed; a mass send is unrecallable
    _BROADCAST_GROUP_TYPE = 3
    _BROADCAST_GROUP_FLAGS = 32
    _LISTS_SERVICE_ID = 30
    RECIPIENT_INCLUDE_LIST = _LISTS_SERVICE_ID * 1000
    RECIPIENT_EXCLUDE_LIST = _LISTS_SERVICE_ID * 1000 + 1

    def _broadcast_group(self, *, include_lists: list, exclude_lists: list,
                         tier_id: Any = None) -> str:
        recipients = [{"recipientId": str(i),
                       "type": self.RECIPIENT_INCLUDE_LIST}
                      for i in include_lists]
        recipients += [{"recipientId": str(i),
                        "type": self.RECIPIENT_EXCLUDE_LIST}
                       for i in exclude_lists]
        if not recipients:
            raise FanslyAPIError(
                "A broadcast needs at least one recipient list — a group with "
                "no audience is not a safe thing to guess the meaning of.")
        metadata = ""
        if tier_id:
            metadata = _json.dumps(
                {"4": _json.dumps({"subscriptionTierId": str(tier_id)},
                                  separators=(",", ":"))},
                separators=(",", ":"))
        body = {
            "type": self._BROADCAST_GROUP_TYPE,
            "groupFlags": self._BROADCAST_GROUP_FLAGS,
            "groupFlagsMetadata": metadata,
            "users": [{"userId": str(self.session.account_id),
                       "permissionFlags": 65535}],
            "recipients": recipients,
            "lastMessage": None,
            "userSettings": None,
        }
        group = self._request("POST", "/group", json_body=body) or {}
        gid = group.get("id") if isinstance(group, dict) else None
        if not gid:
            raise FanslyAPIError(
                "POST /group accepted the broadcast group but returned no id.")
        return str(gid)

    def _mass_broadcast(self, method: str, text: str, args: dict,
                        before_broadcast: Callable[[str], str | None]) -> dict:
        if _os.environ.get("OI_CELL_MAP"):
            import send_tripwire
            send_tripwire.check(f"fansly.{method}")
        from side_effect_gate import broadcast_branch_refusal, scheduled_for_ms
        # Read before the Branch check: a date that lapses in between then refuses rather than sending now.
        when = scheduled_for_ms(args.get("scheduled_date")) or 0
        if reason := broadcast_branch_refusal(args, None, method=method):
            raise FanslyUnsupported(f"{method}: {reason}", reason=reason)
        text = _guard_outbound(text)
        try:
            before = self.scheduled_broadcast_ids() if when else {}
            group_id = self._broadcast_group(include_lists=list(args["user_lists"]), exclude_lists=[])
            if reason := before_broadcast(group_id):
                raise FanslyUnsupported(f"{method}: {reason}", reason=reason)
        except FanslyUnsupported:
            raise
        except Exception as e:
            raise FanslyBroadcastPreparationFailed(
                f"{method} preparation failed: {e!r}", getattr(e, "response", None)) from e
        if when and scheduled_for_ms(args.get("scheduled_date")) is None:
            reason = f"platform_lacks:{method}:scheduled_date"
            raise FanslyUnsupported(f"{method}: {reason}", reason=reason)
        self.send_message(group_id, text, _broadcast=True, _scheduled_for_ms=when)
        if not when:
            return {"success": True, "groupId": group_id, "id": None}
        new = [i for i, row in self.scheduled_broadcast_ids().items() if i not in before and row == (group_id, when)]
        if len(new) != 1:
            raise FanslyAPIError(f"{method}: {len(new)} new scheduled rows for group {group_id} at {when}, not one")
        return {"success": True, "groupId": group_id, "id": new[0]}

    def send_mass_message(self, text: str = "", *, user_lists: Any = None, included_users: Any = None,
                          excluded_users: Any = None, excluded_user_lists: Any = None, price: Any = 0,
                          locked_text: bool = False, media_files: Any = None, previews: Any = None,
                          tagged_users: Any = None, giphy_id: str | None = None, filters: Any = None,
                          online_only: bool = False,
                          _before_broadcast: Callable[[str], str | None]) -> dict:
        args = {k: v for k, v in locals().items() if k not in ("self", "text", "_before_broadcast")}
        return self._mass_broadcast("send_mass_message", text, args, _before_broadcast)

    def schedule_mass_message(self, text: str = "", *, user_lists: Any = None, included_users: Any = None,
                              excluded_users: Any = None, excluded_user_lists: Any = None, price: Any = 0,
                              locked_text: bool = False, media_files: Any = None, previews: Any = None,
                              tagged_users: Any = None, giphy_id: str | None = None, filters: Any = None,
                              online_only: bool = False, scheduled_date: str | None = None,
                              save_for_later: bool = False,
                              _before_broadcast: Callable[[str], str | None]) -> dict:
        args = {k: v for k, v in locals().items() if k not in ("self", "text", "_before_broadcast")}
        return self._mass_broadcast("schedule_mass_message", text, args, _before_broadcast)

    def cancel_scheduled_mass_message(self, queue_id: str | int) -> dict:
        qid = str(queue_id)
        row = self._request("POST", f"/message/broadcast/scheduled/{qid}/cancel")
        if not _cancelled_row(row, qid):
            raise FanslyAPIError(f"cancel_scheduled_mass_message: the cancel answered {row!r}, not row {qid} at status 3")
        rows = self._scheduled_rows()
        if any(_row_status(r) is None or not isinstance(r.get("id"), str) or not r["id"] for r in rows):
            raise FanslyAPIError(f"cancel_scheduled_mass_message: malformed scheduled read for {qid}")
        left = [r for r in rows if r["id"] == qid]
        if not all(_cancelled_row(r, qid) for r in left):
            raise FanslyAPIError(f"cancel_scheduled_mass_message: the scheduled read still holds {qid}: {left!r}")
        return {"success": True}

    @platform_blocked("needs an expired subscription to capture",
                      returns={"list": [], "hasMore": False})
    def recent_expired_subscribers(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_blocked("resubscribe moves money — needs a payment method")
    def resubscribe_user(self, *_a: Any, **_k: Any) -> dict: ...

    def delete_promo(self, promo_id: str | int, **_ignored: Any) -> dict:
        # No delete verb: a gift code is disabled by re-POSTing the whole object with status 2
        codes = self._request("GET", "/subscriptions/giftcodes") or []
        cur = next((g for g in codes if isinstance(g, dict)
                    and str(g.get("id")) == str(promo_id)), None)
        if not cur:
            return {"success": False, "skipped": "not-found"}
        self._request("POST", "/subscriptions/giftcodes",
                      json_body={**cur, "status": 2})
        return {"success": True}

    def _first_plan(self) -> dict | None:
        tiers = self._request("GET", "/subscriptions/tiers") or []
        for t in tiers if isinstance(tiers, list) else []:
            for p in (t.get("plans") or []):
                if p.get("status") == 1 and p.get("id"):
                    return {**p, "tierId": t.get("id"), "tierName": t.get("name")}
        return None

    def create_promo(self, *, subscribe_counts: int = 1, subscribe_days: int = 30,
                     discount: int | None = None, message: str = "",
                     type: str | list[str] = "new", price: float | None = None,
                     finish_days: int | None = None) -> dict:
        if type != "new":
            raise FanslyUnsupported(f"create_promo: platform_lacks:promotion_type (type={type!r}); "
                                    "a Fansly gift code is for new subscribers only",
                                    reason="platform_lacks:promotion_type")
        if finish_days is not None:
            raise FanslyUnsupported("create_promo: finish_days is not on a Fansly gift code")
        if int(subscribe_counts) == 0:
            raise FanslyUnsupported("create_promo: unlimited claims (subscribe_counts=0) are not on a Fansly gift code")
        if discount is None:
            raise ValueError("create_promo requires discount (integer percent 1-100)")
        pct = max(1, min(int(discount), 100))
        plan = self._first_plan()
        if not plan:
            raise FanslyAPIError("Cannot create a Fansly promo: the account has "
                                 "no active subscription plan (create a tier first).")
        full = int(plan.get("price") or 0)
        promo_price = int(round(full * (100 - pct) / 100.0))
        created = self._request("POST", "/subscriptions/giftcodes", json_body={
            "id": "", "label": message or "", "planId": str(plan["id"]),
            "price": promo_price, "duration": int(subscribe_days),
            "maxUses": int(subscribe_counts), "newSubscribersOnly": 1,
            "startsAt": 0, "endsAt": 0,
        }) or {}
        return {
            "id": str(created.get("id") or ""),
            "price": (created.get("price") or 0) / 1000.0,
            "subscribeCounts": created.get("maxUses"),
            "subscribeDays": created.get("duration"),
            "message": created.get("label") or "",
            "isFinished": created.get("status") != 1,
            "canClaim": created.get("status") == 1,
            "claimsCount": created.get("uses") or 0,
            "fanslyGiftCode": {"code": created.get("code"), "planId": created.get("planId"),
                               "tierId": plan.get("tierId"),
                               "link": f"https://fansly.com/subscriptions/giftcode/{created.get('code')}"
                               if created.get("code") else None},
        }

    @platform_blocked("post likes are out of go-live scope (YAGNI)",
                      returns={"success": False, "skipped": "not-wired"})
    def like_post(self, *_a: Any, **_k: Any) -> dict: ...

    @platform_unsupported("Fansly has no server-side message template store")
    def message_templates(self, *_a: Any, **_k: Any) -> None: ...

    @platform_unsupported("Fansly has no OnlyFans settings object; the follow-rule mirror waits for a paid-subscribe capture")
    def my_settings(self, *_a: Any, **_k: Any) -> None: ...

    def _group_for_send(self, chat_id: str | int) -> str:
        # A send to a fan with no DM thread mints a group (POST /group): a fan id as groupId 500s. Reads must not mint
        chat_id = str(chat_id)
        found = self.group_for(chat_id, scan=False)
        if found:
            return found
        # Re-scan the WHOLE listing before minting: find_group_with only covers the 100 newest, an older thread would get a duplicate
        existing = self.find_group_with(chat_id, scan_limit=10_000)
        if existing:
            return self._remember_group(chat_id, existing)
        created = self.create_group(chat_id)
        if not created:
            raise FanslyAPIError(
                f"Fansly accepted POST /group for fan {chat_id} but returned "
                f"no group id, so there is no thread to send into."
            )
        log.info("fansly: minted DM group %s for fan %s (first message)",
                 created, chat_id)
        return self._remember_group(chat_id, created)

    def _remember_group(self, fan_id: str, group_id: str) -> str:
        self._known_group_ids.add(group_id)
        self._fan_to_group[fan_id] = group_id
        self._group_to_fan[group_id] = fan_id
        return group_id

    def _as_group_id(self, chat_id: str | int) -> str:
        return self.group_for(chat_id) or str(chat_id)

    def group_for(self, chat_id: str | int, *, scan: bool = True) -> str | None:
        chat_id = str(chat_id)
        if chat_id in self._known_group_ids:
            return chat_id
        mapped = self._fan_to_group.get(chat_id)
        if mapped:
            return mapped
        if not scan:
            return None
        resolved = self.find_group_with(chat_id)
        return self._remember_group(chat_id, resolved) if resolved else None


_BLOCKED, _UNSUPPORTED = "blocked", "unsupported"
_STATS = (_BLOCKED, "Fansly stats read not captured")
_PROFILE = (_BLOCKED, "Fansly profile or account setting not captured")
_LABELS = (_BLOCKED, "Fansly post labels not captured")
_RELEASE = (_BLOCKED, "Fansly release forms not captured")
_POSTS = (_BLOCKED, "Fansly post action or read not captured")
_LINKS = (_BLOCKED, "Fansly tracking links, trials and promotions not captured")
_CHAT = (_BLOCKED, "Fansly chat action not captured")
_OF_SEND = (_UNSUPPORTED, "Fansly sends through send_message; OnlyFans's prepare/post/schedule split is not mapped")
_LISTS = (_BLOCKED, "Fansly list read or setting not captured")
_STORIES = (_BLOCKED, "Fansly story read or setting not captured")
_STREAMS = (_BLOCKED, "Fansly livestreams not captured")
_SUBS = (_BLOCKED, "Fansly subscription tiers and bundles not captured")
_PAYOUTS = (_BLOCKED, "Fansly payouts not captured")
_FANS = (_BLOCKED, "Fansly fan roster, media or search read not captured")
_NO_PIN = (_UNSUPPORTED, "Fansly has no message pinning")
_NO_STORY_WRITE = (_UNSUPPORTED, "Fansly stories cannot be created from the web API")
_OF_UPLOAD = (_UNSUPPORTED, "OnlyFans upload-claim pipeline; Fansly uploads through upload_media")

UNBUILT: dict[str, tuple[str, str]] = {
    "unblock_user": (_BLOCKED, "unblock not captured"),
    "search_users": (_BLOCKED, "username search not captured"),
    "unsend_mass_message": (_BLOCKED, "delivered-broadcast delete not captured"),
    "restrict_user": (_UNSUPPORTED, "Fansly has no restrict"),
    "unrestrict_user": (_UNSUPPORTED, "Fansly has no restrict"),
    "search_chat": (_UNSUPPORTED, "Fansly has no in-thread message search"),
    "set_subscription_discount": (_UNSUPPORTED, "Fansly has no per-fan subscription discount"),
    "delete_chat": (_UNSUPPORTED, "no capture or bundle note names a Fansly chat delete"),
    "chat_media": (_BLOCKED, "chat media gallery not captured"),
    "transactions": (_BLOCKED, "Fansly per-sale feed unproven; the earnings capture holds aggregates only"),
    "payout_balances": (_BLOCKED, "Fansly wallet balance unit and shape unproven; no non-zero wallet seen"),
    "earnings_chart": (_BLOCKED, "Fansly earnings aggregates captured; category map and paging unproven; no Fansly caller"),
    "queued_message": (_BLOCKED, "no single-row GET; its only caller is the queued-message edit, graded I"),
    "edit_queued_message": (_BLOCKED, "Fansly scheduled-broadcast edit not captured"),
    "mass_message_buyers": (_BLOCKED, "no buyers in broadcast stats; a priced broadcast needs a Proof purchase"),
    **dict.fromkeys(("bookmarks_all", "campaign_claimers", "campaigns_chart", "campaigns_stats", "chargebacks",
                     "chargebacks_chart", "chargebacks_ratio", "fans_activity", "messages_chart",
                     "my_profile_stats", "my_start_date", "my_stats_overview", "my_stats_top_posts",
                     "notification_settings", "offer_claims", "payout_invoice", "payouts_chart", "promotions_chart",
                     "promotions_stats", "qr_views", "referral_payouts", "referrals", "referrals_balance",
                     "referrals_chart", "sessions", "social_buttons", "social_media_providers", "stats_top",
                     "stories_chart", "stories_top", "story_viewers", "streaks", "streaks_top", "stream_blocked_users",
                     "stream_viewers", "streams_chart", "streams_top", "subscribers_latest", "subscribers_top",
                     "today_activity", "trials_chart", "trials_stats"), _STATS),
    **dict.fromkeys(("add_social_button", "add_users_link", "close_all_sessions", "countries", "create_guest",
                     "delete_social_button", "delete_users_link", "patch_notification_settings",
                     "patch_security_settings", "put_security_settings", "set_reply_on_subscribe", "update_profile",
                     "users_links"), _PROFILE),
    **dict.fromkeys(("create_label", "labels", "sort_labels"), _LABELS),
    **dict.fromkeys(("release_form_mentions", "release_forms", "toggle_release_form"), _RELEASE),
    **dict.fromkeys(("archive_post", "comment_on_post", "edit_post", "pin_post", "post_comments", "post_stats",
                     "post_users", "posts_chart", "posts_top", "publish_schedule", "save_queued_post",
                     "schedules_later_chat", "schedules_later_post", "search_posts", "tagged_friend_users",
                     "unlike_post", "unpin_post"), _POSTS),
    **dict.fromkeys(("create_tracking_link", "create_trial_link", "delete_tracking_link", "delete_trial_link",
                     "finish_promo", "promotions", "share_campaign_stats", "share_trial_stats", "tracking_links",
                     "tracking_links_shared_with_me", "tracking_links_sorted", "trial_links", "trial_links_sorted",
                     "trials_shared_with_me", "unshare_campaign_stats", "add_link_claimers_to_list"), _LINKS),
    **dict.fromkeys(("bookmark_message", "hide_message", "mute_chat", "unmute_chat", "unlike_message", "hide_chat",
                     "unhide_chat"), _CHAT),
    **dict.fromkeys(("post_message", "prepare_message", "schedule_message"), _OF_SEND),
    **dict.fromkeys(("clear_list", "get_list", "list_posts_in", "set_list_pinned_to_chat"), _LISTS),
    **dict.fromkeys(("highlight", "my_stories_archive", "stories_feed", "user_highlights", "user_stories",
                     "settings_story", "patch_story_settings"), _STORIES),
    **dict.fromkeys(("block_stream_viewer", "reset_stream_key", "schedule_stream", "streams_feed",
                     "unblock_stream_viewer", "user_streams"), _STREAMS),
    **dict.fromkeys(("create_bundle", "delete_bundle", "edit_bundle", "subscription_bundles", "update_subscription"), _SUBS),
    **dict.fromkeys(("earning_stats", "payout_check_receive", "payout_requests", "request_payout",
                     "update_withdrawal_period"), _PAYOUTS),
    **dict.fromkeys(("performers_search", "user_photos", "user_videos", "following"), _FANS),
    **dict.fromkeys(("unpin_all_messages",), _NO_PIN),
    **dict.fromkeys(("create_story", "post_story"), _NO_STORY_WRITE),
    **dict.fromkeys(("upload_claim", "materialize_via_message", "materialize_to_vault"), _OF_UPLOAD),
}


def _marked(name: str, verdict: str, reason: str):
    def stub(self, *_a: Any, **_k: Any) -> Any: ...
    stub.__name__ = stub.__qualname__ = name
    return (platform_blocked if verdict == _BLOCKED else platform_unsupported)(reason)(stub)


for _name, (_verdict, _reason) in UNBUILT.items():
    if hasattr(FanslyShimClient, _name):
        raise RuntimeError(f"UNBUILT marks {_name}, which FanslyShimClient defines")
    setattr(FanslyShimClient, _name, _marked(_name, _verdict, _reason))
