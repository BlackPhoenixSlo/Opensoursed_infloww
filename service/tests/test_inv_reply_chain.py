import _harness

import ast
import asyncio
import os
import pathlib
import random
import re

from hypothesis import given, settings, strategies as st

import of_rich_text
import send_chain
from automations import _outbound, _reply_shape, _typos, _welcome_pace

settings.register_profile("ci", max_examples=50, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

_SAFE_WORD = st.from_regex(r"[a-z]{3,8}", fullmatch=True)
_ALLOWED_TAGS = frozenset({"p", "strong", "em", "span", "br"})
_ALLOWED_CLASSES = frozenset(of_rich_text.COLOR_CLASSES + of_rich_text.SIZE_CLASSES)
_TAG_RE = re.compile(r"<(/?)([a-zA-Z0-9]+)([^>]*)>")


def case_proved_send_chain_refusal_precedence():
    checked = 0
    for empty in (False, True):
        for narr in (False, True):
            for off in (False, True):
                for banned in (False, True):
                    parts = []
                    if not empty:
                        parts.append("hello")
                        if narr:
                            parts.append("*winks*")
                        if off:
                            parts.append("text me on whatsapp")
                        if banned:
                            parts.append("forbiddenword")
                    raw = " ".join(parts)
                    v = send_chain.chain(raw, ["forbiddenword"], False, restrict=True, rivals=True)
                    checked += 1
                    if empty:
                        assert v.text is None and v.stage == "empty", v
                    elif narr:
                        assert v.text is None and v.stage == "narration", v
                    elif off:
                        assert v.text is None and v.stage == "offplatform", v
                    elif banned:
                        assert v.text is None and v.stage == "banned_words", v
                    else:
                        assert v.text is not None and v.stage == "", v
    assert checked == 16


def case_prop_reply_chain_finalize_shape_typos_pace():
    loop = asyncio.new_event_loop()
    try:
        @given(
            words=st.lists(_SAFE_WORD, min_size=1, max_size=14),
            has_narration=st.booleans(),
            has_aside=st.booleans(),
            has_offplatform=st.booleans(),
            has_banned=st.booleans(),
            max_bubbles=st.integers(min_value=1, max_value=4),
            seed=st.integers(min_value=1, max_value=10**6),
            spent_s=st.floats(min_value=0.0, max_value=30.0, allow_nan=False, allow_infinity=False),
        )
        def _check(words, has_narration, has_aside, has_offplatform, has_banned, max_bubbles, seed, spent_s):
            pieces = list(words)
            if has_narration:
                pieces.append("*smiles softly*")
            if has_aside:
                pieces.append("(aside note)")
            if has_offplatform:
                pieces.append("add me on snapchat")
            if has_banned:
                pieces.append("badsecretword")
            raw = " ".join(pieces)
            finalized, leak = loop.run_until_complete(
                _outbound.finalize_draft(
                    raw,
                    account_id="acc_chain",
                    fan_id=seed,
                    purpose="autoreply",
                    offplatform_jev=False,
                )
            )
            assert "*smiles softly*" not in finalized
            assert "(aside note)" not in finalized
            if has_offplatform:
                assert leak
                assert "snapchat" not in finalized.lower()
            ctx = _reply_shape.ShapeCtx(
                seed_id=seed,
                max_bubbles=max_bubbles,
                max_chars=500,
                lang="en",
                restrict_lang="en",
                echo_of=None,
                style_on=True,
                recent_out=(),
                allow_empty=False,
                banned_words=("badsecretword",),
                banned_mode="block",
                nonnative_on=True,
                spacing_on=True,
                name_protect=(),
            )
            shaped = _reply_shape.shape_parts(finalized, ctx)
            if has_banned and not has_offplatform:
                assert shaped.dropped_reason == "banned" and shaped.parts == []
                return
            assert len(shaped.parts) <= max_bubbles
            if shaped.parts:
                for p in shaped.parts:
                    assert len(p) <= 500 + 40
                    assert "badsecretword" not in p.lower()
                typo_parts, _did_corr = _typos._humanize_typos_impl(
                    list(shaped.parts),
                    random.Random(seed),
                    max_bubbles=max_bubbles,
                    allow_correction=True,
                )
                assert len(typo_parts) <= max_bubbles
                typing_s = [min(12.0, max(0.5, len(p) * 0.05)) for p in typo_parts]
                plan = _welcome_pace.plan(
                    raw, "chat", typing_s, spent_s,
                    wpm=200.0, think=_welcome_pace.THINK_S, rng=random.Random(seed),
                )
                assert plan.hold_s >= 0.0
                assert plan.hold_s + sum(plan.typing_s) <= _welcome_pace.CEIL_S + sum(plan.typing_s) + 1e-6

        _check()
    finally:
        loop.close()


def case_prop_of_rich_text_sanitize_allowed_tags_and_idempotent():
    fragments = st.one_of(
        st.text(alphabet="abc123 <>&\"'/\n", max_size=25),
        st.sampled_from([
            "<p>hi</p>",
            "<b>bold</b>",
            "<i>ital</i>",
            '<span class="m-editor-fs__lg m-editor-fc__blue-1 evil">x</span>',
            "<script>alert(1)</script>",
            "<style>body{display:none}</style>",
            "<iframe src='x'>bad</iframe>",
            "<img src=x onerror=alert(1)>",
            "<svg onload=alert(1)><text>z</text></svg>",
            "<br/>",
            "<div>block</div>",
        ]),
    )

    @given(parts=st.lists(fragments, min_size=0, max_size=8))
    def _check(parts):
        html = "".join(parts)
        cleaned = of_rich_text.sanitize_of_html(html)
        assert of_rich_text.sanitize_of_html(cleaned) == cleaned
        for m in _TAG_RE.finditer(cleaned):
            tag = m.group(2).lower()
            attrs = m.group(3)
            assert tag in _ALLOWED_TAGS, (tag, cleaned)
            assert "onerror" not in attrs.lower() and "onload" not in attrs.lower(), cleaned
            if attrs.strip():
                assert tag == "span" and not m.group(1), (tag, attrs, cleaned)
                cm = re.fullmatch(r' class="([^"]+)"', attrs)
                assert cm is not None, (attrs, cleaned)
                assert set(cm.group(1).split()) <= _ALLOWED_CLASSES, (attrs, cleaned)
        assert "<script" not in cleaned.lower()
        assert "<iframe" not in cleaned.lower()
        out = of_rich_text.of_text(html)
        assert "<script" not in out.lower()

    _check()


@_harness.xfail(reason="NIV architectural counterexample: send_followup and reply_mass_funnel bypass stages of the shared reply chain (docs/prompts/post-processing.md)", strict=True)
def case_xfail_every_sender_uses_shared_reply_chain():
    root = pathlib.Path(__file__).resolve().parents[1] / "automations"
    required = ("finalize_draft", "shape_parts", "apply_typo_throttle", "hold_with_typing")
    senders = ("send_followup.py", "reply_mass_funnel.py")
    missing = {}
    for name in senders:
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    names.add(alias.name)
        gaps = [stage for stage in required if stage not in names]
        if gaps:
            missing[name] = gaps
    assert not missing, missing


_harness.run()
