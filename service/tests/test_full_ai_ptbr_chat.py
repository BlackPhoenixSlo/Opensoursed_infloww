#!/usr/bin/env python3
from __future__ import annotations

import _harness

from _full_ai_chat_helpers import A, B, OWNER_A, OWNER_B, _body, _db, _post, _reply, _rows
import contextlib

import accounts
from automations import _reply_shape, _voice, full_ai_turn
from db.engine import get_session
from db.models import AccountAiConfig

ZAP = "ok:me chama no zap amor kkk"


@contextlib.contextmanager
def _privacy_a(lang: str | None):
    orig, shape, typo = accounts.get_platform, _reply_shape.shape_parts, full_ai_turn.apply_typo_throttle
    seen: dict = {}

    def spy_shape(text, ctx):
        seen["shape"] = (ctx.lang, ctx.restrict_lang)
        return shape(text, ctx)

    async def spy_typo(*a, **k):
        seen["typo"] = k.get("lang")
        return await typo(*a, **k)

    async def set_lang(v):
        async with get_session() as s:
            (await s.get(AccountAiConfig, A)).language = v
    accounts.get_platform = lambda a: "privacy" if a == A else orig(a)
    _reply_shape.shape_parts, full_ai_turn.apply_typo_throttle = spy_shape, spy_typo
    _db(lambda: set_lang(lang))
    try:
        yield seen
    finally:
        accounts.get_platform = orig
        _reply_shape.shape_parts, full_ai_turn.apply_typo_throttle = shape, typo
        _db(lambda: set_lang(None))


def _system(fw) -> str:
    return fw.requests[0]["body"]["messages"][0]["content"]


def case_privacy_turn_is_ptbr_end_to_end():
    with _privacy_a(None) as seen:
        r, fw, *_ = _post(OWNER_A, _body("p-ptbr", text="oi gata, me passa teu zap?"), ZAP)
    sysmsg = _system(fw)
    assert "STAY ON PRIVACY.COM.BR (hard rule" in sysmsg and "onlyfans" not in sysmsg.lower(), sysmsg
    assert sysmsg.endswith("Brazilian Portuguese (pt-BR) only, casual native texting — but "
                           "protocol markers like 'STICKER:' stay in English, verbatim."), sysmsg[-200:]
    parts = [p["text"] for p in r.json()["parts"]]
    assert len(parts) == 1 and parts[0] in _voice.OFF_DEFLECTIONS_PT[_voice.VOICE_HER], parts
    assert seen == {"shape": ("pt", None), "typo": "pt"}, seen
    assert _reply(_rows(A, "p-ptbr")[0])["leak"] == ["channel", "contact"]


def case_privacy_en_override_gets_no_pt():
    with _privacy_a("en") as seen:
        r, fw, *_ = _post(OWNER_A, _body("p-ptbr-en", text="hey, whats ur zap?"), ZAP)
    sysmsg = _system(fw)
    assert "STAY ON PRIVACY.COM.BR (hard rule" in sysmsg and "OUTPUT LANGUAGE" not in sysmsg
    parts = [p["text"] for p in r.json()["parts"]]
    assert parts[0] in _voice.HER.off_deflections and "kkk" not in " ".join(parts), parts
    assert seen == {"shape": ("en", None), "typo": "en"}, seen


def case_of_turn_unchanged():
    r, fw, *_ = _post(OWNER_B, _body("p-of-en", text="hey", aid=B), "ok:haha stop it")
    sysmsg = _system(fw)
    assert "STAY ON ONLYFANS (hard rule" in sysmsg and "OUTPUT LANGUAGE" not in sysmsg
    assert r.json()["status"] == "sent", r.json()


_harness.run()
