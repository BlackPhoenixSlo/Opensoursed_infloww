from __future__ import annotations

import json
import math
import random
import time
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

import inbound_describe
import llm_client
from auth import assert_account_owned
from automation_registry import kind_family
from automations import _language, cat_stickers, full_ai_photo, wcfi_decide
from automations import pic_rating, wcfi_bot, wcfi_offers, wcfi_rate, wcfi_rules, wcfi_settings
from automations import welcome_chatter_for_info as wc
from automations._model_pick import resolve_model
from automations._textutil import is_substantive_msg, nonempty
from automations._typing_hold import load_typing_wpm, typing_delay_seconds
from automations.fan_state import put_fan_state
from automations.names import build_structured_nickname, resolve_fan_name
from automations.welcome_compose import _custom_message
from automations.full_ai_test import test_fan_id
from db.engine import get_session
from db.models import AutomationRule, Fan
from llm_client import LLMCapExceeded
from permissions import agency_chatter

KIND = "welcome_chatter_for_info"
PURPOSE = "welcome_chatter_test"
MAX_MESSAGES = 400
_CAP_DETAIL = "Today's AI limit for this creator is reached."
_TEXT_FIELDS = (*wc._EXTRACT_FIELDS, "recent_events", "persona_claims_json",
                "persona_age_claimed", "persona_location_claimed", "persona_job_claimed")
_TYPO_STATE_MAX = 4000

router = APIRouter()


class Msg(BaseModel):
    dir: Literal["in", "out"]
    text: str = Field(max_length=2000)


class GifState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    at: datetime
    tag: str | None = Field(None, max_length=40)
    id: str | None = Field(None, max_length=64)
    n: int = Field(1, ge=1, le=MAX_MESSAGES)


class RateState(BaseModel):
    close_n: int = Field(ge=0, le=MAX_MESSAGES)
    asked_n: int | None = Field(None, ge=0, le=MAX_MESSAGES)
    price_cents: int = Field(0, ge=0, le=1_000_000)
    media_ids: list[int] = Field(default_factory=list, max_length=200)
    reasked: bool = False


class BotState(BaseModel):
    asked_n: int = Field(ge=0, le=MAX_MESSAGES)
    rated: bool = False
    reasked: bool = False
    rated_ask: bool = False
    face_reasked: bool = False
    done: bool = False


class Rating(BaseModel):
    model_config = ConfigDict(extra="ignore")
    bucket: Literal["huge", "big", "nice", "cute"]
    score: float | None = None
    desc: str = Field("", max_length=pic_rating.DESC_KEEP)
    fields: dict[str, Annotated[str, Field(max_length=20)] | list[Annotated[str, Field(max_length=20)]]] = Field(
        default_factory=dict, max_length=12)
    at: str = Field("", max_length=40)
    kind: Literal["package", "dick"] | None = None
    face: dict[str, Annotated[str, Field(max_length=20)]] | None = Field(None, max_length=5)


class FanState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    real_name: str | None = Field(None, max_length=200)
    his_age: str | None = Field(None, max_length=200)
    home_country: str | None = Field(None, max_length=200)
    home_city: str | None = Field(None, max_length=200)
    hobbies: str | None = Field(None, max_length=200)
    occupation: str | None = Field(None, max_length=200)
    fetishes: str | None = Field(None, max_length=200)
    recent_events: str | None = Field(None, max_length=1000)
    persona_claims_json: str | None = Field(None, max_length=4000)
    persona_age_claimed: str | None = Field(None, max_length=200)
    persona_location_claimed: str | None = Field(None, max_length=200)
    persona_job_claimed: str | None = Field(None, max_length=200)
    likes_boobs: bool = False
    likes_ass: bool = False
    questions_asked: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=40)
    turn_counter: int = Field(0, ge=0, le=1000)
    typo: dict[str, Any] = Field(default_factory=dict)
    gif: GifState | None = None
    rate: RateState | None = None
    bot: BotState | None = None
    ratings: list[Rating] = Field(default_factory=list, max_length=pic_rating.HISTORY_MAX + 1)

    @field_validator("typo")
    @classmethod
    def _typo_small(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, default=str)) > _TYPO_STATE_MAX:
            raise ValueError("typo state too large")
        return v


class TestTurn(BaseModel):
    account_id: str = Field(min_length=1, pattern=r"\S")
    chat_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    messages: list[Msg] = Field(default_factory=list, max_length=MAX_MESSAGES)
    fan_state: FanState = Field(default_factory=FanState)
    tuning: dict[str, Any] | None = None
    photo: str | None = Field(None, max_length=full_ai_photo.MAX_UPLOAD * 4 // 3 + 64)
    bought: bool = False
    fan_name: str | None = Field(None, max_length=60)
    welcome: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _his_turn(self):
        if self.messages and self.messages[-1].dir != "in" and not self.bought:
            raise ValueError("the fan must have the last message")
        if self.fan_state.rate is None and self.bought:
            raise ValueError("a buy only counts after the closing PPV")
        return self


def _fan_of(account_id: str, fan_id: int, st: FanState, fan_name: str | None = None) -> Fan:
    f = Fan(account_id=account_id, fan_id=fan_id, of_display_name=(fan_name or "").strip() or None)
    for k in _TEXT_FIELDS:
        setattr(f, k, getattr(st, k))
    f.likes_boobs, f.likes_ass = st.likes_boobs, st.likes_ass
    f.questions_asked = json.dumps(sorted(set(st.questions_asked)))
    f.turn_counter = st.turn_counter
    if st.ratings:
        recs = [r.model_dump(exclude={k for k in ("kind", "face") if getattr(r, k) is None}) for r in st.ratings]
        put_fan_state(f, pic_rating.STATE_KEY, {"rating": recs[0], "history": recs[1:]})
    return f


def _state_of(f: Fan, typo: dict[str, Any], gif: GifState | None, rate: RateState | None = None,
              bot: BotState | None = None) -> dict[str, Any]:
    return {**{k: getattr(f, k) for k in _TEXT_FIELDS},
            "likes_boobs": bool(f.likes_boobs), "likes_ass": bool(f.likes_ass),
            "questions_asked": sorted(wcfi_decide.asked_topics(f)),
            "turn_counter": int(f.turn_counter or 0), "typo": typo,
            "gif": gif.model_dump(mode="json") if gif else None,
            "rate": None if rate is None else rate.model_dump(),
            "bot": None if bot is None else bot.model_dump(),
            "ratings": pic_rating.ratings_of(f)[:pic_rating.HISTORY_MAX + 1]}


def _facts_of(f: Fan) -> dict[str, Any]:
    out: dict[str, Any] = {k: str(getattr(f, k)).strip()
                           for k in (*wc._EXTRACT_FIELDS, "recent_events") if nonempty(getattr(f, k))}
    if "recent_events" in out:
        try:
            ev = json.loads(out["recent_events"])
            out["recent_events"] = ", ".join(str(x) for x in ev) if isinstance(ev, list) else out["recent_events"]
        except ValueError:
            pass
    out.update({k: True for k in ("likes_boobs", "likes_ass") if getattr(f, k)})
    return out


def _candidate(fan_id: int, messages: list[Msg]) -> wc._Candidate:
    c = wc._Candidate(fan_id)
    for i, m in enumerate(messages):
        c.messages.append((m.dir, m.text))
        c.last_dir, c.last_body = m.dir, m.text
        if m.dir == "in":
            c.last_in_body, c.last_in_id = m.text, f"test{i}"
            c.fan_msg_n += is_substantive_msg(m.text)
    return c


async def _rule_steps(account_id: str) -> dict[str, Any]:
    async with get_session() as s:
        raw = (await s.execute(
            select(AutomationRule.steps_json).where(
                AutomationRule.account_id == account_id, AutomationRule.kind.in_(kind_family(KIND)))
            .order_by(AutomationRule.is_enabled.desc(), AutomationRule.id).limit(1)
        )).scalar_one_or_none()
    try:
        steps = json.loads(raw or "{}")
    except ValueError:
        return {}
    return steps if isinstance(steps, dict) else {}


def _closing_view(ppv) -> dict[str, Any] | None:
    if ppv is None:
        return None
    return {"text": ppv.text, "price_cents": ppv.price_cents, "media_ids": list(ppv.media_ids),
            "offer": ppv.offer, "why": ppv.why,
            "bundle": None if ppv.bundle is None else {"photos": ppv.bundle[0], "videos": ppv.bundle[1]}}


async def _model_of(aid: str, steps: dict[str, Any]) -> str:
    override = steps.get("model")
    return await resolve_model(aid, wc._PURPOSE, override if isinstance(override, str) else None)


async def _config(aid: str, steps: dict[str, Any], model: str, *, llm_capped: bool):
    payload = {**{k: steps[k] for k in wc._RULE_SETTING_KEYS if k in steps}, "dry_run": True}
    return await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model,
                                     llm_capped=llm_capped, generate_day_log=False, inherit_rule_settings=False)


def _discount_view(cfg, rs: RateState) -> dict[str, Any] | None:
    s = cfg.settings
    offer = wcfi_rate.discount_offer(rs.price_cents, s.rate_discount_pct, s.rate_discount_caption)
    if not offer or not rs.media_ids:
        return None
    cents, pct, text = offer
    return {"text": text, "price_cents": cents, "media_ids": list(rs.media_ids), "pct": pct}


_SEEN_NONE = {"bucket": None, "desc": None, "fields": None, "probs": None, "score": None, "json": None}


def _rate_view(cfg, rs: RateState, step: str, turns: int = 0, **extra: Any) -> dict[str, Any]:
    return {"step": step, "turns": turns, "after": cfg.settings.rate_after_exchanges,
            "asked": rs.asked_n is not None, **_SEEN_NONE, **extra}


async def _pic_turn(body: TestTurn, t, reasked: bool, words: str, *, package: bool = False,
                    face_reasked: bool = False) -> tuple[str, list[str], dict[str, Any]]:
    cfg = t.cfg
    try:
        still, _ = full_ai_photo.upload_still(body.photo or "")
    except full_ai_photo.Refused as e:
        raise HTTPException(status_code=e.status, detail=e.msg) from e
    t0 = time.monotonic()
    j = await pic_rating.judge(cfg.account_id, still, fan_id=None, words=words, purpose=inbound_describe.PURPOSE_TEST)
    dump = _judged_json(j, words, time.monotonic() - t0)
    seen = {**pic_rating.rating_view({"bucket": j.bucket, "desc": j.read.desc if j.read else None,
                                     "fields": j.read.fields if j.read else None,
                                     "score": pic_rating.SCORES.get(j.bucket or "")}),
            "probs": None if j.probs is None else {k: v for k, v in j.probs.items() if math.isfinite(v)},
            "json": dump}
    if pic_rating.age_gate(j.read, cfg.account_id, None):
        dump["verdict"] = "flagged"
        return "flagged", [], seen
    face = pic_rating.face_view(j.read)
    kind, step = wcfi_bot.package_plan(j.bucket if j.read else None, face, face_reasked) if package else (None, None)
    if package:
        dump.update(kind=kind, face=face)
        seen.update(kind=kind, face=face)
    lang = _language.resolve_language(cfg.account_lang, None)
    if step == "face_only":
        dump["verdict"] = "face_only"
        return "face_only", [], seen
    if step == "face_reask":
        reask = list(cfg.settings.bot_rated_lines[-1:])
        parts = [*await wcfi_rate.write_face(t, face, words, purpose=PURPOSE, lang=lang), *reask]
        dump.update(verdict="face_reask", reply=parts)
        return "face_reask", parts, seen
    verdict = pic_rating.pic_verdict(t.f, j.bucket if j.read else None, reasked=reasked)
    if verdict is pic_rating.PicAction.REASK:
        dump.update(verdict="reask", reply=[cfg.settings.rate_unclear_line])
        return "reask", [cfg.settings.rate_unclear_line], seen
    if verdict is pic_rating.PicAction.SKIP:
        dump["verdict"] = "skip"
        return "skip", [], seen
    t1 = time.monotonic()
    parts = await wcfi_rate.write_rating(t, verdict.bucket, j.read.desc, words, fields=j.read.fields, purpose=PURPOSE,
                                         lang=lang, prev=verdict.prev, face=face if kind == "package" else None)
    dump["timings_s"]["write"] = round(time.monotonic() - t1, 2)
    if not parts:
        raise HTTPException(status_code=502, detail=f"The rating was dropped ({t.out.kind}). Retry.")
    extra = wcfi_bot.package_extra(pic_rating.record_extra(j.probs, j.read.raw), kind, face)
    rec = pic_rating.rating_record(verdict.bucket, j.read.desc, j.read.fields, datetime.utcnow().isoformat(), extra)
    pic_rating.apply_patches(t.f, pic_rating.rating_patch(t.f, rec))
    prev_fields = (verdict.prev or {}).get("fields")
    first = verdict.first and not package
    dump.update(verdict="rated" if first else "rerated", reply=parts, record=rec, prev=verdict.prev,
                changes=pic_rating.changes(prev_fields if isinstance(prev_fields, dict) else None, j.read.fields)
                if verdict.prev else [],
                history=pic_rating.ratings_of(t.f)[1:], discount_due=first)
    return ("rated" if first else "rerated"), parts, seen


def _judged_json(j: pic_rating.Judged, words: str, judge_s: float) -> dict[str, Any]:
    read = None if j.read is None else {"model": j.read.model, "desc": j.read.desc, "fields": j.read.fields,
                                        "raw": pic_rating.raw_view(j.read.raw)}
    return {"read": read, "his_words": words,
            "jev": {"model": pic_rating.JEV_MODEL, "choice": j.choice, "bucket": j.bucket,
                    "probs": pic_rating.finite_probs(j.probs)},
            "score": pic_rating.SCORES.get(j.bucket or ""), "timings_s": {"judge": round(judge_s, 2)}}


def _rate_snap(body: TestTurn, t, rs: RateState) -> wcfi_decide.RateSnap:
    cfg = t.cfg
    anchor = rs.asked_n if rs.asked_n is not None else rs.close_n
    turns = wcfi_decide.fan_turns(m.dir for m in body.messages[anchor:])
    return wcfi_rate.snap_of(wcfi_rate.Read(turns=turns, pic_id=1 if body.photo else None),
                             bought=body.bought, expired=not cfg.rate_on, discount_pending=False,
                             ask_satisfied=rs.asked_n is not None or pic_rating.is_rated(t.f),
                             after=cfg.settings.rate_after_exchanges)


async def _rate_turn(body: TestTurn, t, rs: RateState, snap: wcfi_decide.RateSnap,
                     action: wcfi_decide.RateAction, words: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cfg = t.cfg
    view = _rate_view(cfg, rs, action, snap.turns)
    if action == "graduate":
        return {"end": "bought" if snap.bought else "graduated" if snap.expired else "no_pic"}, view
    if action == "ask":
        return {"parts": [cfg.settings.rate_ask_line],
                "rate": rs.model_copy(update={"asked_n": len(body.messages)})}, view
    if action != "rate":
        return None, view
    kind, parts, seen = await _pic_turn(body, t, rs.reasked, words)
    view.update(seen)
    if kind == "flagged":
        return {"end": "flagged"}, view
    if kind == "reask":
        rate = rs.model_copy(update={"asked_n": len(body.messages), "reasked": True})
        return {"parts": parts, "rate": rate}, {**view, "step": "reask"}
    if kind == "skip":
        return None, view
    if kind == "rerated":
        return {"end": "rerated", "parts": parts}, {**view, "discount_ppv": None}
    return {"end": "rated", "parts": parts}, {**view, "discount_ppv": _discount_view(cfg, rs)}


async def _run(body: TestTurn) -> dict[str, Any]:
    fan_id = test_fan_id(f"welcome:{body.chat_id}")
    last = body.fan_state.gif
    if last is None:
        cat_stickers.restore(body.account_id, fan_id, None)
    else:
        cat_stickers.restore(body.account_id, fan_id, last.at.replace(tzinfo=None), last.tag, last.id)
    try:
        out = await _turn_of(body, fan_id)
    finally:
        cat_stickers.restore(body.account_id, fan_id, None)
    parts = out.get("parts") or []
    if turn := out.get("turn"):
        text_times = iter(turn["pace"]["typing_s"])
        gif_delay = turn["gif"]["delay_s"] or 0
        out["typing_s"] = [next(text_times, 0) if isinstance(p, str) else gif_delay for p in parts]
    elif parts and (body.messages or not body.welcome):
        wpm = await load_typing_wpm(body.account_id)
        out["typing_s"] = [round(typing_delay_seconds(p, wpm), 2) if isinstance(p, str) else 0.0 for p in parts]
    else:
        out["typing_s"] = [0.0] * len(parts)
    return out


async def _turn_of(body: TestTurn, fan_id: int) -> dict[str, Any]:
    aid = body.account_id
    gif_state = body.fan_state.gif
    steps = await _rule_steps(aid)
    if body.tuning is not None:
        steps.pop("history_tail", None)
        steps["tuning"] = body.tuning
    model = await _model_of(aid, steps)
    provider = llm_client.MODELS[model].provider
    cfg = await _config(aid, steps, model, llm_capped=False)
    f = _fan_of(aid, fan_id, body.fan_state, body.fan_name)
    typo = dict(body.fan_state.typo)
    c = _candidate(fan_id, body.messages)
    t = wc._Turn(cfg, c, None, None, datetime.utcnow(), wc.TurnOutcome(), f)
    rs, bot = body.fan_state.rate, body.fan_state.bot
    rate: dict[str, Any] | None = None
    bot_view: dict[str, Any] | None = None
    if bot is not None:
        opener = {"arm": wcfi_bot.BOT, "sent_at": "test", "rated_at": "test" if bot.rated else None,
                  "done_at": "test" if bot.done else None}
        if bot.rated_ask:
            opener |= {"trigger": wcfi_bot.ASKED_RATED, "asked_rated_at": t.now.isoformat(),
                       "face_reask_at": "test" if bot.face_reasked else None}
        put_fan_state(f, wcfi_bot.STATE_KEY, opener)

    def reply(rs: RateState | None, bot: BotState | None, rate: dict[str, Any] | None,
              bot_view: dict[str, Any] | None, parts=(), **override: Any) -> dict[str, Any]:
        return {"done": False, "parts": list(parts),
                "fan_state": _state_of(f, typo, gif_state, rs, bot), "facts": _facts_of(f),
                "nickname": build_structured_nickname(f),
                "rate": rate, "bot": bot_view, "fan_msg_n": c.fan_msg_n,
                "cutoff": cfg.max_fan_messages, **override}

    async def close(reason: str, rs: RateState | None, bot: BotState | None,
                    rate: dict[str, Any] | None, bot_view: dict[str, Any] | None) -> dict[str, Any]:
        try:
            ppv = await wc._closing_for(t) if wc._closing_set(cfg) else None
        except wc._OfferUnavailable as e:
            raise HTTPException(status_code=502, detail="The offer selector failed. Retry.") from e
        if not cfg.rate_on or ppv is None:
            return reply(rs, bot, rate, bot_view, done=True, reason=reason, closing_ppv=_closing_view(ppv))
        rs = RateState(close_n=len(body.messages), price_cents=ppv.price_cents, media_ids=list(ppv.media_ids))
        rate = _rate_view(cfg, rs, "chat")
        return reply(rs, bot, rate, bot_view, closing_ppv=_closing_view(ppv))

    if body.welcome and not body.messages:
        text = _custom_message(body.welcome, resolve_fan_name(f), strip_emoji_on=cfg.strip_emoji_on,
                               fallback=cfg.fan_address)
        return reply(rs, bot, rate, bot_view, [text] if text else [])

    turn = pic_rating.current_turn([SimpleNamespace(direction=m.dir, body=m.text, automation_kind=None, media_count=0)
                                    for m in body.messages])
    words = pic_rating.turn_words(turn)
    snap = _rate_snap(body, t, rs) if rs is not None else None
    action = c.rate = wcfi_decide.rate_action(snap) if snap is not None else None
    arm, signal = (None, None) if rs is not None else await wcfi_bot.pick(t, welcome_recorded=True)
    bot_skip = None if arm is not None else signal
    if pic_rating.minor_before_rating(turn, due=action in ("ask", "rate") or (bot is not None and body.photo)
                                      or arm == wcfi_bot.BOT):
        rate = _rate_view(cfg, rs, "rate", **_SEEN_NONE) if rs is not None else None
        bot_view = {"step": "rate", **_SEEN_NONE} if bot is not None else None
        return reply(rs, bot, rate, bot_view, done=True, reason="flagged", closing_ppv=None)

    if not turn and body.photo and not body.bought:
        raise HTTPException(status_code=422, detail="A photo needs a fan turn.")
    if (await llm_client.cap_state(aid, provider, model))["capped"]:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL)

    t.t0 = time.monotonic()
    if rs is not None:
        res, rate = await _rate_turn(body, t, rs, snap, action, words)
        if res is not None and "end" in res:
            return reply(rs, bot, rate, bot_view, res.get("parts") or [], done=True, reason=res["end"], closing_ppv=None)
        if res is not None:
            rs = res["rate"]
            return reply(rs, bot, {**rate, "asked": True, "turns": 0}, bot_view, res["parts"])
    else:
        if bot is not None and not bot.done and body.photo:
            kind, parts, seen = await _pic_turn(body, t, bot.reasked, words, package=bot.rated_ask,
                                                face_reasked=bot.face_reasked)
            bot_view = {"step": "rate", **seen}
            if kind == "flagged":
                return reply(rs, bot, rate, {**bot_view, "step": "flagged"}, done=True, reason="flagged",
                             closing_ppv=None)
            if kind in ("rated", "rerated", "reask", "face_reask"):
                bot = bot.model_copy(update={"reask": {"reasked": True}, "face_reask": {"face_reasked": True}}.get(
                    kind, {"rated": True}))
                bot_view["step"] = kind
                return reply(rs, bot, rate, bot_view, parts)
            if kind == "face_only":
                bot = bot.model_copy(update={"done": True})
                bot_view["step"] = kind
        if wcfi_decide.past_cutoff(wc._gather_done(f, wcfi_decide.asked_topics(f), cfg.settings), c.fan_msg_n,
                                   cfg.max_fan_messages):
            return await close("cutoff", rs, bot, rate, bot_view)
    if c.last_in_id is not None:
        await wc._turn_fill_facts(t, save=False, purpose=PURPOSE)
    asked = wcfi_decide.asked_topics(f)
    finished, opener = wc._gather_lane(t, asked)
    if finished and rs is None:
        return await close("gathered", rs, bot, rate, bot_view)
    if bot_skip:
        bot_view = {"step": bot_skip, "bucket": None, "desc": None}
    elif arm == wcfi_bot.BOT and signal == wcfi_bot.ASKED_RATED:
        bot = BotState(asked_n=len(body.messages), rated_ask=True)
        bot_view = {"step": "rated_ask", "bucket": None, "desc": None, "trigger": wcfi_bot.ASKED_RATED}
        return reply(rs, bot, rate, bot_view, cfg.settings.bot_rated_lines)
    elif arm == wcfi_bot.BOT:
        f.turn_counter = int(f.turn_counter or 0) + 1
        bot = BotState(asked_n=len(body.messages))
        bot_view = {"step": "opener", "bucket": None, "desc": None,
                    "trigger": wcfi_bot.ASKED if wcfi_bot.asks_if_bot(c.messages) else "arm"}
        return reply(rs, bot, rate, bot_view, cfg.settings.bot_opener_lines)
    lang = _language.resolve_language(cfg.account_lang, None)
    if gif_state is not None:
        put_fan_state(f, wc.GIF_KEY, {"sent_at": gif_state.at.isoformat(), "n": gif_state.n})
    gif_mode, gif_why = wc._turn_gif_mode(t, opener)
    gen = await wc._turn_generate(t, asked, opener, lang, gif_mode, purpose=PURPOSE)
    if gen is None:
        raise HTTPException(status_code=502, detail="The AI reply failed. Retry.")
    raw, presented = gen
    if (asking := wc.gif_mode_when_asking(gif_mode, presented)) != gif_mode:
        gif_mode, gif_why = asking, f"{gif_why}, asks a question"
    raw, tag = await wc._turn_tag_and_finalize(t, raw, gif_mode, lang, purpose=PURPOSE)
    f.turn_counter = int(f.turn_counter or 0) + 1
    parts = await wc._turn_shape(t, raw, lang, tag, typo_state=typo)
    gid = tag and cat_stickers.pick_gif(tag, random.Random(f"gif:{aid}:{fan_id}:{c.last_body}"), aid, fan_id,
                                        voice=cfg.voice_blocks.voice)
    if parts is None or not (parts or gid):
        raise HTTPException(status_code=502, detail=f"The reply was dropped ({t.out.kind}). Retry.")
    target = wc._primary_ask_target(presented, cfg.settings) if parts else None
    if target:
        f.questions_asked = json.dumps(wc._asked_after(target, asked))
    delay = None
    if gid:
        cat_stickers.mark_sent(aid, fan_id, now=t.now, tag=tag, gif_id=gid)
        gif_state = GifState(at=t.now, tag=tag, id=gid, n=wc.gif_count(f) + 1)
        delay = round(wc.gif_delay_s(fan_id, gid), 2)
    gif = {"mode": gif_mode, "why": gif_why, "tag": tag if gid else None, "delay_s": delay}
    return reply(rs, bot, rate, bot_view, [*parts, *([{"gif": gid, "tag": tag}] if gid else [])], turn=_turn_view(t, parts, target, gif))



def _turn_view(t, parts: list[str], asked_key: str | None, gif: dict[str, Any]) -> dict[str, Any]:
    s, info = t.cfg.settings, t.info
    typing = [typing_delay_seconds(p, t.cfg.typing_wpm) for p in parts]
    if not parts and gif["delay_s"] is not None:
        typing = [gif["delay_s"]]
    plan = wc._turn_pace(t, typing)
    return {"pace": {**plan.to_json(), "on": s.pace_on},
            "jev": None if info is None else {"kind": info.kind, "pick": info.pick, "fired": list(info.fired),
                                              "gif_fits": info.gif_fits, "gif_alone": info.gif_alone},
            "gif": gif, "extract_ran": t.extract_ran, "asked": asked_key}


_running: set[str] = set()


@router.post("/admin/welcome-chatter/test/turn")
async def welcome_chatter_test_turn(body: TestTurn) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    # Owner decision: every test turn bills the creator's LLM budget, so chatter sessions get no test chat.
    if agency_chatter() is not None:
        raise HTTPException(status_code=403, detail="Test chat is for the owner only.")
    if body.tuning is not None and (errors := wcfi_settings.validate(body.tuning)):
        raise HTTPException(status_code=422, detail=wcfi_settings.error_detail(errors))
    claim = body.account_id
    if claim in _running:
        raise HTTPException(status_code=409, detail="A test chat for this creator is still replying.")
    _running.add(claim)
    try:
        return await _run(body)
    except LLMCapExceeded as e:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL) from e
    finally:
        _running.discard(claim)


@router.get("/admin/welcome-chatter/rules")
async def welcome_chatter_rules(account_id: str = Query(min_length=1, pattern=r"\S")) -> dict[str, Any]:
    assert_account_owned(account_id)
    steps = await _rule_steps(account_id)
    cfg = await _config(account_id, steps, await _model_of(account_id, steps), llm_capped=True)
    return wcfi_rules.rules(cfg)


@router.get("/admin/welcome-chatter/results")
async def welcome_chatter_results(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    return {**await wcfi_offers.results(account_id), "opener_arms": await wcfi_bot.results(account_id)}
