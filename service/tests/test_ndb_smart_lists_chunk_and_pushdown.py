import _harness
_harness.bootstrap()

import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import event

import _agency_fixtures as fx
import server
from db.engine import engine, get_session
from db.models import Account, Fan, SmartList, SubscriberCrawl, SubscriberSnapshot, UserAccount
import smart_lists_api

_IDS = fx.seed_two_agencies()
_AID = "ndb_sl_acct"


def _seed():
    async def _go():
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Account(id=_AID, nickname="SL Whale"))
            s.add(UserAccount(user_id=_IDS["agency_a_owner"], account_id=_AID))
            s.add(SubscriberCrawl(account_id=_AID, crawled_at=now))
            s.add_all([
                Fan(
                    account_id=_AID,
                    fan_id=1000 + i,
                    lifetime_spend_cents=5000 if i < 10 else 0,
                    last_message_received_at=now - timedelta(days=2 if i < 20 else 90),
                    of_display_name=f"Fan {i}",
                )
                for i in range(60)
            ])
            s.add_all([
                SubscriberSnapshot(
                    account_id=_AID,
                    fan_id=1000 + i,
                    seen_at=now,
                    renew_on=True,
                )
                for i in range(60)
            ])
            s.add_all([
                SmartList(id=1, account_id=_AID, name="EmptyRules", rules_json="{}", is_active=True),
                SmartList(
                    id=2,
                    account_id=_AID,
                    name="HighSpend",
                    rules_json='{"match":"all","rules":[{"field":"lifetime_spend","op":">=","value":5000}]}',
                    is_active=True,
                ),
            ])
    asyncio.run(_go())


def _client():
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": "agency_a_owner", "password": fx.PASSWORD})
    assert r.status_code == 200, r.text
    return c


def _capture_sql(fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, _params, _ctx, _many):
        sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = fn()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_non_subscription_resolve_skips_snapshot_and_pushes_spend_predicate():
    c = _client()
    r, sqls = _capture_sql(lambda: c.get("/admin/smart-lists/2/resolve"))
    assert r.status_code == 200, r.text
    assert r.json()["fan_ids"] == [1000 + i for i in range(10)], r.json()
    assert not any("FROM subscriber_snapshot" in s for s in sqls), sqls
    fan_sqls = [s for s in sqls if "FROM fans" in s]
    assert fan_sqls and any("lifetime_spend_cents >=" in s for s in fan_sqls), fan_sqls


def case_empty_rules_resolve_uses_covering_pk_and_skips_snapshot():
    c = _client()
    r, sqls = _capture_sql(lambda: c.get("/admin/smart-lists/1/resolve"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 60 and len(body["fan_ids"]) == 60
    assert not any("FROM subscriber_snapshot" in s for s in sqls), sqls
    fan_sqls = [s for s in sqls if "FROM fans" in s]
    assert any("count(*)" in s.lower() for s in fan_sqls), fan_sqls
    assert not any("fans.tags" in s for s in fan_sqls), fan_sqls


def case_full_scan_chunks_fans_and_snapshot_in_pk_order():
    rules = {"match": "all", "rules": [{"field": "status", "op": "==", "value": "active"}]}
    ctx_f = patch.object(smart_lists_api, "_FAN_CHUNK", 20) if hasattr(smart_lists_api, "_FAN_CHUNK") else patch.dict({}, {})
    ctx_s = patch.object(smart_lists_api, "_SNAP_CHUNK", 20) if hasattr(smart_lists_api, "_SNAP_CHUNK") else patch.dict({}, {})
    with ctx_f, ctx_s:
        (fans, _), sqls = _capture_sql(lambda: asyncio.run(smart_lists_api._load_normalised_fans(_AID, rules)))
    assert len(fans) == 60
    fan_sqls = [s for s in sqls if "FROM fans" in s]
    snap_sqls = [s for s in sqls if "FROM subscriber_snapshot" in s]
    assert len(fan_sqls) >= 3 and all("ORDER BY fans.fan_id ASC LIMIT" in s for s in fan_sqls), fan_sqls
    assert len(snap_sqls) >= 3 and all("ORDER BY subscriber_snapshot.fan_id ASC LIMIT" in s for s in snap_sqls), snap_sqls


if __name__ == "__main__":
    _seed()
    _harness.run(
        case_non_subscription_resolve_skips_snapshot_and_pushes_spend_predicate,
        case_empty_rules_resolve_uses_covering_pk_and_skips_snapshot,
        case_full_scan_chunks_fans_and_snapshot_in_pk_order,
    )
