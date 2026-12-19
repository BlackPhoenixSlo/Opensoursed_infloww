#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first
_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts  # noqa: E402
import automation_executor as ax  # noqa: E402
from automations import smart_list_sync as sls  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, Fan, SmartList, SubscriberSnapshot,
)
from of_client import OFAPIError, OFDeniedError  # noqa: E402
from send_tripwire import CellHeld  # noqa: E402

_REAL_PACED = ax.of_write_paced
_REAL_MAKE_CLIENT = ax._make_client
_REAL_BUDGET = sls._MAX_WRITES_PER_RUN
PURPOSES: list = []

WHALES = {"rules": [{"field": "lifetime_spend", "op": ">=", "value": 10000}]}


class FakeOF:
    def __init__(self, *, lists=None, echo=True, roster=None):
        self.lists: dict[int, set[int]] = {int(k): set(v) for k, v in (lists or {}).items()}
        self.calls: list[tuple] = []
        self.echo = echo
        self.roster = roster or []
        self._next = 700

    def create_list(self, name):
        self._next += 1
        self.lists[self._next] = set()
        self.calls.append(("create_list", name))
        return {"id": self._next}

    def rename_list(self, list_id, name):
        self.calls.append(("rename_list", int(list_id), name))
        return {"id": int(list_id), "name": name}

    def delete_list(self, list_id):
        self.calls.append(("delete_list", int(list_id)))
        self.lists.pop(int(list_id), None)
        return {}

    def list_users_in(self, list_id, *, limit=20, offset=0):
        if int(list_id) not in self.lists:
            raise OFAPIError("404 for lists", response=type("R", (), {"status_code": 404})())
        members = sorted(self.lists[int(list_id)])
        return [{"id": m} for m in members[offset:offset + limit]]

    def add_users_to_lists(self, users_by_list):
        self.calls.append(("add_users_to_lists", users_by_list))
        out = {}
        for lid, ids in users_by_list.items():
            self.lists.setdefault(int(lid), set()).update(ids)
            out[lid] = list(ids) if self.echo else []
        return out

    def remove_user_from_list(self, list_id, user_id):
        self.calls.append(("remove_user_from_list", int(list_id), int(user_id)))
        self.lists[int(list_id)].discard(int(user_id))
        return {}

    def subscribers(self, *, type="active", limit=10, offset=0, **kw):
        return {"list": self.roster[offset:offset + limit],
                "hasMore": offset + limit < len(self.roster)}


class EndlessOF(FakeOF):
    def list_users_in(self, list_id, *, limit=20, offset=0):
        return [{"id": 1_000_000 + offset + i} for i in range(limit)]


async def _unpaced(account_id, fn, **kw):
    PURPOSES.append(kw.get("send_purpose"))
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


def _use(fake):
    ax._make_client = lambda account_id: fake
    ax.of_write_paced = _unpaced
    PURPOSES.clear()
    return fake


def _restore():
    ax._make_client = _REAL_MAKE_CLIENT
    ax.of_write_paced = _REAL_PACED
    sls._MAX_WRITES_PER_RUN = _REAL_BUDGET


async def _seed(aid, *, spenders=(1, 2, 3), small=(4,), rules=WHALES, active=True,
                of_list_id=None, of_list_name=None, state=None) -> int:
    async with get_session() as s:
        s.add(Account(id=aid))
    async with get_session() as s:
        for f in spenders:
            s.add(Fan(account_id=aid, fan_id=f, lifetime_spend_cents=20000))
        for f in small:
            s.add(Fan(account_id=aid, fan_id=f, lifetime_spend_cents=100))
        row = SmartList(account_id=aid, name="Whales", rules_json=json.dumps(rules),
                        is_active=active, of_list_id=of_list_id,
                        of_list_name=of_list_name or ("Whales" if of_list_id else None),
                        sync_state=state)
        s.add(row)
        await s.flush()
        return int(row.id)


async def _row(lid) -> SmartList:
    async with get_session() as s:
        return await s.get(SmartList, lid)


async def _sync(aid, payload=None):
    return await sls.run(aid, payload or {}, run_id=1)


async def case_first_sync_creates_and_adds():
    aid = "sls_first"
    lid = await _seed(aid)
    fake = _use(FakeOF())
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1, out
    row = await _row(lid)
    assert row.of_list_id == 701 and row.of_list_name == "Whales", row.of_list_id
    assert fake.lists[701] == {1, 2, 3}, fake.lists
    assert ("create_list", "Whales") in fake.calls, fake.calls
    assert row.sync_state == "ok" and row.member_count == 3 and row.synced_at, \
        (row.sync_state, row.member_count)
    assert PURPOSES and set(PURPOSES) == {"not_fan_dm"}, PURPOSES


async def case_diff_removes_after_full_crawl():
    aid = "sls_diff"
    lid = await _seed(aid, of_list_id=800)
    fake = _use(FakeOF(lists={800: {1, 2, 4, 99}}))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert fake.lists[800] == {1, 2, 3}, fake.lists
    removed = {c[2] for c in fake.calls if c[0] == "remove_user_from_list"}
    assert removed == {4, 99}, fake.calls
    assert ("create_list", "Whales") not in fake.calls
    assert (await _row(lid)).member_count == 3


async def case_truncated_crawl_writes_nothing():
    aid = "sls_trunc"
    lid = await _seed(aid, of_list_id=801)
    fake = _use(EndlessOF(lists={801: set()}))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert fake.calls == [], fake.calls
    row = await _row(lid)
    assert row.sync_state == "error" and row.sync_error == "List crawl incomplete (19000-member cap) — nothing synced", row.sync_error


async def case_write_budget_leaves_pending():
    aid = "sls_budget"
    lid = await _seed(aid, of_list_id=802)
    fake = _use(FakeOF(lists={802: {1, 2, 3, 90, 91, 92}}))
    try:
        sls._MAX_WRITES_PER_RUN = 2
        out = await _sync(aid)
        assert out["pending"] == 1 and out["writes"] == 2, out
        assert (await _row(lid)).sync_state == "pending"
        assert len(fake.lists[802] & {90, 91, 92}) == 1, fake.lists
        sls._MAX_WRITES_PER_RUN = 40
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1, out
    assert fake.lists[802] == {1, 2, 3}, fake.lists


async def case_unconfirmed_adds_are_reported():
    aid = "sls_unconf"
    lid = await _seed(aid, of_list_id=803)
    _use(FakeOF(lists={803: set()}, echo=False))
    try:
        await _sync(aid)
    finally:
        _restore()
    row = await _row(lid)
    assert row.member_count == 0, row.member_count
    assert "3 fans could not be added" in (row.sync_error or ""), row.sync_error


async def case_rename_is_reconciled():
    aid = "sls_rename"
    lid = await _seed(aid, of_list_id=804, of_list_name="Old name")
    fake = _use(FakeOF(lists={804: {1, 2, 3}}))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert ("rename_list", 804, "Whales") in fake.calls, fake.calls
    assert (await _row(lid)).of_list_name == "Whales"


async def case_inactive_and_locked_rows_skipped():
    aid = "sls_inactive"
    await _seed(aid, active=False, of_list_id=805)
    fake = _use(FakeOF(lists={805: {77}}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out == {"status": "skipped", "reason": "no_active_lists"}, out
    assert fake.calls == []

    aid = "sls_locked"
    lid = await _seed(aid, of_list_id=806, state="syncing")
    fake = _use(FakeOF(lists={806: set()}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1, out
    assert (await _row(lid)).sync_state == "ok"


async def case_stale_roster_blocks_sub_lists():
    aid = "sls_roster"
    rules = {"rules": [{"field": "status", "op": "==", "value": "active"}]}
    lid = await _seed(aid, rules=rules, of_list_id=807)
    fake = _use(FakeOF(lists={807: {1, 2}}, roster=[]))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert [c for c in fake.calls if c[0] != "create_list"] == [], fake.calls
    row = await _row(lid)
    assert row.sync_state == "error" and "roster unavailable" in row.sync_error, row.sync_error

    now = datetime.utcnow()
    fake = _use(FakeOF(lists={807: {1, 2}}, roster=[
        {"id": 2, "subscribedOnData": {"subscribeAt": (now - timedelta(days=9)).isoformat() + "Z",
                                       "expiredAt": (now + timedelta(days=21)).isoformat() + "Z",
                                       "status": "active"}},
        {"id": 3, "subscribedOnData": {"subscribeAt": (now - timedelta(days=2)).isoformat() + "Z",
                                       "expiredAt": (now + timedelta(days=28)).isoformat() + "Z",
                                       "status": "active"}},
    ]))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert fake.lists[807] == {2, 3}, fake.lists
    async with get_session() as s:
        snap = (await s.execute(select(SubscriberSnapshot.fan_id).where(
            SubscriberSnapshot.account_id == aid))).scalars().all()
    assert sorted(snap) == [2, 3], snap


async def case_empty_fan_table_holds_removals():
    aid = "sls_nofans"
    lid = await _seed(aid, spenders=(), small=(), of_list_id=808)
    fake = _use(FakeOF(lists={808: {1, 2}}))
    try:
        await _sync(aid)
    finally:
        _restore()
    assert fake.lists[808] == {1, 2}, fake.lists
    assert "removals held" in (await _row(lid)).sync_error


async def case_of_list_gone_is_forgotten():
    aid = "sls_gone"
    lid = await _seed(aid, of_list_id=809)
    _use(FakeOF())
    try:
        await _sync(aid)
    finally:
        _restore()
    row = await _row(lid)
    assert row.of_list_id is None and row.sync_state == "error", (row.of_list_id, row.sync_state)
    fake = _use(FakeOF())
    try:
        await _sync(aid)
    finally:
        _restore()
    assert ("create_list", "Whales") in fake.calls, fake.calls


async def case_rename_waits_for_the_crawl():
    aid = "sls_rename_gone"
    lid = await _seed(aid, of_list_id=812, of_list_name="Old name")
    fake = _use(FakeOF())
    try:
        await _sync(aid)
    finally:
        _restore()
    assert not any(c[0] == "rename_list" for c in fake.calls), fake.calls
    assert (await _row(lid)).of_list_id is None


class FlakyDeleteOF(FakeOF):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.fail = True

    def delete_list(self, list_id):
        if self.fail:
            self.calls.append(("delete_list_failed", int(list_id)))
            raise OFAPIError("500", response=type("R", (), {"status_code": 500})())
        return super().delete_list(list_id)


async def case_delete_of_list():
    aid = "sls_delete"
    lid = await _seed(aid, active=False, of_list_id=810, state="deleting")
    other = "sls_delete_other"
    await _seed(other, active=False, of_list_id=813, state="deleting")
    fake = _use(FlakyDeleteOF(lists={810: {1}, 811: {2}, 813: {3}}))
    try:
        await sls.run(aid, {"delete_of_list_id": 811}, run_id=1)
        assert (await _row(lid)) is not None, "a failed delete keeps the tombstone"
        fake.fail = False
        out = await sls.run(aid, {"delete_of_list_id": 811}, run_id=2)
    finally:
        _restore()
    assert out["deleted"] == 1, out
    assert fake.calls == [("delete_list_failed", 810), ("delete_list", 810)], fake.calls
    assert set(fake.lists) == {811, 813}, fake.lists
    assert (await _row(lid)) is None
    assert PURPOSES == ["not_fan_dm", "not_fan_dm"], PURPOSES


class ClearableOF(FakeOF):
    LIST_ADD_BATCH = 500

    def clear_list(self, list_id):
        self.calls.append(("clear_list", int(list_id)))
        self.lists[int(list_id)] = set()
        return {}


class BadIdsOF(ClearableOF):
    def __init__(self, *, bad_ids, **kw):
        super().__init__(**kw)
        self.bad_ids = set(bad_ids)

    def add_users_to_lists(self, users_by_list):
        self.calls.append(("add_users_to_lists", {k: list(v) for k, v in users_by_list.items()}))
        errors = {}
        for lid, ids in users_by_list.items():
            hits = {str(uid): "User not found" for uid in ids if uid in self.bad_ids}
            if hits:
                errors[str(lid)] = hits
        if errors:
            resp = type("R", (), {"status_code": 400, "json": staticmethod(lambda: {"errors": errors})})()
            raise OFAPIError("400 bad user", response=resp)
        out = {}
        for lid, ids in users_by_list.items():
            self.lists.setdefault(int(lid), set()).update(ids)
            out[lid] = list(ids) if self.echo else []
        return out


async def case_small_churn_uses_diff_not_clear():
    aid = "sls_small_churn"
    lid = await _seed(aid, spenders=(1, 2, 3), small=(4,), of_list_id=820)
    fake = _use(ClearableOF(lists={820: {1, 2, 4}}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1, out
    assert fake.lists[820] == {1, 2, 3}, fake.lists
    assert not any(c[0] == "clear_list" for c in fake.calls), fake.calls
    assert ("remove_user_from_list", 820, 4) in fake.calls, fake.calls
    assert (await _row(lid)).member_count == 3


async def case_large_removes_uses_clear_and_chunked_rebuild():
    aid = "sls_clear_rebuild"
    target = tuple(range(1, 601))
    lid = await _seed(aid, spenders=target, small=(), of_list_id=821)
    members = set(range(1, 660))
    fake = _use(ClearableOF(lists={821: members}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1 and out["writes"] == 3, out
    assert fake.lists[821] == set(target)
    assert ("clear_list", 821) in fake.calls, fake.calls
    assert not any(c[0] == "remove_user_from_list" for c in fake.calls), fake.calls
    add_sizes = [len(c[1]["821"]) for c in fake.calls if c[0] == "add_users_to_lists"]
    assert add_sizes == [500, 100], add_sizes
    row = await _row(lid)
    assert row.sync_state == "ok" and row.member_count == 600, (row.sync_state, row.member_count)


async def case_insufficient_budget_refuses_clear_and_diffs():
    aid = "sls_clear_no_budget"
    target = tuple(range(1, 1001))
    lid = await _seed(aid, spenders=target, small=(), of_list_id=822)
    members = set(range(1, 1060))
    fake = _use(ClearableOF(lists={822: members}))
    try:
        sls._MAX_WRITES_PER_RUN = 2
        out = await _sync(aid)
    finally:
        _restore()
    assert out["pending"] == 1 and out["writes"] == 2, out
    assert not any(c[0] == "clear_list" for c in fake.calls), fake.calls
    removed = [c[2] for c in fake.calls if c[0] == "remove_user_from_list"]
    assert len(removed) == 2 and len(fake.lists[822]) == 1057, (removed, len(fake.lists[822]))
    assert (await _row(lid)).sync_state == "pending"


async def case_bad_id_400_strips_and_retries_once():
    aid = "sls_bad_id"
    lid = await _seed(aid, spenders=(1, 2, 3), small=(), of_list_id=823)
    fake = _use(BadIdsOF(bad_ids={2}, lists={823: set()}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["ok"] == 1 and out["writes"] == 2, out
    assert fake.lists[823] == {1, 3}, fake.lists
    add_calls = [c[1]["823"] for c in fake.calls if c[0] == "add_users_to_lists"]
    assert add_calls == [[1, 2, 3], [1, 3]], add_calls
    row = await _row(lid)
    assert row.sync_state == "ok" and row.member_count == 2, (row.sync_state, row.member_count)
    assert "1 fans could not be added" in (row.sync_error or ""), row.sync_error

    aid_all = "sls_bad_id_all"
    lid_all = await _seed(aid_all, spenders=(10, 11), small=(), of_list_id=824)
    fake_all = _use(BadIdsOF(bad_ids={10, 11}, lists={824: set()}))
    try:
        out_all = await _sync(aid_all)
    finally:
        _restore()
    assert out_all["ok"] == 1 and out_all["writes"] == 1, out_all
    assert fake_all.lists[824] == set()
    row_all = await _row(lid_all)
    assert row_all.sync_state == "ok" and row_all.member_count == 0
    assert "2 fans could not be added" in (row_all.sync_error or ""), row_all.sync_error


async def case_fanvue_and_bounded_never_clear_and_respect_cap():
    aid_fv = "sls_fanvue_cap"
    target_fv = tuple(range(1, 151))
    lid_fv = await _seed(aid_fv, spenders=target_fv, small=(), of_list_id=825)
    fake_fv = _use(ClearableOF(lists={825: set(range(1, 160))}))
    try:
        with patch.object(accounts, "get_platform", return_value="fanvue"):
            out_fv = await _sync(aid_fv)
    finally:
        _restore()
    assert out_fv["ok"] == 1, out_fv
    assert not any(c[0] == "clear_list" for c in fake_fv.calls), fake_fv.calls
    assert len([c for c in fake_fv.calls if c[0] == "remove_user_from_list"]) == 9
    assert (await _row(lid_fv)).member_count == 150

    aid_fv_add = "sls_fanvue_chunk"
    await _seed(aid_fv_add, spenders=target_fv, small=(), of_list_id=826)
    fake_fv_add = _use(ClearableOF(lists={826: set()}))
    fake_fv_add.LIST_ADD_BATCH = 100
    try:
        with patch.object(accounts, "get_platform", return_value="fanvue"):
            await _sync(aid_fv_add)
    finally:
        _restore()
    add_sizes = [len(c[1]["826"]) for c in fake_fv_add.calls if c[0] == "add_users_to_lists"]
    assert add_sizes == [100, 50], add_sizes

    aid_fl = "sls_fansly_bounded"
    tag_rules = {"rules": [{"field": "tag", "op": "has", "value": "vip"}]}
    async with get_session() as s:
        s.add(Account(id=aid_fl))
    async with get_session() as s:
        for f in (1, 2, 3):
            s.add(Fan(account_id=aid_fl, fan_id=f, tags=json.dumps(["vip"])))
        row_fl = SmartList(account_id=aid_fl, name="VIPs", rules_json=json.dumps(tag_rules),
                           is_active=True, of_list_id=827, of_list_name="VIPs")
        s.add(row_fl)
        await s.flush()
        lid_fl = int(row_fl.id)

    class BoundedOF(ClearableOF):
        def list_users_in(self, list_id, *, limit=20, offset=0):
            members = sorted(self.lists[int(list_id)])
            return {"list": [{"id": m} for m in members[offset:offset + limit]], "hasMore": False}

    fake_fl = _use(BoundedOF(lists={827: {1, 2, 3, 10, 11, 12, 13, 14}}))
    try:
        with patch.object(accounts, "get_platform", return_value="fansly"):
            out_fl = await _sync(aid_fl)
    finally:
        _restore()
    assert out_fl["ok"] == 1, out_fl
    assert not any(c[0] == "clear_list" for c in fake_fl.calls), fake_fl.calls
    assert {c[2] for c in fake_fl.calls if c[0] == "remove_user_from_list"} == {10, 11, 12, 13, 14}
    assert (await _row(lid_fl)).member_count == 3


async def case_clear_budget_requires_retry_headroom():
    aid = "sls_clear_headroom"
    target = tuple(range(1, 1001))
    lid = await _seed(aid, spenders=target, small=(), of_list_id=828)
    members = set(range(1, 1060))
    fake = _use(BadIdsOF(bad_ids={2}, lists={828: members}))
    try:
        sls._MAX_WRITES_PER_RUN = 4
        out = await _sync(aid)
    finally:
        _restore()
    assert out["pending"] == 1 and out["writes"] == 4, out
    assert not any(c[0] == "clear_list" for c in fake.calls), fake.calls
    assert (await _row(lid)).sync_state == "pending"

    aid_ok = "sls_clear_headroom_ok"
    lid_ok = await _seed(aid_ok, spenders=target, small=(), of_list_id=829)
    fake_ok = _use(BadIdsOF(bad_ids={2}, lists={829: set(range(1, 1060))}))
    try:
        sls._MAX_WRITES_PER_RUN = 5
        out_ok = await _sync(aid_ok)
    finally:
        _restore()
    assert out_ok["ok"] == 1 and out_ok["writes"] == 4, out_ok
    assert ("clear_list", 829) in fake_ok.calls, fake_ok.calls
    assert fake_ok.lists[829] == set(target) - {2}
    row_ok = await _row(lid_ok)
    assert row_ok.sync_state == "ok" and row_ok.member_count == 999


async def case_rate_limit_and_fatal_errors_stop_add_loop():
    class _FailAddOF(ClearableOF):
        def __init__(self, exc, **kw):
            super().__init__(**kw)
            self._exc = exc

        def add_users_to_lists(self, users_by_list):
            self.calls.append(("add_users_to_lists", {k: list(v) for k, v in users_by_list.items()}))
            raise self._exc

    target = tuple(range(1, 601))
    resp429 = type("R", (), {"status_code": 429, "text": "", "headers": {"Retry-After": "1"}})()
    aid_429 = "sls_429_stop"
    lid_429 = await _seed(aid_429, spenders=target, small=(), of_list_id=830)
    fake_429 = _use(_FailAddOF(OFAPIError("429", response=resp429), lists={830: {999}}))
    try:
        out_429 = await _sync(aid_429)
    finally:
        _restore()
    assert out_429["pending"] == 1, out_429
    add_calls = [c for c in fake_429.calls if c[0] == "add_users_to_lists"]
    assert len(add_calls) == 1 and len(add_calls[0][1]["830"]) == 500, add_calls
    assert not any(c[0] == "remove_user_from_list" for c in fake_429.calls), fake_429.calls
    row_429 = await _row(lid_429)
    assert row_429.sync_state == "pending" and "500 list writes failed" in (row_429.sync_error or "")

    resp401 = type("R", (), {"status_code": 401, "text": "Wrong user"})()
    for tag, exc in (
        ("cell_held", CellHeld(type("H", (), {"why": "held"})())),
        ("denied", OFDeniedError("denied")),
        ("dead_session", OFAPIError("401 Wrong user", response=resp401)),
    ):
        aid_f = f"sls_fatal_{tag}"
        lid_f = await _seed(aid_f, spenders=target, small=(), of_list_id=831)
        fake_f = _use(_FailAddOF(exc, lists={831: set()}))
        try:
            out_f = await _sync(aid_f)
        finally:
            _restore()
        assert out_f["error"] == 1, (tag, out_f)
        seen_adds = [c for c in fake_f.calls if c[0] == "add_users_to_lists"]
        assert all(len(c[1]["831"]) == 500 for c in seen_adds), (tag, seen_adds)
        assert (await _row(lid_f)).sync_state == "error"


async def case_non_unlistable_400_marks_failed_pending():
    class _Other400Err(Exception):
        def __init__(self, payload):
            super().__init__("400 other")
            self.response = type("R", (), {"status_code": 400, "json": staticmethod(lambda: payload)})()

    class _Other400OF(ClearableOF):
        def add_users_to_lists(self, users_by_list):
            self.calls.append(("add_users_to_lists", {k: list(v) for k, v in users_by_list.items()}))
            for lid, ids in users_by_list.items():
                if 2 in ids:
                    raise _Other400Err({"errors": {str(lid): {"2": ["Temporarily locked"]}}})
            return super().add_users_to_lists(users_by_list)

    aid = "sls_other_400"
    lid = await _seed(aid, spenders=(1, 2, 3), small=(), of_list_id=832)
    fake = _use(_Other400OF(lists={832: set()}))
    try:
        out = await _sync(aid)
    finally:
        _restore()
    assert out["pending"] == 1 and fake.lists[832] == {1, 3}, (out, fake.lists)
    row = await _row(lid)
    assert row.sync_state == "pending" and row.member_count == 2
    assert "1 list writes failed" in (row.sync_error or ""), row.sync_error


_harness.run(
    case_first_sync_creates_and_adds,
    case_diff_removes_after_full_crawl,
    case_truncated_crawl_writes_nothing,
    case_write_budget_leaves_pending,
    case_unconfirmed_adds_are_reported,
    case_rename_is_reconciled,
    case_inactive_and_locked_rows_skipped,
    case_stale_roster_blocks_sub_lists,
    case_empty_fan_table_holds_removals,
    case_of_list_gone_is_forgotten,
    case_rename_waits_for_the_crawl,
    case_delete_of_list,
    case_small_churn_uses_diff_not_clear,
    case_large_removes_uses_clear_and_chunked_rebuild,
    case_insufficient_budget_refuses_clear_and_diffs,
    case_bad_id_400_strips_and_retries_once,
    case_fanvue_and_bounded_never_clear_and_respect_cap,
    case_clear_budget_requires_retry_headroom,
    case_rate_limit_and_fatal_errors_stop_add_loop,
    case_non_unlistable_400_marks_failed_pending,
)
