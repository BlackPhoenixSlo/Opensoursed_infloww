#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from dataclasses import replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from automations import wcfi_personal_ask as pa  # noqa: E402
from automations.wcfi_settings import DEFAULTS, RATE_ASK_LINE, Settings  # noqa: E402

MAC = "show me that dick in front of ur mac with a claude session open and ill rate it 😈"


def _fan(occupation=None, hobbies=None):
    return SimpleNamespace(occupation=occupation, hobbies=hobbies)


def case_scene_table():
    table = [
        ("coder", _fan("Software Engineer"), "in front of ur mac with a claude session open"),
        ("dev word", _fan("web dev"), "in front of ur mac with a claude session open"),
        ("job beats hobby", _fan("trucker", "gym"), "in ur truck cab"),
        ("hobby when job misses", _fan("engineer", "weightlifting, gaming"),
         "right after ur workout while ur still pumped"),
        ("hiking", _fan(None, "hiking"), "in ur tent"),
        ("no match", _fan("engineer", "reading"), None),
        ("nothing on file", _fan(), None),
        ("no fan", None, None),
        ("devil is not dev", _fan("devil"), None),
        ("denied job falls to hobby", _fan("school nurse", "gym"), "right after ur workout while ur still pumped"),
        ("python all day", _fan("i write python all day"), "in front of ur mac with a claude session open"),
        ("airline pilot", _fan("airline pilot"), "in ur pilot uniform"),
        ("banker", _fan("investment banker"), "at ur desk"),
        ("working out", _fan(None, "working out, cars"), "right after ur workout while ur still pumped"),
        ("cars", _fan(None, "cars"), "in ur car"),
        ("pilot car is a car", _fan("pilot car driver"), "in ur car"),
        ("bartender", _fan("bartender"), "behind the bar after close"),
    ]
    for name, f, want in table:
        assert pa.scene(f, DEFAULTS) == want, (name, pa.scene(f, DEFAULTS))


def case_rate_ask_personal_default_line_only_and_flag_off_keeps_it():
    coder = _fan("programmer")
    assert pa.rate_ask(coder, DEFAULTS) == MAC
    assert pa.rate_ask(_fan("engineer"), DEFAULTS) == RATE_ASK_LINE
    off = Settings.from_steps({"tuning": {"personal_ask_on": False}})
    assert off.personal_ask_on is False and pa.rate_ask(coder, off) == RATE_ASK_LINE
    custom = replace(DEFAULTS, rate_ask_line="pic pls")
    assert pa.rate_ask(coder, custom) == "pic pls"


def case_last_swaps_only_the_last_line_with_the_real_pct():
    lines = ["ok u want that discount? 😈", "send me a pic of ur dick, if i like it u get 40% off"]
    got = pa.last(lines, _fan("chef"), DEFAULTS, pa.PIC_OFFER, "40")
    assert got == [lines[0], "send me a pic of ur dick in ur kitchen with just ur apron on, if i like it u get 40% off "
                             "😈"]
    assert pa.last(lines, _fan("engineer"), DEFAULTS, pa.PIC_OFFER, "40") == lines
    assert pa.last([], _fan("chef"), DEFAULTS, pa.PIC_OFFER, "40") == []
    assert "{" not in pa.last(["x"], _fan("pilot"), DEFAULTS, pa.PACKAGE_ASK, 25)[0]


def case_declined_and_false_positive_facts_get_no_scene():
    for fact in ("nursery teacher", "school nurse", "pediatric nurse", "army mechanic", "police dispatcher office",
                 "camping with my kids", "fishing with my son", "gaming with my kids", "student, studies finance",
                 "retired electrician", "real estate developer", "programme manager", "medical coding", "bankrupt",
                 "post office", "shoplifting", "doctor who fan", "doctoral student", "baking cookies",
                 "retail sales", "the office", "computer builder", "marine biologist", "used to work construction"):
        assert pa.scene(_fan(fact, fact), DEFAULTS) is None, (fact, pa.scene(_fan(fact, fact), DEFAULTS))


def case_no_animal_or_kid_scenes():
    for bad in ("dog", "cat", "pet", "kid", "teacher", "student", "farm", "police", "army"):
        assert pa.scene(_fan(bad, bad), DEFAULTS) is None, bad


def case_no_military_scenes():
    for bad in ("air force pilot", "usaf pilot", "airforce mechanic", "veteran, truck driver", "army vet, gym",
                "coast guard boat", "national guard pilot", "navy pilot", "marines, fishing", "sheriff, hunting",
                "state trooper, golf"):
        assert pa.scene(_fan(bad, bad), DEFAULTS) is None, (bad, pa.scene(_fan(bad, bad), DEFAULTS))


if __name__ == "__main__":
    _harness.run()
