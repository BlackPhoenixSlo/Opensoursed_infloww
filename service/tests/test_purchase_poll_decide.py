#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

import dataclasses  # noqa: E402

import purchase_poll_decide as d  # noqa: E402
from purchase_poll_decide import PollState  # noqa: E402


def case_tier_table():
    for leased, seller, want in ((True, False, "fast"), (False, True, "fast"), (True, True, "fast"),
                                 (False, False, "slow")):
        assert d.tier(leased, seller) == want, (leased, seller)


def case_due_table():
    assert (d.FAST_S, d.SLOW_S) == (30.0, 300.0)
    rows = [
        (None, "fast", 0, True),
        (None, "slow", 0, True),
        (PollState(100), "fast", 100, False),
        (PollState(100), "fast", 114.9, False),
        (PollState(100), "fast", 129.98, True),
        (PollState(100), "fast", 130, True),
        (PollState(100), "slow", 130, False),
        (PollState(100), "slow", 370, False),
        (PollState(100), "slow", 399.9, True),
        (PollState(100), "slow", 400, True),
    ]
    for state, tier, now, want in rows:
        assert d.due(state, tier, now) is want, (state, tier, now, want)
    assert d.due(PollState(100), d.tier(True, False), 130)


def case_first_idle_state_spreads():
    slots = round(d.SLOW_S / d.FAST_S)
    ids = [str(100_000 + 37 * i) for i in range(200)]
    first_due = {}
    for aid in ids:
        st = d.first_idle_state(aid, 1000.0, None)
        assert st == d.first_idle_state(aid, 1000.0, None), "stable per Creator"
        k = next(k for k in range(slots + 1) if d.due(st, "slow", 1000.0 + k * d.FAST_S))
        assert k < slots, (aid, k)
        first_due[aid] = k
    per_cycle = [sum(1 for k in first_due.values() if k == c) for c in range(slots)]
    assert max(per_cycle) <= 2 * len(ids) / slots, per_cycle
    assert min(per_cycle) >= 1, per_cycle


RL = d.Outcome("rate_limited")
OK = d.Outcome("ok")
ALLOW1 = d.Outcome("rate_limited", retry_after_s=1.0)


def _after(state, outcome, now):
    return d.after(state, outcome, now, now)


def _holds(state, tier, now):
    s = d.PollState(None, state.last_ok_s, state.step, state.held_at, state.hold_s)
    return next(k for k in range(0, 2000) if d.due(s, tier, now + k) and not d.held(s, tier, now + k, 0.0))


def _first_poll(s, cycles):
    return next(t for t in cycles if d.due(s, "fast", t) and not d.held(s, "fast", t, 0.0))


def case_ladder_asked_wait_and_rung():
    assert (d.BACKOFF_BASE_S, d.BACKOFF_MAX_S, d.BACKOFF_DEMAND_MAX_S, d.CATCHUP_MAX_PAGES) == (30, 900, 120, 3)
    for outcome in (RL, ALLOW1):
        s, holds = None, []
        for _ in range(7):
            s = _after(s, outcome, 1000.0)
            holds.append(_holds(s, "slow", 1000.0))
        assert holds == [30, 60, 120, 240, 480, 900, 900], (outcome, holds)
    s = _after(None, d.Outcome("rate_limited", retry_after_s=45.0), 0.0)
    assert _holds(s, "slow", 0.0) == 45, "an ask over the rung: the ask"
    s = _after(s, d.Outcome("rate_limited", retry_after_s=7.0), 0.0)
    assert _holds(s, "slow", 0.0) == 60, "an ask under the climbed rung: the rung"
    s = _after(s, d.Outcome("rate_limited", retry_after_s=2000.0), 0.0)
    assert d.held(s, "slow", 1999.9, 0.0) and not d.held(s, "slow", 2000.0, 0.0), "uncapped for an Idle Creator"


def case_hold_counts_from_the_answer():
    s = d.after(None, OK, 10.0, 12.5)
    assert s.last_ok_s == 10.0
    s = d.after(s, d.Outcome("rate_limited", retry_after_s=40.0), 20.0, 23.0)
    assert s.held_at == 23.0 and s.last_ok_s == 10.0, s
    assert d.held(s, "fast", 62.9, 0.0) and not d.held(s, "fast", 63.0, 0.0)


def case_demand_cap():
    s = None
    for _ in range(6):
        s = _after(s, RL, 0.0)
    assert d.hold_s(s, "fast") == 120 and d.hold_s(s, "slow") == 900
    assert d.held(s, "fast", 119.9, 0.0) and not d.held(s, "fast", 120.0, 0.0), "the gate: the cap, never before"
    ticks = [k * d.FAST_S for k in range(10)]
    assert _first_poll(s, ticks) == 120, "cycles 30 s apart from the answer: 120 s"
    off = [0.5 + k * d.FAST_S for k in range(10)]
    assert d.due(s, "fast", 120.5 - d.FAST_S), "due: the next tick would pass the cap"
    assert d.held(s, "fast", 120.5 - d.FAST_S, 0.0), "the gate: inside the cap, no poll"
    assert _first_poll(s, off) == 120.5, "the first cycle at or after the cap"
    s = _after(None, d.Outcome("rate_limited", retry_after_s=600.0), 0.0)
    assert _first_poll(s, ticks) == 120, "the cap wins over a longer ask"
    s = _after(None, d.Outcome("rate_limited", retry_after_s=45.0), 0.0)
    assert _first_poll(s, ticks) == 60, "an ask under the cap: honoured, next tick"
    idle = None
    for _ in range(6):
        idle = _after(idle, RL, 0.0)
    assert _holds(idle, "slow", 0.0) == 900, "Idle: the rung"
    assert d.held(idle, "slow", 500.0, 0.0) and not d.held(idle, "fast", 120.0, 0.0), "gaining Demand: capped"


def case_reset_on_ok_and_outcomes():
    s = None
    for _ in range(4):
        s = _after(s, RL, 0.0)
    s = _after(s, OK, 10.0)
    assert not d.held(s, "slow", 10.0, 0.0) and s.last_ok_s == 10.0 and s.step == 0
    assert _holds(_after(s, RL, 10.0), "slow", 10.0) == 30, "after an ok the ladder starts again"
    u = None
    holds = []
    for _ in range(3):
        u = _after(u, d.Outcome("unauthorized"), 0.0)
        holds.append(_holds(u, "slow", 0.0))
    assert holds == [30, 60, 120], holds
    dead = _after(d.PollState(5.0, 4.0, 3, 4.0, 120.0), d.Outcome("dead", reason="wrong_user"), 9.0)
    assert dead == d.PollState(5.0, 4.0), dead
    e = d.PollState(5.0, 4.0)
    for kind in ("error", "rate_limited", "unauthorized", "dead"):
        assert _after(e, d.Outcome(kind), 9.0).last_ok_s == 4.0, kind
    assert _after(e, d.Outcome("error"), 9.0) == e
    assert _after(None, d.Outcome("error"), 9.0) == d.PollState()
    assert d.due(_after(None, d.Outcome("error"), 9.0), "fast", 9.0)


def case_due_respects_the_hold_and_the_interval():
    s = _after(d.PollState(100.0), RL, 100.2)
    assert not d.due(s, "fast", 130.0) and d.due(s, "fast", 130.2)
    s = _after(d.PollState(100.0), d.Outcome("rate_limited", retry_after_s=40.0), 100.2)
    assert not d.due(s, "fast", 130.0) and d.due(s, "fast", 160.0), "OF's 40 s honoured: the second tick"
    s = _after(d.PollState(100.0), RL, 100.0)
    assert not d.due(s, "slow", 131.0) and d.due(s, "slow", 400.0), "Idle: the slow interval still applies"


def case_polled_and_first_idle_state_keep_the_rest():
    s = d.after(None, d.Outcome("rate_limited", retry_after_s=40.0), 3.0, 4.0)
    assert d.polled(s, 50.0) == d.PollState(50.0, None, 1, 4.0, 40.0)
    assert d.polled(None, 50.0) == d.PollState(50.0)
    st = d.first_idle_state("8801", 1000.0, s)
    assert (st.step, st.held_at, st.hold_s) == (1, 4.0, 40.0) and st.last_s is not None


def case_catch_up_after_a_gap():
    assert d.catch_up(None, 0.0), "no state (a restart): page back"
    assert d.catch_up(d.PollState(0.0), 0.0), "never an ok poll: page back"
    ok = _after(d.PollState(0.0), OK, 100.0)
    assert not d.catch_up(ok, 130.0), "one fast interval: no"
    assert not d.catch_up(ok, 160.0), "fast + one tick: no"
    assert d.catch_up(ok, 160.1), "longer: page back"
    assert d.catch_up(ok, 100.0 + d.SLOW_S), "an Idle Creator's slow gap: page back"


def case_reconnect_poll_table():
    gap = d.RECONNECT_GAP_S
    assert gap == 60.0
    once = d.reconnect_polled(None, 100.0)
    held401 = _after(d.PollState(90.0), d.Outcome("unauthorized"), 95.0)
    rows = [
        (None, "fast", 100.0, True, "a drop and back: one poll"),
        (None, "slow", 100.0, True, "an Idle Creator too: the slow tier polls it"),
        (None, None, 100.0, False, "no tier polls it (dead, deactivated, paused): none"),
        (once, "fast", 100.0 + gap - 0.1, False, "again inside the minute: none"),
        (once, "fast", 100.0 + gap, True, "a minute on: one more"),
        (held401, "fast", 100.0, False, "401 held: none"),
        (held401, "slow", 100.0, False, "401 held, Idle: none"),
    ]
    for state, tier, now, want, why in rows:
        assert d.reconnect_poll(state, tier, now) is want, why
    assert d.reconnect_polled(held401, 7.0) == dataclasses.replace(held401, last_reconnect_s=7.0)


def case_five_reconnects_in_a_minute_poll_once():
    st, polls = None, 0
    for now in (0.0, 1.0, 3.0, 7.0, 15.0, 59.9):
        if d.reconnect_poll(st, "fast", now):
            st, polls = d.reconnect_polled(st, now), polls + 1
    assert polls == 1, polls
    hour = [i * 1.0 for i in range(3600)]
    st, polls = None, 0
    for now in hour:
        if d.reconnect_poll(st, "fast", now):
            st, polls = d.reconnect_polled(st, now), polls + 1
    assert polls == 60, f"worst case, a flap every second for an hour: {polls}"


_harness.run()
