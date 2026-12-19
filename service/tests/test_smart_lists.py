#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB
_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from db.engine import get_session  # noqa: E402
import _agency_fixtures as fx  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

from db.models import (  # noqa: E402
    Account, AutomationRule, Fan, MassRun, Message, ScheduledJob, SmartList, SubscriberSnapshot,
    Transaction, UserAccount,
)
import smart_lists_api  # noqa: E402
from smart_lists_api import _validate_rules, resolve  # noqa: E402

_IDS = fx.seed_two_agencies()
_OWNER = "agency_a_owner"
_client = fx.login_owner(_OWNER)



def _fan(fid, spend=0, last=None, status=None, tags=None, recent=None):
    return {
        "fan_id": fid, "lifetime_spend": spend, "last_active_days": last,
        "status": status, "tags": tags or [], "recent_spend": recent or {},
    }


def case_resolve_empty_matches_all():
    fans = [_fan(1), _fan(2), _fan(3)]
    assert resolve({}, fans) == [1, 2, 3]
    assert resolve({"rules": []}, fans) == [1, 2, 3]


def case_resolve_lifetime_spend():
    fans = [_fan(1, spend=500), _fan(2, spend=10000), _fan(3, spend=25000)]
    rules = {"match": "all", "rules": [{"field": "lifetime_spend", "op": ">=", "value": 10000}]}
    assert resolve(rules, fans) == [2, 3], resolve(rules, fans)


def case_resolve_recent_spend():
    fans = [_fan(1, recent={30: 6000}), _fan(2, recent={30: 100}), _fan(3, recent={7: 9999})]
    rules = {"rules": [{"field": "recent_spend", "op": ">=", "value": 5000, "days": 30}]}
    assert resolve(rules, fans) == [1], resolve(rules, fans)


def case_resolve_last_active():
    fans = [_fan(1, last=2.0), _fan(2, last=30.0), _fan(3, last=6.9)]
    rules = {"rules": [{"field": "last_active_days", "op": "<=", "value": 7}]}
    assert resolve(rules, fans) == [1, 3], resolve(rules, fans)


def case_resolve_never_active_fails():
    fans = [_fan(1, last=None), _fan(2, last=3.0)]
    rules = {"rules": [{"field": "last_active_days", "op": "<=", "value": 7}]}
    assert resolve(rules, fans) == [2], "never-active fan must NOT match a recency rule"


def case_resolve_status_and_tag():
    fans = [_fan(1, status="active", tags=["whale"]),
            _fan(2, status="expired", tags=["vip"]),
            _fan(3, status="active", tags=[])]
    r_status = {"rules": [{"field": "status", "op": "==", "value": "active"}]}
    assert resolve(r_status, fans) == [1, 3]
    r_neq = {"rules": [{"field": "status", "op": "!=", "value": "active"}]}
    assert resolve(r_neq, fans) == [2]
    r_tag = {"rules": [{"field": "tag", "op": "has", "value": "whale"}]}
    assert resolve(r_tag, fans) == [1]
    r_nottag = {"rules": [{"field": "tag", "op": "not_has", "value": "whale"}]}
    assert resolve(r_nottag, fans) == [2, 3]


def case_resolve_match_any_vs_all():
    fans = [_fan(1, spend=20000, status="expired"),
            _fan(2, spend=100, status="active"),
            _fan(3, spend=100, status="expired")]
    rules = [
        {"field": "lifetime_spend", "op": ">=", "value": 10000},
        {"field": "status", "op": "==", "value": "active"},
    ]
    assert resolve({"match": "all", "rules": rules}, fans) == []
    assert resolve({"match": "any", "rules": rules}, fans) == [1, 2]



async def _seed(aid):
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid))
    async with get_session() as s:
        s.add(UserAccount(user_id=_IDS[_OWNER], account_id=aid))
        s.add(Fan(account_id=aid, fan_id=1, of_display_name="Whale",
                  lifetime_spend_cents=25000, subscription_status="active",
                  last_message_received_at=now - timedelta(days=1)))
        s.add(Fan(account_id=aid, fan_id=2, of_display_name="Small",
                  lifetime_spend_cents=500, subscription_status="active",
                  last_message_received_at=now - timedelta(days=20)))
        s.add(Fan(account_id=aid, fan_id=3, of_display_name="Mid",
                  lifetime_spend_cents=12000, subscription_status="expired",
                  last_message_received_at=now - timedelta(days=2)))
        s.add(Transaction(account_id=aid, fan_id=3, kind="ppv", amount_cents=8000,
                          occurred_at=now - timedelta(days=3)))


def case_preview_counts_real():
    aid = "sl_prev"
    asyncio.run(_seed(aid))
    r = _client.post("/admin/smart-lists/preview", json={
        "account_id": aid,
        "rules": {"match": "all", "rules": [{"field": "lifetime_spend", "op": ">=", "value": 10000}]},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 2, body
    assert body["total_fans"] == 3, body
    assert {s["fan_id"] for s in body["sample"]} == {1, 3}, body
    r2 = _client.post("/admin/smart-lists/preview", json={
        "account_id": aid,
        "rules": {"rules": [{"field": "recent_spend", "op": ">=", "value": 5000, "days": 7}]},
    })
    assert r2.json()["count"] == 1, r2.json()


def case_crud_and_resolve():
    aid = "sl_crud"
    asyncio.run(_seed(aid))
    r = _client.post("/admin/smart-lists", json={
        "account_id": aid, "name": "Whales",
        "rules": {"rules": [{"field": "lifetime_spend", "op": ">=", "value": 10000}]},
    })
    assert r.status_code == 200, r.text
    lid = r.json()["id"]
    lst = _client.get(f"/admin/smart-lists?account_id={aid}").json()["lists"]
    assert any(x["id"] == lid and x["name"] == "Whales" for x in lst), lst
    dup = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "Whales"})
    assert dup.status_code == 409, dup.text
    res = _client.get(f"/admin/smart-lists/{lid}/resolve").json()
    assert res["fan_ids"] == [1, 3], res
    bad = _client.post("/admin/smart-lists", json={
        "account_id": aid, "name": "Bad",
        "rules": {"rules": [{"field": "nope", "op": ">=", "value": 1}]},
    })
    assert bad.status_code == 422, bad.text
    d = _client.delete(f"/admin/smart-lists/{lid}")
    assert d.status_code == 200 and d.json()["deleted"] == lid


def case_rename_collision_is_409_not_500():
    aid = "sl_rename"
    asyncio.run(_seed(aid))
    a = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "Alpha"})
    b = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "Beta"})
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)

    clash = _client.patch(f"/admin/smart-lists/{b.json()['id']}", json={"name": "Alpha"})
    assert clash.status_code == 409, f"expected 409, got {clash.status_code}: {clash.text}"

    names = {x["name"] for x in _client.get(f"/admin/smart-lists?account_id={aid}").json()["lists"]}
    assert names == {"Alpha", "Beta"}, names
    same = _client.patch(f"/admin/smart-lists/{b.json()['id']}", json={"name": "Beta"})
    assert same.status_code == 200, same.text



def _fan2(fid, *, status=None, renew=None, **facts):
    f = _fan(fid, status=status)
    f["renew"] = renew
    f["facts"] = {k.replace("__", ":"): v for k, v in facts.items()}
    return f


def case_resolve_v2_facts():
    fans = [
        _fan2(1, total_spend__creator__30d=6000, expires_at=-2.0, status="active", renew="off"),
        _fan2(2, total_spend__creator__30d=200, expires_at=-20.0, status="active", renew="on"),
        _fan2(3, total_spend__org__30d=9000, expires_at=5.0, status="expired"),
    ]
    spend = {"field": "total_spend", "op": ">=", "value": 5000, "scope": "creator", "timeframe": "30d"}
    assert resolve({"rules": [spend]}, fans) == [1]
    org = {**spend, "scope": "org"}
    assert resolve({"rules": [org]}, fans) == [3]
    between = {**spend, "op": "between", "value": [100, 6000]}
    assert resolve({"rules": [between]}, fans) == [1, 2]
    soon = {"field": "expires_at", "op": "within_next", "value": 3}
    assert resolve({"rules": [soon]}, fans) == [1]
    gone = {"field": "expires_at", "op": "within_last", "value": 7}
    assert resolve({"rules": [gone]}, fans) == [3]
    old = {"field": "expires_at", "op": "more_than", "value": 1}
    assert resolve({"rules": [old]}, fans) == [3]
    renew_off = {"field": "renew", "op": "==", "value": "off"}
    assert resolve({"rules": [renew_off]}, fans) == [1]
    assert resolve({"rules": [{"field": "sub_start", "op": "more_than", "value": 0}]}, fans) == []
    assert resolve({"rules": [{**spend, "op": "<=", "value": 0}]}, fans) == [3]


def case_validate_v2():
    out = _validate_rules({"rules": [
        {"field": "tips_spend", "op": ">=", "value": "500"},
        {"field": "last_spend_amount", "op": ">", "value": 1, "timeframe": "7d"},
        {"field": "sub_start", "op": "between", "value": [30, 90]},
    ]})["rules"]
    assert out[0] == {"field": "tips_spend", "op": ">=", "value": 500.0,
                      "scope": "creator", "timeframe": "all"}, out[0]
    assert "timeframe" not in out[1], out[1]
    assert out[2]["value"] == [30.0, 90.0], out[2]
    bad = [
        {"field": "total_spend", "op": ">=", "value": 1, "scope": "galaxy"},
        {"field": "total_spend", "op": ">=", "value": 1, "timeframe": "1y"},
        {"field": "sub_start", "op": "within_next", "value": 3},
        {"field": "sub_start", "op": "between", "value": [9, 1]},
        {"field": "renew", "op": "==", "value": "maybe"},
    ]
    for rule in bad:
        try:
            _validate_rules({"rules": [rule]})
        except Exception as e:
            assert getattr(e, "status_code", None) == 422, (rule, e)
        else:
            raise AssertionError(f"accepted {rule}")


async def _link(aid):
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
    async with get_session() as s:
        s.add(UserAccount(user_id=_IDS[_OWNER], account_id=aid))


def _preview_ids(aid, rule) -> set[int]:
    r = _client.post("/admin/smart-lists/preview",
                     json={"account_id": aid, "rules": {"rules": [rule]}})
    assert r.status_code == 200, r.text
    return {x["fan_id"] for x in r.json()["sample"]}


def case_org_scope_and_timeframes():
    a, b = "sl_org_a", "sl_org_b"
    now = datetime.utcnow()

    async def seed():
        await _link(a)
        await _link(b)
        async with get_session() as s:
            s.add(Fan(account_id=a, fan_id=5))
            s.add(Fan(account_id=a, fan_id=6))
            s.add(Transaction(account_id=a, fan_id=5, kind="tip", amount_cents=1000,
                              occurred_at=now - timedelta(days=40)))
            s.add(Transaction(account_id=a, fan_id=5, kind="ppv_message", amount_cents=2500,
                              occurred_at=now - timedelta(days=2)))
            s.add(Transaction(account_id=b, fan_id=5, kind="tip", amount_cents=7000,
                              occurred_at=now - timedelta(days=1)))
            s.add(Transaction(account_id=a, fan_id=6, kind="tip", amount_cents=9900,
                              occurred_at=now - timedelta(days=1), status="refunded"))
    asyncio.run(seed())

    tot = {"field": "total_spend", "op": ">=", "value": 3000}
    assert _preview_ids(a, tot) == {5}
    assert _preview_ids(a, {**tot, "value": 5000}) == set()
    assert _preview_ids(a, {**tot, "value": 10000, "scope": "org"}) == {5}
    assert _preview_ids(a, {**tot, "timeframe": "30d"}) == set()
    assert _preview_ids(a, {"field": "tips_spend", "op": ">=", "value": 1000,
                            "scope": "org", "timeframe": "7d"}) == {5}
    assert _preview_ids(a, {"field": "highest_spend", "op": "==", "value": 7000,
                            "scope": "org"}) == {5}
    assert _preview_ids(a, {"field": "last_spend_amount", "op": "==", "value": 2500}) == {5}
    assert _preview_ids(a, {"field": "last_purchase_at", "op": "within_last", "value": 3}) == {5}
    assert _preview_ids(a, {"field": "tips_spend", "op": ">", "value": 0}) == {5}


def case_snapshot_drives_status():
    aid = "sl_snap"
    now = datetime.utcnow()

    async def seed():
        await _link(aid)
        async with get_session() as s:
            for f in (7, 8, 9):
                s.add(Fan(account_id=aid, fan_id=f))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=7, seen_at=now, renew_on=False,
                                     subscribe_at=now - timedelta(days=3),
                                     expired_at=now + timedelta(days=2)))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=8, seen_at=now - timedelta(days=5),
                                     renew_on=True, subscribe_at=now - timedelta(days=60),
                                     expired_at=now - timedelta(days=4),
                                     resubscribed_at=now - timedelta(days=40)))
    asyncio.run(seed())

    def ids(rule):
        return _preview_ids(aid, rule)

    assert ids({"field": "status", "op": "==", "value": "active"}) == {7}
    assert ids({"field": "status", "op": "==", "value": "expired"}) == {8}
    assert ids({"field": "renew", "op": "==", "value": "off"}) == {7}
    assert ids({"field": "renew", "op": "==", "value": "on"}) == set()
    assert ids({"field": "sub_start", "op": "within_last", "value": 7}) == {7}
    assert ids({"field": "expires_at", "op": "within_next", "value": 3}) == {7}
    assert ids({"field": "resubscribed_at", "op": "more_than", "value": 30}) == {8}


async def _jobs(aid):
    async with get_session() as s:
        return [json.loads(j.payload_json) for j in (await s.execute(
            select(ScheduledJob).where(ScheduledJob.account_id == aid,
                                       ScheduledJob.kind == "smart_list_sync"))).scalars()]


def case_activate_quota_and_queue():
    aid = "sl_activate"
    asyncio.run(_link(aid))
    a = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "A"}).json()
    b = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "B"}).json()
    assert a["is_active"] is False and a["sync_state"] is None, a
    real = os.environ.get("SMART_LIST_MAX_ACTIVE")
    os.environ["SMART_LIST_MAX_ACTIVE"] = "1"
    try:
        r = _client.post(f"/admin/smart-lists/{a['id']}/activate")
        assert r.status_code == 200 and r.json()["is_active"] is True, r.text
        again = _client.post(f"/admin/smart-lists/{a['id']}/activate")
        assert again.status_code == 200, again.text
        over = _client.post(f"/admin/smart-lists/{b['id']}/activate")
        assert over.status_code == 409 and "maximum of 1" in over.text, over.text
    finally:
        if real is None:
            os.environ.pop("SMART_LIST_MAX_ACTIVE", None)
        else:
            os.environ["SMART_LIST_MAX_ACTIVE"] = real
    assert asyncio.run(_jobs(aid)) == [{}], "one coalesced sync job"

    async def rules():
        async with get_session() as s:
            return (await s.execute(select(AutomationRule).where(
                AutomationRule.account_id == aid,
                AutomationRule.kind == "smart_list_sync"))).scalars().all()
    rs = asyncio.run(rules())
    assert len(rs) == 1 and rs[0].is_enabled, rs
    lst = _client.get(f"/admin/smart-lists?account_id={aid}").json()
    assert lst["max_active"] == (int(real) if real else 10), lst
    off = _client.post(f"/admin/smart-lists/{a['id']}/deactivate")
    assert off.status_code == 200 and off.json()["is_active"] is False, off.text


async def _set_state(list_id, state, of_list_id=None):
    async with get_session() as s:
        row = await s.get(SmartList, list_id)
        row.sync_state = state
        if of_list_id is not None:
            row.of_list_id = of_list_id


def case_syncing_lock_409():
    aid = "sl_lock"
    asyncio.run(_link(aid))
    lid = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "L"}).json()["id"]
    _client.post(f"/admin/smart-lists/{lid}/activate")
    asyncio.run(_set_state(lid, "syncing"))
    assert _client.patch(f"/admin/smart-lists/{lid}", json={"name": "L2"}).status_code == 409
    assert _client.post(f"/admin/smart-lists/{lid}/deactivate").status_code == 409
    assert _client.delete(f"/admin/smart-lists/{lid}").status_code == 409
    asyncio.run(_set_state(lid, "ok"))
    r = _client.patch(f"/admin/smart-lists/{lid}", json={"name": "L2"})
    assert r.status_code == 200 and r.json()["name"] == "L2", r.text


def case_delete_queues_of_list_delete():
    aid = "sl_del"
    asyncio.run(_link(aid))
    lid = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "D"}).json()["id"]
    asyncio.run(_set_state(lid, "ok", of_list_id=4242))
    r = _client.delete(f"/admin/smart-lists/{lid}?delete_of_list=true")
    assert r.status_code == 200 and r.json()["of_list_delete_queued"] is True, r.text
    assert asyncio.run(_jobs(aid)) == [{}]
    row = asyncio.run(_get(lid))
    assert row.sync_state == "deleting" and row.of_list_id == 4242 and not row.is_active
    assert _client.get(f"/admin/smart-lists?account_id={aid}").json()["lists"] == []
    assert _client.get(f"/admin/smart-lists/{lid}/resolve").status_code == 404
    again = _client.post("/admin/smart-lists", json={"account_id": aid, "name": "D"})
    assert again.status_code == 200, again.text


def case_tombstone_reads_as_missing_everywhere():
    from automations.auto_follow import _resolve_smart_list
    aid = "sl_tomb"

    async def seed():
        await _link(aid)
        async with get_session() as s:
            s.add(Fan(account_id=aid, fan_id=21, lifetime_spend_cents=50000))
            row = SmartList(account_id=aid, name="T", rules_json=json.dumps({"rules": []}),
                            of_list_id=77, sync_state="deleting")
            s.add(row)
            await s.flush()
            return row.id
    lid = asyncio.run(seed())

    async def follow_targets():
        return await _resolve_smart_list(lid, aid)

    assert asyncio.run(follow_targets()) == [], "auto_follow must not target it"
    assert _client.get(f"/admin/smart-lists/{lid}/resolve").status_code == 404
    assert _client.post(f"/admin/smart-lists/{lid}/activate").status_code == 404
    assert _client.patch(f"/admin/smart-lists/{lid}", json={"name": "U"}).status_code == 404
    asyncio.run(_set_state(lid, "ok"))
    assert asyncio.run(follow_targets()) == [21]


async def _get(lid):
    async with get_session() as s:
        return await s.get(SmartList, lid)


def case_org_scope_stays_in_one_agency():
    master, b_owner = _IDS["agency_master"], _IDS["agency_b_owner"]
    x, y, z = "sl_org_x", "sl_org_y", "sl_org_z"

    async def go():
        async with get_session() as s:
            for aid in (x, y, z):
                s.add(Account(id=aid))
        async with get_session() as s:
            s.add(UserAccount(user_id=master, account_id=x))
            s.add(UserAccount(user_id=master, account_id=z))
            s.add(UserAccount(user_id=master, account_id=y))
            s.add(UserAccount(user_id=b_owner, account_id=y))
        async with get_session() as s:
            return await smart_lists_api.org_account_ids(s, x)
    assert asyncio.run(go()) == [x, z]


def case_stale_snapshot_falls_back_to_fan_row():
    aid = "sl_snap_stale"
    old = datetime.utcnow() - timedelta(days=2)

    async def seed():
        await _link(aid)
        async with get_session() as s:
            s.add(Fan(account_id=aid, fan_id=10, subscription_status="active"))
            s.add(Fan(account_id=aid, fan_id=11, subscription_status="active"))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=10, seen_at=old))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=11, seen_at=old - timedelta(days=9),
                                     resubscribed_at=old - timedelta(days=1)))
    asyncio.run(seed())
    assert _preview_ids(aid, {"field": "status", "op": "==", "value": "active"}) == {10, 11}
    assert _preview_ids(aid, {"field": "resubscribed_at", "op": "within_last", "value": 30}) == {11}


def case_ghost_audience_idle_days():
    aid = "sl_ghost"
    now = datetime.utcnow()
    old = now - timedelta(days=60)

    async def seed():
        await _link(aid)
        async with get_session() as s:
            s.add(Fan(account_id=aid, fan_id=23, last_message_received_at=now - timedelta(days=3)))
            s.add(Fan(account_id=aid, fan_id=26))
            for f in (20, 21, 22, 24, 25, 27):
                s.add(Fan(account_id=aid, fan_id=f))
            for f in (20, 21, 22, 23, 27):
                s.add(SubscriberSnapshot(account_id=aid, fan_id=f, seen_at=now, subscribe_at=old))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=24, seen_at=now,
                                     subscribe_at=now - timedelta(days=10)))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=25, seen_at=now - timedelta(days=5),
                                     subscribe_at=old))
            s.add(Transaction(account_id=aid, fan_id=21, kind="rebill", amount_cents=999,
                              occurred_at=now - timedelta(days=5)))
            s.add(Transaction(account_id=aid, fan_id=22, kind="tip", amount_cents=500,
                              occurred_at=now - timedelta(days=5), status="pending"))
            s.add(Transaction(account_id=aid, fan_id=27, kind="tip", amount_cents=500,
                              occurred_at=now - timedelta(days=2), status="refunded"))
    asyncio.run(seed())

    ghost = {"field": "idle_days", "op": "more_than", "value": 30}
    assert _preview_ids(aid, ghost) == {20, 21, 25, 27}
    r = _client.post("/admin/smart-lists/preview", json={"account_id": aid, "rules": {
        "match": "all", "rules": [{"field": "status", "op": "==", "value": "active"}, ghost]}})
    assert r.status_code == 200, r.text
    assert {x["fan_id"] for x in r.json()["sample"]} == {20, 21, 27}
    assert _preview_ids(aid, {"field": "idle_days", "op": "within_last", "value": 7}) == {22, 23}
    assert smart_lists_api.uses_subscription_facts({"rules": [ghost]})
    _validate_rules({"rules": [ghost]})
    try:
        _validate_rules({"rules": [{**ghost, "op": "within_next"}]})
    except Exception:
        pass
    else:
        raise AssertionError("within_next accepted on idle_days")


async def _orm_load(account_id, rules_obj, now, *, roster_fresh=False, snapshot=True):
    m = smart_lists_api
    rules = rules_obj.get("rules") or []
    windows = m._windows_in_rules(rules_obj)
    async with get_session() as s:
        fan_rows = (await s.execute(
            select(Fan).where(Fan.account_id == str(account_id)))).scalars().all()
        spend_by_window = {}
        for days in windows:
            rows = (await s.execute(
                select(Transaction.fan_id, func.sum(Transaction.amount_cents))
                .where(Transaction.account_id == str(account_id), Transaction.fan_id.isnot(None),
                       Transaction.occurred_at >= now - timedelta(days=days))
                .group_by(Transaction.fan_id))).all()
            spend_by_window[days] = {int(f): int(t or 0) for f, t in rows}
        ledger = await m._ledger_facts(s, account_id, rules, now)
        need_manual = any(r.get("field") == "last_manual_message_at" for r in rules)
        manual_sent = {}
        if need_manual:
            mrows = (await s.execute(
                select(Message.fan_id, func.max(Message.created_at))
                .where(Message.account_id == str(account_id),
                       Message.direction == "out",
                       Message.mass_run_id.is_(None),
                       Message.automation_kind.is_(None),
                       Message.is_unsent.is_(False))
                .group_by(Message.fan_id))).all()
            manual_sent = {int(f): ts for f, ts in mrows}
        snap = await m._snapshot(s, account_id, now, roster_fresh=roster_fresh) if snapshot else {}
    out = []
    for row in fan_rows:
        fid = int(row.fan_id)
        rs = {d: spend_by_window.get(d, {}).get(fid, 0) for d in windows}
        status, renew, sub_at, exp_at, back_at = snap.get(fid, (None,) * 5)
        facts = dict(ledger.get(fid, {}))
        facts["last_message_sent_at"] = m._days_ago(row.last_message_sent_at, now)
        facts["last_message_received_at"] = m._days_ago(row.last_message_received_at, now)
        facts["last_online_at"] = m._days_ago(row.last_online_at, now)
        if need_manual:
            facts["last_manual_message_at"] = m._days_ago(manual_sent.get(fid), now)
        facts["sub_start"] = m._days_ago(sub_at or row.subscribed_at, now)
        facts["expires_at"] = m._days_ago(exp_at or row.subscription_expires_at, now)
        facts["resubscribed_at"] = m._days_ago(back_at, now)
        touched = [d for d in (facts.pop(m._LAST_REVENUE, None), row.last_message_received_at,
                               sub_at or row.subscribed_at) if d is not None]
        facts["idle_days"] = m._days_ago(max(touched), now) if touched else None
        out.append(m._normalise_fan(row, now, rs, facts, (status, renew)))
    return out


def case_projection_matches_orm_load():
    now = datetime.utcnow()
    d = lambda days: now - timedelta(days=days)  # noqa: E731
    fresh, stale = "sl_proj_fresh", "sl_proj_stale"
    fans = [
        dict(fan_id=1, tags='["vip","x"]', lifetime_spend_cents=25000, custom_nickname="Cust",
             generated_nickname="Gen", of_display_name="Disp", of_username="user1",
             subscription_status="active", last_message_received_at=d(1), last_message_sent_at=d(3),
             last_online_at=d(0.25), subscribed_at=d(40), subscription_expires_at=d(-5)),
        dict(fan_id=2, tags="not json", lifetime_spend_cents=500, generated_nickname="Gen2",
             of_display_name="Disp2", subscription_status="expired", last_message_received_at=d(20),
             last_message_sent_at=d(15), last_online_at=d(5), subscribed_at=d(100), subscription_expires_at=d(2)),
        dict(fan_id=3, tags='{"a": 1}', of_display_name="Disp3", of_username="user3",
             last_message_sent_at=d(8)),
        dict(fan_id=4, tags="", of_username="user4", subscription_status="active"),
        dict(fan_id=5, tags="[]", lifetime_spend_cents=None),
        dict(fan_id=6, tags='["vip"]', lifetime_spend_cents=12000, custom_nickname="Six",
             last_message_received_at=d(3), last_message_sent_at=d(10), subscribed_at=d(60)),
    ]
    txs = [(1, "tip", 500, 2), (1, "ppv", 8000, 10), (2, "subscription", 999, 5),
           (2, "rebill", 999, 40), (6, "ppv", 3000, 1), (6, "tip", 500, 50)]

    async def seed():
        for aid in (fresh, stale):
            await _link(aid)
            async with get_session() as s:
                for f in fans:
                    s.add(Fan(account_id=aid, **f))
                for fid, kind, cents, ago in txs:
                    s.add(Transaction(account_id=aid, fan_id=fid, kind=kind, amount_cents=cents,
                                      occurred_at=d(ago)))
        async with get_session() as s:
            s.add(SubscriberSnapshot(account_id=fresh, fan_id=1, seen_at=d(0), renew_on=True,
                                     subscribe_at=d(35), expired_at=d(-4)))
            s.add(SubscriberSnapshot(account_id=fresh, fan_id=2, seen_at=d(1), renew_on=False,
                                     resubscribed_at=d(6)))
            s.add(SubscriberSnapshot(account_id=stale, fan_id=1, seen_at=d(2), renew_on=True))
            s.add(SubscriberSnapshot(account_id=stale, fan_id=2, seen_at=d(3), resubscribed_at=d(6)))
    asyncio.run(seed())

    money = {"scope": "creator", "timeframe": "30d"}
    rows = [
        [], [{"field": "lifetime_spend", "op": ">=", "value": 10000}],
        [{"field": "recent_spend", "op": ">", "value": 0, "days": 7}],
        [{"field": "last_active_days", "op": "<=", "value": 5}],
        [{"field": "total_spend", "op": "<", "value": 5000, **money}],
        [{"field": "ppv_spend", "op": "==", "value": 3000, **money}],
        [{"field": "tips_spend", "op": "!=", "value": 0, "scope": "creator", "timeframe": "all"}],
        [{"field": "subscription_spend", "op": "between", "value": [1, 2000], **money}],
        [{"field": "highest_spend", "op": ">", "value": 100, **money}],
        [{"field": "last_spend_amount", "op": ">=", "value": 500, "scope": "creator"}],
        [{"field": "last_purchase_at", "op": "within_last", "value": 7, "scope": "creator"}],
        [{"field": "last_message_sent_at", "op": "within_last", "value": 7}],
        [{"field": "last_message_sent_at", "op": "more_than", "value": 9}],
        [{"field": "last_message_received_at", "op": "within_last", "value": 5}],
        [{"field": "last_message_received_at", "op": "more_than", "value": 5}],
        [{"field": "last_online_at", "op": "within_last", "value": 1}],
        [{"field": "last_online_at", "op": "more_than", "value": 1}],
        [{"field": "unreplied", "op": "==", "value": "yes"}],
        [{"field": "unreplied", "op": "==", "value": "no"}],
        [{"field": "unreplied", "op": "!=", "value": "yes"}],
        [{"field": "unreplied", "op": "!=", "value": "no"}],
        [{"field": "sub_start", "op": "between", "value": [30, 90]}],
        [{"field": "expires_at", "op": "within_next", "value": 10}],
        [{"field": "resubscribed_at", "op": "within_last", "value": 30}],
        [{"field": "idle_days", "op": "more_than", "value": 2}],
        [{"field": "status", "op": "==", "value": "active"}],
        [{"field": "status", "op": "!=", "value": "active"}],
        [{"field": "renew", "op": "==", "value": "on"}],
        [{"field": "tag", "op": "has", "value": "vip"}],
        [{"field": "tag", "op": "not_has", "value": "vip"}],
    ]
    real_dt = smart_lists_api.datetime

    class Frozen(real_dt):
        @classmethod
        def utcnow(cls):
            return now

    smart_lists_api.datetime = Frozen
    try:
        for aid in (fresh, stale):
            for rules in rows:
                obj = _validate_rules({"match": "all", "rules": rules})
                new, _ = asyncio.run(smart_lists_api._load_normalised_fans(aid, obj))
                old = asyncio.run(_orm_load(aid, obj, now, snapshot=smart_lists_api.uses_subscription_facts(obj)))
                kept = {r["fan_id"] for r in new}
                assert sorted(new, key=lambda r: r["fan_id"]) == sorted(
                    (r for r in old if r["fan_id"] in kept), key=lambda r: r["fan_id"]), (aid, rules, new, old)
                assert resolve(obj, new) == resolve(obj, old), (aid, rules)
        sent = _validate_rules(
            {"match": "all", "rules": [{"field": "last_message_sent_at", "op": "more_than", "value": 9}]})
        every = _validate_rules({"match": "all", "rules": []})
        got, _ = asyncio.run(smart_lists_api._load_normalised_fans(stale, every))
        names = {f["fan_id"]: f["_name"] for f in got}
        assert names == {1: "Cust", 2: "Gen2", 3: "Disp3", 4: "user4", 5: "5", 6: "Six"}, names
        assert resolve(sent, got) == [2, 6]
    finally:
        smart_lists_api.datetime = real_dt


def case_engagement_rules_preview():
    a, b = "sl_eng_a", "sl_eng_b"
    now = datetime.utcnow()

    async def seed():
        await _link(a)
        await _link(b)
        async with get_session() as s:
            s.add(Fan(account_id=a, fan_id=10, subscription_status="active",
                      subscribed_at=now - timedelta(days=2), last_message_received_at=None))
            s.add(Fan(account_id=a, fan_id=11, subscription_status="active",
                      subscribed_at=now - timedelta(days=3),
                      last_message_received_at=now - timedelta(days=1)))
            s.add(Fan(account_id=a, fan_id=12, subscription_status="active",
                      subscribed_at=now - timedelta(days=40),
                      last_message_received_at=now - timedelta(days=20)))

            s.add(Transaction(account_id=a, fan_id=11, kind="ppv_message", amount_cents=1500,
                              occurred_at=now - timedelta(days=5)))
            s.add(Transaction(account_id=b, fan_id=12, kind="ppv_post", amount_cents=2000,
                              occurred_at=now - timedelta(days=2)))
            s.add(Transaction(account_id=a, fan_id=11, kind="tip", amount_cents=500,
                              occurred_at=now - timedelta(days=1)))
            s.add(Transaction(account_id=b, fan_id=12, kind="tip_post", amount_cents=1000,
                              occurred_at=now - timedelta(days=1)))
            s.add(Transaction(account_id=a, fan_id=10, kind="tip", amount_cents=900,
                              occurred_at=now - timedelta(days=1), status="refunded"))

            for idx, d in enumerate((25, 10, 4, 2), start=1):
                s.add(Message(account_id=a, fan_id=10, message_id=idx, direction="out",
                              price_cents=1000, is_paid=False, created_at=now - timedelta(days=d)))
            s.add(Message(account_id=a, fan_id=10, message_id=5, direction="out",
                          price_cents=1000, is_paid=False, is_unsent=True,
                          created_at=now - timedelta(days=1)))
            s.add(Message(account_id=a, fan_id=10, message_id=6, direction="out",
                          price_cents=1000, is_paid=False, created_at=now - timedelta(days=45)))
            s.add(Message(account_id=a, fan_id=10, message_id=7, direction="out",
                          price_cents=0, is_paid=False, created_at=now - timedelta(days=1)))
            s.add(Message(account_id=a, fan_id=10, message_id=8, direction="in",
                          price_cents=1000, is_paid=False, created_at=now - timedelta(days=1)))

            s.add(Message(account_id=a, fan_id=11, message_id=11, direction="out",
                          price_cents=1000, is_paid=False, created_at=now - timedelta(days=20)))
            s.add(Message(account_id=a, fan_id=11, message_id=12, direction="out",
                          price_cents=1000, is_paid=True, created_at=now - timedelta(days=10)))
            s.add(Message(account_id=a, fan_id=11, message_id=13, direction="out",
                          price_cents=1000, is_paid=None, created_at=now - timedelta(days=3)))
    asyncio.run(seed())

    assert _preview_ids(a, {"field": "has_messaged_us", "op": "==", "value": "no"}) == {10}
    assert _preview_ids(a, {"field": "has_messaged_us", "op": "==", "value": "yes"}) == {11, 12}
    assert _preview_ids(a, {"field": "has_messaged_us", "op": "!=", "value": "yes"}) == {10}

    assert _preview_ids(a, {"field": "last_ppv_purchased_at", "op": "within_last", "value": 7}) == {11}
    assert _preview_ids(a, {"field": "last_ppv_purchased_at", "op": "within_last", "value": 7,
                            "scope": "org"}) == {11, 12}
    assert _preview_ids(a, {"field": "last_tip_at", "op": "within_last", "value": 2}) == {11}
    assert _preview_ids(a, {"field": "last_tip_at", "op": "within_last", "value": 2,
                            "scope": "org"}) == {11, 12}

    assert _preview_ids(a, {"field": "ignored_ppvs", "op": "==", "value": 4}) == {10}
    assert _preview_ids(a, {"field": "ignored_ppvs", "op": "==", "value": 1}) == {11}
    assert _preview_ids(a, {"field": "ignored_ppvs", "op": "==", "value": 0}) == {12}
    assert _preview_ids(a, {"field": "ignored_ppvs", "op": ">=", "value": 3}) == {10}

    called = False
    real_fn = smart_lists_api._ignored_ppv_counts

    async def spy(*args, **kwargs):
        nonlocal called
        called = True
        return await real_fn(*args, **kwargs)

    smart_lists_api._ignored_ppv_counts = spy
    try:
        assert _preview_ids(a, {"field": "has_messaged_us", "op": "==", "value": "no"}) == {10}
        assert not called
        assert _preview_ids(a, {"field": "ignored_ppvs", "op": ">=", "value": 3}) == {10}
        assert called
    finally:
        smart_lists_api._ignored_ppv_counts = real_fn


def case_activity_and_last_message_rules():
    aid = "sl_activity"
    now = datetime.utcnow()
    ago = lambda h: now - timedelta(hours=h)  # noqa: E731

    async def seed():
        await _link(aid)
        async with get_session() as s:
            mr = MassRun(account_id=aid)
            s.add(mr)
            await s.flush()
            run_id = mr.id
            s.add(Fan(account_id=aid, fan_id=1,
                      last_message_received_at=ago(6), last_message_sent_at=ago(24),
                      last_online_at=ago(3)))
            s.add(Fan(account_id=aid, fan_id=2,
                      last_message_received_at=ago(48), last_message_sent_at=ago(12),
                      last_online_at=ago(72)))
            s.add(Fan(account_id=aid, fan_id=3,
                      last_message_received_at=ago(10), last_message_sent_at=None,
                      last_online_at=None))
            s.add(Fan(account_id=aid, fan_id=4,
                      last_message_received_at=None, last_message_sent_at=ago(6),
                      last_online_at=ago(18)))
            t_eq = ago(30)
            s.add(Fan(account_id=aid, fan_id=5,
                      last_message_received_at=t_eq, last_message_sent_at=t_eq))
            s.add(Message(account_id=aid, fan_id=1, message_id=101, direction="out",
                          created_at=ago(24), mass_run_id=None, is_unsent=False))
            s.add(Message(account_id=aid, fan_id=1, message_id=102, direction="out",
                          created_at=ago(2), mass_run_id=run_id, is_unsent=False))
            s.add(Message(account_id=aid, fan_id=1, message_id=103, direction="out",
                          created_at=ago(1), mass_run_id=None, is_unsent=True))
            s.add(Message(account_id=aid, fan_id=1, message_id=104, direction="out",
                          created_at=ago(1.5), mass_run_id=None,
                          automation_kind="priority_mass", is_unsent=False))
            s.add(Message(account_id=aid, fan_id=2, message_id=201, direction="out",
                          created_at=ago(8), mass_run_id=None, is_unsent=False))
            s.add(Message(account_id=aid, fan_id=3, message_id=301, direction="in",
                          created_at=ago(2), mass_run_id=None, is_unsent=False))
            s.add(Message(account_id=aid, fan_id=4, message_id=401, direction="out",
                          created_at=ago(4), mass_run_id=run_id, is_unsent=False))
            s.add(Message(account_id=aid, fan_id=4, message_id=402, direction="out",
                          created_at=ago(1), mass_run_id=None,
                          automation_kind="full_ai_chat", is_unsent=False))
    asyncio.run(seed())

    assert _preview_ids(aid, {"field": "last_message_received_at", "op": "within_last", "value": 0.5}) == {1, 3}
    assert _preview_ids(aid, {"field": "last_message_received_at", "op": "more_than", "value": 1}) == {2, 5}
    assert _preview_ids(aid, {"field": "last_manual_message_at", "op": "within_last", "value": 0.5}) == {2}
    assert _preview_ids(aid, {"field": "last_manual_message_at", "op": "more_than", "value": 0.5}) == {1}
    assert _preview_ids(aid, {"field": "unreplied", "op": "==", "value": "yes"}) == {1, 3}
    assert _preview_ids(aid, {"field": "unreplied", "op": "==", "value": "no"}) == {2, 4, 5}
    assert _preview_ids(aid, {"field": "unreplied", "op": "!=", "value": "yes"}) == {2, 4, 5}
    assert _preview_ids(aid, {"field": "last_online_at", "op": "within_last", "value": 0.25}) == {1}
    assert _preview_ids(aid, {"field": "last_online_at", "op": "between", "value": [0.5, 1]}) == {4}
    assert _preview_ids(aid, {"field": "last_online_at", "op": "more_than", "value": 1}) == {2}


_harness.run(
    case_resolve_empty_matches_all,
    case_resolve_lifetime_spend,
    case_resolve_recent_spend,
    case_resolve_last_active,
    case_resolve_never_active_fails,
    case_resolve_status_and_tag,
    case_resolve_match_any_vs_all,
    case_preview_counts_real,
    case_crud_and_resolve,
    case_rename_collision_is_409_not_500,
    case_resolve_v2_facts,
    case_validate_v2,
    case_org_scope_and_timeframes,
    case_snapshot_drives_status,
    case_activate_quota_and_queue,
    case_syncing_lock_409,
    case_delete_queues_of_list_delete,
    case_tombstone_reads_as_missing_everywhere,
    case_org_scope_stays_in_one_agency,
    case_stale_snapshot_falls_back_to_fan_row,
    case_ghost_audience_idle_days,
    case_projection_matches_orm_load,
    case_engagement_rules_preview,
    case_activity_and_last_message_rules,
)
