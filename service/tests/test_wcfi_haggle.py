#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
from automations import pic_rating, wcfi_bot, wcfi_decide, wcfi_offers, wcfi_rate, wcfi_settings, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message  # noqa: E402
from test_wcfi_rate import ASK, CHAT, NOPIC, RATING, _entered, _plain, _listed, _say, _st  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402
from test_wcfi_bot import CLOSE, _disc_fan, _rated_turn  # noqa: E402

OFFER = ["3$ no 😂", "but send me a pic of ur dick, if i like it u get 60% off 😈"]
CONTENT = ["u want more? 😈", "send me a pic of ur dick, if i like it u get 60% off 😈"]
CONTENT_SENT = [CONTENT[0], CONTENT[1].removesuffix(" 😈")]
EARNED = ["ok u want that discount? 😈", "send me a pic of ur dick, if i like it u get 60% off"]
TEASE_FALLBACK = "3$ no 😂 u have to earn a discount"
S0 = replace(wcfi_settings.DEFAULTS, haggle_tease_pct=0)
S100 = replace(wcfi_settings.DEFAULTS, haggle_tease_pct=100)
NUDGE_OFF = {"haggle_tease_pct": 0, "haggle_nudge_on": False}


async def _tick(aid: str, **extra):
    return await _rate_tick(aid, **{"tuning": {"haggle_tease_pct": 0}, **extra})


async def _tease_tick(aid: str, **extra):
    return await _rate_tick(aid, **{"tuning": {"haggle_tease_pct": 100}, **extra})


def _texts(fake) -> list[str]:
    return [t for _, t, _ in fake.sent]


def case_amount_capture_rows():
    rows = [("gimme for 3$", "3$"), ("$5?", "$5"), ("cheaper?", None), ("discount pls", None),
            ("can u do it for 5 bucks", "5 bucks"), ("can i get 80% off", None), ("hey", None)]
    for text, want in rows:
        assert wcfi_bot.discount_amount([("in", text)]) == want, (text, want)
    for text in ("gimme for 3$", "$5?", "cheaper?", "discount pls"):
        assert wcfi_bot.asks_discount([("in", text)]), text


def case_first_line_rows():
    rest = "but send me a pic of ur dick, if i like it u get 60% off 😈"
    rows = [("3$", 2000, "3$ no 😂"), ("20$", 2000, "lol no 😂"), ("$25", 2000, "lol no 😂"), (None, 2000, "lol no 😂"),
            ("5 bucks", 1500, "5 bucks no 😂")]
    for amount, price, first in rows:
        assert wcfi_bot.offer_lines(amount, price, 60) == [first, rest], (amount, price)
    assert wcfi_bot.offer_lines("3$", 1500, 40)[1].endswith("u get 40% off 😈")


def _snap(**kw) -> wcfi_decide.RateSnap:
    base = {"bought": False, "expired": False, "discount_pending": False, "ask_satisfied": False, "pic": False,
            "turns": 1, "after": 2}
    return wcfi_decide.RateSnap(**{**base, **kw})


def case_rate_action_table():
    rows = [
        ("U1 T1 chat", _snap(), "chat"),
        ("U1 T2 chat", _snap(turns=2), "ask"),
        ("U2/U10 T1 haggle", _snap(haggle="offer"), "offer"),
        ("U6 T2 haggle beats ask", _snap(turns=2, haggle="offer"), "offer"),
        ("U7 haggle after ask, no nudge yet", _snap(ask_satisfied=True, haggle="offer"), "chat"),
        ("U10 T2 pic", _snap(ask_satisfied=True, pic=True), "rate"),
        ("U10 T3 discount out", _snap(ask_satisfied=True, discount_pending=True), "finish"),
        ("U13 T2 no pic", _snap(ask_satisfied=True), "chat"),
        ("U13 T3 no pic", _snap(ask_satisfied=True, turns=2), "graduate"),
        ("U14 bought", _snap(haggle="offer", bought=True), "graduate"),
        ("rate_on off", _snap(haggle="offer", expired=True), "graduate"),
        ("pic + haggle", _snap(haggle="offer", pic=True), "rate"),
        ("follow", _snap(haggle="offer", follow=True), "rerate"),
        ("U3/U5 T1 haggle|content, arm tease", _snap(haggle="tease"), "tease"),
        ("U3/U5 T2 after the tease", _snap(haggle="offer", turns=2), "offer"),
        ("U11 T2 pic after the tease", _snap(haggle="offer", pic=True), "rate"),
        ("pic on the tease turn", _snap(haggle="tease", pic=True), "rate"),
        ("tease arm, bought", _snap(haggle="tease", bought=True), "graduate"),
        ("U2/U4 T2 no pic", _snap(ask_satisfied=True, nudge_cap=2), "nudge"),
        ("U2/U4 T3 no pic", _snap(ask_satisfied=True, turns=2, nudges=1, nudge_cap=2), "nudge"),
        ("U12 T4 at the cap", _snap(ask_satisfied=True, turns=3, nudges=2, nudge_cap=2), "graduate"),
        ("at the cap, early", _snap(ask_satisfied=True, nudges=2, nudge_cap=2), "chat"),
        ("U7 haggle after the plain ask", _snap(ask_satisfied=True, turns=1, nudge_cap=2), "nudge"),
        ("nudge, pic", _snap(ask_satisfied=True, pic=True, nudge_cap=2), "rate"),
        ("nudge, bought", _snap(ask_satisfied=True, bought=True, nudge_cap=2), "graduate"),
        ("nudge, discount out", _snap(ask_satisfied=True, discount_pending=True, nudge_cap=2), "finish"),
        ("U13 nudge off", _snap(ask_satisfied=True, turns=2, nudge_cap=0), "graduate"),
        ("not asked yet", _snap(turns=2, nudge_cap=2), "ask"),
    ]
    for name, snap, want in rows:
        assert wcfi_decide.rate_action(snap) == want, (name, wcfi_decide.rate_action(snap), want)


def _unrated(rate=None, close=CLOSE) -> Fan:
    f = Fan(account_id="x", fan_id=1, tags="[]")
    st = {"close_at": datetime.utcnow().isoformat(), **(rate or {})}
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: st, **({wcfi_offers.STATE_KEY: close} if close else {})})
    return f


def _offer(f, messages, settings, *, keys: bool):
    return wcfi_rate.offer(f, messages, settings, keys=keys, price=wcfi_bot.asks_discount(messages))


def case_offer_lane_rows():
    s = S0
    msgs = [("in", "gimme for 3$")]
    lines = list(OFFER)
    assert _offer(_unrated(), msgs, s, keys=True) == wcfi_rate.AskOffer(600, lines, "haggle")
    assert wcfi_rate.offer(_unrated(), msgs, s, keys=True) is None
    assert _offer(_unrated(), msgs, s, keys=False) is None
    assert _offer(_unrated(), [("in", "gimme for 3$ are you a bot")], s, keys=True) is None
    assert _offer(_unrated(), [("in", "thanks babe")], s, keys=True) is None
    assert _offer(None, msgs, s, keys=True) is None
    assert _offer(_unrated({"discount_at": "a"}), msgs, s, keys=True) is None
    assert _offer(_unrated({"discount2_at": "a"}), msgs, s, keys=True) is None
    assert _offer(_unrated(close={**CLOSE, "price_cents": 300}), msgs, s, keys=True) is None
    assert _offer(_unrated(close=None), msgs, s, keys=True) is None
    got = _offer(_unrated(close={**CLOSE, "price_cents": 500}), msgs, s, keys=True)
    want = ["3$ no 😂", "but send me a pic of ur dick, if i like it u get 40% off 😈"]
    assert got == wcfi_rate.AskOffer(300, want, "haggle"), got
    for bare in ("discount", "Discount!", "a discount", "discount pls"):
        assert wcfi_bot.asks_discount([("in", bare)]), bare
    assert not wcfi_bot.asks_discount([("in", "thanks for the discount")])


def case_content_lane_rows():
    s = S0
    for text in ("send me more", "i want it", "show me more", "send me more pics"):
        got = wcfi_rate.offer(_unrated(), [("in", text)], s, keys=True)
        assert got == wcfi_rate.AskOffer(600, CONTENT, "content"), text
    got = wcfi_rate.offer(_unrated(close={**CLOSE, "price_cents": 500}), [("in", "show me more")], s, keys=True)
    assert got == wcfi_rate.AskOffer(300, [CONTENT[0], CONTENT[1].replace("60%", "40%")], "content"), got
    assert _offer(_unrated(), [("in", "show me more"), ("in", "gimme for 3$")], s,
                  keys=True) == wcfi_rate.AskOffer(600, OFFER, "haggle")
    msgs = [("in", "send me more")]
    assert wcfi_rate.offer(_unrated(), [("in", "send me more are you a bot")], s, keys=True) is None
    assert wcfi_rate.offer(_unrated(), msgs, s, keys=False) is None
    assert wcfi_rate.offer(_unrated({"discount_at": "a"}), msgs, s, keys=True) is None
    assert wcfi_rate.offer(_unrated(close=None), msgs, s, keys=True) is None
    assert wcfi_rate.offer(_unrated(), [("in", "dont send me more pics")], s, keys=True) is None
    for text in ("I want it to rain tomorrow", "Send me more, your jokes are hilarious", "i can send more"):
        assert wcfi_rate.offer(_unrated(), [("in", text)], s, keys=True) is None, text
    got = wcfi_rate.offer(_unrated(), msgs, s, keys=True)
    assert (got.quoted_cents, got.lines, got.trigger) == (600, CONTENT, "content"), got


def case_one_detector_for_both_lanes():
    c = _rated_turn(_disc_fan(), "gimme for 3$").c
    for price in (False, True):
        c.signal = wcfi_signals.Signal(price, {}, None)
        assert wcfi_bot.discount_ask_due(_disc_fan(), c, wcfi_settings.DEFAULTS) is price
        got = wcfi_rate.offer(_unrated(), [("in", "gimme for 3$")], S0, keys=True,
                              price=wcfi_signals.answer(c).price_ask)
        assert (got is not None) is price, got


def case_prices_are_not_ages():
    for text in ("can u do it for $16?", "16$", "16 bucks?", "$ 17", "17 dollars", "16.50", "see u at 16:00",
                 "17cm", "16 cm", "im 18", "16k followers"):
        assert not pic_rating.under_18(text), text
    for text in ("under 18$?", "can u do it for under 18 bucks", "not 18 dollars", "no minors pls"):
        assert not pic_rating.under_18(text), text
    for text in ("im 15 cheaper?", "im 16", "17", "i'm 14", "I am 13", "15 yo", "16 years old", "im 17 here",
                 "I'm under 18. Send me more.", "im not 18 yet", "not 18 yet lol", "im a minor", "i’m underage",
                 "I am under eighteen", "im still under age", "I'm seventeen", "im sixteen lol", "i am fifteen",
                 "I’m only fourteen", "thirteen years old", "seventeen yo", "age seventeen", "aged sixteen",
                 "im just seventeen"):
        assert pic_rating.under_18(text), text
    for text in ("im seventeen minutes away", "seventeen bucks?", "i have seventeen pics", "seventeen", "im eighteen",
                 "im nineteen", "fifteen inches lol", "sixteen dollars"):
        assert not pic_rating.under_18(text), text
    for text in ("17 days", "16 of them", "17th", "16 times", "for 16 weeks",
                 "16 pics lol", "16 months ago", "17 videos", "took 16 secs"):
        assert not pic_rating.under_18(text), text
    for text in ("im 16", "16 yo", "17 y/o", "i'm only 17", "im under 18", "16 year old", "im 17 days from 18",
                 "i am 16 years", "aged 17 of course", "17 years old", "im just 16 times two lol", "16-year-old",
                 "i was 16 years", "he is 17 yrs", "turned 16 years"):
        assert pic_rating.under_18(text), text
    for age, minor in (("16", True), ("17 yo", True), ("31", False), ("", False), (None, False), ("18", False)):
        assert pic_rating.recorded_minor(Fan(account_id="x", fan_id=1, his_age=age)) is minor, age


def case_rated_lane_uses_the_same_detector():
    s = wcfi_settings.DEFAULTS
    c = _rated_turn(_disc_fan(), "gimme for 3$").c
    assert wcfi_bot.discount_ask_due(_disc_fan(), c, s)
    assert not wcfi_bot.discount_ask_due(_disc_fan(rate={"discount2_at": "b"}), c, s)
    assert not wcfi_bot.discount_ask_due(_disc_fan(rate={"discount_at": None}), c, s)
    bot = _rated_turn(_disc_fan(), "gimme for 3$ are you a bot")
    assert wcfi_bot.rated_ask(bot) and not wcfi_bot.discount_ask(bot)


async def _offered(aid: str, fid: int, text: str = "gimme for 3$"):
    fake, fakes = await _entered(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, text)
    await _tick(aid)
    return fake, fakes, n, llm


async def case_haggle_after_the_ppv_gets_the_offer_then_rating_and_first_discount():
    aid, fid = "acc_haggle1", 18_101
    fake, fakes, n, llm = await _offered(aid, fid)
    assert _texts(fake)[n:] == OFFER and len(fakes.llm) == llm, (fake.sent[n:], fakes.llm[llm:])
    assert fake.raw[n:] == [OFFER[0], f"<p>{OFFER[1].replace('60% off', '<strong>60% off</strong>')}</p>"], fake.raw[n:]
    st = await _st(aid, fid)
    assert st["rate_asked_at"] and st["ask_trigger"] == "haggle", st
    await _say(aid, fid, "here u go", pic=True)
    res = await _tick(aid)
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1] == RATING and disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    assert disc[2].get("price") == 6.0 and res["newly_skiplisted"] == 1, (disc, res)
    assert ASK not in _texts(fake) and _texts(fake).count(OFFER[0]) == 1, fake.sent


async def case_offer_counts_as_the_ask():
    aid, fid = "acc_haggle2", 18_102
    fake, fakes, n, _ = await _offered(aid, fid, "cheaper?")
    assert _texts(fake)[n:] == ["lol no 😂", OFFER[1]], fake.sent[n:]
    for words in ("lol", "what are u doing"):
        await _say(aid, fid, words)
        await _tick(aid, tuning={**NUDGE_OFF, "rate_nopic_asks": 0})
    assert ASK not in _texts(fake) and _texts(fake).count(OFFER[1]) == 1, fake.sent
    st = await _st(aid, fid)
    assert st["done_reason"] == "graduated" and not st.get("haggle_nudges"), st
    assert (await _listed(aid, fid)).reason == "info"


def _jev(p: float, calls: list):
    async def ask(st, account_id):
        calls.append(st)
        probs = dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0)
        return {wcfi_signals.PRICE: {**probs, "wants_lower": p, "other": round(1 - p, 4)}}
    return ask


async def _asked_then(aid: str, fid: int, p: float):
    fake, fakes = await _entered(aid, fid)
    for words in ("thanks babe", "what are u doing"):
        await _say(aid, fid, words)
        await _tick(aid)
    assert _texts(fake)[-1] == ASK, fake.sent
    await _say(aid, fid, "gimme for 3$")
    calls: list = []
    llm = len(fakes.llm)
    with patch.object(wcfi_signals, "_ask", _jev(p, calls)):
        await _tick(aid)
    assert OFFER[1] not in _texts(fake) and _texts(fake)[-1] == CHAT, fake.sent
    assert len(calls) == 1 and calls[0]["ppv"].endswith("price $15, not bought"), calls
    nudged = [kw for kw in fakes.llm[llm:] if wcfi_rate.HAGGLE_NUDGE.split("{")[0] in kw["messages"][0]["content"]]
    return fake, len(nudged)


async def case_haggle_after_the_ask_gets_no_second_offer():
    aid, fid = "acc_haggle3", 18_103
    fake, nudged = await _asked_then(aid, fid, .9)
    assert nudged == 1 and (await _st(aid, fid))["haggle_nudges"] == 1
    n = len(fake.sent)
    await _say(aid, fid, "lol ok")
    await _tick(aid)
    st = await _st(aid, fid)
    assert _texts(fake)[n:] == [NOPIC] and st["done_reason"] == "rated_nopic" and st["haggle_nudges"] == 1, (
        fake.sent[n:], st)


async def case_jev_no_on_a_haggle_text_after_the_ask_sends_no_nudge():
    aid, fid = "acc_haggle3j", 18_133
    _, nudged = await _asked_then(aid, fid, .1)
    st = await _st(aid, fid)
    assert nudged == 0 and "haggle_nudges" not in st and not st.get("ask_trigger"), st


async def case_bot_question_in_the_haggle_turn_skips_the_offer():
    aid, fid = "acc_haggle4", 18_104
    fake, _, n, _ = await _offered(aid, fid, "gimme for 3$ are you a bot")
    assert OFFER[1] not in _texts(fake)[n:] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]


async def case_rated_before_haggle_gets_no_offer():
    from test_wcfi_rate import _entered_rated_before
    aid, fid = "acc_haggle5", 18_105
    fake, _ = await _entered_rated_before(aid, fid)
    await _say(aid, fid, "gimme for 3$")
    await _tick(aid)
    assert OFFER[1] not in _texts(fake), fake.sent


async def case_capped_run_still_sends_the_offer():
    aid, fid = "acc_haggle6", 18_106
    fake, fakes = await _entered(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "gimme for 3$")
        await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert _texts(fake)[n:] == OFFER and len(fakes.llm) == llm, fake.sent[n:]


async def case_minor_words_in_the_haggle_turn_flag_before_the_offer():
    aid, fid = "acc_haggle7", 18_107
    fake, fakes, n, _ = await _offered(aid, fid, "im 16 gimme for 3$")
    assert fake.sent[n:] == [] and fakes.reads == [], fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("rate_asked_at"), st


async def case_minor_statement_in_the_content_turn_flags_before_the_offer():
    aid, fid = "acc_content10", 18_210
    fake, fakes, n, _ = await _offered(aid, fid, "I'm under 18. Send me more.")
    assert fake.sent[n:] == [] and fakes.reads == [], fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("rate_asked_at"), st


async def case_minor_in_the_pic_after_the_offer_flags_and_stores_nothing():
    aid, fid = "acc_haggle8", 18_108
    fake, fakes, n, _ = await _offered(aid, fid)
    assert _texts(fake)[n:] == OFFER, fake.sent[n:]
    m = len(fake.sent)
    mid = await _say(aid, fid, "im 17 here", pic=True)
    await _tick(aid)
    assert fake.sent[m:] == [] and fakes.jev == [], fake.sent[m:]
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.automation_paused_until and f.automation_paused_until > datetime.utcnow() + timedelta(days=20)
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and "rating" not in st and not st.get("discount_at"), st


async def case_offer_uses_the_rate_ask_op_key():
    aid, fid = "acc_haggle9", 18_109
    await _entered(aid, fid)
    real, anchors = wc.send_ops.automated_sync, []

    def spy(account, kind, target, anchor, send, **kw):
        anchors.append(anchor)
        return real(account, kind, target, anchor, send, **kw)
    wc.send_ops.automated_sync = spy
    try:
        await _say(aid, fid, "gimme for 3$")
        await _tick(aid)
    finally:
        wc.send_ops.automated_sync = real
    close_at = (await _st(aid, fid))["close_at"]
    assert anchors and set(anchors) == {f"wcfi_rate_ask:{fid}:{close_at}"}, anchors


async def case_price_in_the_haggle_is_not_an_age():
    aid, fid = "acc_haggle10", 18_110
    fake, _, n, _ = await _offered(aid, fid, "can u do it for $16?")
    assert _texts(fake)[n:] == ["lol no 😂", OFFER[1]], fake.sent[n:]
    assert (await _st(aid, fid)).get("done_reason") != pic_rating.FLAGGED_MINOR


async def case_young_age_with_the_haggle_flags():
    aid, fid = "acc_haggle11", 18_111
    fake, fakes, n, _ = await _offered(aid, fid, "im 15 cheaper?")
    assert fake.sent[n:] == [], fake.sent[n:]
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_earlier_age_in_the_chat_flags_before_the_offer():
    aid, fid = "acc_haggle12", 18_112
    fake, _ = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "btw im 17")
    await _tick(aid)
    await _say(aid, fid, "gimme for 3$")
    await _tick(aid)
    assert fake.sent[n:] == [], fake.sent[n:]
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_recorded_minor_age_flags_before_the_offer():
    aid, fid = "acc_haggle13", 18_113
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).his_age = "16"
    n = len(fake.sent)
    await _say(aid, fid, "gimme for 3$")
    await _tick(aid)
    assert fake.sent[n:] == [], fake.sent[n:]
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_quoted_price_caps_the_first_discount():
    aid, fid = "acc_haggle14", 18_114
    fake, _, n, _ = await _offered(aid, fid)
    st = await _st(aid, fid)
    assert st["quoted_cents"] == 600, st
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["quoted_cents"] = 500
        f.custom_fields = json.dumps(cf)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    disc = fake.sent[-1]
    assert disc[2].get("price") == 5.0 and disc[1] == "67% OFF 😈\nok u get it cause i like ur dick", disc


async def case_purchase_during_the_typing_delay_stops_the_offer():
    aid, fid = "acc_haggle15", 18_115
    fake, _ = await _entered(aid, fid)
    close_id = int((await _st(aid, fid))["close_msg_id"])
    real = wc._hold_turn

    async def bought_while_typing(t, delay, quiet, stop=None):
        async with get_session() as s:
            (await s.get(Message, (aid, fid, close_id))).is_paid = True
        return await real(t, delay, quiet, stop)
    wc._hold_turn = bought_while_typing
    try:
        n = len(fake.sent)
        await _say(aid, fid, "gimme for 3$")
        await _tick(aid)
    finally:
        wc._hold_turn = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]


async def case_no_screening_keys_no_offer():
    aid, fid = "acc_haggle16", 18_116
    fake, _ = await _entered(aid, fid)
    real = pic_rating.keys_ready

    async def no_keys(_aid):
        return False
    pic_rating.keys_ready = no_keys
    try:
        n = len(fake.sent)
        await _say(aid, fid, "gimme for 3$")
        await _tick(aid)
    finally:
        pic_rating.keys_ready = real
    assert OFFER[1] not in _texts(fake)[n:] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]


async def case_partial_offer_send_still_counts_as_the_ask():
    aid, fid = "acc_haggle17", 18_117
    fake, _ = await _entered(aid, fid)
    real, calls = fake.send_message, []

    def second_fails(chat_id, text, **kw):
        calls.append(text)
        if len(calls) == 2:
            raise RuntimeError("of down")
        return real(chat_id, text, **kw)
    fake.send_message = second_fails
    try:
        await _say(aid, fid, "gimme for 3$")
        await _tick(aid)
    finally:
        fake.send_message = real
    st = await _st(aid, fid)
    assert [_plain(c) for c in calls] == OFFER and calls[1].startswith("<p>") and st["rate_asked_at"] and st["ask_trigger"] == "haggle", (calls, st)


async def case_content_ask_after_the_ppv_gets_the_offer_then_rating_and_first_discount():
    aid, fid = "acc_content1", 18_201
    fake, fakes, n, llm = await _offered(aid, fid, "send me more")
    assert _texts(fake)[n:] == CONTENT_SENT and len(fakes.llm) == llm, (fake.sent[n:], fakes.llm[llm:])
    st = await _st(aid, fid)
    assert st["rate_asked_at"] and st["ask_trigger"] == "content" and st["quoted_cents"] == 600, st
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1] == RATING and disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    assert disc[2].get("price") == 6.0, disc
    assert ASK not in _texts(fake) and _texts(fake).count(CONTENT[0]) == 1, fake.sent


async def case_content_offer_counts_as_the_ask():
    aid, fid = "acc_content2", 18_202
    fake, _, n, _ = await _offered(aid, fid, "i want it")
    assert _texts(fake)[n:] == CONTENT_SENT, fake.sent[n:]
    for words in ("show me more", "what are u doing"):
        await _say(aid, fid, words)
        await _tick(aid)
    assert ASK not in _texts(fake) and _texts(fake).count(CONTENT[0]) == 1, fake.sent


async def case_haggle_and_content_in_one_turn_haggle_wins():
    aid, fid = "acc_content3", 18_203
    fake, _, n, _ = await _offered(aid, fid, "show me more but gimme for 3$")
    assert _texts(fake)[n:] == OFFER and (await _st(aid, fid))["ask_trigger"] == "haggle", fake.sent[n:]


async def case_content_after_the_ask_gets_no_offer():
    aid, fid = "acc_content4", 18_204
    fake, _ = await _entered(aid, fid)
    for words in ("thanks babe", "what are u doing"):
        await _say(aid, fid, words)
        await _tick(aid)
    assert _texts(fake)[-1] == ASK, fake.sent
    await _say(aid, fid, "send me more")
    await _tick(aid)
    assert CONTENT[0] not in _texts(fake), fake.sent
    assert not (await _st(aid, fid)).get("haggle_nudges")


async def case_content_bot_question_rated_minor_or_no_keys_get_no_offer():
    from test_wcfi_rate import _entered_rated_before
    aid, fid = "acc_content5", 18_205
    fake, _, n, _ = await _offered(aid, fid, "send me more are you a bot")
    assert CONTENT[0] not in _texts(fake)[n:] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]
    aid, fid = "acc_content6", 18_206
    fake, _ = await _entered_rated_before(aid, fid)
    await _say(aid, fid, "send me more")
    await _tick(aid)
    assert CONTENT[0] not in _texts(fake), fake.sent
    aid, fid = "acc_content7", 18_207
    fake, _ = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "btw im 17")
    await _tick(aid)
    await _say(aid, fid, "send me more")
    await _tick(aid)
    assert fake.sent[n:] == [] and (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR, fake.sent[n:]
    aid, fid = "acc_content8", 18_208
    fake, _ = await _entered(aid, fid)
    real = pic_rating.keys_ready

    async def no_keys(_aid):
        return False
    pic_rating.keys_ready = no_keys
    try:
        n = len(fake.sent)
        await _say(aid, fid, "send me more")
        await _tick(aid)
    finally:
        pic_rating.keys_ready = real
    assert CONTENT[0] not in _texts(fake)[n:] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]


async def case_capped_run_still_sends_the_content_offer():
    aid, fid = "acc_content9", 18_209
    fake, fakes = await _entered(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "send me more")
        await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert _texts(fake)[n:] == CONTENT_SENT and len(fakes.llm) == llm, fake.sent[n:]


def case_arm_table():
    ids = range(1, 401)
    for pct in (0, 30, 50, 100):
        assert [wcfi_rate.haggle_arm(i, pct) for i in ids] == [wcfi_rate.haggle_arm(i, pct) for i in ids], pct
    assert {wcfi_rate.haggle_arm(i, 0) for i in ids} == {"offer"}
    assert {wcfi_rate.haggle_arm(i, 100) for i in ids} == {"tease"}
    tease = {i for i in ids if wcfi_rate.haggle_arm(i, 50) == "tease"}
    bot = {i for i in ids if wcfi_bot.arm_for(i, 50) == wcfi_bot.BOT}
    assert 150 < len(tease) < 250 and tease != bot, (len(tease), len(tease & bot))
    assert all(wcfi_rate.haggle_arm(i, 30) == "offer" for i in ids if wcfi_rate.haggle_arm(i, 50) == "offer")


def case_tease_knob_validates_and_clamps():
    S = wcfi_settings.Settings
    assert wcfi_settings.DEFAULTS.haggle_tease_pct == 50
    for ok in (0, 100):
        assert wcfi_settings.validate({"haggle_tease_pct": ok}) == {}, ok
    for bad in (-1, 101, 50.5, "50", True):
        assert "haggle_tease_pct" in wcfi_settings.validate({"haggle_tease_pct": bad}), bad
    assert S.from_steps({"tuning": {"haggle_tease_pct": 150}}).haggle_tease_pct == 100
    assert S.from_steps({"tuning": {"haggle_tease_pct": -5}}).haggle_tease_pct == 0
    assert S.from_steps({"tuning": {"haggle_tease_pct": "x"}}).haggle_tease_pct == 50
    s = S.from_steps({"tuning": {"haggle_tease_pct": 20}})
    assert S.from_steps({"tuning": s.to_json()}) == s and s.to_json()["haggle_tease_pct"] == 20


def _teased(trigger="haggle", close=CLOSE, **rate):
    return _unrated({"haggle_teased_at": "t", "haggle_arm": "tease", "haggle_trigger": trigger, **rate}, close)


def case_tease_lane_rows():
    msgs = [("in", "gimme for 3$")]
    got = _offer(_unrated(), msgs, S100, keys=True)
    assert got == wcfi_rate.AskOffer(600, [TEASE_FALLBACK], "haggle", "tease", "tease"), got
    got = _offer(_unrated(), [("in", "gimme for 25$")], S100, keys=True)
    assert got.lines == ["lol no 😂 u have to earn a discount"] and got.step == "tease", got
    got = wcfi_rate.offer(_unrated(), [("in", "send me more")], S100, keys=True)
    assert (got.trigger, got.step, got.lines) == ("content", "tease", ["lol no 😂 u have to earn a discount"]), got
    assert _offer(_unrated(), [("in", "gimme for 3$ are you a bot")], S100, keys=True) is None
    assert _offer(_unrated({"discount_at": "a"}), msgs, S100, keys=True) is None
    for text in ("lol ok", "hey", "gimme for 3$", "how do i earn it"):
        for s in (S0, S100):
            got = wcfi_rate.offer(_teased(), [("in", text)], s, keys=True)
            assert got == wcfi_rate.AskOffer(600, EARNED, "haggle", "tease", "offer"), (text, got)
            assert not got.lines[0].startswith("3$ no") and "no 😂" not in got.lines[0], got
    assert wcfi_rate.offer(_teased("content"), [("in", "ok")], S100, keys=True).trigger == "content"
    assert wcfi_rate.offer(_teased(), [("in", "are you a bot")], S100, keys=True) is None
    assert wcfi_rate.offer(_teased(rate_asked_at="a"), [("in", "ok")], S100, keys=True) is None
    assert wcfi_rate.offer(_teased(), [("in", "ok")], S100, keys=False) is None
    got = wcfi_rate.offer(_teased(close={**CLOSE, "price_cents": 500}), [("in", "ok")], S100, keys=True)
    assert got.quoted_cents == 300 and got.lines[1].endswith("u get 40% off"), got
    assert _offer(_unrated(), msgs, S0, keys=True).arm == "offer"


async def case_tease_arm_teases_then_offers_then_rates_with_first_discount():
    aid, fid = "acc_tease1", 18_301
    fake, fakes = await _entered(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, "gimme for 3$")
    await _tease_tick(aid)
    assert _texts(fake)[n:] == [CHAT] and len(fakes.llm) == llm + 1, fake.sent[n:]
    assert wcfi_rate.HAGGLE_TEASE in fakes.llm[-1]["messages"][0]["content"]
    st = await _st(aid, fid)
    assert st["haggle_teased_at"] and st["haggle_arm"] == "tease" and not st.get("rate_asked_at"), st
    n = len(fake.sent)
    await _say(aid, fid, "lol ok")
    await _tease_tick(aid)
    assert _texts(fake)[n:] == EARNED, fake.sent[n:]
    st = await _st(aid, fid)
    assert st["rate_asked_at"] and st["ask_trigger"] == "haggle" and st["quoted_cents"] == 600, st
    await _say(aid, fid, "here u go", pic=True)
    await _tease_tick(aid)
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1] == RATING and disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    st = await _st(aid, fid)
    assert st["discount_at"] and st["haggle_arm"] == "tease", st
    assert not any(x.startswith("3$ no") for x in _texts(fake)), fake.sent


async def case_failed_tease_send_leaves_no_tease_mark():
    aid, fid = "acc_tease1f", 18_311
    fake, _ = await _entered(aid, fid)
    real = type(fake).send_message

    def down(self, chat_id, text, **kw):
        raise RuntimeError("down")
    type(fake).send_message = down
    try:
        n = len(fake.sent)
        await _say(aid, fid, "gimme for 3$")
        await _tease_tick(aid)
    finally:
        type(fake).send_message = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_teased_at"), fake.sent[n:]


async def case_offer_arm_records_its_arm():
    aid, fid = "acc_tease2", 18_302
    fake, _, n, _ = await _offered(aid, fid)
    assert _texts(fake)[n:] == OFFER, fake.sent[n:]
    st = await _st(aid, fid)
    assert st["haggle_arm"] == "offer" and not st.get("haggle_teased_at"), st


async def case_capped_tease_sends_the_fixed_line_then_the_offer():
    aid, fid = "acc_tease3", 18_303
    fake, fakes = await _entered(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "gimme for 3$")
        await _tease_tick(aid, only_fan_ids=[fid])
        assert _texts(fake)[n:] == [TEASE_FALLBACK] and len(fakes.llm) == llm, fake.sent[n:]
        st = await _st(aid, fid)
        assert st["haggle_teased_at"] and not st.get("rate_asked_at"), st
        n = len(fake.sent)
        await _say(aid, fid, "come on")
        await _tease_tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert _texts(fake)[n:] == EARNED and len(fakes.llm) == llm, fake.sent[n:]


async def case_failed_writer_falls_back_to_the_fixed_tease_line():
    aid, fid = "acc_tease4", 18_304
    fake, _ = await _entered(aid, fid)
    real = llm_client.chat

    async def boom(**_kw):
        raise RuntimeError("down")
    llm_client.chat = boom
    try:
        n = len(fake.sent)
        await _say(aid, fid, "gimme for 3$")
        await _tease_tick(aid)
    finally:
        llm_client.chat = real
    assert _texts(fake)[n:] == [TEASE_FALLBACK], fake.sent[n:]
    assert (await _st(aid, fid))["haggle_teased_at"]


async def case_cap_hit_in_the_tease_writer_falls_back_to_the_fixed_line():
    aid, fid = "acc_tease9", 18_309
    fake, _ = await _entered(aid, fid)
    real = wc.freed_chat

    async def capped(**kw):
        if kw.get("response_format"):
            return await real(**kw)
        raise llm_client.LLMCapExceeded(aid, 100, 101)
    wc.freed_chat = capped
    try:
        n = len(fake.sent)
        await _say(aid, fid, "gimme for 3$")
        res = await _tease_tick(aid)
    finally:
        wc.freed_chat = real
    assert _texts(fake)[n:] == [TEASE_FALLBACK], fake.sent[n:]
    assert res["cap_hit"] is True, res
    assert (await _st(aid, fid))["haggle_teased_at"]


async def case_pic_on_the_tease_turn_is_rated():
    aid, fid = "acc_tease5", 18_305
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "gimme for 3$ here u go", pic=True)
    await _tease_tick(aid)
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1] == RATING and disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    assert not (await _st(aid, fid)).get("haggle_teased_at")


async def case_minor_on_the_tease_turn_flags_and_writes_nothing():
    aid, fid = "acc_tease6", 18_306
    fake, fakes = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "im 16 gimme for 3$")
    await _tease_tick(aid)
    assert fake.sent[n:] == [] and fakes.reads == [], fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("haggle_teased_at"), st


async def case_written_out_minor_age_on_the_tease_turn_flags_before_any_write():
    aid, fid = "acc_tease7", 18_307
    fake, fakes = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "I'm seventeen gimme for 3$")
    await _tease_tick(aid)
    assert fake.sent[n:] == [] and fakes.reads == [], fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("haggle_teased_at"), st


async def case_extracted_minor_age_on_the_tease_turn_flags_before_the_tease():
    aid, fid = "acc_tease8", 18_308
    fake, fakes = await _entered(aid, fid)
    real_jev, real_extract = wc._ask_jev, wc._extract_facts

    async def no_jev(*_a, **_k):
        return None

    async def extract(*_a, **_k):
        return {"his_age": "17"}
    wc._ask_jev, wc._extract_facts = no_jev, extract
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "born in 09 lol gimme for 3$")
        await _tease_tick(aid)
    finally:
        wc._ask_jev, wc._extract_facts = real_jev, real_extract
    assert fake.sent[n:] == [] and len(fakes.llm) == llm, fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("haggle_teased_at"), st


def case_docs_name_the_offer():
    doc = (Path(__file__).resolve().parents[2] / "docs/prompts/README.md").read_text()
    row = next(line for line in doc.splitlines() if line.startswith("| NEW-183 "))
    assert "HAGGLE_OFFER_LINES" in row and "asks_discount" in row, row
    assert "CONTENT_OFFER_LINES" in row and "ask_trigger" in row and "asks_content" in row, row
    assert "HAGGLE_TEASE" in row and "HAGGLE_EARNED_LINES" in row and "haggle_tease_pct" in row, row
    assert "u have to earn a discount" in row and "haggle_arm" in row, row
    assert wcfi_settings.HAGGLE_EARNED_LINES == tuple(line.replace("60", "{pct}") for line in EARNED)
    assert wcfi_settings.CONTENT_OFFER_LINES == tuple(line.replace("60", "{pct}") for line in CONTENT)


if __name__ == "__main__":
    _harness.run()
