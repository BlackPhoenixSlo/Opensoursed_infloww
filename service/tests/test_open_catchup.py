#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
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
import relay_cache  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Message, ScheduledJob  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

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
    events._fanout = lambda f, **_kw: frames.append(f) or 1
    accounts.is_watcher = lambda aid: aid in watchers
    oc._sleep = no_sleep
    try:
        yield frames
    finally:
        events._fanout, accounts.is_watcher, oc._sleep = real


def _ids(frames: list[dict]) -> list[tuple[str, str]]:
    return [(f["chat_bumped"]["fan_id"], f["chat_bumped"]["message_id"]) for f in frames if "chat_bumped" in f]


def _gap_signals(frames: list[dict]) -> list[int]:
    return [f["chat_gap_filled"]["fan_id"] for f in frames if "chat_gap_filled" in f]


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
    assert all(json.loads(p).get("peek_only") is True for p in jobs)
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
        got = [lm["id"] for lm in d.bumps(page, have, anchor, watcher=watcher)]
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


def case_peeks_table():
    new, old, far = ANCHOR + timedelta(minutes=1), ANCHOR - timedelta(minutes=1), ANCHOR - timedelta(hours=2)
    cap = d.MAX_PEEKS
    many = [chat(f, f, new) for f in range(100, 100 + cap + 3)]
    rows = [
        ("real miss", [chat(1, 11, new)], set(), set(), [1], 0),
        ("old fan miss is real", [chat(1, 11, far)], set(), set(), [1], 0),
        ("held head, no gap", [chat(1, 11, new)], {(1, 11)}, set(), [], 0),
        ("held head with gap", [chat(1, 11, new)], {(1, 11)}, {1}, [1], 0),
        ("gap only for chats in rows", [chat(1, 11, new)], {(1, 11)}, {2}, [], 0),
        ("real first, then outbound misses, then gaps",
         [chat(3, 31, new), chat(2, 21, new, sender="77"), chat(1, 11, old)], {(3, 31)}, {3}, [1, 2, 3], 0),
        ("real misses are not capped", many, set(), set(), [f for f in range(100, 100 + cap + 3)], 0),
        ("cap on outbound", [chat(f, f, new, sender="77") for f in range(100, 100 + cap + 3)], set(), set(),
         list(range(100, 100 + cap)), 3),
        ("real misses never dropped, gaps get none", many + [chat(1, 11, new)], {(1, 11)}, {1},
         [f for f in range(100, 100 + cap + 3)], 1),
    ]
    for name, page, have, gaps, want, dropped in rows:
        got = d.peeks(page, have, gaps)
        assert got == (want, dropped), (name, got, (want, dropped))
    assert d.gap_heads([chat(1, 11, new), chat(2, 21, far), chat(3, 31, new)], {(1, 11), (2, 21)}, ANCHOR) == {1: 11}
    assert d.gap_heads([chat(1, 11, new)], {(1, 11)}, None) == {}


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
        assert _gap_signals(frames) == [2, 3, 4], frames
        events.bump_inbound(aid, ws_dm(aid, 2, 200), None)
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
        events.bump_inbound(aid, ws_dm(aid, 5, 500), None)
        res = await oc.run(aid, ListOF([chat(5, 500, _ago(1))]), opened)
        assert res["bumped"] == 1 and _ids(frames) == [("5", "500")], (res, frames)
        await _store_in(aid, 6, 600, _ago(0.5))
        res = await oc.run(aid, ListOF([chat(6, 600, _ago(0.5))]), opened)
        assert res["bumped"] == 0 and res["saved"] == 1, "WS head after open, no gap row stored: peek once"
        assert _ids(frames) == [("5", "500")], frames


async def case_watcher_saves_without_bump():
    aid = "oc_watch"
    await _store_in(aid, 1, 100, _ago(120))
    opened = datetime.utcnow()
    with caught(watchers=frozenset({aid})) as frames:
        res = await oc.run(aid, ListOF([chat(7, 700, _ago(3))]), opened)
    assert (res["saved"], res["bumped"], _ids(frames), _gap_signals(frames)) == (1, 0, [], [7]), (res, frames)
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


async def case_reconcile_replaces_an_older_synthetic_head():
    aid = "oc_synthetic"
    await _account(aid)
    synthetic = 5_000_000_000_000_001
    async with get_session() as s:
        for fan, minutes in [(1, 10), (2, 1)]:
            s.add(Chat(account_id=aid, fan_id=fan, last_message_id=synthetic,
                       last_message_at=_ago(minutes), unread_count=2))
    await messages.reconcile_chats_from_of(aid, [chat(1, 101, _ago(5)), chat(2, 201, _ago(5))],
                                           keep_newer_unread=True)
    async with get_session() as s:
        older = await s.get(Chat, (aid, 1))
        newer = await s.get(Chat, (aid, 2))
    assert (older.last_message_id, older.unread_count) == (101, 1)
    assert (newer.last_message_id, newer.unread_count) == (synthetic, 2)


async def case_already_queued_scrape_is_not_counted_as_saved():
    import webhook_dispatch

    aid, fan = "oc_already_queued", 10
    await _account(aid)
    assert await webhook_dispatch.enqueue_fan_scrape(aid, fan, oc.SOURCE, peek_only=True)
    with caught():
        result = await oc.run(aid, ListOF([chat(fan, 1001, _ago(1))]), datetime.utcnow())
    assert result["saved"] == 0, result
    assert 1001 in await _saved(aid)
    assert await _scrapes(aid) == [fan]


async def case_open_chats_hear_of_every_gap_and_of_nothing_else():
    aid, fan = "oc_signal", 11
    await _store_in(aid, fan, 1000, _ago(20))
    answered = chat(fan, 1002, _ago(3), sender=aid, unread=0)
    second = chat(fan, 1005, _ago(1), sender=aid, unread=0)
    got = []
    for page in (answered, answered, second):
        with caught() as frames:
            await oc.run(aid, ListOF([page]), datetime.utcnow())
        got.append(frames)
    assert [[(events.ed.first_key(f), f["__account_id"], f["chat_gap_filled"]) for f in frames] for frames in got] == [
        [("chat_gap_filled", aid, {"fan_id": fan})], [], [("chat_gap_filled", aid, {"fan_id": fan})]], got


async def _cached_gap(aid: str, held: list[dict], page: list[dict]) -> tuple[list[dict], dict[int, dict]]:
    await _store_in(aid, 90, 1, _ago(20))
    for row in held:
        await _store_in(aid, row["withUser"]["id"], row["lastMessage"]["id"], _ago(30))
    relay_cache.put("list_chats", aid, WINDOW_KEY, {"list": held}, 600.0)
    with caught() as frames:
        await oc.run(aid, ListOF(page), datetime.utcnow())
    return frames, _window(aid)


def _window(aid: str) -> dict[int, dict]:
    value = relay_cache.peek_fresh("list_chats", aid, WINDOW_KEY) or {"list": []}
    return {r["withUser"]["id"]: r for r in value["list"]}


def _was(frames: list[dict]) -> dict[str, bool | None]:
    return {f["chat_bumped"]["fan_id"]: f["chat_bumped"]["was_unread"] for f in frames if "chat_bumped" in f}


async def case_gap_dms_bump_from_the_cached_rows_and_count_once():
    held = [chat(21, 2100, _ago(30)), chat(22, 2200, _ago(30)) | {"canSendMessage": False}, chat(23, 2300, _ago(30), unread=0)]
    page = [chat(21, 2101, _ago(3), unread=2), chat(22, 2201, _ago(3), unread=2) | {"canSendMessage": False}, chat(23, 2301, _ago(3))]
    frames, window = await _cached_gap("oc_prior", held, page)
    assert _was(frames) == {"21": True, "23": False}, frames
    assert _gap_signals(frames) == [21, 22, 23], frames
    assert {fan: (r["lastMessage"]["id"], r["unreadMessagesCount"]) for fan, r in window.items()} == {
        21: (2101, 2), 22: (2201, 2), 23: (2301, 1)}, window


async def case_next_live_dm_after_a_gap_still_knows_the_cached_rows():
    aid = "oc_next"
    held = [chat(21, 2100, _ago(30)), chat(22, 2200, _ago(30)) | {"canSendMessage": False}, chat(24, 2400, _ago(30), unread=0)]
    await _cached_gap(aid, held, [chat(24, 2401, _ago(3))])
    with caught() as frames:
        for fan, mid in ((21, 2102), (22, 2202)):
            event = ws_dm(aid, fan, mid)
            events.bump_inbound(aid, event, events.event_transcoder.patch_inbox_at_receipt(aid, event))
    assert _was(frames) == {"21": True}, frames


async def case_gap_answered_on_of_updates_the_cached_row_and_keeps_its_unread():
    aid = "oc_answered"
    held = [chat(31, 3100, _ago(30)), chat(32, 3200, _ago(30), unread=0)]
    page = [chat(33, 3301, _ago(1), sender=aid, unread=0), chat(31, 3101, _ago(3), sender=aid, unread=0)]
    frames, window = await _cached_gap(aid, held, page)
    assert (_was(frames), _gap_signals(frames)) == ({}, [33, 31]), frames
    assert {fan: (r["lastMessage"]["id"], r["unreadMessagesCount"]) for fan, r in window.items()} == {
        31: (3101, 1), 32: (3200, 0)}, window


async def case_open_storm_coalesces_while_the_first_read_is_blocked():
    aid = "oc_storm"
    await _account(aid)
    started, release = threading.Event(), threading.Event()

    class BlockedListOF(ListOF):
        def list_chats(self, **kw):
            page = super().list_chats(**kw)
            started.set()
            assert release.wait(5)
            return page

    await _store_in(aid, 1, 100, _ago(120))
    of = BlockedListOF([])
    pending = ListOF([])
    latest = ListOF([chat(2, 200, _ago(10))])
    loop = asyncio.get_running_loop()
    with caught() as frames:
        oc.socket_opened(loop, aid, of)
        await asyncio.sleep(0)
        worker = oc._tasks[aid]
        try:
            assert await asyncio.to_thread(started.wait, 5)
            oc.socket_opened(loop, aid, pending)
            await asyncio.sleep(0)
            await _store_in(aid, 3, 300, _ago(5))
            oc.socket_opened(loop, aid, latest)
            await asyncio.sleep(0)
            assert oc._tasks[aid] is worker
            assert len(of.calls) == 1
        finally:
            release.set()
            await worker
    assert len(latest.calls) == 1 and not pending.calls
    assert _ids(frames) == [("2", "200")]
    assert await _scrapes(aid) == [2]


_harness.run()
