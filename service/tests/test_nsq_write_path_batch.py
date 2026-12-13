#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, func, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import audit_log  # noqa: E402
from automations import scrape_chats  # noqa: E402
import employees  # noqa: E402
import messages  # noqa: E402
import permission_cache  # noqa: E402
import tx_rollup  # noqa: E402
from db import of_writer  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Action, Chat, Employee, Message, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
_traced: list[str] = []
_sa_sql: list[str] = []


def _raw_sqlite(dbapi_conn):
    cur = dbapi_conn
    for _ in range(8):
        if isinstance(cur, sqlite3.Connection):
            return cur
        for attr in ("driver_connection", "_connection", "_conn", "connection"):
            nxt = getattr(cur, attr, None)
            if nxt is not None and nxt is not cur:
                cur = nxt
                break
        else:
            break
    return None


@sa_event.listens_for(engine.sync_engine, "connect")
def _on_connect(dbapi_conn, _rec):
    raw = _raw_sqlite(dbapi_conn)
    if raw is not None:
        raw.set_trace_callback(_traced.append)


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sa(_conn, _cursor, statement, *_a):
    _sa_sql.append(statement)


def _capture(coro):
    _traced.clear()
    _sa_sql.clear()
    res = asyncio.run(coro)
    return res, list(_traced), list(_sa_sql)


def case_zero_pragma_read_uncommitted_on_immediate_and_snapshot():
    async def _run():
        await engine.dispose()
        async with of_writer.immediate() as c:
            await c.execute(text("SELECT 1"))
        _traced.clear()
        for _ in range(5):
            async with of_writer.immediate() as c:
                await c.execute(text("SELECT 1"))
            async with of_writer.snapshot_session() as s:
                await s.execute(text("SELECT 1"))

    _, traced, _ = _capture(_run())
    pragmas = [q for q in traced if "read_uncommitted" in q.lower()]
    assert len(pragmas) == 0, f"expected 0 PRAGMA read_uncommitted, got {len(pragmas)}: {pragmas}"

    async def _run_ru():
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="READ UNCOMMITTED")
            await conn.execute(text("SELECT 1"))
    _, ru_traced, _ = _capture(_run_ru())
    ru_pragmas = [q for q in ru_traced if "read_uncommitted" in q.lower()]
    assert any("= 1" in q for q in ru_pragmas) and any("= 0" in q for q in ru_pragmas), ru_pragmas


def case_reconcile_chats_batched_inserts_and_stub_check():
    now_iso = datetime.utcnow().isoformat() + "Z"
    chats = []
    for i in range(20):
        fid = 910000 + i
        outbound = (i % 2 == 0)
        chats.append({
            "withUser": {"id": fid},
            "unreadMessagesCount": 0 if outbound else 1,
            "lastMessage": {
                "id": 810000 + i,
                "fromUser": {"id": int(AID) if outbound else fid},
                "text": f"hello {i}",
                "createdAt": now_iso,
            },
        })

    n, traced, sa_sql = _capture(messages.reconcile_chats_from_of(AID, chats))
    assert n == 20, n
    msg_ins = [q for q in sa_sql if q.lstrip().upper().startswith("INSERT INTO MESSAGES")]
    chat_ins = [q for q in sa_sql if q.lstrip().upper().startswith("INSERT INTO CHATS")]
    stub_sel = [q for q in sa_sql if "messages" in q.lower() and q.lstrip().upper().startswith("SELECT")]
    assert len(msg_ins) == 1, f"expected 1 batched message INSERT, got {len(msg_ins)}"
    assert len(chat_ins) <= 2, f"expected <=2 batched chat INSERTs, got {len(chat_ins)}"
    assert len(stub_sel) <= 1, f"expected <=1 batched stub check, got {len(stub_sel)}"

    msg_trace = [q for q in traced if q.lstrip().upper().startswith("INSERT INTO MESSAGES")]
    assert len(msg_trace) <= 25, f"trigger amplified unattributed reconcile inserts: {len(msg_trace)}"

    async def _verify_rows():
        async with get_session() as s:
            mc = (await s.execute(select(func.count()).select_from(Message).where(
                Message.account_id == AID, Message.fan_id >= 910000, Message.fan_id < 910020))).scalar_one()
            cc = (await s.execute(select(func.count()).select_from(Chat).where(
                Chat.account_id == AID, Chat.fan_id >= 910000, Chat.fan_id < 910020))).scalar_one()
            return mc, cc
    assert asyncio.run(_verify_rows()) == (20, 20)


def case_save_thread_page_batched_and_triggers_guarded():
    async def _ensure_triggers():
        async with engine.begin() as conn:
            await conn.run_sync(tx_rollup._install)
    asyncio.run(_ensure_triggers())

    now = datetime.utcnow()
    rows = [
        {
            "id": 920000 + i,
            "fromUser": {"id": int(AID) if i % 2 == 0 else 910001, "name": "test"},
            "text": f"msg {i}",
            "price": 5.0 if i == 0 else 0,
            "isOpened": True if i == 0 else False,
            "createdAt": (now - timedelta(minutes=20 - i)).isoformat() + "Z",
        }
        for i in range(20)
    ]

    _, traced, sa_sql = _capture(scrape_chats.save_thread_page(AID, 910001, AID, rows))
    msg_sa = [q for q in sa_sql if q.lstrip().upper().startswith("INSERT INTO MESSAGES")]
    assert len(msg_sa) == 1, f"expected 1 batched save_thread_page INSERT, got {len(msg_sa)}"
    msg_trace = [q for q in traced if q.lstrip().upper().startswith("INSERT INTO MESSAGES")]
    assert len(msg_trace) <= 25, f"expected <=25 trace events for 20 unattributed rows, got {len(msg_trace)}"

    async def _check_ratchet():
        rows_unpaid = [{**rows[0], "isOpened": False}]
        await scrape_chats.save_thread_page(AID, 910001, AID, rows_unpaid)
        async with get_session() as s:
            m0 = await s.get(Message, (AID, 910001, 920000))
            assert m0 is not None and m0.is_paid is True, m0
    asyncio.run(_check_ratchet())

    async def _seed_emp():
        async with get_session() as s:
            e = Employee(display_name="ChatterT", is_active=True, user_id=IDS["agency_a_owner"])
            s.add(e)
            await s.flush()
            return e.id
    emp_id = asyncio.run(_seed_emp())

    async def _insert_no_tx():
        async with get_session() as s:
            s.add(Message(
                account_id=AID, fan_id=910099, message_id=930001, direction="out",
                body="hi", sent_by_employee_id=emp_id, created_at=now,
            ))
    _, t_notx, _ = _capture(_insert_no_tx())
    ins_notx = [q for q in t_notx if q.lstrip().upper().startswith("INSERT INTO MESSAGES")]
    assert len(ins_notx) <= 2, f"expected trigger skip when fan has no tx, got {len(ins_notx)}: {ins_notx}"

    async def _insert_with_tx():
        async with get_session() as s:
            t = Transaction(
                account_id=AID, fan_id=910098, kind="tip", amount_cents=1000,
                occurred_at=now + timedelta(minutes=5), status="cleared",
            )
            s.add(t)
            await s.flush()
            tid = t.id
        async with get_session() as s:
            s.add(Message(
                account_id=AID, fan_id=910098, message_id=930002, direction="out",
                body="hi", sent_by_employee_id=emp_id, created_at=now,
            ))
        async with get_session() as s:
            t = await s.get(Transaction, tid)
            return t.credit_converter_id, t.credit_employee_id
    conv_id, cred_id = asyncio.run(_insert_with_tx())
    assert conv_id == emp_id and cred_id == emp_id, (conv_id, cred_id)


def case_audit_log_coalesces_concurrent_writes():
    async def _burst():
        await asyncio.gather(*[
            audit_log._write_action(
                employee_id=None, account_id=AID, action=f"POST /test/{i}",
                payload_json="{}", target_type=None, target_id=str(i), via="web",
            )
            for i in range(10)
        ])
    _, _traced, sa_sql = _capture(_burst())
    inserts = [q for q in sa_sql if q.lstrip().upper().startswith("INSERT INTO ACTIONS")]
    assert len(inserts) <= 3, f"expected coalesced INSERT INTO actions (<=3), got {len(inserts)}"

    async def _count():
        async with get_session() as s:
            return (await s.execute(select(func.count()).select_from(Action).where(
                Action.action.like("POST /test/%")))).scalar_one()
    assert asyncio.run(_count()) == 10


def case_audit_log_cancelling_first_caller_does_not_hang_second():
    async def _run():
        orig = audit_log._commit_actions
        entered = asyncio.Event()
        gate = asyncio.Event()
        calls = 0

        async def _hook(rows: list[dict]) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                await gate.wait()
            await orig(rows)

        audit_log._commit_actions = _hook
        try:
            t1 = asyncio.create_task(audit_log._write_action(
                employee_id=None, account_id=AID, action="POST /cancel-test/first",
                payload_json="{}", target_type=None, target_id="1", via="web",
            ))
            t2 = asyncio.create_task(audit_log._write_action(
                employee_id=None, account_id=AID, action="POST /cancel-test/second",
                payload_json="{}", target_type=None, target_id="2", via="web",
            ))
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            t1.cancel()
            try:
                await t1
            except asyncio.CancelledError:
                pass
            await asyncio.wait_for(t2, timeout=2.0)
        finally:
            gate.set()
            audit_log._commit_actions = orig

        async with get_session() as s:
            got = (await s.execute(select(Action.action).where(
                Action.action == "POST /cancel-test/second"))).scalars().all()
            assert got == ["POST /cancel-test/second"], got
    asyncio.run(_run())


def _audit_kw(action: str) -> dict:
    return dict(employee_id=None, account_id=AID, action=action, payload_json="{}",
                target_type=None, target_id="1", via="web")


async def _actions_like(pattern: str) -> list[str]:
    async with get_session() as s:
        return list((await s.execute(select(Action.action).where(Action.action.like(pattern)))).scalars().all())


def case_audit_log_drainer_returns_once_own_row_committed():
    async def _run():
        orig = audit_log._commit_actions
        gate = asyncio.Event()
        late: list[asyncio.Task] = []
        calls = 0

        async def _hook(rows: list[dict]) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                late.extend(asyncio.create_task(audit_log._write_action(**_audit_kw(f"POST /own-test/late{i}")))
                            for i in range(3))
                for _ in range(3):
                    await asyncio.sleep(0)
            else:
                await gate.wait()
            await orig(rows)

        audit_log._commit_actions = _hook
        try:
            first = asyncio.create_task(audit_log._write_action(**_audit_kw("POST /own-test/first")))
            await asyncio.wait_for(first, timeout=2.0)
        finally:
            gate.set()
            audit_log._commit_actions = orig
        await asyncio.wait_for(asyncio.gather(*late), timeout=2.0)
        got = sorted(await _actions_like("POST /own-test/%"))
        assert got == ["POST /own-test/first"] + [f"POST /own-test/late{i}" for i in range(3)], got
    asyncio.run(_run())


def case_audit_log_cancel_after_commit_does_not_duplicate():
    async def _run():
        orig = audit_log._commit_actions
        committed = asyncio.Event()
        calls = 0

        async def _hook(rows: list[dict]) -> None:
            nonlocal calls
            calls += 1
            await orig(rows)
            if calls == 1:
                committed.set()
                await asyncio.Event().wait()

        audit_log._commit_actions = _hook
        try:
            t1 = asyncio.create_task(audit_log._write_action(**_audit_kw("POST /dup-test/first")))
            t2 = asyncio.create_task(audit_log._write_action(**_audit_kw("POST /dup-test/second")))
            await asyncio.wait_for(committed.wait(), timeout=2.0)
            t1.cancel()
            try:
                await t1
            except asyncio.CancelledError:
                pass
            await asyncio.wait_for(t2, timeout=2.0)
        finally:
            audit_log._commit_actions = orig
        got = sorted(await _actions_like("POST /dup-test/%"))
        assert got == ["POST /dup-test/first", "POST /dup-test/second"], got
    asyncio.run(_run())


def case_audit_log_requeue_keeps_cancelled_waiters_row():
    async def _run():
        orig = audit_log._commit_actions
        entered = asyncio.Event()

        async def _hook(rows: list[dict]) -> None:
            entered.set()
            await asyncio.Event().wait()

        audit_log._commit_actions = _hook
        try:
            t1 = asyncio.create_task(audit_log._write_action(**_audit_kw("POST /requeue-test/first")))
            t2 = asyncio.create_task(audit_log._write_action(**_audit_kw("POST /requeue-test/second")))
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            t2.cancel()
            await asyncio.sleep(0)
            t1.cancel()
            for t in (t1, t2):
                try:
                    await t
                except asyncio.CancelledError:
                    pass
        finally:
            audit_log._commit_actions = orig
        for _ in range(100):
            if audit_log._action_drainer is None and not audit_log._action_pending:
                break
            await asyncio.sleep(0.02)
        got = sorted(await _actions_like("POST /requeue-test/%"))
        assert got == ["POST /requeue-test/first", "POST /requeue-test/second"], got
    asyncio.run(_run())


def case_employee_lookups_cached_and_invalidated():
    permission_cache.invalidate()

    async def _no_auto():
        async with get_session() as s:
            await s.execute(text("DELETE FROM employees WHERE display_name = 'Automation' AND is_active = 0"))
        try:
            await employees.get_automation_employee_id()
            raise AssertionError("expected LookupError")
        except LookupError:
            pass
    asyncio.run(_no_auto())

    async def _second_no_auto():
        try:
            await employees.get_automation_employee_id()
            raise AssertionError("expected LookupError")
        except LookupError:
            pass
    _, _, sa_sql = _capture(_second_no_auto())
    emp_sel = [q for q in sa_sql if "employees" in q.lower() and q.lstrip().upper().startswith("SELECT")]
    assert len(emp_sel) == 0, f"expected cached negative Automation lookup, got {emp_sel}"

    async def _add_auto():
        async with get_session() as s:
            e = Employee(display_name="Automation", is_active=False)
            s.add(e)
            await s.flush()
            return e.id
    auto_id = asyncio.run(_add_auto())
    assert asyncio.run(employees.get_automation_employee_id()) == auto_id

    _, _, sa_sql2 = _capture(employees.get_automation_employee_id())
    assert len([q for q in sa_sql2 if "employees" in q.lower()]) == 0

    cid = IDS["chatter_a"]
    owners = {IDS["agency_a_owner"]}
    emp1 = asyncio.run(employees.resolve_chatter_employee_id(
        cid, owners, AID, display_name="chatter_a", color="#fff",
    ))
    assert emp1 is not None
    assert asyncio.run(employees.resolve_chatter_employee_id(
        cid, owners, AID, display_name="chatter_a", color="#fff",
    )) == emp1
    emp2, _, sa_sql3 = _capture(employees.resolve_chatter_employee_id(
        cid, owners, AID, display_name="chatter_a", color="#fff",
    ))
    assert emp2 == emp1
    assert len(sa_sql3) == 0, f"expected 0 queries on warm chatter employee resolve, got {sa_sql3}"


_harness.run()
