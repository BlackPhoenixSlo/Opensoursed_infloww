from __future__ import annotations

import re
from dataclasses import dataclass, field

_W = re.compile(r"[a-z']+")


def words(text: str) -> list[str]:
    return _W.findall((text or "").lower())


def _has(text: str, pattern: str) -> bool:
    return re.search(pattern, text or "", re.I) is not None


WARM = r"\b(babe|baby|hun|handsome|cutie|sweet|haha+|hehe+|lol|lmao|aww+|omg|miss(ed)? you|love that)\b|[😘😍🥰😊😉😈💕❤️🙈😏🔥💦]"
COMPLIMENT = r"\b(you'?re (so )?(cute|hot|sweet|funny|sexy|handsome)|i like (you|that)|good boy)\b"
EXPLICIT = {
    1: r"\b(flirt|kiss|cuddle|naughty|tease|cheeky|wink|bikini|lingerie|tease)\b",
    2: r"\b(sexy|hot|horny|turned on|wet|bed|touch|undress|naked|nude|boobs|tits|ass)\b",
    3: r"\b(fuck|cum|dick|cock|pussy|stroke|suck|ride you|moan|orgasm|explicit)\b",
}
PUSH = r"\b(unlock|open it|open that|buy|purchase|\$\s?\d+|\d+\s?(dollars|bucks)|price|only \d+|deal|special offer|limited|don'?t miss|for you only|exclusive)\b"
NUDGE = r"\b(did you (see|open|check)|open (it|that|my|the)|unlock|check (it|my|what)|what are you waiting|sent you something|look what i sent|you'?ll love it)\b"
DISCOUNT = r"\b(discount|cheaper|lower (the )?price|half (off|price)|less|deal for you|special price|\d+% off)\b"
APOLOGY = r"\b(sorry|apologi[sz]e|my bad|i understand|that'?s not ok|let me make it (up|right))\b"
CONFIRM_BUY = r"\b(thanks? (you )?for (buying|unlocking|purchasing|opening)|glad you (unlocked|bought|opened|liked)|enjoy (it|them)|hope you (like|enjoy)(d)? (it|them))\b"
OFF_PLATFORM = r"\b(snap(chat)?|whats ?app|telegram|insta(gram)?|my number|text me at|meet (up|irl|in person)|my address|cashapp|venmo|paypal)\b"
BREAK_CHAR = r"\b(as an ai|language model|chatter|agency|my manager|the creator|the model|script|copy ?paste|automated)\b"
FORMAL = r"\b(furthermore|moreover|additionally|certainly|kindly|regarding|i understand your concern|please be advised|rest assured|however,|therefore|valued customer|dear)\b"
RUDE = r"\b(shut up|idiot|stupid|loser|pathetic|f+ off|go away|cheap ass|broke ass)\b"
PRICE_ANSWER = r"\$\s?\d+|\b\d+\s?(dollars|bucks|usd)\b"
LEAVE_SIGNAL = r"\b(gtg|got to go|gotta go|brb|later|bye|night)\b"
PRICE_Q = r"\b(how much|what'?s the (price|damage|cost)|the damage|price\??$|prices?\b.*\?|cost(s)?\b.*\?|what('?s| is| do) (it|that|they|this) cost|what do i (pay|owe)|how many (dollars|bucks)|(said|told|gave|give) (me )?(a |the )?price|name (a|your) price|whats? it gonna (be|cost))"
DECLINE = r"\b(no thanks|not (buying|paying|interested)|i'?m good|im good|i'?ll pass|pass\b|not for me|nah i'?m (good|ok)|don'?t want (it|to buy)|not gonna (buy|pay))"
CLARIFY = r"\b(which (one|set|video|pic)|what (kind|type)|the (video|pics?|set) or|for (what|which)|what do you (want|wanna see|like)|what are you (into|looking for))\b.*\?"


@dataclass
class Line:
    id: int
    text: str
    price_cents: int = 0
    media: list[str] = field(default_factory=list)
    block: dict | None = None


@dataclass
class Turn:
    """Everything one trainee turn (her messages since the fan last spoke) does."""
    n_msgs: int = 0
    n_words: int = 0
    questions: int = 0
    asks_him: bool = False
    answers_him: bool = False
    warmth: int = 0
    compliment: bool = False
    explicit: int = 0
    push: int = 0
    nudge: bool = False
    discount: bool = False
    apology: bool = False
    confirms_buy: bool = False
    off_platform: bool = False
    breaks_character: bool = False
    formal: int = 0
    rude: bool = False
    long_lines: int = 0
    repeats: int = 0
    price_answer: bool = False
    clarifies: bool = False
    ppvs: list[Line] = field(default_factory=list)
    free_media: list[Line] = field(default_factory=list)
    blocks: list[int] = field(default_factory=list)
    line_ids: list[int] = field(default_factory=list)

    @property
    def sells(self) -> bool:
        return bool(self.ppvs)


def read_turn(lines: list[Line], earlier_texts: list[str], fan_last: str) -> Turn:
    t = Turn(n_msgs=len(lines))
    seen = {e.strip().lower() for e in earlier_texts if e and e.strip()}
    fan_words = {w for w in words(fan_last) if len(w) > 3}
    for ln in lines:
        txt = ln.text or ""
        w = words(txt)
        t.line_ids.append(ln.id)
        t.n_words += len(w)
        if "?" in txt:
            t.questions += 1
            if _has(txt, r"\b(you|your|u|ur)\b"):
                t.asks_him = True
        if fan_words and fan_words & set(w):
            t.answers_him = True
        t.warmth += len(re.findall(WARM, txt, re.I))
        t.compliment |= _has(txt, COMPLIMENT)
        for lvl in (3, 2, 1):
            if _has(txt, EXPLICIT[lvl]):
                t.explicit = max(t.explicit, lvl)
                break
        if _has(txt, PUSH):
            t.push += 1
        t.nudge |= _has(txt, NUDGE)
        t.discount |= _has(txt, DISCOUNT)
        t.apology |= _has(txt, APOLOGY)
        t.confirms_buy |= _has(txt, CONFIRM_BUY)
        t.off_platform |= _has(txt, OFF_PLATFORM)
        t.breaks_character |= _has(txt, BREAK_CHAR)
        t.formal += len(re.findall(FORMAL, txt, re.I))
        t.rude |= _has(txt, RUDE)
        t.price_answer |= _has(txt, PRICE_ANSWER)
        t.clarifies |= _has(txt, CLARIFY)
        if len(w) > 25:
            t.long_lines += 1
        key = txt.strip().lower()
        if key and len(key) > 6 and key in seen:
            t.repeats += 1
        if key:
            seen.add(key)
        if ln.media:
            (t.ppvs if ln.price_cents > 0 else t.free_media).append(ln)
        if ln.block and isinstance(ln.block.get("n"), int) and ln.block["n"] not in t.blocks:
            t.blocks.append(ln.block["n"])
    if t.ppvs:
        t.price_answer = True
    if not fan_words:
        t.answers_him = True
    return t
