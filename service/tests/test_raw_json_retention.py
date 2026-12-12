#!/usr/bin/env python3
import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import db_retention  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, EventInbox, Message  # noqa: E402

ACCT = "acct_raw"


async def _seed() -> None:
    async with get_session() as s:
        await s.execute(Message.__table__.delete())
        await s.execute(Account.__table__.delete().where(Account.id == ACCT))
        s.add(Account(id=ACCT))
        for mid, days in enumerate((400, 90, 10, 0), start=1):
            s.add(Message(account_id=ACCT, fan_id=1, message_id=mid, direction="out",
                          created_at=datetime.utcnow() - timedelta(days=days),
                          raw_json='{"queueId": 123}'))
        await s.commit()


async def _kept() -> int:
    async with get_session() as s:
        return int((await s.execute(select(func.count()).select_from(Message).where(
            Message.raw_json == '{"queueId": 123}'))).scalar() or 0)


async def case_no_sweep_nulls_messages_raw_json() -> None:
    await _seed()
    await db_retention.evict_payloads_once(budget_bytes=0, floor_s=0, batch=2)
    await db_retention.prune_event_inbox_once(max_age_s=1, batch=2)
    await db_retention._audit_retention_sweep()
    assert await _kept() == 4


async def case_toast_claim_keys_outlive_the_event_cap() -> None:
    async with get_session() as s:
        await s.execute(EventInbox.__table__.delete())
        await s.execute(Account.__table__.delete().where(Account.id == ACCT))
        s.add(Account(id=ACCT))
        for key, etype, days in (("toasts:a:1", "toasts", 3), ("toasts:a:2", "toasts", 15), (None, "toasts", 3),
                                 ("m:1", "api2_chat_message", 3), ("toasts:a:3", "toasts", 0)):
            s.add(EventInbox(account_id=ACCT, source="of_ws", event_type=etype, provider_event_id=key,
                             payload_json="{}", received_at=datetime.utcnow() - timedelta(days=days)))
        await s.commit()
    await db_retention.prune_event_inbox_once(max_age_s=2 * 86400, batch=1)
    async with get_session() as s:
        kept = sorted((await s.execute(select(EventInbox.provider_event_id))).scalars())
    assert kept == ["toasts:a:1", "toasts:a:3"], kept



async def case_byte_budget_evicts_claim_keys_last_oldest_first() -> None:
    async with get_session() as s:
        await s.execute(EventInbox.__table__.delete())
        await s.execute(Account.__table__.delete().where(Account.id == ACCT))
        s.add(Account(id=ACCT))
        for key, etype, days, body in (("toasts:a:2", "toasts", 5, "{}"), ("toasts:a:1", "toasts", 3, "{}"),
                                       ("m:1", "api2_chat_message", 3, "x" * 100), ("toasts:a:3", "toasts", 0, "{}")):
            s.add(EventInbox(account_id=ACCT, source="of_ws", event_type=etype, provider_event_id=key,
                             payload_json=body, received_at=datetime.utcnow() - timedelta(days=days)))
        await s.commit()

    async def kept() -> list:
        async with get_session() as s:
            return sorted((await s.execute(select(EventInbox.provider_event_id))).scalars())
    await db_retention.evict_payloads_once(budget_bytes=50, floor_s=2 * 86400, batch=1)
    assert await kept() == ["toasts:a:1", "toasts:a:2", "toasts:a:3"]
    got = await db_retention.evict_payloads_once(budget_bytes=4, floor_s=2 * 86400, batch=1)
    assert await kept() == ["toasts:a:1", "toasts:a:3"] and not got["floor_bound"], got


_harness.run()
