from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from datetime import datetime

from db.engine import get_session, update_if_any
from db.models import Fan, FanProfile
from of_rich_text import is_of_html
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

log = logging.getLogger("of-relay.automation.common")


_FACTS_NOTE_MAX = 200

DEFAULT_FAN_NOTE = "Recent:\nIntr:\nJob:\nRel:\nKinks:"

NOTE_LABEL_FACTS: dict[str, str] = {
    "recent": "recent_events", "recent events": "recent_events",
    "intr": "hobbies", "interests": "hobbies", "hobbies": "hobbies",
    "job": "job", "work": "job", "occupation": "job",
    "rel": "relationship", "relationship": "relationship", "gf": "relationship", "status": "relationship",
    "kinks": "fetishes", "fetishes": "fetishes", "preferences": "fetishes",
    "age": "his_age", "name": "real_name",
    "city": "home_city", "location": "home_city",
    "country": "home_country", "nationality": "home_country",
}

_LABEL_ONLY_RE = re.compile(r"^[^:]*:\s*$")


def _label(line: str) -> str:
    return line.split(":", 1)[0].strip()


def _events_text(raw) -> str:
    try:
        ev = json.loads(raw or "[]")
    except (json.JSONDecodeError, TypeError):
        return (raw or "").strip().strip("[]")
    return "; ".join(str(x).strip() for x in ev if str(x).strip()) if isinstance(ev, list) else ""


def build_facts_note(facts: dict, max_len: int = _FACTS_NOTE_MAX,
                     short_bio: str = "", template: str | None = None) -> str:
    f = facts or {}
    out: list[str] = []
    used = 0
    seen: set[str] = set()
    for line in (template or DEFAULT_FAN_NOTE).splitlines():
        label = _label(line)
        key = NOTE_LABEL_FACTS.get(label.lower())
        if not key or key in seen:
            continue
        seen.add(key)
        raw = f.get(key, "")
        val = _events_text(raw) if key == "recent_events" else str(raw or "").strip()
        if not val:
            continue
        piece = f"{label}: {val}"
        add = (1 if out else 0) + len(piece)
        if used + add > max_len:
            continue
        out.append(piece)
        used += add
    bio = (short_bio or "").strip()
    if bio:
        out.append(bio)
    return "\n".join(out)[:max_len]


def is_label_skeleton(note: str | None) -> bool:
    lines = [ln for ln in (note or "").splitlines() if ln.strip()]
    return all(_LABEL_ONLY_RE.match(ln) for ln in lines)


def is_manual_note(current: str | None, applied: str | None, template: str | None = None) -> bool:
    cur = (current or "").strip()
    if not cur or cur == (applied or "").strip():
        return False
    return not (is_label_skeleton(cur) or cur == (template or DEFAULT_FAN_NOTE).strip())


async def _note_template_in(s, account_id: str) -> str:
    from db.models import UserAccount
    from settings_schema import applied_blob
    from sqlalchemy import select
    owners = (await s.scalars(select(UserAccount.user_id)
                              .where(UserAccount.account_id == str(account_id))
                              .order_by(UserAccount.user_id))).all()
    for owner in owners:
        note = (await applied_blob(s, owner, "messaging")).get("default_fan_note")
        if isinstance(note, str) and note.strip():
            return note
    return DEFAULT_FAN_NOTE


async def note_template(account_id: str, s=None) -> str:
    try:
        if s is not None:
            return await _note_template_in(s, account_id)
        async with get_session() as s2:
            return await _note_template_in(s2, account_id)
    except Exception:
        log.warning("note_template_failed account=%s", account_id, exc_info=True)
    return DEFAULT_FAN_NOTE


def template_facts(template: str | None) -> set[str]:
    return {k for k in (NOTE_LABEL_FACTS.get(_label(ln).lower()) for ln in (template or DEFAULT_FAN_NOTE).splitlines()) if k}


# App-only: never pushed to OnlyFans (its note is capped at 200) and never fed to build_facts_note.
_RICH_NOTE_TIERS = (
    (50000, 3000),
    (5000, 1500),
    (1, 800),
    (0, 400),
)


def rich_note_cap(lifetime_spend_cents: int) -> int:
    cents = int(lifetime_spend_cents or 0)
    for floor, cap in _RICH_NOTE_TIERS:
        if cents >= floor:
            return cap
    return _RICH_NOTE_TIERS[-1][1]


def build_rich_note(bullet_points: str | None, short_bio: str = "",
                    lifetime_spend_cents: int = 0) -> str:
    cap = rich_note_cap(lifetime_spend_cents)
    parts = []
    bp = (bullet_points or "").strip()
    if bp:
        parts.append(bp)
    bio = (short_bio or "").strip()
    if bio and bio not in bp:
        parts.append(bio)
    return "\n\n".join(parts)[:cap]


_LAYOUT_ONLY_COLS = ("his_age", "real_name", "home_city", "home_country")
NOTE_FACT_COLS = ("occupation", "hobbies", "relationship_status", "fetishes", "recent_events",
                  *_LAYOUT_ONLY_COLS)


async def mark_note_unpushed(s, account_id: str, fan_id: int, changed) -> None:
    hit = set(changed) & set(NOTE_FACT_COLS)
    if hit and hit <= set(_LAYOUT_ONLY_COLS):
        hit &= template_facts(await note_template(account_id, s))
    if not hit:
        return
    await update_if_any(
        s, FanProfile,
        FanProfile.account_id == str(account_id),
        FanProfile.fan_id == int(fan_id),
        FanProfile.last_applied_notes.is_not(None),
        values=dict(last_applied_notes=None))


def facts_from_fan(f: Fan) -> dict:
    return {
        "hobbies": f.hobbies or "",
        "job": f.occupation or "",
        "relationship": getattr(f, "relationship_status", "") or "",
        "fetishes": f.fetishes or "",
        "recent_events": f.recent_events or "[]",
        "his_age": f.his_age or "",
        "real_name": f.real_name or "",
        "home_city": f.home_city or "",
        "home_country": f.home_country or "",
    }


async def push_nick_and_notes(client, account_id: str, fan_id: int, *,
                              nick: str = "", notes: str = "") -> tuple[bool, bool]:
    nick_ok = note_ok = False
    if nick:
        try:
            await asyncio.to_thread(client.set_fan_custom_name, int(fan_id), nick)
            nick_ok = True
        except Exception:
            log.warning("push_nick_failed account=%s fan=%s", account_id, fan_id, exc_info=True)
    if notes:
        try:
            await asyncio.to_thread(client.set_fan_note, int(fan_id), notes)
            note_ok = True
        except Exception as e:
            log.info("push_note_skipped account=%s fan=%s (%s)", account_id, fan_id,
                     type(e).__name__)
    mirror: dict = {}
    if nick_ok:
        mirror["custom_nickname"] = nick
    now = datetime.utcnow()
    if note_ok:
        mirror.update(notes=notes, applied_notes=notes, applied_notes_at=now)
    if mirror:
        mirror["updated_at"] = now
        async with get_session() as s:
            await s.execute(
                sqlite_insert(Fan)
                .values(account_id=str(account_id), fan_id=int(fan_id), **mirror)
                .on_conflict_do_update(index_elements=["account_id", "fan_id"], set_=mirror)
            )
        try:
            import relay_cache
            relay_cache.invalidate_user(str(account_id), fan_id)
        except Exception:
            log.debug("push_nick_and_notes relay_cache invalidate skipped", exc_info=True)
    return nick_ok, note_ok


def substitute_placeholders(text: str, fan, *, name: str | None = None,
                            fallback: str = "babe") -> str:
    def _get(attr: str) -> str:
        if fan is None:
            return ""
        if isinstance(fan, dict):
            return str(fan.get(attr) or "").strip()
        return str(getattr(fan, attr, "") or "").strip()

    hobby = ""
    raw_hobby = _get("hobbies")
    if raw_hobby:
        hobby = re.split(r"[,;\n]", raw_hobby)[0].strip()
    pet = ""
    raw_pets = _get("pets")
    if raw_pets and raw_pets not in ("[]", "{}"):
        try:
            arr = json.loads(raw_pets)
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                pet = str(arr[0].get("name") or arr[0].get("kind") or "").strip()
        except (json.JSONDecodeError, TypeError):
            pet = ""

    nm = (name or "").strip() or fallback
    repl = {
        "{name}": nm,
        "{city}": _get("home_city"),
        "{age}": _get("his_age"),
        "{job}": _get("occupation"),
        "{hobby}": hobby,
        "{pet}": pet,
    }
    out = text or ""
    markup = is_of_html(out)
    for k, v in repl.items():
        v = html.escape(v, quote=False) if markup else v
        out = re.sub(re.escape(k), lambda _m, v=v: v, out, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", out).strip()
