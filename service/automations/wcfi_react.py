from __future__ import annotations

import logging

from . import _language, wcfi_bot, wcfi_decide, wcfi_offers, wcfi_price, wcfi_rate
from .fan_state import fan_state
from llm_client import LLMCapExceeded, LLMKeyError

log = logging.getLogger(__name__)

REACT = ("THIS MESSAGE: right after your reply you send him this, word for word: \"{next}\". write ONE short line "
         "that reacts to exactly what he just said and leads into that line. never contradict it or say the "
         "opposite of it. don't promise anything, don't ask for a pic yourself — the next line does.")
CONTEXT = "CONTEXT (to understand him only — never name a price or a % yourself): {line}."
CONTEXT_EXAMPLE = CONTEXT.format(line="you sent him a locked bundle of photos and videos for $95, then the same at 60% "
                                      "off for $38. he has not bought it")
STATE_KEY = "wcfi_react"


def context(f, settings, *, paid: bool) -> str | None:
    if f is None:
        return None
    st, close = wcfi_rate.state_of(f), fan_state(f, wcfi_offers.STATE_KEY)
    price = int(close.get("price_cents") or 0)
    if not price or not (st.get("close_at") or f.gather_close_at):
        return None
    line = f"you sent him a {wcfi_price._what(close)} for {wcfi_price._dollars(price)}"
    n = wcfi_rate.discounts(st)
    if n:
        c1 = int(st.get(f"{wcfi_rate._slot(1)}_cents") or 0)
        if 0 < c1 < price:
            disc1 = (c1, round((price - c1) * 100 / price))
        elif (d1 := wcfi_rate.first_discount_of(close, st, settings)) is not None:
            disc1 = (d1[1], d1[3])
        else:
            disc1 = None
        if disc1 is not None:
            line += f", then the same at {disc1[1]}% off for {wcfi_price._dollars(disc1[0])}"
            if n > 1:
                c2 = int(st.get(f"{wcfi_rate._slot(2)}_cents") or 0)
                if 0 < c2 < disc1[0]:
                    line += (f", then a 2nd discount at {round((disc1[0] - c2) * 100 / disc1[0])}% off "
                             f"for {wcfi_price._dollars(c2)}")
                elif (d2 := wcfi_rate.second_discount_of(close, st, settings)) is not None:
                    line += f", then a 2nd discount at {d2[3]}% off for {wcfi_price._dollars(d2[1])}"
    line += ". he bought it" if paid else ". he has not bought it"
    return CONTEXT.format(line=line)


def reopen(c, fan) -> None:
    if (fan is not None and c.last_dir == "out" and c.last_idx > 0 and c.last_id is not None
            and fan_state(fan, STATE_KEY).get("msg") == str(c.last_id)):
        c.last_dir, c.last_body, c.reacted = "in", c.last_in_body, True
        c.handoff_index = c.last_idx - 1


def due(t, *, capped: bool) -> bool:
    c = t.c
    return (t.cfg.settings.react_first_on and not capped and c.last_dir == "in" and not c.reacted
            and bool("".join(wcfi_bot.turn_texts(wcfi_bot.his_turn(c))).strip()))


async def write(t, scripted: list[str], *, capped: bool, purpose: str | None = None,
                typo_state: dict | None = None) -> str | None:
    from . import welcome_chatter_for_info as wc
    if not scripted or not due(t, capped=capped):
        return None
    kind, errors, banned = t.out.kind, t.out.errors, t.out.skipped_banned
    nxt = " / ".join(wc._strip_html(p) for p in scripted)
    lang = _language.resolve_language(t.cfg.account_lang, getattr(t.f, "language", None))
    purpose = purpose or wc._PURPOSE
    try:
        gen = await wc._turn_generate(t, wcfi_decide.asked_topics(t.f), None, lang, "skip", purpose=purpose,
                                      turn_instruction=REACT.replace("{next}", nxt))
        if gen is None:
            return None
        raw, _ = await wc._turn_tag_and_finalize(t, gen[0], "skip", lang, purpose=purpose)
        parts = await wc._turn_shape(t, raw, lang, None, typo_state=typo_state)
    except (LLMCapExceeded, LLMKeyError):
        parts = None
    finally:
        t.out.kind, t.out.errors, t.out.skipped_banned = kind, errors, banned
    line = parts[0] if parts else None
    if line is None:
        log.info("wcfi react-first: no reaction, scripted line alone account=%s fan=%s",
                 t.cfg.account_id, t.c.fan_id)
        return None
    return line


async def first(t, scripted: list[str], anchor: str, *, still=None) -> bool:
    from . import welcome_chatter_for_info as wc
    line = await write(t, scripted, capped=t.cfg.llm_capped)
    if line is None:
        return True
    sent_ok, last, ids = t.sent_ok, t.last_sent, set(t.sent_ids)
    try:
        failed = await wc._turn_send_bubbles(t, [line], [], anchor=f"{anchor}:react", ledger=True, still=still,
                                             bump=False)
    finally:
        t.sent_ok, t.last_sent = sent_ok, last
    if new := t.sent_ids - ids:
        await wcfi_rate.save(t, {"msg": str(next(iter(new)))}, STATE_KEY)
    return not failed
