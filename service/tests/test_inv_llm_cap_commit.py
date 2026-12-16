#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime
from sqlalchemy import select

import llm_client
from db.engine import get_session
from db.models import Account, GrokDailyCost


async def _seed(aid: str) -> None:
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))


async def case_reserve_commits_is_capped_on_existing_row() -> None:
    aid = "inv_llm_cap_existing"
    await _seed(aid)
    day = "2026-12-16"
    now = datetime(2026, 12, 16, 10, 0, 0)

    total = await llm_client._reserve(day, aid, 80, 100, now, "chat")
    assert total == 80

    raised = False
    try:
        await llm_client._reserve(day, aid, 50, 100, now, "chat")
    except llm_client.LLMCapExceeded:
        raised = True
    assert raised

    async with get_session() as s:
        row = await s.scalar(
            select(GrokDailyCost).where(
                GrokDailyCost.day == day,
                GrokDailyCost.account_id == aid,
                GrokDailyCost.provider == "chat",
            )
        )
    assert row is not None
    assert row.cost_cents == 80
    assert row.is_capped is True


async def case_reserve_commits_is_capped_on_oversized_first_call() -> None:
    aid = "inv_llm_cap_first"
    await _seed(aid)
    day = "2026-12-16"
    now = datetime(2026, 12, 16, 10, 0, 0)

    raised = False
    try:
        await llm_client._reserve(day, aid, 150, 100, now, "chat")
    except llm_client.LLMCapExceeded:
        raised = True
    assert raised

    async with get_session() as s:
        row = await s.scalar(
            select(GrokDailyCost).where(
                GrokDailyCost.day == day,
                GrokDailyCost.account_id == aid,
                GrokDailyCost.provider == "chat",
            )
        )
    assert row is not None
    assert row.cost_cents == 0
    assert row.call_count == 0
    assert row.is_capped is True


if __name__ == "__main__":
    _harness.run()
