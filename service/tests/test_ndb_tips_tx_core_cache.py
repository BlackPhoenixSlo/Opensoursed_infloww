import _harness
_harness.bootstrap()

import asyncio
import os
import uuid
from datetime import datetime, timedelta

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.reports_see_db_accounts()

from sqlalchemy import event

import read_cache
from db.engine import engine, get_session
from db.models import Account, Fan, Message, Transaction

AID = "acct_ndb_tips_tx_core"


def _seed():
    now = datetime(2026, 12, 16, 12, 0, 0)

    async def _go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="Tips Core"))
            await s.flush()
            s.add(Fan(account_id=AID, fan_id=1, of_username="fan1", of_display_name="Fan One"))
            s.add(Message(
                account_id=AID, fan_id=1, message_id=500, direction="in",
                body="thanks!", created_at=now - timedelta(hours=1),
            ))
            s.add(Transaction(
                account_id=AID, fan_id=1, kind="tip", status="cleared",
                amount_cents=5000, net_cents=4000, occurred_at=now - timedelta(hours=1),
                message_id=500, currency="USD", source="ledger",
            ))
    asyncio.run(_go())


def _capture_tx(fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, *_a):
        sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = fn()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_tips_list_and_top_tippers_skip_transactions_scan_across_fan_and_msg_writes():
    read_cache.invalidate_all()
    client = _harness.make_client()

    u_tt = f"/admin/top-tippers?account_id={AID}&from=2026-12-01&to=2026-12-17&limit=50"
    u_tl = f"/admin/tips-list?account_id={AID}&from=2026-12-01&to=2026-12-17&limit=50"

    r_tt1, s_tt1 = _capture_tx(lambda: client.get(u_tt))
    r_tl1, s_tl1 = _capture_tx(lambda: client.get(u_tl))
    assert r_tt1.status_code == 200 and r_tt1.json()["rows"][0]["total_cents"] == 5000
    assert r_tl1.status_code == 200 and r_tl1.json()["rows"][0]["amount_cents"] == 5000
    assert any("FROM transactions" in q for q in s_tt1)
    assert any("FROM transactions" in q for q in s_tl1)

    r_tl2, s_tl2 = _capture_tx(lambda: client.get(u_tl))
    assert r_tl2.json() == r_tl1.json()
    assert not [q for q in s_tl2 if any(t in q for t in ("FROM transactions", "FROM messages", "FROM fans"))], s_tl2

    async def _fan_note_and_msg():
        async with get_session() as s:
            f = await s.get(Fan, (AID, 1))
            f.notes = "vip note"
            s.add(Message(
                account_id=AID, fan_id=1, message_id=501, direction="out",
                body="plain reply", created_at=datetime(2026, 12, 16, 13, 0, 0),
            ))

    asyncio.run(_fan_note_and_msg())

    r_tt3, s_tt3 = _capture_tx(lambda: client.get(u_tt))
    r_tl3, s_tl3 = _capture_tx(lambda: client.get(u_tl))
    assert r_tt3.json() == r_tt1.json()
    assert r_tl3.json() == r_tl1.json()
    assert not any("FROM transactions" in q for q in s_tt3), f"top-tippers re-scanned transactions: {s_tt3}"
    assert not any("FROM transactions" in q for q in s_tl3), f"tips-list re-scanned transactions: {s_tl3}"

    async def _new_tip():
        async with get_session() as s:
            s.add(Transaction(
                account_id=AID, fan_id=1, kind="tip", status="cleared",
                amount_cents=2500, net_cents=2000, occurred_at=datetime(2026, 12, 16, 14, 0, 0),
                currency="USD", source="ledger",
            ))

    asyncio.run(_new_tip())
    r_tt4 = client.get(u_tt)
    r_tl4 = client.get(u_tl)
    assert r_tt4.json()["rows"][0]["total_cents"] == 7500, r_tt4.json()
    assert len(r_tl4.json()["rows"]) == 2, r_tl4.json()


if __name__ == "__main__":
    _seed()
    _harness.run(case_tips_list_and_top_tippers_skip_transactions_scan_across_fan_and_msg_writes)
