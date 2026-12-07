"""automations/_reply_shape.py — the sync middle of a chat reply's shaping, shared by
welcome_chatter_for_info (wcfi) and autoreply: one generated reply (already through
`finalize_draft`) -> the bubbles to send, or why the turn is dropped.

Stages:
  1. Split and strip inverted punctuation from at most `max_bubbles` (single: one bubble; clause: per clause).
  2. Drop echoed bubbles (wcfi only).
  3. Cap the surviving bubbles and apply the Agency word filter.
  4. Apply OF word restriction.
  5. Dedupe the lead reaction (style on) and drop empty turns unless `allow_empty`.
  6. Apply non-native misspellings and '?' spacing.

What stays in each caller, in its own order, because it is not pure: the sticker marker
(`cat_stickers.parse_marker` / `keep_tag`), `await finalize_draft`, wcfi's
`await _bump_attempt`, and `await apply_typo_throttle` after this.

Engine differences are ShapeCtx fields. Split defaults to auto. Other fields are required: `restrict_lang` None = no OF list (privacy.com.br), "en" =
English list (autoreply, Full AI), else the language's (wcfi); autoreply `echo_of=None`, `allow_empty=False`.

`_looks_like_echo` is read as this module's attribute at call time (a slop fault patches
`_reply_shape._looks_like_echo`).
"""
from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from . import _language
from ._bubbles import SplitMode, _dedupe_lead_reaction, _looks_like_echo, split_for_bubbles
from ._nonnative import apply_nonnative_spacing, apply_nonnative_style
from ._textutil import strip_inverted_punct
from ._wordfilter import filter_banned


@dataclass(frozen=True, kw_only=True)
class ShapeCtx:
    seed_id: int
    max_bubbles: int
    max_chars: int
    lang: str
    restrict_lang: str | None
    echo_of: str | None
    style_on: bool
    recent_out: Sequence[str]
    allow_empty: bool
    banned_words: Sequence[str]
    banned_mode: str
    nonnative_on: bool
    spacing_on: bool
    name_protect: Sequence[str]  # names the non-native pass must not touch
    split: SplitMode = "auto"


@dataclass(frozen=True, kw_only=True)
class Shaped:
    parts: list[str]
    dropped_reason: Literal["empty", "echo", "banned"] | None
    banned_hits: list[str]


def shape_parts(raw: str, ctx: ShapeCtx) -> Shaped:
    bubbles = split_for_bubbles(raw, ctx.max_bubbles,
                                rng=random.Random(f"split:{ctx.seed_id}:{raw}"),
                                split=ctx.split)
    parts = [clean for p in bubbles if (clean := strip_inverted_punct(p)).strip()][:ctx.max_bubbles]
    reason: Literal["empty", "echo"] = "empty"
    if ctx.echo_of is not None:
        kept = [p for p in parts if not _looks_like_echo(p, ctx.echo_of)]
        if parts and not kept:
            reason = "echo"
        parts = kept
    parts, hits = filter_banned([p[:ctx.max_chars] for p in parts], ctx.banned_words, ctx.banned_mode)
    if parts is None:
        return Shaped(parts=[], dropped_reason="banned", banned_hits=hits)
    if ctx.restrict_lang is not None:
        parts = [_language.apply_word_restriction(p, ctx.restrict_lang) for p in parts]
    if ctx.style_on and parts:
        parts = _dedupe_lead_reaction(parts, ctx.recent_out, ctx.lang)
    if not parts and not ctx.allow_empty:
        return Shaped(parts=[], dropped_reason=reason, banned_hits=[])
    if ctx.nonnative_on:
        q_rng = random.Random(f"{ctx.seed_id}:{raw}:q")
        parts = [apply_nonnative_style(p, protect=ctx.name_protect) for p in parts]
        if ctx.spacing_on:
            parts = [apply_nonnative_spacing(p, q_rng) for p in parts]
    return Shaped(parts=parts, dropped_reason=None, banned_hits=hits)


def shape_lines(lines: Sequence[str], ctx: ShapeCtx, *, require_all: bool = False) -> Shaped:
    ctx = replace(ctx, split="single")
    parts, hits = [], []
    for line in lines:
        shaped = shape_parts(line, ctx)
        if shaped.dropped_reason == "banned":
            return shaped
        if require_all and not any(p.strip() for p in shaped.parts):
            return Shaped(parts=[], dropped_reason="empty", banned_hits=[])
        parts.extend(shaped.parts)
        hits.extend(shaped.banned_hits)
    if not parts:
        return Shaped(parts=[], dropped_reason="empty", banned_hits=hits)
    return Shaped(parts=parts, dropped_reason=None, banned_hits=hits)
