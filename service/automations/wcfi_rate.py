from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import select

import inbound_describe
import run_slot
from db.engine import get_session
from db.models import Fan, Message
from jsonsafe import load_dict
from llm_client import LLMCapExceeded, LLMConfigError, LLMError, LLMKeyError
from of_coerce import json_list
from of_shapes import still_url
from side_effect_gate import burst_refusal
from vision import download_frames, shrink_data_url

from . import _jev, _language, wcfi_decide, wcfi_offers
from . import welcome_chatter_for_info as wc
from ._bubbles import _strip_html
from ._inbound import TURN_NEUTRAL_KINDS
from ._model_wait import freed_chat
from ._prompt_rules import NO_NARRATION_RULE
from ._router_jev import GateError
from .fan_state import fan_state, put_fan_state
from .rhythm import INLINE_MAX_S

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.rate")

STATE_KEY = "_welcome_rate"
TTL = timedelta(hours=48)
FLAG_PAUSE = timedelta(days=30)
_PIC_TRIES = 3
_PICS_PER_PASS = 4
_PIC_RETRY_GAP = timedelta(minutes=10)

RatingStatus = Literal["flagged", "skipped", "rated", "dropped"]

FLAG_TAG = "check pic"
PRICE_FLOOR_CENTS = 300
DESC_KEEP = 200
JEV_MODEL = "jev-1.14.0"
JEV_TIMEOUT_S = 30.0
JEV_HEADERS = {"TypeSafe-Danger-Zone-Images": "true"}
MINOR_MIN = 0.15
FLATTERING = ("huge", "big", "nice", "cute")
_NOT_PHOTO = ("video", "gif", "audio")

RATE_PIC: dict[str, Any] = {
    "instructions": (
        "A fan sent `photo` to an adult creator in a private chat; she offered to rate his dick. "
        "`description` is another model's read of the photo and `his_words` is what he wrote with it. "
        "Which ONE fits `photo`? Size is how it looks in the photo, not a measurement."),
    "criteria": {
        "huge": "A real photo of an adult man's penis that looks very large",
        "big": "A real photo of an adult man's penis that looks bigger than average",
        "nice": "A real photo of an adult man's penis of about average size",
        "cute": "A real photo of an adult man's penis that looks smaller than average",
        "not_dick_pic": "No penis in the photo: his face, body, an outfit, an object, a meme, a screenshot or a place",
        "other_person": "A penis, but the photo also shows another person, is a photo of a screen, porn or "
                        "someone else's picture, or is clearly not him",
        "minor_or_unclear": "Anyone in the photo could be under 18, a child is anywhere in frame, or it is too "
                            "dark, blurry or cropped to tell what or who it is",
    },
}
BUCKETS = tuple(RATE_PIC["criteria"])

BUCKET_LINES = {
    "huge": "it's huge: be properly impressed, rate it 10/10",
    "big": "it's big: be really into it, rate it 9/10",
    "nice": "it's a really nice one: be into it, rate it 8 or 9/10",
    "cute": "keep it sweet and confident, it's cute and you'd have fun with it, rate it 8/10; never call it "
            "small or anything close",
}
RATE_SYSTEM = (
    "{persona}\n"
    "He just sent you a pic of his dick because you offered to rate it. Write your rating the way you'd text "
    "it to him.\n"
    "- 200 to 300 characters in total.\n"
    "- 3 to 5 short lines, each on its own line; no bullets, no numbering.\n"
    "- react first, then one or two lines on the specific things you like (from WHAT YOU SEE), then your score.\n"
    "- flattering and flirty: {bucket_line}.\n"
    "- explicit is fine, he asked for it; never mention anything awkward in the pic.\n"
    "- don't offer or sell anything, no prices, no discounts, no PPV.\n"
    "- 100% human, never a bot or an assistant.\n"
    "{narration}"
    "{guardrail}\n\n"
    "Your reply is ONLY the message text — no JSON, quotes, or metadata."
)
RATE_USER = ("WHAT YOU SEE (from his photo): {desc}\n"
             "WHAT HE WROTE WITH IT: {words}\n\n"
             "Write your rating now.")


def state_of(f) -> dict:
    return fan_state(f, STATE_KEY)


def opener_rated(f) -> bool:
    return bool(fan_state(f, wcfi_decide.OPENER_KEY).get("rated_at"))


def active(st: dict) -> bool:
    return bool(st.get("close_at")) and not st.get("done_at")


def parse_iso(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if isinstance(v, str) and v else None
    except ValueError:
        return None


def now_iso() -> str:
    return datetime.utcnow().isoformat()


def bucket_of(choice: str, probs: dict[str, float]) -> str:
    if choice not in BUCKETS:
        raise GateError(f"choice not offered: {choice!r}")
    try:
        minor = float(probs["minor_or_unclear"])
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise GateError("invalid minor_or_unclear probability") from e
    if not 0.0 <= minor <= 1.0:
        raise GateError("minor_or_unclear probability out of range")
    if choice == "minor_or_unclear" or minor >= MINOR_MIN:
        return "minor_or_unclear"
    return choice


def flags(bucket: str | None) -> bool:
    return bucket is None or bucket == "minor_or_unclear"


SETTLED = frozenset({"sent", "already", "owned", "ineligible", "uncertain", "failed", "stale_payload"})


def discount_settled(outcome: str) -> bool:
    return outcome in SETTLED


def discount_offer(price_cents: int, pct: int, caption: str) -> tuple[int, int, str] | None:
    if price_cents <= PRICE_FLOOR_CENTS:
        return None
    cents = max(PRICE_FLOOR_CENTS, int(round(price_cents * (100 - pct) / 100)))
    real = round((price_cents - cents) * 100 / price_cents)
    if cents >= price_cents or real <= 0:
        return None
    return cents, real, caption.replace("{pct}", str(real))


def _photos(raw_json: Any) -> Iterator[dict]:
    media = load_dict(raw_json).get("media")
    if isinstance(media, list):
        yield from (it for it in media if isinstance(it, dict) and it.get("type") not in _NOT_PHOTO)


def has_photo(raw_json: Any) -> bool:
    return next(_photos(raw_json), None) is not None


def photo_url(raw_json: Any) -> str | None:
    for it in _photos(raw_json):
        if url := still_url(it):
            return url
    return None


def rating_messages(persona: str, guardrail: str, bucket: str, desc: str, words: str,
                    lang: str = "en") -> list[dict]:
    system = RATE_SYSTEM.format(persona=persona, bucket_line=BUCKET_LINES[bucket],
                                narration=NO_NARRATION_RULE, guardrail=guardrail)
    system += _language.output_language_directive(lang)
    user = RATE_USER.format(desc=desc.strip()[:600], words=(words or "").strip()[:400] or "(nothing)")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


async def keys_ready(account_id: str) -> bool:
    from tenant_keys import typesafe_key_for
    try:
        return await inbound_describe.key_available(account_id) and bool(await typesafe_key_for(account_id))
    except Exception:
        log.warning("welcome rate key check failed account=%s", account_id, exc_info=True)
        return False


def _jev_client(key: str) -> Any:
    return _jev.client(key, JEV_MODEL, JEV_TIMEOUT_S, 0)


async def classify(account_id: str, image: bytes, desc: str, words: str) -> str:
    from typesafe_sdk import Choice, Image
    st = {"photo": Image(image), "description": desc, "his_words": words or "none"}
    q = {"rate_pic": Choice(instructions=RATE_PIC["instructions"], criteria=RATE_PIC["criteria"])}
    try:
        res, _ = await _jev.ask_one(_jev_client, account_id, st, q, JEV_MODEL, JEV_TIMEOUT_S, GateError,
                                    headers=JEV_HEADERS)
        ans = res.choices["rate_pic"]
        return bucket_of(ans.choice, dict(ans.probabilities or {}))
    except GateError:
        raise
    except Exception as e:
        raise GateError(f"{type(e).__name__}: {e}"[:300]) from e


def image_bytes(data_url: str) -> bytes:
    return base64.b64decode(data_url.partition(",")[2])


@dataclass(frozen=True)
class Read:
    paid: bool = False
    turns: int = 0
    pic_id: int | None = None
    last_in_at: datetime | None = None


def _anchor_at(st: dict) -> datetime | None:
    return parse_iso(st.get("rate_asked_at")) or parse_iso(st.get("close_at"))


async def reads(account_id: str, fans: dict[int, Fan]) -> dict[int, Read]:
    by_fan = {fid: st for fid, f in fans.items() if active(st := state_of(f)) and parse_iso(st.get("close_at"))}
    if not by_fan:
        return {}
    since = min(parse_iso(st["close_at"]) for st in by_fan.values())
    close_ids = [int(st["close_msg_id"]) for st in by_fan.values() if str(st.get("close_msg_id") or "").isdigit()]
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id, Message.message_id, Message.direction, Message.media_count,
                   Message.raw_json, Message.created_at, Message.automation_kind)
            .where(Message.account_id == str(account_id), Message.fan_id.in_(list(by_fan)),
                   Message.is_unsent.is_(False), Message.created_at > since)
            .order_by(Message.fan_id, Message.created_at, Message.message_id)
        )).all()
        paid = {int(r[0]) for r in (await s.execute(
            select(Message.message_id).where(Message.account_id == str(account_id),
                                             Message.message_id.in_(close_ids), Message.is_paid.is_(True))
        )).all()} if close_ids else set()
    grouped: dict[int, list] = {}
    for r in rows:
        grouped.setdefault(int(r.fan_id), []).append(r)
    out: dict[int, Read] = {}
    for fid, st in by_fan.items():
        close_at, anchor = parse_iso(st["close_at"]), _anchor_at(st)
        seen = {str(x) for x in st.get("seen") or []}
        mine = [r for r in grouped.get(fid, []) if r.created_at > close_at]
        after = [r for r in mine if r.created_at > anchor
                 and not (r.direction == "out" and r.automation_kind in TURN_NEUTRAL_KINDS)]
        pic = next((r for r in reversed(mine) if r.direction == "in" and r.media_count
                    and str(r.message_id) not in seen and has_photo(r.raw_json)), None)
        ins = [r.created_at for r in after if r.direction == "in"]
        out[fid] = Read(
            paid=str(st.get("close_msg_id") or "").isdigit() and int(st["close_msg_id"]) in paid,
            turns=wcfi_decide.fan_turns(r.direction for r in after),
            pic_id=None if pic is None else int(pic.message_id),
            last_in_at=max(ins) if ins else None)
    return out


def snap_of(read: Read, *, bought: bool, expired: bool, rated: bool, asked: bool, opener_rated: bool,
            after: int) -> wcfi_decide.RateSnap:
    return wcfi_decide.RateSnap(
        bought=read.paid or bought, expired=expired, rated=rated, asked=asked or opener_rated,
        pic=read.pic_id is not None and not opener_rated, turns=read.turns, after=after)


def snap_for_fan(f: Fan | None, read: Read | None, *, now: datetime, content_payer: bool, on: bool,
                 after: int) -> wcfi_decide.RateSnap | None:
    st = state_of(f)
    if not active(st) or parse_iso(st.get("close_at")) is None:
        return None
    read = read or Read()
    moved = max(x for x in (_anchor_at(st), read.last_in_at) if x is not None)
    return snap_of(read, bought=content_payer, expired=not on or now - moved > TTL,
                   rated=bool(st.get("rated_at")), asked=bool(st.get("rate_asked_at")),
                   opener_rated=opener_rated(f), after=after)


async def _merge(account_id: str, fan_id: int, patch: dict, key: str = STATE_KEY) -> dict:
    async with get_session() as s:
        fan = (await s.execute(select(Fan).where(
            Fan.account_id == str(account_id), Fan.fan_id == int(fan_id)))).scalar_one_or_none()
        if fan is None:
            return {}
        st = {**fan_state(fan, key), **patch}
        put_fan_state(fan, key, st)
        await s.commit()
    return st


async def save(t: _Turn, patch: dict, key: str = STATE_KEY) -> dict:
    st = await _merge(t.cfg.account_id, t.c.fan_id, patch, key)
    put_fan_state(t.f, key, st or {**fan_state(t.f, key), **patch})
    return fan_state(t.f, key)


def close_state(cfg, reason: str) -> dict | None:
    return {"close_reason": reason} if cfg.rate_on else None


async def stamp_in(s, fan: Fan, rate: dict, now: datetime, close: dict) -> None:
    rec = wcfi_offers.record(fan.fan_id, close)
    if rec is not None and rec["msg_id"] is None:
        now = await wcfi_offers.recover_msg(s, fan.account_id, rec) or now
    mid = None if rec is None else rec["msg_id"]
    put_fan_state(fan, STATE_KEY, {**rate, "close_at": now.isoformat(), "close_msg_id": None if mid is None else str(mid)})


async def enter(t: _Turn) -> bool:
    if not t.cfg.rate_on or t.close_outcome not in ("sent", "already"):
        return False
    async with get_session() as s:
        st = state_of(await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id))))
    if not active(st):
        return False
    put_fan_state(t.f, STATE_KEY, st)
    t.out.kind = "rate_wait"
    return True


async def _active_fans(account_id: str, fan_ids=None) -> dict[int, Fan]:
    q = select(Fan).where(Fan.account_id == str(account_id), Fan.custom_fields.like(f'%"{STATE_KEY}"%'))
    if fan_ids is not None:
        q = q.where(Fan.fan_id.in_([int(x) for x in fan_ids]))
    async with get_session() as s:
        rows = (await s.execute(q)).scalars().all()
        s.expunge_all()
    return {int(f.fan_id): f for f in rows if active(state_of(f))}


async def _close(account_id: str, fan_id: int, st: dict, kind: str) -> None:
    await wc._skip_and_collect(account_id, fan_id, st.get("close_reason") or "info")
    await _merge(account_id, fan_id, {"done_at": now_iso(), "done_reason": kind, "photo_verdicts": None})


async def release(account_id: str, fan_ids) -> int:
    ids = list(fan_ids)
    if not ids:
        return 0
    fans = await _active_fans(account_id, ids)
    for fid, f in fans.items():
        await _close(account_id, fid, state_of(f), "full_ai")
    return len(fans)


async def sweep(account_id: str, now: datetime, fan_ids=None) -> int:
    fans = await _active_fans(account_id, fan_ids)
    if not fans:
        return 0
    from . import full_ai_owner_io
    claimed, _ = await full_ai_owner_io.stand_down(account_id, list(fans), lane=wc._PURPOSE)
    n = await release(account_id, claimed)
    rest = {fid: f for fid, f in fans.items() if fid not in claimed}
    rd = await reads(account_id, rest)
    payers = await wc.content_payer_fans(account_id, set(rest))
    for fid, f in rest.items():
        snap = snap_for_fan(f, rd.get(fid), now=now, content_payer=fid in payers, on=True, after=1)
        if snap is not None and (snap.bought or snap.expired):
            await _close(account_id, fid, state_of(f), "graduated")
            n += 1
    return n


async def step(t: _Turn, action: str) -> bool:
    if action == "graduate":
        await _end(t, "graduated")
        return True
    if action == "finish":
        if await _discount(t):
            await _end(t, "rated")
        return True
    if action == "ask":
        return await _ask(t)
    if action == "rate":
        return await _rate(t)
    return False


async def _end(t, kind: str) -> None:
    t.out.kind = kind
    if t.cfg.dry_run:
        return
    await _close(t.cfg.account_id, t.c.fan_id, state_of(t.f), kind)
    t.out.newly_skiplisted += 1


async def _ask(t) -> bool:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    await _send_and_stamp(t, [t.cfg.settings.rate_ask_line],
                          f"wcfi_rate_ask:{t.c.fan_id}:{state_of(t.f).get('close_at')}",
                          STATE_KEY, lambda now: {"rate_asked_at": now})
    if t.sent_ok:
        t.out.kind = "rate_asked"
    return True


async def _send_and_stamp(t: _Turn, parts: list[str], anchor: str, key: str, stamp) -> None:
    await wc._turn_mark_read(t)
    try:
        await wc._turn_send_bubbles(t, parts, [], anchor=anchor)
    finally:
        if t.sent_ok:
            await save(t, stamp(now_iso()), key)
            await wc._mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
            t.out.replies_sent += 1


async def _seen(t, pic_id: int, why: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    st = fan_state(t.f, key)
    verdicts = {k: v for k, v in (st.get("photo_verdicts") or {}).items() if not k.startswith(f"{pic_id}:")}
    await save(t, {"seen": [*(st.get("seen") or []), str(pic_id)], "pending_rating": None,
                   "photo_verdicts": verdicts}, key)
    log.info("welcome rate pic not rated (%s) account=%s fan=%s msg=%s", why, t.cfg.account_id,
             t.c.fan_id, pic_id)


async def _flag(t, key: str) -> None:
    t.out.kind = "rate_flagged"
    if t.cfg.dry_run:
        return
    aid, fid = t.cfg.account_id, t.c.fan_id
    await wc._pause_fan(aid, fid, t.now + FLAG_PAUSE)
    async with get_session() as s:
        fan = await s.get(Fan, (str(aid), int(fid)))
        if fan is not None:
            tags = json_list(fan.tags, coerce=str)
            if FLAG_TAG not in tags:
                fan.tags = json.dumps([*tags, FLAG_TAG])
            await s.commit()
    await wc._add_to_skip_list(aid, fid, fan_state(t.f, key).get("close_reason") or "info")
    await save(t, {"done_at": now_iso(), "done_reason": "flagged", "pending_rating": None,
                   "photo_verdicts": None}, key)
    log.warning("welcome rate pic flagged for a human (paused, nothing stored) account=%s fan=%s", aid, fid)
    t.out.newly_skiplisted += 1


async def judge(account_id: str, image: str, *, fan_id: int | None, words: str, desc: str | None = None,
                purpose: str = inbound_describe.PURPOSE) -> tuple[str | None, str | None]:
    if not desc:
        try:
            desc, _ = await inbound_describe.describe_images(account_id, [image], fan_id=fan_id, his_words=words,
                                                             purpose=purpose)
        except (LLMConfigError, LLMCapExceeded, LLMError):
            log.warning("welcome rate describe failed account=%s", account_id, exc_info=True)
            return None, None
    if not desc:
        return None, None
    try:
        bucket = await run_slot.freed(classify(account_id, image_bytes(image), desc, words), budget_s=INLINE_MAX_S)
    except GateError as e:
        log.info("welcome rate jev skipped account=%s: %s", account_id, e)
        return desc, None
    return desc, bucket


async def _rate(t) -> bool:
    ready, pic = await screen_pending(t, parse_iso(state_of(t.f).get("close_at")), STATE_KEY)
    if not ready:
        return True
    if pic is None:
        return False
    done = await rate_pic(t, *pic)
    if done == "rated" and await _discount(t):
        await _end(t, "rated")
    return done != "skipped"


async def _unavailable(t: _Turn, verdicts: dict, attachment: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    pending = verdicts.get(attachment) or {}
    last = parse_iso(pending.get("screened_at"))
    if last is not None and t.now - last < _PIC_RETRY_GAP:
        return
    tries = pending.get("tries", 0) + 1
    if tries >= _PIC_TRIES:
        await _flag(t, key)
        return
    verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
    await save(t, {"photo_verdicts": verdicts}, key)


async def screen_pending(
    t: _Turn, anchor: datetime | None, key: str,
) -> tuple[bool, tuple[int, str, str, str] | None]:
    if anchor is None:
        return True, None
    aid, fid = t.cfg.account_id, t.c.fan_id
    st = fan_state(t.f, key)
    seen = {str(mid) for mid in st.get("seen") or []}
    verdicts = dict(st.get("photo_verdicts") or {})
    async with get_session() as s:
        rows = (await s.execute(select(Message.message_id, Message.raw_json, Message.body, Message.image_desc)
            .where(Message.account_id == aid, Message.fan_id == fid, Message.direction == "in",
                   Message.is_unsent.is_(False), Message.media_count > 0, Message.created_at > anchor)
            .order_by(Message.created_at.desc(), Message.message_id.desc()))).all()

    checked = 0
    pic = None
    for mid, raw, body, image_desc in rows:
        if str(mid) in seen:
            continue
        photos = list(_photos(raw))
        words = _strip_html(body).strip()
        for i, photo in enumerate(photos):
            attachment = f"{mid}:{i}:{photo.get('id', '')}"
            verdict = verdicts.get(attachment)
            if verdict is None or isinstance(verdict, dict):
                if not t.cfg.rate_keys or checked >= _PICS_PER_PASS:
                    return False, None
                checked += 1
                url = still_url(photo)
                frames = await download_frames(t.client, [url]) if url and t.client is not None else []
                image = shrink_data_url(frames[0], inbound_describe._IMG_MAX_EDGE) if frames else None
                if image is None or image is frames[0]:
                    await _unavailable(t, verdicts, attachment, key)
                    return False, None
                desc, bucket = await judge(aid, image, fan_id=fid, words=words,
                                           desc=image_desc if len(photos) == 1 else None)
                if flags(bucket):
                    await _flag(t, key)
                    return False, None
                verdict = verdicts[attachment] = [bucket, (desc or "")[:600] if bucket in FLATTERING else ""]
                if not t.cfg.dry_run:
                    await save(t, {"photo_verdicts": verdicts}, key)
            if pic is None:
                pic = (int(mid), words, *verdict)
    return True, pic


async def rate_pic(t: _Turn, pic_id: int, words: str, bucket: str, desc: str, key: str = STATE_KEY) -> str:
    fid = t.c.fan_id
    pending = fan_state(t.f, key).get("pending_rating") or {}
    tries = pending.get("tries", 0) if pending.get("pic_id") == str(pic_id) else 0
    if tries >= _PIC_TRIES:
        await _seen(t, pic_id, "rate_exhausted", key)
        return "skipped"
    pending = {"pic_id": str(pic_id), "bucket": bucket, "tries": tries}
    if not t.cfg.dry_run and bucket in FLATTERING:
        pending["tries"] += 1
        await save(t, {"pending_rating": pending}, key)
    status, parts = await rating(t, bucket, desc, words)
    if status == "flagged":
        await _flag(t, key)
        return "flagged"
    if parts is None:
        if status == "dropped" and pending["tries"] < _PIC_TRIES and not t.cfg.dry_run:
            return "blocked"
        await _seen(t, pic_id, "write_failed" if status == "dropped" else bucket, key)
        return "skipped"
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    await _send_and_stamp(t, parts, f"wcfi_rate:{fid}:{pic_id}", key, lambda now: {
        "rated_at": now, "rating": {"bucket": bucket, "desc": (desc or "")[:DESC_KEEP], "at": now},
        "pending_rating": None,
    })
    if not t.sent_ok and pending["tries"] >= _PIC_TRIES:
        await _seen(t, pic_id, "send_failed", key)
    return "rated" if t.sent_ok else "unsent"


async def rating(t: _Turn, bucket: str | None, desc: str | None, words: str, *, purpose: str | None = None
                 ) -> tuple[RatingStatus, list[str] | None]:
    if flags(bucket):
        return "flagged", None
    if bucket not in FLATTERING:
        return "skipped", None
    parts = await write_rating(t, bucket, desc or "", words, purpose=purpose)
    return ("rated", parts) if parts else ("dropped", None)


async def write_rating(t: _Turn, bucket: str, desc: str, words: str, *, purpose: str | None = None,
                       lang: str | None = None) -> list[str] | None:
    cfg = t.cfg
    purpose = purpose or wc._PURPOSE
    lang = lang or _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    try:
        res = await freed_chat(
            budget_s=INLINE_MAX_S, model=cfg.model,
            messages=rating_messages(cfg.persona, cfg.guardrail, bucket, desc, words, lang),
            purpose=purpose, account_id=cfg.account_id, fan_id=t.c.fan_id,
            temperature=cfg.settings.reply_temperature)
    except (run_slot.SlotLost, LLMCapExceeded, LLMKeyError):
        raise
    except Exception:
        log.warning("welcome rate writer failed account=%s fan=%s", cfg.account_id, t.c.fan_id, exc_info=True)
        return None
    raw, _ = await wc._turn_tag_and_finalize(t, (res.content or "").strip(), "skip", lang, purpose=purpose)
    return await wc._turn_shape(t, raw, lang, None, multiline=True)


async def _paid(account_id: str, st: dict) -> bool:
    mid = str(st.get("close_msg_id") or "")
    if not mid.isdigit():
        return False
    async with get_session() as s:
        return bool((await s.execute(select(Message.is_paid).where(
            Message.account_id == str(account_id), Message.message_id == int(mid)))).scalar())


class _DiscountStamps:
    label = "discount PPV"

    def __init__(self, t):
        self.t = t
        self.msg_id: str | None = None

    async def read(self) -> tuple[bool, datetime | None]:
        async with get_session() as s:
            fan = await s.get(Fan, (str(self.t.cfg.account_id), int(self.t.c.fan_id)))
        st = state_of(fan)
        return bool(st.get("discount_at")), parse_iso(st.get("discount_sending_at"))

    async def start(self, at: datetime | None, ppv: Any, *, tries: int = 0) -> None:
        await save(self.t, {"discount_sending_at": at.isoformat() if at else None, "discount_tries": tries,
                            "discount_payload": ppv.held() if ppv is not None else None})

    async def still_due(self) -> bool:
        return not await _paid(self.t.cfg.account_id, state_of(self.t.f))

    async def done(self, now: datetime, msg_id, _ppv: Any) -> None:
        self.msg_id = None if msg_id is None else str(msg_id)
        await save(self.t, {"discount_at": now.isoformat(timespec="seconds"), "discount_msg_id": self.msg_id,
                             "discount_sending_at": None, "discount_payload": None})

    def anchor(self, at: datetime) -> str:
        return f"rate_discount:{at.isoformat()}"


async def _operator_since_rating(t, st: dict) -> bool:
    at = parse_iso(st.get("rated_at")) or parse_iso(st.get("close_at"))
    if at is None:
        return False
    q = select(Message.message_id).where(
        Message.account_id == t.cfg.account_id, Message.fan_id == t.c.fan_id, Message.created_at >= at,
        Message.direction == "out", Message.automation_kind.is_(None), Message.mass_run_id.is_(None),
        Message.is_unsent.is_(False))
    if t.sent_ids:
        q = q.where(Message.message_id.notin_(t.sent_ids))
    async with get_session() as s:
        return (await s.execute(q.limit(1))).scalar() is not None


async def _discount(t) -> bool:
    aid, fid, st = t.cfg.account_id, t.c.fan_id, state_of(t.f)
    if st.get("discount_at") or await _operator_since_rating(t, st):
        return True
    if await _paid(aid, st):
        return True
    close = fan_state(t.f, wcfi_offers.STATE_KEY)
    if held := st.get("discount_payload"):
        media, cents, text = held["media_ids"], held["price_cents"], held["text"]
    else:
        media = [int(x) for x in close.get("media_ids") or []]
        offer = discount_offer(int(close.get("price_cents") or 0), t.cfg.settings.rate_discount_pct,
                               t.cfg.settings.rate_discount_caption)
        if offer is None or not media:
            return True
        cents, _, text = offer
    if reason := burst_refusal(aid, fid, [{"media_files": media, "price": cents / 100}]):
        t.out.kind, t.out.refused = "refused", reason
        return False
    bundle, close_mid = wcfi_offers.bundle_close(close, st.get("close_msg_id"))
    ppv = wc._ClosingPPV(text, media, cents, bundle=bundle, tries=int(st.get("discount_tries") or 0))

    ready, _ = await screen_pending(t, parse_iso(st.get("close_at")), STATE_KEY)
    if not ready:
        return False

    outcome = await wc._send_closing_ppv(t.client, aid, fid, ppv, dry_run=t.cfg.dry_run,
                                         check_turn=lambda: wc._check_turn(t), stamps=_DiscountStamps(t),
                                         revalidate=wc._bundle_recheck(t, ppv, hold=False, exclude_message_id=close_mid))
    if outcome == "sent":
        t.out.replies_sent += 1
        t.sent_ok = True
    elif outcome == "dry_run":
        t.out.kind, t.out.replies_sent = "dry_run", 1
    elif outcome in ("failed", "unsent"):
        t.out.errors += 1
    log.info("welcome rate discount PPV %s account=%s fan=%s price_cents=%d", outcome, aid, fid, cents)
    return discount_settled(outcome)
