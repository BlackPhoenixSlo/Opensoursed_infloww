from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping

from automations import _voice
from db.models import Fan


# Retired as a nickname slot (the tier rotted: 225 of 766 labelled fans were wrong); kept as a denylist so a legacy 'Spender/…' never becomes a name.
SPEND_TIERS = (("Whale", 50000), ("Spender", 5000), ("Buyer", 1), ("Free", 0))

SPEND_TIER_WORDS = frozenset(label.lower() for label, _ in SPEND_TIERS)


# Segment-exact, so Freeman or Freelancer survive; gen_info and apply_profiles feed the stored label back, so a tier written once would re-assert forever.
def strip_spend_tier(label: str | None) -> str:
    if not label:
        return ""
    segs = (p.strip() for p in str(label).split("/"))
    return "/".join(p for p in segs if p and p.lower() not in SPEND_TIER_WORDS)


# Places that are also first names (Chad, Jordan, Georgia...) are deliberately absent; the per-fan home_country check catches those.
_PLACE_WORDS = frozenset("""
afghanistan albania algeria america american andorra angola arab arabia
argentina argentine argentinian armenia aruba asia asian australia australian
austria azerbaijan bahamas bahrain bangladesh barbados belarus belgian belgium
belize benin bermuda bhutan bolivia bosnia bosnian botswana brasil brazil
brazilian britain british brunei bulgaria bulgarian cambodia cameroon canada
canadian chile chilean china chinese colombia colombian comoros congo croatia
croatian cuba cuban curacao cyprus czech czechia danish denmark djibouti
dominica dominican dutch ecuador egypt egyptian emirates england english
eritrea estonia eswatini ethiopia europe european faso fiji filipino finland
finnish france french gabon gambia germany german ghana gibraltar greece greek
greenland grenada guadeloupe guatemala guinea guyana haiti haitian hispanic
holland honduras hungarian hungary iceland indonesia indonesian iran iraq
ireland irish israeli italia italian italy jamaica jamaican japan japanese
kazakhstan korea korean kosovo kuwait kyrgyzstan lanka laos latino latvia
lebanon leone lesotho liberia libya liechtenstein lithuania luxembourg
macedonia madagascar malawi malaysia maldives mali malta mauritania mauritius
mexican mexico méxico moldova monaco mongolia montenegro morocco moroccan
mozambique myanmar namibia nepal netherlands nicaragua niger nigeria nigerian
norway norwegian oman pakistan pakistani palestine panama paraguay peru
peruvian philippines poland polish portugal portuguese qatar rico romania
romanian russia russian rwanda samoa scotia scotland scottish senegal serbia
serbian seychelles singapore slovak slovakia slovenia slovenian somalia spain
spaniard spanish sudan suriname swedish sweden swiss switzerland syria taiwan
tajikistan tanzania thai thailand togo tonga trinidad tunisia turkey turkish
türkiye turkmenistan uganda ukraine ukrainian uruguay uzbekistan vanuatu
vatican venezuela venezuelan vietnam vietnamese wales welsh yemen zambia
zealand zimbabwe réunion reunion españa
alabama alaska arizona arkansas california colorado connecticut delaware
florida hawaii idaho illinois iowa kansas kentucky louisiana maine maryland
massachusetts michigan minnesota mississippi missouri nebraska nevada ohio
oklahoma oregon pennsylvania tennessee texas utah vermont washington wisconsin
wyoming manitoba nunavut ontario quebec saskatchewan yukon newfoundland
unknown null blank none
usa us uk gb uae nz
""".split()) | frozenset({
    "new zealand", "north macedonia", "south africa", "south korea",
    "north korea", "puerto rico", "saudi arabia", "sri lanka", "costa rica",
    "el salvador", "cape verde", "sierra leone", "ivory coast", "hong kong",
    "united states", "united kingdom", "great britain", "new hampshire",
    "new jersey", "new mexico", "new york", "rhode island", "west virginia",
    "nova scotia", "british columbia", "burkina faso", "puerto rican",
}) | SPEND_TIER_WORDS


def is_place_word(s: str | None) -> bool:
    t = " ".join(str(s or "").lower().split()).strip(".,")
    return bool(t) and t in _PLACE_WORDS


_NOT_NAMES = frozenset("""
baby babe bae daddy papi papa honey hun okay ok yes no yo hey hi hello user guest anon anonymous
king queen boss bro bruh dude buddy stranger fan subscriber master sir handsome love stud
""".split()) | {"my king"}


def is_greetable_name(s: str | None, *, here: Iterable[str] = ()) -> bool:
    t = " ".join(str(s or "").lower().split())
    if not t or not any(ch.isalpha() for ch in t):
        return False
    if any(ch.isdigit() or ch == "_" for ch in t):
        return False
    if is_place_word(t) or t in _NOT_NAMES:
        return False
    return t not in {" ".join(str(p or "").lower().split()) for p in here if p}


# First non-empty slot: a leading '/' is sloppy input, not an unknown name.
def name_token(s: str | None, *, last: bool = False) -> str:
    if not s:
        return ""
    seg = next((p.strip() for p in html.unescape(str(s)).split("/") if p.strip()), "")
    if "," in seg:
        return ""
    words = re.split(r"[\s();&]+", seg) if seg else []
    words = [w for w in words if w]
    if not words:
        return ""
    w = clean_name(re.sub(r"\d+$", "", words[-1] if last else words[0]))
    if not w[:1].isupper():
        return ""
    # A shouted token is a country code from the location slot, never a first name.
    if w.isupper() and len(w) <= 4:
        return ""
    if is_place_word(w) or is_place_word(seg):
        return ""
    return w


_TITLE_WORDS = frozenset("mr mrs ms miss mister dr sir the big lil little vip el la".split())
_INNER_OK = "-'’"


def clean_name(s: str | None) -> str:
    t = html.unescape(str(s or ""))
    start = next((i for i, ch in enumerate(t) if ch.isalnum()), None)
    if start is None:
        return ""
    words = [w for w in re.split(r"[\s();&]+", t[start:]) if w]
    if not words or re.sub(r"\W+$", "", " ".join(words).casefold()) in _NOT_NAMES:
        return ""
    w = words[0]
    while w and not (w[-1].isalnum() or w[-1] == "_"):
        w = w[:-1]
    if not 2 <= len(w) <= 20:
        return ""
    if any(not (ch.isalpha() or ch in _INNER_OK) for ch in w):
        return ""
    if w.lower() in _TITLE_WORDS:
        return ""
    return w


def _custom_name(custom: str, display: str) -> tuple[str, str]:
    structured = "/" in custom or "," in custom
    name = name_token(custom) if structured else clean_name(re.sub(r"\d+(?=\s|$)", "", custom))
    if name and name.casefold() == clean_name(display).casefold():
        return name, "push"
    return name, "structured" if structured else "typed"


def resolve_fan_name(f, *, durable: bool = False) -> str:
    """The name the bot and `{name}` greet this fan by; '' when nothing usable (callers fall back
    to `fan_address`). `f` is a Fan row or a dict of the same fields.

    Order: `nickname_for_bot` exactly as typed → hand-typed `custom_nickname` → real_name →
    structured `custom_nickname` → generated_nickname → of_display_name → fan_chosen_nickname; each below the bot field
    cut to one clean word (`clean_name`) that must pass `is_greetable_name`.

    Structured labels and labels whose name is the first display word can be mirrored
    automatic pushes, so they rank below real_name. A display name with a digit, `_` or `@` is
    a handle. `of_username` is never used. `durable=True` drops such pushes and all slots after structured."""
    def _g(attr: str) -> str:
        if f is None:
            return ""
        raw = f.get(attr) if isinstance(f, dict) else getattr(f, attr, "")
        return html.unescape(str(raw or "")).strip()

    raw_bot = None if f is None else (f.get("nickname_for_bot") if isinstance(f, dict)
                                      else getattr(f, "nickname_for_bot", None))
    bot = str(raw_bot or "").strip()
    if bot:
        return bot
    here = (_g("home_country"), _g("home_city"))
    display = _g("of_display_name")
    name, kind = _custom_name(_g("custom_nickname"), display)
    candidates = [name if kind == "typed" else "",
                  _g("real_name"),
                  name if kind == "structured" or (kind == "push" and not durable) else ""]
    if not durable:
        candidates += [name_token(_g("generated_nickname"), last=True),
                       "" if re.search(r"[\d_@]", display) else display,
                       _g("fan_chosen_nickname")]
    return next((n for n in map(clean_name, candidates) if is_greetable_name(n, here=here)), "")


def durable_fan_name(f) -> str:
    return resolve_fan_name(f, durable=True)


# Never counts as a known name (no CALL_HIM / durable): it is the stranger address.
def fan_address(cfg) -> str:
    def _g(attr: str):
        if cfg is None:
            return None
        return cfg.get(attr) if isinstance(cfg, Mapping) else getattr(cfg, attr, None)

    return str(_g("default_fan_name") or "").strip() or _voice.blocks(_g("voice")).fan_address


_NICK_MAX = 70
# "_" keeps the slot visible; name_token needs a capital letter so it never reads back as a name
_NO_NAME = "_"


def build_structured_nickname(f: Fan) -> str:
    age = (f.his_age or "").strip()
    country = (f.home_country or "").strip()
    city = (f.home_city or "").strip()
    # nickname_for_bot stays bot-only; generated_nickname is this label's own previous output
    name = resolve_fan_name({k: getattr(f, k, None) for k in
                             ("custom_nickname", "real_name", "of_display_name", "home_country", "home_city")})
    job = (f.occupation or "").strip()
    loc = ",".join(p for p in (city, country) if p)
    parts = [p for p in (name, loc, age, job) if p]
    if not parts:
        return ""
    if not name:
        parts.insert(0, _NO_NAME)
    return "/".join(parts)[:_NICK_MAX]
