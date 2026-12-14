#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from unittest.mock import patch  # noqa: E402

from automations import wcfi_signals  # noqa: E402
from automations._router_jev import QUESTIONS as ROUTER  # noqa: E402
from automations._router_jev import THRESHOLDS as ROUTER_BARS  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import SkipList  # noqa: E402
from test_wcfi_rate import CHAT, Fakes, _say, _use_fake  # noqa: E402
from test_wcfi_rate import _tick as _rate_tick  # noqa: E402
from test_wcfi_bot import _new_fan, _normal_fan, _texts  # noqa: E402
import test_welcome_chat_test_api as tc  # noqa: E402

STOP_LINE = "stop messaging me"


class Jev:
    def __init__(self, stop: float):
        self.stop, self.calls = stop, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append(tuple(qs))
        return {q: {"true": p, "false": round(1 - p, 4)}
                for q in qs if q != wcfi_signals.PRICE for p in [self.stop if q == wcfi_signals.STOP else .01]}


async def _turn(aid: str, fid: int, line: str, jev: Jev, *, fresh: bool = True):
    if fresh:
        await _new_fan(aid, fid)
    await _say(aid, fid, line)
    fake = _use_fake()
    fakes = Fakes().install()
    res = await _rate_tick(aid, tuning={"bot_opener_pct": 0}, jev=jev)
    return fake, fakes, res


async def _listed(aid: str, fid: int) -> str | None:
    async with get_session() as s:
        row = await s.get(SkipList, (aid, fid))
    return None if row is None else row.reason


def case_wording_is_the_router_stop_question_plus_flirt_no_in_the_same_call():
    q = wcfi_signals.QUESTIONS[wcfi_signals.STOP]
    assert q["instructions"] == ROUTER["stop"]["instructions"], q
    assert q["criteria"]["true"] == ROUTER["stop"]["criteria"]["true"], q
    no = q["criteria"]["false"]
    assert no.startswith(ROUTER["stop"]["criteria"]["false"]) and "stop it you're too hot" in no, q
    assert ROUTER["stop"]["criteria"]["false"].count("flirting") == 0
    assert wcfi_signals.THRESHOLDS[wcfi_signals.STOP_BAR] == ROUTER_BARS["stop"]
    assert wcfi_signals.STOP in wcfi_signals._due_set(None, True)


async def case_stop_request_sends_nothing_and_leaves_the_funnel():
    aid, fid = "acc_stop_1", _normal_fan(24_100)
    jev = Jev(stop=.95)
    fake, fakes, res = await _turn(aid, fid, STOP_LINE, jev)
    assert len(jev.calls) == 1 and wcfi_signals.STOP in jev.calls[0], jev.calls
    assert fake.sent == [] and fakes.llm == [], (fake.sent, fakes.llm)
    assert await _listed(aid, fid) == wcfi_signals.STOP and res["newly_skiplisted"] == 1, res
    fake, fakes, _ = await _turn(aid, fid, "u there?", Jev(stop=.01), fresh=False)
    assert fake.sent == [] and fakes.llm == [], (fake.sent, fakes.llm)


async def case_normal_message_gets_the_reply():
    aid, fid = "acc_stop_2", _normal_fan(24_300)
    fake, fakes, res = await _turn(aid, fid, "haha whats up", Jev(stop=.01))
    assert _texts(fake) == [CHAT] and fakes.llm, fake.sent
    assert await _listed(aid, fid) is None and res["newly_skiplisted"] == 0, res


def case_test_chat_ends_on_a_stop_request():
    tc._rule(None)
    msgs = [("out", "heyy thanks for subbing 🙈"), ("in", "hey gorgeous"), ("out", "where u from?")]
    with patch.object(wcfi_signals, "_ask", Jev(stop=.95)):
        r, llm = tc._post(tc._body([*msgs, ("in", STOP_LINE)]), jev=None)
    got = r.json()
    assert r.status_code == 200 and got["done"] is True and got["reason"] == "stop", got
    assert got["parts"] == [] and llm.calls == [], got
    with patch.object(wcfi_signals, "_ask", Jev(stop=.01)):
        r, _ = tc._post(tc._body([*msgs, ("in", "haha whats up")]), jev=None)
    assert r.json()["done"] is False and r.json()["parts"], r.text


async def case_under_18_with_stop_flags_minor_before_stopping():
    from automations import pic_rating
    from db.models import Fan
    aid, fid = "acc_stop_minor", _normal_fan(24_500)
    fake, fakes, res = await _turn(aid, fid, "im 16 stop messaging me", Jev(stop=.95))
    assert fake.sent == [] and fakes.llm == [], (fake.sent, fakes.llm)
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
    assert pic_rating.flagged(fan) and pic_rating.FLAG_TAG in (fan.tags or ""), fan
    assert fan.automation_paused_until is not None, fan
    assert await _listed(aid, fid) != wcfi_signals.STOP


async def case_graduated_fan_stop_closes_rated_lane_without_gen_info():
    import json
    from datetime import datetime
    from sqlalchemy import select
    from automations import pic_rating, wcfi_offers
    from db.models import Fan, ScheduledJob
    aid, fid = "acc_stop_grad", _normal_fan(24_600)
    await _new_fan(aid, fid)
    now = datetime.utcnow()
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        fan.gather_close_at = now
        fan.custom_fields = json.dumps({
            wcfi_offers.STATE_KEY: {"media_ids": [501], "price_cents": 1500, "msg_id": "700"},
            pic_rating.STATE_KEY: {
                "close_at": now.isoformat(), "close_reason": "info", "done_at": now.isoformat(),
                "done_reason": "rated", "graduation_skip_at": now.isoformat(),
                "discount_at": now.isoformat(), "discount_cents": 600,
                "rating": {"bucket": "big", "score": 9, "desc": "a hard dick", "fields": {}, "at": now.isoformat()},
            },
        })
        s.add(SkipList(account_id=aid, fan_id=fid, reason="info", added_at=now))
    fake, fakes, res = await _turn(aid, fid, STOP_LINE, Jev(stop=.95), fresh=False)
    assert fake.sent == [] and fakes.llm == [] and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert await _listed(aid, fid) == wcfi_signals.STOP
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == "gen_info"))).scalars().all()
    assert jobs == [], jobs
    fake, fakes, res2 = await _turn(aid, fid, "ok sure", Jev(stop=.01), fresh=False)
    assert fake.sent == [] and fakes.llm == [] and res2["newly_skiplisted"] == 0, (fake.sent, res2)


async def case_stop_waits_for_settle_before_skiplisting():
    from automations import welcome_chatter_for_info as wc
    aid, fid = "acc_stop_settle", _normal_fan(24_700)
    async def wait(_t):
        return 5.0
    async def rq(*_a, **_kw):
        return True
    with patch.object(wc, "_settle_wait", wait), patch.object(wc, "_requeue", rq):
        fake, fakes, res = await _turn(aid, fid, "stop", Jev(stop=.95))
    assert fake.sent == [] and fakes.llm == [] and res["newly_skiplisted"] == 0, res
    assert await _listed(aid, fid) is None
    aid2, fid2 = "acc_stop_settle_cut", _normal_fan(24_710)
    await _new_fan(aid2, fid2)
    for i in range(10):
        await _say(aid2, fid2, f"hi {i}")
    await _say(aid2, fid2, "stop")
    fake2 = _use_fake()
    Fakes().install()
    with patch.object(wc, "_settle_wait", wait), patch.object(wc, "_requeue", rq):
        res2 = await _rate_tick(aid2, tuning={"bot_opener_pct": 0, "old_fan_warmup": 0}, jev=Jev(stop=.95))
    assert fake2.sent == [] and res2["newly_skiplisted"] == 0 and await _listed(aid2, fid2) is None, res2


async def case_stop_requeue_with_second_bubble_reclassifies_full_turn():
    for suffix, stop_p, want_stop in (("seriously", .95, True), ("teasing me lol", .01, False)):
        aid, fid = f"acc_stop_rq_{int(want_stop)}", _normal_fan(24_800 + int(want_stop) * 10)
        await _new_fan(aid, fid)
        await _say(aid, fid, STOP_LINE)
        _use_fake()
        Fakes().install()
        from automations import welcome_chatter_for_info as wc
        async def wait(_t):
            return 5.0
        async def rq(*_a, **_kw):
            return True
        with patch.object(wc, "_settle_wait", wait), patch.object(wc, "_requeue", rq):
            await _rate_tick(aid, tuning={"bot_opener_pct": 0}, jev=Jev(stop=.95))
        assert await _listed(aid, fid) is None
        await _say(aid, fid, suffix)
        fake = _use_fake()
        fakes = Fakes().install()
        jev = Jev(stop=stop_p)
        res = await _rate_tick(aid, tuning={"bot_opener_pct": 0}, only_fan_ids=[fid], replans=0, jev=jev)
        assert len(jev.calls) == 1, (suffix, jev.calls)
        if want_stop:
            assert fake.sent == [] and fakes.llm == [] and await _listed(aid, fid) == wcfi_signals.STOP, res
        else:
            assert _texts(fake) == [CHAT] and await _listed(aid, fid) is None, (fake.sent, res)


async def case_graduated_ask_only_and_spent_stops_persist_without_gen_info():
    import json
    from datetime import datetime
    from sqlalchemy import select
    from automations import pic_rating, wcfi_offers
    from db.models import Fan, Message, ScheduledJob
    aid, fid = "acc_stop_askonly", _normal_fan(24_900)
    await _new_fan(aid, fid)
    now = datetime.utcnow()
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
        fan.gather_close_at = now
        fan.custom_fields = json.dumps({
            wcfi_offers.STATE_KEY: {"media_ids": [501], "price_cents": 1500, "msg_id": "701"},
            pic_rating.STATE_KEY: {
                "close_at": now.isoformat(), "close_reason": "info", "done_at": now.isoformat(),
                "done_reason": "rated", "graduation_skip_at": now.isoformat(),
                "discount_at": now.isoformat(), "discount_cents": 600,
                "rating": {"bucket": "big", "score": 9, "desc": "a hard dick", "fields": {}, "at": now.isoformat()},
            },
        })
        s.add(SkipList(account_id=aid, fan_id=fid, reason="info", added_at=now))
    await _say(aid, fid, STOP_LINE)
    fake = _use_fake()
    Fakes().install()
    res = await _rate_tick(aid, tuning={"bot_opener_pct": 0, "second_discount_when": "ask"}, jev=Jev(stop=.95))
    assert fake.sent == [] and res["newly_skiplisted"] == 1 and await _listed(aid, fid) == wcfi_signals.STOP, res
    await _say(aid, fid, "here is a pic", pic=True)
    fake = _use_fake()
    Fakes().install()
    await _rate_tick(aid, tuning={"bot_opener_pct": 0, "second_discount_when": "ask"}, jev=Jev(stop=.01))
    assert fake.sent == [], fake.sent

    aid2, fid2 = "acc_stop_spent", _normal_fan(24_950)
    await _new_fan(aid2, fid2)
    async with get_session() as s:
        s.add(Message(account_id=aid2, fan_id=fid2, message_id=99001, direction="in", body="tip", is_tip=True,
                      price_cents=500, created_at=now))
    fake, fakes, res2 = await _turn(aid2, fid2, STOP_LINE, Jev(stop=.95), fresh=False)
    assert fake.sent == [] and await _listed(aid2, fid2) == wcfi_signals.STOP, res2
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid2, ScheduledJob.kind == "gen_info"))).scalars().all()
    assert jobs == [], jobs


if __name__ == "__main__":
    _harness.run()
