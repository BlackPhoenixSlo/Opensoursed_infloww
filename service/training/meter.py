from __future__ import annotations

import bisect
import math
import re

FACTS = ("asked_about_him", "answered_yes", "answered_no", "acknowledged_feelings", "warmth", "flirt",
         "matched_his_energy", "pushed_sale", "named_price", "repeated_herself", "sounds_scripted", "ignored_him")
DECAY = 0.75
CUT = 0.346
TYPICAL_PRICE_CENTS = 2499

KEYS = ("bought_before", "spent_before", "set_n", "bought_here", "fan_n", "price",
        *(f"acc_{k}" for k in FACTS),
        *(f"now_{k}" for k in FACTS if k not in ("pushed_sale", "named_price")),
        "unbought_here", "fan_words")
_W = (-0.7995, -0.1659, 0.2082, 0.1948, 0.3629, -0.114, 0.0358, 0.0, 0.0, 0.0, 0.139, 0.0, 0.0, 0.0, 0.0, 0.0, -0.0706,
      0.0, 0.0, 0.0444, 0.0, -0.005, 0.0416, 0.07, 0.0, 0.1618, 0.0, 0.0, -0.034, -0.1808, 0.3133)
_MU = (0.1877, 0.7846, 1.8205, 0.5148, 1.8479, 3.5593, 0.4364, 1.3008, 0.1078, 0.1863, 1.318, 1.5655, 1.7349, 0.7501,
       0.3453, 0.0763, 0.702, 0.0571, 0.1653, 0.4439, 0.0579, 0.046, 0.5364, 0.8497, 0.5856, 0.0484, 0.7214, 0.039,
       0.314, 1.6106)
_SD = (0.3905, 1.7281, 1.3583, 1.198, 0.9671, 0.803, 0.6487, 1.2217, 0.3658, 0.4948, 0.8538, 1.0475, 1.4214, 0.8809,
       0.5479, 0.27, 1.0555, 0.2942, 0.3714, 0.4968, 0.2335, 0.2096, 0.2117, 0.2226, 0.4926, 0.2146, 0.4483, 0.1935,
       0.6927, 0.8068)
_LOG = {"spent_before", "fan_n", "price", "fan_words"}
_CAP8 = {"set_n", "bought_here", "unbought_here"}
assert len(_W) == len(KEYS) + 1 == len(_MU) + 1 == len(_SD) + 1


def vector(facts: dict | None) -> dict[str, float]:
    f = facts or {}
    a = f.get("answered_his_question")
    return {"asked_about_him": float(bool(f.get("asked_about_him"))), "answered_yes": float(a is True),
            "answered_no": float(a is False), "acknowledged_feelings": float(bool(f.get("acknowledged_feelings"))),
            "warmth": min(3, max(0, int(f.get("warmth") or 0))) / 3, "flirt": min(3, max(0, int(f.get("flirt") or 0))) / 3,
            "matched_his_energy": float(bool(f.get("matched_his_energy"))), "pushed_sale": float(bool(f.get("pushed_sale"))),
            "named_price": float(bool(f.get("named_price"))), "repeated_herself": float(bool(f.get("repeated_herself"))),
            "sounds_scripted": float(bool(f.get("sounds_scripted"))), "ignored_him": float(bool(f.get("ignored_him")))}


def init(state: dict, history: dict | None = None, *, keen: float = 0.0, stay: float = 0.0) -> None:
    h = history or {}
    state["meter"] = {"acc": {k: 0.0 for k in FACTS}, "now": {k: 0.0 for k in FACTS}, "turns": 0,
                      "set_n": 0, "bought_here": 0, "unbought_here": 0, "fan_n": 0, "fan_words": 0,
                      "history": {"spent_cents": int(h.get("spent_cents") or 0), "bought_before": bool(h.get("bought_before"))},
                      "keen": max(-3.0, min(3.0, float(keen))), "stay": max(-3.0, min(3.0, float(stay)))}


def active(state: dict) -> bool:
    return isinstance(state.get("meter"), dict)


def observe_her_turn(state: dict, facts: dict | None) -> None:
    m = state["meter"]
    if m["turns"]:
        for k in FACTS:
            m["acc"][k] = m["acc"][k] * DECAY + m["now"][k]
    m["now"] = vector(facts)
    m["turns"] += 1


def observe_fan(state: dict, lines: list[str]) -> None:
    m = state["meter"]
    f = m.setdefault("fan", {"q": 0.0, "emo": 0.0, "push": 0.0, "excl": 0.0, "last_words": 0})
    for t in lines:
        t = t or ""
        m["fan_n"] += 1
        m["fan_words"] += len(t.split())
        f["q"] = FAN_DECAY * f["q"] + ("?" in t)
        f["emo"] = FAN_DECAY * f["emo"] + min(3, len(EMOJI.findall(t)))
        f["push"] = FAN_DECAY * f["push"] + bool(PUSHBACK.search(t))
        f["excl"] = FAN_DECAY * f["excl"] + ("!" in t)
        f["last_words"] = len(t.split())


def observe_set(state: dict, bought: bool) -> None:
    m = state["meter"]
    m["set_n"] += 1
    m["bought_here" if bought else "unbought_here"] += 1


def _features(state: dict, price_cents: int, next_set: bool) -> list[float]:
    m = state["meter"]
    h = m["history"]
    raw = {"bought_before": float(h["bought_before"]), "spent_before": h["spent_cents"] / 100,
           "set_n": m["set_n"] + (1 if next_set else 0), "bought_here": m["bought_here"], "fan_n": m["fan_n"],
           "price": (price_cents or TYPICAL_PRICE_CENTS) / 100, "unbought_here": m["unbought_here"],
           "fan_words": m["fan_words"] / max(1, m["fan_n"]),
           **{f"acc_{k}": m["acc"][k] for k in FACTS}, **{f"now_{k}": m["now"][k] for k in FACTS}}
    out = []
    for k in KEYS:
        v = raw[k]
        out.append(math.log1p(v) if k in _LOG else min(v, 8) if k in _CAP8 else v)
    return out


def ready_prob(state: dict, price_cents: int = 0) -> float:
    x = _features(state, price_cents, next_set=True)
    z = _W[0] + sum(w * (v - mu) / sd for w, v, mu, sd in zip(_W[1:], x, _MU, _SD)) + state["meter"].get("keen", 0.0)
    return 1 / (1 + math.exp(-z))


def readiness(state: dict, price_cents: int = 0) -> int:
    return max(0, min(100, round(ready_prob(state, price_cents) * 100)))


def contributions(state: dict) -> dict[str, float]:
    x = _features(state, 0, next_set=True)
    return {k: round(w * (v - mu) / sd, 3) for k, w, v, mu, sd in zip(KEYS, _W[1:], x, _MU, _SD) if w}


def _pct(v: float) -> int:
    return max(0, min(100, round(v)))


_DESIRE_B0 = -0.79432
_DESIRE = (("fan_words_mean_l", 0.49375, 1.7909, 0.69683), ("last_words_l", -0.018834, 1.6877, 0.83917), ("fan_q", 0.040859, 0.30128, 0.4912), ("fan_emo", -0.019763, 0.33701, 0.72583), ("fan_excl", 0.15419, 0.11241, 0.34017), ("bought_here", 0.33061, 0.30496, 0.90658), ("unbought_here", -0.15398, 0.36725, 0.63939))
_TRUST_B0 = -4.5018
_TRUST = (("unbought_here", 0.01087, 0.42229, 0.68232), ("fan_push", 0.2393, 0.025861, 0.14513), ("now:pushed_sale", 0.18267, 0.29452, 0.45582), ("acc:pushed_sale", 0.03367, 0.64036, 0.82141), ("now:answered_yes", -0.02886, 0.50134, 0.5), ("now:warmth", -0.13233, 0.5093, 0.22008))
_QUIT_BASE = {0: -0.3033, 1: -0.45069, 2: -1.0925, 3: -1.2815, 4: -1.6656, 5: -1.6192, 6: -1.7538, 7: -1.9076, 8: -2.0131, 9: -2.0965, 10: -2.2055, 11: -2.2771, 12: -2.3224, 13: -2.4232, 14: -2.4841, 15: -2.5604, 16: -2.627, 17: -2.6113, 18: -2.6893, 19: -2.7637, 20: -2.8087, 21: -2.7982, 22: -2.8471, 23: -2.9043, 24: -2.9611, 25: -3.0044, 26: -3.0244, 27: -3.0117, 28: -3.0377, 29: -3.1455, 30: -3.3309}
_Q_READY = (0.088692, 0.13589, 0.14935, 0.14935, 0.1559, 0.1637, 0.16798, 0.1744, 0.17914, 0.18313, 0.18669, 0.19115, 0.19427, 0.19805, 0.20128, 0.20428, 0.20828, 0.21149, 0.21408, 0.21703, 0.21935, 0.22286, 0.22589, 0.22833, 0.23127, 0.23306, 0.23604, 0.23843, 0.24173, 0.24497, 0.24721, 0.24819, 0.25028, 0.2524, 0.25451, 0.25621, 0.25841, 0.26089, 0.26302, 0.26622, 0.2684, 0.27016, 0.27381, 0.27617, 0.27785, 0.28009, 0.28284, 0.28525, 0.28776, 0.28983, 0.29159, 0.29364, 0.29604, 0.29809, 0.30068, 0.30275, 0.30493, 0.30804, 0.31064, 0.31331, 0.31591, 0.31842, 0.32127, 0.32416, 0.32647, 0.33101, 0.33405, 0.33675, 0.34006, 0.34385, 0.34777, 0.35083, 0.35465, 0.35821, 0.36186, 0.3662, 0.37064, 0.37532, 0.38026, 0.385, 0.39011, 0.39541, 0.40093, 0.40688, 0.41208, 0.41821, 0.42743, 0.43397, 0.44271, 0.45282, 0.4612, 0.47092, 0.48511, 0.49942, 0.51468, 0.53581, 0.55798, 0.58474, 0.62207, 0.72567, 0.97135)
_Q_STAYING = (-0.87445, -0.5262, -0.44644, -0.39917, -0.37056, -0.34801, -0.32091, -0.30527, -0.29209, -0.2811, -0.26232, -0.2493, -0.23386, -0.22916, -0.21887, -0.20595, -0.2034, -0.19119, -0.18014, -0.1722, -0.16442, -0.15128, -0.14615, -0.13657, -0.1286, -0.12104, -0.1117, -0.10247, -0.096632, -0.087546, -0.081218, -0.079355, -0.071867, -0.062373, -0.062373, -0.057785, -0.056016, -0.056016, -0.050546, -0.04398, -0.037923, -0.031217, -0.028024, -0.021411, -0.014062, -0.0094643, -0.0094643, -0.0019045, 0.0025762, 0.0070009, 0.011657, 0.015803, 0.017383, 0.017383, 0.017383, 0.017383, 0.017383, 0.018288, 0.024884, 0.031367, 0.036501, 0.043444, 0.043444, 0.046658, 0.051053, 0.054063, 0.060184, 0.064566, 0.068588, 0.070291, 0.077289, 0.083125, 0.091851, 0.10103, 0.10861, 0.11526, 0.12216, 0.12442, 0.13169, 0.13383, 0.14124, 0.15217, 0.16276, 0.16518, 0.17326, 0.18441, 0.19607, 0.20877, 0.21757, 0.23111, 0.24353, 0.26156, 0.27523, 0.29695, 0.31933, 0.35097, 0.3788, 0.43342, 0.49774, 0.60554, 1.1756)
_Q_DESIRE = (0.086605, 0.10765, 0.10765, 0.12623, 0.14886, 0.16255, 0.16255, 0.17369, 0.18091, 0.18612, 0.19277, 0.19708, 0.20219, 0.20404, 0.20553, 0.21006, 0.2135, 0.21743, 0.22061, 0.22334, 0.227, 0.23076, 0.23362, 0.23639, 0.23797, 0.24003, 0.24366, 0.24672, 0.24962, 0.25261, 0.2557, 0.2584, 0.26155, 0.26456, 0.26684, 0.268, 0.2706, 0.27389, 0.2776, 0.28026, 0.28317, 0.2858, 0.28891, 0.29193, 0.2941, 0.29759, 0.30043, 0.30289, 0.30593, 0.30882, 0.31137, 0.31347, 0.31493, 0.31779, 0.32022, 0.32348, 0.32632, 0.32885, 0.33194, 0.33442, 0.337, 0.34055, 0.3444, 0.34807, 0.35169, 0.35445, 0.3586, 0.36253, 0.36757, 0.37146, 0.37512, 0.37923, 0.38379, 0.38855, 0.39361, 0.39919, 0.40547, 0.41118, 0.419, 0.42573, 0.43414, 0.44077, 0.44966, 0.45928, 0.47001, 0.48004, 0.49192, 0.50101, 0.51021, 0.52311, 0.53324, 0.54941, 0.56362, 0.57846, 0.60178, 0.62002, 0.64316, 0.67533, 0.71375, 0.76116, 0.9783)
_Q_TRUST = (-0.24197, -0.048818, -0.028122, -0.019927, -0.018714, -0.01752, -0.016903, -0.016626, -0.016363, -0.016107, -0.015974, -0.015811, -0.015581, -0.015368, -0.015368, -0.015368, -0.015117, -0.014852, -0.014518, -0.014087, -0.013699, -0.013428, -0.013218, -0.013133, -0.013001, -0.012821, -0.012616, -0.012612, -0.012612, -0.012612, -0.012406, -0.01228, -0.012069, -0.011913, -0.011913, -0.011745, -0.011249, -0.011059, -0.010945, -0.010835, -0.010774, -0.010692, -0.010638, -0.010549, -0.010494, -0.010373, -0.010346, -0.010346, -0.010346, -0.010346, -0.010346, -0.010331, -0.010176, -0.010147, -0.010044, -0.0099269, -0.0097715, -0.0097715, -0.0097715, -0.0097715, -0.0097715, -0.0095964, -0.0091829, -0.0089876, -0.0089653, -0.0088848, -0.0088324, -0.0087505, -0.0086807, -0.0086282, -0.0085402, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084831, -0.0084764, -0.0083907, -0.0083435, -0.0082795, -0.0082412, -0.0081497, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0080111, -0.0070712, -0.0069532, -0.0065658)
_Q_STAY_ABS = (-0.49894, -0.43849, -0.43849, -0.43849, -0.38507, -0.38507, -0.38507, -0.38507, -0.38507, -0.38507, -0.37262, -0.36034, -0.30803, -0.28362, -0.26306, -0.26306, -0.25293, -0.25293, -0.24306, -0.24306, -0.23827, -0.23143, -0.22687, -0.22215, -0.21956, -0.21537, -0.20874, -0.20697, -0.20277, -0.19872, -0.19425, -0.19002, -0.18516, -0.18076, -0.17731, -0.17438, -0.1708, -0.16793, -0.16551, -0.16319, -0.16032, -0.15834, -0.15718, -0.15505, -0.15221, -0.15056, -0.14856, -0.14682, -0.14447, -0.14239, -0.14056, -0.1384, -0.13604, -0.13407, -0.13227, -0.13034, -0.12772, -0.12596, -0.12394, -0.12146, -0.11942, -0.11715, -0.11465, -0.11174, -0.10883, -0.10646, -0.10407, -0.10151, -0.099312, -0.097051, -0.094957, -0.092733, -0.090433, -0.088308, -0.086331, -0.084328, -0.082396, -0.080329, -0.078415, -0.075973, -0.074052, -0.071425, -0.069178, -0.067221, -0.065093, -0.063246, -0.060938, -0.057391, -0.054775, -0.05198, -0.049974, -0.048076, -0.045377, -0.043019, -0.040509, -0.03765, -0.035054, -0.032621, -0.029885, -0.026093, -0.014911)
FAN_DECAY = 0.6
PUSHBACK = re.compile(r"(too (much|expensive|pricey|steep)|\bexpensive|overpriced|not paying|won'?t pay|not gonna pay|no thanks|"
                      r"nah (i'?m|im) (good|ok|okay)|nah thanks|i'?ll pass|\bpass on\b|\bscam|scammed|\bfake\b|"
                      r"(are you|you'?re|you a|ur|u a|a) bot\b|are you real|is this (really )?you|rip ?off|already (bought|paid|have|own)|"
                      r"for free|free (sneak|peek|pic|pics|preview|one|vid)|refund|waste (of )?(my )?(time|money)|\blame\b|\bboring\b|"
                      r"not interested|don'?t want (it|that|to buy|to pay)|why should i|cheaper|discount|lower (the )?price|go lower|"
                      r"any lower|stop (asking|selling|sending|pushing|trying)|just want my money)", re.I)
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
MOODS = ("turned on", "warming up", "cooling off", "unsure", "annoyed")
_T = {"annoyed": 3, "bored": 12, "hot_ready": 60, "hot_desire": 65, "warm": 55}


def _val(m: dict, key: str) -> float:
    f = m.get("fan") or {}
    if key.startswith(("now:", "acc:")):
        part, k = key.split(":")
        return m[part][k]
    if key == "fan_words_mean_l":
        return math.log1p(m["fan_words"] / max(1, m["fan_n"]))
    if key == "last_words_l":
        return math.log1p(f.get("last_words", 0))
    if key.startswith("fan_"):
        return f.get(key[4:], 0.0)
    return m[key]


def _logit(b0: float, terms: tuple, m: dict) -> float:
    return b0 + sum(w * (_val(m, k) - mu) / sd for k, w, mu, sd in terms)


def _terms(terms: tuple, m: dict) -> dict[str, float]:
    return {k: w * (_val(m, k) - mu) / sd for k, w, mu, sd in terms}


def desire_prob(state: dict) -> float:
    return 1 / (1 + math.exp(-_logit(_DESIRE_B0, _DESIRE, state["meter"])))


def pushback_prob(state: dict) -> float:
    return 1 / (1 + math.exp(-_logit(_TRUST_B0, _TRUST, state["meter"])))


def _quit_rel(state: dict) -> float:
    q = min(max(quit_prob(state), 1e-6), 1 - 1e-6)
    k = min(state["meter"]["fan_n"], 30)
    return math.log(q / (1 - q)) - _QUIT_BASE.get(k, _QUIT_BASE[30])


def _rank(table: tuple, x: float) -> int:
    return _pct(100 * bisect.bisect_left(table, x) / (len(table) - 1))


def bars(state: dict) -> dict:
    p = ready_prob(state)
    out = {"ready": _rank(_Q_READY, p), "staying": _rank(_Q_STAY_ABS, -quit_prob(state)),
           "desire": _rank(_Q_DESIRE, desire_prob(state)), "trust": _rank(_Q_TRUST, -pushback_prob(state)),
           "chance": _pct(p * 100)}
    out["mood"] = mood_word(out, state, _rank(_Q_STAYING, -_quit_rel(state)))
    return out


def mood_word(b: dict, state: dict, staying_here: int | None = None) -> str:
    flags = state.get("flags", {})
    if flags.get("complaint") or b["trust"] <= _T["annoyed"]:
        return "annoyed"
    if flags.get("doubts"):
        return "unsure"
    if (b["staying"] if staying_here is None else staying_here) <= _T["bored"]:
        return "cooling off"
    if b["ready"] >= _T["hot_ready"] and b["desire"] >= _T["hot_desire"]:
        return "turned on"
    if b["ready"] >= _T["warm"] or b["desire"] >= _T["warm"]:
        return "warming up"
    return "cooling off"


def why(state: dict) -> dict[str, float]:
    m = state["meter"]
    out = {f"ready:{k}": v for k, v in contributions(state).items()}
    out.update({f"desire:{k}": v for k, v in _terms(_DESIRE, m).items()})
    out.update({f"trust:{k}": -v for k, v in _terms(_TRUST, m).items()})
    q = {"unbought_here": min(m["unbought_here"], 8), "bought_here": min(m["bought_here"], 8), "log_fan_n": math.log1p(m["fan_n"]),
         **{f"acc_{k}": m["acc"][k] for k in FACTS}, **{f"now_{k}": m["now"][k] for k in FACTS}}
    for k, w, mu, sd in zip(QUIET_KEYS, _QW, _QMU, _QSD):
        if w and k != "log_fan_n":
            out[f"staying:{k}"] = -w * (q[k] - mu) / sd
    return {k.replace("now:", "now_").replace("acc:", "acc_"): round(v, 3) for k, v in out.items() if v}


def keep(b: dict) -> float:
    return float(b.get("staying", b.get("connection", 50)) or 0) + float(b.get("trust", 50) or 0)


def moved(before: dict, after: dict, n: int = 4) -> list[dict]:
    tot: dict[str, float] = {}
    bars_of: dict[str, set] = {}
    for k in set(before) | set(after):
        bar, term = k.split(":", 1) if ":" in k else ("ready", k)
        tot[term] = tot.get(term, 0.0) + after.get(k, 0.0) - before.get(k, 0.0)
        bars_of.setdefault(term, set()).add(bar)
    top = sorted(tot.items(), key=lambda kv: -abs(kv[1]))[:n]
    return [{"key": k, "change": round(d, 3), "bars": sorted(bars_of[k])} for k, d in top if abs(d) >= 0.05]


QUIET_KEYS = (*(f"acc_{k}" for k in FACTS), *(f"now_{k}" for k in FACTS if k not in ("pushed_sale", "named_price")),
              "unbought_here", "bought_here", "log_fan_n")
_QW = (-0.0677, 0.0, 0.0, -0.1351, -0.1066, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
       0.0939, 0.055, 0.0, 0.0, -0.8368)
_QB0 = -2.6292
_QMU = (0.5863, 1.801, 0.3577, 0.324, 1.7499, 1.6113, 2.2421, 0.8846, 0.3415, 0.3105, 0.7409, 0.1703, 0.146, 0.5348,
        0.101, 0.0935, 0.4973, 0.4685, 0.638, 0.0994, 0.2371, 0.0541, 0.8384, 0.0, 2.9379)
_QSD = (0.7512, 1.1935, 0.884, 0.5993, 0.6716, 0.9548, 1.4253, 0.9696, 0.4979, 0.7487, 1.0985, 0.6281, 0.3531, 0.4988,
        0.3013, 0.2911, 0.226, 0.3645, 0.4806, 0.2992, 0.4253, 0.2263, 1.2018, 1.0, 1.0644)
EARLY_QUIT = {1: 0.3087, 2: 0.2029, 3: 0.1846, 4: 0.139}
COME_BACK = 0.57
assert len(_QW) == len(QUIET_KEYS) == len(_QMU) == len(_QSD)


def quit_prob(state: dict) -> float:
    m = state["meter"]
    raw = {**{f"acc_{k}": m["acc"][k] for k in FACTS}, **{f"now_{k}": m["now"][k] for k in FACTS},
           "unbought_here": min(m["unbought_here"], 8), "bought_here": min(m["bought_here"], 8),
           "log_fan_n": math.log1p(m["fan_n"])}
    terms = [w * (raw[k] - mu) / sd for k, w, mu, sd in zip(QUIET_KEYS, _QW, _QMU, _QSD)]
    if m["fan_n"] >= 5:
        z = _QB0 + sum(terms)
    else:
        h = EARLY_QUIT[max(1, m["fan_n"])]
        z = math.log(h / (1 - h)) + sum(t for k, t in zip(QUIET_KEYS, terms) if k != "log_fan_n")
    return 1 / (1 + math.exp(-(z + m.get("stay", 0.0))))
