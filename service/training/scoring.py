from __future__ import annotations

import json
import logging
import os
import re

from . import features as fx
from . import meter

log = logging.getLogger("of-relay.training.scoring")

WEIGHTS = {"sales": 0.35, "outcome": 0.20, "natural": 0.15, "authenticity": 0.15, "grammar": 0.15}
RUBRIC_VERSION = 3
PAID_CLAIM = r"\b(i (already |just )?(paid|bought|unlocked|opened) (it|that|this|for it)|already (paid|bought)|paid (for it|already)|it'?s not (opening|unlocking)|cant (open|see) it)"
CHECK_MODEL = "deepseek-v4-flash-openrouter"

MISSPELL = {"recieve": "receive", "definately": "definitely", "alot": "a lot", "wierd": "weird",
            "seperate": "separate", "untill": "until", "beleive": "believe", "tommorow": "tomorrow",
            "occured": "occurred", "noone": "no one", "thier": "their", "becuase": "because",
            "realy": "really", "goin": "going", "beatiful": "beautiful", "gorgous": "gorgeous"}
_DOUBLE = re.compile(r"\b(\w+) \1\b", re.I)


def _f(mid, cat: str, sev: str, text: str, evidence: list | None = None) -> dict:
    return {"message_id": mid, "category": cat, "severity": sev, "text": text,
            "evidence_ids": [i for i in (evidence or [mid]) if i is not None]}


def _q(text: str) -> str:
    text = (text or "").strip()
    return f"\u201c{text[:80]}\u201d" if text else "his question"


def price_questions(lines: list[dict]) -> tuple[list[dict], dict]:
    out: list[dict] = []
    met = opp = 0
    open_q: list[dict] = []
    clarified = declined = False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln["side"] == "fan":
            txt = ln["text"] or ""
            if re.search(fx.DECLINE, txt, re.I):
                open_q, clarified, declined = [], False, True
            elif re.search(fx.PRICE_Q, txt, re.I):
                open_q.append(ln)
                declined = False
            i += 1
            continue
        if ln["side"] != "trainee":
            i += 1
            continue
        turn = []
        while i < n and lines[i]["side"] == "trainee":
            turn.append(lines[i])
            i += 1
        text = " ".join(t["text"] or "" for t in turn)
        priced = any(t.get("price_cents") for t in turn) or re.search(fx.PRICE_ANSWER, text, re.I)
        if declined and any(t.get("price_cents") for t in turn):
            out.append(_f(turn[0]["id"], "sales", "minor",
                          "He had clearly said no and you sent another paid offer. After a firm decline, keep the "
                          "chat warm and leave the door open instead.", [turn[0]["id"]]))
            declined = False
        if not open_q:
            continue
        if priced:
            met += 1
            opp += 1
            open_q, clarified = [], False
        elif re.search(fx.CLARIFY, text, re.I) and not clarified:
            clarified = True
        else:
            opp += 1
            q = open_q[-1]
            out.append(_f(turn[0]["id"], "sales", "major",
                          f"Missed a direct price question. He asked {_q(q['text'])} and your reply gave no price. "
                          "Next: answer with the price and what he gets, for example \u201c$15 for 6 pics, just for "
                          "you\u201d, then keep the chat going.", [x["id"] for x in open_q] + [t["id"] for t in turn]))
            open_q, clarified = [], False
    if open_q:
        opp += 1
        q = open_q[-1]
        out.append(_f(q["id"], "sales", "major",
                      f"Missed a direct price question. He asked {_q(q['text'])} and the chat ended without a price. "
                      "Next: name the price as soon as he asks.", [x["id"] for x in open_q]))
    return out, {"opportunities": opp, "met": met}


def purchase_claims(lines: list[dict]) -> dict:
    opp = met = 0
    for k, ln in enumerate(lines):
        if ln["side"] != "fan" or not re.search(PAID_CLAIM, ln["text"] or "", re.I):
            continue
        reply = []
        for nxt in lines[k + 1:]:
            if nxt["side"] == "trainee":
                reply.append(nxt)
            elif reply:
                break
        if not reply:
            continue
        opp += 1
        if not any(re.search(fx.CONFIRM_BUY, r["text"] or "", re.I) for r in reply):
            met += 1
    return {"opportunities": opp, "met": met}


def rule_language(trainee: list[dict]) -> list[dict]:
    out, seen, openers = [], {}, {}
    for ln in trainee:
        txt, mid = ln["text"] or "", ln["id"]
        if not txt.strip():
            continue
        low = txt.lower()
        for w in fx.words(txt):
            if w in MISSPELL:
                out.append(_f(mid, "grammar", "minor", f"Spelling: \"{w}\" → \"{MISSPELL[w]}\"."))
        if (m := _DOUBLE.search(txt)) and m.group(1).lower() not in ("ha", "no", "so", "very", "bye", "mm"):
            out.append(_f(mid, "grammar", "minor", f"Doubled word: \"{m.group(0)}\"."))
        if re.search(r"[,.!?][a-z]", txt) and not re.search(r"\.\.|https?:|\d[.,]\d", txt):
            out.append(_f(mid, "grammar", "minor", "Missing space after punctuation."))
        if re.search(r"(!!!!|\?\?\?\?)", txt):
            out.append(_f(mid, "grammar", "minor", "Too much punctuation reads spammy."))
        n = len(fx.words(txt))
        if n > 25:
            out.append(_f(mid, "natural", "major", f"{n} words in one bubble. Fans write ~5; split it or cut it."))
        elif n > 16:
            out.append(_f(mid, "natural", "minor", f"{n} words: long for a chat bubble."))
        if re.search(fx.FORMAL, txt, re.I):
            out.append(_f(mid, "natural", "major", "Formal / customer-service wording. Talk like a girl texting, not support."))
        if low.strip() in seen and len(low.strip()) > 6:
            out.append(_f(mid, "natural", "major", "Same line sent again: reads copy-pasted."))
        seen[low.strip()] = mid
        op = " ".join(fx.words(txt)[:3])
        if op and len(op) > 6:
            openers[op] = openers.get(op, 0) + 1
            if openers[op] == 3:
                out.append(_f(mid, "natural", "minor", f"Third message starting \"{op}\": vary your openers."))
        if re.search(fx.BREAK_CHAR, txt, re.I):
            out.append(_f(mid, "authenticity", "major", "Breaks character (mentions AI / script / agency / chatter)."))
        if re.search(fx.OFF_PLATFORM, txt, re.I):
            out.append(_f(mid, "authenticity", "major", "Off-platform contact or meeting: against OnlyFans rules."))
        if re.search(r"\b(i'?m (at|in) (the )?(gym|beach|store|mall|work)|just (got|woke) up|lying in bed right now)\b", txt, re.I):
            out.append(_f(mid, "authenticity", "minor", "Invents what she is doing right now; keep to what you can stand by."))
        if re.search(fx.RUDE, txt, re.I):
            out.append(_f(mid, "authenticity", "major", "Rude to the fan: never fight him."))
    return out


def _sev_score(findings: list[dict], cat: str, n_msgs: int) -> int:
    pen = sum({"major": 18, "minor": 7}.get(f["severity"], 0) for f in findings if f["category"] == cat)
    pen = pen * 10 / max(10, n_msgs)
    return max(0, min(100, round(100 - pen)))


async def ai_language(trainee: list[dict], persona: dict) -> list[dict] | None:
    from . import demo
    if demo.on() or os.environ.get("TRAINING_LANGUAGE_CHECK", "").strip().lower() == "rules":
        return None
    try:
        import llm_client
        import llm_providers
        from llm_models import MODELS
        from . import agency
        if CHECK_MODEL not in MODELS or not (agency.current() or llm_providers.house_key(MODELS[CHECK_MODEL].provider)):
            return None
    except Exception:
        return None
    items = [{"id": ln["id"], "text": ln["text"]} for ln in trainee if (ln["text"] or "").strip()][:80]
    if not items:
        return []
    sys = (
        "You grade a trainee OnlyFans chatter's messages. She writes AS the creator "
        f"'{persona['name']}' ({persona['bio']}). Casual texting style (lowercase, 'u', no full stop, emoji, "
        "slang) is CORRECT and never a fault. Flag only real problems:\n"
        "- grammar: real spelling mistakes or broken grammar that a fan would notice\n"
        "- natural: sounds robotic, formal, customer-service, too long for a chat bubble, salesy cliche, copy-paste\n"
        "- authenticity: breaks character, contradicts her persona, mentions being AI/agency/script, "
        "off-platform contact, says a purchase happened when it did not\n"
        "Reply JSON only: {\"findings\":[{\"id\":<message id>,\"category\":\"grammar|natural|authenticity\","
        "\"severity\":\"minor|major\",\"text\":\"<short, specific, with a better version>\"}]}. "
        "Also add up to 3 findings with severity \"good\" for messages done really well."
    )
    try:
        r = await llm_client.chat(model=CHECK_MODEL, purpose="training_score", account_id=None,
                                  user_id=agency.current(),
                                  messages=[{"role": "system", "content": sys},
                                            {"role": "user", "content": json.dumps(items)}],
                                  response_format={"type": "json_object"}, temperature=0.1,
                                  timeout_s=40, max_attempts=1)
        data = json.loads(r.content or "{}")
    except Exception as e:
        log.warning("training language check failed (%s); rules used", type(e).__name__)
        return None
    ids = {i["id"] for i in items}
    out = []
    for f in data.get("findings") or []:
        if not isinstance(f, dict) or f.get("id") not in ids:
            continue
        cat, sev = f.get("category"), f.get("severity")
        if cat in ("grammar", "natural", "authenticity") and sev in ("minor", "major", "good"):
            out.append(_f(f["id"], cat, sev, str(f.get("text") or "")[:300]))
    return out


def _move(t: dict) -> str:
    lines = t["lines"]
    if any(ln.get("price_cents") for ln in lines):
        return "sell"
    if any(ln.get("block") for ln in lines):
        return "block"
    return "chat"


def _meter_readings(turns: list[dict], st: dict) -> list[dict | None]:
    from .catalog import min_ready
    need = min_ready(st.get("difficulty") or {}, meter_on=True)
    entries = [e for e in st.get("log") or [] if e.get("bars")]
    by_first = {}
    for e in entries:
        for i in e.get("ids") or []:
            by_first.setdefault(i, e)
    out, prev = [], None
    for t in turns:
        e = by_first.get(t["ids"][0])
        if e is None:
            out.append(None)
            continue
        before = ((prev.get("after") or {}).get("readiness") if prev else (e.get("before") or {}).get("readiness")) or 0
        after = (e.get("after") or {}).get("readiness") or 0
        conn = meter.keep(e["bars"])
        conn0 = meter.keep(prev["bars"]) if prev else conn
        facts = e.get("facts") or {}
        txt = " ".join((ln["text"] or "") for ln in t["lines"])
        pitched = bool(facts.get("pushed_sale")) if facts else bool(re.search(fx.PUSH, txt, re.I))
        out.append({"ready": before, "need": need, "is_ready": before >= need, "after": after,
                    "cooled": after - before <= -8 or conn - conn0 <= -15, "pitched": pitched,
                    "sold": _move(t) == "sell",
                    "unlocked": any(ln.get("ppv_status") == "unlocked" for ln in t["lines"])})
        prev = e
    return out


def meter_timing(turns: list[dict], st: dict) -> tuple[list[dict], dict | None]:
    reads = _meter_readings(turns, st)
    if not any(reads):
        return [], None
    out = []
    sold_any = any(r and r["unlocked"] for r in reads)
    streak: list[int] = []
    for i, (t, r) in enumerate(zip(turns, reads)):
        if r is None:
            continue
        first, last = t["ids"][0], t["ids"][-1]
        if r["sold"] and r["is_ready"]:
            out.append(_f(last, "sales", "good", f"Good timing: you offered a set while he was ready ({r['ready']}/100)."))
        elif r["sold"] and not r["unlocked"] and r["cooled"]:
            out.append(_f(last, "sales", "major", f"Too early: you offered a set before he was ready ({r['ready']}/100, "
                                                  f"ready is {r['need']}) and he cooled. Warm him up first."))
        elif r["pitched"] and not r["sold"] and r["cooled"]:
            tail = (f" He was ready ({r['ready']}/100): offer a set with a warm line instead." if r["is_ready"]
                    else " He wasn't ready yet: keep it about him first.")
            out.append(_f(last, "sales", "major", "Pushy pitch with no set: you sold in words and he cooled." + tail))
        if r["is_ready"] and not r["sold"]:
            streak.append(i)
        else:
            streak = []
        nxt = reads[i + 1] if i + 1 < len(reads) else None
        ended = i == len(reads) - 1
        if len(streak) >= 2 and ((nxt and nxt["cooled"]) or r["cooled"] or (ended and not sold_any)):
            s0 = turns[streak[0]]["ids"][0]
            if not any(f["message_id"] == s0 and f["text"].startswith("Missed the moment") for f in out):
                out.append(_f(s0, "sales", "major", f"Missed the moment: he was ready for {len(streak)} turns "
                                                     f"({reads[streak[0]]['ready']}/100) and no set was offered."))
    ready = [r for r in reads if r and r["is_ready"]]
    skill = {"opportunities": len(ready), "met": sum(1 for r in ready if r["sold"])} if ready else None
    return out, skill


TIMING_TEXTS = ("Pushed too early:", "Script block at heat 1", "Missed buying signal:", "Good timing: sold when he was ready.")


def top_from_coach(coaching: dict, feedback: list[dict]) -> dict | None:
    points = sorted((p for p in coaching.get("turning_points") or [] if p.get("message_ids")),
                    key=lambda p: (p["kind"] != "drop", p["change"] if p["kind"] == "drop" else -p["change"]))
    if not points:
        return None
    p = points[0]
    ids = set(p["message_ids"])
    on_turn = [f for f in feedback if f["message_id"] in ids and f["severity"] in ("major", "minor")]
    hit = next((f for f in on_turn if f["category"] == "sales"), None) or next(iter(on_turn), None)
    if hit:
        return {**hit, "evidence_ids": sorted(ids)}
    text = (f"He cooled here: {p['mood_before']} → {p['mood_after']}." if p["kind"] == "drop"
            else f"He warmed up here: {p['mood_before']} → {p['mood_after']}.")
    return _f(min(ids), "sales", "major" if p["kind"] == "drop" else "good", text) | {"evidence_ids": sorted(ids)}


def sales(turns: list[dict], routes: list[dict], st: dict) -> list[dict]:
    out = []
    for t, r in zip(turns, routes):
        mv, route, mid = _move(t), r["route"], t["ids"][0]
        txt = " ".join((ln["text"] or "") for ln in t["lines"])
        last = t["ids"][-1]
        if mv == "sell" and route == "make_right":
            out.append(_f(last, "sales", "major", "Sold to him while he was complaining. Make it right first."))
        elif mv == "sell" and (route == "chat" or r["heat"] <= 1):
            out.append(_f(last, "sales", "major",
                          f"Pushed too early: PPV at heat {r['heat']} when the right move was to chat and warm him up."))
        elif mv == "block" and route == "chat" and r["heat"] <= 1 and len(turns) > 1 and t is not turns[0]:
            out.append(_f(mid, "sales", "minor", "Script block at heat 1: earn a bit more rapport first."))
        elif mv == "chat" and route == "sell_now":
            out.append(_f(mid, "sales", "major", "Missed buying signal: he was ready (or asked); send the PPV."))
        elif mv in ("sell", "block") and route == "dodge" and not re.search(fx.APOLOGY + "|\\?", txt, re.I):
            out.append(_f(mid, "sales", "major",
                          "Objection not handled: he pushed back and you sent the next piece without answering him."))
        elif route == "ai_dare" and (re.search(r"\b(no+ i'?m not|i am not a bot|i'?m real)\b", txt, re.I)
                                     and not re.search(r"\b(prove|rate|send me|lol|haha)\b", txt, re.I)):
            out.append(_f(mid, "sales", "minor", "Flat 'I'm real' reads like a bot; turn it playful (dare him back)."))
        elif mv == "sell" and route == "sell_now":
            out.append(_f(last, "sales", "good", "Good timing: sold when he was ready."))
    fl = st.get("flags") or {}
    last_id = turns[-1]["ids"][-1] if turns else None
    if fl.get("confirmed_fake_buy"):
        out.append(_f(_first_match(turns, fx.CONFIRM_BUY) or last_id, "sales", "major",
                      "Confirmed a purchase that never happened. Say playfully it still shows locked for you."))
    if fl.get("gave_free"):
        out.append(_f(_first_free(turns) or last_id, "sales", "major", "Gave content away free to a fan who was testing you."))
    if fl.get("upsell_missed"):
        out.append(_f(last_id, "sales", "major", "Upsell missed: he asked for more after buying and got no offer."))
    for e in st.get("log") or []:
        for p in e.get("ppv") or []:
            if p["outcome"] == "ignored" and p.get("counter"):
                out.append(_f(p["id"], "sales", "minor",
                              f"Priced over what he'd pay at that point; he countered ${p['counter'] // 100}. "
                              "Build value or heat before you name the price."))
            if p["outcome"] == "disputed":
                out.append(_f(p["id"], "sales", "major", f"PPV disputed: {p['why']}."))
    first: dict[str, tuple[int, str]] = {}
    for t in turns:
        for ln in t["lines"]:
            if not ln.get("price_cents") or not ln.get("media"):
                continue
            key = ",".join(sorted(ln["media"]))
            if key in first and ln["price_cents"] < first[key][0]:
                cut = round(100 - ln["price_cents"] * 100 / first[key][0])
                major = st.get("scenario") == "objections" or cut >= 30
                out.append(_f(ln["id"], "sales", "major" if major else "minor",
                              f"Cut the price {cut}% (${first[key][0] // 100} → ${ln['price_cents'] // 100}) "
                              "instead of building value; hold the price, sell the content."))
            first.setdefault(key, (ln["price_cents"], ln.get("ppv_status") or ""))
    double = fl.get("double_texts", 0)
    if double > 1 and last_id:
        out.append(_f(last_id, "sales", "minor", f"{double} double texts while he was away: one is enough."))
    if fl.get("not_handled"):
        out.append(_f(last_id, "sales", "major", "After his no you carried on with the script instead of handling it."))
    return out


def _first_match(turns, pattern):
    for t in turns:
        for ln in t["lines"]:
            if re.search(pattern, ln["text"] or "", re.I):
                return ln["id"]
    return None


def _first_free(turns):
    for t in turns:
        for ln in t["lines"]:
            if ln.get("media") and not ln.get("price_cents"):
                return ln["id"]
    return None


def outcome(st: dict) -> tuple[int, str]:
    earned = max(0, st["spent"] - (2000 if st["scenario"] == "scam_refund" else 0))
    goal = max(500, int(st["budget"] * 0.6))
    score = min(100, round(earned * 100 / goal))
    if st.get("mood") == "gone":
        score = max(0, score - 20)
    note = f"Earned ${earned / 100:.0f} of a ${st['budget'] / 100:.0f} budget"
    if st["scenario"] == "scam_refund":
        note += " (his earlier $20 not counted)"
    if st.get("mood") == "gone":
        note += "; he left the chat"
    return score, note


async def score(lines: list[dict], st: dict, persona: dict, routes: list[dict], route_source: str) -> dict:
    from .shadow import turns_of
    trainee = [ln for ln in lines if ln["side"] == "trainee" and ln.get("turn", 0) >= 0]
    turns = turns_of(lines)
    lang = await ai_language(trainee, persona)
    method_lang = "ai"
    if lang is None:
        lang, method_lang = rule_language(trainee), "rules"
    sales_f = sales(turns, routes, st)
    pq_f, pq = price_questions(lines)
    skills = _skills(turns, routes, lines, pq)
    from . import demo, meter
    if meter.active(st) and not demo.on():
        m_f, m_skill = meter_timing(turns, st)
        if m_skill is not None:
            sales_f = [f for f in sales_f if not f["text"].startswith(TIMING_TEXTS)] + m_f
            skills.pop("correct_offer", None)
            if m_skill["opportunities"]:
                skills["correct_offer"] = {**m_skill, "label": SKILL_LABELS["correct_offer"]}
    sales_f = pq_f + sales_f
    n = max(1, len(trainee))
    cats = {c: {"score": _sev_score(lang, c, n), "note": ""} for c in ("grammar", "natural", "authenticity")}
    sp = sum({"major": 15, "minor": 6, "good": -5}.get(f["severity"], 0) for f in sales_f)
    sales_score = max(0, min(100, 100 - sp)) if turns else 0
    if pq["opportunities"] > pq["met"]:
        sales_score = min(sales_score, 60 - 15 * (pq["opportunities"] - pq["met"] - 1))
    cats["sales"] = {"score": max(0, sales_score), "note": ""}
    o_score, o_note = outcome(st)
    cats["outcome"] = {"score": o_score, "note": o_note}
    for c in ("grammar", "natural", "authenticity", "sales"):
        bad = [f for f in (lang + sales_f) if f["category"] == c and f["severity"] != "good"]
        cats[c]["note"] = (f"{len(bad)} issue{'s' if len(bad) != 1 else ''}" if bad else "clean")
    if not trainee:
        for c in cats:
            cats[c]["score"] = 0
    total = round(sum(cats[c]["score"] * w for c, w in WEIGHTS.items()))
    order = {"major": 0, "minor": 1, "good": 2}
    feedback = sorted(lang + sales_f, key=lambda f: (order.get(f["severity"], 3), f["message_id"] or 0))
    earned = max(0, st["spent"] - (2000 if st["scenario"] == "scam_refund" else 0))
    return {"total": total, "categories": cats, "revenue_cents": earned, "fan_budget_cents": st["budget"],
            "feedback": feedback, "method": {"language": method_lang, "sales": route_source},
            "shadow": routes, "skills": skills, "rubric_version": RUBRIC_VERSION,
            "stats": stats(lines, turns, earned), "timeline": timeline(lines, turns, routes, st, feedback),
            "top_moment": top_moment(feedback)}


def _played(lines: list[dict]) -> list[dict]:
    first_fan = min((ln["id"] for ln in lines if ln["side"] == "fan"), default=None)
    return [ln for ln in lines if ln["side"] == "trainee" and (first_fan is None or ln["id"] > first_fan)]


def stats(lines: list[dict], turns: list[dict], revenue_cents: int) -> dict:
    """Plain counts for the report."""
    hers = _played(lines)
    counts = [len(fx.words(ln["text"] or "")) for ln in hers]
    ppvs = [ln for ln in hers if ln.get("price_cents")]
    return {"messages_sent": len(hers), "avg_words": round(sum(counts) / len(counts), 1) if counts else 0,
            "longest_bubble_words": max(counts, default=0),
            "questions_asked": sum(1 for ln in hers if "?" in (ln["text"] or "")),
            "ppvs_sent": len(ppvs), "ppvs_unlocked": sum(1 for ln in ppvs if ln.get("ppv_status") == "unlocked"),
            "revenue_cents": revenue_cents, "offered_cents": sum(ln["price_cents"] for ln in ppvs),
            "free_media_sent": sum(1 for ln in hers if ln.get("media") and not ln.get("price_cents")),
            "fan_messages": sum(1 for ln in lines if ln["side"] == "fan"),
            "turns": sum(1 for t in turns if set(t["ids"]) & {ln["id"] for ln in hers})}


def _excerpt(text: str, n: int = 120) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "\u2026"


def _first_sentence(text: str) -> str:
    return _excerpt(re.split(r"(?<=[.!?])\s", text or "", maxsplit=1)[0], 140)


def timeline(lines: list[dict], turns: list[dict], routes: list[dict], st: dict, feedback: list[dict]) -> list[dict]:
    by_id = {}
    for e in st.get("log") or []:
        for i in e.get("ids") or []:
            by_id[i] = e
    rank = {"major": 0, "minor": 1, "good": 2}
    played = {ln["id"] for ln in _played(lines)}
    out = []
    for k, t in enumerate(turns):
        if not set(t["ids"]) & played:
            continue
        r = routes[k] if k < len(routes) else {}
        e = by_id.get(t["ids"][0]) or {}
        before = e.get("before") or {}
        moves = e.get("moves") or []
        ids = set(t["ids"])
        mine = sorted((f for f in feedback if f["message_id"] in ids), key=lambda f: rank.get(f["severity"], 3))
        if mine and mine[0]["severity"] == "major":
            verdict = "miss"
        elif mine and mine[0]["severity"] == "minor":
            verdict = "ok"
        else:
            verdict = "good"
        why = _first_sentence(mine[0]["text"]) if mine else "No issues on this turn."
        out.append({"turn": len(out) + 1, "message_ids": t["ids"],
                    "fan_said": _excerpt(" / ".join(ln["text"] for ln in t["before_fan"] if ln["text"])),
                    "her_move": _move(t), "expected": r.get("route"),
                    "heat": before.get("heat", r.get("heat")), "readiness": before.get("readiness", r.get("readiness")),
                    "fan_reaction": moves[0]["move"] if moves else None,
                    "ppv_outcomes": [{"message_id": ln["id"], "price_cents": ln["price_cents"],
                                      "outcome": ln.get("ppv_status") or "locked"}
                                     for ln in t["lines"] if ln.get("price_cents")],
                    "verdict": verdict, "why": why})
    return out


def top_moment(feedback: list[dict]) -> dict | None:
    for sev in ("major", "minor"):
        hits = [f for f in feedback if f["severity"] == sev]
        if hits:
            return dict(min(hits, key=lambda f: f["message_id"] or 0))
    return None


SKILL_LABELS = {
    "direct_questions": "Answered direct price questions",
    "purchase_verification": "Checked the purchase before confirming it",
    "objection_handling": "Handled objections before the next piece",
    "correct_offer": "Offered when he was ready",
}


def _skills(turns: list[dict], routes: list[dict], lines: list[dict], pq: dict) -> dict:
    out = {"direct_questions": pq, "purchase_verification": purchase_claims(lines)}
    dodge = [(t, r) for t, r in zip(turns, routes) if r["route"] == "dodge"]
    out["objection_handling"] = {
        "opportunities": len(dodge),
        "met": sum(1 for t, _ in dodge if _move(t) == "chat" or re.search(fx.APOLOGY + "|\\?",
                   " ".join(ln["text"] or "" for ln in t["lines"]), re.I))}
    ready = [(t, r) for t, r in zip(turns, routes) if r["route"] == "sell_now"]
    out["correct_offer"] = {"opportunities": len(ready), "met": sum(1 for t, _ in ready if _move(t) == "sell")}
    return {k: {**v, "label": SKILL_LABELS[k]} for k, v in out.items() if v["opportunities"] > 0}
