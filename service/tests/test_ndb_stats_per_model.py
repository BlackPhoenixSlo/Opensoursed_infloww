import asyncio
import os
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import event, update

_tmp = tempfile.mkdtemp(prefix="ndb_stats_pm_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import stats_per_model as spm  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Fan, ModelCardSnapshot, SubscriberSnapshot, Transaction  # noqa: E402


@contextmanager
def _capture_sql():
    stmts: list[str] = []

    def _before(_conn, _cursor, statement, _params, _ctx, _many):
        stmts.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        yield stmts
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def _seed():
    await init_db()
    now = datetime(2026, 12, 13, 12, 0, 0)
    accts = [f"pm_acct_{i}" for i in range(6)]
    async with get_session() as s:
        for idx, aid in enumerate(accts):
            s.add(Account(id=aid, nickname=f"Model {idx}"))
            for f in range(30):
                fid = 50000 + idx * 100 + f
                exp = now + timedelta(days=10) if f < 20 else now - timedelta(days=5)
                s.add(Fan(
                    account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}",
                    subscribed_at=now - timedelta(days=20), subscription_expires_at=exp,
                ))
                if f < 5:
                    s.add(SubscriberSnapshot(
                        account_id=aid, fan_id=fid,
                        seen_at=now - timedelta(days=1),
                        subscribe_at=now - timedelta(days=3),
                    ))
            if idx < 5:
                for t in range(40):
                    fid = 50000 + idx * 100 + (t % 10)
                    s.add(Transaction(
                        account_id=aid, fan_id=fid,
                        kind="subscription" if t % 8 == 0 else "ppv",
                        status="cleared",
                        amount_cents=1000 + t * 50,
                        occurred_at=now - timedelta(days=t % 25, hours=1),
                    ))
    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()
    return accts, now


async def case_plans_and_lazy_fallback():
    accts, now = await _seed()
    start = now - timedelta(days=30)
    end = now
    ph = ",".join("?" * len(accts))

    p_act = _plan(
        f"SELECT account_id, count(*) FROM fans WHERE subscription_expires_at IS NOT NULL "
        f"AND subscription_expires_at > ? AND (subscribed_at IS NULL OR subscribed_at <= ?) "
        f"AND account_id IN ({ph}) GROUP BY account_id",
        (end.isoformat(sep=" "), end.isoformat(sep=" "), *accts),
    )
    assert any("COVERING INDEX ix_fans_sub_expires" in x for x in p_act), p_act

    sp_stmt = spm._build_spenders_q(accts, start, end)
    compiled = sp_stmt.compile(compile_kwargs={"literal_binds": True})
    p_spend = _plan(str(compiled))
    assert any("COVERING INDEX ix_tx_acct_occ_stats" in x for x in p_spend), p_spend
    assert not any("ix_tx_status_occurred" in x for x in p_spend), p_spend

    async def _fake_scope(_aid):
        return accts, None

    with patch.object(spm, "report_scope_ids", _fake_scope):
        with _capture_sql() as stmts:
            body = await spm.per_model(
                from_="2026-11-13", to="2026-12-13", account_id=None, engagement=False,
            )
    assert body["active_subs_source"] == "subscription_expires_at", body["active_subs_source"]
    by_id = {r["account_id"]: r for r in body["per_model"]}
    assert by_id[accts[0]]["active_subs_count"] == 20, by_id[accts[0]]
    assert by_id[accts[0]]["spenders_count"] == 10, by_id[accts[0]]
    assert by_id[accts[5]]["spenders_count"] == 0, by_id[accts[5]]
    assert by_id[accts[0]]["new_subs_count"] >= 5, by_id[accts[0]]
    tx_act_sqls = [
        q for q in stmts
        if "AS active_subs" in q and "FROM transactions" in q
    ]
    assert not tx_act_sqls, f"expected tx_active_subs_q skipped when fans.subscription_expires_at populated, got {len(tx_act_sqls)}"

    async with get_session() as s:
        await s.execute(update(Fan).values(subscription_expires_at=None))
        await s.commit()

    with patch.object(spm, "report_scope_ids", _fake_scope):
        body2 = await spm.per_model(
            from_="2026-11-13", to="2026-12-13", account_id=None, engagement=False,
        )
    assert body2["active_subs_source"] == "transactions_31d", body2["active_subs_source"]
    by_id2 = {r["account_id"]: r for r in body2["per_model"]}
    assert by_id2[accts[0]]["active_subs_count"] > 0, by_id2[accts[0]]


async def case_of_subscribers_ride_along_only_with_the_ae_flag():
    accts = [f"pm_acct_{i}" for i in range(3)]
    async with get_session() as s:
        s.add(ModelCardSnapshot(account_id=accts[0], active_fans=400, active_at=datetime.utcnow()))
        s.add(ModelCardSnapshot(account_id=accts[2], active_fans=900, active_at=datetime.utcnow() - timedelta(hours=25)))
        await s.commit()

    async def _fake_scope(_aid):
        return accts, None

    async def _rows():
        with patch.object(spm, "report_scope_ids", _fake_scope):
            body = await spm.per_model(from_="2026-11-13", to="2026-12-13", account_id=None, engagement=True)
        return {r["account_id"]: r for r in body["per_model"]}

    os.environ.pop("REPORTS_SPENDERS_PCT", None)
    assert "of_active_fans" not in (await _rows())[accts[0]]
    os.environ["REPORTS_SPENDERS_PCT"] = "1"
    try:
        rows = await _rows()
    finally:
        os.environ.pop("REPORTS_SPENDERS_PCT", None)
    assert rows[accts[0]]["of_active_fans"] == 400, rows[accts[0]]
    assert rows[accts[1]]["of_active_fans"] is None, rows[accts[1]]
    assert rows[accts[2]]["of_active_fans"] is None, "frozen >24h count must not feed Spenders %"


async def case_new_subs_counts_each_fan_once_without_a_big_union():
    start, end = datetime(2026, 6, 1), datetime(2026, 6, 30)
    before, inside, later = start - timedelta(days=9), start + timedelta(days=5), start + timedelta(days=8)

    def sub(aid, fan, at=inside, status="cleared", kind="subscription"):
        return Transaction(account_id=aid, fan_id=fan, kind=kind, status=status, amount_cents=0, occurred_at=at)

    def snap(aid, fan, at):
        return SubscriberSnapshot(account_id=aid, fan_id=fan, seen_at=end, subscribe_at=at)

    async with get_session() as s:
        s.add_all([Account(id=a) for a in ("ns_a", "ns_b", "ns_c")])
        s.add_all([
            snap("ns_a", 1, inside),
            sub("ns_a", 2), sub("ns_a", 2, later),
            snap("ns_a", 3, inside), sub("ns_a", 3),
            snap("ns_a", 4, before), sub("ns_a", 4),
            snap("ns_a", 5, None), sub("ns_a", 5, status="pending"),
            sub("ns_a", 6, status="refunded"), sub("ns_a", 7, before), sub("ns_a", 8, kind="tip"),
            snap("ns_a", 9, before),
            sub("ns_b", 1), snap("ns_b", 3, start), sub("ns_b", 10, end),
            sub("ns_c", 1, before),
        ])
    want = {"ns_a": 5, "ns_b": 3}
    async with get_session() as s:
        for ids in (["ns_a", "ns_b", "ns_c"], None):
            got = {r.account_id: r.new_subs for r in (await s.execute(spm._new_subs_by_acct_q(ids, start, end))).all()}
            assert got == want, (ids, got)
    q = spm._new_subs_by_acct_q(["ns_a", "ns_b"], start, end)
    plan = _plan(str(q.compile(compile_kwargs={"literal_binds": True})))
    assert not any("UNION USING TEMP B-TREE" in x or "MERGE (UNION)" in x for x in plan), plan
    assert any("COVERING INDEX ix_sub_snap_account_sub_at" in x for x in plan), plan


async def main():
    await case_plans_and_lazy_fallback()
    await case_of_subscribers_ride_along_only_with_the_ae_flag()
    await case_new_subs_counts_each_fan_once_without_a_big_union()
    print("OK test_ndb_stats_per_model")


if __name__ == "__main__":
    asyncio.run(main())
