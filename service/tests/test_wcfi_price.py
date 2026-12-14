#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace as ns  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import _jev, _text_jev, pic_rating, wcfi_bot, wcfi_offers, wcfi_price, wcfi_rate, wcfi_settings  # noqa: E402
from automations import wcfi_decide, wcfi_personal_ask, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from _wcfi_price_jev import talk  # noqa: E402
from db.models import Blacklist, Fan, Message  # noqa: E402
from db.engine import get_session  # noqa: E402
from test_wcfi_bot import DISC_SENT, _closed_and_discounted, _jev_stubbed, _ppvs, _say  # noqa: E402
from test_wcfi_bot import _tick as _bot_tick  # noqa: E402
from test_wcfi_haggle import OFFER, _offered  # noqa: E402
from test_wcfi_haggle import _tick as _haggle_tick  # noqa: E402
from test_wcfi_rate import _entered, _st  # noqa: E402
from test_wcfi_rate import _say as _rate_say  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0)
CLOSE = {"price_cents": 9500, "media_ids": [501, 502], "bundle": {"photos": 4, "videos": 2}}
REC = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": "2026-12-10T11:00:00"}
S = wcfi_settings.Settings.from_steps({"tuning": {"haggle_tease_pct": 0, "second_discount_when": "ask"}})
HOUR = timedelta(hours=1)
STALE = wcfi_rate.TTL + HOUR
PRICE = wcfi_signals.PRICE


class Jev:
    def __init__(self, p: float = .9, rest: str = "other", error: str | None = None):
        self.p, self.rest, self.error, self.calls = p, rest, error, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append(st)
        if self.error:
            raise GateError(self.error)
        probs = dict.fromkeys(wcfi_signals.QUESTIONS[PRICE]["criteria"], 0.0)
        probs.update({self.rest: round(1 - self.p, 4), "wants_lower": self.p})
        return {PRICE: probs, wcfi_signals.UNDER18: {"true": 0.0, "false": 1.0}, **talk(st, qs)}

    @property
    def price(self) -> list[dict]:
        return [x for x in self.calls if "ppv" in x]


def _fan(rate: dict, close=CLOSE, fid: int = 1) -> Fan:
    f = Fan(account_id="x", fan_id=fid, tags="[]")
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: rate, wcfi_bot.STATE_KEY: {},
                                  **({wcfi_offers.STATE_KEY: close} if close else {})})
    f.gather_close_at = NOW - HOUR
    return f


def _open(**kw) -> Fan:
    return _fan({"close_at": (NOW - HOUR).isoformat(), **kw})


def _discounted(**kw) -> Fan:
    return _fan({"rating": REC, "close_at": (NOW - 2 * HOUR).isoformat(), "done_at": (NOW - HOUR).isoformat(),
                 "discount_at": (NOW - HOUR).isoformat(), **kw})


def _cand(text: str, *, fid: int = 1) -> wc._Candidate:
    c = wc._Candidate(fid)
    c.messages = [("in", "hey"), ("out", "a lil gift 😘"), ("in", text)]
    c.msg_ids, c.turn_ids = [1, 2, 11], [11]
    c.last_dir, c.last_in_id = "in", "11"
    return c


async def _signal(f, c, jev: Jev, **kw) -> wcfi_signals.Signal:
    kw.setdefault("keys", True)
    with patch.object(wcfi_signals, "_ask", jev):
        await wcfi_signals.prepass("x", {c.fan_id: c}, {c.fan_id: f}, S, now=NOW, **kw)
    return wcfi_signals.answer(c)


async def _offer(f, c) -> wcfi_rate.AskOffer | None:
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    return c.offer


def _haggle(o) -> bool:
    return o is not None and o.trigger == "haggle"


async def case_owner_phrases_fire_and_no_regex_hit_or_veto_overrides_the_answer():
    rows = [
        ("can I get it lil lowwer", .75, "other", True),
        ("omg sooo much", .65, "other", True),
        ("at the bar", .46, "other", True),
        ("just under", .45, "other", False),
        ("i dont need a discount", .9, "other", True),
        ("thanks for the discount", .9, "other", True),
        ("any cheaper?", .2, "other", False),
        ("gimme for 3$", .1, "asks_price", False),
    ]
    for text, p, rest, want in rows:
        f, c, jev = _open(), _cand(text), Jev(p, rest)
        sig = await _signal(f, c, jev)
        assert len(jev.calls) == 1 and sig.fallback is None, (text, jev.calls, sig)
        assert _haggle(await _offer(f, c)) is want, (text, c.offer)
        assert wcfi_bot.price_ask(c) is want, text
    f, c = _open(), _cand("can I get it lil lowwer")
    await _signal(f, c, Jev(.75))
    assert (await _offer(f, c)).lines[0] == wcfi_settings.HAGGLE_NO_AMOUNT


async def case_refusal_how_much_and_missing_answer_send_nothing():
    rows = [
        ("refusal", "i dont need a discount", Jev(.05, "refuses_or_accepts"), {}),
        ("thanks", "thanks for the discount", Jev(.05, "refuses_or_accepts"), {}),
        ("how much", "how much is it", Jev(.1, "asks_price"), {}),
        ("other cost", "gas is sooo much rn", Jev(.1, "other_cost"), {}),
        ("unclear", "hmm", Jev(.3, "other"), {}),
        ("jev down", "can I get it lil lowwer", Jev(error="read timed out"), {}),
        ("no key", "omg sooo much", Jev(), {"keys": False}),
        ("requeue", "omg sooo much", Jev(), {"requeue": True}),
    ]
    for why, text, jev, kw in rows:
        for f in (_open(), _discounted()):
            c = _cand(text)
            await _signal(f, c, jev, **kw)
            assert not _haggle(await _offer(f, c)), (why, c.offer)
            assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW), why
            assert not wcfi_bot.rated_lane(f, c, S, allowed=False, keys=True, now=NOW), why
    f, c = _open(), _cand("omg sooo much")
    assert c.signal is None and not _haggle(await _offer(f, c))


async def case_missing_answer_or_outage_on_a_price_phrase_sends_nothing():
    text = "any cheaper?"
    missing = [
        ("requeue", _open, {"requeue": True}, None),
        ("capped", _open, {}, patch.object(wcfi_signals, "SWEEP_CAP", 0)),
        ("deadline", _open, {}, patch.object(wcfi_signals, "DEADLINE_S", -1)),
        ("not_due", lambda: _discounted(discount_at=(NOW - STALE).isoformat()), {}, None),
        ("not_due", lambda: _fan({"close_at": (NOW - STALE).isoformat()}), {}, None),
    ]
    for why, make, kw, ctx in missing:
        f, c = make(), _cand(text)
        with ctx or patch.dict(os.environ, {}):
            sig = await _signal(f, c, Jev(), **kw)
        assert sig[:3] == (False, {}, why), (why, sig)
        assert not _haggle(await _offer(f, c)), (why, c.offer)
        assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW) and not wcfi_bot.price_ask(c), why
    f, c = _discounted(discount_at=(NOW - STALE).isoformat()), _cand(text)
    assert wcfi_signals.answer(c)[:3] == (False, {}, "unseen") and not wcfi_bot.discount_ask_due(f, c, S, now=NOW)
    outage = [
        ("no_key", Jev(), {"keys": False}, None),
        ("error:GateError", Jev(error="boom"), {}, None),
        ("stopped", Jev(), {}, patch.object(wcfi_signals, "MAX_FAILURES", 0)),
    ]
    for why, jev, kw, ctx in outage:
        f, c = _open(), _cand(text)
        with ctx or patch.dict(os.environ, {}):
            sig = await _signal(f, c, jev, **kw)
        assert sig[:3] == (False, {}, why) and not _haggle(await _offer(f, c)), (why, sig, c.offer)
        f, c = _discounted(), _cand(text)
        with ctx or patch.dict(os.environ, {}):
            await _signal(f, c, jev, **kw)
        assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW), why


def _asked(**kw) -> Fan:
    return _open(rate_asked_at=(NOW - HOUR).isoformat(), **kw)


async def case_nudge_window_turn_reads_the_price_answer():
    text = "any cheaper?"
    for p, want in ((.9, 60), (.1, None)):
        f, c, jev = _asked(), _cand(text), Jev(p)
        sig = await _signal(f, c, jev)
        await _offer(f, c)
        assert len(jev.calls) == 1 and sig.fallback is None and c.nudge_pct == want, (p, sig, c.nudge_pct)
        assert jev.calls[0]["ppv"] == "locked bundle of photos and videos, price $95, not bought", jev.calls
    missing = [
        ("requeue", _asked, {"requeue": True}, None),
        ("capped", _asked, {}, patch.object(wcfi_signals, "SWEEP_CAP", 0)),
        ("deadline", _asked, {}, patch.object(wcfi_signals, "DEADLINE_S", -1)),
        ("not_due", lambda: _asked(close_at=(NOW - STALE).isoformat()), {}, None),
        ("not_due", lambda: _asked(rating=REC), {}, None),
    ]
    for why, make, kw, ctx in missing:
        f, c = make(), _cand(text)
        with ctx or patch.dict(os.environ, {}):
            sig = await _signal(f, c, Jev(), **kw)
        await _offer(f, c)
        assert sig[:3] == (False, {}, why) and c.nudge_pct is None, (why, sig, c.nudge_pct)
    f, c = _asked(), _cand(text)
    await _offer(f, c)
    assert wcfi_signals.answer(c)[:3] == (False, {}, "unseen") and c.nudge_pct is None
    outage = [
        ("no_key", Jev(), {"keys": False}, None),
        ("error:GateError", Jev(error="boom"), {}, None),
        ("stopped", Jev(), {}, patch.object(wcfi_signals, "MAX_FAILURES", 0)),
        ("off", Jev(), {}, patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"})),
    ]
    for why, jev, kw, ctx in outage:
        f, c = _asked(), _cand(text)
        with ctx or patch.dict(os.environ, {}):
            sig = await _signal(f, c, jev, **kw)
        await _offer(f, c)
        assert sig[:3] == (False, {}, why) and c.nudge_pct is None, (why, sig, c.nudge_pct)
    f, c, jev = _asked(ask_trigger="haggle"), _cand("lol no"), Jev(.9)
    sig = await _signal(f, c, jev)
    await _offer(f, c)
    assert jev.price == [] and sig.fallback == "not_due" and c.nudge_pct == 60, (sig, c.nudge_pct)


async def case_used_up_nudges_spend_no_jev_call():
    nopic_off = wcfi_settings.Settings.from_steps({"tuning": {"haggle_tease_pct": 0, "rate_nopic_asks": 0}})
    rows = [("nudges used", {"haggle_nudges": 2}, S, False),
            ("nopic asks used", {"haggle_nudges": 1}, S, False),
            ("one nudge left", {"haggle_nudges": 1}, nopic_off, True)]
    for why, kw, settings, due in rows:
        f, c, jev = _asked(**kw), _cand("any cheaper?"), Jev(.9)
        with patch.object(wcfi_signals, "_ask", jev):
            await wcfi_signals.prepass("x", {1: c}, {1: f}, settings, keys=True, now=NOW)
        sig = wcfi_signals.answer(c)
        assert (len(jev.price) == 1 and sig.fallback is None) if due else \
            (jev.price == [] and sig[:3] == (False, {}, "not_due")), (why, sig, jev.calls)
        snap = wcfi_rate.snap_for_fan(f, None, now=NOW, content_payer=False, on=True, after=99,
                                      nudge_cap=settings.haggle_max_nudges, ask_cap=settings.rate_nopic_asks)
        assert (wcfi_decide.rate_action(snap) == "nudge") is due, (why, snap)


async def case_bot_question_beats_price_ask():
    f, c = _open(), _cand("too much, are you a bot?")
    sig = await _signal(f, c, Jev(.95))
    assert sig.price_ask and not wcfi_bot.price_ask(c) and await _offer(f, c) is None, sig
    f, c = _discounted(), _cand("too much, are you a bot?")
    sig = await _signal(f, c, Jev(.95))
    assert sig.price_ask and not wcfi_bot.discount_ask_due(f, c, S, now=NOW), sig
    assert wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW)


async def case_after_the_first_discount_the_answer_fires_the_package_ask():
    f, c, jev = _discounted(), _cand("can I get it lil lowwer"), Jev(.75)
    assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW)
    await _signal(f, c, jev)
    assert wcfi_bot.discount_ask_due(f, c, S, now=NOW)
    assert wcfi_bot.rated_lane(f, c, S, allowed=False, keys=True, now=NOW)
    assert jev.calls[0]["ppv"] == "locked bundle of photos and videos at 60% off, price $38, not bought", jev.calls
    f, c = _discounted(), _cand("any cheaper?")
    await _signal(f, c, Jev(.1))
    assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW)


async def case_kill_switch_sends_no_price_line():
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        for text, want in (("any cheaper?", False), ("omg sooo much", False), ("gimme for 3$ are you a bot", False)):
            f, c, jev = _open(), _cand(text), Jev(.99)
            sig = await _signal(f, c, jev)
            assert jev.calls == [] and sig.fallback == "off", (text, sig)
            assert _haggle(await _offer(f, c)) is want, text
            f, c = _discounted(), _cand(text)
            await _signal(f, c, jev)
            assert wcfi_bot.discount_ask_due(f, c, S, now=NOW) is want and jev.calls == [], text


def case_discount_amount_is_a_plain_amount_over_the_turn():
    rows = [("i only have $20 lol", "$20"), ("gimme for 3$", "3$"), ("can u do it for 5 bucks", "5 bucks"),
            ("can i get 80% off", None), ("50% off or $10?", "$10"), ("omg sooo much", None), ("hey", None),
            ("I paid $5 last time. What about $10?", "$10"), ("$10 or 20% off?", "$10")]
    for text, want in rows:
        assert wcfi_bot.discount_amount([("in", text)]) == want, (text, wcfi_bot.discount_amount([("in", text)]))
    assert wcfi_bot.discount_amount([("in", "omg sooo much"), ("in", "i have 20 bucks")]) == "20 bucks"
    assert wcfi_bot.discount_amount([("in", "$5?"), ("out", "lol"), ("in", "pls")]) is None


async def case_jev_confirmed_turn_quotes_his_amount():
    rows = [("omg sooo much i only have $20", "$20 no 😂"),
            ("I paid $5 last time. What about $10?", "$10 no 😂"),
            ("was $20 last time, $95 now??", wcfi_settings.HAGGLE_NO_AMOUNT),
            ("$120 is crazy", wcfi_settings.HAGGLE_NO_AMOUNT)]
    for text, want in rows:
        f, c = _open(), _cand(text)
        await _signal(f, c, Jev(.8))
        assert (await _offer(f, c)).lines[0] == want, (text, c.offer)


def case_legacy_price_noul_and_veto_are_gone():
    for name in ("probe", "_ask", "_seen", "enabled", "QUESTION", "due"):
        assert not hasattr(wcfi_price, name), name
    for name in ("price_vetoed", "haggle_due"):
        assert not hasattr(wcfi_bot, name), name
    assert "price_ask" not in wc._Candidate.__slots__
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["git", "grep", "-nE", "price_vetoed|WCFI_PRICE_JEV", "--", "service", ":!service/tests"],
                         cwd=root, capture_output=True, text=True).stdout
    assert out == "", out


def _texts(fake) -> list[str]:
    return [t for _, t, _ in fake.sent]


async def case_live_sooo_much_after_the_closing_ppv_gets_the_haggle_offer():
    jev = Jev(.65)
    with patch.object(wcfi_signals, "_ask", jev):
        fake, fakes, n, llm = await _offered("acc_price1", 19_101, "omg sooo much", jev=None)
    assert _texts(fake)[n:] == [wcfi_settings.HAGGLE_NO_AMOUNT, OFFER[1]] and len(fakes.llm) == llm, fake.sent[n:]
    assert len(jev.price) == 1 and jev.price[0]["ppv"].endswith("price $15, not bought"), jev.calls


async def case_blacklisted_fan_spends_no_jev_call():
    aid, fid = "acc_price3", 19_103
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        s.add(Blacklist(fan_id=fid))
    n, jev = len(fake.sent), Jev(.65)
    with patch.object(wcfi_signals, "_ask", jev):
        await _rate_say(aid, fid, "omg sooo much")
        await _haggle_tick(aid, jev=None)
    assert _texts(fake)[n:] == [] and jev.calls == [], (fake.sent[n:], jev.calls)


async def case_bought_before_the_send_blocks_the_offer():
    aid, fid = "acc_price4", 19_104
    fake, _ = await _entered(aid, fid)
    close_id = int((await _st(aid, fid))["close_msg_id"])
    real, jev = wc._hold_turn, Jev(.9)

    async def bought_while_typing(t, delay, quiet, stop=None):
        async with get_session() as s:
            (await s.get(Message, (aid, fid, close_id))).is_paid = True
        return await real(t, delay, quiet, stop)
    n = len(fake.sent)
    with patch.object(wc, "_hold_turn", bought_while_typing), patch.object(wcfi_signals, "_ask", jev):
        await _rate_say(aid, fid, "omg sooo much")
        await _haggle_tick(aid, jev=None)
    assert len(jev.calls) == 1, jev.calls
    assert fake.sent[n:] == [] and not (await _st(aid, fid)).get("rate_asked_at"), fake.sent[n:]


@_jev_stubbed
async def case_live_lowwer_after_the_discount_ppv_gets_the_package_ask():
    aid, fid = "acc_price2", 19_102
    fake, fakes = await _closed_and_discounted(aid, fid)
    jev = Jev(error="read timed out")
    with patch.object(wcfi_signals, "_ask", jev):
        n = len(fake.sent)
        await _say(aid, fid, "can I get it lil lowwer")
        await _bot_tick(aid, jev=None)
        assert _texts(fake)[n:] == [] and len(jev.calls) == 1, (fake.sent[n:], jev.calls)
    jev = Jev(.75)
    with patch.object(wcfi_signals, "_ask", jev):
        await _say(aid, fid, "pls lowwer")
        await _bot_tick(aid, jev=None)
        await _bot_tick(aid, jev=None)
    assert _texts(fake)[n:] == DISC_SENT and len(_ppvs(fake)) == 2 and len(jev.calls) == 1, (fake.sent[n:], jev.calls)


def _ask_one_counter(seen: list):
    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if "reply_kind" not in questions:
            seen.append(sorted(questions))
        probs = {"wants_lower": .9, "refuses_or_accepts": 0.0, "asks_price": 0.0, "other_cost": 0.0, "other": .1}
        no = ns(probabilities={"true": .01, "false": .99})
        return ns(choices={PRICE: ns(probabilities=probs),
                           **dict.fromkeys((wcfi_signals.UNDER18, *wcfi_signals.TALK, wcfi_signals.STOP), no)}), 5
    return ask_one


def _price_calls(seen: list) -> list:
    lazy = ([wcfi_bot.FORBIDS_AI], [wcfi_personal_ask.SCENE])
    minor = {wcfi_signals.UNDER18, *wcfi_signals.TALK, wcfi_signals.STOP}
    assert all(set(q) <= minor for q in seen if PRICE not in q and q not in lazy), seen
    return [q for q in seen if PRICE in q]


async def case_wired_sweep_counts_jev_calls_under_both_switch_values():
    seen: list = []
    with patch.object(_jev, "ask_one", _ask_one_counter(seen)):
        fake, _, n, _ = await _offered("acc_price5", 19_105, "omg sooo much", jev=None)
        await _haggle_tick("acc_price5", jev=None)
        assert _texts(fake)[n:] == [wcfi_settings.HAGGLE_NO_AMOUNT, OFFER[1]], fake.sent[n:]
        assert _price_calls(seen) == [sorted([PRICE, wcfi_signals.UNDER18, *wcfi_signals.TALK, wcfi_signals.STOP])], seen
        before = len(seen)
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
            fake, _, n, _ = await _offered("acc_price6", 19_106, "omg sooo much", jev=None)
            assert OFFER[1] not in _texts(fake)[n:], fake.sent[n:]
            fake, _, n, _ = await _offered("acc_price7", 19_107, "any cheaper?", jev=None)
            assert OFFER[1] not in _texts(fake)[n:], fake.sent[n:]
    assert len(seen) == before, seen


async def case_wired_sweep_asks_the_scene_where_the_offer_is_sent():
    aid, fid, job = "acc_price_scene", 19_120, "i write code for a living"
    seen: list = []
    base = _ask_one_counter(seen)
    scene = {k: 0.0 for k in wcfi_personal_ask.SCENE_Q["criteria"]} | {"coder": 1.0}

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wcfi_personal_ask.SCENE in questions:
            seen.append(dict(st))
            return ns(choices={wcfi_personal_ask.SCENE: ns(probabilities=scene)}), 5
        if wcfi_bot.FORBIDS_AI in questions:
            return ns(nouls={wcfi_bot.FORBIDS_AI: ns(noul=0.0)}), 5
        return await base(client_of, account_id, st, questions, model, timeout_s, error, headers)
    with patch.object(_jev, "ask_one", ask_one):
        fake, _ = await _entered(aid, fid)
        async with get_session() as s:
            (await s.get(Fan, (aid, fid))).occupation = job
        n = len(fake.sent)
        await _rate_say(aid, fid, "omg sooo much")
        await _haggle_tick(aid, jev=None)
    want = wcfi_personal_ask.PIC_OFFER.replace("{scene}", "in front of ur mac with a claude session open")
    assert _texts(fake)[n:] == [wcfi_settings.HAGGLE_NO_AMOUNT, want.replace("{pct}", "60")], (fake.sent[n:], seen)
    assert seen.count({wcfi_personal_ask.SCENE_FIELD: job}) == 1, seen


async def case_two_fans_one_job_in_one_sweep_both_get_the_jev_scene():
    aid, fids, job = "acc_price_scene2", (19_121, 19_122), "i write code for a living"
    seen: list = []
    base = _ask_one_counter(seen)
    scene = {k: 0.0 for k in wcfi_personal_ask.SCENE_Q["criteria"]} | {"coder": 1.0}

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wcfi_personal_ask.SCENE in questions:
            seen.append(dict(st))
            return ns(choices={wcfi_personal_ask.SCENE: ns(probabilities=scene)}), 5
        if wcfi_bot.FORBIDS_AI in questions:
            return ns(nouls={wcfi_bot.FORBIDS_AI: ns(noul=0.0)}), 5
        return await base(client_of, account_id, st, questions, model, timeout_s, error, headers)
    _text_jev._cache.clear()
    with patch.object(_jev, "ask_one", ask_one):
        for fid in fids:
            fake, _ = await _entered(aid, fid)
        async with get_session() as s:
            for fid in fids:
                (await s.get(Fan, (aid, fid))).occupation = job
        n = len(fake.sent)
        for fid in fids:
            await _rate_say(aid, fid, "omg sooo much")
        await _haggle_tick(aid, jev=None)
    want = wcfi_personal_ask.PIC_OFFER.replace("{scene}", "in front of ur mac with a claude session open")
    for fid in fids:
        got = [t for chat, t, _ in fake.sent[n:] if chat == fid]
        assert got == [wcfi_settings.HAGGLE_NO_AMOUNT, want.replace("{pct}", "60")], (fid, fake.sent[n:], seen)
    assert seen.count({wcfi_personal_ask.SCENE_FIELD: job}) == 1, seen


async def case_wired_sweep_asks_the_scene_where_the_plain_rate_ask_is_sent():
    aid, fid, job = "acc_price_scene3", 19_123, "i write code for a living"
    seen: list = []
    scene = {k: 0.0 for k in wcfi_personal_ask.SCENE_Q["criteria"]} | {"coder": 1.0}

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wcfi_personal_ask.SCENE not in questions:
            raise error("no TypeSafe key (test)")
        seen.append(dict(st))
        return ns(choices={wcfi_personal_ask.SCENE: ns(probabilities=scene)}), 5
    _text_jev._cache.clear()
    with patch.object(_jev, "ask_one", ask_one):
        fake, _ = await _entered(aid, fid)
        async with get_session() as s:
            (await s.get(Fan, (aid, fid))).occupation = job
        n = len(fake.sent)
        for words in ("thanks babe", "what are u doing"):
            await _rate_say(aid, fid, words)
            await _haggle_tick(aid, jev=None)
    want = wcfi_personal_ask.RATE_ASK.replace("{scene}", "in front of ur mac with a claude session open")
    assert _texts(fake)[n:][-1] == want and want not in _texts(fake)[n:-1], (fake.sent[n:], seen)
    assert seen == [{wcfi_personal_ask.SCENE_FIELD: job}], seen


def case_docs_name_the_signal_path():
    root = Path(__file__).resolve().parents[2] / "docs/prompts"
    lines = (root / "README.md").read_text().splitlines()
    row = next(line for line in lines if line.startswith("| NEW-190 "))
    for part in ("wcfi_signals.answer", "NEW-193", "DISCOUNT_ASK_LINES", "HAGGLE_OFFER_LINES", "WCFI_JEV_SIGNALS"):
        assert part in row, (part, row)
    assert "WCFI_PRICE_JEV" not in row and "Noul" not in row and "0.60" not in row, row
    assert "not due, settle requeue, cap, deadline, unseen" in row and "nudge_pct(sig=)" in row, row
    sig = next(line for line in lines if line.startswith("| NEW-193 "))
    assert "Gates do not read it yet" not in sig, sig
    doc = (root / "new/current-repo.md").read_text()
    assert "WCFI_PRICE_JEV" not in doc and "price_vetoed" not in doc


if __name__ == "__main__":
    _harness.run()
