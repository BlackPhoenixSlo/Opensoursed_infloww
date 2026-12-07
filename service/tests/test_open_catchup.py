#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select  # noqa: E402

import server  # noqa: E402,F401 — loads accounts_admin_api for the bump's restricted-fan context
import accounts  # noqa: E402
import account_health  # noqa: E402
import events  # noqa: E402
import messages  # noqa: E402
import open_catchup as oc  # noqa: E402
import open_catchup_decide as d  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Message, ScheduledJob  # noqa: E402

ANCHOR = datetime(2026, 12, 6, 12, 0)


class ListOF:

    def __init__(self, rows: list[dict]):
        self.rows, self.calls = rows, []

    def list_chats(self, *, limit=10, offset=0, order="recent", **_kw) -> dict:
        self.calls.append((limit, offset, order))
        return {"list": self.rows[offset:offset + limit], "hasMore": False}


def _iso(at: datetime) -> str:
    return at.isoformat() + "+00:00"


def chat(fan: int, mid: int, at: datetime, *, sender=None, unread: int = 1, text: str = "hey") -> dict:
    return {"withUser": {"id": fan}, "unreadMessagesCount": unread,
            "lastMessage": {"id": mid, "fromUser": {"id": fan if sender is None else sender},
                            "text": text, "createdAt": _iso(at)}}


def _ago(minutes: float) -> datetime:
    return datetime.utcnow() - timedelta(minutes=minutes)


def ws_dm(aid: str, fan: int, mid: int) -> dict:
    return {"api2_chat_message": {"id": mid, "fromUser": {"id": fan}, "text": "hey"}, "__account_id": aid}


@contextmanager
def caught(watchers=frozenset()):
    frames: list[dict] = []
    real = (events._fanout, accounts.is_watcher, oc._sleep)

    async def no_sleep(_s):
        return None
    events._fanout = lambda f: frames.append(f) or 1
    accounts.is_watcher = lambda aid: aid in watchers
    oc._sleep = no_sleep
    try:
        yield frames
    finally:
        events._fanout, accounts.is_watcher, oc._sleep = real


def _ids(frames: list[dict]) -> list[tuple[str, str]]:
    return [(f["chat_bumped"]["fan_id"], f["chat_bumped"]["message_id"]) for f in frames if "chat_bumped" in f]


async def _account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _store_in(aid: str, fan: int, mid: int, at: datetime) -> None:
    await _account(aid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction="in", body="old", created_at=at))


async def _saved(aid: str) -> set[int]:
    async with get_session() as s:
        return {m for (m,) in (await s.execute(select(Message.message_id).where(Message.account_id == aid))).all()}


async def _scrapes(aid: str) -> list[int]:
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == "scrape_fan"))).scalars().all()
    return sorted(json.loads(p)["fan_ids"][0] for p in jobs)


def case_skip_table():
    rows = [
        (dict(enabled=False, deactivated=False, session_dead=False), "off"),
        (dict(enabled=True, deactivated=True, session_dead=True), "account_deactivated"),
        (dict(enabled=True, deactivated=False, session_dead=True), "session_dead"),
        (dict(enabled=True, deactivated=False, session_dead=False), None),
    ]
    for kw, want in rows:
        assert d.skip(**kw) == want, (kw, want)


def case_bumps_table():
    aid, new, old = "77", ANCHOR + timedelta(minutes=5), ANCHOR - timedelta(minutes=5)
    rows = [
        ("gap dm", [chat(1, 11, new)], set(), ANCHOR, False, [11]),
        ("already stored (WS first)", [chat(1, 11, new)], {(1, 11)}, ANCHOR, False, []),
        ("older than the last stored inbound", [chat(1, 11, old)], set(), ANCHOR, False, []),
        ("at the anchor", [chat(1, 11, ANCHOR)], set(), ANCHOR, False, []),
        ("no stored inbound yet", [chat(1, 11, new)], set(), None, False, []),
        ("watcher", [chat(1, 11, new)], set(), ANCHOR, True, []),
        ("read on OF already", [chat(1, 11, new, unread=0)], set(), ANCHOR, False, []),
        ("our reply", [chat(1, 11, new, sender=aid)], set(), ANCHOR, False, []),
        ("third sender", [chat(1, 11, new, sender=9)], set(), ANCHOR, False, []),
        ("no createdAt", [{**chat(1, 11, new), "lastMessage": {"id": 11, "fromUser": {"id": 1}}}],
         set(), ANCHOR, False, []),
        ("no lastMessage", [{"withUser": {"id": 1}, "unreadMessagesCount": 1}], set(), ANCHOR, False, []),
        ("one per fan", [chat(1, 11, new), chat(1, 12, new)], set(), ANCHOR, False, [11]),
        ("mixed", [chat(1, 11, new), chat(2, 21, old), chat(3, 31, new)], {(3, 31)}, ANCHOR, False, [11]),
    ]
    for name, page, have, anchor, watcher, want in rows:
        got = [lm["id"] for lm in d.bumps(aid, page, have, anchor, watcher=watcher)]
        assert got == want, (name, got, want)


def case_missing_table():
    rows = [
        ([chat(1, 11, ANCHOR), chat(2, 21, ANCHOR)], {(1, 11)}, [2]),
        ([chat(1, 11, ANCHOR, sender="77")], set(), [1]),
        ([chat(1, 11, ANCHOR)], {(1, 11)}, []),
        ([{"withUser": {"id": 1}}], set(), []),
        ([chat(1, 11, ANCHOR), chat(1, 12, ANCHOR)], set(), [1]),
    ]
    for page, have, want in rows:
        assert d.missing(page, have) == want, (page, have, want)


async def case_gap_dm_saved_and_bumped_once_then_late_ws_frame_silent():
    aid = "oc_gap"
    await _store_in(aid, 1, 100, _ago(120))
    opened = datetime.utcnow()
    of = ListOF([chat(2, 200, _ago(10), text="you there?"), chat(1, 100, _ago(120)),
                 chat(3, 50, _ago(180)), chat(4, 60, _ago(5), sender=aid)])
    with caught() as frames:
        res = await oc.run(aid, of, opened)
        assert of.calls == [(d.ROWS, 0, "recent")], of.calls
        assert {k: res[k] for k in ("rows", "saved", "bumped")} == {"rows": 4, "saved": 3, "bumped": 1}, res
        assert _ids(frames) == [("2", "200")], frames
        events._bump(aid, ws_dm(aid, 2, 200), None)
        assert _ids(frames) == [("2", "200")], "catch-up first, late WS frame: still one bump"
    assert {100, 200, 50, 60} <= await _saved(aid)
    assert await _scrapes(aid) == [2, 3, 4]
    async with get_session() as s:
        row = await s.get(Chat, (aid, 2))
    assert (row.unread_count, row.last_message_id, row.last_message_preview) == (1, 200, "you there?"), row


async def case_ws_first_then_catch_up_one_bump():
    aid = "oc_wsfirst"
    await _store_in(aid, 1, 100, _ago(120))
    opened = datetime.utcnow()
    with caught() as frames:
        events._bump(aid, ws_dm(aid, 5, 500), None)
        res = await oc.run(aid, ListOF([chat(5, 500, _ago(1))]), opened)
        assert res["bumped"] == 1 and _ids(frames) == [("5", "500")], (res, frames)
        await _store_in(aid, 6, 600, _ago(0.5))
        res = await oc.run(aid, ListOF([chat(6, 600, _ago(0.5))]), opened)
        assert res["bumped"] == 0 and res["saved"] == 0, res
        assert _ids(frames) == [("5", "500")], frames


async def case_watcher_saves_without_bump():
    aid = "oc_watch"
    await _store_in(aid, 1, 100, _ago(120))
    opened = datetime.utcnow()
    with caught(watchers=frozenset({aid})) as frames:
        res = await oc.run(aid, ListOF([chat(7, 700, _ago(3))]), opened)
    assert (res["saved"], res["bumped"], frames) == (1, 0, []), (res, frames)
    assert 700 in await _saved(aid)


async def case_dead_or_off_skips_without_a_read():
    aid = "oc_dead"
    await account_health.mark_session_dead(aid, "wrong_user")
    of = ListOF([chat(8, 800, _ago(3))])
    with caught() as frames:
        assert await oc.run(aid, of, datetime.utcnow()) == {"skipped": "session_dead"}
        real, oc.ENABLED = oc.ENABLED, False
        try:
            assert await oc.run("oc_off", of, datetime.utcnow()) == {"skipped": "off"}
        finally:
            oc.ENABLED = real
    assert of.calls == [] and frames == [] and await _saved(aid) == set()


async def case_reconcile_keeps_unread_a_newer_dm_already_counted():
    aid = "oc_guard"
    await _account(aid)
    async with get_session() as s:
        s.add(Chat(account_id=aid, fan_id=1, last_message_id=500, unread_count=2))
        s.add(Chat(account_id=aid, fan_id=2, last_message_id=400, unread_count=0))
    page = [chat(1, 450, _ago(5), unread=1), chat(2, 450, _ago(5), unread=1), chat(3, 450, _ago(5), unread=3)]
    await messages.reconcile_chats_from_of(aid, page, keep_newer_unread=True)
    async with get_session() as s:
        got = {r.fan_id: (r.unread_count, r.last_message_id) for r in
               (await s.execute(select(Chat).where(Chat.account_id == aid))).scalars()}
    assert got == {1: (2, 500), 2: (1, 450), 3: (3, 450)}, got
    await messages.reconcile_chats_from_of(aid, page[:1])
    async with get_session() as s:
        assert (await s.get(Chat, (aid, 1))).unread_count == 1, "plain list reconcile stays OF truth"


async def case_hook_starts_one_task_per_account_and_hands_off():
    from automations import full_ai_catchup as cu
    aid = "oc_hook"
    handed: list = []
    real_consume, real_run = cu.consume, oc.run
    gate = asyncio.Event()

    async def fake_run(a, client, opened_at):
        await gate.wait()
        return {"page": oc.Page([], frozenset({a}))}
    cu.consume, oc.run = (lambda a, page: handed.append((a, page))), fake_run
    try:
        loop = asyncio.get_running_loop()
        oc.socket_opened(loop, aid, object())
        oc.socket_opened(loop, aid, object())
        await asyncio.sleep(0.01)
        assert list(oc._tasks) == [aid]
        gate.set()
        await asyncio.wait_for(oc._tasks[aid], 5)
    finally:
        cu.consume, oc.run = real_consume, real_run
    assert handed == [(aid, oc.Page([], frozenset({aid})))], "a newer open replaces the older catch-up"


_harness.run()
