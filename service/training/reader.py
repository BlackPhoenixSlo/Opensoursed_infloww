from __future__ import annotations

import json
import logging
import os

from .features import Turn

log = logging.getLogger("of-relay.training.reader")

MODEL = "deepseek-v4-flash-openrouter"
PURPOSE = "training_reader"
CONTEXT_LINES = 30
PROMPT = (
    "You read an OnlyFans chat between a creator (CREATOR) and a fan (FAN). For EACH numbered creator turn marked "
    "[creator turn n], return facts about that turn only, judged from what was actually said up to it. Lines marked "
    "(earlier) are context only. Return JSON only: {\"turns\":[{\"turn\":n,"
    "\"answered_his_question\":true|false|null,\"asked_about_him\":bool,\"acknowledged_feelings\":bool,"
    "\"warmth\":0-3,\"flirt\":0-3,\"matched_his_energy\":bool,\"pushed_sale\":bool,\"named_price\":bool,"
    "\"repeated_herself\":bool,\"sounds_scripted\":bool,\"ignored_him\":bool}]}. "
    "answered_his_question is null when his last message asked nothing.")


def enabled() -> bool:
    from . import agency, demo
    if demo.on() or os.environ.get("TRAINING_READER", "").strip().lower() == "off":
        return False
    return bool(agency.current())


def _line(ln: dict) -> str:
    who = "CREATOR" if ln["side"] == "trainee" else "FAN"
    txt = ln.get("text") or ""
    if ln.get("price_cents"):
        txt = f"{txt} [LOCKED ${ln['price_cents'] // 100}]".strip()
    return f"{who}: {txt}"


async def read(history: list[dict], new: list[dict], *, redact_prompt: bool = False) -> dict | None:
    if not enabled():
        return None
    from . import agency
    import llm_client
    earlier = [f"(earlier) {_line(ln)}" for ln in history[-CONTEXT_LINES:] if ln["side"] in ("trainee", "fan")]
    text = "\n".join(earlier + ["[creator turn 1]"] + [_line(ln) for ln in new])
    try:
        r = await llm_client.chat(model=MODEL, purpose=PURPOSE, account_id=None, user_id=agency.current(),
                                  messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
                                  response_format={"type": "json_object"}, temperature=0.0, timeout_s=20, max_attempts=1,
                                  redact_prompt=redact_prompt)
        turns = json.loads(r.content or "{}").get("turns") or []
        got = next((t for t in turns if isinstance(t, dict) and t.get("turn") in (1, "1")), None)
        return got if isinstance(got, dict) else None
    except Exception as e:
        log.warning("training reader failed (%s); word lists used", type(e).__name__)
        return None


def facts_from_turn(t: Turn) -> dict:
    return {"answered_his_question": True if t.answers_him else None, "asked_about_him": t.asks_him,
            "acknowledged_feelings": t.apology, "warmth": min(3, t.warmth), "flirt": min(3, t.explicit),
            "matched_his_energy": False, "pushed_sale": bool(t.push or t.ppvs), "named_price": t.price_answer,
            "repeated_herself": bool(t.repeats), "sounds_scripted": bool(t.formal), "ignored_him": False}


def merge(t: Turn, facts: dict) -> Turn:
    t.asks_him = bool(facts.get("asked_about_him"))
    t.answers_him = facts.get("answered_his_question") is True
    t.warmth = min(3, max(0, int(facts.get("warmth") or 0)))
    t.explicit = max(t.explicit, min(3, max(0, int(facts.get("flirt") or 0))))
    if facts.get("repeated_herself"):
        t.repeats = max(t.repeats, 1)
    if facts.get("sounds_scripted"):
        t.formal = max(t.formal, 1)
    return t
