#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import asyncio  # noqa: E402
import collections  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402
from starlette.datastructures import QueryParams  # noqa: E402

import badge_reads_decide as brd  # noqa: E402
import csv_export  # noqa: E402
import dm_rate  # noqa: E402
import events_decide as ed  # noqa: E402
import isotime  # noqa: E402
import shared_refresher_decide as srd  # noqa: E402
import stats_window  # noqa: E402
import unread_total_decide as utd  # noqa: E402
import vault_of_folders  # noqa: E402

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

_SAFE_WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=14)


def case_524a7e5f72_parse_iso_converts_offsets_and_strips_spaces():
    @given(
        epoch_s=st.integers(min_value=1_600_000_000, max_value=1_900_000_000),
        offset_min=st.integers(min_value=-720, max_value=720),
        pad_l=st.sampled_from(["", " ", "  "]),
        pad_r=st.sampled_from(["", " ", "\t"]),
        bad=st.sampled_from([None, "", "   ", 12345, "not-a-timestamp"]),
    )
    def prop(epoch_s, offset_min, pad_l, pad_r, bad):
        utc_dt = datetime.fromtimestamp(epoch_s, tz=timezone.utc)
        tz = timezone(timedelta(minutes=offset_min))
        local_iso = utc_dt.astimezone(tz).isoformat()
        parsed = isotime.parse_iso(f"{pad_l}{local_iso}{pad_r}")
        assert parsed == utc_dt.replace(tzinfo=None)
        assert isotime.parse_iso(bad) is None

    prop()


def case_f15207eb98_csv_safe_cell_allows_lone_dash_and_numbers_guards_formulas():
    @given(
        sign=st.sampled_from(["", "+", "-"]),
        whole=st.integers(min_value=0, max_value=999_999),
        frac=st.one_of(st.none(), st.integers(min_value=0, max_value=99)),
        prefix=st.sampled_from(["=", "+", "-", "@"]),
        payload=_SAFE_WORD.filter(lambda s: not s.isdigit()),
        ws=st.sampled_from(["", " ", "  ", "\t"]),
    )
    def prop(sign, whole, frac, prefix, payload, ws):
        assert csv_export.safe_cell("-") == "-"
        num = f"{sign}{whole}" if frac is None else f"{sign}{whole}.{frac}"
        assert csv_export.safe_cell(num) == num
        formula = f"{ws}{prefix}{payload}"
        assert csv_export.safe_cell(formula) == "'" + formula

    prop()


def case_9f86cab99f_stats_guard_rounds_dst_fall_back_window():
    @given(
        base_epoch=st.integers(min_value=1_700_000_000, max_value=1_800_000_000),
        extra_min=st.integers(min_value=1, max_value=700),
        over_min=st.integers(min_value=750, max_value=2880),
    )
    def prop(base_epoch, extra_min, over_min):
        start = datetime.fromtimestamp(base_epoch, tz=timezone.utc)
        end_ok = start + timedelta(days=stats_window.MAX_WINDOW_DAYS, minutes=extra_min)
        req_ok = SimpleNamespace(query_params=QueryParams({"from": start.isoformat(), "to": end_ok.isoformat()}))
        stats_window.stats_guard(req_ok)

        end_bad = start + timedelta(days=stats_window.MAX_WINDOW_DAYS, minutes=over_min)
        req_bad = SimpleNamespace(query_params=QueryParams({"from": start.isoformat(), "to": end_bad.isoformat()}))
        try:
            stats_window.stats_guard(req_bad)
        except HTTPException as exc:
            assert exc.status_code == 413
            assert exc.detail["code"] == "stats_window_too_long"
        else:
            raise AssertionError("expected 413 stats_window_too_long")

    prop()


def case_e2831d0096_vault_folder_flag_rejects_non_bool_json():
    @given(
        key=_SAFE_WORD,
        default=st.booleans(),
        val=st.booleans(),
        bad=st.sampled_from(["false", "true", "0", "1", 0, 1, [], {}]),
    )
    def prop(key, default, val, bad):
        assert vault_of_folders._flag({}, key, default) is default
        assert vault_of_folders._flag({key: None}, key, default) is default
        assert vault_of_folders._flag({key: val}, key, default) is val
        try:
            vault_of_folders._flag({key: bad}, key, default)
        except HTTPException as exc:
            assert exc.status_code == 400
            assert exc.detail["error"] == f"bad_{key}"
        else:
            raise AssertionError("expected 400 bad_<key>")

    prop()


def case_8260367050_decide_ring_excludes_unringed_typing_and_bumps():
    @given(
        unringed=st.sampled_from(["chat_bumped", "chat_typing"]),
        aid=_SAFE_WORD,
        seq0=st.integers(min_value=0, max_value=500),
    )
    def prop(unringed, aid, seq0):
        st0 = ed.Rings(epoch="e1", seq=seq0, rings={})
        ev_skip = ed.Published(frame={unringed: {"id": 1}, "__account_id": aid})
        st1 = ed.decide_ring(st0, ev_skip)
        assert st1 is st0
        assert st1.seq == seq0

        ev_keep = ed.Published(frame={"api2_chat_message": {"id": 2}, "__account_id": aid})
        st2 = ed.decide_ring(st0, ev_keep)
        assert st2.seq == seq0 + 1

    prop()


def case_d38589462c_amber_slot_never_ages_out_when_stamped():
    @given(
        n=st.integers(min_value=0, max_value=500),
        at=st.one_of(st.none(), st.integers(min_value=0, max_value=2_000_000_000_000)),
    )
    def prop(n, at):
        assert utd.amber_slot(None) == {"amber": None, "amber_at": None}
        got = utd.amber_slot((n, at))
        assert got["amber_at"] == at
        assert got["amber"] == (None if at is None else n)

    prop()


def case_e2282bb33d_mute_changes_detects_remote_mute_and_respects_fence():
    @given(
        fan=st.integers(min_value=1, max_value=10**6),
        old_muted=st.booleans(),
        asked_at=st.integers(min_value=10_000, max_value=10**8),
        delta=st.integers(min_value=-5000, max_value=5000),
    )
    def prop(fan, old_muted, asked_at, delta):
        new_muted = not old_muted
        held = {fan: (old_muted, asked_at + delta)}
        unread_rows = [{"withUser": {"id": fan}, "isMutedNotifications": new_muted}]
        got = brd.mute_changes(None, None, unread_rows, held, asked_at)
        if delta > 0:
            assert got == {}
        else:
            assert got == {fan: new_muted}

    prop()


def case_929c3abfdc_window_due_runs_first_ask_and_reconnects():
    @given(
        window_at=st.one_of(st.none(), st.floats(min_value=10.0, max_value=1000.0, allow_nan=False, allow_infinity=False)),
        ws_since=st.one_of(st.none(), st.floats(min_value=10.0, max_value=1000.0, allow_nan=False, allow_infinity=False)),
        asked=st.booleans(),
        first=st.booleans(),
    )
    def prop(window_at, ws_since, asked, first):
        got = srd.window_due(window_at, ws_since, asked, first)
        if window_at is None:
            assert got is (asked and first)
        else:
            assert got is (ws_since is None or ws_since > window_at or asked)

    prop()


def case_654ccf78df_feed_noise_drops_other_creators_keeps_own():
    @given(
        kind=st.sampled_from(sorted(ed.FEED_POST_TYPES)),
        own=st.integers(min_value=1, max_value=10**6),
        other=st.integers(min_value=1, max_value=10**6),
    )
    def prop(kind, own, other):
        assert ed.is_feed_noise({kind: {"user_id": own}}, str(own)) is False
        assert ed.is_feed_noise({kind: {"user_id": other}}, str(own)) is (other != own)
        assert ed.is_feed_noise({"api2_chat_message": {"user_id": other}}, str(own)) is False

    prop()


def case_c26d54a7f9_dm_rate_wait_for_zero_below_cap_positive_at_cap():
    @given(
        cap=st.integers(min_value=1, max_value=15),
        now=st.floats(min_value=1000.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        offsets=st.lists(
            st.floats(min_value=0.0, max_value=dm_rate.WINDOW_S - 1.0, allow_nan=False, allow_infinity=False),
            max_size=20,
        ),
    )
    def prop(cap, now, offsets):
        w = dm_rate.Window(sent=collections.deque([[now - dt] for dt in offsets] + [[now - dm_rate.WINDOW_S - dm_rate.SLACK_S - 5.0]]))
        wait = w.wait_for(now, cap)
        assert len(w.sent) == len(offsets)
        if len(offsets) < cap:
            assert wait == 0.0
        else:
            times = sorted(now - dt for dt in offsets)
            expected = max(0.0, times[len(times) - cap] + dm_rate.WINDOW_S + dm_rate.SLACK_S - now)
            assert abs(wait - expected) < 1e-9
            assert wait > 0.0

        async def _take_and_release():
            dm_rate._reset()
            aid = "acc-release-prop"
            win = dm_rate._window(aid)
            win.clock = lambda: now
            for i in range(cap - 1):
                win.sent.append([now - 1.0 - i * 0.01])
            before = win.wait_for(now, cap)
            assert before == 0.0
            with patch.object(dm_rate, "limit", lambda: cap):
                await dm_rate.turn(aid, operator=False)
                assert win.wait_for(now, cap) > 0.0
                dm_rate.release(aid)
                assert win.wait_for(now, cap) == before
            dm_rate._reset()

        asyncio.run(_take_and_release())

    prop()


_harness.run()
