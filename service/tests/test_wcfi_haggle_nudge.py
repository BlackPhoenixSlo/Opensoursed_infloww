#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from dataclasses import replace  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import llm_client  # noqa: E402
from automations import pic_rating, wcfi_rate, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message, ScheduledJob  # noqa: E402
from sqlalchemy import select  # noqa: E402
from test_wcfi_rate import CHAT, NOPIC, RATING, _entered, _listed, _say, _st  # noqa: E402
from test_wcfi_bot import CLOSE  # noqa: E402
from _wcfi_price_jev import heard  # noqa: E402
from test_wcfi_haggle import CONTENT, CONTENT_SENT, NUDGE_OFF, OFFER, S0, _offered, _texts, _tick, _unrated  # noqa: E402


async def _requeue_tick(aid: str, **extra):
    async with get_session() as s:
        job = (await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE,
            ScheduledJob.status == "pending"))).scalars().one()
    return await _tick(aid, **{k: v for k, v in json.loads(job.payload_json).items() if k in wc._Carry.KEYS}, **extra)


def case_nudge_knobs_validate_and_clamp():
    S = wcfi_settings.Settings
    assert wcfi_settings.DEFAULTS.haggle_nudge_on is True and wcfi_settings.DEFAULTS.haggle_max_nudges == 2
    for ok in ({"haggle_max_nudges": 1}, {"haggle_max_nudges": 5}, {"haggle_nudge_on": False}):
        assert wcfi_settings.validate(ok) == {}, ok
    for bad in (0, 6, 2.5, "2", True):
        assert "haggle_max_nudges" in wcfi_settings.validate({"haggle_max_nudges": bad}), bad
    assert "haggle_nudge_on" in wcfi_settings.validate({"haggle_nudge_on": "yes"})
    assert S.from_steps({"tuning": {"haggle_max_nudges": 9}}).haggle_max_nudges == 5
    assert S.from_steps({"tuning": {"haggle_max_nudges": 0}}).haggle_max_nudges == 1
    s = S.from_steps({"tuning": {"haggle_max_nudges": 3, "haggle_nudge_on": False}})
    assert S.from_steps({"tuning": s.to_json()}) == s and not s.to_json()["haggle_nudge_on"]


def case_nudge_pct_rows():
    s, asked = S0, {"rate_asked_at": "a"}
    no, haggle, content, bot = [("in", "lol no")], [("in", "gimme for 3$")], [("in", "send me more")], [("in", "lol no are you a bot")]
    rows = [
        ("haggle offer, no pic", _unrated({**asked, "ask_trigger": "haggle"}), no, s, True, False, 60),
        ("content offer, no pic", _unrated({**asked, "ask_trigger": "content"}), no, s, True, False, 60),
        ("plain ask, haggle now (U7)", _unrated(asked), haggle, s, True, True, 60),
        ("plain ask, Jev says no on a haggle text", _unrated(asked), haggle, s, True, False, None),
        ("quoted price", _unrated({**asked, "ask_trigger": "haggle", "quoted_cents": 300}), no, s, True, False, 80),
        ("plain ask, content now (U8)", _unrated(asked), content, s, True, False, None),
        ("plain ask, chat", _unrated(asked), no, s, True, False, None),
        ("not asked yet", _unrated({"ask_trigger": "haggle"}), no, s, True, True, None),
        ("nudges off", _unrated(asked), haggle, replace(s, haggle_nudge_on=False), True, True, None),
        ("no screening keys", _unrated(asked), haggle, s, False, True, None),
        ("discount out", _unrated({**asked, "discount_at": "d"}), haggle, s, True, True, None),
        ("bot question", _unrated({**asked, "ask_trigger": "haggle"}), bot, s, True, True, None),
        ("no real discount", _unrated(asked, {**CLOSE, "price_cents": 300}), haggle, s, True, True, None),
    ]
    for name, f, msgs, settings, keys, price, want in rows:
        assert wcfi_rate.nudge_pct(f, settings, keys=keys, sig=heard(msgs, price)) == want, name
    assert wcfi_rate.nudge_pct(None, s, keys=True, sig=heard(no, True)) is None


def case_nudge_instruction_rides_on_the_candidate():
    import inspect
    assert list(inspect.signature(wcfi_rate.turn_instruction).parameters) == ["c"]
    c = wc._Candidate(1)
    c.rate, c.nudge_pct = "nudge", 45
    got = wcfi_rate.turn_instruction(c)
    assert got == wcfi_rate.HAGGLE_NUDGE.replace("{pct}", "45") and "45% off" in got, got


def _nudge_prompts(fakes, llm: int) -> list[str]:
    return [kw["messages"][0]["content"] for kw in fakes.llm[llm:] if wcfi_rate.HAGGLE_NUDGE.split("{")[0]
            in kw["messages"][0]["content"]]


async def case_no_pic_after_the_offer_gets_one_nudge_then_the_no_pic_discount():
    aid, fid = "acc_nudge1n", 18_431
    fake, _, n, _ = await _offered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "lol no")
    await _tick(aid)
    assert _texts(fake)[n:] == [CHAT] and (await _st(aid, fid))["haggle_nudges"] == 1, fake.sent[n:]
    await _say(aid, fid, "nah")
    res = await _tick(aid)
    st = await _st(aid, fid)
    assert _texts(fake)[n:] == [CHAT, NOPIC] and fake.sent[-1][2].get("price") == 6.0, fake.sent[n:]
    assert st["done_reason"] == "rated_nopic" and res["newly_skiplisted"] == 1, (st, res)


async def case_no_pic_after_the_offer_gets_two_nudges_then_graduates_with_nopic_off():
    aid, fid = "acc_nudge1", 18_401
    fake, fakes, n, llm = await _offered(aid, fid)
    assert _texts(fake)[n:] == OFFER, fake.sent[n:]
    n = len(fake.sent)
    off = {"tuning": {"haggle_tease_pct": 0, "rate_nopic_asks": 0}}
    for i, words in enumerate(("lol no", "nah"), 1):
        await _say(aid, fid, words)
        res = await _tick(aid, **off)
        assert _texts(fake)[n:] == [CHAT] * i and res["replies_sent"] == 1, (words, fake.sent[n:])
        assert (await _st(aid, fid))["haggle_nudges"] == i
    prompts = _nudge_prompts(fakes, llm)
    assert len(prompts) == 2 and all("60% off" in p for p in prompts), prompts
    await _say(aid, fid, "whatever")
    await _tick(aid, **off)
    st = await _st(aid, fid)
    assert _texts(fake)[n:] == [CHAT] * 2 and st["done_reason"] == "graduated" and st["haggle_nudges"] == 2, st
    assert (await _listed(aid, fid)).reason == "info"


async def case_content_offer_gets_nudged_too():
    aid, fid = "acc_nudge2", 18_402
    fake, _, n, _ = await _offered(aid, fid, "send me more")
    await _say(aid, fid, "lol no")
    await _tick(aid)
    assert _texts(fake)[n:] == [*CONTENT_SENT, CHAT] and (await _st(aid, fid))["haggle_nudges"] == 1, fake.sent[n:]


async def case_pic_after_a_nudge_rates_and_stops_the_nudges():
    aid, fid = "acc_nudge3", 18_403
    fake, _, _, _ = await _offered(aid, fid)
    await _say(aid, fid, "lol no")
    await _tick(aid)
    await _say(aid, fid, "fine here", pic=True)
    await _tick(aid)
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1] == RATING and disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    st = await _st(aid, fid)
    assert st["haggle_nudges"] == 1 and st["discount_at"] and st["done_reason"] == "rated", st
    n = len(fake.sent)
    await _say(aid, fid, "nice")
    await _tick(aid)
    assert CHAT not in _texts(fake)[n:] and (await _st(aid, fid))["haggle_nudges"] == 1, fake.sent[n:]


async def case_purchase_stops_the_nudge():
    aid, fid = "acc_nudge4", 18_404
    fake, _, _, _ = await _offered(aid, fid)
    close_id = int((await _st(aid, fid))["close_msg_id"])
    real = wc._hold_turn

    async def bought_while_typing(t, delay, quiet, stop=None):
        async with get_session() as s:
            (await s.get(Message, (aid, fid, close_id))).is_paid = True
        return await real(t, delay, quiet, stop)
    wc._hold_turn = bought_while_typing
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
    finally:
        wc._hold_turn = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent[n:]


async def case_minor_words_said_while_typing_stop_the_nudge():
    aid, fid = "acc_nudge4m", 18_414
    fake, _, _, _ = await _offered(aid, fid)
    real = wc._hold_turn

    async def minor_while_typing(t, delay, quiet, stop=None):
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 999, direction="in",
                          body="im 16", created_at=datetime(2020, 1, 1)))
        return await real(t, delay, quiet, stop)
    wc._hold_turn = minor_while_typing
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
    finally:
        wc._hold_turn = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent[n:]


async def case_nudge_uses_its_own_op_key_and_is_never_resent():
    aid, fid = "acc_nudge5", 18_405
    fake, _, _, _ = await _offered(aid, fid)
    real, anchors = wc.send_ops.automated_sync, []

    def spy(account, kind, target, anchor, send, **kw):
        anchors.append(anchor)
        return real(account, kind, target, anchor, send, **kw)
    wc.send_ops.automated_sync = spy
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
        assert anchors == [f"wcfi_haggle_nudge:{fid}:1"] and _texts(fake)[n:] == [CHAT], (anchors, fake.sent[n:])
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            cf = json.loads(f.custom_fields)
            cf[pic_rating.STATE_KEY]["haggle_nudges"] = 0
            f.custom_fields = json.dumps(cf)
        await _say(aid, fid, "nah")
        await _tick(aid)
    finally:
        wc.send_ops.automated_sync = real
    assert anchors == [f"wcfi_haggle_nudge:{fid}:1"] * 2 and _texts(fake)[n:] == [CHAT], (anchors, fake.sent[n:])
    assert (await _st(aid, fid))["haggle_nudges"] == 1


async def case_double_text_during_the_nudge_counts_one_nudge():
    aid, fid = "acc_nudge6", 18_406
    fake, _, _, _ = await _offered(aid, fid)
    real, calls = wc._hold_turn, []

    async def double_text(t, delay, quiet, stop=None):
        calls.append(1)
        if len(calls) == 1:
            await _say(aid, fid, "u there?")
        return await real(t, delay, quiet, stop)
    wc._hold_turn = double_text
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        res = await _tick(aid)
        assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_nudges"), (fake.sent[n:], res)
        await _requeue_tick(aid)
    finally:
        wc._hold_turn = real
    assert _texts(fake)[n:] == [CHAT] and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent[n:]


async def case_nudges_off_gives_the_old_flow():
    aid, fid = "acc_nudge7", 18_407
    fake, fakes, n, llm = await _offered(aid, fid)
    await _say(aid, fid, "lol no")
    await _tick(aid, tuning=NUDGE_OFF)
    assert not _nudge_prompts(fakes, llm) and not (await _st(aid, fid)).get("haggle_nudges")


async def case_max_nudges_knob_sets_the_cap():
    aid, fid = "acc_nudge8", 18_408
    fake, _, n, _ = await _offered(aid, fid)
    tune = {"haggle_tease_pct": 0, "haggle_max_nudges": 1, "rate_nopic_asks": 0}
    await _say(aid, fid, "lol no")
    await _tick(aid, tuning=tune)
    await _say(aid, fid, "nah")
    await _tick(aid, tuning=tune)
    st = await _st(aid, fid)
    assert _texts(fake)[n + len(OFFER):] == [CHAT] and st["haggle_nudges"] == 1 and st["done_reason"] == "graduated", st


async def case_capped_run_sends_no_nudge():
    aid, fid = "acc_nudge9", 18_409
    fake, fakes, _, _ = await _offered(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "lol no")
        await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert fake.sent[n:] == [] and len(fakes.llm) == llm and not (await _st(aid, fid)).get("haggle_nudges")


async def case_cap_hit_in_the_nudge_writer_sends_nothing():
    aid, fid = "acc_nudge10", 18_410
    fake, _, _, _ = await _offered(aid, fid)
    real = wc.freed_chat

    async def capped(**kw):
        if kw.get("response_format"):
            return await real(**kw)
        raise llm_client.LLMCapExceeded(aid, 100, 101)
    wc.freed_chat = capped
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        res = await _tick(aid)
    finally:
        wc.freed_chat = real
    assert fake.sent[n:] == [] and res["cap_hit"] is True and not (await _st(aid, fid)).get("haggle_nudges")


async def case_failed_nudge_writer_sends_nothing():
    aid, fid = "acc_nudge11", 18_411
    fake, _, _, _ = await _offered(aid, fid)
    real = llm_client.chat

    async def boom(**_kw):
        raise RuntimeError("down")
    llm_client.chat = boom
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
    finally:
        llm_client.chat = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent[n:]


async def case_minor_words_on_a_nudge_turn_flag_before_the_nudge():
    aid, fid = "acc_nudge12", 18_412
    fake, fakes, _, _ = await _offered(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, "lol no im 16")
    await _tick(aid)
    assert fake.sent[n:] == [] and not _nudge_prompts(fakes, llm), fake.sent[n:]
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("haggle_nudges"), st


async def case_extracted_minor_age_on_a_nudge_turn_flags_before_the_nudge():
    aid, fid = "acc_nudge13", 18_413
    fake, fakes, _, _ = await _offered(aid, fid)
    real_jev, real_extract = wc._ask_jev, wc._extract_facts

    async def no_jev(*_a, **_k):
        return None

    async def extract(*_a, **_k):
        return {"his_age": "17"}
    wc._ask_jev, wc._extract_facts = no_jev, extract
    try:
        n, llm = len(fake.sent), len(fakes.llm)
        await _say(aid, fid, "born in 09 lol no")
        await _tick(aid)
    finally:
        wc._ask_jev, wc._extract_facts = real_jev, real_extract
    assert fake.sent[n:] == [] and not _nudge_prompts(fakes, llm), fake.sent[n:]
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_minor_in_a_pic_during_the_nudges_flags_and_stores_nothing():
    aid, fid = "acc_nudge14", 18_414
    fake, fakes, _, _ = await _offered(aid, fid)
    await _say(aid, fid, "lol no")
    await _tick(aid)
    m = len(fake.sent)
    mid = await _say(aid, fid, "ok im 17 here", pic=True)
    await _tick(aid)
    assert fake.sent[m:] == [] and fakes.jev == [], fake.sent[m:]
    async with get_session() as s:
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and "rating" not in st and not st.get("discount_at"), st


NUDGE2 = "lol no way\n\ncome on show me 😏"


def _two_bubble_nudge():
    real = llm_client.chat

    async def chat(**kw):
        got = await real(**kw)
        if wcfi_rate.HAGGLE_NUDGE.split("{")[0] in kw["messages"][0]["content"]:
            return type(got)(content=NUDGE2, call_id=1)
        return got
    llm_client.chat = chat
    return real


async def case_double_text_between_nudge_bubbles_counts_the_nudge_once():
    aid, fid = "acc_nudge15", 18_415
    fake, _, _, _ = await _offered(aid, fid)
    real_chat, real_hold, real_sync = _two_bubble_nudge(), wc._hold_turn, wc.send_ops.automated_sync
    calls, keys = [], []

    async def double_text(t, delay, quiet, stop=None):
        calls.append(1)
        if len(calls) == 2:
            await _say(aid, fid, "u there?")
        return await real_hold(t, delay, quiet, stop)

    def spy(account, kind, target, anchor, send, **kw):
        keys.append((anchor, kw.get("part")))
        return real_sync(account, kind, target, anchor, send, **kw)
    wc._hold_turn, wc.send_ops.automated_sync = double_text, spy
    try:
        n, off = len(fake.sent), {"tuning": {"haggle_tease_pct": 0, "rate_nopic_asks": 3}}
        await _say(aid, fid, "lol no")
        await _tick(aid, **off)
        assert _texts(fake)[n:] == ["lol no way"] and (await _st(aid, fid))["haggle_nudges"] == 1, fake.sent[n:]
        await _requeue_tick(aid, **off)
    finally:
        llm_client.chat, wc._hold_turn, wc.send_ops.automated_sync = real_chat, real_hold, real_sync
    assert keys[0] == (f"wcfi_haggle_nudge:{fid}:1", 0) and not any("haggle_nudge" in k for k, _ in keys[1:]), keys
    assert _texts(fake)[n:] == ["lol no way", CHAT], fake.sent[n:]
    assert (await _st(aid, fid))["haggle_nudges"] == 1


async def case_nudge_turn_runs_the_turn_bookkeeping():
    aid, fid = "acc_nudge16", 18_416
    await _offered(aid, fid)
    real, seen = wc._maybe_refresh_profile, []

    async def spy(account_id, fan_id, *a, **k):
        seen.append(fan_id)
        return await real(account_id, fan_id, *a, **k)
    wc._maybe_refresh_profile = spy
    try:
        await _say(aid, fid, "lol no")
        res = await _tick(aid)
    finally:
        wc._maybe_refresh_profile = real
    assert seen == [fid] and res["replies_sent"] == 1 and (await _st(aid, fid))["haggle_nudges"] == 1, (seen, res)


async def case_age_saved_during_the_nudge_typing_stops_it():
    aid, fid = "acc_nudge17", 18_417
    fake, _, _, _ = await _offered(aid, fid)
    real = wc._hold_turn

    async def minor_while_typing(t, delay, quiet, stop=None):
        async with get_session() as s:
            (await s.get(Fan, (aid, fid))).his_age = "17"
        return await real(t, delay, quiet, stop)
    wc._hold_turn = minor_while_typing
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
    finally:
        wc._hold_turn = real
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent[n:]


async def case_unclear_photo_after_the_offer_ends_the_nudges():
    aid, fid = "acc_nudge18", 18_418
    fake, fakes, _, _ = await _offered(aid, fid)
    fakes.bucket, fakes.fields = "unclear", pic_rating.blank_fields()
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == wcfi_settings.RATE_UNCLEAR_LINE, fake.sent
    llm = len(fakes.llm)
    await _say(aid, fid, "lol no")
    await _tick(aid)
    assert not _nudge_prompts(fakes, llm) and not (await _st(aid, fid)).get("haggle_nudges"), fake.sent


async def case_solo_gif_pick_still_sends_the_nudge_as_text():
    aid, fid = "acc_nudge19", 18_419
    fake, _, _, _ = await _offered(aid, fid)
    real = wc._turn_gif_mode
    wc._turn_gif_mode = lambda t, opener: ("force_solo", "test")
    try:
        n = len(fake.sent)
        await _say(aid, fid, "lol no")
        await _tick(aid)
    finally:
        wc._turn_gif_mode = real
    assert _texts(fake)[n:] == [CHAT] and (await _st(aid, fid))["haggle_nudges"] == 1, fake.sent[n:]


async def case_capped_batch_slots_skip_the_nudge():
    aid, nudged, offered = "acc_nudge20", 18_420, 18_421
    await _entered(aid, nudged)
    fake, _ = await _entered(aid, offered)
    await _say(aid, nudged, "gimme for 3$")
    await _tick(aid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        await _say(aid, nudged, "lol no")
        await _say(aid, offered, "gimme for 3$")
        n = len(fake.sent)
        await _tick(aid, only_fan_ids=[nudged, offered], limit=1)
    finally:
        llm_client.cap_state = real
    assert [(c, t) for c, t, _ in fake.sent[n:]] == [(offered, x) for x in OFFER], fake.sent[n:]


def case_docs_name_the_nudge():
    doc = (Path(__file__).resolve().parents[2] / "docs/prompts/README.md").read_text()
    row = next(line for line in doc.splitlines() if line.startswith("| NEW-183 "))
    for word in ("HAGGLE_NUDGE", "haggle_max_nudges", "haggle_nudge_on", "wcfi_haggle_nudge", "haggle_nudges"):
        assert word in row, word


if __name__ == "__main__":
    _harness.run()
