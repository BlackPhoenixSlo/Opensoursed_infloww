from __future__ import annotations

import re

import of_learned_words

from . import _voice
from ._textutil import EMOJI_CLASS, strip_inverted_punct


_RESTRICTED_WORDS = {
    "abduction", "abduct", "abducting", "abducted", "animal", "asphyxia", "asphyxication",
    "asphyxiation", "asphyxiated", "asphyxiate", "asphyxiating", "ballbusting", "bait",
    "bareback", "blackmail", "beastiality", "bleeding", "blood", "bloodplay", "blooded",
    "blacked", "bukkake", "bestiality", "caned", "caning", "canned", "canning", "cbt",
    "cashapp", "cannibal", "cervix", "cervics", "cerviks", "cervicks", "comatose", "coma",
    "child", "chocked", "choke", "choking", "chokes", "chocking", "choked", "choloroforming",
    "chloroform", "chloroformed", "chloroforming", "cycle", "cp", "consent", "drink",
    "drinking", "drunken", "drunk", "diapers", "doze", "dog", "eleven", "entrance", "escort",
    "escorted", "escorting", "enema", "fansonly", "fansly", "fuckfan", "fanfuck", "fetal",
    "fuckafan", "fanfucked", "fecal", "facentro", "fancentro", "foetal", "fisted", "fist",
    "fisting", "farm", "flogging", "forcing", "force", "forced", "forceful", "forced bi",
    "fifteen", "gaping", "golden", "gangbang", "gangbanging", "gangbanged", "gangbangs",
    "hardsports", "hypno", "hypnotize", "hypnotization", "hypnotizing", "hypnotized", "hooker",
    "inbreed", "inbreeded", "inbreeding", "incapacitation", "incapacitate", "inzest", "incest",
    "intox", "jail", "jailed", "jailbait", "kidnap", "kidnapped", "kidnapping", "kidnapper",
    "knocked", "knock", "knocking", "lactation", "lactating", "lactate", "lolicon", "lolita",
    "lalita", "menstruate", "menstruating", "menstruation", "menstrual", "many vids",
    "medical play", "molested", "molesting", "molest", "meet", "mutilated", "mutilate",
    "mutilating", "mutilation", "necrophilia", "nigger", "pedo", "pedophile", "pedophilia",
    "prostituted", "paralyze", "paralyzed", "paralyzation", "pee", "peeplay", "pissed",
    "poo", "pissing", "piss", "poop", "pooped", "pooping", "pegging", "paddling", "paypal",
    "passed out", "prostitution", "prostitute", "prostituting", "pse", "preteen", "pre-teen",
    "pre-scat", "rapped", "rapping", "rape", "raped", "raping", "rapist", "restricted",
    "snuff", "showers", "skat", "strangle", "strangling", "strangled", "suffocate",
    "suffocation", "suffocated", "teen", "toilet", "torture", "slave", "scat", "strangulation",
    "slavery", "torturing", "tortured", "trance", "twelve", "unconsciousness", "unconscious",
    "unwilling", "underage", "vomit", "vomited", "vomiting", "vomino", "venmo", "whipped",
    "whipping", "watersports", "young", "zoophilia",
}
# OF flags a fixed word set; doubling the first vowel keeps the text readable but slips the filter.
_VOWELS = "aeiouAEIOU"


def _double_first_vowel(m: "re.Match") -> str:
    return _double_vowel(m.group(0))


def _double_vowel(word: str) -> str:
    for i, ch in enumerate(word):
        if ch in _VOWELS:
            dup = ch.lower() if i == 0 and ch.isupper() else ch
            return word[: i + 1] + dup + word[i + 1:]
    return word[0] + word[0].lower() + word[1:] if word else word


def _word_re(words) -> "re.Pattern | None":
    if not words:
        return None
    return re.compile(
        r"\b(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b", re.IGNORECASE)


_RESTRICTED_RE = _word_re(_RESTRICTED_WORDS)
_learned_re: tuple[object, "re.Pattern | None"] = (None, None)


def _learned() -> "re.Pattern | None":
    global _learned_re
    version, words = of_learned_words.snapshot()
    if _learned_re[0] != (version, bool(words)):
        _learned_re = ((version, bool(words)), _word_re(words))
    return _learned_re[1]


def apply_learned_restriction(text: str) -> str:
    rx = _learned() if text else None
    return rx.sub(_double_first_vowel, text) if rx else text


_STATIC_REWRITES = frozenset(_double_vowel(w) for w in _RESTRICTED_WORDS)


# A learned word that is our own rewrite means doubling did not slip OF's filter; learning it would loop.
def is_restriction_rewrite(word: str) -> bool:
    w = word.casefold()
    return w in _STATIC_REWRITES or any(
        _double_vowel(k) == w for k in of_learned_words.snapshot()[1])


def apply_word_restriction(text: str, *, restrict: bool = True) -> str:
    if not text:
        return text
    text = strip_inverted_punct(text)
    return apply_learned_restriction(_RESTRICTED_RE.sub(_double_first_vowel, text)) if restrict else text



_OFF_PHONE_RE = re.compile(r"(?:\+?\d[\s().\-]?){7,}\d")
_OFF_EMAIL_RE = re.compile(r"\b[\w.+\-]+@[\w\-]+\.[a-z]{2,}\b", re.IGNORECASE)
_OFF_CHANNEL_RE = re.compile(
    r"\b(snap\s?chat|telegram|whats\s?app|kik|wickr|signal|discord|"
    r"insta(\s?gram)?|tiktok|cash\s?app|venmo|pay\s?pal|zelle|gmail|e-?mail|"
    r"zap\s?zap|wpp|picpay|nubank|mercado\s?pago|chave\s+pix|"
    r"(?:meu|seu|teu|por|fa[zç]o?|fazer|manda|mande)\s+(?:um\s+)?pix|"
    r"(?:paga|pagar|pago|passo|passa|manda|mande|faz|fazer)\s+(?:o|no|via|pelo)\s+pix|pelo\s+(?:zap|pix)|pra\s+zap|"
    r"(?:chama|chamo|chamar|fala|falo|falar|conversa|conversar|vamos|vamo|bora|vem|vai)\s+(?:no|pro|pra)\s+zap|"
    r"(?:no|pelo|meu|seu|teu)\s+whats)\b",
    re.IGNORECASE,
)
_OFF_CONTACT_RE = re.compile(
    r"\b("
    r"(my|ur|your|the)\s+(number|digits|cell|phone)|"
    r"(text|call|message|msg|dm|hit|add|reach|find|ping)\s+me\s+(on|at|up\s+on|via|through)|"
    r"(give|send|drop|share|swap|exchange)\s+(me\s+)?(?:(?:ur|your|my)\s+)?(number|digits|contact|snap|insta|socials?)|"
    r"what'?s?\s+(ur|your)\s+(number|snap|insta|@)|"
    r"add\s+me\s+on|"
    r"(?:me\s+)?(?:chama|add|adiciona|liga|manda\s+msg|segue)\s+(?:no|na|pelo|pela)\s+(?:zap|whats|wpp|insta|telegram|tele|face|celular|cel|n[uú]mero)|"
    r"(?:meu|seu|teu)\s+(?:n[uú]mero|celular|cel|telefone|contato|zap|insta|arroba)|"
    r"(?:me\s+)?(?:passa|manda|d[aá]|mande|passe)\s+(?:o\s+)?(?:seu|teu|meu)\s+(?:n[uú]mero|zap|whats|contato|insta|cel|celular|telefone)|"
    r"qual\s+(?:[eé]\s+)?(?:o\s+)?(?:seu|teu)\s+(?:n[uú]mero|zap|insta|whats|celular|cel)"
    r")\b",
    re.IGNORECASE,
)
_OFF_MEETUP_RE = re.compile(
    r"\b("
    r"meet\s?up|meet\s+(me|you|u|irl|in\s+person)|let'?s\s+meet|gonna\s+meet|"
    r"in\s+person|irl|see\s+(you|u)\s+(there|then|soon|tonight|tomorrow)|"
    r"come\s+(see|over|visit)\s+me|come\s+(to|to\s+my)|"
    r"grab\s+(a\s+)?(drink|coffee|dinner|bite)\s+(with|together|sometime)|"
    r"link\s+up\s+(irl|in\s+person)|hook\s?up\s+in\s+person|"
    r"te\s+encontr(?:ar|o|a)|me\s+encontr(?:ar|a)|nos\s+encontr(?:ar|amos)|encontr(?:ar|o)\s+(?:com\s+)?voc[eê]|"
    r"encontr(?:ar|o)\s+pessoalmente|a\s+gente\s+se\s+(?:v[eê]|encontra)|"
    r"(?:te\s+ver|me\s+ver|nos\s+ver|ver\s+voc[eê])\s+pessoalmente|ao\s+vivo\s+e\s+a\s+cores|"
    r"vem\s+(?:me\s+ver|aqui\s+em\s+casa|pra\s+(?:c[aá]|minha\s+casa))|"
    r"(?:sair|tomar\s+(?:um|uma)\s+(?:caf[eé]|cerveja|cerva|drink|chopp?|vinho|a[cç]a[ií]))\s+(?:comigo|juntos?)|"
    r"marcar\s+(?:um|uns)\s+(?:encontro|date|rol[eê])"
    r")\b",
    re.IGNORECASE,
)
_OFF_RENDEZVOUS_RE = re.compile(
    r"\bi'?(ll|m\s+gonna)\s+be\s+(at|in|near|by|around|outside)\b.{0,40}\b("
    r"mon(day)?|tue(s|sday)?|wed(nesday)?|thu(r|rs|rsday)?|fri(day)?|sat(urday)?|sun(day)?|"
    r"tomorrow|tonight|this\s+(week|weekend)|next\s+week|noon|"
    r"\d{1,2}\s?(am|pm)|morning|afternoon|evening"
    r")\b"
    r"|\bvou\s+(?:estar|t[aá])\s+(?:em|no|na|perto|por|pelo|pela)\b.{0,40}\b("
    r"segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo|amanh[aã]|hoje\s+[aà]\s+noite|"
    r"essa\s+semana|fim\s+de\s+semana|\d{1,2}\s?h"
    r")\b",
    re.IGNORECASE,
)

_OFF_PATTERNS = (
    ("phone", _OFF_PHONE_RE),
    ("email", _OFF_EMAIL_RE),
    ("channel", _OFF_CHANNEL_RE),
    ("contact", _OFF_CONTACT_RE),
    ("meetup", _OFF_MEETUP_RE),
    ("rendezvous", _OFF_RENDEZVOUS_RE),
)

_RIVAL_GAP = rf"[\s\ufe00-\ufe0f\u200d]|{EMOJI_CLASS}"
_OFF_RIVAL_RE = re.compile(
    rf"\b(?:only(?:{_RIVAL_GAP}|[_-])*fans|of\.com|(?-i:OF)|"
    r"fansly|fanvue|fancentro|fansonly|loyalfans|many\s?vids|justfor\.?fans)\b",
    re.IGNORECASE,
)

_OFF_DEFLECTIONS = _voice.HER.off_deflections


_PT_REFUSAL_RE = re.compile(
    r"\bn(?:[aã]o|em)\s+(?:(?:te|lhe|vou|posso|consigo|uso|passo|dou|mando|tenho|falo|passar|dar|mandar|usar|ter|"
    r"o|a|um|uma|meu|minha|no|na|pelo|pela)\s+){0,3}$",
    re.IGNORECASE,
)
_REFUSABLE = frozenset({"channel", "contact", "rival"})


_RIVAL_PROFILE_SUFFIX_RE = re.compile(rf"(?:{_RIVAL_GAP})*(?:\.com\b|/|@[\w.-]+)", re.IGNORECASE)


def _trips(label: str, rx: re.Pattern, text: str) -> bool:
    if label not in _REFUSABLE:
        return bool(rx.search(text))
    for match in rx.finditer(text):
        before = text[:match.start()]
        if not _PT_REFUSAL_RE.search(before):
            return True
        if label == "rival" and ("." in match[0] or _RIVAL_PROFILE_SUFFIX_RE.match(text, match.end())):
            return True
    return False


def scan_offplatform(text: str, *, rivals: bool = False) -> list[str]:
    if not text:
        return []
    patterns = (*_OFF_PATTERNS, ("rival", _OFF_RIVAL_RE)) if rivals else _OFF_PATTERNS
    return [label for label, rx in patterns if _trips(label, rx, text)]


# Scan before apply_word_restriction, which mangles "meet" and would hide it from these patterns; swap the whole message, never edit it out.
def guard_offplatform(text: str, rng,
                      v: "_voice.VoiceBlocks" = _voice.HER, *,
                      rivals: bool = False) -> tuple[str, list[str]]:
    reasons = scan_offplatform(text, rivals=rivals)
    if not reasons:
        return text, reasons
    return rng.choice(v.off_deflections), reasons
