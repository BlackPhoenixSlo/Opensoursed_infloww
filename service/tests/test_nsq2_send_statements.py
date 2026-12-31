#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import _harness

_harness.bootstrap()

from sqlalchemy import event as sa_event, func, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import attribution  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import AccountAiConfig, Employee, Fan, Message  # noqa: E402

AID = fx.seed_two_agencies()["creator_a"]
FAN = 87
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


async def _set_yield(minutes: int | None) -> None:
    async with get_session() as s:
        cfg = await s.get(AccountAiConfig, AID)
        if cfg is None:
            cfg = AccountAiConfig(account_id=AID)
            s.add(cfg)
        cfg.webhook_config_json = None if minutes is None else json.dumps({"manual_yield_minutes": minutes})
        await s.commit()


async def _send(message_id: int, employee_id: int) -> tuple[list[str], float]:
    _sql.clear()
    t0 = datetime.now(UTC).replace(tzinfo=None)
    await attribution.write_outbound_attribution(
        account_id=AID, fan_id=FAN, message_id=message_id, sent_by_employee_id=employee_id,
        body="hi", price_cents=0, created_at=t0)
    seen = list(_sql)
    async with get_session() as s:
        until = (await s.get(Fan, (AID, FAN))).automation_paused_until
        n = (await s.execute(select(func.count()).select_from(Message).where(
            Message.account_id == AID, Message.message_id == message_id))).scalar_one()
    assert n == 1, n
    return seen, (until - t0).total_seconds()


def _cfg_reads(sql: list[str]) -> int:
    return sum("FROM account_ai_config" in q for q in sql)


def case_human_send_reads_the_yield_setting_once_per_change():
    async def go():
        async with get_session() as s:
            s.add(Employee(display_name="Automation", is_active=False))
            human = Employee(display_name="Human", is_active=True)
            s.add(human)
            await s.commit()
            emp = human.id
        await _set_yield(None)
        _, pause = await _send(990001, emp)
        assert 59 <= pause <= 65, pause
        sql, pause = await _send(990002, emp)
        assert 59 <= pause <= 65, pause
        assert _cfg_reads(sql) == 0, sql
        assert sum(q.startswith("BEGIN IMMEDIATE") for q in sql) == 1, sql

        await _set_yield(5)
        sql, pause = await _send(990003, emp)
        assert _cfg_reads(sql) == 1 and 299 <= pause <= 305, (pause, sql)
        sql, pause = await _send(990004, emp)
        assert _cfg_reads(sql) == 0 and 299 <= pause <= 305, (pause, sql)
        assert (await webhook_dispatch._load_config(AID)) == webhook_dispatch._parse_webhook_config(
            AID, json.dumps({"manual_yield_minutes": 5}))
    asyncio.run(go())


def case_unreadable_setting_keeps_the_default_pause():
    async def boom(*_a, **_k):
        raise RuntimeError("db")
    real, webhook_dispatch.raw_config = webhook_dispatch.raw_config, boom
    try:
        assert asyncio.run(attribution._manual_yield_seconds(AID)) == 60
    finally:
        webhook_dispatch.raw_config = real


_harness.run()
