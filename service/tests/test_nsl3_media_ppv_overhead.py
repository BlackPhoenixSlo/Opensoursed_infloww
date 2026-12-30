#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio
import threading
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.engine import Engine

import of_consent
import ownership
import read_cache
from db.engine import get_session
from db.models import Account, Fan, VaultItem, VaultSend

AID = "779501"
FAN_CLEAN = 88001
FAN_OWNER = 88002
NOW = datetime(2026, 12, 29, 12, 0, 0)


async def _seed():
    async with get_session() as s:
        s.add(Account(id=AID))
        s.add(Fan(account_id=AID, fan_id=FAN_CLEAN))
        s.add(Fan(account_id=AID, fan_id=FAN_OWNER))
        s.add(VaultItem(account_id=AID, media_id=88100, kind="video", created_at=NOW))
        s.add(VaultItem(account_id=AID, media_id=88101, kind="photo", created_at=NOW))
        s.add(VaultSend(account_id=AID, fan_id=FAN_OWNER, media_id=88100, price_cents=1500,
                        was_purchased=True, sent_at=NOW))
        await of_consent.record(s, AID, True, user_id="u1", username="owner", employee_id=None, at=NOW)


asyncio.run(_seed())


def _capture_sql(fn):
    stmts: list[str] = []

    def _before(_conn, _cursor, stmt, *_rest):
        stmts.append(stmt)

    event.listen(Engine, "before_cursor_execute", _before)
    try:
        return fn(), stmts
    finally:
        event.remove(Engine, "before_cursor_execute", _before)


def case_of_consent_auto_accept_cached_and_invalidated_on_record():
    read_cache.invalidate_all()
    assert of_consent.auto_accept(AID) is True
    val, stmts = _capture_sql(lambda: [of_consent.auto_accept(AID) for _ in range(10)])
    assert val == [True] * 10
    consent_q = [s for s in stmts if "of_consent_accepts" in s]
    assert not consent_q, f"expected 0 SQL queries on warm auto_accept, got {len(consent_q)}"

    async def _set(enabled: bool):
        async with get_session() as s:
            await of_consent.record(s, AID, enabled, user_id="u1", username="owner", employee_id=None, at=NOW)

    asyncio.run(_set(False))
    assert of_consent.auto_accept(AID) is False
    val2, stmts2 = _capture_sql(lambda: [of_consent.auto_accept(AID) for _ in range(5)])
    assert val2 == [False] * 5 and not [s for s in stmts2 if "of_consent_accepts" in s]

    asyncio.run(_set(True))
    assert of_consent.auto_accept(AID) is True


def case_of_consent_thread_safe_concurrent_reads():
    errors = []

    def worker():
        try:
            for _ in range(40):
                assert isinstance(of_consent.auto_accept(AID), bool)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert not errors, errors


def case_resale_verdict_skips_vault_items_when_fan_owns_none():
    read_cache.invalidate_all()
    live_called = [0]

    async def live_kinds(ids):
        live_called[0] += 1
        return {m: "photo" for m in ids}

    v, stmts = _capture_sql(lambda: asyncio.run(
        ownership.resale_verdict(AID, FAN_CLEAN, [88100, 88101, 88999], live_kinds=live_kinds)
    ))
    assert not v.blocked, v
    assert live_called[0] == 0, live_called
    vault_q = [s for s in stmts if "vault_items" in s]
    assert not vault_q, f"expected 0 vault_items queries when fan owns none, got {vault_q}"

    v_block = asyncio.run(ownership.resale_verdict(AID, FAN_OWNER, [88100, 88101]))
    assert v_block.blocked and v_block.reason == ownership.RESALE_OWNED_VIDEO, v_block


if __name__ == "__main__":
    _harness.run()
