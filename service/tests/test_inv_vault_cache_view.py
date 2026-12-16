#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime

from db.engine import get_session
from db.models import Account
import vault_cache


async def case_drop_view_pages_drops_plain_lists_sibling_pages() -> None:
    aid = "inv_vault_cache_view_acc"
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
    t0 = datetime.utcnow()
    k0 = vault_cache.vault_lists_cache_key(view="main", limit=10, offset=0)
    k10 = vault_cache.vault_lists_cache_key(view="main", limit=10, offset=10)
    other = vault_cache.vault_lists_cache_key(view="main", limit=10, offset=0, q_norm="beach")

    await vault_cache.put(aid, k0, {"list": [{"id": 1}]}, started_at=t0)
    await vault_cache.put(aid, k10, {"list": [{"id": 2}]}, started_at=t0)
    await vault_cache.put(aid, other, {"list": [{"id": 3}]}, started_at=t0)

    assert vault_cache._view(k0) == vault_cache._view(k10)
    dropped = await vault_cache.drop_view_pages(aid, k0)
    assert dropped == 1, dropped
    assert await vault_cache.get(aid, k0) is not None
    assert await vault_cache.get(aid, k10) is None
    assert await vault_cache.get(aid, other) is not None


if __name__ == "__main__":
    _harness.run()
