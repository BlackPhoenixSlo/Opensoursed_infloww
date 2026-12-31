#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime  # noqa: E402
from sqlalchemy import event as sa_event  # noqa: E402
import server  # noqa: E402, F401
import fans  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Fan, Transaction  # noqa: E402
_sql: list[tuple[str, tuple]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _tracked(coro):
    _sql.clear()
    out = asyncio.run(coro)
    return out, list(_sql)


def _add(*rows):
    async def go():
        async with get_session() as s:
            for row in rows:
                s.add(row)
                await s.flush()
    asyncio.run(go())


def _entry(**over) -> dict:
    return {"spend_cents": 0, "last_purchase_at": None, "subscription_status": None, "expired_at": None,
            "ppv_sent": 0, "ppv_bought": 0, "ppv_highest_cents": None, "ppv_lowest_cents": None, **over}


def _tx(aid: str, fid: int | None, cents: int, day: int, status: str = "cleared", kind: str = "tip", **kw) -> Transaction:
    return Transaction(account_id=aid, fan_id=fid, kind=kind, amount_cents=cents, status=status, currency="USD",
                       occurred_at=datetime(2026, 11, day, 5, 6, 7), **kw)


def case_spend_batch_is_one_statement_with_the_same_bytes():
    aid = "nsq2_side_spend"
    _add(Account(id=aid, nickname=aid), Account(id=f"{aid}_b", nickname="b"),
         Fan(account_id=aid, fan_id=3, lifetime_spend_cents=700, subscription_status="active",
             subscription_expires_at=datetime(2027, 1, 2, 3, 4, 5, 678900)),
         Fan(account_id=aid, fan_id=1),
         Fan(account_id=f"{aid}_b", fan_id=2, lifetime_spend_cents=5),
         _tx(aid, 3, 100, 1), _tx(aid, 3, 200, 9), _tx(aid, 3, 400, 20, status="refunded"), _tx(aid, 2, 50, 4))
    real = fans.assert_account_owned
    fans.assert_account_owned = lambda _a: None
    try:
        out, seen = _tracked(fans.fans_spend_batch(aid, ids="4,3,2,1,99"))
    finally:
        fans.assert_account_owned = real
    want = {"spend": {
        "1": _entry(),
        "3": _entry(spend_cents=700, last_purchase_at="2026-11-09T05:06:07", subscription_status="active",
                    expired_at="2027-01-02T03:04:05.678900"),
        "2": _entry(last_purchase_at="2026-11-04T05:06:07"),
    }, "currency": "USD"}
    out["spend"] = {fid: {k: e[k] for k in _entry()} for fid, e in out["spend"].items()}
    assert json.dumps(out) == json.dumps(want), json.dumps(out)
    own = [q for q in seen if "FROM transactions" in q[0] or "FROM fans" in q[0]]
    assert len(own) == 1, own
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + own[0][0], own[0][1])]
    assert len([p for p in plan if p.startswith("SEARCH")]) == 2 and not [p for p in plan if p.startswith("SCAN")], plan


_harness.run()
