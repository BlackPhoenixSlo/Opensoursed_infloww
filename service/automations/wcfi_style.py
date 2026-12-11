from __future__ import annotations

import html
import re
from collections.abc import Sequence

from of_rich_text import is_of_html

from ._textutil import EMOJI_CLASS

BIG_BLUE = "m-editor-fs__l m-editor-fc__blue-1"
_SCORE = re.compile(r"\b\d{1,2}(?:\.\d)?/10\b")
_PCT_OFF = re.compile(r"\b\d{1,3}% off\b", re.I)
_EMOJI = re.compile(rf"{EMOJI_CLASS}(?:[︀-️\U0001F3FB-\U0001F3FF]|‍{EMOJI_CLASS})*")
_SPACES = re.compile(r"[ \t]{2,}")
_TRAIL = re.compile(r"[ \t]+(?=\n|$|<br />|</)")


def _esc(s: str) -> str:
    return html.escape(s, quote=False)


def big(s: str) -> str:
    return f'<span class="{BIG_BLUE}"><strong>{_esc(s)}</strong></span>'


def rating_html(text: str) -> str:
    hits = list(_SCORE.finditer(text))
    if not hits or is_of_html(text):
        return text
    m = hits[-1]
    body = _esc(text[:m.start()]) + big(m.group()) + _esc(text[m.end():])
    return "<p>" + body.strip().replace("\n", "<br />") + "</p>"


def caption(headline: str, body: str, pct: int, rich: bool) -> str:
    if "{pct}" in body:
        return body.replace("{pct}", str(pct)).strip()
    head, body = headline.replace("{pct}", str(pct)).strip(), body.strip()
    if not rich:
        return f"{head}\n{body}" if body else head
    return f"<p>{big(head)}<br />{_esc(body)}</p>" if body else f"<p>{big(head)}</p>"


def bold_pct(line: str) -> str:
    m = _PCT_OFF.search(line)
    if m is None or is_of_html(line):
        return line
    return f"<p>{_esc(line[:m.start()])}<strong>{_esc(m.group())}</strong>{_esc(line[m.end():])}</p>"


def drop_repeat_emoji(parts: Sequence[str], prev: str = "") -> list[str]:
    seen = {m.group() for m in _EMOJI.finditer(prev or "")}
    out = []
    for part in parts:
        def keep_first(m: re.Match) -> str:
            if m.group() in seen:
                return ""
            seen.add(m.group())
            return m.group()
        kept = _TRAIL.sub("", _SPACES.sub(" ", _EMOJI.sub(keep_first, part))).strip()
        out.append(kept if kept and kept != "<p></p>" else part)
    return out


def dress(parts: Sequence[str], prev: str, rich: bool) -> list[str]:
    parts = drop_repeat_emoji(parts, prev)
    return [bold_pct(p) for p in parts] if rich else parts
