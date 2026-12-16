#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import asyncio  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from automations import _bubbles, _outbound, _reply_shape, _textutil, _typos, full_ai_sell, pic_rating  # noqa: E402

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

_WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=2, max_size=8)


def _ctx(**overrides) -> _reply_shape.ShapeCtx:
    base = dict(
        seed_id=1,
        max_bubbles=3,
        max_chars=200,
        lang="en",
        restrict_lang=None,
        echo_of=None,
        style_on=False,
        recent_out=(),
        allow_empty=False,
        banned_words=(),
        banned_mode="drop",
        nonnative_on=False,
        spacing_on=False,
        name_protect=(),
        split="auto",
    )
    base.update(overrides)
    return _reply_shape.ShapeCtx(**base)


def case_2d13548a33_mid_text_emoji_splits_bubbles_even_when_stripped():
    @given(
        w1=_WORD,
        w2=_WORD,
        w3=_WORD,
        w4=_WORD,
        emoji=st.sampled_from(["😍", "🔥", "😘", "💕", "😈"]),
        strip_em=st.booleans(),
        max_bubbles=st.integers(min_value=2, max_value=4),
    )
    def prop(w1, w2, w3, w4, emoji, strip_em, max_bubbles):
        raw = f"{w1} {w2} {emoji} {w3} {w4}"
        prepared = _textutil.strip_emojis(raw, breaks=True) if strip_em else raw
        parts = _bubbles.split_for_bubbles(prepared, max_bubbles=max_bubbles, rng=random.Random(1), split="auto")
        assert 2 <= len(parts) <= max_bubbles
        assert all(_textutil.EMOJI_BREAK not in p for p in parts)

    prop()


def case_ddc6a6e5b9_shape_lines_returns_separate_parts_not_joined():
    @given(
        lines=st.lists(
            st.tuples(_WORD, _WORD).map(lambda t: f"{t[0]} {t[1]}"),
            min_size=2,
            max_size=5,
        )
    )
    def prop(lines):
        shaped = _reply_shape.shape_lines(lines, _ctx())
        assert shaped.dropped_reason is None
        assert len(shaped.parts) == len(lines)
        assert all("\n" not in p for p in shaped.parts)

    prop()


def case_90c90be7f3_shape_parts_caps_chars_and_drops_banned_words():
    @given(
        prefix=_WORD,
        banned=st.sampled_from(["choke", "escort", "blood", "cashapp"]),
        suffix=_WORD,
        max_chars=st.integers(min_value=5, max_value=15),
    )
    def prop(prefix, banned, suffix, max_chars):
        long_text = f"{prefix} {suffix} " * 8
        shaped = _reply_shape.shape_parts(long_text, _ctx(max_chars=max_chars, split="single"))
        assert shaped.dropped_reason is None
        assert all(len(p) <= max_chars for p in shaped.parts)

        bad_text = f"{prefix} {banned} {suffix}"
        dropped = _reply_shape.shape_parts(
            bad_text,
            _ctx(banned_words=(banned,), banned_mode="drop", restrict_lang="en", split="single"),
        )
        assert dropped.dropped_reason == "banned"
        assert dropped.parts == []

    prop()


def case_82621154ed_under_18_matches_standalone_16_or_17_only():
    @given(
        before=_WORD,
        after=st.sampled_from(["years", "today", "already", "soon", "tomorrow", "still"]),
        minor_num=st.sampled_from(["16", "17"]),
        adult_num=st.sampled_from(["18", "19", "21", "25", "160", "217"]),
        unit=st.sampled_from(["cm", "kg", "px", "lbs"]),
    )
    def prop(before, after, minor_num, adult_num, unit):
        assert pic_rating.under_18(f"{before} {minor_num} {after}") is True
        assert pic_rating.under_18(f"{minor_num}") is True
        assert pic_rating.under_18(f"{before} {minor_num}{unit} {after}") is False
        assert pic_rating.under_18(f"{before} {adult_num} {after}") is False
        assert pic_rating.under_18(f"${minor_num}") is False

    prop()


def case_92233c3d89_caption_fails_runs_terms_only_when_differs():
    @given(
        n_pics=st.integers(min_value=2, max_value=6),
        dollars=st.integers(min_value=5, max_value=95),
    )
    def prop(n_pics, dollars):
        pick = full_ai_sell.Pick(
            ref=1,
            media=tuple(range(1, n_pics + 1)),
            previews=(),
            price_cents=dollars * 100,
            list_cents=dollars * 100,
            subject="lingerie",
            format="photo",
            lane="$10",
            facts={"kinds": {"photo": n_pics}, "description": "lingerie set"},
        )
        text = "got something sweet for u babe"
        fails_diff = full_ai_sell.caption_fails(text, pick, dollars * 100, differs=True)
        fails_same = full_ai_sell.caption_fails(text, pick, dollars * 100, differs=False)
        assert "terms" in fails_diff
        assert "terms" not in fails_same

    prop()


def case_38bb16cbbc_states_terms_rejects_negated_price_and_splits_contrast():
    @given(
        n_pics=st.integers(min_value=2, max_value=8),
        dollars=st.integers(min_value=5, max_value=95),
        contrast=st.sampled_from(["but", "though", "however"]),
    )
    def prop(n_pics, dollars, contrast):
        pick = full_ai_sell.Pick(
            ref=1,
            media=tuple(range(1, n_pics + 1)),
            previews=(),
            price_cents=dollars * 100,
            list_cents=dollars * 100,
            subject="lingerie",
            format="photo",
            lane="$10",
            facts={"kinds": {"photo": n_pics}, "description": "lingerie"},
        )
        neg_price = f"here are {n_pics} pics, not ${dollars}"
        assert full_ai_sell._affirmed_amount(neg_price) is False
        assert full_ai_sell.states_terms(neg_price, pick, dollars * 100) is False

        ok_text = f"no video {contrast} {n_pics} pics for ${dollars}"
        clauses = full_ai_sell._clauses(ok_text)
        assert len(clauses) >= 2
        assert full_ai_sell._affirmed_amount(ok_text) is True

    prop()


def case_7fac4e0299_claim_ok_and_states_terms_reject_wrong_count():
    @given(
        n_pics=st.integers(min_value=2, max_value=8),
        wrong=st.integers(min_value=2, max_value=8),
        dollars=st.integers(min_value=5, max_value=95),
    )
    def prop(n_pics, wrong, dollars):
        pick = full_ai_sell.Pick(
            ref=1,
            media=tuple(range(1, n_pics + 1)),
            previews=(),
            price_cents=dollars * 100,
            list_cents=dollars * 100,
            subject="lingerie",
            format="photo",
            lane="$10",
            facts={"kinds": {"photo": n_pics}, "description": "lingerie"},
        )
        text = f"unlock {wrong} pics for ${dollars}"
        expected = wrong == n_pics
        assert full_ai_sell.claim_ok(text, pick) is expected
        assert full_ai_sell.states_terms(text, pick, dollars * 100) is expected

    prop()


def case_60c51d5a80_typo_throttle_enforces_1h_or_50_exchanges_and_bubble_cap():
    @given(
        elapsed_s=st.integers(min_value=0, max_value=7200),
        since=st.integers(min_value=0, max_value=100),
        max_bubbles=st.integers(min_value=1, max_value=4),
        seed=st.integers(min_value=1, max_value=5000),
        parts=st.lists(
            st.lists(_WORD, min_size=3, max_size=6).map(" ".join),
            min_size=1,
            max_size=4,
        ),
    )
    def prop(elapsed_s, since, max_bubbles, seed, parts):
        base = datetime(2026, 12, 1, 12, 0, 0)
        now = base + timedelta(seconds=elapsed_s)
        state = {"at": base.isoformat(), "since": since}
        allowed = _typos._typo_correction_allowed(state, now)
        assert allowed is (elapsed_s >= 3600 or since >= 50)
        out, _nxt = _typos._throttled(state, parts, random.Random(seed), now, protect=(), max_bubbles=max_bubbles)
        assert len(out) <= max_bubbles

        sample = ["really love talking with you tonight babe"]
        out_zero, _ = _typos._throttled(state, sample, random.Random(seed), now, protect=(), max_bubbles=2, reply_rate=0.0)
        assert out_zero == sample
        with patch.object(_typos, "_mutate_word", lambda w, _r: w + w[-1]):
            out_one, _ = _typos._throttled(state, sample, random.Random(seed), now, protect=(), max_bubbles=2, reply_rate=1.0)
        assert out_one != sample

    prop()


def case_661b620d7a_finalize_draft_guards_offplatform_and_strips_emoji_breaks():
    @given(
        rival=st.sampled_from(["snapchat", "telegram", "whatsapp", "instagram"]),
        pt_phrase=st.sampled_from(["me chama no zap", "manda msg no zap", "me passa teu numero", "faz um pix"]),
        handle=_WORD,
        w1=_WORD,
        w2=_WORD,
    )
    def prop(rival, pt_phrase, handle, w1, w2):
        leaky = f"hey babe add me on {rival} @{handle}"
        out_text, leak = asyncio.run(
            _outbound.finalize_draft(
                leaky,
                account_id="acc-1",
                fan_id=42,
                purpose="test",
                offplatform_jev=False,
            )
        )
        assert len(leak) >= 1
        assert rival not in out_text.lower()

        pt_leaky = f"oi amor {pt_phrase} @{handle}"
        pt_out, pt_leak = asyncio.run(
            _outbound.finalize_draft(
                pt_leaky,
                account_id="acc-1",
                fan_id=42,
                purpose="test",
                offplatform_jev=False,
            )
        )
        assert len(pt_leak) >= 1
        assert pt_phrase not in pt_out.lower()

        clean = f"{w1} 😍 {w2}"
        stripped, clean_leak = asyncio.run(
            _outbound.finalize_draft(
                clean,
                account_id="acc-1",
                fan_id=42,
                purpose="test",
                strip_emoji=True,
                offplatform_jev=False,
            )
        )
        assert clean_leak == []
        assert "😍" not in stripped
        assert _textutil.EMOJI_BREAK in stripped

    prop()


_harness.run()
