import _harness

import math
import os
import sqlite3
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

import attribution_pair
import event_transcode_decide as etd
import of_coerce
import shift_time
import tx_rollup
import vault_folder_prices as vfp
from automations import _price_jev, full_ai_sell as fs

settings.register_profile("ci", max_examples=50, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


def case_proved_tx_rollup_net_or_80_sql_exact_integer_floor():
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (amount_cents INTEGER, net_cents INTEGER)")
        expr = tx_rollup.net_or_80_sql()
        checked = 0
        for net in (None, -500, 0, 777):
            for amount in range(-1000, 1001):
                got = con.execute(
                    f"SELECT {expr} FROM (SELECT ? AS amount_cents, ? AS net_cents)",
                    (amount, net),
                ).fetchone()[0]
                want = net if net is not None else (amount * 8) // 10
                assert got == want, (amount, net, got, want)
                checked += 1
        assert checked == 4 * 2001
    finally:
        con.close()


def case_proved_vault_folder_prices_parse_cents_and_ref():
    checked = 0
    for bad in (None, "", "1000", True, False, float("nan"), float("inf"), float("-inf"), -1000, -1, 1000.5):
        assert vfp.parse_cents(bad) is None, bad
        checked += 1
    for c in range(0, vfp.MAX_CENTS + 1001):
        want = c if vfp.MIN_CENTS <= c <= vfp.MAX_CENTS else None
        assert vfp.parse_cents(c) == want, c
        assert vfp.parse_cents(float(c)) == want, c
        checked += 1
    assert vfp.parse_ref("vf:123") == "vf:123"
    assert vfp.parse_ref("of:abc_1-2") == "of:abc_1-2"
    for bad_ref in ("", "vf:", "vf:-1", "of:", "xx:1", "vf:1;DROP"):
        assert vfp.parse_ref(bad_ref) is None, bad_ref
    assert checked == 11 + vfp.MAX_CENTS + 1001


def case_prop_money_pricing_and_haggle_invariants():
    @given(
        list_cents=st.integers(min_value=fs.MIN_CENTS, max_value=fs.MAX_CENTS),
        asked=st.one_of(st.none(), st.integers(min_value=0, max_value=50000)),
    )
    def _check_haggle(list_cents, asked):
        got = fs.clamp_quote(list_cents, asked)
        least = -(-67 * list_cents // 100)
        assert isinstance(got, int)
        assert got % 100 == 0 or got == list_cents
        if list_cents % 100 == 0:
            assert got % 100 == 0
        assert fs.MIN_CENTS <= got <= list_cents
        assert got >= least

    @given(score=st.floats(min_value=-10.0, max_value=20.0, allow_nan=False, allow_infinity=False))
    def _check_price_jev(score):
        c = _price_jev.cents_of(score)
        assert isinstance(c, int)
        assert _price_jev.MIN_CENTS <= c <= _price_jev.MAX_CENTS
        assert c % 500 == 0

    _check_haggle()
    _check_price_jev()


def case_prop_attribution_pair_and_adopt_windows():
    base = datetime(2026, 6, 1, 12, 0, 0)

    @given(
        ph_specs=st.lists(
            st.tuples(
                st.sampled_from(["hi babe", "check <br/> this", "  hi   babe "]),
                st.integers(min_value=0, max_value=600),
                st.one_of(st.none(), st.integers(min_value=1, max_value=3)),
            ),
            max_size=12,
        ),
        real_specs=st.lists(
            st.tuples(
                st.sampled_from(["hi babe", "check\nthis", "other"]),
                st.integers(min_value=0, max_value=600),
                st.one_of(st.none(), st.integers(min_value=1, max_value=3)),
            ),
            max_size=12,
        ),
        max_s=st.floats(min_value=0.0, max_value=300.0, allow_nan=False, allow_infinity=False),
    )
    def _check_pair(ph_specs, real_specs, max_s):
        phs = [
            SimpleNamespace(body=b, created_at=base + timedelta(seconds=t), message_id=100 + i, mass_run_id=mr)
            for i, (b, t, mr) in enumerate(ph_specs)
        ]
        reals = [
            SimpleNamespace(body=b, created_at=base + timedelta(seconds=t), message_id=1000 + i, mass_run_id=mr)
            for i, (b, t, mr) in enumerate(real_specs)
        ]
        pairs = attribution_pair.pair_placeholders(phs, reals, max_s)
        used_ph = [p.message_id for p, _ in pairs]
        used_real = [r.message_id for _, r in pairs]
        assert len(used_ph) == len(set(used_ph))
        assert len(used_real) == len(set(used_real))
        for p, r in pairs:
            assert attribution_pair._norm_body(p.body) == attribution_pair._norm_body(r.body)
            assert abs((r.created_at - p.created_at).total_seconds()) <= max_s + 1e-9
            if r.mass_run_id is not None:
                assert p.mass_run_id == r.mass_run_id

    @given(
        offsets=st.lists(st.integers(min_value=-10000, max_value=10000), max_size=25),
        span_s=st.integers(min_value=0, max_value=600),
    )
    def _check_windows(offsets, span_s):
        stamps = [base + timedelta(seconds=o) for o in offsets]
        span = timedelta(seconds=span_s)
        wins = attribution_pair.adopt_windows(stamps, span)
        for lo, hi in wins:
            assert lo <= hi
        for (_, hi1), (lo2, _) in zip(wins, wins[1:]):
            assert hi1 < lo2
        for t in stamps:
            assert any(lo <= t - span and t + span <= hi for lo, hi in wins)

    _check_pair()
    _check_windows()


@_harness.xfail(reason="NIV product-decision counterexample: shift_occurrences returns inverted (start > end) on Europe/Berlin DST gap (pinned test_shift_time.py:117)", strict=True)
def case_xfail_shift_time_dst_inverted_span():
    sh = SimpleNamespace(
        start_utc=datetime(2026, 3, 28, 1, 30),
        end_utc=datetime(2026, 3, 28, 2, 0),
        tz="Europe/Berlin",
        repeat_days="[7]",
        repeat_until=None,
        cancelled_dates=None,
    )
    occ = shift_time.shift_occurrences(sh, datetime(2026, 3, 29, 0, 0), datetime(2026, 3, 30, 0, 0))
    assert occ
    for start, end in occ:
        assert start <= end, (start, end)


@_harness.xfail(reason="NIV counterexample: event_transcode_decide.parse_iso strips +02:00 without UTC conversion (pinned open-findings-triage.md:186)", strict=True)
def case_xfail_parse_iso_strips_tz_without_utc_conversion():
    t_utc = etd.parse_iso("2026-06-01T10:00:00Z")
    t_off = etd.parse_iso("2026-06-01T12:00:00+02:00")
    assert t_utc == t_off, (t_utc, t_off)


def case_of_coerce_cents_or_none_bool_coercion():
    assert of_coerce.cents_or_none(True) == 100
    assert of_coerce.cents_or_none(False) == 0


_harness.run()
