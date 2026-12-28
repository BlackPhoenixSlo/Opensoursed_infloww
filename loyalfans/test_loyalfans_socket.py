from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime
import ipaddress
import json
import logging
import os
import re
import select
import socket
import ssl
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, cast
from unittest import mock
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))
import _harness

_harness.bootstrap()
sys.path.insert(0, str(ROOT / "loyalfans"))

import pytest
import uvloop
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from websockets.asyncio.server import serve

import loyalfans_socket
from loyalfans_session import SessionDeadError
from loyalfans_socket import LoyalFansSocket

UA = "Mozilla/5.0 (synthetic)"
OPEN = '0{"sid":"synthetic","upgrades":[],"pingInterval":25000,"pingTimeout":20000}'
HELLO = re.compile(r'40\{"clientId": "[0-9a-f-]{36}"\}')
LOGIN = "madeup-buyer:synthetic-pass"
LOGIN_B64 = base64.b64encode(LOGIN.encode()).decode()
SECRETS = ("synthetic-token", "synthetic words", "madeup-fan", *LOGIN.split(":"), LOGIN_B64)


def event(name: str, **body: Any) -> str:
    return "42" + json.dumps([name, {"uid": "madeup-fan", "message": "synthetic words", **body}])


class Session:
    def __init__(self) -> None:
        self.token, self.dead = "synthetic-token/1+", False

    def read(self) -> dict[str, Any]:
        if self.dead:
            raise SessionDeadError("synthetic-token/1+ is dead")
        return {"token": self.token, "user_agent": UA}


class Site:
    """A Socket.IO server on loopback; `play` is what it does once the ear has said hello."""

    def __init__(self) -> None:
        self.session = Session()
        self.tokens: list[str] = []
        self.heard: list[Any] = []
        self.rings = 0
        self.naps: list[float] = []
        self.play: Callable[[Any], Awaitable[None]] = self.hold
        self.refuse: tuple[int, dict[str, str]] | None = None
        self.asked: list[Any] = []
        self.up = 0
        self.proxy: str | None = None
        self.tls: ssl.SSLContext | None = None

    async def hold(self, ws: Any) -> None:
        await ws.wait_closed()

    def door(self, con: Any, request: Any) -> Any:
        self.asked.append(request)
        self.tokens += parse_qs(urlsplit(request.path).query)["token"]
        if self.refuse:
            response = con.respond(self.refuse[0], "synthetic-token/1+ refused")
            response.headers.update(self.refuse[1])
            return response
        return None

    async def talk(self, ws: Any) -> None:
        self.up += 1
        try:
            await ws.send(OPEN)
            self.heard.append(await ws.recv())
            await ws.send('40{"sid":"synthetic"}')
            await self.play(ws)
        finally:
            self.up -= 1

    async def ping(self, ws: Any) -> None:
        await ws.send("2")
        self.heard.append(await ws.recv())

    def ring(self) -> None:
        self.rings += 1

    async def nap(self, seconds: float) -> None:
        self.naps.append(seconds)
        await asyncio.sleep(0)


@contextlib.asynccontextmanager
async def listening(site: Site, **quiet: float) -> AsyncIterator[asyncio.Task[Any]]:
    async with serve(site.talk, "127.0.0.1", 0, process_request=site.door, ping_interval=None,
                     ssl=site.tls) as server:
        port = server.sockets[0].getsockname()[1]
        with mock.patch.multiple(loyalfans_socket, URL=f"{'wss' if site.tls else 'ws'}://127.0.0.1:{port}/socket.io/", **quiet):
            ear = asyncio.create_task(LoyalFansSocket(cast(Any, site.session), lambda: site.proxy, sleep=site.nap).listen(site.ring))
            try:
                yield ear
            finally:
                ear.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ear


async def until(pred: Callable[[], Any]) -> None:
    async with asyncio.timeout(5):
        while not pred():
            await asyncio.sleep(0.005)


LOOPS: dict[str, Callable[[], asyncio.AbstractEventLoop]] = {
    "asyncio": asyncio.new_event_loop, "uvloop": uvloop.new_event_loop}


def run(what: Awaitable[None], loop: str = "asyncio") -> None:
    asyncio.run(asyncio.wait_for(what, 15), loop_factory=LOOPS[loop])  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def no_secret_in_any_log(caplog: pytest.LogCaptureFixture) -> Any:
    caplog.set_level(logging.DEBUG)
    for name in ("websockets", "websockets.client", "asyncio", "of-relay"):
        caplog.set_level(logging.DEBUG, logger=name)
    yield
    ours = [r for r in caplog.records if not r.name.startswith("websockets.server")]
    text = "\n".join(f"{r.getMessage()} {r.exc_info}" for r in ours)
    assert "socket.io" not in text and "token=" not in text and not [s for s in SECRETS if s in text], text


def test_it_dials_as_the_browser_does_and_answers_only_the_protocol() -> None:
    async def go() -> None:
        site, done = Site(), asyncio.Event()

        async def play(ws: Any) -> None:
            for name in ("private-message", "private-message-seen", "private-live-typing", "notifications"):
                await ws.send(event(name))
            await ws.send(b"\x04binary")
            await site.ping(ws)
            await site.ping(ws)
            with contextlib.suppress(TimeoutError):
                site.heard.append(await asyncio.wait_for(ws.recv(), 0.05))
            done.set()
            await ws.wait_closed()

        site.play = play
        async with listening(site):
            await asyncio.wait_for(done.wait(), 5)
        ask = site.asked[0]
        assert urlsplit(ask.path).path == "/socket.io/"
        assert parse_qs(urlsplit(ask.path).query) == {
            "token": [site.session.token], "EIO": ["4"], "transport": ["websocket"]}
        assert (ask.headers["Origin"], ask.headers["User-Agent"]) == ("https://www.loyalfans.com", UA)
        assert HELLO.fullmatch(site.heard[0]) and site.heard[1:] == ["3", "3"]
        assert site.rings == 1 and site.naps == []
    run(go())


@pytest.mark.parametrize("frame,rings", [
    (event("private-message"), 1), ('42["private-message"]', 1), ('427["private-message",{}]', 1),
    (event("private-message-seen"), 0), (event("private-live-typing"), 0), (event("friend-connected"), 0),
    (event("notifications", note="private-message"), 0), ('42["x","private-message",{}]', 0), ("6", 0), ("", 0)])
def test_only_a_new_message_rings(frame: str, rings: int) -> None:
    async def go() -> None:
        site = Site()

        async def play(ws: Any) -> None:
            await ws.send(frame)
            await site.ping(ws)
            await ws.wait_closed()

        site.play = play
        async with listening(site):
            await until(lambda: len(site.heard) == 2)
        assert site.rings == rings
    run(go())


@pytest.mark.parametrize("status,headers", [
    (401, {}), (403, {}), (503, {}), (302, {"Location": "http://127.0.0.1:9/?token=synthetic-token"})])
def test_refused_waits_longer_each_time_and_never_ends(status: int, headers: dict[str, str],
                                                       caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        site = Site()
        site.refuse = (status, headers)
        async with listening(site) as ear:
            await until(lambda: len(site.naps) >= 10)
            assert not ear.done()
        for n, nap in enumerate(site.naps[:10]):
            assert min(5 * 2 ** n, 300) * 0.5 <= nap <= min(5 * 2 ** n, 300) * 1.5
        assert site.rings == 0 and site.heard == []
    run(go())
    assert f"loyalfans_socket_down: InvalidStatus {status}" in caplog.text


@pytest.mark.parametrize("how", ["closed", "cut", "41", "44{}", "1", "silent", "no more pings"])
def test_dropped_comes_back_and_a_line_that_worked_starts_the_waits_over(how: str) -> None:
    async def go() -> None:
        site = Site()

        async def play(ws: Any) -> None:
            await site.ping(ws)
            if how == "closed":
                await ws.close()
            elif how == "cut":
                ws.transport.abort()
            elif how == "no more pings":
                while True:
                    await ws.send(event("notifications"))
                    await asyncio.sleep(0.01)
            elif how != "silent":
                await ws.send(how)
            await ws.wait_closed()

        site.play = play
        async with listening(site, **({"QUIET_S": 0.2} if how in ("silent", "no more pings") else {})):
            await until(lambda: len(site.naps) >= 4)
        assert all(2.5 <= nap <= 7.5 for nap in site.naps) and site.up <= 1
        assert len(set(site.heard) - {"3"}) == 1
    run(go())


def test_a_line_that_drops_before_its_first_ping_does_not_start_the_waits_over() -> None:
    async def go() -> None:
        site = Site()

        async def play(ws: Any) -> None:
            await ws.close()

        site.play = play
        async with listening(site):
            await until(lambda: len(site.naps) >= 6)
        assert site.naps[5] >= 80
    run(go())


def test_a_new_token_moves_the_line_at_the_next_ping() -> None:
    async def go() -> None:
        site = Site()

        async def play(ws: Any) -> None:
            await site.ping(ws)
            if len(site.tokens) == 1:
                site.session.token = "synthetic-token/2"
                await site.ping(ws)
            await ws.wait_closed()

        site.play = play
        async with listening(site):
            await until(lambda: len(site.tokens) == 2 and HELLO.fullmatch(site.heard[-2]) and site.heard[-1] == "3")
            assert site.up == 1
        assert site.tokens == ["synthetic-token/1+", "synthetic-token/2"] and site.naps == []
    run(go())


def test_a_dead_session_dials_nothing_and_a_new_login_is_picked_up(caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        site = Site()
        site.session.dead = True
        async with listening(site):
            await until(lambda: len(site.naps) >= 3)
            assert site.asked == []
            site.session.dead = False
            await until(lambda: site.heard)
    run(go())
    assert "loyalfans_socket_down: SessionDeadError" in caplog.text


def test_a_second_cancel_while_the_line_closes_still_cuts_it() -> None:
    async def go() -> None:
        site, site_done = Site(), asyncio.Event()

        async def play(ws: Any) -> None:
            ws.transport.pause_reading()
            await site_done.wait()

        site.play = play
        dial = LoyalFansSocket._dial
        lines: list[Any] = []

        async def keep(*a: Any) -> Any:
            lines.append(await dial(*a))
            return lines[-1]

        with mock.patch.object(LoyalFansSocket, "_dial", keep):
            async with listening(site) as ear:
                await until(lambda: site.heard)
                ear.cancel()
                await asyncio.sleep(0.05)
                assert not ear.done()
                ear.cancel()
                await until(ear.done)
                assert lines[0].transport.is_closing()
                await asyncio.wait_for(lines[0].wait_closed(), 1)
                site_done.set()
    run(go())


def test_cancel_closes_the_line() -> None:
    async def go() -> None:
        site = Site()
        async with listening(site) as ear:
            await until(lambda: site.heard)
            ear.cancel()
            await until(lambda: site.up == 0)
            assert ear.cancelled() and len(site.asked) == 1
    run(go())


class Proxy:
    """A proxy on loopback that says `answer` and, when `through`, carries the line on to the site."""

    def __init__(self, answer: bytes = b"", *, through: bool = False, tls: ssl.SSLContext | None = None) -> None:
        self.answer, self.through, self.tls = answer, through, tls
        self.took = self.ended = 0
        self.asked: list[bytes] = []
        self.lines: list[asyncio.StreamWriter] = []

    async def talk(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.took += 1
        self.lines.append(writer)
        onward: asyncio.StreamWriter | None = None
        back: asyncio.Task[None] | None = None
        try:
            if self.answer:
                ask = await reader.readuntil(b"\r\n\r\n")
                self.asked.append(ask)
                if self.through:
                    host, port = ask.split()[1].decode().split(":")
                    site, onward = await asyncio.open_connection(host, int(port))
                    back = asyncio.create_task(self.carry(site, writer))
                writer.write(self.answer)
            await self.carry(reader, onward)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.ended += 1
            if back:
                back.cancel()
            for w in (onward, writer):
                if w:
                    w.transport.abort()

    async def carry(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter | None) -> None:
        while data := await reader.read(65536):
            if writer:
                writer.write(data)
        if writer:
            writer.close()

    @contextlib.asynccontextmanager
    async def open(self, scheme: str = "http") -> AsyncIterator[str]:
        server = await asyncio.start_server(self.talk, "127.0.0.1", 0, ssl=self.tls)
        async with server:
            try:
                yield f"{scheme}://{LOGIN}@127.0.0.1:{server.sockets[0].getsockname()[1]}"
                await until(lambda: self.ended == self.took)
            finally:
                for line in self.lines:
                    line.transport.abort()


YES = b"HTTP/1.1 200 Connection established\r\n\r\n"


def identity(folder: Path, name: x509.GeneralName) -> tuple[Path, ssl.SSLContext]:
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.UTC)
    who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "synthetic")])
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([name]), False)
            .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
    path = folder / "synthetic.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(path)
    return path, context


@pytest.fixture
def tls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ssl.SSLContext:
    path, context = identity(tmp_path, x509.IPAddress(ipaddress.ip_address("127.0.0.1")))
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    return context


STAGES = {
    "proxy tls": ("https", False, b"", False),
    "connect": ("http", False, b"", False),
    "connect over tls": ("https", True, b"", False),
    "half an answer": ("http", False, YES[:20], False),
    "half an answer over tls": ("https", True, YES[:20], False),
    "site tls": ("http", False, YES, True),
    "site tls over tls": ("https", True, YES, True),
    "websocket": ("http", False, YES, False),
    "websocket over tls": ("https", True, YES, False),
    "socks": ("socks5", False, b"", False),
}


@pytest.mark.parametrize("how,loop", [("timeout", "asyncio"), ("stop", "asyncio"), ("stop", "uvloop")])
@pytest.mark.parametrize("stage", STAGES)
def test_a_dial_that_stalls_leaves_no_line_to_the_proxy(stage: str, how: str, loop: str, tls: ssl.SSLContext,
                                                        caplog: pytest.LogCaptureFixture) -> None:
    scheme, proxy_tls, answer, site_tls = STAGES[stage]

    async def go() -> None:
        site, proxy = Site(), Proxy(answer, tls=tls if proxy_tls else None)
        site.tls = tls if site_tls else None
        async with proxy.open(scheme) as site.proxy:
            async with listening(site, OPEN_S=0.2 if how == "timeout" else 60) as ear:
                if how == "timeout":
                    await until(lambda: len(site.naps) >= 3)
                else:
                    await until(lambda: proxy.took and len(proxy.asked) == bool(answer))
                    await asyncio.sleep(0.05)
                    assert proxy.ended == 0
                    ear.cancel()
                    await until(ear.done)
                async with asyncio.timeout(1):
                    while proxy.ended < min(proxy.took, 3):
                        await asyncio.sleep(0.005)
            assert site.asked == []
    run(go(), loop)
    assert not [r for r in caplog.records if r.name == "asyncio" and r.levelno >= logging.WARNING]


@pytest.mark.parametrize("site_tls", [False, True])
@pytest.mark.parametrize("proxy_tls", [False, True])
def test_the_line_comes_up_through_a_proxy(proxy_tls: bool, site_tls: bool, tls: ssl.SSLContext) -> None:
    async def go() -> None:
        site, proxy = Site(), Proxy(YES, through=True, tls=tls if proxy_tls else None)
        site.tls = tls if site_tls else None

        async def play(ws: Any) -> None:
            await ws.send(event("private-message"))
            await site.ping(ws)
            await ws.wait_closed()

        site.play = play
        async with proxy.open("https" if proxy_tls else "http") as site.proxy:
            async with listening(site):
                await until(lambda: len(site.heard) == 2)
            await until(lambda: site.up == 0)
        assert (site.rings, site.naps, proxy.took) == (1, [], 1)
        head = proxy.asked[0].decode().split("\r\n")
        assert re.fullmatch(r"CONNECT 127\.0\.0\.1:\d+ HTTP/1\.1", head[0])
        assert {f"Proxy-Authorization: Basic {LOGIN_B64}", f"User-Agent: {UA}"} <= set(head)
        assert b"token" not in proxy.asked[0]
    run(go())


def test_a_site_with_another_name_is_refused_through_a_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             caplog: pytest.LogCaptureFixture) -> None:
    path, context = identity(tmp_path, x509.DNSName("other.test"))
    monkeypatch.setenv("SSL_CERT_FILE", str(path))

    async def go() -> None:
        site, proxy = Site(), Proxy(YES, through=True)
        site.tls = context
        async with proxy.open() as site.proxy, listening(site):
            await until(lambda: len(site.naps) >= 2)
        assert site.asked == []
    run(go())
    assert "loyalfans_socket_down: SSLCertVerificationError" in caplog.text


@pytest.mark.parametrize("status", [403, 407])
def test_a_proxy_that_refuses_is_tried_again_later(status: int, caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        site, proxy = Site(), Proxy(f"HTTP/1.1 {status} No\r\nContent-Length: 0\r\n\r\n".encode())
        async with proxy.open() as site.proxy, listening(site) as ear:
            await until(lambda: len(site.naps) >= 5)
            assert not ear.done()
        for n, nap in enumerate(site.naps[:5]):
            assert 5 * 2 ** n * 0.5 <= nap <= 5 * 2 ** n * 1.5
        assert site.asked == []
    run(go())
    assert f"loyalfans_socket_down: InvalidProxyStatus {status}" in caplog.text


def test_a_stop_right_after_the_proxy_tls_does_not_wait_for_the_proxy_to_say_goodbye(tls: ssl.SSLContext) -> None:
    def deaf(door: socket.socket) -> str:
        con = door.accept()[0]
        con.settimeout(5)
        with tls.wrap_socket(con, server_side=True) as line:
            try:
                while select.select([line], [], [], 2)[0]:
                    if not os.read(line.fileno(), 65536):
                        return "ended"
            except ConnectionResetError:
                return "ended"
        return "still open"

    async def go() -> None:
        site = Site()
        with socket.create_server(("127.0.0.1", 0)) as door:
            site.proxy = f"https://{LOGIN}@127.0.0.1:{door.getsockname()[1]}"
            async with listening(site) as ear:
                class StopHere(loyalfans_socket._Answer):
                    def connection_made(self, transport: Any) -> None:
                        super().connection_made(transport)
                        ear.cancel()

                with mock.patch.object(loyalfans_socket, "_Answer", StopHere):
                    assert await asyncio.to_thread(deaf, door) == "ended"
                assert ear.cancelled()
    run(go())


def test_a_stop_in_the_same_moment_as_the_proxys_answer_ends_quietly(caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        site, proxy = Site(), Proxy(YES)
        async with proxy.open() as site.proxy, listening(site) as ear:
            class StopHere(loyalfans_socket._Answer):
                def data_received(self, data: bytes) -> None:
                    ear.cancel()
                    super().data_received(data)

            with mock.patch.object(loyalfans_socket, "_Answer", StopHere):
                await until(lambda: ear.done() and proxy.ended == 1)
            assert ear.cancelled()
    run(go())
    assert not [r for r in caplog.records if r.name == "asyncio" and r.levelno >= logging.WARNING]


@pytest.mark.parametrize("loop", LOOPS)
@pytest.mark.parametrize("answer,site_tls,why", [
    (b"HTTP/1.1 403 No\r\nContent-Length: 0\r\n\r\n", False, "InvalidProxyStatus 403"),
    (b"HTTP/1.1 407 No\r\n\r\n", False, "InvalidProxyStatus 407"),
    (b"nonsense\r\n\r\n", False, "InvalidProxyMessage"),
    (YES, True, "ConnectionResetError")])
def test_a_proxy_that_answers_and_hangs_up_at_once_gives_the_reason_and_nothing_else(
        answer: bytes, site_tls: bool, why: str, loop: str, tls: ssl.SSLContext,
        caplog: pytest.LogCaptureFixture) -> None:
    async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(answer)
        writer.close()

    async def go() -> None:
        site = Site()
        site.tls = tls if site_tls else None
        async with await asyncio.start_server(hang_up, "127.0.0.1", 0) as server:
            site.proxy = f"http://{LOGIN}@127.0.0.1:{server.sockets[0].getsockname()[1]}"
            async with listening(site):
                await until(lambda: len(site.naps) >= 40)
    run(go(), loop)
    assert not [r for r in caplog.records if r.name == "asyncio" and r.levelno >= logging.WARNING]
    downs = {r.getMessage() for r in caplog.records if "socket_down" in r.getMessage()}
    assert downs == {f"loyalfans_socket_down: {why}"}
