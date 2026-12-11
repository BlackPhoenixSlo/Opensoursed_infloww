from __future__ import annotations

import logging
from typing import Any

from . import _jev, _text_jev, wcfi_settings

log = logging.getLogger(__name__)

SCENE_LINES: dict[str, str] = {
    "coder": "in front of ur mac with a claude session open",
    "gym": "right after ur workout while ur still pumped",
    "gamer": "with ur game paused on the screen",
    "trucker": "in ur truck cab",
    "chef": "in ur kitchen with just ur apron on",
    "medic": "in ur scrubs",
    "trades": "in ur work boots and nothing else",
    "desk": "at ur desk",
    "golf": "with ur golf clubs",
    "boat": "on ur boat",
    "guitar": "with ur guitar in ur lap",
    "camping": "in ur tent",
    "pilot": "in ur pilot uniform",
    "firefighter": "in ur firefighter gear",
    "car": "in ur car",
    "sports": "in ur jersey",
    "bartender": "behind the bar after close",
    "beach": "on the beach",
    "hunting": "in ur hunting gear",
}

SCENE = "scene"
SCENE_FIELD = "his_job_or_hobby"
SCENE_BAR = 0.80
SCENE_Q: dict[str, Any] = {"kind": "choice", "instructions": (
    "`his_job_or_hobby` is what a fan told a creator about his job or his hobbies. Which one of these is something "
    "he himself does now? Read slang and typos the way a chatter would. If the text touches anything listed under "
    "none, the answer is none even when another option also fits."), "criteria": {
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
    "none": "Pick this whenever the text mentions any of these, even if another option also fits: children, kids, "
            "a son, daughter, nephew or niece, babies, minors, teens, school, students, teachers or teaching, "
            "coaching kids, daycare, youth work, pediatrics; police, cops, sheriffs, troopers; the military, army, "
            "navy, air force, marines, coast guard, national guard, or veterans; a job he used to have, quit or "
            "retired from; someone else's job or hobby (his wife, girlfriend, dad, mom, brother, buddy). Also pick "
            "this when none of the other options fits well"}}
_BARS = {f"{SCENE}.pick": SCENE_BAR}

RATE_ASK = "show me that dick {scene} and ill rate it 😈"
PIC_OFFER = "send me a pic of ur dick {scene}, if i like it u get {pct}% off 😈"
PACKAGE_ASK = ("send me one with ur face AND ur dick {scene} "
               "and if i like the whole package ill give u another {pct}% off")
PACKAGE_RATE = "send me one with ur face AND ur dick {scene} and ill rate the whole package 😈"


def _facts(f: Any) -> list[str]:
    texts = (str(getattr(f, k, None) or "").strip() for k in ("occupation", "hobbies"))
    return [t for t in texts if t]


def _pick(account_id: str, text: str) -> str:
    probs = _text_jev.get(account_id, SCENE, SCENE_Q, _BARS, text)
    if probs is None:
        return ""
    sid, p = max(probs.items(), key=lambda kv: kv[1])
    return SCENE_LINES.get(sid, "") if p >= SCENE_BAR else ""


def scene(account_id: str, f: Any, settings) -> str | None:
    if f is None or not settings.personal_ask_on:
        return None
    return next((where for text in _facts(f) if (where := _pick(account_id, text))), None)


async def ready(account_id: str, f: Any, settings) -> None:
    if f is None or not settings.personal_ask_on:
        return
    facts = _facts(f)
    if facts and not _jev.wcfi_on():
        log.info("wcfi_scene skipped account=%s reason=%s", account_id, "off")
        return
    for text in facts:
        await _text_jev.fill(account_id, SCENE, SCENE_Q, _BARS, SCENE_FIELD, text)
        if _pick(account_id, text):
            break
        if _text_jev.get(account_id, SCENE, SCENE_Q, _BARS, text) is None:
            log.info("wcfi_scene skipped account=%s reason=%s", account_id, "no_answer")


def last(account_id: str, lines: list[str], f: Any, settings, template: str, pct: Any = None) -> list[str]:
    where = scene(account_id, f, settings)
    if where is None or not lines:
        return lines
    return [*lines[:-1], template.replace("{scene}", where).replace("{pct}", str(pct))]


def rate_ask(account_id: str, f: Any, settings) -> str:
    line = settings.rate_ask_line
    return last(account_id, [line], f, settings, RATE_ASK)[0] if line == wcfi_settings.RATE_ASK_LINE else line
