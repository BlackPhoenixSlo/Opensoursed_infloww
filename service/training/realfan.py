from __future__ import annotations

import asyncio
import json
import re
import sys

from . import custom
from .catalog import FAN_TYPES, clamp_difficulty

ID_PREFIX = "custom_rf_"
LEAK = re.compile(r"(@\w{3,}|https?://|www\.|\b[\w.+-]+@[\w-]+\.[\w.]+\b|\+?\d[\d\s().-]{7,}\d|snap(chat)?\s*[:@]|"
                  r"insta(gram)?\s*[:@]|telegram|whatsapp|cash ?app|venmo|paypal)", re.I)
TYPES = {
    "big_spender": ("open", "big_spender"),
    "angry_refund": ("open", "suspicious"),
    "sad_lonely": ("open", "time_waster"),
    "haggler": ("open", "bargain_hunter"),
    "already_paid": ("open", "bargain_hunter"),
    "quiet_after_set": ("open", "goes_quiet"),
    "bot_test": ("open", "suspicious"),
    "time_waster": ("open", "time_waster"),
    "custom_request": ("open", "big_spender"),
    "first_buyer": ("open", "bargain_hunter"),
}
TYPE_LABEL = {
    "big_spender": "A fan ready to spend", "first_buyer": "His first ever purchase", "haggler": "He wants it cheaper",
    "time_waster": "Chats a lot, never buys", "sad_lonely": "He's sad and wants comfort",
    "quiet_after_set": "Goes quiet after a set", "custom_request": "Asks for a custom", "bot_test": "Thinks you're a bot",
    "already_paid": "Says he already paid", "angry_refund": "Angry, wants a refund",
}


PLACES = re.compile(r"\b(sweden|norway|denmark|finland|germany|france|spain|italy|england|scotland|ireland|wales|canada|"
                    r"mexico|brazil|australia|new zealand|india|usa|u\.s\.a?|america|puerto rico|colombia|argentina|chile|peru|"
                    r"switzerland|austria|belgium|netherlands|holland|poland|portugal|greece|turkey|israel|russia|ukraine|"
                    r"japan|korea|china|philippines|thailand|vietnam|indonesia|nigeria|kenya|south africa|dubai|"
                    r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
                    r"illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
                    r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|"
                    r"north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|"
                    r"south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|"
                    r"alberta|ontario|quebec|british columbia|london|paris|berlin|toronto|vancouver|chicago|las vegas|"
                    r"miami|los angeles|boston|dallas|houston|atlanta|seattle|denver|phoenix|san diego|san francisco)\b", re.I)


def leaks(obj) -> list[str]:
    text = json.dumps(obj, ensure_ascii=False)
    return sorted({m.group(0) for m in LEAK.finditer(text)} | {m.group(0) for m in PLACES.finditer(text)})


def _dials_of(base: str) -> dict[str, int]:
    from .catalog import FAN_DIAL_MAP
    ft = FAN_TYPES[base]
    out = {}
    mid = lambda v: sum(v) / 2 if isinstance(v, tuple) else v
    for k, (field_, table) in FAN_DIAL_MAP.items():
        v = mid(getattr(ft, field_))
        out[k] = min(range(1, 6), key=lambda i: abs(mid(table[i - 1]) - v))
    return clamp_difficulty(out)


def _style(w: dict) -> str:
    parts = [f"{w.get('length') or 'short'} messages", f"{w.get('case') or 'lowercase'}",
             f"{w.get('emoji') or 'some'} emoji"] + [h for h in (w.get("habits") or []) if isinstance(h, str)][:4]
    return "; ".join(parts)[:300]


def build(rec: dict, n: int, existing_fans: list[dict], existing_scenarios: list[dict]) -> tuple[dict, dict]:
    card, typ = rec["card"], rec["type"]
    if typ not in TYPES:
        raise ValueError(f"unknown type {typ}")
    if leaks(card):
        raise ValueError(f"card holds personal details: {leaks(card)}")
    twist, base = TYPES[typ]
    title = (card.get("title") or TYPE_LABEL[typ]).strip()[:custom.LABEL_MAX]
    taken = {x.get("label") for x in existing_scenarios}
    if title in taken:
        title = f"{title} ({TYPE_LABEL[typ]})"[:custom.LABEL_MAX]
        k = 2
        while title in taken:
            title = f"{title[:custom.LABEL_MAX - 4]} #{k}"
            k += 1
    fid, sid = f"{ID_PREFIX}{typ}_{n}", f"{ID_PREFIX}{typ}_{n}_s"
    fan = custom.fan({"id": fid, "label": title, "blurb": (card.get("what_he_wants") or "")[:custom.TEXT_MAX],
                      "about": "; ".join(card.get("who_he_is") or [])[:custom.TEXT_MAX],
                      "style": _style(card.get("how_he_writes") or {}),
                      "wants": (card.get("what_he_wants") or "")[:custom.TEXT_MAX],
                      "name": (card.get("fan_name") or "")[:custom.NAME_MAX], "dials": _dials_of(base)},
                     existing_fans)
    sc = custom.scenario({"id": sid, "label": title, "blurb": f"Real fan · {TYPE_LABEL[typ]}",
                          "goal": (card.get("lesson") or "")[:custom.TEXT_MAX],
                          "opening_line": (card.get("opening_line") or "")[:custom.OPENING_MAX], "twist": twist,
                          "fan_type": fid}, existing_scenarios, {fid} | {f["id"] for f in existing_fans})
    w = card.get("how_he_writes") or {}
    sc["real"] = {
        "type": typ,
        "card": {k: card.get(k) for k in ("who_he_is", "what_he_wants", "mood_changes", "what_made_him_buy",
                                         "what_stopped_him", "how_it_ended", "lesson")},
        "writes": {"length": w.get("length"), "case": w.get("case"), "emoji": w.get("emoji"),
                   "habits": (w.get("habits") or [])[:4], "sample_lines": (w.get("sample_lines") or [])[:5]},
        "history": {"spent_cents": int(rec["history"].get("spent_before_cents") or 0),
                    "bought_before": bool(rec["history"].get("bought_before"))},
        "outcome": {"bought_sets": int(rec["outcome"].get("bought_sets") or 0),
                    "spent_cents": int(rec["outcome"].get("spent_here_cents") or 0),
                    "ended": rec["outcome"].get("ended") or "", "complained": bool(rec["outcome"].get("complained"))},
        "source": rec.get("source") or "",
        "fit": {"keen": float((rec.get("fit") or {}).get("keen", 0.0)), "stay": float((rec.get("fit") or {}).get("stay", 0.0))},
    }
    return fan, sc


def start(state: dict) -> None:
    real = (state.get("custom_scenario") or {}).get("real")
    if not real:
        return
    spent = real["outcome"]["spent_cents"]
    state["budget"] = max(state["budget"] // 2, int(spent * 1.25)) if spent else min(state["budget"], 4000)
    from . import meter
    if meter.active(state):
        fit = real.get("fit") or {}
        meter.init(state, real["history"], keen=fit.get("keen", 0.0), stay=fit.get("stay", 0.0))


def prompt_block(state: dict) -> str:
    real = (state.get("custom_scenario") or {}).get("real")
    if not real:
        return ""
    c, w = real["card"], real["writes"]
    moves = "\n".join(f"  - after {m.get('after')}: you got {m.get('his_mood')} ({m.get('why')})"
                      for m in (c.get("mood_changes") or [])[:8] if isinstance(m, dict))
    samples = "\n".join(f"  {s}" for s in w.get("sample_lines") or [])
    return (
        "\nYOU ARE A REAL FAN. Play him exactly as he was; never invent a different personality.\n"
        f"Who you are: {'; '.join(c.get('who_he_is') or [])}\n"
        f"What you want: {c.get('what_he_wants') or ''}\n"
        f"How you write: {w.get('length')} messages, {w.get('case')}, {w.get('emoji')} emoji; {'; '.join(w.get('habits') or [])}\n"
        f"Lines in your style (style only, never repeat them word for word):\n{samples}\n"
        f"What moved you in the real chat (react the same way to the same kind of thing):\n{moves}\n"
        f"What made you buy: {c.get('what_made_him_buy') or 'nothing'}. What stopped you: {c.get('what_stopped_him') or 'nothing'}.\n"
        "Talk about your own life and what you want, as he did; do not keep asking about price unless that was him.\n")


async def _load(agency: str, path: str, source: str) -> list[str]:
    from . import practice, store
    recs = json.load(open(path))

    def change(data: dict) -> list[str]:
        cfg = practice.merged(data)
        fans = [f for f in cfg["fans"] if not f["id"].startswith(ID_PREFIX)]
        scs = [x for x in cfg["scenarios"] if not x["id"].startswith(ID_PREFIX)]
        added = []
        for n, rec in enumerate(recs, start=1):
            rec.setdefault("source", source)
            fan, sc = build(rec, n, fans, scs)
            fans, scs = custom.upsert(fans, fan), custom.upsert(scs, sc)
            added.append(sc["id"])
        data.update(fans=fans, scenarios=scs)
        return added
    return await store.edit(agency, change)


async def _remove(agency: str) -> int:
    from . import store

    def change(data: dict) -> int:
        n = sum(1 for x in data.get("scenarios") or [] if x.get("id", "").startswith(ID_PREFIX))
        for k in ("fans", "scenarios"):
            if k in data:
                data[k] = [x for x in data[k] or [] if not x.get("id", "").startswith(ID_PREFIX)]
        return n
    return await store.edit(agency, change)


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "load":
        print("loaded", asyncio.run(_load(argv[1], argv[2], argv[3] if len(argv) > 3 else "")))
        return 0
    if len(argv) == 2 and argv[0] == "remove":
        print("removed", asyncio.run(_remove(argv[1])), "real-fan scenarios")
        return 0
    print("python -m training.realfan load <agency_user_id> <cards.json> [source] | remove <agency_user_id>")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
