#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402  (first: temp DB)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import text  # noqa: E402
from sqlalchemy.dialects import postgresql, sqlite  # noqa: E402

from db.engine import get_session  # noqa: E402
from db.models import Account, Employee, MassBroadcastCache, MassRun, Message  # noqa: E402
import manual_ppv  # noqa: E402

_A = "mp_a"
_F1, _F2, _F3, _F4, _F5, _F6, _F7 = 91001, 91002, 91003, 91004, 91005, 91006, 91007
_QUEUE = 555000111
_CACHED_QUEUE = 555000222


def _msg(fan_id, message_id, cents, *, paid=False, purchased=False, **extra):
    return Message(account_id=_A, fan_id=fan_id, message_id=message_id, direction=extra.pop("direction", "out"),
                   price_cents=cents, is_paid=paid, purchased_at=datetime(2026, 12, 1) if purchased else None,
                   created_at=extra.pop("created_at", datetime(2026, 12, 1)), **extra)


async def _seed():
    async with get_session() as s:
        if await s.get(Account, _A) is not None:
            return
        s.add(Account(id=_A))
        await s.flush()
        run = MassRun(account_id=_A, queue_id=_QUEUE)
        cached = MassBroadcastCache(account_id=_A, queue_id=_CACHED_QUEUE)
        emp = Employee(display_name="Ana", is_active=True)
        s.add_all([run, cached, emp])
        await s.flush()
        s.add_all([
            _msg(_F1, 1, 1000, paid=True, sent_by_employee_id=None),
            _msg(_F1, 2, 3000),
            _msg(_F1, 3, 500, purchased=True),
            _msg(_F1, 4, 9900, mass_run_id=run.id),
            _msg(_F1, 5, 9900, automation_kind="ai_sell"),
            _msg(_F1, 6, 9900, funnel_step=1),
            _msg(_F1, 7, 9900, is_unsent=True),
            _msg(_F1, 8, 9900, raw_json=json.dumps({"queueId": 777, "isFromQueue": True})),
            _msg(_F1, 9, 9900, raw_json=json.dumps({"queueId": _QUEUE, "isFromQueue": False})),
            _msg(_F1, 10, 700, raw_json=json.dumps({"queueId": None, "isFromQueue": False})),
            _msg(_F1, 11, 9900, direction="in"),
            _msg(_F1, 12, 0),
            _msg(_F2, 20, 2000),
            _msg(_F2, 21, 2500, raw_json=json.dumps({"queueId": 4242})),
            _msg(_F3, 30, 1500, paid=True),
            _msg(_F4, 50, 9900, raw_json=json.dumps({"queueId": 777, "isFromQueue": True})),
            _msg(_F5, 50, 1200, paid=True),
            _msg(_F4, 51, 9900, raw_json=json.dumps({"queueId": 8800})),
            _msg(_F6, 60, 9900, raw_json=json.dumps({"queueId": "8800"})),
            _msg(_F6, 61, 500, raw_json=json.dumps({"queueId": 8801})),
            _msg(_F6, 62, 700, raw_json=json.dumps({"queueId": 8800}), sent_by_employee_id=emp.id),
            _msg(_F6, 63, 900, raw_json=json.dumps({"replyToMessage": {"queueId": 8800}})),
            _msg(_F7, 70, 9900, raw_json=json.dumps({"queueId": _CACHED_QUEUE})),
            _msg(_F7, 71, 9900, raw_json=json.dumps({"isFromQueue": True})),
            _msg(_F7, 72, 1100, raw_json=json.dumps({"queueId": 9999111})),
        ])
        await s.commit()


def _stats(fan_ids):
    async def go():
        await _seed()
        async with get_session() as s:
            return await manual_ppv.manual_ppv_stats(s, _A, fan_ids, await manual_ppv.automation_emp())
    return asyncio.run(go())


def test_exclusions_and_unattributed_counted():
    got = _stats([_F1])[_F1]
    assert (got.sent, got.bought, got.highest_cents, got.lowest_cents) == (4, 2, 3000, 500), got


def test_unqueued_queue_id_counts():
    got = _stats([_F2])[_F2]
    assert (got.sent, got.bought, got.highest_cents, got.lowest_cents) == (2, 0, 2500, 2000), got


def test_batch_matches_per_fan():
    batch = _stats([_F1, _F2, _F3])
    assert batch == {f: _stats([f])[f] for f in (_F1, _F2, _F3)}, batch
    assert _stats([_F1 + 999]) == {}


def test_queue_copy_of_one_fan_keeps_same_message_id_of_another():
    got = _stats([_F4, _F5])
    assert set(got) == {_F5}, got
    assert (got[_F5].sent, got[_F5].bought) == (1, 1), got


def test_of_queue_id_only_shared_with_another_fan_is_a_copy():
    assert _stats([_F4]) == {}
    got = _stats([_F6])[_F6]
    assert (got.sent, got.highest_cents, got.lowest_cents) == (3, 900, 500), got


def test_mass_broadcast_cache_and_idless_is_from_queue_excluded():
    got = _stats([_F7])[_F7]
    assert (got.sent, got.bought, got.highest_cents, got.lowest_cents) == (1, 0, 1100, 1100), got


def test_plan_uses_manual_ppv_indexes():
    async def go(ids):
        await _seed()
        async with get_session() as s:
            await s.execute(text("ANALYZE"))
            await s.execute(text("DELETE FROM sqlite_stat1 WHERE tbl = 'messages'"))
            await s.execute(text("INSERT INTO sqlite_stat1 VALUES ('messages', NULL, '200000'), "
                                 "('messages', 'ix_messages_dir_created_fan', '200000 20000 12000 1 1'), "
                                 "('messages', 'ix_messages_ppv_queue_id', '20000 2000 2 1')"))
            await s.execute(text("ANALYZE sqlite_schema"))
            sql = str(manual_ppv.manual_ppv_stmt(_A, ids, "sqlite", None).compile(
                dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))
            return [r[-1] for r in (await s.execute(text("EXPLAIN QUERY PLAN " + sql))).all()]
    for ids, key in (([_F1, _F2, _F3], "fan_id=?"), (None, "account_id=?")):
        plan = asyncio.run(go(ids))
        assert any(p.startswith("SEARCH messages USING COVERING INDEX ix_messages_manual_ppv (") and key in p
                   for p in plan), plan
        assert any(p.startswith("SEARCH c USING INDEX sqlite_autoindex_messages_1 (account_id=? AND fan_id=? AND "
                                "message_id=?)") for p in plan), plan
        assert any(p.startswith("SEARCH o USING INDEX ix_messages_ppv_queue_id (account_id=? AND <expr>=?")
                   for p in plan), plan
        assert any("ix_mass_runs_queue (account_id=? AND queue_id=?)" in p for p in plan), plan
        assert any("mass_broadcast_cache" in p and "account_id=? AND queue_id=?" in p for p in plan), plan


def test_postgres_form_has_no_sqlite_only_sql():
    sql = str(manual_ppv.manual_ppv_stmt(_A, [_F1], "postgresql", 3).compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    for token in ("json_valid", "json_extract", "GLOB", "INDEXED BY", "IS 0", "BIGINT", "~"):
        assert token not in sql, (token, sql)
    assert "CAST(o.raw_json AS JSONB) ->> 'queueId'" in sql and "CAST(mass_runs.queue_id AS VARCHAR)" in sql, sql
    assert "CAST(mass_broadcast_cache.queue_id AS VARCHAR)" in sql, sql


def test_unbought_streak_counts_manual_only_since_last_buy():
    async def go():
        await _seed()
        async with get_session() as s:
            emp = await manual_ppv.automation_emp()
            human = Employee(display_name="Human", is_active=True)
            s.add(human)
            await s.flush()
            f_seq = 91099
            t = datetime(2026, 12, 1, 10, 1)
            s.add_all([
                _msg(f_seq, 1, 1000, paid=False, created_at=datetime(2026, 12, 1, 10, 0)),
                _msg(f_seq, 2, 1000, paid=True, created_at=t),
                _msg(f_seq, 3, 1000, paid=False, created_at=t),
                _msg(f_seq, 4, 1000, paid=False, created_at=datetime(2026, 12, 1, 10, 3),
                     raw_json=json.dumps({"isFromQueue": True})),
                _msg(f_seq, 5, 1000, paid=False, created_at=datetime(2026, 12, 1, 10, 4),
                     sent_by_employee_id=human.id, raw_json=json.dumps({"isFromQueue": True})),
                _msg(f_seq, 6, 1000, paid=False, created_at=datetime(2026, 12, 1, 10, 5)),
            ])
            await s.commit()
            for fan, streak in ((f_seq, 2), (_F2, 2), (_F3, 0)):
                stats, got = await manual_ppv.manual_ppv_recent(s, _A, fan, emp)
                assert got == streak, (fan, got)
                assert stats == (await manual_ppv.manual_ppv_stats(s, _A, [fan], emp))[fan]
            assert await manual_ppv.manual_ppv_recent(s, _A, _F1 + 999, emp) is None
    asyncio.run(go())


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
