import _harness

import os
import time
from datetime import datetime, timedelta

from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test

import event_transcode_decide as etd
import events_decide as ed
import relay_cache

settings.register_profile("ci", max_examples=50, stateful_step_count=20, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, stateful_step_count=35, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


def _reset_relay_cache():
    relay_cache._cache.clear()
    relay_cache._held.clear()
    relay_cache._active_fetches.clear()
    relay_cache._locks.clear()
    relay_cache._failed.clear()
    relay_cache._written.clear()
    relay_cache._unconfirmed.clear()
    relay_cache._next_sweep_at = 0.0


def case_prop_relay_cache_state_machine():
    orig_mono = time.monotonic
    orig_max = relay_cache._MAX_ENTRIES

    class RelayCacheMachine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            _reset_relay_cache()
            relay_cache._MAX_ENTRIES = 12
            self.now = 1000.0
            time.monotonic = lambda: self.now
            self.model: dict[tuple[str, str, tuple], tuple[int, float]] = {}

        @rule(
            ns=st.sampled_from(["chats", "vault"]),
            acc=st.sampled_from(["a1", "a2"]),
            extra=st.integers(min_value=0, max_value=9),
            val=st.integers(min_value=1, max_value=999),
            ttl=st.floats(min_value=1.0, max_value=60.0, allow_nan=False, allow_infinity=False),
        )
        def put_val(self, ns, acc, extra, val, ttl):
            key = (ns, acc, (extra,))
            ok = relay_cache.put(ns, acc, (extra,), val, ttl)
            assert ok is True
            self.model[key] = (val, self.now + ttl)
            assert relay_cache.peek_fresh(ns, acc, (extra,)) == val

        @rule(
            ns=st.sampled_from(["chats", "vault"]),
            acc=st.sampled_from(["a1", "a2"]),
        )
        def invalidate_ns(self, ns, acc):
            other_cached = {k: relay_cache._cache[k] for k in relay_cache._cache if k[0] != ns or k[1] != acc}
            relay_cache.invalidate(ns, acc)
            for k in list(self.model):
                if k[0] == ns and k[1] == acc:
                    self.model.pop(k, None)
                    assert relay_cache.peek_fresh(*k) is None
            for k, v in other_cached.items():
                assert relay_cache._cache.get(k) == v

        @rule(
            ns=st.sampled_from(["chats", "vault"]),
            acc=st.sampled_from(["a1", "a2"]),
            delta=st.integers(min_value=1, max_value=50),
        )
        def patch_ns(self, ns, acc, delta):
            relay_cache.patch(ns, acc, lambda _ex, v: v + delta)
            for k, (v, exp) in list(self.model.items()):
                if k[0] == ns and k[1] == acc and k in relay_cache._cache:
                    self.model[k] = (v + delta, exp)

        @rule(dt=st.floats(min_value=0.0, max_value=70.0, allow_nan=False, allow_infinity=False))
        def advance_clock(self, dt):
            self.now += dt

        @invariant()
        def check_cap_isolation_and_freshness(self):
            assert len(relay_cache._cache) + len(relay_cache._held) <= relay_cache._MAX_ENTRIES
            for k, (val, exp) in list(self.model.items()):
                got = relay_cache.peek_fresh(*k)
                if exp <= self.now:
                    assert got is None
                elif k in relay_cache._cache:
                    assert got == val

        def teardown(self):
            _reset_relay_cache()

    try:
        run_state_machine_as_test(RelayCacheMachine)
    finally:
        time.monotonic = orig_mono
        relay_cache._MAX_ENTRIES = orig_max
        _reset_relay_cache()


def case_prop_events_decide_ring_and_scope():
    class EventsRingMachine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self.rings = ed.Rings(epoch="e1")
            self.prev_seq = 0

        @rule(
            acc=st.sampled_from(["a1", "a2", "a3"]),
            kind=st.sampled_from(["api2_chat_message", "chat_typing", "chat_bumped", "permissions_changed", "creator_refreshed"]),
            fan=st.integers(min_value=1, max_value=5),
        )
        def publish(self, acc, kind, fan):
            if kind == "permissions_changed":
                frame = {kind: {"ok": True}, "__agency": "ag1"}
            else:
                frame = {kind: {"fan_id": fan, "account_id": acc}, "__account_id": acc}
            nxt = ed.decide_ring(self.rings, ed.Published(frame))
            if kind in ed.UNRINGED_TYPES:
                assert nxt == self.rings
            else:
                assert nxt.seq == self.rings.seq + 1
            self.rings = nxt

        @rule(
            scope=st.sampled_from(["all", "model:a1", "model:a2", "badges", "money"]),
            allowed=st.sampled_from([frozenset({"a1"}), frozenset({"a2"}), frozenset({"a1", "a2"})]),
            since=st.integers(min_value=0, max_value=20),
        )
        def check_replay_and_scope(self, scope, allowed, since):
            for aid in ("a1", "a2", "a3"):
                if ed.sees(scope, allowed, aid, any_scope=True):
                    assert aid in allowed
                if ed.sees(scope, allowed, aid, any_scope=False):
                    assert aid in allowed
            knobs = ed.Knobs(min_rate=10.0, window_ms=50.0, max_window_ms=200.0)
            effs = ed.replay(
                self.rings,
                f"e1.{since}",
                lambda aid: ed.sees(scope, allowed, aid, any_scope=False),
                lambda _f: True,
                knobs,
            )
            assert isinstance(effs[-1], ed.Head)
            for e in effs:
                if isinstance(e, ed.Emit):
                    for fr in e.frames:
                        if "__account_id" in fr:
                            assert fr["__account_id"] in allowed

        @invariant()
        def ring_bounds_and_monotonic_seq(self):
            assert self.rings.seq >= self.prev_seq
            self.prev_seq = self.rings.seq
            for ring in self.rings.rings.values():
                assert len(ring) <= ed.RING_MAX
                seqs = [s for s, _ in ring]
                assert seqs == sorted(seqs)

    run_state_machine_as_test(EventsRingMachine)

    @given(
        frames=st.lists(
            st.tuples(
                st.sampled_from(["chat_typing", "chat_queue_update", "api2_chat_message"]),
                st.sampled_from(["a1", "a2"]),
                st.integers(min_value=1, max_value=4),
                st.integers(min_value=1, max_value=100),
            ),
            max_size=20,
        )
    )
    def _check_coalesce(frames):
        raw = [
            {k: ({"fan_id": fid, "seq": seq} if k == "chat_typing" else {"id": fid, "seq": seq}), "__account_id": acc}
            for k, acc, fid, seq in frames
        ]
        out = ed.coalesce(raw)
        assert len(out) <= len(raw)
        keys = [ed._coalesce_key(f) for f in out if ed._coalesce_key(f) is not None]
        assert len(keys) == len(set(keys))

    _check_coalesce()


def case_prop_event_transcode_invariants():
    base = datetime(2026, 6, 1, 12, 0, 0)

    @given(
        ops=st.lists(
            st.tuples(
                st.sampled_from(["chat_queue_finish", "chat_queue_update"]),
                st.integers(min_value=1, max_value=60),
                st.integers(min_value=-1, max_value=50),
                st.booleans(),
                st.floats(min_value=0.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
            ),
            max_size=60,
        )
    )
    def _check_queue_fold(ops):
        ring: etd.Ring = ()
        for etype, qid, total, canceled, now in ops:
            ring = etd.queue_fold(ring, etype, {"id": qid, "total": total, "isCanceled": canceled}, now)
            assert len(ring) <= etd.QUEUE_RING_MAX
            ids = [q for q, _ in ring]
            assert len(ids) == len(set(ids))

    @given(
        batch=st.lists(
            st.tuples(
                st.integers(min_value=0, max_value=1000),
                st.sampled_from(["", None, "alice", "bob"]),
                st.sampled_from(["", None, "Alice", "Bob"]),
                st.sampled_from(["", None, "https://img/a.jpg"]),
            ),
            min_size=1,
            max_size=8,
        )
    )
    def _check_fan_upsert(batch):
        plans = [
            etd.Inbound(
                msg={"account_id": "a1", "fan_id": 7, "created_at": base + timedelta(seconds=dt)},
                from_user={"id": 7, "username": u, "name": n, "avatar": av},
                tip_cents=0,
                image=False,
                has_media=False,
            )
            for dt, u, n, av in batch
        ]
        vals, conflict, _sub = etd.fan_upsert(plans)
        want_max = max(p.msg["created_at"] for p in plans)
        assert vals["last_message_received_at"] == want_max
        assert conflict["last_message_received_at"] == want_max
        for col in ("of_username", "of_display_name", "avatar_url"):
            if col in conflict:
                assert conflict[col] not in ("", None)
        if any(u for _, u, _, _ in batch):
            assert conflict["of_username"]

    @given(
        is_tip=st.sampled_from([False, True, None, 0]),
        price=st.sampled_from([0, 0.0, 5, 10.5, True, False, None, "5"]),
    )
    def _check_money_bust(is_tip, price):
        bust = etd.money_bust({"isTip": is_tip, "price": price})
        if is_tip is False and not isinstance(price, bool) and isinstance(price, (int, float)) and price == 0:
            assert bust is False
        else:
            assert bust is True

    _check_queue_fold()
    _check_fan_upsert()
    _check_money_bust()


_harness.run()
