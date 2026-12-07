from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import _welcome_pace as wp

STYLE_VARIANTS = (
    "one short line, one emoji that fits.",
    "one short line, NO emoji this time.",
    ("TWO tiny texts on separate lines — a 2-4 word reaction, then your "
     "line/question. 0-1 emoji."),
    "one lazy lowercase line, no ending punctuation.",
    "one short line, emoji NOT 😏 (😈 🙈 😅 🥵) or none.",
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

LIMITS: dict[str, tuple[float, float]] = {
    "max_turns": (1, 60), "reply_temperature": (0.0, 1.5), "reply_max_chars": (100, 1000),
    "history_tail": (1, 40), "read_wpm": (60, 1000),
}
VARIANTS_MAX = 8
TEXT_MAX = 300
THINK_MAX_S = 60.0
_INTS = ("max_turns", "reply_max_chars", "history_tail", "read_wpm")
_LISTS = ("style_variants", "breather_variants")
KEYS = ("max_turns", "questions", *_LISTS, "reply_temperature", "reply_max_chars", "history_tail",
        "pace_on", "read_wpm", "think_s")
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
            if items:
                kw[k] = tuple(items)
        qs = _questions(raw.get("questions"))
        if qs is not None and any(q.on for q in qs):
            kw["questions"] = qs
        if isinstance(raw.get("pace_on"), bool):
            kw["pace_on"] = raw["pace_on"]
        think = raw.get("think_s")
        if isinstance(think, dict):
            kw["think_s"] = tuple(_think_pair(think.get(k), d) for k, d in zip(wp.KINDS, DEFAULT_THINK))
        return cls(**kw)

    def to_json(self) -> dict[str, Any]:
        return {"max_turns": self.max_turns,
                "questions": [{"key": q.key, "on": q.on, "wording": list(q.wording)} for q in self.questions],
                "style_variants": list(self.style_variants), "breather_variants": list(self.breather_variants),
                "reply_temperature": self.reply_temperature, "reply_max_chars": self.reply_max_chars,
                "history_tail": self.history_tail, "pace_on": self.pace_on, "read_wpm": self.read_wpm,
                "think_s": {k: list(v) for k, v in self.think.items()}}


DEFAULTS = Settings()


def _number(v: Any, *, integer: bool) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return False
    return not integer or float(v).is_integer()


def _pair_ok(v: Any) -> bool:
    return (isinstance(v, list) and len(v) == 2 and all(_number(x, integer=False) for x in v)
            and 0 <= v[0] <= v[1] <= THINK_MAX_S)


def _think_pair(v: Any, default: tuple[float, float]) -> tuple[float, float]:
    if not isinstance(v, list) or len(v) != 2 or not all(_number(x, integer=False) for x in v):
        return default
    lo, hi = (min(max(float(x), 0.0), THINK_MAX_S) for x in v)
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
        if not isinstance(item, dict) or item.get("key") not in QUESTION_WORDING or item["key"] in seen:
            continue
        key = item["key"]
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
        if k not in KEYS:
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
        if not isinstance(v, list) or not 1 <= len(v) <= VARIANTS_MAX:
            errors[k] = f"needs 1 to {VARIANTS_MAX} lines"
            continue
        for i, s in enumerate(v):
            if not _text_ok(s):
                errors[f"{k}.{i}"] = f"1 to {TEXT_MAX} characters"
    if "questions" in tuning:
        errors.update(_question_errors(tuning["questions"]))
    if "pace_on" in tuning and not isinstance(tuning["pace_on"], bool):
        errors["pace_on"] = "must be true or false"
    if "think_s" in tuning:
        errors.update(_think_errors(tuning["think_s"]))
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
        if key not in QUESTION_WORDING:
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
            "think_max": THINK_MAX_S, "kinds": list(wp.KINDS)}
