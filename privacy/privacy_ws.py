from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import secrets
import time
from collections import deque
from typing import Any, AsyncIterator, Awaitable, Callable

import websockets
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.protocol import State

import send_tripwire
from of_ws import SessionDead
from of_ws_decide import DEAD_RETRIES, RECONNECT_MAX_S, RECONNECT_MIN_S
from privacy_client import PrivacyAPIError, REFRESH_RETRY_S
from privacy_shim import PrivacyShimClient, is_chat, of_message

log = logging.getLogger("of-relay.privacy.ws")
_TRANSPORT_LOG_NO_FRAME_DUMPS = logging.getLogger("of-relay.privacy.ws.transport")
_TRANSPORT_LOG_NO_FRAME_DUMPS.setLevel(logging.INFO)

WS_URL = "wss://service-websocket.privacy.com.br/chat/socket.io/?EIO=4&transport=websocket"

RECONCILE_ROOMS = 200
REFRESH_TICK_S = REFRESH_RETRY_S
SEND_ECHO_TIMEOUT_S = 5
SEND_JOIN_TIMEOUT_S = 10

_DEDUPE_MAX = 512
_JSON = {"separators": (",", ":")}


class _AuthRefused(Exception):
    pass


class PrivacySendRefused(PrivacyAPIError):
    status_code = 503


class PrivacySendUnconfirmed(PrivacyAPIError):
    pass


def _jittered(base: float) -> float:
    return min(RECONNECT_MAX_S, max(RECONNECT_MIN_S, base * (0.5 + random.random())))


async def _cancel(*tasks: asyncio.Future | None) -> None:
    live = [t for t in tasks if t is not None]
    for t in live:
        if not t.done():
            t.cancel()
    await asyncio.gather(*live, return_exceptions=True)


Heads = dict[str, tuple[str, frozenset[str]]]
_NO_HEAD: tuple[str, frozenset[str]] = ("", frozenset())


def _is_new(heads: Heads, fan: str, of_msg: dict) -> bool:
    at, ids = heads.get(fan, _NO_HEAD)
    sent = of_msg["createdAt"] or ""
    return sent > at or (sent == at and of_msg["id"] not in ids)


class PrivacyWebSocket:

    def __init__(self, client: PrivacyShimClient, *, connect: Callable[..., Any] = websockets.connect,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 is_current: Callable[[], bool] = lambda: True, on_missed: Callable[[], None] = lambda: None):
        self.client = client
        self._is_current = is_current
        self._on_missed = on_missed
        self._connect = connect
        self._sleep = sleep
        self._stop = asyncio.Event()
        self._seen: set[str] = set()
        self._seen_order: deque[str] = deque()
        self._heads: Heads = {}
        self._based = False
        self._before_gap: Heads | None = None
        self._blind = False
        self._auth_fails = 0
        self._auth_token: str | None = None
        self._backoff = RECONNECT_MIN_S

    async def send_typing(self, fan_id: int | str) -> bool:
        return False

    def _open(self, proxy_url: str | None):
        return self._connect(WS_URL, max_size=8 * 1024 * 1024, open_timeout=15, close_timeout=5,
                             proxy=proxy_url, logger=_TRANSPORT_LOG_NO_FRAME_DUMPS)

    async def _handle_frame(self, ws: Any, raw: Any) -> tuple[str, Any]:
        if not isinstance(raw, str):
            return "", None
        if raw == "2":
            await ws.send("3")
        elif raw[:1] == "0":
            await ws.send("40" + json.dumps({"token": self.client.session.token}, **_JSON))
        elif raw[:2] == "40":
            await ws.send('42["join"]')
        elif raw[:2] == "44":
            raise _AuthRefused("socket.io connect refused")
        elif raw[:2] == "41" or raw[:1] == "1":
            raise ConnectionError("socket closed by server")
        elif raw[:2] == "42":
            try:
                packet = json.loads(raw[2:])
            except ValueError:
                return "", None
            if isinstance(packet, list) and packet and isinstance(packet[0], str):
                return packet[0], packet[1] if len(packet) > 1 else None
        return "", None

    async def _socket_events(self, ws: Any) -> AsyncIterator[tuple[str, dict]]:
        while True:
            name, data = await self._handle_frame(ws, await ws.recv())
            if isinstance(data, dict):
                yield name, data

    async def send_message(self, room_id: str, recipient: int, text: str, *, budget: send_tripwire.Budget) -> dict:
        return await self.send_text(room_id, [recipient], text, budget=budget)

    async def send_text(self, room_id: str | None, recipients: list[int], text: str, *,
                        budget: send_tripwire.Budget, before_emit: Callable[[], None] | None = None) -> dict:
        sender = int(self.client.account_id)
        message_id = f"{int(time.time()):08x}{secrets.token_hex(8)}"
        message = {"_id": message_id, "price": None, "content": text, "senderId": sender,
                   "files": [], "replyMessage": None, "sourceLanguage": "en-US", "targetLanguage": "en-US"}
        proxy_url = self.client.proxy_url
        await asyncio.to_thread(self.client.refresh_if_due)
        for _ in range(2):
            try:
                return await self._send_message_once(proxy_url, room_id, [sender, *recipients], message, budget,
                                                     before_emit)
            except (ConnectionClosed, ConnectionError):
                continue
            except (_AuthRefused, TimeoutError, OSError, WebSocketException):
                raise PrivacySendRefused("privacy.com.br socket unavailable before send") from None
        raise PrivacySendRefused("privacy.com.br socket closed before send")

    async def _send_message_once(self, proxy_url: str | None, room_id: str | None, users: list[int],
                                 message: dict, budget: send_tripwire.Budget,
                                 before_emit: Callable[[], None] | None) -> dict:
        emitted = False
        echo = None
        expected = {str(u) for u in users[1:]}
        confirmed: set[str] = set()
        try:
            async with self._open(proxy_url) as ws, contextlib.aclosing(self._socket_events(ws)) as events:
                async with asyncio.timeout(SEND_JOIN_TIMEOUT_S):
                    async for name, joined in events:
                        if name == "joined" and joined.get("currencyCode"):
                            break
                body = {"roomId": room_id, "usersId": users, "currencyCode": joined["currencyCode"], "message": message}
                raw = "42" + json.dumps(["message", body], **_JSON)
                self.client.check_send_route()
                if ws.state != State.OPEN:
                    raise ConnectionError("socket closed before emit")
                with budget.attempt(before_emit=before_emit):
                    emitted = True
                    async with asyncio.timeout(SEND_ECHO_TIMEOUT_S):
                        await ws.send(raw)
                        async for name, data in events:
                            got = data.get("message")
                            if (name == "message" and is_chat(got) and got["_id"] == message["_id"]
                                    and (data.get("roomId") == room_id if room_id else data.get("roomId"))
                                    and str(got.get("senderId")) == str(users[0])):
                                if room_id:
                                    echo = got
                                    break
                                raw_users = data.get("usersId")
                                if isinstance(raw_users, list) and raw_users:
                                    confirmed.update(str(u) for u in raw_users
                                                     if u is not None and str(u) != str(users[0]))
                                elif len(expected) == 1:
                                    confirmed.update(expected)
                                if expected <= confirmed:
                                    echo = got
                                    break
        except (OSError, WebSocketException, _AuthRefused):
            if not emitted:
                raise
        if echo is None:
            raise PrivacySendUnconfirmed("privacy.com.br delivery unconfirmed") from None
        return echo

    def _dedupe(self, key: str) -> bool:
        if key in self._seen:
            return False
        self._seen.add(key)
        self._seen_order.append(key)
        if len(self._seen_order) > _DEDUPE_MAX:
            self._seen.discard(self._seen_order.popleft())
        return True

    def _advance(self, fan: str, of_msg: dict) -> None:
        at, ids = self._heads.get(fan, _NO_HEAD)
        sent = of_msg["createdAt"] or ""
        if sent >= at:
            self._heads[fan] = (sent, (ids if sent == at else frozenset()) | {of_msg["id"]})

    def _valid(self, fan: str, of_msg: dict) -> bool:
        if fan.isascii() and fan.isdigit() and of_msg["fromUser"]["id"] in (fan, str(self.client.account_id)):
            return True
        log.warning("privacy-ws dropping message %s: sender is neither the room's fan nor the creator", of_msg["id"])
        return False

    def _emit(self, fan: str, of_msg: dict) -> dict | None:
        if not self._valid(fan, of_msg):
            return None
        self._advance(fan, of_msg)
        if not self._dedupe(of_msg["id"]):
            log.debug("dropping duplicate message %s", of_msg["id"])
            return None
        if of_msg["fromUser"]["id"] == fan:
            return {"api2_chat_message": {**of_msg, "toUser": {"id": str(self.client.account_id)}}}
        echo = {k: v for k, v in of_msg.items() if k != "fromUser"}
        return {"api2_chat_message": {**echo, "chatUserId": int(fan), "toUser": {"id": fan}}}

    def _translate_message(self, data: Any) -> dict | None:
        if not isinstance(data, dict) or not is_chat(data.get("message")):
            return None
        account = str(self.client.account_id)
        fan = next((str(u) for u in data.get("usersId") or [] if u is not None and str(u) != account), None)
        if fan is None:
            return None
        event = self._emit(fan, of_message(data["message"]))
        if event is not None:
            log.info("privacy-ws message frame id=%s", event["api2_chat_message"]["id"])
        return event

    async def _reconcile(self) -> tuple[list[dict], bool]:
        chats = await asyncio.to_thread(self.client.list_chats, limit=RECONCILE_ROOMS)
        rows = chats["list"]
        heads = {r["id"]: r["lastMessage"] for r in rows if r["lastMessage"] and self._valid(r["id"], r["lastMessage"])}
        before, self._before_gap = self._before_gap or {}, None
        blind, self._blind = self._blind, False
        if not self._based:
            live_until = max((at for at, _ in before.values()), default=None)
            for fan, last in heads.items():
                if fan not in before and (live_until is None or (last["createdAt"] or "") <= live_until):
                    self._advance(fan, last)
                    before[fan] = self._heads[fan]
            self._based = True
            log.info("privacy-ws baseline rooms=%d", len(heads))
        out = [event for fan, last in heads.items()
               if _is_new(self._heads, fan, last) and (event := self._emit(fan, last)) is not None]
        out.sort(key=lambda e: e["api2_chat_message"].get("createdAt") or "")
        hidden = sum(1 for r in rows if r["unreadMessagesCount"] > 1)
        missed = blind or any((r["unreadMessagesCount"] > 1 or r["id"] in before) and r["id"] in heads
                              and _is_new(before, r["id"], heads[r["id"]]) for r in rows)
        log.info("privacy-ws reconcile rooms=%d emitted=%d unread_gt1_rooms=%d ids=%s", len(heads), len(out),
                 hidden, [e["api2_chat_message"]["id"] for e in out])
        return out, missed

    async def _reconcile_later(self, delay: float) -> tuple[list[dict], bool]:
        await self._sleep(delay)
        return await self._reconcile()

    async def _refresh_while_up(self) -> None:
        while True:
            await self._sleep(REFRESH_TICK_S)
            await asyncio.to_thread(self.client.refresh_if_due)

    async def _session(self, ws: Any) -> AsyncIterator[dict]:
        stop_waiter = asyncio.create_task(self._stop.wait())
        refresher = asyncio.create_task(self._refresh_while_up())
        recv_task: asyncio.Task | None = None
        reconciler: asyncio.Task | None = None
        retry = RECONNECT_MIN_S
        try:
            while not self._stop.is_set():
                if recv_task is None:
                    recv_task = asyncio.create_task(ws.recv())
                waits = {recv_task, stop_waiter, refresher} | ({reconciler} if reconciler else set())
                done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                if stop_waiter in done:
                    return
                if refresher in done:
                    refresher.result()
                if reconciler is not None and reconciler in done:
                    finished, reconciler = reconciler, None
                    try:
                        batch, missed = finished.result()
                    except Exception as e:
                        status = getattr(e, "status_code", None)
                        if status == 401:
                            raise
                        delay = _jittered(retry)
                        retry = min(retry * 2, RECONNECT_MAX_S)
                        log.warning("privacy-ws reconcile %s%s — retrying in %.1fs, socket stays up",
                                    type(e).__name__, f" {status}" if status else "", delay)
                        reconciler = asyncio.create_task(self._reconcile_later(delay))
                    else:
                        self._backoff = RECONNECT_MIN_S
                        self._auth_fails = 0
                        for event in batch:
                            if self._stop.is_set():
                                return
                            yield event
                        if missed:
                            self._on_missed()
                if recv_task not in done or self._stop.is_set():
                    continue
                raw, recv_task = recv_task.result(), None
                name, data = await self._handle_frame(ws, raw)
                if name == "joined" and reconciler is None:
                    self._blind |= self._before_gap is not None and not (self._based or self._heads)
                    if self._before_gap is None or not (self._based or self._before_gap):
                        self._before_gap = dict(self._heads)
                    reconciler = asyncio.create_task(self._reconcile())
                elif name == "message" and data is not None and (event := self._translate_message(data)) is not None:
                    yield event
        finally:
            await _cancel(stop_waiter, refresher, recv_task, reconciler)

    async def _wait_or_stop(self, delay: float) -> bool:
        sleeper = asyncio.ensure_future(self._sleep(delay))
        stop_waiter = asyncio.create_task(self._stop.wait())
        try:
            await asyncio.wait({sleeper, stop_waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            await _cancel(sleeper, stop_waiter)
        return self._stop.is_set()

    async def events(self) -> AsyncIterator[dict]:
        while not self._stop.is_set():
            if not self.client.session.token:
                raise SessionDead("no_token", self._is_current)
            try:
                await asyncio.to_thread(self.client.refresh_if_due)
                if self._stop.is_set():
                    return
                proxy_url = self.client.proxy_url
                log.info("connecting %s%s", WS_URL, " via proxy" if proxy_url else " (direct)")
                async with self._open(proxy_url) as ws:
                    async with contextlib.aclosing(self._session(ws)) as session:
                        async for event in session:
                            yield event
            except Exception as e:
                status = getattr(e, "status_code", None)
                if isinstance(e, _AuthRefused) or status == 401:
                    token = self.client.session.token
                    if token != self._auth_token or getattr(e, "token_replaced", False):
                        self._auth_token, self._auth_fails = token, 0
                    if not getattr(e, "token_replaced", False):
                        self._auth_fails += 1
                    if self._auth_fails >= DEAD_RETRIES:
                        if not self._is_current():
                            log.info("privacy-ws auth refused on a superseded session — ending for a rebuild")
                            return
                        log.warning("privacy-ws auth refused %d times — session expired", self._auth_fails)
                        raise SessionDead("session_expired", self._is_current) from None
                delay = _jittered(self._backoff)
                log.warning("privacy-ws %s%s (auth fails %d) — reconnecting in %.1fs", type(e).__name__,
                            f" {status}" if status else "", self._auth_fails, delay)
                if await self._wait_or_stop(delay):
                    return
                self._backoff = min(self._backoff * 2, RECONNECT_MAX_S)

    def stop(self) -> None:
        self._stop.set()
