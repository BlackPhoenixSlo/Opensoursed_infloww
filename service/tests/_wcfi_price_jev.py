from __future__ import annotations

import re

from automations import wcfi_signals

_PRICE_ASK = re.compile(r"cheaper|discount|lower|for \d|\$\s?\d|\d\s?\$|\d+ bucks", re.I)


def says_price(text: str) -> bool:
    return any(_PRICE_ASK.search(t) and "thank" not in t.lower() for t in text.splitlines())


async def price_jev(st, account_id) -> dict:
    p = .9 if says_price(st["fan_new_messages"]) else .0
    probs = {wcfi_signals.UNDER18: {"true": 0.0, "false": 1.0}}
    if "ppv" in st:
        probs[wcfi_signals.PRICE] = {**dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0),
                                     "wants_lower": p, "other": round(1 - p, 4)}
    return probs
