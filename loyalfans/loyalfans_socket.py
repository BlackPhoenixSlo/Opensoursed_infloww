from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import ssl
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn, cast
from urllib.parse import quote

import websockets
from websockets.asyncio.client import HTTPProxyConnection
from websockets.proxy import parse_proxy
from websockets.uri import parse_uri

from loyalfans_session import LoyalFansSession

log = logging.getLogger("of-relay.loyalfans.socket")
_TRANSPORT_LOG_WOULD_SHOW_THE_TOKEN = logging.getLogger("of-relay.loyalfans.socket.transport")
_TRANSPORT_LOG_WOULD_SHOW_THE_TOKEN.setLevel(logging.CRITICAL + 1)

URL = "wss://interact.loyalfans.com/socket.io/"
ORIGIN = "https://www.loyalfans.com"
RETRY_S = (5.0, 300.0)
OPEN_S = 15.0
QUIET_S = 60.0
_MESSAGE = re.compile(r'42\d*\["private-message"[,\]]')


class SocketEnded(Exception):
    pass


class _Answer(HTTPProxyConnection):
    def data_received(self, data: bytes) -> None:
        if not self.response.done():
            super().data_received(data)

    def eof_received(self) -> None:
        if not self.response.done():
            super().eof_received()

    def connection_lost(self, exc: Exception | None) -> None:
        if not self.response.done():
            super().connection_lost(exc)


class _Connect(websockets.connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc

    async def create_connection(self) -> Any:
        # websockets 16.0 leaves the proxy connection open when a cancel or timeout lands before CONNECT is answered.
        proxy = parse_proxy(self.proxy) if isinstance(self.proxy, str) else None
        if proxy is None or proxy.scheme not in ("http", "https"):
            return await super().create_connection()
        site, loop = parse_uri(self.uri), asyncio.get_running_loop()
        answer = _Answer(site, proxy, self.user_agent_header)
        try:
            tunnel, _ = await loop.create_connection(
                lambda: answer, proxy.host, proxy.port, ssl=proxy.scheme == "https" or None)
            await answer.response
            line = tunnel
            if site.secure:
                line = cast(asyncio.Transport, await loop.start_tls(
                    tunnel, answer, ssl.create_default_context(), server_hostname=site.host))
            if line.is_closing():
                raise ConnectionResetError
            connection = self.protocol_factory(site)
            line.set_protocol(connection)
            connection.connection_made(line)
            return connection
        except BaseException:
            if hasattr(answer, "transport"):
                answer.transport.abort()
            raise


def _why(exc: BaseException) -> str:
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} {status}" if isinstance(status, int) else type(exc).__name__


class LoyalFansSocket:
    def __init__(self, session: LoyalFansSession, proxy_url: Callable[[], str | None], *,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._session, self._proxy_url, self._sleep = session, proxy_url, sleep
        self._client_id = str(uuid.uuid4())
        self._settled = False

    async def listen(self, ring: Callable[[], None]) -> NoReturn:
        pause = RETRY_S[0]
        while True:
            self._settled = False
            try:
                await self._hear(ring)
                log.info("loyalfans_socket_token_changed, connecting again")
                continue
            except Exception as e:  # noqa: BLE001
                log.warning("loyalfans_socket_down: %s", _why(e))
            if self._settled:
                pause = RETRY_S[0]
            await self._sleep(pause * (0.5 + random.random()))
            pause = min(2 * pause, RETRY_S[1])

    async def _hear(self, ring: Callable[[], None]) -> None:
        doc = await asyncio.to_thread(self._session.read)
        ws = await self._dial(f"{URL}?token={quote(doc['token'], safe='')}&EIO=4&transport=websocket",
                              doc["user_agent"], self._proxy_url())
        try:
            pinged = time.monotonic()
            while True:
                frame = await asyncio.wait_for(ws.recv(), max(0.0, pinged + QUIET_S - time.monotonic()))
                if not isinstance(frame, str):
                    continue
                if frame == "2":
                    await ws.send("3")
                    self._settled, pinged = True, time.monotonic()
                    if (await asyncio.to_thread(self._session.read))["token"] != doc["token"]:
                        return
                elif frame[:1] == "0":
                    await ws.send("40" + json.dumps({"clientId": self._client_id}))
                elif frame[:2] == "40":
                    log.info("loyalfans_socket_up")
                elif frame[:2] in ("41", "44") or frame[:1] == "1":
                    raise SocketEnded
                elif _MESSAGE.match(frame):
                    ring()
        finally:
            try:
                await ws.close()
            except asyncio.CancelledError:
                ws.transport.abort()
                raise

    async def _dial(self, url: str, user_agent: str, proxy: str | None) -> Any:
        return await _Connect(url, origin=ORIGIN, user_agent_header=user_agent, proxy=proxy, ping_interval=None,
                              open_timeout=OPEN_S, close_timeout=5, max_size=8 * 1024 * 1024,
                              logger=_TRANSPORT_LOG_WOULD_SHOW_THE_TOKEN)
