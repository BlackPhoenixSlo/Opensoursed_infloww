from __future__ import annotations

from typing import TYPE_CHECKING

from .fan_state import fan_state, put_fan_state, set_fan_state
from .wcfi_decide import Due

if TYPE_CHECKING:
    from .wcfi_settings import Settings

STATE_KEY = "_welcome_early"

TEASE = ("THIS MESSAGE: he's asking for a pic or video. don't send or promise anything specific, don't name a "
         "price, never say anything is free — tease him: react to exactly what he said and hint something is "
         "coming soon (e.g. \"mm patience, im making u something 😏\"). no question this time.")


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
