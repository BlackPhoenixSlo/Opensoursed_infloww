#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import script_links  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Message, SavedReply, Transaction  # noqa: E402

AID = "ndb_script_stats"
T0 = datetime(2026, 11, 1, 12, 0, 0)


async def _seed() -> int:
    async with get_session() as s:
        s.add(Account(id=AID))
        reply = SavedReply(account_id=AID, title="t", text="b", sent_count=6)
        s.add(reply)
        await s.flush()
        rid = reply.id

        def msg(mid, *, linked=False, direction="out", price=1000, **kw):
            return Message(account_id=AID, fan_id=mid % 40 + 1, message_id=mid, direction=direction, body="hi",
                           price_cents=price, saved_reply_id=rid if linked else None,
                           created_at=T0 + timedelta(minutes=mid), **kw)

        s.add_all([msg(i, direction="out" if i % 2 else "in", price=None) for i in range(100, 1100)])
        s.add_all([msg(1, linked=True), msg(2, linked=True, is_paid=True, purchased_at=T0),
                   msg(3, linked=True), msg(4, linked=True, is_unsent=True), msg(5, linked=True, price=None),
                   msg(6, linked=True, direction="in")])
        s.add(Transaction(account_id=AID, fan_id=4, message_id=3, kind="ppv_message", status="pending",
                          amount_cents=1000, occurred_at=T0))
    return rid


async def case_script_stats_never_opens_a_message_row():
    rid = await _seed()
    seen: list[tuple] = []

    def before(_conn, _cursor, statement, params, *_):
        if "messages.saved_reply_id" in statement:
            seen.append((statement, params))

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        got = await script_links.script_stats(AID)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)
    assert got == [{"id": rid, "sends": 6, "paid_sends": 3, "buys": 2, "revenue_cents": 2000}], got
    assert len(seen) == 1, seen
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + seen[0][0], seen[0][1])]
    finally:
        con.close()
    assert "COVERING INDEX ix_messages_script_sales (account_id=? AND saved_reply_id>?)" in plan[0], plan
    assert "+messages.direction =" in seen[0][0], "sampled stats can pick ix_messages_dir_created_fan without the +"


if __name__ == "__main__":
    _harness.run()
