#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

from automations import _language as L  # noqa: E402
from automations import _common  # noqa: E402


def case_spanish_fires():
    assert L.is_content_ask("mándame fotos", "es")
    assert L.is_content_ask("cuánto cuesta esa foto?", "es")
    assert L.is_content_ask("quiero verte desnuda", "es")
    assert L.is_escalation("estoy muy caliente", "es")
    assert L.is_escalation("quiero cogerte", "es")
    assert L.detect_bot_accusation("eres un robot?", "es")
    assert L.detect_bot_accusation("esto es una IA", "es")
    assert L.thread_heat([("in", "hola"), ("in", "mándame algo rico")], "es")
    assert L.apply_word_restriction("eres menor?", "es") != "eres menor?"


def case_spanish_does_not_overfire():
    for benign in ["hola guapa como estas", "que tal tu dia", "buenos dias preciosa",
                   "me encanta hablar contigo", "eres muy linda"]:
        assert not L.is_content_ask(benign, "es"), benign
        assert not L.is_escalation(benign, "es"), benign



def case_english_delegates_unchanged():
    for text in ["send me nudes", "i'm broke", "no thanks", "are you a bot?",
                 "what else you got", "can you do 30"]:
        assert L.is_content_ask(text, "en") == _common.is_content_ask(text)
        assert L.is_escalation(text, "en") == _common.is_escalation(text)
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
        case_spanish_fires,
        case_spanish_does_not_overfire,
        case_english_delegates_unchanged,
        case_resolve_and_directive,
    )
