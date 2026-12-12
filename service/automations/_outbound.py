from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass

import platforms
from db.models import Fan

from . import _text_jev, _voice
from ._common import guard_offplatform, strip_emojis
from ._markers import strip_asides, strip_narration
from ._persona import verify_self_consistency

log = logging.getLogger("of-relay.automation.outbound")

OFFPLATFORM_BAR = 0.96
OFFPLATFORM_MEANING = "offplatform_meaning"
OFFPLATFORM_MEANING_Q = {"kind": "noul", "instructions": (
    "`her_draft` is a message a creator is about to send a fan on the paid subscription platform where they are "
    "chatting; it may be in English or Portuguese. Does it try to move him or the chat off this platform, or to "
    "meet him in person?"), "criteria": {
    "true": "It gives or asks for a phone number, email, home address, username, handle or account on another app "
            "or site; tells him to find, follow, add, text, pay or talk to her somewhere else (another app, site, "
            "page or group); or suggests or plans actually meeting face to face (a visit, a date, his city, a "
            "place or a time to see each other)",
    "false": "It keeps everything on this platform: flirting, sexting, sexy fantasies of being together that she "
             "only describes, selling, teasing or asking tips for her content here, asking him to message, reply "
             "or come back here, saying she never meets fans or shares contacts, or everyday words like snap, "
             "call, number, meet, phone, text, date or app used in an innocent sense"}}


@dataclass(frozen=True)
class ConsistencyCtx:
    fan: Fan
    persona: str
    model: str
    asked_about_her: bool


async def finalize_draft(
    text: str,
    *,
    account_id: str,
    fan_id: int,
    purpose: str,
    consistency: ConsistencyCtx | None = None,
    strip_emoji: bool = False,
    v: "_voice.VoiceBlocks" = _voice.HER,
    offplatform_jev: bool = True,
    jev_by: float | None = None,
) -> tuple[str, list[str]]:
    # Order is load-bearing: guard before any rewrite so word-restriction cannot hide a leak; re-guard a rewrite (model output); strip emojis last.
    text, leak = await _guard(text, account_id=account_id, fan_id=fan_id, purpose=purpose,
                              v=v, jev=offplatform_jev, jev_by=jev_by)
    if consistency is not None:
        fixed = await verify_self_consistency(
            account_id, fan_id, consistency.fan, text, consistency.persona,
            consistency.model, purpose, asked_about_her=consistency.asked_about_her)
        if fixed != text:
            fixed, refix = await _guard(fixed, account_id=account_id, fan_id=fan_id,
                                        purpose=f"{purpose}/consistency-fix",
                                        v=v, jev=offplatform_jev, jev_by=jev_by)
            # Merged so a caller acting on leak (dropping a paid attach) hears of a leak from either pass.
            leak = list(dict.fromkeys([*leak, *refix]))
        text = fixed
    if strip_emoji:
        text = strip_emojis(text, breaks=True)
    return text, leak


async def _guard(text: str, *, account_id: str, fan_id: int, purpose: str,
                 v: "_voice.VoiceBlocks" = _voice.HER, jev: bool = True,
                 jev_by: float | None = None) -> tuple[str, list[str]]:
    text = strip_asides(strip_narration(text))
    rng = random.Random(f"{fan_id}:{text}")
    text, leak = guard_offplatform(text, rng, v, rivals=platforms.for_account(account_id).offplatform_rivals)
    if not leak and jev and text.strip() and await _offplatform(account_id, text, jev_by):
        text, leak = rng.choice(v.off_deflections), ["offplatform_jev"]
    if leak:
        log.info("%s off-platform leak guarded account=%s fan=%s reasons=%s",
                 purpose, account_id, fan_id, leak)
    return text, leak


async def _offplatform(account_id: str, text: str, by: float | None) -> bool | None:
    return await _text_jev.noul_at(account_id, OFFPLATFORM_MEANING, OFFPLATFORM_MEANING_Q, OFFPLATFORM_BAR,
                                   "her_draft", text, None if by is None else by - time.monotonic())
