#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import html  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from dataclasses import replace  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import update  # noqa: E402

import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
import send_ops  # noqa: E402
import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import pic_rating, wcfi_bot, wcfi_decide, wcfi_early, wcfi_offers, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from automations.wcfi_settings import DEFAULTS, Settings  # noqa: E402
from automations import wcfi_settings as ws  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Blacklist, Fan, Message, SkipList  # noqa: E402
from _gc_fixtures import FakeOF, _enable_welcome, _seed_account, _seed_fan  # noqa: E402
from _wcfi_price_jev import price_jev  # noqa: E402

KIND = "welcome_chatter_for_info"
CLOSING = {"closing_ppv_text": "a little goodbye gift 😘", "closing_ppv_media_ids": [501, 502],
           "closing_ppv_price_cents": 1500, "tuning": {"emojis_on": True, "old_fan_warmup": 0}}
TEASE_REPLY = "mm patience babe 😏"
CHAT = "hehe what are you up to tonight"
ASK = "jerking off to you send me a pic"


class Fakes:
    def __init__(self):
        self.writer: list[dict] = []

    def install(self) -> "Fakes":
        async def keys(_aid):
            return True

        async def chat(**kw):
            system = kw["messages"][0]["content"]
            if "You're texting a fan" in system:
                self.writer.append(kw)
                return SimpleNamespace(content=TEASE_REPLY if wcfi_early.TEASE in system else CHAT, call_id=1)
            return SimpleNamespace(content="{}", call_id=1)
        async def no_typesafe(_aid):
            return ""
        pic_rating.keys_ready = keys
        llm_client.chat = chat
        tenant_keys.typesafe_key_for = no_typesafe
        wcfi_signals._ask = price_jev
        return self


class NowOF(FakeOF):
    """Records sends as plain text in `sent`; `raw` keeps the OF html."""

    def send_message(self, chat_id, text, **kw) -> dict:
        self.raw = [*getattr(self, "raw", []), text]
        return {**super().send_message(chat_id, html.unescape(_strip_html(text)), **kw),
                "createdAt": datetime.utcnow().isoformat() + "+00:00"}


def _use_fake() -> NowOF:
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    fake = NowOF()
    ax._make_client = lambda account_id: fake
    return fake


_SEQ = {"n": 0}


async def _say(aid: str, fid: int, body: str) -> None:
    _SEQ["n"] += 1
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 5000 + _SEQ["n"], direction="in",
                      body=body, created_at=datetime.utcnow()))


async def _chat_until(aid: str, fid: int, n_in: int, last: str) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    t0 = datetime.utcnow() - timedelta(hours=1)
    async with get_session() as s:
        k = 0
        for i in range(n_in):
            body = last if i == n_in - 1 else f"msg number {i}"
            for d, b in (("in", body),) if i == n_in - 1 else (("in", body), ("out", f"oh nice {i}")):
                s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + k, direction=d, body=b,
                              created_at=t0 + timedelta(minutes=k)))
                k += 1


async def _tick(aid: str, tuning: dict | None = None, **extra) -> dict:
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid,
                                          Fan.automation_paused_until < datetime.utcnow() + timedelta(days=1))
                        .values(automation_paused_until=None))
    res = await run_once(aid, KIND, payload={**CLOSING, "tuning": {**CLOSING["tuning"], **(tuning or {})}, **extra})
    assert res["status"] == "ok", res
    return res


async def _fan(aid: str, fid: int) -> Fan:
    async with get_session() as s:
        return await s.get(Fan, (aid, fid))


def _ppvs(fake) -> list[tuple]:
    return [(t, kw.get("media_files"), kw.get("price")) for _, t, kw in fake.sent if kw.get("media_files")]


def _texts(fake) -> list[str]:
    return [t for _, t, kw in fake.sent if not kw.get("media_files")]


def case_due_table():
    s0 = replace(DEFAULTS, early_tease_turns=0)
    off = replace(DEFAULTS, early_close=False)
    asked = {"asked_n": 8, "teased_at": "x", "teased_n": 1}
    rows = [
        ((7, 10, DEFAULTS, {}, True), {}, None),
        ((8, 10, DEFAULTS, {}, True), {}, "tease"),
        ((9, 10, DEFAULTS, {}, True), {}, "tease"),
        ((8, 10, DEFAULTS, {}, False), {}, None),
        ((9, 10, DEFAULTS, asked, False), {}, "close"),
        ((9, 10, DEFAULTS, {"asked_n": 8, "teased_n": 0}, False), {}, "tease"),
        ((8, 10, s0, {}, True), {}, "close"),
        ((8, 10, off, {}, True), {}, None),
        ((9, 10, off, asked, False), {}, None),
        ((8, 10, DEFAULTS, {}, True), {"closing": False}, None),
        ((10, 10, DEFAULTS, {}, True), {}, None),
        ((12, 10, DEFAULTS, {}, True), {}, None),
        ((1, 2, replace(DEFAULTS, early_close_lead=5), {}, True), {}, "tease"),
        ((5, 20, replace(DEFAULTS, early_close_lead=5), {}, True), {}, None),
        ((15, 20, replace(DEFAULTS, early_close_lead=5), {}, True), {}, "tease"),
        ((10, 10, replace(DEFAULTS, early_tease_turns=2), {"asked_n": 9, "teased_n": 1}, False), {}, "close"),
        ((10, 10, replace(DEFAULTS, early_tease_turns=3), {"asked_n": 8, "teased_n": 2}, False), {}, "close"),
        ((9, 10, replace(DEFAULTS, early_tease_turns=3), {"asked_n": 8, "teased_n": 1}, False), {}, "tease"),
    ]
    for args, kw, want in rows:
        got = wcfi_early.due(*args, **({"closing": True} | kw))
        assert got == want, (args, kw, got, want)


def case_settings_knobs():
    assert (DEFAULTS.early_close, DEFAULTS.early_close_lead, DEFAULTS.early_tease_turns) == (True, 2, 1)
    s = Settings.from_steps({"tuning": {"early_close": False, "early_close_lead": 3, "early_tease_turns": 0}})
    assert (s.early_close, s.early_close_lead, s.early_tease_turns) == (False, 3, 0)
    assert Settings.from_steps({"tuning": s.to_json()}) == s
    c = Settings.from_steps({"tuning": {"early_close_lead": 40, "early_tease_turns": 9}})
    assert (c.early_close_lead, c.early_tease_turns) == (9, 3), c
    assert ws.validate({"early_close": "yes", "early_close_lead": 0, "early_tease_turns": 4}) == {
        "early_close": "must be true or false", "early_close_lead": "must be 1 to 9",
        "early_tease_turns": "must be 0 to 3"}


def case_decide_carries_reason():
    snap = wcfi_decide.FanSnapshot(
        listed=False, graduation_listed=False, mid_funnel=False, forced=False, his_turn=True, handoff=False,
        has_fan_row=True, paused=False, muted_creator=False, promo_spam=False, content_payer=False,
        gather_done=False, fan_msg_n=8, max_fan_messages=10, closing_due=True)
    assert wcfi_decide.decide(replace(snap, early="close", early_n=8)) == wcfi_decide.ClosePpv("early_ask", 8)
    assert wcfi_decide.decide(replace(snap, early="tease")) == wcfi_decide.Ask(tease=True)
    assert wcfi_decide.decide(replace(snap, fan_msg_n=12)) == wcfi_decide.ClosePpv("too_long", 10)
    assert wcfi_decide.decide(replace(snap, fan_msg_n=10, early="close", early_n=9)) == \
        wcfi_decide.ClosePpv("early_ask", 9), "a tease sequence that hits the cutoff keeps its label"
    assert wcfi_decide.decide(replace(snap, early="close", paused=True)) == wcfi_decide.Skip("paused")
    assert wcfi_decide.decide(replace(snap, early="tease", forced=True)) == wcfi_decide.Ask()


def case_writer_tease_instruction_replaces_need_and_nudes_rule():
    f = Fan(account_id="x", fan_id=1)
    c = wc._Candidate(1)
    c.messages = [("out", "hi"), ("in", ASK)]
    msgs, presented = wc._build_messages("persona", f, c, set(), turn_instruction=wcfi_early.TEASE)
    system = msgs[0]["content"]
    assert wcfi_early.TEASE in system and presented == [], presented
    assert "pushes nudes/pics early" not in system and "don't offer pics or videos yet" not in system
    plain = wc._build_messages("persona", f, c, set())[0][0]["content"]
    assert wcfi_early.TEASE not in plain and "pushes nudes/pics early" in plain
    low = wcfi_early.TEASE.lower()
    assert "$" not in low and "free" not in low.replace("never say anything is free", "")


async def case_ask_at_8_teases_then_closes_at_9():
    aid, fid = "early1", 9101
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    fakes = Fakes().install()
    res = await _tick(aid)
    assert res["closing_ppvs_sent"] == 0 and res["replies_sent"] == 1, res
    assert _texts(fake) == [TEASE_REPLY] and not _ppvs(fake), fake.sent
    assert len(fakes.writer) == 1 and wcfi_early.TEASE in fakes.writer[0]["messages"][0]["content"]
    st = fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY)
    assert st["asked_n"] == 8 and st["teased_n"] == 1 and st["teased_at"], st
    await _say(aid, fid, "I really want it")
    res = await _tick(aid)
    assert res["closing_ppvs_sent"] == 1 and res["newly_skiplisted"] == 0, res
    assert _ppvs(fake) == [(CLOSING["closing_ppv_text"], [501, 502], 15.0)], fake.sent
    f = await _fan(aid, fid)
    assert fan_state(f, pic_rating.STATE_KEY)["close_reason"] == "early_ask"
    rec = fan_state(f, wcfi_offers.STATE_KEY)
    assert (rec["close_reason"], rec["close_msg_n"]) == ("early_ask", 8), rec
    await _say(aid, fid, "hello??")
    await _tick(aid)
    await _tick(aid, only_fan_ids=[fid])
    assert len(_ppvs(fake)) == 1, fake.sent


async def case_double_text_after_tease_sends_one_ppv():
    aid, fid = "early2", 9102
    await _chat_until(aid, fid, 9, ASK)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [TEASE_REPLY], fake.sent
    await _say(aid, fid, "pls")
    await _say(aid, fid, "pls pls")
    await _tick(aid)
    await _tick(aid, only_fan_ids=[fid], landed_message_ids=[])
    await _say(aid, fid, "u there")
    await _tick(aid)
    assert len(_ppvs(fake)) == 1, fake.sent


async def case_tease_turns_zero_closes_on_the_ask():
    aid, fid = "early3", 9103
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    fakes = Fakes().install()
    res = await _tick(aid, {"early_tease_turns": 0})
    assert res["closing_ppvs_sent"] == 1 and not fakes.writer, (res, fake.sent)
    rec = fan_state(await _fan(aid, fid), wcfi_offers.STATE_KEY)
    assert (rec["close_reason"], rec["close_msg_n"]) == ("early_ask", 8), rec
    assert rec["sell_arm"] == "sell" and len(_texts(fake)) == rec["sell_n"] == rec["sell_sent"], (rec, fake.sent)


async def case_switch_off_or_early_message_chats_normally():
    for aid, fid, n, tuning in (("early4", 9104, 8, {"early_close": False}), ("early5", 9105, 7, None)):
        await _chat_until(aid, fid, n, ASK)
        fake = _use_fake()
        fakes = Fakes().install()
        res = await _tick(aid, tuning)
        assert res["closing_ppvs_sent"] == 0 and _texts(fake) == [CHAT], (aid, res, fake.sent)
        assert wcfi_early.TEASE not in fakes.writer[0]["messages"][0]["content"]
        assert not fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY), aid


async def case_early_and_cutoff_send_the_same_ppv():
    fakes = Fakes()
    sent = {}
    for aid, fid, n, last in (("early6", 9106, 8, ASK), ("early7", 9107, 10, "msg ten")):
        await _chat_until(aid, fid, n, last)
        fake = _use_fake()
        fakes.install()
        if n == 8:
            await _tick(aid)
            await _say(aid, fid, "ok")
        res = await _tick(aid)
        assert res["closing_ppvs_sent"] == 1 and res["newly_skiplisted"] == 0, res
        f = await _fan(aid, fid)
        sent[aid] = (_ppvs(fake), fan_state(f, pic_rating.STATE_KEY)["close_reason"],
                     fan_state(f, wcfi_offers.STATE_KEY)["close_msg_n"])
    assert sent["early6"][0] == sent["early7"][0], sent
    assert (sent["early6"][1:], sent["early7"][1:]) == (("early_ask", 8), ("too_long", 10)), sent


async def case_old_fan_gets_two_replies_then_the_ppv_unless_he_asks():
    warm = {"old_fan_warmup": 2}
    for aid, fid, first in (("earlyw1", 9190, "msg twelve"), ("earlyw2", 9192, ASK)):
        await _chat_until(aid, fid, 12, first)
        fake = _use_fake()
        Fakes().install()
        if first == ASK:
            res = await _tick(aid, warm)
            assert res["closing_ppvs_sent"] == 1 and len(_ppvs(fake)) == 1, res
            continue
        for n in (1, 2):
            res = await _tick(aid, warm)
            assert res["closing_ppvs_sent"] == 0 and res["replies_sent"] == 1, (n, res)
            assert (await _fan(aid, fid)).turn_counter == n
            await _say(aid, fid, f"lol ok {n}")
        res = await _tick(aid, warm)
        assert res["closing_ppvs_sent"] == 1 and len(_ppvs(fake)) == 1, res


async def case_failed_send_attempts_do_not_exhaust_old_fan_warmup():
    aid, fid = "earlyw_fail", 9194
    await _chat_until(aid, fid, 12, "msg twelve")
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).turn_counter = 2
    fake = _use_fake()
    Fakes().install()
    res = await _tick(aid, {"old_fan_warmup": 2})
    assert res["closing_ppvs_sent"] == 0 and res["replies_sent"] == 1, res
    await _say(aid, fid, "still here")
    res = await _tick(aid, {"old_fan_warmup": 2})
    assert res["closing_ppvs_sent"] == 0 and res["replies_sent"] == 1, res
    await _say(aid, fid, "nice")
    res = await _tick(aid, {"old_fan_warmup": 2})
    assert res["closing_ppvs_sent"] == 1 and len(_ppvs(fake)) == 1, res


async def case_early_close_rate_off_skiplists_like_cutoff():
    aid, fid = "early8", 9108
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid, {"rate_pic": False})
    await _say(aid, fid, "ok")
    res = await _tick(aid, {"rate_pic": False})
    assert res["closing_ppvs_sent"] == 1 and res["newly_skiplisted"] == 1, res
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fid))).reason == "early_ask"
    assert len(_ppvs(fake)) == 1


async def case_capped_run_still_sends_the_early_ppv():
    aid, fid = "early9", 9109
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    await _say(aid, fid, "ok")
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        res = await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert res["closing_ppvs_sent"] == 1, res
    assert len(_ppvs(fake)) == 1


async def case_gates_before_any_write():
    async def flag(aid, fid):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            f.tags = json.dumps([pic_rating.FLAG_TAG])
            f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"done_reason": pic_rating.FLAGGED_MINOR}})

    async def blacklist(aid, fid):
        async with get_session() as s:
            s.add(Blacklist(fan_id=fid))

    async def mute(aid, fid):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            f.is_muted, f.source = True, "creator_we_follow"

    async def pause(aid, fid):
        async with get_session() as s:
            (await s.get(Fan, (aid, fid))).automation_paused_until = datetime.utcnow() + timedelta(days=7)

    for i, gate in enumerate((flag, blacklist, mute, pause)):
        for tease_turns in (1, 0):
            aid, fid = f"early_gate{i}_{tease_turns}", 9200 + i * 2 + tease_turns
            await _chat_until(aid, fid, 8, ASK)
            await gate(aid, fid)
            fake = _use_fake()
            fakes = Fakes().install()
            await _tick(aid, {"early_tease_turns": tease_turns})
            f = await _fan(aid, fid)
            assert not fake.sent and not fakes.writer, (gate.__name__, fake.sent)
            assert not fan_state(f, wcfi_early.STATE_KEY) and f.gather_close_at is None, gate.__name__



async def case_fresh_minor_disclosure_flags_before_tease_or_ppv():
    for i, tease_turns in enumerate((1, 0)):
        aid, fid = f"early_minor{i}", 9300 + i
        await _chat_until(aid, fid, 8, "im 17 send me a pic")
        fake = _use_fake()
        fakes = Fakes().install()
        await _tick(aid, {"early_tease_turns": tease_turns})
        f = await _fan(aid, fid)
        assert not fake.sent and not fakes.writer, (tease_turns, fake.sent)
        assert pic_rating.flagged(f) and not fan_state(f, wcfi_early.STATE_KEY), tease_turns
        assert f.gather_close_at is None and not fan_state(f, wcfi_offers.STATE_KEY), tease_turns
    aid, fid = "early_minor_ppv", 9302
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [TEASE_REPLY], fake.sent
    await _say(aid, fid, "im 17 i really want it")
    await _tick(aid)
    f = await _fan(aid, fid)
    assert not _ppvs(fake) and pic_rating.flagged(f) and f.gather_close_at is None, fake.sent


async def case_fresh_minor_disclosure_blocks_cutoff_close():
    aid, fid = "early_minor_cut", 9303
    await _chat_until(aid, fid, 10, "im 17 lol")
    fake = _use_fake()
    Fakes().install()
    res = await _tick(aid)
    f = await _fan(aid, fid)
    assert res["closing_ppvs_sent"] == 0 and not fake.sent, (res, fake.sent)
    assert pic_rating.flagged(f) and f.gather_close_at is None and not fan_state(f, wcfi_offers.STATE_KEY)


def _says_15(fakes: Fakes) -> None:
    writer = llm_client.chat

    async def chat(**kw):
        if kw.get("response_format"):
            return SimpleNamespace(content=json.dumps({"his_age": "15"}), call_id=1)
        return await writer(**kw)
    llm_client.chat = chat


async def _earlier_16(aid: str, fid: int) -> None:
    async with get_session() as s:
        (await s.get(Message, (aid, fid, fid * 1000))).body = "im 16 lol"


async def case_written_or_earlier_minor_age_flags_before_tease():
    for i, (last, setup) in enumerate((("im 15 send me a pic", None), (ASK, _earlier_16))):
        aid, fid = f"early_minor_any{i}", 9310 + i
        await _chat_until(aid, fid, 8, last)
        if setup:
            await setup(aid, fid)
        fake = _use_fake()
        fakes = Fakes().install()
        _says_15(fakes)
        await _tick(aid)
        f = await _fan(aid, fid)
        assert not fake.sent and not fakes.writer, (last, fake.sent)
        assert pic_rating.flagged(f) and not fan_state(f, wcfi_early.STATE_KEY), last


async def case_written_or_earlier_minor_age_flags_before_early_ppv():
    for i, earlier in enumerate((False, True)):
        aid, fid = f"early_minor_any_ppv{i}", 9320 + i
        await _chat_until(aid, fid, 8, ASK)
        fake = _use_fake()
        fakes = Fakes().install()
        await _tick(aid)
        assert _texts(fake) == [TEASE_REPLY], fake.sent
        if earlier:
            await _earlier_16(aid, fid)
            await _say(aid, fid, "i really want it")
        else:
            await _say(aid, fid, "im 15 i really want it")
            _says_15(fakes)
        await _tick(aid)
        f = await _fan(aid, fid)
        assert not _ppvs(fake) and pic_rating.flagged(f) and f.gather_close_at is None, (earlier, fake.sent)
        assert not fan_state(f, wcfi_offers.STATE_KEY), earlier


def case_open_bot_lane_blocks_early_close():
    c = wc._Candidate(1)
    c.messages, c.fan_msg_n, c.last_dir = [("out", "hi"), ("in", ASK)], 8, "in"
    c.signal = wcfi_signals.Signal(False, {}, None, content=True)
    kw = dict(now=datetime.utcnow(), handoff=False, listed=False, mid_funnel=False, forced=False,
              promo_spam=False, content_payer=False, max_fan_messages=10, closing_set=True, bot_allowed=True,
              rate_keys=True)
    plain = wc._snapshot_of(c, Fan(account_id="x", fan_id=1), **kw)
    assert (plain.early, plain.early_n) == ("tease", 8), plain
    bot = Fan(account_id="x", fan_id=1, custom_fields=json.dumps(
        {wcfi_bot.STATE_KEY: {"sent_at": datetime.utcnow().isoformat(), "arm": wcfi_bot.BOT}}))
    assert wcfi_bot.lane_open(bot)
    snap = wc._snapshot_of(c, bot, **kw)
    assert snap.early is None and wcfi_decide.decide(snap) == wcfi_decide.Ask(), snap
    s0 = replace(DEFAULTS, early_tease_turns=0)
    assert wc._snapshot_of(c, bot, **kw, settings=s0).early is None
    assert wc._snapshot_of(c, Fan(account_id="x", fan_id=1), **kw, settings=s0).early == "close"


async def case_gather_completed_on_the_ask_turn_closes_as_info():
    aid, fid = "early_info", 9310
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    real = wc._turn_fill_facts

    async def completes(t, **_kw):
        t.f.turn_counter = 999
        return None
    wc._turn_fill_facts = completes
    try:
        res = await _tick(aid, {"early_tease_turns": 0})
    finally:
        wc._turn_fill_facts = real
    assert res["closing_ppvs_sent"] == 1 and len(_ppvs(fake)) == 1, res
    rec = fan_state(await _fan(aid, fid), wcfi_offers.STATE_KEY)
    assert (rec["close_reason"], rec["close_msg_n"]) == ("info", 8), rec


async def case_tease_sequence_at_cutoff_closes_as_early_ask():
    for aid, fid, ask_at, turns, teases in (("early_cut9", 9320, 9, 2, 1), ("early_cut8", 9321, 8, 3, 2)):
        await _chat_until(aid, fid, ask_at, ASK)
        fake = _use_fake()
        Fakes().install()
        for _ in range(teases):
            await _tick(aid, {"early_tease_turns": turns})
            await _say(aid, fid, "come on")
        want = [TEASE_REPLY, TEASE_REPLY.removesuffix(" 😏")][:teases]
        assert _texts(fake) == want and not _ppvs(fake), (aid, fake.sent)
        res = await _tick(aid, {"early_tease_turns": turns})
        assert res["closing_ppvs_sent"] == 1, (aid, res)
        rec = fan_state(await _fan(aid, fid), wcfi_offers.STATE_KEY)
        assert (rec["close_reason"], rec["close_msg_n"]) == ("early_ask", ask_at), (aid, rec)


async def case_ask_then_more_texts_records_the_turn_number():
    aid, fid = "early_n", 9330
    await _chat_until(aid, fid, 8, ASK)
    await _say(aid, fid, "u there")
    fake = _use_fake()
    Fakes().install()
    await _tick(aid)
    assert _texts(fake) == [TEASE_REPLY], fake.sent
    assert fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY)["asked_n"] == 9
    await _say(aid, fid, "ok")
    await _tick(aid)
    rec = fan_state(await _fan(aid, fid), wcfi_offers.STATE_KEY)
    assert (rec["close_reason"], rec["close_msg_n"]) == ("early_ask", 9), rec


async def case_tease_stamp_waits_for_the_first_bubble():
    aid, fid = "early_stamp", 9340
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    real = wc._turn_send_bubbles

    async def lost(t, parts, landed, **kw):
        raise wc._TurnLost("operator_replied")
    wc._turn_send_bubbles = lost
    try:
        await _tick(aid)
    finally:
        wc._turn_send_bubbles = real
    assert not fake.sent and not fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY), fake.sent
    await _tick(aid)
    assert _texts(fake) == [TEASE_REPLY] and not _ppvs(fake), fake.sent
    assert fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY)["teased_n"] == 1


async def case_tease_turn_is_written_never_gif_only():
    aid, fid = "early_gif", 9350
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    real = wc._turn_gif_mode
    wc._turn_gif_mode = lambda t, opener: ("force_solo", "test")
    try:
        await _tick(aid)
    finally:
        wc._turn_gif_mode = real
    assert TEASE_REPLY in _texts(fake), fake.sent
    assert fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY)["teased_n"] == 1
    aid, fid = "early_gif_empty", 9351
    await _chat_until(aid, fid, 8, ASK)
    fake = _use_fake()
    Fakes().install()
    real_shape = wc._turn_shape

    async def empty(*_a, **_k):
        return []
    wc._turn_shape = empty
    try:
        await _tick(aid)
    finally:
        wc._turn_shape = real_shape
    assert not fake.sent and not fan_state(await _fan(aid, fid), wcfi_early.STATE_KEY), fake.sent


_harness.run()
