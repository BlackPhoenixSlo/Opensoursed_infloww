#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import _harness  # noqa: E402
import welcome_chat_test_api  # noqa: E402
from automations import (  # noqa: E402
    _wordfilter,
    full_ai_sell,
    pic_rating,
    wcfi_bot,
    wcfi_decide,
    wcfi_settings,
    wcfi_signals,
)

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

_SAFE_WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=3, max_size=10)


def case_faea1a222f_minor_read_flags_unsure_adult_unless_face_explicitly_no():
    @given(
        vis=st.sampled_from(["yes", "unclear", "", None]),
        desc=st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", min_size=3, max_size=24),
    )
    def prop(vis, desc):
        face = {"looks_adult": "unsure", "minor_in_frame": "no"}
        if vis is not None:
            face["face_visible"] = vis
        read = pic_rating.PicRead(desc=desc, fields={}, model="m", face=face, young=False)
        assert pic_rating.minor_read(read) is True

        no_face = pic_rating.PicRead(
            desc="man standing in bathroom mirror",
            fields={},
            model="m",
            face={"looks_adult": "unsure", "face_visible": "no", "minor_in_frame": "no"},
            young=False,
        )
        assert pic_rating.minor_read(no_face) is False

    prop()


def case_c83efe63c3_young_desc_exempts_baby_colour_and_texture_phrases():
    @given(
        safe_suffix=st.sampled_from(["oil", "wipes", "powder", "lotion", "blue", "pink", "smooth", "soft", "face", "faced"]),
        sep=st.sampled_from([" ", "-"]),
        prefix=st.sampled_from(["wearing a ", "holding ", "using ", "with "]),
    )
    def prop(safe_suffix, sep, prefix):
        safe_text = f"{prefix}baby{sep}{safe_suffix} on the bed"
        assert pic_rating.young_desc(safe_text) is False

        minor_text = f"{prefix}a baby in the room"
        assert pic_rating.young_desc(minor_text) is True

    prop()


def case_af2c93db2a_face_of_preserves_minor_in_frame_and_triggers_minor_read():
    @given(
        raw_val=st.sampled_from(["yes", "YES", "no", "NO", "unclear", "maybe"]),
    )
    def prop(raw_val):
        face = pic_rating.face_of({"looks_adult": "yes", "face_visible": "yes", "minor_in_frame": raw_val})
        assert face is not None
        assert "minor_in_frame" in face
        norm = raw_val.strip().lower()
        expected = norm if norm in ("yes", "no") else pic_rating.UNCLEAR
        assert face["minor_in_frame"] == expected

        read = pic_rating.PicRead(desc="adult posing", fields={}, model="m", face=face, young=False)
        assert pic_rating.minor_read(read) is (expected != "no")

    prop()


def case_c3542251ec_ratings_of_accepts_plain_dict_dedupes_and_orders_newest_first():
    @given(
        bucket1=st.sampled_from(sorted(pic_rating.FLATTERING)),
        bucket2=st.sampled_from(sorted(pic_rating.FLATTERING)),
        d1=st.integers(min_value=1, max_value=20),
        gap=st.integers(min_value=1, max_value=8),
    )
    def prop(bucket1, bucket2, d1, gap):
        t_old = f"2026-11-{d1:02d}T10:00:00"
        t_new = f"2026-11-{d1 + gap:02d}T10:00:00"
        r_old = {"at": t_old, "bucket": bucket1, "desc": "older photo"}
        r_new = {"at": t_new, "bucket": bucket2, "desc": "newer photo"}
        custom = {
            pic_rating.STATE_KEY: {"rating": r_old, "history": [r_new, r_old]},
            wcfi_decide.OPENER_KEY: {"rating": r_new, "history": [r_old]},
        }
        got = pic_rating.ratings_of(custom)
        assert len(got) == 2
        assert got[0]["at"] == t_new
        assert got[1]["at"] == t_old

    prop()


def case_a527898cd4_rated_lane_stays_open_when_capped_if_rated_work_due():
    @given(
        cap=st.integers(min_value=1, max_value=20),
        extra=st.integers(min_value=0, max_value=10),
    )
    def prop(cap, extra):
        now = datetime(2026, 12, 13, 12, 0, 0)
        custom = {
            wcfi_decide.OPENER_KEY: {
                "trigger": wcfi_bot.ASKED_RATED,
                "arm": wcfi_bot.BOT,
                "asked_rated_at": (now - timedelta(hours=1)).isoformat(),
                "sent_at": (now - timedelta(minutes=10)).isoformat(),
            },
            pic_rating.STATE_KEY: {"done_at": (now - timedelta(hours=2)).isoformat()},
        }
        fan = SimpleNamespace(
            custom_fields=json.dumps(custom),
            gather_close_at=now - timedelta(hours=3),
            gather_close_sending_at=None,
            automation_paused_until=None,
            tags=None,
        )
        c_photo = SimpleNamespace(fan_msg_n=cap + extra, turn_photo=True)
        c_idle = SimpleNamespace(fan_msg_n=cap + extra, turn_photo=False)
        cfg_settings = SimpleNamespace(bot_max_fan_messages=cap, bot_rated_lines=("ok",))
        assert wcfi_bot.rated_lane(fan, c_photo, cfg_settings, allowed=True, keys=True, now=now) is True
        assert wcfi_bot.rated_lane(fan, c_idle, cfg_settings, allowed=True, keys=True, now=now) is False

    prop()


def case_626deefa23_test_chat_second_discount_compounds_on_first():
    @given(
        price_dollars=st.integers(min_value=20, max_value=200),
        pct=st.integers(min_value=15, max_value=50),
    )
    def prop(price_dollars, pct):
        price_cents = price_dollars * 100
        cfg = SimpleNamespace(settings=wcfi_settings.Settings(rate_discount_pct=pct))
        rs1 = welcome_chat_test_api.RateState(close_n=1, price_cents=price_cents, media_ids=[101], discounts=0)
        rs2 = welcome_chat_test_api.RateState(close_n=1, price_cents=price_cents, media_ids=[101], discounts=1)
        v1 = welcome_chat_test_api._discount_view(cfg, rs1)
        v2 = welcome_chat_test_api._discount_view(cfg, rs2)
        assert v1 is not None and v2 is not None
        assert v1["price_cents"] < price_cents
        assert v2["price_cents"] < v1["price_cents"]

    prop()


def case_ac34ecdbc3_rate_action_and_decide_respect_pending_rating():
    @given(
        turns=st.integers(min_value=0, max_value=30),
        after=st.integers(min_value=1, max_value=10),
        ask_satisfied=st.booleans(),
    )
    def prop(turns, after, ask_satisfied):
        rs = wcfi_decide.RateSnap(
            bought=False,
            expired=False,
            discount_pending=False,
            ask_satisfied=ask_satisfied,
            pic=False,
            turns=turns,
            after=after,
            pending=True,
        )
        assert wcfi_decide.rate_action(rs) == "rate"
        snap = wcfi_decide.FanSnapshot(
            listed=False,
            mid_funnel=False,
            forced=False,
            his_turn=False,
            handoff=False,
            has_fan_row=True,
            paused=False,
            muted_creator=False,
            promo_spam=False,
            content_payer=False,
            gather_done=True,
            fan_msg_n=1,
            max_fan_messages=20,
            closing_due=False,
            graduation_listed=False,
            rate=rs,
        )
        verdict = wcfi_decide.decide(snap)
        assert isinstance(verdict, wcfi_decide.RateStep)
        assert verdict.action == "rate"

    prop()


def case_1ee6a021e2_wcfi_signals_stop_due_and_thresholded():
    @given(
        ppv=st.one_of(st.none(), st.just("ppv text")),
        p_stop=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    def prop(ppv, p_stop):
        due = wcfi_signals._due_set(ppv, minor=True)
        assert wcfi_signals.STOP in due
        probs = {wcfi_signals.STOP: {"true": p_stop}}
        sig = wcfi_signals._signal(ppv, True, probs, "ok")
        assert sig.stop is (p_stop >= wcfi_signals.THRESHOLDS[wcfi_signals.STOP_BAR])

    prop()


def case_ea40026d0a_full_ai_sell_negation_excuses_only_within_same_clause():
    @given(
        sep=st.sampled_from([". ", "! ", "; ", "? ", ", "]),
        asked_word=st.sampled_from(["video", "videos", "feet", "foot"]),
        neg=st.sampled_from(["no", "not", "without"]),
    )
    def prop(sep, asked_word, neg):
        text = f"{neg} {asked_word} here{sep}{asked_word} right here"
        clauses = full_ai_sell._clauses(text)
        mask = frozenset({asked_word})
        excused = full_ai_sell._excused(clauses, mask)
        flat = [w for c in clauses for w in c]
        positions = [i for i, w in enumerate(flat) if w == asked_word]
        assert len(positions) == 2
        assert positions[0] in excused
        assert positions[1] not in excused

    prop()


def case_6466a9f43a_outbound_guard_counts_passed_blocked_and_masks():
    @given(
        banned=_SAFE_WORD,
        clean_n=st.integers(min_value=0, max_value=5),
        bad_n=st.integers(min_value=1, max_value=5),
    )
    def prop(banned, clean_n, bad_n):
        guard_block = _wordfilter.OutboundGuard([banned], mode="block")
        for _ in range(clean_n):
            assert guard_block("hello babe") == "hello babe"
        for _ in range(bad_n):
            try:
                guard_block(f"send {banned} now")
            except _wordfilter.OutboundWordsBlocked as exc:
                assert banned in exc.hits
            else:
                raise AssertionError("expected OutboundWordsBlocked")
        s = guard_block.summary()
        assert s["texts_passed_guard"] == clean_n
        assert s["texts_blocked"] == bad_n
        assert banned in s["blocked_hits"]

        guard_mask = _wordfilter.OutboundGuard([banned], mode="mask")
        cleaned = guard_mask(f"send {banned} now")
        assert banned not in cleaned.lower()
        assert guard_mask.summary()["texts_passed_guard"] == 1
        assert guard_mask.summary()["texts_blocked"] == 0

    prop()


if __name__ == "__main__":
    _harness.run()
