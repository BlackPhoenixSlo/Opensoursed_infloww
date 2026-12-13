#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, event as sa_event, insert, text, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import automation_executor  # noqa: E402
import clock_api  # noqa: E402
import employees  # noqa: E402
import events  # noqa: E402
import fans  # noqa: E402
import notifications_api  # noqa: E402
import ownership  # noqa: E402
import permission_cache  # noqa: E402
import saved_replies_api  # noqa: E402
import script_links  # noqa: E402
import sensitive_words_api  # noqa: E402
import server  # noqa: E402
import thread_heads  # noqa: E402
import vault_ai_api  # noqa: E402
import vault_sends_api  # noqa: E402
import webhook_dispatch  # noqa: E402
from automations import _customs, _skiplist, lifecycle_messages  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    AccountHealth,
    CatalogItem,
    ClockEvent,
    ContentOffer,
    Employee,
    Fan,
    Message,
    SavedReply,
    ScheduledJob,
    ScrapeHistory,
    SensitiveWord,
    SkipList,
    SubscriberCrawl,
    SubscriberSnapshot,
    Transaction,
    VaultItem,
    VaultSend,
)

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")
OWNER_A = fx.login_owner("agency_a_owner")
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _capture_sync(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


def _capture(coro):
    _sql.clear()
    res = asyncio.run(coro)
    return res, list(_sql)


def _selects(stmts: list[str], substr: str | None = None) -> list[str]:
    out = [q for q in stmts if q.lstrip().upper().startswith("SELECT")]
    if substr is not None:
        sub = substr.lower()
        out = [q for q in out if sub in q.lower()]
    return out


def case_skiplist_customs_identities_and_renew_off_cached_and_invalidated():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(SkipList(account_id=AID, fan_id=71001, reason=_skiplist.MUTED_CREATOR_REASON, added_at=now))
            s.add(Fan(
                account_id=AID, fan_id=71002, of_username="f71002", of_display_name="Fan 71002",
                customs_owed_at=now,
            ))
            s.add(SubscriberCrawl(account_id=AID, crawled_at=now))
            s.add(SubscriberSnapshot(
                account_id=AID, fan_id=71002, renew_on=False,
                expired_at=now + timedelta(days=5), seen_at=now,
            ))
    asyncio.run(_seed())

    assert 71001 in asyncio.run(_skiplist.load_hard_skip_ids(AID))
    ids, stmts = _capture(_skiplist.load_hard_skip_ids(AID))
    assert 71001 in ids and not _selects(stmts, "skip_list"), stmts
    skipped, stmts = _capture(_skiplist.is_hard_skipped(AID, 71001))
    assert skipped is True and not _selects(stmts, "skip_list"), stmts
    asyncio.run(_skiplist.load_of_restricted_ids(AID))
    restricted, stmts = _capture(_skiplist.load_of_restricted_ids(AID))
    assert restricted == set() and not _selects(stmts, "skip_list"), stmts

    async def _add_skip():
        async with get_session() as s:
            s.add(SkipList(account_id=AID, fan_id=71003, reason=_skiplist.MANUAL_RESTRICT_REASON, added_at=now))
    asyncio.run(_add_skip())
    assert 71003 in asyncio.run(_skiplist.load_hard_skip_ids(AID))

    assert 71002 in asyncio.run(_customs.owed_fan_ids(AID))
    owed, stmts = _capture(_customs.owed_fan_ids(AID))
    assert 71002 in owed and not _selects(stmts, "fans"), stmts

    async def _touch_fan_recv():
        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == AID, Fan.fan_id == 71002)
                            .values(last_message_received_at=now))
    asyncio.run(_touch_fan_recv())
    owed_after_recv, stmts = _capture(_customs.owed_fan_ids(AID))
    assert 71002 in owed_after_recv and not _selects(stmts, "fans"), stmts

    ident = asyncio.run(fans.load_fan_identities(AID, {71002}))
    assert 71002 in ident
    ident2, stmts = _capture(fans.load_fan_identities(AID, {71002}))
    assert ident2[71002]["name"] == "Fan 71002" and not _selects(stmts, "fans"), stmts

    async def _rename_fan():
        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == AID, Fan.fan_id == 71002)
                            .values(of_display_name="Renamed 71002", customs_owed_at=None))
    asyncio.run(_rename_fan())
    assert 71002 not in asyncio.run(_customs.owed_fan_ids(AID))
    assert asyncio.run(fans.load_fan_identities(AID, {71002}))[71002]["name"] == "Renamed 71002"

    assert 71002 in asyncio.run(lifecycle_messages.renew_off_fan_ids(AID, {71002}, now))
    renew2, stmts = _capture(lifecycle_messages.renew_off_fan_ids(AID, {71002}, now))
    assert 71002 in renew2 and not _selects(stmts, "subscriber_"), stmts

    async def _flip_renew():
        async with get_session() as s:
            await s.execute(update(SubscriberSnapshot).where(
                SubscriberSnapshot.account_id == AID, SubscriberSnapshot.fan_id == 71002
            ).values(renew_on=True))
    asyncio.run(_flip_renew())
    assert 71002 not in asyncio.run(lifecycle_messages.renew_off_fan_ids(AID, {71002}, now))


def case_sensitive_words_saved_replies_vault_items_and_scheduled_sends_cached():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(SensitiveWord(agency_user_id=IDS["agency_a_owner"], word="forbidden1", word_key="forbidden1"))
            s.add(SavedReply(
                account_id=AID, title="Intro", text="Hello there this is a long saved reply text",
                price_cents=0, script_id="welcome", script_step=1, created_at=now, updated_at=now,
            ))
            s.add(VaultItem(
                account_id=AID, media_id=72001, kind="photo", raw_json='{"id":72001,"type":"photo"}',
                created_at=now,
            ))
            s.add(ScheduledJob(
                account_id=AID, kind="scheduled_send", status="pending",
                run_at=now + timedelta(minutes=10),
                payload_json='{"fan_id": 72099, "text": "soon"}',
            ))
    asyncio.run(_seed())

    assert "forbidden1" in OWNER_A.get(f"/admin/sensitive-words?account_id={AID}").json()["words"]
    r_sw, stmts = _capture_sync(lambda: OWNER_A.get(f"/admin/sensitive-words?account_id={AID}"))
    assert "forbidden1" in r_sw.json()["words"] and not _selects(stmts, "sensitive_words"), stmts
    OWNER_A.post("/admin/sensitive-words/add", json={"words": ["forbidden2"]})
    assert "forbidden2" in OWNER_A.get(f"/admin/sensitive-words?account_id={AID}").json()["words"]

    assert len(OWNER_A.get(f"/admin/saved-replies?account_id={AID}").json()["list"]) >= 1
    r_sr, stmts = _capture_sync(lambda: OWNER_A.get(f"/admin/saved-replies?account_id={AID}"))
    assert r_sr.status_code == 200 and not _selects(stmts, "saved_replies"), stmts

    async def _probe_text_index():
        async with get_session() as s:
            return await script_links._text_index(s, AID)
    assert asyncio.run(_probe_text_index())
    _, stmts = _capture(_probe_text_index())
    assert not _selects(stmts, "saved_replies"), stmts

    assert OWNER_A.get(f"/admin/vault-ai/items?account_id={AID}").status_code == 200
    r_vi, stmts = _capture_sync(lambda: OWNER_A.get(f"/admin/vault-ai/items?account_id={AID}"))
    assert r_vi.status_code == 200 and not _selects(stmts, "vault_items"), stmts

    r_ss1 = OWNER_A.get("/api/of/v2/scheduled-sends?fan_id=72099", headers={"x-account-id": AID})
    assert len(r_ss1.json()["list"]) == 1
    r_ss2, stmts = _capture_sync(
        lambda: OWNER_A.get("/api/of/v2/scheduled-sends?fan_id=72099", headers={"x-account-id": AID})
    )
    assert len(r_ss2.json()["list"]) == 1 and not _selects(stmts, "scheduled_jobs"), stmts

    import accounts_admin_api
    nc1 = asyncio.run(accounts_admin_api._no_chatter([AID]))
    nc2, stmts = _capture(accounts_admin_api._no_chatter([AID]))
    assert nc2 == nc1 and not _selects(stmts, "chatter_users"), stmts


def case_history_deferred_vault_sends_and_fan_history_cached():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(ScrapeHistory(account_id=AID, fan_id=73001, history_deferred_at=now))
    asyncio.run(_seed())

    assert asyncio.run(webhook_dispatch.history_deferred(AID, 73001)) is True
    hd, stmts = _capture(webhook_dispatch.history_deferred(AID, 73001))
    assert hd is True and not _selects(stmts, "scrape_history"), stmts
    hd_other, stmts = _capture(webhook_dispatch.history_deferred(AID, 73999))
    assert hd_other is False and not _selects(stmts, "scrape_history"), stmts

    async def _uncommitted_check():
        async with get_session() as s:
            await s.execute(update(ScrapeHistory).where(
                ScrapeHistory.account_id == AID, ScrapeHistory.fan_id == 73001
            ).values(history_deferred_at=None))
            assert await webhook_dispatch.history_deferred(AID, 73001, s=s) is False
            await s.rollback()
    asyncio.run(_uncommitted_check())
    assert asyncio.run(webhook_dispatch.history_deferred(AID, 73001)) is True

    body = {
        "account_id": AID,
        "fan_id": 73001,
        "items": [{"media_ids": [73101], "message_id": 73201, "price_cents": 500, "was_purchased": False}],
    }
    r1 = OWNER_A.post("/admin/vault/sends/backfill", json=body)
    assert r1.status_code == 200 and r1.json()["inserted"] == 1
    r2, stmts = _capture_sync(lambda: OWNER_A.post("/admin/vault/sends/backfill", json=body))
    assert r2.status_code == 200 and r2.json()["skipped"] == 1
    assert not _selects(stmts, "vault_sends"), f"expected 0 vault_sends SELECT on repeat backfill, got {stmts}"

    fh1 = OWNER_A.get(f"/admin/vault/fan-history?account_id={AID}&fan_id=73001")
    assert "73101" in fh1.json()["by_media"]
    fh2, stmts = _capture_sync(lambda: OWNER_A.get(f"/admin/vault/fan-history?account_id={AID}&fan_id=73001"))
    assert "73101" in fh2.json()["by_media"] and not _selects(stmts, "vault_sends") and not _selects(stmts, "transactions"), stmts

    async def _send_msg():
        async with get_session() as s:
            s.add(Message(account_id=AID, fan_id=73001, message_id=73999, direction="out", body="hi",
                          media_ids="[]", media_count=0, price_cents=0, is_paid=False, is_tip=False,
                          is_unsent=False, is_promise=False, created_at=now, ingested_at=now))
    asyncio.run(_send_msg())
    fh3, stmts = _capture_sync(lambda: OWNER_A.get(f"/admin/vault/fan-history?account_id={AID}&fan_id=73001"))
    assert "73101" in fh3.json()["by_media"] and not _selects(stmts, "vault_sends") and not _selects(stmts, "transactions"), stmts

    async def _add_tx():
        async with get_session() as s:
            s.add(Transaction(account_id=AID, fan_id=73001, kind="message", message_id=73201,
                              amount_cents=1200, currency="USD", occurred_at=now, status="cleared", source="ledger"))
    asyncio.run(_add_tx())
    fh4 = OWNER_A.get(f"/admin/vault/fan-history?account_id={AID}&fan_id=73001")
    assert fh4.status_code == 200 and fh4.json()["by_media"]["73101"]["total_paid_cents"] == 1200, fh4.json()

    async def _delete_send():
        async with get_session() as s:
            await s.execute(delete(VaultSend).where(VaultSend.account_id == AID, VaultSend.fan_id == 73001))
    asyncio.run(_delete_send())
    r3 = OWNER_A.post("/admin/vault/sends/backfill", json=body)
    assert r3.status_code == 200 and r3.json()["inserted"] == 1, r3.json()


def case_ownership_single_union_employee_name_and_thread_heads_cached():
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(VaultSend(
                account_id=AID, fan_id=74001, media_id=74101, message_id=74201,
                price_cents=1000, sent_at=now, was_purchased=True,
            ))
            s.add(Message(
                account_id=AID, fan_id=74001, message_id=74202, direction="out",
                body="paid", media_ids="[74102]", media_count=1, price_cents=500,
                is_paid=True, created_at=now,
            ))
            cat = CatalogItem(account_id=AID, label="pack", media_ids="[74103]", price_cents=900)
            s.add(cat)
            await s.flush()
            s.add(ContentOffer(
                account_id=AID, fan_id=74001, item_id=cat.id,
                status="delivered", resolved_by="tip", offered_at=now,
            ))
            s.add(VaultItem(account_id=AID, media_id=74101, kind="video", created_at=now))
            emp = Employee(display_name="ChatterNameA", is_active=True, user_id=IDS["agency_a_owner"])
            s.add(emp)
            await s.flush()
            return emp.id
    emp_id = asyncio.run(_seed())

    owned, stmts = _capture(ownership.owned_or_seen_media(AID, 74001))
    assert owned == {74101, 74102, 74103}, owned
    sels = _selects(stmts)
    assert len(sels) == 1, f"expected 1 UNION ALL query for owned_or_seen_media, got {len(sels)}: {sels}"

    v1 = asyncio.run(ownership.resale_verdict(AID, 74001, [74101]))
    assert v1.blocked is True
    v2, stmts = _capture(ownership.resale_verdict(AID, 74001, [74101]))
    assert v2.blocked is True and not _selects(stmts, "vault_items"), stmts

    asyncio.run(events.publish_chat_responded(account_id=AID, fan_id=74001, employee_id=emp_id))
    _, stmts = _capture(events.publish_chat_responded(account_id=AID, fan_id=74001, employee_id=emp_id))
    assert not _selects(stmts, "employees"), stmts

    tag1 = asyncio.run(attribution._mass_sender_tag(emp_id, None))
    assert tag1 == "mass-chatternamea", tag1
    tag2, stmts = _capture(attribution._mass_sender_tag(emp_id, None))
    assert tag2 == "mass-chatternamea" and not _selects(stmts, "employees"), stmts

    async def _rename_emp():
        async with get_session() as s:
            await s.execute(update(Employee).where(Employee.id == emp_id).values(display_name="ChatterNameB"))
    asyncio.run(_rename_emp())
    assert asyncio.run(attribution._mass_sender_tag(emp_id, None)) == "mass-chatternameb"

    h1 = asyncio.run(thread_heads.load([(AID, 74001)]))
    assert (AID, 74001) in h1
    h2, stmts = _capture(thread_heads.load([(AID, 74001)]))
    assert (AID, 74001) in h2 and not _selects(stmts, "messages"), stmts


def case_clock_sweep_due_jobs_and_active_models_cached():
    now = datetime.utcnow().replace(microsecond=0)

    async def _clear_due_jobs():
        async with get_session() as s:
            await s.execute(delete(ScheduledJob).where(ScheduledJob.status == "pending", ScheduledJob.run_at <= now))
    asyncio.run(_clear_due_jobs())

    pairs, stmts = _capture(automation_executor._due_job_pairs())
    assert pairs == []
    assert not _selects(stmts, "employees"), f"empty _due_job_pairs should not query employees: {stmts}"

    m1 = asyncio.run(automation_executor._active_models())
    assert m1 >= 1
    m2, stmts = _capture(automation_executor._active_models())
    assert m2 == m1 and not _selects(stmts, "accounts"), stmts

    assert OWNER_A.get("/admin/shifts/clock-status").status_code == 200
    r_cs, stmts = _capture_sync(lambda: OWNER_A.get("/admin/shifts/clock-status"))
    assert r_cs.status_code == 200
    assert not _selects(stmts, "clock_events"), f"expected 0 clock_events SELECTs on warm clock-status, got {stmts}"

    assert asyncio.run(notifications_api.drop_pinned(AID)) == 0
    dp, stmts = _capture(notifications_api.drop_pinned(AID))
    assert dp == 0 and not _selects(stmts, "agency_notifications"), stmts


def case_read_cache_bounded_and_ttl_capped():
    try:
        import read_cache
    except ImportError as exc:
        raise AssertionError("expected bounded read_cache module") from exc
    assert 0 < read_cache.TTL_S <= 900.0, read_cache.TTL_S
    assert 0 < read_cache.MUTATION_ONLY_TTL_S <= 900.0, read_cache.MUTATION_ONLY_TTL_S
    assert read_cache.MAX_ENTRIES == 4096
    st = read_cache.stamp(("skip_list",))
    for i in range(read_cache.MAX_ENTRIES + 50):
        read_cache.store(("skip_list",), ("bound_test", i), i, st)
    assert len(read_cache._entries) <= read_cache.MAX_ENTRIES
    hit_old, _ = read_cache.get(("skip_list",), ("bound_test", 0))
    hit_new, val_new = read_cache.get(("skip_list",), ("bound_test", read_cache.MAX_ENTRIES + 49))
    assert hit_old is False and hit_new is True and val_new == read_cache.MAX_ENTRIES + 49

    permission_cache.invalidate()
    hit_after_perm, _ = read_cache.get(("skip_list",), ("bound_test", read_cache.MAX_ENTRIES + 49))
    assert hit_after_perm is False

    from db import repo as db_repo
    rollback_aid = "nsq_rollback_acct"

    async def _try_rollback_writable():
        async with get_session() as s:
            await db_repo._writable(s, {rollback_aid})
            await s.rollback()

    orig_check = db_repo.account_purge.check_registered
    db_repo.account_purge.check_registered = lambda _aid: None
    try:
        asyncio.run(_try_rollback_writable())
        assert read_cache.get(("accounts",), ("account_row_known", rollback_aid), mutation_only=True)[0] is False
        async def _check_committed():
            async with get_session() as s:
                await db_repo._writable(s, {AID})
        asyncio.run(_check_committed())
        _, stmts = _capture(_check_committed())
        assert not any("INSERT INTO accounts" in q for q in stmts), stmts
    finally:
        db_repo.account_purge.check_registered = orig_check


def case_scoped_invalidation_isolates_fans_and_falls_back_on_raw_sql():
    now = datetime.utcnow().replace(microsecond=0)
    fan1, fan2 = 79101, 79102

    async def _seed():
        async with get_session() as s:
            s.add(Message(account_id=AID, fan_id=fan1, message_id=791001, direction="out", body="m1", created_at=now))
            s.add(Message(account_id=AID, fan_id=fan2, message_id=791002, direction="out", body="m2", created_at=now))
            s.add(VaultSend(account_id=AID, fan_id=fan1, media_id=7911, message_id=791001, price_cents=500, sent_at=now))
            s.add(VaultSend(account_id=AID, fan_id=fan2, media_id=7912, message_id=791002, price_cents=500, sent_at=now))
    asyncio.run(_seed())

    assert OWNER_A.get(f"/admin/messages/{AID}/{fan1}").status_code == 200
    assert OWNER_A.get(f"/admin/messages/{AID}/{fan2}").status_code == 200
    assert OWNER_A.get(f"/admin/messages/{AID}/{fan2}/attribution").status_code == 200
    asyncio.run(vault_sends_api._fan_history(AID, fan1))
    asyncio.run(vault_sends_api._fan_history(AID, fan2))
    asyncio.run(ownership.owned_or_seen_media(AID, fan1))
    asyncio.run(ownership.owned_or_seen_media(AID, fan2))
    asyncio.run(thread_heads.load([(IDS["creator_b"], 88801)]))

    async def _write_fan1():
        async with get_session() as s:
            s.add(Message(account_id=AID, fan_id=fan1, message_id=791003, direction="out", body="m3", created_at=now + timedelta(seconds=1)))
            s.add(VaultSend(account_id=AID, fan_id=fan1, media_id=7913, message_id=791003, price_cents=500, sent_at=now))
    asyncio.run(_write_fan1())

    _, q_f2_msg = _capture_sync(lambda: OWNER_A.get(f"/admin/messages/{AID}/{fan2}"))
    assert not _selects(q_f2_msg, "messages"), f"fan1 write must not bust fan2 list_messages: {q_f2_msg}"
    _, q_f2_attr = _capture_sync(lambda: OWNER_A.get(f"/admin/messages/{AID}/{fan2}/attribution"))
    assert not _selects(q_f2_attr, "messages"), f"fan1 write must not bust fan2 attribution: {q_f2_attr}"
    _, q_f2_vh = _capture(vault_sends_api._fan_history(AID, fan2))
    assert not _selects(q_f2_vh, "vault_sends"), f"fan1 write must not bust fan2 fan_history: {q_f2_vh}"
    _, q_f2_own = _capture(ownership.owned_or_seen_media(AID, fan2))
    assert not _selects(q_f2_own), f"fan1 write must not bust fan2 owned_or_seen_media: {q_f2_own}"
    _, q_b_th = _capture(thread_heads.load([(IDS["creator_b"], 88801)]))
    assert not _selects(q_b_th, "messages"), f"AID write must not bust creator_b thread_heads: {q_b_th}"

    r_f1 = OWNER_A.get(f"/admin/messages/{AID}/{fan1}")
    assert any(m["message_id"] == 791003 for m in r_f1.json()["messages"]), r_f1.json()
    h_f1 = asyncio.run(vault_sends_api._fan_history(AID, fan1))
    assert "7913" in h_f1["by_media"], h_f1

    async def _raw_unscoped():
        async with get_session() as s:
            await s.execute(text("UPDATE messages SET body = body WHERE 1 = 0"))
            await s.execute(text("DELETE FROM vault_sends WHERE 1 = 0"))
    asyncio.run(_raw_unscoped())
    _, q_after_raw_msg = _capture_sync(lambda: OWNER_A.get(f"/admin/messages/{AID}/{fan2}"))
    assert _selects(q_after_raw_msg, "messages"), "raw unscoped UPDATE must fall back to table-wide invalidation"
    _, q_after_raw_vh = _capture(vault_sends_api._fan_history(AID, fan2))
    assert _selects(q_after_raw_vh, "vault_sends"), "raw unscoped DELETE must fall back to table-wide invalidation"


_harness.run()
