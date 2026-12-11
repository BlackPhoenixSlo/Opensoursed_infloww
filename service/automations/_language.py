from __future__ import annotations

import re

from sqlalchemy import select

from . import _outbound_guard
from db.engine import get_session
from db.models import AccountAiConfig

KNOWN_LANGS = ("en", "es", "sl", "pt", "fr", "de", "it")
LANG_DISPLAY = {
    "en": "English", "es": "Español", "sl": "Slovenščina",
    "pt": "Português", "fr": "Français", "de": "Deutsch", "it": "Italiano",
}
GUARD_LANGS = frozenset({"es"})
_DIRECTIVE_NAME = {"pt": ("Brazilian Portuguese", "pt-BR")}


def norm_lang(raw) -> str:
    s = (raw or "")
    s = s.strip().lower() if isinstance(s, str) else ""
    if not s:
        return ""
    code = s.split("-")[0].split("_")[0]
    return code if code in KNOWN_LANGS else ""


async def load_account_language(account_id: str) -> str:
    async with get_session() as s:
        raw = (await s.execute(
            select(AccountAiConfig.language).where(AccountAiConfig.account_id == str(account_id))
        )).scalar_one_or_none()
    return norm_lang(raw) or platform_lang(account_id)


def platform_lang(account_id: str) -> str:
    import platforms
    return platforms.for_account(str(account_id)).lang


def resolve_language(account_lang=None, fan_lang=None) -> str:
    return norm_lang(fan_lang) or norm_lang(account_lang) or "en"


def output_language_directive(lang: str) -> str:
    code = norm_lang(lang)
    if not code or code == "en":
        return ""
    name, code = _DIRECTIVE_NAME.get(code, (LANG_DISPLAY.get(code, code), code))
    return (
        f"\n\nOUTPUT LANGUAGE: {name} ({code}) only, casual native texting — but "
        f"protocol markers like 'STICKER:' stay in English, verbatim."
    )


def _es(lang: str) -> bool:
    return norm_lang(lang) in GUARD_LANGS


def apply_word_restriction(text, lang="en") -> str:
    return _outbound_guard.apply_word_restriction(text, spanish=_es(lang))


_WORD = re.compile(r"[^\W\d_]+")
_STOPWORDS = {
    "en": frozenset(
        "the you your and to my i is it for with this that are be have just what of on at all but can "
        "get if want we me in u ur im new babe baby wanna gonna tonight now vid pic pics dm dms".split()),
    "de": frozenset(
        "und ich du nicht für mein meine meinen meinem meiner dich dir ist bist bin mit auf heute schon "
        "noch willst kannst der ein eine einen einem wir uns sind habe hab hast mich mir wie auch aber oder "
        "nur jetzt sehr wenn dass ganz gerade gleich doch kein keine nichts etwas dein deine deinen deinem "
        "euch nach vom zum zur beim über mehr viel gerne endlich nochmal".split()),
    "es": frozenset(
        "que por para mi tu te lo una pero muy más estoy eres quiero tengo hoy qué cómo aquí ahora del "
        "mis tus está esta este eso también todo".split()),
}


def detect_text_lang(text) -> str:
    words = _WORD.findall((text or "").lower())
    hits = {k: sum(w in v for w in words) for k, v in _STOPWORDS.items()}
    de, es = hits["de"], hits["es"]
    best, n, other = ("de", de, es) if de >= es else ("es", es, de)
    return best if n >= 3 and 4 * n >= len(words) and n > hits["en"] and n > other else "en"
