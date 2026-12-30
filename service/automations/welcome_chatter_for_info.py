from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import automation_executor as ax
import dm_rate
import job_queue
from fan_reply_control import reply_stop
import permission_cache
import read_cache
import read_flip
import run_decide
import run_slot
import send_ops
import llm_client
import platforms
from . import _chat_book
from . import _daylog
from . import _language
from . import _voice
from . import _openers
from attribution import write_outbound_attribution
from automation_registry import register
from side_effect_gate import burst_refusal, burst_run_reason
from db.engine import get_session
from db.models import (
    AccountAiConfig, AutomationRule, Blacklist, Fan, FanProfile, FunnelState,
    MassRun, Message, ScheduledJob, SkipList, VaultSend,
)
from llm_client import LLMCapExceeded
from of_pacing import SendDispatchExpired
from ._prompt_rules import (
    BIO_CONSISTENCY_GUARDRAIL,
    NO_NARRATION_RULE, ONPLATFORM_GUARDRAIL,
    STYLE_3LINE, STYLE_BRIEF, STYLE_MAX_BUBBLES, account_guardrail,
)
from ._textutil import has_emoji, is_substantive_msg, nonempty
from ._style_flags import (
    load_consistency_flags, load_factground_flag, load_nonnative_flags,
    load_painful_texting_flag, load_spacing_flags, load_strip_emojis, load_style_flags,
    load_fan_address, load_typo_flags, load_voice_blocks,
)
from ._nonnative import NONNATIVE_OUTPUTS, NONNATIVE_REGISTER
from ._inbound import (
    TurnHandoff,
    MSG_CLIP, TURN_NEUTRAL_KINDS, _REACTION_TAG, inbound_is_words,
)
from ._fan_notes import (
    ai_note, facts_from_fan, mark_note_unpushed, note_template, push_nick_and_notes,
)
from .names import build_structured_nickname, durable_fan_name, resolve_fan_name
from ._knobs import coerce_ids, test_mode
from ._intent import content_payer_fans
from ._typing_hold import (
    hold_with_typing, load_typing_indicator, load_typing_wpm, typing_delay_seconds,
)
from ._typos import apply_typo_throttle
from ._send_failure import quarantine_if_undeliverable, skip_unreachable_fan
from ._model_pick import resolve_model
from ._skiplist import HARD_SKIP_REASONS, load_promo_spam_ids, should_skip_muted_creator
from ._bubbles import _TRAIL_EMOJI_RE, _history_text, _strip_html
from ._turn_thread import turn_thread
from . import wcfi_decide
from . import wcfi_bundle
from . import wcfi_offers
from .fan_state import fan_state, locked_fan, put_fan_state, set_fan_state
from .wcfi_settings import DEFAULTS, Settings
from . import wcfi_settings
from . import pic_rating, wcfi_rate
from . import wcfi_bot, wcfi_personal_ask
from . import wcfi_signals
from . import wcfi_react
from . import wcfi_unsend
from . import wcfi_early
from . import wcfi_style
from . import wcfi_sell
from . import wcfi_caption
from . import _reply_shape
from . import _welcome_pace
from . import _turn_watch
from ._wordfilter import (
    banned_hit_summary, load_banned_words,
)
from ._clock import clock_block, clock_line, load_clock_tz
from ._persona import (
    SELF_FACT_BAR, claims_to_scalars, compose_persona, fan_claims_block,
    merge_persona_claims, parse_persona_claims, persona_register_age,
)
from ._outbound import ConsistencyCtx, finalize_draft
from ._model_wait import freed_chat
from .rhythm import INLINE_MAX_S
from . import cat_stickers
from . import gen_info
import smart_message_extras as extras

# Pause long enough for scrape_chats to record the real send first.
_NOID_PAUSE = timedelta(hours=1)

if TYPE_CHECKING:
    from ._info_jev import Info

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info")

_PURPOSE = "welcome_chatter_for_info"
_MAX_FAN_MESSAGES = 10
# Counts OUR confirmed replies (turn_counter), so a fan who chats forever without revealing bio facts still graduates.
_MAX_TURNS = wcfi_settings.MAX_TURNS
_INFO_COMPLETE_RATIO = 0.75
_DEFAULT_LIMIT = 200
_DEFAULT_MAX_REPLIES = 25
_FAN_SELECT_CHUNK = 500
_REPLY_TEMPERATURE = wcfi_settings.REPLY_TEMPERATURE
# Durable info rides in the facts block, so ~20 turns is enough and halves the uncached input vs 40.
_HISTORY_TAIL = wcfi_settings.HISTORY_TAIL
_EXTRACT_HISTORY_TAIL = 8
_REPLY_MAX_CHARS = wcfi_settings.REPLY_MAX_CHARS
# Live chat: a short rest, just long enough to stop a double-fire; this lane also releases its lease on success, so this is the sole gate.
_REPLY_COOLDOWN_S = 10
_REQUEUE_STALE = timedelta(minutes=5)

_STYLE_VARIANTS = wcfi_settings.STYLE_VARIANTS
_BREATHER_VARIANTS = wcfi_settings.BREATHER_VARIANTS


def _is_info_complete(f: Fan) -> bool:
    groups = (
        nonempty(f.his_age),
        nonempty(f.home_country) or nonempty(f.home_city),
        nonempty(f.hobbies),
        (nonempty(f.recent_events) or nonempty(f.fetishes)
         or bool(f.likes_boobs) or bool(f.likes_ass)),
    )
    return (sum(1 for g in groups if g) / len(groups)) >= _INFO_COMPLETE_RATIO


async def _load_persona(account_id: str) -> str:
    from ._ai_config import load_ai_config_row
    cfg = await load_ai_config_row(account_id)
    return compose_persona(cfg, fallback=(
        f"You are a warm, flirty {platforms.prompt_label(account_id)} creator chatting with one of your fans."))



async def _load_stop_lists(account_id: str) -> tuple[set[int], dict[int, tuple[str | None, datetime]]]:
    async with get_session() as s:
        bl = (await s.execute(select(Blacklist.fan_id))).all()
        sk = (await s.execute(
            select(SkipList.fan_id, SkipList.reason, SkipList.added_at).where(SkipList.account_id == str(account_id))
        )).all()
    return {int(r[0]) for r in bl}, {int(fid): (reason, at) for fid, reason, at in sk}


async def _load_mid_funnel_fans(account_id: str) -> set[int]:
    aid = str(account_id)
    tables = ("funnel_state", "mass_runs")
    key = ("wcfi_mid_funnel_fans", aid)
    hit, cached = read_cache.get(tables, key, ttl_s=permission_cache.TTL_S)
    if hit:
        return set(cached)
    st = read_cache.stamp(tables)
    async with get_session() as s:
        rows = (await s.execute(
            select(FunnelState.fan_id)
            .join(MassRun, MassRun.id == FunnelState.mass_run_id)
            .where(MassRun.account_id == aid,
                   FunnelState.status == "pending")
        )).all()
    found = frozenset(int(r[0]) for r in rows)
    read_cache.store(tables, key, found, st)
    return set(found)


async def _is_mid_funnel_fan(account_id: str, fan_id: int) -> bool:
    async with get_session() as s:
        return (await s.execute(
            select(FunnelState.fan_id)
            .join(MassRun, MassRun.id == FunnelState.mass_run_id)
            .where(MassRun.account_id == str(account_id),
                   FunnelState.fan_id == int(fan_id),
                   FunnelState.status == "pending")
            .limit(1)
        )).scalar() is not None


CAPPED_RATE_STEPS = ("graduate", "finish", "offer", "tease", "ask", "reask", "nopic")


class _Candidate:
    __slots__ = ("fan_id", "fan_msg_n", "last_dir", "last_body", "messages",
                 "last_in_body", "last_in_at", "last_in_id", "last_in_key", "last_operator_key", "run_first_at",
                 "turn", "close_reason", "close_msg_n", "tease_n", "last_worded_index",
                 "handoff_index", "rate", "turn_photo", "offer", "cap_hit", "nudge_pct", "sent_idx", "turn_ids", "quiet",
                 "reopen_ends", "bot_nopic", "ppv_ctx", "last_id", "last_idx", "reacted", "signal",
                 "msg_ids", "said", "welcome_replies")

    def __init__(self, fan_id: int):
        self.fan_id = fan_id
        self.fan_msg_n = 0
        self.last_dir = ""
        self.last_body = ""
        self.last_in_body = ""
        self.last_in_at: datetime | None = None
        self.last_in_id: str | None = None
        self.last_in_key: tuple[datetime, int] | None = None
        self.turn_ids: list[int] = []
        self.last_operator_key: tuple[datetime, int] | None = None
        self.run_first_at: datetime | None = None
        # send_welcome's turn handoff — his newest WORDED inbound (distinct from
        # `last_in_body`, his newest inbound of ANY kind) and whether anything
        # but a welcome bubble has answered him since. The whole seam is
        # `_inbound.TurnHandoff`; this lane only feeds it rows and asks `admit`.
        # Every non-welcome outbound narrows the window, blasts included — this
        # lane's turn gate is already blast-blind, so a handoff cancelled by a
        # mass send just degrades to today's behaviour (he waits for his own
        # next message). Errs toward silence, the safe direction for a rescue.
        self.turn = TurnHandoff()
        self.quiet = False
        self.reopen_ends: datetime | None = None
        self.bot_nopic: str | None = None
        self.messages: list[tuple[str, str]] = []
        self.msg_ids: list[int] = []
        self.said: dict[int, str] = {}
        self.sent_idx: set[int] = set()
        self.close_reason: wcfi_decide.CloseReason | None = None
        self.close_msg_n: int | None = None
        self.tease_n: int | None = None
        self.last_worded_index: int | None = None
        self.handoff_index: int | None = None
        self.rate: wcfi_decide.RateAction | None = None
        self.turn_photo = False
        self.offer: wcfi_rate.AskOffer | None = None
        self.ppv_ctx: str | None = None
        self.signal: wcfi_signals.Signal | None = None
        self.last_id: int | None = None
        self.last_idx = 0
        self.reacted = False
        self.cap_hit = False
        self.nudge_pct: int | None = None
        self.welcome_replies: int | None = None

    def clone(self) -> _Candidate:
        new = _Candidate.__new__(_Candidate)
        for name in self.__slots__:
            setattr(new, name, getattr(self, name))
        new.turn = replace(self.turn)
        for name in ("messages", "msg_ids", "said", "sent_idx", "turn_ids"):
            setattr(new, name, getattr(self, name).copy())
        return new


async def _gather(account_id: str,
                  fan_ids: set[int] | None = None, *,
                  landed_ids: set[int] | frozenset[int] = frozenset()) -> dict[int, _Candidate]:
    if fan_ids or landed_ids:
        return await _read_chats(account_id, fan_ids, landed_ids=landed_ids)
    return await _chat_book.chats(account_id, lambda ids: _read_chats(account_id, ids),
                                  _Candidate.clone, lambda c: len(c.messages))


async def _read_chats(account_id: str,
                  fan_ids: set[int] | None = None, *,
                  landed_ids: set[int] | frozenset[int] = frozenset()) -> dict[int, _Candidate]:
    out: dict[int, _Candidate] = {}
    welcome_run: dict[int, bool] = {}
    where = [Message.account_id == str(account_id), Message.is_unsent.is_(False)]
    if fan_ids:
        where.append(Message.fan_id.in_(fan_ids))
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id, Message.direction, Message.body,
                   Message.image_desc,
                   # Read for two things: `out_since_in_all_welcome` (the guard on
                   # the turn handoff) and the turn-neutral rule below.
                   Message.automation_kind, Message.message_id, Message.created_at, Message.mass_run_id,
                   Message.media_count)
            .where(*where)
            .order_by(Message.fan_id, Message.created_at, Message.message_id)
        )).all()
    for fan_id, direction, body, image_desc, automation_kind, message_id, created_at, mass_run_id, media in rows:
        c = out.get(fan_id)
        if c is None:
            c = out[fan_id] = _Candidate(int(fan_id))
            c.welcome_replies = 0
        text = _history_text(direction, body, image_desc)
        if direction == "in" and image_desc:
            c.said[int(message_id)] = _history_text(direction, body, None)
        if direction == "out" and automation_kind in TURN_NEUTRAL_KINDS:
            tag = _REACTION_TAG[automation_kind]
            text = f"{text} {tag}" if text else tag
        c.messages.append((direction, text))
        c.msg_ids.append(int(message_id))
        own = message_id in landed_ids
        if own:
            c.sent_idx.add(len(c.messages) - 1)
        answers_him = not own and not (direction == "out"
                                       and automation_kind in TURN_NEUTRAL_KINDS)
        if answers_him:
            c.last_dir = direction
            c.last_body = text
            c.last_id, c.last_idx = message_id, len(c.messages) - 1
        if landed_ids and not own:
            c.handoff_index = len(c.messages) - 1
        if direction == "in":
            welcome_run[fan_id] = False
            c.turn_photo = c.turn_photo or bool(media)
            c.last_in_body = text
            c.last_in_at = created_at
            c.last_in_id = str(message_id)
            c.last_in_key = created_at, message_id
            c.turn_ids.append(int(message_id))
            c.run_first_at = c.run_first_at or created_at
            # …and the handoff seam. ⚠️ `_strip_html(body)`, NOT `text`: `text`
            # is this lane's HISTORY LINE and carries "[he sent: …]" for any
            # described row — our own synthesis, not him speaking — and the seam
            # installs this string as the model's "his line". The describe is not
            # lost: it is in `c.messages` via `_history_text`.
            rendered = _strip_html(body)
            c.turn.on_inbound(body, rendered)
            if rendered.strip() and inbound_is_words(body):
                c.last_worded_index = len(c.messages) - 1
        else:
            if automation_kind not in TURN_NEUTRAL_KINDS:
                c.turn_photo = False
                if automation_kind == _PURPOSE and mass_run_id is None:
                    if not welcome_run.get(fan_id):
                        c.welcome_replies = (c.welcome_replies or 0) + 1
                        welcome_run[fan_id] = True
                else:
                    welcome_run[fan_id] = False
            if answers_him:
                c.run_first_at = None
                c.turn_ids = []
            if automation_kind is None and mass_run_id is None:
                c.last_operator_key = created_at, message_id
            c.turn.on_outbound(took_the_turn=answers_him,
                               automation_kind=automation_kind)
        if direction == "in" and is_substantive_msg(text):
            c.fan_msg_n += 1
    return out


def _questions_still_needed(f: Fan, asked: set[str],
                            settings: Settings = DEFAULTS) -> list[tuple[str, str]]:
    name = nonempty(f.real_name) or nonempty(f.custom_nickname)
    age = nonempty(f.his_age)
    country = nonempty(f.home_country)
    city = nonempty(f.home_city)
    gaps = {
        "name": not name and "name:2" not in asked,
        "age": not age and "age:2" not in asked,
        "location": not country and not city and "location:2" not in asked,
        "country_from_city": not country and city and "country_from_city" not in asked,
        "city": country and not city and "city" not in asked,
        "job": not nonempty(f.occupation) and "job:2" not in asked,
        "hobbies": not nonempty(f.hobbies) and "hobbies" not in asked,
        "recent_events": not nonempty(f.recent_events) and "recent_events" not in asked,
        "boobs_ass": (not bool(f.likes_boobs) and not bool(f.likes_ass) and not nonempty(f.fetishes)
                      and "boobs_ass" not in asked),
    }
    fill = {"city": str(f.home_city).strip() if city else "",
            "country": str(f.home_country).strip() if country else ""}
    q = [(k, settings.line(k, **fill)) for k in settings.ask_order if gaps[k]]
    q.sort(key=lambda kv: kv[0] in asked)
    return q


# Colorful, job-specific riffs for the grounded occupation example (flavor B):
# keyed on a lowercased occupation, generic fallback otherwise. Every riff rides
# on his REAL job, so "a chef? bet you cook fire" only ever
# reaches a fan we actually know is a chef.
_JOB_RIFFS = {
    "chef": "bet you cook fire, fave dish?",
    "cook": "bet you cook fire, fave dish?",
    "nurse": "bet you take good care of everyone",
    "teacher": "bet the class has a crush on you",
    "pilot": "bet you've got the best stories",
    "cop": "ooh someone who likes bein in charge",
    "police": "ooh someone who likes bein in charge",
    "firefighter": "so you run into fires huh, brave",
    "lawyer": "bet you always win the argument",
    "engineer": "brains huh, i like that",
    "doctor": "bet you know exactly what you're doing",
    "trucker": "all those miles alone, bet you get bored",
    "driver": "all those miles, bet you get bored",
}


def _good_examples(f: Fan, asked: set[str], have_durable_name: bool,
                   settings: Settings = DEFAULTS) -> str:
    needed = {k for k, _ in _questions_still_needed(f, asked, settings)}

    ask_ex: list[str] = []
    if not have_durable_name and "name" in needed:
        ask_ex.append('"what should i call you?"')
    if "age" in needed:
        ask_ex.append('"how old are you?"')
    if "job" in needed:
        ask_ex.append('"what do you do for work?"')
    if needed & {"location", "city", "country_from_city"}:
        ask_ex.append('"where are you texting me from?"')

    def _clip(v) -> str:
        return str(v).strip()[:30]
    known_ex: list[str] = []
    if nonempty(f.occupation):
        _job = _clip(f.occupation).lower()
        known_ex.append(f'"a {_job}? {_JOB_RIFFS.get(_job, "bet that keeps you busy")}"')
    if nonempty(f.home_city):
        known_ex.append(f'"{_clip(f.home_city)}? ive always wanted to go there"')
    if nonempty(f.his_age):
        known_ex.append(f'"{_clip(f.his_age)} and still trouble huh"')
    if nonempty(f.hobbies):
        known_ex.append(f'"still into {_clip(f.hobbies).lower()}? love that about you"')
    if nonempty(f.recent_events):
        known_ex.append(f'"hows {_clip(f.recent_events).lower()} going btw"')
    if nonempty(f.fetishes):
        known_ex.append(f'"mmm {_clip(f.fetishes).lower()}? had a feeling about you"')
    if f.likes_ass and f.likes_boobs:
        known_ex.append('"so you like it all huh, greedy"')
    elif f.likes_ass:
        known_ex.append('"an ass man huh, noted"')
    elif f.likes_boobs:
        known_ex.append('"a boobs guy huh, good to know"')

    ex = known_ex[:2] + ask_ex[:2]
    if not ex:
        ex = ['"mmm tell me more"', '"you always know what to say"',
              '"ok thats actually hot"']
    return "- GOOD: " + " / ".join(ex[:4]) + "\n"


_ASK_PRIORITY = DEFAULTS.ask_order


def _primary_ask_target(presented: list[str], settings: Settings = DEFAULTS) -> str | None:
    s = set(presented)
    for k in settings.ask_order:
        if k in s:
            return k
    return presented[0] if presented else None


def _gather_done(f: Fan, asked: set[str], settings: Settings = DEFAULTS) -> bool:
    if not _questions_still_needed(f, asked, settings):
        return True
    return int(getattr(f, "turn_counter", 0) or 0) >= settings.max_turns


def _turn_asked(bubbles: list[str]) -> bool:
    return any(_TRAIL_EMOJI_RE.sub("", b or "").rstrip().endswith("?") for b in bubbles)


def _recent_ask_pattern(history: list[tuple[str, str]]) -> tuple[int, bool]:
    turns: list[bool] = []
    run: list[str] = []
    for d, b in history:
        if d == "out":
            run.append(b)
        elif run:
            turns.append(_turn_asked(run))
            run = []
    if run:
        turns.append(_turn_asked(run))
    if not turns:
        return 0, False
    streak = 0
    for asked_q in reversed(turns):
        if not asked_q:
            break
        streak += 1
    return streak, (not turns[-1])


KNOW_ENOUGH = "You know enough — just chat and flirt naturally."
ASK_HEAD = ("YOUR GOAL THIS MESSAGE: find out ONE of these about him — whichever "
            "flows naturally from what he just said. DON'T re-ask a dodge "
            "back-to-back; poke it again later:\n")
ANSWER_HIM = ("THIS MESSAGE: he just asked you something — answer it warmly in your "
              "own words, DON'T fire a question back this time.")


def _build_messages(persona: str, f: Fan, c: _Candidate,
                    asked: set[str],
                    history_tail: int = _HISTORY_TAIL,
                    style_on: bool = False,
                    nonnative_on: bool = False,
                    painful_on: bool = True,
                    lang: str = "en",
                    profile: "FanProfile | None" = None,
                    clock: str = "",
                    sticker_mode: str = "skip",
                    opener: "_openers.Opener | None" = None,
                    v: "_voice.VoiceBlocks" = _voice.HER,
                    day: "_daylog.Day" = _daylog.NO_DAY,
                    guardrail: str = ONPLATFORM_GUARDRAIL,
                    address: str | None = None,
                    settings: Settings = DEFAULTS,
                    rng: Any = None,
                    pick: str | None = None,
                    bot_joke: bool = False,
                    turn_instruction: str | None = None,
                    asks_day: bool = False,
                    ) -> tuple[list[dict], list[str]]:
    rng = rng or random
    questions = _questions_still_needed(f, asked, settings)
    question_lines = "\n".join(line for _, line in questions)
    presented = [k for k, _ in questions]

    facts = []
    name = resolve_fan_name(f)
    have_durable_name = bool(durable_fan_name(f))
    if name:
        facts.append(f"name/nickname: {name[:40]}")
    elif address:
        facts.append(f"if you address him, use: {address}")
    for label, val in (("age", f.his_age), ("city", f.home_city),
                       ("country", f.home_country), ("hobbies", f.hobbies),
                       ("occupation", f.occupation), ("fetishes", f.fetishes)):
        if nonempty(val):
            facts.append(f"{label}: {str(val).strip()[:80]}")
    if profile is not None:
        if nonempty(profile.short_bio):
            facts.append(f"about him: {str(profile.short_bio).strip()[:400]}")
        if nonempty(profile.bullet_points):
            bp = str(profile.bullet_points).strip().replace("\n", "; ")[:600]
            facts.append(f"notes on him: {bp}")
    facts_block = ("\n".join(f"- {x}" for x in facts)
                   if facts else "- (nothing on file yet)")
    personal_lines: list[str] = []
    if profile is not None and (nonempty(profile.short_bio) or nonempty(profile.bullet_points)):
        personal_lines.append(
            "Work in ONE specific, natural detail from what you know about him above "
            "(his job, a hobby, something going on in his life) — like you actually "
            "remember him. Don't recite a list; drop one nugget the way a girlfriend would.")
    personal_block = ("\n" + "\n".join(personal_lines)) if personal_lines else ""

    history = c.messages[-history_tail:]
    start = len(c.messages) - len(history)
    convo = turn_thread(history, already_sent={i - start for i in c.sent_idx if i >= start},
                        replan_from=min(c.sent_idx) - start if c.sent_idx else None)

    fan_run: list[str] = []
    for d, b in reversed(history):
        if d == "in" and b:
            fan_run.append(b)
        elif fan_run:
            break
    fan_last_text = " ".join(reversed(fan_run))
    fan_just_asked = "?" in fan_last_text
    fan_low_effort = len(fan_last_text.split()) <= 3 and not fan_just_asked
    ask_streak, last_breather = _recent_ask_pattern(history)
    breather_p = 0.55 if len(presented) <= 2 else 0.33

    ask = bool(question_lines)
    if ask:
        if ask_streak >= 3 or fan_just_asked:
            ask = False
        elif last_breather:
            ask = True
        elif fan_low_effort:
            ask = rng.random() >= 0.6
        else:
            ask = rng.random() >= breather_p
    ask = ask and turn_instruction is None
    if ask and pick in presented:
        question_lines = dict(questions)[pick]
        presented = [pick]
    if not ask:
        presented = []
    sticker_mode = gif_mode_when_asking(sticker_mode, presented)

    if turn_instruction is not None:
        need_block = turn_instruction
    elif opener is not None:
        need_block = _openers.need_block(opener)
    elif not question_lines:
        need_block = KNOW_ENOUGH
    elif ask:
        need_block = ASK_HEAD + question_lines
    elif fan_just_asked:
        need_block = ANSWER_HIM
    else:
        need_block = rng.choice(settings.breather_variants)

    name_dodged = (not nonempty(f.real_name) and "name:2" in asked)
    dodge_note = (
        "\n\nIMPORTANT: he dodged his name twice — NEVER ask it again; use a "
        "playful nickname instead."
        if name_dodged else "")

    style_extra = ((STYLE_3LINE,) * 2 + (STYLE_BRIEF,) * 2) if style_on else ()
    style = rng.choice(settings.style_variants + style_extra)
    if sticker_mode == "force_solo":
        style = ("if a CAT STICKER below fits his last message, reply with ONLY "
                 "the STICKER line, no text. text only if truly none fits. "
                 "Never write this instruction out as the message.")
    humanizer = f"\n\n{v.humanizer}" if style_on else v.emoji_vocab
    nonnative = f"\n\n{NONNATIVE_REGISTER}" if nonnative_on and lang == "en" else ""
    _sticker_block = cat_stickers.prompt_block(sticker_mode, v.voice, avoid=last_gif_tag(f))
    stickers = f"\n\n{_sticker_block}" if _sticker_block else ""

    offer_clause = "" if turn_instruction is not None else "don't offer pics or videos yet; "
    nudes_rule = "" if turn_instruction is not None else (
        "- if he pushes nudes/pics early: don't go along and don't offer anything "
        "— tease, slow it down, steer back to getting to know him. warm, never "
        "preachy.\n")
    day_sys = day.system_block(v.voice)
    system = (
        f"{persona}\n"
        "You're texting a fan — flirting, getting to know him, quietly making "
        "him feel like the only one. 100% human, never a bot or an assistant. "
        + ("Use only what you've learned about him; don't share your own info "
           "unless he asks; " if not day_sys else
           "Use what you've learned about him and give a little back — one short "
           "beat of your day, never a paragraph; ")
        + f"{offer_clause}he may "
        "send several texts — read all, reply to the latest.\n\n"
        f"{v.painful_texting + chr(10) + chr(10) if painful_on else ''}"
        f"HOW YOU TEXT (a real {persona_register_age(persona)}yo {v.texter_noun}, "
        "not an assistant):\n"
        "- short and casual: lowercase, u/ur/ya. react to what he said first.\n"
        "- VARY it — never reuse an opener, phrase, or emoji from this chat.\n"
        "- at most ONE question, never one he already answered (vague answer → "
        "quick follow-up). no paragraphs.\n"
        f"{NO_NARRATION_RULE}"
        f"{nudes_rule}\n"
        f"{guardrail}\n\n"
        f"{v.live_proof}\n\n"
        f"{BIO_CONSISTENCY_GUARDRAIL}"
        f"{humanizer}{nonnative}\n\n"
        "Your reply is ONLY the message text — no JSON, quotes, or metadata."
        + f"\n\n{day_sys}{clock_block(clock)}"
        f"{need_block}{dodge_note}\n\n"
        f"STYLE FOR THIS MESSAGE — {style}\n\n"
        f"{wcfi_bot.JOKE_LINE if bot_joke else ''}"
        f"{_good_examples(f, asked, have_durable_name, settings)}"
        f"{stickers}"
        + ("\n\nThe final STICKER: <tag> line is ALSO allowed (stripped before "
           "sending — he only sees the gif)." if _sticker_block else "")
        + _language.output_language_directive(lang)
    )
    # Per-fan, so it rides the user message: in the system prompt it would fragment the shared cached prefix.
    claims_block = fan_claims_block(f)
    day_user = day.user_block(f, asks_day if c.last_dir == "in" else False)
    user = (
        f"What you know about him:\n{facts_block}{personal_block}\n\n"
        f"{claims_block}"
        f"{day_user}"
        f"{c.ppv_ctx + chr(10) + chr(10) if getattr(c, 'ppv_ctx', None) else ''}"
        f"Recent conversation (oldest→newest):\n{convo}\n\n"
        "Reply to his last message now, in the STYLE FOR THIS MESSAGE above."
    )
    return ([{"role": "system", "content": system},
             {"role": "user", "content": user}], presented)



async def _add_to_skip_list(account_id: str, fan_id: int, reason: str, *, at: datetime | None = None) -> bool:
    async with get_session() as s:
        inserted = await s.scalar(
            sqlite_insert(SkipList)
            .values(account_id=str(account_id), fan_id=int(fan_id), reason=reason, added_at=at or datetime.utcnow())
            .on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
            .returning(SkipList.fan_id)
        )
        return inserted is not None


async def _stop_fan(t: _Turn) -> bool:
    aid, fid, now = str(t.cfg.account_id), int(t.c.fan_id), t.now
    changed = False
    patches: dict[str, dict] = {}
    async with get_session() as s:
        inserted = await s.scalar(
            sqlite_insert(SkipList)
            .values(account_id=aid, fan_id=fid, reason=wcfi_signals.STOP, added_at=now)
            .on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
            .returning(SkipList.fan_id)
        ) is not None
        if inserted:
            changed = True
        else:
            row = await s.get(SkipList, (aid, fid))
            if row is not None and row.reason not in HARD_SKIP_REASONS and row.reason not in ("unreachable", wcfi_signals.STOP):
                row.reason = wcfi_signals.STOP
                row.added_at = now
                changed = True
        fan = await locked_fan(s, aid, fid)
        if fan is not None:
            rst = wcfi_rate.state_of(fan)
            if wcfi_rate.active(rst) or rst.get("graduation_skip_at") is not None:
                rpatch: dict[str, Any] = {"graduation_skip_at": None}
                if wcfi_rate.active(rst):
                    rpatch |= {"done_at": now.isoformat(), "done_reason": wcfi_signals.STOP, "photo_verdicts": None}
                patches[pic_rating.STATE_KEY] = rpatch
            bst = wcfi_bot.state_of(fan)
            if bst and not bst.get("done_at"):
                patches[wcfi_decide.OPENER_KEY] = {"done_at": now.isoformat(), "done_reason": wcfi_signals.STOP}
            if patches:
                pic_rating.apply_patches(fan, patches)
    if patches:
        pic_rating.apply_patches(t.f, patches)
    return changed


async def _skip_and_collect(account_id: str, fan_id: int, reason: str, *, at: datetime | None = None) -> bool:
    inserted = await _add_to_skip_list(account_id, fan_id, reason, at=at)
    await ax.enqueue_job(account_id, "gen_info",
                         payload={"force_ids": [int(fan_id)], "lazy_gates_force": True})
    return inserted


_EXTRACT_FIELDS = ("real_name", "his_age", "home_country", "home_city",
                   "hobbies", "occupation", "fetishes")
_EXTRACT_SYSTEM = (
    "You are a profile analyzer. From the chat, extract ONLY facts the fan ACTUALLY "
    "stated. Return ONLY a JSON object with these exact fields. Keep the CURRENT value "
    "if there is no new info; use \"\" if it was never stated — NEVER guess (don't "
    "guess a city from a country, don't invent a job/hobby):\n"
    '{"real_name":"","his_age":"","home_country":"","home_city":"","hobbies":"",'
    '"occupation":"","fetishes":"","likes_boobs":false,"likes_ass":false,'
    '"recent_events":[],"her_claims":[]}\n'
    "\nAlso: \"her_claims\" — things the CREATOR (the YOU: lines) said about "
    "HERSELF in this chat. This is a DEVIATIONS-ONLY list. You are given HER "
    "PROFILE; record a claim ONLY when it is absent from that profile, or when it "
    "CONTRADICTS it. If everything she said already matches her profile, return an "
    "empty list — that is the normal, expected answer. Each entry is "
    '{"topic":"<one or two words, e.g. hometown, living situation, her ex>",'
    '"claim":"<what she told him, in her words, one short line>"}. Never invent a '
    "claim she did not make, and never copy something the FAN said."
)


def _extract_messages(f: Fan, c: _Candidate,
                      history_tail: int = _EXTRACT_HISTORY_TAIL,
                      persona: str = "") -> list[dict]:
    current = {k: (getattr(f, k) or "") for k in _EXTRACT_FIELDS}
    current["likes_boobs"] = bool(f.likes_boobs)
    current["likes_ass"] = bool(f.likes_ass)
    history = c.messages[-min(history_tail, _EXTRACT_HISTORY_TAIL):]
    convo = "\n".join(f"{'FAN' if d == 'in' else 'YOU'}: {b[:MSG_CLIP]}" for d, b in history if b)
    user = (f"HER PROFILE (what is already true of her everywhere):\n{persona}\n\n"
            f"CURRENT (ground truth — keep unless he says something new):\n"
            f"{json.dumps(current)}\n\n"
            f"Chat (oldest→newest):\n{convo}\n\n"
            "Update the JSON with anything new he stated, and list any claim she "
            "made about herself that her profile does not already cover.")
    return [{"role": "system", "content": _EXTRACT_SYSTEM},
            {"role": "user", "content": user}]


def _extract_worthwhile(f: Fan, c: _Candidate, self_fact: bool = False) -> bool:
    for col in _EXTRACT_FIELDS:
        if not nonempty(getattr(f, col, None)):
            return True
    if not nonempty(getattr(f, "recent_events", None)):
        return True
    hers = [b for d, b in c.messages[-_EXTRACT_HISTORY_TAIL:] if d == "out" and b]
    return self_fact and bool(hers)


def _fan_turn(c: _Candidate) -> tuple[int, str, list[str]]:
    messages = c.messages
    end = len(messages) if c.handoff_index is None else c.handoff_index + 1
    i = end
    while i > 0 and messages[i - 1][0] == "in":
        i -= 1
    her = next((b for d, b in reversed(messages[:i]) if d == "out" and b), "")
    return i, her, [b for _, b in messages[i:end] if b]


# Below Jev's 0.5: a missed fact costs more than one cheap extract call, and bare answers ("24", "Tbay") score ~0.4.
_GATE_MIN = 0.2
DAY_ASK_BAR = 0.30
ABOUT_HER_BAR = 0.52


def _said(info, qid: str, bar: float) -> bool:
    p = getattr(info, qid, None) if info is not None else None
    return p is not None and p >= bar


def _her_run(messages: list[tuple[str, str]], i: int) -> list[str]:
    j = i
    while j > 0 and messages[j - 1][0] == "out":
        j -= 1
    return [b for _, b in messages[j:i] if b]


def _bounded_turn(c: _Candidate) -> tuple[int, str, list[str], int]:
    i, her, run = _fan_turn(c)
    run = [b[:MSG_CLIP] for b in run[-_EXTRACT_HISTORY_TAIL:]]
    return i, her[:MSG_CLIP], run, _EXTRACT_HISTORY_TAIL - len(run)


def _extract_gate(f: Fan, c: _Candidate, info) -> tuple[_Candidate, int] | None:
    if info is None:
        return c, _EXTRACT_HISTORY_TAIL
    i, _, run, prior = _bounded_turn(c)
    hers = [b[:MSG_CLIP] for b in _her_run(c.messages, i)[-prior:]] if prior else []
    self_fact = _said(info, "states_self_fact", SELF_FACT_BAR)
    claimed = bool(hers) and self_fact
    if not any(p >= _GATE_MIN and not nonempty(getattr(f, k, None)) for k, p in info.stated.items()) and not claimed:
        return None
    sub = _Candidate(c.fan_id)
    sub.messages = [("out", b) for b in hers] + [("in", b) for b in run]
    return sub, max(1, len(sub.messages))


def _claim_updates(f: Fan, claims) -> dict:
    if not isinstance(claims, list) or not claims:
        return {}
    merged = merge_persona_claims(
        f.persona_claims_json, claims,
        now_iso=datetime.utcnow().isoformat(timespec="seconds"))
    updates: dict = {}
    if merged != parse_persona_claims(f.persona_claims_json):
        updates["persona_claims_json"] = json.dumps(merged, ensure_ascii=False)
    updates.update(claims_to_scalars(merged))
    return updates


async def _extract_facts(account_id: str, fan_id: int, f: Fan,
                         c: _Candidate, model: str,
                         history_tail: int = _EXTRACT_HISTORY_TAIL,
                         purpose: str = _PURPOSE,
                         persona: str = "",
                         self_fact: bool = False) -> dict:
    if not _extract_worthwhile(f, c, self_fact):
        return {}
    res = await freed_chat(
        budget_s=INLINE_MAX_S,
        model=model, messages=_extract_messages(f, c, history_tail, persona),
        purpose=purpose,
        account_id=account_id, fan_id=fan_id, temperature=0.2,
        response_format={"type": "json_object"},
    )
    data = getattr(res, "parsed", None)
    if data is None:
        try:
            data = json.loads((res.content or "").strip())
        except Exception:
            return {}
    if not isinstance(data, dict):
        return {}

    updates: dict = {}
    for col in _EXTRACT_FIELDS:
        v = data.get(col)
        if isinstance(v, str) and v.strip() and not nonempty(getattr(f, col, None)):
            updates[col] = v.strip()[:200]
    for col in ("likes_boobs", "likes_ass"):
        if data.get(col) is True and not bool(getattr(f, col, False)):
            updates[col] = True
    ev = data.get("recent_events")
    if isinstance(ev, list) and ev and not nonempty(f.recent_events):
        updates["recent_events"] = json.dumps([str(x)[:120] for x in ev][:6])

    updates.update(_claim_updates(f, data.get("her_claims")))

    return updates


async def _save_extracted_facts(account_id: str, fan_id: int, updates: dict) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=str(account_id), fan_id=int(fan_id),
                    grok_facts_updated_at=now, updated_at=now, **updates)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={**updates, "grok_facts_updated_at": now, "updated_at": now},
            )
        )
        await mark_note_unpushed(s, account_id, fan_id, updates)


async def _extract_and_fill(account_id: str, fan_id: int, f: Fan,
                            c: _Candidate, model: str,
                            history_tail: int = _EXTRACT_HISTORY_TAIL,
                            purpose: str = _PURPOSE,
                            persona: str = "") -> Fan:
    updates = await _extract_facts(account_id, fan_id, f, c, model,
                                   history_tail, purpose, persona)
    if updates:
        await _save_extracted_facts(account_id, fan_id, updates)
        for k, v in updates.items():
            setattr(f, k, v)
    return f

async def _graduate(client, account_id: str, fan_id: int, f: Fan) -> None:
    await _skip_and_collect(account_id, fan_id, "info")
    await _push_notes(client, account_id, fan_id, f)


async def _push_notes(client, account_id: str, fan_id: int, f: Fan) -> None:
    try:
        # 200 pinned: this PUTs the note to OnlyFans, so it must never inherit a widened default.
        notes = ai_note(facts_from_fan(f), current=f.notes, applied=f.applied_notes,
                        template=await note_template(account_id), max_len=200)
        await push_nick_and_notes(client, account_id, fan_id, nick=build_structured_nickname(f), notes=notes)
    except Exception:
        log.debug("welcome_chatter_for_info graduation push failed account=%s fan=%s",
                  account_id, fan_id, exc_info=True)


_CLOSING_PPV_DEFAULT_TEXT = (
    "loved getting to know u 🙈 made u a lil something, open it when ur alone 😘")
_CLOSING_PPV_DEFAULT_PRICE_CENTS = 1000
_CLOSING_KIND = "welcome_closing_ppv"
_FAN_MESSAGES_MIN, _FAN_MESSAGES_MAX = 3, 100
_RULE_SETTING_KEYS = ("max_fan_messages", "closing_ppv_text",
                      "closing_ppv_media_ids", "closing_ppv_price_cents", "tuning", "history_tail",
                      "closing_offers", "closing_prices", "bundle_photos", "bundle_videos", "closing_all_folders")


class _ClosingPPV:
    __slots__ = ("text", "media_ids", "price_cents", "offer", "why", "bundle", "tries", "tiers", "wide", "explicit")

    def __init__(self, text: str, media_ids: list[int], price_cents: int,
                 offer: str | None = None, why: str = "", bundle: tuple[int, int] | None = None, tries: int = 0,
                 tiers: tuple[str, ...] = wcfi_bundle.TEASE_TIERS, wide: list[int] | None = None,
                 explicit: bool = False):
        self.text, self.media_ids, self.price_cents = text, media_ids, price_cents
        self.offer, self.why, self.bundle, self.tries, self.tiers = offer, why, bundle, tries, tiers
        self.wide, self.explicit = wide, explicit

    @property
    def arm(self) -> str:
        return "bundle" if self.bundle is not None else "offer" if self.offer else "standard"

    @property
    def rung(self) -> str:
        return wcfi_offers.rung_of(self.arm)

    def held(self) -> dict:
        return {"text": self.text, "media_ids": [int(m) for m in self.media_ids], "price_cents": int(self.price_cents),
                "offer": self.offer, "why": self.why, "bundle": None if self.bundle is None else list(self.bundle),
                "tiers": list(self.tiers), "wide": self.wide, "rung": self.rung, "explicit": self.explicit}


def _closing_ppv_of(payload: dict) -> _ClosingPPV | None:
    media, _ = extras.media_and_price({"media_ids": payload.get("closing_ppv_media_ids")})
    if not media:
        return None
    return _ClosingPPV(_closing_text_of(payload), media, _closing_price_of(payload))


def _closing_text_of(payload: dict) -> str:
    return str(payload.get("closing_ppv_text") or "").strip() or _CLOSING_PPV_DEFAULT_TEXT


def _closing_price_of(payload: dict) -> int:
    price = payload.get("closing_ppv_price_cents")
    if type(price) is int and price >= extras.PRICE_MIN_CENTS:
        return min(price, extras.PRICE_MAX_CENTS)
    return _CLOSING_PPV_DEFAULT_PRICE_CENTS


def _cutoff_of(payload: dict) -> int:
    n = payload.get("max_fan_messages")
    if isinstance(n, bool) or not isinstance(n, int):
        return _MAX_FAN_MESSAGES
    return max(_FAN_MESSAGES_MIN, min(n, _FAN_MESSAGES_MAX))


async def _load_rule_settings(account_id: str, payload: dict, *,
                              inherit_rule_settings: bool = True) -> tuple[dict, int | None]:
    own = {k: payload[k] for k in _RULE_SETTING_KEYS if k in payload}
    if not inherit_rule_settings:
        return own, None
    rid = job_queue.current_rule_id()
    followup = payload.get(job_queue.FOLLOWUP_MARK)
    if rid is not None and not followup:
        return own, rid
    try:
        if rid is None:
            rid = run_decide.tagged_rule(payload, None)
        if rid is None and not followup:
            rid = await ax.enabled_rule_id(account_id, _PURPOSE)
        if rid is None:
            return own, None
        async with get_session() as s:
            rule = await s.get(AutomationRule, rid)
        steps = json.loads((rule.steps_json if rule and rule.account_id == account_id else None) or "{}")
        if followup:
            if rule is None or rule.account_id != account_id or not isinstance(steps, dict):
                raise ValueError("invalid welcome follow-up rule")
            return steps, rid
    except Exception:
        if followup:
            raise
        log.warning("welcome_chatter_for_info rule settings read failed account=%s",
                    account_id, exc_info=True)
        return own, rid
    if isinstance(steps, dict):
        own = {**{k: steps[k] for k in _RULE_SETTING_KEYS if k in steps}, **own}
    return own, rid


_CLOSE_TRIES = 3
_TRANSIENT_4XX = frozenset({401, 408, 425, 429})
_KEEP: Any = object()


async def _set_close_anchor(account_id: str, fan_id: int, at: datetime | None,
                            ppv: _ClosingPPV | None = _KEEP, *, tries: int = 0) -> None:
    async with get_session() as s:
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=str(account_id), fan_id=int(fan_id), gather_close_sending_at=at)
            .on_conflict_do_update(index_elements=["account_id", "fan_id"],
                                   set_={"gather_close_sending_at": at})
        )
        if ppv is not _KEEP and (fan := await s.get(Fan, (str(account_id), int(fan_id)),
                                                     populate_existing=True)) is not None:
            put_fan_state(fan, wcfi_offers.PENDING_KEY, None if ppv is None else {"ppv": ppv.held(), "tries": tries})


def _pending_ppv(f: Fan) -> _ClosingPPV | None:
    held = fan_state(f, wcfi_offers.PENDING_KEY)
    raw = held.get("ppv") if isinstance(held.get("ppv"), dict) else held if "text" in held else None
    if raw is None:
        return None
    try:
        media = [int(m) for m in raw["media_ids"]]
        bundle = raw.get("bundle")
        return _ClosingPPV(str(raw["text"]), media, int(raw["price_cents"]),
                           raw.get("offer") or None, str(raw.get("why") or ""),
                           None if bundle is None else (int(bundle[0]), int(bundle[1])),
                           int(held.get("tries") or 0), wcfi_bundle.tiers_from(raw.get("tiers")),
                           _wide_of(raw.get("wide")), raw.get("explicit") is True)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _wide_of(raw) -> list[int] | None:
    return [int(m) for m in raw] if isinstance(raw, list) else None


def _rejected_for_good(e: BaseException) -> bool:
    for cause in send_ops._causes(e):
        status = getattr(getattr(cause, "response", None), "status_code", None)
        if isinstance(status, int):
            return 400 <= status < 500 and status not in _TRANSIENT_4XX
    return False


async def _dispatch_closing_ppv(account_id: str, fan_id: int, ppv: _ClosingPPV,
                                anchor: str, send) -> send_ops.Sent:
    import accounts
    platform = accounts.get_platform(account_id)
    body = {"text": ppv.text, "media_ids": list(ppv.media_ids), "price_cents": ppv.price_cents}
    return await asyncio.to_thread(
        send_ops.dispatch, platform, account_id,
        send_ops.op_id(platform, account_id, _CLOSING_KIND, str(fan_id), anchor),
        _CLOSING_KIND, str(fan_id), send_ops.digest(body), send)


class PpvStamps(Protocol):
    label: str
    replayed: bool

    async def read(self) -> tuple[bool, datetime | None]: ...
    async def start(self, at: datetime | None, ppv: _ClosingPPV | None, *, tries: int = 0) -> None: ...
    async def still_due(self) -> bool: ...
    async def done(self, now: datetime, msg_id, ppv: _ClosingPPV) -> None: ...
    def anchor(self, at: datetime) -> str: ...


class _CloseStamps:
    label = "closing PPV"
    replayed = False

    def __init__(self, account_id: str, fan_id: int, rate: dict | None = None,
                 sell: wcfi_sell.SellPlan | None = None, *, reason: wcfi_decide.CloseReason, msg_n: int):
        self.account_id, self.fan_id = str(account_id), int(fan_id)
        self.msg_id: str | None = None
        self.rate = rate
        self.reason, self.msg_n = reason, msg_n
        self.sell = sell or wcfi_sell.SellPlan(wcfi_sell.OFF)

    async def read(self) -> tuple[bool, datetime | None]:
        async with get_session() as s:
            stamped, anchor = (await s.execute(
                select(Fan.gather_close_at, Fan.gather_close_sending_at).where(
                    Fan.account_id == self.account_id, Fan.fan_id == self.fan_id)
            )).one_or_none() or (None, None)
        return stamped is not None, anchor

    async def start(self, at: datetime | None, ppv: _ClosingPPV | None = _KEEP, *, tries: int = 0) -> None:
        await _set_close_anchor(self.account_id, self.fan_id, at, ppv, tries=tries)

    async def still_due(self) -> bool:
        return True

    async def done(self, now: datetime, msg_id, ppv: _ClosingPPV) -> None:
        self.msg_id = None if msg_id is None else str(msg_id)
        aid, fid = self.account_id, self.fan_id
        rec = wcfi_offers.close_record(offer=ppv.offer, price_cents=ppv.price_cents,
                                       msg_id=None if msg_id is None else int(msg_id), at=now, bundle=ppv.bundle,
                                       arm=ppv.arm, media_ids=ppv.media_ids, close_reason=self.reason,
                                       close_msg_n=self.msg_n, sell_arm=self.sell.arm,
                                       sell_n=len(self.sell.lines), sell_stop="replay" if self.replayed else None,
                                       tiers=ppv.tiers, wide=ppv.wide, why=ppv.why, rung=ppv.rung)
        async with get_session() as s:
            await s.execute(
                sqlite_insert(Fan)
                .values(account_id=aid, fan_id=fid, gather_close_at=now, gather_close_sending_at=None, updated_at=now)
                .on_conflict_do_update(
                    index_elements=["account_id", "fan_id"],
                    set_={"gather_close_at": now, "gather_close_sending_at": None, "updated_at": now},
                )
            )
            fan = await s.get(Fan, (aid, fid), populate_existing=True)
            put_fan_state(fan, wcfi_offers.STATE_KEY, rec)
            put_fan_state(fan, wcfi_offers.PENDING_KEY, None)
            # A VaultSend row is what keeps these media out of later free sends to him (Full AI `facts.sent`).
            s.add_all(VaultSend(account_id=aid, fan_id=fid, media_id=int(m),
                                message_id=None if msg_id is None else int(msg_id), price_cents=int(ppv.price_cents))
                      for m in ppv.media_ids)
            if self.rate is not None:
                await wcfi_rate.stamp_in(s, fan, self.rate, now, rec)

    def anchor(self, at: datetime) -> str:
        return at.isoformat()


async def _owns(account_id: str, fan_id: int, ppv: _ClosingPPV) -> bool:
    return int(fan_id) in await extras.owners(account_id, ppv.media_ids, ppv.price_cents, [fan_id])


async def _turn_is_ours() -> None:
    return None


PpvOutcome = Literal["sent", "dry_run", "already", "owned", "ineligible", "uncertain",
                     "unsent", "failed", "stale_payload", "stopped"]


async def _send_closing_ppv(client, account_id: str, fan_id: int, ppv: _ClosingPPV, *, dry_run: bool,
                            stamps: PpvStamps, anchor_at: datetime | None, check_turn=_turn_is_ours,
                            revalidate: Callable[[], Awaitable[bool]] | None = None,
                            hold: Callable[[], Awaitable[object]] | None = None) -> PpvOutcome:
    """The caller holds the fan lease. "unsent" may retry up to _CLOSE_TRIES, "uncertain" never retries.
    "stale_payload" clears the pending stamp after revalidation rejects the held payload.
    Cell send refusals propagate."""
    unsent, ended = True, False
    try:
        await check_turn()
        stamped, anchor = await stamps.read()
        if stamped:
            return "already"
        # Never to a fan who already owns any of the media.
        if revalidate is None and await _owns(account_id, fan_id, ppv):
            log.info(f"welcome_chatter_for_info {stamps.label} skipped (owns media) "
                     "account=%s fan=%s", account_id, fan_id)
            return "owned"
        if dry_run:
            return "dry_run"
        cells = send_ops.cells()
        if anchor is not None and not cells:
            log.warning(f"welcome_chatter_for_info {stamps.label} may already be out (started %s, never "
                        "stamped): not resent account=%s fan=%s", anchor, account_id, fan_id)
            return "uncertain"
        replay_only = revalidate is not None and anchor is not None and await asyncio.to_thread(
            send_ops.started_automated, account_id, _CLOSING_KIND, str(fan_id), stamps.anchor(anchor))
        eligible = True
        if hold is not None and not replay_only:
            await hold()
        if revalidate is not None and not replay_only:
            eligible = await revalidate()
        else:
            await dm_rate.turn(account_id)
        if await reply_stop(account_id, fan_id, anchor_at):
            dm_rate.release(account_id)
            return "stopped"
        await check_turn()
        if not await stamps.still_due() or (revalidate is None and await _owns(account_id, fan_id, ppv)):
            return "ineligible"
        if not eligible:
            await stamps.start(None, None)
            return "stale_payload"
        if anchor is None:
            anchor = datetime.utcnow()
            await stamps.start(anchor, ppv, tries=ppv.tries)
            try:
                await check_turn()
            except (Exception, asyncio.CancelledError):
                await stamps.start(None, None)
                raise

        replay_expired = SendDispatchExpired("replayed payload needs fresh eligibility check")

        def send():
            if replay_only:
                raise replay_expired
            with send_ops.reply_guard(account_id, _CLOSING_KIND, fan_id, anchor_at):
                return client.send_message(fan_id, ppv.text, media_files=list(ppv.media_ids),
                                           price=ppv.price_cents / 100)
        try:
            unsent = False
            if cells:
                result, stamps.replayed = await _dispatch_closing_ppv(account_id, fan_id, ppv,
                                                                      stamps.anchor(anchor), send)
            else:
                result = await asyncio.to_thread(send)
        except Exception as e:
            if replay_expired in send_ops._causes(e):
                return "unsent"
            if send_ops.refusal_reason(e) == "reply_control":
                await stamps.start(anchor if cells else None, ppv, tries=ppv.tries)
                return "stopped"
            if send_ops.surely_unsent(e):
                unsent, tries = True, ppv.tries + 1
                ended = _rejected_for_good(e) or tries >= _CLOSE_TRIES
                if ended:
                    log.warning(f"welcome_chatter_for_info {stamps.label} given up after %d tries "
                                "account=%s fan=%s", tries, account_id, fan_id)
                    await stamps.start(None, None)
                else:
                    await stamps.start(anchor if cells else None, ppv, tries=tries)
            raise
        msg_id = result.get("id") if isinstance(result, dict) else None
        if not msg_id and not send_ops.is_reconciled(result):
            log.warning(f"welcome_chatter_for_info {stamps.label} returned no id "
                        "account=%s fan=%s", account_id, fan_id)
            return "failed"
        # Stamp and arm record in one commit: the send is on the wire, never a second closing PPV.
        now = datetime.utcnow()
        reconciled = send_ops.is_reconciled(result)
        await stamps.done(now, None if reconciled else msg_id, ppv)
        if reconciled:
            return "already"
        await write_outbound_attribution(
            account_id=account_id,
            fan_id=int(fan_id),
            message_id=int(msg_id),
            sent_by_employee_id=None,
            automation_kind=_PURPOSE,
            body=str(result.get("text") or ppv.text),
            price_cents=ppv.price_cents,
            created_at=ax._parse_iso(result.get("createdAt")) or now,
            emit_live=True,
        )
        log.info(f"welcome_chatter_for_info {stamps.label} sent account=%s fan=%s "
                 "media=%d price_cents=%d", account_id, fan_id,
                 len(ppv.media_ids), ppv.price_cents)
        return "sent"
    except (_TurnLost, run_slot.SlotLost):
        raise
    except Exception as e:
        if send_ops.refusal_reason(e):
            raise
        log.warning(f"welcome_chatter_for_info {stamps.label} failed account=%s fan=%s",
                    account_id, fan_id, exc_info=True)
        return "unsent" if unsent and not ended else "failed"


async def _maybe_push_nickname(client, account_id: str, fan_id: int, f: Fan) -> None:
    nick = build_structured_nickname(f)
    if nick and nick != (f.custom_nickname or ""):
        await push_nick_and_notes(client, account_id, fan_id, nick=nick)
        f.custom_nickname = nick


def _asked_after(key: str, asked: set[str]) -> list[str]:
    return sorted(asked | {key if key not in asked else f"{key}:2"})


async def _bump_attempt(account_id: str, fan_id: int, now: datetime) -> None:
    async with get_session() as s:
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=str(account_id), fan_id=int(fan_id),
                    turn_counter=1, updated_at=now)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"turn_counter": Fan.turn_counter + 1, "updated_at": now},
            )
        )


async def _load_profiles(account_id: str, fan_ids) -> dict[int, FanProfile]:
    ids = [int(x) for x in fan_ids]
    if not ids:
        return {}
    async with get_session() as s:
        rows = (await s.execute(
            select(FanProfile).where(FanProfile.account_id == str(account_id),
                                     FanProfile.fan_id.in_(ids))
        )).scalars().all()
        s.expunge_all()
    return {int(r.fan_id): r for r in rows}


async def _mark_reply_sent(account_id: str, fan_id: int, now: datetime) -> None:
    async with get_session() as s:
        await s.execute(
            update(Fan)
            .where(Fan.account_id == str(account_id), Fan.fan_id == int(fan_id))
            .values(last_message_sent_at=now, updated_at=now)
        )


async def _maybe_refresh_profile(account_id: str, fan_id: int, fan_msg_n: int,
                                 now: datetime) -> bool:
    try:
        async with get_session() as s:
            prof = (await s.execute(
                select(FanProfile.message_count_at_gen, FanProfile.last_generated_at)
                .where(FanProfile.account_id == str(account_id),
                       FanProfile.fan_id == int(fan_id))
            )).first()
            fresh_after, volume_cap = await gen_info.fan_cadence_knobs(
                s, account_id, fan_id, now)
        prev_count = int(prof.message_count_at_gen) if prof is not None else None
        last_gen_at = prof.last_generated_at if prof is not None else None
        if not gen_info.profile_is_stale(prev_count, last_gen_at, fan_msg_n, now,
                                         fresh_after=fresh_after, volume_cap=volume_cap):
            return False
        async with get_session() as s:
            pending = (await s.execute(
                select(ScheduledJob.id)
                .where(ScheduledJob.account_id == str(account_id),
                       ScheduledJob.kind == "gen_info",
                       ScheduledJob.status.in_(("pending", "running")),
                       ScheduledJob.payload_json.like(f"%[{int(fan_id)}]%"))
                .limit(1)
            )).first()
        # Don't stack a second regen when one is already queued for this fan.
        if pending is not None:
            return False
        await ax.enqueue_job(account_id, "gen_info",
                             payload={"refill_ids": [int(fan_id)]})
        return True
    except Exception:
        log.debug("welcome_chatter_for_info profile-refresh enqueue skipped account=%s fan=%s",
                  account_id, fan_id, exc_info=True)
        return False


def _apply_verdict(c: _Candidate, v: wcfi_decide.Verdict, snap: wcfi_decide.FanSnapshot) -> None:
    if isinstance(v, wcfi_decide.ClosePpv):
        c.close_reason, c.close_msg_n = v.reason, v.msg_n
    if isinstance(v, wcfi_decide.Ask):
        c.tease_n = snap.early_n if v.tease else None


def _snapshot_of(c: _Candidate, f: Fan | None, *, now: datetime, handoff: bool,
                 listed: bool, mid_funnel: bool, forced: bool, promo_spam: bool,
                 content_payer: bool, max_fan_messages: int,
                 closing_set: bool, settings: Settings = DEFAULTS,
                 rate: wcfi_decide.RateSnap | None = None, graduation_listed: bool = False,
                 bot_allowed: bool, rate_keys: bool, bot_quiet: bool = False) -> wcfi_decide.FanSnapshot:
    paused = muted = gather_done = closing_due = False
    early = early_n = content_n = None
    if f is not None:
        asked = wcfi_decide.asked_topics(f)
        paused = bool(f.automation_paused_until and f.automation_paused_until > now)
        muted = should_skip_muted_creator(f)
        gather_done = _gather_done(f, asked, settings)
        closing_due = (closing_set or _pending_ppv(f) is not None) and f.gather_close_at is None
        est = wcfi_early.state_of(f)
        content_n = wcfi_signals.content_at(c)
        early_n = est.get("asked_n") or content_n
        early = wcfi_early.due(c.fan_msg_n, max_fan_messages, settings, est, early_n is not None,
                               closing=closing_due and not gather_done and not wcfi_bot.lane_open(f))
    return wcfi_decide.FanSnapshot(
        listed=listed, mid_funnel=mid_funnel, forced=forced, his_turn=c.last_dir == "in",
        handoff=handoff, has_fan_row=f is not None, paused=paused, muted_creator=muted,
        promo_spam=promo_spam, content_payer=content_payer, gather_done=gather_done,
        fan_msg_n=c.fan_msg_n, max_fan_messages=max_fan_messages, closing_due=closing_due, rate=rate,
        graduation_listed=graduation_listed, opener_pending=wcfi_bot.replay_due(f),
        rated_bot=wcfi_bot.rated_lane(f, c, settings, allowed=bot_allowed, keys=rate_keys, now=now),
        minor=f is not None and not pic_rating.flagged(f)
        and pic_rating.said_minor(f, wcfi_signals.typed_words(c)),
        early=early, early_n=early_n, bot_quiet=bot_quiet,
        replies=c.welcome_replies if c.welcome_replies is not None else int(getattr(f, "turn_counter", 0) or 0),
        warmup=settings.old_fan_warmup,
        content_ask=content_n is not None)



@dataclass(frozen=True)
class _Carry:
    landed_ids: set[int | str] = field(default_factory=set)
    replans: int = 0
    settle_from: datetime | None = None

    KEYS: ClassVar = ("only_fan_ids", "landed_message_ids", "replans", "settle_from", "force_ids", "turn_handoff_ids")

    @classmethod
    def of(cls, payload: dict) -> _Carry:
        return cls(coerce_ids(payload.get("landed_message_ids")), int(payload.get("replans") or 0),
                   pic_rating.parse_iso(payload.get("settle_from")))

    def payload(self, fan_id: int, *, force: bool = False, handoff: bool = False) -> dict:
        p: dict = {"only_fan_ids": [fan_id], "replans": self.replans}
        if self.landed_ids:
            p["landed_message_ids"] = sorted(coerce_ids(self.landed_ids))
        if self.settle_from is not None:
            p["settle_from"] = self.settle_from.isoformat()
        if force:
            p["force_ids"] = [fan_id]
        if handoff:
            p["turn_handoff_ids"] = [fan_id]
        return p


@dataclass(frozen=True)
class _PayloadKnobs:
    dry_run: bool
    limit: int
    max_replies: int
    force_ids: set[int]
    only_fan_ids: set[int]
    turn_handoff_ids: set[int]
    carry: _Carry

    @classmethod
    def of(cls, payload: dict) -> _PayloadKnobs:
        dry_run = bool(payload.get("dry_run"))
        limit = int(payload.get("limit") or _DEFAULT_LIMIT)
        max_replies = int(payload.get("max_replies") or _DEFAULT_MAX_REPLIES)
        force_ids = coerce_ids(payload.get("force_ids"))
        only_fan_ids = coerce_ids(payload.get("only_fan_ids"))
        turn_handoff_ids = coerce_ids(payload.get("turn_handoff_ids"))
        return cls(dry_run=dry_run, limit=limit, max_replies=max_replies,
                   force_ids=force_ids, only_fan_ids=only_fan_ids,
                   turn_handoff_ids=turn_handoff_ids, carry=_Carry.of(payload))


@dataclass(frozen=True)
class _RunConfig(_PayloadKnobs):
    account_id: str
    model: str
    llm_capped: bool
    typing_wpm: float
    typing_indicator: bool
    style_on: bool
    consistency_on: bool
    typo_on: bool
    nonnative_on: bool
    spacing_on: bool
    factground_on: bool
    painful_on: bool
    sticker_cfg: cat_stickers.StickerConfig
    account_lang: str
    voice_blocks: _voice.VoiceBlocks
    fan_address: str
    strip_emoji_on: bool
    max_bubbles: int
    persona: str
    clock_tz: int | None
    day: _daylog.Day
    banned_words: list[str]
    banned_mode: str
    blacklist: set[int]
    skip_list: dict[int, tuple[str | None, datetime]]
    max_fan_messages: int
    closing: _ClosingPPV | None
    offers: list[wcfi_offers.Offer]
    closing_prices: list[int]
    bundle_counts: tuple[int, int]
    mid_funnel_fans: set[int]
    promo_spam: set[int]
    guardrail: str
    of_word_list: bool
    settings: Settings
    rate_on: bool
    rule_id: int | None
    closing_price: int = _CLOSING_PPV_DEFAULT_PRICE_CENTS
    closing_text: str = _CLOSING_PPV_DEFAULT_TEXT
    rate_keys: bool = False
    bot_on: bool = False
    bot_blocked_why: wcfi_bot.BlockWhy | None = None
    all_folders: bool = False

    @property
    def bot_blocked(self) -> bool:
        return self.bot_blocked_why is not None


async def _load_run_config(account_id: str, payload: dict, knobs: _PayloadKnobs, *,
                           model: str, llm_capped: bool, generate_day_log: bool = True,
                           inherit_rule_settings: bool = True,
                           resolved_rule: tuple[dict, int | None] | None = None) -> _RunConfig:
    typing_wpm = await load_typing_wpm(account_id)
    typing_indicator = await load_typing_indicator(account_id)
    style_on = (await load_style_flags(account_id))[_PURPOSE]
    consistency_on = (await load_consistency_flags(account_id))[_PURPOSE]
    typo_on = (await load_typo_flags(account_id))[_PURPOSE]
    nonnative_on = (await load_nonnative_flags(account_id))[_PURPOSE]
    spacing_on = (await load_spacing_flags(account_id))[_PURPOSE]
    factground_on = await load_factground_flag(account_id)
    painful_on = await load_painful_texting_flag(account_id)
    sticker_cfg = await cat_stickers.load_cat_sticker_config(account_id)
    account_lang = await _language.load_account_language(account_id)
    voice_blocks = await load_voice_blocks(account_id)
    strip_emoji_on = await load_strip_emojis(account_id)
    max_bubbles = STYLE_MAX_BUBBLES
    persona = await _load_persona(account_id)
    clock_tz = await load_clock_tz(account_id)
    day = _daylog.NO_DAY
    if not llm_capped:
        day = await _daylog.load_day(account_id, model=model, purpose=_PURPOSE, clock_tz=clock_tz,
                                     generate=generate_day_log)
    banned_words, banned_mode = await load_banned_words(account_id)
    blacklist, skip_list = await _load_stop_lists(account_id)
    rule_settings, rule_id = resolved_rule or await _load_rule_settings(
        account_id, payload, inherit_rule_settings=inherit_rule_settings)
    max_fan_messages = _cutoff_of(rule_settings)
    closing = _closing_ppv_of(rule_settings)
    settings = Settings.from_steps(rule_settings)
    if platforms.for_account(account_id) is not platforms.ONLYFANS:
        settings = replace(settings, rich_rate_on=False)
    mid_funnel_fans = await _load_mid_funnel_fans(account_id)
    promo_spam = await load_promo_spam_ids(account_id, fan_ids=knobs.only_fan_ids or None)
    all_folders = rule_settings.get("closing_all_folders") is True
    close_configured = (closing is not None or bool(rule_settings.get("closing_offers"))
                        or "closing_ppv_price_cents" in rule_settings)
    offers = wcfi_offers.offers_of(rule_settings.get("closing_offers")) or (
        await wcfi_bundle.auto_offers(account_id) if all_folders and close_configured else [])
    closing_on = closing is not None or bool(offers)
    allow_arms = rule_id is not None or not inherit_rule_settings
    rate_keys = allow_arms and await pic_rating.keys_ready(account_id)
    guardrail = account_guardrail(account_id)
    if rate_keys:
        await wcfi_bot.fill_forbids_ai(account_id, persona, guardrail)
    return _RunConfig(
        **vars(knobs), account_id=account_id, model=model, llm_capped=llm_capped,
        typing_wpm=typing_wpm, typing_indicator=typing_indicator, style_on=style_on,
        consistency_on=consistency_on, typo_on=typo_on, nonnative_on=nonnative_on,
        spacing_on=spacing_on, factground_on=factground_on, painful_on=painful_on,
        sticker_cfg=sticker_cfg, account_lang=account_lang, voice_blocks=voice_blocks,
        fan_address=await load_fan_address(account_id),
        strip_emoji_on=strip_emoji_on, max_bubbles=max_bubbles, persona=persona,
        clock_tz=clock_tz, day=day, banned_words=banned_words, banned_mode=banned_mode,
        blacklist=blacklist, skip_list=skip_list, max_fan_messages=max_fan_messages,
        closing=closing, offers=offers,
        closing_prices=wcfi_offers.prices_of(rule_settings.get("closing_prices", wcfi_offers.DEFAULT_PRICES)),
        bundle_counts=wcfi_bundle.counts_of(rule_settings) if allow_arms else (0, 0),
        mid_funnel_fans=mid_funnel_fans, promo_spam=promo_spam,
        guardrail=guardrail, of_word_list=platforms.of_word_list(account_id),
        settings=settings, rate_on=settings.rate_pic and closing_on and rate_keys, rule_id=rule_id,
        closing_price=_closing_price_of(rule_settings), closing_text=_closing_text_of(rule_settings),
        rate_keys=rate_keys, bot_on=rate_keys and settings.bot_opener_pct > 0,
        bot_blocked_why=wcfi_bot.forbids_ai_why(account_id, persona, guardrail, keys=rate_keys), all_folders=all_folders)


_TurnLoss = Literal["double_text", "operator_replied", "rule_disabled", "paid", "media_withheld"]


TurnKind = Literal["sent", "dry_run", "cooldown", "locked", "mid_funnel", "closing_cut", "closing_preview",
                   "graduated", "generate_failed", "empty", "echo", "banned", "send_failed",
                   "no_id", "sticker_failed", "no_anchor", "refused", "rate_wait", "rate_asked", "rated",
                   "rate_flagged", "rate_reasked", "rate_pic_reasked", "rated_nopic", "rerated", "bot_opener",
                   "rated_capped", "settle", "fan_stop", _TurnLoss]


@dataclass
class TurnOutcome:
    kind: TurnKind = "sent"
    replies_sent: int = 0
    stickers_sent: int = 0
    closing_ppvs_sent: int = 0
    newly_skiplisted: int = 0
    skipped_listed: int = 0
    skipped_locked: int = 0
    skipped_cooldown: int = 0
    skipped_banned: int = 0
    errors: int = 0
    refused: str | None = None


def _fold(tally: Counter, skips: Counter, out: TurnOutcome) -> None:
    tally["replies_sent"] += out.replies_sent
    tally["stickers_sent"] += out.stickers_sent
    tally["closing_ppvs_sent"] += out.closing_ppvs_sent
    tally["skipped_locked"] += out.skipped_locked
    tally["skipped_cooldown"] += out.skipped_cooldown
    tally["skipped_banned"] += out.skipped_banned
    tally["errors"] += out.errors
    skips["newly_skiplisted"] += out.newly_skiplisted
    skips["skipped_listed"] += out.skipped_listed


async def _record_send(account_id: str, fan_id: int, msg_id: int | str, result: dict,
                       body: str) -> None:
    await write_outbound_attribution(
        account_id=account_id,
        fan_id=int(fan_id),
        message_id=int(msg_id),
        sent_by_employee_id=None,
        automation_kind=_PURPOSE,
        body=str(result.get("text") or body),
        price_cents=0,
        created_at=ax._parse_iso(result.get("createdAt")) or datetime.utcnow(),
        emit_live=True,
    )


@dataclass
class _Turn:
    cfg: _RunConfig
    c: _Candidate
    client: Any
    profile: FanProfile | None
    now: datetime
    out: TurnOutcome
    f: Fan
    sent_ok: bool = False
    t0: float = 0.0
    began_at: datetime | None = None
    info: Info | None = None
    extract_ran: bool = False
    emoji: str | None = None
    sent_ids: set[int | str] = field(default_factory=set)
    last_sent: str = ""
    gif_ids: set[int | str] = field(default_factory=set)
    close_outcome: str | None = None
    arm: str | None = None
    sell: tuple[wcfi_sell.SellPlan, int] | None = None
    minor: bool | None = None


def _gather_lane(t: _Turn, asked: set[str]) -> tuple[bool, _openers.Opener | None]:
    if t.c.fan_id in t.cfg.force_ids or not _gather_done(t.f, asked, t.cfg.settings):
        return False, None
    opener = _openers.next_for(t.f, t.profile)
    return opener is None, opener


def _closing_set(cfg: _RunConfig) -> bool:
    return cfg.closing is not None or bool(cfg.offers)


async def _prep_offer(account_id: str, c: _Candidate, f, settings, *, keys: bool, paid: bool | None) -> None:
    c.ppv_ctx = wcfi_react.context(f, settings, paid=bool(paid))
    sig = wcfi_signals.answer(c)
    _build_offer(account_id, c, f, settings, keys=keys, sig=sig)
    c.nudge_pct = wcfi_rate.nudge_pct(f, settings, keys=keys, sig=sig)


def _build_offer(account_id: str, c: _Candidate, f, settings, *, keys: bool, sig) -> None:
    c.offer = wcfi_rate.offer(account_id, f, wcfi_bot.his_turn(c), settings, keys=keys, sig=sig)


async def _scene_due(t: _Turn) -> None:
    if not t.cfg.rate_keys:
        return
    await wcfi_personal_ask.ready(t.cfg.account_id, t.f, t.cfg.settings)
    if t.c.offer is not None:
        _build_offer(t.cfg.account_id, t.c, t.f, t.cfg.settings, keys=True, sig=wcfi_signals.answer(t.c))


def _ppv_parts(ppv: _ClosingPPV | None) -> list[dict]:
    return [] if ppv is None else [{"media_files": ppv.media_ids, "price": ppv.price_cents / 100}]


def _closing_parts(t: _Turn) -> list[dict]:
    if t.f.gather_close_at is not None:
        return []
    if ppv := _pending_ppv(t.f):
        return _ppv_parts(ppv)
    if t.cfg.offers:
        return list(_OFFER_PROBE)
    return _ppv_parts(t.cfg.closing)


_OFFER_PROBE = ({"media_files": [0], "price": extras.PRICE_MIN_CENTS / 100},)
_OFFER_THREAD = 30


def _likes(f: Fan) -> str:
    return " and ".join(k for k, on in (("boobs", f.likes_boobs), ("ass", f.likes_ass)) if on)


class _OfferUnavailable(Exception):
    pass


async def _ask_offer(cfg: _RunConfig, c: _Candidate, f: Fan) -> tuple[int | None, str]:
    from . import _info_jev as ij
    thread = [{"from": "fan" if d == "in" else "her", "text": b} for d, b in c.messages[-_OFFER_THREAD:] if b]
    facts = {"fetishes": str(f.fetishes or "").strip()[:200], "likes": _likes(f)}
    try:
        idx, choice, p = await run_slot.freed(
            ij.pick_offer(thread, facts, [o.label for o in cfg.offers], cfg.account_id, timeout_s=ij.TIMEOUT_S),
            budget_s=INLINE_MAX_S)
    except run_slot.SlotLost:
        raise
    except Exception as e:
        log.info("welcome_chatter_for_info offer jev skipped account=%s fan=%s: %s", cfg.account_id, c.fan_id, e)
        raise _OfferUnavailable from e
    if idx is None:
        return None, f"Jev {choice} ({p:.2f})"
    return idx, f"Jev {cfg.offers[idx].label} ({p:.2f})"


async def _minor_at_close(t: _Turn) -> bool:
    if t.minor is None:
        t.minor = pic_rating.recorded_minor(t.f) or await wcfi_rate.minor_before_rating(
            t, pic_rating.STATE_KEY, None, due=True)
    return t.minor or pic_rating.recorded_minor(t.f)


async def _flag_minor_at_close(t: _Turn) -> bool:
    if not await _minor_at_close(t):
        return False
    await wcfi_rate.flag(t, pic_rating.STATE_KEY, pic_rating.FLAGGED_MINOR)
    return True


async def _closing_for(t: _Turn) -> _ClosingPPV | None:
    if (held := _pending_ppv(t.f)) is not None:
        return held
    cfg = t.cfg
    if not cfg.offers:
        return await _standard_ppv(t, "no offers: standard")
    try:
        idx, why = await _ask_offer(cfg, t.c, t.f)
    except _OfferUnavailable:
        if cfg.dry_run:
            raise
        tries = int(fan_state(t.f, wcfi_offers.PENDING_KEY).get("offer_tries") or 0) + 1
        await wcfi_rate.save(t, {"offer_tries": tries}, wcfi_offers.PENDING_KEY)
        if tries < _CLOSE_TRIES:
            raise
        return None
    lead = 0 if idx is None else idx
    if idx is None:
        why += ", first offer leads"
    if sum(cfg.bundle_counts):
        ppv, why = await _bundle_ppv(t, lead, why)
        if ppv:
            return ppv
        why += ", too few tease items for a bundle"
    return await _below_bundle(t, lead, why)


async def _below_bundle(t: _Turn, lead: int, why: str) -> _ClosingPPV | None:
    cfg, std = t.cfg, t.cfg.closing
    price = std.price_cents if std else cfg.closing_price
    order = [lead] + ([i for i in range(len(cfg.offers)) if i != lead] if std is None else [])
    for i in order:
        if ppv := await _offer_ppv(t, i, price, why if i == lead else why + ", no standard: first offer with items"):
            return ppv
        if i == lead:
            why += ", nothing in it left to send him"
    return await _standard_ppv(t, why + ": standard")


async def _standard_ppv(t: _Turn, why: str) -> _ClosingPPV | None:
    std = t.cfg.closing
    return None if std is None else _ClosingPPV(await _head(t), std.media_ids, std.price_cents, None, why)


async def _head(t: _Turn, o: wcfi_offers.Offer | None = None) -> str:
    cfg = t.cfg
    if cfg.settings.personal_caption_on:
        kw = {"account_id": cfg.account_id, "fan_id": t.c.fan_id, "banned_words": cfg.banned_words,
              "v": cfg.voice_blocks}
        lang = _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
        if mine := (await wcfi_caption.from_chat(t.c.messages, model=cfg.model, lang=lang, **kw)
                    or await wcfi_caption.personal(t.f, **kw)):
            return mine
    return (o.caption if o else "") or cfg.closing_text


async def _offer_ppv(t: _Turn, idx: int, price: int, why: str) -> _ClosingPPV | None:
    o = t.cfg.offers[idx]
    media = await wcfi_offers.offer_media(t.cfg.account_id, t.c.fan_id, o.refs, o.explicit)
    if not media:
        return None
    return _ClosingPPV(await _head(t, o), media, price, o.label, why, tiers=wcfi_bundle.tiers_of(o.explicit))


async def _bundle_ppv(t: _Turn, lead: int, why: str) -> tuple[_ClosingPPV | None, str]:
    cfg, f, fan_id = t.cfg, t.f, t.c.fan_id
    vault = (await wcfi_bundle.vault_pool(cfg.account_id)).items if cfg.all_folders else None
    b, info = await wcfi_bundle.assemble(cfg.account_id, fan_id, cfg.offers, lead, *cfg.bundle_counts, vault)
    if info is not None:
        why += f", lead: {info}"
    if b is None:
        return None, why
    lang = _language.resolve_language(cfg.account_lang, getattr(f, "language", None))
    him = wcfi_bundle.him_lines(str(f.real_name or "").strip(), str(f.fetishes or "").strip(), _likes(f))
    explicit = cfg.offers[lead].explicit and b.explicit
    lines, how = await wcfi_bundle.teaser_lines(
        cfg.account_id, fan_id, cfg.model, b.notes, him, banned_words=cfg.banned_words,
        restrict_lang=lang if cfg.of_word_list else None, v=_voice.in_lang(cfg.voice_blocks, lang),
        explicit=explicit)
    if how == "writer" and cfg.typo_on:
        lines = await apply_typo_throttle(
            cfg.account_id, fan_id, lines, random.Random(f"{fan_id}:{lines}"), lang=lang,
            max_bubbles=len(lines), state=_typo_state(cfg))
    counts = (len(b.photos), len(b.videos))
    std = cfg.closing
    price = wcfi_offers.price_arm(cfg.closing_prices, fan_id) or (
        std.price_cents if std else cfg.closing_price)
    o = cfg.offers[lead]
    head = await _head(t, None if b.topped else o)
    return _ClosingPPV(wcfi_bundle.render(head, *counts, lines), b.media_ids, price, o.label,
                       f"{why}, bundle {counts[0]} pics + {counts[1]} vids{', topped up' * b.topped}, caption {how}",
                       counts, tiers=b.tiers, wide=list(b.wide), explicit=explicit and how == "writer"), why


def _bundle_recheck(t: _Turn, ppv: _ClosingPPV, *,
                    exclude_message_ids: Collection[int] = ()) -> Callable[[], Awaitable[bool]] | None:
    if ppv.bundle is None and ppv.offer is None:
        return None
    aid, fid = t.cfg.account_id, t.c.fan_id

    async def revalidate() -> bool:
        await dm_rate.turn(aid)
        await _check_turn(t, media=True)
        if ppv.explicit and not (any(o.label == ppv.offer and o.explicit for o in t.cfg.offers)
                                 and await wcfi_bundle.still_explicit(aid, ppv.media_ids)):
            return False
        return not await _owns(aid, fid, ppv) and await wcfi_bundle.still_eligible(
            aid, fid, ppv.media_ids, tiers=ppv.tiers, wide=ppv.wide, exclude_message_ids=exclude_message_ids)

    return revalidate


async def _close_with_ppv(t: _Turn, ppv: _ClosingPPV | None, reason: wcfi_decide.CloseReason,
                          msg_n: int) -> str | None:
    if ppv is None:
        return None
    sell = wcfi_sell.plan(t, ppv)
    stamps = _CloseStamps(t.cfg.account_id, t.c.fan_id, wcfi_rate.close_state(t.cfg, reason), sell, reason=reason,
                          msg_n=msg_n)
    aid, fid = t.cfg.account_id, t.c.fan_id
    outcome = await _send_closing_ppv(t.client, aid, fid, ppv, dry_run=t.cfg.dry_run,
                                      check_turn=lambda: _check_turn(t, media=True), stamps=stamps,
                                      revalidate=_bundle_recheck(t, ppv),
                                      anchor_at=t.c.last_in_at,
                                      hold=lambda: _hold_turn(t, typing_delay_seconds(_strip_html(ppv.text),
                                                                                      t.cfg.typing_wpm), 0.0))
    if outcome == "stale_payload":
        lead = next((i for i, o in enumerate(t.cfg.offers) if o.label == ppv.offer), None)
        nxt = (await _below_bundle(t, lead, f"{ppv.why}, held bundle no longer eligible")
               if ppv.bundle is not None and lead is not None
               else await _standard_ppv(t, f"{ppv.why}, held PPV no longer eligible: standard"))
        if nxt is not None:
            if refusal := burst_refusal(t.cfg.account_id, t.c.fan_id, _ppv_parts(nxt)):
                t.out.kind, t.out.refused = "refused", refusal
                return "unsent"
            return await _close_with_ppv(t, nxt, reason, msg_n)
        outcome = "ineligible"
    t.close_outcome = outcome
    if outcome == "stopped":
        t.out.kind = "reply_control"
        return outcome
    if outcome == "unsent":
        t.out.kind = "send_failed"
        t.out.errors += 1
        if not t.cfg.dry_run:
            with contextlib.suppress(Exception):
                await ax.start_fan_cooldown(t.cfg.account_id, t.c.fan_id, cooldown_s=int(_NOID_PAUSE.total_seconds()))
    elif outcome == "dry_run" and t.out.kind != "closing_cut":
        t.out.kind = "closing_preview"
    if outcome in ("dry_run", "sent"):
        t.out.closing_ppvs_sent += 1
        t.out.replies_sent += 1
    if outcome == "sent":
        t.sent_ok = True
        if stamps.msg_id:
            t.sent_ids.add(int(stamps.msg_id))
            if not stamps.replayed:
                t.sell = (sell, int(stamps.msg_id))
        await _mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
    return outcome


def _recent_open(f: Fan, settings: Settings) -> bool:
    return "recent_events" in settings.ask_order and not nonempty(getattr(f, "recent_events", None))


def _talk(cfg: _RunConfig) -> tuple[str, ...]:
    return ("asks_her_day", "states_self_fact", *(("asks_about_her",) if cfg.consistency_on else ()))


async def _ask_jev(cfg: _RunConfig, c: _Candidate, f: Fan, asked: set[str]):
    from . import _info_jev as ij
    i, her, run, prior = _bounded_turn(c)
    if not run:
        return None
    offered = ij.fields_of_keys([k for k, _ in _questions_still_needed(f, asked, cfg.settings)])
    thread = [{"from": "fan" if d == "in" else "her", "text": b[:MSG_CLIP]}
              for d, b in c.messages[max(0, i - prior):i] if b]
    st = ij.state({"fan_new_messages": run, "thread": thread, "her_last_line": her or "none"},
                  ij.asked_counts(asked, offered), offered)
    gif = _gifs_on(cfg)
    try:
        return await run_slot.freed(ij.ask(st, cfg.account_id, offered, timeout_s=ij.TIMEOUT_S,
                                           kind=cfg.settings.pace_on or gif, recent=_recent_open(f, cfg.settings),
                                           gif=gif, talk=_talk(cfg)),
                                    budget_s=INLINE_MAX_S)
    except ij.GateError as e:
        log.info("welcome_chatter_for_info jev skipped account=%s fan=%s: %s", cfg.account_id, c.fan_id, e)
        return None


def _pick_key(t: _Turn, asked: set[str]) -> str | None:
    if t.info is None or t.info.pick is None:
        return None
    from . import _info_jev as ij
    return ij.key_of_field(t.info.pick, [k for k, _ in _questions_still_needed(t.f, asked, t.cfg.settings)])


async def _turn_fill_facts(t: _Turn, *, save: bool = True, purpose: str = _PURPOSE) -> str | None:
    t.info = await _ask_jev(t.cfg, t.c, t.f, wcfi_decide.asked_topics(t.f))
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    prior = {}
    gate = _extract_gate(t.f, t.c, t.info)
    if gate is None:
        return None
    cand, tail = gate
    self_fact = _said(t.info, "states_self_fact", SELF_FACT_BAR)
    t.extract_ran = _extract_worthwhile(t.f, cand, self_fact)
    try:
        updates = await _extract_facts(account_id, fan_id, t.f, cand, t.cfg.model,
                                      tail, persona=t.cfg.persona, purpose=purpose, self_fact=self_fact)
        if updates:
            prior = {key: getattr(t.f, key) for key in updates}
            for key, value in updates.items():
                setattr(t.f, key, value)
            if save:
                if (parts := _closing_parts(t)) and _gather_lane(t, wcfi_decide.asked_topics(t.f))[0]:
                    if await _minor_at_close(t):
                        return None
                    if reason := burst_refusal(account_id, fan_id, parts):
                        return reason
                await _save_extracted_facts(account_id, fan_id, updates)
    except LLMCapExceeded:
        log.warning("welcome_chatter_for_info LLM cap reached (extract) account=%s — stopping",
                    account_id)
        raise
    except llm_client.LLMKeyError:
        raise
    except run_slot.SlotLost:
        raise
    except Exception:
        for key, value in prior.items():
            setattr(t.f, key, value)
        log.debug("welcome_chatter_for_info fact-extract failed account=%s fan=%s",
                  account_id, fan_id, exc_info=True)
    return None


async def _turn_push_nickname(t: _Turn) -> None:
    if t.cfg.dry_run:
        return
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    try:
        await _maybe_push_nickname(t.client, account_id, fan_id, t.f)
    except Exception:
        log.debug("welcome_chatter_for_info nick push failed account=%s fan=%s",
                  account_id, fan_id, exc_info=True)


async def _after_close(t: _Turn, reason: str) -> bool:
    aid, fid = t.cfg.account_id, t.c.fan_id
    if entered := await wcfi_rate.enter(t):
        await _push_notes(t.client, aid, fid, t.f)
    else:
        if reason == "info":
            await _graduate(t.client, aid, fid, t.f)
            t.out.kind = "graduated"
        else:
            await _skip_and_collect(aid, fid, reason)
        t.out.newly_skiplisted += 1
    await wcfi_sell.send(t)
    return entered


async def _cut_close(t: _Turn, reason: wcfi_decide.CloseReason, msg_n: int) -> TurnOutcome:
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    t.out.kind = "closing_cut"
    ppv = await _closing_for(t)
    if ppv is not None and (refusal := burst_refusal(account_id, fan_id, _ppv_parts(ppv))):
        t.out.kind, t.out.refused = "refused", refusal
        return t.out
    outcome = await _close_with_ppv(t, ppv, reason, msg_n)
    if not t.cfg.dry_run and outcome not in ("unsent", "stopped"):
        await _after_close(t, reason)
    return t.out


async def _turn_finish_lane(t: _Turn) -> None:
    if (parts := _closing_parts(t)) and (reason := burst_refusal(t.cfg.account_id, t.c.fan_id, parts)):
        t.out.kind, t.out.refused = "refused", reason
        return
    ppv = None if t.f.gather_close_at is not None else (
        _pending_ppv(t.f) or (await _closing_for(t) if _closing_set(t.cfg) else None))
    if ppv is not None and (reason := burst_refusal(t.cfg.account_id, t.c.fan_id, _ppv_parts(ppv))):
        t.out.kind, t.out.refused = "refused", reason
        return
    await _turn_push_nickname(t)
    outcome = await _close_with_ppv(t, ppv, "info", t.c.fan_msg_n)
    if t.cfg.dry_run or outcome in ("unsent", "stopped"):
        return
    await _after_close(t, "info")


def _gifs_on(cfg: _RunConfig) -> bool:
    return cfg.sticker_cfg.enabled and cfg.settings.gifs_on


def _turn_seed(t: _Turn) -> str:
    return f"{t.cfg.account_id}:{t.c.fan_id}:{t.c.last_in_id}:{t.c.last_body}"


GIF_KEY = "wcfi_gif"
GIF_UPSET_BAR = 0.53
GIF_SEXT_BAR = 0.35


def gif_count(f: Fan | None) -> int:
    st = fan_state(f, GIF_KEY)
    n = st.get("n")
    return n if isinstance(n, int) and n >= 0 else int(bool(st.get("sent_at")))


def last_gif_tag(f: Fan | None) -> str | None:
    return fan_state(f, GIF_KEY).get("tag") or None


def _fan_turn_text(c: _Candidate) -> str:
    return " ".join(wcfi_bot.turn_texts(wcfi_bot.his_turn(c)))


def gif_blocked(t: _Turn, opener, rating: bool) -> str | None:
    if opener is not None:
        return "opener"
    if rating:
        return "rating"
    if t.info is None:
        return None
    if t.info.kind == "sensitive":
        return "sensitive"
    if (t.info.upset_now or 0.0) >= GIF_UPSET_BAR:
        return "upset"
    if (t.info.sexual_now or 0.0) >= GIF_SEXT_BAR:
        return "sext"
    return None


GifMode = Literal["skip", "held", "force", "force_solo"]


def ladder_gif(*, sent_n: int, ladder: tuple[float, ...], fits: float | None, fan_id: int,
               reply_n: int, only_pct: int) -> tuple[GifMode, str]:
    if sent_n >= len(ladder):
        return "skip", f"ladder done, {sent_n} sent"
    n, need = sent_n + 1, ladder[sent_n]
    if fits is None:
        return "skip", "no Jev"
    if fits < need:
        return "held", f"#{n} needs {need:.2f}, fits {fits:.2f}"
    why = f"#{n}, Jev fits {fits:.2f} ≥ {need:.2f}"
    if sent_n and wcfi_settings.pct_hit(only_pct, f"gifonly:{fan_id}:{reply_n}"):
        return "force_solo", why
    return "force", why


def _turn_gif_mode(t: _Turn, opener) -> tuple[GifMode, str]:
    cfg, info, s = t.cfg, t.info, t.cfg.settings
    if not cfg.sticker_cfg.enabled:
        return "skip", "account GIFs off"
    if not s.gifs_on:
        return "skip", "GIFs off"
    rating = t.c.rate is not None or wcfi_bot.waiting_for_rating(t.f)
    if (blocked := gif_blocked(t, opener, rating)) is not None:
        return "skip", blocked
    mode, why = ladder_gif(sent_n=gif_count(t.f), ladder=s.gif_ladder,
                           fits=None if info is None else info.gif_fits, fan_id=t.c.fan_id,
                           reply_n=int(t.f.turn_counter or 0) + 1, only_pct=s.gif_only_pct)
    if mode in ("skip", "held"):
        return mode, why
    if cat_stickers.cooldown_active(cfg.account_id, t.c.fan_id, gap_min=cfg.sticker_cfg.gap_min):
        return "held", f"{why}, gap"
    if not wcfi_settings.pct_hit(s.gif_pct, f"gifpct:{_turn_seed(t)}"):
        return "held", f"{why}, {s.gif_pct}% roll lost"
    if mode == "force_solo" and "?" in _fan_turn_text(t.c):
        return "force", why
    return mode, why


def gif_mode_when_asking(mode: GifMode, presented) -> GifMode:
    if not presented:
        return mode
    return "force" if mode == "force_solo" else mode


def _marker_only(raw: str) -> str | None:
    clean, tag = cat_stickers.parse_marker(raw)
    return tag if tag is not None and not clean else None


async def _turn_generate(t: _Turn, asked: set, opener, fan_lang: str, sticker_mode: str,
                         purpose: str = _PURPOSE, turn_instruction: str | None = None) -> tuple[str, list[str]] | None:
    cfg, c = t.cfg, t.c
    pick = _pick_key(t, asked)
    same_ask_seed = random.random()

    def build(mode: str):
        return _build_messages(
            cfg.persona, t.f, c, asked, cfg.settings.history_tail,
            style_on=cfg.style_on, nonnative_on=cfg.nonnative_on,
            painful_on=cfg.painful_on, lang=fan_lang,
            profile=t.profile if cfg.factground_on else None,
            clock=clock_line(cfg.clock_tz),
            sticker_mode=mode,
            day=cfg.day,
            opener=opener, v=cfg.voice_blocks, guardrail=cfg.guardrail, address=cfg.fan_address,
            settings=cfg.settings, rng=random.Random(same_ask_seed), pick=pick, bot_joke=wcfi_bot.joked(t.f),
            turn_instruction=turn_instruction, asks_day=_said(t.info, "asks_her_day", DAY_ASK_BAR))

    async def write(msgs) -> str:
        res = await freed_chat(
            budget_s=INLINE_MAX_S,
            model=cfg.model,
            messages=msgs,
            purpose=purpose,
            account_id=cfg.account_id,
            fan_id=c.fan_id,
            temperature=cfg.settings.reply_temperature,
        )
        return (res.content or "").strip()

    msgs, presented = build(sticker_mode)
    try:
        raw = await write(msgs)
        if (presented or sticker_mode == "force") and (tag := _marker_only(raw)) is not None:
            log.info("welcome_chatter_for_info marker-only reply on an ask turn, retrying text-only "
                     "account=%s fan=%s", cfg.account_id, c.fan_id)
            text, _ = cat_stickers.parse_marker(await write(build("skip")[0]))
            if text:
                raw = f"{text}\nSTICKER: {tag}"
    except run_slot.SlotLost:
        raise
    except LLMCapExceeded:
        log.warning("welcome_chatter_for_info daily LLM cap reached account=%s — stopping",
                    cfg.account_id)
        raise
    except llm_client.LLMKeyError:
        raise
    except Exception:
        log.warning("welcome_chatter_for_info generate failed account=%s fan=%s",
                    cfg.account_id, c.fan_id, exc_info=True)
        t.out.kind, t.out.errors = "generate_failed", 1
        return None
    return raw, presented


def emoji_verdict(account_strips: bool, s: Settings, seed: str) -> tuple[bool, str]:
    if account_strips:
        return True, "account strips emojis"
    if not s.emojis_on:
        return True, "Remove emojis on"
    if s.emoji_pct is None:
        return False, "Remove emojis off"
    hit = wcfi_settings.pct_hit(s.emoji_pct, f"emojipct:{seed}")
    return not hit, f"{s.emoji_pct}% roll {'won' if hit else 'lost'}"


async def _turn_tag_and_finalize(t: _Turn, raw: str, sticker_mode: str, fan_lang: str = "en",
                                 purpose: str = _PURPOSE):
    cfg, account_id, fan_id = t.cfg, t.cfg.account_id, t.c.fan_id
    raw, sticker_tag = cat_stickers.parse_marker(raw)
    if sticker_mode not in cat_stickers.FORCED:
        sticker_tag = None
    else:
        if not cat_stickers.has_gifs(sticker_tag, cfg.voice_blocks.voice):
            log.info("welcome_chatter_for_info forced gif without a usable tag, using %s account=%s fan=%s",
                     cat_stickers.FALLBACK_TAG, account_id, fan_id)
            sticker_tag = cat_stickers.FALLBACK_TAG
        sticker_tag = cat_stickers.not_repeat(sticker_tag, last_gif_tag(t.f))
        if sticker_mode == "force_solo":
            raw = ""
    strip_emoji_on, why = emoji_verdict(cfg.strip_emoji_on, cfg.settings, _turn_seed(t))
    t.emoji = (f"emoji {'stripped' if strip_emoji_on else 'kept'} ({why})") if has_emoji(raw) else None
    raw, _leak = await finalize_draft(
        raw, account_id=account_id, fan_id=fan_id, purpose=purpose,
        consistency=ConsistencyCtx(
            fan=t.f, persona=cfg.persona, model=cfg.model,
            asked_about_her=_said(t.info, "asks_about_her", ABOUT_HER_BAR)) if cfg.consistency_on else None,
        strip_emoji=strip_emoji_on, v=_voice.in_lang(cfg.voice_blocks, fan_lang))
    return raw, sticker_tag


def _shape_ctx(t: _Turn, fan_lang: str, sticker_tag) -> _reply_shape.ShapeCtx:
    cfg, c, f = t.cfg, t.c, t.f
    return _reply_shape.ShapeCtx(
        seed_id=c.fan_id, max_bubbles=cfg.max_bubbles, max_chars=cfg.settings.reply_max_chars,
        lang=fan_lang, restrict_lang=fan_lang if cfg.of_word_list else None,
        echo_of=c.last_body, style_on=cfg.style_on,
        recent_out=[b for d, b in c.messages if d == "out"],
        allow_empty=sticker_tag is not None,
        banned_words=cfg.banned_words, banned_mode=cfg.banned_mode,
        nonnative_on=cfg.nonnative_on, spacing_on=cfg.spacing_on,
        name_protect=[n for n in (f.real_name, f.generated_nickname, f.of_display_name) if n],
        split="clause")


def _typo_state(cfg: _RunConfig, state: dict | None = None) -> dict | None:
    return {} if cfg.dry_run and state is None else state


async def _turn_shape(t: _Turn, raw: str, fan_lang: str, sticker_tag,
                      typo_state: dict | None = None, *, multiline: bool = False) -> list[str] | None:
    cfg, fan_id = t.cfg, t.c.fan_id
    account_id = cfg.account_id
    ctx = _shape_ctx(t, fan_lang, sticker_tag)
    shaped = (_reply_shape.shape_lines(raw.splitlines(), ctx) if multiline
              else _reply_shape.shape_parts(raw, ctx))
    if shaped.dropped_reason == "banned":
        log.warning("of_ai_chat BLOCKED reply — banned word(s) %r account=%s fan=%s",
                    banned_hit_summary(shaped.banned_hits), account_id, fan_id)
        t.out.kind, t.out.skipped_banned = "banned", 1
        return None
    if shaped.dropped_reason is not None:
        t.out.kind = shaped.dropped_reason
        if not multiline:
            log.debug("welcome_chatter_for_info dropped echo-only reply account=%s fan=%s",
                      account_id, fan_id)
            t.out.errors = 1
        return None
    if shaped.banned_hits:
        log.info("of_ai_chat masked banned word(s) %r account=%s fan=%s",
                 banned_hit_summary(shaped.banned_hits), account_id, fan_id)
    parts = ["\n".join(shaped.parts)] if multiline else shaped.parts
    if cfg.typo_on:
        protect = list(ctx.name_protect) + (list(NONNATIVE_OUTPUTS) if cfg.nonnative_on else [])
        parts = await apply_typo_throttle(
            account_id, fan_id, parts, random.Random(f"{fan_id}:{raw}"),
            protect=protect, max_bubbles=2 if multiline else cfg.max_bubbles, lang=fan_lang,
            state=_typo_state(cfg, typo_state))
    return parts


def last_out(c: _Candidate) -> str:
    return next((b for d, b in reversed(c.messages) if d == "out"), "")


def dressed(c: _Candidate, parts: list[str], settings: Settings, prev: str | None = None) -> list[str]:
    return wcfi_style.dress(parts, last_out(c) if prev is None else prev, settings.rich_rate_on)


def _turn_keys(t: _Turn) -> tuple[str, str, str]:
    anchor = f"wcfi:{t.c.fan_id}:{t.c.last_in_id}"
    return "welcome_chatter", anchor, f"{anchor}:sticker"


def _pace_live(cfg: _RunConfig) -> bool:
    return cfg.settings.pace_on and not test_mode()


def _turn_pace(t: _Turn, typing: list[float]) -> _welcome_pace.Plan:
    s = t.cfg.settings
    _, _, run = _fan_turn(t.c)
    return _welcome_pace.plan(
        " ".join(run), t.info.kind if t.info is not None else None, typing, time.monotonic() - t.t0,
        wpm=s.read_wpm, think=s.think, rng=random.Random(f"pace:{t.c.fan_id}:{t.c.last_in_id}"))


class _TurnLost(Exception):
    def __init__(self, kind: _TurnLoss):
        super().__init__(kind)
        self.kind = kind


async def _turn_loss(t: _Turn, media: bool = False) -> _TurnLoss | None:
    ev = await _turn_watch.probe(t.cfg.account_id, t.c.fan_id, t.c.last_in_key, None, t.sent_ids,
                                 operator_after=t.c.last_operator_key, turn_ids=t.c.turn_ids, purchase_after=t.now)
    verdict = _turn_watch.decide("hold", ev, _turn_watch.WELCOME, t.cfg.carry.replans)
    if verdict == _turn_watch.YIELD:
        return "operator_replied"
    if t.cfg.rule_id is not None:
        async with get_session() as s:
            if not await job_queue.rule_is_live(s, t.cfg.rule_id):
                return "rule_disabled"
    if ev.fan_money or ev.purchased:
        return "paid"
    if verdict == _turn_watch.REPLAN:
        return "double_text"
    # Owner: never a priced or media bubble after he has spoken, even past the replan cap.
    return "media_withheld" if media and ev.fan_count else None


def _turn_loss_stamp(t: _Turn) -> tuple:
    return (read_cache.stamp((Message.__tablename__,), account_id=t.cfg.account_id, fan_id=t.c.fan_id),
            read_cache.stamp((AutomationRule.__tablename__,)))


async def _settle_wait(t: _Turn) -> float | None:
    if test_mode() or t.c.last_in_key is None:
        return None
    ev = await _turn_watch.probe(t.cfg.account_id, t.c.fan_id, t.c.last_in_key, None, ())
    ev = replace(ev, fan_first_at=t.c.run_first_at or ev.fan_first_at,
                 fan_newest_at=ev.fan_newest_at or t.c.last_in_key[0])
    verdict = _turn_watch.decide("settle", ev, _turn_watch.WELCOME, 0)
    if verdict == _turn_watch.YIELD:
        raise _TurnLost("operator_replied")
    return verdict.s if isinstance(verdict, _turn_watch.Wait) else None


async def _check_turn(t: _Turn, media: bool = False) -> None:
    if loss := await _turn_loss(t, media):
        raise _TurnLost(loss)


async def _turn_bump(t: _Turn) -> None:
    if not t.cfg.dry_run:
        # Count attempts even when the fan cannot receive a reply.
        await _bump_attempt(t.cfg.account_id, t.c.fan_id, t.now)


async def _hold_turn(t: _Turn, delay: float, quiet: float,
                     stop: Callable[[], Awaitable[bool]] | None = None) -> bool:
    seen: tuple | None = None

    async def check() -> _TurnLoss | Literal["stop"] | None:
        nonlocal seen
        at = _turn_loss_stamp(t)
        if at != seen:
            if found := await _turn_loss(t):
                return found
            seen = at
        return "stop" if stop is not None and await stop() else None

    loss = await _turn_watch.watch_hold(
        hold_with_typing, t.cfg.account_id, t.c.fan_id, delay, quiet, check=check,
        typing_indicator=t.cfg.typing_indicator, clock=lambda: time.monotonic())
    if loss == "stop":
        return True
    if loss is not None:
        raise _TurnLost(loss)
    return False


async def _turn_send_bubbles(t: _Turn, parts: list[str], landed: list[int], anchor: str | None = None, *,
                             ledger: bool = False, still: Callable[[], Awaitable[bool]] | None = None,
                             stop: Callable[[], Awaitable[bool]] | None = None,
                             on_land: Callable[[], Awaitable[None]] | None = None, bump: bool = True) -> bool:
    cfg, out = t.cfg, t.out
    account_id, fan_id = cfg.account_id, t.c.fan_id
    kind, turn_anchor, _ = _turn_keys(t)
    anchor = anchor or turn_anchor
    typing = [typing_delay_seconds(_strip_html(p), cfg.typing_wpm) for p in parts]
    quiet = _turn_pace(t, typing).hold_s if parts and _pace_live(cfg) else 0.0
    parts = dressed(t.c, parts, cfg.settings)

    async def halted() -> bool:
        await _check_turn(t)
        return (still is not None and not await still()) or (stop is not None and await stop())
    for idx, part in enumerate(parts):
        if await _hold_turn(t, typing[idx], quiet if idx == 0 else 0.0, stop):
            return False
        await dm_rate.turn(account_id, release_budget_s=INLINE_MAX_S)
        if await reply_stop(account_id, fan_id, t.c.last_in_at):
            dm_rate.release(account_id)
            out.kind = "reply_control"
            return True
        if await halted():
            return False
        if idx == 0 and bump:
            await _turn_bump(t)
            if await halted():
                return False
        try:
            result = await asyncio.to_thread(lambda p=part, i=idx: send_ops.automated_sync(
                account_id, kind, fan_id, anchor,
                lambda: t.client.send_message(fan_id, p), part=i, ledger=ledger,
                inbound_at=t.c.last_in_at))
        except Exception as e:
            if send_ops.refusal_reason(e):
                raise
            out.errors += 1
            await skip_unreachable_fan(account_id, fan_id, e, log=log)
            log.warning("welcome_chatter_for_info send failed account=%s fan=%s",
                        account_id, fan_id, exc_info=True)
            out.kind = "send_failed"
            return True
        msg_id = wcfi_decide.msg_id_of(result)
        reconciled = send_ops.is_reconciled(result)
        if reconciled or msg_id:
            t.sent_ok = True
            t.last_sent = part
            landed.append(idx)
            if msg_id:
                t.sent_ids.add(msg_id)
                await _record_send(account_id, fan_id, msg_id, result, part)
            if on_land is not None:
                await on_land()
        else:
            out.kind = "no_id"
            out.errors += 1
            # 200 without a message id can't be persisted (PK), so "fan spoke last" would re-fire every tick.
            if idx == 0 and await quarantine_if_undeliverable(t.client, account_id, fan_id) is None:
                await ax.start_fan_cooldown(account_id, fan_id, cooldown_s=int(_NOID_PAUSE.total_seconds()))
                log.warning("welcome_chatter_for_info send returned no id account=%s fan=%s — paused %s",
                            account_id, fan_id, _NOID_PAUSE)
            return True
    return False


def gif_delay_s(fan_id: int, gid: str) -> float:
    return 2.0 + 4.0 * random.Random(f"sdelay:{fan_id}:{gid}").random()


async def _turn_send_sticker(t: _Turn, sticker_tag, parts: list[str]) -> bool:
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    gid = cat_stickers.pick_gif(
        sticker_tag,
        random.Random(f"gif:{account_id}:{fan_id}:{t.c.last_body}"),
        account_id=account_id, fan_id=fan_id,
        voice=t.cfg.voice_blocks.voice) if sticker_tag is not None else None
    if gid is None:
        if not parts:
            await _check_turn(t)
            await _turn_bump(t)
        return False
    delay = gif_delay_s(fan_id, gid)
    quiet = _turn_pace(t, [delay]).hold_s if not parts and _pace_live(t.cfg) else 0.0
    await _hold_turn(t, delay, quiet)
    await dm_rate.turn(account_id, release_budget_s=INLINE_MAX_S)
    if await reply_stop(account_id, fan_id, t.c.last_in_at):
        dm_rate.release(account_id)
        t.out.kind = "reply_control"
        return False
    await _check_turn(t, media=True)
    if not parts:
        await _turn_bump(t)
        await _check_turn(t, media=True)
    kind, _, sticker = _turn_keys(t)
    try:
        result = await asyncio.to_thread(lambda g=gid: send_ops.automated_sync(
            account_id, kind, fan_id, sticker,
            lambda: t.client.send_message(fan_id, "", giphy_id=g),
            inbound_at=t.c.last_in_at))
    except Exception as e:
        if send_ops.refusal_reason(e):
            raise
        result = None
        log.warning("welcome_chatter_for_info sticker send failed account=%s "
                    "fan=%s tag=%s", account_id, fan_id,
                    sticker_tag, exc_info=True)
    s_msg_id = wcfi_decide.msg_id_of(result)
    if not s_msg_id and not send_ops.is_reconciled(result):
        return False
    if s_msg_id:
        t.sent_ids.add(s_msg_id)
        t.gif_ids.add(s_msg_id)
        await _record_send(account_id, fan_id, s_msg_id, result, "")
    cat_stickers.mark_sent(account_id, fan_id,
                           tag=sticker_tag, gif_id=gid)
    mark = {"sent_at": fan_state(t.f, GIF_KEY).get("sent_at") or t.now.isoformat(), "n": gif_count(t.f) + 1,
            "tag": sticker_tag}
    put_fan_state(t.f, GIF_KEY, mark)
    await set_fan_state(account_id, fan_id, GIF_KEY, mark)
    t.sent_ok = True
    t.out.stickers_sent += 1
    log.info("welcome_chatter_for_info sticker sent account=%s fan=%s "
             "tag=%s gif=%s solo=%s", account_id, fan_id,
             sticker_tag, gid, not parts)
    return True


async def _turn_bookkeep(t: _Turn, landed: list[int], presented, asked: set,
                         opener, *, planned: list[str]) -> None:
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    await _mark_reply_sent(account_id, fan_id, t.now)
    whole = landed and len(landed) == len(planned)
    target = _primary_ask_target(presented, t.cfg.settings) if whole else None
    slot = opener.slot if opener is not None and landed else None
    text = t.sent_ids - t.gif_ids
    if target or slot:
        await wcfi_unsend.record(account_id, fan_id, text,
                                 _asked_after(target, asked) if target else None, asked, slot, t.profile)
    if landed and wcfi_bot.state_of(t.f).get("arm") == wcfi_bot.NORMAL and wcfi_bot.pending(t.f):
        await wcfi_bot.delivered(t, text)
    await _maybe_refresh_profile(account_id, fan_id, t.c.fan_msg_n, t.now)
    t.out.replies_sent += 1


async def _turn_mark_read(t: _Turn) -> None:
    try:
        read, at = await read_flip.write(t.cfg.account_id, t.c.fan_id, lambda: t.client.mark_chat_read(t.c.fan_id),
                                         only_if_unread=True)
    except Exception:
        log.warning("welcome_chatter_for_info mark_chat_read failed account=%s fan=%s",
                    t.cfg.account_id, t.c.fan_id, exc_info=True)
        return
    await read_flip.after_write(t.cfg.account_id, t.c.fan_id, 0, read, at=at)


# On success the short cooldown replaces the lease; if the cooldown write fails keep the lease as the fallback brake.
async def _turn_release(t: _Turn) -> datetime | None:
    account_id, fan_id = t.cfg.account_id, t.c.fan_id
    expiry = None
    if t.sent_ok and t.out.kind != "operator_replied":
        try:
            expiry = await ax.start_fan_cooldown(
                account_id, fan_id, cooldown_s=_REPLY_COOLDOWN_S
            )
            await ax.release_fan_lease(account_id, fan_id)
        except Exception:
            log.warning("welcome_chatter_for_info cooldown set failed account=%s fan=%s "
                        "— keeping lease as fallback guard",
                        account_id, fan_id, exc_info=True)
    else:
        await ax.release_fan_lease(account_id, fan_id)
    return expiry


# Owner's exact words: verbatim bubbles, no rewrite / consistency / typo / emoji strip; still paced + op-keyed.
async def _turn_bot_opener(t: _Turn, parts: list[str], landed: list[int], asked: set, anchor: str) -> TurnOutcome:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return t.out
    still = (lambda: wcfi_rate._not_bought(t)) if wcfi_bot.asked_rated(t.f) else None
    if not await wcfi_react.first(t, parts, anchor, still=still):
        return t.out
    failed = await _turn_send_bubbles(t, parts, landed, anchor=anchor, ledger=True, still=still)
    if landed:
        await _turn_bookkeep(t, landed, [], asked, None, planned=parts)
    if not failed and len(landed) == len(parts):
        await wcfi_bot.delivered(t)
        t.out.kind = "bot_opener"
    return t.out


async def _turn(cfg: _RunConfig, c: _Candidate, fan_row: Fan | None,
                profile: FanProfile | None, client, now: datetime, held: set[str]) -> TurnOutcome:
    account_id, fan_id = cfg.account_id, c.fan_id
    t = _Turn(cfg, c, client, profile, now, TurnOutcome(),
              fan_row or Fan(account_id=str(account_id), fan_id=fan_id))
    if await reply_stop(account_id, fan_id, c.last_in_at):
        t.out.kind = "reply_control"
        return t.out
    parts = _closing_parts(t)
    closing_now = parts and (c.close_reason or (
        _gather_lane(t, wcfi_decide.asked_topics(t.f))[0]))
    reason = burst_refusal(account_id, fan_id, parts if closing_now else ())
    if reason:
        t.out.kind, t.out.refused = "refused", reason
        return t.out
    # Another automation messaged this fan recently → rest it (W3 cooldown).
    if await ax.fan_on_cooldown(account_id, fan_id):
        t.out.kind, t.out.skipped_cooldown = "cooldown", 1
        return t.out
    if not await ax.acquire_fan_lease(account_id, fan_id, "welcome_chatter_for_info"):
        t.out.kind, t.out.skipped_locked = "locked", 1
        return t.out
    landed: list[int] = []
    presented: list[str] = []
    requeue: tuple[datetime | None, _Carry] | None = None
    try:
        if not c.close_reason and send_ops.cells() and c.last_in_id is None:
            t.out.kind = "no_anchor"
            return t.out
        if str(fan_id) in held:
            raise send_ops.SendRefused(409, "fan_held", target=str(fan_id))
        if fan_id not in cfg.force_ids and await _is_mid_funnel_fan(account_id, fan_id):
            t.out.kind, t.out.skipped_listed = "mid_funnel", 1
            return t.out
        t.began_at = cfg.carry.settle_from or datetime.utcnow()
        t.t0 = time.monotonic() - max(0.0, (datetime.utcnow() - t.began_at).total_seconds())
        if pic_rating.flagged(t.f):
            t.out.kind = "no_anchor"
            return t.out
        if c.signal is not None and c.signal.stop and await wcfi_rate.stop_if_minor(t):
            return t.out
        if not cfg.dry_run and (not c.close_reason or c.signal is not None and c.signal.stop) \
                and (wait := await _settle_wait(t)) is not None:
            t.out.kind = "settle"
            requeue = datetime.utcnow() + timedelta(seconds=wait), replace(cfg.carry, settle_from=t.began_at)
            return t.out
        if c.signal is not None and c.signal.stop:
            if await wcfi_rate.stop_if_minor(t):
                return t.out
            changed = False if cfg.dry_run else await _stop_fan(t)
            t.out.kind, t.out.newly_skiplisted = "fan_stop", int(changed)
            return t.out
        if not c.close_reason:
            t.arm = (await wcfi_bot.pick(t))[0]
        bot_rate = c.rate is None and (wcfi_bot.lane_open(t.f) or wcfi_bot.second_discount_due(t.f))
        gather = c.rate is None and not (c.tease_n or bot_rate)
        if c.rate is not None or bot_rate or t.arm == wcfi_bot.BOT:
            key = wcfi_bot.STATE_KEY if bot_rate else pic_rating.STATE_KEY
            anchor = (await wcfi_bot.lane_anchor(t) if bot_rate else None if c.rate is None
                      else pic_rating.parse_iso(wcfi_rate.state_of(t.f).get("close_at")))
            due = (t.arm == wcfi_bot.BOT or c.rate in ("offer", "tease", "nudge", "ask", "reask", "nopic", "finish")
                   or wcfi_bot.second_discount_due(t.f) or wcfi_bot.nopic_due(t.f) or c.bot_nopic is not None)
            if await wcfi_rate.minor_before_rating(t, key, anchor, due=due):
                await wcfi_rate.flag(t, key, pic_rating.FLAGGED_MINOR)
                return t.out
        elif gather and not c.close_reason and await wcfi_rate.stop_if_minor(t):
            return t.out
        if c.rate in ("offer", "ask") and not cfg.dry_run:
            await _scene_due(t)
            if await wcfi_rate.stop_if_minor(t):
                return t.out
        if c.rate is not None and await wcfi_rate.step(t, c.rate):
            return t.out
        if await wcfi_bot.rate_step(t):
            return t.out
        if (t.f.gather_close_at is not None and c.rate is None and t.arm != wcfi_bot.BOT
                and (wcfi_bot._rated_alive(t.f, t.now) or t.out.kind == "face_only")
                and c.fan_msg_n >= cfg.settings.bot_max_fan_messages):
            t.out.kind = t.out.kind or "rated_capped"
            return t.out
        if (c.close_reason or c.tease_n) and await _flag_minor_at_close(t):
            return t.out
        if c.close_reason and (c.close_reason != "early_ask" or cfg.llm_capped):
            return await _cut_close(t, c.close_reason, c.close_msg_n)
        if reason := await _turn_fill_facts(t, save=not cfg.dry_run):
            t.out.kind, t.out.refused = "refused", reason
            return t.out
        if (c.close_reason or c.tease_n or c.rate in ("tease", "nudge")) and await _flag_minor_at_close(t):
            return t.out
        asked = wcfi_decide.asked_topics(t.f)
        finished, opener = _gather_lane(t, asked)
        rated_lane = t.f.gather_close_at is not None and (
            t.arm == wcfi_bot.BOT or wcfi_bot.rated_lane(
                t.f, c, cfg.settings, allowed=wcfi_bot.bot_allowed(cfg), keys=bool(cfg.rate_keys), now=t.now,
                work=False))
        if finished and c.rate is None and not rated_lane:
            if _closing_parts(t) and await _flag_minor_at_close(t):
                return t.out
            await _turn_finish_lane(t)
            return t.out
        if c.close_reason:
            return await _cut_close(t, c.close_reason, c.close_msg_n)
        if send_ops.cells():
            kind, anchor, sticker = _turn_keys(t)
            started = await asyncio.to_thread(lambda: any(
                send_ops.started_automated(account_id, kind, str(fan_id), key)
                for key in (anchor, sticker)
            ))
            if started:
                t.out.kind, t.out.refused = "refused", "turn_started"
                return t.out
        if not cfg.dry_run:
            await _turn_mark_read(t)
        await _turn_push_nickname(t)
        if t.arm is not None:
            bot_anchor = await wcfi_bot.assign(t, f"wcfi_bot:{fan_id}:{c.last_in_id}")
            if t.out.kind == "rate_flagged":
                return t.out
        if t.arm == wcfi_bot.BOT:
            opener = None
            parts = wcfi_bot.state_of(t.f).get("lines") or list(cfg.settings.bot_opener_lines)
            return await _turn_bot_opener(t, parts, landed, asked, bot_anchor)
        fan_lang = _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
        sticker_mode, _ = _turn_gif_mode(t, opener)
        sticker_mode = "skip" if c.rate == "nudge" else gif_mode_when_asking(sticker_mode, c.tease_n)
        if not cfg.llm_capped and not cfg.day:
            day = await _daylog.load_day(account_id, model=cfg.model, purpose=_PURPOSE, clock_tz=cfg.clock_tz)
            t.cfg = replace(cfg, day=day)
        gen = await wcfi_rate.turn_generate(c, _turn_generate(t, asked, opener, fan_lang, sticker_mode,
                                                              turn_instruction=wcfi_rate.turn_instruction(c)))
        if gen is None:
            if c.rate == "tease":
                await wcfi_rate.tease(t)
            return t.out
        raw, presented = gen
        sticker_mode = gif_mode_when_asking(sticker_mode, presented)
        raw, sticker_tag = await _turn_tag_and_finalize(t, raw, sticker_mode, fan_lang)
        parts = await _turn_shape(t, raw, fan_lang, sticker_tag)
        if parts is None:
            await _turn_bump(t)
            return t.out
        if cfg.dry_run:
            t.out.kind, t.out.replies_sent = "dry_run", 1
            return t.out
        if c.rate == "nudge":
            if parts and not await wcfi_rate.nudge(t, parts, landed) and len(landed) == len(parts):
                t.out.kind = "haggle_nudged"
            if landed:
                await _turn_bookkeep(t, landed, presented, asked, opener, planned=parts)
            return t.out
        if c.tease_n and not parts:
            return t.out
        if c.rate == "tease" and not parts:
            await wcfi_rate.tease(t)
            return t.out
        marks = [m for on, m in ((c.tease_n, wcfi_early.stamp), (c.rate == "tease", wcfi_rate.stamp_tease)) if on]

        async def mark_once() -> None:
            while marks:
                await marks.pop(0)(t)

        async def not_minor() -> bool:
            return not await wcfi_rate.stop_if_minor(t)
        if await _turn_send_bubbles(t, parts, landed, still=not_minor if gather else None,
                                    on_land=mark_once if marks else None) or t.out.kind == "rate_flagged":
            if landed:
                await _turn_bookkeep(t, landed, presented, asked, opener, planned=parts)
            return t.out
        sticker_sent = await _turn_send_sticker(t, sticker_tag, parts)
        if not landed and not sticker_sent:
            if t.out.kind != "reply_control":
                t.out.kind = "sticker_failed"
                t.out.errors += 1
            return t.out
        await _turn_bookkeep(t, landed, presented, asked, opener, planned=parts)
        t.out.kind = "sent"
        return t.out
    except _OfferUnavailable:
        t.out.kind, t.out.errors = "send_failed", 1
        return t.out
    except (_TurnLost, run_slot.SlotLost) as e:
        if isinstance(e, _TurnLost):
            t.out.kind = e.kind
        if landed:
            await _turn_bookkeep(t, landed, presented, asked, opener, planned=parts)
        if isinstance(e, run_slot.SlotLost):
            raise
        if e.kind == "double_text" and not cfg.dry_run:
            requeue = None, _Carry(cfg.carry.landed_ids | t.sent_ids, cfg.carry.replans + 1)
        return t.out
    finally:
        expiry = await _turn_release(t)
        if requeue is not None and not await _requeue(
                account_id, fan_id, requeue[0] or expiry, cfg.rule_id, requeue[1],
                force=fan_id in cfg.force_ids, handoff=fan_id in cfg.turn_handoff_ids) and t.out.kind == "settle":
            raise RuntimeError("welcome settle requeue failed: retry this job, the sweep can't rebuild force/handoff")


async def _requeue(account_id: str, fan_id: int, expiry: datetime | None, rule_id: int | None,
                   carry: _Carry = _Carry(), *, force: bool = False, handoff: bool = False) -> bool:
    from webhook_dispatch import _schedule_wake
    try:
        job = await job_queue.enqueue_followup(
            account_id, _PURPOSE, payload=carry.payload(fan_id, force=force, handoff=handoff), run_at=expiry,
            rule_id=rule_id)
    except Exception:
        log.warning("welcome_chatter_for_info requeue failed account=%s fan=%s",
                    account_id, fan_id, exc_info=True)
        return False
    if job is not None:
        _schedule_wake(max(0.0, (expiry - datetime.utcnow()).total_seconds()) if expiry else 0.0)
    return True


async def _requeued_fans(account_id: str) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == str(account_id), ScheduledJob.kind.in_(job_queue.kind_family(_PURPOSE)),
            ScheduledJob.status == "pending", ScheduledJob.run_at > datetime.utcnow() - _REQUEUE_STALE,
        ))).scalars().all()
    out: set[int] = set()
    for pj in rows:
        with contextlib.suppress(ValueError, TypeError):
            p = json.loads(pj or "{}")
            if isinstance(p, dict) and "replans" in p:
                out |= coerce_ids(p.get("only_fan_ids"))
    return out


def _batch(candidates: list, cfg) -> tuple[list, int]:
    if cfg.llm_capped:
        candidates = [c for c in candidates if c.close_reason or c.rate in CAPPED_RATE_STEPS or c.bot_nopic
                      or getattr(getattr(c, "signal", None), "stop", False)]
    active = sorted((c for c in candidates if c.reopen_ends is None), key=lambda x: (x.quiet, -x.fan_msg_n, x.fan_id))
    reopened = sorted((c for c in candidates if c.reopen_ends is not None), key=lambda x: (x.reopen_ends, x.fan_id))
    quiet = [c for c in active if c.quiet]
    reserve = min(len(quiet), max(1, cfg.max_replies // 5)) if cfg.max_replies > 1 else 0
    active = ([c for c in active if not c.quiet][:max(0, cfg.limit - reserve)] + quiet)[:cfg.limit]
    return active + reopened[:min(max(1, cfg.limit // 5), cfg.limit - len(active))], reserve


@register("welcome_chatter_for_info")
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    payload = payload or {}
    resolved_rule = None
    if payload.get(job_queue.FOLLOWUP_MARK):
        resolved_rule = await _load_rule_settings(account_id, payload)
        if resolved_rule[1] is not None:
            steps = resolved_rule[0]
            payload = {**steps, **{k: payload[k] for k in _Carry.KEYS if k in payload},
                       "dry_run": payload.get("dry_run") or steps.get("dry_run")}
    knobs = _PayloadKnobs.of(payload)
    if resolved_rule is not None and not knobs.only_fan_ids:
        return {"candidates": 0, "replies_sent": 0}
    if resolved_rule is None:
        resolved_rule = await _load_rule_settings(account_id, payload)
    swept = 0
    if resolved_rule[1] is not None and not knobs.dry_run:
        swept = await wcfi_rate.sweep(account_id, datetime.utcnow(), knobs.only_fan_ids or None)
    model = await resolve_model(account_id, _PURPOSE, payload.get("model"))
    provider = llm_client.MODELS[model].provider
    if not await llm_client.llm_key_available(account_id, provider, _PURPOSE):
        return {"no_llm_key": provider, "candidates": 0, "replies_sent": 0, "newly_skiplisted": swept}
    llm_capped = (await llm_client.cap_state(account_id, provider, model))["capped"]
    if llm_capped and not knobs.only_fan_ids:
        log.info("welcome_chatter_for_info llm cap reached account=%s provider=%s "
                 "— skipping the sweep", account_id, provider)
        return {"llm_capped": provider, "candidates": 0, "replies_sent": 0, "newly_skiplisted": swept}
    cfg = await _load_run_config(account_id, payload, knobs, model=model,
                                 llm_capped=llm_capped, resolved_rule=resolved_rule, generate_day_log=False)
    by_fan = await _gather(account_id, cfg.only_fan_ids or None, landed_ids=cfg.carry.landed_ids)
    if "replans" not in payload:
        for fid in await _requeued_fans(account_id) - cfg.force_ids - cfg.turn_handoff_ids:
            by_fan.pop(fid, None)

    import audience_include as _audiences
    audience_stats: dict = {}
    _kept = set(await _audiences.filter_candidates(
        account_id, list(by_fan), kind="welcome_chatter_for_info",
        stats=audience_stats, extra_allowed_ids=cfg.force_ids))
    by_fan = {fid: c for fid, c in by_fan.items() if fid in _kept}
    from automations import full_ai_owner_io
    _claimed, claimed_stats = await full_ai_owner_io.stand_down(
        account_id, list(by_fan), lane="welcome_chatter_for_info")
    by_fan = {fid: c for fid, c in by_fan.items() if fid not in _claimed}

    # Content buyers = a tip or PPV unlock, never the subscription: counting it graduated every new subscriber to the seller on a paid page.
    content_payers = await content_payer_fans(account_id, set(by_fan))

    client = await asyncio.to_thread(ax._make_client, account_id)

    fans: dict[int, Fan] = {}
    ids = list(by_fan)
    async with get_session() as s:
        for i in range(0, len(ids), _FAN_SELECT_CHUNK):
            for f in (await s.execute(
                select(Fan).where(Fan.account_id == str(account_id),
                                  Fan.fan_id.in_(ids[i:i + _FAN_SELECT_CHUNK]))
            )).scalars():
                fans[int(f.fan_id)] = f
    await wcfi_unsend.heal_fans(account_id, fans)

    now = datetime.utcnow()
    candidates: list[_Candidate] = []
    skips: Counter[str] = Counter(dict.fromkeys(wcfi_decide.COUNTERS, 0))
    skips["newly_skiplisted"] += swept
    bot_snaps = (await wcfi_bot.nopic_snaps(account_id, fans, now, cfg.settings,
                                            fan_msgs={fid: c.fan_msg_n for fid, c in by_fan.items()})
                 if cfg.rule_id is not None else {})
    rate_reads = await wcfi_rate.reads(account_id, fans, now) if cfg.rule_id is not None else {}
    rate_set = cfg.rule_id is not None and cfg.settings.rate_pic and _closing_set(cfg)
    askable = {fid for fid in by_fan if fid not in cfg.blacklist
               and not (fid in cfg.mid_funnel_fans and fid not in cfg.force_ids)}
    if cfg.rule_id is not None and not cfg.dry_run:
        await wcfi_signals.prepass(
            account_id, by_fan, fans, cfg.settings, keys=bool(cfg.rate_keys), now=now, payers=content_payers,
            blocked=set(by_fan) - askable, handoff_ids=cfg.turn_handoff_ids, requeue="replans" in payload,
            rate_reads=rate_reads)
    elif cfg.rule_id is not None:
        for c in by_fan.values():
            c.signal = wcfi_signals.DRY_RUN

    for fan_id, c in by_fan.items():
        fan = fans.get(fan_id)
        if cfg.rule_id is None and (wcfi_rate.active(wcfi_rate.state_of(fan)) or wcfi_bot.waiting_for_rating(fan)):
            continue
        wcfi_react.reopen(c, fan)
        his_words = c.turn.admit(fan_id, cfg.turn_handoff_ids)
        await _prep_offer(cfg.account_id, c, fan, cfg.settings, keys=bool(cfg.rate_keys),
                          paid=True if fan_id in content_payers else None)
        c.bot_nopic = wcfi_bot.nopic_action(bot_snap := wcfi_rate.held(bot_snaps.get(fan_id), c))
        v = wcfi_decide.decide(snap := _snapshot_of(
            c, fans.get(fan_id), now=now, handoff=his_words is not None,
            listed=fan_id in cfg.blacklist or fan_id in cfg.skip_list,
            graduation_listed=fan_id not in cfg.blacklist and fan_id in cfg.skip_list
            and wcfi_rate.graduation_listed(fan, cfg.skip_list[fan_id]),
            mid_funnel=fan_id in cfg.mid_funnel_fans, forced=fan_id in cfg.force_ids,
            promo_spam=fan_id in cfg.promo_spam, content_payer=fan_id in content_payers,
            max_fan_messages=cfg.max_fan_messages, closing_set=_closing_set(cfg),
            settings=cfg.settings, bot_allowed=wcfi_bot.bot_allowed(cfg), rate_keys=bool(cfg.rate_keys),
            bot_quiet=wcfi_decide.quiet_due(bot_snap),
            rate=wcfi_rate.held(wcfi_rate.snap_for_fan(
                fans.get(fan_id), rate_reads.get(fan_id), now=now, content_payer=fan_id in content_payers,
                on=rate_set, after=cfg.settings.rate_after_exchanges, offer=c.offer,
                nudge_cap=0 if c.nudge_pct is None else cfg.settings.haggle_max_nudges,
                ask_cap=cfg.settings.rate_nopic_asks,
                wait=timedelta(minutes=cfg.settings.rate_nopic_wait_min)), c)))
        if v.handoff_admitted:
            c.last_dir, c.last_body = "in", his_words
            c.handoff_index = c.last_worded_index
            skips["turn_handoffs"] += 1
        if isinstance(v, wcfi_decide.Skip):
            if c.signal is not None and c.signal.stop \
                    and (v.reason == "listed" and snap.graduation_listed or v.durable) \
                    and not snap.paused and not snap.muted_creator and not (snap.mid_funnel and not snap.forced):
                candidates.append(c)
                continue
            if v.durable:
                if fan_id not in cfg.force_ids and await _is_mid_funnel_fan(account_id, fan_id):
                    skips[wcfi_decide.STAT["mid_funnel"]] += 1
                    continue
                await _skip_and_collect(account_id, fan_id, v.reason)
            skips[wcfi_decide.STAT[v.reason]] += 1
            continue
        _apply_verdict(c, v, snap)
        if isinstance(v, wcfi_decide.RateStep):
            c.rate = v.action
        c.quiet = not snap.his_turn and (c.rate is not None and wcfi_decide.quiet_due(snap.rate)
                                         or snap.rated_bot and snap.bot_quiet)
        c.reopen_ends = wcfi_bot.reopened(fan, snap)
        candidates.append(c)

    candidates, reserve = _batch(candidates, cfg)

    # Loaded even with factground off: openers read these rows, and next_for(None) graduates the fan.
    profiles: dict[int, FanProfile] = await _load_profiles(
        account_id, [c.fan_id for c in candidates])

    tally: Counter[str] = Counter()
    cap_hit = cfg.llm_capped
    key_error = None
    refused = None
    for c in candidates:
        if tally["replies_sent"] >= cfg.max_replies - (0 if c.quiet else reserve):
            if c.quiet or not reserve:
                log.info("welcome_chatter_for_info batch capped account=%s cap=%d (rest next tick)",
                         account_id, cfg.max_replies)
                break
            continue
        held = await send_ops.held_fans(account_id)
        try:
            out = await _turn(cfg, c, fans.get(c.fan_id), profiles.get(c.fan_id), client, now, held)
        except LLMCapExceeded:
            cap_hit = True
            break
        except llm_client.LLMKeyError as e:
            key_error = llm_client.key_error_payload(e)
            break
        except Exception as e:
            if reason := send_ops.skip_fan(e):
                skips[reason] += 1
                continue
            raise
        _fold(tally, skips, out)
        refused = out.refused or refused
        if c.cap_hit:
            cap_hit = True
            break

    return {
        "candidates": len(candidates),
        **audience_stats,
        **claimed_stats,
        "replies_sent": tally["replies_sent"],
        "stickers_sent": tally["stickers_sent"],
        "closing_ppvs_sent": tally["closing_ppvs_sent"],
        **skips,
        "skipped_locked": tally["skipped_locked"],
        "skipped_cooldown": tally["skipped_cooldown"],
        "skipped_banned": tally["skipped_banned"],
        "errors": tally["errors"],
        "cap_hit": cap_hit,
        "dry_run": cfg.dry_run,
        "model": cfg.model,
        **({"key_error": key_error} if key_error else {}),
        **burst_run_reason(refused, tally["replies_sent"] + tally["stickers_sent"]),
    }
