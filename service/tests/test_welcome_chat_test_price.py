#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import wcfi_settings, wcfi_signals  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from _wcfi_price_jev import talk  # noqa: E402
from test_welcome_chat_test_api import DISC, DISCOUNT_SENT, STEP, PPV, _body, _discounted, _post, _Rate, _rule  # noqa: E402
from test_welcome_chat_test_haggle import HEAD, OFFER_ARM, _turn  # noqa: E402

OFFER = [wcfi_settings.HAGGLE_NO_AMOUNT,
         "<p>but send me a pic of ur dick, if i like it u get <strong>60% off</strong> 😈</p>"]
FIRED = {"fired": [wcfi_signals.PRICE], "fallback": None}


class Jev:
    def __init__(self, p: float = .9, error: bool = False):
        self.p, self.error, self.calls = p, error, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append(st)
        if self.error:
            raise GateError("no TypeSafe key")
        return {wcfi_signals.PRICE: {"wants_lower": self.p, "refuses_or_accepts": 0.0, "asks_price": 0.0,
                                     "other_cost": 0.0, "other": round(1 - self.p, 4)}, **talk(st, qs)}


def _jev(p: float = .9, error: bool = False):
    jev = Jev(p, error)
    return jev, patch.object(wcfi_signals, "_ask", jev)


def _discounted_turn(text: str, jev_patch, when: str | None = None):
    msgs, st = _discounted(when)
    with jev_patch, _Rate():
        r, llm = _post(_body([*msgs, ("in", text)], fan_state=st), jev=None)
    assert r.status_code == 200, r.text
    return r.json(), llm


def case_lowwer_after_the_discount_ppv_fires_the_package_ask():
    jev, p = _jev(.75)
    got, _ = _discounted_turn("can I get it lil lowwer", p)
    assert got["done"] is False and got["parts"] == DISCOUNT_SENT and got["bot"]["step"] == "rated_ask", got
    assert got["signal"] == FIRED, got["signal"]
    assert len(jev.calls) == 1, jev.calls
    st = jev.calls[0]
    assert (st["fan_new_messages"], st["ppv"], st["her_last_line"]) == (
        "can I get it lil lowwer", "locked bundle of photos and videos at 60% off, price $6, not bought",
        _strip_html(DISC["text"])), st
    assert st["thread"] and all(e["text"] != "can I get it lil lowwer" for e in st["thread"]), st["thread"]


def case_a_jev_no_or_a_missing_answer_gets_the_graduated_marker():
    for text, kw, fallback in (("can I get it lil lowwer", {"p": .1}, None), ("any cheaper?", {"p": .1}, None),
                               ("can I get it lil lowwer", {"error": True}, "no_key")):
        jev, p = _jev(**kw)
        got, llm = _discounted_turn(text, p, "ask")
        assert got["parts"] == [] and got.get("graduated") is True and llm.calls == [], (text, got)
        assert len(jev.calls) == 1 and got["signal"] == {"fired": [], "fallback": fallback}, got["signal"]
    jev, p = _jev(error=True)
    got, llm = _discounted_turn("any cheaper?", p, "ask")
    assert got["parts"] == [] and got.get("graduated") is True and llm.calls == [], got
    assert got["signal"] == {"fired": [], "fallback": "no_key"}, got["signal"]


def case_kill_switch_sends_no_price_line_without_a_jev_call():
    jev, p = _jev(.9)
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        got, _ = _discounted_turn("can I get it lil lowwer", p, "ask")
        assert got.get("graduated") is True and got["signal"] == {"fired": [], "fallback": "off"}, got
        got, _ = _discounted_turn("any cheaper?", p, "ask")
        assert got.get("graduated") is True and got["signal"] == {"fired": [], "fallback": "off"}, got
    assert jev.calls == [], jev.calls


def case_sooo_much_after_the_closing_ppv_fires_the_haggle_offer():
    _rule(PPV)
    jev, p = _jev(.65)
    with p:
        got, llm = _turn([*HEAD, ("in", "omg sooo much")], STEP, OFFER_ARM, jev=None)
    assert got["parts"] == OFFER and llm.calls == [] and got["signal"] == FIRED, got
    assert (got["rate"]["step"], got["rate"]["trigger"]) == ("offer", "haggle"), got["rate"]
    assert len(jev.calls) == 1 and jev.calls[0]["ppv"] == "locked bundle of photos and videos, price $15, not bought"
    jev, p = _jev(.3)
    with p:
        got, _ = _turn([*HEAD, ("in", "u look expensive lol")], STEP, OFFER_ARM, jev=None)
    assert got["rate"]["step"] != "offer" and len(jev.calls) == 1, got


if __name__ == "__main__":
    _harness.run()
