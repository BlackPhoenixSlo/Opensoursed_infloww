#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import event as sa_event, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import automation_executor as ax  # noqa: E402
from automations import full_ai_live  # noqa: E402
import job_queue  # noqa: E402
import permission_cache  # noqa: E402
import settings_schema  # noqa: E402
import transaction_ingest as ti  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import AccountAiConfig, AutomationRule, MassRun  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _track(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


def _matching(qs: list[str], table: str) -> list[str]:
    low = table.lower()
    return [q for q in qs if q.lstrip().upper().startswith("SELECT") and low in q.lower()]


def case_settings_applied_batched_cached_and_invalidated():
    owner = fx.login_owner("agency_a_owner")
    permission_cache.invalidate()
    r1, q1 = _track(lambda: owner.get("/admin/settings/applied", headers={"x-account-id": AID}))
    assert r1.status_code == 200, r1.text
    us1 = _matching(q1, "user_settings")
    assert len(us1) <= 1, f"cold /admin/settings/applied ran {len(us1)} user_settings queries: {us1}"

    r2, q2 = _track(lambda: owner.get("/admin/settings/applied", headers={"x-account-id": AID}))
    assert r2.status_code == 200 and r2.json() == r1.json(), r2.text
    us2 = _matching(q2, "user_settings")
    assert len(us2) == 0, f"warm /admin/settings/applied ran {len(us2)} user_settings queries: {us2}"

    r_put = owner.put("/admin/settings/preferences", json={"week_start": "sunday"})
    assert r_put.status_code == 200, r_put.text
    r3 = owner.get("/admin/settings/applied", headers={"x-account-id": AID})
    assert r3.status_code == 200 and r3.json()["preferences"]["week_start"] == "sunday", r3.json()


def case_settings_versions_cached_and_invalidated():
    owner = fx.login_owner("agency_a_owner")
    r_put = owner.put("/admin/settings/time-tracking", json={
        "enabled": True, "clock_in_reminder": False, "auto_clock_out_minutes": 45, "role_ids": ["owner"],
    })
    assert r_put.status_code == 200, r_put.text

    async def _read():
        async with get_session() as s:
            return await settings_schema.applied_blob(s, IDS["agency_a_owner"], "time-tracking")

    permission_cache.invalidate()
    b1, q1 = _track(lambda: asyncio.run(_read()))
    assert b1["auto_clock_out_minutes"] == 45
    assert len(_matching(q1, "settings_versions")) == 1

    b2, q2 = _track(lambda: asyncio.run(_read()))
    assert b2 == b1
    assert len(_matching(q2, "settings_versions")) == 0, q2

    assert owner.put("/admin/settings/time-tracking", json={
        "enabled": True, "clock_in_reminder": False, "auto_clock_out_minutes": 20, "role_ids": ["owner"],
    }).status_code == 200
    assert asyncio.run(_read())["auto_clock_out_minutes"] == 20


def _clear_caches() -> None:
    permission_cache.invalidate()


def case_account_health_shared_cache_and_invalidation():
    _clear_caches()

    async def _all_reads():
        return (
            await account_health.deactivated_ids(),
            await account_health.dead_session_map(),
            await account_health.is_deactivated(AID),
            await account_health.is_session_dead(AID),
            await account_health.due_probe_ids(60),
        )

    _, q1 = _track(lambda: asyncio.run(_all_reads()))
    ah1 = _matching(q1, "account_health")
    assert len(ah1) == 1, f"expected 1 shared account_health query, got {len(ah1)}: {ah1}"

    _, q2 = _track(lambda: asyncio.run(_all_reads()))
    ah2 = _matching(q2, "account_health")
    assert len(ah2) == 0, f"expected 0 warm account_health queries, got {len(ah2)}: {ah2}"

    assert asyncio.run(account_health.deactivate(AID)) is True
    assert asyncio.run(account_health.is_deactivated(AID)) is True
    assert AID in asyncio.run(account_health.deactivated_ids())

    async def _core_clear():
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE account_health SET deactivated_at = NULL WHERE account_id = :a"), {"a": AID})
    asyncio.run(_core_clear())
    assert asyncio.run(account_health.is_deactivated(AID)) is False

    import agency_copy
    from db import of_writer

    async def _immediate_deactivate():
        async with of_writer.immediate() as conn:
            await conn.execute(
                text("UPDATE account_health SET deactivated_at = :at WHERE account_id = :a"),
                {"at": datetime.utcnow(), "a": AID},
            )
            assert await account_health.is_deactivated(AID) is False
    asyncio.run(_immediate_deactivate())
    assert asyncio.run(account_health.is_deactivated(AID)) is True

    async def _raw_clear():
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE account_health SET deactivated_at = NULL WHERE account_id = :a"), {"a": AID})
    asyncio.run(_raw_clear())
    assert asyncio.run(account_health.is_deactivated(AID)) is False

    before_gen = account_health._health_cache.generation()
    agency_copy._notify_apply("", {"account_health"}, set())
    assert account_health._health_cache.generation() > before_gen


def case_automation_rules_and_inbound_dispatch_cached_and_invalidated():
    _clear_caches()

    async def _rule_reads():
        return (
            await job_queue.enabled_rule_id(AID, "full_ai_chat"),
            await ti._seller_account_ids(),
            await full_ai_live.live_accounts(),
            await ax._materialize_due_rules(),
        )

    _, q1 = _track(lambda: asyncio.run(_rule_reads()))
    ar1 = _matching(q1, "automation_rules")
    assert len(ar1) == 1, f"expected 1 shared automation_rules query, got {len(ar1)}: {ar1}"

    _, q2 = _track(lambda: asyncio.run(_rule_reads()))
    ar2 = _matching(q2, "automation_rules")
    assert len(ar2) == 0, f"expected 0 warm automation_rules queries, got {len(ar2)}: {ar2}"

    async def _add_rule():
        async with get_session() as s:
            r = AutomationRule(
                account_id=AID, name="test-rule", kind="full_ai_chat",
                trigger_json=json.dumps({"mode": "live"}), steps_json="{}", is_enabled=True,
            )
            s.add(r)
            await s.flush()
            return r.id
    rid = asyncio.run(_add_rule())
    assert asyncio.run(job_queue.enabled_rule_id(AID, "full_ai_chat")) == rid
    assert AID in asyncio.run(full_ai_live.live_accounts())

    async def _disable_rule():
        async with get_session() as s:
            await s.execute(text("DELETE FROM automation_rules WHERE id = :id"), {"id": rid})
    asyncio.run(_disable_rule())
    assert asyncio.run(job_queue.enabled_rule_id(AID, "full_ai_chat")) is None

    asyncio.run(webhook_dispatch.on_inbound_message(AID, 555, 1))
    _, q_in = _track(lambda: asyncio.run(webhook_dispatch.on_inbound_message(AID, 555, 2)))
    assert len(q_in) == 0, f"warm on_inbound_message ran {len(q_in)} queries: {q_in}"

    async def _add_cfg_and_mass():
        async with get_session() as s:
            s.add(AccountAiConfig(account_id=AID, webhook_config_json=json.dumps({"enabled": True})))
            s.add(MassRun(account_id=AID, sent_at=datetime.utcnow(), status="ok"))
    asyncio.run(_add_cfg_and_mass())
    assert asyncio.run(webhook_dispatch._load_config(AID)) == {"enabled": True}
    assert asyncio.run(webhook_dispatch._blasted_recently(AID)) is True


def case_cache_bounds_and_ttl():
    assert 0 < permission_cache.TTL_S <= 15.0, permission_cache.TTL_S
    assert permission_cache.MAX_ENTRIES <= 4096
    assert "users" not in permission_cache.TABLES
    c = permission_cache.TableCache(frozenset({"_nsq_dummy"}), max_entries=2)
    g = c.generation()
    for i in range(4):
        c.store(("k", i), i, g)
    assert len(c._entries) <= 2


_harness.run()
