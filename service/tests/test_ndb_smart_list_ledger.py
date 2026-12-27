import _harness
_harness.bootstrap()

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import event

from db.engine import engine, get_session
from db.models import Account, Transaction
import smart_lists_api

AID = "ndb_ledger"
NOW = datetime(2026, 12, 1, 12)


def _seed():
    async def go():
        async with get_session() as s:
            s.add(Account(id=AID))
            for i in range(600):
                s.add(Transaction(account_id=AID, fan_id=1 + i % 40, amount_cents=100 + i,
                                  kind=("tip", "ppv", "subscription")[i % 3],
                                  occurred_at=NOW - timedelta(hours=i)))
            for cents in (700, 900, 800):
                s.add(Transaction(account_id=AID, fan_id=77, amount_cents=cents, kind="tip", occurred_at=NOW))
                await s.flush()
            s.add(Transaction(account_id=AID, fan_id=77, amount_cents=5, kind="tip", status="refunded",
                              occurred_at=NOW + timedelta(hours=1)))
    asyncio.run(go())


def _facts(*rules):
    ran = []

    def before(_conn, _cur, stmt, params, _ctx, _many):
        if "transactions" in stmt:
            ran.append((stmt, params))

    async def go():
        async with get_session() as s:
            out = await smart_lists_api._ledger_facts(s, AID, list(rules), NOW)
            seen = list(ran)
            plans = [" | ".join(r[-1] for r in (await (await s.connection()).exec_driver_sql(
                "EXPLAIN QUERY PLAN " + q, p)).all()) for q, p in seen]
            return out, [q for q, _ in seen], plans

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        return asyncio.run(go())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)


def case_every_ledger_rule_reads_only_an_index():
    rules = [{"field": f, "op": ">", "value": 1} for f in
             (*sorted(smart_lists_api._LEDGER_MONEY), *sorted(smart_lists_api._SCOPED_DATES), "idle_days")]
    for r in rules:
        _, sqls, plans = _facts(r)
        assert len(plans) == 1 and "COVERING INDEX" in plans[0], (r, plans, sqls)


def case_only_the_facts_the_rules_name_are_computed():
    facts, sqls, _ = _facts({"field": "tips_spend"}, {"field": "last_tip_at"})
    assert len(sqls) == 1 and sqls[0].count("max(") == 1 and sqls[0].count("sum(") == 1, sqls
    assert set(facts[1]) == {"tips_spend:creator:all", "last_tip_at:creator"}, facts[1]


def case_last_spend_amount_takes_the_newest_row_then_the_highest_id():
    facts, _, _ = _facts({"field": "last_spend_amount"})
    assert facts[77] == {"last_spend_amount:creator": 800}, facts[77]
    assert [facts[1 + i]["last_spend_amount:creator"] for i in range(40)] == [100 + i for i in range(40)], facts


if __name__ == "__main__":
    _seed()
    _harness.run(case_every_ledger_rule_reads_only_an_index, case_only_the_facts_the_rules_name_are_computed,
                 case_last_spend_amount_takes_the_newest_row_then_the_highest_id)
