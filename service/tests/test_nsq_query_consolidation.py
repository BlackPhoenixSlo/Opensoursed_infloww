#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
from automations import lifecycle_messages  # noqa: E402
import clock_api  # noqa: E402
import fans  # noqa: E402
import permission_cache  # noqa: E402
import script_links  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import ClockEvent, Employee, Fan, FanProfile, Message, SavedReply, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
OWNER_ID = IDS["agency_a_owner"]
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _track(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


def _sel(qs: list[str], table: str | None = None) -> list[str]:
    out = [q for q in qs if q.lstrip().upper().startswith("SELECT")]
    if table is None:
        return out
    low = table.lower()
    return [q for q in out if low in q.lower()]


def case_auto_clock_out_skips_actions_and_fresh_deactivate():
    import sqlite3

    permission_cache.invalidate()
    owner = fx.login_owner("agency_a_owner")
    assert owner.put("/admin/settings/time-tracking", json={
        "enabled": True, "clock_in_reminder": False, "auto_clock_out_minutes": 15, "role_ids": ["owner"],
    }).status_code == 200
    now = datetime.utcnow()

    async def _seed():
        async with get_session() as s:
            emp = Employee(display_name="ClockQ", is_active=True, user_id=OWNER_ID, chatter_id=IDS["chatter_a"])
            s.add(emp)
            await s.flush()
            ev = ClockEvent(agency_user_id=OWNER_ID, employee_id=emp.id, account_id=AID, in_utc=now)
            s.add(ev)
            await s.flush()
            return emp.id, ev.id
    emp_id, ev_id = asyncio.run(_seed())

    _, q1 = _track(lambda: asyncio.run(clock_api._auto_clock_out({OWNER_ID}, now + timedelta(minutes=1))))
    assert len(_sel(q1, "actions")) == 0, f"not-overdue sweep queried actions: {q1}"

    async def _age():
        async with get_session() as s:
            await s.execute(text("UPDATE clock_events SET in_utc = :t WHERE id = :id"),
                            {"t": now - timedelta(hours=2), "id": ev_id})
    asyncio.run(_age())
    asyncio.run(clock_api._auto_clock_out({OWNER_ID}, now))

    async def _check_closed():
        async with get_session() as s:
            ev = await s.get(ClockEvent, ev_id)
            assert ev is not None and ev.out_utc is not None and ev.close_reason == "auto", ev
    asyncio.run(_check_closed())

    from types import SimpleNamespace
    fake_chatter = SimpleNamespace(id=IDS["chatter_a"], owner_user_ids={OWNER_ID})

    async def _call_my():
        async with get_session() as s:
            return await clock_api._my_employees(s, None, fake_chatter)
    m1 = asyncio.run(_call_my())
    assert m1[OWNER_ID].id == emp_id and m1[OWNER_ID].is_active is True

    raw = sqlite3.connect(engine.url.database, timeout=5.0)
    try:
        raw.execute("UPDATE employees SET is_active = 0 WHERE id = ?", (emp_id,))
        raw.commit()
    finally:
        raw.close()
    m2 = asyncio.run(_call_my())
    assert m2[OWNER_ID].id == emp_id and m2[OWNER_ID].is_active is False, "cross-process employee deactivate must apply in 0 s"


def case_get_fan_single_query():
    owner = fx.login_owner("agency_a_owner")

    async def _seed():
        async with get_session() as s:
            s.add(Fan(account_id=AID, fan_id=55001, of_display_name="Bob", of_username="bob", lifetime_spend_cents=2500))
            s.add(FanProfile(account_id=AID, fan_id=55001, short_bio="VIP fan", bullet_points="[]"))
            s.add(Transaction(
                account_id=AID, fan_id=55001, kind="tip", amount_cents=2500, net_cents=2000,
                occurred_at=datetime.utcnow(), status="cleared",
            ))
    asyncio.run(_seed())

    r, qs = _track(lambda: owner.get(f"/admin/fans/{AID}/55001"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["lifetime_net_cents"] == 2000 and body["profile"]["short_bio"] == "VIP fan", body
    fan_qs = [q for q in _sel(qs) if any(t in q.lower() for t in ("fans", "fan_profiles", "transactions"))]
    assert len(fan_qs) == 1, f"expected 1 joined fan query, got {len(fan_qs)}: {fan_qs}"


def case_fan_sent_single_merged_query_without_snapshot_overhead():
    async def _seed():
        async with get_session() as s:
            sr = SavedReply(
                account_id=AID, title="Opener", text="Hello there, ready for something fun?",
                price_cents=0, script_id="seq1", script_step=1,
            )
            s.add(sr)
            await s.flush()
            s.add(Message(
                account_id=AID, fan_id=55002, message_id=550002, direction="out",
                body="Hello there, ready for something fun?", saved_reply_id=sr.id,
                created_at=datetime.utcnow(),
            ))
            return sr.id
    rid = asyncio.run(_seed())

    res, qs = _track(lambda: asyncio.run(script_links.fan_sent(AID, 55002)))
    assert len(res) == 1 and res[0]["id"] == rid, res
    begins = [q for q in qs if q.lstrip().upper().startswith(("BEGIN", "COMMIT"))]
    assert len(begins) == 0, f"unexpected snapshot BEGIN/COMMIT: {begins}"
    assert len(_sel(qs)) == 1, f"expected 1 merged SELECT in fan_sent, got {len(_sel(qs))}: {qs}"


def case_last_crawl_single_query():
    res, qs = _track(lambda: asyncio.run(lifecycle_messages._last_crawl(AID)))
    assert res is None
    assert len(_sel(qs)) == 1, f"expected 1 coalesced _last_crawl query, got {len(_sel(qs))}: {qs}"


def case_chatter_me_consolidated():
    chatter = fx.login_chatter("chatter_a")
    r0 = chatter.get("/chatter/me")
    assert r0.status_code == 200, r0.text
    r, qs = _track(lambda: chatter.get("/chatter/me"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created_at"] is not None and len(body["owners"]) >= 1, body
    sels = _sel(qs)
    assert len(sels) <= 2, f"expected <=2 SELECTs on /chatter/me, got {len(sels)}: {sels}"


def case_vault_sends_backfill_batched_insert():
    owner = fx.login_owner("agency_a_owner")
    payload = {
        "account_id": AID,
        "fan_id": 55003,
        "items": [
            {"message_id": 55100 + i, "media_ids": [55900 + i], "price_cents": 500, "was_purchased": False}
            for i in range(5)
        ],
    }
    r, qs = _track(lambda: owner.post("/admin/vault/sends/backfill", json=payload))
    assert r.status_code == 200 and r.json()["inserted"] == 5, r.text
    ins = [q for q in qs if q.lstrip().upper().startswith("INSERT INTO VAULT_SENDS")]
    assert len(ins) == 1, f"expected 1 batched INSERT INTO vault_sends, got {len(ins)}"


_harness.run()
