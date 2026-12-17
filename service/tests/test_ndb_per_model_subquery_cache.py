import _harness
_harness.bootstrap()

import asyncio
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import event

import accounts as account_registry
import auth
import read_cache
import stats_per_model as spm
import tx_rollup
from db.engine import engine, get_session
from db.models import Account, Employee, Fan, Message, Transaction, User, UserAccount

_harness.make_client()

OWNER_ID = uuid.uuid4().hex
AID_1 = "acct_ndb_pm_1"
AID_2 = "acct_ndb_pm_2"


async def _seed() -> int:
    now = datetime(2026, 12, 10, 12, 0, 0)
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_pm_owner", password="pw"))
        emp = Employee(display_name="Chatter", color="#112233", is_active=True, user_id=OWNER_ID)
        s.add(emp)
        await s.flush()
        for aid in (AID_1, AID_2):
            s.add(Account(id=aid, nickname=f"Model {aid}", color="#aaaaaa"))
            s.add(UserAccount(user_id=OWNER_ID, account_id=aid))
            s.add(Fan(
                account_id=aid, fan_id=501, of_username="fan501",
                subscribed_at=now - timedelta(days=5),
                subscription_expires_at=now + timedelta(days=25),
            ))
            s.add(Transaction(
                account_id=aid, fan_id=501, kind="subscription", amount_cents=1500, currency="USD",
                occurred_at=now - timedelta(days=2), status="cleared", source="ledger",
            ))
            s.add(Message(
                account_id=aid, fan_id=501, message_id=9001, direction="out",
                body="hi", created_at=now - timedelta(days=1), sent_by_employee_id=emp.id,
            ))
        return emp.id


EMP_ID = asyncio.run(_seed())
for _aid in (AID_1, AID_2):
    d = account_registry.ACCOUNTS_DIR / _aid
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(_aid, nickname=f"Model {_aid}")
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


def case_single_account_message_write_reuses_cached_active_subs_and_other_account_msgs():
    read_cache.invalidate_all()
    ctx_tok = auth._request_user.set(
        auth.AuthedUser(OWNER_ID, "ndb_pm_owner", frozenset({AID_1, AID_2}), False)
    )
    try:
        r1, cold_sqls = _capture(lambda: spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False))
        assert len(r1["per_model"]) == 2
        assert len([q for q in cold_sqls if "subscription_expires_at" in q]) == 1, cold_sqls
        assert len([q for q in cold_sqls if "FROM messages" in q]) == 1, cold_sqls

        async def _send_msg():
            async with get_session() as s:
                s.add(Message(
                    account_id=AID_1, fan_id=501, message_id=9002, direction="out",
                    body="hey", created_at=datetime(2026, 12, 10, 13, 0, 0), sent_by_employee_id=EMP_ID,
                ))

        asyncio.run(_send_msg())
        r2, sqls = _capture(lambda: spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False))
        by_id = {x["account_id"]: x for x in r2["per_model"]}
        assert by_id[AID_1]["messages_sent"] == 2 and by_id[AID_2]["messages_sent"] == 1, by_id
        fan_sub_sqls = [q for q in sqls if "subscription_expires_at" in q]
        assert not fan_sub_sqls, f"expected 0 active_subs queries after message insert, got {fan_sub_sqls}"
        msg_sqls = [q for q in sqls if "FROM messages" in q]
        assert len(msg_sqls) == 1, f"expected only 1 account message query (AID_1), got {len(msg_sqls)}: {msg_sqls}"
    finally:
        auth._request_user.reset(ctx_tok)


def case_concurrent_cold_per_model_coalesces_to_one_execution():
    read_cache.invalidate_all()

    async def _go():
        ctx_tok = auth._request_user.set(
        auth.AuthedUser(OWNER_ID, "ndb_pm_owner", frozenset({AID_1, AID_2}), False)
    )
        try:
            calls = 0
            orig_ws = tx_rollup.window_sums
            gate = asyncio.Event()

            async def _slow_ws(*a, **kw):
                nonlocal calls
                calls += 1
                await gate.wait()
                return await orig_ws(*a, **kw)

            with patch.object(tx_rollup, "window_sums", _slow_ws):
                tasks = [
                    asyncio.create_task(
                        spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False)
                    )
                    for _ in range(4)
                ]
                await asyncio.sleep(0.05)
                gate.set()
                res = await asyncio.gather(*tasks)
            return calls, res
        finally:
            auth._request_user.reset(ctx_tok)

    calls, res = asyncio.run(_go())
    assert calls == 1, f"expected 4 concurrent cold per_model calls to coalesce to 1 DB run, got {calls}"
    assert all(r == res[0] for r in res)


def case_waiter_cancel_and_midflight_invalidation():
    read_cache.invalidate_all()

    async def _go():
        ctx_tok = auth._request_user.set(
            auth.AuthedUser(OWNER_ID, "ndb_pm_owner", frozenset({AID_1, AID_2}), False)
        )
        try:
            calls = 0
            started = asyncio.Event()
            gate = asyncio.Event()
            orig_ws = tx_rollup.window_sums

            async def _slow_ws(*a, **kw):
                nonlocal calls
                calls += 1
                started.set()
                await gate.wait()
                return await orig_ws(*a, **kw)

            with patch.object(tx_rollup, "window_sums", _slow_ws):
                leader = asyncio.create_task(
                    spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False)
                )
                waiter1 = asyncio.create_task(
                    spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False)
                )
                waiter2 = asyncio.create_task(
                    spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False)
                )
                await started.wait()
                await asyncio.sleep(0.02)
                waiter1.cancel()
                try:
                    await waiter1
                except asyncio.CancelledError:
                    pass
                read_cache.invalidate_tables(("transactions",))
                after_inv = asyncio.create_task(
                    spm.per_model(from_="2026-12-01", to="2026-12-15", account_id=None, engagement=False)
                )
                await asyncio.sleep(0.02)
                gate.set()
                r_lead, r_w2, r_post = await asyncio.gather(leader, waiter2, after_inv)
            return calls, r_lead, r_w2, r_post
        finally:
            auth._request_user.reset(ctx_tok)

    calls, r_lead, r_w2, r_post = asyncio.run(_go())
    assert calls == 2, f"expected pre + post invalidation flights, got {calls}"
    assert r_lead == r_w2 and r_post == r_lead


def case_default_window_subcaches_reuse_bucket_keys_and_respect_employees():
    read_cache.invalidate_all()
    ctx_tok = auth._request_user.set(
        auth.AuthedUser(OWNER_ID, "ndb_pm_owner", frozenset({AID_1, AID_2}), False)
    )
    ticks = [datetime(2026, 12, 10, 12, 0, i, i * 1000) for i in range(1, 7)]
    idx = {"i": 0}

    class _FakeDT(datetime):
        @classmethod
        def utcnow(cls):
            val = ticks[min(idx["i"], len(ticks) - 1)]
            idx["i"] += 1
            return val

    try:
        with patch.object(spm, "datetime", _FakeDT):
            r0, _ = _capture(lambda: spm.per_model(from_=None, to=None, account_id=None, engagement=False))
            assert len(r0["per_model"]) == 2
            entries_after_first = len(read_cache._entries)
            for k in range(4):
                async def _bump(n=k):
                    async with get_session() as s:
                        s.add(Message(
                            account_id=AID_1, fan_id=501, message_id=9100 + n, direction="out",
                            body=f"tick {n}", created_at=datetime(2026, 12, 10, 11, 0, n),
                            sent_by_employee_id=EMP_ID,
                        ))

                asyncio.run(_bump())
                _, sqls = _capture(lambda: spm.per_model(from_=None, to=None, account_id=None, engagement=False))
                assert not [q for q in sqls if "subscription_expires_at" in q], sqls
                msg_sqls = [q for q in sqls if "FROM messages" in q]
                assert len(msg_sqls) == 1, f"call {k + 2} expected 1 msg query, got {len(msg_sqls)}"
            assert len(read_cache._entries) == entries_after_first, (
                f"default-window sub-caches grew: {entries_after_first} -> {len(read_cache._entries)}"
            )

            read_cache.invalidate_tables(("employees",))
            _, emp_sqls = _capture(lambda: spm.per_model(from_=None, to=None, account_id=None, engagement=False))
            assert not [q for q in emp_sqls if "subscription_expires_at" in q], emp_sqls
            emp_msg_sqls = [q for q in emp_sqls if "FROM messages" in q]
            assert len(emp_msg_sqls) == 1, f"employees bump must refresh chatter msgs in 1 batched query: {emp_msg_sqls}"
    finally:
        auth._request_user.reset(ctx_tok)


if __name__ == "__main__":
    _harness.run(
        case_single_account_message_write_reuses_cached_active_subs_and_other_account_msgs,
        case_concurrent_cold_per_model_coalesces_to_one_execution,
        case_waiter_cancel_and_midflight_invalidation,
        case_default_window_subcaches_reuse_bucket_keys_and_respect_employees,
    )
