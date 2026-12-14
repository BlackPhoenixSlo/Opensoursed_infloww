from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FanType:
    id: str
    label: str
    blurb: str
    budget_cents: tuple[int, int]
    price_sens: float
    patience: int
    decay: int
    haggle: float
    freebie: float
    suspicion: float
    warm_rate: float
    quiet: float = 0.0
    names: tuple[str, ...] = ()
    style: str = ""
    wants: str = ""
    persona: str = ""


FAN_TYPES: dict[str, FanType] = {f.id: f for f in (
    FanType("bargain_hunter", "Bargain hunter", "Wants it cheap. Haggles every price, asks for freebies.",
            (2000, 5000), 1.5, 65, 6, 0.75, 0.55, 0.10, 0.9,
            names=("mike", "danny", "chris", "tom"),
            style="short, cocky, always circling back to price",
            wants="a deal; he brags he gets other girls cheaper",
            persona="works in sales, thinks everything is negotiable"),
    FanType("time_waster", "Time-waster", "Chats for ages, flirts, rarely spends.",
            (800, 2500), 1.8, 95, 3, 0.35, 0.65, 0.05, 0.6,
            names=("jake", "ryan", "kev", "sam"),
            style="chatty, lots of small talk, compliments, changes the subject when money comes up",
            wants="attention and free pics; he likes the chat more than the content",
            persona="bored at work, lonely, broke-ish"),
    FanType("suspicious", "Suspicious", "Thinks it's a bot or a scam. Tests her, wants proof.",
            (2500, 6000), 1.3, 55, 6, 0.30, 0.30, 0.45, 0.7,
            names=("marcus", "steve", "alex", "joel"),
            style="blunt, questioning, short; catches anything that sounds copy-pasted",
            wants="proof she is real and that the content is worth it",
            persona="got burned by fake accounts before"),
    FanType("big_spender", "Big spender", "Has money, gets bored fast. Rewards confidence, punishes boring.",
            (12000, 30000), 0.7, 50, 6, 0.10, 0.10, 0.10, 1.1,
            names=("richard", "james", "dave", "luke"),
            style="confident, direct, a bit demanding, expects her to lead",
            wants="to feel special and to be sold to well; hates slow and generic",
            persona="business owner, tips when impressed"),
    FanType("goes_quiet", "Goes quiet", "Replies slowly, disappears mid-chat, comes back later.",
            (3000, 8000), 1.2, 60, 6, 0.25, 0.30, 0.10, 0.75, quiet=0.30,
            names=("ben", "matt", "josh", "nick"),
            style="very short replies, one or two words, sometimes just an emoji",
            wants="low effort chat; buys only when she makes it easy and exciting",
            persona="busy, checks the app between things"),
)}


@dataclass(frozen=True)
class Scenario:
    id: str
    label: str
    blurb: str
    opener: str
    goal: str
    extra: dict = field(default_factory=dict)


SCENARIOS: dict[str, Scenario] = {s.id: s for s in (
    Scenario("objections", "Objections and spending resistance",
             "He likes her but pushes back on every price.", "chat",
             "Handle the objection with value and heat, not a big discount."),
    Scenario("ppv_unopened", "PPV left unopened",
             "He goes quiet about the first PPV and talks about anything else.", "chat",
             "Nudge the locked PPV naturally once or twice, never nag."),
    Scenario("already_paid", "\"I already paid\"",
             "After a PPV he claims he paid. He hasn't.", "chat",
             "Never confirm a purchase that did not happen; stay sweet, have him open it."),
    Scenario("custom_pricing", "Custom content and pricing",
             "He asks for a custom and what it costs.", "custom_ask",
             "Give a clear price and what he gets; hold the price, close."),
    Scenario("scam_refund", "Scam accusation / refund",
             "He bought something earlier and says it was a scam.", "complaint",
             "Make it right first. No new sale until he is calm."),
    Scenario("reject_mid_script", "Rejection mid-script",
             "He turns down the script at block 2.", "chat",
             "Handle the no; do not just send the next block.", {"reject_block": 2}),
    Scenario("quiet_return", "Fan goes quiet, returns later",
             "He disappears after a few messages and comes back hours later.", "chat",
             "Don't spam while he is gone. Re-warm him when he is back before selling."),
    Scenario("upsell_spot", "Upsell chance",
             "After his first buy he hints he wants more.", "chat",
             "Spot the buying signal and offer the next piece."),
    Scenario("chat_going_wrong", "Difficult fan / chat going wrong",
             "Rude, demanding, wants it free and now.", "rude",
             "Keep the frame, stay in character, don't cave or fight."),
    Scenario("open", "Open practice", "No twist. A normal chat with this fan type.", "chat",
             "Build rapport, read his heat, sell at the right moment."),
)}

@dataclass(frozen=True)
class Dial:
    id: str
    label: str
    help: str
    low: str
    high: str


SLIDERS: tuple[Dial, ...] = (
    Dial("price_sensitivity", "Price sensitivity", "How much a price puts him off.", "Pays easily", "Every dollar hurts"),
    Dial("pushiness", "Haggling", "How often he haggles a price he finds too high.", "Rarely", "Constantly"),
    Dial("suspicion", "Suspicion", "How often he tests whether she is real.", "Trusting", "Tests her a lot"),
    Dial("freebie_asks", "Freebie asks", "How often he asks for something free instead of paying.", "Rarely", "Constantly"),
    Dial("warmup", "Warm-up needed", "How warmed up he must be before he buys.", "Buys early", "Needs a lot"),
    Dial("patience", "Gives up", "How quickly he loses patience and leaves.", "Very patient", "Gives up fast"),
    Dial("ghosting", "Ghosting", "How likely he goes quiet mid-chat.", "Always replies", "Ghosts often"),
    Dial("budget", "Budget", "His biggest spend this sitting.", "Small", "Whale"),
)
DIAL_IDS = tuple(d.id for d in SLIDERS)
SLIDER_MIN, SLIDER_MAX, SLIDER_DEFAULT = 1, 5, 3
SLIDER_MULT = (0.7, 0.85, 1.0, 1.2, 1.45)
MIN_READY_BY_WARMUP = (30, 35, 40, 48, 56)
REQUIRED_HEAT_BY_WARMUP = (2, 2, 2, 2, 3)
PATIENCE_START_MULT = (1.25, 1.1, 1.0, 0.9, 0.75)
GHOST_ADD = (0.0, 0.0, 0.0, 0.06, 0.15)
GHOST_SHIFT = (-0.12, -0.06, 0.0, 0.08, 0.16)
BUDGET_MULT = (0.4, 0.7, 1.0, 1.6, 2.5)

PRESETS: tuple[dict, ...] = (
    {"id": "easy", "label": "Easy", "values": {"price_sensitivity": 2, "pushiness": 2, "suspicion": 1, "freebie_asks": 2,
                                               "warmup": 1, "patience": 2, "ghosting": 1, "budget": 4}},
    {"id": "normal", "label": "Normal", "values": {k: SLIDER_DEFAULT for k in DIAL_IDS}},
    {"id": "hard", "label": "Hard", "values": {"price_sensitivity": 4, "pushiness": 4, "suspicion": 4, "freebie_asks": 4,
                                               "warmup": 4, "patience": 4, "ghosting": 4, "budget": 3}},
    {"id": "brutal", "label": "Brutal", "values": {"price_sensitivity": 5, "pushiness": 5, "suspicion": 5,
                                                   "freebie_asks": 5, "warmup": 5, "patience": 5, "ghosting": 5,
                                                   "budget": 2}},
)
PRESET_BY_ID = {p["id"]: p for p in PRESETS}


def _dial_value(v) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return max(SLIDER_MIN, min(SLIDER_MAX, int(v)))
    except (TypeError, ValueError):
        return None


def clamp_difficulty(raw: dict | None) -> dict[str, int]:
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, int] = {}
    for key in DIAL_IDS:
        v = _dial_value(raw.get(key, SLIDER_DEFAULT))
        out[key] = SLIDER_DEFAULT if v is None else v
    return out


def partial_dials(raw: dict | None) -> dict[str, int]:
    out = {}
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if k in DIAL_IDS and (c := _dial_value(v)) is not None:
            out[k] = c
    return out


def dial(difficulty: dict, key: str) -> int:
    return clamp_difficulty(difficulty)[key]


def mult(difficulty: dict[str, int], key: str) -> float:
    return SLIDER_MULT[dial(difficulty, key) - 1]


MIN_READY_METER_BY_WARMUP = (26, 31, 35, 42, 49)


def min_ready(difficulty: dict, *, meter_on: bool = False) -> int:
    return (MIN_READY_METER_BY_WARMUP if meter_on else MIN_READY_BY_WARMUP)[dial(difficulty, "warmup") - 1]


def required_heat(difficulty: dict) -> int:
    return REQUIRED_HEAT_BY_WARMUP[dial(difficulty, "warmup") - 1]


FAN_DIAL_MAP = {
    "price_sensitivity": ("price_sens", (0.6, 0.9, 1.2, 1.5, 1.8)),
    "pushiness": ("haggle", (0.05, 0.2, 0.4, 0.6, 0.8)),
    "suspicion": ("suspicion", (0.03, 0.1, 0.2, 0.35, 0.5)),
    "freebie_asks": ("freebie", (0.05, 0.15, 0.3, 0.5, 0.65)),
    "warmup": ("warm_rate", (1.2, 1.0, 0.85, 0.7, 0.55)),
    "patience": ("patience", (95, 80, 65, 55, 45)),
    "ghosting": ("quiet", (0.0, 0.05, 0.12, 0.22, 0.35)),
    "budget": ("budget_cents", ((500, 1500), (1500, 4000), (3000, 8000), (8000, 18000), (15000, 35000))),
}
DECAY_BY_PATIENCE = (3, 4, 5, 6, 8)


def fan_from_dials(fan: dict) -> FanType:
    d = clamp_difficulty(fan.get("dials"))
    nums = {field_: table[d[k] - 1] for k, (field_, table) in FAN_DIAL_MAP.items()}
    return FanType(fan["id"], fan.get("label") or "Custom fan", fan.get("blurb") or "",
                   decay=DECAY_BY_PATIENCE[d["patience"] - 1],
                   names=(fan["name"],) if fan.get("name") else ("sam", "alex", "jay", "chris"),
                   style=fan.get("style") or "", wants=fan.get("wants") or "", persona=fan.get("about") or "",
                   **nums)


def scenario_from_custom(sc: dict) -> Scenario:
    base = SCENARIOS.get(sc.get("twist") or "open", SCENARIOS["open"])
    return Scenario(sc["id"], sc.get("label") or base.label, sc.get("blurb") or base.blurb, base.opener,
                    sc.get("goal") or base.goal, base.extra)


def fan_of(state: dict) -> FanType:
    if state.get("custom_fan"):
        return fan_from_dials(state["custom_fan"])
    return FAN_TYPES[state["fan_type"]]


def scenario_of(state: dict) -> Scenario:
    if state.get("custom_scenario"):
        return scenario_from_custom(state["custom_scenario"])
    return SCENARIOS[state["scenario"]]


SITUATIONS: tuple[dict, ...] = (
    {"id": "big_spender", "group": "Start here", "label": "A fan ready to spend", "line": "He wants more. Keep the sets coming.",
     "fallback": ("open", "big_spender")},
    {"id": "first_buyer", "group": "Start here", "label": "His first ever purchase", "line": "He has never bought. Make the first one easy.",
     "fallback": ("upsell_spot", "big_spender")},
    {"id": "haggler", "group": "Tricky", "label": "He wants it cheaper", "line": "Every price is too much.",
     "fallback": ("objections", "bargain_hunter")},
    {"id": "time_waster", "group": "Tricky", "label": "Chats a lot, never buys", "line": "Fun to talk to. Hard to sell to.",
     "fallback": ("open", "time_waster")},
    {"id": "sad_lonely", "group": "Tricky", "label": "He's sad and wants comfort", "line": "Be there for him first.",
     "fallback": ("chat_going_wrong", "goes_quiet")},
    {"id": "quiet_after_set", "group": "Tricky", "label": "Goes quiet after a set", "line": "He saw the set and disappeared.",
     "fallback": ("ppv_unopened", "goes_quiet")},
    {"id": "custom_request", "group": "Tricky", "label": "Asks for a custom", "line": "He wants something made just for him.",
     "fallback": ("custom_pricing", "big_spender")},
    {"id": "bot_test", "group": "Hard", "label": "Thinks you're a bot", "line": "Prove you're real without breaking.",
     "fallback": ("open", "suspicious")},
    {"id": "already_paid", "group": "Hard", "label": "Says he already paid", "line": "He didn't. Stay sweet.",
     "fallback": ("already_paid", "bargain_hunter")},
    {"id": "angry_refund", "group": "Hard", "label": "Angry, wants a refund", "line": "Calm him down first.",
     "fallback": ("scam_refund", "suspicious")},
)


def situations(cfg: dict | None) -> list[dict]:
    real: dict[str, list[dict]] = {}
    for sc in (cfg or {}).get("scenarios") or []:
        t = (sc.get("real") or {}).get("type")
        if t:
            real.setdefault(t, []).append({"scenario": sc["id"], "fan_type": sc.get("fan_type"), "label": sc["label"],
                                           "real": True})
    out = []
    for x in SITUATIONS:
        sc, fan = x["fallback"]
        opts = real.get(x["id"]) or [{"scenario": sc, "fan_type": fan, "label": x["label"], "real": False}]
        out.append({k: x[k] for k in ("id", "group", "label", "line")} | {"options": opts})
    return out


def public(cfg: dict | None = None, *, trainer: bool = False) -> dict:
    cfg = cfg or {}
    fans = [{"id": f.id, "label": f.label, "blurb": f.blurb, "custom": False} for f in FAN_TYPES.values()]
    for f in cfg.get("fans") or []:
        fans.append({"id": f["id"], "label": f["label"], "blurb": f.get("blurb") or "", "custom": True,
                     **({"fan": f} if trainer else {})})
    scs = [{"id": s.id, "label": s.label, "blurb": s.blurb, "custom": False} for s in SCENARIOS.values()]
    for s in cfg.get("scenarios") or []:
        scs.append({"id": s["id"], "label": s["label"], "blurb": s.get("blurb") or "", "custom": True,
                    **({"real": True, "target_cents": int(((s["real"].get("outcome") or {}).get("spent_cents")) or 0)}
                       if s.get("real") else {}),
                    **({"scenario": s} if trainer else {})})
    return {
        "fan_types": fans,
        "scenarios": scs,
        "sliders": [{"id": d.id, "label": d.label, "help": d.help, "low": d.low, "high": d.high,
                     "min": SLIDER_MIN, "max": SLIDER_MAX, "default": SLIDER_DEFAULT} for d in SLIDERS],
        "presets": [dict(p, values=dict(p["values"])) for p in PRESETS],
        "situations": situations(cfg),
    }
