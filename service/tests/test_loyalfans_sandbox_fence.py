#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import http.server  # noqa: E402
import itertools  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import ssl  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import urllib.request  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402
from importlib.util import find_spec  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402
from unittest.mock import patch  # noqa: E402
from urllib.parse import quote  # noqa: E402

import requests  # noqa: E402
from playwright._impl._browser import Browser  # noqa: E402
from playwright._impl._browser_type import BrowserType  # noqa: E402
from playwright._impl._connection import Connection  # noqa: E402
from playwright._impl._helper import RouteHandler  # noqa: E402
from playwright._impl._network import WebSocketRouteHandler  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
for _dir in ("fanvue", "loyalfans", "scripts"):
    sys.path.insert(0, str(ROOT / _dir))

import loyalfans_client  # noqa: E402
import loyalfans_sandbox_fence as fencing  # noqa: E402
import loyalfans_session  # noqa: E402
import loyalfans_socket  # noqa: E402
import remote_login_loyalfans  # noqa: E402
from loyalfans_sandbox_fence import Fence, FenceRefused, NoStart, People  # noqa: E402
from loyalfans_sandbox_proof import (  # noqa: E402
    CDN, CREATOR, FANS, FOURTH_FAN, OTHER_CREATOR, OTHERS, OUR_FAN, THIRD_FAN, UA, FakeSite, avatar, heard, rows_naming,
    running, send_text, token, until, write_people)
from loyalfans_shim import LoyalFansShimClient  # noqa: E402
from loyalfans_socket import LoyalFansSocket  # noqa: E402

REAL_ADAPTER_SEND = requests.adapters.HTTPAdapter.send
HOME = Path(tempfile.mkdtemp(prefix="lf-fence-"))
MID = "0" * 24
THREAD, ONE = f"v1/messages/with/{OUR_FAN}", f"v2/messages/get-message/{OUR_FAN}/{MID}"
SEND = "v2/messages/send-message"
TEXT = {"request_id": "synthetic", "lcm": False, "message": "hello", "media": [], "to_uid": OUR_FAN}
BLOCKED_HOSTS = ("www.loyalfans.com", "interact.loyalfans.com", "public-cdn2.loyalfans.com", "LOYALFANS.com",
                 "www.loyalfans.com.", "\uff57ww.loyalfans.com")
LOOPBACK = ("127.0.0.1", "::1", "localhost", "", None)
_n = itertools.count(1)
_told: set[str] = set()


class Net:
    def __init__(self) -> None:
        self.site = FakeSite()
        self.wire = False

    def send(self, adapter: Any, request: Any, **kw: Any) -> Any:
        return REAL_ADAPTER_SEND(adapter, request, **kw) if self.wire else self.site.send(adapter, request, **kw)


net = Net()
requests.adapters.HTTPAdapter.send = lambda adapter, request, **kw: net.send(adapter, request, **kw)
pw_seen: list[tuple[str, Any]] = []


class PwContext:
    def __init__(self, *, deaf: bool = False) -> None:
        self.deaf = deaf

    async def route_web_socket(self, url: Any, handler: Any) -> None:
        if self.deaf:
            raise RuntimeError("no such command")
        assert url("wss://interact.loyalfans.com/socket.io/") and url("wss://example.com/")
        assert handler(types.SimpleNamespace()) is None
        pw_seen.append(("no sockets", self))

    def goto(self, url: str) -> Any:
        frame = types.SimpleNamespace(_page=types.SimpleNamespace(context=self))
        return Connection._send_message_to_server(None, frame, "goto", {"url": url}, 1)


async def _pw_connect(contexts: list[PwContext], *_a: Any, **_kw: Any) -> Any:
    return types.SimpleNamespace(contexts=contexts)


async def _pw_new_context(context: PwContext, *_a: Any, **_kw: Any) -> Any:
    return context


Connection._send_message_to_server = lambda _con, target, method, params, *_a, **_kw: pw_seen.append(
    (method, target and target._page.context))
BrowserType.connect_over_cdp, Browser.new_context = _pw_connect, _pw_new_context
fence = Fence(People(OUR_FAN, CREATOR))
fence.install()
fence.check()


def _loopback_only(event: str, args: tuple[Any, ...]) -> None:
    host = args[0] if event in ("socket.getaddrinfo", "socket.gethostbyname") else \
        args[1][0] if event == "socket.connect" and isinstance(args[1], tuple) else None
    if isinstance(host, bytes):
        host = host.decode()
    if host not in LOOPBACK:
        raise RuntimeError("a test reached for the network")


sys.addaudithook(_loopback_only)


def fresh() -> FakeSite:
    net.site, net.wire = FakeSite(), False
    fence.pictures.clear()
    fence.allow_send = False
    return net.site


def client(site: FakeSite, account: str = CREATOR, *, hours: float = 24, proxy: str | None = None) -> Any:
    n = next(_n)
    path = HOME / f"s{n}" / "loyalfans_session.json"
    path.parent.mkdir()
    secret = token(account, hours=hours, n=n)
    site.accounts[secret] = account
    loyalfans_session.save(path, token=secret, user_agent=UA, uid=CREATOR, slug="madeupcreator", now=time.time())
    return loyalfans_client.LoyalFansClient(loyalfans_session.LoyalFansSession(path), proxy_url=proxy, timeout=5)


def raw(c: Any, method: str, path: str, **kw: Any) -> tuple[int, Any]:
    return c._send(c.session.read(), method, path, "label", timeout=5, **kw)


def refused(call: Callable[[], Any], *, status: int = 403) -> None:
    with heard() as log:
        try:
            got = call()
        except FenceRefused as e:
            assert e.status_code == status, e.status_code
        else:
            raise AssertionError(f"let through: {got!r}")
    lines = [line for line in log.lines if "loyalfans_fence_refused" in line]
    assert lines, "no log line"
    assert not any(w in line for line in log.lines for w in (*OTHERS, *FANS, *FANS.values(), CREATOR)), log.lines


def unseen(site: FakeSite, call: Callable[[], Any], **kw: Any) -> None:
    before = len(site.seen)
    refused(call, **kw)
    assert len(site.seen) == before, site.seen[before:]


@contextlib.contextmanager
def sends_open() -> Iterator[None]:
    fence.allow_send = True
    try:
        yield
    finally:
        fence.allow_send = False


def case_the_allowed_calls_reach_the_site() -> None:
    site, c = fresh(), None
    c = client(site)
    uid = site.say(OUR_FAN)
    assert c.me()["uid"] == CREATOR
    assert [r["partner"]["uid"] for r in c.inbox()[0]] == [OUR_FAN]
    assert c.chat_row(OUR_FAN)["partner"]["uid"] == OUR_FAN
    assert c.unread_count() == 1
    assert len(c.unread()) == 1
    assert c.thread_page(OUR_FAN)["messages"][0]["uid"] == uid
    assert c.thread_page(OUR_FAN, mid="f" * 24)["messages"][0]["uid"] == uid
    assert c.message(OUR_FAN, uid)["uid"] == uid
    assert raw(c, "POST", "v1/auth/refresh-token", json={})[0] == 200
    assert fence.allowed() == [
        "GET v1/auth/user/me", "POST v2/messages", "GET v1/messages/unread/counter", "GET v1/messages/unread",
        "GET v1/messages/with/{fan}", "GET v2/messages/get-message/{fan}/{message}", "POST v2/funds/transactions-history/list",
        "POST v1/auth/refresh-token", "WS /socket.io/"]


def case_every_other_route_is_refused() -> None:
    site, f, t = fresh(), OUR_FAN, THIRD_FAN
    c = client(site)
    for method, path, body in (
            ("GET", f"v1/messages/with/{t}", None), ("GET", f"v2/messages/get-message/{t}/{MID}", None),
            ("GET", f"v1/messages/gallery/{f}", None), ("GET", f"v2/messages/gallery/{t}", None),
            ("POST", f"v1/messages/mark-read/{f}", {}), ("POST", f"v1/messages/mark-unread/{f}", {}),
            ("GET", f"v2/friendship/follow/{f}", None), ("GET", f"v2/friendship/unfollow/{f}", None),
            ("POST", f"v2/friendship/follow/{t}", {}), ("POST", "v2/messages/broadcast", {"message": "hello"}),
            ("POST", "v1/posts/create", {"text": "hello"}), ("POST", "v2/messages/send-message-list", TEXT),
            ("POST", "v1/upload/image", {}), ("DELETE", ONE, None), ("GET", "v3/unknown", None), ("GET", "", None)):
        with sends_open():
            unseen(site, lambda: raw(c, method, path, json=body))
        unseen(site, lambda: raw(c, method, path, json=body))


def case_a_wrong_method_on_an_allowed_path_is_refused() -> None:
    site = fresh()
    c = client(site)
    for method, path in (("POST", "v1/auth/user/me"), ("GET", "v2/messages"), ("PUT", "v2/messages"),
                         ("DELETE", THREAD), ("POST", THREAD), ("POST", ONE), ("GET", "v1/auth/refresh-token"),
                         ("PATCH", "v1/messages/unread"), ("POST", "v1/messages/unread/counter"), ("get", THREAD)):
        unseen(site, lambda: raw(c, method, path))


def case_path_tricks_are_refused() -> None:
    site = fresh()
    c = client(site)
    for path in (f"v1/messages/with/{OUR_FAN}/../{THIRD_FAN}", f"v1/messages/with/../with/{OUR_FAN}",
                 f"v1/messages/with/{OUR_FAN}%2f..%2f{THIRD_FAN}", f"v1/messages/with%2f{OUR_FAN}",
                 f"V1/messages/with/{OUR_FAN}", f"v1/messages/with/{OUR_FAN.upper()}", f"{THREAD}/", f"/{THREAD}",
                 f"v1//messages/with/{OUR_FAN}", f"v1/messages/with//{OUR_FAN}", f"{THREAD}?mid={MID}", f"{THREAD}#x",
                 f"{THREAD}\n", f"{THREAD} ", f"{THREAD};x", f"{ONE}/", f"{ONE}?x=1", f"{ONE[:-1]}g", f"{ONE[:-1]}",
                 "v1/auth/user/me/", "v1/auth/user/me?x=1", "v1/auth/user/../user/me", "v1/messages/unread/"):
        unseen(site, lambda: raw(c, "GET", path))
    unseen(site, lambda: raw(c, "POST", "v2/messages/", json={"limit": 20}))
    unseen(site, lambda: raw(c, "GET", None))  # type: ignore[arg-type]


def case_extra_keys_are_refused() -> None:
    site = fresh()
    c = client(site)
    for body in ({"limit": 20, "search_term": "x"}, {"limit": 20, "user_uid": THIRD_FAN}, {"limit": 20, "x": 1},
                 {"limit": 20, "user_list_id": "1"}, {"limit": 20, "user_uid": [OUR_FAN]}, {"limit": True}, {},
                 {"limit": 5000}, {"limit": 20, "page_token": 1}, None, []):
        unseen(site, lambda: raw(c, "POST", "v2/messages", json=body))
    unseen(site, lambda: raw(c, "POST", "v2/messages", json={"limit": 20}, params={"user_uid": THIRD_FAN}))
    for path, params in ((THREAD, {"timezone": "UTC"}), (THREAD, {"mid": MID, "to": THIRD_FAN}), (THREAD, {"mid": "x"}),
                         (THREAD, {"mid": [MID, THIRD_FAN]}), (THREAD, "mid=x"), (ONE, {"x": "1"}),
                         ("v1/auth/user/me", {"uid": THIRD_FAN}), ("v1/messages/unread", {"x": "1"}),
                         ("v1/messages/unread/counter", {"x": "1"})):
        unseen(site, lambda: raw(c, "GET", path, params=params))
    for path in (THREAD, ONE, "v1/auth/user/me", "v1/messages/unread", "v1/messages/unread/counter"):
        unseen(site, lambda: raw(c, "GET", path, json={"to_uid": THIRD_FAN}))


def case_a_send_needs_the_switch_our_fan_and_the_exact_body() -> None:
    site = fresh()
    c = client(site)
    for fan in FANS:
        unseen(site, lambda: send_text(c, fan))
    with sends_open():
        send_text(c, OUR_FAN)
        assert [body for m, u, body, _ in site.seen if u.endswith(SEND)] == [TEXT]
        for bad in ({"to_uid": THIRD_FAN}, {"to_uid": [OUR_FAN]}, {"to_uid": f"{OUR_FAN},{THIRD_FAN}"}, {"lcm": True},
                    {"lcm": 0}, {"media": ["x"]}, {"media": ""}, {"message": ""}, {"message": ["x"]}, {"request_id": ""},
                    {"price": 5}, {"user_list_id": "1"}, {"to_uids": [THIRD_FAN]}):
            unseen(site, lambda: raw(c, "POST", SEND, json={**TEXT, **bad}))
        for fan in (THIRD_FAN, FOURTH_FAN, CREATOR, ""):
            unseen(site, lambda: send_text(c, fan))
        for key in TEXT:
            unseen(site, lambda: raw(c, "POST", SEND, json={k: v for k, v in TEXT.items() if k != key}))
        unseen(site, lambda: raw(c, "POST", SEND, json=TEXT, params={"x": "1"}))
        assert fence.allowed()[-1] == "POST v2/messages/send-message"


def case_inbox_and_unread_lose_every_row_that_is_not_our_fans() -> None:
    site = fresh()
    site.per_page = 9
    c = client(site)
    for fan in FANS:
        site.say(fan)
    ours = site._inbox_row(OUR_FAN)
    odd = [None, "x", {}, {**ours, "partner": None}, {**ours, "partner": {}}, {**ours, "partner": {"uid": [OUR_FAN]}},
           {**ours, "partner": THIRD_FAN}, {**ours, "last_message": {**ours["last_message"], "to_uid": THIRD_FAN}}]
    rows = [*odd, ours, *(site._inbox_row(f) for f in (THIRD_FAN, FOURTH_FAN))]
    site.answers["POST", "v2/messages"] = (200, {"conversations": rows, "page_token": "77", "seen_by": THIRD_FAN})
    status, body = raw(c, "POST", "v2/messages", json={"limit": 20})
    assert (status, body) == (200, {"conversations": [ours], "page_token": "77"}), body
    del site.answers["POST", "v2/messages"]
    status, body = raw(c, "GET", "v1/messages/unread")
    assert [r["partner"]["uid"] for r in body["conversations"]] == [OUR_FAN]
    site.answers["POST", "v2/messages"] = (200, {"conversations": {THIRD_FAN: ours}})
    assert raw(c, "POST", "v2/messages", json={"limit": 20}) == (200, None)


def case_receipts_pass_only_when_every_buyer_is_our_fan() -> None:
    site = fresh()
    c = client(site)
    path = "v2/funds/transactions-history/list"
    ask = {"page": 1, "limit": 100, "date_from": "2026-01-01", "date_to": "2026-01-03", "timezone": "UTC"}
    good = {"id": "r1", "member": {"uid": OUR_FAN, "slug": FANS[OUR_FAN]}, "type": "lcm"}

    def answer(*rows: Any) -> dict[str, Any]:
        return {"success": True, "page_meta": {"total": len(rows), "from": 1, "to": len(rows)},
                "transactions": [{"transactions": list(rows)}]}

    for body in (answer(good, good), {**answer(), "transactions": []}):
        site.answers["POST", path] = (200, body)
        assert raw(c, "POST", path, json=ask) == (200, body)
    for bad in ({"member": {"uid": THIRD_FAN}}, {"member": THIRD_FAN}, {"member": None}, {"member": {}},
                {"user": {"uid": THIRD_FAN}}):
        site.answers["POST", path] = (200, answer(good, {**good, **bad}))
        refused(lambda: raw(c, "POST", path, json=ask), status=502)
    for odd in ([], {}, {"transactions": {}}, {"transactions": [{}]}, answer(None)):
        site.answers["POST", path] = (200, odd)
        refused(lambda: raw(c, "POST", path, json=ask), status=502)
    for bad in ({"page": 0}, {"page": "1"}, {"limit": 101}, {"timezone": "X"}, {"date_from": "x"}, {"member_uid": OUR_FAN}):
        unseen(site, lambda: raw(c, "POST", path, json={**ask, **bad}))
    for key in ask:
        unseen(site, lambda: raw(c, "POST", path, json={k: v for k, v in ask.items() if k != key}))
    unseen(site, lambda: raw(c, "POST", path, json=ask, params={"x": "1"}))
    unseen(site, lambda: raw(c, "GET", path))
    unseen(site, lambda: raw(c, "POST", path.replace("v2", "v1"), json=ask))


def _strangers() -> Iterator[dict[str, Any]]:
    named = {"uid": THIRD_FAN, "slug": FANS[THIRD_FAN]}
    for key in ("sender", "recipient", "from", "user", "author", "to"):
        for value in (THIRD_FAN, FANS[THIRD_FAN], named, {"slug": FANS[THIRD_FAN]}, {"uid": None, "name": "x"}, [named], 7):
            yield {key: value}
    yield {"participants": [OUR_FAN, THIRD_FAN]}
    yield {"participants": [{"uid": OUR_FAN}, {"uid": THIRD_FAN}]}
    yield {"participants": {THIRD_FAN: {}, OUR_FAN: {"uid": OUR_FAN}}}
    for unnamed in ({THIRD_FAN: {}}, {THIRD_FAN: None}, {FANS[THIRD_FAN]: {}}, [{THIRD_FAN: {}}],
                    {"uid": None, THIRD_FAN: {}}):
        yield {"participants": unnamed}
    yield {"to_uid": THIRD_FAN}
    yield {"author_uid": [THIRD_FAN]}


NOBODY = {"to_uid": None, "sender_uid": "", "user": {}, "sender": None, "recipient": {"uid": None}, "participants": [],
          "media_uid": "m1", "message_uid": MID, "from": OUR_FAN, "author": {"uid": CREATOR}}


def case_a_stranger_in_any_shape_costs_the_row_or_the_answer() -> None:
    site = fresh()
    site.per_page = 9
    c = client(site)
    uid = site.say(OUR_FAN)
    ours, unread = site._inbox_row(OUR_FAN), site._unread_row(OUR_FAN)
    good = site._answer("GET", THREAD, {}, None, "")[1]
    message = good["messages"][0]
    one = f"v2/messages/get-message/{OUR_FAN}/{uid}"
    for odd in _strangers():
        for call, row in ((("POST", "v2/messages", {"limit": 20}), ours), (("GET", "v1/messages/unread", None), unread)):
            for bad in ({**row, **odd}, {**row, "last_message": {**row["last_message"], **odd}}):
                site.answers[call[:2]] = (200, {"conversations": [bad, row]})
                assert raw(c, *call[:2], json=call[2])[1]["conversations"] == [row], odd
        for path, body in ((THREAD, {**good, "messages": [{**message, **odd}]}), (THREAD, {**good, **odd}),
                           (one, {"message": {**message, **odd}}), (one, {"message": message, **odd})):
            site.answers["GET", path] = (200, body)
            refused(lambda: raw(c, "GET", path))


def case_a_field_that_names_nobody_cuts_nothing() -> None:
    site = fresh()
    c = client(site)
    uid = site.say(OUR_FAN)
    row, unread = {**site._inbox_row(OUR_FAN), **NOBODY}, {**site._unread_row(OUR_FAN), **NOBODY}
    row["last_message"] = {**row["last_message"], **NOBODY}
    site.answers["POST", "v2/messages"] = (200, {"conversations": [row]})
    site.answers["GET", "v1/messages/unread"] = (200, {"conversations": [unread]})
    assert raw(c, "POST", "v2/messages", json={"limit": 20})[1]["conversations"] == [row]
    assert raw(c, "GET", "v1/messages/unread")[1]["conversations"] == [unread]
    good = site._answer("GET", THREAD, {}, None, "")[1]
    message = {**good["messages"][0], **NOBODY}
    for path, body in ((THREAD, {**good, "messages": [message]}), (THREAD, {**good, "partner": None}),
                       (f"v2/messages/get-message/{OUR_FAN}/{uid}", {"message": message, "partner": {}})):
        site.answers["GET", path] = (200, body)
        assert raw(c, "GET", path) == (200, body)


def case_a_contradiction_about_our_fan_is_no_empty_list() -> None:
    site = fresh()
    c = client(site)
    site.say(OUR_FAN)
    row = site._inbox_row(OUR_FAN)
    ask = {"limit": 20, "user_uid": OUR_FAN}
    for bad in ({**row, "sender": THIRD_FAN}, {**row, "partner": {**row["partner"], "uid": None}},
                {**row, "partner": OUR_FAN}):
        site.answers["POST", "v2/messages"] = (200, {"conversations": [bad]})
        refused(lambda: raw(c, "POST", "v2/messages", json=ask), status=502)
        refused(lambda: c.chat_row(OUR_FAN), status=502)
        assert raw(c, "POST", "v2/messages", json={"limit": 20})[1]["conversations"] == []
        site.answers["POST", "v2/messages"] = (200, {"conversations": [bad, row]})
        assert c.chat_row(OUR_FAN) == row
    site.answers["POST", "v2/messages"] = (200, {"conversations": []})
    assert c.chat_row(OUR_FAN) is None
    site.answers["POST", "v2/messages"] = (200, {"conversations": [], "page_token": "20"})
    refused(lambda: c.chat_row(OUR_FAN), status=502)
    assert raw(c, "POST", "v2/messages", json={"limit": 20})[1] == {"conversations": [], "page_token": "20"}


def case_a_page_without_our_fan_still_leads_to_the_next() -> None:
    site = fresh()
    c = client(site)
    for fan in (OUR_FAN, THIRD_FAN, FOURTH_FAN):
        site.say(fan)
    seen, page = [], None
    while True:
        rows, page = c.inbox(page_token=page)
        seen.append([r["partner"]["uid"] for r in rows])
        if page is None:
            break
    assert seen == [[], [], [OUR_FAN]], seen


def case_the_counter_says_no_more_than_our_one_chat() -> None:
    site = fresh()
    c = client(site)
    assert c.unread_count() == 0
    site.say(THIRD_FAN), site.say(FOURTH_FAN), site.say(OUR_FAN)
    assert len(site.counted) == 3 and c.unread_count() == 1
    c.thread_page(OUR_FAN)
    assert OUR_FAN not in site.unread and c.unread_count() == 1
    before = len(site.seen)
    c.unread_count()
    assert len(site.seen) == before + 1, "the counter costs one call"
    for count, told in ((0, 0), (1, 1), (7, 1), (-2, 0)):
        site.answers["GET", "v1/messages/unread/counter"] = (200, {"messages_count": count, "from": THIRD_FAN})
        assert raw(c, "GET", "v1/messages/unread/counter")[1]["messages_count"] == told
    for body in ({"messages_count": "3"}, {"messages_count": True}, {"messages_count": None}, {"messages_count": 1.0}, {},
                 [], None):
        site.answers["GET", "v1/messages/unread/counter"] = (200, body)
        refused(lambda: raw(c, "GET", "v1/messages/unread/counter"), status=502)


def case_our_fans_unread_survives_the_pollers_own_reads() -> None:
    import read_flip

    site, db = fresh(), Path(_harness.DB_PATH)

    def told() -> list[int]:
        with contextlib.closing(sqlite3.connect(db)) as con:
            return [n for (n,) in con.execute("SELECT unread_count FROM chats WHERE account_id = ?", (CREATOR,))]

    def asked(path: str) -> int:
        return sum(u.split("?")[0].endswith(path) for _, u, _, _ in site.seen)

    async def play() -> None:
        async with running(site, HOME / "unread") as (server, _app, _shim):
            site.say(OUR_FAN, ms=int(time.time() * 1000) - 3_600_000)
            server._start_account_pump(CREATOR)
            await until(lambda: asked("unread/counter"), "the first tick")
            for _ in range(3):
                reads = asked(THREAD)
                site.say(OUR_FAN)
                await until(lambda: asked(THREAD) > reads, "the poller's own read")
                await until(lambda: any(told()), "our fan's unread")
                counts = asked("unread/counter")
                await until(lambda: asked("unread/counter") >= counts + 2, "two more counts")
                assert OUR_FAN not in site.unread
                assert any(told()), "our fan's unread was wiped, nobody opened the chat"

    with patch.object(read_flip, "COUNTER_LAG_MS", 0):
        asyncio.run(play())


def case_an_answer_about_somebody_else_is_refused_whole() -> None:
    site = fresh()
    c = client(site)
    uid = site.say(OUR_FAN)
    other = site._inbox_row(OUR_FAN)["partner"] | {"uid": THIRD_FAN}
    good = site._answer("GET", THREAD, {}, None, "")[1]
    message = good["messages"][0]
    one = f"v2/messages/get-message/{OUR_FAN}/{uid}"
    for path, body in ((THREAD, {**good, "partner": other}), (THREAD, {**good, "partner": THIRD_FAN}),
                       (THREAD, {**good, "messages": [message, {**message, "user": other}]}),
                       (one, {"message": {**message, "user": other}}), (one, {"message": message, "partner": other}),
                       (one, {"message": {**message, "to_uid": THIRD_FAN}})):
        site.answers["GET", path] = (200, body)
        refused(lambda: raw(c, "GET", path))
    with sends_open():
        site.answers["POST", SEND] = (200, {"success": True, "message": {**message, "user": other}})
        refused(lambda: send_text(c, OUR_FAN), status=502)


def case_an_error_answer_carries_nobodys_words() -> None:
    site = fresh()
    c = client(site)
    raw(c, "GET", "v1/auth/user/me")
    site.answers["GET", THREAD] = (500, {"error": f"no {THIRD_FAN}", "partner": {"uid": THIRD_FAN}})
    assert raw(c, "GET", THREAD) == (500, {})
    site.answers["GET", THREAD] = (401, {"error": "invalid_token", "uid": THIRD_FAN})
    assert raw(c, "GET", THREAD) == (401, {"error": "invalid_token"})


def case_another_creators_session_gets_one_identity_call_and_nothing_else() -> None:
    site = fresh()
    c = client(site, OTHER_CREATOR)
    for call in (lambda: c.inbox(), lambda: c.thread_page(OUR_FAN), lambda: c.me(), lambda: c.unread_count(),
                 lambda: raw(c, "POST", "v1/auth/refresh-token", json={})):
        refused(call)
    assert [u.rsplit("/api/", 1)[1] for _, u, _, _ in site.seen] == ["v1/auth/user/me"], site.seen
    c = client(site)
    before = len(site.seen)
    refused(lambda: c._send({**c.session.read(), "uid": OTHER_CREATOR}, "GET", "v1/auth/user/me", "x", timeout=5))
    assert len(site.seen) == before


def case_a_session_nobody_vouches_for_gets_nothing() -> None:
    site = fresh()
    c = client(site)
    site.answers["GET", "v1/auth/user/me"] = (500, {})
    refused(lambda: c.inbox(), status=503)
    site.answers["GET", "v1/auth/user/me"] = (200, {"response": {"user": {}}})
    refused(lambda: c.inbox())
    assert not [u for _, u, _, _ in site.seen if not u.endswith("v1/auth/user/me")], site.seen


def case_the_refresher_goes_through_the_fence() -> None:
    site = fresh()
    c = client(site, hours=1)
    site.say(OUR_FAN)
    assert c.thread_page(OUR_FAN)["messages"]
    assert [u.rsplit("/api/", 1)[1] for _, u, _, _ in site.seen] == [
        "v1/auth/user/me", "v1/auth/refresh-token", "v1/auth/user/me", THREAD], site.seen
    for path, body, params in (("v1/auth/refresh-token", {"to_uid": THIRD_FAN}, None),
                               ("v1/auth/refresh-token", None, None), ("v1/auth/refresh-token", {}, {"x": "1"}),
                               ("v1/auth/refresh-token/../../v2/messages/broadcast", {}, None),
                               (f"v2/friendship/follow/{THIRD_FAN}", {}, None)):
        c = client(site)
        unseen(site, lambda: c.session.refresh(
            c.session.read(), lambda d: c._send(d, "POST", path, "refresh", params=params, json=body, timeout=5), c.now))
    unseen(site, lambda: c.http.post("https://www.loyalfans.com/api/v1/auth/refresh-token", json={}))


def _expired(site: FakeSite, answers_for: str) -> tuple[Any, Path, bytes]:
    c = client(site, answers_for, hours=-1)
    site.dead = {c.session.read()["token"]}
    return c, c.session.path, c.session.path.read_bytes()


def _asked(site: FakeSite) -> list[str]:
    return [u.rsplit("/api/", 1)[1] for _, u, _, _ in site.seen]


def case_an_expired_token_is_refreshed_and_the_answer_proved_before_it_is_saved() -> None:
    site = fresh()
    c, path, before = _expired(site, CREATOR)
    real = loyalfans_session._write

    def write(*a: Any) -> None:
        assert _asked(site) == ["v1/auth/user/me", "v1/auth/refresh-token", "v1/auth/user/me"], site.seen
        real(*a)

    with patch.object(loyalfans_session, "_write", write):
        assert c.me()["uid"] == CREATOR
    assert path.read_bytes() != before


def case_a_refresh_that_brings_another_creator_is_not_saved() -> None:
    site = fresh()
    c, path, before = _expired(site, OTHER_CREATOR)
    refused(lambda: c.inbox())
    assert _asked(site) == ["v1/auth/user/me", "v1/auth/refresh-token", "v1/auth/user/me"], site.seen
    data = c.session.read()
    unseen(site, lambda: c._ask_refresh(data))
    unseen(site, lambda: raw(c, "GET", "v1/auth/user/me"))
    assert path.read_bytes() == before


def case_a_refresh_nobody_can_vouch_for_is_not_saved_and_not_repeated() -> None:
    for status, body in ((500, {}), (401, {"error": "invalid_token"})):
        site = fresh()
        c, path, before = _expired(site, CREATOR)
        site.after_refresh = (status, body)
        refused(lambda: c.inbox(), status=503)
        assert path.read_bytes() == before
        site.answers["GET", "v1/auth/user/me"] = (500, {})
        with contextlib.suppress(FenceRefused):
            raw(c, "GET", "v1/auth/user/me")
        site.answers.clear()
        refused(lambda: c._ask_refresh(c.session.read()), status=503)
        assert _asked(site).count("v1/auth/refresh-token") == 1, site.seen


def case_a_refresh_the_site_dropped_may_be_asked_again() -> None:
    refresh = ("POST", "v1/auth/refresh-token")
    for dropped in ((503, None), (200, None), requests.ReadTimeout("synthetic")):
        site = fresh()
        c = client(site)
        data = c.session.read()
        site.dead.add(data["token"])
        if isinstance(dropped, tuple):
            site.answers[refresh] = dropped
            with contextlib.suppress(FenceRefused):
                c._ask_refresh(data)
        else:
            with patch.object(site, "send", side_effect=[site.send(None, _me(data)), dropped]):
                with contextlib.suppress(loyalfans_session.LoyalFansAPIError):
                    c._ask_refresh(data)
        site.answers.clear()
        if dropped == (200, None):
            refused(lambda: c._ask_refresh(data), status=503)
        else:
            assert c._ask_refresh(data)[0] == 200, dropped


def _me(data: dict[str, Any]) -> Any:
    return requests.Request("GET", "https://www.loyalfans.com/api/v1/auth/user/me",
                            headers={"Authorization": f"Bearer {data['token']}"}).prepare()


def case_a_refused_refresh_still_reads_as_a_dead_session() -> None:
    site = fresh()
    c, _path, _before = _expired(site, CREATOR)
    site.answers["POST", "v1/auth/refresh-token"] = (401, {"error": "invalid_token"})
    try:
        c.inbox()
    except loyalfans_session.SessionDeadError as e:
        assert e.reason == "refresh_rejected"
    else:
        raise AssertionError("alive")


def case_only_pictures_our_own_answers_showed_are_fetched() -> None:
    site = fresh()
    c = client(site)
    site.per_page = 9
    site.say(OUR_FAN), site.say(THIRD_FAN)
    unseen(site, lambda: c.http.get(avatar(OUR_FAN)))
    c.inbox()
    assert c.http.get(avatar(OUR_FAN)).status_code == 200
    ours = avatar(OUR_FAN)
    for url in (avatar(THIRD_FAN), f"{CDN}/never/seen.jpg", f"{ours}?w=1", ours.replace("medium", "large"),
                ours.replace("https", "http"), ours.replace("public-cdn2", "lcm-cdn2"),
                ours.replace("public-cdn2", "public-cdn3"), ours.replace(".com/", ".com:8443/"),
                ours.replace("https://", "https://a:b@"), ours.replace("public-cdn2.", "www."),
                ours.replace("public-cdn2", "interact")):
        unseen(site, lambda: c.http.get(url))
    unseen(site, lambda: c.http.post(ours))
    unseen(site, lambda: c.http.head(ours))
    unseen(site, lambda: c.http.get(ours, data=b"x"))
    for header in ("Authorization", "Cookie", "X-Api-Version"):
        unseen(site, lambda: c.http.get(ours, headers={header: "x"}))


def case_the_apps_own_picture_fetch_is_fenced_too() -> None:
    site = fresh()
    c = client(site)
    site.per_page = 9
    site.say(OUR_FAN), site.say(THIRD_FAN)
    unseen(site, lambda: c.picture(avatar(OUR_FAN), timeout=5))
    c.inbox()
    unseen(site, lambda: c.picture(avatar(THIRD_FAN), timeout=5))
    before = len(site.seen)
    c.picture(avatar(OUR_FAN), timeout=5)
    assert [u for _, u, _, _ in site.seen[before:]] == [avatar(OUR_FAN)]


def case_a_link_in_a_message_text_is_not_a_picture() -> None:
    site = fresh()
    c = client(site)
    link = f"{CDN}/typed/by-a-person.jpg"
    site.say(OUR_FAN, link)
    c.thread_page(OUR_FAN)
    unseen(site, lambda: c.http.get(link))


def case_a_picture_may_not_redirect_elsewhere() -> None:
    site = fresh()
    c = client(site)
    site.say(OUR_FAN)
    c.inbox()
    for where in (avatar(THIRD_FAN), "https://www.loyalfans.com/api/v2/friendship/follow/x", "https://example.com/x",
                  "/elsewhere.jpg"):
        site.redirects[avatar(OUR_FAN)] = where
        before = len(site.seen)
        refused(lambda: c.http.get(avatar(OUR_FAN)))
        assert len(site.seen) == before + 1
    unrelated = "https://example.com/start"
    site.redirects[unrelated] = "https://www.loyalfans.com/api/v1/auth/user/me"
    before = len(site.seen)
    refused(lambda: requests.get(unrelated))
    assert [u for _, u, _, _ in site.seen[before:]] == [unrelated]


class Recorder:
    def __init__(self) -> None:
        self.got = b""
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                con, _ = self._server.accept()
                threading.Thread(target=self._talk, args=(con,), daemon=True).start()

    def _talk(self, con: socket.socket) -> None:
        with con, contextlib.suppress(OSError):
            con.settimeout(3)
            while data := con.recv(65536):
                self.got += data
                if data[:1] == b"\x05":
                    con.sendall(b"\x05\x00" if len(data) < 5 else b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
                elif data.startswith(b"CONNECT"):
                    con.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                else:
                    con.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    def close(self) -> None:
        self._server.close()


@contextlib.contextmanager
def recorder() -> Iterator[Recorder]:
    r = Recorder()
    net.wire = True
    try:
        yield r
    finally:
        net.wire = False
        r.close()


def stopped(what: str, call: Callable[[], Any], r: Recorder) -> None:
    before = len(r.got)
    with heard() as log:
        try:
            call()
        except Exception:  # noqa: BLE001
            pass
        else:
            raise AssertionError(f"{what}: let through")
    time.sleep(0.02)
    assert any("loyalfans_fence_refused" in line for line in log.lines), f"{what}: the fence never spoke"
    assert b"loyalfans" not in r.got[before:].lower(), f"{what}: the proxy was told {r.got[before:]!r}"


def _has(*modules: str) -> bool:
    missing = {m for m in modules if find_spec(m) is None}
    for module in missing - _told:
        _told.add(module)
        print(f"[skip] {module} is not installed here")
    return not missing


def _libraries(url: str, proxy: str | None, socks: str | None) -> Iterator[tuple[str, Callable[[], Any]]]:
    import http.client

    import httpx
    import httpx2
    import urllib3
    from curl_cffi import requests as curl
    from websockets.asyncio.client import connect as aconnect
    from websockets.sync.client import connect

    host = url.split("/")[2]
    both = {"http": proxy, "https": proxy} if proxy else None
    port = int(proxy.rsplit(":", 1)[1]) if proxy else 0

    async def ahttpx() -> Any:
        async with httpx.AsyncClient(proxy=proxy, trust_env=False) as c:
            return await c.get(url, timeout=3)

    async def acurl() -> Any:
        async with curl.AsyncSession() as c:
            return await c.get(url, proxies=both, timeout=3)

    async def aws() -> Any:
        async with aconnect(f"wss://{host}/socket.io/", proxy=proxy, open_timeout=3):
            pass

    async def streams() -> Any:
        return await asyncio.open_connection(host, 443, ssl=True)

    def ws() -> Any:
        with connect(f"wss://{host}/socket.io/", proxy=proxy, open_timeout=3):
            pass

    def plain() -> Any:
        c = http.client.HTTPSConnection("127.0.0.1", port, timeout=3) if proxy else \
            http.client.HTTPSConnection(host, timeout=3)
        if proxy:
            c.set_tunnel(host, 443)
        c.request("GET", "/")

    def tunnel_in_pieces() -> Any:
        with socket.create_connection(("127.0.0.1", port)) as s:
            s.sendmsg([f"CONNECT {host}".encode(), b":443 HTTP/1.1\r\n\r\n"])

    yield "requests", lambda: requests.get(url, proxies=both, timeout=3)
    yield "urllib3", lambda: (urllib3.ProxyManager(proxy) if proxy else urllib3.PoolManager()).request(
        "GET", url, retries=False, timeout=3)
    yield "http.client", plain
    yield "urllib.request", lambda: urllib.request.build_opener(
        urllib.request.ProxyHandler(both or {})).open(url, timeout=3)
    yield "httpx", lambda: httpx.Client(proxy=proxy, trust_env=False).get(url, timeout=3)
    yield "httpx async", lambda: asyncio.run(ahttpx())
    yield "httpx2", lambda: httpx2.Client(proxy=proxy, trust_env=False).get(url, timeout=3)
    if _has("httplib2", "socks"):
        import httplib2
        import socks as pysocks
        yield "httplib2", lambda: httplib2.Http(timeout=3, proxy_info=httplib2.ProxyInfo(
            pysocks.HTTP, "127.0.0.1", port) if proxy else None).request(url)
    yield "curl_cffi", lambda: curl.get(url, proxies=both, timeout=3)
    yield "curl_cffi async", lambda: asyncio.run(acurl())
    yield "websockets", ws
    yield "websockets async", lambda: asyncio.run(aws())
    if proxy:
        yield "a tunnel head in pieces", tunnel_in_pieces
        if _has("socks"):
            yield "requests over socks", lambda: requests.get(url, proxies={"https": socks, "http": socks}, timeout=3)
        yield "curl over socks", lambda: curl.get(url, proxies={"https": socks}, timeout=3)
        if _has("socksio"):
            yield "httpx over socks", lambda: httpx.Client(proxy=socks, trust_env=False).get(url, timeout=3)
        if _has("python_socks"):
            yield "websockets over socks", lambda: connect(f"wss://{host}/", proxy=socks, open_timeout=3).__enter__()
        yield "a plain http request line", lambda: urllib.request.build_opener(
            urllib.request.ProxyHandler(both)).open(url.replace("https", "http"), timeout=3)
        yield "curl plain http", lambda: curl.get(url.replace("https", "http"), proxies=both, timeout=3)
        yield "a Host header", lambda: urllib.request.urlopen(
            urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Host": host}), timeout=3)
        yield "curl with a Host header", lambda: curl.get(f"http://127.0.0.1:{port}/", headers={"Host": host}, timeout=3)
        yield "requests with a Host header", lambda: requests.get(
            f"http://127.0.0.1:{port}/", headers={"Host": host}, timeout=3)
    else:
        yield "streams", lambda: asyncio.run(streams())
        yield "a raw lookup", lambda: socket.getaddrinfo(host, 443)
        yield "a raw lookup in bytes", lambda: socket.gethostbyname(host.encode())
        yield "a raw connect", lambda: socket.socket().connect((host, 443))
        yield "a TLS name", lambda: ssl.create_default_context().wrap_socket(socket.socket(), server_hostname=host)


def case_every_library_is_stopped_with_and_without_a_proxy() -> None:
    fresh()
    with recorder() as r:
        proxy, socks = f"http://127.0.0.1:{r.port}", f"socks5h://127.0.0.1:{r.port}"
        for host in ("www.loyalfans.com", "interact.loyalfans.com", "public-cdn2.loyalfans.com"):
            for p in (None, proxy):
                for name, call in _libraries(f"https://{host}/socket.io/", p, socks):
                    stopped(f"{name} to {host}, proxy {bool(p)}", call, r)


def case_every_spelling_of_the_site_is_stopped() -> None:
    fresh()
    with recorder() as r:
        for host in BLOCKED_HOSTS:
            stopped(host, lambda: socket.getaddrinfo(host, 443), r)
            if host.isascii():
                stopped(host, lambda: requests.get(f"https://{host}/", timeout=3), r)
    for text in ("www.loyal\u00adfans.com", "www.loyalfans%2ecom", "www.%6coyalfans.com", b"WWW.LoyalFans.com"):
        assert fencing.names_site(text), text
    assert not fencing.names_site("example.com")


def case_another_address_with_the_sites_host_header_is_stopped() -> None:
    site = fresh()
    unseen(site, lambda: requests.get("https://example.com/x", headers={"Host": "www.loyalfans.com"}))


def case_a_pass_fits_one_call_and_only_that_call() -> None:
    site = fresh()
    c = client(site)
    c.http.auth = lambda r: (setattr(r, "url", r.url.replace("user/me", "user/other")), r)[1]
    unseen(site, lambda: raw(c, "GET", "v1/auth/user/me"))

    c = client(site)
    again: list[BaseException | None] = []

    def twice(answer: Any, **_kw: Any) -> None:
        try:
            requests.Session.send(requests.Session(), answer.request)
        except FenceRefused as e:
            again.append(e)

    c.http.hooks["response"] = [twice]
    before = len(site.seen)
    assert raw(c, "GET", "v1/auth/user/me")[0] == 200
    assert len(again) == 1 and len(site.seen) == before + 1, site.seen[before:]


def case_a_proxy_head_written_by_hand_is_stopped() -> None:
    fresh()
    name = b"www.loyalfans.com"
    with recorder() as r:
        for head in (b"\x05\x01\x00\x03" + bytes([len(name)]) + name + b"\x01\xbb",
                     b"\x04\x01\x01\xbb\x00\x00\x00\x01x\x00" + name + b"\x00",
                     b"CONNECT www.LoyalFans.com:443 HTTP/1.0\r\n\r\n", b"GET http://www.loyalfans.com/ HTTP/1.1\r\n\r\n",
                     b"GET / HTTP/1.1\r\nAccept: */*\r\nhost:  www.loyalfans.com\r\n\r\n"):
            for how in ("send", "sendall", "sendmsg"):
                with socket.create_connection(("127.0.0.1", r.port)) as s:
                    stopped(f"{how} {head!r}", lambda: getattr(s, how)([head] if how == "sendmsg" else head), r)


def case_other_sites_are_not_touched() -> None:
    fresh()
    with recorder() as r:
        url = f"http://127.0.0.1:{r.port}/x"
        assert requests.get(url, timeout=3).status_code == 200
        assert urllib.request.urlopen(url, timeout=3).status == 200
        with socket.create_connection(("127.0.0.1", r.port)) as s:
            s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
            assert s.recv(99).startswith(b"HTTP/1.1 200")


def case_an_allowed_call_still_gets_through_the_wire_layers() -> None:
    site = fresh()
    with recorder() as r:
        c = client(site, proxy=f"http://127.0.0.1:{r.port}")
        with heard() as log:
            try:
                c.me()
            except loyalfans_session.LoyalFansAPIError as e:
                assert not isinstance(e, FenceRefused), e
        assert not [x for x in log.lines if "refused" in x], log.lines
        assert r.got.startswith(b"CONNECT www.loyalfans.com:443 HTTP/1.1\r\n"), r.got[:80]
        assert b"\x16\x03\x01" in r.got and b"www.loyalfans.com" in r.got[60:]
        stopped("the pass is spent", lambda: requests.get("https://www.loyalfans.com/", timeout=3), r)
        with fence._open("www.loyalfans.com"):
            stopped("an open pass is for one host", lambda: socket.getaddrinfo("interact.loyalfans.com", 443), r)


def _socket(c: Any, proxy: str | None = None) -> Any:
    return LoyalFansSocket(c.session, lambda: proxy)


def case_the_one_socket_gets_through_the_wire_layers_and_its_pass_ends_with_the_dial() -> None:
    site = fresh()
    c = client(site)
    c.me()
    with recorder() as r:
        with heard() as log:
            try:
                asyncio.run(_socket(c, f"http://127.0.0.1:{r.port}")._hear(lambda: None))
            except Exception as e:  # noqa: BLE001
                assert not isinstance(e, FenceRefused), e
            else:
                raise AssertionError("the recorder is no socket server")
        assert not [x for x in log.lines if "refused" in x], log.lines
        assert r.got.startswith(b"CONNECT interact.loyalfans.com:443 HTTP/1.1\r\n"), r.got[:80]
        assert b"\x16\x03\x01" in r.got
        assert fence._dials == 0 and fencing._dialing.get() is None
        stopped("the pass is spent", lambda: socket.getaddrinfo("interact.loyalfans.com", 443), r)


def case_a_dial_opens_the_lookup_of_the_socket_host_only() -> None:
    site = fresh()
    c = client(site)
    c.me()

    async def real(*_a: Any, **_kw: Any) -> Any:
        fence.audit("socket.getaddrinfo", ("interact.loyalfans.com",))
        fence.audit("socket.getaddrinfo", (b"interact.loyalfans.com",))
        for host in ("www.loyalfans.com", "public-cdn2.loyalfans.com"):
            refused(lambda: fence.audit("socket.getaddrinfo", (host,)))
        refused(lambda: requests.get("https://interact.loyalfans.com/socket.io/", timeout=3))
        return types.SimpleNamespace(recv=None, close=None)

    url = f"{loyalfans_socket.URL}?token={quote(c.session.read()['token'], safe='')}&EIO=4&transport=websocket"
    asyncio.run(fence.dial(real, None, url))
    refused(lambda: fence.audit("socket.getaddrinfo", ("interact.loyalfans.com",)))


def case_any_other_socket_is_refused() -> None:
    site = fresh()
    c, stranger, unproved = client(site), client(site, OTHER_CREATOR), client(site)
    c.me()
    good, dialled = c.session.read()["token"], []

    async def real(*a: Any, **_kw: Any) -> Any:
        dialled.append(a)

    end = "&EIO=4&transport=websocket"
    for url in (f"wss://www.loyalfans.com/socket.io/?token={good}{end}", f"ws://interact.loyalfans.com/socket.io/?token={good}{end}",
                f"wss://interact.loyalfans.com:444/socket.io/?token={good}{end}",
                f"wss://x{'@'}interact.loyalfans.com/socket.io/?token={good}{end}",
                f"wss://interact.loyalfans.com/socket.io/x?token={good}{end}",
                f"wss://interact.loyalfans.com/socket.io/?token={good}{end}#x",
                f"wss://interact.loyalfans.com/socket.io/?token={good}{end}&uid=x",
                f"wss://interact.loyalfans.com/socket.io/?token={good}&token={good}{end}",
                f"wss://interact.loyalfans.com/socket.io/?token={good}&EIO=4&transport=polling",
                f"wss://interact.loyalfans.com/socket.io/?token={stranger.session.read()['token']}{end}",
                f"wss://interact.loyalfans.com/socket.io/?token={unproved.session.read()['token']}{end}",
                f"wss://interact.loyalfans.com/socket.io/?EIO=4&transport=websocket", ""):
        refused(lambda: asyncio.run(fence.dial(real, None, url)))
    assert dialled == [] and fence._dials == 0


def case_the_socket_may_say_hello_and_pong_and_nothing_else() -> None:
    sent: list[Any] = []

    async def send(frame: Any) -> None:
        sent.append(frame)

    line = fencing._Listener(types.SimpleNamespace(recv=None, close=None, send=send))
    good = ["3", '40{"clientId": "00000000-0000-4000-8000-000000000000"}']
    for frame in good:
        asyncio.run(line.send(frame))
    for bad in ('42["private-message-seen",{}]', '42["private-live-typing",{}]', "2", "41", "3 ", "3\n", "", b"3", None,
                '40{"clientId": "00000000-0000-4000-8000-000000000000"}42["x"]', '40{"token": "x"}'):
        refused(lambda: asyncio.run(line.send(bad)))
    assert sent == good


def case_a_stopped_ear_ends_behind_the_fence_too() -> None:
    site = fresh()
    c = client(site)
    c.me()
    cut: list[str] = []

    async def never(*_a: Any) -> Any:
        await asyncio.Event().wait()

    ws = types.SimpleNamespace(recv=never, close=never, send=never, transport=types.SimpleNamespace(
        abort=lambda: cut.append("cut"), write=None))

    async def real(*_a: Any, **_kw: Any) -> Any:
        return ws

    async def run() -> None:
        ear = _socket(c)
        ear._dial = lambda url, *_a: fence.dial(real, None, url)
        task = asyncio.create_task(ear.listen(lambda: None))
        for _ in range(2):
            await asyncio.sleep(0.2)
            task.cancel()
        await asyncio.wait([task], timeout=2)
        assert task.cancelled() and cut == ["cut"], (task, cut)

    asyncio.run(run())
    assert not hasattr(fencing._Listener(ws).transport, "write")


def case_a_program_for_the_site_is_not_started() -> None:
    fresh()
    refused(lambda: subprocess.run(["curl", "https://www.loyalfans.com/"], check=False))
    refused(lambda: subprocess.run("true https://interact.loyalfans.com", shell=True, check=False))
    refused(lambda: __import__("os").system("true www.loyalfans.com"))
    assert subprocess.run(["true", "loyalfans_session.json"], check=False).returncode == 0


def case_the_linking_window_opens_the_login_page_only() -> None:
    fresh()
    for method, params in (("goto", {"url": "https://www.loyalfans.com/login"}), ("goto", {"url": "https://example.com/"}),
                           ("evaluateExpression", {"expression": "() => localStorage.getItem('x')"}),
                           ("fill", {"selector": "#email", "value": "a@example.com"}), ("click", {"selector": "#go"})):
        fence.browser(method, params)
    for method, params in (("goto", {"url": f"https://www.loyalfans.com/messages/{THIRD_FAN}"}),
                           ("goto", {"url": "https://www.loyalfans.com/api/v1/messages/unread"}),
                           ("goto", {"url": "https://interact.loyalfans.com/"}),
                           ("goto", {"url": "http://www.loyalfans.com/login"}),
                           ("fetch", {"url": "https://www.loyalfans.com/api/v1/auth/user/me"}),
                           ("evaluateExpression", {"expression": "() => fetch('/api/v1/messages/unread')"}),
                           ("evaluateExpression", {"expression": "() => { location.href = '/inbox' }"}),
                           ("evaluateExpression", {"expression": "() => new WebSocket(u)"})):
        refused(lambda: fence.browser(method, params))


def case_no_page_of_the_linking_window_can_open_a_socket() -> None:
    fresh()
    login = "https://www.loyalfans.com/login"
    for first in (lambda c: BrowserType.connect_over_cdp([PwContext(), c]), Browser.new_context):
        pw_seen.clear()
        context = PwContext()
        asyncio.run(first(context))
        context.goto(login)
        assert [x for x in pw_seen if x[1] is context] == [("no sockets", context), ("goto", context)], pw_seen
    pw_seen.clear()
    for url in (login, "https://example.com/"):
        refused(lambda: PwContext().goto(url))
    deaf = PwContext(deaf=True)
    try:
        asyncio.run(BrowserType.connect_over_cdp([deaf]))
    except RuntimeError:
        pass
    else:
        raise AssertionError("connected without the block")
    refused(lambda: deaf.goto(login))
    assert pw_seen == []


def case_playwright_commands_go_through_the_fence() -> None:
    fresh()
    pw_seen.clear()
    refused(lambda: Connection._send_message_to_server(None, None, "fetch", {"url": "https://www.loyalfans.com/api/"}, 1))
    assert pw_seen == []
    Connection._send_message_to_server(None, None, "click", {"selector": "#go"}, 1)
    assert pw_seen == [("click", None)]


def case_the_login_drivers_own_blocks_pass_and_no_other_command_that_names_the_site() -> None:
    fresh()
    pw_seen.clear()
    blocked = [types.SimpleNamespace(url=remote_login_loyalfans.BLOCKED_URLS)]
    blocks = [("setNetworkInterceptionPatterns", {"patterns": RouteHandler.prepare_interception_patterns(blocked)}),
              ("setWebSocketInterceptionPatterns",
               {"patterns": WebSocketRouteHandler.prepare_interception_patterns(blocked)})]
    for method, params in blocks:
        assert fencing.names_site(params["patterns"][0]["regexSource"])
        Connection._send_message_to_server(None, None, method, params, 1)
    assert pw_seen == [(method, None) for method, _ in blocks]
    for method in ("setExtraHTTPHeaders", "route", "continue", "newPage"):
        refused(lambda: Connection._send_message_to_server(None, None, method, blocks[0][1], 1))
    assert len(pw_seen) == 2


def case_the_message_id_and_the_chat_in_the_path_are_exact() -> None:
    site = fresh()
    c = client(site)
    for mid in ("0" * 23, "0" * 25, "A" * 24, "g" * 24, f"{MID}\n", f" {MID}", "", None, 5):
        unseen(site, lambda: raw(c, "GET", THREAD, params={"mid": mid}))
        unseen(site, lambda: raw(c, "GET", f"v2/messages/get-message/{OUR_FAN}/{mid}"))
    for who in (CREATOR, f"{CREATOR}/{OUR_FAN}", ""):
        unseen(site, lambda: raw(c, "GET", f"v2/messages/get-message/{who}/{MID}"))
    unseen(site, lambda: raw(c, "GET", f"v1/messages/with/{CREATOR}"))


def case_curl_follows_no_redirect_and_takes_no_opaque_address() -> None:
    from curl_cffi import CurlOpt
    from curl_cffi import requests as curl
    from curl_cffi.curl import Curl

    asked: list[str] = []

    class Moved(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/next")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_a: Any) -> None:
            pass

    fresh()
    with http.server.HTTPServer(("127.0.0.1", 0), Moved) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        got = curl.get(f"http://127.0.0.1:{server.server_port}/first", allow_redirects=True, timeout=5)
        server.shutdown()
    assert (got.status_code, asked) == (302, ["/first"]), asked
    refused(lambda: Curl().setopt(CurlOpt.CURLU, 1))


def case_lookups_and_tls_greetings_written_by_hand_are_stopped() -> None:
    fresh()

    def query(name: bytes) -> bytes:
        labels = b"".join(bytes([len(x)]) + x for x in name.split(b"."))
        return b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + labels + b"\x00\x00\x01\x00\x01"

    def hello(name: bytes) -> bytes:
        return b"\x16\x03\x01\x00\xc8\x01\x00\x00\xc4\x03\x03" + bytes(32) + b"\x00\x00" + name + b"\x00\x17"

    with recorder() as r, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        for head in (query(b"www.loyalfans.com"), query(b"INTERACT.LoyalFans.com")):
            stopped("a lookup over UDP", lambda: udp.sendto(head, ("127.0.0.1", r.port)), r)
        for head in (query(b"www.loyalfans.com"), hello(b"www.loyalfans.com"), hello(b"Interact.LoyalFans.com")):
            with socket.create_connection(("127.0.0.1", r.port)) as s:
                stopped("by hand over TCP", lambda: s.sendall(head), r)
        udp.sendto(query(b"www.example.com"), ("127.0.0.1", r.port))
        with socket.create_connection(("127.0.0.1", r.port)) as s:
            s.sendall(hello(b"www.example.com"))


def case_uvloop_cannot_be_loaded() -> None:
    try:
        __import__("uvloop")
    except ImportError:
        return
    raise AssertionError("uvloop has its own sockets, past the fence")


def case_the_private_file_must_be_right() -> None:
    folder = HOME / "people"
    folder.mkdir()
    good = write_people(folder / "good.json")
    assert fencing.read_people(good) == People(OUR_FAN, CREATOR)

    def no(path: Any) -> str:
        try:
            fencing.read_people(path)
        except NoStart as e:
            assert not any(w in str(e) for w in (OUR_FAN, CREATOR, str(folder))), e
            return str(e)
        raise AssertionError(f"{path} was taken")

    no(None), no(""), no(folder), no(folder / "missing.json")
    link = folder / "link.json"
    link.symlink_to(good)
    no(link)
    for mode in (0o644, 0o640, 0o400, 0o700, 0o666):
        good.chmod(mode)
        assert "0600" in no(good)
    good.chmod(0o600)
    with patch.object(fencing.os, "getuid", lambda: -1):
        no(good)
    assert "twice" in no(write_people(folder / "same.json", creator_uid=OUR_FAN))
    for over in ({"fan_uid": ""}, {"fan_uid": "a/b"}, {"creator_uid": 5}, {"extra": "x"}, {"fan_uid": None}):
        no(write_people(folder / "bad.json", **over))
    for text in ("", "{}", "[]", "nope", json.dumps({"fan_uid": OUR_FAN})):
        bad = write_people(folder / "bad.json")
        bad.write_text(text)
        no(bad)
    exact = json.dumps({"fan_uid": OUR_FAN, "creator_uid": CREATOR})
    bad.write_text(exact.ljust(4096))
    assert fencing.read_people(bad) == People(OUR_FAN, CREATOR)
    bad.write_text(exact.ljust(4097))
    assert "too long" in no(bad)
    bad.write_text(f'{{"fan_uid": "{THIRD_FAN}", {exact[1:]}')
    assert "twice" in no(bad)


def _no_start(check: Callable[[], Any], why: str = "") -> None:
    try:
        check()
    except NoStart as e:
        assert why in str(e) and not any(w in str(e) for w in (*FANS, CREATOR, OTHER_CREATOR, str(HOME))), e
        return
    raise AssertionError("it would have started")


def case_the_clients_http_is_touched_in_one_place() -> None:
    source = (ROOT / "loyalfans" / "loyalfans_client.py").read_text()
    fencing.check_client(source)
    for extra in ("        return self.http.get(url)\n", "        return getattr(self, 'http').get(url)\n",
                  "        h = self.http\n        return h.post(url)\n"):
        _no_start(lambda: fencing.check_client(
            source.replace("    def identity(self)", f"    def sneak(self, url):\n{extra}\n    def identity(self)", 1)), "sneak")
    _no_start(lambda: fencing.check_client("class Other: pass"))


def case_a_client_or_session_of_its_own_gets_nowhere() -> None:
    site = fresh()
    c = client(site)
    url = "https://www.loyalfans.com/api/v1/auth/user/me"
    own = type("Own", (loyalfans_client.LoyalFansClient,), {"_send": lambda self, *_a, **_k: self.http.get(url)})
    for call in (lambda: requests.Session().get(url), lambda: requests.sessions.Session().request("GET", url),
                 lambda: own(c.session).me(), lambda: fence._real_send(c, c.session.read(), "GET", "v1/auth/user/me", "x",
                                                                       timeout=5)):
        unseen(site, call)


def _tree(*accounts: str, platform: str = "loyalfans") -> Path:
    folder = HOME / f"tree{next(_n)}" / "accounts"
    folder.mkdir(parents=True)
    for account in accounts:
        (folder / account).mkdir()
        (folder / account / "meta.json").write_text(json.dumps({"id": account, "platform": platform}))
        (folder / account / "loyalfans_session.json").write_text("{}")
    return folder


def case_another_stored_account_means_no_start() -> None:
    def check(folder: Path) -> None:
        fencing.check_stored(People(OUR_FAN, CREATOR), folder, HOME / "never.db")

    check(HOME / "no" / "accounts"), check(_tree()), check(_tree(CREATOR))
    assert not (HOME / "never.db").exists()
    _no_start(lambda: check(_tree(OTHER_CREATOR)), "another account")
    _no_start(lambda: check(_tree(CREATOR, OTHER_CREATOR)), "another account")
    loose = _tree(CREATOR)
    (loose / "notes.txt").write_text("x")
    _no_start(lambda: check(loose), "another account")
    linked = _tree()
    (linked / CREATOR).symlink_to(_tree(CREATOR) / CREATOR)
    _no_start(lambda: check(linked), "another account")


def case_a_loose_session_file_means_no_start() -> None:
    folder = _tree(CREATOR)
    (folder.parent / "session_1.json").write_text("{}")
    _no_start(lambda: fencing.check_stored(People(OUR_FAN, CREATOR), folder, HOME / "never.db"), "loose session")


def case_the_stored_account_must_be_a_loyalfans_one() -> None:
    def check(folder: Path) -> None:
        fencing.check_stored(People(OUR_FAN, CREATOR), folder, HOME / "never.db")

    _no_start(lambda: check(_tree(CREATOR, platform="onlyfans")), "not a LoyalFans account")
    for text in ("{}", "[]", "nope", "", json.dumps({"platform": "loyalfans"}),
                 json.dumps({"id": OTHER_CREATOR, "platform": "loyalfans"})):
        folder = _tree(CREATOR)
        (folder / CREATOR / "meta.json").write_text(text)
        _no_start(lambda: check(folder), "not a LoyalFans account")
    (folder / CREATOR / "meta.json").unlink()
    _no_start(lambda: check(folder), "not a LoyalFans account")
    decoy = _tree(CREATOR, platform="onlyfans")
    (decoy / CREATOR / "account.json").write_text(json.dumps({"id": CREATOR, "platform": "loyalfans"}))
    _no_start(lambda: check(decoy), "not a LoyalFans account")
    for name in ("latest.json", "session_1.json", "fansly_session.json", "fanvue_session.json", "privacy_session.json"):
        mixed = _tree(CREATOR)
        (mixed / CREATOR / name).write_text("{}")
        _no_start(lambda: check(mixed), "another site")


def case_an_account_the_link_window_saved_may_start_again() -> None:
    import accounts
    import loyalfans_backend

    folder = _tree()
    with patch.object(accounts, "ACCOUNTS_DIR", folder), patch.object(loyalfans_backend, "drop"):
        loyalfans_backend.save({"token": token(), "user_agent": UA, "uid": CREATOR, "slug": "madeupcreator"},
                               {"id": CREATOR, "name": "Madeup"}, nickname=None, make_active=False)
    assert (folder / CREATOR / "loyalfans_session.json").exists()
    fencing.check_stored(People(OUR_FAN, CREATOR), folder, HOME / "never.db")


def _stored(*rows: str) -> Path:
    path = HOME / f"stored{next(_n)}.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.executescript("""CREATE TABLE accounts (id TEXT); CREATE TABLE fans (account_id TEXT, fan_id INTEGER);
                            CREATE TABLE chats (account_id TEXT, fan_id INTEGER);
                            CREATE TABLE messages (account_id TEXT, fan_id INTEGER);
                            CREATE TABLE fanvue_ids (account_id TEXT, kind TEXT, uuid TEXT, alias INTEGER);""")
        db.executemany("INSERT INTO fanvue_ids VALUES (?, ?, ?, ?)", [
            (CREATOR, "fan", OUR_FAN, 11), (CREATOR, "fan", THIRD_FAN, 12), (CREATOR, "message", OUR_FAN, 13),
            (OTHER_CREATOR, "fan", OUR_FAN, 14)])
        for row in rows:
            db.execute(f"INSERT INTO {row}")
    return path


def case_a_database_with_other_people_means_no_start() -> None:
    def check(path: Path) -> None:
        fencing.check_stored(People(OUR_FAN, CREATOR), HOME / "no" / "accounts", path)

    ours = [f"accounts VALUES ('{CREATOR}')", f"fans VALUES ('{CREATOR}', 11)", f"chats VALUES ('{CREATOR}', 11)",
            f"messages VALUES ('{CREATOR}', 11)"]
    empty = HOME / "empty.db"
    empty.touch()
    check(empty), check(_stored()), check(_stored(*ours))
    _no_start(lambda: check(_stored(*ours, f"accounts VALUES ('{OTHER_CREATOR}')")), "another account")
    for table in ("fans", "chats", "messages"):
        for account, alias in ((CREATOR, 12), (CREATOR, 13), (CREATOR, 14), (CREATOR, 99), (OTHER_CREATOR, 11),
                               (OTHER_CREATOR, 14)):
            _no_start(lambda: check(_stored(*ours, f"{table} VALUES ('{account}', {alias})")), "another fan")
    unmapped = _stored(*ours)
    with contextlib.closing(sqlite3.connect(unmapped)) as db, db:
        db.execute("DROP TABLE fanvue_ids")
    _no_start(lambda: check(unmapped), "another fan")
    nonsense = HOME / "nonsense.db"
    nonsense.write_text("not a database" * 100)
    _no_start(lambda: check(nonsense), "cannot be read")


def case_a_lost_wrap_means_no_start() -> None:
    no = _no_start
    for owner, name in ((loyalfans_client.LoyalFansClient, "_send"), (requests.adapters.HTTPAdapter, "send"),
                        (socket.socket, "sendall"), (ssl.SSLContext, "wrap_bio")):
        with patch.object(owner, name, lambda *_a, **_k: None):
            no(fence.check)
    for owner, name, put_in in fence._put_in:
        with patch.object(owner, name, lambda *a, _in=put_in, **k: _in(*a, **k)):
            no(fence.check)
    with patch.object(Fence, "route", lambda *_a, **_k: ("GET", "v1/auth/user/me")):
        no(fence.check)
    with patch.object(Fence, "host", lambda *_a, **_k: None):
        no(fence.check)
    no(lambda: Fence(People(OUR_FAN, CREATOR)).install())
    no(lambda: Fence(People(OUR_FAN, CREATOR)).check())
    fence.check()


def _refuses_quietly(site: FakeSite, seconds: float) -> tuple[int, list[str]]:
    async def play() -> list[str]:
        with heard() as log:
            async with running(site, HOME / "quiet") as (server, _app, _client):
                site.say(OUR_FAN, ms=int(time.time() * 1000) - 3_600_000)
                server._start_account_pump(CREATOR)
                await until(lambda: any("counter" in u for _, u, _, _ in site.seen), "the first tick")
                site.say(OUR_FAN)
                thread = site._answer("GET", THREAD, {}, None, "")[1]
                site.answers["GET", THREAD] = (200, {**thread, "partner": {"uid": THIRD_FAN}})
                await until(lambda: any(THREAD in u for _, u, _, _ in site.seen), "a thread read")
                await asyncio.sleep(seconds)
                assert not server._account_pumps[CREATOR].done()
        return log.lines
    lines = asyncio.run(play())
    return sum(THREAD in u for _, u, _, _ in site.seen), lines


def case_a_refusal_is_no_dead_session_and_is_not_hammered() -> None:
    reads, lines = _refuses_quietly(fresh(), 4)
    assert reads <= 2, reads
    assert any("loyalfans_poll_chat_put_off" in x for x in lines), lines
    assert not any("poll_chat_gone" in x or "session_dead" in x.lower() or "sessiondead" in x.lower() for x in lines)


def case_the_whole_server_never_asks_for_or_stores_another_fan() -> None:
    from automations import scrape_chats

    site, db = fresh(), Path(_harness.DB_PATH)

    async def play() -> list[str]:
        with heard() as log, sends_open():
            async with running(site, HOME / "server") as (server, app, shim):
                for fan in FANS:
                    site.say(fan, ms=int(time.time() * 1000) - 3_600_000)
                server._start_account_pump(CREATOR)
                await until(lambda: any("counter" in u for _, u, _, _ in site.seen), "the first tick")
                for fan in (THIRD_FAN, OUR_FAN, FOURTH_FAN):
                    site.say(fan)
                await until(lambda: rows_naming(db, (f"words by {FANS[OUR_FAN]}",)), "our fan's row")
                for fan in FANS:
                    site.say(fan)
                swept = await scrape_chats._automation_scrape_chats(CREATOR, {}, run_id=1)
                assert (swept["chats_scanned"], swept["chats_failed"]) == (1, 0), swept
                opened = await app.get(f"/api/of/v2/chats/{shim.fan_alias(OUR_FAN)}/messages")
                assert opened.status_code == 200 and len(opened.json()["list"]) == 3, opened.text
                for body in (opened.text, (await app.get("/api/of/v2/chats")).text):
                    assert FANS[OUR_FAN] in body and not any(w in body for w in OTHERS), body
                strange = int(shim.fan_alias(OUR_FAN)) + 1
                assert (await app.get(f"/api/of/v2/chats/{strange}/messages")).status_code >= 400
                assert (await app.post(f"/api/of/v2/chats/{strange}/messages", json={"text": "hi"})).status_code >= 400
                unseen(site, lambda: send_text(shim._client, THIRD_FAN))
                send_text(shim._client, OUR_FAN)
        return log.lines

    lines = asyncio.run(play())
    assert site.about(OUR_FAN) and rows_naming(db, (OUR_FAN,))
    assert site.about(*OTHERS) == []
    assert rows_naming(db, OTHERS) == 0
    fencing.check_stored(People(OUR_FAN, CREATOR), HOME / "no" / "accounts", db)
    assert not [x for x in lines if any(w in x for w in OTHERS)]


def case_an_opened_chat_of_another_fan_goes_nowhere() -> None:
    site = fresh()
    site.say(THIRD_FAN)
    shim = LoyalFansShimClient(client(site).session)
    for call in (lambda: shim._client.thread_page(THIRD_FAN), lambda: shim._client.chat_row(THIRD_FAN),
                 lambda: shim._client.message(THIRD_FAN, MID), lambda: shim.thread_since(THIRD_FAN, None)):
        unseen(site, call)
    assert site.about(*OTHERS) == []


if __name__ == "__main__":
    try:
        _harness.run()
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
