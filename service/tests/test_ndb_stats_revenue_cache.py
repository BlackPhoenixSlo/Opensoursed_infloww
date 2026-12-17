import _harness
_harness.bootstrap()

import asyncio
import uuid
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import event

import accounts as account_registry
import auth
import read_cache
import stats
import tx_rollup
from db.engine import engine, get_session
from db.models import Account, Message, Transaction, User, UserAccount

_harness.make_client()

OWNER_ID = uuid.uuid4().hex
AID = "acct_ndb_rev_cache"


def _seed():
    async def _go():
        async with get_session() as s:
            s.add(User(id=OWNER_ID, username="ndb_rev_owner", password="pw"))
            s.add(Account(id=AID, nickname="Rev Model", color="#aaaaaa"))
            s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
            s.add(Transaction(
                account_id=AID, fan_id=101, kind="tip", amount_cents=2500, currency="USD",
                occurred_at=datetime(2026, 12, 10, 12, 0, 0), status="cleared", source="ledger",
            ))
    asyncio.run(_go())
    d = account_registry.ACCOUNTS_DIR / AID
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(AID, nickname="Rev Model")
    (d / "latest.json").write_text('{"session": "s.json"}')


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


def case_revenue_caches_in_read_cache_and_coalesces_concurrent_misses():
    read_cache.invalidate_all()
    tok = auth._request_user.set(auth.AuthedUser(OWNER_ID, "ndb_rev_owner", frozenset({AID}), False))
    try:
        kw = dict(account_id=AID, from_="2026-12-01", to="2026-12-15", group_by="day", include_net=False, by_kind=False, status="tracked")
        r1, sql1 = _capture(lambda: stats.revenue(**kw))
        assert r1["rows"] and any("tx_daily" in q or "transactions" in q for q in sql1), (r1, sql1)

        r2, sql2 = _capture(lambda: stats.revenue(**kw))
        assert r2 == r1
        assert not [q for q in sql2 if "tx_daily" in q or "tx_hourly" in q or "transactions" in q], sql2

        async def _send_msg():
            async with get_session() as s:
                s.add(Message(
                    account_id=AID, fan_id=101, message_id=9001, direction="out",
                    body="hi", created_at=datetime(2026, 12, 10, 13, 0, 0),
                ))
        asyncio.run(_send_msg())
        r3, sql3 = _capture(lambda: stats.revenue(**kw))
        assert r3 == r1
        assert not [q for q in sql3 if "tx_daily" in q or "tx_hourly" in q or "transactions" in q], sql3

        async def _add_tx():
            async with get_session() as s:
                s.add(Transaction(
                    account_id=AID, fan_id=102, kind="tip", amount_cents=1000, currency="USD",
                    occurred_at=datetime(2026, 12, 11, 12, 0, 0), status="cleared", source="ledger",
                ))
        asyncio.run(_add_tx())
        r4, sql4 = _capture(lambda: stats.revenue(**kw))
        assert r4 != r1 and any("tx_daily" in q or "transactions" in q for q in sql4), (r4, sql4)

        read_cache.invalidate_all()

        async def _concurrent():
            calls = 0
            gate = asyncio.Event()
            orig_ws = tx_rollup.window_sums

            async def _slow_ws(*a, **kw):
                nonlocal calls
                calls += 1
                await gate.wait()
                return await orig_ws(*a, **kw)

            with patch.object(tx_rollup, "window_sums", _slow_ws):
                tasks = [
                    asyncio.create_task(stats.revenue(**kw))
                    for _ in range(4)
                ]
                await asyncio.sleep(0.05)
                gate.set()
                res = await asyncio.gather(*tasks)
            return calls, res

        calls, res = asyncio.run(_concurrent())
        assert calls <= 2, f"expected 4 concurrent revenue calls to coalesce (<=2 window_sums calls), got {calls}"
        assert all(x == r4 for x in res)
    finally:
        auth._request_user.reset(tok)


def case_waiter_cancel_and_midflight_invalidation():
    read_cache.invalidate_all()
    tok = auth._request_user.set(auth.AuthedUser(OWNER_ID, "ndb_rev_owner", frozenset({AID}), False))
    try:
        kw = dict(account_id=AID, from_="2026-12-01", to="2026-12-15", group_by="day", include_net=False, by_kind=False, status="tracked")

        async def _go():
            started = asyncio.Event()
            gate = asyncio.Event()
            orig_unc = stats._revenue_uncached
            calls = 0

            async def _slow_unc(**kwargs):
                nonlocal calls
                calls += 1
                started.set()
                await gate.wait()
                return await orig_unc(**kwargs)

            with patch.object(stats, "_revenue_uncached", _slow_unc):
                leader = asyncio.create_task(stats.revenue(**kw))
                waiter1 = asyncio.create_task(stats.revenue(**kw))
                waiter2 = asyncio.create_task(stats.revenue(**kw))
                await started.wait()
                await asyncio.sleep(0.02)
                waiter1.cancel()
                try:
                    await waiter1
                except asyncio.CancelledError:
                    pass
                read_cache.invalidate_tables(("transactions",))
                after_inv = asyncio.create_task(stats.revenue(**kw))
                await asyncio.sleep(0.02)
                gate.set()
                r_lead, r_w2, r_post = await asyncio.gather(leader, waiter2, after_inv)
            return calls, r_lead, r_w2, r_post

        calls, r_lead, r_w2, r_post = asyncio.run(_go())
        assert calls == 2, f"expected pre-invalidation + post-invalidation flights, got {calls}"
        assert r_lead["rows"] and r_w2 == r_lead and r_post == r_lead
    finally:
        auth._request_user.reset(tok)


if __name__ == "__main__":
    _seed()
    _harness.run(
        case_revenue_caches_in_read_cache_and_coalesces_concurrent_misses,
        case_waiter_cancel_and_midflight_invalidation,
    )
