from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import Any, Mapping

from .rhythm import INLINE_MAX_S

KINDS = ("simple", "standard", "complex", "sensitive")
THINK_S: dict[str, tuple[float, float]] = {
    "simple": (0.2, 1.0), "standard": (1.0, 3.0), "complex": (3.0, 10.0), "sensitive": (10.0, 30.0)}
FALLBACK_KIND = "standard"
READ_WPM = 200
READ_MAX_S = 30.0
CEIL_S = INLINE_MAX_S - 15.0


@dataclass(frozen=True)
class Plan:
    kind: str
    read_s: float
    think_s: float
    spent_s: float
    hold_s: float
    typing_s: tuple[float, ...]

    @property
    def target_s(self) -> float:
        return self.read_s + self.think_s

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "read_s": _r(self.read_s), "think_s": _r(self.think_s),
                "target_s": _r(self.target_s), "spent_s": _r(self.spent_s), "hold_s": _r(self.hold_s),
                "typing_s": [_r(v) for v in self.typing_s]}


def _r(v: float) -> float:
    return round(float(v), 2)


def read_seconds(text: str, wpm: float) -> float:
    if not wpm or wpm <= 0:
        return 0.0
    return min(len((text or "").split()) / float(wpm) * 60.0, READ_MAX_S)


def think_seconds(kind: str, think: Mapping[str, tuple[float, float]], rng: Random) -> float:
    lo, hi = think.get(kind) or think.get(FALLBACK_KIND) or THINK_S[FALLBACK_KIND]
    return rng.uniform(lo, hi) if hi > lo else float(lo)


def plan(fan_text: str, kind: str | None, typing_s: list[float], spent_s: float, *, wpm: float,
         think: Mapping[str, tuple[float, float]], rng: Random, ceil_s: float = CEIL_S) -> Plan:
    k = kind if kind in KINDS else FALLBACK_KIND
    read = read_seconds(fan_text, wpm)
    th = think_seconds(k, think, rng)
    spent = max(0.0, float(spent_s or 0.0))
    first = typing_s[0] if typing_s else 0.0
    hold = min(max(0.0, read + th - spent), max(0.0, ceil_s - first))
    return Plan(k, read, th, spent, hold, tuple(float(v) for v in typing_s))
