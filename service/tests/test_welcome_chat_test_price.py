#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from unittest.mock import patch  # noqa: E402

from automations import wcfi_price, wcfi_settings  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from test_welcome_chat_test_api import DISC, DISCOUNT_SENT, STEP, PPV, _body, _discounted, _post, _Rate, _rule  # noqa: E402
from test_welcome_chat_test_haggle import HEAD, OFFER_ARM, _turn  # noqa: E402

OFFER = [wcfi_settings.HAGGLE_NO_AMOUNT,
         "<p>but send me a pic of ur dick, if i like it u get <strong>60% off</strong> 😈</p>"]


class Jev:
    def __init__(self, p=None, error: bool = False):
        self.p, self.error, self.calls = p, error, []

    async def __call__(self, st, account_id):
        self.calls.append(st)
        if self.error:
            raise GateError("no TypeSafe key")
        return self.p


def _jev(p=None, error: bool = False):
    wcfi_price._seen.clear()
    jev = Jev(p, error)
    return jev, patch.object(wcfi_price, "_ask", jev)


def _discounted_turn(text: str, jev_patch):
    msgs, st = _discounted()
    with jev_patch, _Rate():
        r, llm = _post(_body([*msgs, ("in", text)], fan_state=st))
    assert r.status_code == 200, r.text
    return r.json(), llm


def case_lowwer_after_the_discount_ppv_fires_the_package_ask():
    jev, p = _jev(.75)
    got, _ = _discounted_turn("can I get it lil lowwer", p)
    assert got["done"] is False and got["parts"] == DISCOUNT_SENT and got["bot"]["step"] == "rated_ask", got
    assert jev.calls == [{"fan_new_messages": "can I get it lil lowwer",
                          "ppv": "locked bundle of photos and videos at 60% off, price $6, not bought",
                          "her_last_line": _strip_html(DISC["text"])}], jev.calls


def case_discounted_fan_whose_words_miss_gets_the_graduated_marker():
    for kw in ({"p": .49}, {"error": True}):
        jev, p = _jev(**kw)
        got, llm = _discounted_turn("can I get it lil lowwer", p)
        assert got["parts"] == [] and got.get("graduated") is True and llm.calls == [], got
        assert len(jev.calls) == 1, jev.calls
    jev, p = _jev(.99)
    got, _ = _discounted_turn("any cheaper?", p)
    assert got["parts"] == DISCOUNT_SENT and jev.calls == [] and not got.get("graduated"), got


def case_sooo_much_after_the_closing_ppv_fires_the_haggle_offer():
    _rule(PPV)
    jev, p = _jev(.65)
    with p:
        got, llm = _turn([*HEAD, ("in", "omg sooo much")], STEP, OFFER_ARM)
    assert got["parts"] == OFFER and llm.calls == [], got
    assert (got["rate"]["step"], got["rate"]["trigger"]) == ("offer", "haggle"), got["rate"]
    assert len(jev.calls) == 1 and jev.calls[0]["ppv"] == "locked bundle of photos and videos, price $15, not bought"
    jev, p = _jev(.3)
    with p:
        got, _ = _turn([*HEAD, ("in", "u look expensive lol")], STEP, OFFER_ARM)
    assert got["rate"]["step"] != "offer" and len(jev.calls) == 1, got


if __name__ == "__main__":
    _harness.run()
