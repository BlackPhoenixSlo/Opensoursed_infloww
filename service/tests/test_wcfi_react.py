#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from dataclasses import replace  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import llm_client  # noqa: E402
from automations import pic_rating, wcfi_offers, wcfi_react, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message  # noqa: E402
from test_wcfi_rate import CHAT, CLOSING, _age, _entered, _say, _st, _texts  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402
from test_wcfi_haggle import OFFER  # noqa: E402

ON = {"haggle_tease_pct": 0, "react_first_on": True}
REASK = wcfi_settings.RATE_REASK_LINE


async def _tick(aid: str, **extra):
    return await _rate_tick(aid, **{"tuning": ON, **extra})


def _spy():
    keys: list[str] = []
    real = wc.send_ops.automated_sync

    def spy(account, kind, target, anchor, send_fn, **kw):
        keys.append(f"{anchor}#{kw.get('part', 0)}")
        return real(account, kind, target, anchor, send_fn, **kw)
    wc.send_ops.automated_sync = spy
    return keys, lambda: setattr(wc.send_ops, "automated_sync", real)


async def _haggled(aid: str, fid: int):
    fake, fakes = await _entered(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, "gimme for 3$")
    return fake, fakes, n, llm


async def case_reaction_lands_before_the_scripted_offer_bytes_unchanged():
    aid, fid = "acc_react1", 19_101
    fake, fakes, n, llm = await _haggled(aid, fid)
    keys, undo = _spy()
    try:
        await _tick(aid)
    finally:
        undo()
    assert _texts(fake)[n:] == [CHAT, *OFFER], fake.sent[n:]
    assert fake.raw[n + 1:] == [OFFER[0], f"<p>{OFFER[1].replace('60% off', '<strong>60% off</strong>')}</p>"]
    prompt = json.dumps(fakes.llm[llm:], ensure_ascii=False)
    assert len(fakes.llm) == llm + 1 and "gimme for 3$" in prompt and OFFER[0] in prompt and OFFER[1] in prompt
    assert keys[0].endswith(":react#0") and keys[1].startswith("wcfi_rate_ask:") and ":react" not in keys[1], keys
    assert (await _st(aid, fid))["rate_asked_at"]


async def case_scripted_send_fails_then_rerun_with_llm_down_sends_it_once():
    aid, fid = "acc_react2", 19_102
    fake, fakes, n, _ = await _haggled(aid, fid)
    real_send, real_chat = fake.send_message, llm_client.chat
    calls = {"n": 0}

    def flaky(chat_id, text, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("of down")
        return real_send(chat_id, text, **kw)
    fake.send_message = flaky
    await _tick(aid)
    assert _texts(fake)[n:] == [CHAT], fake.sent[n:]
    assert not (await _st(aid, fid)).get("rate_asked_at")

    seen: list[dict] = []

    async def boom(**kw):
        seen.append(kw)
        raise RuntimeError("llm down")
    llm_client.chat = boom
    try:
        await _tick(aid)
    finally:
        llm_client.chat = real_chat
    assert _texts(fake)[n:] == [CHAT, *OFFER], fake.sent[n:]
    assert (await _st(aid, fid))["rate_asked_at"]
    assert all("word for word" not in json.dumps(c, ensure_ascii=False) for c in seen), seen
    await _tick(aid)
    assert _texts(fake)[n:] == [CHAT, *OFFER], fake.sent[n:]


async def case_auto_pic_after_landed_reaction_still_reopens_the_scripted_line():
    aid, fid = "acc_react9", 19_109
    fake, fakes, n, _ = await _haggled(aid, fid)
    real_send, real_chat = fake.send_message, llm_client.chat
    calls = {"n": 0}

    def flaky(chat_id, text, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("of down")
        return real_send(chat_id, text, **kw)
    fake.send_message = flaky
    await _tick(aid)
    assert _texts(fake)[n:] == [CHAT], fake.sent[n:]
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9_001, direction="out", body="",
                      automation_kind="image_reply", media_count=1, created_at=datetime.utcnow()))

    async def boom(**kw):
        raise RuntimeError("llm down")
    llm_client.chat = boom
    try:
        await _tick(aid)
    finally:
        llm_client.chat = real_chat
    assert _texts(fake)[n:] == [CHAT, *OFFER], fake.sent[n:]


async def case_reaction_send_fails_scripted_line_waits_for_next_turn():
    aid, fid = "acc_react8", 19_108
    fake, fakes, n, _ = await _haggled(aid, fid)
    real_send = fake.send_message
    calls = {"n": 0}

    def flaky(chat_id, text, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("of down")
        return real_send(chat_id, text, **kw)
    fake.send_message = flaky
    assert (await _tick(aid))["errors"] == 1
    assert _texts(fake)[n:] == [], fake.sent[n:]
    assert not (await _st(aid, fid)).get("rate_asked_at")
    assert (await _tick(aid))["op_uncertain"] == 1 and _texts(fake)[n:] == [], fake.sent[n:]
    held = wc.send_ops.uncertain(aid)
    assert len(held) == 1 and wc.send_ops.resolve(aid, held[0]["op_id"], False, "test"), held
    await _tick(aid)
    assert _texts(fake)[n:] == [CHAT, *OFFER], fake.sent[n:]
    assert (await _st(aid, fid))["rate_asked_at"]


async def case_capped_sends_the_scripted_line_alone():
    aid, fid = "acc_react3", 19_103
    fake, fakes, n, llm = await _haggled(aid, fid)
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        await _tick(aid, only_fan_ids=[fid])
    finally:
        llm_client.cap_state = real
    assert _texts(fake)[n:] == OFFER and len(fakes.llm) == llm, (fake.sent[n:], fakes.llm[llm:])


async def case_off_sends_the_scripted_line_alone():
    aid, fid = "acc_react4", 19_104
    fake, fakes, n, llm = await _haggled(aid, fid)
    await _tick(aid, tuning={**ON, "react_first_on": False})
    assert _texts(fake)[n:] == OFFER and len(fakes.llm) == llm, fake.sent[n:]


async def case_timer_reask_gets_no_reaction():
    aid, fid = "acc_react5", 19_105
    fake, fakes = await _entered(aid, fid)
    n = len(fake.sent)
    await _age(aid, fid)
    await _tick(aid)
    await _age(aid, fid)
    llm = len(fakes.llm)
    await _tick(aid)
    assert _texts(fake)[n:][-1] == REASK and CHAT not in _texts(fake)[n:], fake.sent[n:]
    assert len(fakes.llm) == llm


def _t(msgs, *, on=True, last="in"):
    s = replace(wcfi_settings.DEFAULTS, react_first_on=on)
    return SimpleNamespace(c=SimpleNamespace(messages=msgs, last_dir=last, handoff_index=None, reacted=False),
                           cfg=SimpleNamespace(settings=s))


def case_due_rows():
    rows = [("text", _t([("in", "hey")]), False, True),
            ("photo only", _t([("out", "hi"), ("in", "")]), False, False),
            ("photo then text", _t([("in", ""), ("in", "look")]), False, True),
            ("last out (timer)", _t([("in", "hey"), ("out", "x")], last="out"), False, False),
            ("capped", _t([("in", "hey")]), True, False),
            ("off", _t([("in", "hey")], on=False), False, False)]
    for name, t, capped, want in rows:
        assert wcfi_react.due(t, capped=capped) is want, name


async def case_photo_only_turn_gets_no_reaction():
    aid, fid = "acc_react6", 19_106
    fake, fakes = await _entered(aid, fid)
    n, llm = len(fake.sent), len(fakes.llm)
    await _say(aid, fid, "", pic=True)
    await _tick(aid)
    assert CHAT not in _texts(fake)[n:], fake.sent[n:]
    assert all("word for word" not in json.dumps(c, ensure_ascii=False) for c in fakes.llm[llm:])


def _fan(close_at=True, price=1500, rate=None):
    f = Fan(account_id="x", fan_id=1, tags="[]")
    st = {**({"close_at": datetime.utcnow().isoformat()} if close_at else {}), **(rate or {})}
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: st,
                                  wcfi_offers.STATE_KEY: {"price_cents": price, "media_ids": [501, 502]}})
    return f


def case_context_rows():
    s = wcfi_settings.DEFAULTS
    assert wcfi_react.context(None, s, paid=False) is None
    assert wcfi_react.context(_fan(close_at=False), s, paid=False) is None
    assert wcfi_react.context(_fan(price=0), s, paid=False) is None
    line = wcfi_react.context(_fan(), s, paid=False)
    assert "$15" in line and "has not bought" in line and "% off" not in line, line
    assert "he bought it" in wcfi_react.context(_fan(), s, paid=True)
    disc = wcfi_react.context(_fan(rate={"discount_at": "a"}), s, paid=False)
    assert "60% off for $6" in disc, disc
    disc2 = wcfi_react.context(_fan(price=14500, rate={"discount_at": "a", "discount_cents": 5800,
                                                       "discount2_at": "b", "discount2_cents": 2320}), s, paid=False)
    assert "60% off for $58, then a 2nd discount at 60% off for $23.20" in disc2, disc2
    lower = wcfi_settings.Settings.from_steps({"tuning": {"rate_discount_pct": 20}})
    disc2_changed = wcfi_react.context(_fan(price=14500, rate={"discount_at": "a", "discount_cents": 5800,
                                                               "discount2_at": "b", "discount2_cents": 4640}),
                                       lower, paid=False)
    assert "60% off for $58, then a 2nd discount at 20% off for $46.40" in disc2_changed, disc2_changed


async def case_post_close_chat_turn_carries_the_context_line():
    aid, fid = "acc_react7", 19_107
    fake, fakes = await _entered(aid, fid)
    pre = json.dumps(fakes.llm, ensure_ascii=False)
    assert "CONTEXT (to understand him only" not in pre
    llm = len(fakes.llm)
    await _say(aid, fid, "thanks babe")
    await _tick(aid)
    post = json.dumps(fakes.llm[llm:], ensure_ascii=False)
    assert "CONTEXT (to understand him only" in post and "for $15" in post, post[:2000]


if __name__ == "__main__":
    _harness.run()
