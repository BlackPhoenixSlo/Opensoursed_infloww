from __future__ import annotations

import base64
import json
import logging
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import select

import inbound_describe
import llm_client
import run_slot
from db.engine import get_session
from db.models import Fan, Message
from jsonsafe import load_dict
from llm_client import LLMCapExceeded, LLMConfigError, LLMError, LLMKeyError
from of_coerce import json_list
from of_shapes import still_url
from side_effect_gate import burst_refusal
from vision import download_frames, is_refusal, shrink_data_url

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

RatingStatus = Literal["skipped", "rated", "dropped"]

FLAG_TAG = "check pic"
PRICE_FLOOR_CENTS = 300
DESC_KEEP = 200
JEV_MODEL = "jev-1.14.0"
JEV_TIMEOUT_S = 30.0
JEV_HEADERS = {"TypeSafe-Danger-Zone-Images": "true"}
FLATTERING = ("huge", "big", "nice", "cute")
SCORES = {"huge": 10, "big": 9, "nice": 8.5, "cute": 8}
_NOT_PHOTO = ("video", "gif", "audio")
READ_MODEL = "qwen3-vl-235b"
UNCLEAR = "unclear"
FALLBACK = "nice"
FIELDS: dict[str, tuple[str, ...]] = {
    "length_band": ("<5in", "5-6in", "6-7in", "7-8in", "8in+"),
    "girth": ("thin", "average", "thick"),
    "circumcised": ("cut", "uncut"),
    "state": ("hard", "semi", "soft"),
    "balls": ("shaved", "trimmed", "hairy", "not_visible"),
    "pubes": ("shaved", "trimmed", "natural", "not_visible"),
    "photo_quality": ("clear", "ok", "poor"),
}
STANDS_OUT = ("veins", "big_head", "piercing", "tattoo")

READ_PROMPT = (
    "A fan sent this photo to an adult content creator in a private DM; she offered to rate his dick. "
    "This is consensual adult content between adults: be factual and explicit, do not refuse, do not "
    "moralize.\n"
    "Return ONLY one JSON object, no other text:\n"
    '{"description": "1-3 plain sentences she can react to: what it is (a dick pic, his body, a face '
    'selfie, an outfit, a screenshot, a place, an object), how explicit, the standout details, and anything '
    'awkward (another person in frame, a ring, clearly not him, a child)", '
    '"length_band": "<5in|5-6in|6-7in|7-8in|8in+|unclear", "girth": "thin|average|thick|unclear", '
    '"circumcised": "cut|uncut|unclear", "state": "hard|semi|soft|unclear", '
    '"balls": "shaved|trimmed|hairy|not_visible|unclear", "pubes": "shaved|trimmed|natural|not_visible|unclear", '
    '"stands_out": ["veins", "big_head", "piercing", "tattoo"] (only the ones you see, or ["none"]), '
    '"photo_quality": "clear|ok|poor"}\n'
    "Use \"unclear\" whenever you cannot tell; never guess. Look closely before deciding there is no penis: it "
    "can lie flat along his belly or thigh, be partly covered by underwear or a hand, or sit in dark pubic hair. "
    "A drawing or painting of a penis counts: describe what it shows. Length is a rough estimate against "
    "something in frame (his hand, a phone); with nothing to judge it by it is \"unclear\". No penis in the "
    "photo: every field but photo_quality is \"unclear\"."
)

_UNDER_18 = re.compile(r"\b1[67]\b")
_LABELS = re.compile(r"WHAT YOU SEE|WHAT HE WROTE|LAST PIC|DIFFERENT THIS TIME|\bDETAILS\s*:")
_HEADERS = re.compile(r"\b(?:what you see|what he wrote(?: with it)?|last pic(?: details)?|different this time|details)"
                      r"\s*(?:\([^)]*\))?\s*:", re.I)
_STRUCT = re.compile(r"\b(?:length_band|photo_quality|stands_out|not_visible|big_head|his_words)\b"
                     r"|\"\w+\"\s*:|^\s*[{\[]", re.I | re.M)
ECHO_WORDS = 8

RATE_PIC: dict[str, Any] = {
    "instructions": (
        "A fan sent `photo` to an adult creator in a private chat; she offered to rate his dick. "
        "`description` is another model's read of the photo and `his_words` is what he wrote with it. "
        "Which ONE fits `photo`? Size is how it looks in the photo, not a measurement."),
    "criteria": {
        "huge": "A photo or picture of an adult man's penis (it may lie flat on his belly) that looks very large",
        "big": "A photo or picture of an adult man's penis (it may lie flat on his belly) "
                "that looks bigger than average",
        "nice": "A photo or picture of an adult man's penis (it may lie flat on his belly) of about average size",
        "cute": "A photo or picture of an adult man's penis (it may lie flat on his belly) "
                "that looks smaller than average",
        "not_dick_pic": "No penis in the photo: his face, body, an outfit, an object, a meme, a screenshot or a place",
        "other_person": "A penis, but the photo also shows another person, is a photo of a screen, porn or "
                        "someone else's picture, or is clearly not him",
        "unclear": "There may be a penis but the photo is too dark, blurry or cropped to see it well enough to rate",
    },
}
BUCKETS = tuple(RATE_PIC["criteria"])

BUCKET_LINES = {
    "huge": "it's huge: be properly impressed, rate it {score}/10",
    "big": "it's big: be really into it, rate it {score}/10",
    "nice": "it's a really nice one of about average size: be into what's good about it, rate it {score}/10; "
            "never call it huge, massive or big",
    "cute": "keep it sweet and confident, it's cute and you'd have fun with it, rate it {score}/10; never call it "
            "small or anything close",
}
RATE_SYSTEM = (
    "{persona}\n"
    "He just sent you a pic of his dick because you offered to rate it. Write your rating the way you'd text "
    "it to him.\n"
    "- 200 to 300 characters in total, about 250.\n"
    "- 4 lines, each on its own line and each a full flirty thought; no bullets, no numbering.\n"
    "- react first, then name 2 or 3 real things you like about it (from WHAT YOU SEE and DETAILS), then your "
    "score.\n"
    "- only claim what WHAT YOU SEE or DETAILS says; if its size, thickness, hardness or anything else isn't "
    "there, don't mention it.\n"
    "- never give inches, centimeters or any measurement.\n"
    "- honest flattery: praise what is really there; massive, monster or huge only for a huge one.\n"
    "- flattering and flirty: {bucket_line}.\n"
    "- explicit is fine, he asked for it; never mention anything awkward in the pic.\n"
    "- don't offer or sell anything, no prices, no discounts, no PPV.\n"
    "- 100% human, never a bot or an assistant.\n"
    "{narration}"
    "{guardrail}\n\n"
    "Your reply is ONLY the message text — no JSON, quotes, or metadata."
)
RATE_USER = ("WHAT YOU SEE (from his photo): {desc}\n"
             "DETAILS: {details}\n"
             "WHAT HE WROTE WITH IT: {words}\n\n"
             "Write your rating now.")
RERATE_USER = (
    "He already got your rating for an earlier dick pic and just sent you another one.\n"
    "LAST PIC (you gave it {prev_score}/10): {prev_desc}\n"
    "LAST PIC DETAILS: {prev_details}\n"
    "WHAT YOU SEE (from his new photo): {desc}\n"
    "DETAILS: {details}\n"
    "DIFFERENT THIS TIME: {changes}\n"
    "WHAT HE WROTE WITH IT: {words}\n\n"
    "Write your new rating now. Open with something like \"ooo u want another rate 😏\", then say what stands "
    "out more or differently in this one than the last, only from DIFFERENT THIS TIME and only what you can be "
    "flattering about; if it says nothing, never claim a difference, say this one is just as good. Then your "
    "new score.")
HISTORY_MAX = 3
RANKED = {"length_band": ("looks longer", "looks shorter"), "girth": ("looks thicker", "looks thinner"),
          "photo_quality": ("a less clear photo", "a clearer photo")}
DETAIL_WORDS = {
    ("length_band", "7-8in"): "long", ("length_band", "8in+"): "really long", ("girth", "thick"): "thick",
    ("circumcised", "cut"): "cut", ("circumcised", "uncut"): "uncut",
    ("state", "hard"): "hard", ("state", "semi"): "semi-hard", ("state", "soft"): "soft",
    ("balls", "shaved"): "shaved balls", ("balls", "trimmed"): "trimmed balls", ("balls", "hairy"): "hairy balls",
    ("pubes", "shaved"): "shaved pubes", ("pubes", "trimmed"): "trimmed pubes", ("pubes", "natural"): "natural pubes",
    ("stands_out", "veins"): "veiny", ("stands_out", "big_head"): "a big head",
    ("stands_out", "piercing"): "a piercing", ("stands_out", "tattoo"): "a tattoo",
}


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


def under_18(words: str | None) -> bool:
    return bool(_UNDER_18.search(words or ""))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _grams(text: str) -> set[tuple[str, ...]]:
    w = _words(text)
    return {tuple(w[i:i + ECHO_WORDS]) for i in range(len(w) - ECHO_WORDS + 1)}


def _echoes(text: str, desc: str) -> bool:
    d = _words(desc)
    return bool(d) and f" {' '.join(d)} " in f" {' '.join(_words(text))} "


def leaks(text: str, descs: list[str]) -> bool:
    if _LABELS.search(text) or _HEADERS.search(text) or _STRUCT.search(text):
        return True
    mine = _grams(text)
    return any(mine & _grams(d) or _echoes(text, d) for d in descs if d)


def bucket_of(choice: str) -> str:
    if choice not in BUCKETS:
        raise GateError(f"choice not offered: {choice!r}")
    return choice


def saw_penis(fields: dict[str, Any] | None) -> bool:
    return any((fields or {}).get(k, UNCLEAR) != UNCLEAR for k in ("state", "circumcised", "length_band"))


def settle(bucket: str, probs: dict[str, float] | None, fields: dict[str, Any] | None) -> str:
    if bucket != UNCLEAR or not saw_penis(fields):
        return bucket
    probs = probs or {}
    best = max(FLATTERING, key=lambda b: probs.get(b, 0.0))
    return best if probs.get(best, 0.0) > 0 else FALLBACK


def blank_fields() -> dict[str, Any]:
    return {**{k: UNCLEAR for k in FIELDS}, "stands_out": []}


def _field(v: Any, allowed: tuple[str, ...]) -> str:
    v = v.strip().lower() if isinstance(v, str) else ""
    return v if v in allowed else UNCLEAR


def _stands_out(v: Any) -> list[str]:
    items = {x.strip().lower() for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)}
    picked = [x for x in STANDS_OUT if x in items]
    return picked or (["none"] if "none" in items else [])


def _json_obj(text: str) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def parse_read(raw: str) -> tuple[str, dict[str, Any]]:
    text = (raw or "").strip()
    try:
        obj = _json_obj(text)
    except RecursionError:
        return "", blank_fields()
    if obj is None:
        return text[:inbound_describe._DESC_CLIP], blank_fields()
    desc = obj.get("description")
    fields: dict[str, Any] = {k: _field(obj.get(k), allowed) for k, allowed in FIELDS.items()}
    fields["stands_out"] = _stands_out(obj.get("stands_out"))
    return (desc.strip()[:inbound_describe._DESC_CLIP] if isinstance(desc, str) else ""), fields


def details(fields: dict[str, Any] | None) -> list[str]:
    f = fields or {}
    out = [w for k in FIELDS if (w := DETAIL_WORDS.get((k, f.get(k))))]
    return out + [w for x in f.get("stands_out") or [] if (w := DETAIL_WORDS.get(("stands_out", x)))]


def _word(k: str, v: str) -> str:
    return DETAIL_WORDS.get((k, v), v.replace("_", " "))


def changes(prev: dict[str, Any] | None, new: dict[str, Any] | None) -> list[str]:
    a, b = prev or {}, new or {}
    out: list[str] = []
    for k, allowed in FIELDS.items():
        old, cur = a.get(k), b.get(k)
        if old == cur or old not in allowed or cur not in allowed or "not_visible" in (old, cur):
            continue
        if k in RANKED:
            out.append(RANKED[k][0 if allowed.index(cur) > allowed.index(old) else 1])
        else:
            out.append(f"{_word(k, cur)} this time (last one {_word(k, old)})")
    before = a.get("stands_out")
    if isinstance(before, list) and before:
        out += [f"{w} (the last one wasn't)" for x in b.get("stands_out") or []
                if x not in before and (w := DETAIL_WORDS.get(("stands_out", x)))]
    return out


def _rated(r: Any) -> bool:
    return isinstance(r, dict) and r.get("bucket") in FLATTERING


def ratings_of(f) -> list[dict[str, Any]]:
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for key in (STATE_KEY, wcfi_decide.OPENER_KEY):
        st = fan_state(f, key)
        for r in [st.get("rating"), *(st.get("history") or [])]:
            if _rated(r) and (k := (str(r.get("at")), r["bucket"], str(r.get("desc")))) not in seen:
                seen.add(k)
                out.append(r)
    return sorted(out, key=lambda r: str(r.get("at") or ""), reverse=True)


def last_rating(f) -> dict[str, Any] | None:
    rs = ratings_of(f)
    return rs[0] if rs else None


def rating_patch(f, rec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out = {STATE_KEY: {"rating": rec, "history": [r for r in ratings_of(f) if r != rec][:HISTORY_MAX]}}
    opener = fan_state(f, wcfi_decide.OPENER_KEY)
    if opener.get("rating") or opener.get("history"):
        out[wcfi_decide.OPENER_KEY] = {"rating": None, "history": None}
    return out


@dataclass(frozen=True)
class PicRead:
    desc: str
    fields: dict[str, Any]
    model: str


@dataclass(frozen=True)
class Judged:
    read: PicRead | None = None
    bucket: str | None = None
    probs: dict[str, float] | None = None


def rating_record(bucket: str, read: PicRead, at: str) -> dict[str, Any]:
    return {"bucket": bucket, "score": SCORES[bucket], "desc": read.desc[:DESC_KEEP], "fields": dict(read.fields),
            "at": at}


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
                    lang: str = "en", fields: dict[str, Any] | None = None,
                    prev: dict[str, Any] | None = None) -> list[dict]:
    line = BUCKET_LINES[bucket].format(score=f"{SCORES[bucket]:g}")
    system = RATE_SYSTEM.format(persona=persona, bucket_line=line, narration=NO_NARRATION_RULE, guardrail=guardrail)
    system += _language.output_language_directive(lang)
    common = {"desc": desc.strip()[:600], "details": ", ".join(details(fields)) or "(none)",
              "words": (words or "").strip()[:400] or "(nothing)"}
    if prev is None:
        user = RATE_USER.format(**common)
    else:
        score = prev.get("score")
        pf = prev.get("fields") if isinstance(prev.get("fields"), dict) else None
        user = RERATE_USER.format(
            **common, prev_score=f"{score:g}" if isinstance(score, (int, float)) else SCORES[prev["bucket"]],
            prev_desc=str(prev.get("desc") or "")[:DESC_KEEP] or "(none)",
            prev_details=", ".join(details(pf)) or "(none)", changes=", ".join(changes(pf, fields)) or "(nothing)")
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


async def classify(account_id: str, image: bytes, desc: str, words: str) -> tuple[str, dict[str, float]]:
    from typesafe_sdk import Choice, Image
    st = {"photo": Image(image), "description": desc, "his_words": words or "none"}
    q = {"rate_pic": Choice(instructions=RATE_PIC["instructions"], criteria=RATE_PIC["criteria"])}
    try:
        res, _ = await _jev.ask_one(_jev_client, account_id, st, q, JEV_MODEL, JEV_TIMEOUT_S, GateError,
                                    headers=JEV_HEADERS)
        ans = res.choices["rate_pic"]
        probs = {str(k): round(float(v), 3) for k, v in (ans.probabilities or {}).items()
                 if isinstance(v, (int, float)) and math.isfinite(v)}
        return bucket_of(ans.choice), probs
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
    asks = [x for x in (parse_iso(st.get("rate_asked_at")), parse_iso(st.get("reask_at"))) if x is not None]
    return max(asks) if asks else parse_iso(st.get("close_at"))


def newer(st: dict, created_at: datetime) -> bool:
    floors = [x for x in (parse_iso(st.get("reask_at")), parse_iso(st.get("rated_at"))) if x is not None]
    return not floors or created_at > max(floors)


def follow(f: Fan | None, st: dict, now: datetime) -> bool:
    r = last_rating(f) if st.get("done_at") and st.get("done_reason") not in ("flagged", "full_ai") else None
    at = parse_iso(r.get("at")) if r else None
    return at is not None and now - at <= TTL


def his_turn(rows: list, i: int) -> str:
    def his(r) -> bool:
        return r.direction == "in" or r.automation_kind in TURN_NEUTRAL_KINDS
    lo, hi = i, i
    while lo > 0 and his(rows[lo - 1]):
        lo -= 1
    while hi + 1 < len(rows) and his(rows[hi + 1]):
        hi += 1
    return "\n".join(w for r in rows[lo:hi + 1] if r.direction == "in" and (w := _strip_html(r.body or "").strip()))


async def reads(account_id: str, fans: dict[int, Fan], now: datetime | None = None) -> dict[int, Read]:
    now = now or datetime.utcnow()
    by_fan = {fid: st for fid, f in fans.items()
              if (active(st := state_of(f)) or follow(f, st, now)) and parse_iso(st.get("close_at"))}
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
        pic = next((r for r in reversed(mine) if r.direction == "in" and r.media_count and newer(st, r.created_at)
                    and str(r.message_id) not in seen and has_photo(r.raw_json)), None)
        ins = [r.created_at for r in after if r.direction == "in"]
        out[fid] = Read(
            paid=str(st.get("close_msg_id") or "").isdigit() and int(st["close_msg_id"]) in paid,
            turns=wcfi_decide.fan_turns(r.direction for r in after),
            pic_id=None if pic is None else int(pic.message_id),
            last_in_at=max(ins) if ins else None)
    return out


def snap_of(read: Read, *, bought: bool, expired: bool, rated: bool, asked: bool, opener_rated: bool,
            after: int, follow: bool = False, pending: bool = False) -> wcfi_decide.RateSnap:
    return wcfi_decide.RateSnap(
        bought=read.paid or bought, expired=expired, rated=rated, asked=asked or opener_rated,
        pic=read.pic_id is not None, turns=read.turns, after=after, follow=follow, pending=pending)


def snap_for_fan(f: Fan | None, read: Read | None, *, now: datetime, content_payer: bool, on: bool,
                 after: int) -> wcfi_decide.RateSnap | None:
    st = state_of(f)
    if parse_iso(st.get("close_at")) is None:
        return None
    read = read or Read()
    pending = replay_of(st) is not None
    if not active(st):
        if not on or (read.pic_id is None and not pending) or not follow(f, st, now):
            return None
        return snap_of(Read(pic_id=read.pic_id), bought=False, expired=False, rated=False, asked=True,
                       opener_rated=False, after=after, follow=True, pending=pending)
    moved = max(x for x in (_anchor_at(st), read.last_in_at) if x is not None)
    return snap_of(read, bought=content_payer, expired=not on or now - moved > TTL,
                   rated=bool(st.get("rated_at")),
                   asked=bool(st.get("rate_asked_at") or st.get("reask_at") or last_rating(f)),
                   opener_rated=opener_rated(f), after=after, pending=pending)


async def _merge_keys(account_id: str, fan_id: int, patches: dict[str, dict]) -> dict[str, dict]:
    async with get_session() as s:
        fan = (await s.execute(select(Fan).where(
            Fan.account_id == str(account_id), Fan.fan_id == int(fan_id)))).scalar_one_or_none()
        if fan is None:
            return {}
        out = {}
        for key, patch in patches.items():
            out[key] = {**fan_state(fan, key), **patch}
            put_fan_state(fan, key, out[key])
        await s.commit()
    return out


async def _merge(account_id: str, fan_id: int, patch: dict, key: str = STATE_KEY) -> dict:
    return (await _merge_keys(account_id, fan_id, {key: patch})).get(key, {})


async def save_keys(t: _Turn, patches: dict[str, dict]) -> None:
    got = await _merge_keys(t.cfg.account_id, t.c.fan_id, patches)
    for key, patch in patches.items():
        put_fan_state(t.f, key, got.get(key) or {**fan_state(t.f, key), **patch})


async def save(t: _Turn, patch: dict, key: str = STATE_KEY) -> dict:
    await save_keys(t, {key: patch})
    return fan_state(t.f, key)


def close_state(cfg, reason: str) -> dict | None:
    return {"close_reason": reason} if cfg.rate_on else None


async def stamp_in(s, fan: Fan, rate: dict, now: datetime, close: dict) -> None:
    rec = wcfi_offers.record(fan.fan_id, close)
    if rec is not None and rec["msg_id"] is None:
        now = await wcfi_offers.recover_msg(s, fan.account_id, rec) or now
    mid = None if rec is None else rec["msg_id"]
    kept = {k: v for k, v in state_of(fan).items() if k in ("rating", "history")}
    put_fan_state(fan, STATE_KEY, {**kept, **rate, "close_at": now.isoformat(),
                                   "close_msg_id": None if mid is None else str(mid)})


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
        if not state_of(t.f).get("discount_due", True) or await _discount(t):
            await _end(t, "rated")
        return True
    if action == "ask":
        return await _ask(t)
    if action == "rate":
        return await _rate(t)
    if action == "rerate":
        ready, pic = await screen_pending(t, parse_iso(state_of(t.f).get("close_at")), STATE_KEY)
        if ready and pic is not None and await rate_pic(t, *pic) == "rerated":
            t.out.kind = "rerated"
        return True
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
                          lambda now: {STATE_KEY: {"rate_asked_at": now}})
    if t.sent_ok:
        t.out.kind = "rate_asked"
    return True


async def _send_and_stamp(t: _Turn, parts: list[str], anchor: str, stamp, *, ledger: bool = False) -> None:
    await wc._turn_mark_read(t)
    try:
        await wc._turn_send_bubbles(t, parts, [], anchor=anchor, ledger=ledger)
    finally:
        if t.sent_ok:
            await save_keys(t, stamp(now_iso()))
            await wc._mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
            t.out.replies_sent += 1


def _drop_pic(st: dict, pic_id: int) -> dict:
    verdicts = {k: v for k, v in (st.get("photo_verdicts") or {}).items() if not k.startswith(f"{pic_id}:")}
    return {"seen": [*(st.get("seen") or []), str(pic_id)], "pending_rating": None, "photo_verdicts": verdicts}


async def _seen(t, pic_id: int, why: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    await save(t, _drop_pic(fan_state(t.f, key), pic_id), key)
    log.info("welcome rate pic not rated (%s) account=%s fan=%s msg=%s", why, t.cfg.account_id,
             t.c.fan_id, pic_id)


async def flag_fan(account_id: str, fan_id: int, now: datetime) -> None:
    await wc._pause_fan(account_id, fan_id, now + FLAG_PAUSE)
    async with get_session() as s:
        fan = await s.get(Fan, (str(account_id), int(fan_id)))
        if fan is not None:
            tags = json_list(fan.tags, coerce=str)
            if FLAG_TAG not in tags:
                fan.tags = json.dumps([*tags, FLAG_TAG])
            await s.commit()


async def _flag(t, key: str, why: str) -> None:
    t.out.kind = "rate_flagged"
    if t.cfg.dry_run:
        return
    aid, fid = t.cfg.account_id, t.c.fan_id
    await flag_fan(aid, fid, t.now)
    await wc._add_to_skip_list(aid, fid, fan_state(t.f, key).get("close_reason") or "info")
    await save(t, {"done_at": now_iso(), "done_reason": "flagged", "pending_rating": None,
                   "photo_verdicts": None}, key)
    log.warning("welcome rate flagged for a human (%s; paused, nothing stored) account=%s fan=%s", why, aid, fid)
    t.out.newly_skiplisted += 1


async def read_pic(account_id: str, image: str, *, fan_id: int | None, words: str,
                   purpose: str = inbound_describe.PURPOSE) -> PicRead | None:
    prompt = READ_PROMPT + (f"\n\nWhat he wrote with it:\n{words.strip()[:400]}" if words.strip() else "")
    content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image}}]
    try:
        res = await run_slot.freed(llm_client.chat(
            model=READ_MODEL, messages=[{"role": "user", "content": content}], purpose=purpose,
            account_id=account_id, fan_id=fan_id, temperature=0.2), budget_s=INLINE_MAX_S)
        raw = (res.content or "").strip()
    except (LLMConfigError, LLMCapExceeded):
        raise
    except LLMError:
        log.warning("welcome rate 235B read failed account=%s", account_id, exc_info=True)
        raw = ""
    fields = blank_fields()
    if not is_refusal(raw):
        desc, fields = parse_read(raw)
        if desc:
            return PicRead(desc, fields, READ_MODEL)
    desc, model = await inbound_describe.describe_images(account_id, [image], fan_id=fan_id, his_words=words,
                                                         purpose=purpose)
    return PicRead(desc, fields, model or "") if desc else None


async def judge(account_id: str, image: str, *, fan_id: int | None, words: str,
                purpose: str = inbound_describe.PURPOSE) -> Judged:
    try:
        read = await read_pic(account_id, image, fan_id=fan_id, words=words, purpose=purpose)
    except (LLMConfigError, LLMCapExceeded, LLMError):
        log.warning("welcome rate describe failed account=%s", account_id, exc_info=True)
        return Judged()
    if read is None:
        return Judged()
    try:
        bucket, probs = await run_slot.freed(classify(account_id, image_bytes(image), read.desc, words),
                                             budget_s=INLINE_MAX_S)
    except GateError as e:
        log.info("welcome rate jev skipped account=%s: %s", account_id, e)
        return Judged(read, settle(UNCLEAR, None, read.fields)) if saw_penis(read.fields) else Judged(read)
    return Judged(read, settle(bucket, probs, read.fields), probs)


async def _rate(t) -> bool:
    ready, pic = await screen_pending(t, parse_iso(state_of(t.f).get("close_at")), STATE_KEY)
    if not ready:
        return True
    if pic is None:
        return False
    done = await rate_pic(t, *pic)
    if done == "rerated" or (done == "rated" and await _discount(t)):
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
        await _flag(t, key, "photo unavailable")
        return
    verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
    await save(t, {"photo_verdicts": verdicts}, key)


Pic = tuple[int, str, str | None, str, dict[str, Any] | None]


def _resting(verdict: dict | None, now: datetime) -> bool:
    last = parse_iso((verdict or {}).get("screened_at"))
    return last is not None and now - last < _PIC_RETRY_GAP


def replay_of(st: dict) -> dict | None:
    p = st.get("pending_rating") or {}
    return p if p.get("parts") and p.get("rec") else None


async def fetch_image(client: Any, url: str | None) -> str | None:
    frames = await download_frames(client, [url]) if url and client is not None else []
    image = shrink_data_url(frames[0], inbound_describe._IMG_MAX_EDGE) if frames else None
    return None if image is None or image is frames[0] else image


def _verdict(v: list) -> tuple[str | None, str, dict[str, Any] | None]:
    bucket, desc, fields = [*v, "", None][:3]
    return bucket, desc or "", fields if isinstance(fields, dict) else None


async def screen_pending(t: _Turn, anchor: datetime | None, key: str) -> tuple[bool, Pic | None]:
    if anchor is None:
        return True, None
    aid, fid = t.cfg.account_id, t.c.fan_id
    st = fan_state(t.f, key)
    if (p := replay_of(st)) is not None:
        return True, (int(p["pic_id"]), "", p.get("bucket"), "", None)
    seen = {str(mid) for mid in st.get("seen") or []}
    verdicts = dict(st.get("photo_verdicts") or {})
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.message_id, Message.direction, Message.body, Message.media_count, Message.raw_json,
                   Message.created_at, Message.automation_kind)
            .where(Message.account_id == aid, Message.fan_id == fid, Message.is_unsent.is_(False),
                   Message.created_at > anchor)
            .order_by(Message.created_at, Message.message_id))).all()

    checked = 0
    pic = None
    for n in range(len(rows) - 1, -1, -1):
        r = rows[n]
        if (r.direction != "in" or not r.media_count or str(r.message_id) in seen
                or not newer(st, r.created_at)):
            continue
        photos = list(_photos(r.raw_json))
        if not photos:
            continue
        if under_18(his_turn(rows, n)):
            await _flag(t, key, "says he is under 18")
            return False, None
        words = _strip_html(r.body).strip()
        for i, photo in enumerate(photos):
            attachment = f"{r.message_id}:{i}:{photo.get('id', '')}"
            verdict = verdicts.get(attachment)
            if verdict is None or isinstance(verdict, dict):
                if not t.cfg.rate_keys or checked >= _PICS_PER_PASS or _resting(verdict, t.now):
                    return False, None
                checked += 1
                image = await fetch_image(t.client, still_url(photo))
                if image is None:
                    await _unavailable(t, verdicts, attachment, key)
                    return False, None
                j = await judge(aid, image, fan_id=fid, words=words)
                tries = (verdict or {}).get("tries", 0) + 1
                if j.bucket is None and tries < _PIC_TRIES:
                    if not t.cfg.dry_run:
                        verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
                        await save(t, {"photo_verdicts": verdicts}, key)
                    return False, None
                keep = j.read is not None and j.bucket in FLATTERING
                verdict = verdicts[attachment] = [j.bucket, j.read.desc[:600] if keep else "",
                                                  dict(j.read.fields) if keep else None]
                if not t.cfg.dry_run:
                    await save(t, {"photo_verdicts": verdicts}, key)
            if pic is None:
                pic = (int(r.message_id), words, *_verdict(verdict))
    return True, pic


async def rate_pic(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None = None, key: str = STATE_KEY) -> str:
    fid = t.c.fan_id
    pending = replay_of(fan_state(t.f, key))
    if pending is not None and pending["pic_id"] == str(pic_id):
        if t.cfg.dry_run:
            t.out.kind, t.out.replies_sent = "dry_run", 1
            return "dry_run"
        pending = {**pending, "tries": pending.get("tries", 0) + 1}
        await save(t, {"pending_rating": pending}, key)
    else:
        prepared = await _prepare(t, pic_id, words, bucket, desc, fields, key)
        if isinstance(prepared, str):
            return prepared
        pending = prepared

    def stamp(now: str) -> dict[str, dict]:
        patches = rating_patch(t.f, pending["rec"])
        patches[key] = {**patches.get(key, {}), **_drop_pic(fan_state(t.f, key), pic_id), "rated_at": now,
                        "discount_due": pending["first"]}
        return patches

    await _send_and_stamp(t, pending["parts"], f"wcfi_rate:{fid}:{pic_id}", stamp, ledger=True)
    if not t.sent_ok:
        if pending["tries"] >= _PIC_TRIES:
            await _seen(t, pic_id, "send_failed", key)
        return "unsent"
    return "rated" if pending["first"] else "rerated"


async def _prepare(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None, key: str) -> dict | str:
    prev = last_rating(t.f)
    if (bucket == UNCLEAR and prev is None and not opener_rated(t.f)
            and not fan_state(t.f, key).get("reask_at")):
        return await _reask(t, pic_id, key)
    pending = fan_state(t.f, key).get("pending_rating") or {}
    tries = pending.get("tries", 0) if pending.get("pic_id") == str(pic_id) else 0
    if tries >= _PIC_TRIES:
        await _seen(t, pic_id, "rate_exhausted", key)
        return "skipped"
    pending = {"pic_id": str(pic_id), "bucket": bucket, "tries": tries}
    if not t.cfg.dry_run and bucket in FLATTERING:
        pending["tries"] += 1
        await save(t, {"pending_rating": pending}, key)
    status, parts = await rating(t, bucket, desc, words, fields=fields, prev=prev)
    if parts is None:
        if status == "dropped" and pending["tries"] < _PIC_TRIES and not t.cfg.dry_run:
            return "blocked"
        await _seen(t, pic_id, "write_failed" if status == "dropped" else bucket or "no_answer", key)
        return "skipped"
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    pending = {**pending, "parts": parts, "first": prev is None,
               "rec": rating_record(bucket, PicRead(desc, fields or blank_fields(), ""), now_iso())}
    await save(t, {"pending_rating": pending}, key)
    return pending


async def _reask(t: _Turn, pic_id: int, key: str) -> str:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    await _send_and_stamp(t, [t.cfg.settings.rate_unclear_line], f"wcfi_rate_reask:{t.c.fan_id}:{pic_id}",
                          lambda now: {key: {**_drop_pic(fan_state(t.f, key), pic_id), "reask_at": now}})
    if not t.sent_ok:
        return "unsent"
    t.out.kind = "rate_reasked"
    return "reasked"


async def rating(t: _Turn, bucket: str | None, desc: str | None, words: str, *,
                 fields: dict[str, Any] | None = None, prev: dict[str, Any] | None = None,
                 purpose: str | None = None) -> tuple[RatingStatus, list[str] | None]:
    if bucket not in FLATTERING:
        return "skipped", None
    parts = await write_rating(t, bucket, desc or "", words, fields=fields, prev=prev, purpose=purpose)
    return ("rated", parts) if parts else ("dropped", None)


async def write_rating(t: _Turn, bucket: str, desc: str, words: str, *, fields: dict[str, Any] | None = None,
                       purpose: str | None = None, lang: str | None = None,
                       prev: dict[str, Any] | None = None) -> list[str] | None:
    cfg = t.cfg
    purpose = purpose or wc._PURPOSE
    lang = lang or _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    try:
        res = await freed_chat(
            budget_s=INLINE_MAX_S, model=cfg.model,
            messages=rating_messages(cfg.persona, cfg.guardrail, bucket, desc, words, lang, fields, prev),
            purpose=purpose, account_id=cfg.account_id, fan_id=t.c.fan_id,
            temperature=cfg.settings.reply_temperature)
    except (run_slot.SlotLost, LLMCapExceeded, LLMKeyError):
        raise
    except Exception:
        log.warning("welcome rate writer failed account=%s fan=%s", cfg.account_id, t.c.fan_id, exc_info=True)
        return None
    raw, _ = await wc._turn_tag_and_finalize(t, (res.content or "").strip(), "skip", lang, purpose=purpose)
    descs = [desc, str((prev or {}).get("desc") or "")]
    if not leaks(raw, descs):
        parts = await wc._turn_shape(t, raw, lang, None, multiline=True)
        if not parts or not leaks("\n".join(parts), descs):
            return parts
    t.out.kind = "rate_leak"
    log.warning("welcome rate writer echoed its input, dropped account=%s fan=%s", cfg.account_id, t.c.fan_id)
    return None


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
