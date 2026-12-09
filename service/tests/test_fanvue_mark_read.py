#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_mark_read_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import events  # noqa: E402
import fanvue_backend  # noqa: E402
import send_ops  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_client import P0, P1, P2, P3  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

HTTP = _harness.make_client().__enter__()
import server  # noqa: E402
import platforms  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
WALKER = "00000000-0000-4000-8000-000c00000001"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_INBOX_KEY = (10, 0, "recent", None, None, None)
_DAY = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
FAKE.add_creator(WALKER, "walker", "Walker", "walker@example.invalid")
WALK_FANS = [f"00000000-0000-4000-8000-000d{i:08x}" for i in range(120)]
for _i, _f in enumerate(WALK_FANS):
    FAKE.add_fan(WALKER, _f, f"walk_{_i}", f"Walk {_i}")
    FAKE.add_message(WALKER, _f, f"00000000-0000-4000-8000-000e{_i:08x}", _DAY + timedelta(seconds=_i),
                     from_creator=False, text=f"unread {_i}")
SHORT = "00000000-0000-4000-8000-000c00000002"
FAKE.add_creator(SHORT, "short", "Short", "short@example.invalid")
SHORT_FANS = [f"00000000-0000-4000-8000-0010{i:08x}" for i in range(4)]
for _i, _f in enumerate(SHORT_FANS):
    FAKE.add_fan(SHORT, _f, f"short_{_i}", f"Short {_i}")
    FAKE.add_message(SHORT, _f, f"00000000-0000-4000-8000-0011{_i:08x}", _DAY + timedelta(seconds=_i),
                     from_creator=False, text=f"short {_i}")


def _link(creator: str) -> None:
    account_registry.save_meta(creator, {"id": creator, "platform": "fanvue", "nickname": creator})
    verifier = f"verifier-{creator}-" + "x" * 20
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(creator, challenge, _REDIRECT),
              "code_verifier": verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(creator)).write_new(tokens, FAKE.client_id, 1)


for _c in (A, WALKER, SHORT):
    _link(_c)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_reader", password="pw")
        s.add_all([owner, *(Account(id=c, nickname=c[-4:]) for c in (A, WALKER, SHORT))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=c) for c in (A, WALKER, SHORT)])

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_reader", "password": "pw"}).status_code == 200


def _fan(creator: str, fan_uuid: str) -> int:
    return fanvue_ids.to_alias(creator, "fan", fan_uuid)


async def _chat(aid: str, fan_id: int) -> Chat | None:
    async with get_session() as s:
        return await s.get(Chat, (aid, fan_id))


def _row(rows: list[dict], fan: int) -> dict:
    return next(r for r in rows if r["withUser"]["id"] == fan)


def _inbox(aid: str = A, **params) -> list[dict]:
    r = HTTP.get("/api/of/v2/chats", headers={"X-Account-Id": aid}, params={"limit": 10, **params})
    assert r.status_code == 200, r.text
    return r.json()["list"]


def _patches(since: int) -> list[tuple[str, dict]]:
    return [(path, body) for method, path, body, _q in FAKE.calls[since:] if method == "PATCH"]


def case_opening_a_chat_marks_it_read_and_mark_unread_flips_it_back_both_read_back_through_the_chat_read():
    fan_uuid = _uuid(0xF, 2)
    fan = _fan(A, fan_uuid)
    assert not FAKE.chat_read(A, fan_uuid)
    before = _row(_inbox(refresh=True), fan)
    assert (before["unreadMessagesCount"], before["hasUnreadMessages"]) == (1, True), before

    n = len(FAKE.calls)
    assert HTTP.post(f"/admin/messages/{A}/{fan}/mark-read").status_code == 200
    r = HTTP.post(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    assert _patches(n) == [(f"/v1/chats/{fan_uuid}", {"isRead": True})], _patches(n)
    assert FAKE.chat_read(A, fan_uuid)
    read = _row(_inbox(refresh=True), fan)
    assert (read["unreadMessagesCount"], read["hasUnreadMessages"]) == (0, False), read
    assert asyncio.run(_chat(A, fan)).unread_count == 0

    n = len(FAKE.calls)
    r = HTTP.delete(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    assert _patches(n) == [(f"/v1/chats/{fan_uuid}", {"isRead": False})], _patches(n)
    assert not FAKE.chat_read(A, fan_uuid)
    unread = _row(_inbox(refresh=True), fan)
    assert (unread["unreadMessagesCount"], unread["hasUnreadMessages"]) == (1, True), unread
    assert asyncio.run(_chat(A, fan)).unread_count == 1

    assert HTTP.post(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A}).status_code == 200
    assert _row(_inbox(refresh=True), fan)["unreadMessagesCount"] == 0


def case_a_chat_marked_unread_by_hand_reads_as_unread_although_fanvue_counts_no_unread_message():
    fan_uuid = _uuid(0xF, 1)
    fan = _fan(A, fan_uuid)
    client = fanvue_backend.get_client(A)
    client.mark_chat_read(fan)
    client.mark_chat_unread(fan)
    raw = client._get("/v1/chats", {"size": 10})["data"]
    hand = next(c for c in raw if c["user"]["uuid"] == fan_uuid)
    assert (hand["isRead"], hand["unreadMessagesCount"]) == (False, 0), hand
    row = _row(client.list_chats(limit=10)["list"], fan)
    assert (row["unreadMessagesCount"], row["hasUnreadMessages"]) == (1, True), row
    client.mark_chat_read(fan)


def case_a_request_prio_only_ever_lowers_the_callers_priority():
    api = fanvue_backend.get_client(A).api
    took_at = []
    for caller, asked in ((P1, P3), (P3, P0), (P2, None)):
        with _debits() as took, patch.object(api, "priority", lambda c=caller: c):
            api.request("GET", "/v1/chats", query={"size": 1}, prio=asked)
        took_at.append({p for p, _t in took})
    assert took_at == [{P3}, {P3}, {P2}], took_at


@contextlib.contextmanager
def _debits():
    took: list[tuple[int, list[int]]] = []
    real = fanvue_client._Bucket.debit

    def debit(self, prio, cost, now):
        out = real(self, prio, cost, now)
        took.append((prio, list(out)))
        return out
    with patch.object(fanvue_client._Bucket, "debit", debit):
        yield took


def _walk_rows() -> dict[int, int]:
    async def read() -> dict[int, int]:
        async with get_session() as s:
            return {f: (await s.get(Chat, (WALKER, f))).unread_count for f in map(lambda u: _fan(WALKER, u), WALK_FANS)}
    return asyncio.run(read())


def _wait_walk(aid: str) -> None:
    deadline = time.monotonic() + 60
    while aid in read_flip._walks:
        assert time.monotonic() < deadline, "the mark-all walk never finished"
        time.sleep(0.05)


@contextlib.contextmanager
def _walk_trace():
    batches: list[list[int]] = []
    results: list[dict] = []
    real_ack, real_mark = read_flip._ack_walk, fanvue_backend.FanvueShimClient.mark_all_chats_read

    async def ack(aid, fans, at):
        batches.append(list(fans))
        return await real_ack(aid, fans, at)

    def mark(self, **kw):
        results.append(out := real_mark(self, **kw))
        return out
    with patch.object(read_flip, "_ack_walk", ack), \
            patch.object(fanvue_backend.FanvueShimClient, "mark_all_chats_read", mark):
        yield batches, results


def _read_events(published: list[dict]) -> list[tuple[int, int]]:
    return [(e["chat_read_changed"]["fan_id"], e["chat_read_changed"]["unread"]) for e in published
            if "chat_read_changed" in e]


def _mark_all(aid: str) -> None:
    r = HTTP.post("/api/of/v2/chats/mark-as-read", headers={"X-Account-Id": aid})
    assert (r.status_code, r.json()) == (200, {"success": True, "background": True}), r.text
    _wait_walk(aid)


def case_mark_all_read_over_120_unread_chats_walks_batches_of_at_most_50_all_at_p3_with_no_p0_or_p1_debit():
    async def seed() -> None:
        async with get_session() as s:
            s.add_all([Chat(account_id=WALKER, fan_id=_fan(WALKER, u), unread_count=1) for u in WALK_FANS])
    asyncio.run(seed())
    published: list[dict] = []
    n, skipped = len(FAKE.calls), CLOCK.skipped
    with _debits() as took, patch.object(events, "publish", published.append), _walk_trace() as (batches, results):
        _mark_all(WALKER)
    assert results == [{"success": True, "failed": 0}], results
    patches = _patches(n)
    assert sorted(p for p, _b in patches) == sorted(f"/v1/chats/{u}" for u in WALK_FANS), len(patches)
    assert {b["isRead"] for _p, b in patches} == {True}
    assert all(FAKE.chat_read(WALKER, u) for u in WALK_FANS)
    acked = [f for b in batches for f in b]
    assert batches and max(map(len, batches)) <= 50 and sorted(acked) == sorted(_fan(WALKER, u) for u in WALK_FANS)
    lists = [q for m, p, _b, q in FAKE.calls[n:] if (m, p) == ("GET", "/v1/chats")]
    assert len(lists) == 3 and sum("cursor" not in q for q in lists) == 1, lists
    assert all(q.get("filter") == "unread" and int(q["size"]) <= 50 for q in lists), lists
    assert {prio for prio, _t in took} == {P3}, {prio for prio, _t in took}
    assert sum(t[P0] + t[P1] + t[P2] for _p, t in took) == 0, took
    assert sum(t[P3] for _p, t in took) == len(lists) + 120, sum(t[P3] for _p, t in took)
    assert CLOCK.skipped - skipped >= 3 * fanvue_client.WINDOW_S, "120+ points ran inside P3's 30-point share"
    assert set(_walk_rows().values()) == {0}, _walk_rows()
    assert _read_events(published) == [(f, 0) for f in acked], _read_events(published)[:5]


def case_mark_all_reports_a_loop_and_acks_each_selected_fan_once():
    client = fanvue_backend.get_client(WALKER)
    fan = WALK_FANS[0]
    page = {"data": [{"user": {"uuid": fan}}], "nextCursor": "again"}
    batches = []
    with patch.object(client, "_request", side_effect=[page, page]) as request, \
            patch.object(client, "_mark", return_value=True) as mark:
        got = client.mark_all_chats_read(on_batch=batches.append, wanted=lambda _fan: True)
    assert got == {"success": False, "failed": 0}
    assert request.call_count == 2 and mark.call_count == 1
    assert batches == [[_fan(WALKER, fan)]], batches


def case_a_second_mark_all_while_one_walks_joins_it_and_the_slot_frees_only_when_the_thread_exits():
    started: list[str] = []
    release = threading.Event()

    def slow(*, on_batch, wanted):
        started.append("walk")
        release.wait(10)
        return {"success": True}

    async def start(times: int) -> None:
        for _ in range(times):
            read_flip.mark_all_in_background("walk-twice", slow)
    asyncio.run(start(2))
    deadline = time.monotonic() + 10
    while not started:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert started == ["walk"] and "walk-twice" in read_flip._walks, started
    release.set()
    _wait_walk("walk-twice")
    asyncio.run(start(1))
    _wait_walk("walk-twice")
    assert started == ["walk", "walk"], started


def case_a_shutdown_stops_a_running_walk_at_its_next_chat():
    seen: list[int] = []

    def walk(*, on_batch, wanted):
        for fan in range(1, 100):
            seen.append(fan)
            if fan == 3:
                read_flip.stop_walks()
            wanted(fan)
        return {"success": True}

    async def start() -> None:
        read_flip.mark_all_in_background("walk-stop", walk)
    asyncio.run(start())
    _wait_walk("walk-stop")
    assert seen == [1, 2, 3], seen


def _short_fans() -> dict[str, int]:
    return {u: _fan(SHORT, u) for u in SHORT_FANS}


def _db(aid: str, fans) -> list[int | None]:
    async def read() -> list[int | None]:
        out = []
        for f in fans:
            chat = await _chat(aid, f)
            out.append(None if chat is None else chat.unread_count)
        return out
    return asyncio.run(read())


def _settle_rows(aid: str, fans: list[int]) -> None:
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    _inbox(aid, refresh=True)
    deadline = time.monotonic() + 10
    while None in _db(aid, fans):
        assert time.monotonic() < deadline, "the fresh chat read never reached the chats table"
        time.sleep(0.05)


def case_a_failed_patch_in_mark_all_is_counted_the_walk_goes_on_and_the_next_poll_heals_the_row():
    fans = _short_fans()
    _settle_rows(SHORT, list(fans.values()))
    assert _db(SHORT, fans.values()) == [1, 1, 1, 1]
    bad = SHORT_FANS[1]
    FAKE.fail(500, {"error": "boom"}, path=f"/v1/chats/{bad}")
    with _walk_trace() as (batches, results):
        _mark_all(SHORT)
    assert results == [{"success": False, "failed": 1}], results
    assert [FAKE.chat_read(SHORT, u) for u in SHORT_FANS] == [True, False, True, True]
    assert fans[bad] not in [f for b in batches for f in b], batches
    assert _db(SHORT, fans.values()) == [0, 1, 0, 0]

    assert HTTP.post(f"/admin/messages/{SHORT}/{fans[bad]}/mark-read").status_code == 200
    assert _db(SHORT, [fans[bad]]) == [0]
    published: list[dict] = []
    settle = asyncio.run(read_flip.snapshot(SHORT))
    rows = fanvue_backend.get_client(SHORT).list_chats(limit=50)["list"]
    with patch.object(events, "publish", published.append):
        asyncio.run(settle(rows))
    assert _db(SHORT, fans.values()) == [0, 1, 0, 0]
    assert _read_events(published) == [(fans[bad], 1)], _read_events(published)


def case_a_walk_longer_than_the_flip_keep_window_still_marks_and_clears_every_chat():
    fans = _short_fans()
    FAKE.creators[SHORT].marked_unread.update(SHORT_FANS)
    for f in fans.values():
        asyncio.run(read_flip.set_local_unread(SHORT, fan_id=f, value=1))
    real_now, real_mark = read_flip.now_ms, fanvue_backend.FanvueShimClient.mark_all_chats_read
    shift = [0]

    def mark(self, *, on_batch, wanted):
        def late(fan):
            shift[0] = read_flip.FLIP_KEEP_MS + 1000
            return wanted(fan)
        return real_mark(self, on_batch=on_batch, wanted=late)
    try:
        with patch.object(read_flip, "now_ms", lambda: real_now() + shift[0]), \
                patch.object(fanvue_backend.FanvueShimClient, "mark_all_chats_read", mark):
            _mark_all(SHORT)
    finally:
        read_flip._flips.pop(SHORT, None)
    assert shift[0] and all(FAKE.chat_read(SHORT, u) for u in SHORT_FANS)
    assert _db(SHORT, fans.values()) == [0, 0, 0, 0]


def case_a_mark_unread_during_batch_one_on_a_chat_a_later_batch_selects_stays_unread():
    FAKE.creators[WALKER].marked_unread.update(WALK_FANS)
    first_page = {c["user"]["uuid"] for c in fanvue_backend.get_client(WALKER)._get(
        "/v1/chats", {"filter": "unread", "size": 50})["data"]}
    target = next(u for u in WALK_FANS if u not in first_page)
    fan = _fan(WALKER, target)
    real_mark, marks = fanvue_backend.FanvueShimClient._mark, []

    def mark(self, chat, read, *a, **kw):
        if read and self._account_id == WALKER:
            marks.append(chat)
            if len(marks) == 2:
                r = HTTP.delete(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": WALKER})
                assert r.status_code == 200, r.text
        return real_mark(self, chat, read, *a, **kw)
    n = len(FAKE.calls)
    with patch.object(fanvue_backend.FanvueShimClient, "_mark", mark), _walk_trace() as (batches, results):
        _mark_all(WALKER)
    assert results == [{"success": True, "failed": 0}] and len(batches) >= 2, (results, len(batches))
    assert f"/v1/chats/{target}" not in [p for p, b in _patches(n) if b["isRead"]]
    assert not FAKE.chat_read(WALKER, target) and fan not in [f for b in batches for f in b]
    assert _db(WALKER, [fan]) == [1]


def case_mark_all_skips_a_chat_whose_explicit_flip_is_newer_than_its_selection():
    fans = _short_fans()
    FAKE.creators[SHORT].marked_unread.update(SHORT_FANS)
    held = SHORT_FANS[2]
    flip = read_flip._begin(SHORT, fans[held])
    n = len(FAKE.calls)
    try:
        with _walk_trace() as (batches, results):
            _mark_all(SHORT)
    finally:
        read_flip._land(SHORT, flip)
    assert results == [{"success": True, "failed": 0}], results
    assert sorted(p for p, _b in _patches(n)) == sorted(f"/v1/chats/{u}" for u in SHORT_FANS if u != held)
    assert fans[held] not in [f for b in batches for f in b], batches
    assert not FAKE.chat_read(SHORT, held)

    first = fans[SHORT_FANS[0]]
    at = read_flip.now_ms() - 10
    asyncio.run(read_flip.set_local_unread(SHORT, fan_id=first, value=1))
    read_flip._land(SHORT, read_flip._begin(SHORT, first))
    asyncio.run(read_flip._ack_walk(SHORT, [first], at))
    assert _db(SHORT, [first]) == [1]


class _Ticker:
    def __init__(self) -> None:
        self._parked = asyncio.Event()
        self._go = asyncio.Event()

    async def sleep(self, _s: float) -> None:
        self._parked.set()
        await self._go.wait()
        self._go.clear()

    async def parked(self) -> None:
        await asyncio.wait_for(self._parked.wait(), 30)
        self._parked.clear()

    async def tick(self) -> None:
        self._go.set()
        await self.parked()


_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


async def _db_unread(fan: int) -> int:
    chat = await _chat(A, fan)
    return chat.unread_count


async def _counts(fans: list[int]) -> list[int]:
    rows = await asyncio.to_thread(_inbox)
    return [_row(rows, f)["unreadMessagesCount"] for f in fans]


async def case_the_api_unread_count_wins_over_the_local_guess_on_fanvue_both_ways():
    clears, keeps, by_hand = _uuid(0xF, 0x61), _uuid(0xF, 0x62), _uuid(0xF, 0x63)
    for n, f in enumerate((clears, keeps, by_hand)):
        FAKE.add_fan(A, f, f"api_fan_{n}", f"Api Fan {n}")
    fans = {f: _fan(A, f) for f in (clears, keeps, by_hand)}
    trio = [fans[f] for f in (clears, keeps, by_hand)]
    published: list[dict] = []
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        now = datetime.now(timezone.utc)
        for f in (clears, keeps):
            FAKE.add_message(A, f, str(uuid.uuid4()), now - timedelta(seconds=30), from_creator=False, text="hi?")
        FAKE.add_message(A, by_hand, str(uuid.uuid4()), now - timedelta(seconds=20), from_creator=True, text="yo")
        await ticker.tick()
        await _drain()
        await asyncio.to_thread(_inbox, refresh=True)
        await _drain()
        assert await _counts(trio) == [1, 1, 0]
        assert [await _db_unread(fans[f]) for f in (clears, keeps)] == [1, 1]

        for f in (clears, keeps):
            r = await asyncio.to_thread(HTTP.post, f"/api/of/v2/chats/{fans[f]}/messages",
                                        headers={"X-Account-Id": A}, json={"text": "here"})
            assert r.status_code == 200, r.text
        assert [await _db_unread(fans[f]) for f in (clears, keeps)] == [0, 0], "a reply clears unread"
        assert await read_flip.follow_platform_unread(A, [{"withUser": {"id": fans[keeps]}, "lastMessage": {
            "id": (await _chat(A, fans[keeps])).last_message_id}, "unreadMessagesCount": 1}], await read_flip.capture(A), "poll") == []
        for f in (clears, keeps):
            read_flip._flips[A][fans[f]].landed_ms -= read_flip.FLIP_SETTLE_MS + 1
        FAKE.creators[A].marked_unread.add(keeps)

        with patch.object(events, "publish", published.append):
            for _ in range(2):
                await ticker.tick()
                await _drain()
        assert [await _db_unread(fans[f]) for f in (clears, keeps)] == [0, 1]
        assert _read_events(published) == [(fans[keeps], 1)], _read_events(published)
        assert await _counts(trio) == [0, 1, 0]

        FAKE._read_all(FAKE.creators[A], keeps)
        FAKE.creators[A].marked_unread.add(by_hand)
        published.clear()
        with patch.object(events, "publish", published.append):
            await ticker.tick()
            await _drain()
        assert relay_cache.peek("list_chats", A, _INBOX_KEY) is None, "a moved count busts the held window"
        assert [await _db_unread(f) for f in trio] == [0, 0, 1]
        assert sorted(_read_events(published)) == sorted([(fans[keeps], 0), (fans[by_hand], 1)]), published
        assert await _counts(trio) == [0, 0, 1]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def case_landed_flips_are_pruned_past_the_keep_window_on_land_and_on_read():
    old = read_flip._begin("prune-acct", 1)
    read_flip._land("prune-acct", old)
    old.landed_ms -= read_flip.FLIP_KEEP_MS + 1
    read_flip._land("prune-acct", read_flip._begin("prune-acct", 2))
    assert set(read_flip._flips["prune-acct"]) == {2}
    stale = read_flip._flips["prune-acct"][2]
    stale.landed_ms -= read_flip.FLIP_KEEP_MS + 1
    assert not read_flip._newer("prune-acct", 3, read_flip.now_ms())
    assert "prune-acct" not in read_flip._flips
    assert read_flip._newer("prune-acct", 3, stale.landed_ms)
    assert not read_flip._newer("prune-acct", 3, stale.landed_ms + 1)


def case_newer_from_the_walk_thread_never_races_the_loop_landing_and_pruning_flips():
    errors: list[BaseException] = []
    done = threading.Event()

    def reader() -> None:
        while not done.is_set():
            try:
                for fan in range(0, 500, 7):
                    read_flip._newer("race-acct", fan, read_flip.now_ms())
            except BaseException as e:  # noqa: BLE001
                errors.append(e)
                return
    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    t = threading.Thread(target=reader)
    t.start()
    try:
        for _ in range(200):
            flips = [read_flip._begin("race-acct", f) for f in range(500)]
            for flip in flips:
                read_flip._land("race-acct", flip)
                flip.landed_ms -= read_flip.FLIP_KEEP_MS + 1
            if errors:
                break
    finally:
        done.set()
        t.join(10)
        sys.setswitchinterval(switch)
    assert errors == [], errors[:1]


class _OneCall:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def mark_all_chats_read(self):
        self.calls.append("mark_all_chats_read")
        return {"success": True}


def case_onlyfans_and_fansly_keep_the_one_call_mark_all_and_their_writes_leave_no_flip_state():
    assert (platforms.ONLYFANS.unread_follows_api, platforms.FANSLY.unread_follows_api,
            platforms.FANVUE.unread_follows_api) == (False, False, True)
    account_registry.save_meta("8560", {"id": "8560", "platform": "fansly", "nickname": "Fs"})
    for aid in ("8561", "8560"):
        client = _OneCall()
        with patch.object(server, "_get_client", lambda *_a, c=client: c), \
                patch.object(server, "_resolve_account_id", lambda *_a, a=aid: a):
            assert asyncio.run(server.of_mark_all_chats_read()) == {"success": True}
        assert client.calls == ["mark_all_chats_read"] and aid not in read_flip._walks, (aid, client.calls)
        asyncio.run(read_flip.write(aid, 5, lambda: {"success": True}))
        assert aid not in read_flip._flips, read_flip._flips.get(aid)
    assert read_flip.follows_api(A)


if __name__ == "__main__":
    _harness.run()
