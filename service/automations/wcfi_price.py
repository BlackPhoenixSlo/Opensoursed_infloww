from __future__ import annotations

from datetime import datetime

from . import pic_rating, wcfi_bot, wcfi_offers, wcfi_rate
from .fan_state import fan_state


def _dollars(cents: int) -> str:
    return f"${cents // 100}" if cents % 100 == 0 else f"${cents / 100:.2f}"


def _what(close: dict) -> str:
    b = close.get("bundle") if isinstance(close.get("bundle"), dict) else {}
    photos, videos = int(b.get("photos") or 0), int(b.get("videos") or 0)
    kind = "videos" if videos and not photos else "photos" if photos and not videos else "photos and videos"
    return f"locked bundle of {kind}"


def _recent(at: str | None, now: datetime) -> bool:
    t = pic_rating.parse_iso(at)
    return t is not None and now - t <= wcfi_rate.TTL


def _ppv(f, c, settings, now: datetime) -> str | None:
    st, close = wcfi_rate.state_of(f), fan_state(f, wcfi_offers.STATE_KEY)
    price = int(close.get("price_cents") or 0)
    if not price:
        return None
    n = wcfi_rate.discounts(st)
    if (n == 0 and wcfi_rate.active(st) and _recent(st.get("close_at"), now)
            and not (st.get("rate_asked_at") or st.get("reask_at") or st.get("haggle_teased_at"))
            and not pic_rating.is_rated(f) and wcfi_rate.close_discount(close, settings) is not None):
        return f"{_what(close)}, price {_dollars(price)}, not bought"
    if (n == 0 and wcfi_rate.active(st) and _recent(st.get("close_at"), now) and st.get("rate_asked_at")
            and st.get("ask_trigger") not in ("haggle", "content") and settings.haggle_nudge_on
            and wcfi_rate.nudge_left(st, settings) and not pic_rating.is_rated(f) and wcfi_rate.first_discount_of(close, st, settings) is not None):
        return f"{_what(close)}, price {_dollars(price)}, not bought"
    if (n == 1 and wcfi_bot._rated_ask_ready(f, c, now) and wcfi_rate.second_discount_open(f, settings)
            and _recent(st.get("discount_at"), now)
            and (disc := wcfi_rate.first_discount_of(close, st, settings)) is not None):
        return f"{_what(close)} at {disc[3]}% off, price {_dollars(disc[1])}, not bought"
    return None


def _her_last(c) -> str:
    end = getattr(c, "handoff_index", None)
    msgs = list(c.messages) if end is None else list(c.messages[:end + 1])
    return next((t or "" for d, t in reversed(msgs) if d == "out"), "")
