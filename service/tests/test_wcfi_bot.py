#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import logging  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from automations import pic_rating, wcfi_bot, wcfi_decide, wcfi_rate, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AccountAiConfig, Fan, Message, SkipList, WelcomeSent  # noqa: E402
import send_ops  # noqa: E402
from of_pacing import SendDispatchExpired  # noqa: E402
from fans import _pic_rating  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _seed_account, _seed_fan  # noqa: E402
import llm_client  # noqa: E402
from test_wcfi_rate import CHAT, RATING, Fakes, _entered, _say, _use_fake  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402

LINES = list(wcfi_settings.BOT_OPENER_LINES)
RATED_LINES = list(wcfi_settings.BOT_RATED_LINES)
REC = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": "2026-12-01T00:00:00"}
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


def case_forbids_ai_rows():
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
    for text, want in rows:
        assert wcfi_bot.forbids_ai(text) is want, (text, want)
    assert wcfi_bot.forbids_ai("Mia, 23.", "Never reveal you are automated.")
    assert not wcfi_bot.forbids_ai("Mia, 23.", None)


def case_asks_if_bot_rows():
    hits = ["are you a bot", "r u real", "is this ai", "is this automated", "u a robot?", "chatgpt?", "are you real",
            "R U REAL??", "am i talking to a bot lol", "ur a bot arent u", "is this even a real person", "u real?",
            "are u human", "bot?", "is this A.I.", "you\u2019re a chatbot", "is it ai or u", "is this really you?",
            "are you a bot \U0001F602", "talking to a real person?", "is this you or a bot"]
    misses = ["real nice", "you look real nice", "grab me a bottle", "bottom or top", "are you really from ohio",
              "do you like ai art", "robotics major lol", "im a bot jk", "", "hey gorgeous", "about to get real",
              "Is it real leather?", "Have you tried ChatGPT?", "is this you in the pic?", "is this real leather",
              "i use ai at work, have you tried chatgpt?", "is it ai generated?"]
    for text in hits:
        assert wcfi_bot.asks_if_bot([("in", text)]), text
    for text in misses:
        assert not wcfi_bot.asks_if_bot([("in", text)]), text
    assert wcfi_bot.asks_if_bot([("out", "hey"), ("in", "wait"), ("in", "are you a bot")])
    assert not wcfi_bot.asks_if_bot([("in", "are you a bot"), ("out", "nope"), ("in", "ok cool")])
    assert wcfi_bot.asks_if_bot([("in", "is this"), ("in", "fake?")])
    assert not wcfi_bot.asks_if_bot([("in", "fake?"), ("in", "is this")])


def _ask_turn(f, messages, handoff_index=None):
    cand = type("Cand", (), {"rate": None, "messages": messages, "fan_id": 1, "handoff_index": handoff_index})()
    return wc._Turn(cfg=type("C", (), {"rate_keys": True, "bot_on": True, "bot_blocked": False,
                                       "settings": wcfi_settings.DEFAULTS})(), c=cand,
                    client=None, profile=None, now=datetime.utcnow(), out=wc.TurnOutcome(), f=f)


def _rated_turn(f, text="are you a bot", *, lines=None, bot_on=True, blocked=False, keys=True):
    settings = wcfi_settings.DEFAULTS if lines is None else wcfi_settings.Settings.from_steps(
        {"tuning": {"bot_rated_lines": lines}})
    cfg = type("C", (), {"rate_keys": keys, "bot_on": bot_on, "bot_blocked": blocked, "settings": settings,
                         "account_id": "x"})()
    cand = type("Cand", (), {"rate": None, "messages": [("in", text)], "fan_id": 1, "handoff_index": None})()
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
                 c=type("Cand", (), {"rate": None, "messages": [("in", "are you a bot")]})(),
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
    assert pending["parts"] == [RATING] and _texts(fake).count(RATING) == 1, (pending, fake.sent)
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
        assert _texts(fake)[-1] == RATING and res["closing_ppvs_sent"] == 0, (fake.sent, res)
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
        assert wcfi_bot.photo_kind(bucket, face) == want, (bucket, face, want)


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


async def case_rated_ask_then_package_pic_is_rerated_with_a_face_line_and_no_discount():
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
    assert _texts(fake) == [*RATED_LINES, CHAT, RATED_LINES[-1]], fake.sent
    face = [c["messages"][1]["content"] for c in fakes.llm if "He sent his face only" in c["messages"][0]["content"]]
    assert face and face[-1].startswith("HIS FACE: smiling, a beard, short hair\n"), face
    op = await _op(aid, fid)
    assert op["face_reask_at"] and not op.get("done_at"), op
    await _say(aid, fid, "face again", pic=True)
    await _tick(aid)
    assert _texts(fake) == [*RATED_LINES, CHAT, RATED_LINES[-1], CHAT], fake.sent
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
    assert _texts(fake) == [*RATED_LINES, RATED_LINES[-1]], fake.sent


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


async def case_rated_ask_lane_closes_after_48h():
    f = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
              "asked_rated_at": (datetime.utcnow() - timedelta(hours=47)).isoformat()})
    assert wcfi_bot.lane_open(f)
    f = _fan({"arm": wcfi_bot.BOT, "trigger": wcfi_bot.ASKED_RATED, "sent_at": "x",
              "asked_rated_at": (datetime.utcnow() - timedelta(hours=49)).isoformat()})
    assert not wcfi_bot.lane_open(f)


def case_face_line_with_a_label_leak_is_dropped():
    assert pic_rating.leaks("HIS FACE: smiling", [])
    assert pic_rating.leaks("ok HIS FACE IS IN THIS ONE TOO lol", [])
    assert not pic_rating.leaks("ok that smile tho", [])


async def case_rated_through_the_close_then_asks_if_bot_and_sends_the_package():
    aid, fid = "acc_bot_rated_closed", 15_200
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    rs = await _rated(aid, fid)
    assert rs["done_reason"] == "rated" and rs["discount_at"] and rs["rating"]["bucket"] == "big", rs
    async with get_session() as s:
        assert (await s.get(Fan, (aid, fid))).gather_close_at is not None and await s.get(SkipList, (aid, fid))
    n, ppvs = len(fake.sent), sum(1 for x in fake.sent if x[2].get("price"))
    await _say(aid, fid, "wait are you a bot?")
    await _tick(aid)
    assert _texts(fake)[n:] == RATED_LINES, fake.sent
    fakes.face = dict(FACE)
    await _say(aid, fid, "whole package", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == RATING and sum(1 for x in fake.sent if x[2].get("price")) == ppvs, fake.sent
    rs = await _rated(aid, fid)
    assert rs["rating"]["kind"] == "package" and rs["history"][0]["bucket"] == "big", rs
    held = _fan(rate={"done_at": "x", "discount_sending_at": "y"})
    held.gather_close_at = datetime.utcnow()
    assert await wcfi_bot.pick(_rated_turn(held)) == (None, None)
    open_rate = _fan(rate={"close_at": "x"})
    open_rate.gather_close_at = datetime.utcnow()
    assert await wcfi_bot.pick(_rated_turn(open_rate)) == (None, None)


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
        assert f.custom_fields == before and await s.get(SkipList, (aid, fid)), f.custom_fields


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
    assert op["face_plan"]["parts"] == [CHAT, RATED_LINES[-1]] and not op.get("face_reask_at"), op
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
    assert _texts(fake) == [*RATED_LINES, CHAT, RATED_LINES[-1]], fake.sent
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

if __name__ == "__main__":
    _harness.run()
