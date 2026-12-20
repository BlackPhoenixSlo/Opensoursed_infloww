#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import dataclasses  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import event  # noqa: E402

import accounts  # noqa: E402
import audiences  # noqa: E402
import auto_exclude  # noqa: E402
import automation_executor as ax  # noqa: E402
import mass_excludes  # noqa: E402
import mass_queue_api  # noqa: E402
import ownership  # noqa: E402
import platforms  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
from automations import send_mass_message  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    CatalogItem,
    Chat,
    ContentOffer,
    Fan,
    FunnelAccountMedia,
    MassBroadcastCache,
    MassMessageFunnel,
    MassRun,
    Message,
    VaultSend,
)

NOW = datetime.utcnow()


class FakeOF:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.lists: dict[int, str] = {}
        self.members: dict[int, set[int]] = {}
        self.subs: list[int] = []
        self.follows: list[int] = []
        self.follows_read: str | None = None
        self._next_lid = 8000

    def subscribers(self, type: str = "active", limit: int = 100, offset: int = 0):
        return [{"id": i} for i in self.subs[offset:offset + limit]]

    def following(self, type: str = "active", limit: int = 100, offset: int = 0):
        if self.follows_read == "raise":
            raise RuntimeError("following read failed")
        if self.follows_read == "cut":
            return {"list": [], "hasMore": True}
        return [{"id": i} for i in self.follows[offset:offset + limit]]

    def get_lists(self, limit: int = 100, offset: int = 0):
        items = [{"id": lid, "name": name} for lid, name in self.lists.items()]
        return {"list": items[offset:offset + limit], "hasMore": offset + limit < len(items)}

    def create_list(self, name: str):
        self._next_lid += 1
        lid = self._next_lid
        self.lists[lid] = name
        self.members[lid] = set()
        return {"id": lid, "name": name}

    def list_users_in(self, list_id, *, limit: int = 100, offset: int = 0):
        ids = sorted(self.members.get(int(list_id), set()))
        return [{"id": i} for i in ids[offset:offset + limit]]

    def add_user_to_list(self, list_id, user_id):
        self.members.setdefault(int(list_id), set()).add(int(user_id))

    def remove_user_from_list(self, list_id, user_id):
        self.members.setdefault(int(list_id), set()).discard(int(user_id))

    def add_users_to_list(self, list_id, user_ids):
        self.members.setdefault(int(list_id), set()).update(int(u) for u in user_ids)

    def remove_users_from_list(self, list_id, user_ids):
        self.members.setdefault(int(list_id), set()).difference_update(int(u) for u in user_ids)

    def send_mass_message(self, text, **kw):
        self.sent.append({"text": text, **kw})
        return {"id": 9191}

    def schedule_mass_message(self, text, **kw):
        self.sent.append({"text": text, "scheduled": True, **kw})
        return {"id": 9292}


class _Patch:
    def __init__(self, aid: str, fake: FakeOF):
        self.aid, self.fake = aid, fake

    def __enter__(self):
        async def _open(*_a, **_k):
            return self.aid, None, None

        async def _close(*_a, **_k):
            return None

        self.orig = (
            server._resolve_account_id,
            server._get_client,
            mass_queue_api._open_mass_run,
            mass_queue_api._close_mass_run,
            ax._make_client,
        )
        server._resolve_account_id = lambda _req: self.aid
        server._get_client = lambda: self.fake
        mass_queue_api._open_mass_run = _open
        mass_queue_api._close_mass_run = _close
        ax._make_client = lambda _aid: self.fake
        return self

    def __exit__(self, *_):
        (
            server._resolve_account_id,
            server._get_client,
            mass_queue_api._open_mass_run,
            mass_queue_api._close_mass_run,
            ax._make_client,
        ) = self.orig


async def _seed_viewed_fixture(aid: str, media_id: int) -> None:
    other = f"{aid}_other"
    old = NOW - timedelta(hours=48)
    async with get_session() as s:
        for a in (aid, other):
            if await s.get(Account, a) is None:
                s.add(Account(id=a))
        await s.flush()

        s.add(VaultSend(account_id=aid, fan_id=1, media_id=media_id, price_cents=1500, was_purchased=True))
        s.add(VaultSend(account_id=aid, fan_id=2, media_id=media_id, price_cents=0, was_purchased=None))
        s.add(Message(
            account_id=aid, fan_id=3, message_id=1003, direction="out",
            media_ids=json.dumps([media_id]), media_count=1, price_cents=1000, is_paid=True, created_at=old,
        ))
        cat = CatalogItem(account_id=aid, media_ids=json.dumps([media_id]), price_cents=1200)
        s.add(cat)
        await s.flush()
        s.add(ContentOffer(
            account_id=aid, fan_id=4, item_id=cat.id, price_cents=1200,
            status="delivered", resolved_by="tip",
        ))
        s.add(Message(
            account_id=aid, fan_id=5, message_id=1005, direction="out",
            media_ids=json.dumps([media_id]), media_count=1, price_cents=0, is_paid=None, created_at=old,
        ))

        free_run = MassRun(account_id=aid, queue_id=9001, status="ok", sent_at=old)
        paid_run = MassRun(account_id=aid, queue_id=9002, status="ok", sent_at=old)
        s.add_all([free_run, paid_run])
        await s.flush()
        s.add(MassBroadcastCache(
            account_id=aid, queue_id=9001, is_free=True, is_canceled=False,
            media_json=json.dumps([{"id": media_id}]),
        ))
        s.add(MassBroadcastCache(
            account_id=aid, queue_id=9002, is_free=False, is_canceled=False,
            media_json=json.dumps([media_id]),
        ))
        s.add(Message(
            account_id=aid, fan_id=6, message_id=1006, direction="out", mass_run_id=free_run.id,
            media_ids="[]", media_count=0, price_cents=0, is_paid=None, created_at=old,
        ))
        s.add(Message(
            account_id=aid, fan_id=7, message_id=1007, direction="out", mass_run_id=paid_run.id,
            media_ids="[]", media_count=0, price_cents=900, is_paid=True, created_at=old,
        ))

        s.add(VaultSend(account_id=aid, fan_id=8, media_id=media_id, price_cents=1500, was_purchased=False))
        s.add(Message(
            account_id=aid, fan_id=9, message_id=1009, direction="out",
            media_ids=json.dumps([media_id]), media_count=1, price_cents=1500, is_paid=False, created_at=old,
        ))
        s.add(Message(
            account_id=aid, fan_id=10, message_id=1010, direction="out", mass_run_id=paid_run.id,
            media_ids="[]", media_count=0, price_cents=900, is_paid=False, created_at=old,
        ))
        s.add(VaultSend(account_id=aid, fan_id=11, media_id=99999, price_cents=0, was_purchased=None))
        s.add(Message(
            account_id=other, fan_id=12, message_id=1012, direction="out",
            media_ids=json.dumps([media_id]), media_count=1, price_cents=0, is_paid=None, created_at=old,
        ))
        s.add(Message(
            account_id=aid, fan_id=13, message_id=1013, direction="out",
            media_ids=json.dumps([media_id]), media_count=1, price_cents=0, is_paid=None,
            is_unsent=True, created_at=old,
        ))


async def case_vault_media_ids_extracts_positive_ints_only():
    got = mass_excludes.vault_media_ids([
        101, True, False, 0, -5, "101", "303", {"processId": "p1"}, {"id": 202},
        {"id": True}, {"id": 0}, {"id": -3}, {"id": "notint"}, {"id": "404"}, 101,
    ])
    assert got == [101, 202], got
    assert mass_excludes.vault_media_ids([]) == []
    assert mass_excludes.vault_media_ids(None) == []
    for bad in ([True], [False], [0], [-1], ["0"], ["-1"], ["abc"]):
        try:
            mass_queue_api._MassScheduleBody(text="x", user_ids=[1], media_files=bad)
        except ValidationError:
            pass
        else:
            raise AssertionError(f"expected ValidationError for media_files={bad!r}")
    coerced = mass_queue_api._MassScheduleBody(text="x", user_ids=[1], media_files=["101", {"processId": "p1"}])
    assert coerced.media_files == [101, {"processId": "p1"}], coerced.media_files


async def case_viewed_media_sources_and_unpaid_ppv_untouched():
    aid = "acc_vm_sources"
    await _seed_viewed_fixture(aid, 501)
    got = await mass_excludes.viewed_media_fan_ids(aid, [501])
    assert got == {1, 2, 3, 4, 5, 6, 7}, got

    scoped = await mass_excludes.viewed_media_fan_ids(aid, [501], fan_ids=[2, 5, 8, 9, 10, 11])
    assert scoped == {2, 5}, scoped

    assert await mass_excludes.viewed_media_fan_ids(aid, []) == set()
    assert await mass_excludes.viewed_media_fan_ids(aid, [{"processId": "fresh"}, True, 0]) == set()


async def case_resolve_mass_audience_scopes_owners_of_media():
    aid = "acc_vm_scope"
    await _seed_viewed_fixture(aid, 502)
    seen_fan_ids: list[object] = []
    real_owners = ownership.owners_of_media

    async def spy_owners(account_id, media_ids, *, fan_ids=None):
        seen_fan_ids.append(None if fan_ids is None else sorted(fan_ids))
        return await real_owners(account_id, media_ids, fan_ids=fan_ids)

    with patch.object(ownership, "owners_of_media", spy_owners):
        res_concrete = await audiences.resolve_mass_audience(
            aid,
            included_users=[1, 5, 8, 11],
            exclude_viewed_media_ids=[502],
            exclude_pending_sends=False,
        )
        res_open = await audiences.resolve_mass_audience(
            aid,
            included_users=[8, 11],
            exclude_viewed_media_ids=[502],
            open_audience=True,
            exclude_pending_sends=False,
        )
        res_empty_closed = await audiences.resolve_mass_audience(
            aid,
            included_users=[],
            exclude_viewed_media_ids=[502],
            open_audience=False,
            exclude_pending_sends=False,
        )

    assert res_concrete["included_users"] == [8, 11], res_concrete
    assert seen_fan_ids == [[1, 5, 8, 11], None], seen_fan_ids
    assert {1, 2, 3, 4, 5, 6, 7}.issubset(set(res_open["excluded_users"])), res_open
    assert res_empty_closed["included_users"] == [], res_empty_closed
    assert res_empty_closed["excluded_users"] == [], res_empty_closed


async def case_mass_queue_api_excludes_viewed_media():
    aid = "acc_vm_queue"
    await _seed_viewed_fixture(aid, 503)

    fake = FakeOF()
    with _Patch(aid, fake):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="check this",
                user_ids=[1, 2, 5, 6, 8, 9, 10, 11],
                media_files=[503, {"processId": "upload-1"}],
                exclude_viewed_media=True,
            ),
        )
    (sent,) = fake.sent
    assert sent["included_users"] == [8, 9, 10, 11], sent

    fake_str = FakeOF()
    with _Patch(aid, fake_str):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="check numeric string",
                user_ids=[1, 2, 5, 6, 8, 9, 10, 11],
                media_files=["503"],
                exclude_viewed_media=True,
            ),
        )
    assert fake_str.sent[0]["included_users"] == [8, 9, 10, 11], fake_str.sent

    fake_off = FakeOF()
    with _Patch(aid, fake_off):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="check this off",
                user_ids=[1, 2, 8, 11],
                media_files=[503],
                exclude_viewed_media=False,
            ),
        )
    assert fake_off.sent[0]["included_users"] == [1, 2, 8, 11], fake_off.sent

    fake_claim = FakeOF()
    with _Patch(aid, fake_claim):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="claim only",
                user_ids=[1, 2, 8, 11],
                media_files=[{"processId": "upload-only"}],
                exclude_viewed_media=True,
            ),
        )
    assert fake_claim.sent[0]["included_users"] == [1, 2, 8, 11], fake_claim.sent

    fake_list = FakeOF()
    with _Patch(aid, fake_list):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="list blast",
                user_lists=["fans"],
                media_files=[503],
                exclude_viewed_media=True,
            ),
        )
    (sent_list,) = fake_list.sent
    assert set(sent_list["excluded_users"]) == {1, 2, 3, 4, 5, 6, 7}, sent_list
    assert len(sent_list["excluded_user_lists"]) == 1, sent_list
    auto_lid = int(sent_list["excluded_user_lists"][0])
    assert fake_list.members[auto_lid] == {1, 2, 3, 4, 5, 6, 7}, fake_list.members


async def case_send_mass_message_automation_excludes_viewed_and_opener_media():
    aid = "acc_vm_auto"
    await _seed_viewed_fixture(aid, 504)
    async with get_session() as s:
        fn = MassMessageFunnel(name="vm_opener_funnel", opening_message="hey opener", steps_json="[]")
        s.add(fn)
        await s.flush()
        funnel_id = int(fn.id)
        s.add(FunnelAccountMedia(
            funnel_id=funnel_id, account_id=aid, opening_media_ids=json.dumps([504]),
        ))

    async def no_gate(_aid, _payload):
        return None

    fake = FakeOF()
    with patch.object(send_mass_message, "mass_gate", no_gate), \
            patch.object(ax, "_make_client", lambda _a: fake):
        r1 = await send_mass_message._run(aid, {
            "text": "auto blast",
            "fan_ids": [1, 5, 6, 8, 11],
            "media_files": [504],
            "exclude_viewed_media": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r2 = await send_mass_message._run(aid, {
            "funnel_id": funnel_id,
            "fan_ids": [1, 5, 8, 11],
            "exclude_viewed_media": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r3 = await send_mass_message._run(aid, {
            "text": "auto blast off",
            "fan_ids": [1, 5, 8, 11],
            "media_files": [504],
            "exclude_viewed_media": False,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r4 = await send_mass_message._run(aid, {
            "text": "auto blast str",
            "fan_ids": [1, 5, 6, 8, 11],
            "media_files": ["504"],
            "exclude_viewed_media": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)

    assert r1["would_send"] == [8, 11], r1
    assert r2["would_send"] == [8, 11], r2
    assert r3["would_send"] == [1, 5, 8, 11], r3
    assert r4["would_send"] == [8, 11], r4


async def case_viewed_media_mass_edge_cases():
    aid = "acc_vm_edges"
    mid, locked_mid, super_mid = 601, 602, 1601
    old = NOW - timedelta(hours=48)
    async with get_session() as s:
        s.add(Account(id=aid))
        await s.flush()

        canceled_paid = MassRun(account_id=aid, queue_id=9101, status="ok", sent_at=old)
        canceled_free = MassRun(account_id=aid, queue_id=9102, status="ok", sent_at=old)
        funnel_paid = MassRun(account_id=aid, queue_id=9103, status="ok", sent_at=old)
        defaulted_free = MassRun(account_id=aid, queue_id=9104, status="ok", sent_at=old)
        preview_ppv = MassRun(account_id=aid, queue_id=9105, status="ok", sent_at=old)
        s.add_all([canceled_paid, canceled_free, funnel_paid, defaulted_free, preview_ppv])
        await s.flush()

        s.add_all([
            MassBroadcastCache(
                account_id=aid, queue_id=9101, is_free=False, is_canceled=True,
                media_json=json.dumps([mid]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9102, is_free=True, is_canceled=True,
                media_json=json.dumps([mid]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9103, is_free=False, is_canceled=False,
                media_json=json.dumps([mid]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9104, is_free=True, is_canceled=False,
                media_json=json.dumps([mid]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9105, is_free=False, is_canceled=False,
                media_json=json.dumps([mid, locked_mid]), previews_json=json.dumps([mid]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9106, is_free=True, is_canceled=False,
                media_json=json.dumps([{"id": mid}]),
            ),
            MassBroadcastCache(
                account_id=aid, queue_id=9107, is_free=False, is_canceled=False,
                media_json=json.dumps([mid]),
            ),
        ])

        s.add_all([
            Message(
                account_id=aid, fan_id=101, message_id=2101, direction="out",
                mass_run_id=canceled_paid.id, media_ids="[]", price_cents=1500,
                is_paid=True, purchased_at=old, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=102, message_id=2102, direction="out",
                mass_run_id=canceled_paid.id, media_ids="[]", price_cents=1500,
                is_paid=False, is_unsent=True, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=103, message_id=2103, direction="out",
                mass_run_id=canceled_free.id, media_ids="[]", price_cents=0,
                is_paid=None, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=104, message_id=2104, direction="out",
                mass_run_id=funnel_paid.id, funnel_step=None, media_ids="[]",
                price_cents=1500, is_paid=False, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=104, message_id=2105, direction="out",
                mass_run_id=funnel_paid.id, funnel_step=1, media_ids="[]",
                price_cents=1200, is_paid=True, purchased_at=old, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=105, message_id=2106, direction="out",
                mass_run_id=defaulted_free.id, media_ids="[]", price_cents=1500,
                is_paid=False, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=106, message_id=2107, direction="out",
                mass_run_id=defaulted_free.id, media_ids="[]", price_cents=1500,
                is_paid=True, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=107, message_id=2108, direction="out",
                mass_run_id=preview_ppv.id, media_ids="[]", price_cents=1500,
                is_paid=False, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=108, message_id=2109, direction="out",
                mass_run_id=None, raw_json=json.dumps({"queueId": 9106}),
                media_ids="[]", price_cents=0, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=109, message_id=2110, direction="out",
                mass_run_id=None, raw_json=json.dumps({"queueId": 9107}),
                media_ids="[]", price_cents=1500, is_paid=True, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=110, message_id=2111, direction="out",
                mass_run_id=None, raw_json=json.dumps({"queueId": 9107}),
                media_ids="[]", price_cents=1500, is_paid=False, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=111, message_id=2112, direction="out",
                media_ids=json.dumps([super_mid]), media_count=1, price_cents=0, created_at=old,
            ),
            Message(
                account_id=aid, fan_id=112, message_id=2113, direction="out",
                media_ids=json.dumps([mid]), media_count=1, price_cents=1500,
                is_paid=False, purchased_at=old, is_unsent=True, created_at=old,
            ),
        ])

    sqls: list[str] = []
    queue_plans: list[list[str]] = []
    eng = engine.sync_engine
    con = sqlite3.connect(eng.url.database)
    con.execute("PRAGMA analysis_limit=400")
    con.execute("PRAGMA optimize=0x10002")
    con.commit()

    def _on_sql(_conn, _cursor, stmt, params, *_a):
        sqls.append(stmt)
        if "queueId" in stmt:
            queue_plans.append([r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {stmt}", params).fetchall()])

    event.listen(eng, "before_cursor_execute", _on_sql)
    try:
        got_mid = await mass_excludes.viewed_media_fan_ids(aid, [mid])
    finally:
        event.remove(eng, "before_cursor_execute", _on_sql)
        con.close()

    assert got_mid == {101, 106, 107, 108, 109, 112}, got_mid
    assert any("messages.media_ids LIKE" in q for q in sqls), sqls
    assert any("mass_broadcast_cache.media_json LIKE" in q for q in sqls), sqls
    assert any("ix_messages_queue_paid" in line for plan in queue_plans for line in plan), queue_plans
    assert any("ix_messages_queue_unsent" in line for plan in queue_plans for line in plan), queue_plans

    got_locked = await mass_excludes.viewed_media_fan_ids(aid, [locked_mid])
    assert got_locked == set(), got_locked


async def case_send_mass_message_filters_same_media_as_sent():
    aid = "acc_vm_auto_match"
    old = NOW - timedelta(hours=48)
    async with get_session() as s:
        s.add(Account(id=aid))
        await s.flush()
        s.add(VaultSend(account_id=aid, fan_id=201, media_id=501, price_cents=0, was_purchased=None))
        s.add(VaultSend(account_id=aid, fan_id=202, media_id=678, price_cents=0, was_purchased=None))
        fn = MassMessageFunnel(name="vm_match_funnel", opening_message="hey match", steps_json="[]")
        s.add(fn)
        await s.flush()
        funnel_id = int(fn.id)
        s.add(FunnelAccountMedia(
            funnel_id=funnel_id, account_id=aid, opening_media_ids=json.dumps([678]),
        ))

    async def no_gate(_aid, _payload):
        return None

    fake = FakeOF()
    with patch.object(send_mass_message, "mass_gate", no_gate), \
            patch.object(ax, "_make_client", lambda _a: fake):
        res = await send_mass_message._run(aid, {
            "funnel_id": funnel_id,
            "fan_ids": [201, 202, 203],
            "media_files": [{"id": 501}],
            "exclude_viewed_media": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        res_bool = await send_mass_message._run(aid, {
            "funnel_id": funnel_id,
            "fan_ids": [201, 202, 203],
            "media_files": [True],
            "exclude_viewed_media": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)

    assert res["would_send"] == [201, 203], res
    assert res_bool["would_send"] == [201, 203], res_bool


async def _seed_unread_fixture(aid: str) -> None:
    other = f"{aid}_other"
    async with get_session() as s:
        for a in (aid, other):
            if await s.get(Account, a) is None:
                s.add(Account(id=a))
        await s.flush()
        s.add_all([
            Chat(account_id=aid, fan_id=1, unread_count=3),
            Chat(account_id=aid, fan_id=2, unread_count=1),
            Chat(account_id=aid, fan_id=3, unread_count=0),
            Chat(account_id=other, fan_id=5, unread_count=7),
            Chat(account_id=aid, fan_id=6, unread_count=0),
            Chat(account_id=other, fan_id=6, unread_count=4),
        ])


async def case_unread_chat_db_fan_ids_filters_by_account_and_scope():
    aid = "acc_unr_sources"
    await _seed_unread_fixture(aid)

    plans: list[list[str]] = []
    eng = engine.sync_engine
    con = sqlite3.connect(eng.url.database)

    def _on_sql(_conn, _cursor, stmt, params, *_a):
        if "chats" in stmt:
            plans.append([r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {stmt}", params).fetchall()])

    event.listen(eng, "before_cursor_execute", _on_sql)
    try:
        got_all = await mass_excludes.unread_chat_db_fan_ids(aid)
        got_scoped = await mass_excludes.unread_chat_db_fan_ids(aid, fan_ids=[2, 3, 4, 5, 6])
        got_empty = await mass_excludes.unread_chat_db_fan_ids(aid, fan_ids=[])
    finally:
        event.remove(eng, "before_cursor_execute", _on_sql)
        con.close()

    assert got_all == {1, 2}, got_all
    assert got_scoped == {2}, got_scoped
    assert got_empty == set(), got_empty
    assert len(plans) == 2, plans
    assert all(any("SEARCH chats USING" in line for line in plan) for plan in plans), plans


async def case_resolve_mass_audience_exclude_unread_scoping_and_no_of_call():
    aid = "acc_unr_scope"
    await _seed_unread_fixture(aid)
    seen_fan_ids: list[object] = []
    real_unread = mass_excludes.unread_chat_db_fan_ids

    async def spy_unread(account_id, *, fan_ids=None):
        seen_fan_ids.append(None if fan_ids is None else sorted(fan_ids))
        return await real_unread(account_id, fan_ids=fan_ids)

    class _NoOFUnread:
        def unread_chat_fan_ids(self, **_kw):
            raise AssertionError("exclude_unread must not call OF unread_chat_fan_ids")

    with patch.object(mass_excludes, "unread_chat_db_fan_ids", spy_unread):
        res_concrete = await audiences.resolve_mass_audience(
            aid,
            included_users=[1, 3, 4, 5, 6],
            exclude_unread=True,
            exclude_pending_sends=False,
            client=_NoOFUnread(),
        )
        res_open = await audiences.resolve_mass_audience(
            aid,
            included_users=[3, 4],
            exclude_unread=True,
            open_audience=True,
            exclude_pending_sends=False,
            client=_NoOFUnread(),
        )
        res_empty_closed = await audiences.resolve_mass_audience(
            aid,
            included_users=[],
            exclude_unread=True,
            open_audience=False,
            exclude_pending_sends=False,
            client=_NoOFUnread(),
        )
        res_off = await audiences.resolve_mass_audience(
            aid,
            included_users=[1, 3, 4],
            exclude_unread=False,
            exclude_pending_sends=False,
            client=_NoOFUnread(),
        )

    assert res_concrete["included_users"] == [3, 4, 5, 6], res_concrete
    assert seen_fan_ids == [[1, 3, 4, 5, 6], None], seen_fan_ids
    assert {1, 2}.issubset(set(res_open["excluded_users"])), res_open
    assert res_empty_closed["included_users"] == [], res_empty_closed
    assert res_empty_closed["excluded_users"] == [], res_empty_closed
    assert res_off["included_users"] == [1, 3, 4], res_off


async def case_mass_queue_api_excludes_unread():
    aid = "acc_unr_queue"
    await _seed_unread_fixture(aid)

    fake = FakeOF()
    with _Patch(aid, fake):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="unread exclude on",
                user_ids=[1, 2, 3, 4, 5, 6],
                exclude_unread=True,
            ),
        )
    assert fake.sent[0]["included_users"] == [3, 4, 5, 6], fake.sent

    fake_off = FakeOF()
    with _Patch(aid, fake_off):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="unread exclude off",
                user_ids=[1, 2, 3, 4, 5, 6],
                exclude_unread=False,
            ),
        )
    assert fake_off.sent[0]["included_users"] == [1, 2, 3, 4, 5, 6], fake_off.sent

    fake_list = FakeOF()
    with _Patch(aid, fake_list):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="unread exclude list",
                user_lists=["fans"],
                exclude_unread=True,
            ),
        )
    (sent_list,) = fake_list.sent
    assert set(sent_list["excluded_users"]) == {1, 2}, sent_list
    assert len(sent_list["excluded_user_lists"]) == 1, sent_list
    auto_lid = int(sent_list["excluded_user_lists"][0])
    assert fake_list.members[auto_lid] == {1, 2}, fake_list.members

    fake_empty = FakeOF()
    with _Patch(aid, fake_empty):
        try:
            await mass_queue_api.of_send_or_schedule_mass(
                None,
                mass_queue_api._MassScheduleBody(
                    text="only unread fan",
                    user_ids=[1],
                    exclude_unread=True,
                ),
            )
            raise AssertionError("expected 422 when sole unread recipient is excluded")
        except HTTPException as exc:
            assert exc.status_code == 422, exc.status_code
            assert "excluded" in exc.detail and "nothing was sent" in exc.detail, exc.detail
    assert fake_empty.sent == [], fake_empty.sent


async def case_mass_queue_digest_omits_false_exclude_flags():
    aid = "acc_unr_digest"
    seen: list[str] = []

    def fake_begin(_platform, _aid, _op, _kind, _target, dig, **_kw):
        seen.append(dig)
        return send_ops.Sent({"id": 1}, True)

    req = SimpleNamespace(headers={})
    omitted = mass_queue_api._MassScheduleBody.model_validate({"text": "hi", "user_ids": [3]})
    explicit_false = mass_queue_api._MassScheduleBody(
        text="hi", user_ids=[3], exclude_viewed_media=False, exclude_unread=False, exclude_creators=False,
    )
    viewed_on = mass_queue_api._MassScheduleBody(
        text="hi", user_ids=[3], exclude_viewed_media=True,
    )
    unread_on = mass_queue_api._MassScheduleBody(
        text="hi", user_ids=[3], exclude_unread=True,
    )
    creators_on = mass_queue_api._MassScheduleBody(
        text="hi", user_ids=[3], exclude_creators=True,
    )
    legacy_payload = {
        k: v for k, v in omitted.model_dump().items()
        if k not in ("exclude_viewed_media", "exclude_unread", "exclude_creators")
    }
    legacy_digest = send_ops.digest(legacy_payload)

    fake = FakeOF()
    with _Patch(aid, fake), \
            patch.object(accounts, "get_platform", return_value="onlyfans"), \
            patch.object(send_ops, "anchor", return_value="op-anchor"), \
            patch.object(send_ops, "begin", fake_begin):
        for body in (omitted, explicit_false, viewed_on, unread_on, creators_on):
            await mass_queue_api.of_send_or_schedule_mass(req, body)

    d_omitted, d_false, d_viewed, d_unread, d_creators = seen
    assert d_omitted == legacy_digest, (d_omitted, legacy_digest)
    assert d_false == legacy_digest, (d_false, legacy_digest)
    assert d_viewed != legacy_digest, d_viewed
    assert d_unread != legacy_digest, d_unread
    assert d_creators != legacy_digest, d_creators
    assert len({d_viewed, d_unread, d_creators}) == 3, (d_viewed, d_unread, d_creators)


async def case_send_mass_message_automation_excludes_unread():
    aid = "acc_unr_auto"
    await _seed_unread_fixture(aid)

    async def no_gate(_aid, _payload):
        return None

    fake = FakeOF()
    with patch.object(send_mass_message, "mass_gate", no_gate), \
            patch.object(ax, "_make_client", lambda _a: fake):
        r_on = await send_mass_message._run(aid, {
            "text": "auto unread on",
            "fan_ids": [1, 2, 3, 4, 5, 6],
            "exclude_unread": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r_off = await send_mass_message._run(aid, {
            "text": "auto unread off",
            "fan_ids": [1, 2, 3, 4, 5, 6],
            "exclude_unread": False,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r_list = await send_mass_message._run(aid, {
            "text": "auto unread list",
            "user_lists": ["fans"],
            "exclude_unread": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": False,
        }, run_id=0)

    assert r_on["would_send"] == [3, 4, 5, 6], r_on
    assert r_off["would_send"] == [1, 2, 3, 4, 5, 6], r_off
    assert r_list.get("status") != "skipped", r_list
    (sent_list,) = fake.sent
    assert set(sent_list["excluded_users"]) == {1, 2}, sent_list
    auto_lid = int(sent_list["excluded_user_lists"][0])
    assert fake.members[auto_lid] == {1, 2}, fake.members


async def _seed_creators_fixture(aid: str) -> None:
    other = f"{aid}_other"
    async with get_session() as s:
        for a in (aid, other):
            if await s.get(Account, a) is None:
                s.add(Account(id=a))
        await s.flush()
        s.add_all([
            Fan(account_id=aid, fan_id=1, source="fan", is_performer=True),
            Fan(account_id=aid, fan_id=2, source="creator_we_follow", is_performer=False),
            Fan(account_id=aid, fan_id=3, source="fan", is_performer=False),
            Fan(account_id=other, fan_id=5, source="fan", is_performer=True),
            Fan(account_id=aid, fan_id=6, source="fan", is_performer=False),
            Fan(account_id=other, fan_id=6, source="creator_we_follow", is_performer=True),
        ])


async def case_creator_fan_ids_filters_by_account_and_scope():
    aid = "acc_cr_sources"
    await _seed_creators_fixture(aid)

    plans: list[list[str]] = []
    eng = engine.sync_engine
    con = sqlite3.connect(eng.url.database)

    def _on_sql(_conn, _cursor, stmt, params, *_a):
        if "fans" in stmt:
            plans.append([r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {stmt}", params).fetchall()])

    event.listen(eng, "before_cursor_execute", _on_sql)
    try:
        got_all = await mass_excludes.creator_fan_ids(aid)
        got_scoped = await mass_excludes.creator_fan_ids(aid, fan_ids=[2, 3, 4, 5, 6])
        got_empty = await mass_excludes.creator_fan_ids(aid, fan_ids=[])
    finally:
        event.remove(eng, "before_cursor_execute", _on_sql)
        con.close()

    assert got_all == {1, 2}, got_all
    assert got_scoped == {2}, got_scoped
    assert got_empty == set(), got_empty
    assert len(plans) == 2, plans
    assert any("ix_fans_is_performer" in line for line in plans[0]), plans[0]
    assert all(any("SEARCH fans USING" in line for line in plan) for plan in plans), plans


async def case_resolve_mass_audience_exclude_creators_scoping():
    aid = "acc_cr_scope"
    await _seed_creators_fixture(aid)
    seen_fan_ids: list[object] = []
    real_creators = mass_excludes.creator_fan_ids

    async def spy_creators(account_id, *, fan_ids=None):
        seen_fan_ids.append(None if fan_ids is None else sorted(fan_ids))
        return await real_creators(account_id, fan_ids=fan_ids)

    with patch.object(mass_excludes, "creator_fan_ids", spy_creators):
        res_concrete = await audiences.resolve_mass_audience(
            aid,
            included_users=[1, 3, 4, 5, 6],
            exclude_creators=True,
            exclude_pending_sends=False,
        )
        res_open = await audiences.resolve_mass_audience(
            aid,
            included_users=[3, 4],
            exclude_creators=True,
            open_audience=True,
            exclude_pending_sends=False,
        )
        res_empty_closed = await audiences.resolve_mass_audience(
            aid,
            included_users=[],
            exclude_creators=True,
            open_audience=False,
            exclude_pending_sends=False,
        )
        res_off = await audiences.resolve_mass_audience(
            aid,
            included_users=[1, 2, 3, 4],
            exclude_creators=False,
            exclude_pending_sends=False,
        )

    assert res_concrete["included_users"] == [3, 4, 5, 6], res_concrete
    assert seen_fan_ids == [[1, 3, 4, 5, 6], None], seen_fan_ids
    assert {1, 2}.issubset(set(res_open["excluded_users"])), res_open
    assert res_empty_closed["included_users"] == [], res_empty_closed
    assert res_empty_closed["excluded_users"] == [], res_empty_closed
    assert res_off["included_users"] == [1, 2, 3, 4], res_off


async def case_resolve_mass_audience_online_roster_excludes_performers():
    aid = "acc_cr_online_roster"
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        await s.flush()
        s.add_all([
            Fan(account_id=aid, fan_id=11, source="fan", is_performer=False, lifetime_spend_cents=2000),
            Fan(account_id=aid, fan_id=12, source="fan", is_performer=False, lifetime_spend_cents=2000),
        ])

    class _RosterClient:
        def iter_online_subscribers(self, *, max_fans: int = 1000):
            return [
                {"id": 11, "isPerformer": True, "subscribedOnData": {"subscribeAt": "2026-01-01T00:00:00Z"}},
                {"id": 12, "isPerformer": False, "subscribedOnData": {"subscribeAt": "2026-01-01T00:00:00Z"}},
                {"id": 13, "isPerformer": True, "subscribedOnData": {"subscribeAt": "2026-01-01T00:00:00Z"}},
            ]

    res = await audiences.resolve_mass_audience(
        aid,
        user_lists=["fans"],
        subscribed_over_days=1,
        online_now=True,
        exclude_creators=True,
        exclude_pending_sends=False,
        client=_RosterClient(),
    )
    assert res["included_users"] == [12], res
    assert {11, 13}.issubset(set(res["excluded_users"])), res


async def case_resolve_mass_audience_non_online_threshold_excludes_fresh_performers():
    aid = "acc_cr_non_online_threshold"
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        await s.flush()
        s.add_all([
            Fan(account_id=aid, fan_id=21, source="fan", is_performer=False, lifetime_spend_cents=2000),
            Fan(account_id=aid, fan_id=22, source="fan", is_performer=False, lifetime_spend_cents=2000),
            Fan(account_id=aid, fan_id=23, source="fan", is_performer=False, lifetime_spend_cents=2000),
        ])

    class _SubClient:
        def subscribers(self, *, type: str = "active", limit: int = 50, offset: int = 0):
            rows = [
                {"id": 21, "isPerformer": True},
                {"id": 22, "isPerformer": False},
                {"id": 23, "isPerformer": True},
            ]
            chunk = rows[offset:offset + limit]
            return {"list": chunk, "hasMore": offset + len(chunk) < len(rows)}

    res_on = await audiences.resolve_mass_audience(
        aid,
        user_lists=["fans"],
        min_spent_cents=500,
        online_now=False,
        exclude_creators=True,
        exclude_pending_sends=False,
        client=_SubClient(),
    )
    assert res_on["included_users"] == [22], res_on
    assert {21, 23}.issubset(set(res_on["excluded_users"])), res_on

    res_off = await audiences.resolve_mass_audience(
        aid,
        user_lists=["fans"],
        min_spent_cents=500,
        online_now=False,
        exclude_creators=False,
        exclude_pending_sends=False,
        client=_SubClient(),
    )
    assert res_off["included_users"] == [21, 22, 23], res_off


async def case_mass_queue_api_excludes_creators():
    aid = "acc_cr_queue"
    await _seed_creators_fixture(aid)

    fake = FakeOF()
    with _Patch(aid, fake):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="creators exclude on",
                user_ids=[1, 2, 3, 4, 5, 6],
                exclude_creators=True,
            ),
        )
    assert fake.sent[0]["included_users"] == [3, 4, 5, 6], fake.sent

    fake_off = FakeOF()
    with _Patch(aid, fake_off):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="creators exclude off",
                user_ids=[1, 2, 3, 4, 5, 6],
                exclude_creators=False,
            ),
        )
    assert fake_off.sent[0]["included_users"] == [1, 2, 3, 4, 5, 6], fake_off.sent

    fake_list = FakeOF()
    with _Patch(aid, fake_list):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="creators exclude list",
                user_lists=["fans"],
                exclude_creators=True,
            ),
        )
    (sent_list,) = fake_list.sent
    assert set(sent_list["excluded_users"]) == {1, 2}, sent_list
    assert len(sent_list["excluded_user_lists"]) == 1, sent_list
    auto_lid = int(sent_list["excluded_user_lists"][0])
    assert fake_list.members[auto_lid] == {1, 2}, fake_list.members

    fake_empty = FakeOF()
    with _Patch(aid, fake_empty):
        try:
            await mass_queue_api.of_send_or_schedule_mass(
                None,
                mass_queue_api._MassScheduleBody(
                    text="only creator",
                    user_ids=[1],
                    exclude_creators=True,
                ),
            )
            raise AssertionError("expected 422 when sole creator recipient is excluded")
        except HTTPException as exc:
            assert exc.status_code == 422, exc.status_code
            assert "excluded" in exc.detail and "nothing was sent" in exc.detail, exc.detail
    assert fake_empty.sent == [], fake_empty.sent


async def case_send_mass_message_automation_excludes_creators():
    aid = "acc_cr_auto"
    await _seed_creators_fixture(aid)

    async def no_gate(_aid, _payload):
        return None

    fake = FakeOF()
    with patch.object(send_mass_message, "mass_gate", no_gate), \
            patch.object(ax, "_make_client", lambda _a: fake):
        r_on = await send_mass_message._run(aid, {
            "text": "auto creators on",
            "fan_ids": [1, 2, 3, 4, 5, 6],
            "exclude_creators": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r_off = await send_mass_message._run(aid, {
            "text": "auto creators off",
            "fan_ids": [1, 2, 3, 4, 5, 6],
            "exclude_creators": False,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": True,
        }, run_id=0)
        r_list = await send_mass_message._run(aid, {
            "text": "auto creators list",
            "user_lists": ["fans"],
            "exclude_creators": True,
            "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0,
            "dry_run": False,
        }, run_id=0)

    assert r_on["would_send"] == [3, 4, 5, 6], r_on
    assert r_off["would_send"] == [1, 2, 3, 4, 5, 6], r_off
    assert r_list.get("status") != "skipped", r_list
    (sent_list,) = fake.sent
    assert set(sent_list["excluded_users"]) == {1, 2}, sent_list
    auto_lid = int(sent_list["excluded_user_lists"][0])
    assert fake.members[auto_lid] == {1, 2}, fake.members


_EXCLUDE_FLAGS = ("exclude_viewed_media", "exclude_unread", "exclude_creators")
_NO_ONLINE = dataclasses.replace(platforms.ONLYFANS, lacks=platforms.ONLYFANS.lacks | {platforms.Lack.ONLINE_SUBSCRIBERS})


async def case_exclude_flags_refused_without_online_subscribers_before_any_send():
    assert all(platforms.Lack.ONLINE_SUBSCRIBERS in p.lacks
               for p in (platforms.FANSLY, platforms.FANVUE, platforms.PRIVACY))
    assert platforms.Lack.ONLINE_SUBSCRIBERS not in platforms.ONLYFANS.lacks
    aid = "acc_cr_lacks"
    await _seed_creators_fixture(aid)
    reason = platforms.lack_reason(platforms.Lack.ONLINE_SUBSCRIBERS)
    for flag in _EXCLUDE_FLAGS:
        fake = FakeOF()
        with _Patch(aid, fake), patch.object(platforms, "for_account", lambda _a: _NO_ONLINE):
            try:
                await mass_queue_api.of_send_or_schedule_mass(None, mass_queue_api._MassScheduleBody(
                    text=f"queue {flag}", user_ids=[1, 2, 3], media_files=[7], **{flag: True}))
                raise AssertionError(f"expected 501 for {flag}")
            except HTTPException as exc:
                assert exc.status_code == 501 and "Exclude" in str(exc.detail), (flag, exc.detail)
            got = await send_mass_message._run(aid, {
                "text": f"auto {flag}", "fan_ids": [1, 2, 3], "media_files": [7], flag: True,
                "exclude_replied_hours": 0, "exclude_inbound_hours": 0,
            }, run_id=0)
        assert got == {"status": "skipped", "reason": reason}, (flag, got)
        assert fake.sent == [], (flag, fake.sent)


async def case_is_performer_writers_bool_only_and_preserve_true():
    import event_transcode_decide as td
    import event_transcoder
    from automations import lifecycle_messages, scrape_chats

    aid = "555000"
    self_id = 555000
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add_all([
            Fan(account_id=aid, fan_id=self_id, is_performer=False),
            Fan(account_id=aid, fan_id=101, is_performer=False),
            Fan(account_id=aid, fan_id=102, is_performer=True),
            Fan(account_id=aid, fan_id=103, is_performer=True),
            Fan(account_id=aid, fan_id=104, is_performer=True),
            Fan(account_id=aid, fan_id=202, is_performer=True),
            Fan(account_id=aid, fan_id=300, is_performer=False),
            Fan(account_id=aid, fan_id=302, is_performer=True),
            Fan(account_id=aid, fan_id=303, is_performer=True),
            Fan(account_id=aid, fan_id=410, is_performer=True),
            Fan(account_id=aid, fan_id=411, is_performer=True),
            Fan(account_id=aid, fan_id=414, is_performer=False),
        ])

    await server._sync_of_user_overlay(aid, {
        str(self_id): {"id": self_id, "isPerformer": True},
        "101": {"id": 101, "isPerformer": True},
        "102": {"id": 102},
        "103": {"id": 103, "isPerformer": "yes"},
        "104": {"id": 104, "isPerformer": False},
        "105": {"id": 105, "isPerformer": True},
        "106": {"id": 106, "isPerformer": False},
        "107": {"id": 107},
    })
    async with get_session() as s:
        assert (await s.get(Fan, (aid, self_id))).is_performer is False
        assert (await s.get(Fan, (aid, 101))).is_performer is True
        assert (await s.get(Fan, (aid, 102))).is_performer is True
        assert (await s.get(Fan, (aid, 103))).is_performer is True
        assert (await s.get(Fan, (aid, 104))).is_performer is True
        assert await s.get(Fan, (aid, 105)) is None
        assert await s.get(Fan, (aid, 106)) is None
        assert await s.get(Fan, (aid, 107)) is None

    async with get_session() as s:
        await scrape_chats._upsert_fan_identity(
            s, aid, 201, aid, {"id": 201, "username": "c1", "isPerformer": True}, [],
            last_in_at=None, last_out_at=None,
        )
        await scrape_chats._upsert_fan_identity(
            s, aid, 202, aid, {"id": 202, "username": "c2", "isPerformer": False}, [],
            last_in_at=None, last_out_at=None,
        )
        await scrape_chats._upsert_fan_identity(
            s, aid, 203, aid, {"id": 203, "username": "c3", "isPerformer": 1}, [],
            last_in_at=None, last_out_at=None,
        )
        await scrape_chats._upsert_fan_identity(
            s, aid, self_id, aid, {"id": self_id, "username": "self", "isPerformer": True}, [],
            last_in_at=None, last_out_at=None,
        )
    async with get_session() as s:
        assert (await s.get(Fan, (aid, 201))).is_performer is True
        assert (await s.get(Fan, (aid, 202))).is_performer is True
        assert (await s.get(Fan, (aid, 203))).is_performer is False
        assert (await s.get(Fan, (aid, self_id))).is_performer is False

    inbound_t = td.Inbound({"account_id": aid, "fan_id": 401, "created_at": NOW},
                           {"id": 401, "isPerformer": True}, tip_cents=0, image=False, has_media=False)
    inbound_self = td.Inbound({"account_id": aid, "fan_id": self_id, "created_at": NOW},
                              {"id": self_id, "isPerformer": True}, tip_cents=0, image=False, has_media=False)
    inbound_missing = td.Inbound({"account_id": aid, "fan_id": 401, "created_at": NOW},
                                 {"id": 401, "username": "x"}, tip_cents=0, image=False, has_media=False)
    inbound_nonbool = td.Inbound({"account_id": aid, "fan_id": 401, "created_at": NOW},
                                 {"id": 401, "isPerformer": 1}, tip_cents=0, image=False, has_media=False)
    inbound_f = td.Inbound({"account_id": aid, "fan_id": 401, "created_at": NOW},
                           {"id": 401, "isPerformer": False}, tip_cents=0, image=False, has_media=False)
    v, oc, _ = td.fan_upsert([inbound_t])
    assert v.get("is_performer") is True and oc.get("is_performer") is True, (v, oc)
    v_s, oc_s, _ = td.fan_upsert([inbound_self])
    assert "is_performer" not in v_s and "is_performer" not in oc_s, (v_s, oc_s)
    v_m, oc_m, _ = td.fan_upsert([inbound_missing])
    assert "is_performer" not in v_m and "is_performer" not in oc_m, (v_m, oc_m)
    v_nb, oc_nb, _ = td.fan_upsert([inbound_nonbool])
    assert "is_performer" not in v_nb and "is_performer" not in oc_nb, (v_nb, oc_nb)
    v_f, oc_f, _ = td.fan_upsert([inbound_f])
    assert "is_performer" not in v_f and "is_performer" not in oc_f, (v_f, oc_f)
    assert td.user_blob({"user": {"id": 401, "isPerformer": True}}) == (401, {"is_performer": True})
    assert td.user_blob({"user": {"id": 401, "isPerformer": False}}) is None
    assert td.user_blob({"user": {"id": 401, "isPerformer": 1}}) is None

    await event_transcoder._touch_fan_from_event(aid, {"user": {"id": self_id, "isPerformer": True}})
    await event_transcoder._touch_fan_from_event(aid, {"user": {"id": 414, "isPerformer": True, "username": "ws_exist"}})
    await event_transcoder._touch_fan_from_event(aid, {"user": {"id": 412, "isPerformer": True, "username": "ws_p"}})
    await event_transcoder._touch_fan_from_event(aid, {"user": {"id": 413, "isPerformer": False, "username": "ws_np"}})
    await event_transcoder._touch_fan_from_event(aid, {"user": {"id": 411, "isPerformer": False, "username": "ws_keep"}})
    old_dm = td.dm_plan(aid, {
        "id": 990001, "text": "replayed", "createdAt": "2026-10-01T00:00:00Z",
        "fromUser": {"id": 410, "isPerformer": False},
    }, NOW)
    async with engine.begin() as conn:
        await event_transcoder._write_dms(conn, [(old_dm, "{}")])
    async with get_session() as s:
        assert (await s.get(Fan, (aid, self_id))).is_performer is False
        f414 = await s.get(Fan, (aid, 414))
        assert f414 is not None and f414.is_performer is True and f414.of_username == "ws_exist", f414
        assert await s.get(Fan, (aid, 412)) is None
        assert await s.get(Fan, (aid, 413)) is None
        assert (await s.get(Fan, (aid, 411))).is_performer is True
        assert (await s.get(Fan, (aid, 410))).is_performer is True

    roster_rows = [
        {"id": self_id, "isPerformer": True, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 300, "isPerformer": True, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 301, "isPerformer": True, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 302, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 303, "isPerformer": False, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 304, "isPerformer": False, "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
        {"id": 305, "isPerformer": "true", "subscribedOnData": {"subscribeAt": "2026-12-01T00:00:00Z"}},
    ]
    with patch.object(lifecycle_messages, "_crawl_blocking", return_value=(roster_rows, False)):
        await lifecycle_messages._refresh_roster(aid, object(), now=NOW, force=True)
    async with get_session() as s:
        assert (await s.get(Fan, (aid, self_id))).is_performer is False
        assert (await s.get(Fan, (aid, 300))).is_performer is True
        assert await s.get(Fan, (aid, 301)) is None
        assert (await s.get(Fan, (aid, 302))).is_performer is True
        assert (await s.get(Fan, (aid, 303))).is_performer is True
        assert await s.get(Fan, (aid, 304)) is None
        assert await s.get(Fan, (aid, 305)) is None


async def case_persist_roster_performers_steady_state_zero_writes():
    from automations._skiplist import persist_roster_performers

    aid = "770001"
    self_id = 770001
    old_ts = datetime(2026, 1, 1, 0, 0, 0)
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add_all([
            Fan(account_id=aid, fan_id=self_id, source="fan", is_performer=False, updated_at=old_ts),
            Fan(account_id=aid, fan_id=770010, source="fan", is_performer=True, updated_at=old_ts),
            Fan(account_id=aid, fan_id=770011, source="fan", is_performer=False, updated_at=old_ts),
        ])

    roster = {
        self_id: {"id": self_id, "isPerformer": True},
        770010: {"id": 770010, "isPerformer": True},
        770011: {"id": 770011, "isPerformer": True},
        770012: {"id": 770012, "isPerformer": True},
    }
    changed = await persist_roster_performers(aid, roster, now=NOW)
    assert changed == 1, changed
    async with get_session() as s:
        assert (await s.get(Fan, (aid, self_id))).is_performer is False
        assert (await s.get(Fan, (aid, 770010))).updated_at == old_ts
        f11 = await s.get(Fan, (aid, 770011))
        assert f11 is not None and f11.is_performer is True and f11.updated_at == NOW, f11
        assert await s.get(Fan, (aid, 770012)) is None

    writes: list[str] = []
    plans: list[list[str]] = []
    eng = engine.sync_engine
    con = sqlite3.connect(eng.url.database)

    def _on_sql(_conn, _cursor, stmt, params, *_a):
        head = stmt.lstrip().upper()
        if head.startswith(("UPDATE", "INSERT", "DELETE")):
            writes.append(stmt)
        elif "fans" in stmt and "is_performer" in stmt:
            plans.append([r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {stmt}", params).fetchall()])

    event.listen(eng, "before_cursor_execute", _on_sql)
    try:
        steady_all_known = await persist_roster_performers(
            aid, {770010: {"id": 770010, "isPerformer": True}, 770011: {"id": 770011, "isPerformer": True}}, now=NOW,
        )
        steady_with_missing = await persist_roster_performers(aid, roster, now=NOW)
    finally:
        event.remove(eng, "before_cursor_execute", _on_sql)
        con.close()

    assert steady_all_known == 0 and steady_with_missing == 0, (steady_all_known, steady_with_missing)
    assert writes == [], writes
    assert plans and any("ix_fans_is_performer" in line for line in plans[0]), plans


def case_fan_is_performer_migration_roundtrip():
    import os
    import tempfile
    from pathlib import Path
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy.dialects import postgresql
    from db.models import Base

    pg_default = str(Fan.__table__.c.is_performer.server_default.arg.compile(dialect=postgresql.dialect()))
    assert pg_default == "false", pg_default
    pg_ix = next(ix for ix in Fan.__table__.indexes if ix.name == "ix_fans_is_performer")
    pg_where = str(pg_ix.dialect_options["postgresql"]["where"])
    assert "is_performer IS TRUE" in pg_where and "creator_we_follow" in pg_where, pg_where

    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1 and heads[0] == "0205_fan_is_performer", heads

    with tempfile.TemporaryDirectory(prefix="fan_is_perf_mig_") as tmp:
        db_path = Path(tmp) / "m.db"
        url = f"sqlite:///{db_path}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text("DROP INDEX ix_fans_is_performer"))
            con.execute(sa.text("ALTER TABLE fans DROP COLUMN is_performer"))
        eng.dispose()

        prior = os.environ["CHATTERLY_DB_URL"]
        os.environ["CHATTERLY_DB_URL"] = url
        try:
            command.stamp(cfg, "0204_mass_composer_settings")
            command.upgrade(cfg, "0205_fan_is_performer")
            con = sqlite3.connect(db_path)
            cols = {r[1] for r in con.execute("PRAGMA table_info(fans)")}
            idxs = {r[1] for r in con.execute("PRAGMA index_list(fans)")}
            con.close()
            assert "is_performer" in cols and "ix_fans_is_performer" in idxs, (cols, idxs)
            command.downgrade(cfg, "0204_mass_composer_settings")
            con = sqlite3.connect(db_path)
            cols = {r[1] for r in con.execute("PRAGMA table_info(fans)")}
            idxs = {r[1] for r in con.execute("PRAGMA index_list(fans)")}
            con.close()
            assert "is_performer" not in cols and "ix_fans_is_performer" not in idxs, (cols, idxs)
            command.upgrade(cfg, "0205_fan_is_performer")
        finally:
            os.environ["CHATTERLY_DB_URL"] = prior


async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def case_roster_audience_excludes_builtin_fans_and_following():
    aid = "acc_builtin_excl_roster"
    await _seed_account(aid)
    fake = FakeOF()
    fake.subs = [1, 2, 3]
    fake.follows = [2, 4]
    fake.lists[501] = "VIP"
    fake.members[501] = {1, 2, 4, 5}
    assert audiences.roster_audience_blocking(
        fake, user_lists=["fans"], excluded_user_lists=["following"], account_id=aid,
    ) == [1, 3]
    assert audiences.roster_audience_blocking(
        fake, user_lists=["501"], excluded_user_lists=["fans"], account_id=aid,
    ) == [4, 5]


async def case_mass_queue_api_excludes_builtin_fans_and_following():
    from fastapi import HTTPException
    aid = "acc_builtin_excl_queue"
    await _seed_account(aid)
    fake = FakeOF()
    fake.subs = [10, 20, 30]
    fake.follows = [20, 40]
    with _Patch(aid, fake):
        await mass_queue_api.of_send_or_schedule_mass(
            None,
            mass_queue_api._MassScheduleBody(
                text="fans not following",
                user_lists=["fans"],
                excluded_user_lists=["following", "501"],
            ),
        )
    (sent,) = fake.sent
    assert sent["user_lists"] == ["fans"], sent
    assert "following" not in sent["excluded_user_lists"], sent
    assert "501" in sent["excluded_user_lists"], sent
    auto_lids = [lid for lid, name in fake.lists.items() if name == auto_exclude.AUTO_EXCLUDE_LIST_NAME]
    assert len(auto_lids) == 1 and auto_lids[0] in sent["excluded_user_lists"], (auto_lids, sent)
    assert fake.members[auto_lids[0]] == {20, 40}, fake.members

    fake_same = FakeOF()
    fake_same.subs = [10, 20]
    with _Patch(aid, fake_same):
        try:
            await mass_queue_api.of_send_or_schedule_mass(
                None,
                mass_queue_api._MassScheduleBody(
                    text="self cancel",
                    user_lists=["fans"],
                    excluded_user_lists=["fans"],
                ),
            )
        except HTTPException as e:
            assert e.status_code == 422, e
        else:
            raise AssertionError("expected 422 when user_lists and excluded_user_lists cancel out")
    assert fake_same.sent == [], fake_same.sent


async def case_send_mass_message_excludes_builtin_fans_and_following():
    aid = "acc_builtin_excl_auto"
    await _seed_account(aid)
    fake = FakeOF()
    fake.subs = [10, 20, 30]
    fake.follows = [20, 40]
    with _Patch(aid, fake):
        res = await send_mass_message.run(
            aid,
            {
                "text": "auto fans not following",
                "user_lists": ["fans"],
                "excluded_user_lists": ["following"],
                "exclude_replied_hours": 0,
                "exclude_inbound_hours": 0,
            },
            run_id=0,
        )
    assert res.get("mass_run_id"), res
    (sent,) = fake.sent
    assert sent["user_lists"] == ["fans"], sent
    assert "following" not in sent["excluded_user_lists"], sent
    auto_lids = [lid for lid, name in fake.lists.items() if name == auto_exclude.AUTO_EXCLUDE_LIST_NAME]
    assert len(auto_lids) == 1 and fake.members[auto_lids[0]] == {20, 40}, (auto_lids, fake.members)

    fake_same = FakeOF()
    with _Patch(aid, fake_same):
        res_empty = await send_mass_message.run(
            aid,
            {
                "text": "auto self cancel",
                "user_lists": ["fans"],
                "excluded_user_lists": ["fans"],
                "exclude_replied_hours": 0,
                "exclude_inbound_hours": 0,
            },
            run_id=0,
        )
    assert res_empty["status"] == "skipped" and res_empty["reason"] == "audience_empty", res_empty
    assert fake_same.sent == [], fake_same.sent


def _payload(**kw) -> dict:
    return {"exclude_replied_hours": 0, "exclude_inbound_hours": 0, **kw}


async def _queue_status(fake: FakeOF, aid: str, **kw) -> int | None:
    with _Patch(aid, fake):
        try:
            await mass_queue_api.of_send_or_schedule_mass(None, mass_queue_api._MassScheduleBody(text="t", **kw))
        except HTTPException as e:
            return e.status_code
    return None


async def case_unreadable_builtin_exclude_never_sends():
    aid = "acc_builtin_excl_unreadable"
    await _seed_account(aid)
    for mode in ("raise", "cut"):
        for lists in (["fans"], ["501"]):
            fake = FakeOF()
            fake.subs, fake.follows, fake.follows_read = [10, 20], [20], mode
            fake.members[501] = {10, 20}
            assert await _queue_status(fake, aid, user_lists=lists, excluded_user_lists=["following"]) == 422
            assert fake.sent == [], (mode, lists, fake.sent)

            fake = FakeOF()
            fake.subs, fake.follows, fake.follows_read = [10, 20], [20], mode
            fake.members[501] = {10, 20}
            with _Patch(aid, fake):
                res = await send_mass_message.run(
                    aid, _payload(text="t", user_lists=lists, excluded_user_lists=["following"]), run_id=0)
            assert res == {"status": "error", "reason": "excluded_lists_unreadable"}, (mode, lists, res)
            assert fake.sent == [], (mode, lists, fake.sent)


async def case_explicit_ids_left_after_builtin_split_still_drop_custom_excludes():
    aid = "acc_builtin_excl_f2"
    await _seed_account(aid)
    fake = FakeOF()
    fake.subs = [30]
    fake.members[501] = {20}
    assert await _queue_status(fake, aid, user_ids=[10, 20, 30], user_lists=["fans"],
                               excluded_user_lists=["fans", "501"]) is None
    (sent,) = fake.sent
    assert sent["included_users"] == [10] and sent["user_lists"] == [], sent
    assert sent["excluded_user_lists"] == ["501"], sent

    fake = FakeOF()
    fake.subs = [30]
    fake.members[501] = {20}
    with _Patch(aid, fake):
        res = await send_mass_message.run(aid, _payload(
            text="t", included_users=[10, 20, 30], user_lists=["fans"], excluded_user_lists=["fans", 501]), run_id=0)
    assert res.get("mass_run_id"), res
    (sent,) = fake.sent
    assert sent["included_users"] == [10] and sent["user_lists"] == [], sent
    assert sent["excluded_user_lists"] == [501], sent


async def case_later_send_with_builtin_exclude_on_a_list_is_refused():
    aid = "acc_builtin_excl_later"
    await _seed_account(aid)
    for later in ({"scheduled_date": (NOW + timedelta(days=1)).isoformat() + "+00:00"}, {"save_for_later": True}):
        fake = FakeOF()
        fake.subs, fake.members[501] = [10], {10, 20}
        assert await _queue_status(fake, aid, user_lists=["501"], excluded_user_lists=["fans"], **later) == 422
        assert fake.sent == [] and fake.lists == {}, (later, fake.sent, fake.lists)


async def case_dry_run_fans_minus_fans_is_audience_empty():
    aid = "acc_builtin_excl_dry"
    await _seed_account(aid)
    fake = FakeOF()
    fake.subs = [10]
    with _Patch(aid, fake):
        res = await send_mass_message.run(
            aid, _payload(text="t", user_lists=["fans"], excluded_user_lists=["fans"], dry_run=True), run_id=0)
    assert (res["status"], res["reason"]) == ("skipped", "audience_empty"), res
    assert fake.sent == [], fake.sent


async def case_dry_run_explicit_ids_minus_builtin_is_not_a_definite_list():
    aid = "acc_builtin_excl_dry_ids"
    await _seed_account(aid)
    payload = _payload(text="t", included_users=[10, 30], excluded_user_lists=["fans"])
    fake = FakeOF()
    fake.subs = [30]
    with _Patch(aid, fake):
        dry = await send_mass_message.run(aid, {**payload, "dry_run": True}, run_id=0)
    assert dry["would_send"] is None and dry["reason"] == "excluded_lists_unresolved", dry
    assert fake.sent == [], fake.sent
    with _Patch(aid, fake):
        live = await send_mass_message.run(aid, payload, run_id=0)
    assert live.get("mass_run_id"), live
    (sent,) = fake.sent
    assert sent["included_users"] == [10], sent


_harness.run()
