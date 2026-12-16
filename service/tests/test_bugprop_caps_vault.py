#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import of_pacing  # noqa: E402
import relay_cache  # noqa: E402
import vault_ai_vision_decide as vavd  # noqa: E402
import vault_jev_rules as vjr  # noqa: E402
import vault_topic_folders as vtf  # noqa: E402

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

_SAFE_KEY = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=16)


def case_fdc54312e2_vault_1000_cap_counts_terminal_jev_reject():
    @given(
        target=st.integers(min_value=1, max_value=1000),
        described=st.integers(min_value=0, max_value=40),
        rejected=st.integers(min_value=1, max_value=20),
        pending=st.integers(min_value=0, max_value=20),
        legacy_form=st.booleans(),
    )
    def prop(target, described, rejected, pending, legacy_form):
        rej_blob = (
            {vjr.JEV_KEY: {"status": "error", "error": "TypeSafeBadRequestError: Invalid image dimensions"}}
            if legacy_form
            else {vjr.JEV_KEY: {"status": vjr.REJECTED}}
        )
        assert vavd.is_terminal("error", rej_blob) is True
        rows = (
            [("described", {}) for _ in range(described)]
            + [("error", rej_blob) for _ in range(rejected)]
            + [(None, {}) for _ in range(pending)]
        )
        cov = vavd.coverage(rows, target)
        total = described + rejected + pending
        expected_goal = max(0, min(target, total) - rejected)
        assert cov["terminal"] == rejected
        assert cov["goal"] == expected_goal
        assert cov["remaining"] == max(0, expected_goal - described)

    prop()


def case_08d558b5b5_gave_up_clip_not_current_and_retries_spent():
    @given(
        retries=st.integers(min_value=1, max_value=10),
        legacy=st.booleans(),
    )
    def prop(retries, legacy):
        if legacy:
            fields = {
                vjr.JEV_KEY: {
                    "v": vjr.VERSION,
                    "status": "ok",
                    "lane5": "review",
                    "state": {},
                    "kind": "video",
                    "vv": vjr.VIDEO_VERSION,
                    "frames": [],
                    "review": vjr.HELD,
                    "retries": retries,
                }
            }
        else:
            fields = {
                vjr.JEV_KEY: {
                    "v": vjr.VERSION,
                    "status": vjr.GAVE_UP,
                    "lane5": "review",
                    "state": {},
                    "review": vjr.HELD,
                    "retries": retries,
                }
            }
        assert vjr.gave_up(fields) is True
        assert vjr.retries_spent(fields) is True
        assert vjr.current(fields) is False

    prop()


def case_414303c90e_worst_body_never_hides_bare_or_unsure_frame():
    _VALS = st.sampled_from(["n", "unsure", "y"])

    @given(
        frames=st.lists(
            st.fixed_dictionaries({k: _VALS for k in vjr.BODY}),
            min_size=1,
            max_size=8,
        )
    )
    def prop(frames):
        got = vjr.worst_body(frames)
        for k in vjr.BODY:
            col = [f[k] for f in frames]
            if "y" in col:
                assert got[k] == "y"
            elif all(v == "n" for v in col):
                assert got[k] == "n"
            else:
                assert got[k] == "unsure"

    prop()


def case_81e93287ef_undecoded_free_clip_never_body_free():
    @given(
        bad_frame=st.sampled_from([{"1": "corrupt"}, {"1": []}, {"nn": "bad"}]),
    )
    def prop(bad_frame):
        jev = {
            "v": vjr.VERSION,
            "status": "ok",
            "lane5": "free",
            "state": {},
            "kind": "video",
            "vv": vjr.VIDEO_VERSION,
            "frames": [bad_frame],
            "breasts_bare": "n",
            "crotch_bare": "n",
            "penetration": "n",
        }
        assert vjr.current({vjr.JEV_KEY: jev}) is True
        b = vjr.body(jev)
        assert all(b[k] == vjr.UNDECODED for k in vjr.BODY)
        assert vjr.undecoded(jev) is True
        assert vjr.body_free(jev) is False

    prop()


def case_e548b2f6d5_bare_regions_respects_firm_body_and_paid_lanes():
    @given(
        lane=st.sampled_from(["free", "$10", "$50", "$100"]),
        bb=st.sampled_from(["y", "n", "unsure"]),
        cb=st.sampled_from(["y", "n", "unsure"]),
        pen=st.sampled_from(["y", "n", "unsure"]),
    )
    def prop(lane, bb, cb, pen):
        jev = {
            "v": vjr.VERSION,
            "status": "ok",
            "lane5": lane,
            "state": {},
            "breasts_bare": bb,
            "crotch_bare": cb,
            "penetration": pen,
        }
        b = {"breasts_bare": bb, "crotch_bare": cb, "penetration": pen}
        res = vjr.bare_regions(jev, b)
        assert res is not None
        if bb == "y":
            assert res["breasts_vis"] is True
        if cb == "y":
            assert res["vulva_vis"] is True
        if lane == "$10":
            assert res["breasts_vis"] is True
        if lane == "$50":
            assert res["vulva_vis"] is True
        if lane == "$100":
            assert res["vulva_vis"] or res["anus_vis"]

    prop()


def case_dc31afb151_cf_1015_holds_recovery_until_window_ends():
    @given(
        clean_since=st.floats(min_value=100.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        extra_hold=st.floats(min_value=5.0, max_value=300.0, allow_nan=False, allow_infinity=False),
        frac=st.floats(min_value=0.05, max_value=0.95, allow_nan=False, allow_infinity=False),
    )
    def prop(clean_since, extra_hold, frac):
        hold_until = clean_since + of_pacing.CLEAN_STEP_S + extra_hold
        g = of_pacing._Gate(
            closed=False,
            gap=of_pacing.PAGE_GAP_S,
            floor=None,
            clean_since=clean_since,
            hold_until=hold_until,
        )
        mid_now = clean_since + of_pacing.CLEAN_STEP_S + extra_hold * frac
        of_pacing._step(g, mid_now)
        assert g.gap == of_pacing.PAGE_GAP_S

        of_pacing._step(g, hold_until + 0.01)
        assert g.gap is None or g.gap < of_pacing.PAGE_GAP_S

    prop()


def case_e825cda0dd_adaptive_recovery_sets_double_fail_gap_floor():
    @given(
        fail_gap=st.floats(min_value=of_pacing.MIN_GAP_S, max_value=of_pacing.PAGE_GAP_S, allow_nan=False, allow_infinity=False),
        now=st.floats(min_value=100.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
    )
    def prop(fail_gap, now):
        g = of_pacing._Gate(closed=True, fail_gap=fail_gap)
        of_pacing._open("acc-1", g, now)
        expected_floor = min(of_pacing.PAGE_GAP_S, 2.0 * fail_gap)
        assert g.floor == expected_floor
        assert g.gap == of_pacing.PAGE_GAP_S
        of_pacing._step(g, now + of_pacing.CLEAN_STEP_S * 3 + 0.01)
        assert g.gap is not None and g.gap >= expected_floor

    prop()


def case_806105a79f_cap_eviction_moves_held_for_keys_to_held():
    @given(
        acc=_SAFE_KEY,
        n_fill=st.integers(min_value=11, max_value=16),
    )
    def prop(acc, n_fill):
        held_key = ("list_chats", acc, ("window",))
        keep_key = ("other", acc, ("keep",))
        orig_cache = dict(relay_cache._cache)
        orig_held = dict(relay_cache._held)
        orig_hf = dict(relay_cache._held_for)
        try:
            relay_cache._cache.clear()
            relay_cache._held.clear()
            relay_cache._held_for.clear()
            relay_cache._held_for[("list_chats", ("window",))] = 60.0
            now = 10_000.0
            relay_cache._cache[held_key] = ({"rows": [1]}, now + 5.0)
            for i in range(n_fill):
                relay_cache._cache[("other", acc, (f"k{i}",))] = (i, now + 20.0 + i)
            relay_cache._cache[keep_key] = ("keep", now + 500.0)
            with patch.object(relay_cache, "_MAX_ENTRIES", 10), \
                    patch.object(relay_cache, "_cells_hold", return_value=True), \
                    patch.object(relay_cache.time, "monotonic", return_value=now):
                relay_cache._maintain(keep_key)
            assert held_key not in relay_cache._cache
            assert held_key in relay_cache._held
            assert relay_cache._held[held_key][0] == {"rows": [1]}
        finally:
            relay_cache._cache.clear()
            relay_cache._cache.update(orig_cache)
            relay_cache._held.clear()
            relay_cache._held.update(orig_held)
            relay_cache._held_for.clear()
            relay_cache._held_for.update(orig_hf)

    prop()


def case_3a96a45981_explicit_covers_jev_masturbation_self_touch():
    @given(
        crotch_bare=st.sampled_from(["y", "n", "unsure"]),
        self_touch=st.sampled_from(["y", "n"]),
        people_count=st.sampled_from(["one", "two_or_more"]),
    )
    def prop(crotch_bare, self_touch, people_count):
        j = {
            "crotch_bare": crotch_bare,
            "penetration": "n",
            "tags": {"self_touch": self_touch, "people_count": people_count, "toy": "no_toy"},
        }
        f = {"acts": [], "primary_folder": "lingerie"}
        is_mast = vtf._masturbation(j, f)
        if is_mast:
            assert vtf._explicit(j, f) is True
        expected_mast = (people_count != "two_or_more") and (self_touch == "y" and crotch_bare == "y")
        assert is_mast is expected_mast

    prop()


def case_166f278126_describe_update_preserves_flags_and_locked_fields():
    @given(
        locked=st.frozensets(
            st.sampled_from(["tip_vault_flag", "tags", "explicitness_tier", "description", "search_text"]),
            min_size=1,
            max_size=5,
        ),
        flag_v=st.integers(min_value=1, max_value=9),
        is_video=st.booleans(),
    )
    def prop(locked, flag_v, is_video):
        prev_ai = {"_flags_v": flag_v, "_flags_model": "jev-v8"}
        data = {
            "description": "new desc",
            "tags": ["lingerie"],
            "explicitness": "suggestive",
            "nsfw": True,
            "sellable": True,
        }
        vals = vavd.build_describe_update(
            is_video,
            data,
            prev_ai=prev_ai,
            locked=locked,
            overrides={},
            used_model="test-m",
            n_frames=3,
            pv="v2",
            fixable=(),
            call_id=1,
            now=datetime(2026, 12, 1, 12, 0, 0),
        )
        saved_ai = json.loads(vals["ai_fields_json"])
        assert saved_ai["_flags_v"] == flag_v
        assert saved_ai["_flags_model"] == "jev-v8"
        for field in locked:
            if field == "description":
                assert ("video_description" if is_video else "description") not in vals
            else:
                assert field not in vals

    prop()


_harness.run()
