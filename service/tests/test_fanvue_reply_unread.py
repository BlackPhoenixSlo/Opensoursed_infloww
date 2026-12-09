#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_reply_unread_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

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

import fanvue_backend  # noqa: E402
import send_ops  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, MassRun, Message, User, UserAccount  # noqa: E402
from sqlalchemy import select  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import API_VERSION, FakeFanvue, _uuid, iso  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402
import accounts_admin_api  # noqa: E402
import badge_reads  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402
import unread_total  # noqa: E402
from unread_total_decide import WINDOW_KEY as _ROSTER_WINDOW_KEY  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
OF, FS = "8550", "8551"
FAN = _uuid(0xF, 0x50)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
FAKE.add_fan(A, FAN, "unread_fan", "Unread Fan")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_replier", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova"), Account(id=OF, nickname="Of"), Account(id=FS, nickname="Fs")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_replier", "password": "pw"}).status_code == 200


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


async def _chat(aid: str, fan_id: int) -> Chat | None:
    async with get_session() as s:
        return await s.get(Chat, (aid, fan_id))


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
_HELD = "held composer POST"


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t.get_name() != _HELD
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


_TICK_MS = 10_000


@contextlib.contextmanager
def _ticks(ticker: _Ticker):
    now = [read_flip.now_ms()]

    async def tick(step: int = _TICK_MS) -> None:
        now[0] += step
        await ticker.tick()
        await _drain()
    with patch.object(read_flip, "now_ms", lambda: now[0]):
        yield tick


class _Skewed:
    def __init__(self, ms: int) -> None:
        self._ns = ms * 1_000_000

    def __getattr__(self, name: str):
        return getattr(time, name)

    def time_ns(self) -> int:
        return time.time_ns() + self._ns


async def _settled(fan: int, text: str) -> tuple[int, str, bool]:
    chat = await _chat(A, fan)
    async with get_session() as s:
        mid = (await s.execute(select(Message.message_id).where(
            Message.account_id == A, Message.fan_id == fan, Message.body == text))).scalar_one()
    return chat.unread_count, chat.last_message_preview, chat.last_message_id == mid


async def _dm_during_our_send(fan_uuid: str, *, relay_clock_ahead_ms: int = 0, list_lags: bool = False,
                              first_step_ms: int = _TICK_MS) -> tuple[int, list[tuple[int, str, bool]]]:
    import fanvue_dm
    FAKE.add_fan(A, fan_uuid, f"fan_{fan_uuid[-4:]}", "In Flight Fan")
    fan = _fan(fan_uuid)
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    in_post, release = threading.Event(), threading.Event()
    send, stack = FAKE._send, contextlib.ExitStack()

    def held_send(*a):
        sent = send(*a)
        rows = FAKE.creators[A].messages[fan_uuid]
        ours = rows.pop() if list_lags else None
        FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) + timedelta(milliseconds=50),
                         from_creator=False, text="one more thing")
        in_post.set()
        release.wait(30)
        if ours:
            rows.insert(-1, ours)
        return sent
    try:
        await ticker.parked()
        tick = stack.enter_context(_ticks(ticker))
        last = max((m["sentAt"] for ms in FAKE.creators[A].messages.values() for m in ms), default="")
        while iso(datetime.now(timezone.utc)) <= last:
            await asyncio.sleep(0.05)
        FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc), from_creator=False, text="hi?")
        await tick()
        assert (await _chat(A, fan)).unread_count == 1
        with patch.object(FAKE, "_send", held_send), \
                patch.object(fanvue_dm, "time", _Skewed(relay_clock_ahead_ms)):
            post = asyncio.create_task(asyncio.to_thread(_http.post, f"/api/of/v2/chats/{fan}/messages",
                                                         headers={"X-Account-Id": A}, json={"text": "hey you"}), name=_HELD)
            assert await asyncio.to_thread(in_post.wait, 30)
            await tick()
            chat = await _chat(A, fan)
            assert chat.last_message_preview == "one more thing" and chat.unread_count >= 1, \
                (chat.last_message_preview, chat.unread_count)
            await asyncio.sleep(0.2)
            release.set()
            r = await post
        assert r.status_code == 200, (r.status_code, r.text)
        after_post = (await _chat(A, fan)).unread_count
        later = []
        for step in (first_step_ms, _TICK_MS, _TICK_MS):
            await tick(step)
            later.append(await _settled(fan, "one more thing"))
        return after_post, later
    finally:
        release.set()
        stack.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def case_a_reply_to_an_unread_fanvue_chat_clears_it_locally_and_on_fanvue_and_a_read_never_does():
    fan = _fan(FAN)
    replies: list[tuple] = []
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    stack = contextlib.ExitStack()
    try:
        await ticker.parked()
        tick = stack.enter_context(_ticks(ticker))
        FAKE.add_message(A, FAN, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(seconds=30),
                         from_creator=False, text="are you there?")
        await tick()
        chat = await _chat(A, fan)
        assert chat is not None and chat.unread_count == 1, chat and chat.unread_count

        thread = await asyncio.to_thread(_http.get, f"/api/of/v2/chats/{fan}/messages",
                                         headers={"X-Account-Id": A}, params={"limit": 10})
        assert thread.status_code == 200, thread.text
        fanvue_backend.get_client(A).get_messages(fan, limit=10)
        await tick()
        assert not FAKE.chat_read(A, FAN), "a read never clears Fanvue unread"
        assert (await _chat(A, fan)).unread_count == 1
        await _inbox()
        assert _held_inbox_row(fan)["unreadMessagesCount"] == 1, _held_inbox_row(fan)

        with patch.object(unread_total, "on_reply", lambda *a: replies.append(("unread_total", *a))), \
                patch.object(badge_reads, "on_reply", lambda *a: replies.append(("badge_reads", *a))):
            r = await asyncio.to_thread(_http.post, f"/api/of/v2/chats/{fan}/messages",
                                        headers={"X-Account-Id": A}, json={"text": "here now"})
        assert r.status_code == 200, (r.status_code, r.text)
        assert [name for name, *_ in replies] == ["unread_total", "badge_reads"], replies
        assert FAKE.chat_read(A, FAN), "a Creator send reads the chat on Fanvue"
        sent_at = _naive(r.json()["createdAt"])
        chat = await _chat(A, fan)
        assert (chat.last_message_preview, chat.last_message_at, chat.unread_count) == ("here now", sent_at, 0), \
            (chat.last_message_preview, chat.last_message_at, chat.unread_count)
        assert relay_cache.peek("list_chats", A, _INBOX_KEY) is None, "the reply drops the held unread inbox row"

        await tick()
        assert (await _chat(A, fan)).unread_count == 0

        FAKE.add_message(A, FAN, str(uuid.uuid4()), datetime.now(timezone.utc), from_creator=False, text="again?")
        await tick()
        assert (await _chat(A, fan)).unread_count == 1, "a fan DM after the reply is unread on the next tick"
        await _inbox()
        assert _held_inbox_row(fan)["unreadMessagesCount"] == 1, _held_inbox_row(fan)
        web_at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=2)
        FAKE.add_message(A, FAN, str(uuid.uuid4()), web_at, from_creator=True, text="sent from fanvue web")
        assert FAKE.chat_read(A, FAN), "a Creator send on Fanvue web reads the chat"
        await ticker.tick()
        await _drain()
        chat = await _chat(A, fan)
        assert (chat.last_message_preview, chat.last_message_at, chat.unread_count) == \
            ("sent from fanvue web", web_at.replace(tzinfo=None), 0), \
            (chat.last_message_preview, chat.last_message_at, chat.unread_count)
        held = _held_inbox_row(fan)
        assert (held["lastMessage"]["text"], _naive(held["lastMessage"]["createdAt"])) == \
            ("sent from fanvue web", web_at.replace(tzinfo=None)), held
    finally:
        stack.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def case_the_fake_reads_a_chat_on_a_creator_send_and_never_on_a_relay_read():
    t = FAKE.transport()
    fan_uuid = _uuid(0xF, 0x51)
    FAKE.add_fan(A, fan_uuid, "fake_fan", "Fake Fan")
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=1),
                     from_creator=False, text="hey")
    auth = {"Authorization": f"Bearer {[k for k, v in FAKE._access.items() if v == A][-1]}",
            "X-Fanvue-API-Version": API_VERSION}

    def row() -> dict:
        r = t.request("GET", "https://api.fanvue.com/v1/chats", headers=auth, params={"size": 50})
        return next(c for c in r.json()["data"] if c["user"]["uuid"] == fan_uuid)

    for params in ({"limit": 10, "markAsRead": "false"}, {"limit": 10, "markAsRead": "false", "sentBefore": "2099-01-01T00:00:00Z"}):
        assert t.request("GET", f"https://api.fanvue.com/v1/chats/{fan_uuid}/messages", headers=auth,
                         params=params).status_code == 200
    assert t.request("POST", "https://api.fanvue.com/v1/chats/messages/batch", headers=auth,
                     json={"chatUuids": [fan_uuid]}).status_code == 200
    assert (row()["isRead"], row()["unreadMessagesCount"]) == (False, 1)
    assert t.request("POST", f"https://api.fanvue.com/v1/chats/{fan_uuid}/message", headers=auth,
                     json={"text": "back"}).status_code == 201
    assert (row()["isRead"], row()["unreadMessagesCount"]) == (True, 0)
    assert t.request("PATCH", f"https://api.fanvue.com/v1/chats/{fan_uuid}", headers=auth,
                     json={"isRead": False}).status_code < 300
    assert row()["isRead"] is False, "a manual Mark-unread"
    assert t.request("POST", f"https://api.fanvue.com/v1/chats/{fan_uuid}/message", headers=auth,
                     json={"text": "again"}).status_code == 201
    assert row()["isRead"] is True, "a Creator send clears a manual Mark-unread"


_INBOX_KEY = (10, 0, "recent", None, None, None)


async def _inbox() -> None:
    r = await asyncio.to_thread(_http.get, "/api/of/v2/chats", headers={"X-Account-Id": A}, params={"limit": 10})
    assert r.status_code == 200, r.text


def _held_inbox_row(fan: int) -> dict:
    held = relay_cache.peek("list_chats", A, _INBOX_KEY)
    assert isinstance(held, dict), held
    return next(c for c in held["list"] if c["withUser"]["id"] == fan)


def _naive(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


async def case_attribution_mass_and_echo_clear_unread_on_every_platform():
    import event_transcode_decide as td
    import event_transcoder
    from attribution import mass_placeholder_message_id, write_mass_optimistic_rows, write_outbound_attribution

    account_registry.save_meta(FS, {"id": FS, "platform": "fansly", "nickname": "Fs"})
    at = datetime(2026, 11, 1, 12, 0, 0)
    for n, (aid, fan, kept) in enumerate(((OF, 4360, 0), (FS, 4361, 0), (A, 4362, 0))):
        async with get_session() as s:
            run = MassRun(account_id=aid, status="ok")
            s.add(run)
            await s.flush()
            run_id = run.id
        for step, mid in enumerate((9_060_000 + 10 * n, 9_060_001 + 10 * n, mass_placeholder_message_id(run_id))):
            async with get_session() as s:
                chat = await s.get(Chat, (aid, fan))
                if chat is None:
                    s.add(Chat(account_id=aid, fan_id=fan, unread_count=2, last_message_at=at,
                               last_message_preview="fan hi", last_message_id=1))
                else:
                    chat.unread_count = 2
            reply_at = at + timedelta(minutes=step + 1)
            if step == 0:
                await write_outbound_attribution(account_id=aid, fan_id=fan, message_id=mid, sent_by_employee_id=None,
                                                 body="attributed", price_cents=0, created_at=reply_at)
            elif step == 2:
                assert await write_mass_optimistic_rows(account_id=aid, fan_ids=[fan], mass_run_id=run_id,
                                                        sent_by_employee_id=None, body="mass", price_cents=0,
                                                        created_at=reply_at) == 1
            else:
                await event_transcoder._store_echo(aid, td.Echo(mid, fan),
                                                   {"id": mid, "text": "echoed", "chatUserId": fan,
                                                    "createdAt": reply_at.isoformat() + "Z"}, datetime.utcnow())
            chat = await _chat(aid, fan)
            assert (chat.last_message_id, chat.last_message_at, chat.unread_count) == (mid, reply_at, kept), \
                (aid, step, chat.last_message_id, chat.last_message_at, chat.unread_count)


def _window_row(fan: int, at_ms: int) -> dict:
    return {"withUser": {"id": fan}, "hasUnread": True, "unreadMessagesCount": 1,
            "lastMessage": {"id": fan * 10, "fromUser": {"id": fan},
                            "createdAt": datetime.fromtimestamp(at_ms / 1000, timezone.utc).isoformat()}}


async def _land_window(aid: str, fan: int, at: int) -> None:
    relay_cache.invalidate("list_chats", aid)
    await relay_cache.get_or_fetch("list_chats", aid, _ROSTER_WINDOW_KEY, ttl_seconds=600,
                                   fetcher=lambda: {"list": [_window_row(fan, at - 60_000)],
                                                    "hasMore": False, "asked_at": at - 60_000})


async def case_an_echo_frame_reads_the_fanvue_and_the_of_inbox_window():
    at = int(time.time() * 1000)
    fv_fan, of_fan = _fan(_uuid(0xF, 0x61)), 4351
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(unread_total, "ENABLED", True))
        stack.enter_context(patch.object(badge_reads, "ENABLED", True))
        for n, (aid, fan) in enumerate(((A, fv_fan), (OF, of_fan))):
            await _land_window(aid, fan, at)
            echo = {"id": 9_050_000 + n, "text": "on it", "chatUserId": fan,
                    "createdAt": datetime.fromtimestamp(at / 1000, timezone.utc).isoformat()}
            badge_reads.on_frame(aid, "api2_chat_message", {"api2_chat_message": echo})
        fv = accounts_admin_api.held_window(A)["list"][0]
        of = accounts_admin_api.held_window(OF)["list"][0]
        fv_arrivals = badge_reads.arrivals(A).get(fv_fan, {})
    assert (fv["hasUnread"], fv["unreadMessagesCount"]) == (False, 0), fv
    assert "echo" in fv_arrivals, fv_arrivals
    assert (of["hasUnread"], of["unreadMessagesCount"]) == (False, 0), of


async def case_after_reply_reads_the_fanvue_and_the_of_inbox_window():
    at = int(time.time() * 1000)
    fv_fan, of_fan = _fan(_uuid(0xF, 0x60)), 4350
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(unread_total, "ENABLED", True))
        stack.enter_context(patch.object(badge_reads, "ENABLED", True))
        stack.enter_context(patch.dict(accounts_admin_api._amber_ctx, {A: (A, frozenset()), OF: ("7", frozenset())}))
        for aid, fan in ((A, fv_fan), (OF, of_fan)):
            await _land_window(aid, fan, at)
        read_flip.after_reply(A, fv_fan, at)
        read_flip.after_reply(OF, of_fan, at)
        fv = accounts_admin_api.held_window(A)["list"][0]
        of = accounts_admin_api.held_window(OF)["list"][0]
    assert (fv["hasUnread"], fv["unreadMessagesCount"]) == (False, 0), fv
    assert (of["hasUnread"], of["unreadMessagesCount"]) == (False, 0), of



async def case_a_fan_dm_that_lands_while_our_fanvue_send_is_in_flight_keeps_its_unread():
    for n, lags in enumerate((False, True)):
        after_post, later = await _dm_during_our_send(_uuid(0xF, 0x52 + 0x10 * n), list_lags=lags)
        assert after_post >= 1, ("the reply is stamped at its send start, so it cannot overwrite a newer DM", lags)
        assert later == [(1, "one more thing", True)] * 3, (lags, later)


async def case_a_reply_stamped_past_an_in_flight_dm_is_repaired_by_the_next_ordinary_poll():
    after_post, later = await _dm_during_our_send(_uuid(0xF, 0x53), relay_clock_ahead_ms=5_000, list_lags=True)
    assert after_post == 0, ("a relay clock ahead of Fanvue sorts the reply past the DM", after_post, later)
    assert later == [(1, "one more thing", True)] * 3, ("the DM new since our reply takes unread, head and preview", later)


async def case_a_skewed_reply_settling_just_before_a_tick_is_repaired_on_the_first_poll_past_the_fence():
    after_post, later = await _dm_during_our_send(_uuid(0xF, 0x54), relay_clock_ahead_ms=5_000, list_lags=True,
                                                  first_step_ms=read_flip.FLIP_SETTLE_MS // 5)
    assert after_post == 0, after_post
    assert [n for n, *_ in later] == [0, 1, 1], later


async def case_a_fan_dm_ingested_between_full_ai_check_and_clear_keeps_its_badge():
    from automations import full_ai_live, full_ai_look
    fan_uuid = _uuid(0xF, 0x55)
    FAKE.add_fan(A, fan_uuid, "fan_0055", "Race Fan")
    fan = _fan(fan_uuid)
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    stack = contextlib.ExitStack()
    try:
        await ticker.parked()
        tick = stack.enter_context(_ticks(ticker))
        last = max((m["sentAt"] for ms in FAKE.creators[A].messages.values() for m in ms), default="")
        while iso(datetime.now(timezone.utc)) <= last:
            await asyncio.sleep(0.05)
        FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc), from_creator=False, text="u up")
        await tick()
        r = await asyncio.to_thread(_http.post, f"/api/of/v2/chats/{fan}/messages", headers={"X-Account-Id": A},
                                    json={"text": "always"})
        assert r.status_code == 200 and (await _chat(A, fan)).unread_count == 0, r.text
        async with get_session() as s:
            anchor = (await s.execute(select(Message.created_at, Message.message_id).where(
                Message.account_id == A, Message.fan_id == fan, Message.body == "u up"))).one()
        check = full_ai_look.newest_inbound

        async def dm_after_the_check(aid, f):
            newest = await check(aid, f)
            FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc), from_creator=False,
                             text="wait one more")
            await tick()
            return newest
        handed = []
        with patch.object(full_ai_look, "newest_inbound", dm_after_the_check), \
                patch.object(read_flip, "after_reply", lambda *a: handed.append(a)):
            await full_ai_live._after_burst(A, fan, tuple(anchor), None, 1)
        assert await _settled(fan, "wait one more") == (1, "wait one more", True)
        async with get_session() as s:
            dm_at = (await s.execute(select(Message.created_at).where(
                Message.account_id == A, Message.fan_id == fan, Message.body == "wait one more"))).scalar_one()
        assert [(f, at < int(dm_at.replace(tzinfo=timezone.utc).timestamp() * 1000)) for _a, f, at in handed] == [
            (fan, True)], (handed, dm_at)
    finally:
        stack.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    _harness.run()
