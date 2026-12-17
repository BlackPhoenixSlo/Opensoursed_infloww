import _harness
_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import event

import messages
import messages_query
import read_cache
from db.engine import engine, get_session
from db.models import Account, Fan, MassRun, Message

_AID = "ndb_pm_top_acct"
_AID_MIX = "ndb_pm_mix_acct"


def _seed():
    async def _go():
        base = datetime(2026, 12, 10, 12, 0, 0)
        async with get_session() as s:
            s.add(Account(id=_AID, nickname="PM Whale"))
            s.add(Fan(account_id=_AID, fan_id=101, of_username="fan101", of_display_name="Fan 101"))
            mid = 50000
            for r in range(25):
                mr = MassRun(account_id=_AID, status="ok", started_at=base - timedelta(hours=r))
                s.add(mr)
                await s.flush()
                mid += 1
                s.add(Message(
                    account_id=_AID, fan_id=101, message_id=mid, direction="out",
                    mass_run_id=mr.id, body=f"blast {r}", price_cents=1500, is_paid=False,
                    created_at=base - timedelta(hours=r),
                ))

            s.add(Account(id=_AID_MIX, nickname="PM Mix"))
            s.add(Fan(account_id=_AID_MIX, fan_id=201, of_username="fan201", of_display_name="Fan 201"))
            r_mix = MassRun(account_id=_AID_MIX, status="ok", started_at=base - timedelta(hours=10))
            s.add(r_mix)
            await s.flush()
            s.add(Message(
                account_id=_AID_MIX, fan_id=201, message_id=60001, direction="out",
                mass_run_id=r_mix.id, body="paid early", price_cents=1500, is_paid=False,
                created_at=base - timedelta(hours=10),
            ))
            s.add(Message(
                account_id=_AID_MIX, fan_id=201, message_id=60002, direction="out",
                mass_run_id=r_mix.id, body="free newer", price_cents=0, is_paid=False,
                created_at=base + timedelta(minutes=5),
            ))
            for i in range(4):
                mr = MassRun(account_id=_AID_MIX, status="ok", started_at=base - timedelta(hours=i + 1))
                s.add(mr)
                await s.flush()
                s.add(Message(
                    account_id=_AID_MIX, fan_id=201, message_id=60010 + i, direction="out",
                    mass_run_id=mr.id, body=f"normal {i}", price_cents=1500, is_paid=False,
                    created_at=base - timedelta(hours=i + 1),
                ))
    asyncio.run(_go())


def _capture(coro_fn):
    sqls: list[tuple[str, object]] = []

    def _before(_conn, _cur, stmt, params, *_a):
        sqls.append((" ".join(stmt.split()), params))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = asyncio.run(coro_fn())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_collapsed_mass_rows_caches_and_splits_tx_cache():
    read_cache.invalidate_all()
    start = datetime(2026, 12, 1, 0, 0, 0)
    end = datetime(2026, 12, 15, 0, 0, 0)

    async def _call():
        return await messages.list_paid_messages(
            request=None,
            from_=start.isoformat(), to=end.isoformat(), account_id=_AID,
            employee_id=None, status="all", type_="paid", direction="out",
            fan_id=None, fan_query=None, collapse_mass=True, format="json",
            limit=5, before_sent_at=None, before_id=None,
        )

    r1, sql1 = _capture(_call)
    assert len(r1["rows"]) == 5, len(r1["rows"])
    assert any("GROUP BY messages.account_id, messages.mass_run_id" in q for q, _ in sql1), sql1
    orig_body = r1["rows"][0]["body"]
    orig_user = r1["rows"][0]["fan"]["username"]
    r1["rows"][0]["body"] = "mutated"
    r1["rows"][0]["fan"]["username"] = "mutated"

    r2, sql2 = _capture(_call)
    assert r2["rows"][0]["body"] == orig_body and r2["rows"][0]["fan"]["username"] == orig_user
    assert not any("FROM messages" in q for q, _ in sql2), sql2

    read_cache.invalidate_tables(("transactions",))
    r3, sql3 = _capture(_call)
    assert r3 == r2
    agg_sqls3 = [q for q, _ in sql3 if "GROUP BY messages.account_id, messages.mass_run_id" in q]
    assert not agg_sqls3, f"transactions bump re-ran heavy agg query: {agg_sqls3}"


def case_mixed_paid_and_newer_free_message_keeps_full_run_order():
    read_cache.invalidate_all()
    start = datetime(2026, 12, 1, 0, 0, 0)
    end = datetime(2026, 12, 15, 0, 0, 0)

    async def _call():
        async with get_session() as s:
            return await messages_query._collapsed_mass_rows(
                s=s, start=start, end=end, account_ids=[_AID_MIX],
                employee_id=None, type_="paid", before=None, limit=3,
            )

    rows, _ = _capture(_call)
    bodies = [r["body"] for r in rows]
    assert bodies[0] == "paid early" and bodies[1:] == ["normal 0", "normal 1"], bodies


def case_concurrent_cold_misses_coalesce_and_survive_waiter_cancel():
    read_cache.invalidate_all()
    start = datetime(2026, 12, 1, 0, 0, 0)
    end = datetime(2026, 12, 15, 0, 0, 0)

    async def _run():
        async def _one():
            async with get_session() as s:
                return await messages_query._collapsed_mass_rows(
                    s=s, start=start, end=end, account_ids=[_AID],
                    employee_id=None, type_="paid", before=None, limit=5,
                )

        t1 = asyncio.create_task(_one())
        t2 = asyncio.create_task(_one())
        t3 = asyncio.create_task(_one())
        await asyncio.sleep(0)
        t2.cancel()
        try:
            await t2
        except asyncio.CancelledError:
            pass
        return await asyncio.gather(t1, t3)

    res, sqls = _capture(_run)
    assert all(len(r) == 5 for r in res)
    agg_sqls = [q for q, _ in sqls if "GROUP BY messages.account_id, messages.mass_run_id" in q]
    assert len(agg_sqls) == 1, f"expected 1 coalesced agg query, got {len(agg_sqls)}"


if __name__ == "__main__":
    _seed()
    _harness.run(
        case_collapsed_mass_rows_caches_and_splits_tx_cache,
        case_mixed_paid_and_newer_free_message_keeps_full_run_order,
        case_concurrent_cold_misses_coalesce_and_survive_waiter_cancel,
    )
