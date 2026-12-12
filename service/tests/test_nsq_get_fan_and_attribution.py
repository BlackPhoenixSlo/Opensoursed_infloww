#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, update  # noqa: E402
from sqlalchemy.dialects.sqlite import insert as sqlite_insert  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import relay_hooks  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Fan, Message, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()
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


def case_get_fan_pair_cached_survives_other_fan_inserts_and_invalidates_on_edits():
    fan_a, fan_b = 86001, 86002
    now = datetime.utcnow().replace(microsecond=0)

    async def _seed():
        async with get_session() as s:
            s.add(Fan(account_id=AID, fan_id=fan_a, of_username="fa", of_display_name="Fan A"))

    asyncio.run(_seed())

    r1 = OWNER_A.get(f"/admin/fans/{AID}/{fan_a}")
    assert r1.status_code == 200 and r1.json()["of_display_name"] == "Fan A"

    async def _insert_other_fan_and_msg():
        async with get_session() as s:
            await s.execute(
                sqlite_insert(Fan).values(
                    account_id=AID, fan_id=fan_b, of_username="fb", of_display_name="Fan B",
                ).on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
            )
            s.add(Message(
                account_id=AID, fan_id=fan_a, message_id=861001, direction="out", body="hello",
                media_ids="[]", media_count=0, price_cents=0, is_paid=False, is_tip=False,
                is_unsent=False, is_promise=False, created_at=now, ingested_at=now,
            ))

    asyncio.run(_insert_other_fan_and_msg())

    _sql.clear()
    r2 = OWNER_A.get(f"/admin/fans/{AID}/{fan_a}")
    fan_selects = _selects(_sql, "fans")
    assert r2.status_code == 200 and r2.json()["of_display_name"] == "Fan A"
    assert len(fan_selects) == 0, f"expected 0 fans SELECT on pair-cached get_fan, got {len(fan_selects)}: {fan_selects}"

    async def _rename_fan_a():
        async with get_session() as s:
            await s.execute(
                update(Fan).where(Fan.account_id == AID, Fan.fan_id == fan_a)
                .values(of_display_name="Fan A Updated")
            )

    asyncio.run(_rename_fan_a())
    r3 = OWNER_A.get(f"/admin/fans/{AID}/{fan_a}")
    assert r3.status_code == 200 and r3.json()["of_display_name"] == "Fan A Updated"

    async def _add_tx():
        async with get_session() as s:
            s.add(Transaction(
                account_id=AID, fan_id=fan_a, kind="tip", amount_cents=2500, net_cents=2000,
                currency="USD", occurred_at=now, status="cleared", source="ledger",
            ))

    asyncio.run(_add_tx())
    r4 = OWNER_A.get(f"/admin/fans/{AID}/{fan_a}")
    assert r4.status_code == 200 and r4.json()["lifetime_net_cents"] == 2000, r4.json()


def case_write_outbound_attribution_echo_race_uses_returning_without_extra_select():
    from types import SimpleNamespace
    import employees

    fan_id, msg_id = 86003, 862001
    echo_at = datetime.utcnow().replace(microsecond=0) - timedelta(seconds=15)
    send_at = echo_at + timedelta(seconds=15)

    async def _seed_echo() -> int:
        emp_id = await employees.get_owner_employee_id(SimpleNamespace(id=IDS["agency_a_owner"], username="agency_a_owner"))
        async with get_session() as s:
            s.add(Message(
                account_id=AID, fan_id=fan_id, message_id=msg_id, direction="out", body="hi",
                media_ids="[]", media_count=0, price_cents=0, is_paid=False, is_tip=False,
                is_unsent=False, is_promise=False, sent_by_employee_id=None,
                created_at=echo_at, ingested_at=echo_at,
            ))
        return emp_id

    emp_id = asyncio.run(_seed_echo())

    seen_hook_at: list[datetime] = []
    orig_fire = relay_hooks.fire_outbound_sent
    relay_hooks.fire_outbound_sent = lambda aid, fid, mid, at: seen_hook_at.append(at)
    try:
        _sql.clear()
        asyncio.run(attribution.write_outbound_attribution(
            account_id=AID, fan_id=fan_id, message_id=msg_id,
            sent_by_employee_id=emp_id, body="hi", price_cents=0, created_at=send_at,
        ))
    finally:
        relay_hooks.fire_outbound_sent = orig_fire

    created_selects = [q for q in _selects(_sql, "messages") if "created_at" in q.lower()]
    assert len(created_selects) == 0, f"expected 0 SELECT messages.created_at on echo race, got {created_selects}"
    assert seen_hook_at == [echo_at], (seen_hook_at, echo_at)

    async def _check_emp():
        async with get_session() as s:
            m = await s.get(Message, (AID, fan_id, msg_id))
            assert m is not None and m.sent_by_employee_id == emp_id, m

    asyncio.run(_check_emp())


_harness.run()
