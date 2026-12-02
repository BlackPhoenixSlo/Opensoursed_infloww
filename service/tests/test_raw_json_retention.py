#!/usr/bin/env python3
import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import db_retention  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message  # noqa: E402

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
    assert not hasattr(db_retention, "_raw_json_sweep")


_harness.run()
