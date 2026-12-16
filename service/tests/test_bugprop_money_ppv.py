#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import fanvue_revenue_decide as frd  # noqa: E402
import of_promos  # noqa: E402
import purchase_poll_decide as ppd  # noqa: E402
import script_fill_decide as sfd  # noqa: E402

settings.register_profile(
    "npt_ci",
    max_examples=50,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "deep",
    max_examples=500,
    derandomize=False,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "npt_ci"))

_BASE_DT = datetime(2026, 12, 1, 12, 0, 0)


def case_bcb300cff9_normalise_of_promo_cap_is_claims_plus_left():
    @given(
        claims=st.integers(min_value=0, max_value=10_000),
        left=st.integers(min_value=0, max_value=10_000),
        can_claim=st.sampled_from([True, False, None]),
        is_finished=st.booleans(),
    )
    def prop(claims, left, can_claim, is_finished):
        item = {
            "id": 123,
            "claimsCount": claims,
            "subscribeCounts": left,
            "canClaim": can_claim,
            "isFinished": is_finished,
            "price": 5,
        }
        out = of_promos.normalise_of_promo(item)
        if left > 0:
            assert out["subscribe_counts"] == claims + left
            assert out["subscribe_counts"] > claims
        elif can_claim is False and not is_finished:
            assert out["subscribe_counts"] == claims
        else:
            assert out["subscribe_counts"] == 0

    prop()


def case_de85ddf202_refunds_cap_at_remaining_amount():
    @given(
        gross=st.integers(min_value=1, max_value=50_000),
        rev_amounts=st.lists(st.integers(min_value=1, max_value=60_000), min_size=1, max_size=5),
        pending_gross=st.integers(min_value=10, max_value=50_000),
        partial_frac=st.floats(min_value=0.1, max_value=0.9, allow_nan=False, allow_infinity=False),
        cleared_gross=st.integers(min_value=1, max_value=60_000),
    )
    def prop(gross, rev_amounts, pending_gross, partial_frac, cleared_gross):
        held = {"ord-1": frd.Held(status="cleared", gross=gross, net=gross)}
        revs = [
            SimpleNamespace(order_id=f"rev-{i}", parent="ord-1", status="refunded", gross=-amt)
            for i, amt in enumerate(rev_amounts)
        ]
        ops = frd.plan([], held, reversals=revs)
        total_delta = sum(op.lifetime_delta for op in ops)
        assert -gross <= total_delta <= 0
        assert gross + total_delta >= 0

        p_amt = max(1, min(pending_gross - 1, int(pending_gross * partial_frac)))
        held_p = {
            "ord-p": frd.Held(
                status="pending",
                gross=pending_gross,
                net=pending_gross,
                partials=(("rev-p", p_amt, "refunded"),),
            )
        }
        row_p = SimpleNamespace(order_id="ord-p", status="cleared", gross=cleared_gross, net=cleared_gross)
        ops_p = frd.plan([row_p], held_p)
        assert len(ops_p) == 1 and ops_p[0].action == "patch_status"
        expected_delta = max(0, cleared_gross - p_amt) - max(0, pending_gross - p_amt)
        assert ops_p[0].lifetime_delta == expected_delta

    prop()


def case_70814da256_full_reversal_status_uses_all_reversals():
    @given(
        splits=st.lists(st.integers(min_value=1, max_value=10_000), min_size=2, max_size=4),
        statuses=st.lists(st.sampled_from(["chargedback", "refunded"]), min_size=4, max_size=4),
    )
    def prop(splits, statuses):
        k = len(splits)
        used_statuses = statuses[:k]
        gross = sum(splits)
        held = {"ord-1": frd.Held(status="cleared", gross=gross, net=gross)}
        revs = [
            SimpleNamespace(order_id=f"rev-{i}", parent="ord-1", status=used_statuses[i], gross=-splits[i])
            for i in range(k)
        ]
        ops = frd.plan([], held, reversals=revs)
        full_ops = [op for op in ops if op.action == "reverse"]
        assert len(full_ops) == 1
        expected = "chargedback" if "chargedback" in used_statuses else "refunded"
        assert full_ops[0].status == expected

    prop()


def case_fd4ef6c6bb_partly_refunded_pending_clears_to_reversed_when_zero():
    @given(
        pending_gross=st.integers(min_value=10, max_value=50_000),
        partial_amt=st.integers(min_value=1, max_value=49_999),
        extra_cleared=st.integers(min_value=1, max_value=20_000),
        is_cb=st.booleans(),
    )
    def prop(pending_gross, partial_amt, extra_cleared, is_cb):
        p_amt = min(partial_amt, pending_gross - 1) if partial_amt >= pending_gross else partial_amt
        st_kind = "chargedback" if is_cb else "refunded"
        held = {
            "ord-1": frd.Held(
                status="pending",
                gross=pending_gross,
                net=pending_gross,
                partials=(("rev-1", p_amt, st_kind),),
            )
        }
        row_zero = SimpleNamespace(order_id="ord-1", status="cleared", gross=p_amt, net=p_amt)
        ops_zero = frd.plan([row_zero], held)
        assert len(ops_zero) == 1
        assert ops_zero[0].action == "patch_status"
        assert ops_zero[0].status == st_kind

        row_pos = SimpleNamespace(
            order_id="ord-1",
            status="cleared",
            gross=p_amt + extra_cleared,
            net=p_amt + extra_cleared,
        )
        ops_pos = frd.plan([row_pos], held)
        assert len(ops_pos) == 1
        assert ops_pos[0].action == "patch_status"
        assert ops_pos[0].status == "cleared"

    prop()


def case_e4a0bba04d_cursor_cycle_splits_wide_window():
    @given(
        span_s=st.integers(min_value=2, max_value=86400),
        cursor=st.text(alphabet="abcdef0123456789", min_size=1, max_size=12),
    )
    def prop(span_s, cursor):
        w = frd.Windows.first(_BASE_DT)
        lo = _BASE_DT - timedelta(seconds=span_s)
        hi = _BASE_DT
        w.open["recent"] = frd.Walk(start=lo, end=hi, cursor=cursor, cursors=frozenset({cursor}))
        res = frd.cycled(w, "recent", _BASE_DT)
        assert res == "window_split"
        nxt = w.open["recent"]
        assert nxt.cursor is None
        assert nxt.cursors == frozenset()
        assert nxt.piece == (lo + (hi - lo) / 2, hi)
        assert nxt.piece[0] > lo and nxt.piece[1] == hi

    prop()


def case_97a4643c29_unsplittable_cursor_cycle_retries_once_then_abandons():
    @given(
        span_ms=st.integers(min_value=0, max_value=1999),
        cursor=st.text(alphabet="abcdef0123456789", min_size=1, max_size=12),
    )
    def prop(span_ms, cursor):
        w = frd.Windows.first(_BASE_DT)
        lo = _BASE_DT - timedelta(milliseconds=span_ms)
        hi = _BASE_DT
        w.open["recent"] = frd.Walk(start=lo, end=hi, cursor=cursor, cursors=frozenset({cursor}))
        first = frd.cycled(w, "recent", _BASE_DT)
        assert first == "cursor_cycle"
        assert w.open["recent"].cycles == 1
        assert cursor in w.open["recent"].retried
        second = frd.cycled(w, "recent", _BASE_DT)
        assert second == "cycle_abandoned"
        assert "recent" not in w.open

    prop()


def case_906f5c11c7_cycling_by_id_batch_halves_before_abandoning():
    @given(
        ids=st.lists(st.text(alphabet="abcdef0123456789", min_size=3, max_size=10), min_size=2, max_size=16, unique=True),
        pending=st.booleans(),
    )
    def prop(ids, pending):
        w = frd.Windows.first(_BASE_DT)
        w.open["by_id"] = frd.Walk(None, None, ids=tuple(ids), cursor="c1", cursors=frozenset({"c1"}), cycles=1, pending=pending)
        res = frd.cycled(w, "by_id", _BASE_DT)
        assert res == "batch_split"
        assert w.open["by_id"].ids == tuple(ids[:len(ids) // 2])
        assert w.abandoned == {}
        if pending:
            assert w.pending_after == ids[len(ids) // 2 - 1]

        w_one = frd.Windows.first(_BASE_DT)
        w_one.open["by_id"] = frd.Walk(None, None, ids=(ids[0],), cursor="c1", cursors=frozenset({"c1"}), cycles=1)
        res_one = frd.cycled(w_one, "by_id", _BASE_DT)
        assert res_one == "cycle_abandoned"
        assert ids[0] in w_one.abandoned

    prop()


def case_d51a90c0ce_abandoned_order_excluded_until_cooldown_expires():
    @given(
        oid=st.text(alphabet="abcdef", min_size=3, max_size=10),
        other=st.text(alphabet="ghijkl", min_size=3, max_size=10),
        before_s=st.integers(min_value=1, max_value=86399),
        after_s=st.integers(min_value=0, max_value=86400),
    )
    def prop(oid, other, before_s, after_s):
        w = frd.Windows.first(_BASE_DT)
        w.parents[oid] = {}
        w.parents[other] = {}
        until = _BASE_DT + frd.ABANDONED_FOR
        w.abandoned[oid] = until
        got_before = frd.parent_ids(w, until - timedelta(seconds=before_s))
        assert oid not in got_before
        assert other in got_before
        got_after = frd.parent_ids(w, until + timedelta(seconds=after_s))
        assert oid in got_after
        assert oid not in w.abandoned

    prop()


def case_6a2caf7f07_reconnect_poll_respects_60s_gap_and_hold():
    @given(
        t=st.sampled_from(["fast", "slow", None]),
        last_s=st.floats(min_value=1000.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        gap_s=st.floats(min_value=0.0, max_value=180.0, allow_nan=False, allow_infinity=False),
        is_held=st.booleans(),
    )
    def prop(t, last_s, gap_s, is_held):
        now = last_s + gap_s
        state = ppd.PollState(
            last_reconnect_s=last_s,
            held_at=now - 1.0 if is_held else None,
            hold_s=60.0 if is_held else 0.0,
        )
        got = ppd.reconnect_poll(state, t, now)
        if t is None or is_held:
            assert got is False
        else:
            assert got is (gap_s >= ppd.RECONNECT_GAP_S)

    prop()


def case_045e3f5d87_clashing_template_hint_ignored_keeps_monotone_prices():
    @given(
        p_low=st.integers(min_value=500, max_value=5000),
        p_gap=st.integers(min_value=100, max_value=5000),
        hint=st.integers(min_value=300, max_value=15000),
        slice_mid=st.integers(min_value=500, max_value=10000),
    )
    def prop(p_low, p_gap, hint, slice_mid):
        p_high = p_low + p_gap
        opts = [
            {"id": 1, "step": 1, "role": sfd.PAID, "price_cents": p_low, "bound": p_low, "hint": None, "flags": []},
            {"id": 2, "step": 2, "role": sfd.PAID, "price_cents": 0, "bound": None, "hint": hint, "flags": []},
            {"id": 3, "step": 3, "role": sfd.PAID, "price_cents": p_high, "bound": p_high, "hint": None, "flags": []},
        ]
        out = sfd._set_prices(opts, {2: slice_mid})
        assert p_low <= out[2] <= p_high
        if p_low <= hint <= p_high:
            assert out[2] == hint
            assert "template_price" in opts[1]["flags"]
        else:
            assert "template_price" not in opts[1]["flags"]

    prop()


_harness.run()
