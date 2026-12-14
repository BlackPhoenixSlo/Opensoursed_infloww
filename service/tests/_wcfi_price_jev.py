from __future__ import annotations

import re

from automations import _text_jev, wcfi_bot, wcfi_signals

_PRICE_ASK = re.compile(r"cheaper|discount|lower|for \d|\$\s?\d|\d\s?\$|\d+ bucks", re.I)
_ENT = (r"(?:(?:ro|chat ?)?bots?|ai|a\.i\.?|chat ?gpt|gpt|automated|artificial|fake|human|"
        r"real(?: (?:person|girl|woman|human))?|(?:an? )?actual (?:person|girl|human))")
_BOT = re.compile(rf"\b(?:(?:are|r)\s+)?(?:you|u|ya|ur|youre|you'?re|this|talking to)(?:\s+(?:a|an|even|really|actually))*"
                  rf"\s+{_ENT}(?=\s*(?:$|[?!.,)]|or\b|lol\b))|^\s*(?:an?\s+)?(?:bots?|ai|chat ?gpt)\s*\?+\s*$", re.I | re.M)
_CONTENT = re.compile(r"(?<!don't )(?<!dont )\bsend\s+(?:me\s+)?(?:(?:a|some|ur|your|more)\s+)?(?:\w+\s+)?"
                      r"(?:pics?|nudes?|vids?|videos?|photos?)\b|\b(?:show\s+me|can\s+i\s+see|let\s+me\s+see)\b|"
                      r"(?<!don't )(?<!dont )\bsend\s+me\s+more(?:\s+pls)?\s*$|\bi\s+(?:really\s+)?want\s+it\b(?!\s+to)",
                      re.I | re.M)
_STOP = re.compile(r"\bstop (?:messaging|texting)\b|\bleave me alone\b", re.I)
_FORBIDS = re.compile(r"never (?:admit|reveal|say)|don'?t ever say|not a chatbot|never something you admit|"
                      r"break character|deny being|insist you'?re a real", re.I)


def says_price(text: str) -> bool:
    return any(_PRICE_ASK.search(t) and "thank" not in t.lower() for t in text.splitlines())


def talk(st, qs=()) -> dict:
    said = st["fan_new_messages"].replace("\u2019", "'")
    rx = {wcfi_signals.BOT: _BOT, wcfi_signals.CONTENT: _CONTENT, wcfi_signals.STOP: _STOP}
    return {q: {"true": p, "false": round(1 - p, 4)} for q in qs if q in rx
            for p in [.9 if rx[q].search(said) else .0]}


def heard(messages, price: bool = False) -> wcfi_signals.Signal:
    said = talk({"fan_new_messages": "\n".join(wcfi_bot.turn_texts(messages))}, wcfi_signals.TALK)
    return wcfi_signals.Signal(price, said, None, said[wcfi_signals.BOT]["true"] > .5,
                               said[wcfi_signals.CONTENT]["true"] > .5)


async def price_jev(st, account_id, qs=()) -> dict:
    p = .9 if says_price(st["fan_new_messages"]) else .0
    probs = {wcfi_signals.UNDER18: {"true": 0.0, "false": 1.0}, **talk(st, qs)}
    if "ppv" in st:
        probs[wcfi_signals.PRICE] = {**dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0),
                                     "wants_lower": p, "other": round(1 - p, 4)}
    return probs


_real_ask = _text_jev._ask


async def has_key(_account_id) -> bool:
    return True


async def forbids_jev(account_id, k, qid, q, field, text) -> None:
    if qid != wcfi_bot.FORBIDS_AI:
        return await _real_ask(account_id, k, qid, q, field, text)
    _text_jev._cache[k] = .9 if _FORBIDS.search(text) else .0
