from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import random
import time
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select

import inbound_describe
import llm_client
from auth import assert_account_owned
from automation_catalog import create_payload
from automation_registry import kind_family
from automations import _language, cat_stickers, full_ai_photo, wcfi_decide
from automations import pic_rating, wcfi_bot, wcfi_bundle, wcfi_early, wcfi_offers, wcfi_rate, wcfi_rules, wcfi_sell, wcfi_settings
from automations import wcfi_personal_ask, wcfi_react, wcfi_signals, wcfi_style
from automations._bubbles import _history_text, _strip_html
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
from llm_client import LLMCapExceeded, LLMConfigError
from permissions import agency_chatter
from vault_ai_vision_decide import describe_selection, live_describable, prompt_variant

KIND = "welcome_chatter_for_info"
PURPOSE = "welcome_chatter_test"
MAX_MESSAGES = 400 + wcfi_settings.SELL_CAP
_CAP_DETAIL = "Today's AI limit for this creator is reached."
_END_OF = {"too_long": "cutoff", "info": "gathered", "early_ask": "early_ask"}
_TEXT_FIELDS = (*wc._EXTRACT_FIELDS, "recent_events", "persona_claims_json",
                "persona_age_claimed", "persona_location_claimed", "persona_job_claimed")
_TYPO_STATE_MAX = 4000

log = logging.getLogger("of-relay.welcome_chat_test_api")
router = APIRouter()


class Msg(BaseModel):
    dir: Literal["in", "out"]
    text: str = Field(max_length=2000)
    unsent: bool = False
    desc: str | None = Field(None, max_length=2000)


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
    discounts: int = Field(0, ge=0, le=len(wcfi_rate.SLOTS))
    first_discount_cents: int = Field(0, ge=0, le=1_000_000)
    quoted_cents: int = Field(0, ge=0, le=1_000_000)
    teased: Literal["haggle", "content"] | None = None
    ask_trigger: Literal["haggle", "content"] | None = None
    haggle_arm: Literal["offer", "tease"] | None = None
    nudges: int = Field(0, ge=0, le=int(wcfi_settings.LIMITS["haggle_max_nudges"][1]))
    shown: bool = False
    pic_asks: int = Field(0, ge=0, le=int(wcfi_settings.LIMITS["rate_nopic_asks"][1]) + 1)
    nopic: bool = False
    quoted_cents: int = Field(0, ge=0, le=1_000_000)
    opener_owed: bool | None = None


class BotState(BaseModel):
    asked_n: int = Field(ge=0, le=MAX_MESSAGES)
    rated: bool = False
    reasked: bool = False
    rated_ask: bool = False
    face_reasked: bool = False
    done: bool = False
    discount_ask: bool = False
    pic_asks: int = Field(0, ge=0, le=int(wcfi_settings.LIMITS["rate_nopic_asks"][1]) + 1)
    nopic: bool = False
    quoted_cents: int = Field(0, ge=0, le=1_000_000)
    discount_due: bool | None = None


class EarlyState(BaseModel):
    asked_n: int = Field(ge=1, le=MAX_MESSAGES)
    teased_n: int = Field(0, ge=0, le=MAX_MESSAGES)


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
    is_name_real: bool = True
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
    early: EarlyState | None = None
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
    f.likes_boobs, f.likes_ass, f.is_name_real = st.likes_boobs, st.likes_ass, st.is_name_real
    f.questions_asked = json.dumps(sorted(set(st.questions_asked)))
    f.turn_counter = st.turn_counter
    if st.ratings:
        recs = [r.model_dump(exclude={k for k in ("kind", "face") if getattr(r, k) is None}) for r in st.ratings]
        put_fan_state(f, pic_rating.STATE_KEY, {"rating": recs[0], "history": recs[1:]})
    if st.early is not None:
        put_fan_state(f, wcfi_early.STATE_KEY, st.early.model_dump())
    return f


def _state_of(f: Fan, typo: dict[str, Any], gif: GifState | None, rate: RateState | None = None,
              bot: BotState | None = None) -> dict[str, Any]:
    early = wcfi_early.state_of(f)
    return {**{k: getattr(f, k) for k in _TEXT_FIELDS},
            "likes_boobs": bool(f.likes_boobs), "likes_ass": bool(f.likes_ass), "is_name_real": f.is_name_real is not False,
            "questions_asked": sorted(wcfi_decide.asked_topics(f)),
            "turn_counter": int(f.turn_counter or 0), "typo": typo,
            "gif": gif.model_dump(mode="json") if gif else None,
            "rate": None if rate is None else rate.model_dump(
                exclude={k for k, drop in (("first_discount_cents", not rate.first_discount_cents),
                                           ("opener_owed", rate.opener_owed is None)) if drop}),
            "bot": None if bot is None else bot.model_dump(
                exclude={k for k, drop in (("quoted_cents", not bot.quoted_cents),
                                           ("discount_due", bot.discount_due is None)) if drop}),
            "early": EarlyState.model_validate(early).model_dump() if early.get("asked_n") else None,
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


def _candidate(fan_id: int, messages: list[Msg], photo: bool = False) -> wc._Candidate:
    c = wc._Candidate(fan_id)
    c.turn_photo = photo
    for i, m in enumerate(messages):
        c.messages.append((m.dir, _history_text(m.dir, m.text, m.desc)))
        c.msg_ids.append(i)
        c.last_dir, c.last_body = m.dir, m.text
        if m.dir == "in":
            if m.desc:
                c.said[i] = _history_text("in", m.text, None)
            c.last_in_body, c.last_in_id = m.text, f"test{i}"
            c.fan_msg_n += is_substantive_msg(m.text)
    return c


def _signal_view(s: wcfi_signals.Signal | None) -> dict[str, Any] | None:
    if s is None:
        return None
    on = ((wcfi_signals.PRICE, s.price_ask), (wcfi_signals.BOT, s.bot),
          (wcfi_signals.CONTENT, s.content), (wcfi_signals.STOP, s.stop))
    why = [x for x in (s.fallback, s.talk_fallback) if x not in (None, "not_due", "unseen")]
    return {"fired": [q for q, yes in on if yes], "fallback": why[0] if why else s.fallback}


async def _rule_steps(account_id: str) -> dict[str, Any]:
    async with get_session() as s:
        raw = (await s.execute(
            select(AutomationRule.steps_json).where(
                AutomationRule.account_id == account_id, AutomationRule.kind.in_(kind_family(KIND)))
            .order_by(AutomationRule.is_enabled.desc(), AutomationRule.id).limit(1)
        )).scalar_one_or_none()
    if raw is None:
        return {**create_payload(KIND), "closing_ppv_price_cents": wc._CLOSING_PPV_DEFAULT_PRICE_CENTS}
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


async def _offer_tease_left(aid: str, offers) -> bool:
    try:
        for o in offers:
            ids = [m for ref in o.refs for m in await wcfi_offers.folder_media(aid, ref)]
            if ids and await wcfi_bundle.tease_items(aid, ids, wcfi_bundle.tiers_of(o.explicit)):
                return True
    except Exception:  # noqa: BLE001 — offer_media degrades the same read to "no offer media"
        log.exception("closing_missing offer read failed account=%s", aid)
    return False


async def _closing_missing(aid: str, steps: dict[str, Any], cfg) -> dict[str, Any]:
    if not wc._closing_set(cfg) and steps.get("closing_all_folders") is not True:
        return {"why": "not_set"}
    async with get_session() as s:
        items = (await s.execute(select(func.count()).where(live_describable(aid)))).scalar_one()
        left = (await s.execute(select(func.count()).where(
            describe_selection(aid, "undescribed", prompt_variant("v2"))))).scalar_one()
    described = int(items) - int(left)
    if cfg.closing is not None or await _offer_tease_left(aid, cfg.offers):
        why = "nothing_left"
    else:
        why = "no_tease" if described else "not_described"
    return {"why": why, "items": int(items), "described": described}


async def _sell_view(t, ppv) -> dict[str, Any] | None:
    if ppv is None:
        return None
    sp = wcfi_sell.plan(t, ppv)
    parts = await wcfi_sell.shape(t, sp.lines) if wcfi_sell.sends(t, sp) else []
    return {"arm": sp.arm, "n": len(sp.lines), "parts": parts,
            "typing_s": [round(typing_delay_seconds(p, t.cfg.typing_wpm), 2) for p in parts]}


async def _model_of(aid: str, steps: dict[str, Any]) -> str:
    override = steps.get("model")
    return await resolve_model(aid, wc._PURPOSE, override if isinstance(override, str) else None)


async def _config(aid: str, steps: dict[str, Any], model: str, *, llm_capped: bool):
    payload = {**{k: steps[k] for k in wc._RULE_SETTING_KEYS if k in steps}, "dry_run": True}
    return await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model,
                                     llm_capped=llm_capped, generate_day_log=False, inherit_rule_settings=False)


def _close_of(rs: RateState) -> dict[str, Any]:
    return {"price_cents": rs.price_cents, "media_ids": list(rs.media_ids)}


def _deduped_ppv(view: dict[str, Any] | None, prev: str) -> dict[str, Any] | None:
    if not view or not (ppv := view.get("discount_ppv")):
        return view
    return {**view, "discount_ppv": {**ppv, "text": wcfi_style.drop_repeat_emoji([ppv["text"]], prev)[0]}}


def _discount_state(rs: RateState, at: Any = None) -> dict[str, Any]:
    st: dict[str, Any] = {"quoted_cents": rs.quoted_cents}
    if rs.first_discount_cents:
        st[f"{wcfi_rate._slot(1)}_cents"] = rs.first_discount_cents
    if at is not None:
        st.update({f"{wcfi_rate._slot(n)}_at": at for n in wcfi_rate.SLOTS[:rs.discounts]})
    elif rs.discounts:
        st[f"{wcfi_rate._slot(1)}_at"] = True
    return st


def _discount_view(cfg, rs: RateState, caption: str | None = None, *,
                   quoted_cents: int = 0) -> dict[str, Any] | None:
    offer = wcfi_rate.discount_offer_for(2 if rs.discounts else 1, _close_of(rs), _discount_state(rs),
                                         cfg.settings, caption, quoted_cents=quoted_cents)
    if offer is None:
        return None
    media, cents, text, pct = offer
    return {"text": text, "price_cents": cents, "media_ids": media, "pct": pct}


def _settle(f: Fan, rs: RateState, now: datetime) -> None:
    at = now.isoformat()
    f.gather_close_at = now
    put_fan_state(f, wcfi_offers.STATE_KEY, _close_of(rs))
    put_fan_state(f, pic_rating.STATE_KEY, {**wcfi_rate.state_of(f), "close_at": at, "done_at": at,
                                            **_discount_state(rs, at),
                                            **({"done_reason": "rated_nopic"} if rs.nopic else {})})


_SEEN_NONE = {"bucket": None, "desc": None, "fields": None, "probs": None, "score": None, "json": None}


def _rate_view(cfg, rs: RateState, step: str, turns: int = 0, **extra: Any) -> dict[str, Any]:
    return {"step": step, "turns": turns, "after": cfg.settings.rate_after_exchanges,
            "asked": rs.asked_n is not None, **_SEEN_NONE, **extra}


async def _pic_turn(body: TestTurn, t, reasked: bool, words: str, *, package: bool = False,
                    face_reasked: bool = False,
                    discount_face: bool = False) -> tuple[str, list[str], dict[str, Any], bool]:
    cfg = t.cfg
    try:
        still, _ = full_ai_photo.upload_still(body.photo or "")
    except full_ai_photo.Refused as e:
        raise HTTPException(status_code=e.status, detail=e.msg) from e
    t0 = time.monotonic()
    j = await pic_rating.judge(cfg.account_id, still, fan_id=None, words=words, purpose=inbound_describe.PURPOSE_TEST)
    if pic_rating.age_gate(j.read, cfg.account_id, None):
        return "flagged", [], dict(_SEEN_NONE), False
    dump = _judged_json(j, words, time.monotonic() - t0)
    seen = {**pic_rating.rating_view({"bucket": j.bucket, "desc": j.read.desc if j.read else None,
                                     "fields": j.read.fields if j.read else None,
                                     "score": pic_rating.SCORES.get(j.bucket or "")}),
            "probs": None if j.probs is None else {k: v for k, v in j.probs.items() if math.isfinite(v)},
            "json": dump}
    face = pic_rating.face_view(j.read)
    kind, step = wcfi_rate.package_plan(j.bucket if j.read else None, face, face_reasked) if package else (None, None)
    if package:
        dump.update(kind=kind, face=face)
        seen.update(kind=kind, face=face)
    lang = _language.resolve_language(cfg.account_lang, None)
    if step == "face_only":
        dump["verdict"] = "face_only"
        return "face_only", [], seen, False
    if step == "face_reask":
        if discount_face:
            await wc._scene_due(t)
        line = wcfi_bot.discount_ask_lines(cfg.account_id, t.f, cfg.settings)[-1] if discount_face else wcfi_bot.face_reask_line(t)
        reask = [wcfi_rate.face_only_ask(line)] if line else []
        parts = [*await wcfi_rate.write_face(t, face, words, purpose=PURPOSE, lang=lang), *reask]
        dump.update(verdict="face_reask", reply=parts)
        return "face_reask", parts, seen, False
    verdict = pic_rating.pic_verdict(t.f, j.bucket if j.read else None, reasked=reasked)
    if verdict is pic_rating.PicAction.REASK:
        dump.update(verdict="reask", reply=[cfg.settings.rate_unclear_line])
        return "reask", [cfg.settings.rate_unclear_line], seen, False
    if verdict is pic_rating.PicAction.SKIP:
        dump["verdict"] = "skip"
        return "skip", [], seen, False
    t1 = time.monotonic()
    parts = await wcfi_rate.write_rating(t, verdict.bucket, j.read.desc, words, fields=j.read.fields, purpose=PURPOSE,
                                         lang=lang, prev=verdict.prev, face=face if kind == "package" else None)
    dump["timings_s"]["write"] = round(time.monotonic() - t1, 2)
    if not parts:
        raise HTTPException(status_code=502, detail=f"The rating was dropped ({t.out.kind}). Retry.")
    first = verdict.first and not package
    due = wcfi_rate.rating_discount_due(t.f, cfg.settings, first=first, second=package)
    extra = wcfi_rate.package_extra(pic_rating.record_extra(j.probs, j.read.raw), kind, face)
    rec = pic_rating.rating_record(verdict.bucket, j.read.desc, j.read.fields, datetime.utcnow().isoformat(), extra)
    pic_rating.apply_patches(t.f, pic_rating.rating_patch(t.f, rec))
    prev_fields = (verdict.prev or {}).get("fields")
    dump.update(verdict="rated" if first else "rerated", reply=parts, record=rec, prev=verdict.prev,
                changes=pic_rating.changes(prev_fields if isinstance(prev_fields, dict) else None, j.read.fields)
                if verdict.prev else [],
                history=pic_rating.ratings_of(t.f)[1:], discount_due=due)
    return ("rated" if first else "rerated"), parts, seen, due


def _judged_json(j: pic_rating.Judged, words: str, judge_s: float) -> dict[str, Any]:
    read = None if j.read is None else {"model": j.read.model, "desc": j.read.desc, "fields": j.read.fields,
                                        "raw": pic_rating.raw_view(j.read.raw)}
    return {"read": read, "his_words": words,
            "jev": {"model": pic_rating.JEV_MODEL, "choice": j.choice, "bucket": j.bucket,
                    "probs": pic_rating.finite_probs(j.probs)},
            "score": pic_rating.SCORES.get(j.bucket or ""), "timings_s": {"judge": round(judge_s, 2)}}


def _rate_patch(rs: RateState) -> dict[str, Any]:
    if rs.asked_n is None:
        return wcfi_rate.tease_patch(rs.teased, "test") if rs.teased else {}
    return {"rate_asked_at": "test", "ask_trigger": rs.ask_trigger, "quoted_cents": rs.quoted_cents,
            "haggle_arm": rs.haggle_arm, "haggle_nudges": rs.nudges, "pic_asks": rs.pic_asks or 1}


def _owed(body: TestTurn, t) -> bool:
    rs = body.fan_state.rate
    if rs is not None and rs.opener_owed is not None:
        return rs.opener_owed
    return wcfi_rate._opener_owed_at_close(t.f, None)


def _rate_snap(body: TestTurn, t, rs: RateState) -> wcfi_decide.RateSnap:
    cfg = t.cfg
    anchor = rs.asked_n if rs.asked_n is not None else rs.close_n
    turns = wcfi_decide.fan_turns(m.dir for m in body.messages[anchor:] if not m.unsent)
    cap = 0 if t.c.nudge_pct is None else cfg.settings.haggle_max_nudges
    return wcfi_rate.snap_of(wcfi_rate.Read(turns=turns, pic_id=1 if body.photo else None, shown=rs.shown),
                             bought=body.bought, expired=not cfg.rate_on,
                             discount_pending=not body.photo and _owed(body, t),
                             ask_satisfied=rs.asked_n is not None or pic_rating.is_rated(t.f),
                             after=cfg.settings.rate_after_exchanges, offer=t.c.offer, nudges=rs.nudges,
                             nudge_cap=cap, asks=(rs.pic_asks or int(rs.asked_n is not None)) + rs.nudges,
                             ask_cap=0 if rs.discounts else cfg.settings.rate_nopic_asks)


async def _react(t, scripted, capped: bool, typo: dict[str, Any] | None) -> list[str]:
    line = await wcfi_react.write(t, list(scripted), capped=capped, purpose=PURPOSE, typo_state=typo)
    return [line, *scripted] if line else list(scripted)


async def _rate_turn(body: TestTurn, t, rs: RateState, snap: wcfi_decide.RateSnap,
                     action: wcfi_decide.RateAction, words: str,
                     capped: bool = False, typo: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cfg = t.cfg
    o = t.c.offer if action in ("offer", "tease") else None
    view = _rate_view(cfg, rs, action, snap.turns, trigger=o.trigger if o else rs.ask_trigger or rs.teased,
                      arm=o.arm if o else rs.haggle_arm or (wcfi_rate.TEASE_ARM if rs.teased else None),
                      nudges=rs.nudges, nudge_cap=snap.nudge_cap, asks=snap.asks, ask_cap=snap.ask_cap)
    if action == "tease" and capped:
        return {"parts": t.c.offer.lines, "rate": rs.model_copy(update={"teased": t.c.offer.trigger})}, view
    if action == "graduate":
        rated = snap.expired or pic_rating.is_rated(t.f)
        return {"end": "bought" if snap.bought else "graduated" if rated else "no_pic"}, view
    if action == "finish":
        disc = _discount_view(cfg, rs)
        if disc is None:
            return {"end": "rated"}, view
        return ({"parts": [], "rate": rs.model_copy(update={"discounts": 1, "first_discount_cents": disc["price_cents"]})},
                {**view, "step": "rated", "discount_ppv": disc})
    if action in ("ask", "offer"):
        await wc._scene_due(t)
        o = t.c.offer if action == "offer" else None
        asked = {"asked_n": len(body.messages), "pic_asks": 1,
                 **({"quoted_cents": o.quoted_cents, "ask_trigger": o.trigger, "haggle_arm": o.arm} if o else {})}
        return {"parts": await _react(t, o.lines if o else [wcfi_personal_ask.rate_ask(cfg.account_id, t.f, cfg.settings)], capped, typo),
                "rate": rs.model_copy(update=asked)}, view
    if action == "reask":
        asked = {"asked_n": len(body.messages), "pic_asks": (rs.pic_asks or 1) + 1}
        return ({"parts": await _react(t, [cfg.settings.rate_reask_line], capped, typo),
                 "rate": rs.model_copy(update=asked)},
                {**view, "step": "ask", "asks": snap.asks + 1})
    if action == "nopic":
        disc = _discount_view(cfg, rs, cfg.settings.rate_nopic_caption)
        if disc is None:
            return {"end": "no_pic"}, view
        return ({"parts": [], "rate": rs.model_copy(update={"discounts": 1, "nopic": True,
                                                            "first_discount_cents": disc["price_cents"]})},
                {**view, "step": "rated_nopic", "discount_ppv": disc})
    if action != "rate":
        return None, view
    owed = _owed(body, t)
    kind, parts, seen, _ = await _pic_turn(body, t, rs.reasked, words)
    view.update(seen)
    if kind == "flagged":
        return {"end": "flagged"}, view
    if kind == "reask":
        rate = rs.model_copy(update={"asked_n": len(body.messages), "reasked": True, "shown": True})
        return {"parts": parts, "rate": rate}, {**view, "step": "reask"}
    if kind == "skip":
        return None, view
    if kind == "rerated" and not owed:
        return {"end": "rerated", "parts": parts}, {**view, "discount_ppv": None}
    disc = _discount_view(cfg, rs)
    if disc is None:
        return {"end": "rated", "parts": parts}, {**view, "discount_ppv": None}
    rated = rs.model_copy(update={"discounts": 1, "first_discount_cents": disc["price_cents"]})
    return {"parts": parts, "rate": rated}, {**view, "step": "rated", "discount_ppv": disc}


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
    elif parts:
        wpm = await load_typing_wpm(body.account_id)
        out["typing_s"] = [round(typing_delay_seconds(_strip_html(p), wpm), 2) if isinstance(p, str) else 0.0 for p in parts]
    else:
        out["typing_s"] = []
    return out


async def _photo_desc(aid: str, photo: str, words: str) -> str | None:
    try:
        still, _ = full_ai_photo.upload_still(photo)
        return (await inbound_describe.describe_upload(aid, still, his_words=words))[0]
    except (full_ai_photo.Refused, LLMConfigError, LLMCapExceeded):
        log.warning("welcome test photo describe failed account=%s", aid, exc_info=True)
        return None


def _seen_desc(desc: str | None, *views: dict[str, Any] | None) -> str | None:
    return desc or next((v["desc"] for v in views if v and v.get("desc")), None)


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
    kept = [m for m in body.messages if not m.unsent]
    c = _candidate(fan_id, kept, bool(body.photo))
    t = wc._Turn(cfg, c, None, None, datetime.utcnow(), wc.TurnOutcome(), f)
    rs, bot = body.fan_state.rate, body.fan_state.bot
    settled = rs is not None and rs.discounts > 0
    open_rs = None if settled else rs
    if open_rs is not None and open_rs.asked_n is not None and body.photo:
        rs = open_rs = open_rs.model_copy(update={"shown": True})
    rate: dict[str, Any] | None = None
    bot_view: dict[str, Any] | None = None
    discount_face = False
    photo_desc: str | None = None
    if settled:
        _settle(f, rs, t.now)
    if bot is not None:
        due_val = (bot.rated and not bot.rated_ask) if bot.discount_due is None else bot.discount_due
        opener = {"arm": wcfi_bot.BOT, "sent_at": "test",
                  "rated_at": t.now.isoformat() if bot.rated else None,
                  "discount_due": due_val,
                  "done_at": "test" if bot.done else None}
        if bot.rated_ask:
            opener |= {"trigger": wcfi_bot.ASKED_RATED, "asked_rated_at": t.now.isoformat(),
                       "face_reask_at": "test" if bot.face_reasked else None,
                       "ask": wcfi_bot.DISCOUNT if bot.discount_ask else None,
                       "pic_asks": bot.pic_asks or None, "nopic_at": "test" if bot.nopic else None,
                       "quoted_cents": bot.quoted_cents or None}
            discount_face = bot.discount_ask and wcfi_rate.second_discount_open(f, cfg.settings)
        put_fan_state(f, wcfi_bot.STATE_KEY, opener)
    early_view: dict[str, Any] | None = None
    end: str | None = None
    if rs is None:
        c.signal = await wcfi_signals.ask_unsaved(aid, c, f, cfg.settings, keys=bool(cfg.rate_keys), now=t.now,
                                                  paid=bool(body.bought))
        snap0 = wc._snapshot_of(c, f, now=t.now, handoff=False, listed=False, mid_funnel=False, forced=False,
                                promo_spam=False, content_payer=False, max_fan_messages=cfg.max_fan_messages,
                                closing_set=wc._closing_set(cfg), settings=cfg.settings, bot_allowed=False,
                                rate_keys=bool(cfg.rate_keys))
        v0 = wcfi_decide.decide(snap0)
        wc._apply_verdict(c, v0, snap0)
        end = c.close_reason or (v0.reason if isinstance(v0, wcfi_decide.Skip) and v0.reason == "too_long" else None)

    def reply(rs: RateState | None, bot: BotState | None, rate: dict[str, Any] | None,
              bot_view: dict[str, Any] | None, parts=(), **override: Any) -> dict[str, Any]:
        texts = wc.dressed(c, [p for p in parts if isinstance(p, str)], cfg.settings)
        prev = _strip_html(texts[-1]) if texts else wc.last_out(c)
        rate, bot_view = _deduped_ppv(rate, prev), _deduped_ppv(bot_view, prev)
        it = iter(texts)
        return {"done": False, "parts": [next(it) if isinstance(p, str) else p for p in parts],
                "fan_state": _state_of(f, typo, gif_state, rs, bot), "facts": _facts_of(f),
                "nickname": build_structured_nickname(f),
                "rate": rate, "bot": bot_view, "early": early_view, "fan_msg_n": c.fan_msg_n,
                "cutoff": cfg.max_fan_messages, "signal": _signal_view(c.signal),
                "reopen": cfg.settings.second_discount_when, "photo_desc": _seen_desc(photo_desc, rate, bot_view) if body.photo else None, **override}

    async def close(reason: str, rs: RateState | None, bot: BotState | None,
                    rate: dict[str, Any] | None, bot_view: dict[str, Any] | None) -> dict[str, Any]:
        nonlocal early_view, photo_desc
        if wc._closing_set(cfg) and (pic_rating.said_minor(f, said) or pic_rating.minor_before_rating(turn, due=True)):
            return reply(rs, bot, rate, bot_view, done=True, reason="flagged", closing_ppv=None)
        if body.photo and kept and kept[-1].dir == "in" and _seen_desc(photo_desc, rate, bot_view) is None:
            photo_desc = await _photo_desc(aid, body.photo, words) or "a photo"
            c.messages[len(kept) - 1] = ("in", _history_text("in", kept[-1].text, photo_desc))
        if reason == "early_ask":
            early_view = {"step": "close", "asked_n": c.close_msg_n}
        try:
            ppv = await wc._closing_for(t) if wc._closing_set(cfg) else None
        except wc._OfferUnavailable as e:
            raise HTTPException(status_code=502, detail="The offer selector failed. Retry.") from e
        sell = await _sell_view(t, ppv)
        if ppv is None:
            return reply(rs, bot, rate, bot_view, done=True, reason=reason, closing_ppv=None, sell=sell,
                         closing_missing=await _closing_missing(aid, steps, cfg))
        if not cfg.rate_on:
            return reply(rs, bot, rate, bot_view, done=True, reason=reason, closing_ppv=_closing_view(ppv), sell=sell)
        owed = wcfi_rate._opener_owed_at_close(f, None)
        rs = RateState(close_n=len(body.messages), price_cents=ppv.price_cents, media_ids=list(ppv.media_ids),
                       opener_owed=owed if bot is not None else None)
        rate = _rate_view(cfg, rs, "chat")
        return reply(rs, bot, rate, bot_view, closing_ppv=_closing_view(ppv), sell=sell)

    if body.messages and not body.bought and (not kept or kept[-1].dir != "in"):
        return reply(rs, bot, rate, bot_view)

    if body.welcome and not body.messages:
        text = _custom_message(body.welcome, resolve_fan_name(f), strip_emoji_on=cfg.strip_emoji_on,
                               fallback=cfg.fan_address)
        return reply(rs, bot, rate, bot_view, [text] if text else [])

    turn = pic_rating.current_turn([SimpleNamespace(direction=m.dir, body=m.text, automation_kind=None, media_count=0)
                                    for m in kept])
    words = pic_rating.turn_words(turn)
    if open_rs is not None:
        put_fan_state(f, wcfi_offers.STATE_KEY, _close_of(open_rs))
        owed_patch = {"opener_owed": open_rs.opener_owed} if open_rs.opener_owed is not None else {}
        put_fan_state(f, pic_rating.STATE_KEY, {**wcfi_rate.state_of(f), "close_at": t.now.isoformat(),
                                                **_rate_patch(open_rs), **owed_patch})
    if c.signal is None:
        c.signal = await wcfi_signals.ask_unsaved(aid, c, f, cfg.settings, keys=bool(cfg.rate_keys), now=t.now,
                                                  paid=bool(body.bought))
    await wc._prep_offer(cfg.account_id, c, f, cfg.settings, keys=bool(cfg.rate_keys), paid=body.bought)
    snap = wcfi_rate.held(_rate_snap(body, t, open_rs), c) if open_rs is not None else None
    action = c.rate = wcfi_decide.rate_action(snap) if snap is not None else None
    arm, signal = (None, None) if open_rs is not None else await wcfi_bot.pick(t, welcome_recorded=True)
    bot_skip = None if arm is not None else signal
    if bot is not None and not body.photo and not body.bought and rs is not None and wcfi_bot._nopic_open(f, cfg.settings):
        turns = wcfi_bot.nopic_turns((m.dir for m in body.messages[bot.asked_n:] if not m.unsent),
                                     capped=c.fan_msg_n >= cfg.settings.bot_max_fan_messages)
        c.bot_nopic = wcfi_bot.nopic_action(wcfi_rate.held(
            wcfi_bot.nopic_snap(wcfi_bot.state_of(f), turns, False, cfg.settings), c))
    rated_bot = settled and wcfi_bot.rated_lane(f, c, cfg.settings, allowed=wcfi_bot.bot_allowed(cfg),
                                                keys=bool(cfg.rate_keys), now=t.now)
    rerate = settled and not rated_bot and bool(body.photo) and wcfi_rate.follow(f, wcfi_rate.state_of(f), t.now)
    said = "\n".join(m.text for m in kept if m.dir == "in")
    closing = bool(c.close_reason or c.tease_n)
    due = (action in ("offer", "tease", "nudge", "ask", "reask", "nopic", "rate", "finish") or (bot is not None and body.photo) or arm == wcfi_bot.BOT
           or rerate or closing)

    def flagged() -> dict[str, Any]:
        rate = _rate_view(cfg, rs, "rate", **_SEEN_NONE) if rs is not None else None
        bot_view = {"step": "rate", **_SEEN_NONE} if bot is not None else None
        return reply(rs, bot, rate, bot_view, done=True, reason="flagged", closing_ppv=None)

    if pic_rating.said_minor(f, said) or pic_rating.minor_before_rating(turn, due=due):
        return flagged()
    if c.signal.stop:
        return reply(rs, bot, rate, bot_view, done=True, reason=wcfi_signals.STOP, closing_ppv=None)

    if not turn and body.photo and not body.bought:
        raise HTTPException(status_code=422, detail="A photo needs a fan turn.")
    if settled and not rated_bot and not rerate:
        return reply(rs, bot, rate, bot_view, graduated=True)
    capped = (await llm_client.cap_state(aid, provider, model))["capped"]
    if capped and not end and action not in wc.CAPPED_RATE_STEPS and c.bot_nopic is None:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL)

    t.t0 = time.monotonic()
    if rerate:
        kind, parts, seen, _ = await _pic_turn(body, t, rs.reasked, words)
        photo_desc = seen.get("desc")
        view = _rate_view(cfg, rs, "rated", **seen)
        if kind == "flagged":
            return reply(rs, bot, view, bot_view, done=True, reason="flagged", closing_ppv=None)
        return reply(rs, bot, view, bot_view, parts)
    if open_rs is not None:
        res, rate = await _rate_turn(body, t, open_rs, snap, action, words, capped, typo)
        if res is not None and "end" in res:
            return reply(rs, bot, rate, bot_view, res.get("parts") or [], done=True, reason=res["end"], closing_ppv=None)
        if res is not None:
            rs = res["rate"]
            view = rate if rate["step"] in ("rated", "rated_nopic", "tease") else {**rate, "asked": True, "turns": 0}
            return reply(rs, bot, view, bot_view, res["parts"])
    else:
        if bot is not None and not bot.done and body.photo and not capped:
            kind, parts, seen, due = await _pic_turn(body, t, bot.reasked, words, package=bot.rated_ask,
                                                face_reasked=bot.face_reasked, discount_face=discount_face)
            bot_view = {"step": "rate", **seen}
            photo_desc = seen.get("desc")
            if kind == "flagged":
                return reply(rs, bot, rate, {**bot_view, "step": "flagged"}, done=True, reason="flagged",
                             closing_ppv=None)
            if kind in ("rated", "rerated", "reask", "face_reask"):
                keep_due = not bot.rated_ask and bot.rated and bot.discount_due is not False
                next_due = keep_due or due
                upd = {"reask": {"reasked": True},
                       "face_reask": {"face_reasked": True, "asked_n": len(body.messages)}}.get(kind, {"rated": True})
                if kind in ("rated", "rerated") and not bot.rated_ask and not next_due:
                    upd = {**upd, "discount_due": False}
                bot = bot.model_copy(update=upd)
                bot_view["step"] = kind
                if kind in ("rated", "rerated"):
                    put_fan_state(f, wcfi_bot.STATE_KEY,
                                  {**wcfi_bot.state_of(f), "rated_at": t.now.isoformat(), "discount_due": next_due})
                if rs is not None and not body.bought and wcfi_bot.second_discount_due(f) \
                        and (disc := _discount_view(cfg, rs, quoted_cents=bot.quoted_cents)) is not None:
                    bot_view["discount_ppv"] = disc
                    rs = rs.model_copy(update={"discounts": rs.discounts + 1})
                return reply(rs, bot, rate, bot_view, parts)
            if kind == "face_only":
                bot = bot.model_copy(update={"done": True})
                bot_view["step"] = kind
        if c.bot_nopic is not None:
            if c.bot_nopic == "reask":
                bot = bot.model_copy(update={"asked_n": len(body.messages), "pic_asks": (bot.pic_asks or 1) + 1})
                return reply(rs, bot, rate, {"step": "rate_pic_reasked", "bucket": None, "desc": None},
                             await _react(t, [cfg.settings.rate_reask_line], capped, typo))
            if c.bot_nopic == "nopic" and (disc := _discount_view(
                    cfg, rs, wcfi_rate.nopic_caption(cfg.settings, wcfi_bot.state_of(f)),
                    quoted_cents=bot.quoted_cents if bot else 0)) is not None:
                bot = bot.model_copy(update={"nopic": True})
                rs = rs.model_copy(update={"discounts": rs.discounts + 1})
                return reply(rs, bot, rate, {"step": "rated_nopic", "bucket": None, "desc": None,
                                             "discount_ppv": disc})
        if end and (end != "early_ask" or capped):
            return await close(_END_OF[end], rs, bot, rate, bot_view)
    if c.last_in_id is not None:
        await wc._turn_fill_facts(t, save=False, purpose=PURPOSE)
    if (closing or c.rate in ("tease", "nudge")) and pic_rating.said_minor(f, said):
        return flagged()
    asked = wcfi_decide.asked_topics(f)
    finished, opener = wc._gather_lane(t, asked)
    if finished and rs is None:
        return await close("gathered", rs, bot, rate, bot_view)
    if end:
        return await close(_END_OF[end], rs, bot, rate, bot_view)
    if bot_skip:
        bot_view = {"step": bot_skip, "bucket": None, "desc": None}
    elif arm == wcfi_bot.BOT and signal == wcfi_bot.ASKED_RATED:
        await wc._scene_due(t)
        ask, lines = wcfi_bot.rated_ask_lines(t)
        offer2 = (_discount_view(cfg, rs) if ask == wcfi_bot.DISCOUNT and rs is not None else None)
        bot = BotState(asked_n=len(body.messages), rated_ask=True, discount_ask=ask == wcfi_bot.DISCOUNT,
                       quoted_cents=offer2["price_cents"] if offer2 else 0)
        bot_view = {"step": "rated_ask", "bucket": None, "desc": None, "trigger": wcfi_bot.ASKED_RATED}
        return reply(rs, bot, rate, bot_view, await _react(t, lines, capped, typo))
    elif arm == wcfi_bot.BOT:
        f.turn_counter = int(f.turn_counter or 0) + 1
        bot = BotState(asked_n=len(body.messages))
        bot_view = {"step": "opener", "bucket": None, "desc": None,
                    "trigger": wcfi_bot.ASKED if wcfi_bot.bot_ask(c) else "arm"}
        return reply(rs, bot, rate, bot_view, await _react(t, cfg.settings.bot_opener_lines, capped, typo))
    if settled and not wcfi_bot.rated_lane(f, c, cfg.settings, allowed=wcfi_bot.bot_allowed(cfg),
                                           keys=bool(cfg.rate_keys), now=t.now, work=False):
        return reply(rs, bot, rate, bot_view, graduated=True)
    lang = _language.resolve_language(cfg.account_lang, None)
    if gif_state is not None:
        put_fan_state(f, wc.GIF_KEY, {"sent_at": gif_state.at.isoformat(), "n": gif_state.n,
                                      "tag": gif_state.tag})
    gif_mode, gif_why = wc._turn_gif_mode(t, opener)
    gif_mode = "skip" if c.rate == "nudge" else wc.gif_mode_when_asking(gif_mode, c.tease_n)
    if body.photo and kept and kept[-1].dir == "in":
        photo_desc = _seen_desc(photo_desc, rate, bot_view) or await _photo_desc(aid, body.photo, words) or "a photo"
        c.messages[len(kept) - 1] = ("in", _history_text("in", kept[-1].text, photo_desc))
    gen = await wcfi_rate.turn_generate(c, wc._turn_generate(t, asked, opener, lang, gif_mode, purpose=PURPOSE,
                                                             turn_instruction=wcfi_rate.turn_instruction(c)))
    if gen is None and c.rate == "tease":
        return reply(rs.model_copy(update={"teased": c.offer.trigger}), bot, rate, bot_view, list(c.offer.lines))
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
    if c.rate == "tease" and parts == []:
        return reply(rs.model_copy(update={"teased": c.offer.trigger}), bot, rate, bot_view, list(c.offer.lines))
    if parts is None or not (parts or gid):
        raise HTTPException(status_code=502, detail=f"The reply was dropped ({t.out.kind}). Retry.")
    if c.tease_n and not parts:
        raise HTTPException(status_code=502, detail="The reply was dropped (no text). Retry.")
    if c.tease_n and parts:
        wcfi_early.mark(t)
        early_view = {"step": "tease", "asked_n": c.tease_n}
    if c.rate == "tease":
        rs = rs.model_copy(update={"teased": c.offer.trigger})
    if c.rate == "nudge":
        rs = rs.model_copy(update={"nudges": rs.nudges + 1})
        rate = {**rate, "nudges": rs.nudges}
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
            "gif": gif, "extract_ran": t.extract_ran, "asked": asked_key, "emoji": t.emoji}


TurnKey = tuple[str, str, str]
_TURN_KEEP_S = 120.0
_TURN_DEADLINE_S = 180.0
_turns: dict[TurnKey, asyncio.Task] = {}


def _turn_key(body: TestTurn) -> TurnKey:
    return body.account_id, body.chat_id, hashlib.sha256(body.model_dump_json().encode()).hexdigest()


def _forget(key: TurnKey, task: asyncio.Task) -> None:
    if _turns.get(key) is task:
        del _turns[key]


async def _bounded_run(body: TestTurn) -> dict[str, Any]:
    try:
        return await asyncio.wait_for(_run(body), _TURN_DEADLINE_S)
    except TimeoutError as e:
        raise HTTPException(status_code=504, detail="The AI reply took too long. Retry.") from e


def _turn_done(key: TurnKey, task: asyncio.Task) -> None:
    if task.cancelled() or task.exception() is not None:
        _forget(key, task)
    else:
        task.get_loop().call_later(_TURN_KEEP_S, _forget, key, task)


@router.post("/admin/welcome-chatter/test/turn")
async def welcome_chatter_test_turn(body: TestTurn) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    # Owner decision: every test turn bills the creator's LLM budget, so chatter sessions get no test chat.
    if agency_chatter() is not None:
        raise HTTPException(status_code=403, detail="Test chat is for the owner only.")
    if body.tuning is not None and (errors := wcfi_settings.validate(body.tuning)):
        raise HTTPException(status_code=422, detail=wcfi_settings.error_detail(errors))
    key = _turn_key(body)
    task = _turns.get(key)
    if task is None:
        if any(k[0] == key[0] and not t.done() for k, t in _turns.items()):
            raise HTTPException(status_code=409, detail="A test chat for this creator is still replying.")
        task = asyncio.ensure_future(_bounded_run(body))
        _turns[key] = task
        task.add_done_callback(lambda t: _turn_done(key, t))
    try:
        return await asyncio.shield(task)
    except LLMCapExceeded as e:
        raise HTTPException(status_code=429, detail=_CAP_DETAIL) from e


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
