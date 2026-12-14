from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from . import _welcome_pace as wp

STYLE_VARIANTS = (
    "one short line, one emoji that fits.",
    "one short line, NO emoji this time.",
    ("TWO tiny texts on separate lines — a 2-4 word reaction, then your "
     "line/question. 0-1 emoji."),
    "one lazy lowercase line, no ending punctuation.",
    "one short line, use an emoji only if it adds to the reply.",
    "dont gush over his answer — a 1-2 word ack, then straight to your next question.",
)

BREATHER_VARIANTS = (
    "THIS MESSAGE: don't ask anything — just react, let it breathe.",
    "THIS MESSAGE: don't ask anything — tease him a lil, playful not mean.",
    "THIS MESSAGE: don't ask anything — react + a small thought of your own.",
)

QUESTION_WORDING: dict[str, tuple[str, ...]] = {
    "name": ("You DON'T know his real name yet. Ask what his name is / what you should call him.",),
    "age": ("You DON'T know his age yet. Find out how old he is.",),
    "location": ("You DON'T know where he lives. Ask where he's from.",
                 "He mentioned {city} but you don't know which country. Confirm or guess the country.",
                 "You know he's from {country} but not which city/area. Ask what part."),
    "job": ("You DON'T know what he does for work. Ask what he does for a living.",),
    "hobbies": ("You DON'T know his hobbies yet. Ask what he likes to do.",),
    "recent_events": ("Ask what's new in his life lately.",),
    "boobs_ass": ("You DON'T know what he's into (boobs/ass). Ask playfully.",),
}
QUESTION_KEYS = tuple(QUESTION_WORDING)
LOCATION_PARTS = ("location", "country_from_city", "city")

MAX_TURNS = 30
REPLY_TEMPERATURE = 0.85
REPLY_MAX_CHARS = 600
HISTORY_TAIL = 20
RATE_ASK_LINE = "send me a pic of ur dick and ill rate it 😈"
RATE_DISCOUNT_HEADLINE = "{pct}% OFF 😈"
RATE_DISCOUNT_CAPTION = "ok u get it cause i like ur dick"
RATE_UNCLEAR_LINE = "mm its kinda hard to see babe 🙈 send me a clearer one and ill rate it properly"
RATE_NOPIC_CAPTION = "ok fine u get it anyway.. still want that pic tho"
RATE_REASK_LINE = "u still owe me that pic 👀 send it"
RATE_FACE_NOPIC_CAPTION = "ok fine u get it anyway.. still want the whole package tho"
FACE_AND_DICK_ASK = "send me one with ur face AND ur dick in it"
FACE_ONLY_ASK = "ok now the same pic but with ur dick in it too"
BOT_OPENER_LINES = ("hahahah im a bot", "send me a dic pic and im gonna rate it", "bet bots cant do that lololo")
BOT_RATED_LINES = ("hahah ok im a bot 🤖", "u already got rated tho",
                   "send me one with ur face AND ur dick in it and ill rate the whole package 😈")
DISCOUNT_ASK_LINES = ("u already got my discount 😈",
                      "send me one with ur face AND ur dick in it and if i like the whole package ill give u another {pct}% off")
HAGGLE_OFFER_LINES = ("{amount} no 😂", "but send me a pic of ur dick, if i like it u get {pct}% off 😈")
HAGGLE_NO_AMOUNT = "lol no 😂"
CONTENT_OFFER_LINES = ("u want more? 😈", "send me a pic of ur dick, if i like it u get {pct}% off 😈")
HAGGLE_TEASE_LINE = "{amount} no 😂 u have to earn a discount"
HAGGLE_TEASE_NO_AMOUNT = "lol no 😂 u have to earn a discount"
HAGGLE_EARNED_LINES = ("ok u want that discount? 😈", "send me a pic of ur dick, if i like it u get {pct}% off")
BOT_OPENER_PCT = 0
WELCOME_LINE = "Hey bb thanks for the sub, what brought you here?? 😄"
GIF_LADDER = (0.7, 0.8, 0.9)
LADDER_MAX = 5
GIF_ONLY_PCT = 5
SELL_MIN, SELL_MAX, SELL_PCT, SELL_CAP = 2, 7, 100, 10
SecondDiscountWhen = Literal["any", "ask", "never"]
SECOND_DISCOUNT_WHEN: tuple[SecondDiscountWhen, ...] = get_args(SecondDiscountWhen)

LIMITS: dict[str, tuple[float, float]] = {
    "max_turns": (1, 60), "reply_temperature": (0.0, 1.5), "reply_max_chars": (100, 1000),
    "history_tail": (1, 40), "read_wpm": (60, 1000),
    "rate_after_exchanges": (1, 10), "rate_discount_pct": (10, 90), "bot_opener_pct": (0, 100),
    "gif_only_pct": (0, 100), "early_close_lead": (1, 9), "early_tease_turns": (0, 3),
    "haggle_tease_pct": (0, 100), "haggle_max_nudges": (1, 5), "rate_nopic_asks": (0, 5),
    "rate_nopic_wait_min": (15, 1440), "bot_max_fan_messages": (0, 100), "old_fan_warmup": (0, 5),
    "sell_min": (1, SELL_CAP), "sell_max": (1, SELL_CAP), "sell_pct": (0, 100),
}
VARIANTS_MAX = 8
TEXT_MAX = 300
THINK_MAX_S = 60.0
_INTS = ("max_turns", "reply_max_chars", "history_tail", "read_wpm", "rate_after_exchanges",
         "rate_discount_pct", "bot_opener_pct", "gif_only_pct", "early_close_lead",
         "early_tease_turns", "haggle_tease_pct", "haggle_max_nudges", "sell_min", "sell_max", "sell_pct",
         "rate_nopic_asks", "rate_nopic_wait_min", "bot_max_fan_messages", "old_fan_warmup")
_LISTS = ("style_variants", "breather_variants", "bot_opener_lines", "bot_rated_lines")
_EMPTY_OK = ("bot_rated_lines",)
_LINES = ("rate_ask_line", "rate_discount_caption", "rate_unclear_line", "welcome_line", "rate_nopic_caption",
          "rate_reask_line", "rate_discount_headline")
_SWITCHES = ("pace_on", "gifs_on", "emojis_on", "rate_pic", "early_close", "haggle_nudge_on", "sell_on",
             "personal_caption_on", "personal_ask_on", "rich_rate_on", "react_first_on")
_PCTS = ("gif_pct", "emoji_pct")
_CHOICES = {"second_discount_when": SECOND_DISCOUNT_WHEN}
KEYS = ("max_turns", "questions", *_LISTS, "reply_temperature", "reply_max_chars", "history_tail",
        "read_wpm", "think_s", *_SWITCHES, *_PCTS, "rate_after_exchanges", "rate_discount_pct", *_LINES,
        "bot_opener_pct", "gif_ladder", "gif_only_pct", "early_close_lead", "early_tease_turns", "haggle_tease_pct",
        "haggle_max_nudges", "sell_min", "sell_max", "sell_pct", "rate_nopic_asks", "rate_nopic_wait_min",
        "bot_max_fan_messages", "old_fan_warmup", "rate_nopic_caption", "rate_reask_line", *_CHOICES)
_LEGACY = ("gif_first_by",)
DEFAULT_THINK = tuple(wp.THINK_S[k] for k in wp.KINDS)


@dataclass(frozen=True)
class Question:
    key: str
    on: bool = True
    wording: tuple[str, ...] = ()


DEFAULT_QUESTIONS = tuple(Question(k, True, w) for k, w in QUESTION_WORDING.items())


@dataclass(frozen=True)
class Settings:
    max_turns: int = MAX_TURNS
    questions: tuple[Question, ...] = DEFAULT_QUESTIONS
    style_variants: tuple[str, ...] = STYLE_VARIANTS
    breather_variants: tuple[str, ...] = BREATHER_VARIANTS
    reply_temperature: float = REPLY_TEMPERATURE
    reply_max_chars: int = REPLY_MAX_CHARS
    history_tail: int = HISTORY_TAIL
    pace_on: bool = True
    read_wpm: int = wp.READ_WPM
    think_s: tuple[tuple[float, float], ...] = DEFAULT_THINK
    gifs_on: bool = True
    gif_pct: int | None = None
    gif_ladder: tuple[float, ...] = GIF_LADDER
    gif_only_pct: int = GIF_ONLY_PCT
    emojis_on: bool = False
    emoji_pct: int | None = None
    rate_pic: bool = True
    rate_after_exchanges: int = 2
    rate_discount_pct: int = 60
    rate_ask_line: str = RATE_ASK_LINE
    rate_discount_caption: str = RATE_DISCOUNT_CAPTION
    rate_unclear_line: str = RATE_UNCLEAR_LINE
    rate_nopic_asks: int = 2
    rate_nopic_wait_min: int = 120
    bot_max_fan_messages: int = 30
    old_fan_warmup: int = 2
    rate_nopic_caption: str = RATE_NOPIC_CAPTION
    rate_reask_line: str = RATE_REASK_LINE
    rate_discount_headline: str = RATE_DISCOUNT_HEADLINE
    bot_opener_pct: int = BOT_OPENER_PCT
    bot_opener_lines: tuple[str, ...] = BOT_OPENER_LINES
    bot_rated_lines: tuple[str, ...] = BOT_RATED_LINES
    welcome_line: str = WELCOME_LINE
    early_close: bool = True
    early_close_lead: int = 2
    early_tease_turns: int = 1
    haggle_tease_pct: int = 50
    haggle_nudge_on: bool = True
    haggle_max_nudges: int = 2
    sell_on: bool = True
    sell_min: int = SELL_MIN
    sell_max: int = SELL_MAX
    sell_pct: int = SELL_PCT
    personal_caption_on: bool = True
    personal_ask_on: bool = True
    rich_rate_on: bool = True
    react_first_on: bool = True
    second_discount_when: SecondDiscountWhen = "any"
    ask_order: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _lines: dict[str, str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        order: list[str] = []
        lines: dict[str, str] = {}
        for q in self.questions:
            parts = LOCATION_PARTS if q.key == "location" else (q.key,)
            for part, text in zip(parts, q.wording):
                lines[part] = text
                if q.on:
                    order.append(part)
        object.__setattr__(self, "ask_order", tuple(order))
        object.__setattr__(self, "_lines", lines)

    def line(self, part: str, *, city: str = "", country: str = "") -> str:
        return "- " + self._lines[part].replace("{city}", city).replace("{country}", country)

    @property
    def think(self) -> dict[str, tuple[float, float]]:
        return dict(zip(wp.KINDS, self.think_s))

    @classmethod
    def from_steps(cls, steps: Any) -> Settings:
        steps = steps if isinstance(steps, dict) else {}
        raw = steps.get("tuning")
        raw = raw if isinstance(raw, dict) else {}
        kw: dict[str, Any] = {}
        for k in (*_INTS, "reply_temperature"):
            v = raw.get(k)
            if k == "history_tail" and v is None:
                v = steps.get("history_tail")
            if _number(v, integer=k in _INTS):
                lo, hi = LIMITS[k]
                c = min(max(v, lo), hi)
                kw[k] = int(c) if k in _INTS else float(c)
        for k in _LISTS:
            items = _texts(raw.get(k))[:VARIANTS_MAX]
            if items or k in _EMPTY_OK and isinstance(raw.get(k), list):
                kw[k] = tuple(items)
        qs = _questions(raw.get("questions"))
        if qs is not None and any(q.on for q in qs):
            kw["questions"] = qs
        for k in _SWITCHES:
            if isinstance(raw.get(k), bool):
                kw[k] = raw[k]
        for k in _PCTS:
            if _pct_ok(raw.get(k)):
                kw[k] = int(raw[k])
        for k in _LINES:
            if _text_ok(raw.get(k)):
                kw[k] = raw[k].strip()
        for k, opts in _CHOICES.items():
            if raw.get(k) in opts:
                kw[k] = raw[k]
        if _ladder_ok(raw.get("gif_ladder")):
            kw["gif_ladder"] = tuple(float(x) for x in raw["gif_ladder"])
        think = raw.get("think_s")
        if isinstance(think, dict):
            kw["think_s"] = tuple(_think_pair(think.get(k), d) for k, d in zip(wp.KINDS, DEFAULT_THINK))
        hi = kw.get("sell_max", SELL_MAX)
        if kw.get("sell_min", SELL_MIN) > hi:
            kw["sell_min"] = hi
        return cls(**kw)

    def to_json(self) -> dict[str, Any]:
        return {"max_turns": self.max_turns,
                "questions": [{"key": q.key, "on": q.on, "wording": list(q.wording)} for q in self.questions],
                "style_variants": list(self.style_variants), "breather_variants": list(self.breather_variants),
                "reply_temperature": self.reply_temperature, "reply_max_chars": self.reply_max_chars,
                "history_tail": self.history_tail, "pace_on": self.pace_on, "read_wpm": self.read_wpm,
                "think_s": {k: list(v) for k, v in self.think.items()},
                "gifs_on": self.gifs_on, "gif_pct": self.gif_pct,
                "gif_ladder": list(self.gif_ladder), "gif_only_pct": self.gif_only_pct,
                "emojis_on": self.emojis_on, "emoji_pct": self.emoji_pct, "rate_pic": self.rate_pic,
                "rate_after_exchanges": self.rate_after_exchanges, "rate_discount_pct": self.rate_discount_pct,
                "rate_ask_line": self.rate_ask_line, "rate_discount_caption": self.rate_discount_caption,
                "rate_unclear_line": self.rate_unclear_line, "rate_nopic_asks": self.rate_nopic_asks,
                "rate_nopic_wait_min": self.rate_nopic_wait_min,
                "bot_max_fan_messages": self.bot_max_fan_messages, "old_fan_warmup": self.old_fan_warmup,
                "rate_nopic_caption": self.rate_nopic_caption,
                "rate_reask_line": self.rate_reask_line, "rate_discount_headline": self.rate_discount_headline,
                "bot_opener_pct": self.bot_opener_pct, "bot_opener_lines": list(self.bot_opener_lines),
                "bot_rated_lines": list(self.bot_rated_lines), "welcome_line": self.welcome_line,
                "early_close": self.early_close, "early_close_lead": self.early_close_lead,
                "early_tease_turns": self.early_tease_turns, "haggle_tease_pct": self.haggle_tease_pct,
                "haggle_nudge_on": self.haggle_nudge_on, "haggle_max_nudges": self.haggle_max_nudges,
                "sell_on": self.sell_on, "sell_min": self.sell_min, "sell_max": self.sell_max,
                "sell_pct": self.sell_pct, "personal_caption_on": self.personal_caption_on,
                "personal_ask_on": self.personal_ask_on, "rich_rate_on": self.rich_rate_on,
                "react_first_on": self.react_first_on, "second_discount_when": self.second_discount_when}


def canonical_steps(steps: dict) -> dict:
    tuning = steps.get("tuning")
    legacy = isinstance(tuning, dict) and any(k in tuning for k in _LEGACY)
    if "history_tail" not in steps and not legacy:
        return steps
    tuning = {k: v for k, v in tuning.items() if k not in _LEGACY} if isinstance(tuning, dict) else {}
    if "history_tail" not in steps:
        return {**steps, "tuning": tuning}
    return {**{k: v for k, v in steps.items() if k != "history_tail"},
            "tuning": {**tuning, "history_tail": Settings.from_steps(steps).history_tail}}


DEFAULTS = Settings()


def _number(v: Any, *, integer: bool) -> bool:
    if isinstance(v, int):
        return not isinstance(v, bool)
    return isinstance(v, float) and math.isfinite(v) and (not integer or v.is_integer())


def _ladder_ok(v: Any) -> bool:
    return (isinstance(v, list) and 1 <= len(v) <= LADDER_MAX
            and all(_number(x, integer=False) and 0 <= x <= 1 for x in v))


def _pct_ok(v: Any) -> bool:
    return v is not None and _number(v, integer=True) and 0 <= v <= 100


def pct_hit(pct: int | None, seed: str) -> bool:
    return pct is None or random.Random(seed).random() * 100 < pct


def _pair_ok(v: Any) -> bool:
    return (isinstance(v, list) and len(v) == 2 and all(_number(x, integer=False) for x in v)
            and 0 <= v[0] <= v[1] <= THINK_MAX_S)


def _think_pair(v: Any, default: tuple[float, float]) -> tuple[float, float]:
    if not isinstance(v, list) or len(v) != 2 or not all(_number(x, integer=False) for x in v):
        return default
    lo, hi = (float(min(max(x, 0.0), THINK_MAX_S)) for x in v)
    return (lo, hi) if lo <= hi else (hi, lo)


def _text_ok(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip()) and len(v) <= TEXT_MAX


def _texts(v: Any) -> list[str]:
    return [s for s in v if _text_ok(s)] if isinstance(v, list) else []


def _questions(v: Any) -> tuple[Question, ...] | None:
    if not isinstance(v, list):
        return None
    seen: dict[str, Question] = {}
    for item in v:
        key = item.get("key") if isinstance(item, dict) else None
        if not isinstance(key, str) or key not in QUESTION_WORDING or key in seen:
            continue
        default = QUESTION_WORDING[key]
        wording = item.get("wording")
        ok = isinstance(wording, list) and len(wording) == len(default) and all(_text_ok(w) for w in wording)
        seen[key] = Question(key, item.get("on") is not False, tuple(wording) if ok else default)
    if not seen:
        return None
    return tuple(seen.values()) + tuple(q for q in DEFAULT_QUESTIONS if q.key not in seen)


def validate(tuning: Any) -> dict[str, str]:
    if not isinstance(tuning, dict):
        return {"tuning": "must be an object"}
    errors: dict[str, str] = {}
    for k in tuning:
        if k not in KEYS and k not in _LEGACY:
            errors[str(k)] = "unknown setting"
    for k in (*_INTS, "reply_temperature"):
        if k not in tuning:
            continue
        lo, hi = LIMITS[k]
        v = tuning[k]
        if not _number(v, integer=k in _INTS):
            errors[k] = "must be a whole number" if k in _INTS else "must be a number"
        elif not lo <= v <= hi:
            errors[k] = f"must be {lo:g} to {hi:g}"
    for k in _LISTS:
        if k not in tuning:
            continue
        v = tuning[k]
        lo = 0 if k in _EMPTY_OK else 1
        if not isinstance(v, list) or not lo <= len(v) <= VARIANTS_MAX:
            errors[k] = f"needs {lo} to {VARIANTS_MAX} lines"
            continue
        for i, s in enumerate(v):
            if not _text_ok(s):
                errors[f"{k}.{i}"] = f"1 to {TEXT_MAX} characters"
    if "questions" in tuning:
        errors.update(_question_errors(tuning["questions"]))
    for k in _SWITCHES:
        if k in tuning and not isinstance(tuning[k], bool):
            errors[k] = "must be true or false"
    for k in _PCTS:
        if tuning.get(k) is not None and not _pct_ok(tuning[k]):
            errors[k] = "must be a whole percent from 0 to 100, or empty"
    for k in _LINES:
        if k in tuning and not _text_ok(tuning[k]):
            errors[k] = f"1 to {TEXT_MAX} characters"
    for k, opts in _CHOICES.items():
        if k in tuning and tuning[k] not in opts:
            errors[k] = "must be one of " + ", ".join(opts)
    if "think_s" in tuning:
        errors.update(_think_errors(tuning["think_s"]))
    lo, hi = tuning.get("sell_min", SELL_MIN), tuning.get("sell_max", SELL_MAX)
    if "sell_min" not in errors and "sell_max" not in errors and lo > hi:
        errors["sell_min"] = "must not be above sell_max"
    if "gif_ladder" in tuning and not _ladder_ok(tuning["gif_ladder"]):
        errors["gif_ladder"] = f"needs 1 to {LADDER_MAX} numbers, each 0 to 1"
    return errors


def _think_errors(v: Any) -> dict[str, str]:
    if not isinstance(v, dict):
        return {"think_s": "must be an object"}
    errors: dict[str, str] = {}
    for k, pair in v.items():
        if k not in wp.KINDS:
            errors[f"think_s.{k}"] = "unknown reply kind"
        elif not _pair_ok(pair):
            errors[f"think_s.{k}"] = f"needs [low, high] seconds, 0 to {THINK_MAX_S:g}, low first"
    return errors


def _question_errors(v: Any) -> dict[str, str]:
    if not isinstance(v, list) or not v:
        return {"questions": "must be a list of questions"}
    errors: dict[str, str] = {}
    seen: set[str] = set()
    for i, q in enumerate(v):
        key = q.get("key") if isinstance(q, dict) else None
        if not isinstance(key, str) or key not in QUESTION_WORDING:
            errors[f"questions.{i}"] = "unknown question"
            continue
        if key in seen:
            errors[f"questions.{i}"] = "listed twice"
            continue
        seen.add(key)
        if "on" in q and not isinstance(q["on"], bool):
            errors[f"questions.{i}.on"] = "must be true or false"
        wording = q.get("wording")
        n = len(QUESTION_WORDING[key])
        if wording is None:
            continue
        if not isinstance(wording, list) or len(wording) != n:
            errors[f"questions.{i}.wording"] = f"needs {n} line{'s' if n > 1 else ''}"
            continue
        for j, w in enumerate(wording):
            if not _text_ok(w):
                errors[f"questions.{i}.wording.{j}"] = f"1 to {TEXT_MAX} characters"
    if not errors and not any(q.get("on") is not False for q in v) and seen == set(QUESTION_KEYS):
        errors["questions"] = "turn at least one question on"
    return errors


def error_detail(errors: dict[str, str]) -> dict[str, Any]:
    shown = "; ".join(f"{k}: {v}" for k, v in list(errors.items())[:3])
    return {"error": "invalid_tuning", "message": f"Welcome chat settings: {shown}", "fields": errors}


def limits_json() -> dict[str, Any]:
    return {**{k: list(v) for k, v in LIMITS.items()}, "variants_max": VARIANTS_MAX, "text_max": TEXT_MAX,
            "think_max": THINK_MAX_S, "kinds": list(wp.KINDS),
            "ladder_max": LADDER_MAX}
