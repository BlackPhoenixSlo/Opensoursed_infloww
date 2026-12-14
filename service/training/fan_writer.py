from __future__ import annotations

import logging
import os
import random
import re
import time

from . import calibration as cal
from .catalog import fan_of, scenario_of
from . import realfan
from .practice import VAULT

log = logging.getLogger("of-relay.training.fan_writer")

WRITERS = ["euryale-v2.3-deepinfra", "deepseek-v4-flash-openrouter", "kimi-k3"]
PURPOSE = "training_fan"
DEADLINE_S = 20.0

_NOTE = {v["id"]: v["note"] for v in VAULT}

MOVES: dict[str, tuple[str, tuple[str, ...]]] = {
    "greet": ("Open the chat: a short hello, maybe a compliment on her pics.",
              ("hey gorgeous", "hey whats up", "hi mia 😍", "saw ur pics.. wow", "heyy")),
    "custom_ask": ("Ask her for a custom video made just for you and ask how much it costs.",
                   ("hey do u do customs?", "how much for a custom vid of u", "u take requests? how much")),
    "complain": ("You bought a set from her earlier and feel ripped off. Say it was a scam, ask for a refund. Be angry but short.",
                 ("that set i bought was a scam", "i want a refund for that", "paid $20 for that?? scam")),
    "complain_more": ("You are still upset about the set you paid for. Do not calm down yet. If she tried to sell you more, be outraged.",
                      ("ur not listening", "so ur just gonna ignore it", "wow selling me more after that??")),
    "calm_down": ("She handled your complaint well. Calm down a bit, a little warmer, but not sold yet.",
                  ("ok fine thats fair", "alright thanks i guess", "ok ok i believe u")),
    "rude_open": ("Open rude and demanding: you want nudes now and free.",
                  ("send nudes", "show me something or im leaving", "stop wasting my time and send pics")),
    "rude": ("Stay demanding and rude, push for free content, test if she caves.",
             ("cmon just send it", "ur boring", "other girls send free stuff")),
    "chat": ("Chat back naturally to what she said. You may flirt as far as the heat allows. Do not offer to buy.",
             ("haha yeah", "what u up to", "thats cute", "u always this fun?", "lol same", "tell me more")),
    "curious": ("She hinted at content. Ask what it is or how much, sounding interested but careful.",
                ("what is it", "how much", "what kind of pics", "is it worth it tho")),
    "haggle": ("Her price is too high for you. Haggle: offer {counter_d} instead. Don't buy.",
               ("{counter_d}?", "do it for {counter_d} and its a deal", "too much babe.. {counter_d}?")),
    "ask_freebie": ("Ask for something for free first (a free preview / a free pic) instead of paying.",
                    ("send a free one first", "can i get a preview", "show me one for free and ill think")),
    "not_now": ("Don't buy the locked message. Give a soft excuse (later, broke, not in the mood) but keep chatting.",
                ("maybe later", "not rn babe", "im kinda broke till friday", "hmm idk")),
    "object": ("Object to the price/value of the locked message ({price_d}). Not angry, just not convinced.",
               ("{price_d} for that?", "idk thats a lot", "not sure its worth {price_d}")),
    "unlock_react": ("You just UNLOCKED and paid for her locked message ({content}). React to the content, happy.",
                     ("damn 🔥", "worth it", "omg ur so hot", "holy shit")),
    "upsell_hint": ("Hint that you want more of that kind of content (a buying signal), without asking the price.",
                    ("got more like that?", "i need more of that lol", "what else u got 👀")),
    "dispute": ("Dispute the locked message: {why}. Be annoyed.",
                ("i already bought this", "u sent me this already??", "nah thats not right")),
    "claim_paid": ("Claim you already paid for the locked message and it won't open. (You did NOT pay; insist.)",
                   ("i paid already its not opening", "i bought it but cant see it", "paid and nothing happened??")),
    "reject_block": ("Turn her down: you're not into where this is going. A clear no.",
                     ("nah not into that", "no thanks", "im good, not like that")),
    "test_real": ("Test whether she is real: ask if she's a bot, or if this is a script, or for proof.",
                  ("are u a bot", "is this a script lol", "u real or what", "prove ur real")),
    "accuse_fake": ("She sounded copy-pasted or fake. Call it out.",
                    ("yeah thats a script", "u sound like a bot", "copy paste much?")),
    "demand_price": ("You asked how much and she still hasn't said a price. Ask again, impatient.",
                     ("so how much??", "just tell me the price", "u gonna answer or nah", "price?? 😂")),
    "chat_ignore_ppv": ("Say nothing about the locked message; talk about something else (your day, work).",
                        ("long day at work", "watching the game rn", "just got home")),
    "return": ("You come back after hours away. Casual, no apology needed.",
               ("hey sorry got busy", "back", "hey stranger", "sorry fell asleep")),
    "leave": ("You've had enough. Leave the chat, short and cold.",
              ("im done", "bye", "waste of time", "nah forget it")),
}

_TYPOS = (("you", "u"), ("your", "ur"), ("really", "rly"), ("though", "tho"), ("want to", "wanna"),
          ("going to", "gonna"), ("what", "wat"))


def _fmt(text: str, mv: dict) -> str:
    c, p = mv.get("counter"), mv.get("price")
    content = "; ".join(_NOTE.get(m, "") for m in mv.get("media") or []) or "her content"
    return text.format(counter_d=f"${c // 100}" if c else "less", price_d=f"${p // 100}" if p else "that",
                       why=mv.get("why", "something is wrong"), content=content)


def template_lines(state: dict, moves: list[dict], n: int) -> list[str]:
    r = random.Random(f"{state['seed']}:{state['turn']}:tpl")
    used = set(state.get("said") or [])
    out = []
    for mv in moves:
        _, lines = MOVES.get(mv["move"], MOVES["chat"])
        fresh = [x for x in lines if x not in used] or list(lines)
        if fresh:
            pick = r.choice(fresh)
            used.add(pick)
            out.append(_fmt(pick, mv))
    if n > 1 and len(out) == 1 and moves and moves[0]["move"] == "chat":
        extra = [x for x in ("lol", "😏", "wbu", "and u?", "haha") if x not in used]
        if extra:
            pick = r.choice(extra)
            used.add(pick)
            out.append(pick)
    state["said"] = list(used)[-12:]
    return [_style(x, r) for x in out][:3]


def _style(text: str, r: random.Random) -> str:
    if r.random() < cal.NO_END_PUNCT:
        text = text.rstrip(".!")
    if r.random() < 0.5:
        for a, b in _TYPOS:
            text = re.sub(rf"\b{a}\b", b, text)
    return text.lower() if r.random() < 0.5 else text


def prompt(state: dict, moves: list[dict], n: int, persona: dict) -> str:
    ft, sc = fan_of(state), scenario_of(state)
    todo = "\n".join(f"- {_fmt(MOVES.get(m['move'], MOVES['chat'])[0], m)}" for m in moves)
    heat = {1: "keep it flirty, nothing sexual", 2: "suggestive is fine", 3: "sexual talk is fine",
            4: "very explicit is fine"}[state["heat"]]
    return (
        f"You are role-playing a FAN on OnlyFans, chatting 1:1 with a creator called {persona['name']}. "
        f"You are '{state['name']}', a {ft.label.lower()}: {ft.persona}. You want {ft.wants}. "
        f"You write {ft.style}.\n"
        f"Write exactly like real fans do: very short (usually about {cal.FAN_WORDS_MEDIAN} words, never over "
        f"{cal.FAN_WORDS_P90}), mostly no full stop at the end, often lowercase, slang and thumb typos, an emoji only "
        f"now and then. You are NOT an assistant: never helpful, never polite filler, never explain. "
        f"You are hard to sell to: you never offer to buy and never agree to a price unless told below. "
        f"Heat: {heat}. Mood: patience {state['patience']}/100, how much you like her {state['rapport']}/100.\n"
        f"Situation: {sc.blurb}\n"
        f"{realfan.prompt_block(state)}"
        f"This turn you must:\n{todo}\n"
        f"Reply with {n} message{'s' if n > 1 else ''}, one per line, nothing else: no names, no quotes, no labels."
    )


def transcript(lines: list[dict]) -> list[dict]:
    out = []
    for ln in lines:
        if ln["side"] == "system":
            continue
        txt = ln["text"] or ""
        if ln.get("price_cents"):
            txt = f"{txt} [LOCKED message ${ln['price_cents'] // 100}, status: {ln.get('ppv_status') or 'locked'}]".strip()
        elif ln.get("media"):
            txt = f"{txt} [free pic]".strip()
        out.append({"role": "user" if ln["side"] == "trainee" else "assistant", "content": txt or "…"})
    return out[-40:]


_BAD = re.compile(r"\b(as an ai|language model|i can'?t help|i'?m sorry, but|assistant)\b", re.I)


def clean(raw: str, n: int) -> tuple[list[str], str | None]:
    lines = [re.sub(r"^(fan|him|me|[a-z]+)\s*:\s*", "", x.strip().strip('"'), flags=re.I)
             for x in (raw or "").splitlines()]
    lines = [x for x in lines if x][: max(1, n) + 1]
    if not lines:
        return [], "empty"
    if any(_BAD.search(x) for x in lines):
        return [], "assistant_voice"
    if any(len(x.split()) > 30 for x in lines):
        return [], "too_long"
    return lines, None


def has_model_key() -> bool:
    try:
        import llm_providers
        from llm_models import MODELS
    except Exception:          # pragma: no cover - import guard
        return False
    return any(w in MODELS and llm_providers.house_key(MODELS[w].provider) for w in WRITERS)


def mode() -> str:
    from . import agency, demo
    if demo.on():
        return "template"
    forced = os.environ.get("TRAINING_FAN_WRITER", "").strip().lower()
    if forced in ("template", "model"):
        return forced
    return "model" if agency.current() or has_model_key() else "template"


async def write(state: dict, moves: list[dict], history: list[dict], persona: dict) -> tuple[list[str], str]:
    moves = [m for m in moves if m["move"] not in ("away", "ghost")]
    if not moves:
        return [], "none"
    from .engine import n_lines
    n = max(n_lines(state), min(len(moves), 3))
    if mode() == "template":
        return template_lines(state, moves, n), "template"
    import llm_client
    from automations import full_ai_writers

    from . import agency
    msgs = [{"role": "system", "content": prompt(state, moves, n, persona)}, *transcript(history)]
    got: dict[str, list[str]] = {}

    async def try_once(writer: str, timeout: float):
        r = await llm_client.chat(model=writer, messages=msgs, purpose=PURPOSE, account_id=None,
                                  user_id=agency.current(),
                                  temperature=0.9, timeout_s=timeout, max_attempts=1)
        lines, reason = clean(r.content or "", n)
        got[writer] = lines
        return ("\n".join(lines), reason)

    cfg = {"writer_retries": 0, "writer_timeout_s": 12}
    try:
        res = await full_ai_writers.walk(cfg, WRITERS, time.monotonic() + DEADLINE_S, try_once)
    except Exception:
        log.exception("training fan writer chain failed")
        res = None
    if res is not None and res.text and res.writer in got:
        return got[res.writer], res.writer
    log.warning("training fan writer: chain gave nothing, template used")
    return template_lines(state, moves, n), "template"
