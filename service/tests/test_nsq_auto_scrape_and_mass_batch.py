#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import automation_executor as ax  # noqa: E402
import mass_queue_api  # noqa: E402
import messages as messages_mod  # noqa: E402
from automations import scrape_chats  # noqa: E402
from automations._common import MUTED_CREATOR_REASON, OF_RESTRICTED_REASON  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Chat,
    Fan,
    MASS_RUN_RUNNING,
    MassRun,
    Message,
    ScrapeHistory,
    SkipList,
)

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _matching(stmts: list[str], prefix: str, substr: str = "") -> list[str]:
    p = prefix.upper()
    sub = substr.lower()
    return [
        q for q in stmts
        if q.lstrip().upper().startswith(p) and (not sub or sub in q.lower())
    ]


async def case_scrape_chats_sweep_prefetches_and_skips_unchanged_muted_writes():
    now = datetime.utcnow()
    unchanged = list(range(91001, 91011))
    newly_muted = 91011
    newly_unmuted = 91012
    all_ids = unchanged + [newly_muted, newly_unmuted]

    async with get_session() as s:
        for fid in unchanged:
            s.add(Fan(account_id=AID, fan_id=fid, of_username=f"u{fid}", is_muted=False, source="fan"))
            s.add(ScrapeHistory(account_id=AID, fan_id=fid, last_message_id=500, last_scrape_at=now - timedelta(hours=1)))
        s.add(Fan(account_id=AID, fan_id=newly_muted, of_username="umuted", is_muted=False, source="creator_we_follow"))
        s.add(ScrapeHistory(account_id=AID, fan_id=newly_muted, last_message_id=500, last_scrape_at=now - timedelta(hours=1)))
        s.add(Fan(account_id=AID, fan_id=newly_unmuted, of_username="uunmuted", is_muted=True, source="creator_we_follow"))
        s.add(ScrapeHistory(account_id=AID, fan_id=newly_unmuted, last_message_id=500, last_scrape_at=now - timedelta(hours=1)))
        s.add(SkipList(account_id=AID, fan_id=newly_unmuted, reason=MUTED_CREATOR_REASON, added_at=now - timedelta(hours=1)))

    class _FakeClient:
        user_id = 999

        def list_chats(self, **_kw):
            return {
                "list": [
                    {
                        "withUser": {"id": fid, "username": f"u{fid}"},
                        "isMutedNotifications": (fid == newly_muted),
                        "hasUnread": False,
                    }
                    for fid in all_ids
                ],
                "hasMore": False,
            }

        def get_messages(self, _chat_id, **_kw):
            return {"list": [], "hasMore": False}

    real_mk, real_sleep = ax._make_client, scrape_chats._PAGE_SLEEP_S
    ax._make_client = lambda _aid: _FakeClient()
    scrape_chats._PAGE_SLEEP_S = 0.0
    try:
        _sql.clear()
        out = await scrape_chats._automation_scrape_chats(AID, {}, run_id=0)
        stmts = list(_sql)
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S = real_mk, real_sleep

    assert out["chats_scanned"] == len(all_ids), out

    async with get_session() as s:
        f_muted = await s.get(Fan, (AID, newly_muted))
        f_unmuted = await s.get(Fan, (AID, newly_unmuted))
        sk_muted = await s.get(SkipList, (AID, newly_muted))
        sk_unmuted = await s.get(SkipList, (AID, newly_unmuted))
        assert f_muted is not None and f_muted.is_muted is True
        assert f_unmuted is not None and f_unmuted.is_muted is False
        assert sk_muted is not None and sk_muted.reason == MUTED_CREATOR_REASON
        assert sk_unmuted is None

    hist_selects = _matching(stmts, "SELECT", "scrape_history")
    fan_updates = _matching(stmts, "UPDATE", "fans")
    skip_deletes = _matching(stmts, "DELETE", "skip_list")
    assert len(hist_selects) <= 2, f"expected <=2 scrape_history SELECTs, got {len(hist_selects)}"
    assert len(fan_updates) == 2, f"expected 2 fan UPDATEs (changed only), got {len(fan_updates)}"
    assert len(skip_deletes) == 1, f"expected 1 skip_list DELETE (unmuted only), got {len(skip_deletes)}"


async def case_scrape_chats_concurrent_history_write_bypasses_prefetch():
    now = datetime.utcnow()
    f1, f2 = 91101, 91102
    async with get_session() as s:
        for fid in (f1, f2):
            s.add(Fan(account_id=AID, fan_id=fid, of_username=f"c{fid}", is_muted=False, source="fan"))
            s.add(ScrapeHistory(account_id=AID, fan_id=fid, last_message_id=100, last_scrape_at=now - timedelta(hours=1)))

    seen_after: dict[int, int | None] = {}

    class _FakeClient:
        user_id = 999

        def list_chats(self, **_kw):
            return {
                "list": [
                    {"withUser": {"id": f1}, "isMutedNotifications": False, "hasUnread": False},
                    {"withUser": {"id": f2}, "isMutedNotifications": False, "hasUnread": False},
                ],
                "hasMore": False,
            }

        def get_messages(self, chat_id, **_kw):
            if chat_id == f2:
                return {"list": [{"id": 250, "text": "hi", "fromUser": {"id": f2}, "createdAt": now.isoformat() + "Z"}], "hasMore": False}
            return {"list": [], "hasMore": False}

    real_mk, real_sleep, real_fetch = ax._make_client, scrape_chats._PAGE_SLEEP_S, scrape_chats._fetch_recent_end

    async def spy_fetch(client, chat_id, **kw):
        seen_after[chat_id] = kw.get("last_seen_id")
        if chat_id == f1:
            await scrape_chats._stamp_scrape_history(AID, f2, snapshot=(100, None))
            async with get_session() as s:
                h = await s.get(ScrapeHistory, (AID, f2))
                h.last_message_id = 200
        return await real_fetch(client, chat_id, **kw)

    ax._make_client = lambda _aid: _FakeClient()
    scrape_chats._PAGE_SLEEP_S = 0.0
    scrape_chats._fetch_recent_end = spy_fetch
    try:
        await scrape_chats._automation_scrape_chats(AID, {}, run_id=0)
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S, scrape_chats._fetch_recent_end = real_mk, real_sleep, real_fetch

    assert seen_after[f1] == 100, seen_after
    assert seen_after[f2] == 200, f"concurrent history write must invalidate sweep prefetch: {seen_after}"


async def case_write_mass_optimistic_rows_batches_chat_previews():
    now = datetime.utcnow().replace(microsecond=0)
    fans = list(range(92001, 92026))
    newer_fan = fans[0]
    older_fan = fans[1]

    async with get_session() as s:
        mr = MassRun(account_id=AID, status=MASS_RUN_RUNNING, recipient_count=len(fans))
        s.add(mr)
        await s.flush()
        run_id = int(mr.id)
        s.add(Chat(
            account_id=AID, fan_id=newer_fan, last_message_id=999999,
            last_message_at=now + timedelta(minutes=5), last_message_preview="keep me",
            unread_count=3, rev=5,
        ))
        s.add(Chat(
            account_id=AID, fan_id=older_fan, last_message_id=111,
            last_message_at=now - timedelta(minutes=5), last_message_preview="old",
            unread_count=2, rev=5,
        ))

    before_epoch = messages_mod._CHAT_EPOCHS.get((AID, older_fan), 0)
    _sql.clear()
    n = await attribution.write_mass_optimistic_rows(
        account_id=AID,
        fan_ids=fans,
        mass_run_id=run_id,
        sent_by_employee_id=None,
        body="<b>hello</b> everyone",
        price_cents=0,
        created_at=now,
        automation_kind="send_mass_message",
        emit_live=False,
    )
    stmts = list(_sql)
    assert n == len(fans), n
    assert messages_mod._CHAT_EPOCHS.get((AID, older_fan), 0) > before_epoch

    async with get_session() as s:
        c_newer = await s.get(Chat, (AID, newer_fan))
        c_older = await s.get(Chat, (AID, older_fan))
        c_fresh = await s.get(Chat, (AID, fans[-1]))
        assert c_newer is not None and c_newer.last_message_preview == "keep me" and c_newer.unread_count == 3 and c_newer.rev == 5
        assert c_older is not None and c_older.last_message_preview == "hello everyone" and c_older.unread_count == 0 and c_older.rev == 6
        assert c_fresh is not None and c_fresh.last_message_preview == "hello everyone" and c_fresh.unread_count == 0

    chat_inserts = _matching(stmts, "INSERT", "chats")
    msg_inserts = _matching(stmts, "INSERT", "messages")
    assert len(msg_inserts) == 1, f"expected 1 batched message INSERT, got {len(msg_inserts)}"
    assert len(chat_inserts) == 1, f"expected 1 batched chat UPSERT for 25 fans, got {len(chat_inserts)}"


async def case_close_mass_run_echoed_fans_skips_zero_row_placeholder_delete():
    now = datetime.utcnow().replace(microsecond=0)
    echoed = [93001, 93002, 93003, 93004, 93005]
    pending = [93006, 93007, 93008]
    async with get_session() as s:
        mr = MassRun(account_id=AID, status=MASS_RUN_RUNNING, recipient_count=len(echoed) + len(pending))
        s.add(mr)
        await s.flush()
        run_id = int(mr.id)

    result = {
        "id": 777001,
        "createdAt": now.isoformat() + "Z",
        "messages": [{"id": 880000 + i, "userId": fid} for i, fid in enumerate(echoed)],
    }
    _sql.clear()
    await mass_queue_api._close_mass_run(
        account_id=AID,
        employee_id=None,
        mass_run_id=run_id,
        text="mass hello",
        price=0.0,
        result=result,
        recipient_ids=echoed + pending,
    )
    stmts = list(_sql)
    msg_deletes = _matching(stmts, "DELETE", "messages")
    assert len(msg_deletes) == 0, f"expected 0 placeholder DELETEs for echoed fans, got {len(msg_deletes)}"

    async with get_session() as s:
        rows = (await s.execute(select(Message.fan_id, Message.message_id).where(
            Message.account_id == AID, Message.mass_run_id == run_id,
        ))).all()
    by_fan = {int(r[0]): int(r[1]) for r in rows}
    assert set(by_fan) == set(echoed + pending), by_fan
    ph = attribution.mass_placeholder_message_id(run_id)
    for fid in pending:
        assert by_fan[fid] == ph
    for i, fid in enumerate(echoed):
        assert by_fan[fid] == 880000 + i


async def case_scrape_chats_reconciles_mid_sweep_source_promotion_and_skip_drift():
    import sqlite3

    now = datetime.utcnow()
    f_first, f_promo, f_unmute = 91201, 91202, 91203
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=f_first, of_username="first", is_muted=False, source="fan"))
        s.add(ScrapeHistory(account_id=AID, fan_id=f_first, last_message_id=100, last_scrape_at=now - timedelta(hours=3)))
        s.add(Fan(account_id=AID, fan_id=f_promo, of_username="promo", is_muted=True, source="onlyfans"))
        s.add(ScrapeHistory(account_id=AID, fan_id=f_promo, last_message_id=100, last_scrape_at=now - timedelta(hours=2)))
        s.add(Fan(account_id=AID, fan_id=f_unmute, of_username="unmute", is_muted=True, source="creator_we_follow"))
        s.add(ScrapeHistory(account_id=AID, fan_id=f_unmute, last_message_id=100, last_scrape_at=now - timedelta(hours=1)))

    db_path = engine.url.database
    assert db_path

    class _FakeClient:
        user_id = 999

        def list_chats(self, **_kw):
            return {
                "list": [
                    {"withUser": {"id": f_first, "username": "first"}, "isMutedNotifications": False, "hasUnread": False},
                    {"withUser": {"id": f_promo, "username": "promo"}, "isMutedNotifications": True, "hasUnread": False},
                    {"withUser": {"id": f_unmute, "username": "unmute"}, "isMutedNotifications": False, "hasUnread": False},
                ],
                "hasMore": False,
            }

        def get_messages(self, chat_id, **_kw):
            if chat_id == f_first:
                with sqlite3.connect(db_path) as ext:
                    ext.execute(
                        "UPDATE fans SET source = 'creator_we_follow' WHERE account_id = ? AND fan_id = ?",
                        (AID, f_promo),
                    )
                    ext.execute(
                        "INSERT INTO skip_list (account_id, fan_id, reason, added_at) VALUES (?, ?, ?, ?)",
                        (AID, f_unmute, MUTED_CREATOR_REASON, now.strftime("%Y-%m-%d %H:%M:%S")),
                    )
                    ext.commit()
                return {"list": [], "hasMore": False}
            if chat_id == f_unmute:
                return {"list": [{"id": 250, "text": "hey", "fromUser": {"id": f_unmute}, "createdAt": now.isoformat() + "Z"}], "hasMore": False}
            return {"list": [], "hasMore": False}

    real_mk, real_sleep = ax._make_client, scrape_chats._PAGE_SLEEP_S
    ax._make_client = lambda _aid: _FakeClient()
    scrape_chats._PAGE_SLEEP_S = 0.0
    try:
        await scrape_chats._automation_scrape_chats(AID, {}, run_id=0)
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S = real_mk, real_sleep

    async with get_session() as s:
        sk_promo = await s.get(SkipList, (AID, f_promo))
        sk_unmute = await s.get(SkipList, (AID, f_unmute))
        f_u = await s.get(Fan, (AID, f_unmute))
        assert sk_promo is not None and sk_promo.reason == MUTED_CREATOR_REASON, sk_promo
        assert sk_unmute is None, sk_unmute
        assert f_u is not None and f_u.is_muted is False

    assert scrape_chats._mute_writes(True, False, "creator_we_follow", None) == (True, "upsert")
    assert scrape_chats._mute_writes(True, True, "creator_we_follow", MUTED_CREATOR_REASON) == (False, None)
    assert scrape_chats._mute_writes(True, True, "creator_we_follow", OF_RESTRICTED_REASON) == (False, None)
    assert scrape_chats._mute_writes(True, True, "fan", None) == (False, None)
    assert scrape_chats._mute_writes(False, True, "creator_we_follow", MUTED_CREATOR_REASON) == (True, "delete")
    assert scrape_chats._mute_writes(False, True, "creator_we_follow", OF_RESTRICTED_REASON) == (True, None)
    assert scrape_chats._mute_writes(False, False, "fan", None) == (False, None)
    assert scrape_chats._mute_writes(False, None, None, MUTED_CREATOR_REASON) == (False, "delete")


async def case_scrape_chats_explicit_target_skips_mute_prefetch_and_retries_stale_cursor():
    import sqlite3

    now = datetime.utcnow()
    f1, f2 = 91301, 91302
    async with get_session() as s:
        for fid in (f1, f2):
            s.add(Fan(account_id=AID, fan_id=fid, of_username=f"e{fid}", is_muted=False, source="fan"))
            s.add(ScrapeHistory(account_id=AID, fan_id=fid, last_message_id=100, last_scrape_at=now - timedelta(hours=1)))

    db_path = engine.url.database
    assert db_path

    class _FakeClient:
        user_id = 999

        def get_messages(self, chat_id, **_kw):
            if chat_id == f1:
                with sqlite3.connect(db_path) as ext:
                    ext.execute(
                        "UPDATE scrape_history SET last_message_id = 200 WHERE account_id = ? AND fan_id = ?",
                        (AID, f2),
                    )
                    ext.commit()
                return {"list": [], "hasMore": False}
            return {"list": [{"id": 250, "text": "fresh", "fromUser": {"id": f2}, "createdAt": now.isoformat() + "Z"}], "hasMore": False}

    real_mk, real_sleep = ax._make_client, scrape_chats._PAGE_SLEEP_S
    ax._make_client = lambda _aid: _FakeClient()
    scrape_chats._PAGE_SLEEP_S = 0.0
    try:
        _sql.clear()
        await scrape_chats._automation_scrape_chats(AID, {"fan_ids": [f1, f2]}, run_id=0)
        stmts = list(_sql)
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S = real_mk, real_sleep

    fan_sels = _matching(stmts, "SELECT", "fans")
    skip_sels = _matching(stmts, "SELECT", "skip_list")
    assert len(fan_sels) == 0, f"expected 0 fan prefetch SELECTs on explicit target, got {len(fan_sels)}"
    assert len(skip_sels) == 0, f"expected 0 skip_list prefetch SELECTs on explicit target, got {len(skip_sels)}"

    async with get_session() as s:
        h2 = await s.get(ScrapeHistory, (AID, f2))
        assert h2 is not None and h2.last_message_id == 250, h2


async def case_write_mass_optimistic_rows_isolates_preview_failure_and_reports_zero_on_msg_failure():
    from contextlib import asynccontextmanager
    from db import of_writer

    assert not hasattr(attribution, "reconcile_mass_placeholder")

    now = datetime.utcnow().replace(microsecond=0)
    fans1 = [92501, 92502, 92503]
    fans2 = [92511, 92512]
    async with get_session() as s:
        mr1 = MassRun(account_id=AID, status=MASS_RUN_RUNNING, recipient_count=len(fans1))
        mr2 = MassRun(account_id=AID, status=MASS_RUN_RUNNING, recipient_count=len(fans2))
        s.add_all([mr1, mr2])
        await s.flush()
        run1, run2 = int(mr1.id), int(mr2.id)

    real_immediate = of_writer.immediate

    def _failing_immediate(fail_table: str):
        class _WrapConn:
            def __init__(self, inner):
                self._inner = inner

            def begin_nested(self):
                return self._inner.begin_nested()

            async def execute(self, stmt, *a, **kw):
                if getattr(getattr(stmt, "table", None), "name", "") == fail_table:
                    raise RuntimeError(f"boom {fail_table}")
                return await self._inner.execute(stmt, *a, **kw)

        @asynccontextmanager
        async def _ctx():
            async with real_immediate() as conn:
                yield _WrapConn(conn)
        return _ctx

    of_writer.immediate = _failing_immediate("chats")
    try:
        n1 = await attribution.write_mass_optimistic_rows(
            account_id=AID, fan_ids=fans1, mass_run_id=run1, sent_by_employee_id=None,
            body="hello", price_cents=0, created_at=now, automation_kind="send_mass_message", emit_live=False,
        )
    finally:
        of_writer.immediate = real_immediate

    assert n1 == len(fans1), n1
    async with get_session() as s:
        saved = (await s.execute(select(Message.fan_id).where(
            Message.account_id == AID, Message.mass_run_id == run1,
        ))).scalars().all()
    assert sorted(saved) == fans1, f"chat preview failure rolled back committed messages: {saved}"

    n1_dup = await attribution.write_mass_optimistic_rows(
        account_id=AID, fan_ids=fans1, mass_run_id=run1, sent_by_employee_id=None,
        body="hello", price_cents=0, created_at=now, automation_kind="send_mass_message", emit_live=False,
    )
    assert n1_dup == 0, f"duplicate optimistic replay must report 0 newly inserted rows, got {n1_dup}"

    of_writer.immediate = _failing_immediate("messages")
    try:
        n2 = await attribution.write_mass_optimistic_rows(
            account_id=AID, fan_ids=fans2, mass_run_id=run2, sent_by_employee_id=None,
            body="hello", price_cents=0, created_at=now, automation_kind="send_mass_message", emit_live=False,
        )
    finally:
        of_writer.immediate = real_immediate

    assert n2 == 0, f"expected 0 when message batch fails, got {n2}"


async def case_explicit_scrape_rechecks_deferred_history_before_ascending():
    import sqlite3

    now = datetime.utcnow().replace(microsecond=0)
    f1, f2 = 91401, 91402
    async with get_session() as s:
        s.add(Chat(account_id=AID, fan_id=f1, unread_count=0))
        s.add(Chat(account_id=AID, fan_id=f2, unread_count=0))
        s.add(ScrapeHistory(account_id=AID, fan_id=f1, last_message_id=10, last_scrape_at=now - timedelta(hours=1)))

    asc_calls: list[int] = []
    db_path = engine.url.database
    assert db_path

    class _FakeClient:
        user_id = 999

        def get_messages(self, chat_id, **kw):
            if kw.get("order") == "asc":
                asc_calls.append(int(chat_id))
                return {"list": [], "hasMore": False}
            if int(chat_id) == f1:
                with sqlite3.connect(db_path) as ext:
                    ext.execute(
                        "INSERT INTO scrape_history (account_id, fan_id, last_scrape_at, history_deferred_at) "
                        "VALUES (?, ?, ?, ?)",
                        (AID, f2, now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d %H:%M:%S")),
                    )
                    ext.commit()
                return {"list": [], "hasMore": False}
            return {
                "list": [{"id": 500, "text": "hello", "fromUser": {"id": f2}, "createdAt": now.isoformat() + "Z"}],
                "hasMore": True,
            }

    real_mk, real_sleep = ax._make_client, scrape_chats._PAGE_SLEEP_S
    ax._make_client = lambda _aid: _FakeClient()
    scrape_chats._PAGE_SLEEP_S = 0.0
    try:
        out = await scrape_chats._automation_scrape_chats(AID, {"chat_ids": [f1, f2]}, run_id=0)
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S = real_mk, real_sleep

    assert out["chats_scanned"] == 2, out
    assert asc_calls == [], f"cross-process deferred history must prevent ascending GET: {asc_calls}"


_harness.run()
