from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable

from db.engine import get_session
from db.of_writer import immediate_session
from db.training_models import TrainingConfig

class BadConfig(ValueError):
    pass


def parse(row: TrainingConfig | None) -> dict:
    if row is None:
        return {}
    try:
        data = json.loads(row.config_json or "{}")
    except ValueError as e:
        raise BadConfig(f"training config for {row.agency_user_id} is not JSON") from e
    if not isinstance(data, dict):
        raise BadConfig(f"training config for {row.agency_user_id} is not an object")
    return data


async def read(agency: str) -> dict:
    async with get_session() as s:
        return parse(await s.get(TrainingConfig, agency))


async def edit(agency: str, change: Callable[[dict], Any]) -> Any:
    async with immediate_session() as s:
        row = await s.get(TrainingConfig, agency)
        data = parse(row)
        out = change(data)
        payload = json.dumps(data)
        if row is None:
            s.add(TrainingConfig(agency_user_id=agency, config_json=payload, updated_at=datetime.utcnow()))
        else:
            row.config_json, row.updated_at = payload, datetime.utcnow()
    return out
