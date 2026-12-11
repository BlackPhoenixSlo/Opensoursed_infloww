#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

from automations import _language as L  # noqa: E402
from automations import _common  # noqa: E402


def case_spanish_word_restriction():
    assert L.apply_word_restriction("eres menor?", "es") != "eres menor?"


def case_english_delegates_unchanged():
    for w in ["once you check this out", "come see my set", "solo content", "on sale now"]:
        assert L.apply_word_restriction(w, "en") == _common.apply_word_restriction(w)


def case_resolve_and_directive():
    assert L.resolve_language("es") == "es"
    assert L.resolve_language(None) == "en"
    assert L.resolve_language("en", "es") == "es"
    assert L.resolve_language("es", None) == "es"
    assert L.resolve_language("klingon") == "en"
    assert L.output_language_directive("en") == ""
    d = L.output_language_directive("es")
    assert "Español" in d and "STICKER:" in d
    assert d.startswith("\n\n"), "appended at prompt end, prefix untouched"


if __name__ == "__main__":
    _harness.run(
        case_spanish_word_restriction,
        case_english_delegates_unchanged,
        case_resolve_and_directive,
    )
