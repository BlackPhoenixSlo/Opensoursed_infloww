#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402

from automations import wcfi_settings  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from test_welcome_chat_test_api import (DISCOUNT_SENT, MSGS5, PPV, STEP, FakeLLM, _body, _discounted, _post,  # noqa: E402
                                        _Rate, _rule, _step)

REACT = "haha a man of systems i like that"
ON = {**PPV, "tuning": {"react_first_on": True}}


def _turn(msgs, rate, reply=REACT):
    with _Rate():
        r, llm = _post(_step(msgs, rate), FakeLLM(reply=reply))
    assert r.status_code == 200, r.text
    return r.json(), llm


def _react_calls(llm) -> list[str]:
    return [json.dumps(c, ensure_ascii=False) for c in llm.calls if "word for word" in json.dumps(c, ensure_ascii=False)]


def case_reask_after_his_text_is_preceded_by_a_reaction():
    _rule(ON)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    got, _ = _turn(msgs, STEP)
    assert got["parts"] == [REACT, wcfi_settings.RATE_ASK_LINE], got["parts"]
    msgs += [*(("out", p) for p in got["parts"]), ("in", "what do u do"), ("out", "hm"),
             ("in", "I just like automating stuff")]
    got, llm = _turn(msgs, got["fan_state"]["rate"])
    assert got["parts"] == [REACT, wcfi_settings.RATE_REASK_LINE] and got["fan_state"]["rate"]["pic_asks"] == 2, got
    calls = _react_calls(llm)
    assert len(calls) == 1 and "I just like automating stuff" in calls[0] and wcfi_settings.RATE_REASK_LINE in calls[0]
    assert "CONTEXT (to understand him only" in calls[0] and "for $15" in calls[0], calls[0][:3000]


def case_reaction_is_not_word_filtered():
    _rule(ON)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    for line in ("how old are u?", "only $5 for u 60% off", "u get it free"):
        got, _ = _turn(msgs, STEP, reply=line)
        assert [_strip_html(x) for x in got["parts"]] == [line, wcfi_settings.RATE_ASK_LINE], (line, got["parts"])


def case_react_off_and_pre_close_have_no_reaction_or_context():
    _rule({**PPV, "tuning": {"react_first_on": False}})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    got, llm = _turn(msgs, STEP)
    assert got["parts"] == [wcfi_settings.RATE_ASK_LINE] and _react_calls(llm) == [], got
    _rule(ON)
    with _Rate():
        r, llm = _post(_body(MSGS5[:3]), FakeLLM(reply=REACT))
    assert r.status_code == 200 and all("CONTEXT (to understand him only" not in json.dumps(c) for c in llm.calls), r.text


def case_discounted_fan_saying_anything_gets_a_reaction_then_the_package_ask():
    msgs, st = _discounted(react_first_on=True)
    with _Rate():
        r, llm = _post(_body([*msgs, ("in", "Is the content the same")], fan_state=st), FakeLLM(reply=REACT))
    got = r.json()
    assert got["parts"] == [REACT, *DISCOUNT_SENT] and not got.get("graduated"), got
    calls = _react_calls(llm)
    assert len(calls) == 1 and "Is the content the same" in calls[0], calls


if __name__ == "__main__":
    _harness.run()
