#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from types import SimpleNamespace as ns  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import pic_rating, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from _wcfi_price_jev import talk  # noqa: E402
from _gc_fixtures import _seed_account  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message  # noqa: E402
from test_wcfi_price import NOW, S, _open  # noqa: E402
from test_wcfi_rate import _entered, _say, _st  # noqa: E402
from test_wcfi_haggle import _tick as _haggle_tick  # noqa: E402
import test_welcome_chat_test_api as tc  # noqa: E402

UNDER18 = wcfi_signals.UNDER18
MINOR = pic_rating.MINOR_KEY
V18 = {UNDER18: wcfi_signals.question_version(UNDER18)}
MISSED = ("im a junior in hs", "still in 10th grade", "my mom says i cant til im 18")


def _priced_yes(a) -> bool:
    return a.price_ask and a.fallback is None and a.probs[PRICE] == YES

class Jev:
    def __init__(self, minor: float = .95, price: float = .1, error: str | None = None):
        self.minor, self.price, self.error, self.calls = minor, price, error, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append(st)
        if self.error:
            raise GateError(self.error) from TimeoutError()
        probs = dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0)
        out = {UNDER18: {"true": self.minor, "false": round(1 - self.minor, 4)}, **talk(st, qs)}
        if "ppv" in st:
            out[wcfi_signals.PRICE] = {**probs, "wants_lower": self.price, "other": round(1 - self.price, 4)}
        return out


def _first(text: str, fid: int = 1) -> wc._Candidate:
    c = wc._Candidate(fid)
    c.messages, c.msg_ids, c.turn_ids = [("in", text)], [11], [11]
    c.last_dir, c.last_in_id = "in", "11"
    return c


def _new(aid: str = "x", fid: int = 1, **kw) -> Fan:
    return Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=json.dumps(kw))


async def _db_new(aid: str, fid: int) -> Fan:
    await _seed_account(aid)
    async with get_session() as s:
        s.add(_new(aid, fid))
        await s.commit()
    return _new(aid, fid)


async def _stored(aid: str, fid: int) -> Fan:
    async with get_session() as s:
        return await s.get(Fan, (aid, fid))


async def _sweep(aid: str, f, c, jev: Jev, **kw):
    kw.setdefault("keys", True)
    with patch.object(wcfi_signals, "_ask", jev):
        return await wcfi_signals.prepass(aid, {c.fan_id: c}, {c.fan_id: f}, S, now=NOW, **kw)


def case_the_regex_misses_these_lines():
    for text in MISSED:
        assert not pic_rating.under_18(text), text


async def case_jev_only_flag_saved_at_once_from_his_first_message():
    for i, text in enumerate(MISSED):
        aid, fid = f"acc_minor_u{i}", 21_001 + i
        f, c, jev = await _db_new(aid, fid), _first(text, fid), Jev()
        await _sweep(aid, f, c, jev)
        assert len(jev.calls) == 1 and "ppv" not in jev.calls[0], jev.calls
        assert jev.calls[0]["fan_new_messages"] == text, jev.calls
        db = await _stored(aid, fid)
        flag = fan_state(db, MINOR)
        assert flag and flag["turn"] == ["11"] and text not in json.dumps(flag), flag
        assert fan_state(f, MINOR) == flag, (fan_state(f, MINOR), flag)
        assert pic_rating.recorded_minor(db) and pic_rating.said_minor(db, text), text
        assert wcfi_signals.answer(c)[:3] == (False, {}, "not_due"), wcfi_signals.answer(c)
        await _sweep(aid, db, _first(text, fid), jev)
        assert len(jev.calls) == 1, "a flagged fan is not asked again"


async def case_bar_is_087():
    assert wcfi_signals.THRESHOLDS[wcfi_signals.MINOR_BAR] == 0.87
    for i, (p, flags) in enumerate(((0.869, False), (0.87, True), (0.95, True))):
        aid, fid = f"acc_minor_b{i}", 21_051 + i
        f = await _db_new(aid, fid)
        await _sweep(aid, f, _first(MISSED[0], fid), Jev(minor=p))
        db = await _stored(aid, fid)
        assert bool(fan_state(db, MINOR)) is flags and pic_rating.recorded_minor(db) is flags, p
        assert bool(fan_state(f, MINOR)) is flags, p
        assert pic_rating.said_minor(db, "im 16"), p


async def case_jev_flag_blocks_the_discount_offer():
    aid, fid = "acc_minor_e1", 21_101
    fake, _ = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "gimme for 3$")
    jev = Jev(minor=.95, price=.9)
    with patch.object(wcfi_signals, "_ask", jev):
        await _haggle_tick(aid, jev=None)
    assert fake.sent[n:] == [], fake.sent[n:]
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    db = await _stored(aid, fid)
    assert fan_state(db, MINOR) and pic_rating.flagged(db) and not pic_rating.under_18("gimme for 3$")


async def case_jev_no_never_clears_a_flag():
    f, jev = _new(), Jev(minor=.01)
    await _sweep("x", f, _first("im 16"), jev)
    assert len(jev.calls) == 1 and fan_state(f, MINOR) == {}
    assert pic_rating.said_minor(f, "im 16"), "regex flag survives a Jev no"
    aid, fid = "acc_minor_n1", 21_201
    await _db_new(aid, fid)
    async with get_session() as s:
        db = await s.get(Fan, (aid, fid))
        db.custom_fields = json.dumps({MINOR: {"turn": ["5"], "p": .9}})
        await s.commit()
    saved = {"turn": ["11"], "model": wcfi_signals.MODEL, "versions": V18,
             "probs": {UNDER18: {"true": .01, "false": .99}}}
    await wcfi_signals._commit(aid, fid, saved)
    db = await _stored(aid, fid)
    assert fan_state(db, MINOR) == {"turn": ["5"], "p": .9} and pic_rating.recorded_minor(db)
    jev = Jev(minor=.01)
    await _sweep(aid, db, _first("hey", fid), jev)
    assert jev.calls == [] and pic_rating.recorded_minor(db)
    assert pic_rating.recorded_minor(ns(his_age="16")) and not pic_rating.recorded_minor(ns(his_age="31"))


async def case_older_turn_save_still_adds_the_flag():
    aid, fid = "acc_minor_o1", 21_301
    await _db_new(aid, fid)
    newer = {"turn": ["12"], "model": wcfi_signals.MODEL, "versions": V18,
             "probs": {UNDER18: {"true": .01, "false": .99}}}
    await wcfi_signals._commit(aid, fid, newer)
    await wcfi_signals._commit(aid, fid, {**newer, "turn": ["11"], "probs": {UNDER18: {"true": .99, "false": .01}}})
    db = await _stored(aid, fid)
    assert fan_state(db, wcfi_signals.STATE_KEY)["turn"] == ["12"] and fan_state(db, MINOR)


async def case_outage_or_switch_off_is_regex_only():
    for kw, env in (({}, "1"), ({"keys": False}, "1"), ({}, "0")):
        f, jev = _new(), Jev(error="read timed out")
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env}):
            await _sweep("x", f, _first(MISSED[0]), jev, **kw)
        assert fan_state(f, MINOR) == {} and not pic_rating.said_minor(f, MISSED[0]), (kw, env)
        assert pic_rating.said_minor(f, "im 16"), (kw, env)


async def case_rides_in_the_price_call():
    f, c, jev = _open(), _first("too much"), Jev(minor=.95, price=.9)
    c.messages, c.msg_ids = [("in", "hey"), ("out", "a lil gift 😘"), ("in", "too much")], [1, 2, 11]
    await _sweep("x", f, c, jev)
    assert len(jev.calls) == 1 and "ppv" in jev.calls[0], jev.calls
    assert set(fan_state(f, wcfi_signals.STATE_KEY)["versions"]) == {wcfi_signals.PRICE, UNDER18, *wcfi_signals.TALK}
    assert fan_state(f, MINOR) and wcfi_signals.answer(c).price_ask


def case_nothing_due_without_his_words():
    out = _first("hey")
    out.last_dir = "out"
    paused = _new()
    paused.automation_paused_until = NOW.replace(year=2027)
    rows = (("her turn", _new(), out, {}), ("emoji only", _new(), _first("😂🔥"), {}),
            ("no fan row", None, _first("im a junior"), {}), ("blocked", _new(), _first("im a junior"), {"blocked": True}),
            ("paused", paused, _first("im a junior"), {}), ("already flagged", _new(**{MINOR: {"p": 1}}),
                                                             _first("im a junior"), {}))
    for why, f, c, kw in rows:
        assert not wcfi_signals.minor_due(f, c, now=NOW, **kw), why
    assert wcfi_signals.minor_due(_new(), _first("im a junior"), now=NOW)


def case_photo_description_alone_is_not_his_words():
    c = _first("[he sent: a 16 year old boy in a school uniform]")
    c.said = {11: ""}
    assert not wcfi_signals.minor_due(_new(), c, now=NOW)
    with patch.object(wcfi_signals.log, "info") as info:
        wcfi_signals._diff("x", c, None, 0, "timeout", (UNDER18,))
    assert info.call_args.args[6] is False, info.call_args


def _snap_minor(c, f) -> bool:
    return wc._snapshot_of(c, f, now=NOW, handoff=False, listed=True, graduation_listed=True, mid_funnel=False,
                           forced=False, promo_spam=False, content_payer=False, max_fan_messages=30,
                           closing_set=False, settings=S, bot_allowed=False, rate_keys=True).minor


def case_snapshot_minor_is_typed_words_or_the_saved_jev_flag():
    pic = _first("[he sent: a 16 year old boy in a school uniform]")
    pic.said = {11: ""}
    jev_only = _first(MISSED[0])
    rows = (("photo description", pic, _new(), False), ("typed age", _first("im 16"), _new(), True),
            ("jev flag, regex misses", jev_only, _new(**{MINOR: {"turn": ["11"], "p": .9}}), True),
            ("no flag, regex misses", jev_only, _new(), False))
    for why, c, f, want in rows:
        assert _snap_minor(c, f) is want, why


def _priced(fid: int, text: str = "too much") -> wc._Candidate:
    c = _first(text, fid)
    c.messages, c.msg_ids = [("in", "hey"), ("out", "a lil gift 😘"), ("in", text)], [1, 2, 11]
    return c


async def case_price_fans_go_first_past_many_under18_only_fans():
    n = wcfi_signals.SWEEP_CAP + 2
    fans = {i: _new(fid=i) for i in range(1, n + 1)}
    by_fan = {i: _first("hey there", i) for i in fans}
    fans[99], by_fan[99] = _open(), _priced(99)
    jev = Jev(minor=.01, price=.9)
    with patch.object(wcfi_signals, "_ask", jev):
        stats = await wcfi_signals.prepass("x", by_fan, fans, S, keys=True, now=NOW)
    assert "ppv" in jev.calls[0] and wcfi_signals.answer(by_fan[99])[:3] == (True, fan_state(fans[99], wcfi_signals.STATE_KEY)[
        "probs"], None), wcfi_signals.answer(by_fan[99])
    assert len(jev.calls) == wcfi_signals.SWEEP_CAP and stats["capped"] == 3, stats

    class Flaky(Jev):
        async def __call__(self, st, account_id, qs=()):
            self.calls.append(st)
            if "ppv" not in st:
                raise GateError("read timed out") from TimeoutError()
            return await Jev(minor=.01, price=.9).__call__(st, account_id, qs)

    fans = {i: _new(fid=i) for i in range(1, 5)}
    by_fan = {i: _first("hey there", i) for i in fans}
    fans[99], by_fan[99] = _open(), _priced(99)
    jev = Flaky()
    with patch.object(wcfi_signals, "_ask", jev):
        stats = await wcfi_signals.prepass("x", by_fan, fans, S, keys=True, now=NOW)
    assert wcfi_signals.answer(by_fan[99]).fallback is None and wcfi_signals.answer(by_fan[99]).price_ask, stats
    assert stats["stopped"] == 1 and stats["failed"] == 3, stats


async def case_inflight_age_only_answer_never_stands_in_for_price():
    started, calls = asyncio.Event(), []

    async def ask(st, account_id, qs=()):
        calls.append(st)
        if "ppv" not in st:
            started.set()
            await asyncio.sleep(0.2)
        return await Jev(minor=.01, price=.9)(st, account_id, qs)

    age, price = _priced(7), _priced(7)
    with patch.object(wcfi_signals, "_ask", ask):
        first = asyncio.create_task(wcfi_signals.prepass("x", {7: age}, {7: _new(fid=7)}, S, keys=True, now=NOW))
        await asyncio.wait_for(started.wait(), 2)
        await wcfi_signals.prepass("x", {7: price}, {7: _open()}, S, keys=True, now=NOW)
        await first
    assert [("ppv" in st) for st in calls] == [False, True], calls
    assert wcfi_signals.answer(price).price_ask and wcfi_signals.answer(price).fallback is None
    assert wcfi_signals.answer(age)[:3] == (False, {}, "not_due"), wcfi_signals.answer(age)


async def case_under18_needs_only_the_jev_key():
    async def key(_):
        return "k"

    async def none(_):
        return ""

    f, c, jev = _new(), _first(MISSED[0]), Jev()
    with patch("tenant_keys.typesafe_key_for", key):
        await _sweep("x", f, c, jev, keys=False)
    assert len(jev.calls) == 1 and "ppv" not in jev.calls[0] and fan_state(f, MINOR), jev.calls
    f, c, jev = _open(), _priced(1), Jev(minor=.95, price=.9)
    with patch("tenant_keys.typesafe_key_for", key):
        await _sweep("x", f, c, jev, keys=False)
        await _sweep("x", f, _priced(1), jev, keys=False)
    assert len(jev.calls) == 1 and "ppv" not in jev.calls[0] and fan_state(f, MINOR), jev.calls
    assert wcfi_signals.answer(c)[:3] == (False, {}, "no_key"), wcfi_signals.answer(c)
    f, jev = _new(), Jev()
    with patch("tenant_keys.typesafe_key_for", none):
        await _sweep("x", f, _first(MISSED[0]), jev, keys=False)
    assert jev.calls == [] and fan_state(f, MINOR) == {}
    f, c, jev = _new(), _first(MISSED[0]), Jev()
    with patch("tenant_keys.typesafe_key_for", key), patch.object(wcfi_signals, "_ask", jev):
        await wcfi_signals.ask_unsaved("x", c, f, S, keys=False, now=NOW, paid=False)
    assert len(jev.calls) == 1 and fan_state(f, MINOR), jev.calls


class DbDown(Exception):
    pass


async def case_failed_flag_save_is_retried_then_left_for_the_next_sweep():
    real, n = wcfi_signals._commit, {"left": 1}

    async def once(*a):
        if n["left"]:
            n["left"] -= 1
            raise DbDown()
        return await real(*a)

    async def never(*a):
        raise DbDown()

    aid, fid = "acc_minor_r1", 21_601
    f = await _db_new(aid, fid)
    with patch.object(wcfi_signals, "_commit", once):
        await _sweep(aid, f, _first(MISSED[0], fid), Jev())
    assert fan_state(await _stored(aid, fid), MINOR), "a failed flag save is retried"
    aid, fid = "acc_minor_r2", 21_602
    f, jev = await _db_new(aid, fid), Jev()
    with patch.object(wcfi_signals, "_commit", never):
        await _sweep(aid, f, _first(MISSED[0], fid), jev)
    assert len(jev.calls) == 1 and fan_state(f, MINOR) and fan_state(f, wcfi_signals.STATE_KEY) == {}
    db = await _stored(aid, fid)
    assert not fan_state(db, MINOR) and fan_state(db, wcfi_signals.STATE_KEY) == {}
    later, no = _first("ok whatever", fid), Jev(minor=.01)
    later.messages, later.msg_ids, later.turn_ids = [("in", MISSED[0]), ("in", "ok whatever")], [11, 12], [11, 12]
    await _sweep(aid, db, later, no)
    db = await _stored(aid, fid)
    assert no.calls == [] and fan_state(db, MINOR)["turn"] == ["11"], "next sweep saves the first yes, asks nothing"
    assert pic_rating.recorded_minor(db)


async def case_rating_write_and_signal_save_keep_each_others_keys():
    aid, fid = "acc_minor_l1", 21_701
    await _db_new(aid, fid)
    real, rating = wcfi_signals.get_session, []

    class Racing:
        def __init__(self, s):
            self._s = s

        async def get(self, *a, **k):
            fan = await self._s.get(*a, **k)
            if not rating:
                rating.append(asyncio.create_task(
                    pic_rating.update_state(aid, fid, {pic_rating.STATE_KEY: {"rated_at": "r"}})))
                await asyncio.sleep(0.3)
            return fan

        def __getattr__(self, name):
            return getattr(self._s, name)

    @asynccontextmanager
    async def session():
        async with real() as s:
            yield Racing(s)

    saved = {"turn": ["11"], "model": wcfi_signals.MODEL, "versions": V18,
             "probs": {UNDER18: {"true": .99, "false": .01}}}
    with patch.object(wcfi_signals, "get_session", session):
        await wcfi_signals._commit(aid, fid, saved)
    await asyncio.wait_for(rating[0], 10)
    db = await _stored(aid, fid)
    assert fan_state(db, pic_rating.STATE_KEY).get("rated_at") == "r", db.custom_fields
    assert fan_state(db, MINOR) and fan_state(db, wcfi_signals.STATE_KEY)["turn"] == ["11"], db.custom_fields


async def case_sticker_state_write_keeps_a_flag_saved_meanwhile():
    from automations import fan_state as fs
    aid, fid = "acc_minor_l2", 21_702
    await _db_new(aid, fid)
    real, flag = fs.get_session, []
    saved = {"turn": ["11"], "model": wcfi_signals.MODEL, "versions": V18,
             "probs": {UNDER18: {"true": .99, "false": .01}}}

    class Racing:
        def __init__(self, s):
            self._s = s

        async def _race(self):
            if not flag:
                flag.append(asyncio.create_task(wcfi_signals._commit(aid, fid, saved)))
                await asyncio.sleep(0.3)

        async def execute(self, stmt, *a, **k):
            out = await self._s.execute(stmt, *a, **k)
            if stmt.is_select:
                await self._race()
            return out

        async def get(self, *a, **k):
            out = await self._s.get(*a, **k)
            await self._race()
            return out

        def __getattr__(self, name):
            return getattr(self._s, name)

    @asynccontextmanager
    async def session():
        async with real() as s:
            yield Racing(s)

    with patch.object(fs, "get_session", session):
        await fs.set_fan_state(aid, fid, wc.GIF_KEY, {"n": 1})
    await asyncio.wait_for(flag[0], 10)
    db = await _stored(aid, fid)
    assert fan_state(db, MINOR) and pic_rating.recorded_minor(db), db.custom_fields
    assert fan_state(db, wc.GIF_KEY) == {"n": 1}, db.custom_fields


async def case_set_fan_state_locks_through_the_one_helper():
    from automations import fan_state as fs
    assert pic_rating.locked_fan is fs.locked_fan
    aid, fid = "acc_minor_l3", 21_703
    await _db_new(aid, fid)
    real, seen = fs.locked_fan, []

    async def spy(s, a, f):
        seen.append((a, f))
        return await real(s, a, f)

    with patch.object(fs, "locked_fan", spy):
        await fs.set_fan_state(aid, fid, wc.GIF_KEY, {"n": 1})
    assert seen == [(aid, fid)] and fan_state(await _stored(aid, fid), wc.GIF_KEY) == {"n": 1}


def _yes(turn: str = "11") -> dict:
    return {"turn": [turn], "model": wcfi_signals.MODEL, "versions": V18,
            "probs": {UNDER18: {"true": .99, "false": .01}}}


async def _drain(aid: str, fans: dict | None = None):
    return await wcfi_signals.prepass(aid, {}, fans or {}, S, keys=True, now=NOW)


async def case_overlapping_sweeps_skip_an_entry_the_other_saved():
    aid = "acc_minor_s1"
    for fid in (21_951, 21_952):
        await _db_new(aid, fid)
        wcfi_signals._unsaved[(aid, fid)] = _yes()
    real = wcfi_signals._commit

    async def other_sweep_saves_b(a, fid, saved):
        if wcfi_signals._unsaved.pop((aid, 21_952), None):
            await real(a, 21_952, _yes())
        return await real(a, fid, saved)

    with patch.object(wcfi_signals, "_commit", other_sweep_saves_b):
        await _drain(aid)
    assert not [k for k in wcfi_signals._unsaved if k[0] == aid]
    for fid in (21_951, 21_952):
        assert fan_state(await _stored(aid, fid), MINOR), fid


async def case_flag_kept_while_the_fan_row_is_gone():
    aid, fid = "acc_minor_g1", 21_961
    await _seed_account(aid)
    wcfi_signals._unsaved[(aid, fid)] = _yes()
    await _drain(aid)
    assert (aid, fid) in wcfi_signals._unsaved, "no row to save into: keep the yes"
    async with get_session() as s:
        s.add(_new(aid, fid))
        await s.commit()
    await _drain(aid)
    assert (aid, fid) not in wcfi_signals._unsaved and fan_state(await _stored(aid, fid), MINOR)


async def case_saved_price_no_decides_when_the_retry_times_out():
    f, c = _open(), _priced(1, "any cheaper?")
    no = dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0)
    put_fan_state(f, wcfi_signals.STATE_KEY, {
        "turn": ["11"], "model": wcfi_signals.MODEL, "versions": {wcfi_signals.PRICE: "3620c9a9e886"},
        "probs": {wcfi_signals.PRICE: {**no, "other": 1.0}}})
    jev = Jev(error="read timed out")
    await _sweep("x", f, c, jev)
    assert len(jev.calls) == 1 and "ppv" not in jev.calls[0], "only age still due on this turn"
    assert not wcfi_signals.answer(c).price_ask, wcfi_signals.answer(c)


async def case_probabilities_that_are_not_a_distribution_are_bad():
    from automations import _jev
    assert wcfi_signals._valid(ns(choices={UNDER18: ns(probabilities={"true": .95, "false": .05})}), UNDER18)
    for bad in ({"true": 0, "false": 0}, {"true": .9, "false": .9}):
        assert wcfi_signals._valid(ns(choices={UNDER18: ns(probabilities=bad)}), UNDER18) is None, bad

    async def ask_one(*a, **kw):
        return ns(choices={UNDER18: ns(probabilities={"true": 0, "false": 0})}), 5

    f = _new()
    with patch.object(_jev, "ask_one", ask_one):
        stats = await wcfi_signals.prepass("x", {1: _first(MISSED[0])}, {1: f}, S, keys=True, now=NOW)
    assert stats["failed"] == 1 and fan_state(f, wcfi_signals.STATE_KEY) == {}, (stats, f.custom_fields)


async def case_unsaved_backlog_is_capped_and_inside_the_deadline():
    async def never(*a):
        raise DbDown()

    aid, cap = "acc_minor_k1", wcfi_signals.UNSAVED_CAP
    fids = list(range(22_001, 22_001 + cap + 2))
    with patch.object(wcfi_signals, "_commit", never), patch.object(wcfi_signals, "_ask", Jev()):
        await wcfi_signals.prepass(aid, {i: _first(MISSED[0], i) for i in fids}, {i: _new(aid, i) for i in fids}, S,
                                   keys=True, now=NOW)
    kept = [k[1] for k in wcfi_signals._unsaved if k[0] == aid]
    assert kept == fids[-cap:], kept
    aid, fid, seen = "acc_minor_k2", 22_101, []

    async def spy(*a):
        seen.append(a)

    wcfi_signals._unsaved[(aid, fid)] = _yes()
    f = _new(aid, fid)
    with patch.object(wcfi_signals, "DEADLINE_S", 0.0), patch.object(wcfi_signals, "_commit", spy):
        await _drain(aid, {fid: f})
    assert seen == [] and fan_state(f, MINOR) and (aid, fid) in wcfi_signals._unsaved
    wcfi_signals._unsaved.pop((aid, fid))


async def case_late_age_only_answer_keeps_the_price_answer_saved():
    aid, fid = "acc_minor_c4", 21_901
    await _db_new(aid, fid)
    started, calls = asyncio.Event(), []

    async def ask(st, account_id, qs=()):
        calls.append(st)
        if "ppv" not in st:
            started.set()
            await asyncio.sleep(0.2)
        return await Jev(minor=.01, price=.9)(st, account_id, qs)

    def priced() -> Fan:
        f = _open()
        f.account_id, f.fan_id = aid, fid
        return f

    with patch.object(wcfi_signals, "_ask", ask):
        first = asyncio.create_task(wcfi_signals.prepass(aid, {fid: _priced(fid)}, {fid: _new(aid, fid)}, S, keys=True,
                                                         now=NOW))
        await asyncio.wait_for(started.wait(), 2)
        await wcfi_signals.prepass(aid, {fid: _priced(fid)}, {fid: priced()}, S, keys=True, now=NOW)
        await first
    assert [("ppv" in st) for st in calls] == [False, True], calls
    got = fan_state(await _stored(aid, fid), wcfi_signals.STATE_KEY)
    assert set(got["versions"]) == {wcfi_signals.PRICE, UNDER18, *wcfi_signals.TALK} and got["probs"][wcfi_signals.PRICE]["wants_lower"] == .9, got
    again = _priced(fid)
    with patch.object(wcfi_signals, "_ask", ask):
        await wcfi_signals.prepass(aid, {fid: again}, {fid: priced()}, S, keys=True, now=NOW)
    assert len(calls) == 2 and wcfi_signals.answer(again).price_ask and wcfi_signals.answer(again).fallback is None


async def case_each_question_is_kept_when_the_other_answer_is_bad():
    from automations import _jev
    price = dict.fromkeys(wcfi_signals.QUESTIONS[wcfi_signals.PRICE]["criteria"], 0.0)
    yes, cheaper = {"true": .95, "false": .05}, {**price, "wants_lower": .9, "other": .1}

    def answering(choices):
        async def ask_one(*a, **kw):
            return ns(choices={k: ns(probabilities=v) for k, v in choices.items()}), 5
        return ask_one

    rows = (("bad price, age yes", {wcfi_signals.PRICE: {"wants_lower": .9}, UNDER18: yes}, MISSED[0]),
            ("price yes, no age choice", {wcfi_signals.PRICE: cheaper}, "omg sooo much"))
    for why, choices, text in rows:
        f, c = _open(), _priced(1, text)
        with patch.object(_jev, "ask_one", answering(choices)):
            stats = await wcfi_signals.prepass("x", {1: c}, {1: f}, S, keys=True, now=NOW)
        got, a = fan_state(f, wcfi_signals.STATE_KEY), wcfi_signals.answer(c)
        assert stats["ok"] == 1 and stats["failed"] == 0, (why, stats)
        if UNDER18 in choices:
            assert fan_state(f, MINOR) and list(got["versions"]) == [UNDER18], (why, got)
            assert a[:3] == (False, {}, "error:BadAnswer"), (why, a)
        else:
            assert a.price_ask and a.fallback is None and list(got["versions"]) == [wcfi_signals.PRICE], (why, a, got)


PRICE = wcfi_signals.PRICE
YES = {**dict.fromkeys(wcfi_signals.QUESTIONS[PRICE]["criteria"], 0.0), "wants_lower": .9, "other": .1}
MAINS = {"turn": ["11"], "due": [PRICE], "model": wcfi_signals.MODEL, "version": "3620c9a9e886", "probs": {PRICE: YES}}


async def _no_key(_):
    return ""


async def _a_key(_):
    return "k"


async def case_mains_saved_price_yes_decides_on_every_fallback():
    rows = (("requeue", {"requeue": True}, None, 0), ("capped", {}, patch.object(wcfi_signals, "SWEEP_CAP", 0), 0),
            ("deadline", {}, patch.object(wcfi_signals, "DEADLINE_S", -1), 0),
            ("stopped", {}, patch.object(wcfi_signals, "MAX_FAILURES", 0), 0), ("timeout", {}, None, 1),
            ("no screening keys", {"keys": False}, patch("tenant_keys.typesafe_key_for", _no_key), 0))
    for why, kw, ctx, calls in rows:
        f, c = _open(), _priced(1, "omg sooo much")
        put_fan_state(f, wcfi_signals.STATE_KEY, MAINS)
        jev = Jev(minor=.01, error="read timed out" if why == "timeout" else None)
        with ctx or contextlib.nullcontext():
            await _sweep("x", f, c, jev, **kw)
        assert _priced_yes(wcfi_signals.answer(c)), (why, wcfi_signals.answer(c))
        assert len(jev.calls) == calls and not any("ppv" in st for st in jev.calls), (why, jev.calls)


async def case_price_only_record_decides_and_asks_only_under18():
    aid, fid = "acc_minor_v1", 21_971
    await _seed_account(aid)
    f = _open()
    f.account_id, f.fan_id = aid, fid
    put_fan_state(f, wcfi_signals.STATE_KEY, {"turn": ["11"], "model": wcfi_signals.MODEL,
                                              "versions": {PRICE: "3620c9a9e886"}, "probs": {PRICE: YES}})
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=f.custom_fields))
        await s.commit()
    c, jev = _priced(fid, "omg sooo much"), Jev(minor=.95, price=.1)
    await _sweep(aid, f, c, jev)
    assert len(jev.calls) == 1 and "ppv" not in jev.calls[0], jev.calls
    assert _priced_yes(wcfi_signals.answer(c)), wcfi_signals.answer(c)
    got = fan_state(await _stored(aid, fid), wcfi_signals.STATE_KEY)
    assert got["probs"][PRICE] == YES and set(got["versions"]) == {PRICE, UNDER18, *wcfi_signals.TALK} and fan_state(f, MINOR), got


async def case_one_questions_change_keeps_the_others_saved_answer():
    f, jev = _open(), Jev(minor=.01, price=.9)
    await _sweep("x", f, _priced(1, "omg sooo much"), jev)
    saved = fan_state(f, wcfi_signals.STATE_KEY)

    def cov(saved, turn, qs):
        return set(qs) <= wcfi_signals._have(saved, turn).keys()
    assert cov(saved, ["11"], (PRICE, UNDER18)), saved
    with patch.dict(wcfi_signals.THRESHOLDS, {wcfi_signals.MINOR_BAR: .88}):
        assert cov(saved, ["11"], (PRICE,)) and not cov(saved, ["11"], (UNDER18,)), saved
        c = _priced(1, "omg sooo much")
        await _sweep("x", f, c, jev)
    assert len(jev.calls) == 2 and "ppv" not in jev.calls[1], jev.calls
    assert wcfi_signals.answer(c)[:3] == (True, saved["probs"], None), wcfi_signals.answer(c)
    f, jev, c = _open(), Jev(), _priced(1, "omg sooo much")
    put_fan_state(f, wcfi_signals.STATE_KEY, saved)
    reworded = {**wcfi_signals.QUESTIONS[PRICE], "instructions": "reworded"}
    with patch.dict(wcfi_signals.QUESTIONS, {PRICE: reworded}), patch("tenant_keys.typesafe_key_for", _a_key):
        assert cov(saved, ["11"], (UNDER18,)) and not cov(saved, ["11"], (PRICE,)), saved
        await _sweep("x", f, c, jev, keys=False)
    assert jev.calls == [] and wcfi_signals.answer(c)[:3] == (False, {}, "no_key"), (jev.calls, wcfi_signals.answer(c))


async def case_full_ai_photo_turn_reads_the_saved_flag():
    from datetime import datetime
    from automations import full_ai_live
    pic = json.dumps({"media": [{"id": 1, "type": "photo"}]})
    rows = (("regex", "im 16", None, True), ("jev flag on this turn", MISSED[0], "same", True),
            ("jev flag on an older turn", MISSED[0], "5", False), ("no flag", MISSED[0], None, False))
    for i, (why, text, turn, want) in enumerate(rows):
        aid, fid, mid = f"acc_minor_f{i}", 21_801 + i, 9_801 + i
        await _seed_account(aid)
        flag = {MINOR: {"turn": [str(mid) if turn == "same" else turn], "p": .9}} if turn else {}
        async with get_session() as s:
            s.add(Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=json.dumps(flag)))
            s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction="in", body=text,
                          created_at=datetime.utcnow(), media_count=1, raw_json=pic))
        with patch.object(full_ai_live, "_settle_until", lambda _t: None):
            got = await full_ai_live.load(aid, fid, None)
        assert isinstance(got, full_ai_live._Flagged) is want, (why, got)


def case_test_chat_flags_on_a_jev_only_line():
    tc._rule(tc.PPV)
    jev = Jev(minor=.95, price=.1)
    with tc._Rate(), patch.object(wcfi_signals, "_ask", jev):
        r, llm = tc._post(tc._step([*tc.MSGS5, ("out", "gift"), ("in", "im a junior in hs lol")], tc.STEP), jev=None)
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and llm.calls == [], got
    assert jev.calls, "the Test chat asked Jev"
    with tc._Rate(), patch.object(wcfi_signals, "_ask", Jev(minor=.01)):
        r, _ = tc._post(tc._step([*tc.MSGS5, ("out", "gift"), ("in", "im 16 lol")], tc.STEP), jev=None)
    assert r.json()["reason"] == "flagged", r.text


def case_docs_name_the_question():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "docs/prompts"
    rows = [x for x in (root / "README.md").read_text().splitlines() if "`says_under_18`" in x and "Welcome chat" in x]
    assert rows and not any("probe pending" in r for r in rows) and any("0.87" in r for r in rows), rows
    doc = (root / "new/current-repo.md").read_text()
    q = wcfi_signals.QUESTIONS[UNDER18]
    assert q["instructions"] in doc and all(v in doc for v in q["criteria"].values())


if __name__ == "__main__":
    _harness.run()
