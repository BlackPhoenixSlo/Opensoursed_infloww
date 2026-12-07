from __future__ import annotations

import json
import random
import time
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

import inbound_describe
import llm_client
from auth import assert_account_owned
from automation_registry import kind_family
from automations import _language, cat_stickers, full_ai_photo, wcfi_decide
from automations import wcfi_bot, wcfi_offers, wcfi_rate, wcfi_rules, wcfi_settings
from automations import welcome_chatter_for_info as wc
from automations._model_pick import resolve_model
from automations._textutil import is_substantive_msg, nonempty
from automations._typing_hold import load_typing_wpm, typing_delay_seconds
from automations.fan_state import put_fan_state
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


class RateState(BaseModel):
    close_n: int = Field(ge=0, le=MAX_MESSAGES)
    asked_n: int | None = Field(None, ge=0, le=MAX_MESSAGES)
    price_cents: int = Field(0, ge=0, le=1_000_000)
    media_ids: list[int] = Field(default_factory=list, max_length=200)


class BotState(BaseModel):
    asked_n: int = Field(ge=0, le=MAX_MESSAGES)
    rated: bool = False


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
    bot_opener: bool = False

    @model_validator(mode="after")
    def _his_turn(self):
        if self.messages and self.messages[-1].dir != "in" and not self.bought:
            raise ValueError("the fan must have the last message")
        bot = self.fan_state.bot
        if self.fan_state.rate is None and (self.bought or (self.photo and (bot is None or bot.rated))):
            raise ValueError("a photo only counts after the bot opener or the closing PPV, a buy after the PPV")
        return self


def _fan_of(account_id: str, fan_id: int, st: FanState) -> Fan:
    f = Fan(account_id=account_id, fan_id=fan_id)
    for k in _TEXT_FIELDS:
        setattr(f, k, getattr(st, k))
    f.likes_boobs, f.likes_ass = st.likes_boobs, st.likes_ass
    f.questions_asked = json.dumps(sorted(set(st.questions_asked)))
    f.turn_counter = st.turn_counter
    return f


def _state_of(f: Fan, typo: dict[str, Any], gif: GifState | None, rate: RateState | None = None,
              bot: BotState | None = None) -> dict[str, Any]:
    return {**{k: getattr(f, k) for k in _TEXT_FIELDS},
            "likes_boobs": bool(f.likes_boobs), "likes_ass": bool(f.likes_ass),
            "questions_asked": sorted(wcfi_decide.asked_topics(f)),
            "turn_counter": int(f.turn_counter or 0), "typo": typo,
            "gif": gif.model_dump(mode="json") if gif else None,
            "rate": None if rate is None else rate.model_dump(),
            "bot": None if bot is None else bot.model_dump()}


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


def _rate_view(cfg, rs: RateState, step: str, turns: int = 0, **extra: Any) -> dict[str, Any]:
    return {"step": step, "turns": turns, "after": cfg.settings.rate_after_exchanges,
            "asked": rs.asked_n is not None, "bucket": None, "desc": None, **extra}


async def _judge(body: TestTurn, cfg) -> tuple[str | None, str | None, str]:
    try:
        still, _ = full_ai_photo.upload_still(body.photo or "")
    except full_ai_photo.Refused as e:
        raise HTTPException(status_code=e.status, detail=e.msg) from e
    words = body.messages[-1].text if body.messages else ""
    desc, bucket = await wcfi_rate.judge(cfg.account_id, still, fan_id=None, words=words,
                                         purpose=inbound_describe.PURPOSE_TEST)
    return desc, bucket, words


async def _rate_turn(body: TestTurn, t, rs: RateState) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cfg = t.cfg
    anchor = rs.asked_n if rs.asked_n is not None else rs.close_n
    turns = wcfi_decide.fan_turns(m.dir for m in body.messages[anchor:])
    if body.bought or not cfg.rate_on:
        return {"end": "bought" if body.bought else "graduated"}, _rate_view(cfg, rs, "graduate", turns)
    bot_rated = body.fan_state.bot is not None and body.fan_state.bot.rated
    snap = wcfi_decide.RateSnap(bought=False, expired=False, rated=False, asked=rs.asked_n is not None or bot_rated,
                                pic=bool(body.photo) and not bot_rated, turns=turns, after=cfg.settings.rate_after_exchanges)
    action = wcfi_decide.rate_action(snap)
    view = _rate_view(cfg, rs, action, turns)
    if action == "graduate":
        return {"end": "no_pic"}, view
    if action == "ask":
        return {"parts": [cfg.settings.rate_ask_line],
                "rate": rs.model_copy(update={"asked_n": len(body.messages)})}, view
    if action != "rate":
        return None, view
    desc, bucket, words = await _judge(body, cfg)
    view.update(bucket=bucket, desc=desc)
    if wcfi_rate.flags(bucket):
        return {"end": "flagged"}, {**view, "desc": None}
    if bucket not in wcfi_rate.FLATTERING:
        return None, view
    lang = _language.resolve_language(cfg.account_lang, None)
    parts = await wcfi_rate.write_rating(t, bucket, desc or "", words, purpose=PURPOSE, lang=lang)
    if not parts:
        raise HTTPException(status_code=502, detail=f"The rating was dropped ({t.out.kind}). Retry.")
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
    if out.get("parts") and "turn" not in out:
        wpm = await load_typing_wpm(body.account_id)
        out["typing_s"] = [round(typing_delay_seconds(p, wpm), 2) if isinstance(p, str) else 0.0 for p in out["parts"]]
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
    if (await llm_client.cap_state(aid, provider, model))["capped"]:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL)
    cfg = await _config(aid, steps, model, llm_capped=False)
    f = _fan_of(aid, fan_id, body.fan_state)
    typo = dict(body.fan_state.typo)
    c = _candidate(fan_id, body.messages)
    t = wc._Turn(cfg, c, None, None, datetime.utcnow(), wc.TurnOutcome(), f)
    common: dict[str, Any] = {"fan_msg_n": c.fan_msg_n, "cutoff": cfg.max_fan_messages, "bot": None}
    rs, bot = body.fan_state.rate, body.fan_state.bot
    rate: dict[str, Any] | None = None
    if bot is not None:
        put_fan_state(f, wcfi_bot.STATE_KEY, {"arm": wcfi_bot.BOT, "sent_at": "test"})

    def done(reason: str, ppv=None, **extra: Any) -> dict[str, Any]:
        return {"done": True, "reason": reason, "closing_ppv": _closing_view(ppv),
                "fan_state": _state_of(f, typo, gif_state, rs, bot), "facts": _facts_of(f), "rate": rate,
                **common, **extra}

    async def close(reason: str) -> dict[str, Any]:
        ppv = await wc._closing_for(t) if wc._closing_set(cfg) else None
        if not cfg.rate_on or ppv is None:
            return done(reason, ppv)
        st = RateState(close_n=len(body.messages), price_cents=ppv.price_cents, media_ids=list(ppv.media_ids))
        return {"done": False, "parts": [], "closing_ppv": _closing_view(ppv),
                "fan_state": _state_of(f, typo, gif_state, st, bot), "facts": _facts_of(f),
                "rate": _rate_view(cfg, st, "chat"), **common}

    t.t0 = time.monotonic()
    if rs is not None:
        res, rate = await _rate_turn(body, t, rs)
        if res is not None and "end" in res:
            return done(res["end"], parts=res.get("parts") or [])
        if res is not None:
            return {"done": False, "parts": res["parts"],
                    "fan_state": _state_of(f, typo, gif_state, res["rate"], bot),
                    "facts": _facts_of(f), "rate": {**rate, "asked": True, "turns": 0}, **common}
    elif wcfi_decide.past_cutoff(wc._gather_done(f, wcfi_decide.asked_topics(f), cfg.settings), c.fan_msg_n,
                                 cfg.max_fan_messages):
        return await close("cutoff")
    elif bot is not None and not bot.rated and body.photo:
        desc, bucket, words = await _judge(body, cfg)
        common["bot"] = {"step": "rate", "bucket": bucket, "desc": desc}
        if wcfi_rate.flags(bucket):
            common["bot"]["desc"] = None
            return done("flagged", parts=[])
        if bucket in wcfi_rate.FLATTERING:
            lang = _language.resolve_language(cfg.account_lang, None)
            parts = await wcfi_rate.write_rating(t, bucket, desc or "", words, purpose=PURPOSE, lang=lang)
            if not parts:
                raise HTTPException(status_code=502, detail=f"The rating was dropped ({t.out.kind}). Retry.")
            bot = bot.model_copy(update={"rated": True})
            common["bot"]["step"] = "rated"
            return {"done": False, "parts": parts, "fan_state": _state_of(f, typo, gif_state, rs, bot),
                    "facts": _facts_of(f), "rate": rate, **common}
    if c.last_in_id is not None:
        await wc._turn_fill_facts(t, save=False, purpose=PURPOSE)
    asked = wcfi_decide.asked_topics(f)
    finished, opener = wc._gather_lane(t, asked)
    if finished and rs is None:
        return await close("gathered")
    if body.bot_opener and rs is None and bot is None and wcfi_decide.fan_turns(m.dir for m in body.messages) == 1:
        keys = cfg.rate_keys or await wcfi_rate.keys_ready(aid)
        if cfg.bot_blocked or not keys:
            common["bot"] = {"step": "blocked" if cfg.bot_blocked else "no_keys", "bucket": None, "desc": None}
        else:
            f.turn_counter = int(f.turn_counter or 0) + 1
            bot = BotState(asked_n=len(body.messages))
            common["bot"] = {"step": "opener", "bucket": None, "desc": None}
            return {"done": False, "parts": list(cfg.settings.bot_opener_lines),
                    "fan_state": _state_of(f, typo, gif_state, rs, bot), "facts": _facts_of(f), "rate": rate,
                    **common}
    lang = _language.resolve_language(cfg.account_lang, None)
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
        gif_state = GifState(at=t.now, tag=tag, id=gid)
        delay = round(wc.gif_delay_s(fan_id, gid), 2)
    gif = {"mode": gif_mode, "why": gif_why, "tag": tag if gid else None, "delay_s": delay}
    return {"done": False, "parts": [*parts, *([{"gif": gid, "tag": tag}] if gid else [])],
            "fan_state": _state_of(f, typo, gif_state, rs, bot), "facts": _facts_of(f),
            "turn": _turn_view(t, parts, target, gif), "rate": rate, **common}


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
