from __future__ import annotations

import logging

log = logging.getLogger("of-relay.training.coach")

MODEL = "kimi-k3"
FALLBACK = "deepseek-v4-flash-openrouter"
PURPOSE = "training_coach"
MAX_DROPS = 3


def _entries(st: dict) -> list[dict]:
    return [e for e in st.get("log") or [] if e.get("bars")]


def line_point(e: dict) -> dict:
    b, ready = e["bars"], (e.get("after") or {}).get("readiness")
    return {"turn": e["turn"], "mood": b["mood"], "ready": b.get("ready"), "staying": b.get("staying"),
            "desire": b.get("desire"), "trust": b.get("trust"), "chance": b.get("chance", ready)}


def mood_line(st: dict) -> list[dict]:
    return [line_point(e) for e in _entries(st)]


def _moved(before: dict, after: dict, n: int = 3) -> list[dict]:
    from .meter import moved
    return moved(before, after, n)


def turning_points(st: dict, lines: list[dict]) -> list[dict]:
    es = _entries(st)
    if len(es) < 2:
        return []
    by_id = {ln["id"]: ln for ln in lines}
    fan_by_turn: dict[int, list[str]] = {}
    for ln in lines:
        if ln["side"] == "fan" and ln.get("turn"):
            fan_by_turn.setdefault(ln["turn"], []).append(ln["text"] or "")
    steps = []
    for prev, cur in zip(es, es[1:]):
        r0, r1 = (prev.get("after") or {}).get("readiness") or 0, (cur.get("after") or {}).get("readiness") or 0
        from .meter import keep
        c0, c1 = keep(prev["bars"]), keep(cur["bars"])
        steps.append((r1 - r0 + (c1 - c0) / 4, prev, cur))
    drops = sorted([x for x in steps if x[0] < -4], key=lambda x: x[0])[:MAX_DROPS]
    rises = sorted([x for x in steps if x[0] > 4], key=lambda x: -x[0])[:1]
    out = []
    for kind, (delta, prev, cur) in [("drop", d) for d in drops] + [("rise", r) for r in rises]:
        ids = [i for i in cur.get("ids") or [] if i in by_id]
        from .catalog import min_ready
        out.append({
            "kind": kind, "turn": cur["turn"], "change": round(delta, 1), "message_ids": ids,
            "ready_before": (prev.get("after") or {}).get("readiness"),
            "need": min_ready(st.get("difficulty") or {}, meter_on=True),
            "her": [by_id[i]["text"] for i in ids if by_id[i]["text"]],
            "his_before": fan_by_turn.get(prev["turn"], []),
            "his_after": fan_by_turn.get(cur["turn"], []),
            "mood_before": prev["bars"]["mood"], "mood_after": cur["bars"]["mood"],
            "reasons": _moved(prev.get("why_meter") or {}, cur.get("why_meter") or {}),
        })
    return sorted(out, key=lambda p: p["turn"])


def real_compare(st: dict, earned_cents: int) -> dict | None:
    real = (st.get("custom_scenario") or {}).get("real")
    if not real:
        return None
    c, o = real.get("card") or {}, real.get("outcome") or {}
    return {"type": real.get("type"), "bought_sets": o.get("bought_sets", 0), "spent_cents": o.get("spent_cents", 0),
            "ended": o.get("ended") or "", "what_made_him_buy": c.get("what_made_him_buy") or "",
            "what_stopped_him": c.get("what_stopped_him") or "", "how_it_ended": c.get("how_it_ended") or "",
            "lesson": c.get("lesson") or "", "you_cents": earned_cents,
            "beat": earned_cents > (o.get("spent_cents", 0) or 0)}


async def better_reply(st: dict, persona: dict, lines: list[dict], point: dict, *, redact_prompt: bool = False) -> str | None:
    from . import agency, demo
    if demo.on() or not agency.current():
        return None
    import llm_client
    upto = min(point["message_ids"]) if point["message_ids"] else None
    context = [ln for ln in lines if ln["side"] in ("trainee", "fan") and (upto is None or ln["id"] < upto)][-12:]
    chat = "\n".join(f"{'HER' if ln['side'] == 'trainee' else 'HIM'}: {ln['text'] or '[locked set ' + str((ln.get('price_cents') or 0) // 100) + '$]'}"
                     for ln in context)
    real = (st.get("custom_scenario") or {}).get("real") or {}
    card = real.get("card") or {}
    who = f"He is: {'; '.join(card.get('who_he_is') or [])}. He wants: {card.get('what_he_wants') or ''}." if card else ""
    from .meter import FACTS  # noqa: F401  (the reasons are the meter's terms)
    reasons = ", ".join(r["key"].replace("_", " ") for r in point["reasons"]) or "he cooled"
    ready, need = point.get("ready_before"), point.get("need")
    if ready is not None and need is not None and ready >= need:
        aim = (f"He WAS ready to buy ({ready}/100). The right move was a warm line that leads into offering him a "
               "locked set, not a pushy pitch in words. Write that line, then a last line exactly '[send a set]'.")
    else:
        aim = "He was NOT ready to buy yet. Keep it about him: warm, curious, no selling."
    sys = (f"You coach OnlyFans chatters. The chatter writes as the creator '{persona.get('name')}' ({persona.get('bio') or ''}). "
           f"Casual texting: short, lowercase is fine, an emoji now and then, never salesy, never robotic. {who}\n"
           "Below is the chat up to this moment, then what the chatter actually sent, which made the fan cool off "
           f"(signals: {reasons}). {aim} Write the reply she should have sent instead: 1 or 2 short messages, in her "
           "voice. Reply with the messages only, one per line.")
    user = f"CHAT SO FAR:\n{chat or '(start)'}\n\nWHAT SHE SENT:\n" + "\n".join(point["her"] or ["(a locked set)"])
    for model in (MODEL, FALLBACK):
        try:
            r = await llm_client.chat(model=model, purpose=PURPOSE, account_id=None, user_id=agency.current(),
                                      messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
                                      temperature=0.6, timeout_s=30, max_attempts=1, redact_prompt=redact_prompt)
            text = (r.content or "").strip()
            if text:
                return "\n".join(x.strip() for x in text.splitlines() if x.strip())[:400]
        except Exception as e:
            log.warning("training coach reply failed on %s (%s)", model, type(e).__name__)
    return None


async def build(st: dict, persona: dict, lines: list[dict], earned_cents: int) -> dict | None:
    from . import meter
    if not meter.active(st):
        return None
    points = turning_points(st, lines)
    for p in points:
        if p["kind"] == "drop":
            p["better"] = await better_reply(st, persona, lines, p)
    return {"mood_line": mood_line(st), "turning_points": points, "real": real_compare(st, earned_cents),
            "money": {"you_cents": earned_cents, "budget_cents": st.get("budget", 0)}}
