#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import functools  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from automations import pic_rating, wcfi_bot, wcfi_decide, wcfi_offers, wcfi_rate, wcfi_settings, wcfi_style  # noqa: E402
from automations import wcfi_personal_ask as wpa, wcfi_react, wcfi_signals  # noqa: E402
from automations import _info_jev as ij, _text_jev  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from sqlalchemy import select, update  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AccountAiConfig, Fan, Message, SkipList, VaultItem, WelcomeSent  # noqa: E402
import send_ops  # noqa: E402
from of_pacing import SendDispatchExpired  # noqa: E402
from fans import _pic_rating  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _seed_account, _seed_fan  # noqa: E402
import llm_client  # noqa: E402
from test_wcfi_rate import CHAT, RATING, Fakes, _entered, _plain, _listed, _say, _use_fake  # noqa: E402
from _wcfi_price_jev import forbids_jev, has_key, price_jev, says_price, talk  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402

LINES = list(wcfi_settings.BOT_OPENER_LINES)
RATED_LINES = list(wcfi_settings.BOT_RATED_LINES)
RATED_SENT = [*RATED_LINES[:-1], RATED_LINES[-1].removesuffix(" 😈")]
FACE_ASK = wcfi_rate.face_only_ask(RATED_LINES[-1])
FACE_SENT = FACE_ASK.removesuffix(" 😈")
REC = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": (datetime.utcnow() - timedelta(minutes=1)).isoformat()}
FACE = {"face_visible": "yes", "face_and_dick_same_photo": "yes", "looks_adult": "yes", "expression": "smile",
        "beard": "beard", "hair": "short"}


async def _tick(aid: str, *, tuning: dict | None = None, **extra) -> dict:
    return await _rate_tick(aid, tuning={"bot_opener_pct": 50, **(tuning or {})}, **extra)


def _bot_fan(start: int) -> int:
    return next(f for f in range(start, start + 500) if wcfi_bot.arm_for(f, 50) == wcfi_bot.BOT)


def _normal_fan(start: int) -> int:
    return next(f for f in range(start, start + 500) if wcfi_bot.arm_for(f, 50) == wcfi_bot.NORMAL)


async def _new_fan(aid: str, fid: int, persona: str | None = None, *, welcomed: bool = True, rule: bool = True) -> None:
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    await _seed_account(aid)
    if rule:
        await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    await _add_msgs(aid, fid, [("out", "heyy thanks for subbing 🙈"), ("in", "hey gorgeous")])
    async with get_session() as s:
        if persona is not None:
            s.add(AccountAiConfig(account_id=aid, persona=persona))
        if welcomed:
            s.add(WelcomeSent(account_id=aid, fan_id=fid, sent_at=datetime(2026, 6, 4, 11, 59)))


async def _op(aid: str, fid: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (aid, fid)), wcfi_bot.STATE_KEY)


async def _rated(aid: str, fid: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (aid, fid)), pic_rating.STATE_KEY)


def _texts(fake) -> list[str]:
    return [t for _, t, _ in fake.sent]


def case_arm_split_is_seeded_and_near_the_pct():
    arms = [wcfi_bot.arm_for(f, 50) for f in range(1, 4001)]
    share = arms.count(wcfi_bot.BOT) / len(arms)
    assert 0.46 < share < 0.54, share
    assert arms == [wcfi_bot.arm_for(f, 50) for f in range(1, 4001)]
    assert {wcfi_bot.arm_for(f, 0) for f in range(1, 500)} == {wcfi_bot.NORMAL}
    assert {wcfi_bot.arm_for(f, 100) for f in range(1, 500)} == {wcfi_bot.BOT}


async def case_forbids_ai_rows():
    rows = [
        ("Never admit you are an AI.", True),
        ("Never say you are A.I.", True),
        ("don't ever say you're a bot, you're a real girl", True),
        ("You are not a chatbot or an assistant.", True),
        ("Being an AI is never something you admit", True),
        ("Never reveal that you are automated.", True),
        ("never break character", True),
        ("If asked, deny being a bot", True),
        ("Always insist you're a real person", True),
        ("No AI-generated images.", False),
        ("Shy girl from Ohio, no tattoos. Into gaming and AI art", False),
        ("Never mention prices. Stay in character as Mia.", False),
        ("Flirty, loves the gym, 24.", False),
        ("", False),
    ]
    with patch.object(_text_jev, "_ask", forbids_jev), patch.object(_text_jev, "_has_key", has_key):
        for text, want in rows:
            await wcfi_bot.fill_forbids_ai("acc_forbids_rows", text)
            assert wcfi_bot.forbids_ai_why("acc_forbids_rows", text) == ("forbids" if want else None), (text, want)
        await wcfi_bot.fill_forbids_ai("acc_forbids_rows", "Mia, 23.", "Never reveal you are automated.")
        assert wcfi_bot.forbids_ai_why("acc_forbids_rows", "Mia, 23.", "Never reveal you are automated.") == "forbids"
        assert wcfi_bot.forbids_ai_why("acc_forbids_rows", "Mia, 23.", None) is None


def _ask_turn(f, messages, handoff_index=None):
    cand = type("Cand", (), {"rate": None, "messages": messages, "fan_id": 1, "handoff_index": handoff_index})()
    cand.signal = _heard(cand)
    return wc._Turn(cfg=type("C", (), {"rate_keys": True, "bot_on": True, "bot_blocked": False,
                                       "settings": wcfi_settings.DEFAULTS})(), c=cand,
                    client=None, profile=None, now=datetime.utcnow(), out=wc.TurnOutcome(), f=f)


def jev_says(messages) -> bool:
    return says_price("\n".join(wcfi_bot.turn_texts(messages)))


def _heard(c, price: bool = False) -> wcfi_signals.Signal:
    said = talk({"fan_new_messages": "\n".join(wcfi_bot.turn_texts(wcfi_bot.his_turn(c)))}, wcfi_signals.TALK)
    return wcfi_signals.Signal(price, said, None, said[wcfi_signals.BOT]["true"] > .5,
                               said[wcfi_signals.CONTENT]["true"] > .5)


def _rated_turn(f, text="are you a bot", *, lines=None, bot_on=True, blocked=False, keys=True, when=None):
    settings = wcfi_settings.Settings.from_steps({"tuning": {**({} if lines is None else {"bot_rated_lines": lines}),
                                                             **({} if when is None else {"second_discount_when": when})}})
    why = "no_keys" if not keys else "forbids" if blocked else None
    cfg = type("C", (), {"rate_keys": keys, "bot_on": bot_on, "bot_blocked": why is not None, "settings": settings,
                         "bot_blocked_why": why, "account_id": "x"})()
    cand = type("Cand", (), {"rate": None, "messages": [("in", text)], "fan_id": 1, "handoff_index": None})()
    cand.signal = _heard(cand, jev_says([("in", text)]))
    return wc._Turn(cfg=cfg, c=cand, client=None, profile=None, now=datetime.utcnow(), out=wc.TurnOutcome(), f=f)


def _fan(op=None, *, rated=True, tags=None, rate=None):
    f = Fan(account_id="x", fan_id=1, tags=json.dumps(tags or []))
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {**({"rating": REC} if rated else {}), **(rate or {})},
                                  wcfi_bot.STATE_KEY: op or {}})
    return f


async def case_rated_fan_asking_if_bot_pick_table():
    bot, asked = wcfi_bot.BOT, wcfi_bot.ASKED_RATED
    resume = {"arm": bot, "trigger": asked, "lines": RATED_LINES, "asked_rated_at": datetime.utcnow().isoformat()}
    flagged = _fan(tags=[pic_rating.FLAG_TAG], rate={"done_reason": pic_rating.FLAGGED_MINOR})
    rows = [
        (_rated_turn(_fan()), (bot, asked)),
        (_rated_turn(_fan(), bot_on=False), (bot, asked)),
        (_rated_turn(_fan(), lines=[]), (None, None)),
        (_rated_turn(_fan(), "hey gorgeous"), (None, None)),
        (_rated_turn(_fan({"asked_rated_at": "2026-12-01T00:00:00"})), (None, None)),
        (_rated_turn(_fan(), blocked=True), (None, "blocked")),
        (_rated_turn(_fan(), keys=False), (None, "no_keys")),
        (_rated_turn(flagged), (None, None)),
        (_rated_turn(_fan(rated=False)), (bot, None)),
        (_rated_turn(_fan(resume), "hey", bot_on=False), (bot, asked)),
        (_rated_turn(_fan(resume), "hey", blocked=True), (None, None)),
    ]
    for i, (t, want) in enumerate(rows):
        assert await wcfi_bot.pick(t) == want, (i, want)


async def case_handoff_ask_is_read_from_the_admitted_turn():
    msgs = [("out", "hey"), ("in", "are you a bot?"), ("out", "welcome bb")]
    f = Fan(account_id="x", fan_id=1)
    assert await wcfi_bot.pick(_ask_turn(f, msgs, handoff_index=1)) == (wcfi_bot.BOT, None)
    assert await wcfi_bot.pick(_ask_turn(f, msgs), welcome_recorded=False) == (None, None)
    assert wcfi_bot.his_turn(_ask_turn(f, msgs, handoff_index=1).c) == msgs[:2]


def case_settings_defaults_and_validation():
    d = wcfi_settings.DEFAULTS
    assert d.bot_opener_pct == 0 and list(d.bot_opener_lines) == LINES
    assert d.to_json()["bot_opener_lines"] == LINES and d.to_json()["bot_opener_pct"] == 0
    s = wcfi_settings.Settings.from_steps({"tuning": {"bot_opener_pct": 20, "bot_opener_lines": ["a", "b"]}})
    assert s.bot_opener_pct == 20 and s.bot_opener_lines == ("a", "b")
    assert wcfi_settings.validate({"bot_opener_pct": 101}) == {"bot_opener_pct": "must be 0 to 100"}
    assert "bot_opener_lines" in wcfi_settings.validate({"bot_opener_lines": []})
    assert list(d.bot_rated_lines) == RATED_LINES and d.to_json()["bot_rated_lines"] == RATED_LINES
    assert wcfi_settings.Settings.from_steps({"tuning": {"bot_rated_lines": []}}).bot_rated_lines == ()
    assert wcfi_settings.Settings.from_steps({"tuning": {}}).bot_rated_lines == tuple(RATED_LINES)
    assert wcfi_settings.validate({"bot_rated_lines": []}) == {}
    assert "bot_rated_lines" in wcfi_settings.validate({"bot_rated_lines": ["x"] * 9})


def case_rated_in_the_opener_means_the_close_never_asks_but_a_new_pic_is_rerated():
    f = Fan(account_id="x", fan_id=1)
    close_at = datetime.utcnow().isoformat()
    rec = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": close_at}
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"close_at": close_at},
                                  wcfi_bot.STATE_KEY: {"arm": "bot_rate", "rated_at": close_at, "rating": rec}})
    read = wcfi_rate.Read(turns=2)
    snap = wcfi_rate.snap_for_fan(f, read, now=datetime.utcnow(), content_payer=False, on=True, after=2)
    assert snap.ask_satisfied and wcfi_decide.rate_action(snap) == "graduate", snap
    snap = wcfi_rate.snap_for_fan(f, wcfi_rate.Read(turns=0, pic_id=7), now=datetime.utcnow(), content_payer=False,
                             on=True, after=2)
    assert snap.pic and not snap.discount_pending and wcfi_decide.rate_action(snap) == "rate", snap
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"close_at": close_at, "rating": rec}})
    snap = wcfi_rate.snap_for_fan(f, read, now=datetime.utcnow(), content_payer=False, on=True, after=2)
    assert snap.ask_satisfied and wcfi_decide.rate_action(snap) == "graduate", snap
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"close_at": close_at}, wcfi_bot.STATE_KEY: {"arm": "bot_rate"}})
    snap = wcfi_rate.snap_for_fan(f, read, now=datetime.utcnow(), content_payer=False, on=True, after=2)
    assert not snap.ask_satisfied and wcfi_decide.rate_action(snap) == "ask", snap
    snap = wcfi_rate.snap_for_fan(f, wcfi_rate.Read(pic_id=7), now=datetime.utcnow(), content_payer=False, on=True, after=2)
    assert wcfi_decide.rate_action(snap) == "rate", snap


async def case_bot_arm_sends_the_lines_verbatim():
    aid, fid = "acc_bot1", _bot_fan(9100)
    await _new_fan(aid, fid)
    fake = _use_fake()
    fakes = Fakes().install()
    lines = ["hahahah im a bot 🤖", "send me a dic pic and im gonna rate it", "bet bots cant do that lololo"]
    res = await _tick(aid, tuning={"emojis_on": False, "bot_opener_lines": lines})
    assert _texts(fake) == lines, fake.sent
    assert res["replies_sent"] == 1, res
    assert not any("rate it" in c["messages"][0]["content"] for c in fakes.llm), fakes.llm
    op = await _op(aid, fid)
    assert op["arm"] == "bot_rate" and op["at"] and op["sent_at"] and len(op["msg_ids"]) == 3, op
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.turn_counter == 1, f.turn_counter
    n = len(fake.sent)
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent


async def case_asking_if_bot_sends_the_lines_once_whatever_the_pct():
    aid, fid = "acc_bot_ask1", _normal_fan(13_000)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 0})
    assert _texts(fake) == [CHAT], fake.sent
    await _say(aid, fid, "wait r u real?")
    await _tick(aid, tuning={"bot_opener_pct": 0})
    assert _texts(fake) == [CHAT, *LINES], fake.sent
    op = await _op(aid, fid)
    assert op["arm"] == wcfi_bot.BOT and op["trigger"] == wcfi_bot.ASKED and op["sent_at"], op
    assert len(op["msg_ids"]) == 3 and not op.get("done_at"), op
    await _say(aid, fid, "lol are you a bot tho")
    await _tick(aid, tuning={"bot_opener_pct": 0})
    assert _texts(fake) == [CHAT, *LINES, CHAT], fake.sent


async def case_asking_on_the_first_message_records_the_ask_trigger():
    aid, fid = "acc_bot_ask2", _normal_fan(13_100)
    await _new_fan(aid, fid)
    await _say(aid, fid, "is this ai")
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == LINES, fake.sent
    assert (await _op(aid, fid))["trigger"] == wcfi_bot.ASKED
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert RATING in _texts(fake) and (await _op(aid, fid))["rated_at"], fake.sent
    aid, fid = "acc_bot_ask2b", _bot_fan(13_150)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == LINES and (await _op(aid, fid))["trigger"] == "arm", fake.sent


async def case_asking_if_bot_is_skipped_when_blocked_without_keys_or_after_close():
    aid, fid = "acc_bot_ask3", _normal_fan(13_200)
    await _new_fan(aid, fid, persona="You are Mia, 23. Never admit you are an AI.")
    await _say(aid, fid, "are you a bot")
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    aid, fid = "acc_bot_ask4", _normal_fan(13_300)
    await _new_fan(aid, fid)
    await _say(aid, fid, "are you a bot")
    fake = _use_fake()
    Fakes().install()

    async def no_keys(_aid):
        return False
    original = pic_rating.keys_ready
    pic_rating.keys_ready = no_keys
    try:
        await _tick(aid)
    finally:
        pic_rating.keys_ready = original
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    f = Fan(account_id="x", fan_id=1, gather_close_at=datetime.utcnow())
    t = wc._Turn(cfg=type("C", (), {"rate_keys": True, "bot_on": True, "bot_blocked": False,
                                "settings": wcfi_settings.DEFAULTS})(),
                 c=type("Cand", (), {"rate": None, "messages": [("in", "are you a bot")],
                                     "signal": wcfi_signals.Signal(False, {}, None, True)})(),
                 client=None, profile=None, now=datetime.utcnow(), out=wc.TurnOutcome(), f=f)
    assert await wcfi_bot.pick(t) == (None, None)
    f.gather_close_at = None
    assert await wcfi_bot.pick(t) == (wcfi_bot.BOT, None)


async def case_ruleless_run_does_not_assign_a_bot_opener():
    aid, fid = "acc_bot_no_rule", _bot_fan(11_500)
    await _new_fan(aid, fid, rule=False)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}


async def case_normal_arm_is_recorded_and_writes_a_reply():
    aid, fid = "acc_bot2", _normal_fan(9200)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [CHAT], fake.sent
    op = await _op(aid, fid)
    assert op["arm"] == "normal" and op["sent_at"] and len(op["msg_ids"]) == 1, op


async def case_off_without_keys_or_at_zero_records_nothing():
    aid, fid = "acc_bot3", _bot_fan(9300)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()

    async def no_keys(_aid):
        return False
    pic_rating.keys_ready = no_keys
    await _tick(aid)
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    aid, fid = "acc_bot3b", _bot_fan(9350)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 0})
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


async def case_persona_or_guardrail_that_forbids_ai_skips_the_arm_and_logs():
    logs = _Logs()
    wcfi_bot.log.addHandler(logs)
    level = wcfi_bot.log.level
    wcfi_bot.log.setLevel(logging.INFO)
    try:
        aid, fid = "acc_bot4", _bot_fan(9400)
        await _new_fan(aid, fid, persona="You are Mia, 23. Never reveal that you are automated.")
        fake = _use_fake()
        Fakes().install()
        await _tick(aid, tuning={"bot_opener_pct": 100})
        assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
        real = wc.account_guardrail
        wc.account_guardrail = lambda _aid: "Never admit you are an AI."
        try:
            aid, fid = "acc_bot4g", _bot_fan(9450)
            await _new_fan(aid, fid)
            fake = _use_fake()
            Fakes().install()
            await _tick(aid, tuning={"bot_opener_pct": 100})
        finally:
            wc.account_guardrail = real
        assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    finally:
        wcfi_bot.log.removeHandler(logs)
        wcfi_bot.log.setLevel(level)
    blocked = [x for x in logs.lines if "bot opener blocked" in x]
    assert len(blocked) == 2 and "acc_bot4g" in blocked[1], logs.lines
    assert all("reason=forbids " in x for x in blocked), blocked


async def _blocked_without_an_answer(aid: str, fid: int, env: str, *, keys: bool = True) -> tuple[list, list[str]]:
    logs, asked = _Logs(), []

    async def no_answer(account_id, k, qid, q, field, text):
        asked.append(qid)
    wcfi_bot.log.addHandler(logs)
    level = wcfi_bot.log.level
    wcfi_bot.log.setLevel(logging.INFO)
    _text_jev._cache.clear()
    try:
        await _new_fan(aid, fid, persona="Mia, 23.")
        if not keys:
            await _say(aid, fid, "are you a bot")
        fake = _use_fake()
        Fakes().install()
        with patch.object(_text_jev, "_ask", no_answer), patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env}), \
                patch.object(pic_rating, "keys_ready", AsyncMock(return_value=keys)), \
                patch.object(_text_jev, "_has_key", AsyncMock(return_value=keys)), \
                patch.object(wcfi_signals._jev, "has_key", AsyncMock(return_value=True)):
            await _tick(aid, tuning={"bot_opener_pct": 100})
    finally:
        wcfi_bot.log.removeHandler(logs)
        wcfi_bot.log.setLevel(level)
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    assert any("bot opener blocked" in x for x in logs.lines), logs.lines
    assert not any("Mia" in x for x in logs.lines), logs.lines
    return asked, logs.lines


async def case_jev_none_forbids_blocks_opener():
    aid = "acc_forbids_none"
    asked, lines = await _blocked_without_an_answer(aid, _bot_fan(9500), "1")
    assert wcfi_bot.FORBIDS_AI in asked, asked
    assert any(f"bot opener blocked reason=no_answer account={aid} " in x for x in lines), lines


async def case_kill_switch_forbids_blocks_opener():
    for aid, fid in (("acc_forbids_off", _bot_fan(9550)), ("acc_forbids_off2", _bot_fan(9560))):
        asked, lines = await _blocked_without_an_answer(aid, fid, "0")
        assert asked == [], asked
        assert any(f"bot opener blocked reason=switch_off account={aid} " in x for x in lines), lines


async def case_no_typesafe_key_forbids_blocks_opener():
    aid = "acc_forbids_nokey"
    asked, lines = await _blocked_without_an_answer(aid, _normal_fan(9580), "1", keys=False)
    assert asked == [], asked
    assert any(f"bot opener blocked reason=no_keys account={aid} " in x for x in lines), lines


async def case_no_recorded_welcome_for_this_sub_means_no_arm():
    aid, fid = "acc_bot11", _bot_fan(10_100)
    await _new_fan(aid, fid, welcomed=False)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 100})
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent
    aid, fid = "acc_bot11b", _bot_fan(10_200)
    await _new_fan(aid, fid)
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).subscribed_at = datetime(2026, 6, 4, 12, 0)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 100})
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent


async def case_a_fan_rated_before_never_gets_the_bot_lines():
    aid, fid = "acc_bot16", _bot_fan(10_600)
    await _new_fan(aid, fid)
    rec = {"bucket": "nice", "score": 8.5, "desc": "d", "fields": {}, "at": "2026-01-01T00:00:00"}
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps(
            {pic_rating.STATE_KEY: {"rating": rec, "done_at": "2026-01-02T00:00:00"}})
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 100})
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent


async def case_only_the_first_reply_gets_the_lines():
    aid, fid = "acc_bot5", _bot_fan(9500)
    await _seed_account(aid)
    await _seed_fan(aid, fid)
    await _add_msgs(aid, fid, [("out", "hey"), ("in", "hi"), ("out", "hows ur day"), ("in", "good")])
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 100})
    assert _texts(fake) == [CHAT] and await _op(aid, fid) == {}, fake.sent


class _FailFirst:
    def __init__(self, fake, at: int):
        self.n = 0
        real = fake.send_message

        def send(chat_id, text, **kw):
            self.n += 1
            if self.n == at:
                raise SendDispatchExpired("before POST")
            return real(chat_id, text, **kw)
        fake.send_message = send


async def case_failed_opener_resumes_with_the_same_op_keys():
    keys: list[tuple[str, int]] = []
    real = send_ops.automated_sync

    def spy(account, kind, target, anchor, send_fn, *, part=0, **kw):
        keys.append((anchor, part))
        return real(account, kind, target, anchor, send_fn, part=part, **kw)
    send_ops.automated_sync = spy
    try:
        for aid, fid, at in (("acc_bot12", _bot_fan(10_300), 1), ("acc_bot12b", _bot_fan(10_400), 2)):
            keys.clear()
            await _new_fan(aid, fid)
            fake = _use_fake()
            _FailFirst(fake, at)
            Fakes().install()
            await _tick(aid)
            op = await _op(aid, fid)
            assert op["arm"] == "bot_rate" and op["anchor"] and not op.get("sent_at"), op
            assert not wcfi_bot.joked(Fan(custom_fields=json.dumps({wcfi_bot.STATE_KEY: op})))
            if at > 1:
                await _say(aid, fid, "??")
            await _tick(aid)
            assert _texts(fake) == LINES, fake.sent
            assert {a for a, _ in keys} == {op["anchor"]} and [p for _, p in keys][-3:] == [0, 1, 2], keys
            assert (await _op(aid, fid))["sent_at"]
    finally:
        send_ops.automated_sync = real


async def case_half_sent_opener_is_not_resent_without_a_forbids_answer():
    aid, fid = "acc_forbids_resend", _bot_fan(10_450)
    await _new_fan(aid, fid)
    fake = _use_fake()
    _FailFirst(fake, 2)
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == LINES[:1] and not (await _op(aid, fid)).get("sent_at"), fake.sent
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, persona="Mia, 23."))
    await _say(aid, fid, "??")
    logs = _Logs()

    async def no_answer(account_id, k, qid, q, field, text):
        return None
    wcfi_bot.log.addHandler(logs)
    level = wcfi_bot.log.level
    wcfi_bot.log.setLevel(logging.INFO)
    _text_jev._cache.clear()
    try:
        with patch.object(_text_jev, "_ask", no_answer):
            await _tick(aid)
    finally:
        wcfi_bot.log.removeHandler(logs)
        wcfi_bot.log.setLevel(level)
    assert _texts(fake) == [LINES[0], CHAT] and not (await _op(aid, fid)).get("sent_at"), fake.sent
    assert any(f"bot opener blocked reason=no_answer account={aid} fan={fid}" in x for x in logs.lines), logs.lines


async def case_preledger_single_box_opener_does_not_repeat_a_landed_part():
    aid, fid = "acc_bot_legacy_partial", _bot_fan(11_600)
    await _new_fan(aid, fid)
    fake, fakes = _use_fake(), Fakes().install()
    first = datetime.utcnow()
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        fan.custom_fields = json.dumps({wcfi_bot.STATE_KEY: {
            "arm": wcfi_bot.BOT, "anchor": f"wcfi_bot:{fid}:legacy", "at": first.isoformat()}})
    await _add_msgs(aid, fid, [("out", LINES[0]), ("in", "??")], base=30, at=first)
    await _tick(aid)
    assert _texts(fake) == [CHAT] and not (await _op(aid, fid)).get("sent_at"), fake.sent
    assert not fakes.jev


async def case_a_pic_sent_before_the_lines_landed_is_not_rated():
    aid, fid = "acc_bot13", _bot_fan(10_500)
    fake, fakes = await _opened(aid, fid)
    op = await _op(aid, fid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 1, direction="in", body="early",
                      media_count=1, raw_json=json.dumps({"media": [{"type": "photo", "files": {
                          "full": {"url": "https://cdn.example/p/full.jpg"}}}]}),
                      created_at=datetime.fromisoformat(op["at"]) + timedelta(milliseconds=1)))
    await _say(aid, fid, "hello?")
    await _tick(aid)
    assert fakes.jev == [] and _texts(fake)[-1] == CHAT, (fakes.jev, fake.sent)


async def _opened(aid: str, fid: int, bucket: str | None = "big"):
    await _new_fan(aid, fid)
    fake = _use_fake()
    fakes = Fakes(bucket).install()
    await _tick(aid)
    assert _texts(fake) == LINES, fake.sent
    return fake, fakes


async def case_cutoff_screens_the_opener_photo_before_closing():
    aid, fid = "acc_bot_cutoff", _bot_fan(11_000)
    fake, fakes = await _opened(aid, fid)
    for i in range(10):
        await _say(aid, fid, f"msg {i}")
    await _say(aid, fid, "im 16", pic=True)
    await _tick(aid)
    assert _texts(fake) == LINES, fake.sent
    assert not fakes.jev and (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_cutoff_screens_older_photo_before_closing():
    aid, fid = "acc_bot_cutoff_pending", _bot_fan(11_030)
    fake, fakes = await _opened(aid, fid)
    for i in range(10):
        await _say(aid, fid, f"msg {i}")
    await _say(aid, fid, "older, im 17", pic=True)
    await _say(aid, fid, "newest", pic=True)
    await _tick(aid)
    assert _texts(fake) == LINES, fake.sent
    assert not fakes.jev and (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_opener_photo_flags_only_after_spaced_image_failures():
    aid, fid = "acc_bot_missing_image", _bot_fan(11_100)
    fake, fakes = await _opened(aid, fid)
    pic = await _say(aid, fid, "pic", pic=True)

    async def unusable(*_args):
        return ["data:image/jpeg;base64,YnJva2Vu"]

    pic_rating.download_frames = unusable
    await _tick(aid)
    await _tick(aid)
    state = await _op(aid, fid)
    attachment = f"{pic}:0:"
    assert state["photo_verdicts"][attachment]["tries"] == 1
    assert str(pic) not in state.get("seen", [])

    for _ in range(2):
        async with get_session() as s:
            fan = await s.get(Fan, (aid, fid))
            fields = json.loads(fan.custom_fields)
            pending = fields[wcfi_bot.STATE_KEY]["photo_verdicts"][attachment]
            pending["screened_at"] = (datetime.utcnow() - timedelta(minutes=11)).isoformat()
            fan.custom_fields = json.dumps(fields)
        await _tick(aid)
    assert _texts(fake) == LINES and not fakes.jev
    assert (await _op(aid, fid))["done_reason"] == "flagged"


async def case_a_bot_lane_rating_that_landed_before_its_commit_replays_off_turn():
    aid, fid = "acc_bot6b", _bot_fan(9700)
    fake, fakes = await _opened(aid, fid)
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if any("rated_at" in p for p in (patches(t.f) if callable(patches) else patches).values()):
            raise RuntimeError("worker died")
        await real(t, patches)
    wcfi_rate.save_keys = crash
    try:
        await _say(aid, fid, "here u go", pic=True)
        await _tick(aid, crash=True)
    finally:
        wcfi_rate.save_keys = real
    pending = (await _op(aid, fid))["pending_rating"]
    assert [_plain(p) for p in pending["parts"]] == [RATING] and _texts(fake).count(RATING) == 1, (pending, fake.sent)
    fakes.bucket = "huge"
    await _tick(aid)
    await _tick(aid)
    op, rs = await _op(aid, fid), await _rated(aid, fid)
    assert _texts(fake).count(RATING) == 1 and len(fakes.jev) == 1, (fake.sent, fakes.jev)
    assert op["rated_at"] and op["pending_rating"] is None and rs["rating"] == pending["rec"], (op, rs)


async def case_his_pic_is_rated_then_normal_chat_with_the_joke_line():
    aid, fid = "acc_bot6", _bot_fan(9600)
    fake, fakes = await _opened(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    res = await _tick(aid)
    assert _texts(fake)[-1] == RATING and res["closing_ppvs_sent"] == 0, (fake.sent, res)
    assert fakes.jev and fakes.jev[-1][1] == "here u go", fakes.jev
    op, rs = await _op(aid, fid), await _rated(aid, fid)
    assert op["rated_at"] and rs["rating"]["bucket"] == "big" and op["pic_at"] and "rating" not in op, (op, rs)
    async with get_session() as s:
        cf = (await s.get(Fan, (aid, fid))).custom_fields
    assert _pic_rating(cf)["bucket"] == "big"
    await _say(aid, fid, "so what did u think lol")
    await _tick(aid)
    assert [x for x in _texts(fake) if x][-1] == CHAT, fake.sent
    writer = [c["messages"][0]["content"] for c in fakes.llm if not c.get("response_format")]
    assert wcfi_bot.JOKE_LINE in writer[-1], writer[-1]
    first = rs["rating"]
    fakes.fields = {**fakes.fields, "state": "soft", "stands_out": ["veins", "piercing"]}
    for i in range(4):
        await _say(aid, fid, f"another {i}", pic=True)
        res = await _tick(aid)
        assert _texts(fake)[-1] == (RATING if i % 2 == 0 else RATING.replace(" 😳", "")) and res["closing_ppvs_sent"] == 0, (fake.sent, res)
    user = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]]
    assert len(user) == 5 and "already got your rating" not in user[0], user
    assert "LAST PIC (you gave it 9/10): a close-up of an erect penis" in user[1], user[1]
    assert "LAST PIC DETAILS: thick, cut, hard, shaved balls, trimmed pubes, veiny\n" in user[1], user[1]
    assert "DIFFERENT THIS TIME: soft this time (last one hard), a piercing in this one\n" in user[1]
    assert "DIFFERENT THIS TIME: (nothing)\n" in user[2], user[2]
    rs = await _rated(aid, fid)
    assert len(rs["history"]) == pic_rating.HISTORY_MAX and first not in rs["history"], rs
    assert rs["rating"]["fields"]["state"] == "soft" and rs["rating"] not in rs["history"], rs
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    assert len(pic_rating.ratings_of(f)) == pic_rating.HISTORY_MAX + 1
    assert fan_state(f, pic_rating.STATE_KEY).get("discount_at") is None


async def case_no_pic_just_chats_on():
    aid, fid = "acc_bot7", _bot_fan(9700)
    fake, fakes = await _opened(aid, fid)
    await _say(aid, fid, "lol ur funny")
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and fakes.jev == [], fake.sent


async def case_under_18_words_pause_flag_and_say_nothing():
    aid, fid = "acc_bot8", _bot_fan(9800)
    fake, _ = await _opened(aid, fid)
    await _say(aid, fid, "im 17 lol", pic=True)
    n = len(fake.sent)
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.automation_paused_until and pic_rating.FLAG_TAG in json.loads(f.tags), f.tags
        assert await s.get(SkipList, (aid, fid)) is not None
    op = await _op(aid, fid)
    assert op["done_reason"] == pic_rating.FLAGGED_MINOR and "rating" not in op, op


async def case_not_a_dick_pic_gets_a_normal_reply():
    aid, fid = "acc_bot9", _bot_fan(9900)
    fake, fakes = await _opened(aid, fid, "not_dick_pic")
    fakes.fields = pic_rating.blank_fields()
    mid = await _say(aid, fid, "my dog lol", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT, fake.sent
    op = await _op(aid, fid)
    assert op["seen"] == [str(mid)] and not op.get("rated_at"), op


async def case_unclear_pic_gets_the_clearer_line_then_a_newer_pic_is_rated():
    aid, fid = "acc_bot15", _bot_fan(10100)
    fake, fakes = await _opened(aid, fid, "unclear")
    fakes.fields = pic_rating.blank_fields()
    await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == wcfi_settings.RATE_UNCLEAR_LINE, fake.sent
    op = await _op(aid, fid)
    assert op["reask_at"] and not op.get("rated_at"), op
    fakes.bucket = "big"
    await _say(aid, fid, "better", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and (await _rated(aid, fid))["rating"]["score"] == 9, fake.sent


async def case_pics_count_the_same_for_both_arms():
    aid = "acc_bot14"
    await _seed_account(aid)
    t0 = datetime(2026, 6, 4, 12, 0)
    pic = json.dumps({"media": [{"type": "photo", "files": {"full": {"url": "https://cdn.example/p/full.jpg"}}}]})
    async with get_session() as s:
        for fid, arm in ((1, "bot_rate"), (2, "normal"), (3, "normal"), (4, "normal")):
            op = {"arm": arm, "at": t0.isoformat(), "msg_ids": [str(100 + fid)]}
            if fid != 4:
                op["sent_at"] = (t0 + timedelta(minutes=1)).isoformat()
            s.add(Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps({wcfi_bot.STATE_KEY: op})))
            s.add(Message(account_id=aid, fan_id=fid, message_id=100 + fid, direction="out", body="hi",
                          created_at=t0 + timedelta(minutes=1)))
        for fid, at in ((1, timedelta(minutes=5)), (2, timedelta(minutes=5)), (3, timedelta(seconds=30)),
                        (4, timedelta(minutes=5))):
            s.add(Message(account_id=aid, fan_id=fid, message_id=200 + fid, direction="in", body="", media_count=1,
                          raw_json=pic, created_at=t0 + at))
    got = await wcfi_bot.results(aid)
    assert [(g["key"], g["fans"], g["pics"]) for g in got] == [("bot_rate", 1, 1), ("normal", 2, 1)], got


def case_results_tally_rows():
    rows = [{"arm": "bot_rate", "pic": True, "close": 1, "discount": 2},
            {"arm": "bot_rate", "pic": False, "close": 3, "discount": None},
            {"arm": "normal", "pic": False, "close": None, "discount": None},
            {"arm": "bot_rate", "trigger": "asked", "pic": True, "close": None, "discount": None}]
    got = wcfi_bot.tally(rows, {2: 3800})
    assert got == [
        {"key": "bot_rate", "fans": 2, "pics": 1, "bought": 1, "cents": 3800, "buy_rate": 0.5, "usd_per_fan": 19.0},
        {"key": "normal", "fans": 1, "pics": 0, "bought": 0, "cents": 0, "buy_rate": 0.0, "usd_per_fan": 0.0},
        {"key": "asked", "fans": 1, "pics": 1, "bought": 0, "cents": 0, "buy_rate": 0.0, "usd_per_fan": 0.0},
    ], got


async def case_results_read_paid_close_and_discount():
    aid = "acc_bot10"
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        sent = {"sent_at": (now - timedelta(hours=1)).isoformat()}
        s.add(Fan(account_id=aid, fan_id=1, custom_fields=json.dumps({
            wcfi_bot.STATE_KEY: {"arm": "bot_rate", **sent}, "_welcome_close": {"price_cents": 9500, "msg_id": 71},
            pic_rating.STATE_KEY: {"rated_at": "x", "discount_msg_id": "72"}})))
        s.add(Fan(account_id=aid, fan_id=2, custom_fields=json.dumps({wcfi_bot.STATE_KEY: {"arm": "normal", **sent}})))
        s.add(Fan(account_id=aid, fan_id=3, custom_fields=json.dumps({wcfi_bot.STATE_KEY: {"arm": "?", **sent}})))
        s.add(Message(account_id=aid, fan_id=1, message_id=70, direction="in", body="", media_count=1,
                      raw_json=json.dumps({"media": [{"type": "photo", "files": {"full": {"url": "https://x/p.jpg"}}}]}),
                      created_at=now - timedelta(minutes=30)))
        for mid, cents in ((71, 9500), (72, 3800)):
            s.add(Message(account_id=aid, fan_id=1, message_id=mid, direction="out", body="ppv", price_cents=cents,
                          is_paid=mid == 71, created_at=now))
    got = await wcfi_bot.results(aid)
    assert [(g["key"], g["fans"], g["pics"], g["bought"], g["cents"]) for g in got] == [
        ("bot_rate", 1, 1, 1, 9500), ("normal", 1, 0, 0, 0)], got


async def case_missing_photo_keys_never_quarantine_opener_fans():
    aid, fid = "acc_bot_no_photo_keys", _bot_fan(8810)
    await _new_fan(aid, fid)
    fake, fakes = _use_fake(), Fakes().install()
    await _tick(aid)
    assert _texts(fake) == LINES
    before = await _op(aid, fid)
    await _say(aid, fid, "here", pic=True)

    async def no_keys(_aid):
        return False

    original = pic_rating.keys_ready
    pic_rating.keys_ready = no_keys
    try:
        for _ in range(4):
            await _tick(aid)
    finally:
        pic_rating.keys_ready = original

    state = await _op(aid, fid)
    assert state == before, state
    assert _texts(fake) == LINES and not fakes.downloads


async def case_first_turn_age_disclosure_blocks_bot_lines_and_models():
    aid, fid = "acc_bot_first_age", _bot_fan(12_800)
    await _new_fan(aid, fid)
    await _say(aid, fid, "I'm 17")
    fake = _use_fake()
    fakes = Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 100})
    assert not fake.sent and not fakes.llm and not fakes.jev, fake.sent
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        assert fan_state(fan, pic_rating.STATE_KEY)["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_bot_opener_ignores_a_pic_already_seen_by_full_ai():
    aid, fid = "acc_bot_full_ai_seen", _bot_fan(12_850)
    fake, fakes = await _opened(aid, fid)
    mid = await _say(aid, fid, "already rated", pic=True)
    await pic_rating.update_state(aid, fid, lambda fan: {
        pic_rating.STATE_KEY: pic_rating.seen_patch(fan, mid, pic_rating.STATE_KEY)})
    await _tick(aid)
    assert RATING not in _texts(fake) and not fakes.jev, fake.sent


def case_face_parse_and_minor_read_table():
    garbled = pic_rating.face_of({"face_visible": "YES!!", "looks_adult": 17, "expression": "x" * 500,
                                  "beard": ["beard"], "hair": None, "name": "Bob"})
    assert garbled == {k: "unclear" for k in pic_rating.FACE_FIELDS}, garbled
    assert pic_rating.face_of("nope") is None and pic_rating.face_of(FACE) == FACE
    raw = pic_rating.raw_view({"description": "d", "girth": "thick", **FACE})
    assert not set(raw or {}) & set(pic_rating.FACE_FIELDS), raw

    def read(desc="a close-up of an erect penis", **face):
        return pic_rating.PicRead(desc, {}, pic_rating.READ_MODEL, face={**FACE, **face} if face else None)
    rows = [
        (read(looks_adult="unsure"), True),
        (read(looks_adult="no", face_visible="no"), True),
        (read(looks_adult="unsure", face_visible="no"), False),
        (read(looks_adult="n/a", face_visible="no"), False),
        (read(looks_adult="yes"), False),
        (read("a photo of a child on a beach"), True),
        (read("a man holding his childhood teddy"), False),
        (read(looks_adult="unclear", face_visible="unclear"), False),
        (pic_rating.PicRead("d", {}, pic_rating.READ_MODEL), False),
        (None, False),
    ]
    for i, (r, want) in enumerate(rows):
        assert pic_rating.minor_read(r) is want, (i, want)
    assert pic_rating.face_view(read(looks_adult="unsure")) is None
    assert pic_rating.face_view(read(looks_adult="yes")) == {"visible": "yes", "same_photo": "yes", "expression": "smile",
                                            "beard": "beard", "hair": "short"}
    rows = [("big", FACE, "package"), ("big", {"visible": "yes", "same_photo": "no"}, "dick"), ("big", None, "dick"),
            ("not_dick_pic", {"visible": "yes"}, "face"), ("not_dick_pic", None, None), ("unclear", None, None)]
    for bucket, face, want in rows:
        face = {"visible": face["face_visible"], "same_photo": face["face_and_dick_same_photo"]} \
            if face is FACE else face
        assert wcfi_rate.photo_kind(bucket, face) == want, (bucket, face, want)


async def _rated_fan(aid: str, fid: int, *, text="haha wait are you a bot?"):
    await _new_fan(aid, fid)
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps({pic_rating.STATE_KEY: {"rating": REC}})
    await _say(aid, fid, text)
    fake, fakes = _use_fake(), Fakes().install()
    await _tick(aid)
    assert _texts(fake) == RATED_LINES, fake.sent
    return fake, fakes


def _custom(f) -> str:
    return f.custom_fields or ""


async def case_rated_ask_without_a_close_then_package_pic_is_rerated_with_a_face_line_and_no_discount():
    aid, fid = "acc_bot_rated1", _normal_fan(14_000)
    fake, fakes = await _rated_fan(aid, fid)
    op = await _op(aid, fid)
    assert op["trigger"] == wcfi_bot.ASKED_RATED and op["asked_rated_at"] and op["sent_at"], op
    assert op["lines"] is None and op["opener_prev"] is None and op["face_reask_line"] == RATED_LINES[-1], op
    await _say(aid, fid, "you a bot fr?")
    await _tick(aid)
    assert _texts(fake) == [*RATED_LINES, CHAT], fake.sent
    fakes.face = dict(FACE)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING, fake.sent
    user = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]]
    assert "HIS FACE IS IN THIS ONE TOO: smiling, a beard, short hair\n" in user[-1], user[-1]
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert rs["rating"]["kind"] == "package" and rs["rating"]["face"] == {
        "visible": "yes", "same_photo": "yes", "expression": "smile", "beard": "beard", "hair": "short"}, rs
    assert rs["history"] == [REC] and rs.get("discount_at") is None and not op.get("discount_due"), (rs, op)
    assert not _ppvs(fake) and rs.get("discount2_at") is None, fake.sent
    async with get_session() as s:
        assert "looks_adult" not in _custom(await s.get(Fan, (aid, fid)))
    assert not any("looks_adult" in json.dumps(c["messages"]) for c in fakes.llm)
    got = await wcfi_bot.results(aid)
    assert got == [], got


async def case_rated_ask_keeps_the_old_opener_for_results():
    aid, fid = "acc_bot_rated_prev", _normal_fan(14_050)
    await _new_fan(aid, fid)
    sent = (datetime.utcnow() - timedelta(hours=2)).isoformat()
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps({
            pic_rating.STATE_KEY: {"rating": REC},
            wcfi_bot.STATE_KEY: {"arm": wcfi_bot.BOT, "trigger": "arm", "sent_at": sent, "msg_ids": [1, 2, 3],
                                 "rated_at": sent, "pic_at": sent, "done_at": sent, "done_reason": "closed",
                                 "discount_due": True}})
    await _say(aid, fid, "are u real")
    fake, _ = _use_fake(), Fakes().install()
    await _tick(aid)
    assert _texts(fake) == RATED_LINES, fake.sent
    op = await _op(aid, fid)
    assert op["opener_prev"]["sent_at"] == sent and op["opener_prev"]["done_reason"] == "closed", op
    assert op["discount_due"] is None and op["done_at"] is None and op["rated_at"] is None, op
    got = await wcfi_bot.results(aid)
    assert [(g["key"], g["fans"]) for g in got] == [(wcfi_bot.BOT, 1)], got


async def case_rated_ask_face_only_gets_a_face_line_then_the_reask_once():
    aid, fid = "acc_bot_rated_face", _normal_fan(14_100)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    await _say(aid, fid, "my face", pic=True)
    await _tick(aid)
    assert _texts(fake) == [*RATED_LINES, CHAT, FACE_SENT], fake.sent
    face = [c["messages"][1]["content"] for c in fakes.llm if "He sent his face only" in c["messages"][0]["content"]]
    assert face and face[-1].startswith("HIS FACE: smiling, a beard, short hair\n"), face
    op = await _op(aid, fid)
    assert op["face_reask_at"] and not op.get("done_at"), op
    await _say(aid, fid, "face again", pic=True)
    await _tick(aid)
    assert _texts(fake) == [*RATED_LINES, CHAT, FACE_SENT, CHAT], fake.sent
    op = await _op(aid, fid)
    assert op["done_reason"] == "face_only" and op["done_at"], op
    assert (await _rated(aid, fid))["rating"] == REC


async def case_rated_ask_face_writer_failure_sends_the_reask_alone():
    aid, fid = "acc_bot_rated_face_fail", _normal_fan(14_150)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    chat = llm_client.chat

    async def failing(**kw):
        if "He sent his face only" in kw["messages"][0]["content"]:
            raise RuntimeError("writer down")
        return await chat(**kw)
    llm_client.chat = failing
    try:
        await _say(aid, fid, "my face", pic=True)
        await _tick(aid)
    finally:
        llm_client.chat = chat
    assert _texts(fake) == [*RATED_LINES, FACE_SENT], fake.sent


async def case_rated_ask_dick_only_is_rerated_without_a_face_line():
    aid, fid = "acc_bot_rated_dick", _normal_fan(14_200)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.face = {**FACE, "face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a",
                  "expression": "unclear", "beard": "unclear", "hair": "unclear"}
    await _say(aid, fid, "just this", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING, fake.sent
    user = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]]
    assert "HIS FACE" not in user[-1], user[-1]
    rs = await _rated(aid, fid)
    assert rs["rating"]["kind"] == "dick" and "face" not in rs["rating"] and rs.get("discount_at") is None, rs


async def case_age_gate_pauses_in_every_lane_and_caches_nothing():
    aid, fid = "acc_bot_age_face", _bot_fan(14_300)
    fake, fakes = await _opened(aid, fid)
    fakes.face = {**FACE, "looks_adult": "unsure"}
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert _texts(fake) == LINES, fake.sent
    op = await _op(aid, fid)
    assert op["done_reason"] == pic_rating.FLAGGED_MINOR and not op.get("photo_verdicts"), op
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert pic_rating.FLAG_TAG in json.loads(f.tags) and await s.get(SkipList, (aid, fid)) is not None
    aid, fid = "acc_bot_age_child", _bot_fan(14_400)
    fake, fakes = await _opened(aid, fid)
    fakes.desc = "a selfie of a child in a bedroom"
    await _say(aid, fid, "pic", pic=True)
    await _tick(aid)
    assert _texts(fake) == LINES and (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    aid, fid = "acc_bot_age_noface", _bot_fan(14_500)
    fake, fakes = await _opened(aid, fid)
    fakes.face = {**FACE, "face_visible": "no", "looks_adult": "no"}
    await _say(aid, fid, "pic", pic=True)
    await _tick(aid)
    assert _texts(fake) == LINES and (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    aid, fid = "acc_bot_age_garbled", _bot_fan(14_600)
    fake, fakes = await _opened(aid, fid)
    fakes.face = {k: "unclear" for k in pic_rating.FACE_FIELDS}
    await _say(aid, fid, "pic", pic=True)
    await _tick(aid)
    assert _texts(fake) == [*LINES, CHAT] and not fakes.jev, fake.sent
    op = await _op(aid, fid)
    assert op.get("done_reason") is None and not op.get("rated_at") and not op.get("reask_at"), op


async def case_rated_ask_lane_pauses_on_age_words_and_never_reopens_flagged():
    for i, text in enumerate(("im 16 lol", "17 btw")):
        aid, fid = f"acc_bot_rated_age{i}", _normal_fan(14_700 + 100 * i)
        fake, fakes = await _rated_fan(aid, fid)
        await _say(aid, fid, text, pic=True)
        await _tick(aid)
        assert _texts(fake) == RATED_LINES and not fakes.jev, fake.sent
        assert (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    aid, fid = "acc_bot_rated_age_face", _normal_fan(15_000)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.face = {**FACE, "looks_adult": "unsure"}
    await _say(aid, fid, "both", pic=True)
    await _tick(aid)
    assert _texts(fake) == RATED_LINES and (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    await _say(aid, fid, "are you a bot")
    n = len(fake.sent)
    await _tick(aid)
    assert RATED_LINES[0] not in _texts(fake)[n:], fake.sent
    aid, fid = "acc_bot_rated_age_closed", 16_700
    fake, fakes = await _closed_and_asked(aid, fid)
    fakes.face = {**FACE, "looks_adult": "unsure"}
    n = len(fake.sent)
    await _say(aid, fid, "both", pic=True)
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert fake.sent[n:] == [] and op["done_reason"] == pic_rating.FLAGGED_MINOR, (fake.sent[n:], op)
    assert rs["rating"]["bucket"] == "big" and "kind" not in rs["rating"] and not op.get("photo_verdicts"), (rs, op)
    assert not rs.get("discount2_at") and not rs.get("discount2_payload") and not op.get("discount_due"), (rs, op)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert "looks_adult" not in _custom(f) and pic_rating.FLAG_TAG in json.loads(f.tags)


async def case_rated_ask_lane_under_18_said_during_the_scene_wait_sends_nothing():
    aid, fid = "acc_bot_rated_scene_minor", _normal_fan(15_100)
    await _new_fan(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"rating": REC}})
        f.occupation = "school teacher"
    await _say(aid, fid, "haha wait are you a bot?")
    asked = []

    async def scene_ask(account_id, k, qid, q, field, text):
        if qid != wpa.SCENE:
            return await forbids_jev(account_id, k, qid, q, field, text)
        asked.append(text)
        await _say(aid, fid, "im 16 btw")
        _text_jev._cache[k] = {c: float(c == "none") for c in q["criteria"]}
    fake, _ = _use_fake(), Fakes().install()
    first = AsyncMock(return_value=True)
    with patch.object(_text_jev, "_ask", scene_ask), patch.object(wc.wcfi_react, "first", first):
        await _tick(aid)
    assert asked[:1] == ["school teacher"] and fake.sent == [] and not first.await_count, (asked, fake.sent)
    assert (await _op(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_rated_ask_lane_closes_after_48h():
    f = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
              "asked_rated_at": (datetime.utcnow() - timedelta(hours=47)).isoformat()})
    assert wcfi_bot.lane_open(f)
    f = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
              "asked_rated_at": (datetime.utcnow() - timedelta(hours=49)).isoformat()})
    assert not wcfi_bot.lane_open(f)


def case_rated_chat_stops_at_fan_message_cap():
    f = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
              "asked_rated_at": datetime.utcnow().isoformat()})
    s = wcfi_settings.DEFAULTS
    for n, want in ((s.bot_max_fan_messages - 1, True), (s.bot_max_fan_messages, False)):
        c = _rated_turn(f, "hey").c
        c.fan_msg_n = n
        assert wcfi_bot.rated_lane(f, c, s, allowed=True, keys=True) is want, n
    c.fan_msg_n = 0
    zero = wcfi_settings.Settings.from_steps({"tuning": {"bot_max_fan_messages": 0}})
    assert zero.bot_max_fan_messages == 0 and not wcfi_bot.rated_lane(f, c, zero, allowed=True, keys=True)
    c.turn_photo = True
    assert wcfi_bot.rated_lane(f, c, zero, allowed=True, keys=True)
    assert not wcfi_bot.rated_lane(f, c, zero, allowed=True, keys=True, work=False)
    c.turn_photo, c.bot_nopic = False, "nopic"
    assert wcfi_bot.rated_lane(f, c, zero, allowed=True, keys=True)
    c.bot_nopic = None
    c.fan_msg_n = 99
    assert wcfi_bot.rated_lane(_fan({**wcfi_bot.state_of(f), "rated_at": "x", "discount_due": True}), c, s,
                               allowed=True, keys=True)


def case_face_line_with_a_label_leak_is_dropped():
    assert pic_rating.leaks("HIS FACE: smiling", [])
    assert pic_rating.leaks("ok HIS FACE IS IN THIS ONE TOO lol", [])
    assert not pic_rating.leaks("ok that smile tho", [])


CAPTION = "60% OFF 😈\nok u get it cause i like ur dick"
CAPTION2 = CAPTION.replace("60%", "50%")


def _ppvs(fake) -> list:
    return [x for x in fake.sent if x[2].get("price")]


async def _closed_and_asked(aid: str, fid: int):
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    rs = await _rated(aid, fid)
    assert rs["done_reason"] == "rated" and rs["discount_at"] and rs["rating"]["bucket"] == "big", rs
    async with get_session() as s:
        assert (await s.get(Fan, (aid, fid))).gather_close_at is not None and await s.get(SkipList, (aid, fid))
    assert len(_ppvs(fake)) == 2, fake.sent
    n = len(fake.sent)
    await _say(aid, fid, "wait are you a bot?")
    await _tick(aid)
    assert _texts(fake)[n:] == RATED_SENT, fake.sent
    fakes.face = dict(FACE)
    return fake, fakes


async def _patch_rate(aid: str, fid: int, **patch) -> None:
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY] = {**cf[pic_rating.STATE_KEY], **patch}
        f.custom_fields = json.dumps(cf)


def _is_second(x) -> bool:
    return x[1] == CAPTION2 and x[2].get("price") == 3.0 and x[2].get("media_files") == [501, 502]


async def case_rated_through_the_close_then_asks_if_bot_and_the_package_gets_the_second_discount():
    aid, fid = "acc_bot_rated_closed", 15_200
    fake, fakes = await _closed_and_asked(aid, fid)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert rs["rating"]["kind"] == "package" and rs["history"][0]["bucket"] == "big", rs
    assert wcfi_rate.discounts(rs) == 2 and rs["discount2_msg_id"] and rs["discount2_at"], rs
    assert rs["discount2_msg_id"] != rs["discount_msg_id"] and not op.get("discount_due"), (rs, op)
    await _tick(aid)
    await _say(aid, fid, "again", pic=True)
    await _tick(aid)
    await _tick(aid)
    assert len(_ppvs(fake)) == 3 and wcfi_rate.discounts(await _rated(aid, fid)) == 2, fake.sent
    held = _fan(rate={"done_at": "x", "discount_sending_at": "y"})
    held.gather_close_at = datetime.utcnow()
    assert await wcfi_bot.pick(_rated_turn(held)) == (None, None)
    open_rate = _fan(rate={"close_at": "x"})
    open_rate.gather_close_at = datetime.utcnow()
    assert await wcfi_bot.pick(_rated_turn(open_rate)) == (None, None)


async def case_package_rating_with_two_discounts_already_gets_the_rating_and_no_ppv():
    aid, fid = "acc_bot_rated_capped", 16_100
    fake, fakes = await _closed_and_asked(aid, fid)
    capped = pic_rating.now_iso()
    await _patch_rate(aid, fid, discount2_at=capped)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and len(_ppvs(fake)) == 2, fake.sent
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert rs["rating"]["kind"] == "package" and rs["discount2_at"] == capped and not op.get("discount_due"), (rs, op)
    assert not rs.get("discount2_msg_id") and wcfi_rate.discounts(rs) == 2, rs


def case_second_discount_open_rows():
    close = {"price_cents": 1500, "media_ids": [501, 502], "msg_id": 9}
    rows = [
        ({}, close, True),
        ({"discount_at": "a", "discount_msg_id": "5"}, close, True),
        ({"discount_at": "a", "discount2_at": "b"}, close, False),
        ({"discount2_at": "a"}, close, False),
        ({"discount2_sending_at": "a"}, close, False),
        ({"discount2_payload": {"media_ids": [501]}}, close, False),
        ({}, None, False),
        ({}, {**close, "media_ids": []}, False),
        ({}, {**close, "price_cents": 300}, False),
    ]
    for rate, rec, want in rows:
        f = Fan(account_id="x", fan_id=1, custom_fields=json.dumps(
            {pic_rating.STATE_KEY: rate, **({wcfi_offers.STATE_KEY: rec} if rec else {})}))
        assert wcfi_rate.second_discount_open(f, wcfi_settings.DEFAULTS) is want, (rate, rec, want)


async def case_a_new_close_keeps_every_discount_slot():
    f = Fan(account_id="x", fan_id=1)
    slots = {"discount_at": "a", "discount_msg_id": "5", "discount_sending_at": None, "discount_tries": 0,
             "discount2_sending_at": "b", "discount2_payload": {"media_ids": [501], "price_cents": 600, "text": "t"},
             "discount2_tries": 1}
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"rating": REC, "rated_at": "r", "done_at": "d", **slots}})
    rec = wcfi_offers.close_record(offer=None, price_cents=1500, msg_id=9, at=datetime.utcnow(), media_ids=[501],
                                   close_reason="info", close_msg_n=8)
    await wcfi_rate.stamp_in(None, f, {"close_reason": "info"}, datetime.utcnow(), rec)
    st = fan_state(f, pic_rating.STATE_KEY)
    assert {k: st.get(k) for k in slots} == slots and st["close_msg_id"] == "9", st
    assert "rated_at" not in st and "done_at" not in st and st["rating"] == REC, st


async def case_bundle_close_second_discount_is_not_refused_for_the_first_discount_message():
    aid, fid = "acc_bot_rated_bundle", 16_200
    fake, fakes = await _closed_and_asked(aid, fid)
    rs = await _rated(aid, fid)
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        fields = json.loads(fan.custom_fields)
        close = fields[wcfi_offers.STATE_KEY]
        close.update(arm="bundle", bundle={"photos": 2, "videos": 0})
        fan.custom_fields = json.dumps(fields)
        for mid in close["media_ids"]:
            s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime.utcnow(),
                            explicitness_tier="suggestive", ai_fields_json='{"people_count": 1}'))
        first = await s.get(Message, (aid, fid, int(rs["discount_msg_id"])))
        if first is None:
            s.add(Message(account_id=aid, fan_id=fid, message_id=int(rs["discount_msg_id"]), direction="out",
                          body=CAPTION, price_cents=600, media_ids=json.dumps(close["media_ids"]),
                          created_at=datetime.utcnow()))
        else:
            first.media_ids = json.dumps(close["media_ids"])
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    assert wcfi_rate.discounts(await _rated(aid, fid)) == 2


async def case_second_discount_send_failure_retries_the_held_payload_without_his_turn():
    aid, fid = "acc_bot_rated_retry", 16_300
    fake, fakes = await _closed_and_asked(aid, fid)
    _FailFirst(fake, 2)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and len(_ppvs(fake)) == 2, fake.sent
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert rs["discount2_payload"]["price_cents"] == 300 and op["discount_due"] and not rs.get("discount2_at"), rs
    assert await _listed(aid, fid) is not None
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_offers.STATE_KEY]["price_cents"] = 9900
        f.custom_fields = json.dumps(cf)
    held = rs["discount2_payload"]["text"]
    assert held.startswith("<p>") and "OFF" in held, held
    await _tick(aid, tuning={"rich_rate_on": False, "rate_discount_headline": "", "rate_discount_caption": "new"})
    assert _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    assert fake.raw[-1] == held, (fake.raw[-1], held)
    await _tick(aid)
    rs = await _rated(aid, fid)
    assert len(_ppvs(fake)) == 3 and wcfi_rate.discounts(rs) == 2 and not rs.get("discount2_payload"), (fake.sent, rs)


async def case_package_rating_reply_replays_then_sends_the_second_discount():
    aid, fid = "acc_bot_rated_replay", 16_400
    fake, fakes = await _closed_and_asked(aid, fid)
    _FailFirst(fake, 1)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    op = await _op(aid, fid)
    assert _texts(fake)[-1] == RATED_SENT[-1] and op["pending_rating"]["parts"], (fake.sent, op)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent


async def case_operator_reply_between_the_ratings_does_not_cancel_the_second_discount():
    aid, fid = "acc_bot_rated_op_before", 16_500
    fake, fakes = await _closed_and_asked(aid, fid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9999, direction="out",
                      body="haha cute", created_at=datetime.utcnow()))
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    aid, fid = "acc_bot_rated_op_after", 16_600
    fake, fakes = await _closed_and_asked(aid, fid)
    _FailFirst(fake, 2)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and len(_ppvs(fake)) == 2, fake.sent
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9999, direction="out",
                      body="its me now", created_at=datetime.utcnow()))
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert len(_ppvs(fake)) == 2 and not rs.get("discount2_at") and not op.get("discount_due"), (fake.sent, rs, op)


async def _patch_op(aid: str, fid: int, **patch) -> None:
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_bot.STATE_KEY] = {**cf[wcfi_bot.STATE_KEY], **patch}
        f.custom_fields = json.dumps(cf)


class _Cells:
    def __init__(self, reply=None):
        self.anchors: list[str] = []
        self.reply = reply

    async def dispatch(self, _aid, _fan, _ppv, anchor, send):
        self.anchors.append(anchor)
        return send_ops.Sent(self.reply if self.reply is not None else send(), False)

    def __enter__(self):
        class View:
            def __getattr__(self, name):
                return getattr(send_ops, name)

            def cells(self):
                return ["c1"]
        self._patches = [patch.object(wc, "send_ops", View()), patch.object(wcfi_rate, "send_ops", View()),
                         patch.object(wc, "_dispatch_closing_ppv", self.dispatch)]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *_exc):
        for p in reversed(self._patches):
            p.stop()


def _no_id(fake, at: int):
    n = {"n": 0}
    real = fake.send_message

    def send(chat_id, text, **kw):
        n["n"] += 1
        if n["n"] == at:
            fake.sent.append((chat_id, text, kw))
            return {}
        return real(chat_id, text, **kw)
    fake.send_message = send


async def case_age_words_between_second_discount_attempts_flag_before_the_ppv():
    aid, fid = "acc_bot_rated_age_retry", 16_800
    fake, fakes = await _closed_and_asked(aid, fid)
    _FailFirst(fake, 2)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and (await _op(aid, fid))["discount_due"], fake.sent
    await _say(aid, fid, "btw im 17")
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert len(_ppvs(fake)) == 2 and not rs.get("discount2_at"), fake.sent
    assert op["done_reason"] == pic_rating.FLAGGED_MINOR, op


async def case_first_discount_bought_during_the_package_turn_blocks_the_second():
    aid, fid = "acc_bot_rated_bought1", 16_900
    fake, fakes = await _closed_and_asked(aid, fid)
    first = int((await _rated(aid, fid))["discount_msg_id"])
    real = wcfi_rate.rate_pic

    async def bought_meanwhile(*a, **kw):
        got = await real(*a, **kw)
        async with get_session() as s:
            m = await s.get(Message, (aid, fid, first))
            m.is_paid, m.media_ids = True, "[]"
        return got
    wcfi_rate.rate_pic = bought_meanwhile
    try:
        await _say(aid, fid, "whole package", pic=True)
        await _tick(aid)
    finally:
        wcfi_rate.rate_pic = real
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert _texts(fake)[-1] == RATING and len(_ppvs(fake)) == 2, fake.sent
    assert not rs.get("discount2_at") and not op.get("discount_due"), (rs, op)


async def case_unledgered_second_discount_reservation_is_never_resent_after_cell_cutover():
    aid, fid = "acc_bot_rated_cutover", 17_000
    fake, fakes = await _closed_and_asked(aid, fid)
    _no_id(fake, 2)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert len(_ppvs(fake)) == 3 and rs["discount2_sending_at"] and not rs.get("discount2_ledger"), (fake.sent, rs)
    assert op["discount_due"] and not rs.get("discount2_at"), (rs, op)
    with _Cells() as cells:
        await _tick(aid)
        await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert cells.anchors == [] and len(_ppvs(fake)) == 3, (cells.anchors, fake.sent)
    assert not op.get("discount_due") and wcfi_rate.discounts(rs) == 1, (rs, op)


async def case_ambiguous_cell_send_keeps_slot_two_for_the_ledger_even_past_the_lane_window():
    aid, fid = "acc_bot_rated_cell_retry", 17_100
    fake, fakes = await _closed_and_asked(aid, fid)
    with _Cells(reply={}) as cells:
        await _say(aid, fid, "whole package", pic=True)
        await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert _texts(fake)[-1] == RATING and len(cells.anchors) == 1 and len(_ppvs(fake)) == 2, (cells.anchors, fake.sent)
    assert rs["discount2_sending_at"] and rs["discount2_ledger"] and op["discount_due"], (rs, op)
    await _patch_op(aid, fid, asked_rated_at=(datetime.utcnow() - timedelta(hours=49)).isoformat())
    assert await _listed(aid, fid) is not None
    with _Cells() as again:
        await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert again.anchors == cells.anchors and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    assert wcfi_rate.discounts(rs) == 2 and not op.get("discount_due"), (rs, op)


async def case_reconciled_first_discount_without_an_id_does_not_block_the_bundle_second():
    aid, fid = "acc_bot_rated_bundle_noid", 17_200
    fake, fakes = await _closed_and_asked(aid, fid)
    rs = await _rated(aid, fid)
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        fields = json.loads(fan.custom_fields)
        close = fields[wcfi_offers.STATE_KEY]
        close.update(arm="bundle", bundle={"photos": 2, "videos": 0})
        fields[pic_rating.STATE_KEY]["discount_msg_id"] = None
        fan.custom_fields = json.dumps(fields)
        for mid in close["media_ids"]:
            s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime.utcnow(),
                            explicitness_tier="suggestive", ai_fields_json='{"people_count": 1}'))
        first = await s.get(Message, (aid, fid, int(rs["discount_msg_id"])))
        first.media_ids = json.dumps(close["media_ids"])
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent


async def case_package_reply_queued_before_rollout_still_sends_the_second_discount():
    aid, fid = "acc_bot_rated_replay_old", 17_300
    fake, fakes = await _closed_and_asked(aid, fid)
    _FailFirst(fake, 1)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    op = await _op(aid, fid)
    pending = {k: v for k, v in op["pending_rating"].items() if k != "second_discount"}
    await _patch_op(aid, fid, pending_rating=pending)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent


async def case_operator_reply_before_a_replayed_package_rating_cancels_the_second_discount():
    aid, fid = "acc_bot_rated_replay_op", 17_400
    fake, fakes = await _closed_and_asked(aid, fid)
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if any("rated_at" in p for p in (patches(t.f) if callable(patches) else patches).values()):
            raise RuntimeError("worker died")
        await real(t, patches)
    wcfi_rate.save_keys = crash
    try:
        await _say(aid, fid, "whole package", pic=True)
        await _tick(aid, crash=True)
    finally:
        wcfi_rate.save_keys = real
    assert _texts(fake)[-1] == RATING and len(_ppvs(fake)) == 2, fake.sent
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9999, direction="out",
                      body="its me now", created_at=datetime.utcnow()))
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert _texts(fake).count(RATING) == 2 and len(_ppvs(fake)) == 2, fake.sent
    assert op["rated_at"] and not rs.get("discount2_at") and not op.get("discount_due"), (rs, op)


async def case_graduated_fan_asking_if_real_gets_nothing_when_the_persona_forbids_ai():
    aid, fid = "acc_bot_rated_closed_blocked", 15_250
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, persona="You are Mia, 23. Never reveal that you are automated."))
        before = (await s.get(Fan, (aid, fid))).custom_fields
    n = len(fake.sent)
    await _say(aid, fid, "are u real")
    res = await _tick(aid)
    assert _texts(fake)[n:] == [] and res["newly_skiplisted"] == 0 and res["skipped_listed"] == 1, (fake.sent[n:], res)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        after, was = ({k: v for k, v in json.loads(x).items() if k != wcfi_signals.STATE_KEY}
                      for x in (f.custom_fields, before))
        assert after == was and await s.get(SkipList, (aid, fid)), f.custom_fields


async def case_face_reask_retry_replays_the_planned_bubbles():
    aid, fid = "acc_bot_rated_face_retry", _normal_fan(15_300)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    _FailFirst(fake, 2)
    await _say(aid, fid, "my face", pic=True)
    await _tick(aid)
    assert _texts(fake) == [*RATED_LINES, CHAT], fake.sent
    op = await _op(aid, fid)
    assert op["face_plan"]["parts"] == [CHAT, FACE_ASK] and not op.get("face_reask_at"), op
    chat = llm_client.chat

    async def failing(**kw):
        if "He sent his face only" in kw["messages"][0]["content"]:
            raise RuntimeError("writer down")
        return await chat(**kw)
    llm_client.chat = failing
    try:
        await _say(aid, fid, "??")
        await _tick(aid)
    finally:
        llm_client.chat = chat
    assert _texts(fake) == [*RATED_LINES, CHAT, FACE_ASK], fake.sent
    op = await _op(aid, fid)
    assert op["face_reask_at"] and op.get("face_plan") is None, op


async def case_face_reask_that_never_lands_gives_up_after_three_tries():
    aid, fid = "acc_bot_rated_face_dead", _normal_fan(15_400)
    fake, fakes = await _rated_fan(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    n = len(fake.sent)

    def dead(chat_id, text, **kw):
        raise SendDispatchExpired("before POST")
    fake.send_message = dead
    await _say(aid, fid, "my face", pic=True)
    for i in range(5):
        await _tick(aid)
        await _say(aid, fid, f"?? {i}")
    op = await _op(aid, fid)
    assert fake.sent[n:] == [] and op["face_plan"]["tries"] == wcfi_rate._PIC_TRIES, op
    assert op.get("seen") and not op.get("face_reask_at"), op


DISC_LINES = [line.replace("{pct}", "50") for line in wcfi_settings.DISCOUNT_ASK_LINES]
DISC_SENT = [DISC_LINES[0].removesuffix(" 😈"), *DISC_LINES[1:]]
QUIET_JEV: list[str] = []


async def _quiet_jev(st, account_id, offered, **_kw):
    QUIET_JEV.append(account_id)
    return ij.Info({f: 0.0 for f in wc._EXTRACT_FIELDS}, None, [])


def _jev_stubbed(case):
    @functools.wraps(case)
    async def run():
        with patch.object(ij, "ask", _quiet_jev):
            await case()
    return run
CLOSE = {"price_cents": 1500, "media_ids": [501, 502], "msg_id": 9}


def _disc_fan(op=None, *, rate=None, tags=None, close=CLOSE, rated=True):
    f = Fan(account_id="x", fan_id=1, tags=json.dumps(tags or []))
    st = {**({"rating": REC} if rated else {}), "done_at": datetime.utcnow().isoformat(), "discount_at": "a",
          **(rate or {})}
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: st, wcfi_bot.STATE_KEY: op or {},
                                  **({wcfi_offers.STATE_KEY: close} if close else {})})
    f.gather_close_at = datetime.utcnow()
    return f


async def case_discount_ask_pick_table():
    bot, asked = wcfi_bot.BOT, wcfi_bot.ASKED_RATED
    ask = "can I get it for 3%"
    resume = {"arm": bot, "trigger": asked, "ask": wcfi_bot.DISCOUNT, "lines": DISC_LINES,
              "asked_rated_at": datetime.utcnow().isoformat()}
    rows = [
        (_disc_fan(), ask, {}, (bot, asked)),
        (_disc_fan(rate={"discount_at": None}), ask, {}, (None, None)),
        (_disc_fan(), ask, {"blocked": True}, (bot, asked)),
        (_disc_fan(), ask, {"bot_on": False}, (bot, asked)),
        (_disc_fan(), ask, {"keys": False}, (None, "no_keys")),
        (_disc_fan(rated=False), ask, {}, (None, None)),
        (_disc_fan(rate={"discount2_at": "b"}), ask, {}, (None, None)),
        (_disc_fan(rate={"discount2_sending_at": "b"}), ask, {}, (None, None)),
        (_disc_fan(tags=[pic_rating.FLAG_TAG], rate={"done_reason": pic_rating.FLAGGED_MINOR}), ask, {}, (None, None)),
        (_disc_fan(rate={"close_at": "x", "done_at": None}), ask, {}, (None, None)),
        (_disc_fan(close=None), ask, {}, (None, None)),
        (_disc_fan({"asked_rated_at": "2026-12-01T00:00:00"}), ask, {}, (None, None)),
        (_disc_fan(), "thanks for the discount", {"when": "ask"}, (None, None)),
        (_disc_fan(), "thanks for the discount", {}, (bot, asked)),
        (_disc_fan(), "any cheaper? are you a bot", {"blocked": True}, (None, "blocked")),
        (_disc_fan(resume), "hey", {"blocked": True}, (bot, asked)),
        (_disc_fan(resume), "hey", {"bot_on": False}, (bot, asked)),
    ]
    for i, (f, text, kw, want) in enumerate(rows):
        assert await wcfi_bot.pick(_rated_turn(f, text, **kw)) == want, (i, want)
    both = _rated_turn(_disc_fan(), "any cheaper? are you a bot")
    assert wcfi_bot.rated_ask(both) and not wcfi_bot.discount_ask(both)
    s = wcfi_settings.DEFAULTS
    c = _rated_turn(_disc_fan(), ask).c
    assert wcfi_bot.rated_lane(_disc_fan(), c, s, allowed=False, keys=True)
    assert not wcfi_bot.rated_lane(_disc_fan(), c, s, allowed=False, keys=False)
    c = _rated_turn(_disc_fan(), "are you a bot").c
    assert not wcfi_bot.rated_lane(_disc_fan(), c, s, allowed=False, keys=True)
    assert wcfi_bot.rated_lane(_disc_fan(), c, s, allowed=True, keys=True)
    assert wcfi_bot.rated_lane(_disc_fan(resume), _rated_turn(_disc_fan(), "hey").c, s, allowed=False, keys=True)
    assert wcfi_settings.DISCOUNT_ASK_LINES[-1] != RATED_LINES[-1] and RATED_LINES == list(wcfi_settings.BOT_RATED_LINES)
    photo = _rated_turn(_disc_fan(), ask)
    photo.c.turn_photo = True
    assert not wcfi_bot.discount_ask(photo) and not wcfi_bot.rated_lane(_disc_fan(), photo.c, s, allowed=True, keys=True)


async def case_second_discount_trigger_table():
    bot, asked = wcfi_bot.BOT, wcfi_bot.ASKED_RATED
    content, hey, price, botq = "Is the content the same", "Heey", "can I get it for 3%", "are you a bot"
    disc, rated, none = (bot, asked, True), (bot, asked, False), (None, None, False)
    rows = [
        ("any", content, disc), ("any", hey, disc), ("any", price, disc), ("any", botq, rated),
        ("ask", content, none), ("ask", hey, none), ("ask", price, disc), ("ask", botq, rated),
        ("never", content, none), ("never", hey, none), ("never", price, none), ("never", botq, rated),
    ]
    for when, text, want in rows:
        t = _rated_turn(_disc_fan(), text, when=when)
        got = (*await wcfi_bot.pick(t), wcfi_bot.discount_ask(t))
        assert got == want, (when, text, got)
        assert wcfi_bot.rated_lane(_disc_fan(), t.c, t.cfg.settings, allowed=False, keys=True) is want[2], (when, text)
    for why in ("no_key", "off", "unseen"):
        t = _rated_turn(_disc_fan(), hey, when="any")
        t.c.signal = t.c.signal._replace(talk_fallback=why)
        assert await wcfi_bot.pick(t) == (None, None) and not wcfi_bot.discount_ask(t), why
    for when in wcfi_settings.SECOND_DISCOUNT_WHEN:
        assert not wcfi_bot.discount_ask(_rated_turn(_disc_fan(rate={"discount2_at": "b"}), hey, when=when)), when
    assert await wcfi_bot.pick(_rated_turn(_disc_fan(), "", when="any")) == (None, None)
    bare = _rated_turn(_disc_fan(), botq, lines=[], when="any")
    assert await wcfi_bot.pick(bare) == (bot, asked) and wcfi_bot.discount_ask(bare)
    never = wcfi_settings.Settings.from_steps({"tuning": {"second_discount_when": "never"}})
    assert not wcfi_rate.rating_discount_due(_disc_fan(), never, first=False, second=True)
    assert wcfi_rate.rating_discount_due(_disc_fan(), wcfi_settings.DEFAULTS, first=False, second=True)


def case_second_discount_compounds_on_the_first():
    f = _disc_fan(close={**CLOSE, "price_cents": 14500})
    assert wcfi_rate.second_discount_of(CLOSE | {"price_cents": 14500}, wcfi_rate.state_of(f),
                                        wcfi_settings.DEFAULTS)[1:4:2] == (2320, 60)
    unsent = _disc_fan(close={**CLOSE, "price_cents": 14500}, rate={"discount_at": None})
    assert wcfi_rate.second_discount_pct(unsent, wcfi_settings.DEFAULTS) == 60
    assert wcfi_rate.second_discount_of(CLOSE | {"price_cents": 14500}, wcfi_rate.state_of(unsent),
                                        wcfi_settings.DEFAULTS)[1] == 5800


def case_discount_ask_promises_the_offer_the_ppv_gives():
    tuned = wcfi_settings.Settings.from_steps({"tuning": {"rate_discount_pct": 20}})
    rows = [
        (CLOSE, wcfi_settings.DEFAULTS, "50"),
        ({**CLOSE, "price_cents": 14500}, wcfi_settings.DEFAULTS, "60"),
        ({**CLOSE, "price_cents": 1000}, wcfi_settings.DEFAULTS, "25"),
        (CLOSE, tuned, "20"),
    ]
    for close, settings, pct in rows:
        f = _disc_fan(close=close)
        lines = wcfi_bot.discount_ask_lines("acc", f, settings)
        assert lines[-1].endswith(f"another {pct}% off") and "{pct}" not in "".join(lines), (close, pct, lines)
        offer = wcfi_rate.second_discount_of(close, wcfi_rate.state_of(f), settings)
        assert offer[2] == f'<p>{wcfi_style.big(pct + "% OFF 😈")}<br />{settings.rate_discount_caption}</p>', offer
    c = _rated_turn(_disc_fan(), "any cheaper").c
    for price in (500, 300, 299):
        assert not wcfi_bot.discount_ask_due(_disc_fan(close={**CLOSE, "price_cents": price}), c,
                                             wcfi_settings.DEFAULTS), price


async def _closed_and_discounted(aid: str, fid: int):
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    rs = await _rated(aid, fid)
    assert rs["done_reason"] == "rated" and wcfi_rate.discounts(rs) == 1 and len(_ppvs(fake)) == 2, (rs, fake.sent)
    return fake, fakes


@_jev_stubbed
async def case_discounted_fan_asking_cheaper_gets_the_package_ask_then_the_second_discount_once():
    aid, fid = "acc_disc_ask", 17_100
    fake, fakes = await _closed_and_discounted(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, "can I get it for 3%")
    await _tick(aid)
    assert _texts(fake)[n:] == DISC_SENT and len(fakes.llm) == llm, (fake.sent[n:], fakes.llm[llm:])
    op = await _op(aid, fid)
    assert op["ask"] == wcfi_bot.DISCOUNT and op["trigger"] == wcfi_bot.ASKED_RATED and op["asked_rated_at"], op
    assert op["face_reask_line"] == DISC_LINES[-1], op
    fakes.face = dict(FACE)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    assert wcfi_rate.discounts(await _rated(aid, fid)) == 2
    for text in ("any cheaper?", "another discount?"):
        n = len(fake.sent)
        await _say(aid, fid, text)
        await _tick(aid)
        assert not set(DISC_SENT) & set(_texts(fake)[n:]) and len(_ppvs(fake)) == 3, fake.sent[n:]


@_jev_stubbed
async def case_discounted_fan_saying_anything_gets_the_package_ask_by_trigger_setting():
    rows = (("any", "Is the content the same", False, True), ("any", "Heey", False, True),
            ("ask", "Is the content the same", False, False), ("never", "Heey", False, False),
            ("never", "can I get it for 3%", False, False), ("any", "Is the content the same", True, False))
    for i, (when, text, bought, asks) in enumerate(rows):
        aid, fid = f"acc_disc_when_{i}", 17_900 + i * 20
        fake, _ = await _closed_and_discounted(aid, fid)
        if bought:
            await _mark_paid(aid, fid, int((await _rated(aid, fid))["discount_msg_id"]))
        n = len(fake.sent)
        await _say(aid, fid, text)
        await _tick(aid, tuning={"second_discount_when": when})
        sent = _texts(fake)[n:]
        assert (sent[-len(DISC_SENT):] == DISC_SENT) is asks, (when, text, fake.sent[n:])
        assert len(_ppvs(fake)) == 2 and (asks or not set(DISC_SENT) & set(sent)), (when, text, fake.sent[n:])
        if bought:
            assert fake.sent[n:] == [], fake.sent[n:]


async def case_emoji_only_turn_gets_the_package_ask_only_while_jev_is_on_with_a_key():
    rows = (("1", True, True), ("0", True, False), ("1", False, False))
    for i, (env, key, asks) in enumerate(rows):
        aid, fid = f"acc_disc_emoji_{i}", 18_100 + i * 20
        fake, _ = await _closed_and_discounted(aid, fid)
        n = len(fake.sent)
        await _say(aid, fid, "😍😍")
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env}), \
                patch.object(wcfi_signals._jev, "has_key", AsyncMock(return_value=key)), \
                patch.object(pic_rating, "keys_ready", AsyncMock(return_value=key)):
            await _tick(aid, tuning={"second_discount_when": "any"})
        sent = _texts(fake)[n:]
        assert (sent[-len(DISC_SENT):] == DISC_SENT) is asks, (env, key, fake.sent[n:])
        assert asks or not set(DISC_SENT) & set(sent), (env, key, fake.sent[n:])


@_jev_stubbed
async def case_rated_fan_who_said_his_age_earlier_gets_no_discount_ask():
    aid, fid = "acc_disc_old_age", 17_120
    fake, fakes = await _closed_and_discounted(aid, fid)
    old = await _say(aid, fid, "im 17")
    async with get_session() as s:
        (await s.get(Message, (aid, fid, old))).created_at = datetime.utcnow() - timedelta(days=2)
    n = len(fake.sent)
    await _say(aid, fid, "can I get it for 3%")
    await _tick(aid)
    assert fake.sent[n:] == [], fake.sent[n:]
    async with get_session() as s:
        assert pic_rating.flagged(await s.get(Fan, (aid, fid)))


def _failing(msg: str, cause: type[Exception]):
    async def ask(st, account_id, qs=()):
        raise GateError(msg) from cause()
    return ask


async def _says_no(st, account_id, qs=()):
    return await price_jev({**st, "fan_new_messages": ""}, account_id, qs)


@_jev_stubbed
async def case_graduated_fan_saying_under_18_is_flagged_in_every_jev_state():
    rows = (("up", _says_no, "1"), ("timeout", _failing("read timed out", TimeoutError), "1"),
            ("no_key", _failing("no TypeSafe key (test)", RuntimeError), "1"), ("off", price_jev, "0"))
    for i, (why, jev, env) in enumerate(rows):
        aid, fid = f"acc_grad_minor_{why}", 17_810 + i
        fake, _ = await _closed_and_discounted(aid, fid)
        assert await _listed(aid, fid), why
        n = len(fake.sent)
        await _say(aid, fid, "im 16 any cheaper?")
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env}):
            await _tick(aid, jev=jev)
        assert fake.sent[n:] == [], (why, fake.sent[n:])
        assert (await _rated(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR, why
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            assert pic_rating.flagged(f) and f.automation_paused_until > datetime.utcnow(), why


async def _says_minor(st, account_id, qs=()):
    return {**await price_jev(st, account_id, qs), wcfi_signals.UNDER18: {"true": .95, "false": .05}}


@_jev_stubbed
async def case_graduated_fan_whose_age_only_jev_catches_is_flagged():
    aid, fid = "acc_grad_minor_jev", 17_820
    fake, _ = await _closed_and_discounted(aid, fid)
    assert await _listed(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "im a junior in hs")
    assert not pic_rating.under_18("im a junior in hs")
    await _tick(aid, jev=_says_minor)
    assert fake.sent[n:] == [], fake.sent[n:]
    assert (await _rated(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert pic_rating.flagged(f) and f.automation_paused_until > datetime.utcnow()


@_jev_stubbed
async def case_discount_ask_face_only_reasks_with_the_discount_line():
    aid, fid = "acc_disc_face", 17_150
    fake, fakes = await _closed_and_discounted(aid, fid)
    await _say(aid, fid, "I wanna see boobs for 3$")
    await _tick(aid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    await _say(aid, fid, "my face", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == wcfi_rate.face_only_ask(DISC_LINES[-1]) and len(_ppvs(fake)) == 2, fake.sent


@_jev_stubbed
async def case_no_discount_ask_for_a_rated_fan_with_no_discount_yet():
    aid, fid = "acc_disc_zero", 17_200
    fake, fakes = await _closed_and_discounted(aid, fid)
    await _patch_rate(aid, fid, discount_at=None)
    n = len(fake.sent)
    await _say(aid, fid, "any cheaper")
    await _tick(aid)
    assert not set(DISC_SENT) & set(_texts(fake)[n:]) and len(_ppvs(fake)) == 2, fake.sent[n:]
    assert (await _op(aid, fid)).get("ask") is None


async def _mark_paid(aid: str, fid: int, mid: int) -> None:
    async with get_session() as s:
        m = await s.get(Message, (aid, fid, mid))
        m.is_paid, m.purchased_at, m.media_ids = True, None, "[]"


@_jev_stubbed
async def case_ppv_bought_without_a_purchase_time_mid_turn_stops_the_package_ask_and_its_reaction():
    subs = (("acc_disc_paid_react", 17_400), ("acc_disc_paid_lines", 17_420), ("acc_disc_paid_bump", 17_440))
    for at, (aid, fid) in enumerate(subs):
        fake, fakes = await _closed_and_discounted(aid, fid)
        first = int((await _rated(aid, fid))["discount_msg_id"])
        rs, op0 = await _rated(aid, fid), await _op(aid, fid)
        async with get_session() as s:
            turns = (await s.get(Fan, (aid, fid))).turn_counter
        n = len(fake.sent)
        real_write, real_send, real_bump = wcfi_react.write, fake.send_message, wc._bump_attempt

        async def react(*_a, **_k):
            if at == 0:
                await _mark_paid(aid, fid, first)
            return "haha ok"

        def send(chat_id, text, **kw):
            got = real_send(chat_id, text, **kw)
            if at == 1 and len(fake.sent) == n + 1:
                with sqlite3.connect(_harness.DB_PATH) as db:
                    db.execute("UPDATE messages SET is_paid=1, purchased_at=NULL, media_ids='[]' "
                               "WHERE account_id=? AND fan_id=? AND message_id=?", (aid, fid, first))
            return got

        async def bump(*a):
            await real_bump(*a)
            if at == 2:
                await _mark_paid(aid, fid, first)
        wcfi_react.write, fake.send_message, wc._bump_attempt = react, send, bump
        try:
            await _say(aid, fid, "can I get it for 3%")
            await _tick(aid)
        finally:
            wcfi_react.write, wc._bump_attempt = real_write, real_bump
        assert _texts(fake)[n:] == ([] if at == 0 else ["haha ok"]), fake.sent[n:]
        op = await _op(aid, fid)
        assert await _rated(aid, fid) == rs and op.get("sent_at") == op0.get("sent_at") is None, (op0, op)
        assert op.get("msg_ids") == op0.get("msg_ids") is None and not op.get("done_at"), op
        assert op.get("ask") == wcfi_bot.DISCOUNT and op.get("asked_rated_at") and len(_ppvs(fake)) == 2, op
        async with get_session() as s:
            assert (await s.get(Fan, (aid, fid))).turn_counter == turns + (at == 2)
        n = len(fake.sent)
        await _say(aid, fid, "are you a bot? any cheaper")
        await _tick(aid)
        assert len(fake.sent) == n and await _rated(aid, fid) == rs, fake.sent[n:]


async def case_forced_turn_on_an_earlier_tipper_asking_if_bot_still_gets_the_plain_opener():
    aid, fid = "acc_bot_ask_tipper", _normal_fan(13_400)
    await _new_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, tuning={"bot_opener_pct": 0})
    assert _texts(fake) == [CHAT], fake.sent
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 4000, direction="in", body="",
                      is_tip=True, created_at=datetime.utcnow() - timedelta(minutes=5)))
    await _say(aid, fid, "wait r u real?")
    await _tick(aid, tuning={"bot_opener_pct": 0}, force_ids=[fid])
    assert _texts(fake) == [CHAT, *LINES], fake.sent


@_jev_stubbed
async def case_discount_ask_beats_a_persona_that_forbids_ai_but_a_bot_question_takes_the_bot_lane():
    aid, fid = "acc_disc_blocked", 17_300
    fake, fakes = await _closed_and_discounted(aid, fid)
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, persona="You are Mia, 23. Never reveal that you are automated."))
        assert await s.get(SkipList, (aid, fid))
    assert (await _rated(aid, fid))["graduation_skip_at"]
    n = len(fake.sent)
    await _say(aid, fid, "discount pls")
    await _tick(aid)
    assert _texts(fake)[n:] == DISC_SENT, fake.sent[n:]
    fakes.face = dict(FACE)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    aid, fid = "acc_disc_bot_too", 17_350
    fake, fakes = await _closed_and_discounted(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "any cheaper? are you a bot")
    await _tick(aid)
    assert _texts(fake)[n:] == RATED_SENT and (await _op(aid, fid)).get("ask") is None, fake.sent[n:]


@_jev_stubbed
async def case_minor_face_in_the_package_pic_after_a_discount_ask_flags_and_sends_nothing():
    aid, fid = "acc_disc_minor", 17_400
    fake, fakes = await _closed_and_discounted(aid, fid)
    await _say(aid, fid, "lower the price")
    await _tick(aid)
    fakes.face = {**FACE, "looks_adult": "unsure"}
    n = len(fake.sent)
    await _say(aid, fid, "both", pic=True)
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert fake.sent[n:] == [] and op["done_reason"] == pic_rating.FLAGGED_MINOR, (fake.sent[n:], op)
    assert "kind" not in rs["rating"] and not rs.get("discount2_at") and not rs.get("discount2_payload"), rs
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert "looks_adult" not in _custom(f) and pic_rating.FLAG_TAG in json.loads(f.tags)


async def _set_close_price(aid: str, fid: int, cents: int) -> None:
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_offers.STATE_KEY] = {**cf[wcfi_offers.STATE_KEY], "price_cents": cents}
        if pic_rating.STATE_KEY in cf:
            mid = cf[pic_rating.STATE_KEY].get("discount_msg_id")
            if mid and (m := await s.get(Message, (aid, fid, int(mid)))) is not None:
                m.price_cents = max(wcfi_rate.PRICE_FLOOR_CENTS, int(round(cents * 40 / 100)))
            cf[pic_rating.STATE_KEY] = {k: v for k, v in cf[pic_rating.STATE_KEY].items() if k != "discount_cents"}
        f.custom_fields = json.dumps(cf)


@_jev_stubbed
async def case_floored_close_promises_and_sends_the_same_smaller_discount():
    aid, fid = "acc_disc_floor", 17_500
    fake, fakes = await _closed_and_discounted(aid, fid)
    await _set_close_price(aid, fid, 1000)
    n = len(fake.sent)
    await _say(aid, fid, "any cheaper?")
    await _tick(aid)
    assert _texts(fake)[n:] == [DISC_SENT[0], DISC_LINES[1].replace("50%", "25%")], fake.sent[n:]
    fakes.face = dict(FACE)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    ppv = fake.sent[-1]
    assert ppv[2].get("price") == 3.0 and ppv[1] == CAPTION.replace("60%", "25%") and len(_ppvs(fake)) == 3, fake.sent
    aid, fid = "acc_disc_nofloor", 17_550
    fake, fakes = await _closed_and_discounted(aid, fid)
    await _set_close_price(aid, fid, 500)
    n = len(fake.sent)
    await _say(aid, fid, "any cheaper?")
    await _tick(aid)
    assert not any("% off" in x or x == DISC_SENT[0] for x in _texts(fake)[n:]), fake.sent[n:]
    assert len(_ppvs(fake)) == 2 and (await _op(aid, fid)).get("ask") is None, fake.sent


@_jev_stubbed
async def case_photo_sent_with_a_cheaper_ask_is_screened_first():
    aid, fid = "acc_disc_photo_minor", 17_600
    fake, fakes = await _closed_and_discounted(aid, fid)
    fakes.face = {**FACE, "looks_adult": "unsure"}
    n = len(fake.sent)
    await _say(aid, fid, "can I get it cheaper", pic=True)
    await _tick(aid)
    await _tick(aid)
    rs, op = await _rated(aid, fid), await _op(aid, fid)
    assert fake.sent[n:] == [] and rs["done_reason"] == pic_rating.FLAGGED_MINOR, (fake.sent[n:], rs)
    assert op.get("ask") is None and not op.get("asked_rated_at") and not rs.get("discount2_at"), (op, rs)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert pic_rating.flagged(f) and "looks_adult" not in _custom(f)
    aid, fid = "acc_disc_photo_adult", 17_650
    fake, fakes = await _closed_and_discounted(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "can I get it cheaper", pic=True)
    await _tick(aid)
    assert _texts(fake)[n:] == [RATING] and len(_ppvs(fake)) == 2, fake.sent[n:]
    assert (await _op(aid, fid)).get("ask") is None


@_jev_stubbed
async def case_discount_ask_with_an_incomplete_profile_makes_no_paid_call():
    aid, fid = "acc_disc_gaps", 17_700
    fake, fakes = await _closed_and_discounted(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.occupation = f.hobbies = f.home_city = None
        f.recent_events = "[]"
        f.questions_asked = json.dumps([])
    n, llm, jev = len(fake.sent), len(fakes.llm), len(QUIET_JEV)
    await _say(aid, fid, "can I get it for 3%")
    await _tick(aid)
    assert _texts(fake)[n:] == DISC_SENT, fake.sent[n:]
    assert len(fakes.llm) == llm and len(QUIET_JEV) > jev, (fakes.llm[llm:], QUIET_JEV)


REASK = wcfi_settings.RATE_REASK_LINE
NOPIC2 = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_NOPIC_CAPTION, 50, False)
FACE_NOPIC2 = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_FACE_NOPIC_CAPTION, 50, False)


async def _package_asked(aid: str, fid: int):
    fake, fakes = await _closed_and_discounted(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "can I get it for 3%")
    await _tick(aid)
    assert _texts(fake)[n:] == DISC_SENT, fake.sent[n:]
    return fake, fakes


async def _age_op(aid: str, fid: int, minutes: int = 180) -> None:
    gap = timedelta(minutes=minutes)
    async with get_session() as s:
        for m in (await s.execute(select(Message).where(Message.account_id == aid, Message.fan_id == fid))).scalars():
            m.created_at -= gap
        f = await s.get(Fan, (aid, fid))
        st = fan_state(f, wcfi_bot.STATE_KEY)
        for k in ("asked_rated_at", "sent_at", "face_reask_at", "pic_reask_at"):
            if at := pic_rating.parse_iso(st.get(k)):
                st[k] = (at - gap).isoformat()
        put_fan_state(f, wcfi_bot.STATE_KEY, st)


@_jev_stubbed
async def case_face_only_package_pic_asks_for_the_dick_in_it_and_the_nopic_ppv_wants_the_package():
    aid, fid = "acc_disc_face_only", 17_390
    fake, fakes = await _package_asked(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
    fakes.face = {**FACE, "face_and_dick_same_photo": "no"}
    n = len(fake.sent)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    want = wcfi_rate.face_only_ask(DISC_LINES[-1])
    assert _texts(fake)[n:] == [CHAT, want] and want.startswith(wcfi_settings.FACE_ONLY_ASK), fake.sent[n:]
    for text in ("I just did", "??", "lol", "still no", "hm"):
        if len(_ppvs(fake)) == 3:
            break
        await _say(aid, fid, text)
        await _tick(aid)
        await _age_op(aid, fid)
    disc = _ppvs(fake)[-1]
    assert len(_ppvs(fake)) == 3 and disc[1] == FACE_NOPIC2, fake.sent[n:]


@_jev_stubbed
async def case_package_ask_ignored_twice_reasks_then_sends_the_second_discount_without_a_pic():
    aid, fid = "acc_disc_nopic", 17_300
    fake, fakes = await _package_asked(aid, fid)
    for text in ("haha", "nah"):
        await _say(aid, fid, text)
        await _tick(aid)
    assert _texts(fake)[-1] == REASK and _texts(fake).count(REASK) == 1, fake.sent
    op = await _op(aid, fid)
    assert op["pic_asks"] == 2 and op["pic_reask_at"] and not op.get("nopic_at"), op
    for text in ("lol", "still no"):
        await _say(aid, fid, text)
        await _tick(aid)
    disc = fake.sent[-1]
    assert disc[1] == NOPIC2 and disc[2].get("price") == 3.0 and len(_ppvs(fake)) == 3, fake.sent
    assert wcfi_rate.discounts(await _rated(aid, fid)) == 2
    op = await _op(aid, fid)
    assert op["nopic_at"] and not op.get("rated_at"), op
    n = len(fake.sent)
    for text in ("thanks", "another discount?"):
        await _say(aid, fid, text)
        await _tick(aid)
    assert len(_ppvs(fake)) == 3 and REASK not in _texts(fake)[n:], fake.sent[n:]


@_jev_stubbed
async def case_silent_fan_after_the_package_ask_gets_reask_then_the_second_discount():
    aid, fid = "acc_disc_nopic_quiet", 17_310
    fake, fakes = await _package_asked(aid, fid)
    n = len(fake.sent)
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent[n:]
    await _age_op(aid, fid)
    await _tick(aid)
    assert _texts(fake)[n:] == [REASK], fake.sent[n:]
    await _tick(aid)
    assert _texts(fake)[n:] == [REASK], fake.sent[n:]
    await _age_op(aid, fid)
    await _tick(aid)
    assert _texts(fake)[n:] == [REASK, NOPIC2] and len(_ppvs(fake)) == 3, fake.sent[n:]
    await _age_op(aid, fid)
    await _tick(aid)
    assert len(fake.sent) == n + 2, fake.sent[n:]


@_jev_stubbed
async def case_operator_after_the_package_ask_blocks_the_no_pic_second_discount():
    aid, fid = "acc_disc_nopic_op", 17_320
    fake, fakes = await _package_asked(aid, fid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 99, direction="out",
                      body="hey its me for real", created_at=datetime.utcnow()))
    n = len(fake.sent)
    await _age_op(aid, fid)
    await _tick(aid)
    for text in ("haha", "nah", "lol", "still no"):
        await _say(aid, fid, text)
        await _tick(aid)
    assert REASK not in _texts(fake)[n:] and len(_ppvs(fake)) == 2, fake.sent[n:]


@_jev_stubbed
async def case_pic_after_the_reask_gets_rated_and_the_normal_second_discount():
    aid, fid = "acc_disc_nopic_pic", 17_330
    fake, fakes = await _package_asked(aid, fid)
    for text in ("haha", "nah"):
        await _say(aid, fid, text)
        await _tick(aid)
    assert _texts(fake)[-1] == REASK, fake.sent
    fakes.face = dict(FACE)
    await _say(aid, fid, "fine", pic=True)
    await _tick(aid)
    assert _texts(fake)[-2] == RATING and _is_second(fake.sent[-1]) and len(_ppvs(fake)) == 3, fake.sent
    assert not (await _op(aid, fid)).get("nopic_at")


@_jev_stubbed
async def case_no_pic_asks_zero_keeps_waiting_for_the_package_pic():
    aid, fid = "acc_disc_nopic_off", 17_340
    fake, fakes = await _package_asked(aid, fid)
    n = len(fake.sent)
    for text in ("haha", "nah", "lol", "still no"):
        await _say(aid, fid, text)
        await _tick(aid, tuning={"rate_nopic_asks": 0})
    await _age_op(aid, fid)
    await _tick(aid, tuning={"rate_nopic_asks": 0})
    assert REASK not in _texts(fake)[n:] and len(_ppvs(fake)) == 2, fake.sent[n:]


@_jev_stubbed
async def case_minor_after_the_package_ask_gets_no_second_discount():
    aid, fid = "acc_disc_nopic_minor", 17_350
    fake, fakes = await _package_asked(aid, fid)
    for text in ("haha", "nah", "lol", "im 16"):
        await _say(aid, fid, text)
        await _tick(aid)
    assert len(_ppvs(fake)) == 2, fake.sent
    async with get_session() as s:
        assert pic_rating.flagged(await s.get(Fan, (aid, fid)))


@_jev_stubbed
async def case_a_purchase_landing_mid_send_stops_the_no_pic_reask():
    aid, fid = "acc_disc_nopic_tip", 17_360
    fake, fakes = await _package_asked(aid, fid)
    await _say(aid, fid, "haha")
    await _tick(aid)
    real, tipped = wcfi_rate._operator_since, []

    async def buy_first(t, since):
        if not tipped:
            tipped.append(1)
            async with get_session() as s:
                await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fid,
                                                      Message.direction == "out", Message.price_cents > 0)
                                .values(is_paid=True))
        return await real(t, since)
    wcfi_rate._operator_since = buy_first
    try:
        await _say(aid, fid, "nah")
        await _tick(aid)
    finally:
        wcfi_rate._operator_since = real
    assert tipped and REASK not in _texts(fake) and len(_ppvs(fake)) == 2, fake.sent


@_jev_stubbed
async def case_a_landed_package_reask_whose_stamp_crashed_is_not_resent():
    aid, fid = "acc_disc_nopic_crash", 17_370
    fake, fakes = await _package_asked(aid, fid)
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if "pic_asks" in (patches(t.f) if callable(patches) else patches).get(wcfi_bot.STATE_KEY, {}):
            raise RuntimeError("worker died")
        await real(t, patches)
    await _say(aid, fid, "haha")
    await _tick(aid)
    wcfi_rate.save_keys = crash
    try:
        await _say(aid, fid, "nah")
        await _rate_tick(aid, crash=True, tuning={"bot_opener_pct": 50})
    finally:
        wcfi_rate.save_keys = real
    assert _texts(fake).count(REASK) == 1 and not (await _op(aid, fid)).get("pic_asks"), fake.sent
    await _say(aid, fid, "lol")
    await _tick(aid)
    assert _texts(fake).count(REASK) == 1 and (await _op(aid, fid))["pic_asks"] == 2, fake.sent


async def case_bot_question_after_a_no_pic_first_discount_gets_the_package_ask():
    nopic = {"done_reason": "rated_nopic"}
    t = _rated_turn(_disc_fan(rate=nopic, rated=False))
    assert await wcfi_bot.pick(t) == (wcfi_bot.BOT, wcfi_bot.ASKED_RATED)
    assert wcfi_bot.rated_ask_lines(t) == (wcfi_bot.DISCOUNT, DISC_LINES)
    assert wcfi_bot.rated_lane(t.f, t.c, wcfi_settings.DEFAULTS, allowed=False, keys=True)
    rated = _rated_turn(_disc_fan())
    assert wcfi_bot.rated_ask(rated) and not wcfi_bot.discount_ask(rated)
    assert not wcfi_bot.discount_ask(_rated_turn(_disc_fan(rate={"done_reason": "graduated"}, rated=False)))


@_jev_stubbed
async def case_a_capped_run_still_sends_the_canned_package_reask():
    aid, fid = "acc_disc_nopic_cap", 17_380
    fake, fakes = await _package_asked(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    await _say(aid, fid, "haha")
    await _tick(aid)
    llm_client.cap_state = capped
    try:
        await _say(aid, fid, "nah")
        await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert _texts(fake)[-1] == REASK, fake.sent


@_jev_stubbed
async def case_cap_zero_still_honors_package_photo_and_nopic_without_free_chat():
    aid, fid = "acc_cap0_pic", 17_610
    fake, fakes = await _closed_and_discounted(aid, fid)
    cap0 = {"bot_max_fan_messages": 0}
    await _say(aid, fid, "any cheaper?")
    await _tick(aid, tuning=cap0)
    n = len(fake.sent)
    assert _texts(fake)[-1] == DISC_LINES[-1], fake.sent
    await _say(aid, fid, "just chatting")
    await _tick(aid, tuning=cap0)
    assert fake.sent[n:] == [], fake.sent[n:]
    fakes.face = dict(FACE)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid, tuning=cap0)
    assert len(_ppvs(fake)) == 3 and _ppvs(fake)[-1][2].get("price") == 3.0, fake.sent[n:]
    aid2, fid2 = "acc_cap0_nopic", 17_611
    fake2, _ = await _closed_and_discounted(aid2, fid2)
    await _say(aid2, fid2, "any cheaper?")
    await _tick(aid2, tuning=cap0)
    for text in ("nah", "nope", "still no", "fine"):
        if len(_ppvs(fake2)) == 3:
            break
        await _say(aid2, fid2, text)
        await _tick(aid2, tuning=cap0)
        await _age_op(aid2, fid2)
    assert len(_ppvs(fake2)) == 3 and _ppvs(fake2)[-1][2].get("price") == 3.0, fake2.sent
    aid3, fid3 = "acc_cap0_unrated", 17_612
    await _new_fan(aid3, fid3, "hey there")
    fake3, _ = _use_fake(), Fakes().install()
    async with get_session() as s:
        f3 = await s.get(Fan, (aid3, fid3))
        f3.gather_close_at = datetime.utcnow()
    await _tick(aid3, force_ids=[fid3], tuning={"rate_pic": False, "bot_max_fan_messages": 0})
    assert _texts(fake3) == [CHAT], fake3.sent


def case_second_discount_compounds_on_recorded_first_cents_after_pct_change():
    f = _disc_fan(close={**CLOSE, "price_cents": 14500}, rate={"discount_at": "a", "discount_cents": 5800})
    lower = wcfi_settings.Settings.from_steps({"tuning": {"rate_discount_pct": 20}})
    assert wcfi_rate.second_discount_of(CLOSE | {"price_cents": 14500}, wcfi_rate.state_of(f), lower)[1:4:2] == (4640, 20)
    assert wcfi_rate.second_discount_of(CLOSE | {"price_cents": 14500}, wcfi_rate.state_of(f), lower,
                                        quoted_cents=2320)[1:4:2] == (2320, 60)
    stale = _disc_fan(close={**CLOSE, "price_cents": 2000}, rate={"discount_at": "a", "discount_cents": 5800})
    assert wcfi_rate.second_discount_of(CLOSE | {"price_cents": 2000}, wcfi_rate.state_of(stale),
                                        wcfi_settings.DEFAULTS)[1:4:2] == (320, 60)


@_jev_stubbed
async def case_legacy_first_discount_recovers_sent_price_and_face_plan_and_audio_at_cap_zero():
    aid, fid = "acc_legacy_disc", 17_620
    fake, fakes = await _closed_and_discounted(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_offers.STATE_KEY]["price_cents"] = 14500
        mid = int(cf[pic_rating.STATE_KEY]["discount_msg_id"])
        cf[pic_rating.STATE_KEY].pop("discount_cents", None)
        f.custom_fields = json.dumps(cf)
        msg = await s.get(Message, (aid, fid, mid))
        msg.price_cents = 5800
    await _say(aid, fid, "any cheaper?")
    await _tick(aid, tuning={"rate_discount_pct": 20})
    fakes.face = dict(FACE)
    await _say(aid, fid, "both", pic=True)
    await _tick(aid, tuning={"rate_discount_pct": 20})
    assert _ppvs(fake)[-1][2].get("price") == 46.4, fake.sent[-3:]
    f_fp = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
                 "asked_rated_at": datetime.utcnow().isoformat(),
                 "face_plan": {"pic_id": "9", "parts": ["a", "b"], "tries": 1}})
    c_fp = _rated_turn(f_fp, "hey").c
    c_fp.fan_msg_n = 0
    zero = wcfi_settings.Settings.from_steps({"tuning": {"bot_max_fan_messages": 0}})
    assert wcfi_bot.rated_lane(f_fp, c_fp, zero, allowed=True, keys=True) and wcfi_bot.replay_due(f_fp)
    f_fp_rated = _fan({**wcfi_bot.state_of(f_fp), "rated_at": datetime.utcnow().isoformat()})
    assert not wcfi_rate.face_replay_due(wcfi_bot.state_of(f_fp_rated)) and not wcfi_bot.replay_due(f_fp_rated)
    aid2, fid2 = "acc_cap0_audio", 17_621
    fake2, _ = await _closed_and_discounted(aid2, fid2)
    await _say(aid2, fid2, "any cheaper?")
    await _tick(aid2, tuning={"bot_max_fan_messages": 0})
    async with get_session() as s:
        s.add(Message(account_id=aid2, fan_id=fid2, message_id=fid2 * 10_000 + 777, direction="in", body="",
                      media_count=1, raw_json=json.dumps({"media": [{"type": "audio"}]}),
                      created_at=datetime.utcnow() + timedelta(seconds=1)))
    res = await _tick(aid2, tuning={"bot_max_fan_messages": 0})
    assert res["newly_skiplisted"] == 0 and res["replies_sent"] == 0, res


def case_face_only_ask_handles_personalized_scene_and_preserves_custom_nopic():
    from automations import wcfi_personal_ask as wpa
    trades = wpa.SCENE_LINES["trades"]
    for tpl, tail in ((wpa.PACKAGE_ASK, " and if i like the whole package ill give u another 50% off"),
                      (wpa.PACKAGE_RATE, " and ill rate the whole package 😈")):
        rendered = tpl.replace("{scene}", trades).replace("{pct}", "50")
        assert wcfi_rate.face_only_ask(rendered) == f"{wcfi_settings.FACE_ONLY_ASK}{tail}", rendered
    assert wcfi_rate.face_only_ask("custom creator ask") == "custom creator ask"
    custom = wcfi_settings.Settings.from_steps({"tuning": {"rate_nopic_caption": "custom {pct}% off"}})
    assert wcfi_rate.nopic_caption(wcfi_settings.DEFAULTS, {"face_reask_at": "x"}) == wcfi_settings.RATE_FACE_NOPIC_CAPTION
    assert wcfi_rate.nopic_caption(custom, {"face_reask_at": "x"}) == "custom {pct}% off"


def case_rules_bot_cap_ordinal_and_zero_label():
    from automations import wcfi_rules
    assert [wcfi_rules._ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 30)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "30th"]


if __name__ == "__main__":
    _harness.run()
