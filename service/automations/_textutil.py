from __future__ import annotations

import re


def nonempty(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        s = v.strip()
        return bool(s) and s not in ("[]", "{}")
    return bool(v)


EMOJI_CLASS = (
    "[\U0001F000-\U0001FAFF\u231a\u231b\u2328\u23cf\u23e9-\u23f3\u23f8-\u23fa\U00002600-\U000027BF\U00002190-\U000021FF"
    "\U00002B00-\U00002BFF\U0001F1E6-\U0001F1FF]"
)
# The model ignores a no-emoji prompt, so emojis go in code; em-dash and apostrophe survive.
_EMOJI_STRIP_RE = re.compile(rf"(?:{EMOJI_CLASS}|[\ufe00-\ufe0f\u200d])+")
_EMOJI_WS_RE = re.compile(r"[ \t]{2,}")


# Marks where a stripped mid-text emoji run stood so the bubble split still cuts there; split_for_bubbles consumes it.
EMOJI_BREAK = "\u2063"
_BREAK_RUN_RE = re.compile(rf"(?:{EMOJI_CLASS}|[\ufe00-\ufe0f\u200d])(?:[ \t]*(?:{EMOJI_CLASS}|[\ufe00-\ufe0f\u200d]))*")
_BREAK_TAIL_RE = re.compile(r"[!?.…]*")
_BREAK_GAP_RE = re.compile(r"[ \t]*[,;]?[ \t]*")
_ALNUM_RE = re.compile(r"[^\W_]")


def emoji_segments(s: str) -> list[str]:
    out: list[str] = []
    for piece in (s or "").split(EMOJI_BREAK):
        start = 0
        for m in _BREAK_RUN_RE.finditer(piece):
            end = _BREAK_TAIL_RE.match(piece, m.end()).end()
            gap = _BREAK_GAP_RE.match(piece, end).end()
            line_start = max(start, piece.rfind("\n", 0, m.start()) + 1)
            line_end = piece.find("\n", gap)
            line_end = len(piece) if line_end < 0 else line_end
            spaced = piece[m.start() - 1:m.start()].isspace() or gap > end
            if spaced and _ALNUM_RE.search(piece, line_start, m.start()) and _ALNUM_RE.search(piece, gap, line_end):
                out.append(piece[start:end].strip())
                start = gap
        if tail := piece[start:].strip():
            out.append(tail)
    return out


def unbreak(s: str) -> str:
    return (s or "").replace(EMOJI_BREAK, " ")


def strip_emojis(s: str, *, breaks: bool = False) -> str:
    if breaks:
        return EMOJI_BREAK.join(p for seg in emoji_segments(s) if (p := strip_emojis(seg)))
    return _EMOJI_WS_RE.sub(" ", _EMOJI_STRIP_RE.sub("", s or "")).strip()


def has_emoji(s: str) -> bool:
    return bool(_EMOJI_STRIP_RE.search(s or ""))


# Inverted Spanish punctuation ("¿", "¡") — correct ORTHOGRAPHY, wrong REGISTER.
# Casual native texters drop the openers and just close with ?/! ("y cuando vas
# a grabar...?"), so a model "¿Y cuándo...?" reads edited/proper — a bot tell in
# a DM. The model always emits them (trained on edited prose) and ignores a
# prompt not to, so — like emojis — remove IN CODE. Unconditional, no toggle:
# deleting the opener can never change meaning (the closing ?/! carries it), and
# the chars never occur in en/sl output, so outside the es lane the fast path
# below makes this a byte-for-byte no-op. Rides inside apply_word_restriction
# (both variants) — the one last-mile pass every sender already runs — so no
# per-sender wiring and future senders inherit it.

# Dropping the opener never changes meaning (the closing ?/! carries it); the model always emits them and ignores a prompt not to.
def strip_inverted_punct(s: str) -> str:
    if not s or ("¿" not in s and "¡" not in s):
        return s or ""
    return _EMOJI_WS_RE.sub(" ", s.replace("¿", "").replace("¡", "")).strip()


# Pure reactions must not burn a slot toward the runaway cap or inflate message_count_at_gen.
def is_substantive_msg(text: str | None) -> bool:
    return bool(text) and any(ch.isalnum() for ch in _EMOJI_STRIP_RE.sub("", text))


_WORD_RE = re.compile(r"[^\W\d_]+")
_TYPO_EDGE_PUNCT = ".,!?;:\"'()*"
