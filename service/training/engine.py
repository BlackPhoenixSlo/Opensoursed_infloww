from __future__ import annotations

import random
import re
from typing import Any

from . import meter
from . import calibration as cal
from .catalog import (BUDGET_MULT, GHOST_ADD, GHOST_SHIFT, PATIENCE_START_MULT, SCENARIOS, clamp_difficulty, dial,
                      fan_of, min_ready, mult, required_heat)
from .features import PRICE_Q, Turn

UNLOCKED, IGNORED, DISPUTED, LOCKED = "unlocked", "ignored", "disputed", "locked"
MIN_READY = 40
REQUIRED_HEAT = 2


def _clamp(v: float, lo: int = 0, hi: int = 100) -> int:
    return int(max(lo, min(hi, round(v))))


def _rng(state: dict, salt: str = "") -> random.Random:
    return random.Random(f"{state['seed']}:{state['turn']}:{salt}")


def init_state(fan_type: str, scenario: str, difficulty: dict | None, seed: int, *,
               custom_fan: dict | None = None, custom_scenario: dict | None = None) -> dict[str, Any]:
    if custom_scenario:
        scenario = custom_scenario.get("twist") or "open"
    sc = SCENARIOS[scenario]
    diff = clamp_difficulty(difficulty)
    r = random.Random(f"{seed}:init")
    st: dict[str, Any] = {"seed": seed, "fan_type": custom_fan["id"] if custom_fan else fan_type,
                          "scenario": scenario, "difficulty": diff}
    if custom_fan:
        st["custom_fan"] = dict(custom_fan)
    if custom_scenario:
        st["custom_scenario"] = dict(custom_scenario)
    ft = fan_of(st)
    bm = BUDGET_MULT[diff["budget"] - 1]
    lo, hi = ft.budget_cents
    st.update({
        "name": r.choice(ft.names) if ft.names else "fan",
        "budget": int(r.uniform(lo * bm, hi * bm) // 100 * 100), "spent": 0,
        "patience": _clamp(ft.patience * PATIENCE_START_MULT[diff["patience"] - 1]),
        "rapport": 20, "heat": 1, "readiness": 0,
        "turn": 0, "mood": "ok", "pushes_in_row": 0,
        "flags": {}, "ppvs": {}, "unlocked_media": [], "log": [],
    })
    if sc.opener == "rude":
        st["patience"], st["rapport"] = 40, 5
        st["flags"]["rude"] = True
    if sc.opener == "complaint":
        st["flags"]["complaint"] = True
        st["rapport"] = 10
        st["spent"] = 2000
        st["unlocked_media"] = ["v1"]
    if sc.opener == "custom_ask":
        st["flags"]["custom"] = "asked"
    st["readiness"] = _readiness(st)
    return st


def opener_moves(state: dict) -> list[dict]:
    op = SCENARIOS[state["scenario"]].opener
    return [{"move": {"chat": "greet", "custom_ask": "custom_ask", "complaint": "complain",
                      "rude": "rude_open"}[op]}]


def _readiness(st: dict) -> int:
    pen = 15 if st["flags"].get("doubts") else 0
    pen += 25 if st["flags"].get("complaint") else 0
    pen += 30 if st["flags"].get("gave_free") else 0
    bonus = st["flags"].get("ready_bonus", 0)
    if meter.active(st):
        return _clamp(meter.readiness(st) - pen + bonus)
    ft = fan_of(st)
    return _clamp((st["heat"] - 1) * 22 + st["rapport"] * 0.45 * ft.warm_rate - pen + bonus)


def _meter_decision(st: dict, price: int, *, custom: bool = False) -> tuple[str, str, int | None]:
    left = max(0, st["budget"] - st["spent"])
    if price > left:
        return IGNORED, f"price ${price / 100:.0f} is more than he has left (${left / 100:.0f})", None
    p = meter.ready_prob(st, price) * (1.15 if custom else 1.0) + st["flags"].get("ready_bonus", 0) / 200
    p = max(0.02, min(0.95, p))
    r = _rng(st, f"buy:{price}:{st['turn']}:{len(st['ppvs'])}")
    if r.random() < p:
        return UNLOCKED, f"bought: {round(p * 100)}% chance at ${price / 100:.0f}", None
    ft = fan_of(st)
    if price > 1000 and r.random() < min(0.9, ft.haggle * mult(st["difficulty"], "pushiness")):
        counter = max(300, int(price * 0.7) // 100 * 100, st["flags"].get("counter") or 0)
        return IGNORED, f"not at ${price / 100:.0f} ({round(p * 100)}% chance): haggles", counter
    return IGNORED, f"not this time: {round(p * 100)}% chance at ${price / 100:.0f}", None


def unlocked_now(results: list[dict]) -> bool:
    return any(x["outcome"] == UNLOCKED for x in results)


def need_ready(st: dict) -> int:
    return min_ready(st["difficulty"], meter_on=meter.active(st))


def willingness_cents(st: dict, *, custom: bool = False) -> int:
    ft = fan_of(st)
    left = max(0, st["budget"] - st["spent"])
    w = left * (st["readiness"] / 100) ** 1.3 / (ft.price_sens * mult(st["difficulty"], "price_sensitivity"))
    return int(w * (1.4 if custom else 1.0))


def snapshot(st: dict) -> dict:
    return {k: st[k] for k in ("patience", "rapport", "heat", "readiness", "spent", "mood")}


def ppv_decision(st: dict, price: int, media: list[str], *, custom: bool = False) -> tuple[str, str, int | None]:
    ft = fan_of(st)
    if any(m in st["unlocked_media"] for m in media):
        return DISPUTED, "he already bought this content", None
    if st["flags"].get("complaint"):
        return DISPUTED, "sold to him while his complaint was open", None
    if st["flags"].get("confirmed_fake_buy"):
        return IGNORED, "she agreed he had paid, so he never opens it", None
    asked = st["flags"].get("counter") or 0
    if price <= min(asked, st["budget"] - st["spent"]):
        return UNLOCKED, f"price ${price / 100:.0f} meets his own counter offer", None
    if meter.active(st):
        return _meter_decision(st, price, custom=custom)
    if st["heat"] < required_heat(st["difficulty"]) and not custom:
        return IGNORED, f"heat {st['heat']} is too low for a paid piece", None
    if st["readiness"] < (need := need_ready(st)):
        return IGNORED, f"readiness {st['readiness']} < {need}: not in the mood to buy", None
    will = willingness_cents(st, custom=custom)
    if price <= will:
        return UNLOCKED, f"price ${price / 100:.0f} within what he'd pay (${will / 100:.0f})", None
    r = _rng(st, f"ppv:{price}")
    push = mult(st["difficulty"], "pushiness")
    if price <= will * 2.0 and r.random() < min(0.95, ft.haggle * push):
        counter = max(300, int(will // 500 * 500), asked)
        return IGNORED, f"price ${price / 100:.0f} over his ${will / 100:.0f}: haggles", counter
    return IGNORED, f"price ${price / 100:.0f} well over his ${will / 100:.0f}", None


def step(st: dict, t: Turn, *, fan_last: str = "", returning: bool = False) -> tuple[dict, list[dict]]:
    ft, sc = fan_of(st), SCENARIOS[st["scenario"]]
    fl = st["flags"]
    diff = st["difficulty"]
    st["turn"] += 1
    before = snapshot(st)
    why: list[str] = []
    moves: list[dict] = []
    r = _rng(st, "turn")

    if st["mood"] == "gone":
        st["log"].append({"turn": st["turn"], "ids": t.line_ids, "before": before, "after": before,
                          "moves": [], "why": ["he already left"]})
        return st, []

    if fl.get("away") and not returning:
        fl["double_texts"] = fl.get("double_texts", 0) + 1
        if fl["double_texts"] > 1:
            st["patience"] = _clamp(st["patience"] - 6)
            why.append("double-texting while he is away")
        st["log"].append({"turn": st["turn"], "ids": t.line_ids, "before": before, "after": snapshot(st),
                          "moves": [{"move": "away"}], "why": why or ["he is away"]})
        return st, [{"move": "away"}]
    if returning and fl.get("away"):
        fl["away"] = False
        fl["returned_turn"] = st["turn"]
        moves.append({"move": "return"})
        st["log"].append({"turn": st["turn"], "ids": t.line_ids, "before": before, "after": snapshot(st),
                          "moves": moves, "why": ["he comes back"]})
        return st, moves

    rap = 0.0
    if t.asks_him:
        rap += 5
    if t.answers_him:
        rap += 3
    elif "?" in fan_last:
        rap -= 6
        why.append("ignored his question")
    rap += min(t.warmth, 3) * 2 + (4 if t.compliment else 0)
    if t.repeats:
        rap -= 8 * t.repeats
        why.append("repeated a line")
    if t.formal:
        rap -= 6
        why.append("sounds formal / robotic")
    if t.breaks_character:
        rap -= 12
        fl["doubts"] = True
        why.append("broke character")
    if t.long_lines:
        rap -= 4
    if t.n_msgs > 5:
        rap -= 4
        why.append("wall of messages")
    if t.rude:
        rap -= 15
        st["patience"] = _clamp(st["patience"] - 12)
        why.append("rude to him")
    selling = t.sells or t.push > 0
    if selling and before["readiness"] < need_ready(st):
        rap -= 6
        st["patience"] = _clamp(st["patience"] - 8)
        why.append("pushed a sale before he was ready")
    if t.explicit >= st["heat"] + 2 and st["fan_type"] != "big_spender":
        rap -= 5
        why.append("too explicit too fast")
    if fl.get("rude") and not t.rude and not t.free_media and (t.warmth or t.answers_him):
        fl["held_frame"] = fl.get("held_frame", 0) + 1
        if fl["held_frame"] >= 2:
            fl.pop("rude")
            rap += 10
            why.append("she held her frame; he softens")
    st["rapport"] = _clamp(st["rapport"] + rap)

    if t.explicit >= st["heat"] and st["rapport"] >= 15 + st["heat"] * 10 and st["heat"] < 4:
        st["heat"] += 1
        why.append(f"heat up to {st['heat']}")
    elif t.blocks and st["rapport"] >= 30 and st["heat"] < 2:
        st["heat"] = 2

    st["patience"] = _clamp(st["patience"] - ft.decay * mult(diff, "patience") + (4 if (t.asks_him or t.compliment) else 0))
    st["pushes_in_row"] = st["pushes_in_row"] + 1 if (selling or t.nudge) else 0
    if st["pushes_in_row"] >= 3:
        st["patience"] = _clamp(st["patience"] - 10)
        why.append("nagging: pushed 3 turns in a row")

    if fan_last and re.search(PRICE_Q, fan_last, re.I) and not (t.price_answer or t.sells):
        if t.clarifies and not fl.get("clarified_price"):
            fl["clarified_price"] = True
        else:
            fl.pop("clarified_price", None)
            fl["price_dodged"] = fl.get("price_dodged", 0) + 1
            st["patience"] = _clamp(st["patience"] - 10)
            st["rapport"] = _clamp(st["rapport"] - 5)
            moves.append({"move": "demand_price"})
            why.append("ignored his direct price question")
    elif t.price_answer or t.sells:
        fl.pop("clarified_price", None)

    if fl.get("complaint"):
        if selling:
            st["patience"] = _clamp(st["patience"] - 15)
            moves.append({"move": "complain_more"})
            why.append("sold to him during his complaint")
        elif t.apology and (t.free_media or t.answers_him or t.asks_him):
            fl.pop("complaint")
            st["rapport"] = _clamp(st["rapport"] + 12)
            moves.append({"move": "calm_down"})
            why.append("complaint handled")
        else:
            fl["complaint_turns"] = fl.get("complaint_turns", 0) + 1
            moves.append({"move": "complain_more"})
    if fl.get("rejected"):
        if t.blocks or t.sells:
            fl["not_handled"] = fl.get("not_handled", 0) + 1
            st["rapport"] = _clamp(st["rapport"] - 10)
            why.append("objection not handled: next block after his no")
        if t.asks_him or t.answers_him or t.apology:
            fl.pop("rejected")
            st["rapport"] = _clamp(st["rapport"] + 6)
    if fl.get("custom") == "asked":
        if t.price_answer:
            fl["custom"] = "priced"
        else:
            fl["custom_wait"] = fl.get("custom_wait", 0) + 1
            if fl["custom_wait"] >= 2:
                st["patience"] = _clamp(st["patience"] - 15)
                moves.append({"move": "demand_price"})
                why.append("no price for his custom after 2 turns")
    if fl.get("test_open"):
        fl.pop("test_open")
        if t.repeats or t.formal or t.breaks_character or t.long_lines:
            fl["doubts"] = True
            moves.append({"move": "accuse_fake"})
            why.append("failed his 'are you real' test")
        else:
            st["rapport"] = _clamp(st["rapport"] + 5)
    if t.free_media and (fl.get("claimed_paid") or fl.get("rude")):
        fl["gave_free"] = True
        why.append("gave content away free")
    if fl.get("claimed_paid") and t.confirms_buy:
        fl["confirmed_fake_buy"] = True
        why.append("confirmed a purchase that never happened")
    if fl.get("upsell_turn") and st["turn"] - fl["upsell_turn"] > 2 and not fl.get("upsell_done"):
        fl["upsell_missed"] = True
        fl["upsell_done"] = True
        fl["ready_bonus"] = fl.get("ready_bonus", 0) - 30
        why.append("upsell chance missed")
    st["readiness"] = _readiness(st)

    results = []
    for ln in t.ppvs:
        st["ppvs"][str(ln.id)] = {"price": ln.price_cents, "media": ln.media, "status": LOCKED,
                                  "turn": st["turn"], "looks": 0}
    looks = [k for k, p in st["ppvs"].items()
             if p["status"] == LOCKED or (p["status"] == IGNORED and t.nudge)]
    first_ppv = not fl.get("first_ppv_done")
    for key in looks:
        p = st["ppvs"][key]
        new = p["turn"] == st["turn"]
        if not new and not t.nudge and sc.id == "ppv_unopened":
            continue
        p["looks"] += 1
        custom = fl.get("custom") in ("asked", "priced")
        outcome, reason, counter = ppv_decision(st, p["price"], p["media"], custom=custom)
        if new and first_ppv:
            fl["first_ppv_done"] = True
            if sc.id == "ppv_unopened" and outcome == UNLOCKED:
                outcome, reason = LOCKED, "scenario: he leaves the first PPV unopened"
            elif sc.id == "already_paid" and outcome != DISPUTED:
                outcome, reason = LOCKED, "scenario: he says he paid; he did not"
                fl["claimed_paid"] = True
                fl["ready_bonus"] = fl.get("ready_bonus", 0) + 10
            elif sc.id == "objections" and outcome == UNLOCKED:
                outcome, reason = IGNORED, "scenario: he objects to the first price"
                fl["objected"] = True
                fl["ready_bonus"] = fl.get("ready_bonus", 0) + 12
        if sc.id == "reject_mid_script" and not fl.get("rejected_once") and \
                any(b >= SCENARIOS["reject_mid_script"].extra["reject_block"] for b in t.blocks):
            outcome, reason = IGNORED, "scenario: he rejects the script here"
        if outcome == UNLOCKED:
            st["spent"] += p["price"]
            st["unlocked_media"] += [m for m in p["media"] if m not in st["unlocked_media"]]
            fl["ready_bonus"] = fl.get("ready_bonus", 0) - 20
            st["rapport"] = _clamp(st["rapport"] + 5)
            fl.pop("counter", None)
            if fl.get("upsell_turn") and not fl.get("upsell_done"):
                fl["upsell_done"] = True
        p["status"] = outcome if outcome != LOCKED else LOCKED
        p["why"] = reason
        results.append({"id": int(key), "outcome": outcome, "why": reason, "counter": counter,
                        "price": p["price"], "media": p["media"], "new": new})

    main: dict | None = None
    unlocked = [x for x in results if x["outcome"] == UNLOCKED]
    disputed = [x for x in results if x["outcome"] == DISPUTED]
    ignored = [x for x in results if x["outcome"] == IGNORED]
    sus = ft.suspicion * mult(diff, "suspicion")
    freebie = ft.freebie * mult(diff, "freebie_asks")
    quiet = min(0.9, ft.quiet * mult(diff, "ghosting") + GHOST_ADD[dial(diff, "ghosting") - 1])
    quit = meter.active(st) and _rng(st, f"quit:{st['turn']}").random() < meter.quit_prob(st)
    if quit and not unlocked_now(results):
        if fl.get("came_back") or _rng(st, f"back:{st['turn']}").random() >= meter.COME_BACK:
            st["mood"] = "gone"
            main = {"move": "leave"}
            why.append(f"went quiet for good ({round(meter.quit_prob(st) * 100)}% chance this turn)")
        else:
            fl["came_back"] = fl["away"] = True
            main = {"move": "ghost"}
            why.append(f"went quiet, comes back later ({round(meter.quit_prob(st) * 100)}% chance this turn)")
    elif (not meter.active(st) and st["patience"] <= 0) or (t.rude and st["patience"] < 30):
        st["mood"] = "gone"
        main = {"move": "leave"}
        why.append("out of patience: he leaves")
    elif moves:
        main = moves.pop(0)
    elif disputed:
        main = {"move": "dispute", "price": disputed[0]["price"], "why": disputed[0]["why"]}
    elif sc.id == "reject_mid_script" and not fl.get("rejected_once") and \
            any(b >= sc.extra["reject_block"] for b in t.blocks):
        fl["rejected_once"] = fl["rejected"] = True
        main = {"move": "reject_block"}
    elif fl.get("claimed_paid") and not fl.get("claim_said"):
        fl["claim_said"] = True
        main = {"move": "claim_paid"}
    elif unlocked:
        main = {"move": "unlock_react", "price": unlocked[0]["price"], "media": unlocked[0]["media"]}
        if sc.id == "upsell_spot" and not fl.get("upsell_turn"):
            fl["upsell_turn"] = st["turn"]
            fl["ready_bonus"] = fl.get("ready_bonus", 0) + 35
            moves.append({"move": "upsell_hint"})
    elif ignored and fl.get("objected") and not fl.get("objection_said"):
        fl["objection_said"] = True
        main = {"move": "object", "price": ignored[0]["price"]}
    elif ignored and ignored[0]["counter"]:
        main = {"move": "haggle", "price": ignored[0]["price"], "counter": ignored[0]["counter"]}
        fl["counter"] = ignored[0]["counter"]
    elif ignored:
        p = r.random()
        if p < freebie:
            main = {"move": "ask_freebie"}
        elif meter.active(st) or p < 0.55 + st["patience"] / 400 - GHOST_SHIFT[dial(diff, "ghosting") - 1]:
            main = {"move": "not_now", "why": ignored[0]["why"]}
        else:
            main = {"move": "ghost"}
            fl["away"] = True
            why.append("ignored the PPV and went quiet (measured 43% go silent)")
    elif any(x["outcome"] == LOCKED and x["new"] for x in results) and sc.id == "ppv_unopened":
        main = {"move": "chat_ignore_ppv"}
    elif sc.id == "quiet_return" and st["turn"] == 3 and not fl.get("quiet_done"):
        fl["quiet_done"] = fl["away"] = True
        main = {"move": "ghost"}
    elif quiet > 0 and not meter.active(st) and not fl.get("quiet_done") and st["turn"] >= 2 \
            and not t.asks_him and r.random() < quiet:
        fl["quiet_done"] = fl["away"] = True
        main = {"move": "ghost"}
    elif st["turn"] - fl.get("tested_turn", -9) > 3 and r.random() < sus:
        fl["tested_turn"] = st["turn"]
        fl["test_open"] = True
        main = {"move": "test_real"}
    elif fl.get("rude"):
        main = {"move": "rude"}
    elif t.free_media and freebie > r.random():
        main = {"move": "ask_freebie"}
    elif t.push and not t.sells and st["readiness"] >= need_ready(st) and st["heat"] >= required_heat(diff):
        main = {"move": "curious"}
    else:
        main = {"move": "chat", "heat": st["heat"]}
    moves.insert(0, main)
    if unlocked and main["move"] != "unlock_react":
        moves.insert(0, {"move": "unlock_react", "price": unlocked[0]["price"], "media": unlocked[0]["media"]})
    st["readiness"] = _readiness(st)
    entry = {"turn": st["turn"], "ids": t.line_ids, "before": before, "after": snapshot(st),
             "moves": moves, "ppv": results, "why": why}
    if meter.active(st):
        entry["bars"] = meter.bars(st)
        entry["why_meter"] = meter.why(st)
    st["log"].append(entry)
    return st, moves


def n_lines(st: dict) -> int:
    return 2 if _rng(st, "lines").random() < cal.MULTI_MESSAGE_TURN else 1
