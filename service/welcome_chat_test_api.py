from __future__ import annotations

import json
import logging
import random
import time
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

import llm_client
from auth import assert_account_owned
from automation_registry import kind_family
from automations import _language, _welcome_pace, wcfi_decide
from automations import wcfi_offers, wcfi_rules, wcfi_settings
from automations import welcome_chatter_for_info as wc
from automations._model_pick import resolve_model
from automations._textutil import is_substantive_msg, nonempty
from automations._typing_hold import typing_delay_seconds
from automations.full_ai_test import test_fan_id
from db.engine import get_session
from db.models import AutomationRule, Fan
from llm_client import LLMCapExceeded, LLMKeyError
from permissions import agency_chatter

KIND = "welcome_chatter_for_info"
PURPOSE = "welcome_chatter_test"
MAX_MESSAGES = 400
_CAP_DETAIL = "Today's AI limit for this creator is reached."
_TEXT_FIELDS = (*wc._EXTRACT_FIELDS, "recent_events", "persona_claims_json",
                "persona_age_claimed", "persona_location_claimed", "persona_job_claimed")
_TYPO_STATE_MAX = 4000

router = APIRouter()
log = logging.getLogger("of-relay.welcome_chat_test_api")


class Msg(BaseModel):
    dir: Literal["in", "out"]
    text: str = Field(max_length=2000)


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

    @field_validator("typo")
    @classmethod
    def _typo_small(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, default=str)) > _TYPO_STATE_MAX:
            raise ValueError("typo state too large")
        return v


class TestTurn(BaseModel):
    account_id: str
    chat_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    messages: list[Msg] = Field(default_factory=list, max_length=MAX_MESSAGES)
    fan_state: FanState = Field(default_factory=FanState)
    tuning: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _his_turn(self):
        if self.messages and self.messages[-1].dir != "in":
            raise ValueError("the fan must have the last message")
        return self


def _fan_of(account_id: str, fan_id: int, st: FanState) -> Fan:
    f = Fan(account_id=account_id, fan_id=fan_id)
    for k in _TEXT_FIELDS:
        setattr(f, k, getattr(st, k))
    f.likes_boobs, f.likes_ass = st.likes_boobs, st.likes_ass
    f.questions_asked = json.dumps(sorted(set(st.questions_asked)))
    f.turn_counter = st.turn_counter
    return f


def _state_of(f: Fan, typo: dict[str, Any]) -> dict[str, Any]:
    return {**{k: getattr(f, k) for k in _TEXT_FIELDS},
            "likes_boobs": bool(f.likes_boobs), "likes_ass": bool(f.likes_ass),
            "questions_asked": sorted(wcfi_decide.asked_topics(f)),
            "turn_counter": int(f.turn_counter or 0), "typo": typo}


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
    for m in messages:
        c.messages.append((m.dir, m.text))
        c.last_dir, c.last_body = m.dir, m.text
        if m.dir == "in":
            c.last_in_body = m.text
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
            "offer": ppv.offer, "why": ppv.why}


async def _model_of(aid: str, steps: dict[str, Any]) -> str:
    override = steps.get("model")
    return await resolve_model(aid, wc._PURPOSE, override if isinstance(override, str) else None)


async def _config(aid: str, steps: dict[str, Any], model: str, *, llm_capped: bool):
    payload = {**{k: steps[k] for k in wc._RULE_SETTING_KEYS if k in steps}, "dry_run": True}
    return await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=llm_capped)


async def _run(body: TestTurn) -> dict[str, Any]:
    aid = body.account_id
    steps = await _rule_steps(aid)
    if body.tuning is not None:
        steps = {**{k: v for k, v in steps.items() if k != "history_tail"}, "tuning": body.tuning}
    model = await _model_of(aid, steps)
    provider = llm_client.MODELS[model].provider
    if (await llm_client.cap_state(aid, provider, model))["capped"]:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL)
    cfg = await _config(aid, steps, model, llm_capped=False)
    fan_id = test_fan_id(f"welcome:{body.chat_id}")
    f = _fan_of(aid, fan_id, body.fan_state)
    typo = dict(body.fan_state.typo)
    c = _candidate(fan_id, body.messages)
    t = wc._Turn(cfg, c, None, None, datetime.utcnow(), wc.TurnOutcome(), f)
    common = {"fan_msg_n": c.fan_msg_n, "cutoff": cfg.max_fan_messages}

    async def done(reason: str) -> dict[str, Any]:
        ppv = await wc._closing_for(t) if wc._closing_set(cfg) else None
        return {"done": True, "reason": reason, "closing_ppv": _closing_view(ppv),
                "fan_state": _state_of(f, typo), "facts": _facts_of(f), **common}

    if wcfi_decide.past_cutoff(wc._gather_done(f, wcfi_decide.asked_topics(f), cfg.settings), c.fan_msg_n,
                               cfg.max_fan_messages):
        return await done("cutoff")
    t.t0 = time.monotonic()
    if any(d == "in" for d, _ in c.messages):
        t.info = await wc._ask_jev(cfg, c, f, wcfi_decide.asked_topics(f))
        if (gate := wc._extract_gate(f, c, t.info)) is not None:
            cand, tail = gate
            t.extract_ran = wc._extract_worthwhile(f, cand)
            try:
                updates = await wc._extract_facts(aid, fan_id, f, cand, cfg.model, tail,
                                                  purpose=PURPOSE, persona=cfg.persona)
            except (LLMCapExceeded, LLMKeyError):
                raise
            except Exception:
                log.warning("welcome_chat_test fact-extract failed account=%s", aid, exc_info=True)
                updates = {}
            for k, v in updates.items():
                setattr(f, k, v)
    asked = wcfi_decide.asked_topics(f)
    finished, opener = wc._gather_lane(t, asked)
    if finished:
        return await done("gathered")
    lang = _language.resolve_language(cfg.account_lang, None)
    gen = await wc._turn_generate(t, asked, opener, lang, "skip", purpose=PURPOSE)
    if gen is None:
        raise HTTPException(status_code=502, detail="The AI reply failed. Retry.")
    raw, presented = gen
    raw, _ = await wc._turn_tag_and_finalize(t, raw, "skip", lang, purpose=PURPOSE)
    f.turn_counter = int(f.turn_counter or 0) + 1
    parts = await wc._turn_shape(t, raw, lang, None, typo_state=typo)
    if not parts:
        raise HTTPException(status_code=502, detail=f"The reply was dropped ({t.out.kind}). Retry.")
    if target := wc._primary_ask_target(presented, cfg.settings):
        f.questions_asked = json.dumps(wc._asked_after(target, asked))
    return {"done": False, "parts": parts, "fan_state": _state_of(f, typo), "facts": _facts_of(f),
            "turn": _turn_view(t, parts, target), **common}


def _turn_view(t, parts: list[str], asked_key: str | None) -> dict[str, Any]:
    s, info = t.cfg.settings, t.info
    typing = [typing_delay_seconds(p, t.cfg.typing_wpm) for p in parts]
    _, _, run = wc._fan_turn(t.c.messages)
    plan = _welcome_pace.plan(" ".join(run), info.kind if info is not None else None, typing,
                              time.monotonic() - t.t0, wpm=s.read_wpm, think=s.think,
                              rng=random.Random(f"pace:{t.c.fan_id}:{len(t.c.messages)}"))
    return {"pace": {**plan.to_json(), "on": s.pace_on},
            "jev": None if info is None else {"kind": info.kind, "pick": info.pick, "fired": list(info.fired)},
            "extract_ran": t.extract_ran, "asked": asked_key}


_running: set[tuple[str, str]] = set()


@router.post("/admin/welcome-chatter/test/turn")
async def welcome_chatter_test_turn(body: TestTurn) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    # Owner decision: every test turn bills the creator's LLM budget, so chatter sessions get no test chat.
    if agency_chatter() is not None:
        raise HTTPException(status_code=403, detail="Test chat is for the owner only.")
    if body.tuning is not None and (errors := wcfi_settings.validate(body.tuning)):
        raise HTTPException(status_code=422, detail=wcfi_settings.error_detail(errors))
    claim = (body.account_id, body.chat_id)
    if claim in _running:
        raise HTTPException(status_code=409, detail="This test chat is still replying.")
    _running.add(claim)
    try:
        return await _run(body)
    except LLMCapExceeded as e:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL) from e
    finally:
        _running.discard(claim)


@router.get("/admin/welcome-chatter/rules")
async def welcome_chatter_rules(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    steps = await _rule_steps(account_id)
    cfg = await _config(account_id, steps, await _model_of(account_id, steps), llm_capped=True)
    return wcfi_rules.rules(cfg)


@router.get("/admin/welcome-chatter/results")
async def welcome_chatter_results(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    return await wcfi_offers.results(account_id)
