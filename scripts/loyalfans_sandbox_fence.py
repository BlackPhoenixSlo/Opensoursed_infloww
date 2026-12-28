from __future__ import annotations

import ast
import contextvars
import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import stat
import sys
import threading
import unicodedata
import weakref
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple, NoReturn
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
for _dir in ("loyalfans", "service"):
    if str(ROOT / _dir) not in sys.path:
        sys.path.insert(0, str(ROOT / _dir))

import requests  # noqa: E402
import requests.adapters  # noqa: E402

from loyalfans_client import BASE, LoyalFansClient  # noqa: E402
from loyalfans_session import BAD_GATEWAY, UNAVAILABLE, LoyalFansAPIError, token_refused  # noqa: E402
from loyalfans_socket import LoyalFansSocket  # noqa: E402
from platform_metadata import LOYALFANS, ONLYFANS  # noqa: E402

log = logging.getLogger("of-relay.loyalfans.fence")

SITE = "loyalfans"
SITE_HOST = "www.loyalfans.com"
SOCKET_HOST = "interact.loyalfans.com"
PICTURE_HOSTS = frozenset({"public-cdn2.loyalfans.com", "lcm-cdn2.loyalfans.com"})
PICTURE_HEADERS = frozenset({"accept", "accept-encoding", "connection", "range", "referer", "user-agent"})
LOGIN_PAGES = frozenset({"https://www.loyalfans.com", "https://www.loyalfans.com/", "https://www.loyalfans.com/login"})
FORBIDDEN = 403

UID = re.compile(r"[A-Za-z0-9_-]{1,128}")
MESSAGE = re.compile(r"[0-9a-f]{24}")
DAY = re.compile(r"\d{4}-\d\d-\d\d")
FILE_MAX = 4096
IDENTITY, INBOX = ("GET", "v1/auth/user/me"), ("POST", "v2/messages")
COUNTER, UNREAD = ("GET", "v1/messages/unread/counter"), ("GET", "v1/messages/unread")
REFRESH, SEND = ("POST", "v1/auth/refresh-token"), ("POST", "v2/messages/send-message")
THREAD, ONE = ("GET", "v1/messages/with/{fan}"), ("GET", "v2/messages/get-message/{fan}/{message}")
SALES = ("POST", "v2/funds/transactions-history/list")
SOCKET = ("WS", "/socket.io/")
SOCKET_SENDS = re.compile(r'3|40\{"clientId": "[0-9a-f-]{36}"\}')

_METHODS = frozenset({"WS", "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_WORDS = frozenset("""
api v1 v2 auth user users me refresh-token logout login messages message with unread read counter get-message
send-message mark-read mark-unread mark-as-read mark-as-unread gallery media delete mute friendship friends follow
unfollow block unblock broadcast broadcasts lists user-lists list post posts create upload image images video preview
socket.io conversations delete-message search typing tips
funds transactions-history
""".split())


class FenceRefused(LoyalFansAPIError):
    def __init__(self, reason: str, *, status_code: int = FORBIDDEN) -> None:
        super().__init__(f"LoyalFans sandbox fence: {reason}", status_code=status_code)


class NoStart(Exception):
    pass


class People(NamedTuple):
    fan: str
    creator: str


def read_people(path: str | os.PathLike[str] | None) -> People:
    if not path:
        raise NoStart("no private file given")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise NoStart("the private file is missing, a link or not readable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise NoStart("the private file is not a plain file")
        if info.st_uid != os.getuid():
            raise NoStart("the private file belongs to another user")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise NoStart("the private file must have mode 0600")
        raw = os.read(fd, FILE_MAX + 1)
    finally:
        os.close(fd)
    if len(raw) > FILE_MAX:
        raise NoStart("the private file is too long")
    try:
        doc = json.loads(raw, object_pairs_hook=_no_twins)
    except (ValueError, RecursionError):
        raise NoStart("the private file is empty or not JSON") from None
    if not isinstance(doc, dict) or doc.keys() != {"fan_uid", "creator_uid"}:
        raise NoStart("the private file must hold fan_uid and creator_uid and nothing else")
    people = People(doc["fan_uid"], doc["creator_uid"])
    if not all(isinstance(uid, str) and UID.fullmatch(uid) for uid in people):
        raise NoStart("the private file holds a uid that is empty or malformed")
    if people.fan == people.creator:
        raise NoStart("the private file names the same uid twice")
    return people


def _no_twins(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise NoStart("the private file names a key twice")
    return dict(pairs)


def check_stored(people: People, accounts: Path, database: Path) -> None:
    if any(accounts.parent.glob("session_*.json")):
        raise NoStart("a loose session file of another account is stored in this tree")
    stored = list(accounts.iterdir()) if accounts.exists() else []
    if any(p.name != people.creator or p.is_symlink() or not p.is_dir() for p in stored):
        raise NoStart("another account is stored in this tree")
    if stored:
        try:
            meta = json.loads((stored[0] / "meta.json").read_bytes())
            named = meta["id"], meta["platform"]
        except (OSError, ValueError, LookupError, TypeError):
            named = None
        if named != (people.creator, SITE):
            raise NoStart("the stored account is not a LoyalFans account")
        held = {p.name for p in stored[0].glob("*session*.json")} - {LOYALFANS.session_file}
        if held or (stored[0] / ONLYFANS.session_file).exists():
            raise NoStart("the stored account holds a session of another site")
    if database.exists():
        try:
            _check_rows(people, database)
        except sqlite3.Error:
            raise NoStart("the database cannot be read") from None


def _check_rows(people: People, database: Path) -> None:
    ours = {"creator": people.creator, "fan": people.fan}
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "accounts" in tables and db.execute("SELECT 1 FROM accounts WHERE id IS NOT :creator", ours).fetchone():
            raise NoStart("the database holds another account")
        alias = "(SELECT alias FROM fanvue_ids WHERE account_id = :creator AND kind = 'fan' AND uuid = :fan)" \
            if "fanvue_ids" in tables else "NULL"
        for table in sorted({"fans", "chats", "messages", "transactions"} & tables):
            if db.execute(f"SELECT 1 FROM {table} WHERE account_id IS NOT :creator OR fan_id IS NOT {alias}",
                          ours).fetchone():
                raise NoStart("the database holds another fan")


def names_site(text: Any, *, but: str | None = None) -> bool:
    if isinstance(text, (bytes, bytearray, memoryview)):
        text = bytes(text).decode("latin-1")
    text = unicodedata.normalize("NFKC", unquote(str(text)))
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf")).casefold()
    return SITE in (text.replace(but, "") if but else text)


def template(path: str) -> str:
    return "/".join(p if p in _WORDS else "{?}" for p in str(path).split("?")[0].split("/")[:12])


def refuse(method: Any, where: str, reason: str, *, status_code: int = FORBIDDEN) -> NoReturn:
    log.warning("loyalfans_fence_refused %s %s: %s", method if method in _METHODS else "-", where, reason)
    raise FenceRefused(reason, status_code=status_code)


_PERSON = frozenset({"partner", "user", "sender", "recipient", "author", "from", "to", "participants"})
_THINGS = frozenset({"message", "media", "post", "list", "gallery", "album", "photo", "image", "video", "file"})


def _named(value: Any) -> Iterator[Any]:
    if isinstance(value, list):
        for item in value:
            yield from _named(item)
    elif isinstance(value, dict):
        if any(value.values()) or value.keys() - {"uid"}:
            yield value.get("uid")
    elif value:
        yield value


def _people_in(node: Any) -> Iterator[Any]:
    if isinstance(node, list):
        for item in node:
            yield from _people_in(item)
    elif isinstance(node, dict):
        if "uid" in node and node.keys() & {"user_type", "slug", "display_name"}:
            yield from _named(node)
        for key, value in node.items():
            if key in _PERSON or key.endswith("_uid") and key.split("_")[-2] not in _THINGS:
                yield from _named(value)
            yield from _people_in(value)


def _buyers(body: dict[str, Any]) -> Iterator[Any]:
    days = body.get("transactions")
    for day in days if isinstance(days, list) else [None]:
        rows = day.get("transactions") if isinstance(day, dict) else None
        for row in rows if isinstance(rows, list) else [None]:
            member = row.get("member") if isinstance(row, dict) else None
            yield member.get("uid") if isinstance(member, dict) else None


def _pictures(node: Any) -> Iterator[str]:
    if isinstance(node, list):
        for item in node:
            yield from _pictures(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if not (key == "message" and isinstance(value, str)):
                yield from _pictures(value)
    elif isinstance(node, str) and (url := _picture_url(node)):
        yield url


def _picture_url(url: str) -> str | None:
    try:
        at = urlsplit(url)
        if at.scheme == "https" and at.netloc in PICTURE_HOSTS:
            return requests.Request("GET", url).prepare().url
    except (ValueError, requests.RequestException):
        pass
    return None


class _Wire(threading.local):
    call: tuple[str, str, Any, Any] | None = None
    host: str | None = None


_dialing: contextvars.ContextVar[str | None] = contextvars.ContextVar("loyalfans_fence_dialing", default=None)


class _Listener:
    def __init__(self, ws: Any) -> None:
        self._ws, self.recv, self.close = ws, ws.recv, ws.close

    @property
    def transport(self) -> Any:
        return SimpleNamespace(abort=self._ws.transport.abort)

    async def send(self, frame: Any) -> None:
        if not isinstance(frame, str) or not SOCKET_SENDS.fullmatch(frame):
            refuse(*SOCKET, "the socket only listens")
        await self._ws.send(frame)


class Fence:
    def __init__(self, people: People, *, allow_send: bool = False) -> None:
        self.people, self.allow_send = people, allow_send
        self.pictures: set[str] = set()
        self._ours: set[str] = set()
        self._foreign: set[str] = set()
        self._tried: set[str] = set()
        self._silent: weakref.WeakSet[Any] = weakref.WeakSet()
        self._proving = threading.Lock()
        self._dials = 0
        self._wire = _Wire()
        self._real_send: Callable[..., tuple[int, Any]] = LoyalFansClient._send
        self._put_in: list[tuple[Any, str, Any]] = []

    def allowed(self) -> list[str]:
        rows = [IDENTITY, INBOX, COUNTER, UNREAD, THREAD, ONE, SALES, REFRESH, SOCKET, *([SEND] if self.allow_send else [])]
        return [f"{method} {path}" for method, path in rows]

    def route(self, method: Any, path: Any, params: Any, body: Any) -> tuple[str, str]:
        fan = self.people.fan
        if not isinstance(path, str):
            refuse(method, "{?}", "the path is not text")
        call, where = (method, path), template(path)
        if call in (IDENTITY, COUNTER, UNREAD):
            if params or body is not None:
                refuse(method, where, "this read takes no query and no body")
            return call
        if call == REFRESH:
            if params or body != {} or not isinstance(body, dict):
                refuse(method, where, "the refresh takes an empty body and no query")
            return call
        if call == INBOX:
            if params or not isinstance(body, dict) or not body.keys() <= {"limit", "page_token", "user_uid"}:
                refuse(method, where, "a query or body key that is not on the list")
            if type(body.get("limit")) is not int or not 1 <= body["limit"] <= 100:
                refuse(method, where, "no usable limit")
            if "page_token" in body and not isinstance(body["page_token"], str):
                refuse(method, where, "page_token is not text")
            if "user_uid" in body and body["user_uid"] != fan:
                refuse(method, where, "asks for a chat that is not our fan's")
            return call
        if call == SALES:
            if params or not isinstance(body, dict) or \
                    body.keys() != {"page", "limit", "date_from", "date_to", "timezone"}:
                refuse(method, where, "not the exact body of a receipts read")
            if any(type(body[k]) is not int or not 1 <= body[k] <= 100 for k in ("page", "limit")) or \
                    body["timezone"] != "UTC" or not all(
                        isinstance(body[k], str) and DAY.fullmatch(body[k]) for k in ("date_from", "date_to")):
                refuse(method, where, "not the exact body of a receipts read")
            return call
        if call == SEND:
            return self._send_route(method, where, params, body)
        if method == "GET" and path.startswith("v1/messages/with/"):
            if path != THREAD[1].replace("{fan}", fan):
                refuse(method, where, "not our fan's chat")
            if body is not None or not (params is None or isinstance(params, dict) and params.keys() <= {"mid"}):
                refuse(method, where, "a query or body key that is not on the list")
            if params and not (isinstance(params["mid"], str) and MESSAGE.fullmatch(params["mid"])):
                refuse(method, where, "mid is not a message id")
            return THREAD
        if method == "GET" and path.startswith("v2/messages/get-message/"):
            ours, _, uid = path.rpartition("/")
            if ours != f"v2/messages/get-message/{fan}" or not MESSAGE.fullmatch(uid):
                refuse(method, where, "not a message of our fan's chat")
            if params or body is not None:
                refuse(method, where, "this read takes no query and no body")
            return ONE
        refuse(method, where, "not on the list")

    def _send_route(self, method: str, where: str, params: Any, body: Any) -> tuple[str, str]:
        if not self.allow_send:
            refuse(method, where, "sends are closed, start with --allow-send")
        if params or not isinstance(body, dict) or \
                body.keys() != {"request_id", "lcm", "message", "media", "to_uid"}:
            refuse(method, where, "not the exact body of a free text")
        if body["to_uid"] != self.people.fan:
            refuse(method, where, "not addressed to our fan")
        if body["lcm"] is not False or body["media"] != [] or not isinstance(body["media"], list) or not all(
                isinstance(body[k], str) and body[k] for k in ("request_id", "message")):
            refuse(method, where, "not the exact body of a free text")
        return SEND

    def send(self, client: LoyalFansClient, data: dict[str, Any], method: str, path: str, label: str, *,
             params: Any = None, json: Any = None, timeout: float) -> tuple[int, Any]:
        row = self.route(method, path, params, json)
        where = template(path)
        token = data.get("token")
        if not isinstance(token, str) or token in self._foreign or data.get("uid", self.people.creator) != \
                self.people.creator:
            refuse(method, where, "the session is not our creator's")
        if row != IDENTITY and (stopped := self._prove(client, data, timeout)) is not None:
            if row != REFRESH:
                return stopped
            if token in self._tried:
                refuse(method, where, "this session was not proved ours, link it again", status_code=UNAVAILABLE)
            self._tried.add(token)
        try:
            status, body = self._pass(client, data, method, path, label, params, json, timeout)
        except LoyalFansAPIError:
            if row == REFRESH:
                self._tried.discard(token)
            raise
        if row == REFRESH and status >= 500:
            self._tried.discard(token)
        if row == IDENTITY:
            self._judge(token, status, body, method, where)
        if row == REFRESH and 200 <= status < 300:
            self._vouch(client, data, body, timeout)
        if row == COUNTER and 200 <= status < 300:
            return self._our_count(method, where, status, body)
        return self._cut(row, method, where, status, body, targeted=row == INBOX and "user_uid" in json)

    def _vouch(self, client: LoyalFansClient, data: dict[str, Any], body: Any, timeout: float) -> None:
        new = body.get("token") if isinstance(body, dict) else None
        if not isinstance(new, str):
            return
        try:
            stopped = self._prove(client, {**data, "token": new}, timeout)
        finally:
            if new in self._foreign:
                self._foreign.add(data["token"])
        if stopped is not None:
            refuse(*IDENTITY, "could not prove whose session this is", status_code=UNAVAILABLE)

    def _pass(self, client: LoyalFansClient, data: dict[str, Any], method: str, path: str, label: str, params: Any,
              body: Any, timeout: float) -> tuple[int, Any]:
        self._wire.call = (method, BASE + path, params or None, body)
        try:
            return self._real_send(client, data, method, path, label, params=params, json=body, timeout=timeout)
        finally:
            self._wire.call = None

    def _judge(self, token: str, status: int, body: Any, method: str, where: str) -> bool:
        if not 200 <= status < 300:
            return False
        response = body.get("response") if isinstance(body, dict) else None
        user = response.get("user") if isinstance(response, dict) else None
        uid = user.get("uid") if isinstance(user, dict) else None
        if uid != self.people.creator:
            if isinstance(uid, str):
                self._foreign.add(token)
            refuse(method, where, "the session is not our creator's")
        self._ours.add(token)
        return True

    def _prove(self, client: LoyalFansClient, data: dict[str, Any], timeout: float) -> tuple[int, Any] | None:
        token = data["token"]
        with self._proving:
            if token in self._ours:
                return None
            status, body = self._pass(client, data, *IDENTITY, IDENTITY[1], None, None, timeout)
            if self._judge(token, status, body, *IDENTITY):
                return None
        if token_refused(status, body):
            return status, _bare(body)
        refuse(*IDENTITY, "could not prove whose session this is", status_code=UNAVAILABLE)

    def _our_count(self, method: str, where: str, status: int, body: Any) -> tuple[int, Any]:
        count = body.get("messages_count") if isinstance(body, dict) else None
        if type(count) is not int:
            refuse(method, where, "the counter is not a whole number", status_code=BAD_GATEWAY)
        return status, {"success": True, "httpCode": status, "messages_count": min(max(count, 0), 1)}

    def _cut(self, row: tuple[str, str], method: str, where: str, status: int, body: Any, *,
             targeted: bool) -> tuple[int, Any]:
        if not 200 <= status < 300:
            return status, _bare(body)
        fan = self.people.fan
        if row in (INBOX, UNREAD):
            if not isinstance(body, dict) or not isinstance(body.get("conversations"), list):
                return status, None
            kept = [r for r in body["conversations"] if isinstance(r, dict) and isinstance(r.get("partner"), dict)
                    and r["partner"].get("uid") == fan and self._only_us(r)]
            if cut := len(body["conversations"]) - len(kept):
                log.info("loyalfans_fence_cut %s %s: %d rows", method, where, cut)
                if targeted and not kept:
                    refuse(method, where, "our fan's row contradicts itself", status_code=BAD_GATEWAY)
            if targeted and not kept and body.get("page_token"):
                refuse(method, where, "our fan's row may be on another page", status_code=BAD_GATEWAY)
            body = {k: body[k] for k in ("success", "httpCode", "page_token") if k in body} | {"conversations": kept}
        elif row == SALES:
            if not isinstance(body, dict) or not all(uid == fan for uid in _buyers(body)) or \
                    not self._only_us(body.get("transactions")):
                refuse(method, where, "a receipt that is not our fan's", status_code=BAD_GATEWAY)
        elif row in (THREAD, ONE, SEND):
            partner = body.get("partner") if isinstance(body, dict) else None
            if any(uid != fan for uid in _named(partner)) or not self._only_us(body):
                refuse(method, where, "the answer is about somebody else",
                       status_code=BAD_GATEWAY if row == SEND else FORBIDDEN)
        self.pictures.update(_pictures(body))
        return status, body

    def _only_us(self, node: Any) -> bool:
        return all(isinstance(uid, str) and uid in self.people for uid in _people_in(node))

    def adapter_send(self, real: Callable[..., requests.Response], adapter: Any, request: requests.PreparedRequest,
                     *a: Any, **kw: Any) -> requests.Response:
        host = urlsplit(request.url or "").netloc
        if not names_site(host) and not names_site(request.headers.get("Host") or ""):
            return real(adapter, request, *a, **kw)
        call, self._wire.call = self._wire.call, None
        if call is not None and _is_call(request, call):
            with self._open(SITE_HOST):
                return real(adapter, request, *a, **kw)
        if host not in PICTURE_HOSTS:
            refuse(request.method, "(requests)", "a call to the site past the Shim's one way out")
        if request.method != "GET" or request.body or request.url not in self.pictures:
            refuse(request.method, "(picture)", "not a picture our own chat showed")
        if not {h.lower() for h in request.headers} <= PICTURE_HEADERS:
            refuse(request.method, "(picture)", "a header a picture does not need")
        with self._open(host):
            response = real(adapter, request, *a, **kw)
        location = response.headers.get("Location")
        if location and _picture_url(urljoin(request.url, location)) not in self.pictures:
            response.close()
            refuse(request.method, "(picture)", "redirected to an address our own chat did not show")
        return response

    async def dial(self, real: Callable[..., Any], owner: Any, url: str, *a: Any, **kw: Any) -> _Listener:
        at = urlsplit(url)
        query = parse_qs(at.query, keep_blank_values=True)
        token = query.pop("token", [""])
        if (at.scheme, at.netloc, at.path, at.fragment) != ("wss", SOCKET_HOST, SOCKET[1], "") or \
                query != {"EIO": ["4"], "transport": ["websocket"]}:
            refuse(*SOCKET, "not the one socket on the list")
        if len(token) != 1 or token[0] not in self._ours:
            refuse(*SOCKET, "the session is not our creator's")
        door = _dialing.set(SOCKET_HOST)
        self._dials += 1
        try:
            return _Listener(await real(owner, url, *a, **kw))
        finally:
            self._dials -= 1
            _dialing.reset(door)

    @contextmanager
    def _open(self, host: str) -> Iterator[None]:
        self._wire.host = host
        try:
            yield
        finally:
            self._wire.host = None

    def host(self, layer: str, host: Any) -> None:
        if host is not None and names_site(host, but=self._wire.host or _dialing.get()):
            refuse("-", f"({layer})", "a call to the site past the Shim's one way out")

    def bytes_out(self, chunks: Any) -> None:
        head = b""
        for chunk in chunks if isinstance(chunks, (list, tuple)) else (chunks,):
            head += bytes(memoryview(chunk).cast("B")[:8192 - len(head)]) if len(chunk) else b""
        if not head:
            return
        if head[0] in (4, 5, 0x16) or b"\x09loyalfans\x03com" in head.lower():
            return self.host("bytes", head)
        first, _, rest = head.partition(b"\r\n")
        words = first.split(b" ")
        if len(words) != 3 or not words[2].startswith(b"HTTP/1") or not words[0].isalpha():
            return
        target = words[1]
        if words[0] == b"CONNECT" or not target.startswith(b"/"):
            self.host("request line", re.split(rb"[/?#]", target.split(b"://", 1)[-1], maxsplit=1)[0])
        for line in rest.split(b"\r\n\r\n", 1)[0].split(b"\r\n"):
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"host":
                self.host("Host header", value)

    def audit(self, event: str, args: tuple[Any, ...]) -> None:
        if event in _LOOKUPS:
            if not (self._dials and args[0] in (SOCKET_HOST, SOCKET_HOST.encode())):
                self.host("name lookup", args[0])
        elif event in _CONNECTS:
            if isinstance(args[1], tuple):
                self.host("connect", args[1][0])
        elif event in _PROGRAMS:
            words = [w if isinstance(w, (str, bytes)) else str(w) for a in args[:2]
                     for w in (a if isinstance(a, (list, tuple)) else (a,))]
            if any(re.search(r"loyalfans[^/\s]*\.com", _text(w), re.I) for w in words):
                refuse("-", "(program)", "a program started for the site")

    def _patch(self, owner: Any, name: str, make: Callable[[Any], Any]) -> None:
        new = make(getattr(owner, name))
        setattr(owner, name, new)
        self._put_in.append((owner, name, new))

    def install(self) -> None:
        global _installed
        if _installed is not None:
            raise NoStart("a fence is already in place")
        _installed = self
        fence = self
        sys.modules["uvloop"] = None  # type: ignore[assignment]
        self._patch(LoyalFansClient, "_send", lambda real: lambda client, *a, **kw: fence.send(client, *a, **kw))
        self._patch(requests.adapters.HTTPAdapter, "send",
                    lambda real: lambda adapter, request, *a, **kw: fence.adapter_send(real, adapter, request, *a, **kw))
        self._patch(LoyalFansSocket, "_dial", lambda real: lambda owner, *a, **kw: fence.dial(real, owner, *a, **kw))
        for owner, names in ((socket.socket, ("send", "sendall", "sendto", "sendmsg")),
                             (ssl.SSLSocket, ("send", "write")), (ssl.SSLObject, ("write",))):
            for name in names:
                self._patch(owner, name, self._sniffing)
        for name in ("wrap_socket", "wrap_bio"):
            self._patch(ssl.SSLContext, name, self._naming)
        self._patch_curl()
        self._patch_playwright()
        sys.addaudithook(self.audit)

    def _sniffing(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def write(sock: Any, data: Any, *a: Any, **kw: Any) -> Any:
            self.bytes_out(data)
            return real(sock, data, *a, **kw)
        return write

    def _naming(self, real: Callable[..., Any]) -> Callable[..., Any]:
        at = 4 if real.__name__ == "wrap_socket" else 3

        def wrap(context: Any, *a: Any, **kw: Any) -> Any:
            self.host("TLS name", kw.get("server_hostname", a[at] if len(a) > at else None))
            return real(context, *a, **kw)
        return wrap

    def _patch_curl(self) -> None:
        try:
            from curl_cffi import CurlOpt
            from curl_cffi.curl import Curl
        except ImportError:
            return

        def make(real: Callable[..., Any]) -> Callable[..., Any]:
            named = {getattr(CurlOpt, n) for n in ("URL", "PROXY", "PRE_PROXY", "RESOLVE", "CONNECT_TO", "HTTPHEADER",
                                                   "PROXYHEADER", "CUSTOMREQUEST", "DOH_URL") if hasattr(CurlOpt, n)}

            def setopt(curl: Any, option: Any, value: Any) -> Any:
                if option == getattr(CurlOpt, "CURLU", None):
                    refuse("-", "(curl)", "an address the fence cannot read")
                if option == CurlOpt.FOLLOWLOCATION:
                    value = 0
                elif option in named and value is not None:
                    for item in value if isinstance(value, (list, tuple)) else (value,):
                        text = _text(item)
                        if option != CurlOpt.HTTPHEADER or text.split(":")[0].strip().lower() == "host":
                            self.host("curl", re.split(r"[?#]", text)[0])
                return real(curl, option, value)
            return setopt
        self._patch(Curl, "setopt", make)

    def _patch_playwright(self) -> None:
        try:
            from playwright._impl._browser import Browser
            from playwright._impl._browser_type import BrowserType
            from playwright._impl._connection import Connection
        except ImportError:
            return

        def silenced(real: Callable[..., Any]) -> Callable[..., Any]:
            async def opened(owner: Any, *a: Any, **kw: Any) -> Any:
                got = await real(owner, *a, **kw)
                for context in getattr(got, "contexts", [got]):
                    await context.route_web_socket(lambda _url: True, lambda _socket: None)
                    self._silent.add(context)
                return got
            return opened
        self._patch(BrowserType, "connect_over_cdp", silenced)
        self._patch(Browser, "new_context", silenced)

        def make(real: Callable[..., Any]) -> Callable[..., Any]:
            def message(connection: Any, target: Any, method: str, params: Any, *a: Any, **kw: Any) -> Any:
                self.browser(method, params)
                if method == "goto" and target._page.context not in self._silent:
                    refuse("-", "(browser)", "the linking window could open a socket")
                return real(connection, target, method, params, *a, **kw)
            return message
        self._patch(Connection, "_send_message_to_server", make)

    def browser(self, method: str, params: Any) -> None:
        params = params if isinstance(params, dict) else {}
        named = any(names_site(s) for s in _strings(params))
        if method == "goto" and named and params.get("url") not in LOGIN_PAGES:
            refuse("-", "(browser)", "the linking window opens the login page only")
        if "expression" in params:
            if _REACHES.search(str(params["expression"])):
                refuse("-", "(browser)", "a page script that calls out or moves the page")
        elif named and method != "goto" and method not in _BLOCKERS \
                and not method.endswith(("ookies", "torageState", "nsertText")) \
                and not method.startswith(("wait", "query", "is", "fill", "type")):
            refuse("-", "(browser)", "a browser command that names the site")

    def check(self) -> None:
        for owner, name, put_in in self._put_in:
            if owner.__dict__.get(name) is not put_in:
                raise NoStart(f"the fence is not in place at {owner.__name__}.{name}")
        if _installed is not self or not self._put_in:
            raise NoStart("the fence is not in place")
        made_up = f"probe.{SITE}.invalid"
        ours = {"uid": self.people.creator, "token": "probe", "user_agent": "probe"}
        client = LoyalFansClient(None, timeout=1)  # type: ignore[arg-type]
        a, b = socket.socketpair()
        try:
            _must_refuse("name lookup", lambda: socket.getaddrinfo(made_up, 443, flags=socket.AI_NUMERICHOST))
            _must_refuse("request line", lambda: a.sendall(f"CONNECT {made_up}:443 HTTP/1.1\r\n\r\n".encode()))
            _must_refuse("TLS name", lambda: ssl.create_default_context().wrap_bio(
                ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname=made_up))
            _must_refuse("requests", lambda: requests.get(f"https://{made_up}/", timeout=1))
            for method, path in (("GET", "v1/messages/with/probe"), ("GET", "v2/friendship/follow/probe"),
                                 ("POST", "v2/probe")):
                _must_refuse("the Shim's one way out", lambda: client._send(ours, method, path, "probe", timeout=1))
        finally:
            a.close()
            b.close()
            client.http.close()


_installed: Fence | None = None
_LOOKUPS = frozenset({"socket.getaddrinfo", "socket.gethostbyname"})
_CONNECTS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})
_PROGRAMS = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"})
_BLOCKERS = frozenset({"setNetworkInterceptionPatterns", "setWebSocketInterceptionPatterns"})
_REACHES = re.compile(r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|\bimport\s*\(|window\.open|\.submit\("
                      r"|location\s*(?:\.\s*href\s*)?=(?!=)|location\s*\.\s*(?:assign|replace|reload)|history\s*\.")


def _text(value: Any) -> str:
    return value.decode("latin-1") if isinstance(value, (bytes, bytearray)) else str(value)


def _bare(body: Any) -> dict[str, Any]:
    error = body.get("error") if isinstance(body, dict) else None
    return {"error": error} if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,40}", error) else {}


def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _strings(value)


def _is_call(request: requests.PreparedRequest, call: tuple[str, str, Any, Any]) -> bool:
    method, url, params, body = call
    asked = requests.Request(method, url, params=params).prepare().url
    sent = None if request.body is None else json.loads(request.body)
    return (request.method, request.url, sent) == (method, asked, body) and "Host" not in request.headers


def _must_refuse(what: str, probe: Callable[[], Any]) -> None:
    try:
        probe()
    except FenceRefused:
        return
    except Exception:  # noqa: BLE001
        pass
    raise NoStart(f"the fence let a probe through at: {what}")


def check_client(source: str) -> None:
    tree = next((n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "LoyalFansClient"), None)
    if tree is None:
        raise NoStart("LoyalFansClient is not the class the fence knows")
    for part in tree.body:
        name = getattr(part, "name", "the class body")
        if name not in ("__init__", "_send", "picture") and any(
                isinstance(n, ast.Attribute) and n.attr == "http" or isinstance(n, ast.Constant) and n.value == "http"
                for n in ast.walk(part)):
            raise NoStart(f"LoyalFansClient.{name} is a second way out")
