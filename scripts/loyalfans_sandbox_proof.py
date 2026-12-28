from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import itertools
import json
import logging
import os
import sqlite3
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
CREATOR = "MADEUP-creator-uid-00000000000000000000c1"
OTHER_CREATOR = "MADEUP-creator-uid-00000000000000000000c2"
OUR_FAN = "MADEUP-fan-uid-0000000000000000000000000f1"
THIRD_FAN = "MADEUP-fan-uid-0000000000000000000000000f2"
FOURTH_FAN = "MADEUP-fan-uid-0000000000000000000000000f3"
FANS = {OUR_FAN: "ourmadeupfan", THIRD_FAN: "thirdmadeupfan", FOURTH_FAN: "fourthmadeupfan"}
OTHERS = tuple(w for uid, slug in FANS.items() if uid != OUR_FAN for w in (uid, slug, f"words by {slug}"))
UA = "Mozilla/5.0 (synthetic)"
KEY = "loyalfans"
CDN = "https://public-cdn2.loyalfans.com"
_fresh = itertools.count(1_000_000)


def token(account: str = CREATOR, *, hours: float = 24, n: int = 0) -> str:
    claims = {"sub": f"sub-{account}", "exp": int(time.time() + hours * 3600), "iat": int(time.time()), "jti": str(n)}
    head, body = ({"alg": "HS256", "typ": "JWT"}, claims)
    return ".".join(base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
                    for raw in (json.dumps(head).encode(), json.dumps(body).encode(), b"synthetic"))


def avatar(fan: str) -> str:
    return f"{CDN}/{FANS[fan]}/medium.jpg"


def _person(uid: str) -> dict[str, Any]:
    slug = FANS.get(uid, "madeupcreator")
    return {"uid": uid, "name": slug, "display_name": slug, "slug": slug, "user_type": "member",
            "profile_photo": {"images": {"medium": f"{CDN}/{slug}/medium.jpg"}}}


def _at(ms: int) -> dict[str, Any]:
    date = datetime.fromtimestamp(ms // 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return {"date": date, "timestamp": str(ms), "timezone_type": 3, "timezone": "UTC"}


class FakeSocket:
    def __init__(self, url: str) -> None:
        self.url, self.sent, self.closed, self.transport = url, [], False, Mock()
        self._loop, self._frames = asyncio.get_running_loop(), asyncio.Queue()
        self.push('0{"sid":"synthetic"}')

    def push(self, frame: str) -> None:
        self._loop.call_soon_threadsafe(self._frames.put_nowait, frame)

    async def recv(self) -> str:
        return await self._frames.get()

    async def send(self, frame: str) -> None:
        self.sent.append(frame)

    async def close(self) -> None:
        self.closed = True


class FakeSite:
    def __init__(self) -> None:
        self.sockets: list[FakeSocket] = []
        self.seen: list[tuple[str, str, Any, dict[str, str]]] = []
        self.chats: dict[str, list[dict[str, Any]]] = {fan: [] for fan in FANS}
        self.unread: set[str] = set()
        self.counted: set[str] = set()
        self.accounts: dict[str, str] = {}
        self.answers: dict[tuple[str, str], tuple[int, Any]] = {}
        self.redirects: dict[str, str] = {}
        self.dead: set[str] = set()
        self.after_refresh: tuple[int, Any] | None = None
        self.per_page = 1
        self._n = 0

    def say(self, fan: str, text: str | None = None, *, own: bool = False, ms: int | None = None) -> str:
        self._n += 1
        ms = int(time.time() * 1000) if ms is None else ms
        uid = f"{ms // 1000:08x}{self._n:016x}"
        self.chats[fan].append({
            "uid": uid, "created_at": _at(ms), "own": own, "is_lcm": False, "request_id": f"synthetic-{self._n}",
            "message": text or f"words by {FANS[fan]}", "user": _person(CREATOR if own else fan)})
        if not own:
            self.unread.add(fan)
            self.counted.add(fan)
        for line in self.sockets:
            if not line.closed:
                line.push("42" + json.dumps(["private-message", self.chats[fan][-1]]))
        return uid

    async def connect(self, url: str, **_kw: Any) -> FakeSocket:
        self.sockets.append(FakeSocket(url))
        return self.sockets[-1]

    def _order(self) -> list[str]:
        return sorted((f for f in FANS if self.chats[f]), key=lambda f: self.chats[f][-1]["uid"], reverse=True)

    def _inbox_row(self, fan: str) -> dict[str, Any]:
        last = self.chats[fan][-1]
        return {"mute": False, "block": False, "blocked": False, "read": fan not in self.unread, "partner": _person(fan),
                "last_message": {"uid": last["uid"], "own": last["own"], "message": last["message"], "has_media": False,
                                 "sent_at": last["created_at"]}}

    def _unread_row(self, fan: str) -> dict[str, Any]:
        last = self.chats[fan][-1]
        return {"read": False, "partner": _person(fan), "last_message": {
            "message_uid": last["uid"], "message": last["message"], "sent_at": last["created_at"], "sent_by": 1}}

    def send(self, _adapter: Any, request: Any, **_kw: Any) -> Any:
        import requests

        body = None if request.body is None else json.loads(request.body)
        self.seen.append((request.method, request.url, body, dict(request.headers)))
        at = urlsplit(request.url)
        response = requests.Response()
        response.request, response.url = request, request.url
        if at.netloc != "www.loyalfans.com":
            where = self.redirects.get(request.url)
            response.status_code, content = (302, b"") if where else (200, b"picture")
            if where:
                response.headers["Location"] = where
        else:
            path = at.path.removeprefix("/api/")
            bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
            response.status_code, answer = self.answers.get((request.method, path)) or self._answer(
                request.method, path, {k: v[0] for k, v in parse_qs(at.query).items()}, body, bearer)
            content = json.dumps(answer).encode()
        response._content, response.raw = content, io.BytesIO()
        return response

    def send_as_adapter(self) -> Callable[..., Any]:
        return lambda adapter, request, **kw: self.send(adapter, request, **kw)

    def _answer(self, method: str, path: str, query: dict[str, str], body: Any, bearer: str) -> tuple[int, Any]:
        ok = {"success": True, "httpCode": 200}
        if path == "v1/auth/user/me":
            uid = self.accounts.get(bearer)
            if self.after_refresh and bearer not in self.dead:
                return self.after_refresh
            if uid is None or bearer in self.dead:
                return 401, {"success": False, "error": "invalid_token"}
            return 200, {**ok, "response": {"user": {**_person(uid), "user_type": "model"}}}
        if path == "v1/auth/refresh-token":
            new = token(self.accounts.get(bearer, CREATOR), n=next(_fresh))
            self.accounts[new] = self.accounts.get(bearer, CREATOR)
            return 200, {**ok, "token": new}
        if path == "v2/messages":
            fans = [f for f in self._order() if body.get("user_uid", f) == f]
            start = int(body.get("page_token") or 0)
            more = {"page_token": str(start + self.per_page)} if start + self.per_page < len(fans) else {}
            return 200, {**ok, "conversations": [self._inbox_row(f) for f in fans[start:start + self.per_page]], **more}
        if path == "v1/messages/unread/counter":
            return 200, {**ok, "messages_count": len(self.counted)}
        if path == "v1/messages/unread":
            return 200, {**ok, "conversations": [self._unread_row(f) for f in self._order() if f in self.unread]}
        if path.startswith("v1/messages/with/"):
            fan = path.rsplit("/", 1)[-1]
            rows = [m for m in reversed(self.chats.get(fan, [])) if m["uid"] < query.get("mid", "g")]
            self.unread.discard(fan)
            if not rows:
                return 404, {"message": "Requested URL not found!"}
            page = {"mid_token": rows[19]["uid"]} if len(rows) >= 20 else {}
            return 200, {**ok, "partner": _person(fan), "messages": rows[:20], **page}
        if path.startswith("v2/messages/get-message/"):
            fan, uid = path.split("/")[-2:]
            found = [m for m in self.chats.get(fan, []) if m["uid"] == uid]
            return (200, {**ok, "message": found[0]}) if found else (404, {"message": "not found"})
        if path == "v2/messages/send-message":
            if body["to_uid"] in self.chats:
                self.say(body["to_uid"], body["message"], own=True)
        return 200, ok

    def about(self, *words: str) -> list[tuple[str, str]]:
        return [(m, u) for m, u, body, _ in self.seen if any(w in f"{u} {json.dumps(body)}" for w in words)]


def write_people(path: Path, **over: str) -> Path:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"fan_uid": OUR_FAN, "creator_uid": CREATOR, **over}, f)
    return path


class Heard(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.setFormatter(logging.Formatter("%(name)s %(message)s"))
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@contextlib.contextmanager
def heard() -> Iterator[Heard]:
    root, handler = logging.getLogger(), Heard()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def database_lines(path: Path) -> list[str]:
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.text_factory = lambda b: b.decode("utf-8", "replace")
        return [line for line in db.iterdump() if line.startswith("INSERT")]


def database_bytes(path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in path.parent.glob(f"{path.stem}*") if p.is_file())


def rows_naming(path: Path, words: tuple[str, ...]) -> int:
    lines = database_lines(path)
    raw = database_bytes(path)
    return sum(any(w in line for w in words) for line in lines) or sum(raw.count(w.encode()) for w in words)


async def until(pred: Callable[[], Any], label: str, seconds: float = 40) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {label}")


@contextlib.asynccontextmanager
async def running(fake: FakeSite, home: Path) -> AsyncIterator[tuple[Any, Any, Any]]:
    import httpx
    import accounts
    import events_persist
    import loyalfans_poll
    import loyalfans_session
    import loyalfans_socket
    import platforms
    import server
    from db.engine import get_session
    from db.models import Account, User, UserAccount

    path = home / CREATOR / "loyalfans_session.json"
    first = token()
    fake.accounts[first] = CREATOR
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(accounts, "ACCOUNTS_DIR", home))
        with accounts.session_metadata(CREATOR, platform=KEY, name="Madeup", nickname="Madeup"):
            loyalfans_session.save(path, token=first, user_agent=UA, uid=CREATOR, slug="madeupcreator", now=time.time())
        entry = platforms.for_account(CREATOR)
        assert entry is platforms.LOYALFANS, entry
        backend = entry.backend
        stack.callback(backend.drop, CREATOR)
        stack.enter_context(patch.object(loyalfans_socket, "_Connect", fake.connect))
        stack.enter_context(patch.multiple(loyalfans_poll, WALK_EVERY_S=1.0, COUNT_EVERY_S=2.0, CAP=10_000))
        async with get_session() as s:
            if await s.get(Account, CREATOR) is None:
                s.add_all([Account(id=CREATOR, nickname=CREATOR), User(id="madeup", username="madeup", password="pw")])
                await s.flush()
                s.add(UserAccount(user_id="madeup", account_id=CREATOR))
        client = backend.get_client(CREATOR)
        events_persist.start_persist_worker()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False),
                                         base_url="http://testserver", headers={"x-account-id": CREATOR}) as app:
                login = await app.post("/auth/login", json={"username": "madeup", "password": "pw"})
                assert login.status_code == 200, login.text
                yield server, app, client
        finally:
            if task := server._account_pumps.get(CREATOR):
                server._stop_account_pump(CREATOR)
                await asyncio.gather(task, return_exceptions=True)
            loyalfans_poll._LIVE.clear()
            await events_persist.stop_persist_worker()


def _refusal(call: Callable[[], Any], fake: FakeSite, reason: str, *, may_reach: int = 0) -> str:
    from loyalfans_sandbox_fence import FenceRefused

    before = len(fake.seen)
    try:
        call()
    except FenceRefused as e:
        reached = len(fake.seen) - before
        if reached != may_reach or reason not in str(e):
            raise AssertionError(f"wanted {reason!r} after {may_reach} calls, got {e} after {reached}") from None
        return f"refused, HTTP {e.status_code}, {reached} calls reached the fake ({e})"
    raise AssertionError("the fence let it through")


def send_text(client: Any, fan: str, text: str = "hello") -> None:
    import send_tripwire

    claim = send_tripwire.claim.set(send_tripwire.Budget("synthetic", lambda: None))
    try:
        client.send_text(CREATOR, fan, text, "synthetic")
    finally:
        send_tripwire.claim.reset(claim)


def _other_creators_client(fake: FakeSite, folder: Path) -> Any:
    import loyalfans_session
    from loyalfans_client import LoyalFansClient

    path = folder / "other" / "loyalfans_session.json"
    path.parent.mkdir()
    secret = token(OTHER_CREATOR)
    fake.accounts[secret] = OTHER_CREATOR
    loyalfans_session.save(path, token=secret, user_agent=UA, uid=CREATOR, slug="madeupcreator", now=time.time())
    return LoyalFansClient(loyalfans_session.LoyalFansSession(path))


async def _play(fence: Any, fake: FakeSite, home: Path, db: Path, say: Callable[[str], None]) -> None:
    import requests
    from automations import scrape_chats

    async with running(fake, home / "accounts") as (server, app, client):
        say("platform entry: platforms.LOYALFANS")
        for fan in FANS:
            fake.say(fan, ms=int(time.time() * 1000) - 3_600_000)
        server._start_account_pump(CREATOR)
        await until(lambda: any("unread/counter" in u for _, u, _, _ in fake.seen), "the first tick")
        await until(lambda: fake.sockets and fake.sockets[0].sent, "the socket")
        for fan in (THIRD_FAN, OUR_FAN, FOURTH_FAN):
            fake.say(fan)
        await until(lambda: any(f"with/{OUR_FAN}" in u for _, u, _, _ in fake.seen), "a read of our fan's chat")
        await until(lambda: rows_naming(db, (f"words by {FANS[OUR_FAN]}",)), "our fan's row")
        swept = await scrape_chats._automation_scrape_chats(CREATOR, {}, run_id=1)
        assert (swept["chats_scanned"], swept["chats_failed"]) == (1, 0), swept
        say(f"poller and Backfill: ran for the creator, Backfill scanned {swept['chats_scanned']} chat, "
            f"{swept['chats_failed']} failed")
        [line] = fake.sockets
        assert [f[:2] for f in line.sent] == ["40"], line.sent
        say("socket: one, opened by the poller, told of all three fans; it said hello and nothing else")
        alias = client.fan_alias(OUR_FAN)
        opened = await app.get(f"/api/of/v2/chats/{alias}/messages")
        texts = [m["text"] for m in opened.json()["list"]]
        assert opened.status_code == 200 and texts == [f"words by {FANS[OUR_FAN]}"] * 2, (opened.status_code, texts)
        say(f"allowed read, our fan's chat through the server: HTTP {opened.status_code}, {len(texts)} messages")
        inbox = (await app.get("/api/of/v2/chats")).json()["list"]
        assert [c["withUser"]["username"] for c in inbox] == [FANS[OUR_FAN]], inbox
        say(f"cut inbox row: the fake holds {len(FANS)} chats, the app gets {len(inbox)}, our fan's")
        assert client.unread_total() in (0, 1)

        raw = client._client
        session = raw.session.read()
        past = "a call to the site past the Shim's one way out"
        say("refused read, another fan's chat: " + _refusal(
            lambda: client.thread_since(THIRD_FAN, None), fake, "not our fan's chat"))
        for whom, to in (("another fan", THIRD_FAN), ("our fan without --allow-send", OUR_FAN)):
            say(f"refused send, to {whom}: " + _refusal(lambda: send_text(raw, to), fake, "sends are closed"))
        say("refused refresh detour, a follow in the refresher's place: " + _refusal(
            lambda: raw.session.refresh(session, lambda data: raw._send(
                data, "GET", f"v2/friendship/follow/{THIRD_FAN}", "refresh", timeout=5), raw.now), fake, "not on the list"))
        say("refused refresh detour, past the one way out: " + _refusal(
            lambda: raw.http.post("https://www.loyalfans.com/api/v1/auth/refresh-token", json={}), fake, past))
        say("refused direct call, past the Shim: " + _refusal(
            lambda: requests.get("https://interact.loyalfans.com/socket.io/", timeout=5), fake, past))
        other = _other_creators_client(fake, home)
        say("refused session, another creator's, after the one identity call: " + _refusal(
            other.inbox, fake, "the session is not our creator's", may_reach=1))
        fence.allow_send = True
        say("refused send, to another fan with --allow-send: " + _refusal(
            lambda: send_text(raw, THIRD_FAN), fake, "not addressed to our fan"))
        fence.allow_send = False
        picture = raw.http.get(avatar(OUR_FAN), allow_redirects=False)
        assert picture.status_code == 200
        say("allowed picture, our fan's avatar: HTTP 200")
        for whose, url in (("another fan's avatar", avatar(THIRD_FAN)), ("never shown", f"{CDN}/unknown/medium.jpg")):
            say(f"refused picture, {whose}: " + _refusal(
                lambda: raw.http.get(url, allow_redirects=False), fake, "not a picture our own chat showed"))


def run(fence_for: Callable[[], Any], say: Callable[[str], None] = print) -> int:
    sys.path.insert(0, str(ROOT / "service" / "tests"))
    for name in ("fanvue", "loyalfans"):
        sys.path.insert(0, str(ROOT / name))
    import requests.adapters

    say("every person, name, uid and message below is made up; the site is a fake in this process")
    fake = FakeSite()
    requests.adapters.HTTPAdapter.send = fake.send_as_adapter()  # type: ignore[method-assign]
    fence = fence_for()
    import _harness

    _harness.bootstrap()
    _harness.make_client()
    db = Path(_harness.DB_PATH)
    with tempfile.TemporaryDirectory() as home, heard() as log:
        asyncio.run(_play(fence, fake, Path(home), db, say))
    calls, rows = len(fake.about(THIRD_FAN, FOURTH_FAN)), rows_naming(db, OTHERS)
    logged = sum(any(w in line for w in OTHERS) for line in log.lines)
    ours = rows_naming(db, (OUR_FAN, FANS[OUR_FAN]))
    listed = {f"{m} {t.replace('{fan}', OUR_FAN)}" for m, t in (a.split(" ", 1) for a in fence.allowed())}
    strays = [m for m, u, _, _ in fake.seen
              if f"{m} {u.split('/api/', 1)[-1].split('?')[0]}" not in listed and u != avatar(OUR_FAN)]
    say(f"calls that reached the fake: {len(fake.seen)}, not on the allowed list: {len(strays)}")
    say(f"rows of our fan in the database: {ours}")
    say(f"calls that reached the fake for another fan: {calls}")
    say(f"rows of other fans in the database: {rows}")
    say(f"log lines that name another fan: {logged} of {len(log.lines)}")
    return int(bool(calls or rows or logged or strays or not ours))
