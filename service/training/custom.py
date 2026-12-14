from __future__ import annotations

import re

from .catalog import FAN_TYPES, SCENARIOS, clamp_difficulty, partial_dials

LABEL_MAX, TEXT_MAX, NAME_MAX, OPENING_MAX = 40, 300, 24, 200
MAX_PER_AGENCY = 50
ID_RE = re.compile(r"^custom_[a-z0-9_]{1,40}$")
TWISTS = tuple(SCENARIOS)


def _text(raw: dict, key: str, limit: int, *, required: bool = False) -> str:
    v = raw.get(key)
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ValueError(f"{key} must be text")
    v = v.strip()
    if required and not v:
        raise ValueError(f"{key} is required")
    if len(v) > limit:
        raise ValueError(f"{key} is over {limit} characters")
    return v


def _slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:30]
    return s or "item"


def _id(raw: dict, label: str, taken: set[str]) -> str:
    given = raw.get("id")
    if given not in (None, ""):
        if not isinstance(given, str) or not ID_RE.match(given):
            raise ValueError("id must look like custom_<letters, digits, _>")
        return given
    base = f"custom_{_slug(label)}"
    out, k = base, 2
    while out in taken:
        out, k = f"{base}_{k}", k + 1
    return out


def _dials(raw, *, partial: bool) -> dict[str, int]:
    if raw is None:
        return {} if partial else clamp_difficulty(None)
    if not isinstance(raw, dict):
        raise ValueError("dials must be an object")
    return partial_dials(raw) if partial else clamp_difficulty(raw)


def fan(raw, existing: list[dict]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("fan must be an object")
    label = _text(raw, "label", LABEL_MAX, required=True)
    out = {"id": _id(raw, label, {f["id"] for f in existing}), "label": label,
           "blurb": _text(raw, "blurb", TEXT_MAX), "about": _text(raw, "about", TEXT_MAX),
           "style": _text(raw, "style", TEXT_MAX), "wants": _text(raw, "wants", TEXT_MAX),
           "name": _text(raw, "name", NAME_MAX), "dials": _dials(raw.get("dials"), partial=False)}
    _room(out["id"], existing)
    return out


def scenario(raw, existing: list[dict], fan_ids: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("scenario must be an object")
    label = _text(raw, "label", LABEL_MAX, required=True)
    twist = raw.get("twist") or "open"
    if twist not in TWISTS:
        raise ValueError(f"twist must be one of: {', '.join(TWISTS)}")
    ft = raw.get("fan_type") or None
    if ft is not None and ft not in FAN_TYPES and ft not in fan_ids:
        raise ValueError("unknown fan_type")
    out = {"id": _id(raw, label, {s["id"] for s in existing}), "label": label,
           "blurb": _text(raw, "blurb", TEXT_MAX), "goal": _text(raw, "goal", TEXT_MAX),
           "opening_line": _text(raw, "opening_line", OPENING_MAX), "twist": twist, "fan_type": ft,
           "dials": _dials(raw.get("dials"), partial=True)}
    _room(out["id"], existing)
    return out


def _room(new_id: str, existing: list[dict]) -> None:
    if new_id not in {x["id"] for x in existing} and len(existing) >= MAX_PER_AGENCY:
        raise ValueError(f"at most {MAX_PER_AGENCY} per agency")


def upsert(items: list[dict], item: dict) -> list[dict]:
    out = [x for x in items if x["id"] != item["id"]]
    idx = next((i for i, x in enumerate(items) if x["id"] == item["id"]), len(out))
    out.insert(idx, item)
    return out
