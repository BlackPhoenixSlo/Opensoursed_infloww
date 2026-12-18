#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402
import random  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from automations import (  # noqa: E402
    _clock,
    _voice,
    autoreply,
    welcome_chatter_for_info as wcfi,
)
from automations._prompt_rules import ONPLATFORM_GUARDRAIL  # noqa: E402
from db.models import Fan  # noqa: E402

PERSONA = (
    "You are Chloe, a 22-year-old creator from Austin who loves coffee, pilates, "
    "and teasing fans in DMs. You have green eyes and a playful sense of humor."
)


def _shared_prefix_ratio(a: str, b: str) -> float:
    pref = os.path.commonprefix([a, b])
    return len(pref) / max(1, min(len(a), len(b)))


def case_wcfi_system_shares_stable_prefix_across_turns_and_minutes():
    f1 = Fan(account_id="a1", fan_id=1, real_name="Marcus", his_age="28", home_city="Chicago")
    f2 = Fan(account_id="a1", fan_id=2, real_name="Devon", his_age="31", home_city="Denver")
    c1 = SimpleNamespace(messages=[("in", "hey how was ur day")], sent_idx=set(), last_dir="in", ppv_ctx=None)
    c2 = SimpleNamespace(messages=[("in", "what u up to tonight?")], sent_idx=set(), last_dir="in", ppv_ctx=None)
    t1 = _clock.clock_line(-360, now=datetime(2026, 12, 17, 14, 0))
    t2 = _clock.clock_line(-360, now=datetime(2026, 12, 17, 14, 7))
    m1, _ = wcfi._build_messages(
        PERSONA, f1, c1, set(), rng=random.Random(1), style_on=True, painful_on=True,
        lang="en", clock=t1, v=_voice.HER, guardrail=ONPLATFORM_GUARDRAIL,
    )
    m2, _ = wcfi._build_messages(
        PERSONA, f2, c2, {"name"}, rng=random.Random(2), style_on=True, painful_on=True,
        lang="en", clock=t2, v=_voice.HER, guardrail=ONPLATFORM_GUARDRAIL,
    )
    s1, s2 = m1[0]["content"], m2[0]["content"]
    ratio = _shared_prefix_ratio(s1, s2)
    assert ratio >= 0.70, f"wcfi shared prefix too small: {ratio:.3f}"
    assert s1.index("HOW YOU TEXT") < s1.index("RIGHT NOW for you") < s1.index("STYLE FOR THIS MESSAGE")


def case_autoreply_system_shares_stable_prefix_across_turns_and_minutes():
    f1 = Fan(account_id="a1", fan_id=1, real_name="Marcus")
    f2 = Fan(account_id="a1", fan_id=2, real_name="Devon")
    t1 = _clock.clock_line(-360, now=datetime(2026, 12, 17, 14, 0))
    t2 = _clock.clock_line(-360, now=datetime(2026, 12, 17, 14, 5))
    m1 = autoreply._build_messages(
        PERSONA, f1, [("in", "hey")], autoreply._STYLE_VARIANTS[0],
        style_on=True, painful_on=True, lang="en", clock=t1, v=_voice.HER,
        photo="seen", guardrail=ONPLATFORM_GUARDRAIL,
    )
    m2 = autoreply._build_messages(
        PERSONA, f2, [("in", "sup")], autoreply._STYLE_VARIANTS[2],
        style_on=True, painful_on=True, lang="en", clock=t2, v=_voice.HER,
        photo="", guardrail=ONPLATFORM_GUARDRAIL,
    )
    s1, s2 = m1[0]["content"], m2[0]["content"]
    ratio = _shared_prefix_ratio(s1, s2)
    assert ratio >= 0.80, f"autoreply shared prefix too small: {ratio:.3f}"
    assert s1.index("HARD RULES:") < s1.index("RIGHT NOW for you") < s1.index("THIS MESSAGE —")


def case_language_directive_is_last_in_every_builder():
    from automations import _language
    d = _language.output_language_directive("es")
    assert d
    f = Fan(account_id="a1", fan_id=1, real_name="Marcus")
    c = SimpleNamespace(messages=[("in", "hola")], sent_idx=set(), last_dir="in", ppv_ctx=None)
    clock = _clock.clock_line(-360, now=datetime(2026, 12, 17, 14, 0))
    systems = {
        "wcfi": wcfi._build_messages(
            PERSONA, f, c, set(), rng=random.Random(1), style_on=True, painful_on=True,
            lang="es", clock=clock, v=_voice.HER, guardrail=ONPLATFORM_GUARDRAIL,
        )[0][0]["content"],
        "autoreply": autoreply._build_messages(
            PERSONA, f, [("in", "hola")], autoreply._STYLE_VARIANTS[0], style_on=True,
            painful_on=True, lang="es", clock=clock, v=_voice.HER, photo="seen",
            guardrail=ONPLATFORM_GUARDRAIL,
        )[0]["content"],
    }
    not_last = [name for name, system in systems.items() if not system.endswith(d)]
    assert not not_last, f"language directive is not last in: {not_last}"


if __name__ == "__main__":
    _harness.run()
