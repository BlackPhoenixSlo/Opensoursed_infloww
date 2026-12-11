#!/usr/bin/env python3
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import proxy_health_decide as ph  # noqa: E402
from proxy_health_decide import (  # noqa: E402
    DOWN_AFTER, FAILOVER_AFTER_RECHECKS, RECHECK_MAX_S, Announce, ArmRecheck, CallErr, CallOk, Confirm, ConfirmDue,
    ConfirmResult, Failover, FailedOver, FlapBad, Gone, IdleErr, Recheck, RecheckDue, RecheckResult, RecheckWait, Unwatch, Wait, Watch,
    decide)

try:
    if __name__ == "__main__":
        raise ImportError
    import pytest
    table = pytest.mark.parametrize
except ImportError:
    def table(names, rows):
        def mark(fn):
            fn.rows = rows
            return fn
        return mark


def _kinds(effects, logs: bool = False) -> list[str]:
    return [type(e).__name__ + (f"({e.down})" if isinstance(e, Announce) else "") for e in effects
            if logs or not isinstance(e, ph.Log)]


def _st(**kw) -> dict:
    return {**ph.blank(), **kw}


DOWN = _st(errors=DOWN_AFTER, first_error_at=0.0, streak=1, down=True, rechecks_failed=0, bad_since=1.0)


@table("before, watching, start", [
    (_st(), False, False),
    (_st(errors=DOWN_AFTER - 2, first_error_at=5.0), False, False),
    (_st(errors=DOWN_AFTER - 1, first_error_at=5.0), False, True),
    (_st(errors=DOWN_AFTER - 1, first_error_at=5.0), True, False),
    (_st(errors=DOWN_AFTER, first_error_at=5.0), False, True),
    ({**DOWN, "errors": DOWN_AFTER + 4}, False, True),
    ({**DOWN, "errors": DOWN_AFTER + 4}, True, False),
    (None, False, False),
])
def test_error_count_starts_one_watcher(before, watching, start):
    st, effects, nxt = decide(before, CallErr(now=100.0, error="CONNECT tunnel failed", watching=watching))
    assert _kinds(effects) == (["Watch"] if start else []) and nxt is None, effects
    assert st["errors"] == (before or ph.blank())["errors"] + 1
    assert st["last_error"] == "CONNECT tunnel failed" and st["last_error_at"] == 100.0


@table("errors_before, first_after", [(0, 100.0), (1, 5.0), (DOWN_AFTER, 5.0)])
def test_streak_start_is_its_first_error(errors_before, first_after):
    before = _st(errors=errors_before, first_error_at=5.0 if errors_before else None, streak=4)
    st, _, _ = decide(before, CallErr(now=100.0, error=None, watching=False))
    assert st["first_error_at"] == first_after
    assert st["streak"] == (4 if errors_before else 5), "a new streak, a new number"
    assert st["last_error"] == "error", "no message: 'error'"


def test_error_text_is_capped():
    st, _, _ = decide(None, CallErr(now=1.0, error="x" * 500, watching=False))
    assert len(st["last_error"]) == 200


def test_streak_of_calls_starts_exactly_one_watcher():
    st, watching, starts = None, False, []
    for i in range(DOWN_AFTER + 3):
        st, effects, _ = decide(st, CallErr(now=float(i), error="e", watching=watching))
        if Watch() in effects:
            starts.append(i + 1)
            watching = True
    assert starts == [DOWN_AFTER], starts


@table("last_step, at_last", [
    (ConfirmDue(now=104.0, gap=30.0), _st(errors=0, streak=1)),
    (ConfirmResult(now=134.0, ok=True, streak=1),
     _st(errors=DOWN_AFTER, first_error_at=100.0, streak=1)),
    (RecheckResult(now=140.0, ok=True, flapping=False), {**DOWN, "rechecking": True}),
])
def test_an_error_right_after_the_watchers_last_step_starts_a_new_one(last_step, at_last):
    st, effects, nxt = decide(at_last, last_step)
    assert nxt is None and effects[-1] == Unwatch(), (effects, nxt)
    watching = False
    for i in range(DOWN_AFTER):
        st, effects, _ = decide(st, CallErr(now=140.0 + i, error="e", watching=watching))
        watching = watching or Watch() in effects
    assert _kinds(effects) == ["Watch"] and watching, effects


AT_100 = _st(errors=DOWN_AFTER, first_error_at=100.0, streak=1)


@table("state, now, expect", [
    (AT_100, 100.0, Wait(30.0, ConfirmDue)),
    (AT_100, 118.0, Wait(12.0, ConfirmDue)),
    (AT_100, 130.0, Confirm(1)),
    (AT_100, 500.0, Confirm(1)),
    ({**AT_100, "first_error_at": 125.0, "streak": 2}, 130.0, Wait(25.0, ConfirmDue)),
    (_st(errors=0, streak=1), 130.0, None),
    (_st(errors=DOWN_AFTER - 1, first_error_at=100.0, streak=1), 130.0, None),
    ({**DOWN}, 130.0, ArmRecheck()),
    (None, 130.0, None),
])
def test_confirm_waits_the_gap(state, now, expect):
    st, effects, nxt = decide(state, ConfirmDue(now=now, gap=30.0))
    assert st is state, "the wait writes nothing"
    assert effects == ([] if expect else [Unwatch()]) and nxt == expect, "no confirm: the watcher ends, unclaimed"


@table("ok, kinds, then, down, errors", [
    (True, ["Unwatch"], None, False, 0),
    (False, ["Announce(True)"], ArmRecheck(), True, DOWN_AFTER),
])
def test_confirm_result(ok, kinds, then, down, errors):
    before = {**AT_100, "rechecks_failed": 5}
    st, effects, nxt = decide(before, ConfirmResult(now=140.0, ok=ok, streak=1))
    assert _kinds(effects) == kinds and nxt == then, (effects, nxt)
    assert st["down"] is down and st["errors"] == errors
    if down:
        assert st["bad_since"] == 140.0 and st["rechecks_failed"] == 0
    else:
        assert st["first_error_at"] is None


@table("during_probe, kinds, then, write", [
    (AT_100, ["Announce(True)"], ArmRecheck(), {"down": True, "bad_reason": "down", "bad_since": 140.0,
                                                "rechecks_failed": 0}),
    ({**AT_100, "errors": DOWN_AFTER + 2}, ["Announce(True)"], ArmRecheck(),
     {"down": True, "bad_reason": "down", "bad_since": 140.0, "rechecks_failed": 0}),
    (_st(streak=1), ["Unwatch"], None, {}),
    (_st(errors=1, first_error_at=120.0, streak=2), ["Unwatch"], None, {}),
    ({**AT_100, "first_error_at": 120.0, "streak": 2}, [], Wait(0.0, ConfirmDue), {}),
    ({**AT_100, "first_error_at": 105.0, "streak": 2}, [], Wait(0.0, ConfirmDue), {}),
    ({**AT_100, "streak": 2}, [], Wait(0.0, ConfirmDue), {}),
])
def test_failed_confirm_after_a_call_got_through_is_not_bad(during_probe, kinds, then, write):
    st, effects, nxt = decide(during_probe, ConfirmResult(now=140.0, ok=False, streak=1))
    assert (_kinds(effects), nxt, st) == (kinds, then, {**during_probe, **write})


def _announced(effects) -> list[str]:
    return [k for k in _kinds(effects) if k.startswith("Announce")]


def _drive(outcomes: list, base: float = 2.0, max_steps: int = 50):
    st, effects, then = decide({**AT_100, "first_error_at": 0.0},
                               ConfirmResult(now=10.0, ok=False, streak=1))
    log, sleeps, failover_at = _announced(effects), [], []
    script, n = list(outcomes), 0
    while then == ArmRecheck() and max_steps:
        max_steps -= 1
        st, effects, then = decide(st, RecheckWait(now=10.0, base=base))
        if then is None:
            assert effects == [Unwatch()]
            break
        assert then.then is RecheckDue, then
        sleeps.append(then.s)
        assert st["next_recheck_at"] == 10.0 + then.s
        nxt = script.pop(0) if script else False
        if not isinstance(nxt, bool):
            st, more, _ = decide(st, nxt)
            log += _announced(more)
            nxt = script.pop(0) if script else False
        st, effects, then = decide(st, RecheckDue())
        if then != Recheck():
            assert effects == [Unwatch()] and then is None, (effects, then)
            break
        assert st["rechecking"] and st["next_recheck_at"] is None
        n += 1
        st, effects, then = decide(st, RecheckResult(now=140.0, ok=nxt, flapping=False))
        log += _announced(effects)
        if Failover() in effects:
            failover_at.append(n)
            st, more, _ = decide(st, FailedOver(now=11.0, moved=(("c1", "t1"),)))
            log += _announced(more)
    return st, sleeps, log, failover_at


@table("outcomes, failovers, back", [
    ([False] * k + [True], list(range(FAILOVER_AFTER_RECHECKS, k + 1)), True)
    for k in (0, FAILOVER_AFTER_RECHECKS - 1, FAILOVER_AFTER_RECHECKS, FAILOVER_AFTER_RECHECKS + 1, 6)
])
def test_recheck_then_failover_sequence(outcomes, failovers, back):
    st, sleeps, log, failover_at = _drive(outcomes)
    assert failover_at == failovers, failover_at
    assert log.count("Announce(True)") == 1 and log.count("Announce(False)") == (1 if back else 0), log
    assert log[-1] == "Announce(False)" and not st["down"] and st["rechecks_failed"] == 0
    assert st.get("rechecking") is False and st["next_recheck_at"] is None
    assert len(sleeps) == len(outcomes)
    assert st.get("failed_over", 0) == len(failovers), "FailedOver counts the moved Creators"


@table("base, failed, delay", [
    (2.0, 0, 2.0), (2.0, 1, 4.0), (2.0, 2, 8.0), (20.0, 4, 320.0), (20.0, 5, RECHECK_MAX_S),
    (20.0, 50, RECHECK_MAX_S), (20.0, 100000, RECHECK_MAX_S),
    (1000.0, 0, 1000.0), (1000.0, 1, RECHECK_MAX_S),
])
def test_recheck_backoff(base, failed, delay):
    st, effects, nxt = decide({**DOWN, "rechecks_failed": failed}, RecheckWait(now=50.0, base=base))
    assert effects == [] and nxt == Wait(delay, RecheckDue) and st["next_recheck_at"] == 50.0 + delay


def test_recheck_sleeps_double():
    _, sleeps, _, _ = _drive([False] * 4 + [True], base=5.0)
    assert sleeps == [5.0, 10.0, 20.0, 40.0, 80.0], sleeps


def test_gone_mid_recheck_ends_the_loop():
    st, sleeps, log, failover_at = _drive([False, Gone(), False])
    assert st is None, "the entry is dropped"
    assert sleeps == [2.0, 4.0] and failover_at == list(range(FAILOVER_AFTER_RECHECKS, 2)), (sleeps, failover_at)
    assert log == ["Announce(True)"], "nothing announced, nobody moved after the label left"
    st, effects, nxt = decide(DOWN, Gone())
    assert st is None and _kinds(effects) == ["Unwatch"] and nxt is None


def test_answer_during_the_sleep_ends_the_loop():
    st, sleeps, log, _ = _drive([False, CallOk(now=12.0, flapping=False), False])
    assert log == ["Announce(True)", "Announce(False)"], "back once, by the call; no recheck probe after"
    assert not st["down"] and sleeps == [2.0, 4.0]


def test_failing_recheck_after_a_call_brought_it_back():
    up = {**_st(), "rechecks_failed": 1, "rechecking": True}
    st, effects, nxt = decide(up, RecheckResult(now=140.0, ok=False, flapping=False))
    assert effects == [Unwatch()] and nxt is None, (effects, nxt)
    assert st["down"] is False and st["rechecks_failed"] == 2 and st["rechecking"] is False


def _back_at_the_bar(st):
    st, _, _ = decide(st, CallOk(now=200.0, flapping=False))
    for i in range(DOWN_AFTER):
        st, effects, _ = decide(st, CallErr(now=201.0 + i, error="e", watching=True))
        assert Watch() not in effects, effects
    return st


@table("before, step", [
    ({**DOWN, "next_recheck_at": 210.0}, RecheckDue()),
    (DOWN, RecheckWait(now=205.0, base=2.0)),
    ({**DOWN, "rechecking": True}, RecheckResult(now=140.0, ok=False, flapping=False)),
])
def test_back_at_the_bar_mid_recheck_keeps_the_watcher(before, step):
    st, effects, nxt = decide(_back_at_the_bar(before), step)
    assert Unwatch() not in effects and nxt == Wait(0.0, ConfirmDue), (effects, nxt)
    st, effects, nxt = decide(st, ConfirmDue(now=240.0, gap=30.0))
    assert effects == [] and nxt == Confirm(st["streak"]), (effects, nxt)


def test_failed_over_only_stamps():
    before = {**DOWN, "rechecks_failed": FAILOVER_AFTER_RECHECKS, "failed_over": 2}
    st, effects, nxt = decide(before, FailedOver(now=99.0, moved=(("a", "x"), ("b", "y"), ("c", "x"))))
    assert st == {**before, "failed_over_at": 99.0, "failed_over": 5, "last_failover": {"at": 99.0, "moved": [
        {"account_id": "a", "to": "x"}, {"account_id": "b", "to": "y"}, {"account_id": "c", "to": "x"}]}}
    assert _kinds(effects) == [] and len(effects) == 1 and nxt is None, "a log line, nothing else"
    assert effects[0].args == (3, ["a", "b", "c"]), effects
    st, effects, _ = decide(before, FailedOver(now=99.0, moved=()))
    assert st["failed_over"] == 2 and "failed_over_at" not in st and st["down"], "nobody moved: stays bad, no stamp"
    assert "last_failover" not in st
    assert decide(None, FailedOver(now=1.0, moved=(("a", "x"),)))[0]["failed_over"] == 1


_FLAP_DOWN = {**_st(), "down": True, "bad_reason": "flapping", "bad_since": 1.0, "rechecks_failed": FAILOVER_AFTER_RECHECKS - 1, "rechecking": True}


@table("before, ev, kinds, then, down, failed", [
    (_FLAP_DOWN, CallOk(now=1.0, flapping=True), [], None, True, FAILOVER_AFTER_RECHECKS - 1),
    (_FLAP_DOWN, RecheckResult(now=140.0, ok=True, flapping=True), ["Failover"], ArmRecheck(), True, FAILOVER_AFTER_RECHECKS),
    (_FLAP_DOWN, CallOk(now=1.0, flapping=False), ["Announce(False)"], None, False, 0),
    (_FLAP_DOWN, RecheckResult(now=140.0, ok=True, flapping=False), ["Announce(False)", "Unwatch"], None, False, 0),
    ({**_FLAP_DOWN, "bad_reason": "down"}, CallOk(now=1.0, flapping=True), ["Announce(False)"], None, False, 0),
    ({**_FLAP_DOWN, "bad_reason": "down"}, RecheckResult(now=140.0, ok=True, flapping=True), ["Announce(False)", "Unwatch"], None,
     False, 0),
])
def test_flap_bad_clears_only_when_the_rate_drops(before, ev, kinds, then, down, failed):
    st, effects, nxt = decide(before, ev)
    assert (_kinds(effects), nxt) == (kinds, then), (effects, nxt)
    assert st["down"] is down and st["rechecks_failed"] == failed
    assert st["bad_reason"] == (before["bad_reason"] if down else None), "bad_reason is set with down, cleared with it"


def test_flap_bad_then_the_watcher_rechecks():
    st, effects, _ = decide(_st(), FlapBad(now=5.0, watching=False, pct=33.0, calls=20))
    assert Watch() in effects and st["down"] and st["bad_since"] == 5.0
    assert decide(st, ConfirmDue(now=6.0, gap=30.0))[2] == ArmRecheck()


W = ph.WindowStats


M, B = ph.FLAP_MIN_CALLS, ph.FLAP_BUCKETS


@table("w, knob, trips, holds, guards", [
    (W(M, M // 5, B), 20.0, True, True, True),
    (W(M - 1, M // 5, B), 20.0, False, False, False),
    (W(M, M // 5, B - 1), 20.0, False, True, False),
    (W(720, 150, B - 1), 20.0, False, True, False),
    (W(20, 3, B), 20.0, False, True, True),
    (W(20, 2, B + 1), 20.0, False, True, True),
    (W(21, 2, B + 1), 20.0, False, False, False),
    (W(M - 1, M - 1, B + 1), 20.0, False, False, False),
    (W(100, 100, 10), 0.0, False, False, False),
])
def test_flap_thresholds(w, knob, trips, holds, guards):
    assert (ph.flap_trips(w, knob), ph.flap_holds(w, knob), ph.flap_guards(w, knob)) == (trips, holds, guards)


@table("w, pct", [(W(0, 0, 0), 0.0), (W(3, 1, 1), 33.3), (W(20, 4, 3), 20.0)])
def test_window_pct(w, pct):
    assert w.pct == pct


def test_flap_hysteresis_does_not_oscillate():
    st, _, _ = decide(_st(), FlapBad(now=0.0, watching=False, pct=25.0, calls=40))
    hovering = [W(40, 7, 4), W(45, 7, 4), W(60, 7, 3), W(50, 6, 2)]
    flips, failovers = 0, 0
    for w in hovering:
        holds = ph.flap_holds(w, 20.0)
        st, effects, _ = decide(st, CallOk(now=1.0, flapping=holds))
        flips += "Announce(False)" in _kinds(effects)
        st, effects, _ = decide({**st, "rechecking": True}, RecheckResult(now=140.0, ok=True, flapping=holds))
        flips += "Announce(False)" in _kinds(effects)
        failovers += "Failover" in _kinds(effects)
        assert st["down"], w
    assert flips == 0 and failovers == len(hovering) - FAILOVER_AFTER_RECHECKS + 1, (flips, failovers)
    st, effects, _ = decide(st, CallOk(now=2.0, flapping=ph.flap_holds(W(M - 1, 2, 2), 20.0)))
    assert not st["down"] and _kinds(effects) == ["Announce(False)"]


SM, SB = ph.STALL_MIN, ph.STALL_BUCKETS


@table("w, trips", [
    (W(M, 0, 0, SM, SB, 1, 1), True),
    (W(M - 1, 0, 0, SM, SB, 1, 1), False),
    (W(M, 0, 0, SM, SB - 1, 1, 1), False),
    (W(M, 0, 0, SM - 1, SB, 1, 1), False),
    (W(60, 0, 0, 9, 9, 1, 1), True),
    (W(60, 0, 0, 9, 9, 2, 1), False),
    (W(60, 0, 0, 9, 9, 3, 1), False),
    (W(60, 0, 0, 9, 9, 2, 2), True),
    (W(60, 0, 0, 9, 9, 5, 2), True),
])
def test_stall_thresholds(w, trips):
    assert ph.stall_trips(w) == trips


@table("bound, stall_accounts, trips", [(0, 1, True), (1, 1, True), (2, 1, False), (5, 1, False), (2, 2, True)])
def test_stall_needs_two_creators_when_two_are_bound(bound, stall_accounts, trips):
    assert ph.stall_trips(W(20, 0, 0, 3, SB, 1, stall_accounts), bound) == trips


_TRIPPED = {"stall_trip": True, "stall_at": 100.0}


@table("st, now, herd, holds", [
    (_TRIPPED, 100.0, 0, True),
    (_TRIPPED, 100.0 + ph.STALL_MOVE_GAP_S - 1, ph.STALL_HERD - 1, True),
    (_TRIPPED, 100.0 + ph.STALL_MOVE_GAP_S, 0, False),
    (_TRIPPED, 101.0, ph.STALL_HERD, False),
    ({**_TRIPPED, "stall_trip": False}, 101.0, 0, False),
    ({"stall_trip": True}, 101.0, 0, False),
    (None, 101.0, 0, False),
])
def test_stall_holds_for_its_retrip_gap(st, now, herd, holds):
    assert ph.stall_holds(st, now, herd) == holds


@table("st, now, due", [
    (None, 0.0, True),
    (_st(), 0.0, True),
    (_st(down=True), 0.0, False),
    (_st(stall_at=100.0), 100.0 + ph.STALL_MOVE_GAP_S - 1, False),
    (_st(stall_at=100.0), 100.0 + ph.STALL_MOVE_GAP_S, True),
])
def test_stall_due_skips_down_and_capped_labels(st, now, due):
    assert ph.stall_due(st, now) == due


def _stall(now: float, herd: int = 1, watching: bool = False) -> FlapBad:
    return FlapBad(now=now, watching=watching, pct=0.0, calls=60, stalled=3, herd=herd)


def test_stall_bad_goes_down_like_a_flap():
    st, effects, nxt = decide(_st(), _stall(5.0))
    assert _kinds(effects) == ["Announce(True)", "Watch"] and nxt is None
    assert st["down"] and st["bad_reason"] == "flapping" and st["stall_at"] == 5.0 and st["rechecks_failed"] == 0
    assert st["stall_trip"] and "timeouts/resets" in effects[0].msg


def test_refusal_trip_after_a_stall_trip_is_not_a_stall_trip():
    st, _, _ = decide(_st(), _stall(0.0))
    st, _, _ = decide(st, CallOk(now=700.0, flapping=False))
    st, _, _ = decide(st, FlapBad(now=800.0, watching=False, pct=40.0, calls=60))
    assert st["down"] and not st["stall_trip"]


@table("herd, down", [(1, True), (ph.STALL_HERD - 1, True), (ph.STALL_HERD, False), (ph.STALL_HERD + 4, False)])
def test_stall_herd_guard_moves_nobody(herd, down):
    before = _st()
    st, effects, nxt = decide(before, _stall(5.0, herd=herd))
    assert st["down"] is down and nxt is None
    if not down:
        assert st == before and _kinds(effects) == [] and len(effects) == 1, "held: one log line"


def test_stall_second_trip_within_the_move_gap_moves_nobody():
    st, _, _ = decide(_st(), _stall(0.0))
    st, effects, _ = decide(st, CallOk(now=700.0, flapping=False))
    assert not st["down"] and _kinds(effects) == ["Announce(False)"] and st["stall_at"] == 0.0
    again, effects, _ = decide(st, _stall(ph.STALL_MOVE_GAP_S - 1))
    assert again == st and _kinds(effects) == [] and len(effects) == 1, "capped: a log line, no move"
    later, effects, _ = decide(st, _stall(ph.STALL_MOVE_GAP_S))
    assert later["down"] and later["stall_at"] == ph.STALL_MOVE_GAP_S and "Announce(True)" in _kinds(effects)


def test_stall_hysteresis_holds_for_the_hour():
    st, _, _ = decide(_st(), _stall(0.0, watching=True))
    for now in (20.0, 60.0):
        st, effects, _ = decide({**st, "rechecking": True},
                                RecheckResult(now=140.0, ok=True, flapping=ph.stall_holds(st, now, 1), herd=1))
        assert st["down"], now
    assert "Failover" in _kinds(effects), "a failed recheck past the due count moves the Creators"
    st, effects, _ = decide({**st, "rechecking": True},
                            RecheckResult(now=140.0, ok=True, flapping=ph.stall_holds(st, ph.STALL_MOVE_GAP_S, 1), herd=1))
    assert not st["down"] and "Announce(False)" in _kinds(effects)


@table("herd, moves", [(ph.STALL_HERD - 1, True), (ph.STALL_HERD, False), (ph.STALL_HERD + 2, False)])
def test_stall_trip_never_moves_while_a_herd_stalls(herd, moves):
    st, _, _ = decide(_st(), _stall(0.0, watching=True))
    for _ in range(FAILOVER_AFTER_RECHECKS):
        st, effects, nxt = decide({**st, "rechecking": True}, RecheckResult(now=140.0, ok=False, flapping=False, herd=herd))
        assert st["down"] and nxt == ArmRecheck()
    assert ("Failover" in _kinds(effects)) is moves and ph.failover_due(st) is moves
    if not moves:
        assert st["rechecks_failed"] == 0 and "stall at once" in effects[0].msg


def test_back_up_clears_the_stall_trip_so_a_later_dead_proxy_moves_in_a_herd():
    st, _, _ = decide(_st(), _stall(0.0, watching=True))
    st, _, _ = decide({**st, "rechecking": True}, RecheckResult(now=140.0, ok=True, flapping=False))
    assert not st["down"] and not st["stall_trip"] and st["stall_at"] == 0.0
    st = {**st, "down": True, "bad_reason": "down", "rechecks_failed": FAILOVER_AFTER_RECHECKS - 1, "rechecking": True}
    st, effects, _ = decide(st, RecheckResult(now=140.0, ok=False, flapping=False, herd=ph.STALL_HERD))
    assert "Failover" in _kinds(effects)


def test_refusal_trip_moves_whatever_the_stall_herd():
    st, _, _ = decide(_st(), FlapBad(now=0.0, watching=True, pct=40.0, calls=30))
    for _ in range(FAILOVER_AFTER_RECHECKS):
        st, effects, _ = decide({**st, "rechecking": True}, RecheckResult(now=140.0, ok=False, flapping=True, herd=ph.STALL_HERD))
    assert "Failover" in _kinds(effects)


BW, BN = ph.STALL_BURST_WINDOW_S, ph.STALL_BURSTS
_BURSTS = [1000.0 + 600.0 * i for i in range(BN)]
_LAST = _BURSTS[-1]


@table("bursts, now, calls, trips", [
    (_BURSTS, _LAST, M, True),
    (_BURSTS, _LAST, M - 1, False),
    (_BURSTS[1:], _LAST, M, False),
    ([], _LAST, M, False),
    (_BURSTS, _BURSTS[0] + BW, M, False),
    (_BURSTS, _BURSTS[0] + BW - 1, M, True),
    (_BURSTS + [_LAST + 1.0] * 2, _LAST + 1.0, M, True),
])
def test_burst_trips(bursts, now, calls, trips):
    assert ph.burst_trips(bursts, now, calls) is trips


@table("stall_accounts, accounts, trips", [(1, 1, True), (1, 2, False), (1, 5, False), (2, 2, True), (2, 5, True)])
def test_burst_trips_on_a_shared_proxy_need_two_creators_stalling(stall_accounts, accounts, trips):
    assert ph.burst_trips(_BURSTS, _LAST, M, stall_accounts, accounts) is trips


def test_burst_trip_logs_bursts():
    st, effects, _ = decide(_st(), FlapBad(now=5.0, watching=False, pct=0.0, calls=M, stalled=1, herd=1, bursts=BN))
    assert st["down"] and st["stall_trip"] and _kinds(effects) == ["Announce(True)", "Watch"]
    assert effects[0].msg % ("p", *effects[0].args) == f"proxy p is DOWN ({BN} stall bursts in {int(BW // 60)} min)"
    held, effects, _ = decide(_st(), FlapBad(now=5.0, watching=False, pct=0.0, calls=M, stalled=1,
                                             herd=ph.STALL_HERD, bursts=BN))
    assert not held["down"] and _kinds(effects) == [], "herd: not marked bad"


NOW, C, H, D =1_000_000.0, ph.MOVE_COOLDOWN_S, ph.MOVES_PER_HOUR, ph.MOVES_PER_DAY
_IN_HOUR = [NOW - C - 1 - i for i in range(H)]
_IN_DAY = [NOW - 3600.0 * (i + 1) for i in range(D)]


@table("times, dead, cooldown, per_hour, per_day, held", [
    ([], False, C, H, D, False),
    ([NOW - C + 1], False, C, H, D, True),
    ([NOW - C], False, C, H, D, False),
    ([NOW - 1], True, C, H, D, False),
    ([NOW - 1], False, 0, H, D, False),
    (_IN_HOUR, False, C, H, D, True),
    (_IN_HOUR, True, C, H, D, True),
    (_IN_HOUR[1:], False, C, H, D, False),
    ([NOW - 3600.0, *_IN_HOUR[1:]], False, C, H, D, False),
    (_IN_HOUR, False, C, 0, D, False),
    (_IN_DAY, False, C, H, D, True),
    (_IN_DAY, True, C, H, D, True),
    (_IN_DAY[1:], False, C, H, D, False),
    (_IN_DAY, False, C, H, 0, False),
    ([NOW - ph.DAY_S, *_IN_DAY[1:]], False, C, H, D, False),
    ([NOW - ph.DAY_S - 1] * (D + H), False, C, H, D, False),
    ([NOW - 1] * (D + H), False, 0, 0, 0, False),
])
def test_move_held(times, dead, cooldown, per_hour, per_day, held):
    assert ph.move_held(times, NOW, cooldown=cooldown, per_hour=per_hour, per_day=per_day, dead=dead) is held


@table("times, refusing, held", [
    ([NOW - 1], False, True),
    ([NOW - 1], True, False),
    (_IN_HOUR, False, True),
    (_IN_HOUR, True, False),
    ([NOW - 1, *_IN_HOUR], True, True),
    (_IN_DAY, False, True),
    (_IN_DAY, True, False),
    ([NOW - 1, *_IN_DAY], True, True),
    ([NOW - 3600.0 - i for i in range(2 * D - 1)], True, False),
    ([NOW - 3600.0 - i for i in range(2 * D)], True, True),
])
def test_move_held_off_a_refusing_source_gets_one_move_past_the_caps_per_hour(times, refusing, held):
    assert ph.move_held(times, NOW, cooldown=C, per_hour=H, per_day=D, dead=False, refusing=refusing) is held


def test_recheck_records_only_the_first_recovery():
    up, _, _ = decide(DOWN, RecheckResult(now=25000.0, ok=True, flapping=False))
    again, _, _ = decide(up, RecheckResult(now=25001.0, ok=True, flapping=False))
    assert again["recovered_at"] == up["recovered_at"] == 25000.0


_D = {**AT_100, "down": True, "bad_reason": "down", "bad_since": 105.0, "rechecks_failed": 0,
      "rechecking": False, "next_recheck_at": 130.0}
_R = {**_D, "rechecking": True, "next_recheck_at": None, "rechecks_failed": FAILOVER_AFTER_RECHECKS - 1}
_RD = {**_R, "rechecks_failed": FAILOVER_AFTER_RECHECKS}
STATES = {
    "none": None,
    "healthy": _st(),
    "suspect": _st(errors=DOWN_AFTER - 1, first_error_at=100.0, streak=1),
    "threshold": AT_100,
    "down": _D,
    "rechecking": _R,
    "due": _RD,
    "failed_over": {**_RD, "rechecking": False, "failed_over_at": 108.0, "failed_over": 2},
}
EVENTS = {
    "call_ok": CallOk(now=110.0, flapping=False), "call_err": CallErr(now=110.0, error="boom", watching=False),
    "call_err_watching": CallErr(now=110.0, error="boom", watching=True),
    "idle_err": IdleErr(now=110.0, error="boom"),
    "confirm_due": ConfirmDue(now=110.0, gap=30.0),
    "confirm_ok": ConfirmResult(now=110.0, ok=True, streak=1),
    "confirm_bad": ConfirmResult(now=110.0, ok=False, streak=1),
    "recheck_wait": RecheckWait(now=110.0, base=10.0), "recheck_due": RecheckDue(),
    "recheck_ok": RecheckResult(now=110.0, ok=True, flapping=False),
    "recheck_bad": RecheckResult(now=110.0, ok=False, flapping=False),
    "gone": Gone(), "failed_over": FailedOver(now=110.0, moved=(("a", "x"),)),
    "flap_bad": FlapBad(now=110.0, watching=False, pct=40.0, calls=30),
    "flap_bad_watching": FlapBad(now=110.0, watching=True, pct=40.0, calls=30),
}


def _cell(before, ev) -> tuple:
    frozen = copy.deepcopy(before)
    after, effects, nxt = decide(before, ev)
    assert before == frozen, "decide never mutates its input"
    return _kinds(effects, logs=True), nxt, after


LAST_ERR = {"last_error": "boom", "last_error_at": 110.0}
FIRST_ERR = {"errors": 1, "first_error_at": 110.0, "streak": 1, **LAST_ERR}
MORE_ERR = {"errors": DOWN_AFTER + 1, **LAST_ERR}
CONFIRM_RESET = {"errors": 0, "first_error_at": None}
CONFIRMED_BAD = {"down": True, "bad_reason": "down", "bad_since": 110.0, "rechecks_failed": 0}
RECHECK_IN_FLIGHT = {"rechecking": True, "next_recheck_at": None}
RECHECK_FAILED_1 = {"rechecking": False, "rechecks_failed": 1}
RECHECK_FAILED_PAST_DUE = {"rechecking": False, "rechecks_failed": FAILOVER_AFTER_RECHECKS + 1}
FAILED_OVER_ONE = {"failed_over_at": 110.0, "failed_over": 1,
                   "last_failover": {"at": 110.0, "moved": [{"account_id": "a", "to": "x"}]}}
FLAPPED = {"down": True, "bad_reason": "flapping", "bad_since": 110.0, "rechecks_failed": 0, "stall_trip": False}
_FLAP_ROWS = [(s, "flap_bad", ["Log", "Announce(True)", "Watch"], None, FLAPPED)
              for s in ("none", "healthy", "suspect", "threshold")] + \
             [(s, "flap_bad_watching", ["Log", "Announce(True)"], None, FLAPPED)
              for s in ("none", "healthy", "suspect", "threshold")] + \
             [(s, "flap_bad", ["Watch"], None, {}) for s in ("down", "rechecking", "due", "failed_over")] + \
             [(s, "flap_bad_watching", [], None, {}) for s in ("down", "rechecking", "due", "failed_over")]
_FLAP_ROWS = [r for r in _FLAP_ROWS if r[0] != "threshold"] + [
    ("threshold", "flap_bad", ["Watch"], None, {}), ("threshold", "flap_bad_watching", [], None, {})]
RECOVERED = {**ph._UP, "recovered_at": 110.0}
IDLE_BAD = {"down": True, "bad_reason": "down", "bad_since": 110.0, "rechecks_failed": 0}
_IDLE_ROWS = [("none", "idle_err", [], None, FIRST_ERR), ("healthy", "idle_err", [], None, FIRST_ERR),
              ("suspect", "idle_err", ["Log", "Announce(True)"], None, {"errors": DOWN_AFTER, **LAST_ERR, **IDLE_BAD}),
              ("threshold", "idle_err", ["Log", "Announce(True)"], None, {**MORE_ERR, **IDLE_BAD})] + \
             [(s, "idle_err", [], None, MORE_ERR) for s in ("down", "rechecking", "due", "failed_over")]
MATRIX = [
    ("none", "call_ok", [], None, ph._UP),
    ("none", "call_err", [], None, FIRST_ERR),
    ("none", "call_err_watching", [], None, FIRST_ERR),
    ("none", "confirm_due", ["Unwatch"], None, None),
    ("none", "confirm_ok", ["Unwatch"], None, None),
    ("none", "confirm_bad", ["Unwatch"], None, None),
    ("none", "recheck_wait", ["Unwatch"], None, None),
    ("none", "recheck_due", ["Unwatch"], None, None),
    ("none", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, None),
    ("none", "recheck_bad", ["Unwatch"], None, None),
    ("none", "gone", ["Log", "Unwatch"], None, None),
    ("none", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("healthy", "call_ok", [], None, ph._UP),
    ("healthy", "call_err", [], None, FIRST_ERR),
    ("healthy", "call_err_watching", [], None, FIRST_ERR),
    ("healthy", "confirm_due", ["Unwatch"], None, {}),
    ("healthy", "confirm_ok", ["Log", "Unwatch"], None, CONFIRM_RESET),
    ("healthy", "confirm_bad", ["Log", "Unwatch"], None, {}),
    ("healthy", "recheck_wait", ["Unwatch"], None, {}),
    ("healthy", "recheck_due", ["Unwatch"], None, {}),
    ("healthy", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, ph._UP),
    ("healthy", "recheck_bad", ["Unwatch"], None, RECHECK_FAILED_1),
    ("healthy", "gone", ["Log", "Unwatch"], None, None),
    ("healthy", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("suspect", "call_ok", [], None, ph._UP),
    ("suspect", "call_err", ["Watch"], None, {"errors": DOWN_AFTER, **LAST_ERR}),
    ("suspect", "call_err_watching", [], None, {"errors": DOWN_AFTER, **LAST_ERR}),
    ("suspect", "confirm_due", ["Unwatch"], None, {}),
    ("suspect", "confirm_ok", ["Log", "Unwatch"], None, CONFIRM_RESET),
    ("suspect", "confirm_bad", ["Log", "Announce(True)"], ArmRecheck(), CONFIRMED_BAD),
    ("suspect", "recheck_wait", ["Unwatch"], None, {}),
    ("suspect", "recheck_due", ["Unwatch"], None, {}),
    ("suspect", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, ph._UP),
    ("suspect", "recheck_bad", ["Unwatch"], None, RECHECK_FAILED_1),
    ("suspect", "gone", ["Log", "Unwatch"], None, None),
    ("suspect", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("threshold", "call_ok", [], None, ph._UP),
    ("threshold", "call_err", ["Watch"], None, MORE_ERR),
    ("threshold", "call_err_watching", [], None, MORE_ERR),
    ("threshold", "confirm_due", [], Wait(20.0, ConfirmDue), {}),
    ("threshold", "confirm_ok", ["Log", "Unwatch"], None, CONFIRM_RESET),
    ("threshold", "confirm_bad", ["Log", "Announce(True)"], ArmRecheck(), CONFIRMED_BAD),
    ("threshold", "recheck_wait", [], Wait(0.0, ConfirmDue), {}),
    ("threshold", "recheck_due", [], Wait(0.0, ConfirmDue), {}),
    ("threshold", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, ph._UP),
    ("threshold", "recheck_bad", [], Wait(0.0, ConfirmDue), RECHECK_FAILED_1),
    ("threshold", "gone", ["Log", "Unwatch"], None, None),
    ("threshold", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("down", "call_ok", ["Log", "Announce(False)"], None, RECOVERED),
    ("down", "call_err", ["Watch"], None, MORE_ERR),
    ("down", "call_err_watching", [], None, MORE_ERR),
    ("down", "confirm_due", [], ArmRecheck(), {}),
    ("down", "confirm_ok", ["Log"], ArmRecheck(), CONFIRM_RESET),
    ("down", "confirm_bad", [], ArmRecheck(), {}),
    ("down", "recheck_wait", [], Wait(10.0, RecheckDue), {"next_recheck_at": 120.0}),
    ("down", "recheck_due", [], Recheck(), RECHECK_IN_FLIGHT),
    ("down", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, RECOVERED),
    ("down", "recheck_bad", ["Failover"], ArmRecheck(), RECHECK_FAILED_1),
    ("down", "gone", ["Log", "Unwatch"], None, None),
    ("down", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("rechecking", "call_ok", ["Log", "Announce(False)"], None, RECOVERED),
    ("rechecking", "call_err", ["Watch"], None, MORE_ERR),
    ("rechecking", "call_err_watching", [], None, MORE_ERR),
    ("rechecking", "confirm_due", [], ArmRecheck(), {}),
    ("rechecking", "confirm_ok", ["Log"], ArmRecheck(), CONFIRM_RESET),
    ("rechecking", "confirm_bad", [], ArmRecheck(), {}),
    ("rechecking", "recheck_wait", [], Wait(10.0, RecheckDue), {"next_recheck_at": 120.0}),
    ("rechecking", "recheck_due", [], Recheck(), RECHECK_IN_FLIGHT),
    ("rechecking", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, RECOVERED),
    ("rechecking", "recheck_bad", ["Failover"], ArmRecheck(),
     {"rechecking": False, "rechecks_failed": FAILOVER_AFTER_RECHECKS}),
    ("rechecking", "gone", ["Log", "Unwatch"], None, None),
    ("rechecking", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("due", "call_ok", ["Log", "Announce(False)"], None, RECOVERED),
    ("due", "call_err", ["Watch"], None, MORE_ERR),
    ("due", "call_err_watching", [], None, MORE_ERR),
    ("due", "confirm_due", [], ArmRecheck(), {}),
    ("due", "confirm_ok", ["Log"], ArmRecheck(), CONFIRM_RESET),
    ("due", "confirm_bad", [], ArmRecheck(), {}),
    ("due", "recheck_wait", [], Wait(20.0, RecheckDue), {"next_recheck_at": 130.0}),
    ("due", "recheck_due", [], Recheck(), RECHECK_IN_FLIGHT),
    ("due", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, RECOVERED),
    ("due", "recheck_bad", ["Failover"], ArmRecheck(), RECHECK_FAILED_PAST_DUE),
    ("due", "gone", ["Log", "Unwatch"], None, None),
    ("due", "failed_over", ["Log"], None, FAILED_OVER_ONE),
    ("failed_over", "call_ok", ["Log", "Announce(False)"], None, RECOVERED),
    ("failed_over", "call_err", ["Watch"], None, MORE_ERR),
    ("failed_over", "call_err_watching", [], None, MORE_ERR),
    ("failed_over", "confirm_due", [], ArmRecheck(), {}),
    ("failed_over", "confirm_ok", ["Log"], ArmRecheck(), CONFIRM_RESET),
    ("failed_over", "confirm_bad", [], ArmRecheck(), {}),
    ("failed_over", "recheck_wait", [], Wait(20.0, RecheckDue), {"next_recheck_at": 130.0}),
    ("failed_over", "recheck_due", [], Recheck(), RECHECK_IN_FLIGHT),
    ("failed_over", "recheck_ok", ["Log", "Announce(False)", "Unwatch"], None, RECOVERED),
    ("failed_over", "recheck_bad", ["Failover"], ArmRecheck(), RECHECK_FAILED_PAST_DUE),
    ("failed_over", "gone", ["Log", "Unwatch"], None, None),
    ("failed_over", "failed_over", ["Log"], None, {**FAILED_OVER_ONE, "failed_over": 3}),
    *_FLAP_ROWS,
    *_IDLE_ROWS,
]


@table("state, event, effects, then, write", MATRIX)
def test_every_state_and_event(state, event, effects, then, write):
    before = STATES[state]
    want = None if write is None else {**(before or ph.blank()), **write}
    got = _cell(before, EVENTS[event])
    assert got == (effects, then, want), f"{state} × {event}: {got}"


def test_matrix_is_exhaustive():
    import typing
    assert FAILOVER_AFTER_RECHECKS == 1, "the recheck delays and Failover cells above assume it"
    assert ph._UP == {"errors": 0, "first_error_at": None, "down": False, "bad_reason": None, "rechecks_failed": 0,
                      "next_recheck_at": None, "rechecking": False, "stall_trip": False}, \
        "the matrix's answer cells write ph._UP"
    assert {type(e) for e in EVENTS.values()} == set(typing.get_args(ph.Event)), "an event class is missing"
    cells = [(s, e) for s, e, *_ in MATRIX]
    assert len(cells) == len(set(cells)), "one row per state × event"
    assert set(cells) == {(s, e) for s in STATES for e in EVENTS}


WATCHER_STEPS = (ConfirmDue, ConfirmResult, RecheckWait, RecheckDue, RecheckResult, Gone)


def _warrants_a_watcher(st) -> bool:
    return st is not None and (st["down"] or st["errors"] >= DOWN_AFTER)


def test_the_watcher_goes_on_exactly_while_the_state_warrants_one():
    for state, event, effects, then, write in MATRIX:
        ev, before = EVENTS[event], STATES[state]
        after = None if write is None else {**(before or ph.blank()), **write}
        if not isinstance(ev, WATCHER_STEPS):
            assert "Unwatch" not in effects and then is None, (state, event, effects, then)
        elif _warrants_a_watcher(after):
            assert then is not None and "Unwatch" not in effects, (state, event, effects, then)
        else:
            assert then is None and effects[-1:] == ["Unwatch"] and effects.count("Unwatch") == 1, \
                (state, event, effects, then)


@table("st, ready", [
    (None, False),
    (_st(), False),
    ({**DOWN, "bad_reason": "down"}, True),
    ({**DOWN, "bad_reason": "flapping"}, False),
    ({**DOWN, "bad_reason": "flapping", "rechecks_failed": FAILOVER_AFTER_RECHECKS, "probe": {"ok": True}}, False),
    ({**DOWN, "bad_reason": "flapping", "rechecks_failed": FAILOVER_AFTER_RECHECKS}, False),
    ({**DOWN, "bad_reason": "flapping", "rechecks_failed": FAILOVER_AFTER_RECHECKS - 1, "probe": {"ok": False}}, False),
    ({**DOWN, "bad_reason": "flapping", "rechecks_failed": FAILOVER_AFTER_RECHECKS, "probe": {"ok": False}}, True),
    (_st(bad_reason="down", probe={"ok": False}), False),
])
def test_custom_failover_waits_for_an_outage(st, ready):
    assert ph.custom_failover_ready(st) is ready, st


def test_owner_move_and_trip_thresholds():
    assert (ph.FAILOVER_AFTER_RECHECKS, ph.FLAP_MIN_CALLS, ph.FLAP_BUCKETS,
            ph.STALL_BUCKETS, ph.STALL_BURSTS, ph.STALL_BURST_WINDOW_S, ph.STALL_MOVE_GAP_S,
            ph.MOVE_COOLDOWN_S, ph.MOVES_PER_HOUR, ph.MOVES_PER_DAY) == (1, 10, 4, 3, 3, 1800, 1200, 1200, 2, 6)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            for row in getattr(fn, "rows", [()]):
                fn(*(row if isinstance(row, tuple) else (row,)))
                n += 1
    print(f"all {n} cases passed")
