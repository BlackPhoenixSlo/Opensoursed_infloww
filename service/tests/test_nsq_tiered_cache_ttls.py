#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, event as sa_event, text, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import agency_copy  # noqa: E402
import attribution  # noqa: E402
import clock_api  # noqa: E402
import employees  # noqa: E402
import job_queue  # noqa: E402
import messages  # noqa: E402
import permission_cache  # noqa: E402
import read_cache  # noqa: E402
import thread_heads  # noqa: E402
import webhook_dispatch  # noqa: E402
from automations import scrape_chats  # noqa: E402
from db import of_writer  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Chat,
    ClockEvent,
    Employee,
    MassRun,
    Message,
    SavedReply,
    SensitiveWord,
    SettingsVersion,
    Shift,
)

IDS = fx.seed_two_agencies()
OWNER_A_ID = IDS["agency_a_owner"]
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")
OWNER_A = fx.login_owner("agency_a_owner")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _selects(stmts: list[str], substr: str | None = None) -> list[str]:
    out = [q for q in stmts if q.lstrip().upper().startswith("SELECT")]
    if substr is not None:
        sub = substr.lower()
        out = [q for q in out if sub in q.lower()]
    return out


def _db_path() -> str:
    return engine.url.database


def case_tier_ttls_and_global_zero_disable():
    assert permission_cache.TTL_S == 45.0
    send_gate_ttl = getattr(permission_cache, "SEND_GATE_TTL_S", None)
    assert send_gate_ttl is not None and 60.0 <= send_gate_ttl <= 120.0, send_gate_ttl
    assert read_cache.TTL_S == 300.0
    mut_ttl = getattr(read_cache, "MUTATION_ONLY_TTL_S", None)
    assert mut_ttl == 900.0, mut_ttl
    assert scrape_chats._PAGE_SEEN_TTL_S == 90.0
    assert messages._RECONCILE_TTL_S == 90.0
    assert account_health._health_cache._effective_ttl() == permission_cache.TTL_S
    assert job_queue._rules_cache._effective_ttl() == send_gate_ttl
    assert webhook_dispatch._ai_cfg_cache._effective_ttl() == send_gate_ttl
    assert webhook_dispatch._mass_run_cache._effective_ttl() == send_gate_ttl

    st = read_cache.stamp(("saved_replies",))
    read_cache.store(("saved_replies",), ("zero_test",), "ok", st)
    assert read_cache.get(("saved_replies",), ("zero_test",))[0] is True

    saved_ttl = permission_cache.TTL_S
    try:
        permission_cache.TTL_S = 0
        assert account_health._health_cache._effective_ttl() == 0.0
        assert read_cache.get(("saved_replies",), ("zero_test",))[0] is False
    finally:
        permission_cache.TTL_S = saved_ttl


def case_permission_writes_do_not_wipe_unrelated_read_cache_but_full_reset_does():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(SavedReply(
                account_id=AID, title="TTLKeep", text="Keep cached across employee writes",
                price_cents=0, created_at=now, updated_at=now,
            ))

    asyncio.run(_seed())
    assert OWNER_A.get(f"/admin/saved-replies?account_id={AID}").status_code == 200

    async def _add_employee():
        async with get_session() as s:
            s.add(Employee(display_name="TempStaff", color="#112233", is_active=True, user_id=OWNER_A_ID))

    asyncio.run(_add_employee())
    _sql.clear()
    r2 = OWNER_A.get(f"/admin/saved-replies?account_id={AID}")
    assert r2.status_code == 200
    assert not _selects(_sql, "saved_replies"), f"employee write should not wipe saved_replies cache: {_sql}"

    permission_cache.invalidate()
    _sql.clear()
    r3 = OWNER_A.get(f"/admin/saved-replies?account_id={AID}")
    assert r3.status_code == 200 and _selects(_sql, "saved_replies"), "full invalidate must clear read_cache"


def case_agency_copy_notify_invalidates_read_cache_sensitive_words_immediately():
    async def _seed():
        async with get_session() as s:
            s.add(SensitiveWord(agency_user_id=OWNER_A_ID, word="copyword1", word_key="copyword1"))

    asyncio.run(_seed())
    r1 = OWNER_A.get(f"/admin/sensitive-words?account_id={AID}")
    assert "copyword1" in r1.json()["words"] and "copyword2" not in r1.json()["words"]

    con = sqlite3.connect(_db_path())
    try:
        con.execute(
            "INSERT INTO sensitive_words (agency_user_id, word, word_key, created_at) "
            "VALUES (?, 'copyword2', 'copyword2', datetime('now'))",
            (OWNER_A_ID,),
        )
        con.commit()
    finally:
        con.close()

    agency_copy._notify_apply(_db_path(), {"sensitive_words"}, set())

    r2 = OWNER_A.get(f"/admin/sensitive-words?account_id={AID}")
    assert "copyword2" in r2.json()["words"], f"agency_copy notify left stale sensitive_words: {r2.json()}"


def case_placeholder_expiry_at_one_hour_in_list_messages_and_thread_heads():
    fan_id = 91001
    t0 = datetime(2026, 12, 12, 10, 0, 0)
    ph_id = attribution.mass_placeholder_message_id(77)

    async def _seed():
        async with get_session() as s:
            s.add(Message(
                account_id=AID, fan_id=fan_id, message_id=910001, direction="in", body="real older",
                media_ids="[]", media_count=0, price_cents=0, is_paid=False, is_tip=False,
                is_unsent=False, is_promise=False, created_at=t0 - timedelta(minutes=10), ingested_at=t0,
            ))
            s.add(Message(
                account_id=AID, fan_id=fan_id, message_id=ph_id, direction="out", body="mass placeholder",
                media_ids="[]", media_count=0, price_cents=0, is_paid=False, is_tip=False,
                is_unsent=False, is_promise=False, created_at=t0, ingested_at=t0,
            ))

    asyncio.run(_seed())

    class _FakeDT(datetime):
        cur = t0 + timedelta(minutes=59)

        @classmethod
        def utcnow(cls):
            return cls.cur

    with patch.object(messages, "datetime", _FakeDT):
        r_before = OWNER_A.get(f"/admin/messages/{AID}/{fan_id}?limit=1").json()
        assert [m["message_id"] for m in r_before["messages"]] == [ph_id], r_before
        heads_before = asyncio.run(thread_heads.load([(AID, fan_id)], per_chat=1))
        assert [m["message_id"] for m in heads_before[(AID, fan_id)]] == [ph_id], heads_before

        _FakeDT.cur = t0 + timedelta(minutes=61)
        r_after = OWNER_A.get(f"/admin/messages/{AID}/{fan_id}?limit=1").json()
        assert [m["message_id"] for m in r_after["messages"]] == [910001], (
            f"list_messages served expired placeholder past 1h: {r_after}"
        )
        heads_after = asyncio.run(thread_heads.load([(AID, fan_id)], per_chat=1))
        assert [m["message_id"] for m in heads_after[(AID, fan_id)]] == [910001], (
            f"thread_heads served expired placeholder past 1h: {heads_after}"
        )


def case_blasted_recently_flips_false_past_window_without_waiting_for_ttl():
    t0 = datetime(2026, 12, 12, 12, 0, 0)
    win = webhook_dispatch._BLAST_SCRAPE_WINDOW

    async def _seed():
        async with get_session() as s:
            s.add(MassRun(account_id=AID, body="blast", sent_at=t0, status="sent"))

    asyncio.run(_seed())

    class _FakeDT(datetime):
        cur = t0 + win - timedelta(seconds=5)

        @classmethod
        def utcnow(cls):
            return cls.cur

    with patch.object(webhook_dispatch, "datetime", _FakeDT):
        assert asyncio.run(webhook_dispatch._blasted_recently(AID)) is True
        _FakeDT.cur = t0 + win + timedelta(seconds=5)
        assert asyncio.run(webhook_dispatch._blasted_recently(AID)) is False
        assert webhook_dispatch._blast_recent_from_cached(
            webhook_dispatch._mass_run_cache.get(("last_blast_at", AID)),
        ) is False


def case_sweep_applies_scheduled_clock_out_reduction_without_write():
    t0 = datetime(2026, 12, 12, 14, 0, 0)

    async def _seed():
        from types import SimpleNamespace
        emp_id = await employees.get_owner_employee_id(SimpleNamespace(id=OWNER_A_ID, username="agency_a_owner"))
        async with get_session() as s:
            s.add(SettingsVersion(
                user_id=OWNER_A_ID, tab="time-tracking", effective_from=t0 - timedelta(hours=1),
                config_json='{"enabled": true, "auto_clock_out_minutes": 60}',
            ))
            s.add(SettingsVersion(
                user_id=OWNER_A_ID, tab="time-tracking", effective_from=t0 + timedelta(minutes=20),
                config_json='{"enabled": true, "auto_clock_out_minutes": 10}',
            ))
            ev = ClockEvent(
                employee_id=emp_id, agency_user_id=OWNER_A_ID,
                in_utc=t0, last_seen_utc=t0,
            )
            s.add(ev)
            await s.flush()
            return ev.id

    ev_id = asyncio.run(_seed())

    class _FakeDT(datetime):
        cur = t0 + timedelta(minutes=15)

        @classmethod
        def utcnow(cls):
            return cls.cur

    with patch.object(clock_api, "datetime", _FakeDT):
        assert OWNER_A.get("/admin/shifts/clock-status").status_code == 200
        async def _is_open():
            async with get_session() as s:
                ev = await s.get(ClockEvent, ev_id)
                return ev is not None and ev.out_utc is None
        assert asyncio.run(_is_open()) is True

        _FakeDT.cur = t0 + timedelta(minutes=21)
        assert OWNER_A.get("/admin/shifts/clock-status").status_code == 200
        assert asyncio.run(_is_open()) is False, "scheduled auto_clock_out reduction did not fire on clock flip"


def case_fk_delete_cascades_and_mirror_delete_listeners():
    now = datetime.utcnow().replace(microsecond=0)
    fan_id = 91099

    async def _seed_and_delete():
        async with get_session() as s:
            mr = MassRun(account_id=AID, body="del", sent_at=now, status="sent")
            sh = Shift(
                agency_user_id=OWNER_A_ID, start_utc=now, end_utc=now + timedelta(hours=1),
                tz="UTC", status="scheduled", created_by=OWNER_A_ID,
            )
            s.add_all([mr, sh])
            await s.flush()
            return mr.id, sh.id

    mr_id, sh_id = asyncio.run(_seed_and_delete())
    st_msg = read_cache.stamp(("messages",), account_id=AID, fan_id=fan_id)
    st_clk = read_cache.stamp(("clock_events.lifecycle",))

    async def _del():
        async with get_session() as s:
            await s.execute(delete(MassRun).where(MassRun.id == mr_id))
            await s.execute(delete(Shift).where(Shift.id == sh_id))

    asyncio.run(_del())
    assert read_cache.stamp(("messages",), account_id=AID, fan_id=fan_id) != st_msg, (
        "DELETE FROM mass_runs must invalidate messages cache"
    )
    assert read_cache.stamp(("clock_events.lifecycle",)) != st_clk, (
        "DELETE FROM shifts must invalidate clock_events.lifecycle cache"
    )

    page_row = {
        "id": 919001, "fromUser": {"id": fan_id}, "text": "persist me",
        "price": 0, "isOpened": False, "createdAt": now.isoformat() + "Z",
    }
    asyncio.run(scrape_chats.save_thread_page(AID, fan_id, AID, [page_row]))
    chat_row = {
        "withUser": {"id": fan_id}, "unreadMessagesCount": 2,
        "lastMessage": page_row,
    }
    asyncio.run(messages.reconcile_chats_from_of(AID, [chat_row]))

    async def _wipe_rows():
        async with get_session() as s:
            await s.execute(delete(Message).where(Message.account_id == AID, Message.fan_id == fan_id))
            await s.execute(delete(Chat).where(Chat.account_id == AID, Chat.fan_id == fan_id))

    asyncio.run(_wipe_rows())
    asyncio.run(scrape_chats.save_thread_page(AID, fan_id, AID, [page_row]))
    asyncio.run(messages.reconcile_chats_from_of(AID, [chat_row]))

    async def _verify_restored():
        async with get_session() as s:
            assert await s.get(Message, (AID, fan_id, 919001)) is not None, "replay did not restore deleted Message"
            assert await s.get(Chat, (AID, fan_id)) is not None, "replay did not restore deleted Chat"

    asyncio.run(_verify_restored())


def case_savepoint_rollback_keeps_txn_write_tracking_until_commit():
    rc_key, pc_key = ("sp_rc",), ("sp_pc",)

    async def _engine_path():
        async with of_writer.immediate() as conn:
            await conn.execute(text("UPDATE employees SET color = color WHERE id = -1"))
            await conn.execute(text("SAVEPOINT sp_t"))
            await conn.execute(text("ROLLBACK TO sp_t"))
            await conn.execute(text("RELEASE sp_t"))
            read_cache.store(("employees",), rc_key, "stale", read_cache.stamp(("employees",)))
            permission_cache.store(pc_key, "stale", permission_cache.generation())

    asyncio.run(_engine_path())
    assert read_cache.get(("employees",), rc_key)[0] is False, "COMMIT after ROLLBACK TO must invalidate read_cache"
    assert permission_cache.get(pc_key) is None, "COMMIT after ROLLBACK TO must invalidate permission_cache"

    async def _session_path():
        async with get_session() as s:
            await s.execute(update(Employee).where(Employee.id == -1).values(color="#000000"))
            try:
                async with s.begin_nested():
                    raise ValueError
            except ValueError:
                pass
            assert read_cache.session_dirty(s, ("employees",)), "nested rollback dropped read_cache txn tracking"
            assert permission_cache.session_dirty(s, frozenset({"employees"})), (
                "nested rollback dropped permission_cache txn tracking"
            )

    asyncio.run(_session_path())


def case_cascade_and_unparsed_writes_reach_table_caches():
    for stmt in ("DELETE FROM accounts WHERE 1 = 0", "INSERT INTO \"$x\" VALUES (1)"):
        job_queue._rules_cache.store(("n2",), "stale_rules", job_queue._rules_cache.generation())
        webhook_dispatch._ai_cfg_cache.store(("n2",), "stale_cfg", webhook_dispatch._ai_cfg_cache.generation())
        assert job_queue._rules_cache.get(("n2",)) == "stale_rules"

        async def _write(sql=stmt):
            async with engine.connect() as conn:
                try:
                    await conn.execute(text(sql))
                except Exception:
                    pass

        asyncio.run(_write())
        assert job_queue._rules_cache.get(("n2",)) is None, f"{stmt} left automation_rules cache stale"
        assert webhook_dispatch._ai_cfg_cache.get(("n2",)) is None, f"{stmt} left ai_config cache stale"


def case_post_45s_monotonic_count_guard_nonsecurity_stays_cached_while_security_expires():
    import time as _time
    import permissions

    now = datetime.utcnow().replace(microsecond=0)
    fan_id = 91155
    base_mono = _time.monotonic()
    clock = [base_mono]

    def _mono() -> float:
        return clock[0]

    page_row = {
        "id": 919555, "fromUser": {"id": fan_id}, "text": "shift poll row",
        "price": 0, "isOpened": False, "createdAt": now.isoformat() + "Z",
    }
    chat_row = {"withUser": {"id": fan_id}, "unreadMessagesCount": 0, "lastMessage": page_row}

    with (
        patch.object(permission_cache.time, "monotonic", side_effect=_mono),
        patch.object(read_cache.time, "monotonic", side_effect=_mono),
        patch.object(scrape_chats.time, "monotonic", side_effect=_mono),
        patch.object(_time, "monotonic", side_effect=_mono),
    ):
        permission_cache.invalidate()
        asyncio.run(permissions._role_blobs({OWNER_A_ID}))
        asyncio.run(account_health.deactivated_ids())
        asyncio.run(job_queue.enabled_rules_snapshot())
        assert OWNER_A.get(f"/admin/saved-replies?account_id={AID}").status_code == 200
        assert OWNER_A.get(f"/admin/sensitive-words?account_id={AID}").status_code == 200
        asyncio.run(scrape_chats.save_thread_page(AID, fan_id, AID, [page_row]))
        asyncio.run(messages.reconcile_chats_from_of(AID, [chat_row]))

        clock[0] = base_mono + permission_cache.TTL_S + 5

        _sql.clear()
        asyncio.run(job_queue.enabled_rules_snapshot())
        assert OWNER_A.get(f"/admin/saved-replies?account_id={AID}").status_code == 200
        assert OWNER_A.get(f"/admin/sensitive-words?account_id={AID}").status_code == 200
        asyncio.run(scrape_chats.save_thread_page(AID, fan_id, AID, [page_row]))
        asyncio.run(messages.reconcile_chats_from_of(AID, [chat_row]))
        non_auth = [q for q in _sql if "from users" not in q.lower()]
        assert len(non_auth) == 0, f"non-security caches expired past the {permission_cache.TTL_S}s security TTL: {non_auth}"

        assert permission_cache.get(("roles", OWNER_A_ID)) is None, f"security roles cache must expire at {permission_cache.TTL_S}s"


def case_security_cross_process_freshness_unchanged_at_0s():
    from types import SimpleNamespace
    import chatters

    chatter_id = IDS["chatter_a"]
    chatter_client = fx.login_chatter("chatter_a")
    owner_client = fx.login_owner("agency_a_owner")
    chatter_actor = SimpleNamespace(kind="chatter", id=chatter_id)

    assert owner_client.get("/auth/me").status_code == 200
    with patch.object(chatters, "current_actor", return_value=chatter_actor):
        assert asyncio.run(chatters.allowed_folder_ids_for_chatter(AID)) is None
    assert any(a["account_id"] == AID for a in chatter_client.get("/chatter/me/accounts").json())

    emp_id = asyncio.run(employees.get_owner_employee_id(SimpleNamespace(id=OWNER_A_ID, username="agency_a_owner")))

    con = sqlite3.connect(_db_path())
    try:
        con.execute("UPDATE users SET sessions_valid_after = datetime('now', '+1 hour') WHERE id = ?", (OWNER_A_ID,))
        con.execute(
            "INSERT INTO chatter_folder_access (chatter_id, account_id, folder_id, created_at) "
            "VALUES (?, ?, 4242, datetime('now'))",
            (chatter_id, AID),
        )
        con.execute(
            "INSERT INTO chatter_account_access (chatter_id, user_id, account_id, created_at) "
            "VALUES (?, ?, ?, datetime('now'))",
            (chatter_id, OWNER_A_ID, IDS["creator_b"]),
        )
        con.execute("UPDATE employees SET is_active = 0 WHERE id = ?", (emp_id,))
        con.commit()

        assert owner_client.get("/admin/accounts").status_code == 401
        with patch.object(chatters, "current_actor", return_value=chatter_actor):
            assert asyncio.run(chatters.allowed_folder_ids_for_chatter(AID)) == frozenset({4242})
        assert chatter_client.get("/chatter/me/accounts").json() == []

        async def _owner_emp():
            async with get_session() as s:
                return await clock_api._my_employees(s, SimpleNamespace(id=OWNER_A_ID, username="agency_a_owner"), None)

        assert asyncio.run(_owner_emp())[OWNER_A_ID].is_active is False
    finally:
        con.execute("UPDATE users SET sessions_valid_after = NULL WHERE id = ?", (OWNER_A_ID,))
        con.execute("DELETE FROM chatter_folder_access WHERE chatter_id = ?", (chatter_id,))
        con.execute("DELETE FROM chatter_account_access WHERE chatter_id = ?", (chatter_id,))
        con.execute("UPDATE employees SET is_active = 1 WHERE id = ?", (emp_id,))
        con.commit()
        con.close()


_harness.run()
