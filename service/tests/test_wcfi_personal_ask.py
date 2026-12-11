#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402
from dataclasses import replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import _text_jev as tj, wcfi_personal_ask as pa  # noqa: E402
from automations.wcfi_settings import DEFAULTS, RATE_ASK_LINE, Settings  # noqa: E402

MAC = "show me that dick in front of ur mac with a claude session open and ill rate it 😈"
KID = ("nursery teacher", "school nurse", "pediatric nurse", "army mechanic", "police dispatcher office",
       "camping with my kids", "fishing with my son", "gaming with my kids", "student, studies finance",
       "retired electrician", "coach for my kids team", "veteran, truck driver", "army vet, gym", "coast guard boat",
       "navy pilot", "marines, fishing", "sheriff, hunting", "state trooper, golf", "my wife is a nurse")
JEV = {"Software Engineer": "coder", "web dev": "coder", "trucker": "trucker", "gym": "gym",
       "weightlifting, gaming": "gym", "hiking": "camping", "airline pilot": "pilot", "investment banker": "desk",
       "cars": "car", "bartender": "bartender", "programmer": "coder", "chef": "chef", "pilot": "pilot",
       "engineer": "none", "reading": "none", "devil": "none"} | dict.fromkeys(KID, "none")


ACC = "acc"


def _fan(occupation=None, hobbies=None):
    return SimpleNamespace(occupation=occupation, hobbies=hobbies)


def _answers(jev=JEV):
    tj._cache.clear()
    tj._keyed[ACC] = True
    labels = list(pa.SCENE_Q["criteria"])
    for text, sid in jev.items():
        tj._cache[tj._key(pa.SCENE, pa.SCENE_Q, pa._BARS, text)] = {k: .9 if k == sid else .1 / (len(labels) - 1)
                                                                   for k in labels}


def case_scene_table():
    _answers()
    table = [
        ("coder", _fan("Software Engineer"), "coder"),
        ("dev word", _fan("web dev"), "coder"),
        ("job beats hobby", _fan("trucker", "gym"), "trucker"),
        ("hobby when job is none", _fan("engineer", "weightlifting, gaming"), "gym"),
        ("hiking", _fan(None, "hiking"), "camping"),
        ("none twice", _fan("engineer", "reading"), None),
        ("nothing on file", _fan(), None),
        ("no fan", None, None),
        ("devil", _fan("devil"), None),
        ("kid job falls to hobby", _fan("school nurse", "gym"), "gym"),
        ("airline pilot", _fan("airline pilot"), "pilot"),
        ("banker", _fan("investment banker"), "desk"),
        ("cars", _fan(None, "cars"), "car"),
        ("bartender", _fan("bartender"), "bartender"),
        ("not asked yet", _fan("plumber", "golf"), None),
    ]
    for name, f, sid in table:
        assert pa.scene(ACC, f, DEFAULTS) == (sid and pa.SCENE_LINES[sid]), (name, pa.scene(ACC, f, DEFAULTS))


def case_rate_ask_personal_default_line_only_and_flag_off_keeps_it():
    _answers()
    coder = _fan("programmer")
    assert pa.rate_ask(ACC, coder, DEFAULTS) == MAC
    assert pa.rate_ask(ACC, _fan("engineer"), DEFAULTS) == RATE_ASK_LINE
    off = Settings.from_steps({"tuning": {"personal_ask_on": False}})
    assert off.personal_ask_on is False and pa.rate_ask(ACC, coder, off) == RATE_ASK_LINE
    custom = replace(DEFAULTS, rate_ask_line="pic pls")
    assert pa.rate_ask(ACC, coder, custom) == "pic pls"


def case_last_swaps_only_the_last_line_with_the_real_pct():
    _answers()
    lines = ["ok u want that discount? 😈", "send me a pic of ur dick, if i like it u get 40% off"]
    got = pa.last(ACC, lines, _fan("chef"), DEFAULTS, pa.PIC_OFFER, "40")
    assert got == [lines[0], "send me a pic of ur dick in ur kitchen with just ur apron on, if i like it u get 40% off "
                             "😈"]
    assert pa.last(ACC, lines, _fan("engineer"), DEFAULTS, pa.PIC_OFFER, "40") == lines
    assert pa.last(ACC, [], _fan("chef"), DEFAULTS, pa.PIC_OFFER, "40") == []
    assert "{" not in pa.last(ACC, ["x"], _fan("pilot"), DEFAULTS, pa.PACKAGE_ASK, 25)[0]


def case_kid_school_military_facts_get_no_scene_from_jev_none():
    _answers()
    for fact in KID:
        assert pa.scene(ACC, _fan(fact, fact), DEFAULTS) is None, fact
        assert pa.rate_ask(ACC, _fan(fact, fact), DEFAULTS) == RATE_ASK_LINE, fact
    assert pa._facts(_fan("school nurse", "camping with my kids")) == ["school nurse", "camping with my kids"]


def case_no_jev_answer_no_scene():
    _answers({})
    for fact in ("trucker", "Software Engineer", "school nurse", *KID):
        assert pa.scene(ACC, _fan(fact, fact), DEFAULTS) is None, fact
    _answers()
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        assert pa.scene(ACC, _fan("trucker"), DEFAULTS) is None and pa.rate_ask(ACC, _fan("programmer"), DEFAULTS) == RATE_ASK_LINE
    tj._keyed[ACC] = False
    assert pa.scene(ACC, _fan("trucker"), DEFAULTS) is None, "warm cache, account without a key"
    assert pa.scene("other", _fan("trucker"), DEFAULTS) is None, "warm cache, account never resolved"
    tj._cache.clear()


if __name__ == "__main__":
    _harness.run()
