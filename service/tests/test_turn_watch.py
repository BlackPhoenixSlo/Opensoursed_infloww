#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from automations import _turn_watch as tw  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message  # noqa: E402

_T0 = datetime(2026, 6, 4, 12, 0, 0)


def _ev(**kw) -> tw.Events:
    base = dict(now=_T0, fan_count=0, fan_first_at=None, fan_newest_at=None, fan_money=False,
                fan_words=False, operator=False, turn_unsent=False, ours_unsent=False)
    base.update(kw)
    return tw.Events(**base)


def _fan(first_s: float, newest_s: float, n: int = 1, **kw) -> tw.Events:
    return _ev(fan_count=n, fan_first_at=_T0 - timedelta(seconds=first_s),
               fan_newest_at=_T0 - timedelta(seconds=newest_s), fan_words=True, **kw)


def case_decide_table():
    W, F = tw.WELCOME, tw.FULL_AI
    rows = [
        ("settle", _ev(), W, 0, tw.GO),
        ("settle", _fan(3, 3), W, 0, tw.Wait(5.0)),
        ("settle", _fan(20, 7.5, 3), W, 0, tw.Wait(0.5)),
        ("settle", _fan(8, 8), W, 0, tw.GO),
        ("settle", _fan(30, 9), F, 0, tw.GO),
        ("settle", _fan(44, 1, 9), W, 0, tw.Wait(1.0)),
        ("settle", _fan(45, 1, 9), W, 0, tw.GO),
        ("settle", _fan(60, 0, 9), F, 0, tw.GO),
        ("settle", _fan(3, 3, operator=True), W, 0, tw.YIELD),
        ("settle", _fan(3, 3), W, 3, tw.FINISH),
        ("settle", _fan(3, 3, turn_unsent=True), W, 0, tw.REPLAN),
        ("settle", _ev(turn_unsent=True), F, 0, tw.REPLAN),
        ("hold", _ev(), W, 0, tw.GO),
        ("hold", _fan(1, 1), W, 0, tw.REPLAN),
        ("hold", _fan(1, 1), F, 0, tw.REPLAN),
        ("hold", _ev(fan_count=1, fan_money=True), W, 0, tw.REPLAN),
        ("hold", _ev(operator=True), W, 0, tw.YIELD),
        ("hold", _fan(1, 1, operator=True), F, 3, tw.YIELD),
        ("hold", _ev(turn_unsent=True), W, 0, tw.GO),
        ("hold", _ev(turn_unsent=True, last_worded_unsent=True), W, 0, tw.REPLAN),
        ("hold", _ev(turn_unsent=True, before_ours=True), W, 0, tw.REPLAN),
        ("hold", _ev(turn_unsent=True, before_ours=True), W, 3, tw.REPLAN),
        ("hold", _ev(turn_unsent=True, last_worded_unsent=True), W, 3, tw.FINISH),
        ("hold", _ev(before_ours=True), W, 0, tw.GO),
        ("hold", _ev(purchased=True), W, 0, tw.REPLAN),
        ("hold", _ev(purchased=True), F, 0, tw.REPLAN),
        ("hold", _ev(ours_unsent=True), W, 0, tw.GO),
        ("hold", _fan(1, 1), W, 2, tw.REPLAN),
        ("hold", _fan(1, 1), W, 3, tw.FINISH),
        ("burst", _ev(), W, 0, tw.GO),
        ("burst", _ev(), F, 0, tw.GO),
        ("burst", _fan(1, 1), W, 0, tw.REPLAN),
        ("burst", _fan(1, 1), F, 0, tw.FINISH),
        ("burst", _ev(fan_count=1, fan_money=True), W, 0, tw.REPLAN),
        ("burst", _ev(fan_count=1, fan_money=True), F, 0, tw.REPLAN),
        ("burst", _ev(operator=True), W, 0, tw.YIELD),
        ("burst", _ev(operator=True), F, 0, tw.YIELD),
        ("burst", _fan(1, 1), W, 3, tw.FINISH),
        ("burst", _fan(1, 1, turn_unsent=True), F, 0, tw.FINISH),
        ("burst", _ev(turn_unsent=True), W, 0, tw.GO),
        ("burst", _ev(turn_unsent=True, last_worded_unsent=True), F, 0, tw.REPLAN),
        ("burst", _ev(turn_unsent=True, before_ours=True), F, 0, tw.REPLAN),
        ("burst", _ev(turn_unsent=True, before_ours=True), F, 3, tw.REPLAN),
        ("burst", _ev(purchased=True), F, 0, tw.REPLAN),
        ("burst", _ev(purchased=True), W, 0, tw.REPLAN),
        ("burst", _ev(purchased=True), F, 3, tw.FINISH),
        ("burst", _ev(fan_count=1, fan_money=True), F, 5, tw.FINISH),
    ]
    for phase, ev, pol, replans, want in rows:
        got = tw.decide(phase, ev, pol, replans)
        assert got == want, (phase, ev, pol.burst, replans, got, want)


def case_policy_defaults_follow_owner():
    for p in (tw.WELCOME, tw.FULL_AI):
        assert (p.quiet_s, p.cap_s, p.replan_cap) == (8.0, 45.0, 3), p
    assert tw.POLL_S == 2.0 and (tw.WELCOME.burst, tw.FULL_AI.burst) == ("stop", "finish")


async def _seed(aid, fid, rows):
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        for i, (d, body, extra) in enumerate(rows):
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + i, direction=d, body=body,
                          created_at=_T0 + timedelta(seconds=i), **extra))


async def case_probe_reports_each_event():
    aid, fid = "tw_probe", 7001
    await _seed(aid, fid, [
        ("in", "hi", {}),
        ("out", "heyy", {"automation_kind": "welcome_chatter"}),
        ("in", "", {"is_tip": True, "price_cents": 500}),
        ("in", "you there", {}),
        ("in", "gone", {"is_unsent": True}),
    ])
    anchor = (_T0, fid * 1000)
    ev = await tw.probe(aid, fid, anchor, "welcome_chatter", {fid * 1000 + 1})
    assert (ev.fan_count, ev.fan_money, ev.fan_words, ev.operator) == (2, True, True, False), ev
    assert ev.fan_first_at == _T0 + timedelta(seconds=2) and ev.fan_newest_at == _T0 + timedelta(seconds=3), ev
    assert not ev.turn_unsent and not ev.ours_unsent, ev

    ev = await tw.probe(aid, fid, anchor, "welcome_chatter", set())
    assert not ev.operator, "own-kind bubble is not an operator reply"

    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 9, direction="out", body="me",
                      created_at=_T0 + timedelta(seconds=9)))
        (await s.get(Message, (aid, fid, fid * 1000 + 1))).is_unsent = True
        (await s.get(Message, (aid, fid, fid * 1000))).is_unsent = True
    ev = await tw.probe(aid, fid, anchor, "welcome_chatter", {fid * 1000 + 1}, turn_ids=[fid * 1000])
    assert ev.operator and ev.turn_unsent and ev.ours_unsent, ev
    ev = await tw.probe(aid, fid, anchor, "welcome_chatter", set(),
                        operator_after=(_T0 + timedelta(seconds=9), fid * 1000 + 9))
    assert not ev.operator and not ev.turn_unsent, ev
    ev = await tw.probe(aid, fid, None, "welcome_chatter", set())
    assert ev.fan_count == 2 and ev.fan_first_at == _T0 + timedelta(seconds=2), ev
    assert not ev.purchased and not ev.last_worded_unsent, ev


async def case_probe_purchase_and_last_worded_unsent():
    aid, fid = "tw_probe2", 7002
    await _seed(aid, fid, [
        ("out", "ppv", {"price_cents": 900, "automation_kind": "welcome_chatter"}),
        ("in", "first", {}),
        ("in", "", {}),
        ("in", "last", {}),
        ("out", "heyy", {"automation_kind": "welcome_chatter"}),
    ])
    b = fid * 1000
    anchor = (_T0 + timedelta(seconds=3), b + 3)
    turn = [b + 1, b + 2, b + 3]
    probe_start = _T0 + timedelta(seconds=4)
    args = (aid, fid, anchor, "welcome_chatter", {b + 4})
    ev = await tw.probe(*args, turn_ids=turn, purchase_after=probe_start)
    assert (ev.fan_count, ev.purchased, ev.turn_unsent, ev.last_worded_unsent) == (0, False, False, False), ev
    assert tw.decide("hold", ev, tw.FULL_AI, 0) == tw.GO

    async with get_session() as s:
        ppv = await s.get(Message, (aid, fid, b))
        ppv.is_paid, ppv.purchased_at = True, _T0 + timedelta(seconds=5)
    ev = await tw.probe(*args, turn_ids=turn, purchase_after=probe_start)
    assert ev.purchased and ev.fan_count == 0 and tw.decide("burst", ev, tw.FULL_AI, 0) == tw.REPLAN, ev
    ev = await tw.probe(*args, turn_ids=turn)
    assert not ev.purchased, "purchase arm is opt-in"
    ev = await tw.probe(*args, turn_ids=turn, purchase_after=_T0 + timedelta(seconds=6))
    assert not ev.purchased, "purchase before the cutoff is old news"

    async with get_session() as s:
        (await s.get(Message, (aid, fid, b + 1))).is_unsent = True
        (await s.get(Message, (aid, fid, b + 2))).is_unsent = True
    ev = await tw.probe(*args, turn_ids=turn)
    assert ev.turn_unsent and not ev.last_worded_unsent, ev
    assert tw.decide("hold", ev, tw.FULL_AI, 0) == tw.GO and tw.decide("settle", ev, tw.FULL_AI, 0) == tw.REPLAN
    ev = await tw.probe(aid, fid, anchor, "welcome_chatter", (), turn_ids=turn)
    assert ev.before_ours and tw.decide("hold", ev, tw.FULL_AI, 0) == tw.REPLAN, ev

    async with get_session() as s:
        (await s.get(Message, (aid, fid, b + 3))).is_unsent = True
    ev = await tw.probe(*args, turn_ids=turn)
    assert ev.turn_unsent and ev.last_worded_unsent, ev
    assert tw.decide("hold", ev, tw.FULL_AI, 0) == tw.REPLAN


async def case_probe_arms_use_index():
    from sqlalchemy.dialects import sqlite

    anchor = (_T0, 1)
    q = tw._query("a", 1, anchor, "welcome_chatter", {5, 6}, anchor, [2, 3], _T0)
    c = q.compile(dialect=sqlite.dialect(), compile_kwargs={"render_postcompile": True})
    params = tuple(str(v) if isinstance(v, datetime) else v for v in (c.params[k] for k in c.positiontup))
    async with get_session() as s:
        conn = await s.connection()
        plan = [r[-1] for r in (await conn.exec_driver_sql("EXPLAIN QUERY PLAN " + str(c), params)).all()]
    reads = [p for p in plan if p.startswith(("SCAN", "SEARCH")) and "messages" in p]
    assert len(reads) == 3 and all(p.startswith("SEARCH") for p in reads), plan
    assert "(created_at,message_id)>(?,?)" in reads[0], plan
    assert "message_id=?" in reads[1] and "created_at" not in reads[1], plan
    assert "fan_id=?" in reads[2], plan


async def case_watch_hold_polls_every_2s_and_returns_loss():
    clock = SimpleNamespace(t=0.0)
    checks = []

    async def check():
        checks.append(clock.t)
        return "lost" if clock.t >= 4.0 else None

    async def hold(account_id, fan_id, seconds, *, typing_indicator, quiet_s, cut):
        assert (account_id, fan_id, seconds, quiet_s) == ("a", 1, 7.0, 2.0)
        for tick in range(20):
            clock.t = tick / 2
            if cut():
                return
            await asyncio.sleep(0)

    got = await tw.watch_hold(hold, "a", 1, 5.0, 2.0, check=check, clock=lambda: clock.t)
    assert got == "lost" and checks == [0.0, 2.0, 4.0], (got, checks)

    async def quiet_hold(*a, cut, **k):
        assert not cut()

    assert await tw.watch_hold(quiet_hold, "a", 1, 5.0, 0.0, check=check, clock=lambda: 0.0) is None


_harness.run()
