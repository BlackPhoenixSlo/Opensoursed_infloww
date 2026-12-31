#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402,F401
import owe_verify  # noqa: E402
import transaction_ingest as ti  # noqa: E402
import vault_collect as vc  # noqa: E402
from automations._skiplist import OF_RESTRICTED_REASON  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Chat, Fan, Message, SkipList, VaultCacheRun  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
NOW = datetime.utcnow().replace(microsecond=0)

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    _sql.append((statement, params))


def _hits(part: str) -> list[tuple[str, object]]:
    return [q for q in _sql if part in q[0]]


async def _wipe():
    async with get_session() as s:
        for t in ("chats", "messages", "fans", "skip_list"):
            await s.execute(text(f"DELETE FROM {t} WHERE account_id = :a"), {"a": AID})


async def _owe(fan: int, **ago):
    at = NOW - timedelta(**ago)
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=fan, message_id=fan, direction="in", body="hi", created_at=at))
        s.add(Chat(account_id=AID, fan_id=fan, last_message_id=fan, last_message_at=at, unread_count=0))


async def case_owe_verify_rereads_suspects_only_after_a_write():
    await _owe(7301, minutes=5)
    _sql.clear()
    for _ in range(5):
        assert await owe_verify._suspects(AID) == [(7301, 7301)]
    assert len(_hits("FROM chats")) == 1, len(_hits("FROM chats"))
    await _owe(7302, minutes=1)
    assert await owe_verify._suspects(AID) == [(7302, 7302), (7301, 7301)]
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=7302, message_id=7303, direction="out", body="yo", created_at=NOW))
    assert await owe_verify._suspects(AID) == [(7301, 7301)]
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=7301, is_muted=True))
    assert await owe_verify._suspects(AID) == []
    await _wipe()


async def case_owe_verify_drops_a_suspect_that_ages_out_without_a_write():
    class Later(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.utcnow() + timedelta(hours=2)

    await _owe(7401, days=6, hours=23)
    await _owe(7402, minutes=5)
    assert await owe_verify._suspects(AID) == [(7402, 7402), (7401, 7401)]
    owe_verify.datetime = Later
    try:
        _sql.clear()
        for _ in range(3):
            assert await owe_verify._suspects(AID) == [(7402, 7402)], "a fan past the 7-day edge is still peeked"
        assert len(_hits("FROM chats")) == 1, len(_hits("FROM chats"))
    finally:
        owe_verify.datetime = datetime
        await _wipe()


async def case_owe_verify_drops_a_suspect_restricted_while_held():
    await _owe(7501, minutes=5)
    assert await owe_verify._suspects(AID) == [(7501, 7501)]
    async with get_session() as s:
        s.add(SkipList(account_id=AID, fan_id=7501, reason=OF_RESTRICTED_REASON, added_at=NOW))
    assert await owe_verify._suspects(AID) == []
    await _wipe()


async def case_purchase_poll_pause_check_reads_after_a_ledger_write_only():
    assert not await ti._is_paused(AID)
    _sql.clear()
    for _ in range(12):
        assert not await ti._is_paused(AID)
    assert not _sql, _sql
    for _ in range(3):
        await ti._record_failure(AID, RuntimeError("OF 500"))
    assert await ti._is_paused(AID)
    async with get_session() as s:
        await s.execute(text("UPDATE transaction_scan_history SET paused_until = NULL WHERE account_id = :a"), {"a": AID})
    assert not await ti._is_paused(AID)


async def case_vault_pick_reads_every_creator_in_one_statement():
    aids = [f"nsq2_v{i}" for i in range(6)]
    done = dict(status="done", phase=vc.P_DONE)
    async with get_session() as s:
        s.add_all(Account(id=a) for a in aids)
        await s.flush()
        for i, a in enumerate(aids):
            s.add(VaultCacheRun(account_id=a, started_at=NOW - timedelta(days=3), finished_at=NOW - timedelta(days=3), **done))
            s.add(VaultCacheRun(account_id=a, started_at=NOW, finished_at=NOW, **done))
            s.add(VaultCacheRun(account_id=a, started_at=NOW + timedelta(seconds=i), status="running", phase="walk"))
    real = vc._live_accounts

    async def _live():
        return aids
    vc._live_accounts = _live
    try:
        _sql.clear()
        assert await vc._pick() is None
        assert len(_sql) == 1, len(_sql)
        stmt, params = _sql[0]
        async with engine.connect() as c:
            plan = [r[3] for r in (await c.exec_driver_sql("EXPLAIN QUERY PLAN " + stmt, params)).all()]
        assert not any(p.startswith("SCAN") for p in plan) and any("ix_vault_cache_runs_account" in p for p in plan), plan

        async with get_session() as s:
            await s.execute(text("UPDATE vault_cache_runs SET finished_at = :t WHERE account_id = :a AND phase = :p"),
                            {"t": str(NOW - timedelta(days=2)) + ".000000", "a": aids[4], "p": vc.P_DONE})
            late = VaultCacheRun(account_id=aids[2], started_at=NOW, status="running", phase=vc.P_THUMBS)
            s.add(late)
        aid, run = await vc._pick()
        assert (aid, run.id, run.phase) == (aids[2], late.id, vc.P_THUMBS), (aid, run.id)
        async with get_session() as s:
            await s.execute(text("DELETE FROM vault_cache_runs WHERE id = :i"), {"i": late.id})
        assert (await vc._pick())[0] == aids[4]
        async with get_session() as s:
            await s.execute(text("DELETE FROM vault_cache_runs WHERE account_id = :a"), {"a": aids[5]})
        aid, run = await vc._pick()
        assert (aid, run) == (aids[5], None)
    finally:
        vc._live_accounts = real


_harness.run()
