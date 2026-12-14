from __future__ import annotations

import logging
import random
import re
from typing import Any

import run_slot
from . import _language, _voice, wcfi_bundle
from ._model_wait import freed_chat
from ._outbound import finalize_draft
from ._outbound_guard import apply_word_restriction, scan_offplatform
from ._textutil import nonempty
from ._turn_thread import turn_thread
from ._wordfilter import filter_banned
from .rhythm import INLINE_MAX_S

log = logging.getLogger(__name__)

PURPOSE = "welcome_chatter_for_info/personal_caption"
CHAT_PURPOSE = "welcome_chatter_for_info/chat_caption"
CHAT_TAIL, CHAT_TEMPERATURE = 12, 0.7
CHAT_RULES = (
    "You write the caption of a paid chat set a creator is about to send one fan: first person, lowercase, "
    "texting like a real {noun}, not an AI. Write ONE short line (at most {chars} characters) that picks up "
    "something he actually said in the chat below: open on his own words or answer them, then tie the set to it. "
    "Never a line that would fit any fan, like \"made this just for u\". Never write she or her about yourself.\n"
    "You are the {noun}, he is the guy: what he called you (sweet lady, cute girl, queen) stays about you; never "
    "call him lady, girl, queen or anything he called you.\n"
    "Never name a price or any number. Never say anything is free, discounted or refundable, and never "
    "promise anything. Never mention another app, a meetup or a call. At most one emoji.{emoji}\n"
    "Reply with the line only.")
CHAT_HEAD = "THE CHAT SO FAR (oldest first, his newest message last)"
NAME_PLACE = (
    "{name} from {place} gets something special 🙈",
    "made this just for {name} from {place} 😘",
    "{name} from {place}, this one is all urs 🙈",
)
NAME_JOB = (
    "{name} the {job} gets something special 🙈",
    "made this just for my fav {job} {name} 😘",
)
PLACE_JOB = (
    "my fav {job} from {place} gets something special 🙈",
    "made this for the cutest {job} in {place} 😘",
)
NAME = (
    "{name} gets something special 🙈",
    "made this just for u {name} 😘",
    "{name} this one is only for u 🙈",
)
PLACE = (
    "my fav guy from {place} gets something special 🙈",
    "made this for the cutest guy in {place} 😘",
)
FACT_CHARS, FACT_WORDS, HEAD_CHARS = 24, 3, 90
_FACT = re.compile(r"[^\W\d_]+(?:[ '-][^\W\d_]+)*")
_SEP = re.compile(r"[ '-]")
_LETTER = re.compile(r"[^\W\d_]")
_PROMISE = re.compile(r"\b(refunds?|guarantee[ds]?|free|money|discounts?|deals?|promos?)\b")


def _fact(v: Any) -> str | None:
    s = str(v).strip().lower() if nonempty(v) else ""
    return s or None


def _clean(v: str) -> bool:
    return (len(v) <= FACT_CHARS and len(v.split()) <= FACT_WORDS and bool(_FACT.fullmatch(v))
            and not _PROMISE.search(v) and not scan_offplatform(_SEP.sub("", v), rivals=True))


def facts_head(f: Any, fan_id: int) -> str | None:
    name = _fact(f.real_name) if f.is_name_real is not False else None
    place = _fact(f.home_city) or _fact(f.home_country)
    job = _fact(f.occupation)
    if name and place:
        pool, used = NAME_PLACE, {"name": name, "place": place}
    elif name or place:
        if job:
            pool, used = (NAME_JOB, {"name": name, "job": job}) if name else (PLACE_JOB, {"place": place, "job": job})
        else:
            pool, used = (NAME, {"name": name}) if name else (PLACE, {"place": place})
    else:
        return None
    if not all(_clean(v) for v in used.values()):
        return None
    return random.Random(f"caption:{int(fan_id)}").choice(pool).format(**used)


_HIM_AS_HER = re.compile(r"\b(?:lady|ladies|queen|princess|goddess|girlie)\b", re.I)


def _unsafe(line: str) -> bool:
    return (not _LETTER.search(line) or wcfi_bundle.prices(line) or wcfi_bundle.third_person(line)
            or bool(_PROMISE.search(line.lower())) or bool(_HIM_AS_HER.search(line))
            or any(apply_word_restriction(line, spanish=es) != line for es in (False, True)))


def _unbanned(line: str, banned_words: list[str]) -> str | None:
    _, hits = filter_banned([line], banned_words, "block")
    return None if hits else line


async def personal(f: Any, *, account_id: str, fan_id: int, banned_words: list[str],
                   v: _voice.VoiceBlocks) -> str | None:
    head = facts_head(f, fan_id)
    if head is None or _unsafe(head):
        return None
    draft, leak = await finalize_draft(head, account_id=account_id, fan_id=fan_id, purpose=PURPOSE, v=v)
    if leak or draft != head:
        return None
    return _unbanned(head, banned_words)


def chat_messages(messages: list[tuple[str, str]], v: _voice.VoiceBlocks, lang: str) -> list[dict[str, str]] | None:
    tail = messages[-CHAT_TAIL:]
    if not any(d == "in" and b for d, b in tail):
        return None
    system = (CHAT_RULES.format(noun=v.texter_noun, chars=HEAD_CHARS, emoji=v.emoji_vocab)
              + _language.output_language_directive(lang))
    return [{"role": "system", "content": system},
            {"role": "user", "content": f"{CHAT_HEAD}\n{turn_thread(tail)}"}]


async def from_chat(messages: list[tuple[str, str]], *, account_id: str, fan_id: int, model: str,
                    banned_words: list[str], v: _voice.VoiceBlocks, lang: str = "en") -> str | None:
    msgs = chat_messages(messages, v, lang)
    if msgs is None:
        return None
    try:
        res = await freed_chat(budget_s=INLINE_MAX_S, model=model, messages=msgs, purpose=CHAT_PURPOSE,
                               account_id=account_id, fan_id=fan_id, temperature=CHAT_TEMPERATURE)
    except run_slot.SlotLost:
        raise
    except Exception as e:  # noqa: BLE001 — any writer failure falls back to the default caption
        log.info("welcome chat caption failed account=%s fan=%s: %s", account_id, fan_id, e)
        return None
    raw = ((getattr(res, "content", "") or "").strip().splitlines() or [""])[0].strip().strip("\"'").strip()
    if not raw or len(raw) > HEAD_CHARS:
        return None
    line, leak = await finalize_draft(raw, account_id=account_id, fan_id=fan_id, purpose=CHAT_PURPOSE, v=v)
    line = line.strip()
    if leak or _unsafe(line):
        return None
    return _unbanned(line, banned_words)
