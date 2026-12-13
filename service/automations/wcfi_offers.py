from __future__ import annotations

import json
import logging
import math
import random
import re
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import or_, select

import permission_cache
import read_cache
from db.engine import get_session
from db.models import Fan, Message, VaultFolder, VaultFolderItem, VaultItem, VaultSend
from jsonsafe import load_dict

from .wcfi_decide import CloseReason


log = logging.getLogger("of-relay.automation.wcfi_offers")

STATE_KEY = "_welcome_close"
PENDING_KEY = "_welcome_close_pending"
OFFERS_MAX = 6
FOLDERS_MAX = 6
PICK_MAX = 3
PRICES_MAX = 4
LABEL_MAX = 40
CAPTION_MAX = 500
PRICE_MIN_USD, PRICE_MAX_USD = 3, 200
DEFAULT_PRICES = [95, 145]
_REF = re.compile(r"^(vf|of):[1-9][0-9]{0,17}$")
_CHUNK = 500


class Offer(NamedTuple):
    label: str
    refs: tuple[str, ...]
    caption: str
    explicit: bool = False


def _refs_of(row: dict) -> Any:
    return row["refs"] if "refs" in row else [row.get("ref")]


def _refs_ok(refs: Any) -> bool:
    return (isinstance(refs, list) and 1 <= len(refs) <= FOLDERS_MAX and len(set(map(str, refs))) == len(refs)
            and all(isinstance(r, str) and _REF.match(r) for r in refs))


def _offer_errors(i: int, row: Any) -> dict[str, str]:
    at = f"closing_offers[{i}]"
    if not isinstance(row, dict):
        return {at: "must be an object"}
    errors: dict[str, str] = {}
    label, caption = row.get("label"), row.get("caption", "")
    if not isinstance(label, str) or not label.strip() or len(label.strip()) > LABEL_MAX:
        errors[f"{at}.label"] = f"1 to {LABEL_MAX} characters"
    if not _refs_ok(_refs_of(row)):
        errors[f"{at}.refs"] = f"1 to {FOLDERS_MAX} different vault folders (vf:<id>) or OF lists (of:<id>)"
    if caption is not None and (not isinstance(caption, str) or len(caption) > CAPTION_MAX):
        errors[f"{at}.caption"] = f"text, at most {CAPTION_MAX} characters"
    if "explicit" in row and not isinstance(row["explicit"], bool):
        errors[f"{at}.explicit"] = "true or false"
    return errors


def validate_offers(raw: Any) -> dict[str, str]:
    if not isinstance(raw, list):
        return {"closing_offers": "must be a list"}
    if len(raw) > OFFERS_MAX:
        return {"closing_offers": f"at most {OFFERS_MAX} offers"}
    errors: dict[str, str] = {}
    for i, row in enumerate(raw):
        errors.update(_offer_errors(i, row))
    labels = [r["label"].strip().lower() for r in raw if isinstance(r, dict) and isinstance(r.get("label"), str)]
    if len(set(labels)) != len(labels):
        errors["closing_offers"] = "labels must be different"
    return errors


def offers_of(raw: Any) -> list[Offer]:
    if not isinstance(raw, list):
        return []
    out: list[Offer] = []
    seen: set[str] = set()
    for i, row in enumerate(raw):
        if _offer_errors(i, row):
            continue
        label = row["label"].strip()
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        out.append(Offer(label, tuple(_refs_of(row)), (row.get("caption") or "").strip(),
                         row.get("explicit") is True))
        if len(out) == OFFERS_MAX:
            break
    return out


def _whole_usd(v: Any) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return PRICE_MIN_USD <= v <= PRICE_MAX_USD and v == int(v)


def validate_prices(raw: Any) -> dict[str, str]:
    if not isinstance(raw, list):
        return {"closing_prices": "must be a list of dollar prices"}
    if len(raw) > PRICES_MAX:
        return {"closing_prices": f"at most {PRICES_MAX} prices"}
    if not all(_whole_usd(v) for v in raw):
        return {"closing_prices": f"whole dollars, ${PRICE_MIN_USD} to ${PRICE_MAX_USD}"}
    if len({int(v) for v in raw}) != len(raw):
        return {"closing_prices": "prices must be different"}
    return {}


def prices_of(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(int(v) * 100 for v in raw if _whole_usd(v)))[:PRICES_MAX]


def price_arm(prices_cents: list[int], fan_id: int) -> int | None:
    if not prices_cents:
        return None
    return random.Random(f"close-price:{int(fan_id)}").choice(sorted(prices_cents))


def choose_media(ids: list[int], groups: list[list[int]], gone: set[int], seed: str) -> list[int]:
    from .full_ai_sell import expand_owned
    out_of = expand_owned(gone, groups)
    group_of = {int(m): i for i, g in enumerate(groups) for m in g}
    left, seen = [], set()
    for mid in sorted(set(ids)):
        g = group_of.get(mid, ("solo", mid))
        if mid in out_of or g in seen:
            continue
        seen.add(g)
        left.append(mid)
    return sorted(random.Random(seed).sample(left, min(PICK_MAX, len(left))))


async def folder_media(account_id: str, ref: str) -> list[int]:
    kind, _, raw_id = ref.partition(":")
    fid = int(raw_id)
    tables = ("vault_items", "vault_folders", "vault_folder_items") if kind == "vf" else ("vault_items",)
    key = ("wcfi_folder_media", str(account_id), ref)
    hit, cached = read_cache.get(tables, key, ttl_s=permission_cache.TTL_S)
    if hit:
        return list(cached)
    st = read_cache.stamp(tables)
    live = (VaultItem.account_id == str(account_id), VaultItem.removed_at.is_(None),
            VaultItem.kind.in_(("photo", "video")))
    async with get_session() as s:
        if kind == "vf":
            out = [int(m) for m in (await s.execute(
                select(VaultItem.media_id)
                .join(VaultFolderItem, (VaultFolderItem.account_id == VaultItem.account_id)
                      & (VaultFolderItem.media_id == VaultItem.media_id))
                .join(VaultFolder, VaultFolder.id == VaultFolderItem.folder_id)
                .where(*live, VaultFolderItem.folder_id == fid, VaultFolder.account_id == str(account_id),
                       VaultFolder.deleted_at.is_(None)))).scalars()]
            read_cache.store(tables, key, tuple(out), st)
            return out
        rows = (await s.execute(select(VaultItem.media_id, VaultItem.of_folder_ids).where(
            *live, VaultItem.of_folder_ids.like(f"%{fid}%")))).all()
    out = []
    for mid, raw in rows:
        try:
            ids = json.loads(raw or "[]")
        except ValueError:
            continue
        if isinstance(ids, list) and any(str(x) == str(fid) for x in ids):
            out.append(int(mid))
    read_cache.store(tables, key, tuple(out), st)
    return out


async def dupe_groups(account_id: str) -> list[list[int]]:
    import vault_dupes
    res = await vault_dupes.find_duplicates(account_id, rehash=False)
    return [[int(m["media_id"]) for m in (c["original"], *c["dupes"])] for c in res["clusters"]]


async def sent_media(account_id: str, fan_id: int, *, exclude_message_ids: Collection[int] = ()) -> set[int]:
    messages = select(Message.media_ids).where(
        Message.account_id == str(account_id), Message.fan_id == int(fan_id),
        Message.direction == "out", Message.media_ids != "[]")
    sends = select(VaultSend.media_id).where(VaultSend.account_id == str(account_id), VaultSend.fan_id == int(fan_id))
    if exclude_message_ids:
        ids = [int(m) for m in exclude_message_ids]
        messages = messages.where(Message.message_id.notin_(ids))
        sends = sends.where(or_(VaultSend.message_id.is_(None), VaultSend.message_id.notin_(ids)))
    async with get_session() as s:
        rows = (await s.execute(messages)).scalars().all()
        out = {int(m) for m in (await s.execute(sends)).scalars()}
    for raw in rows:
        try:
            out |= {int(x) for x in json.loads(raw or "[]")}
        except (TypeError, ValueError):
            continue
    return out


async def gone_media(account_id: str, fan_id: int, *, exclude_message_ids: Collection[int] = ()) -> set[int]:
    import ownership
    owned = await ownership.owned_or_seen_media(account_id, int(fan_id))
    return owned | await sent_media(account_id, fan_id, exclude_message_ids=exclude_message_ids)


async def offer_media(account_id: str, fan_id: int, refs: tuple[str, ...], explicit: bool = False) -> list[int]:
    from . import wcfi_bundle
    try:
        ids = [m for ref in refs for m in await folder_media(account_id, ref)]
        ok = await wcfi_bundle.tease_items(account_id, ids, wcfi_bundle.tiers_of(explicit)) if ids else {}
        ids = [m for m in ids if m in ok]
        groups = await dupe_groups(account_id) if ids else []
    except Exception:  # noqa: BLE001 — unreadable folder or dupes: standard media, never an unchecked pick
        log.exception("offer folder unreadable account=%s refs=%s", account_id, refs)
        return []
    if not ids:
        return []
    return choose_media(ids, groups, await gone_media(account_id, fan_id),
                        f"offer:{account_id}:{int(fan_id)}:{','.join(refs)}")


ARMS = ("bundle", "offer", "standard")
TEASE_TIERS = ("sfw", "suggestive")
SELL_ARMS = ("sell", "control", "off")


def close_record(*, offer: str | None, price_cents: int, msg_id: int | None, at: datetime,
                 bundle: tuple[int, int] | None = None, arm: str = "standard",
                 media_ids: list[int] | None = None, close_reason: CloseReason, close_msg_n: int,
                 sell_arm: str = "off", sell_n: int = 0, sell_stop: str | None = None,
                 tiers: tuple[str, ...] = TEASE_TIERS, wide: list[int] | None = None, why: str = "",
                 rung: str | None = None) -> dict[str, Any]:
    return {"offer": offer, "price_cents": int(price_cents), "msg_id": None if msg_id is None else int(msg_id),
            "sent_at": at.isoformat(timespec="seconds"),
            "bundle": None if bundle is None else {"photos": int(bundle[0]), "videos": int(bundle[1])},
            "arm": arm, "media_ids": sorted(int(m) for m in media_ids or []), "close_reason": close_reason,
            "close_msg_n": int(close_msg_n), "sell_arm": sell_arm,
            "sell_n": int(sell_n), "sell_sent": 0, "sell_stop": sell_stop, "tiers": list(tiers),
            "wide": None if wide is None else sorted(int(m) for m in wide), "why": why,
            "rung": rung or rung_of(arm)}


def rung_of(arm: str) -> str:
    return "legacy" if arm == "standard" else arm


def _arm_of(v: dict) -> str:
    arm = v.get("arm")
    if arm in ARMS:
        return arm
    return "bundle" if isinstance(v.get("bundle"), dict) else "offer" if v.get("offer") else "standard"


def _media_of(v: dict) -> list[int] | None:
    raw = v.get("media_ids")
    if not isinstance(raw, list) or not raw:
        return None
    return sorted(int(m) for m in raw)


def _bundle_counts(raw: Any) -> tuple[int, int] | None:
    if not isinstance(raw, dict):
        return None
    try:
        return int(raw["photos"]), int(raw["videos"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def bundle_key(raw: Any) -> str | None:
    counts = _bundle_counts(raw)
    return None if counts is None else f"{counts[0]}+{counts[1]}"


def bundle_close(close: dict, recovered_message_id: str | None) -> tuple[tuple[int, int] | None, int | None]:
    raw = close.get("bundle")
    if close.get("arm") != "bundle" and not isinstance(raw, dict):
        return None, None
    mid = recovered_message_id or close.get("msg_id")
    return _bundle_counts(raw) or (0, 0), int(mid) if str(mid or "").isdigit() else None


def record(fan_id: int, v: Any) -> dict[str, Any] | None:
    if not isinstance(v, dict):
        return None
    try:
        msg = v.get("msg_id")
        return {"fan_id": int(fan_id), "offer": v.get("offer") or None, "price_cents": int(v["price_cents"]),
                "msg_id": None if msg is None else int(msg), "sent_at": v.get("sent_at"),
                "bundle": bundle_key(v.get("bundle")), "arm": _arm_of(v), "media_ids": _media_of(v),
                "sell_arm": v["sell_arm"] if v.get("sell_arm") in SELL_ARMS else "off",
                "sell_n": int(v.get("sell_n") or 0), "sell_sent": int(v.get("sell_sent") or 0),
                "sell_stop": v.get("sell_stop") or None}
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


async def bundle_media_by_fan(account_id: str, media: list[int], fans: set[int]) -> dict[int, frozenset[int]]:
    media_set = frozenset(media)
    out = {}
    async with get_session() as s:
        rows = (await s.execute(select(Fan.fan_id, Fan.custom_fields).where(
            Fan.account_id == str(account_id), Fan.fan_id.in_(fans)))).all()
        for fan_id, custom_fields in rows:
            close = record(fan_id, load_dict(custom_fields).get(STATE_KEY))
            if close and close["arm"] == "bundle" and close["price_cents"] > 0:
                if held := media_set.intersection(close["media_ids"] or []):
                    out[fan_id] = held
    return out


def _key(r: dict[str, Any]) -> tuple[int, int | None]:
    return r["fan_id"], r["msg_id"]


def _groups(recs: list[dict[str, Any]], paid: set[tuple[int, int]], key: str) -> list[dict[str, Any]]:
    out: dict[Any, dict[str, Any]] = {}
    for r in recs:
        g = out.setdefault(r[key], {"key": r[key], "sent": 0, "bought": 0, "cents": 0})
        g["sent"] += 1
        if _key(r) in paid:
            g["bought"] += 1
            g["cents"] += r["price_cents"]
    for g in out.values():
        g["buy_rate"] = round(g["bought"] / g["sent"], 4)
        g["usd_per_fan"] = round(g["cents"] / 100 / g["sent"], 2)
    return sorted(out.values(), key=lambda g: (-g["sent"], str(g["key"])))


def tally(recs: list[dict[str, Any]], paid: set[tuple[int, int]]) -> dict[str, Any]:
    return {"sent": len(recs), "bought": sum(1 for r in recs if _key(r) in paid),
            "arms": _groups(recs, paid, "arm"),
            "price_arms": _groups([r for r in recs if r["arm"] == "bundle"], paid, "price_cents"),
            "offers": _groups(recs, paid, "offer"), "bundles": _groups(recs, paid, "bundle"),
            "sell_arms": _groups(recs, paid, "sell_arm")}


_RECOVER_SLACK = timedelta(minutes=10)


def _ids(raw: str | None) -> list[int] | None:
    try:
        ids = json.loads(raw or "[]")
        return sorted(int(m) for m in ids) if isinstance(ids, list) else None
    except (TypeError, ValueError):
        return None


async def recover_msg(s, account_id: str, r: dict[str, Any]) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(r["sent_at"]))
    except (TypeError, ValueError):
        return None
    rows = (await s.execute(select(Message.message_id, Message.media_ids, Message.created_at).where(
        Message.account_id == str(account_id), Message.fan_id == r["fan_id"], Message.direction == "out",
        Message.is_unsent.is_(False), Message.price_cents == r["price_cents"],
        Message.created_at >= at - _RECOVER_SLACK, Message.created_at <= at + _RECOVER_SLACK))).all()
    exact = [(int(mid), created) for mid, raw, created in rows
             if r["media_ids"] is None or _ids(raw) == r["media_ids"]]
    if len(exact) != 1:
        return None
    r["msg_id"], created = exact[0]
    return created


async def results(account_id: str) -> dict[str, Any]:
    async with get_session() as s:
        raw = (await s.execute(
            select(Fan.fan_id, Fan.custom_fields).where(
                Fan.account_id == str(account_id),
                Fan.custom_fields.like(f'%"{STATE_KEY}"%')))).all()
        recs = [r for fid, cf in raw if (r := record(fid, load_dict(cf).get(STATE_KEY)))]
        for r in recs:
            if r["msg_id"] is None:
                await recover_msg(s, account_id, r)
        ids = sorted({r["msg_id"] for r in recs if r["msg_id"] is not None})
        paid: set[tuple[int, int]] = set()
        for i in range(0, len(ids), _CHUNK):
            paid |= {(int(f), int(m)) for f, m in (await s.execute(
                select(Message.fan_id, Message.message_id).where(
                    Message.account_id == str(account_id), Message.message_id.in_(ids[i:i + _CHUNK]),
                    Message.is_paid.is_(True)))).all()}
    return tally(recs, paid)
