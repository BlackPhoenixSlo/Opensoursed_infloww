#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds the temp DB; project #1 footgun)

from automations._common import is_substantive_msg, name_token  # noqa: E402


def case_name_token_ascii_pins():
    pins = {"John": "John", "Mary-Jane": "Mary-Jane", "O'Brien": "O'Brien", "Sofie": "Sofie",
            "R342": "", "xx_gamer_99": "", "u123": "", "Mike2": "Mike", "A": "", "Bo": "Bo",
            "Jean Luc": "Jean", "Anne.Marie": ""}
    for s, want in pins.items():
        assert name_token(s) == want, f"name_token('{s}')={name_token(s)!r} != {want!r}"


def case_accented_names_survive():
    assert name_token("José") == "José", name_token("José")
    assert name_token("Ángel") == "Ángel", name_token("Ángel")
    assert name_token("Muñoz") == "Muñoz", name_token("Muñoz")
    assert name_token("Nicolás") == "Nicolás", name_token("Nicolás")
    assert name_token("Sexy Sofié", last=True) == "Sofié"
    assert name_token("800000482") == ""
    assert name_token("u1000002") == ""


def case_is_substantive_msg_unchanged():
    for turn in ("k", "ok", "lol", "yes", "no", "hi", "?!a", "u"):
        assert is_substantive_msg(turn) is True, f"is_substantive_msg({turn!r}) must stay True"
    for reaction in ("😍", "🔥🔥", "...", "!!!", "", "   ", None):
        assert is_substantive_msg(reaction) is False, f"is_substantive_msg({reaction!r})"


if __name__ == "__main__":
    _harness.run(
        case_name_token_ascii_pins,
        case_accented_names_survive,
        case_is_substantive_msg_unchanged,
    )
