from __future__ import annotations

import logging
import random
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select

import send_ops
from db.engine import get_session
from db.models import Fan, Message

from . import _language, _reply_shape, _voice, pic_rating, wcfi_offers, wcfi_rate
from . import welcome_chatter_for_info as wc
from ._outbound import finalize_draft
from ._typos import apply_typo_throttle
from .fan_state import fan_state, put_fan_state

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _ClosingPPV, _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.sell")

SELL, CONTROL, OFF = wcfi_offers.SELL_ARMS
PAID = "paid"
MINOR = "minor"
PURPOSE = "welcome_chatter_for_info/sell"
LINES = (
    "made this thinking of u 🙈",
    "open it before i change my mind 😳",
    "u have no idea whats waiting in there 😈",
    "not everyone gets this from me tbh",
    "i wanna know what u think when u see it 😏",
    "trust me ur gonna love whats inside",
    "dont make me wait too long 🥺",
    "kept this one just for u 🤫",
    "ok i got a lil shy sending that",
    "tell me the second u open it 😘",
)


@dataclass(frozen=True)
class SellPlan:
    arm: str
    lines: tuple[str, ...] = ()


def arm_for(fan_id: int, pct: int) -> str:
    return SELL if random.Random(f"sell:{int(fan_id)}").random() * 100 < pct else CONTROL


def plan(t: _Turn, ppv: _ClosingPPV | None) -> SellPlan:
    s, fan_id = t.cfg.settings, int(t.c.fan_id)
    if ppv is None or not s.sell_on:
        return SellPlan(OFF)
    if arm_for(fan_id, s.sell_pct) != SELL:
        return SellPlan(CONTROL)
    n = min(random.Random(f"sell-n:{fan_id}").randint(s.sell_min, s.sell_max), len(LINES))
    return SellPlan(SELL, tuple(random.Random(f"sell-lines:{fan_id}").sample(LINES, n)))


def sends(t: _Turn, sp: SellPlan) -> bool:
    return sp.arm == SELL and not pic_rating.flagged(t.f)


async def stopped(t: _Turn, close_msg_id: int) -> str | None:
    aid, fan_id = str(t.cfg.account_id), int(t.c.fan_id)
    async with get_session() as s:
        paid = (await s.execute(select(Message.is_paid).where(
            Message.account_id == aid, Message.fan_id == fan_id, Message.message_id == int(close_msg_id)))).scalar()
        fan = await s.get(Fan, (aid, fan_id), populate_existing=True)
    if (pic_rating.flagged(fan) or pic_rating.said_minor(fan, await wcfi_rate.his_words(aid, fan_id))
            or pic_rating.minor_before_rating(await pic_rating.load_turn(aid, fan_id), due=True)):
        return MINOR
    return PAID if paid else None


async def shape(t: _Turn, lines: tuple[str, ...]) -> list[str]:
    cfg, fan_id = t.cfg, t.c.fan_id
    lang = _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    ctx = replace(wc._shape_ctx(t, lang, None), max_bubbles=1, echo_of=None, banned_mode="block", split="single")
    strip = cfg.strip_emoji_on or not cfg.settings.emojis_on
    parts: list[str] = []
    for line in lines:
        draft, leak = await finalize_draft(line, account_id=cfg.account_id, fan_id=fan_id, purpose=PURPOSE,
                                           strip_emoji=strip, v=_voice.in_lang(cfg.voice_blocks, lang))
        shaped = None if leak else _reply_shape.shape_parts(draft, ctx)
        if shaped is None or shaped.dropped_reason is not None:
            log.info("welcome sell line dropped account=%s fan=%s: %s", cfg.account_id, fan_id,
                     "outbound guard" if shaped is None else shaped.dropped_reason)
            continue
        parts.extend(shaped.parts)
    if parts and cfg.typo_on:
        protect = list(ctx.name_protect) + (list(wc.NONNATIVE_OUTPUTS) if cfg.nonnative_on else [])
        parts = await apply_typo_throttle(cfg.account_id, fan_id, parts, random.Random(f"{fan_id}:sell:{parts}"),
                                          protect=protect, max_bubbles=len(parts), lang=lang,
                                          state=wc._typo_state(cfg))
    return parts


async def _stamp(t: _Turn, patch: dict, *, first: bool = False) -> bool:
    async with get_session() as s:
        fan = await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id)), populate_existing=True)
        rec = fan_state(fan, wcfi_offers.STATE_KEY)
        if not rec or (first and rec.get("sell_started_at")):
            return False
        put_fan_state(fan, wcfi_offers.STATE_KEY, {**rec, **patch})
    return True


async def send(t: _Turn) -> None:
    if t.sell is None:
        return
    sp, close_msg_id = t.sell
    t.sell = None
    if not sends(t, sp):
        return
    if not await _stamp(t, {"sell_started_at": datetime.utcnow().isoformat(timespec="seconds")}, first=True):
        return
    landed: list[int] = []
    stop: str | None = None
    kind = t.out.kind

    async def halt() -> bool:
        nonlocal stop
        stop = await stopped(t, close_msg_id)
        return stop is not None

    async def landed_one() -> None:
        await _stamp(t, {"sell_sent": len(landed)})

    try:
        parts = await shape(t, sp.lines)
        if await wc._turn_send_bubbles(t, parts, landed, anchor=f"sell:{close_msg_id}", ledger=True, stop=halt,
                                       on_land=landed_one):
            stop = "no_id" if t.out.kind == "no_id" else "send_failed"
        t.out.kind = kind
    except BaseException as e:
        stop = e.kind if isinstance(e, wc._TurnLost) else send_ops.refusal_reason(e) or "error"
        if not isinstance(e, Exception) or isinstance(e, wc._TurnLost) or not send_ops.skip_fan(e, reason=stop):
            raise
    finally:
        await _stamp(t, {"sell_sent": len(landed), "sell_stop": stop})
        if landed:
            await wc._mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
