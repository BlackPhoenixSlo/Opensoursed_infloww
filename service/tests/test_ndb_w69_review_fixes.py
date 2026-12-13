#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy import event, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import fan_insights_api  # noqa: E402
import messages as msgs  # noqa: E402
import messages_unsent  # noqa: E402
import read_cache  # noqa: E402
import server  # noqa: E402
import split_inbox  # noqa: E402
import vault  # noqa: E402
from automations import apply_profiles, lifecycle_messages, reply_mass_funnel  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    Chat,
    Chatter,
    ChatterFolderAccess,
    ChatterUser,
    Fan,
    FanProfile,
    FunnelState,
    MassRun,
    Message,
    SubscriberCrawl,
    SubscriberSnapshot,
    Transaction,
    VaultItem,
    VaultSend,
)


def _raw_exec(sql: str, params: tuple = ()) -> None:
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def _plan(sql: str, params=()) -> list[str]:
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        con.close()


def case_vault_folder_move_out_of_process_hides_media_immediately():
    read_cache.invalidate_all()
    aid = "w69_vault_a"
    t0 = datetime(2026, 12, 1, 12, 0, 0)
    cid = "w69_chatter_vault"

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="Vault A"))
            s.add(VaultItem(
                account_id=aid, media_id=501, kind="photo",
                raw_json="{}", of_folder_ids=json.dumps([12]), created_at=t0,
            ))
            s.add(VaultItem(
                account_id=aid, media_id=502, kind="photo",
                raw_json="{}", of_folder_ids=json.dumps([99]), created_at=t0,
            ))
            s.add(VaultSend(
                account_id=aid, fan_id=1, media_id=501, message_id=5001,
                price_cents=1000, was_purchased=True, sent_at=t0,
            ))
            s.add(VaultSend(
                account_id=aid, fan_id=2, media_id=502, message_id=5002,
                price_cents=1000, was_purchased=True, sent_at=t0,
            ))
            s.add(Chatter(id=cid, username="w69_vch", password="pw", created_at=t0, last_seen_at=t0))
            s.add(ChatterFolderAccess(
                chatter_id=cid, account_id=aid, folder_id=12, folder_name="f12", created_at=t0,
            ))
            await s.commit()

    asyncio.run(_seed())
    ident = chatters.ChatterIdentity(
        id_=cid, username="w69_vch", display_name=None, color=None,
        owner_user_ids=frozenset({"u-w69"}), account_ids=frozenset({aid}),
    )
    tok = chatters._request_chatter.set(ident)
    try:
        r1 = asyncio.run(vault.vault_media_stats(account_id=aid))
        assert set(r1["by_media"]) == {"501"}, r1
        _raw_exec(
            "UPDATE vault_items SET of_folder_ids = ? WHERE account_id = ? AND media_id = ?",
            (json.dumps([99]), aid, 501),
        )
        r2 = asyncio.run(vault.vault_media_stats(account_id=aid))
        assert set(r2["by_media"]) == set(), f"moved media leaked from cache: {r2}"
    finally:
        chatters._request_chatter.reset(tok)


def case_fan_insights_cold_build_race_and_inplace_update():
    aid = "w69_fi_a"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="FI A"))
            s.add(Transaction(
                account_id=aid, fan_id=91001, kind="tip", amount_cents=100,
                currency="USD", status="cleared", occurred_at=now - timedelta(hours=2),
            ))
            await s.commit()

    asyncio.run(_seed())
    actor = frozenset({aid})

    async def _cold_race():
        fan_insights_api.reset_spend_cache()
        orig_ver = fan_insights_api._tx_version
        inserted = False

        async def _racing_ver(s):
            nonlocal inserted
            res = await orig_ver(s)
            if not inserted:
                inserted = True
                async with get_session() as s2:
                    s2.add(Transaction(
                        account_id=aid, fan_id=91002, kind="tip", amount_cents=250,
                        currency="USD", status="cleared", occurred_at=now - timedelta(hours=1),
                    ))
                    await s2.commit()
            return res

        tok = auth._request_user.set(auth.AuthedUser("u-w69-fi", "fi", actor))
        try:
            with patch.object(fan_insights_api, "_tx_version", _racing_ver):
                await fan_insights_api.fan_insights(aid, 91001)
            r_after = await fan_insights_api.fan_insights(aid, 91001)
        finally:
            auth._request_user.reset(tok)
        return r_after["spending_power"]["population"]

    pop = asyncio.run(_cold_race())
    assert pop == 2, f"cold-build race double-counted spender: population={pop}"

    async def _inplace_update(via_raw: bool):
        fan_insights_api.reset_spend_cache()
        tok = auth._request_user.set(auth.AuthedUser("u-w69-fi", "fi", actor))
        try:
            r0 = await fan_insights_api.fan_insights(aid, 91001)
            assert r0["spending_power"]["population"] == 2, r0
            if via_raw:
                _raw_exec(
                    "UPDATE transactions SET amount_cents = amount_cents + 5 WHERE account_id = ? AND fan_id = ?",
                    (aid, 91001),
                )
            else:
                async with get_session() as s:
                    tx = (await s.execute(
                        sa.select(Transaction).where(Transaction.account_id == aid, Transaction.fan_id == 91001).limit(1)
                    )).scalar_one()
                    tx.amount_cents += 2
                    await s.commit()
            async with get_session() as s:
                s.add(Transaction(
                    account_id=aid, fan_id=91001, kind="tip", amount_cents=50,
                    currency="USD", status="cleared", occurred_at=datetime.utcnow(),
                ))
                await s.commit()
            r1 = await fan_insights_api.fan_insights(aid, 91001)
        finally:
            auth._request_user.reset(tok)
        return r1["spending_power"]["population"]

    assert asyncio.run(_inplace_update(False)) == 2, "ORM in-place update created phantom spender"
    assert asyncio.run(_inplace_update(True)) == 2, "external in-place update created phantom spender"


def case_fan_insights_aging_sale_never_outranks_self():
    aid = "w69_fi_age"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="FI Age"))
            for i in range(19):
                s.add(Transaction(
                    account_id=aid, fan_id=92000 + i, kind="tip", amount_cents=100 + i,
                    currency="USD", status="cleared", occurred_at=now - timedelta(days=1),
                ))
            s.add(Transaction(
                account_id=aid, fan_id=92999, kind="tip", amount_cents=5000,
                currency="USD", status="cleared", occurred_at=now - timedelta(days=1),
            ))
            s.add(Transaction(
                account_id=aid, fan_id=92999, kind="tip", amount_cents=2000,
                currency="USD", status="cleared", occurred_at=now - timedelta(days=30, seconds=30),
            ))
            await s.commit()

    asyncio.run(_seed())
    actor = frozenset({aid})
    fan_insights_api.reset_spend_cache()
    tok = auth._request_user.set(auth.AuthedUser("u-w69-age", "age", actor))
    try:
        r0 = asyncio.run(fan_insights_api.fan_insights(aid, 92999))
        key = (tuple(sorted(actor)), ())
        entry = fan_insights_api._SPEND_CACHE.get(key)
        assert entry is not None
        entry.since = now - timedelta(days=30, minutes=2)
        entry.hist = {7000: 1, **{100 + i: 1 for i in range(19)}}
        r1 = asyncio.run(fan_insights_api.fan_insights(aid, 92999))
    finally:
        auth._request_user.reset(tok)
    assert r0["spending_power"]["label"] == "Top 5%", r0
    assert r1["spending_power"]["label"] == "Top 5%", f"fan outranked self after sale aged out: {r1}"


def case_chats_recent_split_inbox_and_over_64_accounts():
    aids = [f"w69_cr_{i:03d}" for i in range(70)]
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            for i, aid in enumerate(aids):
                s.add(Account(id=aid, nickname=f"CR {i}"))
                for j in (1, 2):
                    fid = i * 100 + j
                    s.add(Fan(account_id=aid, fan_id=fid, of_display_name=f"F{fid}", of_username=f"u{fid}"))
                    s.add(Chat(
                        account_id=aid, fan_id=fid, last_message_id=fid * 10,
                        last_message_at=now - timedelta(minutes=i * 2 + j),
                        last_message_preview=f"m{fid}", unread_count=0, hidden_locally=False,
                    ))
            await s.commit()

    asyncio.run(_seed())

    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM chats" in stmt:
            captured.append((stmt, params))

    tok = auth._request_user.set(auth.AuthedUser("u-w69-cr", "cr", frozenset(aids)))
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res70 = asyncio.run(server.admin_chats_recent(limit=10, account_id=None))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        auth._request_user.reset(tok)

    assert len(res70["list"]) == 10, res70
    ts = [r["lastMessage"]["createdAt"] for r in res70["list"]]
    assert ts == sorted(ts, reverse=True), ts
    for sql, params in captured:
        plan = _plan(sql, params)
        assert any("ix_chats_account_last_msg" in line for line in plan), plan
        assert not any("TEMP B-TREE FOR ORDER BY" in line and "UNION" not in line for line in plan[:2]), plan

    cid = "w69_split_chatter"
    for idx, aid in enumerate(aids[:64]):
        overrides = {str(idx * 100 + 1): 1, **{str(900000 + idx * 100 + k): 2 for k in range(30)}}
        split_inbox.remember(aid, {"group_count": 2, "assignments": overrides, "chatter_groups": {cid: 1}})

    ident = chatters.ChatterIdentity(
        id_=cid, username="w69_sp", display_name=None, color=None,
        owner_user_ids=frozenset({"u-w69-cr"}), account_ids=frozenset(aids[:64]),
    )
    captured.clear()
    tok_c = chatters._request_chatter.set(ident)
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res_sp = asyncio.run(server.admin_chats_recent(limit=10, account_id=None))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        chatters._request_chatter.reset(tok_c)

    assert len(res_sp["list"]) == 10, res_sp
    max_binds = max(len(p) for _, p in captured if isinstance(p, (list, tuple)))
    assert max_binds < 900, f"split-inbox query exceeded safe SQLite bind count: {max_binds}"


def case_read_cache_write_cte_with_comment_and_newline_invalidates():
    read_cache.invalidate_all()
    aid = "w69_cte_a"
    t0 = datetime(2026, 12, 1, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="CTE A"))
            s.add(VaultSend(
                account_id=aid, fan_id=1, media_id=701, message_id=7001,
                price_cents=500, was_purchased=False, sent_at=t0,
            ))
            await s.commit()

    asyncio.run(_seed())
    tables = ("vault_sends",)
    st = read_cache.stamp(tables)
    read_cache.store(tables, ("k", aid), "v1", st)

    async def _run_ro_cte():
        async with get_session() as s:
            await s.execute(text("WITH x AS (SELECT replace('DELETE FROM vault_sends', 'a', 'b')) SELECT * FROM x"))

    asyncio.run(_run_ro_cte())
    hit, val = read_cache.get(tables, ("k", aid))
    assert hit and val == "v1", "read-only CTE with string literal or replace() falsely invalidated cache"

    async def _run_comment_del_cte():
        async with get_session() as s:
            await s.execute(text(
                "WITH t AS (SELECT 1) DELETE/*c*/FROM vault_sends WHERE account_id = :a AND message_id = 999999"
            ), {"a": aid})
            await s.commit()

    asyncio.run(_run_comment_del_cte())
    hit2, _ = read_cache.get(tables, ("k", aid))
    assert not hit2, "write CTE with DELETE/*c*/FROM bypassed cache invalidation"

    st2 = read_cache.stamp(tables)
    read_cache.store(tables, ("k", aid), "v2", st2)

    async def _run_newline_upd_cte():
        async with get_session() as s:
            await s.execute(text(
                "WITH t AS (SELECT 1) UPDATE\nvault_sends SET price_cents = price_cents WHERE account_id = :a"
            ), {"a": aid})
            await s.commit()

    asyncio.run(_run_newline_upd_cte())
    hit3, _ = read_cache.get(tables, ("k", aid))
    assert not hit3, "write CTE with UPDATE\\n bypassed cache invalidation"


def case_local_mass_sales_single_atomic_select():
    aid = "w69_lms_a"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="LMS A"))
            mr = MassRun(account_id=aid, status="ok", queue_id=8101, started_at=now - timedelta(hours=2))
            s.add(mr)
            await s.flush()
            s.add(Message(
                account_id=aid, fan_id=1, message_id=81001, direction="out",
                mass_run_id=mr.id, price_cents=1200, is_paid=True, created_at=now - timedelta(hours=1),
            ))
            s.add(Message(
                account_id=aid, fan_id=2, message_id=81002, direction="out",
                mass_run_id=None, price_cents=1800, is_paid=True,
                raw_json=json.dumps({"queueId": 8102}), created_at=now - timedelta(hours=1),
            ))
            await s.commit()
            return int(mr.id)

    rid = asyncio.run(_seed())
    captured: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if stmt.lstrip().upper().startswith("SELECT") and "FROM messages" in stmt:
            captured.append(stmt)

    async def _query():
        async with get_session() as s:
            return await msgs.local_mass_sales(
                s, aid, runs={rid: rid}, queues={8102: 999999}, since=now - timedelta(days=1),
            )

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        sales = asyncio.run(_query())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert sales == {rid: (1, 1200), 999999: (1, 1800)}, sales
    assert len(captured) == 1, f"local_mass_sales ran {len(captured)} SELECTs instead of 1 atomic statement"


def case_apply_profiles_chunk_isolation_and_bind_limit():
    aid = "w69_ap_a"
    now = datetime.utcnow()
    assert apply_profiles._WRITE_BATCH <= 40, apply_profiles._WRITE_BATCH

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="AP A"))
            for i in range(50):
                fid = 82000 + i
                s.add(Fan(account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}"))
                s.add(FanProfile(
                    account_id=aid, fan_id=fid, nickname=f"N{i}", short_bio="bio",
                    last_generated_at=now - timedelta(hours=1),
                ))
            await s.commit()

    asyncio.run(_seed())

    orig_batch = apply_profiles._apply_batch
    chunk_calls = 0

    async def _fail_second_chunk(account_id, items, ts):
        nonlocal chunk_calls
        chunk_calls += 1
        if chunk_calls == 1:
            await orig_batch(account_id, items, ts)
            async with get_session() as s:
                f0 = await s.get(Fan, (aid, 82000))
                f0.applied_notes = "CONCURRENT_GEN_INFO_NOTE"
                await s.commit()
            return
        raise RuntimeError("injected chunk 2 error")

    with patch.object(apply_profiles, "_apply_batch", _fail_second_chunk):
        res = asyncio.run(apply_profiles.run(aid, {"limit": 500}, run_id=99))

    assert res["applied"] == 50 and res["errors"] == 0, res
    async def _check_note():
        async with get_session() as s:
            return (await s.get(Fan, (aid, 82000))).applied_notes

    note = asyncio.run(_check_note())
    assert note == "CONCURRENT_GEN_INFO_NOTE", f"committed chunk 1 was replayed and overwrote concurrent note: {note}"


def case_unsent_exact_queue_id_older_than_7d_when_sent_at_none():
    aid = "w69_uns_a"
    old_ts = datetime.utcnow() - timedelta(days=20)

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="UNS A"))
            s.add(Message(
                account_id=aid, fan_id=1, message_id=83001, direction="out",
                body="old blast", created_at=old_ts,
                raw_json=json.dumps({"queueId": 8301}), is_unsent=False,
            ))
            await s.commit()

    asyncio.run(_seed())
    flipped, _ = asyncio.run(messages_unsent.mark_queue_copies_unsent(aid, 8301, body=None, sent_at=None))
    assert flipped == 1, f"old exact queueId copy was missed: flipped={flipped}"


def case_renew_off_key_includes_crawl_timestamp():
    read_cache.invalidate_all()
    aid = "w69_ren_a"
    t1 = datetime.utcnow().replace(microsecond=0) - timedelta(hours=2)
    t2 = t1 + timedelta(hours=1)
    now = t2 + timedelta(minutes=10)

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="REN A"))
            s.add(SubscriberCrawl(account_id=aid, crawled_at=t1))
            s.add(SubscriberSnapshot(
                account_id=aid, fan_id=84001, subscribe_at=t1 - timedelta(days=5),
                expired_at=now + timedelta(days=5), renew_on=False, seen_at=t1,
            ))
            await s.commit()

    asyncio.run(_seed())
    r1 = asyncio.run(lifecycle_messages.renew_off_fan_ids(aid, {84001}, now))
    assert r1 == {84001}, r1

    _raw_exec(
        "UPDATE subscriber_crawl SET crawled_at = ? WHERE account_id = ?",
        (t2.isoformat(sep=" "), aid),
    )
    _raw_exec(
        "UPDATE subscriber_snapshot SET renew_on = 1, seen_at = ? WHERE account_id = ? AND fan_id = ?",
        (t2.isoformat(sep=" "), aid, 84001),
    )
    for k in list(read_cache._entries):
        if isinstance(k[-1], tuple) and k[-1][:2] == ("last_crawl", aid):
            read_cache._entries.pop(k, None)

    r2 = asyncio.run(lifecycle_messages.renew_off_fan_ids(aid, {84001}, now))
    assert r2 == set(), f"stale crawl result returned after newer crawl: {r2}"


def case_funnel_tracked_fans_batch_filters_only_fan():
    aid = "w69_fn_a"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="FN A"))
            mr = MassRun(account_id=aid, status="ok", started_at=now)
            s.add(mr)
            await s.flush()
            for fid in (85001, 85002, 85003):
                s.add(FunnelState(mass_run_id=mr.id, fan_id=fid, status="pending", current_step=0, updated_at=now))
            await s.commit()
            return int(mr.id)

    rid = asyncio.run(_seed())
    got = asyncio.run(reply_mass_funnel._tracked_fans_batch([rid], only_fan=85002))
    assert got == {rid: {85002}}, got


def case_fan_insights_message_upsert_keeps_warm_cache():
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    aid = "w69_fi_msg"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="FI Msg"))
            s.add(Transaction(
                account_id=aid, fan_id=93001, kind="tip", amount_cents=500,
                currency="USD", status="cleared", occurred_at=now - timedelta(hours=1),
            ))
            await s.commit()

    asyncio.run(_seed())
    actor = frozenset({aid})
    fan_insights_api.reset_spend_cache()
    tok = auth._request_user.set(auth.AuthedUser("u-w69-msg", "msg", actor))
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if "FROM transactions" in stmt:
            seen.append(stmt)

    try:
        asyncio.run(fan_insights_api.fan_insights(aid, 93001))

        async def _upsert_msg():
            async with get_session() as s:
                ins = sqlite_insert(Message).values(
                    account_id=aid, fan_id=93001, message_id=930001, direction="in",
                    body="hi", created_at=now,
                )
                await s.execute(ins.on_conflict_do_update(
                    index_elements=["account_id", "fan_id", "message_id"],
                    set_={"body": "hi2"},
                ))
                await s.commit()

        asyncio.run(_upsert_msg())
        seen.clear()
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        try:
            asyncio.run(fan_insights_api.fan_insights(aid, 93001))
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    finally:
        auth._request_user.reset(tok)
    assert not any("GROUP BY" in q for q in seen), f"message upsert invalidated fan insights cache: {seen}"


def case_chats_recent_nine_group_split_inbox_stays_under_999_binds():
    aids = [f"w69_9g_{i:02d}" for i in range(28)]
    cid = "w69_9g_chatter"
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            for i, aid in enumerate(aids):
                s.add(Account(id=aid, nickname=f"9G {i}"))
                s.add(Chat(
                    account_id=aid, fan_id=94000 + i, last_message_id=940000 + i,
                    last_message_at=now - timedelta(minutes=i), last_message_preview="hi",
                    unread_count=0, hidden_locally=False,
                ))
            await s.commit()

    asyncio.run(_seed())
    for i, aid in enumerate(aids):
        assigns = {str(94000 + i * 10 + g): g for g in range(1, 10)}
        split_inbox.remember(aid, {"group_count": 9, "assignments": assigns, "chatter_groups": {cid: 1}})

    ident = chatters.ChatterIdentity(
        id_=cid, username="w69_9g", display_name=None, color=None,
        owner_user_ids=frozenset({"u-w69-9g"}), account_ids=frozenset(aids),
    )
    binds: list[int] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM chats" in stmt and isinstance(params, (list, tuple)):
            binds.append(len(params))

    tok = chatters._request_chatter.set(ident)
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        asyncio.run(server.admin_chats_recent(limit=10, account_id=None))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        chatters._request_chatter.reset(tok)

    assert binds and max(binds) < 900, f"9-group split-inbox query exceeded 900 binds: {binds}"


def case_unsent_over_500_hits_updates_in_bounded_batches():
    aid = "w69_uns_510"
    old_ts = datetime.utcnow() - timedelta(days=15)

    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname="UNS 510"))
            s.add_all([
                Message(
                    account_id=aid, fan_id=1000 + i, message_id=950000 + i, direction="out",
                    body="blast", created_at=old_ts,
                    raw_json=json.dumps({"queueId": 9501}), is_unsent=False,
                )
                for i in range(510)
            ])
            await s.commit()

    asyncio.run(_seed())
    upd_binds: list[int] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if stmt.lstrip().upper().startswith("UPDATE") and "messages" in stmt.lower():
            if isinstance(params, (list, tuple)):
                upd_binds.append(len(params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        flipped, _ = asyncio.run(messages_unsent.mark_queue_copies_unsent(aid, 9501, body=None, sent_at=None))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert flipped == 510, flipped
    assert len(upd_binds) == 2 and max(upd_binds) < 900, upd_binds


def case_read_cache_quoted_identifier_with_dashes_in_write_cte():
    read_cache.invalidate_all()
    aid = "w69_cte_q"
    tables = ("vault_sends",)
    st = read_cache.stamp(tables)
    read_cache.store(tables, ("q", aid), "v1", st)

    async def _run():
        async with get_session() as s:
            await s.execute(text(
                'WITH t AS (SELECT 1 AS "fan--id") DELETE FROM "vault_sends" WHERE account_id = :a AND message_id = -1'
            ), {"a": aid})
            await s.commit()

    asyncio.run(_run())
    hit, _ = read_cache.get(tables, ("q", aid))
    assert not hit, 'quoted identifier "fan--id" hid DELETE FROM "vault_sends"'


_harness.run()
