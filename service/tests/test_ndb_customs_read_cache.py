import _harness
_harness.bootstrap()

import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import event

import customs_api
import read_cache
from db.engine import engine, get_session
from db.models import Account, Fan, Message, Transaction

_AID = "ndb_cust_cache_acct"


def _seed():
    async def _go():
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Account(id=_AID, nickname="Cust Cache"))
            s.add(Fan(
                account_id=_AID, fan_id=101, of_display_name="Fan 101", of_username="fan101",
                lifetime_spend_cents=15_000, customs_owed_at=now - timedelta(hours=1),
            ))
            s.add(Transaction(
                account_id=_AID, fan_id=101, kind="tip", status="cleared",
                amount_cents=15_000, occurred_at=now - timedelta(hours=1), message_id=991,
            ))
    asyncio.run(_go())


def _capture(coro_fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, *_a):
        sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = asyncio.run(coro_fn())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_list_customs_caches_in_read_cache_and_coalesces_concurrent_misses():
    read_cache.invalidate_all()

    async def _scope(_aid):
        return [_AID], None

    with patch.object(customs_api, "report_scope_ids", _scope):
        r1, sql1 = _capture(lambda: customs_api.list_customs(_AID))
        assert r1["count"] == 1 and any("FROM fans" in q for q in sql1), (r1, sql1)

        r2, sql2 = _capture(lambda: customs_api.list_customs(_AID))
        assert r2 == r1
        assert not [q for q in sql2 if q.upper().startswith("SELECT")], sql2

        async def _send_msg():
            async with get_session() as s:
                s.add(Message(
                    account_id=_AID, fan_id=101, message_id=9201, direction="out",
                    body="hi", created_at=datetime.utcnow(),
                ))

        asyncio.run(_send_msg())
        r3, sql3 = _capture(lambda: customs_api.list_customs(_AID))
        assert r3 == r1
        assert not [q for q in sql3 if q.upper().startswith("SELECT")], sql3

        async def _patch_note():
            async with get_session() as s:
                fan = await s.get(Fan, (_AID, 101))
                fan.notes = "vip"

        asyncio.run(_patch_note())
        r4, sql4 = _capture(lambda: customs_api.list_customs(_AID))
        assert r4 == r1
        assert not any("FROM transactions" in q for q in sql4), sql4

        read_cache.invalidate_all()

        async def _concurrent():
            calls = 0
            gate = asyncio.Event()
            orig_unm = customs_api._unmarked

            async def _slow_unm(*a, **kw):
                nonlocal calls
                calls += 1
                await gate.wait()
                return await orig_unm(*a, **kw)

            with patch.object(customs_api, "_unmarked", _slow_unm):
                tasks = [asyncio.create_task(customs_api.list_customs(_AID)) for _ in range(4)]
                await asyncio.sleep(0.05)
                gate.set()
                results = await asyncio.gather(*tasks)
            return calls, results

        calls, results = asyncio.run(_concurrent())
        assert calls == 1, f"expected 4 concurrent calls to coalesce to 1 DB run, got {calls}"
        assert all(x == r1 for x in results)


def case_waiter_cancel_and_midflight_invalidation():
    read_cache.invalidate_all()

    async def _scope(_aid):
        return [_AID], None

    async def _go():
        started = asyncio.Event()
        gate = asyncio.Event()
        orig_unm = customs_api._unmarked
        calls = 0

        async def _slow_unm(*a, **kw):
            nonlocal calls
            calls += 1
            started.set()
            await gate.wait()
            return await orig_unm(*a, **kw)

        with patch.object(customs_api, "report_scope_ids", _scope), \
             patch.object(customs_api, "_unmarked", _slow_unm):
            leader = asyncio.create_task(customs_api.list_customs(_AID))
            waiter1 = asyncio.create_task(customs_api.list_customs(_AID))
            waiter2 = asyncio.create_task(customs_api.list_customs(_AID))
            await started.wait()
            await asyncio.sleep(0.02)
            waiter1.cancel()
            try:
                await waiter1
            except asyncio.CancelledError:
                pass
            read_cache.invalidate_tables(("transactions",))
            after_inv = asyncio.create_task(customs_api.list_customs(_AID))
            await asyncio.sleep(0.02)
            gate.set()
            r_lead, r_w2, r_post = await asyncio.gather(leader, waiter2, after_inv)
        return calls, r_lead, r_w2, r_post

    calls, r_lead, r_w2, r_post = asyncio.run(_go())
    assert calls == 2, f"expected pre-invalidation + post-invalidation flights, got {calls}"
    assert r_lead["count"] == 1 and r_w2 == r_lead and r_post == r_lead


if __name__ == "__main__":
    _seed()
    _harness.run(
        case_list_customs_caches_in_read_cache_and_coalesces_concurrent_misses,
        case_waiter_cancel_and_midflight_invalidation,
    )
