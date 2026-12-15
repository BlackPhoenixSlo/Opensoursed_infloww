from __future__ import annotations

import copy
import re
from typing import Any

PERSONA = {
    "name": "Mia",
    "bio": "22. She\u2019s a gym regular, loves her coffee, and has a playful streak with a little attitude.\n\n"
           "Keep her messages casual and lowercase, with the occasional \u201cbabe\u201d or emoji. Where she lives and "
           "what she\u2019s doing right now stay private.",
}

VAULT: list[dict[str, Any]] = [
    {"id": "v1", "kind": "photo", "label": "Set 1", "note": "4 photos, red bikini at the pool"},
    {"id": "v2", "kind": "photo", "label": "Set 2", "note": "6 photos in black lingerie"},
    {"id": "v3", "kind": "video", "label": "Clip 1", "note": "45 s video, lingerie try-on"},
    {"id": "v4", "kind": "photo", "label": "Set 3", "note": "8 photos, shower teasing"},
    {"id": "v5", "kind": "video", "label": "Clip 2", "note": "2 min video, explicit solo"},
    {"id": "v6", "kind": "photo", "label": "Selfie", "note": "a cute free selfie, fully clothed"},
]
for _v in VAULT:
    _v["thumb"] = f"/training/{_v['id']}.svg"

DEFAULT_SCRIPT = {
    "id": "practice_main_a",
    "blocks": [
        {"n": 1, "wait": "his_reply", "say": [
            {"text": "ok i have to be honest with you"},
            {"text": "i've been thinking about you all day.. is that weird?", "free_media": ["v6"]}]},
        {"n": 2, "wait": "purchase", "say": [{"text": "mm good answer 😈 i took these just for you"}],
         "card": {"caption": "don't show anyone ok? 🙈", "price_cents": 1500, "media": ["v2"],
                  "content_note": VAULT[1]["note"]},
         "after": [{"text": "tell me which one is your favourite"}]},
        {"n": 3, "wait": "his_reply", "say": [{"text": "you're making me feel some type of way"},
                                             {"text": "want to see what happens next?"}]},
        {"n": 4, "wait": "purchase", "say": [{"text": "this one is a lot more naughty.. ready?"}],
         "card": {"caption": "my favourite video i ever made 💦", "price_cents": 3500, "media": ["v5"],
                  "content_note": VAULT[4]["note"]}},
    ],
}

DEFAULT: dict[str, Any] = {"persona": PERSONA, "scripts": [DEFAULT_SCRIPT], "vault": VAULT, "fans": [], "scenarios": []}

_VAULT_IDS = [v["id"] for v in VAULT]
_PAID_IDS = ["v1", "v2", "v3", "v4", "v5"]


def merged(stored: dict | None) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT)
    if stored:
        if isinstance(stored.get("persona"), dict) and stored["persona"].get("name"):
            out["persona"] = {**out["persona"], **stored["persona"]}
        if isinstance(stored.get("scripts"), list) and stored["scripts"]:
            out["scripts"] = stored["scripts"]
        for key in ("fans", "scenarios"):
            if isinstance(stored.get(key), list):
                out[key] = [x for x in stored[key] if isinstance(x, dict) and x.get("id") and x.get("label")]
    return out


def find_block(cfg: dict, script_id: str, n: int) -> dict | None:
    for s in cfg.get("scripts") or []:
        if s.get("id") == script_id:
            for b in s.get("blocks") or []:
                if b.get("n") == n:
                    return b
    return None


def _swap_name(text: str, real: list[str], persona: str) -> str:
    for name in real:
        if name and len(name) >= 2:
            text = re.sub(rf"\b{re.escape(name)}\b", persona, text, flags=re.I)
    return text


def copy_scripts(scripts: list[dict], real_names: list[str], persona_name: str) -> list[dict]:
    out = []
    k = 0
    for s in (scripts or [])[:20]:
        if not isinstance(s, dict) or not isinstance(s.get("blocks"), list):
            continue
        raw_id = str(s.get("id") or len(out) + 1).strip()[:50] or str(len(out) + 1)
        sid = raw_id if raw_id.startswith("practice_") else f"practice_{raw_id}"
        new = {"id": sid, "blocks": []}
        for b in s["blocks"][:30]:
            if not isinstance(b, dict) or not isinstance(b.get("n"), int) or isinstance(b.get("n"), bool):
                continue
            wait = b.get("wait") if b.get("wait") in ("his_reply", "purchase") else "his_reply"
            nb: dict[str, Any] = {"n": b["n"], "wait": wait, "say": []}
            for line in (b.get("say") or [])[:20]:
                if not isinstance(line, dict):
                    continue
                nl: dict[str, Any] = {"text": _swap_name(str(line.get("text") or "")[:1000], real_names, persona_name)}
                if line.get("free_media"):
                    nl["free_media"] = ["v6"]
                nb["say"].append(nl)
            card = b.get("card")
            if isinstance(card, dict):
                keep_media = valid_media(card.get("media"))
                if keep_media:
                    media = keep_media[:3]
                else:
                    n_media = max(1, min(3, len(card.get("media") or []) or 1))
                    media = [_PAID_IDS[(k + i) % len(_PAID_IDS)] for i in range(n_media)]
                    k += n_media
                try:
                    price = max(0, min(20000, int(card.get("price_cents") or 1000)))
                except (TypeError, ValueError):
                    price = 1000
                nb["card"] = {"caption": _swap_name(str(card.get("caption") or "")[:1000], real_names, persona_name),
                              "price_cents": price,
                              "media": media,
                              "content_note": "; ".join(v["note"] for v in VAULT if v["id"] in media)}
            if isinstance(b.get("after"), list) and b["after"]:
                nb["after"] = [{"text": _swap_name(str(a.get("text") or "")[:1000], real_names, persona_name)}
                               for a in b["after"][:10] if isinstance(a, dict)]
            new["blocks"].append(nb)
        if new["blocks"]:
            out.append(new)
    return out


def valid_media(ids: Any) -> list[str]:
    seen: list[str] = []
    for i in ids or []:
        if isinstance(i, str) and i in _VAULT_IDS and i not in seen:
            seen.append(i)
    return seen
