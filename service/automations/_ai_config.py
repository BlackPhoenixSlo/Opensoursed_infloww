from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import permission_cache
import read_cache
from db.engine import get_session
from db.models import AccountAiConfig

_TABLES = ("account_ai_config",)
_COLS = tuple(c.key for c in AccountAiConfig.__table__.columns)


async def load_ai_config_row(account_id: str, *, s: Any = None) -> SimpleNamespace | None:
    aid = str(account_id)
    key = ("account_ai_config_row", aid)
    hit, cached = read_cache.get(_TABLES, key, s=s, ttl_s=permission_cache.SEND_GATE_TTL_S)
    if hit:
        return cached
    st = read_cache.stamp(_TABLES)
    if s is None:
        async with get_session() as fresh:
            row = await fresh.get(AccountAiConfig, aid)
    else:
        row = await s.get(AccountAiConfig, aid)
    snap = None if row is None else SimpleNamespace(**{c: getattr(row, c) for c in _COLS})
    read_cache.store(_TABLES, key, snap, st, s=s, ttl_s=permission_cache.SEND_GATE_TTL_S)
    return snap
