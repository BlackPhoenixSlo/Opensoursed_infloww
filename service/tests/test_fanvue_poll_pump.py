#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_poll_pump_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import threading  # noqa: E402
from datetime import timedelta  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import account_health  # noqa: E402
import event_transcoder  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import secrets_store  # noqa: E402
from automations._typing_hold import hold_with_typing  # noqa: E402
import of_ws  # noqa: E402
import relay_cache  # noqa: E402
import relay_hooks  # noqa: E402
import webhook_dispatch  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Message, Transaction  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import _THREAD_DAY, FakeFanvue, _Response, _uuid  # noqa: E402
from fanvue_client import P1, P2, P3, TYPING_FLOOR, WINDOW_S  # noqa: E402
import fanvue_poll  # noqa: E402
from fanvue_poll import CURSOR_FILENAME  # noqa: E402
from fanvue_shim import PAGE_MAX  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN1, FAN2, FAN4 = _uuid(0xF, 1), _uuid(0xF, 2), _uuid(0xF, 4)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_THREAD = re.compile(r"/v1/chats/[0-9a-f-]{36}/messages")
_MONEY = {"price", "tipAmount", "isTip", "isOpened", "openedAt", "purchasedAt", "pricing", "tipSource", "isFree"}
_WINDOW = (20, 0, "recent")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")


def _consented() -> dict:
    return FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                    data={"grant_type": "authorization_code",
                                          "code": FAKE.consent(A, _challenge, _REDIRECT),
                                          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()


def _relink() -> None:
    GrantStore(fanvue_backend.session_path(A)).write_next(_consented(), FAKE.client_id)
    fanvue_backend.drop(A)


_tokens = _consented()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

_hooked: list[tuple] = []


async def _on_inbound(account_id, fan_id, message_id):
    _hooked.append((account_id, fan_id, message_id))


webhook_dispatch.on_inbound_message = _on_inbound  # type: ignore[assignment]

_images: list[tuple] = []


async def _on_image(account_id, fan_id, message_id, has_media=True):
    _images.append((account_id, fan_id, message_id, has_media))


webhook_dispatch.on_inbound_image = _on_image  # type: ignore[assignment]

_frames: list[dict] = []
_real_broadcast = server._broadcast_event


async def _recording_broadcast(event):
    _frames.append(event)
    await _real_broadcast(event)


server._broadcast_event = _recording_broadcast


class _Ticker:
    def __init__(self) -> None:
        self.asked: list[float] = []
        self._parked = asyncio.Event()
        self._go = asyncio.Event()

    async def sleep(self, s: float) -> None:
        self.asked.append(s)
        self._parked.set()
        await self._go.wait()
        self._go.clear()

    async def parked(self) -> None:
        await asyncio.wait_for(self._parked.wait(), 30)
        self._parked.clear()

    async def tick(self) -> None:
        self._go.set()
        await self.parked()


_before: list[int] = []
_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


async def _rows() -> list[Message]:
    async with get_session() as s:
        return (await s.execute(select(Message).where(Message.account_id == A))).scalars().all()


async def _txs() -> int:
    async with get_session() as s:
        return len((await s.execute(select(Transaction.id).where(Transaction.account_id == A))).scalars().all())


@contextlib.asynccontextmanager
async def _pumping():
    async with get_session() as s:
        if await s.get(Account, A) is None:
            s.add(Account(id=A, nickname="Nova"))
    CLOCK.sleep(WINDOW_S)
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    _frames.clear()
    _hooked.clear()
    _images.clear()
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        _before[:] = [r.message_id for r in await _rows()]
        yield ticker, task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _pump(add_messages) -> _Ticker:
    async with _pumping() as (ticker, _task):
        add_messages()
        await ticker.tick()
        await _drain()
    return ticker


def _frame_ids() -> list[int]:
    return [f["api2_chat_message"]["id"] for f in _frames if "api2_chat_message" in f]


def _fan(uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", uuid)


def _msg(uuid: str) -> int:
    return fanvue_ids.to_alias(A, "message", uuid)


def _queued(q: asyncio.Queue) -> list[dict]:
    out: list[dict] = []
    while not q.empty():
        item = q.get_nowait()
        out.extend(item if isinstance(item, list) else [item])
    return out


async def case_fan_message_and_creator_send_land_within_one_tick():
    client = fanvue_backend.get_client(A)
    relay_cache.invalidate("list_chats", A)
    await relay_cache.get_or_fetch("list_chats", A, _WINDOW, 300.0, lambda: client.list_chats(limit=20))
    in_uuid, out_uuid = _uuid(0x6, 1), _uuid(0x6, 2)
    later = _THREAD_DAY + timedelta(days=1)

    def add():
        FAKE.add_message(A, FAN2, in_uuid, later, from_creator=False, text="you up?")
        FAKE.add_message(A, FAN1, out_uuid, later + timedelta(seconds=5), from_creator=True, text="sent on Fanvue")

    seen: list[int] = []
    real_priority = client.api.priority
    client.api.priority = lambda: seen.append(real_priority()) or seen[-1]
    start = len(FAKE.calls)
    live = await events.subscribe(f"model:{A}", accounts=frozenset({A}))
    try:
        ticker = await _pump(add)
        frames = [f for f in _queued(live) if "api2_chat_message" in f]
    finally:
        client.api.priority = real_priority
        await events.unsubscribe(f"model:{A}", live)
    assert {f["api2_chat_message"]["id"] for f in frames} >= {_msg(in_uuid), _msg(out_uuid)}, frames
    assert {f["__account_id"] for f in frames} == {A}, frames

    assert ticker.asked[:2] == [10.0, 10.0], ticker.asked
    rows = {r.message_id: r for r in await _rows()}
    assert set(rows) - set(_before) == {_msg(in_uuid), _msg(out_uuid)}, sorted(rows)
    inbound, echo = rows[_msg(in_uuid)], rows[_msg(out_uuid)]
    assert (inbound.direction, inbound.fan_id, inbound.body) == ("in", _fan(FAN2), "you up?"), inbound
    assert (echo.direction, echo.fan_id, echo.body) == ("out", _fan(FAN1), "sent on Fanvue"), echo
    assert _hooked == [(A, _fan(FAN2), _msg(in_uuid))], _hooked
    assert _images == [], _images

    win = relay_cache.peek("list_chats", A, _WINDOW)
    by_fan = {row["withUser"]["id"]: row for row in win["list"]}
    assert by_fan[_fan(FAN2)]["lastMessage"]["id"] == _msg(in_uuid), by_fan[_fan(FAN2)]
    assert by_fan[_fan(FAN2)]["unreadMessagesCount"] == 2, by_fan[_fan(FAN2)]
    assert by_fan[_fan(FAN1)]["lastMessage"]["id"] == _msg(out_uuid), by_fan[_fan(FAN1)]
    assert by_fan[_fan(FAN1)]["lastMessage"]["fromUser"] == {"id": A}, by_fan[_fan(FAN1)]["lastMessage"]

    window = FAKE.calls[start:]
    assert any(c[:2] == ("POST", "/v1/chats/messages/batch") for c in window), window[-5:]
    assert not any(c[1].endswith("/media") for c in window), "a text-only tick asked for media"
    assert [c for c in window if FAKE.effect(c) == "write"] == []
    unmarked = [c for c in window if c[0] == "GET" and _THREAD.fullmatch(c[1]) and c[3].get("markAsRead") != "false"]
    assert unmarked == [], unmarked
    assert not any(m["isRead"] for m in FAKE.creators[A].messages[FAN2] if m["sender"] == FAN2), "a read was marked"
    assert seen and set(seen) == {P2}, ("the poller did not run at P2 only", seen)


async def case_every_published_frame_for_a_uuid_creator_carries_its_uuid_string():
    q = await events.subscribe(f"model:{A}", accounts=frozenset({A}))
    try:
        await events.publish_db_message(account_id=A, fan_id=_fan(FAN1), message_id=7, body="always")
        events.publish_state("creator_warmed", account_id=A, at="x")
        await events.publish_chat_responded(account_id=A, fan_id=_fan(FAN1), employee_id=None)
        await events.announce_transaction(A, _fan(FAN2))
        got = _queued(q)
    finally:
        await events.unsubscribe(f"model:{A}", q)
    assert [events.ed.first_key(f) for f in got] == [
        "api2_chat_message", "creator_warmed", "chat_responded", "transaction_recorded"], got
    assert [f["__account_id"] for f in got] == [A] * 4, got
    assert got[0]["api2_chat_message"]["fromUser"]["id"] == A, got[0]


async def case_money_fields_never_reach_the_transcoder_and_bank_nothing():
    tip_uuid = _uuid(0x6, 3)
    later = _THREAD_DAY + timedelta(days=2)

    def add():
        FAKE.add_message(A, FAN2, tip_uuid, later, from_creator=False, text="a tip for you", type="TIP",
                         extra={"pricing": {"USD": {"price": 1500}}, "tipSource": "MESSAGE",
                                "purchasedAt": "2026-11-22T09:00:00.000Z"})

    await _pump(add)

    frames = [f["api2_chat_message"] for f in _frames if "api2_chat_message" in f]
    assert len(frames) == 1, _frames
    assert frames[0]["id"] == _msg(tip_uuid) and frames[0]["fromUser"]["id"] == _fan(FAN2), frames[0]
    assert not _MONEY & set(frames[0]), sorted(frames[0])
    row = next(r for r in await _rows() if r.message_id == _msg(tip_uuid))
    assert (row.direction, row.price_cents, row.is_tip) == ("in", 0, False), row
    assert await _txs() == 0



async def case_our_echo_keeps_its_offer_price_unpaid_and_banks_nothing():
    offer_uuid = _uuid(0x6, 4)
    later = _THREAD_DAY + timedelta(days=2, hours=1)

    def add():
        FAKE.add_message(A, FAN1, offer_uuid, later, from_creator=True, text="unlock me",
                         extra={"pricing": {"USD": {"price": 1500}}})

    await _pump(add)

    frames = [f["api2_chat_message"] for f in _frames if "api2_chat_message" in f]
    assert len(frames) == 1 and "fromUser" not in frames[0] and frames[0]["price"] == 15.0, frames
    assert not (_MONEY - {"price"}) & set(frames[0]), sorted(frames[0])
    row = next(r for r in await _rows() if r.message_id == _msg(offer_uuid))
    assert (row.direction, row.price_cents, row.is_paid, row.is_tip) == ("out", 1500, False, False), row
    assert await _txs() == 0


async def case_a_failed_batch_reads_its_chat_alone_the_same_tick_and_a_new_chat_at_the_horizon_is_read_whole():
    at = _THREAD_DAY + timedelta(days=3)
    horizon, new_first, known = _uuid(0x6, 0x21), _uuid(0x6, 0x20), _uuid(0x6, 0x22)
    FAKE.add_message(A, FAN1, horizon, at, from_creator=False, text="newest before connect")
    FAKE.add_fan(A, FAN4, "birch_fan", "Birch Rider")
    real_batch, failed = FAKE._batch, []

    def flaky(c, body):
        if "sinceMessageUuid" not in body and not failed:
            failed.append(body["chatUuids"])
            return _Response(503, {"error": "unavailable"})
        return real_batch(c, body)

    FAKE._batch = flaky
    try:
        async with _pumping() as (ticker, _task):
            assert of_ws.connected_since(A) is not None
            FAKE.add_message(A, FAN2, known, at + timedelta(seconds=5), from_creator=False, text="known chat")
            FAKE.add_message(A, FAN4, new_first, at, from_creator=False, text="new chat, same ms as the horizon")
            start = len(FAKE.calls)
            await ticker.tick()
            await _drain()
            assert failed == [[FAN4]], failed
            assert _frame_ids() == [_msg(known), _msg(new_first)], _frame_ids()
            assert of_ws.connected_since(A) is not None
            solo = [c for c in FAKE.calls[start:] if c[0] == "GET" and c[1] == f"/v1/chats/{FAN4}/messages"]
            assert [c[3].get("markAsRead") for c in solo] == ["false"], solo
    finally:
        FAKE._batch = real_batch

    rows = {r.message_id: r for r in await _rows()}
    assert (rows[_msg(known)].fan_id, rows[_msg(new_first)].fan_id) == (_fan(FAN2), _fan(FAN4)), rows


def _media_calls(start: int) -> list[tuple]:
    return [c for c in FAKE.calls[start:] if c[0] == "GET" and c[1].endswith("/media")]


def _resolver(message_uuid: str) -> str:
    return f"/v1/chats/{FAN2}/messages/{message_uuid}/media"


async def case_a_fan_photo_lands_with_its_media_and_fires_the_image_hook_only():
    client = fanvue_backend.get_client(A)
    photo_uuid, media_uuid = _uuid(0x6, 0x30), _uuid(0x6, 0x31)
    at = _THREAD_DAY + timedelta(days=4)

    def add():
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="")

    seen: list[int] = []
    real_priority = client.api.priority
    client.api.priority = lambda: seen.append(real_priority()) or seen[-1]
    start = len(FAKE.calls)
    try:
        await _pump(add)
    finally:
        client.api.priority = real_priority

    frame = next(f["api2_chat_message"] for f in _frames if "api2_chat_message" in f)
    media_alias = fanvue_ids.to_alias(A, "media", media_uuid)
    assert frame["mediaCount"] == 1 and [m["id"] for m in frame["media"]] == [media_alias], frame
    assert frame["media"][0]["type"] == "photo" and frame["media"][0]["files"]["full"]["url"] in FAKE.cdn_files, frame
    row = next(r for r in await _rows() if r.message_id == _msg(photo_uuid))
    assert (row.direction, row.fan_id, row.media_count) == ("in", _fan(FAN2), 1), row
    assert json.loads(row.media_ids) == [media_alias], row.media_ids
    assert _images == [(A, _fan(FAN2), _msg(photo_uuid), True)], _images
    assert _hooked == [], _hooked
    calls = _media_calls(start)
    assert [c[1] for c in calls] == [_resolver(photo_uuid)], calls
    assert calls[0][3]["mediaUuids"] == media_uuid and "main" in calls[0][3]["variants"].split(","), calls
    assert seen and set(seen) == {P2}, ("the media read did not run at P2", seen)
    assert not _UUID.search(json.dumps(frame)), frame


async def case_a_failed_media_read_still_lands_the_photo_and_fires_the_words_hook():
    photo_uuid, media_uuid = _uuid(0x6, 0x32), _uuid(0x6, 0x33)
    at = _THREAD_DAY + timedelta(days=5)

    def add():
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="look")
        FAKE.fail(503, {"error": "unavailable"}, path=_resolver(photo_uuid))

    start = len(FAKE.calls)
    ticker = await _pump(add)

    assert ticker.asked[:2] == [10.0, 10.0], ticker.asked
    row = next(r for r in await _rows() if r.message_id == _msg(photo_uuid))
    assert (row.direction, row.body, row.media_count) == ("in", "look", 1), row
    assert json.loads(row.media_ids) == [], row.media_ids
    assert _hooked == [(A, _fan(FAN2), _msg(photo_uuid))], _hooked
    assert _images == [], _images
    assert len(_media_calls(start)) == 1, FAKE.calls[start:]


async def case_a_malformed_media_body_lands_the_photo_with_the_words_hook_and_the_tick_goes_on():
    photo_uuid, media_uuid = _uuid(0x6, 0x34), _uuid(0x6, 0x35)
    at = _THREAD_DAY + timedelta(days=6)

    def add():
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="see")
        FAKE.fail(200, ["not", "a", "map"], path=_resolver(photo_uuid))

    ticker = await _pump(add)

    assert ticker.asked[:2] == [10.0, 10.0], ticker.asked
    assert _frame_ids() == [_msg(photo_uuid)], _frames
    row = next(r for r in await _rows() if r.message_id == _msg(photo_uuid))
    assert (row.body, row.media_count, json.loads(row.media_ids)) == ("see", 1, []), row
    assert _hooked == [(A, _fan(FAN2), _msg(photo_uuid))] and _images == [], (_hooked, _images)


async def case_only_declared_media_attaches_once_and_nothing_else_gets_an_alias():
    photo_uuid, own, second, undeclared = (_uuid(0x6, n) for n in (0x36, 0x37, 0x38, 0x39))
    at = _THREAD_DAY + timedelta(days=7)

    def add():
        FAKE.add_chat_media(A, FAN2, own, photo_uuid, FAN2, at)
        FAKE.add_chat_media(A, FAN2, second, photo_uuid, FAN2, at)
        FAKE.add_chat_media(A, FAN2, undeclared, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="",
                         extra={"mediaUuids": [own, second, own]})

    start = len(FAKE.calls)
    await _pump(add)

    frame = next(f["api2_chat_message"] for f in _frames if "api2_chat_message" in f)
    assert [m["id"] for m in frame["media"]] == [fanvue_ids.to_alias(A, "media", u) for u in (own, second)], frame
    assert frame["mediaCount"] == 2, frame
    assert [c[3]["mediaUuids"] for c in _media_calls(start)] == [f"{own},{second}"], _media_calls(start)
    assert fanvue_ids.lookup(A, "media", undeclared) is None
    assert _images == [(A, _fan(FAN2), _msg(photo_uuid), True)], _images


async def case_a_photo_the_batch_reads_again_below_its_chats_cursor_costs_no_media_read():
    photo_uuid, media_uuid = _uuid(0x6, 0x3A), _uuid(0x6, 0x3B)
    text1, text2 = _uuid(0x6, 0x3C), _uuid(0x6, 0x3D)
    at = _THREAD_DAY + timedelta(days=8)
    async with _pumping() as (ticker, _task):
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="")
        await ticker.tick()
        await _drain()
        assert _frame_ids() == [_msg(photo_uuid)], _frames
        FAKE.add_message(A, FAN1, text1, at + timedelta(minutes=1), from_creator=False, text="hi")
        FAKE.add_message(A, FAN2, text2, at + timedelta(minutes=2), from_creator=False, text="there")
        start = len(FAKE.calls)
        await ticker.tick()
        await _drain()
    batch = [c for c in FAKE.calls[start:] if c[1] == "/v1/chats/messages/batch"]
    assert batch and batch[0][2].get("sinceMessageUuid") not in (None, photo_uuid), batch
    assert sorted(_frame_ids()) == sorted([_msg(photo_uuid), _msg(text1), _msg(text2)]), _frame_ids()
    assert _media_calls(start) == [], _media_calls(start)


async def case_junk_variants_inside_a_media_item_never_abort_the_tick():
    photo_uuid, media_uuid = _uuid(0x6, 0x50), _uuid(0x6, 0x51)
    at = _THREAD_DAY + timedelta(days=8, hours=12)

    def add():
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="")
        FAKE.fail(200, {"results": {media_uuid: {"uuid": media_uuid, "status": "ready", "variants": [None, "x"]}},
                        "errors": []}, path=_resolver(photo_uuid))

    ticker = await _pump(add)

    assert ticker.asked[:2] == [10.0, 10.0], ticker.asked
    row = next(r for r in await _rows() if r.message_id == _msg(photo_uuid))
    assert json.loads(row.media_ids) == [fanvue_ids.to_alias(A, "media", media_uuid)], row.media_ids
    assert _images == [(A, _fan(FAN2), _msg(photo_uuid), True)] and _hooked == [], (_images, _hooked)


async def case_every_declared_item_erroring_keeps_the_declared_count_and_fires_the_words_hook():
    photo_uuid, media_uuid = _uuid(0x6, 0x52), _uuid(0x6, 0x53)
    at = _THREAD_DAY + timedelta(days=8, hours=18)

    def add():
        FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
        FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="")
        FAKE.fail(200, {"results": {media_uuid: None}, "errors": [{"uuid": media_uuid, "error": "not_found"}]},
                  path=_resolver(photo_uuid))

    await _pump(add)

    row = next(r for r in await _rows() if r.message_id == _msg(photo_uuid))
    assert (row.media_count, json.loads(row.media_ids)) == (1, []), row
    assert _hooked == [(A, _fan(FAN2), _msg(photo_uuid))] and _images == [], (_hooked, _images)


async def case_a_dead_grant_on_the_media_read_flags_the_creator_and_parks_the_pump():
    photo_uuid, media_uuid = _uuid(0x6, 0x3E), _uuid(0x6, 0x3F)
    at = _THREAD_DAY + timedelta(days=9)
    try:
        async with _pumping() as (ticker, task):
            FAKE.add_chat_media(A, FAN2, media_uuid, photo_uuid, FAN2, at)
            FAKE.add_message(A, FAN2, photo_uuid, at, from_creator=False, text="")
            FAKE.fail(401, {"error": "unauthorized"}, path=_resolver(photo_uuid), times=2)
            ticker._go.set()
            assert await asyncio.wait_for(asyncio.shield(task), 30) is True
        assert await account_health.is_session_dead(A)
    finally:
        _relink()
        await account_health.clear_session_dead(A)


def _cursor_file() -> Path:
    return account_registry.account_dir(A) / CURSOR_FILENAME


def _cursor(fan_uuid: str) -> int | None:
    got = json.loads(_cursor_file().read_text())["cursors"].get(str(_fan(fan_uuid)))
    return max(got["edge"]) if got else None


def _since(fan_uuid: str) -> int | None:
    got = json.loads(_cursor_file().read_text())["cursors"].get(str(_fan(fan_uuid)))
    return got["base"][0] if got and got["base"] else None


def _gaps() -> dict[int, int]:
    return {int(a): fan for a, (fan, _at) in json.loads(_cursor_file().read_text())["gaps"].items()}


@contextlib.contextmanager
def _dropping(times: dict[str, int]):
    real = events_persist.enqueue

    def lossy(account_id, event_type, persistable, event, prior=events_persist.ed.InboxRowUnpatched.VALUE):
        mid = (event.get("api2_chat_message") or {}).get("id")
        hit = next((u for u in times if fanvue_ids.lookup(A, "message", u) == mid), None)
        if hit is not None and times[hit] > 0:
            times[hit] -= 1
            return
        real(account_id, event_type, persistable, event, prior)

    events_persist.enqueue = lossy
    try:
        yield
    finally:
        events_persist.enqueue = real


async def _row_counts(ids: list[int]) -> dict[int, int]:
    async with get_session() as s:
        got = (await s.execute(select(Message.message_id, func.count()).where(
            Message.account_id == A, Message.message_id.in_(ids)).group_by(Message.message_id))).all()
    return {mid: n for mid, n in got}


async def case_a_dropped_persist_item_is_re_emitted_once_then_held_as_a_gap_the_sweep_stores_as_history():
    once, twice, after = _uuid(0x7, 1), _uuid(0x7, 2), _uuid(0x7, 3)
    at = _THREAD_DAY + timedelta(days=10)
    async with _pumping() as (ticker, _task):
        await ticker.tick()
        with _dropping({once: 1, twice: 2}):
            FAKE.add_message(A, FAN2, once, at, from_creator=False, text="dropped once")
            FAKE.add_message(A, FAN1, twice, at + timedelta(seconds=1), from_creator=False, text="dropped twice")
            await ticker.tick()
            await _drain()
            assert sorted(_frame_ids()) == [_msg(once), _msg(twice)], _frame_ids()
            assert await _row_counts([_msg(once), _msg(twice)]) == {} and _hooked == [], _hooked
            await ticker.tick()
            await _drain()
            assert sorted(_frame_ids()) == [_msg(once)] * 2 + [_msg(twice)] * 2, _frame_ids()
            await ticker.tick()
            await _drain()
        assert (_cursor(FAN2), _cursor(FAN1)) == (_msg(once), _msg(twice)), (_cursor(FAN2), _cursor(FAN1))
        assert _gaps() == {_msg(twice): _fan(FAN1)}, _gaps()
        swept = [c for c in FAKE.calls if c[0] == "GET" and c[1] == f"/v1/chats/{FAN1}/messages"]
        assert swept and swept[-1][3].get("markAsRead") == "false" and "sentBefore" in swept[-1][3], swept[-1:]
        assert await _row_counts([_msg(twice)]) == {_msg(twice): 1}, "the gap sweep did not store the held row"
        FAKE.add_message(A, FAN1, after, at + timedelta(minutes=1), from_creator=False, text="newer than the gap")
        await ticker.tick()
        await _drain()
        await ticker.tick()
        await _drain()
        assert (_cursor(FAN1), _gaps()) == (_msg(after), {}), (_cursor(FAN1), _gaps())
    assert sorted(_frame_ids()) == sorted([_msg(once)] * 2 + [_msg(twice)] * 2 + [_msg(after)]), _frame_ids()
    assert sorted(_hooked) == sorted([(A, _fan(FAN2), _msg(once)), (A, _fan(FAN1), _msg(after))]), _hooked
    assert await _row_counts([_msg(u) for u in (once, twice, after)]) == {_msg(u): 1 for u in (once, twice, after)}


async def case_a_crash_after_half_a_page_leaves_no_gap_and_one_row_per_message():
    page = [_uuid(0x7, 0x10 + i) for i in range(4)]
    at = _THREAD_DAY + timedelta(days=11)

    async def crash_on_third(event):
        if "api2_chat_message" in event and len(_frame_ids()) == 2:
            raise asyncio.CancelledError
        await _recording_broadcast(event)

    async with _pumping() as (ticker, task):
        for i, u in enumerate(page):
            FAKE.add_message(A, FAN2, u, at + timedelta(seconds=i), from_creator=False, text=f"part {i}")
        server._broadcast_event = crash_on_third
        try:
            ticker._go.set()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            server._broadcast_event = _recording_broadcast
        await _drain()
    ids = [_msg(u) for u in page]
    assert _frame_ids() == ids[:2] and sorted(_hooked) == [(A, _fan(FAN2), m) for m in ids[:2]], (_frame_ids(), _hooked)
    assert await _row_counts(ids) == {m: 1 for m in ids[:2]}

    async with _pumping() as (ticker, _task):
        await ticker.tick()
        await _drain()
    assert await _row_counts(ids) == {m: 1 for m in ids}
    assert _frame_ids() == [] and _hooked == [], (_frame_ids(), _hooked)
    assert _cursor(FAN2) == ids[-1]


async def case_two_overlapping_reads_fire_the_inbound_hook_once_per_message():
    first, second = _uuid(0x7, 0x20), _uuid(0x7, 0x21)
    at = _THREAD_DAY + timedelta(days=12)
    real_queue = events_persist._persist_queue
    async with _pumping() as (ticker, _task):
        held = _since(FAN2)
        events_persist._persist_queue = lanes = events_persist._Lanes(100)
        try:
            FAKE.add_message(A, FAN2, first, at, from_creator=False, text="first")
            await ticker.tick()
            await _drain()
            FAKE.add_message(A, FAN2, second, at + timedelta(seconds=1), from_creator=False, text="second")
            start = len(FAKE.calls)
            await ticker.tick()
            await _drain()
            reads = [c[2] for c in FAKE.calls[start:] if c[1] == "/v1/chats/messages/batch"]
            assert reads and reads[0]["sinceMessageUuid"] == fanvue_ids.to_uuid(A, "message", held), reads
            while (item := lanes.take()) is not None:
                await event_transcoder.transcode(item.event, item.prior)
            await _drain()
        finally:
            events_persist._persist_queue = real_queue
        await ticker.tick()
        await _drain()
    assert sorted(_hooked) == [(A, _fan(FAN2), _msg(first)), (A, _fan(FAN2), _msg(second))], _hooked
    assert _frame_ids() == [_msg(first), _msg(second)], _frame_ids()
    assert _cursor(FAN2) == _msg(second)


async def case_a_reconnect_over_older_messages_stores_them_with_no_hook_and_no_unread_bump():
    old = _uuid(0x7, 0x30)
    at = _THREAD_DAY + timedelta(days=13)
    assert _cursor(FAN2) is not None
    FAKE.add_message(A, FAN2, old, at, from_creator=False, text="sent while the poller was down")
    client = fanvue_backend.get_client(A)
    relay_cache.invalidate("list_chats", A)
    await relay_cache.get_or_fetch("list_chats", A, _WINDOW, 300.0, lambda: client.list_chats(limit=20))

    def window_row() -> dict:
        return next(r for r in relay_cache.peek("list_chats", A, _WINDOW)["list"] if r["withUser"]["id"] == _fan(FAN2))

    async def unread() -> int | None:
        async with get_session() as s:
            chat = await s.get(Chat, (A, _fan(FAN2)))
            return chat.unread_count if chat else None

    row_before, unread_before = window_row(), await unread()
    async with _pumping() as (ticker, _task):
        await ticker.tick()
        await _drain()
    row = next(r for r in await _rows() if r.message_id == _msg(old))
    assert (row.direction, row.fan_id, row.body) == ("in", _fan(FAN2), "sent while the poller was down"), row
    assert _frame_ids() == [] and _hooked == [] and _images == [], (_frame_ids(), _hooked)
    assert window_row() == row_before, (window_row(), row_before)
    assert await unread() == unread_before
    assert _cursor(FAN2) == _msg(old)


async def case_a_lost_cursor_file_costs_one_capped_catch_up_with_no_duplicates_or_repeat_hooks():
    live = _uuid(0x7, 0x40)
    at = _THREAD_DAY + timedelta(days=14)
    async with _pumping() as (ticker, _task):
        FAKE.add_message(A, FAN1, live, at, from_creator=False, text="seen before the file went")
        await ticker.tick()
        await _drain()
        await ticker.tick()
    assert _hooked == [(A, _fan(FAN1), _msg(live))], _hooked
    _cursor_file().unlink()
    start = len(FAKE.calls)
    async with _pumping() as (ticker, _task):
        catch_up = [c[2] for c in FAKE.calls[start:] if c[1] == "/v1/chats/messages/batch"]
        await ticker.tick()
        await _drain()
        after = len(FAKE.calls)
        await ticker.tick()
        await _drain()
        later = [c for c in FAKE.calls[after:] if c[1] == "/v1/chats/messages/batch"]
    assert len(catch_up) == 1 and "sinceMessageUuid" not in catch_up[0], catch_up
    assert catch_up[0]["limit"] == PAGE_MAX and 0 < len(catch_up[0]["chatUuids"]) <= PAGE_MAX, catch_up
    assert later == [], later
    assert _frame_ids() == [] and _hooked == [], (_frame_ids(), _hooked)
    counts = await _row_counts([r.message_id for r in await _rows()])
    assert set(counts.values()) == {1} and counts[_msg(live)] == 1, counts
    assert _cursor(FAN1) == _msg(live)


async def case_a_write_that_lands_during_the_commit_check_is_never_replayed():
    landed = _uuid(0x7, 0x50)
    at = _THREAD_DAY + timedelta(days=15)
    real_queue, real_committed = events_persist._persist_queue, fanvue_backend.committed
    async with _pumping() as (ticker, _task):
        events_persist._persist_queue = lanes = events_persist._Lanes(100)
        try:
            FAKE.add_message(A, FAN2, landed, at, from_creator=False, text="slow write")
            await ticker.tick()
            await _drain()

            async def lands_mid_check(aid, ids):
                before = await real_committed(aid, ids)
                while (item := lanes.take()) is not None:
                    await event_transcoder.transcode(item.event, item.prior)
                return before

            fanvue_backend.committed = lands_mid_check
            await ticker.tick()
            await _drain()
        finally:
            events_persist._persist_queue, fanvue_backend.committed = real_queue, real_committed
        await ticker.tick()
        await _drain()
    assert _frame_ids() == [_msg(landed)], _frame_ids()
    assert _hooked == [(A, _fan(FAN2), _msg(landed))], _hooked
    assert _cursor(FAN2) == _msg(landed)


@contextlib.contextmanager
def _receipts():
    got: list[int] = []

    def hook(_aid, _kind, event):
        if "api2_chat_message" in event:
            got.append(event["api2_chat_message"]["id"])

    relay_hooks.inbound_message.append(hook)
    try:
        yield got
    finally:
        relay_hooks.inbound_message.remove(hook)


async def _raw(mid: int) -> str:
    async with get_session() as s:
        return (await s.execute(select(Message.raw_json).where(
            Message.account_id == A, Message.message_id == mid))).scalar_one()


async def case_a_replay_after_its_original_wrote_the_row_fires_no_second_hook_or_receipt():
    landed = _uuid(0x7, 0x51)
    at = _THREAD_DAY + timedelta(days=15, hours=1)
    real_committed, lied = fanvue_backend.committed, []

    async def stale(aid, ids):
        got = await real_committed(aid, ids)
        if _msg(landed) in got and not lied:
            lied.append(landed)
            return got - {_msg(landed)}
        return got

    with _receipts() as receipts:
        async with _pumping() as (ticker, _task):
            FAKE.add_message(A, FAN2, landed, at, from_creator=False, text="landed already")
            await ticker.tick()
            await _drain()
            fanvue_backend.committed = stale
            try:
                await ticker.tick()
                await _drain()
            finally:
                fanvue_backend.committed = real_committed
            await ticker.tick()
            await _drain()
    assert lied and _frame_ids() == [_msg(landed)] * 2, _frame_ids()
    assert _hooked == [(A, _fan(FAN2), _msg(landed))] and receipts == [_msg(landed)], (_hooked, receipts)
    assert await _row_counts([_msg(landed)]) == {_msg(landed): 1}
    assert "__replay" not in (await _raw(_msg(landed)) or "")


async def case_a_replay_that_writes_the_row_before_its_late_original_fires_one_hook():
    late = _uuid(0x7, 0x52)
    at = _THREAD_DAY + timedelta(days=15, hours=2)
    real, parked, patched = events_persist.enqueue, [], []
    real_patch = relay_cache.patch

    def counting_patch(name, aid, *a, **kw):
        if name == "list_chats" and aid == A:
            patched.append(name)
        return real_patch(name, aid, *a, **kw)

    def park_first(account_id, event_type, persistable, event, prior=events_persist.ed.InboxRowUnpatched.VALUE):
        if (event.get("api2_chat_message") or {}).get("id") == _msg(late) and not parked:
            parked.append((event, prior))
            return
        real(account_id, event_type, persistable, event, prior)

    with _receipts() as receipts:
        async with _pumping() as (ticker, _task):
            events_persist.enqueue, relay_cache.patch = park_first, counting_patch
            try:
                FAKE.add_message(A, FAN2, late, at, from_creator=False, text="original arrives last")
                await ticker.tick()
                await _drain()
                await ticker.tick()
                await _drain()
                assert await _row_counts([_msg(late)]) == {_msg(late): 1} and len(_hooked) == 1, _hooked
                await event_transcoder.transcode(*parked[0])
                await _drain()
            finally:
                events_persist.enqueue, relay_cache.patch = real, real_patch
    assert patched == ["list_chats"], patched
    assert _frame_ids() == [_msg(late)] * 2, _frame_ids()
    assert _hooked == [(A, _fan(FAN2), _msg(late))] and receipts == [_msg(late)], (_hooked, receipts)
    assert await _row_counts([_msg(late)]) == {_msg(late): 1}
    assert "__replay" not in (await _raw(_msg(late)) or "")


async def case_siblings_landing_in_the_cursors_millisecond_after_it_was_saved_are_live_once():
    first = _uuid(0x7, 0x70)
    big, small = _uuid(0x7, 0x71), _uuid(0x7, 0x6F)
    at = _THREAD_DAY + timedelta(days=15, hours=3)
    async with _pumping() as (ticker, _task):
        FAKE.add_message(A, FAN2, first, at, from_creator=False, text="first in its ms")
        await ticker.tick()
        await _drain()
        await ticker.tick()
        assert _cursor(FAN2) == _msg(first), _cursor(FAN2)
        FAKE.add_message(A, FAN2, big, at, from_creator=False, text="later, larger uuid")
        FAKE.add_message(A, FAN2, small, at, from_creator=False, text="later, smaller uuid")
        await ticker.tick()
        await _drain()
        await ticker.tick()
        await _drain()
    ids = [_msg(u) for u in (first, big, small)]
    assert sorted(_frame_ids()) == sorted(ids), _frame_ids()
    assert sorted(_hooked) == sorted((A, _fan(FAN2), m) for m in ids), _hooked
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_a_failed_history_save_holds_the_cursor_and_stores_the_row_once_later():
    old = _uuid(0x7, 0x72)
    at = _THREAD_DAY + timedelta(days=15, hours=4)
    held = _cursor(FAN2)
    FAKE.add_message(A, FAN2, old, at, from_creator=False, text="sent while down, first save fails")
    real, raised = fanvue_backend.save_history, []

    async def broken_once(aid, fan, rows):
        if not raised:
            raised.append([r["id"] for r in rows])
            raise RuntimeError("db locked")
        await real(aid, fan, rows)

    fanvue_backend.save_history = broken_once
    try:
        async with _pumping() as (ticker, _task):
            assert raised == [[_msg(old)]] and _cursor(FAN2) == held, (raised, _cursor(FAN2), held)
            await ticker.tick()
            await _drain()
            await ticker.tick()
            await _drain()
    finally:
        fanvue_backend.save_history = real
    assert await _row_counts([_msg(old)]) == {_msg(old): 1}
    assert _frame_ids() == [] and _hooked == [], (_frame_ids(), _hooked)
    assert _cursor(FAN2) == _msg(old), _cursor(FAN2)


async def case_a_full_page_ending_inside_one_timestamp_pages_alone_and_frees_its_chat():
    fan = _uuid(0xF, 6)
    FAKE.add_fan(A, fan, "same_ms_fan", "Same Ms")
    at = _THREAD_DAY + timedelta(days=16)
    burst = [_uuid(0x8, i) for i in range(PAGE_MAX + 2)]
    try:
        async with _pumping() as (ticker, _task):
            for u in burst:
                FAKE.add_message(A, fan, u, at, from_creator=False, text=f"burst {u[-4:]}")
            await asyncio.to_thread(fanvue_backend.get_client(A).list_chats, limit=PAGE_MAX)
            await ticker.tick()
            await _drain()
            start = len(FAKE.calls)
            await ticker.tick()
            await _drain()
            reread = [c[2] for c in FAKE.calls[start:] if c[1] == "/v1/chats/messages/batch"]
    finally:
        FAKE.creators[A].messages[fan] = []
    seen = [_msg(u) for u in burst[2:]]
    assert _msg(burst[-1]) < max(seen), "the listing did not mint the head first"
    assert sorted(_frame_ids()) == sorted(seen), len(_frame_ids())
    assert sorted(m for _a, _f, m in _hooked) == sorted(seen), len(_hooked)
    assert [fanvue_ids.lookup(A, "message", u) for u in burst[:2]] == [None, None]
    assert not any(fan in r["chatUuids"] for r in reread), reread
    assert _cursor(fan) == max(seen), _cursor(fan)


async def case_an_empty_first_listing_keeps_the_first_live_message_and_a_later_new_chat_live():
    client = fanvue_backend.get_client(A)
    real_list, listed = client.list_chats, []
    first, newcomer, fan5 = _uuid(0x7, 0x60), _uuid(0x7, 0x61), _uuid(0xF, 5)
    at = _THREAD_DAY + timedelta(days=17)
    fanvue_ids.message_aliases(A, [(first, int(at.timestamp() * 1000))])

    def empty_first(**kw):
        listed.append(kw)
        return {"list": [], "hasMore": False} if len(listed) == 1 else real_list(**kw)

    client.list_chats = empty_first
    try:
        async with _pumping() as (ticker, _task):
            FAKE.add_message(A, FAN2, first, at, from_creator=False, text="first after an empty start")
            await ticker.tick()
            await _drain()
            FAKE.add_fan(A, fan5, "late_fan", "Late Fan")
            FAKE.add_message(A, fan5, newcomer, at + timedelta(minutes=1), from_creator=False, text="new chat")
            await ticker.tick()
            await _drain()
    finally:
        del client.list_chats
    assert sorted(_hooked) == sorted([(A, _fan(FAN2), _msg(first)), (A, _fan(fan5), _msg(newcomer))]), _hooked


async def case_a_restart_after_emit_before_commit_stores_the_message_once_as_history():
    lost = _uuid(0x7, 0x62)
    at = _THREAD_DAY + timedelta(days=18)
    real_queue = events_persist._persist_queue
    async with _pumping() as (ticker, _task):
        events_persist._persist_queue = events_persist._Lanes(100)
        try:
            FAKE.add_message(A, FAN2, lost, at, from_creator=False, text="emitted, then the Relay died")
            await ticker.tick()
            await _drain()
            assert _frame_ids() == [_msg(lost)], _frame_ids()
        finally:
            events_persist._persist_queue = real_queue
    assert await _row_counts([_msg(lost)]) == {} and _hooked == [], _hooked
    async with _pumping() as (ticker, _task):
        await ticker.tick()
        await _drain()
    assert await _row_counts([_msg(lost)]) == {_msg(lost): 1}
    assert _frame_ids() == [] and _hooked == [], (_frame_ids(), _hooked)
    assert _cursor(FAN2) == _msg(lost)


async def case_a_failed_cursor_write_keeps_the_replay_and_publishes_on_the_next_tick():
    lost, kept = _uuid(0x7, 0x63), _uuid(0x7, 0x64)
    at = _THREAD_DAY + timedelta(days=19)
    real_write, failed = fanvue_poll.write_atomic, []

    def broken(*_a, **_kw):
        failed.append(1)
        raise OSError("disk full")

    async with _pumping() as (ticker, _task):
        await ticker.tick()
        before = (_cursor(FAN1), _cursor(FAN2))
        with _dropping({lost: 1}):
            FAKE.add_message(A, FAN2, lost, at, from_creator=False, text="dropped")
            FAKE.add_message(A, FAN1, kept, at + timedelta(seconds=1), from_creator=False, text="kept")
            await ticker.tick()
            await _drain()
            fanvue_poll.write_atomic = broken
            try:
                await ticker.tick()
                await _drain()
            finally:
                fanvue_poll.write_atomic = real_write
            assert failed and (_cursor(FAN1), _cursor(FAN2)) == before, (failed, _cursor(FAN1), _cursor(FAN2))
            assert of_ws.connected_since(A) is not None
            await ticker.tick()
            await _drain()
    assert (_cursor(FAN1), _cursor(FAN2)) == (_msg(kept), _msg(lost)), (_cursor(FAN1), _cursor(FAN2))
    assert sorted(_frame_ids()) == sorted([_msg(lost), _msg(lost), _msg(kept)]), _frame_ids()
    assert sorted(_hooked) == sorted([(A, _fan(FAN2), _msg(lost)), (A, _fan(FAN1), _msg(kept))]), _hooked


async def case_a_batch_that_omits_the_listed_head_reads_the_chat_alone_the_same_tick():
    quiet = _uuid(0x7, 0x73)
    at = _THREAD_DAY + timedelta(days=20)
    client = fanvue_backend.get_client(A)
    real, stale = client.messages_batch, []

    def lagging(fans, **kw):
        got = real(fans, **kw)
        if not stale and _fan(FAN1) in got:
            stale.append(1)
            got[_fan(FAN1)] = [r for r in got[_fan(FAN1)] if r["id"] != _msg(quiet)]
        return got

    async with _pumping() as (ticker, _task):
        client.messages_batch = lagging
        try:
            FAKE.add_message(A, FAN1, quiet, at, from_creator=False, text="the batch lagged behind the listing")
            await ticker.tick()
            await _drain()
            assert stale and _frame_ids() == [_msg(quiet)], _frame_ids()
            await ticker.tick()
            await _drain()
        finally:
            del client.messages_batch
    assert _frame_ids() == [_msg(quiet)] and _hooked == [(A, _fan(FAN1), _msg(quiet))], (_frame_ids(), _hooked)
    assert _cursor(FAN1) == _msg(quiet)


async def case_a_rejected_anchor_reads_its_chat_unanchored_and_never_blocks_the_batch():
    on_fan1, on_fan2, later = _uuid(0x7, 0x74), _uuid(0x7, 0x75), _uuid(0x7, 0x76)
    at = _THREAD_DAY + timedelta(days=21)
    fans = {FAN1: _since(FAN1), FAN2: _since(FAN2)}
    assert None not in fans.values(), fans
    gone_fan = min(fans, key=lambda f: fanvue_ids.sent_ms(fans[f]))
    gone = fanvue_ids.to_uuid(A, "message", fans[gone_fan])
    thread = FAKE.creators[A].messages[gone_fan]
    keep = list(thread)
    thread[:] = [m for m in thread if m["uuid"] != gone]
    try:
        async with _pumping() as (ticker, _task):
            FAKE.add_message(A, FAN1, on_fan1, at, from_creator=False, text="fan1 after the anchor went")
            FAKE.add_message(A, FAN2, on_fan2, at + timedelta(seconds=1), from_creator=False, text="fan2 too")
            start = len(FAKE.calls)
            with _dropping({{FAN1: on_fan1, FAN2: on_fan2}[gone_fan]: 1}):
                await ticker.tick()
                await _drain()
            FAKE.add_message(A, gone_fan, later, at + timedelta(minutes=1), from_creator=False, text="later")
            for _ in range(3):
                await ticker.tick()
                await _drain()
            anchors = [c[2].get("sinceMessageUuid") for c in FAKE.calls[start:] if c[1] == "/v1/chats/messages/batch"]
    finally:
        thread[:] = keep + [m for m in thread if m not in keep]
    ids = sorted([_msg(on_fan1), _msg(on_fan2), _msg(later)])
    assert anchors.count(gone) == 1, anchors
    assert sorted(set(_frame_ids())) == ids and sorted(m for _a, _f, m in _hooked) == ids, (_frame_ids(), _hooked)
    assert await _row_counts(ids) == {m: 1 for m in ids}
    assert (_cursor(FAN1), _cursor(FAN2)) != (None, None) and _since(gone_fan) not in (None, fans[gone_fan])


def _typed(start: int) -> list[tuple]:
    return [c[:3] for c in FAKE.calls[start:] if c[1].endswith("/typing")]


async def case_a_typing_hold_posts_fanvues_typing_call_once_per_fan_per_10_s():
    CLOCK.skipped += WINDOW_S
    async with _pumping():
        start = len(FAKE.calls)
        for _ in range(2):
            await hold_with_typing(A, _fan(FAN1), 0.01, typing_indicator=True)
        assert _typed(start) == [("POST", f"/v1/chats/{FAN1}/typing", {})], _typed(start)
        CLOCK.skipped += fanvue_poll.TYPING_EVERY_S
        assert await of_ws.emit_typing(A, _fan(FAN1))
        assert len(_typed(start)) == 2, _typed(start)


async def case_a_manual_full_chat_sweep_spends_only_its_own_share_and_leaves_the_poller_p2():
    import automation_executor as ax
    CLOCK.skipped += WINDOW_S
    api = fanvue_backend.get_client(A).api
    bucket = api.admission()._buckets["actor"]
    real_debit = bucket.debit
    took: list[tuple[int, list[int]]] = []

    def busy_debit(prio: int, cost: int, now: float) -> list[int]:
        caps = bucket._caps()
        bucket.used[P1], bucket.used[P3] = caps[P1], caps[P3]
        took.append((prio, real_debit(prio, cost, now)))
        return took[-1][1]
    bucket.debit = busy_debit
    try:
        full = await ax.run_once(A, "scrape_chats", payload={})
        swept = list(took)
        took.clear()
        targeted = await ax.run_once(A, "scrape_chats", payload={"fan_ids": [_fan(FAN1)]})
    finally:
        bucket.debit = real_debit
    assert full["status"] == "ok" and swept, (full, swept)
    assert {prio for prio, _ in swept} == {P3} and not any(t[P2] for _, t in swept), swept
    assert targeted["status"] == "ok" and {prio for prio, _ in took} == {P1}, (targeted, took)
    CLOCK.skipped += WINDOW_S


async def case_under_the_p1_floor_a_typing_hold_posts_nothing_and_a_blocking_call_still_goes():
    CLOCK.skipped += WINDOW_S
    api = fanvue_backend.get_client(A).api
    async with _pumping():
        bucket = api.admission()._buckets["actor"]

        def drain() -> None:
            while bucket.room(P1, borrow=False) >= TYPING_FLOOR:
                api.request("GET", "/v1/users/me")
        await asyncio.to_thread(drain)
        start, slept = len(FAKE.calls), CLOCK.skipped
        await hold_with_typing(A, _fan(FAN2), 0.01, typing_indicator=True)
        assert not await of_ws.emit_typing(A, _fan(FAN2))
        assert _typed(start) == [], _typed(start)
        await asyncio.to_thread(api.request, "GET", "/v1/users/me")
        assert FAKE.calls[start:] == [("GET", "/v1/users/me", None, {})] and CLOCK.skipped == slept, FAKE.calls[start:]
        CLOCK.skipped += WINDOW_S
        assert await of_ws.emit_typing(A, _fan(FAN2)) and len(_typed(start)) == 1, _typed(start)
    CLOCK.skipped += WINDOW_S


async def case_a_typing_429_posts_once_never_sleeps_and_holds_the_fans_10_s():
    CLOCK.skipped += WINDOW_S
    async with _pumping():
        FAKE.fail(429, {"error": "rate_limited"}, path=f"/v1/chats/{FAN4}/typing", headers={"Retry-After": "0"})
        start, slept = len(FAKE.calls), CLOCK.skipped
        assert not await of_ws.emit_typing(A, _fan(FAN4))
        for _ in range(2):
            await hold_with_typing(A, _fan(FAN4), 0.01, typing_indicator=True)
        assert len(_typed(start)) == 1 and CLOCK.skipped == slept, (_typed(start), CLOCK.skipped - slept)
    CLOCK.skipped += WINDOW_S


@contextlib.contextmanager
def _slow_typing(poller):
    real, started, gate = poller.client.typing, threading.Event(), threading.Event()

    def slow(fan: int) -> None:
        started.set()
        assert gate.wait(10)
        real(fan)
    poller.client.typing = slow
    try:
        yield started, gate
    finally:
        gate.set()
        del poller.client.typing


async def _settled(poller, fan: int) -> None:
    for _ in range(500):
        ping = poller._typed.get(fan)
        if ping is None or ping.at is not None:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the typing worker never finished")


async def case_a_slow_ping_holds_its_fan_through_a_cancelled_hold_and_the_next_post_waits_10_s_after_it():
    CLOCK.skipped += WINDOW_S
    async with _pumping():
        poller = of_ws._LIVE_PUMPS[A]
        with _slow_typing(poller) as (started, gate):
            start = len(FAKE.calls)
            first = asyncio.create_task(of_ws.emit_typing(A, _fan(FAN1)))
            assert await asyncio.to_thread(started.wait, 10)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            CLOCK.skipped += fanvue_poll.TYPING_EVERY_S + 1
            assert await of_ws.emit_typing(A, _fan(FAN1))
            gate.set()
            await _settled(poller, _fan(FAN1))
        assert len(_typed(start)) == 1, _typed(start)
        assert await of_ws.emit_typing(A, _fan(FAN1)) and len(_typed(start)) == 1, _typed(start)
        CLOCK.skipped += fanvue_poll.TYPING_EVERY_S
        assert await of_ws.emit_typing(A, _fan(FAN1)) and len(_typed(start)) == 2, _typed(start)


async def case_stop_drains_a_ping_in_flight_and_no_ping_reaches_fanvue_after_it():
    CLOCK.skipped += WINDOW_S
    async with _pumping():
        poller = of_ws._LIVE_PUMPS[A]
        start = len(FAKE.calls)
        with _slow_typing(poller) as (started, gate):
            first = asyncio.create_task(poller.send_typing(_fan(FAN2)))
            assert await asyncio.to_thread(started.wait, 10)
            threading.Timer(0.2, gate.set).start()
            poller.stop()
            at_stop = len(_typed(start))
            await asyncio.gather(first, return_exceptions=True)
        assert at_stop == 1, _typed(start)
        assert not poller._post_typing(_fan(FAN4), fanvue_poll._Ping())
        dispatched: list[tuple] = []
        poller._post_typing = lambda *a: dispatched.append(a) or True
        assert not await poller.send_typing(_fan(FAN4)) and dispatched == [], dispatched
        assert len(_typed(start)) == 1, _typed(start)


async def case_a_dead_grant_flags_the_creator_and_parks_the_pump():
    assert not await account_health.is_session_dead(A)
    before = fanvue_backend.get_client(A)
    async with _pumping() as (ticker, task):
        FAKE.fail(401, {"error": "unauthorized"}, path="/v1/chats", times=2)
        ticker._go.set()
        assert await asyncio.wait_for(asyncio.shield(task), 30) is True
    assert await account_health.is_session_dead(A)
    assert fanvue_backend.get_client(A) is not before
    assert of_ws.connected_since(A) is None


_harness.run()
