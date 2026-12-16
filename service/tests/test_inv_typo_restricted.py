#!/usr/bin/env python3
from __future__ import annotations

import _harness

import random

from automations._outbound_guard import apply_word_restriction
from automations._typos import _humanize_typos_impl
import of_learned_words
from of_restricted_words import EN_RESTRICTED_RE


def case_typo_never_undoes_static_restricted_rewrites() -> None:
    for raw in ("blood", "meet", "rape", "teen", "venmo", "cashapp", "drink"):
        rewritten = apply_word_restriction(raw)
        assert rewritten != raw
        for seed in range(200):
            out, _ = _humanize_typos_impl([rewritten], random.Random(seed), reply_rate=1.0)
            joined = " ".join(out)
            assert EN_RESTRICTED_RE.search(joined) is None, (raw, seed, out)


def case_typo_never_undoes_learned_restricted_rewrites() -> None:
    prev = dict(of_learned_words._words)
    try:
        of_learned_words._words["krypton"] = "krypton"
        rewritten = apply_word_restriction("krypton")
        assert rewritten != "krypton"
        lre = of_learned_words.learned_re()
        assert lre is not None
        for seed in range(200):
            out, _ = _humanize_typos_impl([rewritten], random.Random(seed), reply_rate=1.0)
            assert lre.search(" ".join(out)) is None, (seed, out)
    finally:
        of_learned_words._words.clear()
        of_learned_words._words.update(prev)


def case_typo_never_undoes_multiword_restricted_rewrites() -> None:
    for raw in ("passed out", "many vids", "medical play"):
        rewritten = apply_word_restriction(raw)
        assert rewritten != raw
        for seed in range(2000):
            out, _ = _humanize_typos_impl([rewritten], random.Random(seed), reply_rate=1.0)
            assert EN_RESTRICTED_RE.search(" ".join(out)) is None, (raw, seed, out)


def case_typo_never_synthesizes_restricted_word() -> None:
    for seed in range(200):
        out, _ = _humanize_typos_impl(["metet"], random.Random(seed), reply_rate=1.0)
        assert EN_RESTRICTED_RE.search(" ".join(out)) is None, (seed, out)


if __name__ == "__main__":
    _harness.run()
