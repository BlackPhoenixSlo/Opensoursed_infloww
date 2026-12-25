#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))

from sqlalchemy import func, select  # noqa: E402

import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import events_persist  # noqa: E402
import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import privacy_shim as shim  # noqa: E402
import test_ws as tw  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountHealth, Fan, Message, Transaction  # noqa: E402
from of_ws_decide import DEAD_RETRIES  # noqa: E402
from privacy_ws import REFRESH_TICK_S, PrivacyWebSocket  # noqa: E402
from test_client import FakeHttp, Resp, jwt  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID, FAN = tw.CREATOR, tw.FAN
KEY = "privacy_pump_test"
READS = {tw.ROOMS_1, tw.ROOMS_2}
SPEND = 1234


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=AID, nickname=AID))
        await s.flush()
        s.add(Fan(account_id=AID, fan_id=int(FAN), lifetime_spend_cents=SPEND))


asyncio.run(_seed())


class _QueueWs:
    def __init__(self, conn: "_Connect"):
        self.conn = conn

    async def send(self, raw: str) -> None:
        self.conn.sent.append(raw)

    async def recv(self) -> str:
        self.conn.reads += 1
        got = await self.conn.inbox.get()
        if isinstance(got, BaseException):
            raise got
        return got


class _Connect:
    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[str] = []
        self.opened = self.reads = self.pushed = 0

    def push(self, *items) -> None:
        for item in items:
            self.inbox.put_nowait(item)
            self.pushed += 1

    def __call__(self, _url, **_kw):
        conn = self

        class _Ctx:
            async def __aenter__(self):
                conn.opened += 1
                return _QueueWs(conn)

            async def __aexit__(self, *_exc):
                return False

        return _Ctx()


async def _sleep(delay: float) -> None:
    if delay == REFRESH_TICK_S:
        await asyncio.Future()


class _Hooks:
    def __init__(self):
        self.message: list[tuple] = []
        self.image: list[tuple] = []
        self.tip: list[tuple] = []

    async def on_message(self, aid, fan_id, message_id):
        self.message.append((aid, fan_id, message_id))

    async def on_image(self, aid, fan_id, message_id, *, has_media=False):
        self.image.append((aid, fan_id, message_id, has_media))

    async def on_tip(self, aid, fan_id, message_id, cents):
        self.tip.append((aid, fan_id, message_id, cents))

    def fired(self) -> int:
        return len(self.message) + len(self.image) + len(self.tip)


async def _messages(*ids: int) -> list[Message]:
    async with get_session() as s:
        return (await s.execute(select(Message).where(
            Message.account_id == AID, Message.message_id.in_(ids)))).scalars().all()


async def _money() -> tuple[int, int]:
    async with get_session() as s:
        txs = (await s.execute(select(func.count(Transaction.id)).where(Transaction.account_id == AID))).scalar_one()
        fan = await s.get(Fan, (AID, int(FAN)))
    return txs, fan.lifetime_spend_cents


async def _until(pred, label: str, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.02)):
        if await pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {label}")


def mid(n: int) -> int:
    return shim.wide_id(tw.oid(n))


async def _total() -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count(Message.message_id)).where(Message.account_id == AID))).scalar_one()


async def _no_leftover_tasks() -> None:
    rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if rest:
        _, pending = await asyncio.wait(rest, timeout=2)
        assert not pending, f"tasks still running after the pump ended: {pending}"


@contextlib.contextmanager
def _mounted(client, conn: _Connect, hooks: _Hooks, listeners: list, drops: list):
    backend = types.ModuleType("privacy_backend")
    backend.get_client = lambda aid: client
    backend.ws = lambda c: listeners.append(PrivacyWebSocket(c, connect=conn, sleep=_sleep)) or listeners[-1]
    backend.drop = lambda aid=None: drops.append(aid)
    platform = platforms.Platform(KEY, "Privacy", "privacy_session.json", backend, frozenset(platforms.Lack),
                                  "remote_login_privacy")
    with patch.multiple(platforms, ALL=(*platforms.ALL, platform), _BY_KEY={**platforms._BY_KEY, KEY: platform}), \
            patch.multiple(account_registry, get_platform=lambda aid: KEY,
                           get_account=lambda aid: {"id": aid, "nickname": aid}), \
            patch.multiple(webhook_dispatch, on_inbound_message=hooks.on_message, on_inbound_image=hooks.on_image,
                           on_inbound_tip=hooks.on_tip):
        yield


async def _pump(frames: list, *, wait_for: list[int], rooms_seq: list[dict] | None = None,
                connects: int = 1) -> tuple[_Hooks, int]:
    rooms_seq = rooms_seq or [copy.deepcopy(tw._ROOMS_BODY)]
    baseline_head = shim.wide_id(rooms_seq[0]["rooms"][0]["lastMessage"]["_id"])
    hooks = _Hooks()
    conn = _Connect()
    client = tw.client(rooms_seq)
    listeners: list[PrivacyWebSocket] = []

    def walks() -> int:
        return [k for k, _ in client.http.calls].count(tw.ROOMS_1)

    assert events_persist.start_persist_worker(), "persist worker already running"
    with _mounted(client, conn, hooks, listeners, []):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            conn.push(*tw.HANDSHAKE)

            async def based():
                return bool(listeners) and listeners[-1]._based

            await _until(based, "the baseline rooms reconcile")
            assert await _messages(baseline_head) == [], "the baseline persisted the rooms' last message"
            assert hooks.fired() == 0, f"the baseline fired hooks: {vars(hooks)}"
            before = await _total()
            conn.push(*frames)

            async def landed():
                return len(await _messages(*wait_for)) == len(wait_for)

            async def idle():
                return conn.inbox.empty() and conn.reads == conn.pushed + 1

            await _until(landed, f"rows {wait_for}")
            await _until(idle, "the pump to read past the last frame")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await events_persist.stop_persist_worker()
            await _no_leftover_tasks()
    new_rows = await _total() - before
    assert task.cancelled(), "the pump exited on its own instead of streaming"
    assert conn.opened == connects, f"the listener connected {conn.opened}x"
    assert walks() == connects, f"rooms read {walks()}x"
    assert {k for k, _ in client.http.calls} <= READS, f"requests beyond the rooms read: {client.http.calls}"
    assert not any("message-read" in s or "typing" in s or s.startswith('42["message"') for s in conn.sent), conn.sent
    return hooks, new_rows


async def case_one_inbound_dm_persists_one_row_and_fires_one_trigger() -> None:
    dm = tw.frame("message", tw.fan_msg(11, "oi tudo bem"))
    hooks, new_rows = await _pump([dm, dm], wait_for=[mid(11)])
    rows = await _messages(mid(11))
    assert len(rows) == 1 and new_rows == 1, (rows, new_rows)
    r = rows[0]
    assert (r.direction, r.fan_id, r.body) == ("in", int(FAN), "oi tudo bem"), (r.direction, r.fan_id, r.body)
    assert hooks.message == [(AID, int(FAN), mid(11))], hooks.message
    assert hooks.image == [] and hooks.tip == [], vars(hooks)


async def case_creator_sent_message_persists_outbound() -> None:
    echo = tw.ECHO_BODY["message"]
    echo_id = shim.wide_id(echo["_id"])
    sentinel = tw.frame("message", tw.fan_msg(12, "depois"))
    hooks, new_rows = await _pump([tw.frame("message", tw.ECHO_BODY), sentinel], wait_for=[echo_id, mid(12)])
    assert hooks.message == [(AID, int(FAN), mid(12))], f"only the fan's DM triggers: {hooks.message}"
    assert hooks.image == [] and hooks.tip == [], f"the creator's photo fired a hook: {vars(hooks)}"
    (r,) = await _messages(echo_id)
    got = (r.direction, r.fan_id, r.body, r.price_cents, r.is_paid, r.is_tip)
    assert got == ("out", int(FAN), echo["content"], 0, None, False), got
    assert str(shim.wide_id(echo["files"][0]["mediaId"])) in r.media_ids, r.media_ids
    assert new_rows == 2, new_rows


async def case_money_bearing_message_banks_nothing() -> None:
    sale = copy.deepcopy(tw.SALE_BODY)
    sale["message"].update({"_id": tw.oid(14), "type": "default", "content": "pago", "isTip": True,
                            "tipValue": 0.8, "tipCurrencyCode": "EUR", "price": 2.61, "isLocked": True,
                            "sellerBaseAmount": 0.8, "unlockedDate": "2026-12-02T09:35:44.757Z",
                            "isOpened": True, "currencyCode": "EUR"})
    assert sale["message"]["replyMessage"]["price"] and sale["message"]["replyMessage"]["unlockedDate"]
    before = await _money()
    hooks, new_rows = await _pump([tw.frame("message", sale)], wait_for=[mid(14)])
    assert before == (0, SPEND), before
    assert await _money() == before, f"the pump banked money: {before} -> {await _money()}"
    assert hooks.tip == [], f"tip hook fired: {hooks.tip}"
    (r,) = await _messages(mid(14))
    assert (r.direction, r.price_cents, r.is_tip, r.is_paid) == ("in", 0, False, None), \
        (r.direction, r.price_cents, r.is_tip, r.is_paid)
    assert hooks.message == [(AID, int(FAN), mid(14))], hooks.message
    assert new_rows == 1, new_rows


async def case_photo_message_reaches_the_image_hook() -> None:
    photo = tw.fan_msg(15, "olha")
    photo["message"]["files"] = copy.deepcopy(tw.ECHO_BODY["message"]["files"])
    media_id = shim.wide_id(photo["message"]["files"][0]["mediaId"])
    hooks, new_rows = await _pump([tw.frame("message", photo)], wait_for=[mid(15)])
    assert hooks.image == [(AID, int(FAN), mid(15), True)], hooks.image
    assert hooks.message == [] and hooks.tip == [], f"photo also fired the words/tip hook: {vars(hooks)}"
    (r,) = await _messages(mid(15))
    assert r.direction == "in" and str(media_id) in r.media_ids, (r.direction, r.media_ids)
    assert new_rows == 1, new_rows


async def case_reconnect_brings_a_creator_head_through_reconcile_as_one_outbound_row() -> None:
    baseline = tw.rooms(tw.room(FAN, 10, sender=FAN))
    after = tw.rooms(tw.room(FAN, 16, sender=AID))
    hooks, new_rows = await _pump([ConnectionError("drop"), *tw.HANDSHAKE], wait_for=[mid(16)],
                                  rooms_seq=[baseline, after], connects=2)
    (r,) = await _messages(mid(16))
    assert (r.direction, r.fan_id) == ("out", int(FAN)), (r.direction, r.fan_id)
    assert new_rows == 1, new_rows
    assert hooks.fired() == 0, f"the creator head fired a hook: {vars(hooks)}"


async def case_an_expired_session_parks_the_account_and_evicts_the_client() -> None:
    assert not await account_health.is_session_dead(AID), "an earlier streaming case parked the account"
    hooks, conn, drops = _Hooks(), _Connect(), []
    conn.push(*[tw.OPEN, tw.REFUSE] * DEAD_RETRIES)
    try:
        with _mounted(tw.client(), conn, hooks, [], drops):
            parked = await asyncio.wait_for(server._ws_pump_for_account(AID), 5)
        assert parked is True, parked
        assert conn.opened == DEAD_RETRIES, f"connected {conn.opened}x before parking"
        async with get_session() as s:
            row = await s.get(AccountHealth, AID)
        assert row.session_dead_at is not None and row.session_dead_reason == "session_expired", \
            (row.session_dead_at, row.session_dead_reason)
        assert AID in drops, f"the client was not evicted: {drops}"
        assert hooks.fired() == 0, vars(hooks)
        await _no_leftover_tasks()
    finally:
        await account_health.clear_session_dead(AID)


def _token(jti: str) -> str:
    return jwt({"uid": int(AID), "iat": 1, "exp": 21601, "jti": jti})


def _socket_tokens(conn: _Connect) -> list[str]:
    return [json.loads(s[2:])["token"] for s in conn.sent if s.startswith("40")]


def _joins(conn: _Connect) -> int:
    return conn.sent.count('42["join"]')


def _on_disk() -> str:
    return json.loads((account_registry.account_dir(AID) / privacy_backend.SESSION_FILENAME).read_text())["token"]


def _expired() -> FakeHttp:
    return FakeHttp({tw.ROOMS_1: [Resp(401, {"code": 401, "message": "Unauthorized"})] * DEAD_RETRIES})


def _live() -> FakeHttp:
    return FakeHttp({tw.ROOMS_1: [tw.rooms(tw.room(FAN, 10, sender=FAN))], tw.ROOMS_2: [{"rooms": []}]})


@contextlib.contextmanager
def _linked_on_disk(token: str, conn: _Connect, listeners: list, http: dict, before_build=None):
    def build(client, **kw):
        if before_build is not None:
            before_build()
        if client.session.token in http:
            client.http = http[client.session.token]
        listeners.append(PrivacyWebSocket(client, connect=conn, sleep=_sleep, **kw))
        return listeners[-1]

    with tempfile.TemporaryDirectory(prefix="privacy_relink_") as d:
        root = Path(d)
        with patch.multiple(account_registry, SESSIONS_DIR=root, ACCOUNTS_DIR=root / "accounts",
                            ACTIVE_FILE=root / "active.json", MIGRATED_MARKER=root / ".migrated"), \
                patch.object(privacy_backend, "PrivacyWebSocket", build):
            account_registry.save_meta(AID, {"id": AID, "nickname": AID, "platform": platforms.PRIVACY.key})
            (account_registry.account_dir(AID) / privacy_backend.SESSION_FILENAME).write_text(
                json.dumps({"token": token}))
            privacy_backend.drop()
            try:
                yield
            finally:
                privacy_backend.drop()


async def _end_pump(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await _no_leftover_tasks()


async def _wait(cond, label: str) -> None:
    async def pred():
        return cond()

    await _until(pred, label)


async def _refuse_rooms(conn: _Connect, http: FakeHttp, sessions: int, *, last: tuple = tw.HANDSHAKE) -> None:
    for i in range(sessions):
        conn.push(*(last if i == sessions - 1 else tw.HANDSHAKE))
        if i < sessions - 1:
            await _wait(lambda: len(http.calls) == i + 1 and conn.opened == i + 2, f"rooms 401 #{i + 1} and a reconnect")


async def case_a_rooms_401_parks_and_a_relink_resumes_the_pump_on_the_new_token() -> None:
    old, new = _token("old"), _token("new")
    conn, listeners, seen = _Connect(), [], []
    expired = _expired()
    task = None

    async def broadcast(event):
        seen.append(event)

    try:
        with _linked_on_disk(old, conn, listeners, {old: expired, new: _live()}), \
                patch.object(server, "_broadcast_event", broadcast):
            first = asyncio.create_task(server._ws_pump_for_account(AID))
            await _refuse_rooms(conn, expired, DEAD_RETRIES)
            parked = await asyncio.wait_for(first, 5)
            assert parked is True, parked
            assert (await account_health.dead_session_map())[AID].reason == "session_expired"
            assert _socket_tokens(conn) == [old] * DEAD_RETRIES, "the parked pump authed with another token"

            privacy_backend.save({"token": new}, {"id": AID, "name": "Pri"}, nickname=None, make_active=False)
            server.post_bootstrap_hooks(AID)
            task = server._account_pumps.get(AID)
            assert task is not None and not task.done(), "the relink started no pump"
            conn.push(*tw.HANDSHAKE)
            await _wait(lambda: listeners[-1]._based, "the resumed pump to join and baseline")
            assert _socket_tokens(conn)[-1] == new, "the resumed pump authed with the expired token"
            assert _joins(conn) == DEAD_RETRIES + 1, _joins(conn)
            assert listeners[-1].client is privacy_backend.get_client(AID)

            conn.push(tw.frame("message", tw.fan_msg(21, "voltei")))
            await _wait(lambda: seen, "the resumed pump to broadcast the fan's message")
            assert [(e["__account_id"], e["api2_chat_message"]["fromUser"]["id"]) for e in seen] == [(AID, FAN)], seen

            async def recovered():
                return not await account_health.is_session_dead(AID)

            await _until(recovered, "the relink to clear the park")
            server._do_stop_account_pump(AID)
    finally:
        server._account_pumps.pop(AID, None)
        server._pump_runs.pop(AID, None)
        await _end_pump(task)
        await account_health.clear_session_dead(AID)


async def case_an_evict_between_load_and_ws_still_rebuilds_on_the_pooled_client() -> None:
    conn, listeners, evicted = _Connect(), [], []

    def evict_once():
        if not evicted:
            evicted.append(privacy_backend.get_client(AID))
            server._invalidate_client(AID)

    with _linked_on_disk(_token("live"), conn, listeners, {}, before_build=evict_once):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            await _wait(lambda: len(listeners) == 2, "the pump to drop the socket built on an evicted client")
            assert listeners[0].client is evicted[0] and listeners[0]._stop.is_set()
            assert listeners[1].client is privacy_backend.get_client(AID) is not evicted[0]
            conn.push(tw.OPEN)
            await _wait(lambda: len(_socket_tokens(conn)) == 1, "the rebuilt socket's auth")
            assert conn.opened == 1, f"the socket on the evicted client connected ({conn.opened} opens)"
        finally:
            await _end_pump(task)


async def case_a_never_pooled_client_backs_off_instead_of_rebuilding_in_a_loop() -> None:
    conn, listeners = _Connect(), []
    stub = tw.client()
    with _linked_on_disk(_token("live"), conn, listeners, {}), \
            patch.object(privacy_backend, "get_client", lambda aid: stub):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            await asyncio.sleep(0.3)
            assert not task.done(), "the pump exited"
            assert listeners == [], f"the pump built {len(listeners)} sockets on a client the pool never held"
            assert conn.opened == 0, conn.opened
        finally:
            await _end_pump(task)


async def case_a_retired_sockets_late_401_neither_parks_nor_evicts_the_replacement() -> None:
    old, new = _token("old"), _token("new")
    conn, listeners = _Connect(), []
    expired = _expired()
    with _linked_on_disk(old, conn, listeners, {old: expired, new: _live()}):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            await _refuse_rooms(conn, expired, DEAD_RETRIES, last=(tw.OPEN, tw.ACK))
            await _wait(lambda: _joins(conn) == DEAD_RETRIES, "the last session before the third refusal")
            retiring = listeners[-1]
            privacy_backend._sockets.pop(retiring)
            privacy_backend.save({"token": new}, {"id": AID, "name": "Pri"}, nickname=None, make_active=False)
            replacement = privacy_backend.get_client(AID)
            replacement.http = _live()
            conn.push(tw.JOINED)
            await _wait(lambda: len(listeners) == 2, "the pump to rebuild after the retired socket's 401")
            conn.push(*tw.HANDSHAKE)
            await _wait(lambda: listeners[-1]._based, "the rebuilt socket to join and baseline")
            assert not task.done(), "the pump exited on the retired socket's 401"
            assert not await account_health.is_session_dead(AID), "the retired socket's 401 parked the account"
            assert privacy_backend.get_client(AID) is replacement, "the retired socket's 401 evicted the replacement"
            assert listeners[-1].client is replacement and _socket_tokens(conn)[-1] == new
        finally:
            await _end_pump(task)
            await account_health.clear_session_dead(AID)


async def case_an_evict_without_a_new_session_still_parks_after_dead_retries() -> None:
    same = _token("same")
    conn, listeners = _Connect(), []
    expired = _expired()
    task = None
    try:
        with _linked_on_disk(same, conn, listeners, {same: expired}):
            task = asyncio.create_task(server._ws_pump_for_account(AID))
            await _refuse_rooms(conn, expired, DEAD_RETRIES, last=(tw.OPEN, tw.ACK))
            await _wait(lambda: _joins(conn) == DEAD_RETRIES, "the last session before the third refusal")
            privacy_backend._sockets.pop(listeners[-1])
            privacy_backend.drop()
            conn.push(tw.JOINED)
            done, _ = await asyncio.wait({task}, timeout=5)
            assert task in done and task.result() is True, "an evict with an unchanged session did not park"
            assert len(listeners) == 1, f"the evict reset the refusal count ({len(listeners)} sockets)"
            assert (await account_health.dead_session_map())[AID].reason == "session_expired"
    finally:
        await _end_pump(task)
        await account_health.clear_session_dead(AID)


async def case_an_evict_rebuilds_the_socket_on_the_pooled_client_so_refreshes_persist() -> None:
    conn, listeners = _Connect(), []
    with _linked_on_disk(_token("live"), conn, listeners, {}):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            conn.push(tw.OPEN)

            async def authed():
                return len(_socket_tokens(conn)) == 1

            await _until(authed, "the first socket auth")
            evicted = listeners[0].client
            server._invalidate_client(AID)

            async def rebuilt():
                return len(listeners) == 2

            await _until(rebuilt, "the pump to rebuild its socket after the evict")
            conn.push(tw.OPEN)

            async def reauthed():
                return len(_socket_tokens(conn)) == 2

            await _until(reauthed, "the rebuilt socket's auth")
            live = listeners[-1].client
            assert listeners[0]._stop.is_set(), "the socket holding the evicted client kept running"
            assert live is not evicted and live is privacy_backend.get_client(AID)

            assert live.session is evicted.session
            evicted._on_refresh(_token("inflight"))
            assert _on_disk() == _token("inflight"), "the still-owned session lost an in-flight refresh"
            live._on_refresh(_token("refreshed"))
            assert _on_disk() == _token("refreshed"), "the live socket's refresh did not persist"
        finally:
            await _end_pump(task)



_harness.run()
