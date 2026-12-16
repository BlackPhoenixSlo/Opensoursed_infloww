from __future__ import annotations

from dataclasses import dataclass

import platforms
from automations._markers import strip_narration
from automations._outbound_guard import apply_word_restriction, scan_offplatform
from automations._style_flags import load_strip_emojis
from automations._textutil import strip_emojis
from automations._wordfilter import banned_hit_summary, filter_banned, load_banned_words
from of_rich_text import of_plain


@dataclass(frozen=True)
class Verdict:
    text: str | None
    stage: str = ""
    detail: str = ""


def _refuse(stage: str, detail: str) -> Verdict:
    return Verdict(None, stage, detail)


# A plan's text is REFUSED, not rewritten: the owner approved the exact text and a silent rewrite would send words nobody saw.
def chain(raw: str, words: list[str], strip_emoji: bool, *, restrict: bool = True,
          rivals: bool = False) -> Verdict:
    text = (raw or "").strip()
    if not text:
        return _refuse("empty", "the text is empty")
    raw_seen = of_plain(text).strip()
    final = strip_emojis(text) if strip_emoji else text
    final = apply_word_restriction(final, restrict=restrict).strip()
    seen = of_plain(final).strip()
    if not final or not seen:
        return _refuse("empty", "nothing a fan would read is left (after the emoji strip or the markup)")
    forms = list(dict.fromkeys(f for f in (text, raw_seen, final, seen) if f))
    if any(strip_narration(f).strip() != f.strip() for f in forms):
        return _refuse("narration", "the text has a *stage direction* (or *emphasis*); write it without stars")
    leaks = list(dict.fromkeys(label for f in forms for label in scan_offplatform(f, rivals=rivals)))
    if leaks:
        return _refuse("offplatform", "off-platform content: " + ", ".join(leaks))
    kept, hits = filter_banned(forms, words, "block")
    if kept is None:
        return _refuse("banned_words", "the Agency's sensitive words: " + ", ".join(banned_hit_summary(hits)))
    return Verdict(final)


async def run(raw: str, account_id: str) -> Verdict:
    """`chain` with the Creator's Agency word list and emoji flag loaded."""
    words, _mode = await load_banned_words(account_id)
    p = platforms.for_account(account_id)
    return chain(raw, words, await load_strip_emojis(account_id),
                 restrict=p.of_word_list, rivals=p.offplatform_rivals)
