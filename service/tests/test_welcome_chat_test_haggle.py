#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from _wcfi_price_jev import price_jev  # noqa: E402
from automations import wcfi_rate, wcfi_settings  # noqa: E402
from test_welcome_chat_test_api import (  # noqa: E402
    MSGS5, PPV, RATING, STEP, FakeLLM, _jpeg, _plains, _post, _Rate, _rule, _step,
)

OFFER_ARM = {"haggle_tease_pct": 0}
TEASE_ARM = {"haggle_tease_pct": 100}
HEAD = [*MSGS5, ("out", "a lil gift 😘")]
NUDGE = wcfi_rate.HAGGLE_NUDGE.replace("{pct}", "60")
_CONTENT = [line.replace("{pct}", "60") for line in wcfi_settings.CONTENT_OFFER_LINES]


def _turn(msgs, rs, tune, llm=None, jev=price_jev, **extra):
    with _Rate(**extra.pop("rate", {})):
        r, llm = _post(_step(msgs, rs, tuning=tune, **extra), llm or FakeLLM(reply="haha come on show me"), jev=jev)
    assert r.status_code == 200, r.text
    return r.json(), llm


def _next(msgs, got, his: str):
    return [*msgs, *[("out", p) for p in got["parts"] if isinstance(p, str)], ("in", his)]


def _nudged(got, llm, n: int):
    assert got["done"] is False and got["rate"]["step"] == "nudge", got
    assert got["rate"]["nudges"] == n and got["rate"]["nudge_cap"] == 2, got["rate"]
    assert got["fan_state"]["rate"]["nudges"] == n and got["parts"], got
    assert all(isinstance(p, str) for p in got["parts"]), got["parts"]
    assert any(NUDGE in s for s in llm.writer_systems()), llm.writer_systems()


def case_offer_arm_haggle_nudges_twice_then_ends_no_pic():
    _rule(PPV)
    OFF = {**OFFER_ARM, "rate_nopic_asks": 0}
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, llm = _turn(msgs, STEP, OFF)
    assert got["parts"] == ["3$ no 😂", "<p>but send me a pic of ur dick, if i like it u get <strong>60% off</strong> 😈</p>"], got
    assert llm.calls == [] and got["rate"]["step"] == "offer", got
    assert (got["rate"]["trigger"], got["rate"]["arm"], got["rate"]["nudges"]) == ("haggle", "offer", 0), got["rate"]
    rs = got["fan_state"]["rate"]
    assert (rs["ask_trigger"], rs["haggle_arm"], rs["nudges"], rs["asked_n"]) == ("haggle", "offer", 0, 7), rs
    for n in (1, 2):
        msgs = _next(msgs, got, "lol no")
        got, llm = _turn(msgs, got["fan_state"]["rate"], OFF)
        _nudged(got, llm, n)
        assert (got["rate"]["trigger"], got["rate"]["arm"]) == ("haggle", "offer"), got["rate"]
    got, llm = _turn(_next(msgs, got, "nah"), got["fan_state"]["rate"], OFF)
    assert got["done"] is True and got["reason"] == "no_pic" and llm.writer_systems() == [], got


def case_tease_arm_haggle_teases_then_offers_then_nudges():
    _rule(PPV)
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, _ = _turn(msgs, STEP, TEASE_ARM, FakeLLM(reply="haha 3$?? no way babe"))
    assert got["rate"]["step"] == "tease" and got["rate"]["arm"] == "tease", got["rate"]
    msgs = _next(msgs, got, "lol ok")
    got, llm = _turn(msgs, got["fan_state"]["rate"], TEASE_ARM)
    assert _plains(got) == [line.replace("{pct}", "60") for line in wcfi_settings.HAGGLE_EARNED_LINES], got
    assert (got["rate"]["step"], got["rate"]["trigger"], got["rate"]["arm"]) == ("offer", "haggle", "tease"), got
    assert got["fan_state"]["rate"]["haggle_arm"] == "tease", got["fan_state"]
    got, llm = _turn(_next(msgs, got, "nah"), got["fan_state"]["rate"], TEASE_ARM)
    _nudged(got, llm, 1)
    assert got["rate"]["arm"] == "tease", got["rate"]


def case_content_ask_after_the_ppv_per_arm():
    _rule(PPV)
    msgs = [*HEAD, ("in", "send me more")]
    got, _ = _turn(msgs, STEP, OFFER_ARM)
    assert _plains(got) == [*_CONTENT[:-1], _CONTENT[-1].removesuffix(" 😈")], got
    assert (got["rate"]["trigger"], got["fan_state"]["rate"]["ask_trigger"]) == ("content", "content"), got
    got, llm = _turn(_next(msgs, got, "hmm"), got["fan_state"]["rate"], OFFER_ARM)
    _nudged(got, llm, 1)
    got, _ = _turn(msgs, STEP, TEASE_ARM, FakeLLM(reply="mm u want more? earn it"))
    assert (got["rate"]["step"], got["rate"]["trigger"]) == ("tease", "content"), got["rate"]
    got, _ = _turn(_next(msgs, got, "ok how"), got["fan_state"]["rate"], TEASE_ARM)
    assert _plains(got) == [line.replace("{pct}", "60") for line in wcfi_settings.HAGGLE_EARNED_LINES], got
    assert (got["rate"]["trigger"], got["rate"]["arm"]) == ("content", "tease"), got["rate"]


def case_plain_ask_then_haggle_nudges_once_without_a_second_offer():
    _rule(PPV)
    OFF = {**OFFER_ARM, "rate_nopic_asks": 0}
    msgs = [*HEAD, ("in", "nice"), ("out", "hehe"), ("in", "so what else"),
            ("out", "send me a pic of ur dick and ill rate it 😈"), ("in", "gimme for 3$")]
    got, llm = _turn(msgs, {**STEP, "asked_n": 9}, OFF)
    _nudged(got, llm, 1)
    assert got["rate"]["trigger"] is None and got["fan_state"]["rate"]["ask_trigger"] is None, got
    got, llm = _turn(_next(msgs, got, "lol"), got["fan_state"]["rate"], OFF)
    assert got["done"] is True and got["reason"] == "no_pic", got


def case_nudges_off_chats_on_then_ends_no_pic():
    _rule(PPV)
    tune = {**OFFER_ARM, "haggle_nudge_on": False, "rate_nopic_asks": 0}
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, _ = _turn(msgs, STEP, tune)
    msgs = _next(msgs, got, "lol no")
    got, llm = _turn(msgs, got["fan_state"]["rate"], tune)
    assert got["rate"]["step"] == "chat" and got["rate"]["nudge_cap"] == 0, got["rate"]
    assert not any(NUDGE in s for s in llm.writer_systems()), llm.writer_systems()
    got, _ = _turn(_next(msgs, got, "nah"), got["fan_state"]["rate"], tune)
    assert got["done"] is True and got["reason"] == "no_pic", got


def case_pic_after_a_nudge_rates_and_sends_the_discount():
    _rule(PPV)
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, _ = _turn(msgs, STEP, OFFER_ARM)
    msgs = _next(msgs, got, "lol no")
    got, _ = _turn(msgs, got["fan_state"]["rate"], OFFER_ARM)
    got, _ = _turn(_next(msgs, got, "fine here"), got["fan_state"]["rate"], OFFER_ARM, FakeLLM(reply=RATING),
                   photo=_jpeg(), rate={"bucket": "big"})
    assert got["rate"]["step"] == "rated" and got["fan_state"]["rate"]["discounts"] == 1, got
    disc = got["rate"]["discount_ppv"]
    assert (disc["price_cents"], disc["pct"]) == (600, 60), disc


def case_skipped_pic_after_the_offer_stops_nudges():
    _rule(PPV)
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, _ = _turn(msgs, STEP, OFFER_ARM)
    for bucket in ("not_dick_pic", "unclear"):
        pic_msgs = _next(msgs, got, "here")
        got2, _ = _turn(pic_msgs, got["fan_state"]["rate"], OFFER_ARM, photo=_jpeg(), rate={"bucket": bucket})
        assert got2["done"] is False and got2["fan_state"]["rate"]["shown"] is True, (bucket, got2)
        got3, llm = _turn(_next(pic_msgs, got2, "so?"), got2["fan_state"]["rate"], OFFER_ARM)
        assert (got3.get("rate") or {}).get("step") != "nudge" and got3["rate"]["nudge_cap"] == 0, (bucket, got3)
        assert not any(NUDGE in s for s in llm.writer_systems()), (bucket, llm.writer_systems())


def case_minor_face_or_words_flag_with_no_reply():
    _rule(PPV)
    msgs = [*HEAD, ("in", "gimme for 3$")]
    got, _ = _turn(msgs, STEP, OFFER_ARM)
    rs = got["fan_state"]["rate"]
    minor = {"face_visible": "yes", "face_and_dick_same_photo": "yes", "looks_adult": "no"}
    got2, llm = _turn(_next(msgs, got, "here"), rs, OFFER_ARM, photo=_jpeg(), rate={"face": minor})
    assert got2["done"] is True and got2["reason"] == "flagged" and got2["parts"] == [], got2
    assert llm.writer_systems() == [], llm.calls
    got2, llm = _turn(_next(msgs, got, "lol im 16 tho"), rs, OFFER_ARM)
    assert got2["reason"] == "flagged" and got2["parts"] == [] and llm.writer_systems() == [], got2


if __name__ == "__main__":
    _harness.run()
