from __future__ import annotations

import json

from sqlalchemy import update

from db.models import Fan
from db.of_writer import immediate_session
from jsonsafe import load_dict


def fan_state(fan: Fan | None, key: str) -> dict:
    raw = fan.custom_fields if fan else None
    if isinstance(raw, str) and key not in raw and "\\u" not in raw:
        return {}
    value = _fan_state_all(fan).get(key)
    return value if isinstance(value, dict) else {}


def _fan_state_all(fan: Fan | None) -> dict:
    return load_dict(fan.custom_fields) if fan else {}


# No commit: callers stamp cooldowns in the same transaction as the VaultSend rows so the two cannot diverge.
def put_fan_state(fan: Fan, key: str, value: dict | None) -> None:
    cf = _fan_state_all(fan)
    if value is None:
        cf.pop(key, None)
    else:
        cf[key] = value
    fan.custom_fields = json.dumps(cf)


async def locked_fan(session, account_id: str, fan_id: int) -> Fan | None:
    aid, fid = str(account_id), int(fan_id)
    await session.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid)
                          .values(custom_fields=Fan.custom_fields, updated_at=Fan.updated_at))
    return await session.get(Fan, (aid, fid))


# Locks the row, then re-reads the blob, so a sibling automation's key written before or during this call survives.
async def set_fan_state(account_id: str, fan_id: int, key: str,
                        value: dict | None) -> None:
    async with immediate_session() as s:
        fan = await s.get(Fan, (str(account_id), int(fan_id)))
        if fan is None:
            return
        put_fan_state(fan, key, value)
