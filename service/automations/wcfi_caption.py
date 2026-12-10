from __future__ import annotations

import random
import re
from typing import Any

from . import _voice, wcfi_bundle
from ._outbound import finalize_draft
from ._outbound_guard import apply_word_restriction, scan_offplatform
from ._textutil import nonempty
from ._wordfilter import filter_banned

PURPOSE = "welcome_chatter_for_info/personal_caption"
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


async def personal(f: Any, *, account_id: str, fan_id: int, banned_words: list[str],
                   v: _voice.VoiceBlocks) -> str | None:
    head = facts_head(f, fan_id)
    if head is None or wcfi_bundle.prices(head) or any(apply_word_restriction(head, spanish=es) != head
                                                       for es in (False, True)):
        return None
    draft, leak = await finalize_draft(head, account_id=account_id, fan_id=fan_id, purpose=PURPOSE, v=v)
    if leak or draft != head:
        return None
    _, hits = filter_banned([head], banned_words, "block")
    return None if hits else head
