import _harness

import itertools
import os
import shutil
import tempfile
from collections import deque
from datetime import datetime, timedelta
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, initialize, invariant, precondition, rule

import badge_watch
import dm_rate
import llm_client
import of_pacing
import of_reads
import of_write
import run_decide
import run_slot_decide as rsd
import send_ops
import send_tripwire
import webhook_dispatch_decide as wdd
from automations import scrape_chats_decide as scd
from automations import send_marker_decide as smd

settings.register_profile("ci", max_examples=40, stateful_step_count=18, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, stateful_step_count=30, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


def _step_budget(b: send_tripwire.Budget, event: str):
    if event == "2xx":
        b.leave(lambda: SimpleNamespace(status_code=200), lambda e: False)
    elif event == "4xx":
        b.leave(lambda: SimpleNamespace(status_code=400), lambda e: False)
    elif event == "5xx":
        b.leave(lambda: SimpleNamespace(status_code=502), lambda e: False)
    elif event == "before_tunnel":
        try:
            b.leave(lambda: (_ for _ in ()).throw(RuntimeError("pre")), lambda e: True)
        except RuntimeError:
            pass
    elif event == "wire_exc":
        try:
            b.leave(lambda: (_ for _ in ()).throw(RuntimeError("net")), lambda e: False)
        except RuntimeError:
            pass


def case_proved_send_tripwire_budget_finite_state_machine():
    events = ("2xx", "4xx", "5xx", "before_tunnel", "wire_exc")
    seen: set[tuple[bool, str, int]] = set()
    queue: deque[tuple[str, ...]] = deque([()])
    while queue:
        path = queue.popleft()
        b = send_tripwire.Budget("op1", lambda: None)
        for ev in path:
            _step_budget(b, ev)
        sig = (b.open, b.last, min(b.sent, 3))
        if sig in seen:
            continue
        seen.add(sig)
        if b.last in ("2xx", "5xx", "unknown"):
            assert not b.open, (path, sig)
            assert not b.upstream_refused(), (path, sig)
            before = b.sent
            for ev in events:
                try:
                    _step_budget(b, ev)
                except send_tripwire.SendBudgetSpent:
                    pass
                else:
                    raise AssertionError((path, ev, b.last, b.open))
            assert b.sent == before
        else:
            assert b.open, (path, sig)
            if b.last in ("4xx", "before_tunnel"):
                assert b.upstream_refused()
            if len(path) < 4:
                for ev in events:
                    queue.append((*path, ev))
    assert len(seen) >= 10


def case_proved_run_decide_outcome_exhaustive():
    kinds = ("ok", "words_blocked", "cancelled", "exception", "unknown_kind")
    writes = ("none", "unanswered", "accepted")
    guards = (None, "ok", "skipped")
    plugin_reasons = (None, "fan_held", "inconclusive", "gated:x")
    checked = 0
    for kind, wrote, once, guard, preason in itertools.product(
        kinds, writes, (False, True), guards, plugin_reasons
    ):
        status, job_state, reason = run_decide.outcome(
            kind, guard, "boom", once=once, wrote=wrote, plugin_reason=preason,
            plugin_status="error" if preason == "inconclusive" else None,
        )
        checked += 1
        if once and kind in ("cancelled", "exception") and wrote in ("accepted", "unanswered"):
            assert job_state == "error", (kind, wrote, status, job_state, reason)
            assert run_decide.MAY_HAVE_SENT in (reason or ""), (kind, wrote, reason)
        if kind in ("cancelled", "exception") and (not once or wrote == "none"):
            assert job_state == run_decide.JOB_RETRY, (kind, once, wrote, job_state)
        if kind == "unknown_kind":
            assert (status, job_state) == ("error", "error")
    assert checked == 5 * 3 * 2 * 3 * 4


def case_proved_send_marker_decide_exhaustive():
    checked = 0
    for sent, returned, entered, may_have_sent, unreachable in itertools.product(
        (0, 1), (0, 1), (False, True), (False, True), (False, True)
    ):
        got = smd.failure_outcome(sent, returned, entered, may_have_sent, unreachable=unreachable)
        checked += 1
        if sent > 0:
            assert got == smd.SENT
        elif not entered or unreachable:
            assert got == smd.CLEAR
        elif returned > 0 or may_have_sent:
            assert got == smd.UNCONFIRMED
        else:
            assert got == smd.CLEAR
    assert checked == 32
    boot = datetime(2026, 6, 1, 12, 0, 0)
    now = boot + timedelta(seconds=1000)
    assert smd.marker_state(None, None, boot, now) == smd.NONE
    assert smd.marker_state(now, now, boot, now) == smd.UNCONFIRMED
    assert smd.marker_state(None, now, boot, now) == smd.UNCONFIRMED
    assert smd.marker_state(boot - timedelta(seconds=1), None, boot, now) == smd.UNCONFIRMED
    assert smd.marker_state(now - timedelta(seconds=smd.IN_FLIGHT_MAX_S + 1), None, boot, now) == smd.UNCONFIRMED
    assert smd.marker_state(now - timedelta(seconds=smd.IN_FLIGHT_MAX_S), None, boot, now) == smd.IN_FLIGHT


def case_proved_scrape_chats_decide_exhaustive():
    checked = 0
    for unread_gate, local_unread, initial_unread, of_unread, after_click, newer_inbound in itertools.product(
        (False, True), (None, 0, 1, 2), (None, 0, 1), (None, False, True), (False, True), (False, True)
    ):
        held = scd.hold_ascending(
            unread_gate=unread_gate,
            local_unread=local_unread,
            initial_unread=initial_unread,
            of_unread=of_unread,
            after_click=after_click,
            newer_inbound=newer_inbound,
        )
        checked += 1
        if not unread_gate:
            assert held is False
        elif not after_click and (local_unread or 0) > 0:
            assert held is True
        elif after_click and newer_inbound:
            assert held is True
    assert checked == 2 * 4 * 3 * 3 * 2 * 2


def case_proved_llm_attempt_outcome_exhaustive():
    checked = 0
    for m in range(1, 6):
        for status in range(200, 600):
            for attempt in range(m + 1):
                res = llm_client.llm_attempt_outcome(status, attempt, m)
                checked += 1
                last = attempt + 1 >= m
                if status in llm_client._RETRYABLE_STATUS:
                    if not last:
                        assert isinstance(res, llm_client.Retry) and res.pause_s > 0
                    else:
                        assert res == llm_client.Fail("attempts_exhausted")
                elif status in llm_client._KEY_STATUS:
                    assert isinstance(res, llm_client.KeyErr)
                else:
                    assert res == llm_client.Fail("not_retryable")
        for kind in ("timeout", "connect", "protocol"):
            for attempt in range(m + 1):
                res = llm_client.llm_attempt_outcome(kind, attempt, m)
                last = attempt + 1 >= m
                if not last:
                    assert isinstance(res, llm_client.Retry) and res.pause_s > 0
                else:
                    assert res == llm_client.Fail("attempts_exhausted")
    assert checked == 400 * sum(range(2, 7))


def case_prop_send_ops_state_machine():
    orig_path = send_ops._path
    orig_boot = send_ops.BOOT_ID
    orig_term = send_ops._terminating
    send_ops._terminating = False

    class SendOpsMachine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self.tmp = tempfile.mkdtemp(prefix="niv_send_ops_")
            send_ops.BOOT_ID = "boot0"
            send_ops.install(f"sqlite:///{self.tmp}/ops.db")
            self.boot_seq = 0
            self.account = "acc_sm"
            self.open_claims: dict[str, send_ops.Claim] = {}
            self.state: dict[str, str] = {}
            self.target_of: dict[str, str] = {}
            self.digest_of: dict[str, str] = {}
            self.wire_sends: dict[str, int] = {}
            self.sent_ever: set[str] = set()

        def _is_fan_held(self, target: str) -> bool:
            return any(
                self.target_of[op] == target and st in ("claimed", "uncertain")
                for op, st in self.state.items()
            )

        @rule(
            op_idx=st.integers(min_value=1, max_value=4),
            fan=st.sampled_from(["101", "102"]),
            dig=st.sampled_from(["d1", "d2"]),
        )
        def begin_op(self, op_idx, fan, dig):
            op = send_ops.op_id("onlyfans", self.account, "autoreply", fan, f"a{op_idx}")
            cur = self.state.get(op)
            prev_dig = self.digest_of.get(op)
            prev_target = self.target_of.get(op, fan)
            if cur in ("sent", "resolved_sent"):
                if prev_dig == dig:
                    res = send_ops.begin("onlyfans", self.account, op, "autoreply", prev_target, dig, ledger=True)
                    assert isinstance(res, send_ops.Sent) and res.replay is True
                else:
                    try:
                        send_ops.begin("onlyfans", self.account, op, "autoreply", prev_target, dig, ledger=True)
                    except send_ops.SendRefused as e:
                        assert e.detail["error"] == "op_conflict"
                    else:
                        raise AssertionError(("expected op_conflict", op, cur))
                return
            if cur in ("claimed", "uncertain"):
                try:
                    send_ops.begin("onlyfans", self.account, op, "autoreply", prev_target, dig, ledger=True)
                except send_ops.SendRefused as e:
                    assert e.detail["error"] in ("op_pending", "op_uncertain", "op_conflict", "fan_held")
                else:
                    raise AssertionError(("expected refusal on active/uncertain op", op, cur))
                return
            if self._is_fan_held(fan):
                try:
                    send_ops.begin("onlyfans", self.account, op, "autoreply", fan, dig, ledger=True)
                except send_ops.SendRefused as e:
                    assert e.detail["error"] == "fan_held"
                else:
                    raise AssertionError(("expected fan_held", op, fan))
                return
            claim = send_ops.begin("onlyfans", self.account, op, "autoreply", fan, dig, ledger=True)
            assert isinstance(claim, send_ops.Claim)
            self.open_claims[op] = claim
            self.state[op] = "claimed"
            self.target_of[op] = fan
            self.digest_of[op] = dig

        @rule(
            op_idx=st.integers(min_value=1, max_value=4),
            outcome=st.sampled_from(["ok", "4xx", "timeout", "abort"]),
        )
        def finish_claim(self, op_idx, outcome):
            op = send_ops.op_id("onlyfans", self.account, "autoreply", "101", f"a{op_idx}")
            if op not in self.open_claims:
                op = send_ops.op_id("onlyfans", self.account, "autoreply", "102", f"a{op_idx}")
            if op not in self.open_claims:
                return
            claim = self.open_claims.pop(op)
            if outcome == "ok":
                assert op not in self.sent_ever
                res = claim.wire(lambda: {"id": 500 + op_idx})
                claim.done(res)
                self.wire_sends[op] = self.wire_sends.get(op, 0) + 1
                self.sent_ever.add(op)
                self.state[op] = "sent"
            elif outcome == "4xx":
                try:
                    def _r400():
                        claim.budget.leave(lambda: SimpleNamespace(status_code=400), lambda e: False)
                        raise RuntimeError("400")
                    claim.wire(_r400)
                except RuntimeError:
                    pass
                self.state[op] = "refused"
            elif outcome == "timeout":
                try:
                    claim.wire(lambda: (_ for _ in ()).throw(RuntimeError("timeout")))
                except Exception:
                    pass
                self.state[op] = "uncertain"
            elif outcome == "abort":
                claim.abort()
                self.state[op] = "refused"

        @rule()
        def crash_and_restart(self):
            d = send_ops._boot_dir()
            fd = send_ops._boot_locks.pop(d, None)
            if fd is not None:
                os.close(fd)
            self.boot_seq += 1
            send_ops.BOOT_ID = f"boot{self.boot_seq}"
            send_ops._hold_boot_lock()
            send_ops.recover_orphans()
            for op in list(self.open_claims):
                self.open_claims.pop(op)
                self.state[op] = "uncertain"

        def teardown(self):
            d = send_ops._boot_dir()
            fd = send_ops._boot_locks.pop(d, None)
            if fd is not None:
                os.close(fd)
            shutil.rmtree(self.tmp, ignore_errors=True)

        @rule(
            op_idx=st.integers(min_value=1, max_value=4),
            fan=st.sampled_from(["101", "102"]),
            sent=st.booleans(),
        )
        def operator_resolve(self, op_idx, fan, sent):
            op = send_ops.op_id("onlyfans", self.account, "autoreply", fan, f"a{op_idx}")
            if self.state.get(op) != "uncertain":
                return
            ok = send_ops.resolve(self.account, op, sent=sent, by="owner")
            assert ok is True
            self.state[op] = "resolved_sent" if sent else "resolved_not_sent"
            if sent:
                self.sent_ever.add(op)

        @invariant()
        def check_ledger_matches_model(self):
            for op, want in self.state.items():
                assert send_ops.op_state(self.account, op) == want, (op, want)
                assert self.wire_sends.get(op, 0) <= 1, (op, self.wire_sends)
            expected_held = {
                self.target_of[op] for op, st_val in self.state.items()
                if st_val in ("claimed", "uncertain")
            }
            assert send_ops.held_targets(self.account) == expected_held

    try:
        from hypothesis.stateful import run_state_machine_as_test
        run_state_machine_as_test(SendOpsMachine)
    finally:
        send_ops._path = orig_path
        send_ops.BOOT_ID = orig_boot
        send_ops._terminating = orig_term


def case_prop_run_slot_state_machine():
    class RunSlotMachine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self.pool = rsd.new_pool(2, reserve=1)
            self.next_id = 1
            self.active_main: set[int] = set()
            self.active_reserve: set[int] = set()
            self.waiting: dict[int, rsd.Tier] = {}

        @rule(tier=st.sampled_from([rsd.OP, rsd.BACK, rsd.FRESH]))
        def acquire(self, tier):
            w = self.next_id
            self.next_id += 1
            self.pool, grants = rsd.decide(self.pool, rsd.Acquire(w, tier))
            if grants:
                assert len(grants) == 1 and grants[0].waiter == w
                if grants[0].reserve:
                    assert tier == rsd.OP
                    self.active_reserve.add(w)
                else:
                    self.active_main.add(w)
            else:
                self.waiting[w] = tier

        @rule(use_reserve=st.booleans())
        def release(self, use_reserve):
            if use_reserve:
                if not self.active_reserve:
                    return
                self.active_reserve.pop()
                self.pool, grants = rsd.decide(self.pool, rsd.Release(reserve=True))
            else:
                if not self.active_main:
                    return
                self.active_main.pop()
                self.pool, grants = rsd.decide(self.pool, rsd.Release(reserve=False))
            for g in grants:
                tier = self.waiting.pop(g.waiter)
                if g.reserve:
                    assert tier == rsd.OP
                    self.active_reserve.add(g.waiter)
                else:
                    self.active_main.add(g.waiter)

        @rule(n=st.integers(min_value=1, max_value=5))
        def resize(self, n):
            self.pool, grants = rsd.decide(self.pool, rsd.Resize(n))
            for g in grants:
                self.waiting.pop(g.waiter)
                self.active_main.add(g.waiter)

        @rule()
        def cancel_one(self):
            if not self.waiting:
                return
            w, tier = next(iter(self.waiting.items()))
            self.waiting.pop(w)
            self.pool, grants = rsd.decide(self.pool, rsd.Cancelled(w, tier))
            assert grants == []

        @invariant()
        def conservation_and_work_conserving(self):
            assert self.pool.free + len(self.active_main) == self.pool.n
            assert self.pool.reserve_free + len(self.active_reserve) == self.pool.reserve
            assert self.pool.reserve_free >= 0
            if self.pool.free > 0:
                assert not (self.pool.op or self.pool.back or self.pool.fresh)
            if self.pool.reserve_free > 0:
                assert not self.pool.op
            queued = set(self.pool.op) | set(self.pool.back) | set(self.pool.fresh)
            assert queued == set(self.waiting)
            assert not (queued & self.active_main) and not (queued & self.active_reserve)

    from hypothesis.stateful import run_state_machine_as_test
    run_state_machine_as_test(RunSlotMachine)


def case_prop_webhook_dispatch_and_dm_rate():
    base = datetime(2026, 6, 1, 12, 0, 0)

    @given(
        kind=st.sampled_from([None, "autoreply", "reply_mass_funnel"]),
        rule_id=st.one_of(st.none(), st.integers(min_value=1, max_value=999)),
        fan_id=st.integers(min_value=1, max_value=10**9),
        pause_delta=st.one_of(st.none(), st.floats(min_value=-60, max_value=600, allow_nan=False, allow_infinity=False)),
        delay_s=st.floats(min_value=0, max_value=120, allow_nan=False, allow_infinity=False),
        dup=st.booleans(),
    )
    def _check_plan(kind, rule_id, fan_id, pause_delta, delay_s, dup):
        paused = None if pause_delta is None else base + timedelta(seconds=pause_delta)
        act = wdd.plan(kind, rule_id, fan_id, paused, delay_s, dup, base)
        if kind is None:
            assert act == wdd.Skip("terminal")
        elif paused is not None and (paused - base).total_seconds() > wdd.MAX_DEFER_S:
            assert act == wdd.Skip("cooldown_far")
        elif dup:
            assert act == wdd.WakeOnly()
        else:
            assert isinstance(act, wdd.Enqueue)
            assert act.wait_s >= 0.0
            assert wdd.targets_fan(act.payload, fan_id) is True

    @given(
        cap=st.integers(min_value=1, max_value=10),
        times=st.lists(st.floats(min_value=0.0, max_value=120.0, allow_nan=False, allow_infinity=False), max_size=25),
        now=st.floats(min_value=0.0, max_value=200.0, allow_nan=False, allow_infinity=False),
    )
    def _check_dm_window(cap, times, now):
        w = dm_rate.Window()
        for t in times:
            w.sent.append([t])
        wait = w.wait_for(now, cap)
        assert wait >= 0.0
        active = [p[0] for p in w.sent if p[0] > now - dm_rate.WINDOW_S - dm_rate.SLACK_S]
        if len(active) < cap:
            assert wait == 0.0
        else:
            assert w.wait_for(now + wait + 1e-3, cap) == 0.0

    _check_plan()
    _check_dm_window()


def case_prop_of_reads_peek_contract():
    class _DummyReads(of_reads.ReadsMixin):
        account_id = "acc_peek"

        def __init__(self):
            self.calls = []

        def get_json(self, url, params=None):
            self.calls.append((url, dict(params or {})))
            return {"list": []}

    @given(
        chat_id=st.integers(min_value=1, max_value=10**9),
        limit=st.integers(min_value=1, max_value=100),
        before_id=st.one_of(st.none(), st.integers(min_value=1, max_value=10**12)),
    )
    def _check_peek(chat_id, limit, before_id):
        orig_note = badge_watch.note_unpeeked
        unpeeked = []
        badge_watch.note_unpeeked = lambda aid, cid: unpeeked.append((aid, cid))
        try:
            r = _DummyReads()
            r.get_messages(chat_id, limit=limit, order="desc", before_id=before_id, peek=True)
            assert len(r.calls) == 1
            params = r.calls[0][1]
            assert params["id"] == (before_id if before_id is not None else of_reads.PEEK_CURSOR)
            assert unpeeked == []
            try:
                r.get_messages(chat_id, limit=limit, order="asc", peek=True)
            except ValueError:
                pass
            else:
                raise AssertionError("peek with order=asc must raise ValueError")
        finally:
            badge_watch.note_unpeeked = orig_note

    _check_peek()


@_harness.xfail(reason="NIV product-decision counterexample: get_messages(offset=0, peek=True) drops PEEK_CURSOR and skips badge_watch.note_unpeeked", strict=True)
def case_xfail_of_reads_peek_with_offset():
    class _DummyReads(of_reads.ReadsMixin):
        account_id = "acc_peek_offset"

        def __init__(self):
            self.params = None

        def get_json(self, url, params=None):
            self.params = dict(params or {})
            return {"list": []}

    r = _DummyReads()
    r.get_messages(12345, offset=0, peek=True)
    assert r.params.get("id") == of_reads.PEEK_CURSOR, r.params


@_harness.xfail(reason="NIV counterexample: of_write._may_have_sent returns True on pre_wire refusal SendDispatchExpired", strict=True)
def case_xfail_may_have_sent_vs_pre_wire():
    exc = of_pacing.SendDispatchExpired("expired")
    assert send_ops.pre_wire(exc) is True
    assert of_write._may_have_sent(exc) is False


_harness.run()
