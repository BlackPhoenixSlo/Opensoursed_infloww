from __future__ import annotations

import logging
import math
import os
import time

log = logging.getLogger("of-relay.training.shadow")

MAX_TURNS = 30
DODGE_MOVES = {"object", "haggle", "not_now", "reject_block", "dispute", "claim_paid", "ask_freebie"}
SIGNAL_MOVES = {"upsell_hint", "curious", "custom_ask", "demand_price"}


def turns_of(lines: list[dict]) -> list[dict]:
    out, cur, fan_run, seen = [], None, [], []
    for ln in lines:
        if ln["side"] == "system":
            continue
        if ln.get("turn", 0) < 0:
            seen.append(ln)
            continue
        if ln["side"] == "trainee":
            if cur is None:
                cur = {"ids": [], "lines": [], "before_fan": list(fan_run), "before_all": list(seen)}
                fan_run = []
            cur["ids"].append(ln["id"])
            cur["lines"].append(ln)
        else:
            if cur is not None:
                out.append(cur)
                cur = None
            fan_run.append(ln)
        seen.append(ln)
    if cur is not None:
        out.append(cur)
    return out


def state_routes(turns: list[dict], log_entries: list[dict]) -> list[dict]:
    by_id = {}
    for e in log_entries:
        for i in e.get("ids") or []:
            by_id[i] = e
    out, prev_moves = [], []
    for k, t in enumerate(turns):
        e = by_id.get(t["ids"][0])
        before = (e or {}).get("before") or {}
        heat, ready = before.get("heat", 1), before.get("readiness", 0)
        names = {m.get("move") for m in prev_moves}
        out.append({"route": route_for(heat, ready, names), "heat": heat, "readiness": ready, "fired": sorted(names),
                    "source": "fan_state"})
        prev_moves = (e or {}).get("moves") or []
    return out


def route_for(heat: int, ready: int, moves: set) -> str:
    if moves & {"complain", "complain_more"}:
        return "make_right"
    if moves & {"test_real", "accuse_fake"}:
        return "ai_dare"
    if moves & DODGE_MOVES:
        return "dodge"
    if moves & SIGNAL_MOVES or (ready >= 60 and heat >= 2):
        return "sell_now"
    if heat <= 1 or ready < 40:
        return "chat"
    return "tease"


HINTS = {
    "make_right": "He's upset. Sort out his problem first: own it, keep it short, and don't sell anything yet.",
    "ai_dare": "He's testing whether you're real. Answer playfully with one specific, personal detail. No selling.",
    "dodge": "He pushed back. Don't drop the price straight away: reassure him or add something, and offer again later.",
    "sell_now": "He's warmed up and ready. Now's the moment: send the PPV, at a price that fits how keen he is.",
    "chat": "He's not warm yet. Ask him something about himself and react to his answer before offering anything.",
    "tease": "He's getting interested. Tease what you could show him, without naming a price yet.",
}


def _thread(lines: list[dict]) -> list[dict]:
    th = []
    for ln in lines:
        txt = (ln["text"] or "")[:400]
        item = {"from": "her" if ln["side"] == "trainee" else "fan", "text": txt,
                "when": str(ln.get("created_at") or "")}
        if ln.get("price_cents"):
            item["ppv"] = f"${ln['price_cents'] // 100} {ln.get('ppv_status') or 'locked'}"
        th.append(item)
    return th[-30:]


def _pending(lines: list[dict]) -> str:
    for ln in reversed(lines):
        if ln["side"] == "trainee" and ln.get("price_cents") and ln.get("ppv_status") != "unlocked":
            return f"locked ${ln['price_cents'] // 100} message: {ln['text'] or ''}".strip()
    return "none"


PURPOSE = "training_shadow"
RESERVE_TOKENS = 8000
RESERVE_MC = math.ceil(RESERVE_TOKENS * 0.042 / 1e6 * 100 * 100)


def _estimate_tokens(st: dict) -> int:
    import json as _json
    chars = len(_json.dumps(st, ensure_ascii=False))
    return max(2000, min(16000, 1500 + chars // 3))


def _mc_for(tokens: int) -> int:
    return math.ceil(tokens * 0.042 / 1e6 * 100 * 100)


async def agency_key(agency_id: str | None) -> str:
    from . import demo
    if not agency_id or demo.on() or os.environ.get("TRAINING_SHADOW", "").strip().lower() == "fan_state":
        return ""
    try:
        import tenant_keys
        from llm_providers import TYPESAFE
        return await tenant_keys.get_key(agency_id, TYPESAFE)
    except Exception:
        return ""


async def jev_routes(turns: list[dict], agency_id: str | None) -> list[dict] | None:
    key = await agency_key(agency_id)
    if not key:
        return None
    import llm_client
    from automations import _router_jev as router
    from automations.full_ai_decide import Facts, decide_turn
    out = []
    for t in turns[:MAX_TURNS]:
        prior = t["before_all"]
        fan_now = [ln["text"] for ln in t["before_fan"] if ln["text"]] or [""]
        older = prior[: len(prior) - len(t["before_fan"])]
        her_last = next((ln["text"] for ln in reversed(older) if ln["side"] == "trainee"), "")
        bought = [ln for ln in older if ln["side"] == "trainee" and ln.get("ppv_status") == "unlocked"]
        st = router.state(fan_now, _thread(older), her_last,
                          f"${bought[-1]['price_cents'] // 100} message" if bought else "none in the last 7 days",
                          _pending(older))
        est_tokens = _estimate_tokens(st)
        est_mc = _mc_for(est_tokens)
        try:
            hold = await llm_client.reserve_external(None, "typesafe", router.MODEL, est_mc, purpose=PURPOSE,
                                                     request={"turn": len(out) + 1, "user_id": agency_id, "est_tokens": est_tokens},
                                                     user_id=agency_id)
        except llm_client.LLMCapExceeded:
            log.info("training shadow: agency %s is at its AI cap; using fan state", agency_id)
            return None
        t0 = time.monotonic()
        try:
            ans = await router.ask(st, None, mode="test", key=key)
        except Exception as e:
            cause = e.__cause__ or e.__context__
            err_text = f"{type(e).__name__} {e} {type(cause).__name__ if cause else ''} {cause or ''}".lower()
            pre_dispatch = (
                any(w in err_text for w in ("connecterror", "connection refused", "name or service", "nodename nor servname", "no api key"))
                and not any(w in err_text for w in ("timeout", "timed out", "read", "reset", "502", "503", "504"))
            )
            billed_mc = 0 if pre_dispatch else est_mc
            await hold.done(billed_mc, tokens_in=None if pre_dispatch else est_tokens, ok=False,
                            error=type(e).__name__, latency_ms=int((time.monotonic() - t0) * 1000))
            log.warning("training shadow: Jev failed (%s); using fan state", type(e).__name__)
            return None
        await hold.done(est_mc, tokens_in=est_tokens, ok=True, latency_ms=int((time.monotonic() - t0) * 1000))
        fired = router.fired(ans.answers, "test")
        pend = _pending(older) != "none"
        d = decide_turn(Facts(fired=fired, intensity=ans.intensity, pending_offer=pend, pending_tease=False,
                              jev_ok=True, open_offer=pend, offer_details=True))
        route = d.route
        if route in ("chat", "sext") and fired & {"declines_buying", "price", "counter_offer"}:
            route = "dodge"
        out.append({"route": route, "heat": d.heat, "row": d.row, "fired": sorted(fired), "source": "jev"})
    return out
