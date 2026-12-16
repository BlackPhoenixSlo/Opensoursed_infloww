from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import func, select, union
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import automation_executor as ax
import dm_rate
from isotime import parse_iso
import llm_client
import of_write
import platforms
import relay_cache
import run_slot
import send_ops
from ._send_failure import revive_outcome
from ._model_wait import freed_chat
from . import rhythm
from . import _language
from . import _reply_shape
from . import _voice
from ._outbound import finalize_draft
from ._style_flags import load_voice_blocks
from ._wordfilter import load_banned_words
from . import send_marker_decide as smd
from . import send_marker_store as smst
from .welcome_compose import _bot_folder_media_id
from .send_followup_decide import (
    _COOLING, _STEP_THRESHOLDS_H, Complete, Cooldown, Effect, Entry, Resume, Save, Seen, Send, Sent, Tick,
    Wait, _resolve_step_thresholds, decide,
)
from attribution import write_outbound_attribution
from audiences import contact_guard_excludes, resolve_window_hours
from automation_registry import register
from ._common import (
    bool_knob, load_strip_emojis,
    quarantine_if_undeliverable, resolve_fan_name,
    resolve_model, send_dropping_bad_media, skip_unreachable_fan,
)
from .names import fan_address
from db.engine import get_session
from side_effect_gate import burst_refusal, burst_run_reason
from db.models import (
    AccountAiConfig,
    Blacklist,
    Fan,
    FanProfile,
    FollowupState,
    Message,
    SkipList,
)
from llm_client import LLMCapExceeded

log = logging.getLogger("of-relay.automation.send_followup")

_DEFAULT_MODEL = "deepseek-v4-flash"
_PURPOSE = "followup"
_TEMPERATURE = 0.9

_ELIGIBLE_MIN_SPEND_CENTS = 100  # ≥ $1 lifetime spend
_DEFAULT_FAN_LIMIT = 200

_GUARD_DEFAULT_H = 12

_STEP_USER_INSTRUCTIONS = {
    1: ("Write a short, light, flirty message: a casual question-and-tease OR a "
        "simple personal question based on their profile. Keep it 1-3 lines, "
        "conversational texting style, real emojis, no markdown. Don't be needy "
        "or mention that they haven't replied — be natural, like you just "
        "thought of them."),
    2: ("Write a more personal question-and-tease that references ONE specific "
        "detail from their profile info. Keep it 1-3 lines, flirty but genuine. "
        "Real emojis, no markdown. Don't mention the silence — just reach out "
        "naturally, like you remembered something about them."),
    3: ("This is the FINAL follow-up. Write a warm, slightly playful "
        "question-and-tease with a hint of FOMO — something new, exclusive, or "
        "that you're specifically thinking of them. Keep it 1-3 lines, real "
        "emojis, no markdown. After this you stop messaging until they reply."),
}



def _model_hour(utc_offset: float | int | None) -> int:
    try:
        off = float(utc_offset)
    except (TypeError, ValueError):
        off = 0.0
    return (datetime.utcnow() + timedelta(hours=off)).hour


def _model_clock(utc_offset: float | int | None) -> str:
    try:
        off = float(utc_offset)
    except (TypeError, ValueError):
        off = 0.0
    local = datetime.utcnow() + timedelta(hours=off)
    return local.strftime("%A, %B %d — %I:%M %p")


def _time_activity(hour: int, acts: dict) -> tuple[str, str]:
    if 5 <= hour < 9:
        return ("morning", acts.get("morning_1", ""))
    if 9 <= hour < 12:
        return ("morning", acts.get("morning_2", ""))
    if 12 <= hour < 15:
        return ("afternoon", acts.get("afternoon_1", ""))
    if 15 <= hour < 18:
        return ("afternoon", acts.get("afternoon_2", ""))
    if 18 <= hour < 21:
        return ("evening", acts.get("evening", ""))
    return ("night", acts.get("night", ""))


def _photo_index(hour: int) -> int:
    if 5 <= hour < 9:
        return 0
    if 9 <= hour < 12:
        return 1
    if 12 <= hour < 15:
        return 2
    if 15 <= hour < 18:
        return 3
    if 18 <= hour < 21:
        return 4
    return 5


_SLOT_KEYS = ("morning_1", "morning_2", "afternoon_1", "afternoon_2", "evening", "night")


def _slot_key(hour: int) -> str:
    return _SLOT_KEYS[_photo_index(hour)]


def _slot_image_id(cfg: dict, hour: int) -> int | None:
    imgs = cfg.get("time_images") or {}
    val = imgs.get(_slot_key(hour))
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _compose_system(cfg: dict, tod: str, activity: str, clock: str,
                    fan_name: str, fan_bio: str, lang: str = "en",
                    platform_label: str = "OnlyFans") -> str:
    v = cfg.get("_voice") or _voice.HER
    persona = (cfg.get("persona")
               or f"You are a warm, flirty {platform_label} creator re-engaging a fan "
                  "who has gone quiet.").strip()
    parts = [persona]
    location = (cfg.get("location") or "").strip()
    if location:
        parts.append(f"You are based in {location}.")
    if clock:
        where = f" in {location}" if location else ""
        parts.append(f"Right now it is {clock} ({tod}{where}).")
    if activity:
        parts.append(f"You are currently {activity}. "
                     f"You may reference this naturally.")
    who = []
    if fan_name:
        who.append(f"The fan's name/handle is {fan_name}.")
    if fan_bio:
        who.append(f"What you know about him: {fan_bio}")
    if who:
        parts.append(" ".join(who))
    parts.append(
        "Write ONE re-engagement DM (1-3 lines, casual texting tone, real emojis, "
        "no markdown). Use the fan's first name naturally if it's a real name. "
        "Never mention that they haven't replied or that it's been a while, and "
        "never sound desperate or needy. Output only the message text — no "
        "surrounding quotes, no preamble."
    )
    parts.append(v.live_proof)
    return "\n\n".join(parts) + v.emoji_vocab + _language.output_language_directive(lang)


def _compose_user(step: int, fan_name: str, silence_hours: float,
                  fan_address: str) -> str:
    name = (fan_name or "").strip()
    who = f"Fan first name: {name}\n" if name else f"Fan name: unknown, call him {fan_address}\n"
    header = (who +
              f"Hours of silence: ~{silence_hours:.0f}h\n"
              f"Follow-up step: {step} of 3\n\n")
    return header + _STEP_USER_INSTRUCTIONS[step]



async def _load_ai_config(account_id: str) -> dict:
    from ._ai_config import load_ai_config_row
    cfg = await load_ai_config_row(account_id)
    if cfg is None:
        return {}
    acts: dict = {}
    if cfg.time_activities_json:
        try:
            acts = json.loads(cfg.time_activities_json) or {}
        except Exception:
            acts = {}
    imgs: dict = {}
    if cfg.time_images_json:
        try:
            imgs = json.loads(cfg.time_images_json) or {}
        except Exception:
            imgs = {}
    return {
        "persona": cfg.persona,
        "tz_hours": rhythm.tz_hours_for(getattr(cfg, "timezone", None),
                                        cfg.utc_offset),
        "location": cfg.location,
        "time_activities": acts,
        "time_images": imgs,
        "model": cfg.model,
        "voice": getattr(cfg, "voice", None),
        "default_fan_name": getattr(cfg, "default_fan_name", None),
        "_voice": _voice.blocks(getattr(cfg, "voice", None)),
    }




async def _load_excluded_fan_ids(account_id: str) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(union(
            select(Blacklist.fan_id),
            select(SkipList.fan_id).where(SkipList.account_id == str(account_id)),
        ))).all()
    return {int(r[0]) for r in rows}


async def _load_blacklist() -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(select(Blacklist.fan_id))).all()
    return {int(r[0]) for r in rows}


async def _load_skip_list(account_id: str) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(
            select(SkipList.fan_id).where(SkipList.account_id == str(account_id)))).all()
    return {int(r[0]) for r in rows}


async def _load_eligible_fans(account_id: str, limit: int) -> list[dict]:
    if not platforms.usd_ledger(account_id):
        return []
    async with get_session() as s:
        rows = (await s.execute(
            select(Fan.fan_id, Fan.of_display_name, Fan.real_name,
                   Fan.generated_nickname, Fan.custom_nickname, Fan.nickname_for_bot,
                   Fan.home_country, Fan.home_city, Fan.language)
            .where(
                Fan.account_id == account_id,
                Fan.lifetime_spend_cents >= _ELIGIBLE_MIN_SPEND_CENTS,
                (Fan.total_likes.is_(None)) | (Fan.total_likes >= 1),
            )
            .order_by(Fan.lifetime_spend_cents.desc())
            .limit(limit)
        )).all()
    return [
        {"fan_id": int(r.fan_id), "name": resolve_fan_name(r), "lang": r.language}
        for r in rows
    ]


async def _load_last_message_times(
    account_id: str, fan_ids: list[int]
) -> dict[int, dict[str, datetime | None]]:
    out: dict[int, dict[str, datetime | None]] = {
        fid: {"in": None, "out": None} for fid in fan_ids
    }
    if not fan_ids:
        return out
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id, Message.direction, func.max(Message.created_at))
            .where(
                Message.account_id == account_id,
                Message.fan_id.in_(fan_ids),
                Message.direction.in_(("in", "out")),
            )
            .group_by(Message.fan_id, Message.direction)
        )).all()
    for fid, direction, ts in rows:
        slot = out.get(int(fid))
        if slot is not None:
            slot[direction] = ts
    return out


def _fan_message_times_stmt(account_id: str, fan_id: int):
    def latest(direction: str):
        return (select(func.max(Message.created_at))
                .where(Message.account_id == account_id,
                       Message.fan_id == fan_id,
                       Message.direction == direction)
                .scalar_subquery())
    return select(latest("in"), latest("out"))


async def _load_fan_message_times(
    account_id: str, fan_id: int
) -> dict[str, datetime | None]:
    async with get_session() as s:
        last_in, last_out = (await s.execute(
            _fan_message_times_stmt(account_id, fan_id))).one()
    return {"in": last_in, "out": last_out}


async def _load_due_cooldowns(account_id: str, now: datetime) -> dict[int, Entry]:
    async with get_session() as s:
        rows = (await s.execute(
            select(FollowupState).where(
                FollowupState.account_id == account_id,
                FollowupState.phase.in_(_COOLING),
                FollowupState.cooldown_until.is_not(None),
                FollowupState.cooldown_until < now,
                FollowupState.sending_at.is_(None),
                FollowupState.unconfirmed_at.is_(None),
            )
        )).scalars().all()
    return {int(r.fan_id): Entry.from_row(r) for r in rows}


async def _load_state_for_fans(account_id: str, fan_ids: list[int]) -> dict[int, Entry]:
    if not fan_ids:
        return {}
    out: dict[int, Entry] = {}
    async with get_session() as s:
        for i in range(0, len(fan_ids), 400):
            chunk = fan_ids[i:i + 400]
            rows = (await s.execute(
                select(FollowupState).where(
                    FollowupState.account_id == account_id,
                    FollowupState.fan_id.in_(chunk),
                )
            )).scalars().all()
            for r in rows:
                out[int(r.fan_id)] = Entry.from_row(r)
    return out


async def _load_bios(account_id: str, fan_ids: list[int]) -> dict[int, str]:
    if not fan_ids:
        return {}
    async with get_session() as s:
        rows = (await s.execute(
            select(FanProfile.fan_id, FanProfile.short_bio, FanProfile.bullet_points).where(
                FanProfile.account_id == account_id,
                FanProfile.fan_id.in_(fan_ids),
            )
        )).all()
    out: dict[int, str] = {}
    for fid, bio, bullets in rows:
        chunk = "\n".join(p.strip() for p in (bullets, bio) if p and p.strip())
        if chunk:
            out[int(fid)] = chunk
    return out


def _entry_values(e: Entry, now: datetime) -> dict:
    return dict(
        phase=e.phase,
        cycle=e.cycle,
        silence_started_at=e.silence_started_at,
        fan_last_reply_at=e.fan_last_reply_at,
        cooldown_until=e.cooldown_until,
        messages_sent=json.dumps(e.messages_sent, default=str),
        completed=(e.phase == "completed"),
        sending_at=e.sending_at,
        sending_ctx=json.dumps(e.sending_ctx) if e.sending_ctx is not None else None,
        unconfirmed_at=e.unconfirmed_at,
        updated_at=now,
    )


_ENTRY_UPDATE_COLS = (
    "phase", "cycle", "silence_started_at", "fan_last_reply_at", "cooldown_until",
    "messages_sent", "completed", "updated_at",
)


async def _save_entries_batch(account_id: str, entries: dict[int, Entry], now: datetime) -> None:
    if not entries:
        return
    items = list(entries.items())
    async with get_session() as s:
        for i in range(0, len(items), 50):
            chunk = items[i:i + 50]
            rows = [
                {"account_id": str(account_id), "fan_id": int(fid), **_entry_values(e, now)}
                for fid, e in chunk
            ]
            stmt = sqlite_insert(FollowupState).values(rows)
            await s.execute(
                stmt.on_conflict_do_update(
                    index_elements=["account_id", "fan_id"],
                    set_={c: stmt.excluded[c] for c in _ENTRY_UPDATE_COLS},
                    where=(FollowupState.sending_at.is_(None)
                           & FollowupState.unconfirmed_at.is_(None)),
                )
            )


async def _save_entry(account_id: str, fan_id: int, e: Entry, now: datetime) -> None:
    update = _entry_values(e, now)
    async with get_session() as s:
        await s.execute(
            sqlite_insert(FollowupState)
            .values(account_id=str(account_id), fan_id=int(fan_id), **update)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"], set_=update
            )
        )



def _keys(account_id: str, fan_id: int) -> dict:
    return {"account_id": str(account_id), "fan_id": int(fan_id)}


async def _replay_landed(account_id: str, r: FollowupState, now: datetime, *,
                         confirmed: bool = False) -> bool:
    e = Entry.from_row(r)
    step = (e.sending_ctx or {}).get("step")
    if step not in _STEP_THRESHOLDS_H:
        return False
    if not confirmed and not await smst.landed(
            account_id, r.fan_id, smd.lookup_since(e.sending_at), _PURPOSE):
        return False
    e2, _fx = decide(e, Sent(int(step), e.sending_at), _STEP_THRESHOLDS_H)
    return await smst.clear(FollowupState, _keys(account_id, r.fan_id),
                            if_sending_at=e.sending_at, **_entry_values(e2, now))


async def settle_landed(account_id: str, boot_ts: datetime, now: datetime) -> None:
    await smst.settle(
        await smst.marked_rows(FollowupState, FollowupState.account_id == str(account_id)),
        lambda r: _replay_landed(account_id, r, now), boot_ts, now)



async def marked_sends(account_id: str) -> list[dict]:
    out = []
    for r in await smst.marked_rows(FollowupState, FollowupState.account_id == str(account_id)):
        step = (Entry.from_row(r).sending_ctx or {}).get("step")
        out.append({"fan_id": int(r.fan_id), "mass_run_id": None,
                    "step": step if isinstance(step, int) else 0, "sending_at": r.sending_at,
                    "unconfirmed_at": r.unconfirmed_at, "last_error": None})
    return out


async def read_marker(account_id: str, fan_id: int, mass_run_id: int | None = None):
    return await smst.read(FollowupState, _keys(account_id, fan_id))


async def retry_clear(account_id: str, fan_id: int, mass_run_id: int | None,
                      sending_at: datetime, now: datetime) -> bool:
    return await smst.clear(FollowupState, _keys(account_id, fan_id), if_sending_at=sending_at,
                            updated_at=now)


async def dismiss_sent(account_id: str, fan_id: int, mass_run_id: int | None,
                       sending_at: datetime, now: datetime,
                       hint_message_id: int | None = None) -> bool:
    rows = await smst.marked_rows(FollowupState, FollowupState.account_id == str(account_id),
                                  FollowupState.fan_id == int(fan_id),
                                  FollowupState.sending_at == sending_at)
    if not rows or not await _replay_landed(account_id, rows[0], now, confirmed=True):
        return False
    if hint_message_id is not None:
        await smst.tag_out(account_id, fan_id, smd.lookup_since(sending_at), hint_message_id,
                           _PURPOSE)
    return True


async def attempt_saved(account_id: str, fan_id: int, mass_run_id: int | None,
                        since: datetime) -> bool:
    async with get_session() as s:
        r = await s.get(FollowupState, (str(account_id), int(fan_id)))
    try:
        sent = json.loads(r.messages_sent or "{}") if r is not None else {}
    except ValueError:
        return False
    return any(parse_iso(str(v)) == since for v in (sent.values() if isinstance(sent, dict) else ()))


async def preview_compose(
    account_id: str, *, fan_id: int | None = None, test_name: str | None = None,
    step: int | None = None, model: str | None = None,
) -> dict:
    cfg = await _load_ai_config(account_id)
    strip_emoji_on = await load_strip_emojis(account_id)
    hour = _model_hour(cfg.get("tz_hours"))
    tod, activity = _time_activity(hour, cfg.get("time_activities") or {})
    clock = _model_clock(cfg.get("tz_hours"))

    try:
        step = int(step) if step is not None else 1
    except (TypeError, ValueError):
        step = 1
    step = min(3, max(1, step))

    name = (test_name or "").strip()
    bio = ""
    fan_lang = None
    if fan_id is not None:
        async with get_session() as s:
            row = (await s.execute(
                select(Fan.of_display_name, Fan.real_name, Fan.generated_nickname, Fan.custom_nickname,
                       Fan.nickname_for_bot, Fan.home_country, Fan.home_city, Fan.language).where(
                    Fan.account_id == str(account_id),
                    Fan.fan_id == int(fan_id),
                )
            )).first()
        if row and not name:
            name = resolve_fan_name(row)
        fan_lang = row.language if row else None
        bio = (await _load_bios(account_id, [int(fan_id)])).get(int(fan_id), "")

    lang = _language.resolve_language(await _language.load_account_language(account_id), fan_lang)
    silence_hours = float(_STEP_THRESHOLDS_H[step])
    model = model or await resolve_model(account_id, _PURPOSE, None)
    res = await llm_client.chat(
        model=model,
        messages=[
            {"role": "system", "content": _compose_system(
                cfg, tod, activity, clock, name, bio, lang,
                platforms.prompt_label(account_id))},
            {"role": "user", "content": _compose_user(
                step, name, silence_hours,
                fan_address(cfg))},
        ],
        purpose=_PURPOSE,
        account_id=account_id,
        fan_id=int(fan_id) if fan_id is not None else 0,
        temperature=_TEMPERATURE,
    )
    fid_num = int(fan_id) if fan_id is not None else 0
    restrict_lang = "en" if platforms.of_word_list(account_id) else None
    voice_blocks = await load_voice_blocks(account_id)
    banned_words, banned_mode = await load_banned_words(account_id)
    text = await _shape_followup_draft(
        getattr(res, "content", "") or "",
        account_id=account_id, fan_id=fid_num, fan_name=name, fan_lang=lang,
        strip_emoji_on=strip_emoji_on, restrict_lang=restrict_lang,
        voice_blocks=voice_blocks, banned_words=banned_words, banned_mode=banned_mode,
    ) or ""
    return {"text": text, "image": _slot_image_id(cfg, hour),
            "name": name, "slot": _slot_key(hour), "step": step}


async def _shape_followup_draft(
    raw_in: str, *, account_id: str, fan_id: int, fan_name: str, fan_lang: str,
    strip_emoji_on: bool, restrict_lang: str | None, voice_blocks,
    banned_words, banned_mode: str,
) -> str | None:
    raw = raw_in.strip()
    raw, leak = await finalize_draft(
        raw, account_id=account_id, fan_id=fan_id, purpose=_PURPOSE,
        strip_emoji=strip_emoji_on, v=_voice.in_lang(voice_blocks, fan_lang),
    )
    name_protect = [fan_name] if fan_name else []
    shaped = None if (leak or not raw) else _reply_shape.shape_parts(raw, _reply_shape.ShapeCtx(
        seed_id=fan_id, max_bubbles=1, max_chars=240,
        lang=fan_lang, restrict_lang=restrict_lang, echo_of=None, style_on=False,
        recent_out=[], allow_empty=False,
        banned_words=banned_words, banned_mode=banned_mode,
        nonnative_on=False, spacing_on=False, name_protect=name_protect,
        split="single",
    ))
    if shaped is None or shaped.dropped_reason is not None or not shaped.parts:
        return None
    return shaped.parts[0]



@register("send_followup")
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    payload = payload or {}
    dry_run = bool(payload.get("dry_run"))
    with_image = bool_knob(payload, "with_image", True)
    limit = int(payload.get("limit") or _DEFAULT_FAN_LIMIT)

    cfg = await _load_ai_config(account_id)
    strip_emoji_on = await load_strip_emojis(account_id)
    account_lang = await _language.load_account_language(account_id)
    restrict, label = platforms.of_word_list(account_id), platforms.prompt_label(account_id)
    restrict_lang = "en" if restrict else None
    voice_blocks = await load_voice_blocks(account_id)
    banned_words, banned_mode = await load_banned_words(account_id)
    model = await resolve_model(account_id, _PURPOSE, payload.get("model"))
    thresholds = _resolve_step_thresholds(payload)
    hour = _model_hour(cfg.get("tz_hours"))
    tod, activity = _time_activity(hour, cfg.get("time_activities") or {})
    clock = _model_clock(cfg.get("tz_hours"))

    now = datetime.utcnow()
    if not dry_run:
        # Send once: a nudge a dead attempt landed is saved as sent, never re-sent.
        await settle_landed(account_id, smd.BOOT_TS, now)
    due_cooling = await _load_due_cooldowns(account_id, now)
    state: dict[int, Entry] = {}

    fx: Counter = Counter()

    async def _perform(fid: int, e: Entry, effects: list[Effect]) -> Send | None:
        fx.update(effects)
        due = None
        for eff in effects:
            if isinstance(eff, Save):
                await _save_entry(account_id, fid, e, now)
            elif isinstance(eff, Resume):
                state[fid] = e
            elif isinstance(eff, Send):
                due = eff
        return due

    tick_dirty: dict[int, Entry] = {}
    for fid, prev in due_cooling.items():
        e, effects = decide(prev, Tick(now), thresholds)
        fx.update(effects)
        for eff in effects:
            if isinstance(eff, Save):
                tick_dirty[fid] = e
            elif isinstance(eff, Resume):
                state[fid] = e
    await _save_entries_batch(account_id, tick_dirty, now)

    provider = llm_client.MODELS[model].provider
    if not await llm_client.llm_key_available(account_id, provider, _PURPOSE):
        return {"no_llm_key": provider, "transitioned": fx[Resume()], "followups_sent": 0}

    excluded = await _load_excluded_fan_ids(account_id)
    eligible = [f for f in await _load_eligible_fans(account_id, limit)
                if f["fan_id"] not in excluded]

    import audience_include as _audiences
    audience_stats: dict = {}
    _kept = set(await _audiences.filter_candidates(
        account_id, [f["fan_id"] for f in eligible], kind="send_followup",
        stats=audience_stats))
    eligible = [f for f in eligible if f["fan_id"] in _kept]
    eligible_ids = [f["fan_id"] for f in eligible]

    missing_state_ids = [fid for fid in eligible_ids if fid not in state]
    if missing_state_ids:
        state.update(await _load_state_for_fans(account_id, missing_state_ids))

    msg_times = await _load_last_message_times(account_id, eligible_ids)
    bios = await _load_bios(account_id, eligible_ids)

    # Nudges stamp only NudgeState, not messages, so the messages-table reads miss them; the contact guard sees them.
    guard_h = resolve_window_hours(payload.get("exclude_replied_hours"), _GUARD_DEFAULT_H)
    guard_ids: set[int] = set()
    if guard_h > 0:
        guard_ids = await contact_guard_excludes(
            account_id, outbound_hours=guard_h)

    held = await send_ops.held_fans(account_id)
    sent = 0
    skipped_locked = 0
    skipped_cooldown = 0
    burst_refused = None
    errors = 0
    cap_hit = False
    key_error = None
    image_attached = 0
    first_error: str | None = None
    slot_mid = _slot_image_id(cfg, hour) if with_image else None
    bot_folder_empty = False
    slot_lost = False

    def _note_error(what: str) -> None:
        nonlocal errors, first_error
        errors += 1
        if first_error is None:
            first_error = " ".join(str(what).split())[:240]

    from fan_reply_control import stopped_fans
    reply_stopped = await stopped_fans(account_id, [f["fan_id"] for f in eligible]) if eligible else set()
    pending_saves: dict[int, Entry] = {}
    try:
        for fan in eligible:
            fid = fan["fan_id"]
            if fid in reply_stopped:
                continue
            if reason := burst_refusal(account_id, fid):
                burst_refused = reason
                continue
            times = msg_times.get(fid, {"in": None, "out": None})
            prev = state.get(fid)
            e, effects = decide(prev or Entry(),
                                Seen(now, times["in"], times["out"], fid in guard_ids), thresholds)
            fx.update(effects)
            due = None
            for eff in effects:
                if isinstance(eff, Save):
                    if prev is None or e != prev:
                        pending_saves[fid] = e
                    state[fid] = e
                elif isinstance(eff, Resume):
                    state[fid] = e
                elif isinstance(eff, Send):
                    due = eff
            if due is None or str(fid) in held:
                continue
            if await ax.fan_on_cooldown(account_id, fid):
                skipped_cooldown += 1
                continue
            # One bot message per fan per cycle: don't race the other senders.
            if not await ax.acquire_fan_lease(account_id, fid, "send_followup"):
                skipped_locked += 1
                continue
            sent_ok = False
            try:
                if pending_saves:
                    await _save_entries_batch(account_id, pending_saves, now)
                    pending_saves.clear()
                try:
                    res = await freed_chat(
                        budget_s=rhythm.INLINE_MAX_S,
                        model=model,
                        messages=[
                            {"role": "system", "content": _compose_system(
                                cfg, tod, activity, clock,
                                fan["name"], bios.get(fid, ""),
                                _language.resolve_language(account_lang, fan.get("lang")), label)},
                            {"role": "user", "content": _compose_user(
                                due.step, fan["name"], due.silence_hours,
                                fan_address(cfg))},
                        ],
                        purpose=_PURPOSE,
                        account_id=account_id,
                        fan_id=fid,
                        temperature=_TEMPERATURE,
                    )
                except run_slot.SlotLost:
                    slot_lost = True
                    raise
                except LLMCapExceeded:
                    cap_hit = True
                    log.warning("send_followup daily LLM cap reached account=%s — stopping",
                                account_id)
                    break
                except llm_client.LLMKeyError as exc:
                    key_error = llm_client.key_error_payload(exc)
                    break
                except Exception as gen_exc:
                    _note_error(f"generate: {gen_exc}")
                    log.warning("send_followup generate failed account=%s fan=%s",
                                account_id, fid, exc_info=True)
                    continue

                fan_lang = _language.resolve_language(account_lang, fan.get("lang"))
                text = await _shape_followup_draft(
                    getattr(res, "content", "") or "",
                    account_id=account_id, fan_id=fid, fan_name=fan.get("name") or "", fan_lang=fan_lang,
                    strip_emoji_on=strip_emoji_on, restrict_lang=restrict_lang,
                    voice_blocks=voice_blocks, banned_words=banned_words, banned_mode=banned_mode,
                )
                if not text:
                    _note_error("empty draft after filters")
                    log.warning("send_followup empty draft account=%s fan=%s "
                                "(model returned nothing, or filters stripped it all)",
                                account_id, fid)
                    continue

                # msg_times predates the loop and the generate takes minutes: re-read so a fan who just wrote goes to reply_cooldown.
                fresh = await _load_fan_message_times(account_id, fid)
                e, effects = decide(e, Seen(now, fresh["in"], fresh["out"], fid in guard_ids),
                                    thresholds)
                due = await _perform(fid, e, effects)
                if due is None:
                    continue

                if dry_run:
                    sent += 1
                    continue

                client = await asyncio.to_thread(ax._make_client, account_id)

                media_files: list[int] = []
                if with_image:
                    mid = slot_mid
                    if mid is None and not bot_folder_empty:
                        try:
                            mid = await asyncio.to_thread(
                                _bot_folder_media_id, client, hour,
                                account_id=account_id, raise_on_error=True)
                        except Exception:
                            mid = None
                        else:
                            if mid is None:
                                bot_folder_empty = True
                    if mid is not None and not burst_refusal(account_id, fid, [{"media_files": [mid]}]):
                        media_files = [mid]
                try:
                    # The send-once marker is committed before OF can take anything; the DM-rate wait stays outside it.
                    await dm_rate.turn(account_id)
                    fresh = await _load_fan_message_times(account_id, fid)
                    e, effects = decide(e, Seen(now, fresh["in"], fresh["out"], fid in guard_ids), thresholds)
                    due = await _perform(fid, e, effects)
                    if due is None:
                        dm_rate.release(account_id)
                        continue
                    ctx = {"step": due.step, "cycle": e.cycle} if send_ops.cells() else {"step": due.step}
                    e = replace(e, sending_at=datetime.utcnow(), sending_ctx=ctx)
                    await _save_entry(account_id, fid, e, now)
                except Exception as exc:
                    _note_error(f"mark: {exc}")
                    log.warning("send_followup mark failed account=%s fan=%s",
                                account_id, fid, exc_info=True)
                    continue
                anchor_in = fresh["in"] if fresh["in"] is not None else send_ops.NO_INBOUND
                try:
                    outcome = await send_ops.automated(
                        account_id, "followup", fid, f"{e.cycle}:{due.step}",
                        lambda: send_dropping_bad_media(client, fid, text, media_files, log=log,
                                                        send_purpose="gated"),
                        revive=revive_outcome, inbound_at=anchor_in)
                    result = outcome.result
                except Exception as exc:
                    if reason := send_ops.refusal_reason(exc):
                        await smst.clear(FollowupState, _keys(account_id, fid), if_sending_at=e.sending_at)
                        send_ops.skip_fan(exc, reason=reason)
                        continue
                    _note_error(f"send: {exc}")
                    unreachable = await skip_unreachable_fan(account_id, fid, exc, log=log)
                    if not unreachable:
                        # A lapsed-sub fan raises on every send and state advances only on a returned send, so without this probe the same nudge re-fires every tick.
                        await quarantine_if_undeliverable(client, account_id, fid)
                    # Send once: may have sent -> unconfirmed, never re-sent by a tick; surely not -> the marker goes. Write only while this attempt's mark stands.
                    keys = _keys(account_id, fid)
                    match smd.failure_outcome(0, 0, True, of_write._may_have_sent(exc),
                                              unreachable=unreachable):
                        case smd.UNCONFIRMED:
                            await smst.unconfirm(FollowupState, keys, e.sending_at)
                        case smd.CLEAR:
                            await smst.clear(FollowupState, keys, if_sending_at=e.sending_at)
                    log.warning("send_followup send failed account=%s fan=%s",
                                account_id, fid, exc_info=True)
                    continue

                if outcome.media_landed:
                    image_attached += 1
                elif media_files and slot_mid is None:
                    relay_cache.invalidate("bot_folder_photos", str(account_id))

                msg_id = result.get("id") if isinstance(result, dict) else None
                if msg_id:
                    await write_outbound_attribution(
                        account_id=account_id,
                        fan_id=int(fid),
                        message_id=int(msg_id),
                        sent_by_employee_id=None,
                        automation_kind=_PURPOSE,
                        body=str(result.get("text") or text),
                        price_cents=0,
                        created_at=ax._parse_iso(result.get("createdAt")) or datetime.utcnow(),
                        emit_live=True,
                    )

                e, effects = decide(e, Sent(due.step, now), thresholds)
                await _perform(fid, e, effects)
                sent += 1
                sent_ok = True
            finally:
                # Keep the lease (let it expire) and rest the fan on a confirmed send; release only when nothing went out.
                if sent_ok:
                    try:
                        await ax.start_fan_cooldown(account_id, fid)
                    except Exception:
                        log.warning("send_followup cooldown set failed account=%s fan=%s",
                                    account_id, fid, exc_info=True)
                else:
                    await ax.release_fan_lease(account_id, fid)
    finally:
        if pending_saves and not slot_lost:
            await _save_entries_batch(account_id, pending_saves, now)

    return {
        "eligible": len(eligible),
        **({} if platforms.usd_ledger(account_id) else {"reason": "platform_lacks:tip_ledger"}),
        **audience_stats,
        "transitioned": fx[Resume()],
        "followups_sent": sent,
        "state_advanced": (fx[Cooldown("reply")] + fx[Cooldown("restart")]
                           + (0 if dry_run else sent)),
        "skipped_unread": fx[Cooldown("reply")],
        "skipped_locked": skipped_locked,
        "skipped_cooldown": skipped_cooldown,
        "skipped_guard": fx[Wait()],
        "completed": fx[Complete()],
        "image_attached": image_attached,
        "errors": errors,
        "first_error": first_error,
        "cap_hit": cap_hit,
        "dry_run": dry_run,
        "model": model,
        **({"key_error": key_error} if key_error else {}),
        **burst_run_reason(burst_refused, sent),
    }

