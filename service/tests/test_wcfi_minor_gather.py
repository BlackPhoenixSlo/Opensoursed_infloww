#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import logging  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import pic_rating, wcfi_bot, wcfi_rate, wcfi_signals  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message, SkipList  # noqa: E402
from test_wcfi_rate import CHAT, Fakes, _entered, _say, _use_fake  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402
from test_wcfi_bot import _Logs, _new_fan, _normal_fan, _texts  # noqa: E402
from test_wcfi_minor_union import MINOR, MISSED, Jev  # noqa: E402
import test_welcome_chat_test_api as tc  # noqa: E402


async def _tick(aid: str, **extra) -> dict:
    return await _rate_tick(aid, tuning={"bot_opener_pct": 0}, **extra)


async def _stop(aid: str, fid: int, logs: _Logs) -> tuple:
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        listed = await s.get(SkipList, (aid, fid)) is not None
    st = fan_state(f, pic_rating.STATE_KEY)
    lines = [ln.replace(f"account={aid} fan={fid}", "") for ln in logs.lines if f"fan={fid}" in ln]
    return (st.get("done_reason"), pic_rating.flagged(f), pic_rating.FLAG_TAG in json.loads(f.tags or "[]"), listed,
            (f.automation_paused_until or datetime.min) > datetime.utcnow(), lines)


async def _logged(fn):
    logs = _Logs()
    wcfi_rate.log.addHandler(logs)
    level = wcfi_rate.log.level
    wcfi_rate.log.setLevel(logging.INFO)
    try:
        return await fn(logs), logs
    finally:
        wcfi_rate.log.removeHandler(logs)
        wcfi_rate.log.setLevel(level)


_REF: list[tuple] = []


async def _rating_path_stop() -> tuple:
    if _REF:
        return _REF[0]

    async def go(logs):
        aid, fid = "acc_mg_ref", 23_001
        fake, _ = await _entered(aid, fid)
        n = len(fake.sent)
        await _say(aid, fid, "im 16 lol")
        with patch.object(wcfi_signals, "_ask", Jev(minor=.01)):
            await _rate_tick(aid, jev=None)
        assert fake.sent[n:] == [], fake.sent[n:]
        return await _stop(aid, fid, logs)
    _REF.append((await _logged(go))[0])
    return _REF[0]


async def _gather(aid: str, fid: int, line: str, jev: Jev, saved: dict | None = None, desc: str | None = None):
    async def go(logs):
        await _new_fan(aid, fid)
        if saved is not None:
            async with get_session() as s:
                (await s.get(Fan, (aid, fid))).custom_fields = json.dumps({MINOR: saved})
        mid = await _say(aid, fid, line)
        if desc is not None:
            async with get_session() as s:
                (await s.get(Message, (aid, fid, mid))).image_desc = desc
        fake = _use_fake()
        Fakes().install()
        with patch.object(wcfi_signals, "_ask", jev):
            res = await _tick(aid, jev=None)
        return fake, res
    (fake, res), logs = await _logged(go)
    return fake, res, logs


def _quiet(logs: _Logs, *said: str) -> None:
    assert not [ln for ln in logs.lines for w in said if w in ln], logs.lines


async def case_regex_hit_on_a_plain_gather_turn_stops_like_the_rating_path():
    aid, fid = "acc_mg_r1", _normal_fan(23_100)
    fake, res, logs = await _gather(aid, fid, "im 16 lol", Jev(minor=.01))
    assert fake.sent == [], fake.sent
    assert res["newly_skiplisted"] == 1, res
    got = await _stop(aid, fid, logs)
    assert got == await _rating_path_stop(), got
    assert got[0] == pic_rating.FLAGGED_MINOR and got[1] and got[-1], got
    _quiet(logs, "im 16", "hey gorgeous")
    await _say(aid, fid, "u there?")
    with patch.object(wcfi_signals, "_ask", Jev(minor=.01)):
        await _tick(aid, jev=None)
    assert fake.sent == [], fake.sent


async def case_saved_jev_flag_stops_a_plain_gather_turn_with_the_regex_silent():
    aid, fid = "acc_mg_j1", _normal_fan(23_200)
    jev = Jev(minor=.95)
    fake, res, logs = await _gather(aid, fid, MISSED[0], jev, saved={"turn": ["1"], "p": .95})
    assert not pic_rating.under_18(MISSED[0])
    assert fake.sent == [] and jev.calls == [], (fake.sent, jev.calls)
    got = await _stop(aid, fid, logs)
    assert got == await _rating_path_stop(), got
    _quiet(logs, MISSED[0])


async def case_age_past_the_history_clip_still_stops_a_plain_gather_turn():
    aid, fid = "acc_mg_r2", _normal_fan(23_400)
    line = "haha " * 90 + "im 16"
    assert len(line) > 400 and not pic_rating.under_18(line[:400])
    fake, res, logs = await _gather(aid, fid, line, Jev(minor=.01))
    assert fake.sent == [] and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert await _stop(aid, fid, logs) == await _rating_path_stop()


async def case_age_said_during_the_hold_past_the_replan_cap_stops_the_send():
    aid, fid = "acc_mg_h1", _normal_fan(23_600)
    real = wc.hold_with_typing

    async def hold(*a, **k):
        if not said:
            said.append(await _say(aid, fid, "im 16"))
        return await real(*a, **k)

    async def go(logs):
        await _new_fan(aid, fid)
        await _say(aid, fid, "haha whats up")
        fake = _use_fake()
        Fakes().install()
        with patch.object(wcfi_signals, "_ask", Jev(minor=.01)), patch.object(wc, "hold_with_typing", hold):
            res = await _rate_tick(aid, tuning={"bot_opener_pct": 0}, only_fan_ids=[fid], replans=3, jev=None)
        return fake, res
    said: list[int] = []
    (fake, res), logs = await _logged(go)
    assert said and fake.sent == [] and res["newly_skiplisted"] == 1, (said, fake.sent, res)
    assert await _stop(aid, fid, logs) == await _rating_path_stop()
    _quiet(logs, "im 16", "whats up")


async def case_photo_description_never_flags_a_plain_gather_turn():
    aid, fid = "acc_mg_d1", _normal_fan(23_500)
    desc = "jersey with the number 17"
    assert pic_rating.under_18(desc)
    fake, res, logs = await _gather(aid, fid, "haha whats up", Jev(minor=.01), desc=desc)
    assert _texts(fake) == [CHAT], fake.sent
    async with get_session() as s:
        assert not pic_rating.flagged(await s.get(Fan, (aid, fid)))
    assert res["newly_skiplisted"] == 0 and not logs.lines, (res, logs.lines)


async def case_unflagged_fan_on_the_same_turn_gets_the_reply():
    aid, fid = "acc_mg_n1", _normal_fan(23_300)
    fake, res, logs = await _gather(aid, fid, "haha whats up", Jev(minor=.01))
    assert _texts(fake) == [CHAT], fake.sent
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    assert not pic_rating.flagged(f) and not pic_rating.recorded_minor(f) and wcfi_bot.state_of(f) == {}
    assert res["newly_skiplisted"] == 0 and not logs.lines, (res, logs.lines)


def case_test_chat_stops_a_plain_gather_turn_like_the_rating_path():
    tc._rule(None)
    msgs = [("out", "heyy thanks for subbing 🙈"), ("in", "hey gorgeous"), ("out", "where u from?")]
    rows = (("regex", "im 16 lol", Jev(minor=.01)), ("jev", MISSED[0], Jev(minor=.95)))
    for why, line, jev in rows:
        with tc._Rate(), patch.object(wcfi_signals, "_ask", jev):
            r, llm = tc._post(tc._body([*msgs, ("in", line)]), jev=None)
        got = r.json()
        assert r.status_code == 200 and got["done"] is True and got["reason"] == "flagged", (why, got)
        assert got["parts"] == [] and llm.calls == [], (why, got)
    with tc._Rate(), patch.object(wcfi_signals, "_ask", Jev(minor=.01)):
        r, _ = tc._post(tc._body([*msgs, ("in", "haha whats up")]), jev=None)
    assert r.json()["done"] is False and r.json()["parts"], r.text


if __name__ == "__main__":
    _harness.run()
