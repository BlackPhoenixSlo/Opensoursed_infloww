from __future__ import annotations

import bisect
import re
from itertools import accumulate
from typing import TYPE_CHECKING

from ._textutil import is_substantive_msg
from .fan_state import fan_state, put_fan_state, set_fan_state
from . import wcfi_bot
from .wcfi_decide import Due

if TYPE_CHECKING:
    from .wcfi_settings import Settings

STATE_KEY = "_welcome_early"

_MEDIA = r"(?:pics?|pictures?|photos?|nudes?|vids?|videos?|selfies?)"
_BODY = r"(?:tits|titties|boobs|ass|pussy|body|feet|nipples?)"
_TAIL = r"(?=(?:\s+(?:so\s+bad|rn|sm|now|pls|plz|please|babe|baby)\b)*\s*,?\s*(?:$|[^\w\s,']))"
_ASK = re.compile(
    rf"\bsend\s+(?:me\s+)?(?:(?:a|an|some|ur|your|another|more)\s+)?(?:\w+\s+)?{_MEDIA}\b"
    rf"|\b{_MEDIA}\s+(?:pls|plz|please)\b"
    rf"|\bsend\s+me\s+more{_TAIL}"
    r"|\b(?:show\s+me|(?:can|could|may)\s+i\s+see|let\s+me\s+see)"
    rf"(?:\s+(?:(?:a|an|some|ur|your|those|that|the|more|another|it|them)\s+)?(?:\w+\s+)?(?:{_MEDIA}|{_BODY})\b"
    rf"|(?:\s+(?:it|them|that|more)\b)*{_TAIL})"
    rf"|\bi\s+(?:really\s+|rly\s+|so\s+)?(?:want|need)\s+(?:it|that|them)(?:\s+{_BODY})?{_TAIL}", re.I | re.M)
_NEG = re.compile(r"\b(?:(?:do|does|did|would|will|could|should)\s+not|(?:do|does|did|would|could|should)n'?t"
                  r"|dont|won'?t|never|no\s+need\s+to|stop)\b", re.I)
_CLAUSE = re.compile(r"[.!?;,\n]")

TEASE = ("THIS MESSAGE: he's asking for a pic or video. don't send or promise anything specific, don't name a "
         "price, never say anything is free — tease him: react to exactly what he said and hint something is "
         "coming soon (e.g. \"mm patience, im making u something 😏\"). no question this time.")


def ask_at(messages, fan_msg_n: int) -> int | None:
    turn = [t.replace("’", "'") for t in wcfi_bot.turn_texts(messages)]
    text = "\n".join(turn)
    for m in _ASK.finditer(text):
        if _NEG.search(_CLAUSE.split(text[:m.start()])[-1]):
            continue
        idx = bisect.bisect_right(list(accumulate(len(t) + 1 for t in turn)), m.start())
        return fan_msg_n - sum(1 for t in turn[idx + 1:] if is_substantive_msg(t))
    return None


def asks_content(messages) -> bool:
    return ask_at(messages, 0) is not None


def state_of(f) -> dict:
    return fan_state(f, STATE_KEY)


def window_start(cutoff: int, settings: Settings) -> int:
    return max(1, cutoff - settings.early_close_lead)


def due(fan_msg_n: int, cutoff: int, settings: Settings, state: dict, asked: bool, *, closing: bool) -> Due:
    if not settings.early_close or not closing:
        return None
    if state.get("asked_n"):
        done = int(state.get("teased_n") or 0) >= settings.early_tease_turns
        return "close" if done or fan_msg_n >= cutoff else "tease"
    if not asked or not window_start(cutoff, settings) <= fan_msg_n < cutoff:
        return None
    return "close" if settings.early_tease_turns == 0 else "tease"


def mark(t) -> dict:
    st = state_of(t.f)
    m = {"asked_n": int(st.get("asked_n") or t.c.tease_n), "teased_at": t.now.isoformat(),
         "teased_n": int(st.get("teased_n") or 0) + 1}
    put_fan_state(t.f, STATE_KEY, m)
    return m


async def stamp(t) -> None:
    await set_fan_state(t.cfg.account_id, t.c.fan_id, STATE_KEY, mark(t))
