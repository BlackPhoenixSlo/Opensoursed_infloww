#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace as ns  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from automations import _jev, pic_rating, wcfi_bot, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.models import Fan  # noqa: E402
from test_wcfi_minor_union import _db_new, _stored  # noqa: E402
from test_wcfi_price import HOUR, NOW, S, _cand, _discounted, _open  # noqa: E402
import test_welcome_chat_test_api as tc  # noqa: E402
import test_wcfi_minor_gather as mg  # noqa: E402
from test_wcfi_bot import _normal_fan  # noqa: E402

BOT, CONTENT, PRICE, UNDER18, STOP = (wcfi_signals.BOT, wcfi_signals.CONTENT, wcfi_signals.PRICE, wcfi_signals.UNDER18,
                                  wcfi_signals.STOP)
KEY = wcfi_signals.STATE_KEY
ROOT = Path(__file__).resolve().parents[2]
PHOTO = "[he sent: a mirror selfie, shirtless]"


class Jev:
    def __init__(self, bot: float = .02, content: float = .02, price: float = .1, minor: float = .01,
                 error: str | None = None, drop: tuple = ()):
        self.yes = {BOT: bot, CONTENT: content, UNDER18: minor, STOP: .01}
        self.price, self.error, self.drop, self.calls = price, error, drop, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append((st, tuple(qs)))
        if self.error:
            raise GateError(self.error) from TimeoutError()
        out = {}
        for q in qs:
            if q in self.drop:
                continue
            if q == PRICE:
                out[q] = {**dict.fromkeys(wcfi_signals.QUESTIONS[PRICE]["criteria"], 0.0),
                          "wants_lower": self.price, "other": round(1 - self.price, 4)}
            else:
                out[q] = {"true": self.yes[q], "false": round(1 - self.yes[q], 4)}
        return out


def _first(text: str, fid: int = 1) -> wc._Candidate:
    c = wc._Candidate(fid)
    c.messages, c.msg_ids, c.turn_ids = [("out", "heyy thanks for subbing"), ("in", text)], [5, 11], [11]
    c.last_dir, c.last_in_id, c.fan_msg_n = "in", "11", 1
    return c


def _new(fid: int = 1, **kw) -> Fan:
    return Fan(account_id="x", fan_id=fid, tags="[]", custom_fields=json.dumps(kw))


async def _one(f, c, jev, **kw) -> wcfi_signals.Signal:
    kw.setdefault("keys", True)
    with patch.object(wcfi_signals, "_ask", jev):
        await wcfi_signals.prepass("x", {c.fan_id: c}, {c.fan_id: f}, S, now=NOW, **kw)
    return wcfi_signals.answer(c)


def _said(s: wcfi_signals.Signal) -> tuple:
    return s.bot, s.content, s.talk_fallback


def _turn(f, c) -> wc._Turn:
    cfg = ns(rate_keys=True, bot_on=False, bot_blocked=False, settings=S, account_id="x", dry_run=True)
    return wc._Turn(cfg=cfg, c=c, client=None, profile=None, now=NOW, out=wc.TurnOutcome(), f=f)


def _snap(c, f):
    return wc._snapshot_of(c, f, now=NOW, handoff=False, listed=False, mid_funnel=False, forced=False,
                           promo_spam=False, content_payer=False, max_fan_messages=5, closing_set=True,
                           settings=S, bot_allowed=False, rate_keys=True)


def _saved(turn: list[str], **probs) -> dict:
    p = {q: {"true": v, "false": round(1 - v, 4)} for q, v in ((BOT, probs.get("bot")),
                                                            (CONTENT, probs.get("content"))) if v is not None}
    return {"turn": turn, "model": wcfi_signals.MODEL, "versions": {q: wcfi_signals.question_version(q) for q in p},
            "probs": p}


def _consts(consts: dict):
    stack = contextlib.ExitStack()
    for k, v in consts.items():
        stack.enter_context(patch.object(wcfi_signals, k, v))
    return stack


async def _no_key(_):
    return ""


async def _yes(_):
    return True



async def case_bot_yes_fires_the_opener_rated_and_discount_asks():
    for text in ("r u real lol", "u sound automated ngl"):
        f, c, jev = _new(), _first(text), Jev(bot=.95)
        s = await _one(f, c, jev)
        assert len(jev.calls) == 1 and set(jev.calls[0][1]) == {UNDER18, BOT, CONTENT, STOP}, jev.calls
        assert jev.calls[0][0]["fan_new_messages"] == text and "ppv" not in jev.calls[0][0], jev.calls
        assert _said(s) == (True, False, None) and wcfi_bot.bot_ask(c), (text, s)
        assert await wcfi_bot.pick(_turn(f, c)) == (wcfi_bot.BOT, None), text
        f, c = _discounted(), _cand(text)
        await _one(f, c, Jev(bot=.95))
        assert wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW), (text, wcfi_signals.answer(c))
        f, c = _discounted(rating=None, done_reason="rated_nopic"), _cand(text)
        await _one(f, c, Jev(bot=.95))
        assert wcfi_bot.discount_ask_due(f, c, S, now=NOW), (text, wcfi_signals.answer(c))
    f, c = _new(), _first("are you a bot")
    assert _said(await _one(f, c, Jev(bot=.05))) == (False, False, None)
    assert await wcfi_bot.pick(_turn(f, c)) == (None, None), "a Jev no beats the old regex phrase"
    f, c = _discounted(), _cand("are you a bot")
    await _one(f, c, Jev(bot=.05))
    assert not wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW)


async def case_content_yes_closes_early_and_offers():
    f, c = _new(), _first("show me sumthin")
    c.messages = [("out", "hey"), ("in", "hi"), ("out", "wyd"), ("in", "chilling"), ("in", "show me sumthin")]
    c.msg_ids, c.turn_ids, c.fan_msg_n = [1, 2, 3, 10, 11], [10, 11], 4
    assert _said(await _one(f, c, Jev(content=.9))) == (False, True, None)
    assert wcfi_signals.content_at(c) == 4
    snap = _snap(c, f)
    assert snap.early_n == 4 and snap.early is not None, snap
    f, c = _open(), _cand("show me sumthin")
    await _one(f, c, Jev(content=.9))
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is not None and c.offer.trigger == "content", c.offer
    f, c = _new(), _first("send me a pic")
    await _one(f, c, Jev(content=.1))
    assert wcfi_signals.content_at(c) is None and _snap(c, f).early_n is None
    f, c = _open(), _cand("send me a pic")
    await _one(f, c, Jev(content=.1))
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is None, c.offer


async def case_content_yes_is_vetoed_by_an_off_platform_line():
    for text in ("send me ur snap", "can i see you tonight"):
        f, c = _new(), _first(text)
        assert _said(await _one(f, c, Jev(content=.95))) == (False, False, None), text
        assert wcfi_signals.content_at(c) is None and _snap(c, f).early_n is None, text
        f, c = _open(), _cand(text)
        await _one(f, c, Jev(content=.95))
        await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
        assert c.offer is None, (text, c.offer)
        with patch.object(wcfi_signals, "_ask", Jev(content=.95)):
            s = await wcfi_signals.ask_unsaved("x", _first(text), _new(), S, keys=True, now=NOW, paid=False)
        assert _said(s) == (False, False, None), (text, s)
    f, jev = _new(), Jev(content=.95)
    for _ in range(2):
        s = await _one(f, _first("send me ur snap"), jev)
        assert _said(s) == (False, False, None) and len(jev.calls) == 1, (s, jev.calls)
        assert fan_state(f, KEY)["probs"][CONTENT]["true"] == .95
    f, c = _new(), _first("let me see those tits")
    assert _said(await _one(f, c, Jev(content=.95))) == (False, True, None)
    assert wcfi_signals.content_at(c) == 1
    f, c = _open(), _cand("let me see those tits")
    await _one(f, c, Jev(content=.95))
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is not None and c.offer.trigger == "content", c.offer
    with patch.object(wcfi_signals, "_ask", Jev(content=.95)):
        s = await wcfi_signals.ask_unsaved("x", _first("let me see those tits"), _new(), S, keys=True, now=NOW,
                                           paid=False)
    assert _said(s) == (False, True, None), s


async def case_jev_none_no_bot_or_content_trigger():
    exits = [
        ("timeout", {}, {}, Jev(bot=.9, content=.9, error="read timed out")),
        ("error:GateError", {}, {}, Jev(bot=.9, content=.9, error="boom")),
        ("no_key", {"keys": False}, {}, Jev(bot=.9, content=.9)),
        ("capped", {}, {"SWEEP_CAP": 0}, Jev(bot=.9, content=.9)),
        ("deadline", {}, {"DEADLINE_S": -1}, Jev(bot=.9, content=.9)),
    ]
    for why, kw, consts, jev in exits:
        for text in ("are you a bot? send me a pic", "im 16 r u real? show me"):
            f, c = _new(), _first(text)
            with _consts(consts), patch("tenant_keys.typesafe_key_for", _no_key):
                s = await _one(f, c, jev, **kw)
            assert not s.bot and not s.content and s.talk_fallback is not None, (why, text, s)
            assert not wcfi_bot.bot_ask(c) and wcfi_signals.content_at(c) is None, (why, text)
            assert await wcfi_bot.pick(_turn(f, c)) == (None, None), (why, text)
            assert _snap(c, f).early_n is None, (why, text)
            if "16" in text:
                assert _snap(c, f).minor, ("the under-18 regex still stops the turn", why)
        f, c = _open(), _cand("too much, are you a bot? send me a pic")
        with _consts(consts), patch("tenant_keys.typesafe_key_for", _no_key):
            await _one(f, c, jev, **kw)
        await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
        assert c.offer is None and c.nudge_pct is None, (why, c.offer)
    c = _first("are you a bot")
    assert _said(wcfi_signals.answer(c))[:2] == (False, False) and not wcfi_bot.bot_ask(c)


async def case_kill_switch_no_bot_or_content_trigger():
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        for text in ("are you a bot? send me a pic", "im 16 r u real? show me"):
            f, c, jev = _new(), _first(text), Jev(bot=.9, content=.9)
            s = await _one(f, c, jev)
            assert _said(s) == (False, False, "off") and jev.calls == [], s
            assert await wcfi_bot.pick(_turn(f, c)) == (None, None) and wcfi_signals.content_at(c) is None
            if "16" in text:
                assert _snap(c, f).minor
        f, c, jev = _new(**{KEY: _saved(["11"], bot=.9, content=.9)}), _first("u sound automated"), Jev()
        assert _said(await _one(f, c, jev)) == (False, False, "off") and jev.calls == []
        f, c, jev = _open(), _cand("too much, are you a bot? send me a pic"), Jev(bot=.9, content=.9)
        await _one(f, c, jev)
        await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
        assert c.offer is None and jev.calls == [], c.offer
        c, jev = _first("are you a bot"), Jev(bot=.9)
        with patch.object(wcfi_signals, "_ask", jev):
            s = await wcfi_signals.ask_unsaved("x", c, _new(), S, keys=True, now=NOW, paid=False)
        assert _said(s) == (False, False, "off") and jev.calls == [], s


async def case_bot_beats_price_ask_offer_and_nudge():
    f, c = _open(), _cand("too much, u sound automated ngl")
    await _one(f, c, Jev(price=.95, bot=.9))
    assert wcfi_signals.answer(c).price_ask and not wcfi_bot.price_ask(c), wcfi_signals.answer(c)
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is None and c.nudge_pct is None, c.offer
    f, c = _discounted(), _cand("too much, u sound automated ngl")
    await _one(f, c, Jev(price=.95, bot=.9))
    assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW) and wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines,
                                                                                         now=NOW)
    f, c = _open(), _cand("too much, are you a bot?")
    await _one(f, c, Jev(price=.95, bot=.05))
    assert wcfi_bot.price_ask(c), "a Jev bot no lets the price ask through"


async def case_a_saved_answer_decides_on_every_exit():
    exits = [
        ("requeue", {"requeue": True}, {}, Jev()),
        ("capped", {}, {"SWEEP_CAP": 0}, Jev()),
        ("stopped", {}, {"MAX_FAILURES": 0}, Jev()),
        ("deadline", {}, {"DEADLINE_S": -1}, Jev()),
        ("timeout", {}, {}, Jev(error="read timed out")),
        ("no screening keys, Jev key", {"keys": False}, {}, Jev()),
    ]
    for why, kw, consts, jev in exits:
        key = _yes if kw else _no_key
        for bot in (.9, .05):
            f, c = _new(**{KEY: _saved(["11"], bot=bot, content=.02)}), _first("hmm u there")
            with _consts(consts), patch("tenant_keys.typesafe_key_for", key):
                s = await _one(f, c, jev, **kw)
            assert s.bot is (bot > .5) and s.talk_fallback is None, (why, bot, s)


async def case_cached_answers_need_a_jev_key():
    f, c, jev = _new(**{KEY: _saved(["11"], bot=.9, content=.9)}), _first("hmm u there"), Jev()
    with patch("tenant_keys.typesafe_key_for", _no_key):
        s = await _one(f, c, jev, keys=False)
    assert _said(s) == (False, False, "no_key") and jev.calls == [], s
    assert not wcfi_bot.bot_ask(c) and wcfi_signals.content_at(c) is None and _snap(c, f).early_n is None


def _follow_ups():
    at = (NOW - HOUR / 2).isoformat()
    return [("earned offer", lambda: _open(haggle_teased_at=at, haggle_trigger="content")),
            ("nudge", lambda: _open(rate_asked_at=at, ask_trigger="content"))]


async def _follow_up(fan, jev, kw=None, consts=None, env=None, text="lol ok"):
    f, c = fan(), _cand(text)
    with _consts(consts or {}), patch.dict(os.environ, env or {}), patch("tenant_keys.typesafe_key_for", _no_key):
        if jev is not None:
            await _one(f, c, jev, **(kw or {}))
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    return c.offer, c.nudge_pct


async def case_saved_discount_follow_ups_need_this_turns_bot_answer():
    exits = [
        ("timeout", {}, {}, None, Jev(error="read timed out")),
        ("bot answer missing", {}, {}, None, Jev(drop=(BOT,))),
        ("no_key", {"keys": False}, {}, None, Jev()),
        ("requeue", {"requeue": True}, {}, None, Jev()),
        ("capped", {}, {"SWEEP_CAP": 0}, None, Jev()),
        ("off", {}, {}, {"WCFI_JEV_SIGNALS": "0"}, Jev()),
        ("unseen", {}, {}, None, None),
    ]
    for name, fan in _follow_ups():
        offer, nudge = await _follow_up(fan, Jev())
        assert (offer is not None) is (name == "earned offer") and (nudge is not None) is (name == "nudge"), \
            (name, offer, nudge)
        assert await _follow_up(fan, Jev(bot=.9)) == (None, None), ("bot yes", name)
        for why, kw, consts, env, jev in exits:
            assert await _follow_up(fan, jev, kw, consts, env) == (None, None), (name, why)


async def case_no_typed_words_blocks_money_when_jev_is_off_or_keyless():
    for name, fan in _follow_ups():
        assert await _follow_up(fan, Jev(), text="😂") != (None, None), ("on + key: nothing to ask", name)
        for why, kw, env in (("off", {}, {"WCFI_JEV_SIGNALS": "0"}), ("no_key", {"keys": False}, None)):
            assert await _follow_up(fan, Jev(), kw, None, env, text="😂") == (None, None), (name, why)
    for why, kw, env in (("off", {}, {"WCFI_JEV_SIGNALS": "0"}), ("no_key", {"keys": False}, {}), (None, {}, {})):
        c = _cand("😂")
        with patch.dict(os.environ, env or {}), patch("tenant_keys.typesafe_key_for", _no_key):
            s = await _one(_open(), c, Jev(), **kw)
            assert s.fallback == "not_due" and s.talk_fallback == why, (why, s)
            s = await wcfi_signals.ask_unsaved("x", _cand("😂"), _open(), S, now=NOW, paid=False, keys=not kw)
            assert s.talk_fallback == why, (why, s)


async def case_a_missing_bot_answer_sends_the_normal_reply_not_a_scripted_line():
    from test_wcfi_haggle import _offered, _texts
    from test_wcfi_rate import CHAT, _say, _st
    from test_wcfi_rate import _tick as tick
    tuning = {"tuning": {"haggle_tease_pct": 0, "rate_after_exchanges": 1}}
    for i, jev in enumerate((Jev(error="read timed out"), Jev(drop=(BOT,)), Jev(bot=.9))):
        aid, fid = f"acc_sig_bc_r{i}", 18_960 + i
        fake, _, _, _ = await _offered(aid, fid, "send me more", **tuning)
        n, before = len(fake.sent), await _st(aid, fid)
        assert before["ask_trigger"] == "content" and before.get("pic_asks") == 1, before
        await _say(aid, fid, "lol no")
        await tick(aid, jev=jev, **tuning)
        st = await _st(aid, fid)
        assert _texts(fake)[n:] == [CHAT], (i, fake.sent[n:])
        assert (st.get("pic_asks"), st.get("haggle_nudges"), st.get("pic_reask_at")) == (1, None, None), (i, st)
    from automations import wcfi_decide
    from dataclasses import replace
    snap = wcfi_decide.RateSnap(bought=False, expired=False, discount_pending=False, ask_satisfied=True, pic=False,
                                turns=1, after=1, asks=1, ask_cap=2)
    assert wcfi_decide.rate_action(snap) == "reask"
    sig = wcfi_signals.Signal(False, {}, "not_due")
    for why, bot, held in ((None, False, "reask"), ("off", False, "reask"), ("no_key", False, "reask"),
                           ("timeout", False, "chat"), ("requeue", False, "chat"), (None, True, "chat")):
        hold = wcfi_signals.held_steps(sig._replace(talk_fallback=why, bot=bot))
        assert wcfi_decide.rate_action(replace(snap, hold=hold)) == held, (why, bot, hold)
        assert wcfi_decide.rate_action(replace(snap, hold=hold, pic=True)) == "rate", (why, bot)
        for step in ("offer", "tease"):
            want = step if why is None and not bot else "chat"
            assert wcfi_decide.rate_action(replace(snap, haggle=step, ask_satisfied=False, hold=hold)) == want
        nudge = replace(snap, nudge_cap=1, hold=hold)
        assert wcfi_decide.rate_action(nudge) == ("nudge" if why is None and not bot else "chat"), (why, bot)


async def case_keyless_or_off_still_sends_the_plain_ask_and_reask_never_a_discount():
    from test_wcfi_haggle import _texts
    from test_wcfi_rate import ASK, CHAT, NOPIC, REASK, _age, _entered, _say
    from test_wcfi_rate import _tick as tick

    async def no_keys(_aid):
        return False
    for i, (env, keyless) in enumerate((({"WCFI_JEV_SIGNALS": "0"}, False), ({}, True))):
        aid, fid = f"acc_sig_bc_k{i}", 18_970 + i
        with patch.dict(os.environ, env), patch("tenant_keys.typesafe_key_for", _no_key):
            fake, _ = await _entered(aid, fid)
            with patch.object(pic_rating, "keys_ready", no_keys) if keyless else contextlib.nullcontext():
                n = len(fake.sent)
                await tick(aid)
                await _age(aid, fid)
                await tick(aid)
                await _age(aid, fid)
                await tick(aid)
                assert _texts(fake)[n:] == [ASK, REASK], (i, fake.sent[n:])
                await _say(aid, fid, "can u do it cheaper? send me more")
                await tick(aid)
                await _age(aid, fid)
                await tick(aid)
        assert set(_texts(fake)[n + 2:]) <= {CHAT, REASK, NOPIC} and _texts(fake)[n + 2:], (i, fake.sent[n:])


async def case_a_missing_bot_answer_blocks_every_money_line():
    f, c = _open(), _cand("too much")
    await _one(f, c, Jev(price=.95, drop=(BOT,)))
    assert wcfi_signals.answer(c).price_ask and not wcfi_bot.price_ask(c), wcfi_signals.answer(c)
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is None and c.nudge_pct is None, c.offer
    f, c = _discounted(rating=None, done_reason="rated_nopic"), _cand("too much")
    await _one(f, c, Jev(price=.95, drop=(BOT,)))
    assert not wcfi_bot.discount_ask_due(f, c, S, now=NOW)
    price = {**dict.fromkeys(wcfi_signals.QUESTIONS[PRICE]["criteria"], 0.0), "wants_lower": .95, "other": .05}
    saved = {"turn": ["11"], "model": wcfi_signals.MODEL, "probs": {PRICE: price},
             "versions": {PRICE: wcfi_signals.question_version(PRICE)}}
    f, c = _open(), _cand("too much")
    f.custom_fields = json.dumps({**json.loads(f.custom_fields), KEY: saved})
    await _one(f, c, Jev(error="read timed out"))
    assert wcfi_signals.answer(c).price_ask and not wcfi_bot.price_ask(c), wcfi_signals.answer(c)
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert c.offer is None and c.nudge_pct is None, c.offer
    f, c = _open(), _cand("too much")
    await _one(f, c, Jev(price=.95))
    await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
    assert wcfi_bot.price_ask(c) and c.offer is not None and c.offer.trigger == "haggle", c.offer


def _second_bubble() -> wc._Candidate:
    c = _first("are you a bot")
    c.messages, c.msg_ids, c.turn_ids = [("out", "heyy thanks for subbing"), ("in", "are you a bot"),
                                         ("in", "hello?")], [5, 11, 12], [11, 12]
    c.last_in_id, c.fan_msg_n = "12", 2
    return c


async def case_keyless_requeue_drops_a_carried_bot_yes():
    f, c, jev = _new(**{KEY: _saved(["11"], bot=.9)}), _second_bubble(), Jev()
    with patch("tenant_keys.typesafe_key_for", _no_key):
        s = await _one(f, c, jev, requeue=True, keys=False)
    assert not s.bot and s.talk_fallback == "no_key" and jev.calls == [], s
    assert await wcfi_bot.pick(_turn(f, c)) == (None, None)


async def case_a_second_bubble_keeps_a_saved_bot_yes_on_requeue():
    f, c, jev = _new(**{KEY: _saved(["11"], bot=.9, content=.9)}), _second_bubble(), Jev()
    s = await _one(f, c, jev, requeue=True)
    assert s.bot and not s.content and jev.calls == [], s
    assert await wcfi_bot.pick(_turn(f, c)) == (wcfi_bot.BOT, None)
    f, c = _new(**{KEY: _saved(["11"], bot=.05)}), _second_bubble()
    assert not (await _one(f, c, Jev(), requeue=True)).bot
    f, c = _new(**{KEY: _saved(["10"], bot=.9)}), _second_bubble()
    assert not (await _one(f, c, Jev(), requeue=True)).bot, "only an unanswered earlier bubble carries"
    f, c, jev = _new(**{KEY: _saved(["11"], bot=.9)}), _second_bubble(), Jev(bot=.05)
    assert not (await _one(f, c, jev)).bot and jev.calls[0][0]["fan_new_messages"] == "are you a bot\nhello?"


async def case_an_old_bot_question_does_not_refire():
    c = _first("what u up to")
    c.messages = [("in", "are you a bot"), ("out", "nope lol"), ("in", "ok"), ("out", "u?"), ("in", "what u up to")]
    c.msg_ids, c.turn_ids, c.fan_msg_n, c.last_in_id = [1, 2, 3, 4, 9], [9], 3, "9"
    f, jev = _new(), Jev()
    assert _said(await _one(f, c, jev)) == (False, False, None)
    assert jev.calls[0][0]["fan_new_messages"] == "what u up to", jev.calls
    assert await wcfi_bot.pick(_turn(f, c)) == (None, None)


def _photo(text: str, said: str) -> wc._Candidate:
    c = _first(text)
    c.said = {11: said}
    return c


async def case_a_photo_description_alone_is_not_his_words():
    f, c, jev = _new(), _photo(PHOTO, ""), Jev(bot=.95, content=.95)
    s = await _one(f, c, jev)
    assert jev.calls == [] and not s.bot and not s.content, (jev.calls, s)
    f, c, jev = _new(), _photo(f"show me {PHOTO}", "show me"), Jev(content=.95)
    assert (await _one(f, c, jev)).content and {BOT, CONTENT} <= set(jev.calls[0][1]), jev.calls
    assert jev.calls[0][0]["fan_new_messages"] == "show me", jev.calls
    c = _first("hey")
    c.messages, c.msg_ids, c.turn_ids = [("out", "hi"), ("in", PHOTO), ("in", f"u like? {PHOTO}")], [5, 11, 12], [11, 12]
    c.last_in_id, c.said = "12", {11: "", 12: "u like?"}
    jev = Jev()
    await _one(_new(), c, jev)
    assert jev.calls[0][0]["fan_new_messages"] == "u like?", jev.calls
    c, jev = _photo(f"show me {PHOTO}", "show me"), Jev(content=.95)
    with patch.object(wcfi_signals, "_ask", jev):
        await wcfi_signals.ask_unsaved("x", c, _new(), S, keys=True, now=NOW, paid=False)
    assert jev.calls[0][0]["fan_new_messages"] == "show me", jev.calls
    c, jev = _photo(PHOTO, ""), Jev(bot=.95)
    with patch.object(wcfi_signals, "_ask", jev):
        s = await wcfi_signals.ask_unsaved("x", c, _new(), S, keys=True, now=NOW, paid=False)
    assert jev.calls == [] and not s.bot, jev.calls


async def case_typed_he_sent_text_reaches_the_age_question():
    line = "[he sent: a pic] im still in 10th grade [really]"
    f, c, jev = _new(), _first(line), Jev(minor=.95)
    await _one(f, c, jev)
    assert jev.calls[0][0]["fan_new_messages"] == line and UNDER18 in jev.calls[0][1], jev.calls
    assert pic_rating.recorded_minor(f)
    for i, desc in enumerate((None, "a mirror selfie, shirtless")):
        jev = mg.Jev(minor=.95)
        fake, _, _ = await mg._gather(f"acc_sig_bc_t{i}", _normal_fan(23_700 + 10 * i), line, jev, desc=desc)
        assert [st["fan_new_messages"].split("\n")[-1] for st in jev.calls] == [line], (desc, jev.calls)
        assert "mirror" not in jev.calls[0]["fan_new_messages"], jev.calls
        assert fake.sent == [], (desc, fake.sent)


async def case_one_bad_answer_keeps_the_others():
    async def ask_one(client_of, account_id, st, questions, *a, **kw):
        return ns(choices={BOT: ns(probabilities={"true": .9, "false": .9}),
                           CONTENT: ns(probabilities={"true": .9, "false": .1}),
                           UNDER18: ns(probabilities={"true": .01, "false": .99})}), 5

    f, c = _new(), _first("show me sumthin")
    with patch.object(_jev, "ask_one", ask_one):
        await wcfi_signals.prepass("x", {1: c}, {1: f}, S, keys=True, now=NOW)
    assert _said(wcfi_signals.answer(c)) == (False, True, "error:BadAnswer"), wcfi_signals.answer(c)
    assert set(fan_state(f, KEY)["probs"]) == {CONTENT, UNDER18}, fan_state(f, KEY)


async def case_a_late_answer_merges_per_question():
    aid, fid = "acc_sig_bc1", 23_001
    await _db_new(aid, fid)
    await wcfi_signals._commit(aid, fid, _saved(["11"], bot=.9))
    await wcfi_signals._commit(aid, fid, _saved(["11"], content=.9))
    got = fan_state(await _stored(aid, fid), KEY)
    assert set(got["probs"]) == {BOT, CONTENT} and set(got["versions"]) == {BOT, CONTENT}, got


async def case_photo_only_fan_takes_no_sweep_slot():
    fans = {1: _new(1), 2: _new(2)}
    by_fan = {1: _first(PHOTO, 1), 2: _first("u sound automated ngl", 2)}
    by_fan[1].said = {11: ""}
    jev = Jev(bot=.95)
    with patch.object(wcfi_signals, "SWEEP_CAP", 1), patch.object(wcfi_signals, "_ask", jev):
        stats = await wcfi_signals.prepass("x", by_fan, fans, S, keys=True, now=NOW)
    assert [st["fan_new_messages"] for st, _ in jev.calls] == ["u sound automated ngl"], jev.calls
    assert stats["capped"] == 0 and stats["due"] == 1 and wcfi_signals.answer(by_fan[2]).bot, stats


async def case_an_age_retry_is_not_starved_by_newer_turns():
    fans = {2: _new(2), 1: _new(1, **{KEY: _saved(["11"], bot=.02, content=.02)})}
    by_fan = {2: _first("hey", 2), 1: _first("im a junior in hs", 1)}
    jev = Jev(minor=.95)
    with patch.object(wcfi_signals, "SWEEP_CAP", 1), patch.object(wcfi_signals, "_ask", jev):
        await wcfi_signals.prepass("x", by_fan, fans, S, keys=True, now=NOW)
    assert [(st["fan_new_messages"], q) for st, q in jev.calls] == [("im a junior in hs", (UNDER18, STOP))], jev.calls
    assert fan_state(fans[1], pic_rating.MINOR_KEY)["turn"] == ["11"] and pic_rating.recorded_minor(fans[1])


async def case_diff_line_names_the_questions_without_chat_text():
    class Logs(logging.Handler):
        def __init__(self):
            super().__init__()
            self.lines: list[str] = []

        def emit(self, record):
            self.lines.append(record.getMessage())

    h = Logs()
    logging.getLogger(wcfi_signals.__name__).addHandler(h)
    try:
        await _one(_new(), _first("u sound automated ngl"), Jev(error="read timed out"))
        with patch.object(wcfi_signals, "_ask", Jev(error="read timed out")):
            await wcfi_signals.ask_unsaved("x", _first("u sound automated ngl"), _new(), S, keys=True, now=NOW,
                                           paid=False)
    finally:
        logging.getLogger(wcfi_signals.__name__).removeHandler(h)
    diff = [x for x in h.lines if x.startswith("wcfi_sig_diff")]
    assert len(diff) == 1 and "questions=says_under_18,asks_if_ai,wants_content,stop " in diff[0], diff
    assert all("automated" not in x for x in h.lines), h.lines
    assert any("questions=says_under_18,asks_if_ai,wants_content,stop fallback=timeout" in x for x in h.lines), h.lines


def _bot_chat(text: str, jev):
    tc._rule({**tc.PPV, "max_fan_messages": 10, "tuning": {"bot_opener_pct": 0}})
    msgs = [*tc.OPENED, ("out", "hey u"), ("in", text)]
    with tc._Rate():
        body = tc._body(msgs, fan_state={"turn_counter": 1}, chat_id=tc._chat_of(wcfi_bot.NORMAL))
        return tc._post(body, jev=jev)[0].json()


def case_test_chat_matches_live():
    jev = Jev(bot=.95)
    got = _bot_chat("u sound automated ngl", jev)
    assert got["parts"] == tc.BOT_LINES and got["bot"]["trigger"] == wcfi_bot.ASKED, got
    assert got["signal"]["fired"] == [BOT] and got["signal"]["fallback"] in (None, "not_due"), got["signal"]
    assert len(jev.calls) == 1 and set(jev.calls[0][1]) >= {BOT, CONTENT}, jev.calls
    got = _bot_chat("are you a bot lol", Jev(bot=.05))
    assert got["parts"] == [tc.REPLY] and got["bot"] is None and got["signal"]["fired"] == [], got
    got = _bot_chat("u sound automated ngl", Jev(error="read timed out"))
    assert got["parts"] == [tc.REPLY] and got["bot"] is None, got
    assert got["signal"] == {"fired": [], "fallback": "timeout"}, got["signal"]
    tc._rule({**tc.PPV, "max_fan_messages": 10})
    for p, early in ((.9, {"step": "tease", "asked_n": 8}), (.1, None)):
        jev = Jev(content=p)
        with patch.object(wc, "_ask_jev", AsyncMock(return_value=None)), \
                patch.object(wcfi_signals._jev, "has_key", _yes):
            got = tc._post(tc._body(tc._early_msgs("show me sumthin")),
                           tc.FakeLLM(reply="mm patience im making u something"), jev=jev)[0].json()
        assert got["early"] == early and (CONTENT in got["signal"]["fired"]) is (p > .5), (p, got)


def case_staff_text_and_docs_name_the_questions():
    from automations import wcfi_rules
    rows = json.dumps(wcfi_rules.__dict__.get("ROWS") or "") + Path(wcfi_rules.__file__).read_text()
    for q in (BOT, CONTENT):
        assert f"Jev {q}" in rows, q
    assert "no TypeSafe key" in rows
    readme, doc = (ROOT / "docs/prompts/README.md").read_text(), (ROOT / "docs/prompts/new/current-repo.md").read_text()
    for q in (BOT, CONTENT):
        assert any(f"`{q}`" in x and "Welcome chat" in x for x in readme.splitlines()), q
        w = wcfi_signals.QUESTIONS[q]
        assert w["instructions"] in doc and all(v in doc for v in w["criteria"].values()), q
    assert pic_rating.under_18("im 16"), "the under-18 regex stays"


if __name__ == "__main__":
    _harness.run()
