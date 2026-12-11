from __future__ import annotations

import re
from typing import Any

from . import _text_jev, wcfi_settings

SCENES = (
    ("coder", r"(?<!medical )\bcod(?:er|ing)\b|\bprogrammer|software|\b(?:web|app|game) ?dev|devops|sysadmin|"
     r"data scien|\bpython\b|javascript|\bfull ?stack\b|\bbackend\b|\bfrontend\b",
     "in front of ur mac with a claude session open"),
    ("gym", r"\bgym\b|weightlift|powerlift|\blifting weights|workout|working ?out|fitness|bodybuild|crossfit|"
     r"personal trainer",
     "right after ur workout while ur still pumped"),
    ("gamer", r"\bgam(?:er|ing)\b|video ?games?|xbox|playstation|\bps5\b", "with ur game paused on the screen"),
    ("trucker", r"\btruck", "in ur truck cab"),
    ("chef", r"\bchef\b|\bcook(?:s|ing)?\b|\bline cook", "in ur kitchen with just ur apron on"),
    ("medic", r"\bnurse\b|\bdoctor\b(?! who)|paramedic|surgeon|\bemt\b", "in ur scrubs"),
    ("trades", r"construction|(?<!computer )\bbuilder\b|electrician|plumber|carpenter|welder|roofer|mechanic",
     "in ur work boots and nothing else"),
    ("desk", r"accountant|\bfinance\b|\bbanker\b|\bbanking\b|lawyer|attorney|consultant|\boffice job\b|\banalyst",
     "at ur desk"),
    ("golf", r"\bgolf", "with ur golf clubs"),
    ("boat", r"\bfishing\b|\bboat", "on ur boat"),
    ("guitar", r"guitar", "with ur guitar in ur lap"),
    ("camping", r"camping|\bhik(?:e|es|ing)\b", "in ur tent"),
    ("pilot", r"\bpilot\b(?!\s*car)", "in ur pilot uniform"),
    ("firefighter", r"firefight|fireman", "in ur firefighter gear"),
    ("car", r"\bcars?\b|car guy|\bjdm\b|drifting", "in ur car"),
    ("sports", r"football|basketball|soccer|\bnfl\b|\bnba\b|hockey", "in ur jersey"),
    ("bartender", r"bartend", "behind the bar after close"),
    ("beach", r"\bbeach\b|swimming|surf", "on the beach"),
    ("hunting", r"\bhunting\b", "in ur hunting gear"),
)
DENY = re.compile(r"\bkids?\b|\bson\b|daughter|child|school|student|\bteach|nurser|daycare|youth|pediatric|"
                  r"\bpolice\b|\bcop\b|\barmy\b|military|\bnavy\b|soldier|marine|air ?force|\busaf\b|veteran|\bvet\b|"
                  r"coast ?guard|national guard|\bsheriff|\btrooper|\bmy (?:wife|gf|dad|mom)\b|"
                  r"retired|used to|former|\bex[- ]")
_SCENES = tuple((re.compile(p), s) for _, p, s in SCENES)
_WHERE = {sid: where for sid, _, where in SCENES}

SCENE = "scene"
SCENE_FIELD = "his_job_or_hobby"
SCENE_BAR = 0.80
SCENE_Q: dict[str, Any] = {"kind": "choice", "instructions": (
    "`his_job_or_hobby` is what a fan told a creator about his job or his hobbies. Which one of these is something "
    "he himself does now? Read slang and typos the way a chatter would."), "criteria": {
    "coder": "He writes code or works in software or IT: programmer, developer, software engineer, data scientist, "
             "sysadmin, devops",
    "gym": "He lifts weights, works out, goes to the gym, does CrossFit or bodybuilding, or is a personal trainer",
    "gamer": "He plays video games: gaming, Xbox, PlayStation, PC games",
    "trucker": "He drives a truck for work or is into trucks",
    "chef": "He cooks: a chef, a line cook, or cooking as a hobby",
    "medic": "He treats patients: nurse, doctor, paramedic, EMT, surgeon",
    "trades": "He works with his hands on a job site or in a shop: construction, electrician, plumber, carpenter, "
              "welder, roofer, mechanic",
    "desk": "He works an office or desk job: accountant, finance, banker, lawyer, consultant, analyst",
    "golf": "He plays golf",
    "boat": "He goes fishing or boating",
    "guitar": "He plays guitar",
    "camping": "He goes camping or hiking",
    "pilot": "He flies planes as a pilot",
    "firefighter": "He is a firefighter",
    "car": "He is into cars: a car guy, JDM, drifting, working on his car",
    "sports": "He plays or follows team sports: football, basketball, soccer, hockey",
    "bartender": "He tends bar",
    "beach": "He goes to the beach, swims or surfs",
    "hunting": "He hunts",
    "none": "None of these fits well, or it is about kids, school, students, teaching, police, the military or "
            "veterans, a job he used to have or retired from, or someone else's job or hobby"}}
_BARS = {f"{SCENE}.pick": SCENE_BAR}

RATE_ASK = "show me that dick {scene} and ill rate it 😈"
PIC_OFFER = "send me a pic of ur dick {scene}, if i like it u get {pct}% off 😈"
PACKAGE_ASK = ("send me one with ur face AND ur dick {scene} "
               "and if i like the whole package ill give u another {pct}% off")
PACKAGE_RATE = "send me one with ur face AND ur dick {scene} and ill rate the whole package 😈"


def _facts(f: Any) -> list[str]:
    texts = (str(getattr(f, k, None) or "").strip() for k in ("occupation", "hobbies"))
    return [t for t in texts if t and not DENY.search(t.lower())]


def _pick(text: str) -> str:
    probs = _text_jev.get(SCENE, SCENE_Q, _BARS, text)
    if probs is None:
        low = text.lower()
        return next((where for pat, where in _SCENES if pat.search(low)), "")
    sid, p = max(probs.items(), key=lambda kv: kv[1])
    return _WHERE.get(sid, "") if p >= SCENE_BAR else ""


def scene(f: Any, settings) -> str | None:
    if f is None or not settings.personal_ask_on:
        return None
    return next((where for text in _facts(f) if (where := _pick(text))), None)


async def ready(account_id: str, f: Any, settings) -> None:
    if f is None or not settings.personal_ask_on:
        return
    for text in _facts(f):
        await _text_jev.fill(account_id, SCENE, SCENE_Q, _BARS, SCENE_FIELD, text)
        if _pick(text):
            break


def last(lines: list[str], f: Any, settings, template: str, pct: Any = None) -> list[str]:
    where = scene(f, settings)
    if where is None or not lines:
        return lines
    return [*lines[:-1], template.replace("{scene}", where).replace("{pct}", str(pct))]


def rate_ask(f: Any, settings) -> str:
    line = settings.rate_ask_line
    return last([line], f, settings, RATE_ASK)[0] if line == wcfi_settings.RATE_ASK_LINE else line
