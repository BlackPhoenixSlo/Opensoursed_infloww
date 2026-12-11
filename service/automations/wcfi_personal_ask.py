from __future__ import annotations

import re
from typing import Any

from . import wcfi_settings

SCENES = (
    (r"(?<!medical )\bcod(?:er|ing)\b|\bprogrammer|software|\b(?:web|app|game) ?dev|devops|sysadmin|data scien|"
     r"\bpython\b|javascript|\bfull ?stack\b|\bbackend\b|\bfrontend\b",
     "in front of ur mac with a claude session open"),
    (r"\bgym\b|weightlift|powerlift|\blifting weights|workout|working ?out|fitness|bodybuild|crossfit|personal trainer",
     "right after ur workout while ur still pumped"),
    (r"\bgam(?:er|ing)\b|video ?games?|xbox|playstation|\bps5\b", "with ur game paused on the screen"),
    (r"\btruck", "in ur truck cab"),
    (r"\bchef\b|\bcook(?:s|ing)?\b|\bline cook", "in ur kitchen with just ur apron on"),
    (r"\bnurse\b|\bdoctor\b(?! who)|paramedic|surgeon|\bemt\b", "in ur scrubs"),
    (r"construction|(?<!computer )\bbuilder\b|electrician|plumber|carpenter|welder|roofer|mechanic",
     "in ur work boots and nothing else"),
    (r"accountant|\bfinance\b|\bbanker\b|\bbanking\b|lawyer|attorney|consultant|\boffice job\b|\banalyst",
     "at ur desk"),
    (r"\bgolf", "with ur golf clubs"),
    (r"\bfishing\b|\bboat", "on ur boat"),
    (r"guitar", "with ur guitar in ur lap"),
    (r"camping|\bhik(?:e|es|ing)\b", "in ur tent"),
    (r"\bpilot\b(?!\s*car)", "in ur pilot uniform"),
    (r"firefight|fireman", "in ur firefighter gear"),
    (r"\bcars?\b|car guy|\bjdm\b|drifting", "in ur car"),
    (r"football|basketball|soccer|\bnfl\b|\bnba\b|hockey", "in ur jersey"),
    (r"bartend", "behind the bar after close"),
    (r"\bbeach\b|swimming|surf", "on the beach"),
    (r"\bhunting\b", "in ur hunting gear"),
)
DENY = re.compile(r"\bkids?\b|\bson\b|daughter|child|school|student|\bteach|nurser|daycare|youth|pediatric|"
                  r"\bpolice\b|\bcop\b|\barmy\b|military|\bnavy\b|soldier|marine|air ?force|\busaf\b|veteran|\bvet\b|"
                  r"coast ?guard|national guard|\bsheriff|\btrooper|\bmy (?:wife|gf|dad|mom)\b|"
                  r"retired|used to|former|\bex[- ]")
_SCENES = tuple((re.compile(p), s) for p, s in SCENES)

RATE_ASK = "show me that dick {scene} and ill rate it 😈"
PIC_OFFER = "send me a pic of ur dick {scene}, if i like it u get {pct}% off 😈"
PACKAGE_ASK = ("send me one with ur face AND ur dick {scene} "
               "and if i like the whole package ill give u another {pct}% off")
PACKAGE_RATE = "send me one with ur face AND ur dick {scene} and ill rate the whole package 😈"


def scene(f: Any, settings) -> str | None:
    if f is None or not settings.personal_ask_on:
        return None
    for fact in (getattr(f, "occupation", None), getattr(f, "hobbies", None)):
        text = str(fact or "").lower().strip()
        if DENY.search(text):
            continue
        for pat, where in _SCENES:
            if pat.search(text):
                return where
    return None


def last(lines: list[str], f: Any, settings, template: str, pct: Any = None) -> list[str]:
    where = scene(f, settings)
    if where is None or not lines:
        return lines
    return [*lines[:-1], template.replace("{scene}", where).replace("{pct}", str(pct))]


def rate_ask(f: Any, settings) -> str:
    line = settings.rate_ask_line
    return last([line], f, settings, RATE_ASK)[0] if line == wcfi_settings.RATE_ASK_LINE else line
