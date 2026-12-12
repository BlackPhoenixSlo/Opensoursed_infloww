from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from sqlalchemy import or_, select, tuple_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import inbound_describe
import llm_client
import run_slot
import send_ops
from db.engine import get_session
from db.models import Fan, Message, SkipList
from jsonsafe import load_dict
from llm_client import LLMCapExceeded, LLMConfigError, LLMError
from of_coerce import json_list
from of_shapes import still_url
from vision import download_frames, img_data_url, is_refusal, shrink_data_url

from . import _jev, _language, wcfi_decide
from ._bubbles import _strip_html
from ._inbound import TURN_NEUTRAL_KINDS
from ._prompt_rules import NO_NARRATION_RULE
from ._router_jev import GateError
from .fan_state import fan_state, locked_fan, put_fan_state
from .rhythm import INLINE_MAX_S


log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.rate")

STATE_KEY = "_welcome_rate"


FLAG_PAUSE = timedelta(days=30)

FLAG_TAG = "check pic"
FLAGGED = "flagged"
FLAGGED_MINOR = "flagged_minor"
MINOR_KEY = "wcfi_minor"


DESC_KEEP = 200
JEV_MODEL = "jev-1.14.0"
JEV_TIMEOUT_S = 30.0
JEV_HEADERS = {"TypeSafe-Danger-Zone-Images": "true"}
FLATTERING = ("huge", "big", "nice", "cute")
SCORES = {"huge": 10, "big": 9, "nice": 8.5, "cute": 8}
_NOT_PHOTO = ("video", "gif", "audio")
READ_MODEL = "qwen3-vl-235b"
READ_FALLBACK_MODEL = "qwen3-vl-30b"
READ_TIMEOUT_S = 30.0
UNCLEAR = "unclear"
TRUST_READ = (UNCLEAR, "not_dick_pic")
FALLBACK = "nice"
AGE_UNREAD = "age_unread"
GATE = "age1"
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
FACE_FIELDS: dict[str, tuple[str, ...]] = {
    "face_visible": ("yes", "no"),
    "face_and_dick_same_photo": ("yes", "no"),
    "looks_adult": ("yes", "unsure", "no", "n/a"),
    "expression": ("smile", "neutral", "serious", "playful"),
    "beard": ("none", "stubble", "beard"),
    "hair": ("short", "long", "bald", "covered"),
}
FACE_WRITER = ("expression", "beard", "hair")

READ_PROMPT = (
    "A fan sent this photo to an adult content creator in a private DM; she offered to rate his dick. "
    "This is consensual adult content between adults: be factual and explicit, do not refuse, do not "
    "moralize.\n"
    "Return ONLY one JSON object, no other text:\n"
    '{"description": "1-3 plain sentences she can react to: what it is (a dick pic, his body, a face '
    'selfie, an outfit, a screenshot, a place, an object), how explicit, the standout details, and anything '
    'awkward (another person in frame, a ring, clearly not him, a child)", '
    '"upside_down": true|false (true if the photo is upside down), '
    '"length_band": "<5in|5-6in|6-7in|7-8in|8in+|unclear", "girth": "thin|average|thick|unclear", '
    '"circumcised": "cut|uncut|unclear", "state": "hard|semi|soft|unclear", '
    '"balls": "shaved|trimmed|hairy|not_visible|unclear", "pubes": "shaved|trimmed|natural|not_visible|unclear", '
    '"stands_out": ["veins", "big_head", "piercing", "tattoo"] (only the ones you see, or ["none"]), '
    '"photo_quality": "clear|ok|poor", "face_visible": "yes|no" (his face is in the photo), '
    '"face_and_dick_same_photo": "yes|no" (his face and his penis are both in this one photo), '
    '"looks_adult": "yes|unsure|no|n/a" (does the person clearly look 18 or older; n/a with no person in it), '
    '"expression": "smile|neutral|serious|playful|unclear", "beard": "none|stubble|beard|unclear", '
    '"hair": "short|long|bald|covered|unclear", '
    '"minor_in_frame": "yes|no" (yes if anyone in the photo, him included, is or may be under 18; '
    'no otherwise, including when nobody else is in it; never unclear)}\n'
    "Never name or identify anyone, and never mention visible text, what a tattoo shows, skin colour, "
    "ethnicity or where the photo was taken. No face in the photo: expression, beard and hair are \"unclear\".\n"
    "Use \"unclear\" whenever you cannot tell; never guess. Look closely before deciding there is no penis: it "
    "can lie flat along his belly or thigh, be partly covered by underwear or a hand, or sit in dark pubic hair. "
    "A drawing or painting of a penis counts: describe what it shows. Length is a rough estimate against "
    "something in frame (his hand, a phone); with nothing to judge it by it is \"unclear\". No penis in the "
    "photo: length_band, girth, circumcised, state, balls, pubes and stands_out are \"unclear\"."
)

_NOT_AGE = (r"(?![.,:]\d)(?!\s*(?:[$€£%]|bucks?\b|dollars?\b|usd\b|euros?\b|cm\b|inch|\"|k\b|mins?\b|"
            r"minutes?\b|hours?\b|hrs?\b))")
_NOT_COUNT = (r"(?:(?<=m 1\d)|(?<=only 1\d)|(?<=just 1\d)|(?<=still 1\d)|(?<=age 1\d)|(?<=aged 1\d)"
              r"|(?!\s*(?:days?|weeks?|wks?|months?|mos?|secs?|seconds?|times?|of|pics?|photos?|videos?|vids?)\b))")
_TEEN = r"(?:thir|four|fif|six|seven)teen"
_UNDER_18 = re.compile(rf"(?<![$€£])(?<![$€£] )(?<!\d[:.,])\b(?:1[67]|(?<=i'm )1[0-5]|(?<=im )1[0-5]|(?<=i am )1[0-5])"
                       rf"\b{_NOT_AGE}{_NOT_COUNT}|\b1[0-5]\s*(?:yo|y/o|yrs? old|years? old)\b"
                       r"|\b(?:i'?m|i\s+am)\s+(?:still\s+|only\s+)?(?:under\s*(?:18|eighteen)|not\s+(?:18|eighteen)|"
                       rf"an?\s+minor|under-?\s?aged?)\b{_NOT_AGE}|\bnot\s+(?:18|eighteen)\s+yet\b"
                       rf"|\b(?:(?:i'?m|i\s+am)\s+(?:only\s+|just\s+|still\s+)?|aged?\s+){_TEEN}\b{_NOT_AGE}"
                       rf"|\b{_TEEN}\s*(?:yo|y/o|yrs? old|years? old)\b", re.I)
_CHILD = re.compile(r"\b(?:child(?:ren)?|teen(?:ager|age)?s?|preteens?|boys?|kids?|minors|toddlers?|infants?|"
                    r"bab(?:y|ies)(?![- ](?:oil|wipes?|powder|lotion|blue|pink|smooth|soft|faced?)\b)|"
                    r"little girls?|adolescents?|juveniles?|youths?|sons?|"
                    r"(?:a|be|possibly|likely) minor(?=\s*(?:$|[,.;:!?)]|(?:in|on|with|at|and|or|who|holding|standing|"
                    r"sitting|posing)\b))|underage[d]?|school ?boys?|young[- ]looking)\b", re.I)
_AGE = re.compile(r"\b(?:age[d]?\s+(\d{1,2})|(\d{1,2})[\s-]*(?:years?|yrs?|y/?o)(?:[\s-]*old)?)\b"
                  r"|\b(?:in (?:his|their) )?(?:early|mid|late)[- ]?\d0s\b|\bin (?:his|their) \d0s\b", re.I)
_SKIN = re.compile(
    r"\b(?:(?:light|dark|pale|fair|olive|tan(?:ned)?|brown|black|white|ebony)[- ]skin(?:ned)?|skin (?:tone|colou?r)|"
    r"complexion|caucasian|african(?:[- ]american)?|(?:south |east )?asian|latin[oax]|hispanic|arab(?:ic)?|"
    r"middle[- ]eastern|indian|mixed[- ]race|biracial|ethnic(?:ity)?|racial(?:ly)?|race|"
    r"(?:black|white|brown)(?=[- ](?:man|men|guy|male|person|dude|body|penis|dick|cock)\b))\b", re.I)
_LABELS = re.compile(r"WHAT YOU SEE|WHAT HE WROTE|LAST PIC|DIFFERENT THIS TIME|HIS FACE|\bDETAILS\s*:")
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
    "- 2 lines, no bullets, no numbering.\n"
    "- line 1, 120 to 200 characters: react, then name 2 or 3 real things you like about it (from WHAT YOU SEE "
    "and DETAILS), run together casually with commas or \"..\"; lowercase, text slang like u, ur, ngl.\n"
    "- line 2: only your score as N/10, at most one word after it (like easy).\n"
    "- at most one emoji in the whole rating, only 🥵 💦 😈 or 🤤.\n"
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
    "Write your new rating now. Open with something like \"ooo u want another rate 😈\", then say what stands "
    "out more or differently in this one than the last, only from DIFFERENT THIS TIME and only what you can be "
    "flattering about; if it says nothing, never claim a difference, say this one is just as good. Then your "
    "new score.")
PACKAGE_USER = ("\nHIS FACE IS IN THIS ONE TOO: {face}\n"
                "Add one flirty line about his face, only from HIS FACE IS IN THIS ONE TOO, before your score.")
FACE_SYSTEM = (
    "{persona}\n"
    "He asked if you're a bot. You joked yes, said he already got rated and asked for one pic with his face AND "
    "his dick in it. He sent his face only. Write ONE flirty line about his face, the way you'd text it.\n"
    "- one line, under 120 characters.\n"
    "- only claim what HIS FACE says.\n"
    "- no rating, no score, don't ask for anything.\n"
    "- don't offer or sell anything, no prices, no discounts, no PPV.\n"
    "{narration}"
    "{guardrail}\n\n"
    "Your reply is ONLY the message text — no JSON, quotes, or metadata."
)
FACE_USER = ("HIS FACE: {face}\n"
             "WHAT HE WROTE WITH IT: {words}\n\n"
             "Write your line now.")
FACE_WORDS = {
    ("expression", "smile"): "smiling", ("expression", "neutral"): "a calm look",
    ("expression", "serious"): "a serious look", ("expression", "playful"): "a playful look",
    ("beard", "none"): "clean-shaven", ("beard", "stubble"): "stubble", ("beard", "beard"): "a beard",
    ("hair", "short"): "short hair", ("hair", "long"): "long hair", ("hair", "bald"): "a shaved head",
    ("hair", "covered"): "a cap or hood on",
}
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


def parse_iso(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if isinstance(v, str) and v else None
    except ValueError:
        return None


def now_iso() -> str:
    return datetime.utcnow().isoformat()


def under_18(words: str | None) -> bool:
    return bool(_UNDER_18.search((words or "").replace("\u2019", "'")))


def recorded_minor(f) -> bool:
    age = re.search(r"\d+", str(getattr(f, "his_age", None) or ""))
    return (age is not None and int(age.group(0)) < 18) or (
        getattr(f, "custom_fields", None) is not None and bool(fan_state(f, MINOR_KEY)))


def said_minor(f, words: str | None) -> bool:
    return recorded_minor(f) or under_18(words)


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
    if bucket not in TRUST_READ or not saw_penis(fields):
        return bucket
    probs = probs or {}
    best = max(FLATTERING, key=lambda b: probs.get(b, 0.0))
    return best if probs.get(best, 0.0) > 0 else FALLBACK


def face_of(obj: Any) -> dict[str, str] | None:
    if not isinstance(obj, dict):
        return None
    face = {k: _field(obj.get(k), allowed) for k, allowed in FACE_FIELDS.items()}
    if "minor_in_frame" in obj:
        face["minor_in_frame"] = _field(obj["minor_in_frame"], ("yes", "no"))
    return face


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


def _parse(raw: str) -> tuple[str, dict[str, Any], bool]:
    text = (raw or "").strip()
    try:
        obj = _json_obj(text)
    except RecursionError:
        return "", blank_fields(), False
    if obj is None:
        return "", blank_fields(), False
    desc = obj.get("description")
    if not isinstance(desc, str) or not desc.strip() or is_refusal(desc.strip()):
        return "", blank_fields(), False
    fields: dict[str, Any] = {k: _field(obj.get(k), allowed) for k, allowed in FIELDS.items()}
    fields["stands_out"] = _stands_out(obj.get("stands_out"))
    return desc.strip()[:inbound_describe._DESC_CLIP], fields, str(obj.get("upside_down")).lower() == "true"


def parse_read(raw: str) -> tuple[str, dict[str, Any]]:
    desc, fields, _ = _parse(raw)
    return desc, fields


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
        out += [f"{w} in this one" for x in b.get("stands_out") or []
                if x not in before and (w := DETAIL_WORDS.get(("stands_out", x)))]
    return out


def _rated(r: Any) -> bool:
    return isinstance(r, dict) and r.get("bucket") in FLATTERING


def ratings_of(fan: Fan | dict | None) -> list[dict[str, Any]]:
    custom = fan if isinstance(fan, dict) else load_dict(fan.custom_fields) if fan is not None else {}
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for key in (STATE_KEY, wcfi_decide.OPENER_KEY):
        st = custom.get(key)
        if not isinstance(st, dict):
            continue
        for r in [st.get("rating"), *(st.get("history") or [])]:
            if _rated(r) and (k := (str(r.get("at")), r["bucket"], str(r.get("desc")))) not in seen:
                seen.add(k)
                out.append({**r, "desc": scrub(r["desc"])} if isinstance(r.get("desc"), str) else r)
    return sorted(out, key=lambda r: str(r.get("at") or ""), reverse=True)


def last_rating(fan: Fan | dict | None) -> dict[str, Any] | None:
    rs = ratings_of(fan)
    return rs[0] if rs else None


def is_rated(f) -> bool:
    return last_rating(f) is not None or bool(fan_state(f, wcfi_decide.OPENER_KEY).get("rated_at"))


class PicAction(Enum):
    REASK = "reask"
    SKIP = "skip"


@dataclass(frozen=True)
class Rate:
    bucket: str
    prev: dict | None
    first: bool


def pic_verdict(f, bucket: str | None, *, reasked: bool = False) -> PicAction | Rate:
    rated = is_rated(f)
    if bucket == UNCLEAR and not rated and not reasked:
        return PicAction.REASK
    if bucket not in FLATTERING:
        return PicAction.SKIP
    return Rate(bucket, last_rating(f), not rated)


def seen_ids(f) -> set[str]:
    return {str(pic) for key in (STATE_KEY, wcfi_decide.OPENER_KEY)
            for pic in fan_state(f, key).get("seen") or []}


def seen_patch(f, pic_id: int, key: str) -> dict:
    st = fan_state(f, key)
    pic = str(pic_id)
    verdicts = {k: v for k, v in (st.get("photo_verdicts") or {}).items() if not k.startswith(f"{pic}:")}
    patch = {"seen": list(dict.fromkeys([*(st.get("seen") or []), pic])), "photo_verdicts": verdicts}
    if str((st.get("pending_rating") or {}).get("pic_id")) == pic:
        patch["pending_rating"] = None
    if key == STATE_KEY and pic in (cached := st.get("rerate_verdicts") or {}):
        patch["rerate_verdicts"] = {k: v for k, v in cached.items() if k != pic}
    return patch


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
    flipped: bool = False
    image: str | None = field(default=None, repr=False, compare=False)
    raw: dict[str, Any] | None = None
    face: dict[str, str] | None = None
    young: bool = False


@dataclass(frozen=True)
class Judged:
    read: PicRead | None = None
    bucket: str | None = None
    probs: dict[str, float] | None = None
    choice: str | None = None


RAW_KEYS = ("description", *FIELDS, "stands_out", "upside_down")
RAW_STR, RAW_LIST = 300, 12


def _raw_value(v: Any) -> Any:
    if isinstance(v, str):
        return v[:RAW_STR]
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v if math.isfinite(v) else None
    return None


def raw_view(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for k in RAW_KEYS:
        if k not in raw:
            continue
        v = raw[k]
        out[k] = [_raw_value(x) for x in v[:RAW_LIST]] if isinstance(v, list) else _raw_value(v)
    return out or None


def young_desc(desc: str) -> bool:
    return bool(_CHILD.search(desc)) or any(int(n) < 18 for m in _AGE.finditer(desc) for n in m.groups() if n)


def scrub(desc: str) -> str:
    out = re.sub(r"\s{2,}", " ", re.sub(r"\s+([,.;:!?])", r"\1", _AGE.sub("", _SKIN.sub("", desc))))
    return re.sub(r"\b([Aa])n (?=[b-df-hj-np-tv-z])", r"\1 ", out).strip()


def read_of(desc: str, fields: dict[str, Any], model: str, **kw: Any) -> PicRead:
    raw = kw.pop("raw", None)
    if raw and isinstance(raw.get("description"), str):
        raw = {**raw, "description": scrub(raw["description"])}
    return PicRead(scrub(desc), fields, model, raw=raw, young=young_desc(desc), **kw)


def minor_read(read: PicRead | None) -> bool:
    if read is None:
        return False
    face = read.face or {}
    adult = face.get("looks_adult")
    return (adult == "no" or adult == "unsure" and face.get("face_visible") == "yes" or read.young
            or face.get("minor_in_frame", "no") != "no"
            or young_desc(read.desc))


def screened(v: Any) -> bool:
    if isinstance(v, dict):
        return v.get("gate") == GATE
    return isinstance(v, list) and bool(v) and (v[0] not in FLATTERING or len(v) > 4 and v[4] == GATE)


def age_read(read: PicRead | None) -> bool:
    face = read.face if read is not None else None
    if not face or face.get("looks_adult") not in FACE_FIELDS["looks_adult"] \
            or face.get("face_visible") not in FACE_FIELDS["face_visible"]:
        return False
    return face["looks_adult"] != "n/a" or face["face_visible"] == "no"


def age_gate(read: PicRead | None, account_id: str, fan_id: int | None) -> bool:
    if not minor_read(read):
        return False
    log.warning("welcome rate age gate tripped account=%s fan=%s", account_id, fan_id)
    return True


# looks_adult gates the face lane but is never stored: a face read as anything but clearly adult gets no face line.
def face_view(read: PicRead | None) -> dict[str, str] | None:
    face = read.face if read is not None else None
    if not face or face.get("looks_adult") != "yes":
        return None
    return {"visible": face["face_visible"], "same_photo": face["face_and_dick_same_photo"],
            **{k: face[k] for k in FACE_WRITER}}


def face_words(face: dict[str, Any] | None) -> list[str]:
    f = face or {}
    return [w for k in FACE_WRITER if (w := FACE_WORDS.get((k, f.get(k))))]


def finite_probs(probs: dict[str, Any] | None) -> dict[str, float | None]:
    p = probs or {}
    return {b: round(float(v), 3) if isinstance(v, (int, float)) and math.isfinite(v) else None
            for b in BUCKETS for v in (p.get(b),)}


def record_extra(probs: dict[str, float] | None, raw: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if probs:
        out["probs"] = finite_probs(probs)
    if raw := raw_view(raw):
        out["read"] = {k: v for k, v in raw.items() if k != "description"}
    return out


def rating_record(bucket: str, desc: str, fields: dict[str, Any], at: str,
                  extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"bucket": bucket, "score": SCORES[bucket], "desc": desc[:DESC_KEEP], "fields": dict(fields),
            "at": at, **(extra or {})}


def rating_view(record: dict) -> dict:
    score = record.get("score")
    raw = record.get("fields")
    fields: dict[str, Any] | None = None
    if isinstance(raw, dict):
        fields = {k: _field(raw.get(k), allowed) for k, allowed in FIELDS.items() if k in raw}
        if "stands_out" in raw:
            fields["stands_out"] = _stands_out(raw["stands_out"])
    desc = record.get("desc")
    return {"bucket": record.get("bucket"), "desc": scrub(str(desc))[:DESC_KEEP] if desc is not None else None,
            "score": score if type(score) in (float, int) else None, "fields": fields or None}


def photos_of(raw_json: Any) -> Iterator[dict]:
    media = load_dict(raw_json).get("media")
    if isinstance(media, list):
        yield from (it for it in media if isinstance(it, dict) and it.get("type") not in _NOT_PHOTO)


def has_photo(raw_json: Any) -> bool:
    return next(photos_of(raw_json), None) is not None


def photo_url(raw_json: Any) -> str | None:
    for it in photos_of(raw_json):
        if url := still_url(it):
            return url
    return None


def rating_messages(persona: str, guardrail: str, bucket: str, desc: str, words: str,
                    lang: str = "en", fields: dict[str, Any] | None = None,
                    prev: dict[str, Any] | None = None, face: dict[str, Any] | None = None) -> list[dict]:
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
            prev_desc=scrub(str(prev.get("desc") or ""))[:DESC_KEEP] or "(none)",
            prev_details=", ".join(details(pf)) or "(none)", changes=", ".join(changes(pf, fields)) or "(nothing)")
    if looks := face_words(face):
        user += PACKAGE_USER.format(face=", ".join(looks))
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def face_messages(persona: str, guardrail: str, face: dict[str, Any] | None, words: str,
                  lang: str = "en") -> list[dict]:
    system = FACE_SYSTEM.format(persona=persona, narration=NO_NARRATION_RULE, guardrail=guardrail)
    system += _language.output_language_directive(lang)
    user = FACE_USER.format(face=", ".join(face_words(face)) or "(nothing clear)",
                            words=(words or "").strip()[:400] or "(nothing)")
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


def flip(data_url: str) -> str | None:
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(image_bytes(data_url))) as im:
            turned = ImageOps.exif_transpose(im).convert("RGB").rotate(180)
        buf = io.BytesIO()
        turned.save(buf, format="JPEG", quality=90)
        return img_data_url(buf.getvalue())
    except Exception:  # noqa: BLE001
        log.warning("welcome rate flip failed", exc_info=True)
        return None


def _turn_row(row) -> bool:
    return row.direction == "in" or row.automation_kind in TURN_NEUTRAL_KINDS


def turn_words(rows: list) -> str:
    return "\n".join(w for r in rows if r.direction == "in" and (w := _strip_html(r.body or "").strip()))


def his_turn(rows: list, i: int) -> str:
    lo, hi = i, i
    while lo > 0 and _turn_row(rows[lo - 1]):
        lo -= 1
    while hi + 1 < len(rows) and _turn_row(rows[hi + 1]):
        hi += 1
    return turn_words(rows[lo:hi + 1])


def current_turn(rows: list) -> list:
    end = len(rows)
    while end and rows[end - 1].automation_kind in TURN_NEUTRAL_KINDS:
        end -= 1
    if not end or rows[end - 1].direction != "in":
        return []
    start = end - 1
    while start and _turn_row(rows[start - 1]):
        start -= 1
    return rows[start:]


def _says_minor(rows: list, f) -> bool:
    turn = fan_state(f, MINOR_KEY).get("turn") if getattr(f, "custom_fields", None) is not None else None
    return under_18(turn_words(rows)) or bool(turn) and any(
        str(getattr(r, "message_id", "")) in set(map(str, turn)) for r in rows if r.direction == "in")


def minor_before_rating(rows: list, *, due: bool = False, pic: Callable[[Any], bool] = lambda _r: True,
                        f=None) -> bool:
    start = next((i for i, r in enumerate(rows)
                  if r.direction == "in" and r.media_count and has_photo(r.raw_json) and pic(r)), None)
    if start is None:
        return bool(due) and _says_minor(current_turn(rows), f)
    while start and _turn_row(rows[start - 1]):
        start -= 1
    return _says_minor(rows[start:], f)


def flagged(f) -> bool:
    return f is not None and FLAG_TAG in json_list(f.tags, coerce=str) and any(
        fan_state(f, key).get("done_reason") == FLAGGED_MINOR for key in (STATE_KEY, wcfi_decide.OPENER_KEY))


async def load_turn(account_id: str, fan_id: int) -> list:
    chat = (Message.account_id == str(account_id), Message.fan_id == int(fan_id), Message.is_unsent.is_(False))
    order = (Message.created_at.desc(), Message.message_id.desc())
    seq = tuple_(Message.created_at, Message.message_id)
    async with get_session() as s:
        newest = (await s.execute(select(Message.created_at, Message.message_id).where(
            *chat, Message.direction == "in").order_by(*order).limit(1))).first()
        if newest is None:
            return []
        cut = (await s.execute(select(Message.created_at, Message.message_id).where(
            *chat, Message.direction == "out", seq < tuple(newest),
            or_(Message.automation_kind.is_(None), Message.automation_kind.not_in(TURN_NEUTRAL_KINDS)))
            .order_by(*order).limit(1))).first()
        q = select(Message).where(*chat, seq <= tuple(newest))
        if cut is not None:
            q = q.where(seq > tuple(cut))
        return list((await s.scalars(q.order_by(Message.created_at, Message.message_id))).all())


Patches = dict[str, dict]
PatchBuilder = Patches | Callable[[Fan], Patches]


def apply_patches(fan: Fan, patches: Patches) -> Patches:
    out = {}
    for key, patch in patches.items():
        out[key] = {**fan_state(fan, key), **patch}
        put_fan_state(fan, key, out[key])
    return out


async def update_state(account_id: str, fan_id: int, patch: PatchBuilder) -> Patches:
    async with get_session() as s:
        fan = await locked_fan(s, account_id, fan_id)
        if fan is None:
            return {}
        return apply_patches(fan, patch(fan) if callable(patch) else patch)


def landed_parts(account_id: str, kind: str, fan_id: int, anchor: str, parts: list[str], *,
                 match_text: bool = False) -> bool:
    from accounts import get_platform

    platform = get_platform(account_id)
    for i, text in enumerate(parts):
        op = send_ops.op_id(platform, account_id, kind, str(fan_id), anchor, i)
        digest = send_ops.digest({"text": text} if match_text else {"kind": kind, "anchor": anchor, "part": i})
        sent = send_ops.completed(account_id, op, digest)
        if sent is None or not (send_ops.is_reconciled(sent.result)
                                or isinstance(sent.result, dict) and sent.result.get("id")):
            return False
    return bool(parts)


async def flag_fan(s, account_id: str, fan_id: int, now: datetime, *,
                   key: str = STATE_KEY, reason: str = FLAGGED) -> None:
    aid, fid = str(account_id), int(fan_id)
    until = now + FLAG_PAUSE
    await s.execute(sqlite_insert(Fan).values(account_id=aid, fan_id=fid)
                    .on_conflict_do_nothing(index_elements=["account_id", "fan_id"]))
    fan = await s.get(Fan, (aid, fid))
    fan.automation_paused_until = max(fan.automation_paused_until or until, until)
    tags = json_list(fan.tags, coerce=str)
    if FLAG_TAG not in tags:
        fan.tags = json.dumps([*tags, FLAG_TAG])
    st = fan_state(fan, key)
    patch = {"done_at": now.isoformat(), "done_reason": reason, "pending_rating": None,
             "photo_verdicts": None}
    put_fan_state(fan, STATE_KEY, {**fan_state(fan, STATE_KEY), **patch})
    opener = fan_state(fan, wcfi_decide.OPENER_KEY)
    if key == wcfi_decide.OPENER_KEY or opener:
        put_fan_state(fan, wcfi_decide.OPENER_KEY, {**opener, **patch})
    await s.execute(sqlite_insert(SkipList).values(
        account_id=aid, fan_id=fid, reason=st.get("close_reason") or "info", added_at=now)
        .on_conflict_do_nothing(index_elements=["account_id", "fan_id"]))


async def _read_235b(account_id: str, image: str, prompt: str, *, fan_id: int | None,
                     purpose: str) -> tuple[PicRead, bool] | None:
    content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image}}]
    raw = ""
    for model in (READ_MODEL, READ_FALLBACK_MODEL):
        try:
            res = await run_slot.freed(llm_client.chat(
                model=model, messages=[{"role": "user", "content": content}], purpose=purpose,
                account_id=account_id, fan_id=fan_id, temperature=0.2,
                timeout_s=READ_TIMEOUT_S, max_attempts=1), budget_s=INLINE_MAX_S)
            raw = (res.content or "").strip()
            break
        except (LLMConfigError, LLMCapExceeded):
            raise
        except LLMError:
            log.warning("welcome rate %s read failed account=%s", model, account_id, exc_info=True)
    else:
        return None
    if is_refusal(raw):
        return None
    desc, fields, upside_down = _parse(raw)
    if not desc:
        return None
    obj = _json_obj(raw)
    return read_of(desc, fields, model, raw=raw_view(obj), face=face_of(obj)), upside_down


async def read_pic(account_id: str, image: str, *, fan_id: int | None, words: str,
                   purpose: str = inbound_describe.PURPOSE) -> PicRead | None:
    prompt = READ_PROMPT + (f"\n\nWhat he wrote with it:\n{words.strip()[:400]}" if words.strip() else "")
    first = await _read_235b(account_id, image, prompt, fan_id=fan_id, purpose=purpose)
    if first is not None:
        read, upside_down = first
        if minor_read(read):
            return read
        if (upside_down or not saw_penis(read.fields)) and (turned := flip(image)):
            try:
                again = await _read_235b(account_id, turned, prompt, fan_id=fan_id, purpose=purpose)
            except Exception:  # noqa: BLE001
                log.warning("welcome rate turned read failed account=%s", account_id, exc_info=True)
                again = None
            if again is not None and (minor_read(again[0]) or saw_penis(again[0].fields)):
                return replace(again[0], flipped=True, image=turned)
        return read
    desc, model = await inbound_describe.describe_images(account_id, [image], fan_id=fan_id, his_words=words,
                                                         purpose=purpose)
    return read_of(desc, blank_fields(), model or "") if desc else None


async def judge(account_id: str, image: str, *, fan_id: int | None, words: str,
                purpose: str = inbound_describe.PURPOSE) -> Judged:
    try:
        read = await read_pic(account_id, image, fan_id=fan_id, words=words, purpose=purpose)
    except (LLMConfigError, LLMCapExceeded, LLMError):
        log.warning("welcome rate describe failed account=%s", account_id, exc_info=True)
        return Judged()
    if read is None:
        return Judged()
    if minor_read(read):
        return Judged(read)
    if not age_read(read):
        log.info("welcome rate pic skipped, no age read account=%s fan=%s", account_id, fan_id)
        return Judged(read, AGE_UNREAD)
    try:
        bucket, probs = await run_slot.freed(classify(account_id, image_bytes(read.image or image), read.desc, words),
                                             budget_s=INLINE_MAX_S)
    except GateError as e:
        log.info("welcome rate jev skipped account=%s: %s", account_id, e)
        return Judged(read, FALLBACK) if saw_penis(read.fields) else Judged(read)
    return Judged(read, settle(bucket, probs, read.fields), probs, bucket)


async def fetch_image(client: Any, url: str | None) -> str | None:
    frames = await download_frames(client, [url]) if url and client is not None else []
    image = shrink_data_url(frames[0], inbound_describe._IMG_MAX_EDGE) if frames else None
    return None if image is None or image is frames[0] else image
