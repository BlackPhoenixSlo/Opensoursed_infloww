#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from sqlalchemy import event as sa_event  # noqa: E402
import server  # noqa: E402, F401
import auth  # noqa: E402
import fan_insights_api  # noqa: E402
import fans  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Fan, Message, Transaction  # noqa: E402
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


def _tx(aid: str, fid: int | None, cents: int, day: int, status: str = "cleared", kind: str = "tip", **kw) -> Transaction:
    return Transaction(account_id=aid, fan_id=fid, kind=kind, amount_cents=cents, status=status, currency="USD",
                       occurred_at=datetime(2026, 11, day, 5, 6, 7), **kw)


def _plan(q: tuple[str, tuple]) -> list[str]:
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        return [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q[0], q[1])]


def _as_owner_of(accs: set[str], call):
    tok = auth._request_user.set(auth.AuthedUser("u-side", "side", frozenset(accs)))
    try:
        return _tracked(call())
    finally:
        auth._request_user.reset(tok)


def case_ppv_history_summary_is_one_statement_with_the_same_numbers():
    aid = "nsq2_side_ppv"
    _add(Account(id=aid, nickname=aid), Fan(account_id=aid, fan_id=1),
         _tx(aid, 1, 900, 3, kind="ppv_message"), _tx(aid, 1, 500, 8, kind="ppv_message"), _tx(aid, 1, 900, 5, kind="tip"),
         _tx(aid, 1, 100, 9, kind="tip_post"), _tx(aid, 1, 300, 9, kind="ppv_post"), _tx(aid, 1, 250, 2, kind="sub"),
         _tx(aid, 1, 5000, 10, status="refunded", kind="tip"), _tx(aid, 2, 7000, 11))
    call = lambda fan: _as_owner_of({aid}, lambda: fans.fan_ppv_history(aid, fan, limit=12))  # noqa: E731
    out, seen = call(1)
    assert out["summary"] == {
        "count": 2, "max_cents": 900, "avg_cents": 700, "tips_cents": 1000, "tips_count": 2, "messages_cents": 1400,
        "posts_cents": 300, "total_cents": 2950,
        "last": {"kind": "ppv_post", "cents": 300, "at": "2026-11-09T05:06:07"},
        "highest": {"kind": "tip", "cents": 900, "at": "2026-11-05T05:06:07"},
    }, out["summary"]
    assert [i["price_cents"] for i in out["items"]] == [900, 500], out["items"]
    none = call(3)[0]
    assert none["items"] == [] and none["summary"]["last"] is None and none["summary"]["highest"] is None, none
    own = [q for q in seen if "transactions.fan_id = ?" in q[0]]
    assert len(own) == 2, own
    assert not [p for p in _plan(own[1]) if p.startswith("SCAN transactions")], _plan(own[1])


def case_insights_reads_the_fans_money_once_and_his_ppvs_once():
    aid, now = "nsq2_side_ins", datetime.utcnow().replace(microsecond=0)

    def tx(fan: int, cents: int, days: int, **kw) -> Transaction:
        return Transaction(**{"account_id": aid, "fan_id": fan, "kind": "tip", "amount_cents": cents, "currency": "USD",
                              "status": "cleared", "occurred_at": now - timedelta(days=days), **kw})

    def ppv(mid: int, cents: int, paid: bool, mins: int) -> Message:
        return Message(account_id=aid, fan_id=1, message_id=mid, direction="out", body="p", price_cents=cents,
                       is_paid=paid, created_at=now - timedelta(minutes=mins))
    _add(Account(id=aid, nickname=aid),
         tx(1, 400, 1), tx(1, 600, 60), tx(1, 200, 2, status="refund_pending"), tx(1, 300, 3, status="chargedback"),
         tx(1, 999, 1, status="failed"), tx(1, 50, 1, currency="EUR"), tx(2, 80, 60), tx(3, 70, 1, status="refunded"),
         ppv(1, 1000, False, 50), ppv(2, 3000, True, 40), ppv(3, 500, False, 40), ppv(4, 700, False, 10))
    call = lambda fan: _as_owner_of({aid}, lambda: fan_insights_api.fan_insights(aid, fan))  # noqa: E731
    call(9)
    out, seen = call(1)
    assert out["spending_power"] == {"label": "Insufficient Data", "spend_30d_cents": 600, "population": 1}, out
    assert out["chargeback_risk"] == {"label": "Medium", "pct": 33.3, "currency": "USD", "paid_cents": 1500,
                                      "reversed_cents": 500}, out
    assert out["ppv_recent"] == {"count": 4, "bought": 1, "unbought_streak": 2, "buy_rate_pct": 25,
                                 "highest_cents": 3000, "lowest_cents": 500, "currency": "USD"}, out
    assert call(2)[0]["spending_power"]["label"] == "Insufficient Data"
    refunded_only = call(3)[0]
    assert refunded_only["spending_power"]["label"] == "No Spending History", refunded_only
    assert (refunded_only["chargeback_risk"]["paid_cents"], refunded_only["chargeback_risk"]["reversed_cents"]) == (70, 70)
    money = [q for q in seen if "transactions.fan_id = ?" in q[0]]
    ppvs = [q for q in seen if "price_cents" in q[0]]
    assert (len(money), len(ppvs)) == (1, 1), (money, ppvs)
    assert not [p for p in _plan(money[0]) if p.startswith("SCAN transactions")], _plan(money[0])
    assert any("messages" in p and "account_id=? AND fan_id=?" in p for p in _plan(ppvs[0])), _plan(ppvs[0])


_harness.run()
