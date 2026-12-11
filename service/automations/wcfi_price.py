from __future__ import annotations

import hashlib
import logging
import os
from collections import OrderedDict
from datetime import datetime
from typing import Any

from . import _jev, pic_rating, wcfi_bot, wcfi_offers, wcfi_rate
from ._router_jev import GateError
from .fan_state import fan_state

log = logging.getLogger(__name__)

MODEL = "jev-1.14.0"
TIMEOUT_S = 8.0
MAX_RETRIES = 1
THRESHOLD = 0.60
QID = "price_objection"
STATE_KEYS = ("fan_new_messages", "ppv", "her_last_line")
QUESTION = _jev.q(
    "She just sent him locked paid content; `ppv` says what and the price, and he has not paid. "
    "`fan_new_messages` is the first thing he wrote after seeing it. Is he reacting that the price is a lot or "
    "too high for him, or asking to pay less? Read slang and typos the way a chatter would ('lowwer' = lower, "
    "'sooo much' right after a price = so much money).",
    "He reacts to the price as high, says he can't or won't pay that much, or asks for cheaper, lower, less, "
    "a discount or a deal",
    "He is not talking about the price: he is flirting, asking something else, or talking about the content, "
    "her or himself")

_CACHE_MAX = 4096
_seen: OrderedDict[tuple, bool] = OrderedDict()


def enabled() -> bool:
    return os.environ.get("WCFI_PRICE_JEV", "1").strip().lower() not in ("0", "off", "false", "no")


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
    if (n == 1 and wcfi_bot._rated_ask_ready(f, c) and wcfi_rate.second_discount_open(f, settings)
            and _recent(st.get("discount_at"), now)
            and (disc := wcfi_rate.first_discount_of(close, st, settings)) is not None):
        return f"{_what(close)} at {disc[3]}% off, price {_dollars(disc[1])}, not bought"
    return None


def due(f, c, settings, *, keys: bool, now: datetime) -> str | None:
    if not (enabled() and keys and f is not None) or c.last_dir != "in" or getattr(c, "turn_photo", False):
        return None
    turn = wcfi_bot.his_turn(c)
    if not "".join(wcfi_bot.turn_texts(turn)).strip() or wcfi_bot.haggle_due(turn) or wcfi_bot.asks_if_bot(turn) \
            or wcfi_bot.price_vetoed(turn):
        return None
    return _ppv(f, c, settings, now)


def _her_last(c) -> str:
    end = getattr(c, "handoff_index", None)
    msgs = list(c.messages) if end is None else list(c.messages[:end + 1])
    return next((t or "" for d, t in reversed(msgs) if d == "out"), "")


def _client(key: str) -> Any:
    return _jev.client(key, MODEL, TIMEOUT_S, MAX_RETRIES)


async def _ask(st: dict[str, Any], account_id: str) -> float:
    from typesafe_sdk import Noul
    q = {QID: Noul(instructions=QUESTION["instructions"], criteria=QUESTION["criteria"])}
    try:
        res, _ = await _jev.ask_one(_client, account_id, st, q, MODEL, TIMEOUT_S, GateError)
        return float(res.nouls[QID].noul)
    except GateError:
        raise
    except Exception as e:
        raise GateError(f"{type(e).__name__}: {e}"[:300]) from e


async def probe(c, f, settings, *, account_id: str, keys: bool, now: datetime, paid: bool | None = None) -> bool:
    c.price_ask = False
    ppv = due(f, c, settings, keys=keys, now=now)
    if ppv is None:
        return False
    if paid is None:
        paid = await wcfi_rate._paid(account_id, wcfi_rate.state_of(f))
    if paid:
        return False
    text = "\n".join(wcfi_bot.turn_texts(wcfi_bot.his_turn(c))).strip()
    k = (str(account_id), int(c.fan_id), c.last_in_id, hashlib.sha1(f"{text}\n{ppv}".encode()).hexdigest())
    if k in _seen:
        c.price_ask = _seen[k]
        return c.price_ask
    try:
        p = await _ask({"fan_new_messages": text, "ppv": ppv, "her_last_line": _her_last(c)}, account_id)
        hit = p >= THRESHOLD
        log.info("wcfi price ask account=%s fan=%s p=%.2f hit=%s", account_id, c.fan_id, p, hit)
    except GateError as e:
        log.info("wcfi price ask: Jev unavailable, regex only account=%s fan=%s: %s", account_id, c.fan_id, e)
        hit = False
    _seen[k] = hit
    while len(_seen) > _CACHE_MAX:
        _seen.popitem(last=False)
    c.price_ask = hit
    return hit
