#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import fan_lease  # noqa: E402
from automations import (  # noqa: E402
    _fan_notes,
    fan_state,
    full_ai_live,
    full_ai_settle,
    promo_reactivate,
)
from db.engine import engine, get_session  # noqa: E402
from db.models import Fan, FanProfile, PromoKeepState, VaultSend  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _writes() -> list[str]:
    return [
        q for q in _sql
        if q.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE"))
    ]


def case_full_ai_reap_zero_writes_when_nothing_dead():
    _sql.clear()
    n = asyncio.run(full_ai_live.reap(AID))
    assert n == 0
    wr = _writes()
    assert len(wr) == 0, f"full_ai_live.reap took write locks on empty state: {wr}"


def case_promo_observe_and_note_wait_zero_writes_when_unchanged():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(PromoKeepState(account_id=AID, read_at=now, wait_reason="same_reason"))

    asyncio.run(_seed())
    _sql.clear()
    asyncio.run(promo_reactivate._observe(AID, None, set(), now, persist=True))
    asyncio.run(promo_reactivate._note_wait(AID, "same_reason"))
    wr = _writes()
    assert len(wr) == 0, f"promo_reactivate wrote on unchanged state: {wr}"


def case_release_fan_lease_zero_writes_when_absent_and_empty_cooldown_zero_sql():
    _sql.clear()
    asyncio.run(fan_lease.release_fan_lease(AID, 999991))
    assert len(_writes()) == 0, f"release_fan_lease wrote for missing lease: {_writes()}"

    _sql.clear()
    assert asyncio.run(fan_lease.fans_on_cooldown(AID, [])) == set()
    assert len(_sql) == 0, f"fans_on_cooldown queried DB on empty list: {_sql}"


def case_fan_state_no_dummy_self_update_and_notes_vault_sends_zero_noop_writes():
    fan_id = 777001

    async def _seed():
        async with get_session() as s:
            s.add(Fan(account_id=AID, fan_id=fan_id, custom_fields="{}"))
            s.add(FanProfile(account_id=AID, fan_id=fan_id, last_applied_notes=None))
            s.add(VaultSend(
                account_id=AID, fan_id=fan_id, media_id=555, message_id=888001,
                price_cents=1000, was_purchased=True,
            ))

    asyncio.run(_seed())
    _sql.clear()
    asyncio.run(fan_state.set_fan_state(AID, fan_id, "k1", {"v": 1}))
    fan_updates = [q for q in _sql if q.lstrip().upper().startswith("UPDATE FANS")]
    assert len(fan_updates) == 1, f"expected 1 UPDATE fans (no dummy self-UPDATE), got {len(fan_updates)}: {fan_updates}"

    async def _check_notes_and_vault():
        async with get_session() as s:
            await _fan_notes.mark_note_unpushed(s, AID, fan_id, {"occupation"})
            row = SimpleNamespace(offer_media_json='{"locked": [555]}', offer_price_cents=1000)
            await full_ai_settle.record_vault_sends(s, AID, fan_id, 888001, row, bought=True)

    _sql.clear()
    asyncio.run(_check_notes_and_vault())
    assert len(_writes()) == 0, f"mark_note_unpushed / record_vault_sends ran 0-row writes: {_writes()}"


_harness.run()
