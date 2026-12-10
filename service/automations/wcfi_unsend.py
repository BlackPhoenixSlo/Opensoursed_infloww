from __future__ import annotations

import json

from sqlalchemy import select, tuple_

from db.engine import get_session
from db.models import Fan, Message

from . import _openers, wcfi_bot, wcfi_decide
from .fan_state import fan_state, put_fan_state
from .pic_rating import locked_fan

STATE_KEY = "_landed_by"
_CHUNK = 500


def _land(fan: Fan, ids: list[str], asked_set: list[str] | None, prior: set[str], slot: str | None,
          profile) -> None:
    st = fan_state(fan, STATE_KEY)
    out = {"asked": dict(st.get("asked") or {}), "opener": dict(st.get("opener") or {})}
    if asked_set is not None:
        fan.questions_asked = json.dumps(asked_set)
        out["asked"] |= dict.fromkeys(set(asked_set) - prior, ids)
    if slot:
        put_fan_state(fan, _openers.STATE_KEY, _openers.mark_used(fan_state(fan, _openers.STATE_KEY), profile, slot))
        out["opener"][slot] = ids
    put_fan_state(fan, STATE_KEY, out)


async def record(account_id: str, fan_id: int, sent_ids, asked_set: list[str] | None, prior: set[str],
                 slot: str | None, profile) -> None:
    ids = sorted(str(m) for m in sent_ids if str(m).isdigit())
    async with get_session() as s:
        fan = await locked_fan(s, account_id, fan_id)
        if fan is None:
            s.add(fan := Fan(account_id=str(account_id), fan_id=int(fan_id)))
        _land(fan, ids, asked_set, prior, slot, profile)


def _all_gone(ids, gone: set[int]) -> bool:
    return bool(ids) and all(int(i) in gone for i in ids)


def _bot_ids(f: Fan | None) -> list:
    st = wcfi_bot.state_of(f)
    return [i for i in st.get("msg_ids") or () if str(i).isdigit()] if st.get("arm") == wcfi_bot.NORMAL and st.get("sent_at") else []


def _ids(f: Fan | None) -> set[int]:
    st = fan_state(f, STATE_KEY)
    return {int(i) for k in ("asked", "opener") for ids in (st.get(k) or {}).values() for i in ids} \
        | {int(i) for i in _bot_ids(f)}


def _renumber(asked: set[str], prov: dict, drop: set[str]) -> tuple[set[str], dict]:
    asked, prov = asked - drop, {k: v for k, v in prov.items() if k not in drop}
    for base in {k.partition(":")[0] for k in drop}:
        alive = [k for k in (base, f"{base}:2") if k in asked]
        moved = [prov.pop(k, None) for k in alive]
        asked -= set(alive)
        for key, ids in zip((base, f"{base}:2"), moved):
            asked.add(key)
            if ids is not None:
                prov[key] = ids
    return asked, prov


def heal(f: Fan, gone: set[int]) -> bool:
    st = fan_state(f, STATE_KEY)
    prov = dict(st.get("asked") or {})
    drop = {k for k, ids in prov.items() if _all_gone(ids, gone)}
    asked = wcfi_decide.asked_topics(f)
    kept, prov = _renumber(asked, prov, drop)
    if kept != asked:
        f.questions_asked = json.dumps(sorted(kept))
    openers = dict(st.get("opener") or {})
    slots = {s for s, ids in openers.items() if _all_gone(ids, gone)}
    if slots:
        put_fan_state(f, _openers.STATE_KEY, _openers.unmark(fan_state(f, _openers.STATE_KEY), slots))
    bot = _all_gone(_bot_ids(f), gone)
    if bot:
        put_fan_state(f, wcfi_bot.STATE_KEY, {**wcfi_bot.state_of(f), "sent_at": None, "msg_ids": None})
    if not (drop or slots or bot):
        return False
    put_fan_state(f, STATE_KEY, {"asked": prov, "opener": {s: v for s, v in openers.items() if s not in slots}})
    return True


async def heal_fans(account_id: str, fans: dict[int, Fan]) -> None:
    want = sorted({(fid, i) for fid, f in fans.items() for i in _ids(f)})
    gone: dict[int, set[int]] = {}
    async with get_session() as s:
        for i in range(0, len(want), _CHUNK):
            for fid, mid in (await s.execute(select(Message.fan_id, Message.message_id).where(
                    Message.account_id == str(account_id),
                    tuple_(Message.fan_id, Message.message_id).in_(want[i:i + _CHUNK]),
                    Message.direction == "out", Message.is_unsent.is_(True)))).all():
                gone.setdefault(int(fid), set()).add(int(mid))
    healed = [fid for fid, mids in gone.items() if heal(fans[fid], mids)]
    if not healed:
        return
    async with get_session() as s:
        for fid in healed:
            if (row := await locked_fan(s, account_id, fid)) is not None:
                heal(row, gone[fid])
                fans[fid].questions_asked, fans[fid].custom_fields = row.questions_asked, row.custom_fields
