#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, event as sa_event, text, update  # noqa: E402
from sqlalchemy.dialects.sqlite import insert as sqlite_insert  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import fans  # noqa: E402
import read_cache  # noqa: E402
import thread_heads  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Employee,
    Fan,
    MassRun,
    Message,
    Transaction,
    VaultSend,
)

IDS = fx.seed_two_agencies()
OWNER_A_ID = IDS["agency_a_owner"]
AID_A = IDS["creator_a"]
AID_B = IDS["creator_b"]
account_registry.upsert_account(AID_A, nickname="Narrow A")
account_registry.upsert_account(AID_B, nickname="Narrow B")
account_registry.list_accounts = lambda: [
    {"id": AID_A, "nickname": "Narrow A", "has_session": True},
    {"id": AID_B, "nickname": "Narrow B", "has_session": True},
]
OWNER_A = fx.login_owner("agency_a_owner")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _capture(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


def _selects(stmts: list[str], substr: str | None = None) -> list[str]:
    out = [q for q in stmts if q.lstrip().upper().startswith("SELECT")]
    if substr is not None:
        sub = substr.lower()
        out = [q for q in out if sub in q.lower()]
    return out


def case_vault_media_stats_ignores_non_mass_messages_and_invalidates_on_mass():
    read_cache.invalidate_all()
    t0 = datetime(2026, 12, 10, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            emp = Employee(display_name="NarrowEmp", color="#123456", is_active=True, user_id=OWNER_A_ID)
            s.add(emp)
            await s.flush()
            s.add(VaultSend(
                account_id=AID_A, fan_id=101, media_id=501, message_id=9501,
                price_cents=1200, was_purchased=False, sent_at=t0,
            ))
            await s.commit()
            return emp.id

    emp_id = asyncio.run(_seed())
    url = f"/admin/vault/media-stats?account_id={AID_A}"
    r0, s0 = _capture(lambda: OWNER_A.get(url))
    assert r0.status_code == 200 and "501" in r0.json()["by_media"]
    assert _selects(s0, "vault_sends")

    async def _inbound_dm_and_chatter_send():
        async with get_session() as s:
            await s.execute(sqlite_insert(Message).values(
                account_id=AID_A, fan_id=101, message_id=9601, direction="in",
                sender_name="fan", body="hey", media_count=0, price_cents=0,
                is_tip=False, is_paid=False, created_at=t0 + timedelta(minutes=1),
                raw_json='{"id":9601}',
            ).on_conflict_do_nothing(index_elements=["account_id", "fan_id", "message_id"]))
            await s.execute(sqlite_insert(Message).values(
                account_id=AID_A, fan_id=101, message_id=9602, direction="out",
                sender_name="", body="reply", media_count=0, price_cents=0,
                is_tip=False, is_paid=None, sent_by_employee_id=emp_id,
                mass_run_id=None, automation_kind=None, created_at=t0 + timedelta(minutes=2),
            ).on_conflict_do_nothing(index_elements=["account_id", "fan_id", "message_id"]))
            await s.execute(
                update(Message)
                .where(Message.account_id == AID_A, Message.fan_id == 101, Message.message_id == 9601)
                .values(raw_json='{"id":9601,"ok":true}')
            )
            await s.commit()

    asyncio.run(_inbound_dm_and_chatter_send())
    r1, s1 = _capture(lambda: OWNER_A.get(url))
    assert r1.status_code == 200 and r1.json() == r0.json()
    assert not _selects(s1, "vault_sends"), f"non-mass messages busted vault_media_stats: {s1}"

    async def _write_mass():
        async with get_session() as s:
            s.add(MassRun(id=8801, account_id=AID_A, status="ok", started_at=t0))
            await s.flush()
            s.add(Message(
                account_id=AID_A, fan_id=101, message_id=9501, direction="out",
                body="blast", created_at=t0, mass_run_id=8801,
            ))
            await s.commit()

    asyncio.run(_write_mass())
    r2, s2 = _capture(lambda: OWNER_A.get(url))
    assert r2.status_code == 200 and "501" not in r2.json()["by_media"], r2.json()
    assert _selects(s2, "vault_sends"), "mass message insert must invalidate vault_media_stats"

    async def _delete_mass_run():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.mass_run_id == 8801).values(mass_run_id=None))
            await s.execute(delete(MassRun).where(MassRun.id == 8801))
            await s.commit()

    asyncio.run(_delete_mass_run())
    r3 = OWNER_A.get(url)
    assert "501" in r3.json()["by_media"]


def case_per_model_ignores_inbound_dm_and_fan_notes_but_invalidates_on_chatter_and_sub():
    read_cache.invalidate_all()
    t0 = datetime(2026, 12, 11, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            emp = Employee(display_name="PerModelEmp", color="#654321", is_active=True, user_id=OWNER_A_ID)
            s.add(emp)
            await s.flush()
            s.add_all([
                Fan(
                    account_id=AID_A, fan_id=201, of_username="f201", of_display_name="Fan 201",
                    subscribed_at=t0 - timedelta(days=5), subscription_expires_at=t0 + timedelta(days=20),
                ),
                Transaction(
                    account_id=AID_A, fan_id=201, kind="tip", status="cleared",
                    amount_cents=1500, net_cents=1200, occurred_at=t0, currency="USD", source="ledger",
                ),
                Message(
                    account_id=AID_A, fan_id=201, message_id=9701, direction="out",
                    body="hello", price_cents=0, created_at=t0, sent_by_employee_id=emp.id,
                ),
            ])
            await s.commit()
            return emp.id

    emp_id = asyncio.run(_seed())
    win = "/admin/stats/per-model?from=2026-12-09&to=2026-12-13"
    win_eng = f"{win}&engagement=true"

    assert OWNER_A.patch(f"/admin/fans/{AID_A}/201", json={"notes": "initial"}).status_code == 200

    r0 = OWNER_A.get(win)
    assert r0.status_code == 200
    before_sent = r0.json()["per_model"][0]["messages_sent"]
    re0 = OWNER_A.get(win_eng)
    assert re0.status_code == 200

    tx_st = read_cache.stamp(("transactions",))
    read_cache.store(("transactions",), ("tx_probe",), "alive", tx_st)

    async def _inbound_dm_and_fan_notes():
        async with get_session() as s:
            await s.execute(sqlite_insert(Message).values(
                account_id=AID_A, fan_id=201, message_id=9702, direction="in",
                sender_name="f201", body="yo", media_count=0, price_cents=0,
                is_tip=False, is_paid=False, created_at=t0 + timedelta(minutes=1),
                raw_json='{"id":9702}',
            ).on_conflict_do_nothing(index_elements=["account_id", "fan_id", "message_id"]))
            await s.execute(sqlite_insert(Fan).values(
                account_id=AID_A, fan_id=201, of_username="f201", of_display_name="Fan 201",
                avatar_url=None, last_message_received_at=t0 + timedelta(minutes=1), source="fan",
            ).on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"last_message_received_at": t0 + timedelta(minutes=1), "updated_at": t0 + timedelta(minutes=1)},
            ))
            await s.commit()

    asyncio.run(_inbound_dm_and_fan_notes())
    r_patch = OWNER_A.patch(f"/admin/fans/{AID_A}/201", json={"notes": "likes dogs"})
    assert r_patch.status_code == 200

    assert read_cache.get(("transactions",), ("tx_probe",)) == (True, "alive"), (
        "inbound DM without sent_by_employee_id/automation_kind falsely busted transactions"
    )
    r1, s1 = _capture(lambda: OWNER_A.get(win))
    assert r1.status_code == 200 and r1.json() == r0.json()
    assert not _selects(s1, "transactions") and not _selects(s1, "messages"), (
        f"inbound DM + fan note edit busted per-model (engagement=false): {s1}"
    )

    re1, se1 = _capture(lambda: OWNER_A.get(win_eng))
    assert re1.status_code == 200
    assert _selects(se1, "messages"), "engagement=true per-model must still invalidate on inbound DM"

    async def _chatter_send():
        async with get_session() as s:
            await s.execute(sqlite_insert(Message).values(
                account_id=AID_A, fan_id=201, message_id=9703, direction="out",
                sender_name="", body="ans", media_count=0, price_cents=0,
                is_tip=False, is_paid=None, sent_by_employee_id=emp_id,
                mass_run_id=None, automation_kind=None, created_at=t0 + timedelta(minutes=2),
            ).on_conflict_do_nothing(index_elements=["account_id", "fan_id", "message_id"]))
            await s.commit()

    asyncio.run(_chatter_send())
    assert read_cache.get(("transactions",), ("tx_probe",))[0] is False, (
        "chatter send with sent_by_employee_id must invalidate transactions trigger dep"
    )
    r2 = OWNER_A.get(win)
    assert r2.json()["per_model"][0]["messages_sent"] == before_sent + 1

    async def _expire_sub():
        async with get_session() as s:
            await s.execute(
                update(Fan).where(Fan.account_id == AID_A, Fan.fan_id == 201)
                .values(subscription_expires_at=t0 - timedelta(days=10))
            )
            await s.commit()

    asyncio.run(_expire_sub())
    r3 = OWNER_A.get(win)
    assert r3.json()["per_model"][0]["active_subs_count"] is None


def case_fan_identities_and_thread_heads_per_fan_caching():
    read_cache.invalidate_all()
    t0 = datetime(2026, 12, 12, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            s.add_all([
                Fan(account_id=AID_A, fan_id=301, of_username="u301", of_display_name="Name 301"),
                Fan(account_id=AID_A, fan_id=302, of_username="u302", of_display_name="Name 302"),
                Message(account_id=AID_A, fan_id=301, message_id=9801, direction="in", body="m301", created_at=t0),
                Message(account_id=AID_A, fan_id=302, message_id=9802, direction="in", body="m302", created_at=t0),
                Message(account_id=AID_B, fan_id=303, message_id=9803, direction="in", body="m303", created_at=t0),
            ])
            await s.commit()

    asyncio.run(_seed())

    ident0 = asyncio.run(fans.load_fan_identities(AID_A, {301, 302}))
    assert ident0[301]["name"] == "Name 301" and ident0[302]["name"] == "Name 302"

    assert OWNER_A.patch(f"/admin/fans/{AID_A}/301", json={"notes": "note only"}).status_code == 200
    ident_after_note, s_note = _capture(lambda: asyncio.run(fans.load_fan_identities(AID_A, {301, 302})))
    assert ident_after_note == ident0
    assert not _selects(s_note, "fans"), f"note edit busted fan identities: {s_note}"

    async def _rename_301_via_upsert():
        async with get_session() as s:
            await s.execute(sqlite_insert(Fan).values(
                account_id=AID_A, fan_id=301, of_username="u301", of_display_name="Name 301 New",
                last_message_received_at=t0 + timedelta(minutes=1), source="fan",
            ).on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"of_display_name": "Name 301 New", "last_message_received_at": t0 + timedelta(minutes=1)},
            ))
            await s.commit()

    asyncio.run(_rename_301_via_upsert())
    ident_302, s_302 = _capture(lambda: asyncio.run(fans.load_fan_identities(AID_A, {302})))
    assert ident_302[302]["name"] == "Name 302"
    assert not _selects(s_302, "fans"), f"fan 301 upsert busted untouched fan 302: {s_302}"

    ident_both, s_both = _capture(lambda: asyncio.run(fans.load_fan_identities(AID_A, {301, 302})))
    assert ident_both[301]["name"] == "Name 301 New" and ident_both[302]["name"] == "Name 302"
    fan_q = _selects(s_both, "fans")
    assert len(fan_q) == 1 and "IN (?)" in fan_q[0], f"expected 1-fan fetch, got {fan_q}"

    pairs = [(AID_A, 301), (AID_A, 302), (AID_B, 303)]
    h0 = asyncio.run(thread_heads.load(pairs))
    assert set(h0) == set(pairs)

    async def _new_msg_301():
        async with get_session() as s:
            await s.execute(sqlite_insert(Message).values(
                account_id=AID_A, fan_id=301, message_id=9811, direction="in",
                sender_name="u301", body="m301-2", media_count=0, price_cents=0,
                is_tip=False, is_paid=False, created_at=t0 + timedelta(minutes=2),
            ).on_conflict_do_nothing(index_elements=["account_id", "fan_id", "message_id"]))
            await s.commit()

    asyncio.run(_new_msg_301())
    h_other, s_other = _capture(lambda: asyncio.run(thread_heads.load([(AID_A, 302), (AID_B, 303)])))
    assert set(h_other) == {(AID_A, 302), (AID_B, 303)}
    assert not _selects(s_other, "messages"), f"msg for fan 301 busted other thread_heads: {s_other}"

    h1, s_h1 = _capture(lambda: asyncio.run(thread_heads.load(pairs)))
    assert h1[(AID_A, 301)][0]["message_id"] == 9811
    msg_q = _selects(s_h1, "messages")
    assert len(msg_q) == 1 and "UNION ALL" not in msg_q[0], f"expected single-pair head fetch, got {msg_q}"


def case_conservative_fallbacks_still_invalidate():
    read_cache.invalidate_all()
    tags = ("messages.mass", "messages.chatter_send", "transactions")
    for label, sql in (
        ("with_delete", "WITH d AS (SELECT -1 AS id) DELETE FROM messages WHERE message_id IN (SELECT id FROM d)"),
        ("tuple_update", "UPDATE messages SET (body, mass_run_id) = ('x', NULL) WHERE message_id = -1"),
    ):
        st = read_cache.stamp(tags)
        read_cache.store(tags, (label,), "ok", st)

        async def _run(q=sql):
            async with get_session() as s:
                await s.execute(text(q))
                await s.commit()

        asyncio.run(_run())
        assert read_cache.get(tags, (label,))[0] is False, f"{label} failed to invalidate conservatively"


def case_one_fan_updates_leave_other_fans_cached():
    pairs = [(AID_A, 401), (AID_A, 402), (AID_B, 401)]
    tables = ("messages", "fans", "vault_sends")
    raw = "UPDATE messages SET raw_json=? WHERE account_id=? AND fan_id=? AND message_id=? AND raw_json IS NULL"

    def _bumped(run):
        before = {p: read_cache.stamp(tables, account_id=p[0], fan_id=p[1]) for p in pairs}

        async def _go():
            async with get_session() as s:
                await run(s)
                await s.commit()

        asyncio.run(_go())
        return {p for p in pairs if read_cache.stamp(tables, account_id=p[0], fan_id=p[1]) != before[p]}

    def _orm(stmt, *args):
        return lambda s: s.execute(stmt, *args)

    def _raw(sql, params):
        async def _go(s):
            await (await s.connection()).exec_driver_sql(sql, params)
        return _go

    msg = update(Message).values(raw_json="{}")
    one = {pairs[0]}
    everyone = set(pairs)
    cols = (("messages", "raw_json"), ("fans", "custom_fields"), ("vault_sends", "price_cents"))
    for label, run, want in (
        ("orm", _orm(msg.where(Message.account_id == AID_A, Message.fan_id == 401, Message.raw_json.is_(None))), one),
        ("orm and_", _orm(msg.where((Message.account_id == AID_A) & (Message.fan_id == 401))), one),
        ("orm fans", _orm(update(Fan).values(custom_fields="{}").where(Fan.account_id == AID_A, Fan.fan_id == 401)), one),
        ("raw", _raw(raw, ("{}", AID_A, 401, 1)), one),
        ("raw many", _raw(raw, [("{}", AID_A, 401, 1), ("{}", AID_A, 402, 1)]), {pairs[0], pairs[1]}),
        ("orm account only", _orm(msg.where(Message.account_id == AID_A)), everyone),
        ("orm or", _orm(msg.where((Message.account_id == AID_A) | (Message.fan_id == 401))), everyone),
        ("orm nested or", _orm(msg.where(
            Message.account_id == AID_A, (Message.fan_id == 401) | (Message.fan_id == 402))), everyone),
        ("orm not", _orm(msg.where(Message.account_id == AID_A, Message.fan_id != 401)), everyone),
        ("raw or", _raw("UPDATE messages SET raw_json=? WHERE account_id=? AND fan_id=? OR message_id=?",
                        ("{}", AID_A, 401, 1)), everyone),
        ("raw not", _raw("UPDATE messages SET raw_json=? WHERE NOT (message_id=? AND account_id=? AND fan_id=?)",
                         ("{}", 1, AID_A, 401)), everyone),
        ("raw moves the row", _raw("UPDATE messages SET fan_id=? WHERE account_id=? AND fan_id=? AND message_id=?",
                                   (402, AID_A, 401, 1)), everyone),
        ("raw in list", _raw("UPDATE messages SET raw_json=? WHERE message_id IN (?, ?) AND account_id=? AND fan_id=?",
                             ("{}", 1, 2, AID_A, 401)), one),
        ("raw vault_sends", _raw("UPDATE vault_sends SET price_cents=? WHERE account_id=? AND fan_id=?",
                                 (1, AID_A, 401)), one),
        *((f"orm vault_sends {i}", _orm(update(VaultSend).values(was_purchased=True).where(
            VaultSend.account_id == AID_A, VaultSend.fan_id == 401, *more)), one)
          for i, more in enumerate(((VaultSend.message_id == 1, VaultSend.was_purchased.is_not(True)),
                                    (VaultSend.media_id.in_([1, 2]),)))),
        ("orm vault_sends account only", _orm(
            update(VaultSend).values(was_purchased=True).where(VaultSend.account_id == AID_A)), everyone),
        *((f"{table}: {where}", _raw(f"UPDATE {table} SET {col}=? WHERE {where}", (0, AID_A, 401)), everyone)
          for table, col in cols
          for where in ("(account_id=?) IS NOT 1 AND (fan_id=?) IS 1",
                        "(account_id=?) = 0 AND fan_id=?",
                        "(account_id = ?) < 1 AND (fan_id = ?)",
                        "(account_id = ?) IS NULL AND fan_id = ?",
                        "account_id=? RETURNING account_id=1 AND fan_id=?")),
        *((f"{table}: {sql}", _raw(f"UPDATE {table} SET {sql.replace('COL', col)}", params), everyone)
          for table, col in cols
          for sql, params in (("COL=?3 WHERE account_id=?1 AND fan_id=?2", (AID_A, 401, 0)),
                              ("COL=?3 WHERE fan_id=?2 AND account_id=?1", (AID_A, 401, 0)))),
    ):
        got = _bumped(run)
        assert got == want, f"{label}: invalidated {sorted(got)}, want {sorted(want)}"


def case_only_known_update_shapes_narrow():
    params = (0, AID_A, 401)
    for table in ("messages", "fans", "vault_sends"):
        for where, want in (
            ("account_id = ? AND fan_id = ?", (1, 2, 3)),
            (f"{table}.account_id = ? AND {table}.fan_id = ?", (1, 2, 3)),
            ("account_id=? AND message_id=? AND fan_id=?", (1, 3, 4)),
            ("message_id IN (?, ?) AND account_id=? AND fan_id=?", (3, 4, 5)),
            ("account_id = ? AND fan_id = ? AND direction = ? AND price_cents > ?", (1, 2, 5)),
            ("account_id = ? AND fan_id = ? AND raw_json IS NULL", (1, 2, 3)),
            ("account_id = ? AND fan_id = ? AND of_username IS NOT ?", (1, 2, 4)),
            ("account_id = ? AND fan_id = ? AND was_purchased IS NOT 1", (1, 2, 3)),
            ("account_id = ? AND fan_id = ? AND message_id = ? RETURNING created_at", (1, 2, 4)),
            ("account_id=? RETURNING id AND fan_id=?", None),
            ("account_id=? RETURNING id, account_id=? AND fan_id=?", None),
            ("account_id=? ORDER BY id AND fan_id=?", None),
            ("account_id=? ORDER BY id=1 AND fan_id=? LIMIT 5", None),
            ("account_id=? LIMIT 1 AND fan_id=?", None),
            ("account_id=? AND fan_id=? LIMIT 1", None),
            ("account_id=?2 AND fan_id=?3", None),
            ("account_id=? AND fan_id=?3", None),
            ("account_id=:a AND fan_id=:f", None),
            ("account_id=@a AND fan_id=@f", None),
            ("account_id=$a AND fan_id=$f", None),
            ("message_id=:m AND account_id=? AND fan_id=?", None),
            ("account_id=? AND fan_id=? COLLATE NOCASE", None),
            ("account_id=? AND fan_id=? + 1", None),
            ("account_id=? AND fan_id=? = 0", None),
            ("account_id=? AND fan_id=? AND fan_id=?", None),
            ("account_id=? AND fan_id=? /* x */", None),
            ("account_id=? AND other.fan_id=?", None),
            ("account_id=? AND fan_id IN (?)", None),
            ("account_id=? AND fan_id>?", None),
        ):
            sql = f"UPDATE {table} SET price_cents=? WHERE {where}"
            assert read_cache._update_pair_plan(sql, table) == want, sql
        for sets in ("price_cents=?3", "price_cents=:p", "price_cents=@p", "price_cents=$p", "price_cents=?, body='?'"):
            sql = f"UPDATE {table} SET {sets} WHERE account_id=? AND fan_id=?"
            assert read_cache._scopes_from_update_sql(sql, table, params, False) is None, sql


_harness.run(
    case_vault_media_stats_ignores_non_mass_messages_and_invalidates_on_mass,
    case_per_model_ignores_inbound_dm_and_fan_notes_but_invalidates_on_chatter_and_sub,
    case_fan_identities_and_thread_heads_per_fan_caching,
    case_conservative_fallbacks_still_invalidate,
    case_one_fan_updates_leave_other_fans_cached,
    case_only_known_update_shapes_narrow,
)
