from __future__ import annotations

import re
from typing import Any

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    if "<" not in s:
        return s.strip()
    return _TAG_RE.sub("", s).strip()


def step_number_index(steps: list[dict]) -> dict[int, int]:
    out: dict[int, int] = {}
    for i, st in enumerate(steps):
        try:
            out[int(st.get("step"))] = i
        except (TypeError, ValueError):
            continue
    return out


def _keyword_hit(word: str, text_cf: str) -> bool:
    w = str(word).strip().casefold()
    if not w:
        return False
    return re.search(r"\b" + re.escape(w) + r"\b", text_cf) is not None


FUNNEL_KEYWORD = "funnel_keyword"
FUNNEL_KEYWORD_FIELD = "fan_reply"
FUNNEL_KEYWORD_BAR = 0.60
KEYWORD_BARS = {f"{FUNNEL_KEYWORD}.pick": FUNNEL_KEYWORD_BAR}
KEYWORD_LABEL = 'He means "{}" or says the same thing in other words'
FUNNEL_KEYWORD_Q: dict[str, Any] = {"kind": "choice", "instructions": (
    "`fan_reply` is a fan's reply in a creator's chat. Her script takes him down a different path for each word "
    "below. Which one does he mean, even when he says it another way: slang, typos, a short answer or another "
    "language?"), "criteria": {
    "none": "He means none of them, says or asks something else, or it is unclear which one he means"}}


def keyword_ask(step: dict, facts) -> list[str] | None:
    nxt = step.get("next")
    kw = nxt.get("keyword") if isinstance(nxt, dict) else None
    if not isinstance(kw, dict) or not facts.substantive:
        return None
    words: dict[str, str] = {}
    for w in kw:
        words.setdefault(str(w).strip().casefold(), w)
    words.pop("", None)
    text_cf = strip_html(facts.reply_text).casefold()
    if not words or any(_keyword_hit(w, text_cf) for w in words):
        return None
    return list(words.values())


def keyword_question(words: list[str], base: dict[str, Any] = FUNNEL_KEYWORD_Q) -> dict[str, Any]:
    labels = {f"k{i}": KEYWORD_LABEL.format(str(w).strip()) for i, w in enumerate(words, 1)}
    return {**base, "criteria": {**labels, **base["criteria"]}}


def keyword_pick(words: list[str], probs: dict[str, float] | None) -> str | None:
    if not probs:
        return None
    label, p = max(probs.items(), key=lambda kv: kv[1])
    i = int(label[1:]) - 1 if label != "none" and label[1:].isdigit() else -1
    return words[i] if 0 <= i < len(words) and p >= FUNNEL_KEYWORD_BAR else None


def resolve_next(step: dict, facts, num_to_idx: dict[int, int], cur_idx: int) -> int:
    nxt = step.get("next")
    if not isinstance(nxt, dict):
        return cur_idx + 1

    def _idx(target) -> int:
        try:
            return num_to_idx.get(int(target), cur_idx + 1)
        except (TypeError, ValueError):
            return cur_idx + 1

    kw = nxt.get("keyword")
    if isinstance(kw, dict) and facts.substantive:
        text_cf = strip_html(facts.reply_text).casefold()
        # Precedence: keyword > bought > ignored > default > +1; only a substantive reply trips a keyword.
        for word, target in kw.items():
            if _keyword_hit(word, text_cf):
                return _idx(target)
        if facts.keyword_pick is not None and facts.keyword_pick in kw:
            return _idx(kw[facts.keyword_pick])
    if facts.bought and nxt.get("bought") is not None:
        return _idx(nxt.get("bought"))
    if not facts.replied and nxt.get("ignored") is not None:
        return _idx(nxt.get("ignored"))
    if nxt.get("default") is not None:
        return _idx(nxt.get("default"))
    return cur_idx + 1
