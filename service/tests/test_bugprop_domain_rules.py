#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import _harness  # noqa: E402
import env_knob  # noqa: E402
import mass_queue_decide as mqd  # noqa: E402
import of_ws_decide as owd  # noqa: E402
import open_catchup_decide as ocd  # noqa: E402
import remote_login_decide as rld  # noqa: E402
import transaction_ingest_decide as tid  # noqa: E402
import ultra_decide as ud  # noqa: E402
import vault_of_folders_decide as vfd  # noqa: E402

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

_SAFE_ID = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=16)


def case_663697937a_mass_queue_nobody_left_refusal_names_cause_and_nothing_sent():
    @given(
        asked=st.integers(min_value=1, max_value=5000),
        listed_out=st.integers(min_value=1, max_value=5000),
    )
    def prop(asked, listed_out):
        msg_excl = mqd.nobody_left_refusal(asked, listed_out)
        assert "excluded lists" in msg_excl and str(listed_out) in msg_excl and "nothing was sent" in msg_excl

        msg_skip = mqd.nobody_left_refusal(asked, 0)
        assert "skipped" in msg_skip and f"{asked} of {asked}" in msg_skip and "nothing was sent" in msg_skip

        msg_empty = mqd.nobody_left_refusal(0, 0)
        assert "no fan, list or online audience" in msg_empty and "nothing was sent" in msg_empty

    prop()


def case_49976bec33_of_ws_backoff_resets_after_reset_after_s_and_doubles_below():
    @given(
        backoff=st.sampled_from([2, 4, 8, 16, 32, owd.RECONNECT_MAX_S]),
        long_up=st.floats(min_value=owd.RESET_AFTER_S, max_value=3600.0, allow_nan=False, allow_infinity=False),
        short_up=st.floats(min_value=0.0, max_value=owd.RESET_AFTER_S - 0.1, allow_nan=False, allow_infinity=False),
    )
    def prop(backoff, long_up, short_up):
        st0 = owd.Pump(backoff=backoff, dead=0)
        _, eff_reset = owd.decide(st0, owd.Failed(up_s=long_up))
        assert isinstance(eff_reset, owd.Wait)
        assert eff_reset.s == owd.RECONNECT_MIN_S

        st_short, eff_short = owd.decide(st0, owd.Failed(up_s=short_up))
        assert isinstance(eff_short, owd.Wait)
        assert eff_short.s == backoff
        assert st_short.backoff == min(backoff * 2, owd.RECONNECT_MAX_S)

    prop()


def case_379124fdf1_of_ws_dead_session_retries_exact_count_then_gives_up():
    @given(
        reason=_SAFE_ID,
        up_s=st.one_of(st.none(), st.floats(min_value=0.0, max_value=30.0, allow_nan=False, allow_infinity=False)),
    )
    def prop(reason, up_s):
        st_cur = owd.Pump()
        for step in range(1, owd.DEAD_RETRIES + 1):
            st_cur, eff = owd.decide(st_cur, owd.Failed(dead_reason=reason, up_s=up_s))
            assert isinstance(eff, owd.Wait)
            assert eff.retry == step
            assert st_cur.dead == step
        _, final_eff = owd.decide(st_cur, owd.Failed(dead_reason=reason, up_s=up_s))
        assert final_eff == owd.GiveUp(reason)

    prop()


def case_9b768296f5_open_catchup_more_pages_past_recent_outbound_rows():
    @given(
        fan_id=st.integers(min_value=1, max_value=10**8),
        creator_id=st.integers(min_value=10**8 + 1, max_value=10**9),
        msg_id=st.integers(min_value=1, max_value=10**9),
        mins_before_anchor=st.integers(min_value=0, max_value=4),
    )
    def prop(fan_id, creator_id, msg_id, mins_before_anchor):
        anchor = datetime(2026, 12, 11, 12, 0, 0)
        recent_at = (anchor - timedelta(minutes=mins_before_anchor)).isoformat() + "Z"
        old_at = (anchor - timedelta(hours=2)).isoformat() + "Z"
        outbound_recent = [{
            "withUser": {"id": fan_id},
            "lastMessage": {"id": msg_id, "fromUser": {"id": creator_id}, "createdAt": recent_at},
        }]
        outbound_old = [{
            "withUser": {"id": fan_id},
            "lastMessage": {"id": msg_id, "fromUser": {"id": creator_id}, "createdAt": old_at},
        }]
        assert ocd.more(outbound_recent, anchor) is True
        assert ocd.more(outbound_old, anchor) is False
        assert ocd.gap_heads(outbound_recent, {(fan_id, msg_id)}, anchor) == {fan_id: msg_id}

    prop()


def case_1c0a7a9081_remote_login_step_requires_two_polls_for_uid_before_logged_in():
    @given(
        uid=_SAFE_ID,
        other_uid=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=10),
        t0=st.floats(min_value=1.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
    )
    def prop(uid, other_uid, t0):
        st0 = rld.Drive()
        st1, eff1 = rld.login_step(st0, rld.Poll(now=t0, uid=uid, otp=False), site="OnlyFans")
        assert isinstance(eff1, rld.Idle)
        assert st1.uid_seen == uid

        st_reset, eff_otp = rld.login_step(st1, rld.Poll(now=t0 + 1.0, uid=uid, otp=True), site="OnlyFans")
        assert st_reset.uid_seen is None
        assert not isinstance(eff_otp, rld.LoggedIn)

        st2, eff2 = rld.login_step(st1, rld.Poll(now=t0 + 2.0, uid=uid, otp=False), site="OnlyFans")
        assert eff2 == rld.LoggedIn(uid)

        st_diff, eff_diff = rld.login_step(st1, rld.Poll(now=t0 + 2.0, uid=other_uid, otp=False), site="OnlyFans")
        assert isinstance(eff_diff, rld.Idle)
        assert st_diff.uid_seen == other_uid

    prop()


def case_4a5691a4ad_tx_scan_after_failure_counts_full_walk_only_past_pre_page_proxy_refusal():
    @given(
        prev_fails=st.integers(min_value=0, max_value=10),
        reached=st.booleans(),
        proxy_refusal=st.booleans(),
    )
    def prop(prev_fails, reached, proxy_refusal):
        now = datetime(2026, 11, 11, 12, 0, 0)
        st0 = tid.ScanState(full_walk_failures=prev_fails)
        st1 = tid.scan_after_failure(
            st0, now=now, proxy_refusal=proxy_refusal, error="boom", full_at=now, reached=reached
        )
        should_count = reached or not proxy_refusal
        assert st1.full_walk_failures == (prev_fails + 1 if should_count else prev_fails)
        assert (st1.last_error or "").startswith(tid._FULL_FAILED_PREFIX) is should_count

    prop()


def case_de7ca9bac2_tx_scan_after_success_queues_gap_when_refresh_stops_short_of_newest():
    @given(gap_hours=st.integers(min_value=1, max_value=48))
    def prop(gap_hours):
        oldest = datetime(2026, 10, 1, 0, 0, 0)
        newest = datetime(2026, 11, 1, 0, 0, 0)
        rows_min = newest + timedelta(hours=gap_hours)
        rows_max = rows_min + timedelta(hours=2)
        now = rows_max + timedelta(minutes=5)
        st0 = tid.ScanState(
            fully_backfilled=True,
            oldest_seen_occurred_at=oldest,
            newest_seen_occurred_at=newest,
        )
        res = tid.scan_after_success(
            st0,
            mode="refresh",
            inserted=10,
            patched=0,
            last_marker=100,
            rows_min=rows_min,
            rows_max=rows_max,
            floor_reached=False,
            now=now,
        )
        assert res.outcome == "gap_queued"
        assert res.state.newest_seen_occurred_at == newest

    prop()


def case_d9836d8b5b_ultra_step_end_records_ended_at_only_when_provided():
    @given(
        step_id=_SAFE_ID,
        ts_sec=st.integers(min_value=1_700_000_000, max_value=1_800_000_000),
        ok=st.booleans(),
    )
    def prop(step_id, ts_sec, ok):
        ended_at = datetime.fromtimestamp(ts_sec, timezone.utc).replace(tzinfo=None).isoformat() + "Z"
        result = {"ok": True, "id": "123"} if ok else {"ok": False, "error": {"detail": "err"}}
        with_ts = ud.step_end(step_id, "read", result, ended_at=ended_at)
        assert with_ts.get("ended_at") == ended_at

        no_ts = ud.step_end(step_id, "read", result, ended_at=None)
        assert "ended_at" not in no_ts

    prop()


def case_71d4fe711a_vault_parse_threshold_preserves_zero_clamps_ints_and_rejects_junk():
    @given(
        default=st.integers(min_value=1, max_value=8),
        top=st.integers(min_value=1, max_value=16),
        raw_int=st.integers(min_value=-20, max_value=40),
        bad=st.sampled_from([True, False, 1.5, "abc", [], {}]),
    )
    def prop(default, top, raw_int, bad):
        assert vfd.parse_threshold(0, default, top) == 0
        assert vfd.parse_threshold("0", default, top) == 0
        assert vfd.parse_threshold(None, default, top) == default
        assert vfd.parse_threshold("", default, top) == default
        assert vfd.parse_threshold(raw_int, default, top) == max(0, min(top, raw_int))
        assert vfd.parse_threshold(str(raw_int), default, top) == max(0, min(top, raw_int))
        try:
            vfd.parse_threshold(bad, default, top)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad!r}")

    prop()


def case_c9978bb3eb_env_float_falls_back_on_malformed_nonfinite_or_below_lo():
    @given(
        default=st.floats(min_value=1.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        lo=st.floats(min_value=0.0, max_value=10.0, allow_nan=False, allow_infinity=False),
        good_delta=st.floats(min_value=0.0, max_value=50.0, allow_nan=False, allow_infinity=False),
        bad=st.sampled_from(["", "   ", "not_a_num", "nan", "inf", "-inf"]),
    )
    def prop(default, lo, good_delta, bad):
        key = "_NPT_TEST_ENV_FLOAT"
        good_val = lo + good_delta
        with patch.dict(os.environ, {key: repr(good_val)}, clear=False):
            assert env_knob.env_float(key, default, lo=lo) == good_val
        with patch.dict(os.environ, {key: bad}, clear=False):
            assert env_knob.env_float(key, default, lo=lo) == default
        with patch.dict(os.environ, {key: repr(lo - 0.5)}, clear=False):
            assert env_knob.env_float(key, default, lo=lo) == default

    prop()


if __name__ == "__main__":
    _harness.run()
