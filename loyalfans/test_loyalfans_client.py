from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import sys
import tempfile
import threading
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service"))
sys.path.insert(0, str(HERE))

import requests
from requests.adapters import BaseAdapter

import loyalfans_session
import send_tripwire
from loyalfans_client import LoyalFansClient, LoyalFansNotSent
from loyalfans_session import LoyalFansAPIError, LoyalFansSession, SessionDeadError, SessionFileError
from test_loyalfans_session import HOUR, NOW, SLUG, UA, UID, jwt, refusal, saved, spill, token

ME = "GET /api/v1/auth/user/me"
REFRESH = "POST /api/v1/auth/refresh-token"
FAN = "SYNTHETIC-fan-uid-0000000000000000000000000a1"
MESSAGE_UID = "695735a50000000000000f00"
INBOX = "POST /api/v2/messages"
WAIT_S = 10
IDENTITY = {"success": True, "response": {
    "user": {"uid": UID, "slug": SLUG, "user_type": "model", "adt": {"pk": "planted-upload-key"}},
    "adt": {"pk": "planted-upload-key", "sk": "planted-upload-secret"}}}
OLD = token(24, jti="old")
LOW = token(11, jti="low")
OUT = token(-1, jti="out")
NEW = token(24, jti="new")
RELINKED = token(24, jti="relinked")
EXPIRED = (401, {"success": False, "error": "token_expired"})
INVALID = (401, {"success": False, "error": "invalid_token"})
GRANT = (200, {"success": True, "httpCode": 200, "token": NEW})
PASSING: list[tuple[str, Any]] = [
    ("403", (403, {"error": "invalid_token"})),
    ("404", (404, {"message": "Requested URL not found!"})),
    ("429", (429, {"error": "token_expired"})),
    ("500", (500, {"error": "invalid_token"})),
    ("503", (503, "<html>")),
    ("401 without JSON", (401, "<html>invalid_token</html>")),
    ("401 with another error", (401, {"error": "captcha_required"})),
    ("401 with an odd error", (401, {"error": {"code": "invalid_token"}})),
    ("401 list", (401, ["invalid_token"])),
    ("redirect", (302, "")),
    ("timeout", requests.ReadTimeout("planted-secret")),
    ("connection", requests.ConnectionError("planted-secret")),
    ("proxy", requests.exceptions.ProxyError("planted-secret")),
    ("200 without a token", (200, {"success": True})),
    ("200 without JSON", (200, "<html>planted-secret")),
    ("200 with an opaque token", (200, {"success": True, "token": "planted-secret"})),
    ("200 with an expired token", (200, {"success": True, "token": token(-1, jti="planted-secret")})),
    ("200 with a token that breaks a header", (200, {"success": True, "token": NEW + "\nx"})),
    ("200 for someone else", (200, {"success": True, "token": token(24, sub="someone-else")})),
    ("200 for nobody", (200, {"success": True, "token": jwt({"exp": NOW + 24 * HOUR})})),
    ("200 saying it failed", (200, {"success": False, "token": NEW})),
    ("200 not saying it worked", (200, {"token": NEW})),
    ("200 almost saying it worked", (200, {"success": 1, "token": NEW})),
]


class Raw(io.BytesIO):
    _original_response: Any = None


class Site(BaseAdapter):
    def __init__(self, routes: dict[str, Any]) -> None:
        super().__init__()
        self.routes = routes
        self.set_cookie: str | None = None
        self.seen: list[tuple[str, requests.PreparedRequest, dict]] = []

    def send(self, request: requests.PreparedRequest, **kw: Any) -> requests.Response:  # type: ignore[override]
        key = f"{request.method} {request.path_url}"
        self.seen.append((key, request, kw))
        answer = self.routes[key]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        response = requests.Response()
        response.status_code = status
        response.raw = Raw((body if isinstance(body, str) else json.dumps(body)).encode())
        if self.set_cookie:
            headers = Message()
            headers["Set-Cookie"] = self.set_cookie
            response.raw._original_response = SimpleNamespace(msg=headers)
        response.request, response.url = request, request.url
        if 300 <= status < 400:
            response.headers["Location"] = "https://elsewhere.example/"
        return response

    def close(self) -> None:
        pass

    def calls(self) -> list[str]:
        return [key for key, _, _ in self.seen]

    def bearers(self, key: str = ME) -> list[str]:
        return [r.headers["Authorization"].removeprefix("Bearer ") for k, r, _ in self.seen if k == key]


class Clock:
    def __init__(self) -> None:
        self.t: float = NOW

    def __call__(self) -> float:
        return self.t


class Rig:
    def __init__(self, path: Path, tok: str, routes: dict[str, Any], **kw: Any) -> None:
        self.path = path
        saved(path, tok)
        self.site = Site({ME: (200, IDENTITY), REFRESH: GRANT, **routes})
        self.clock = Clock()
        self.kw = kw
        self.client = self.another()

    def another(self) -> LoyalFansClient:
        http = requests.Session()
        http.mount("https://", self.site)
        return LoyalFansClient(LoyalFansSession(self.path), http=http, now=self.clock, **self.kw)

    def disk(self) -> dict:
        return json.loads(self.path.read_text())


@contextlib.contextmanager
def rig(tok: str = OLD, routes: dict[str, Any] | None = None, **kw: Any) -> Iterator[Rig]:
    with tempfile.TemporaryDirectory() as d:
        yield Rig(Path(d) / "loyalfans_session.json", tok, routes or {}, **kw)


@contextlib.contextmanager
def logged() -> Iterator[io.StringIO]:
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield out
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def test_identity_answers_the_three_fields_only() -> None:
    with rig() as r:
        assert r.client.me() == {"uid": UID, "slug": SLUG, "user_type": "model"}
        assert r.site.calls() == [ME]


def test_identity_without_a_usable_user_is_an_api_error() -> None:
    user = IDENTITY["response"]["user"]
    for body in ({}, [], "x", {"response": []}, {"response": {"user": None}}, {"user": user},
                 {"response": {"user": {**user, "uid": ""}}}, {"response": {"user": {**user, "uid": True}}},
                 *({"response": {"user": {**user, "uid": u}}} for u in (12, "12/3", "a" * 129, "a\n")),
                 {"response": {"user": {**user, "slug": None}}}, {"response": {"user": {**user, "user_type": 1}}}):
        with rig(routes={ME: (200, body)}) as r:
            assert type(refusal(r.client.me)) is LoyalFansAPIError, body


def test_every_request_carries_the_header_set_and_goes_to_the_one_host() -> None:
    with rig(LOW, {INBOX: (200, {"ok": 1})}, proxy_url="http://proxy.example:1") as r:
        r.client.me()
        r.client.request("POST", "v2/messages", json={"limit": 1})
        assert r.site.calls() == [REFRESH, ME, INBOX]
        for key, sent, kw in r.site.seen:
            assert sent.url.startswith("https://www.loyalfans.com/api/v"), key
            assert sent.headers["Referer"] == "https://www.loyalfans.com/", key
            assert sent.headers["X-Api-Version"] == "3.4.4", key
            assert sent.headers["User-Agent"] == UA, key
            assert sent.headers["Authorization"] == f"Bearer {LOW if key == REFRESH else NEW}", key
            assert "Cookie" not in sent.headers, key
            assert kw["proxies"]["https"] == "http://proxy.example:1", key
            assert kw["timeout"], key
        assert r.site.seen[0][1].body == b"{}"


def test_no_environment_proxy_is_used_and_no_cookie_is_kept() -> None:
    with rig() as r, mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://env.example:1", "NO_PROXY": ""}):
        r.site.set_cookie = "NEXOSESSION=planted-secret; Path=/"
        r.client.me()
        r.client.me()
        assert [("Cookie" in sent.headers, dict(kw["proxies"])) for _, sent, kw in r.site.seen] == [(False, {})] * 2


def test_a_redirect_is_an_error_and_is_not_followed() -> None:
    with rig(routes={ME: (302, "")}) as r:
        assert refusal(r.client.me).status_code == 502
        assert r.site.calls() == [ME]


def test_odd_methods_and_paths_and_the_refresh_itself_are_refused_before_anything_leaves() -> None:
    with rig(LOW) as r:
        for method, path in (("TRACE", "v1/x"), ("GET", "/v1/x"), ("GET", "v1/../x"), ("GET", "v1/x?a=1"),
                             ("GET", "v1/x#a"), ("GET", "v1/%2e%2e/x"), ("GET", "https://elsewhere.example/v1/x"),
                             ("GET", "v1//x"), ("GET", "v1/x\n"), ("GET", "v3/x"),
                             ("POST", "v1/auth/refresh-token")):
            assert type(refusal(lambda: r.client.request(method, path))) is ValueError, path
        assert r.site.calls() == []


def test_the_twelve_hour_rule() -> None:
    for hours, refreshes in ((24, 0), (12, 0), (11.999, 1), (1, 1), (0, 1), (-1, 1)):
        with rig(token(hours)) as r:
            r.client.me()
            assert r.site.calls() == [REFRESH] * refreshes + [ME], hours
            assert r.site.bearers() == [NEW if refreshes else token(hours)], hours


def test_the_new_token_is_on_disk_before_any_call_carries_it() -> None:
    on_disk: list[str] = []
    with rig(LOW) as r:
        r.site.routes[ME] = lambda _req: on_disk.append(r.disk()["token"]) or (200, IDENTITY)
        before = r.disk()
        r.clock.t = NOW + 5
        r.client.me()
        assert on_disk == [NEW]
        assert r.disk() == {**before, "token": NEW, "generation": before["generation"] + 1, "refreshed_at": NOW + 5}


def test_a_token_that_cannot_be_saved_is_not_used() -> None:
    def full(*_a: Any, **_kw: Any) -> None:
        raise OSError("planted-secret")

    real = loyalfans_session.write_atomic
    for tok in (LOW, OUT):
        with rig(tok) as r:
            loyalfans_session.write_atomic = full
            try:
                if tok is LOW:
                    r.client.me()
                else:
                    e = refusal(r.client.me)
                    assert type(e) is LoyalFansAPIError and "planted" not in spill(e)
            finally:
                loyalfans_session.write_atomic = real
            assert r.site.bearers() == ([LOW] if tok is LOW else [])
            assert r.disk()["token"] == tok


def test_a_passing_refresh_failure_costs_nothing_while_the_token_has_time() -> None:
    for name, answer in PASSING:
        with rig(LOW, {REFRESH: answer}) as r:
            before = r.path.read_bytes()
            assert r.client.me()["uid"] == UID, name
            assert r.site.calls() == [REFRESH, ME] and r.site.bearers() == [LOW], name
            assert r.path.read_bytes() == before, name


def test_a_passing_refresh_failure_on_an_expired_token_fails_the_call_but_not_the_session() -> None:
    for name, answer in PASSING:
        with rig(OUT, {REFRESH: answer}) as r:
            e = refusal(r.client.me)
            assert type(e) is LoyalFansAPIError and e.status_code == 503, name
            assert "planted" not in spill(e) and OUT not in spill(e), name
            assert r.site.calls() == [REFRESH], name
            r.site.routes[REFRESH] = GRANT
            r.clock.t = NOW + 10 * 60
            assert r.client.me()["uid"] == UID, name


def test_only_a_refused_refresh_ends_the_session() -> None:
    for answer in (EXPIRED, INVALID):
        for tok in (LOW, OUT):
            with rig(tok, {REFRESH: answer}) as r:
                before = r.path.read_bytes()
                e = refusal(r.client.me)
                assert type(e) is SessionDeadError and e.reason == "refresh_rejected"
                assert r.site.calls() == [REFRESH]
                assert r.path.read_bytes() == before
        with rig(OLD, {ME: answer, REFRESH: answer}) as r:
            assert type(refusal(r.client.me)) is SessionDeadError
            assert r.site.calls() == [ME, REFRESH]


def test_a_failing_refresh_is_not_asked_again_by_every_call() -> None:
    with rig(LOW, {REFRESH: (503, "")}) as r:
        for _ in range(3):
            r.client.me()
        assert r.site.calls() == [REFRESH, ME, ME, ME]
        r.clock.t = NOW + 10 * 60
        r.client.me()
        assert r.site.calls()[4:] == [REFRESH, ME]
    with rig(LOW, {REFRESH: INVALID}) as r:
        for _ in range(3):
            assert type(refusal(r.client.me)) is SessionDeadError
        assert r.site.calls() == [REFRESH]


def test_a_refresh_that_still_leaves_under_twelve_hours_does_not_repeat_on_every_call() -> None:
    short = token(3, jti="short")
    with rig(LOW, {REFRESH: (200, {"success": True, "token": short})}) as r:
        for _ in range(3):
            r.client.me()
        assert r.site.calls() == [REFRESH, ME, ME, ME] and r.site.bearers() == [short] * 3


def test_a_listed_read_refused_for_its_token_is_repeated_once_with_the_new_one() -> None:
    for answer in (EXPIRED, INVALID):
        with rig(OLD, {ME: [answer, (200, IDENTITY)]}) as r:
            assert r.client.me()["uid"] == UID
            assert r.site.calls() == [ME, REFRESH, ME] and r.site.bearers() == [OLD, NEW]
        with rig(OLD, {ME: answer}) as r:
            e = refusal(r.client.me)
            assert type(e) is LoyalFansAPIError and e.status_code == 401
            assert r.site.calls() == [ME, REFRESH, ME]


def test_a_site_that_refuses_every_token_gets_one_refresh_a_minute() -> None:
    with rig(OLD, {ME: EXPIRED}) as r:
        assert [refusal(r.client.me).status_code for _ in range(2)] == [401, 503]
        assert r.site.calls() == [ME, REFRESH, ME, ME] and r.site.bearers() == [OLD, NEW, NEW]
        r.site.routes[ME] = (200, IDENTITY)
        assert r.client.me()["uid"] == UID
        r.site.routes[ME] = EXPIRED
        r.clock.t = NOW + 59
        assert refusal(r.client.me).status_code == 503 and r.site.calls().count(REFRESH) == 1
        r.clock.t = NOW + 60
        assert refusal(r.client.me).status_code == 401
        assert r.site.calls().count(REFRESH) == 2


def test_no_other_answer_refreshes_or_repeats_a_read() -> None:
    for name, answer in PASSING[:13]:
        with rig(OLD, {ME: answer}) as r:
            assert isinstance(refusal(r.client.me), LoyalFansAPIError), name
            assert r.site.calls() == [ME], name


def test_a_relink_during_a_refresh_wins_whatever_the_refresh_answers() -> None:
    for tok in (LOW, OUT):
        for name, answer in [("granted", GRANT), ("refused", INVALID), *PASSING]:
            with rig(tok) as r:
                def relink(_req: Any, answer: Any = answer) -> Any:
                    saved(r.path, RELINKED, user_agent="relinked agent")
                    return answer
                r.site.routes[REFRESH] = relink
                assert r.client.me()["uid"] == UID, name
                assert r.site.calls() == [REFRESH, ME] and r.site.bearers() == [RELINKED], name
                assert r.site.seen[-1][1].headers["User-Agent"] == "relinked agent", name
                assert r.disk()["token"] == RELINKED and r.disk()["generation"] == 1, name


def test_an_unlink_during_a_refresh_stays_unlinked() -> None:
    for tok in (LOW, OUT):
        with rig(tok) as r:
            r.site.routes[REFRESH] = lambda _req: r.path.unlink() or GRANT
            e = refusal(r.client.me)
            assert type(e) is SessionFileError and e.problem == "missing"
            assert not r.path.exists() and r.site.calls() == [REFRESH]


def test_a_relink_before_the_refresh_is_picked_up_without_refreshing() -> None:
    with rig(LOW) as r:
        saved(r.path, RELINKED)
        r.client.me()
        assert r.site.calls() == [ME] and r.site.bearers() == [RELINKED]


def test_a_relink_after_a_refused_refresh_starts_clean_even_with_the_same_token() -> None:
    for tok in (OUT, token(-2, jti="relinked-late")):
        with rig(OUT, {REFRESH: [INVALID, GRANT]}) as r:
            assert type(refusal(r.client.me)) is SessionDeadError
            saved(r.path, tok)
            assert r.client.me()["uid"] == UID
            assert r.site.calls() == [REFRESH, REFRESH, ME] and r.site.bearers(REFRESH) == [OUT, tok]


def test_another_client_follows_a_relink_and_an_unlink_on_its_next_call() -> None:
    with rig(OLD) as r:
        other = r.another()
        other.me()
        saved(r.path, RELINKED, user_agent="relinked agent")
        other.me()
        assert r.site.calls() == [ME, ME] and r.site.bearers() == [OLD, RELINKED]
        assert r.site.seen[-1][1].headers["User-Agent"] == "relinked agent"
        r.path.unlink()
        e = refusal(other.me)
        assert type(e) is SessionFileError and e.problem == "missing"
        assert r.site.calls() == [ME, ME]


def test_a_relink_that_lands_while_a_refresh_saves_is_not_overwritten() -> None:
    read, write = Path.read_bytes, loyalfans_session.write_atomic
    for moment in ("check", "write"):
        with rig(LOW) as r:
            refreshed = threading.Event()
            relinks: list[threading.Thread] = []

            def relink() -> None:
                if refreshed.is_set() and not relinks:
                    relinks.append(threading.Thread(target=saved, args=(r.path, RELINKED)))
                    relinks[0].start()
                    relinks[0].join(0.3)

            def slow_read(path: Path) -> bytes:
                raw = read(path)
                if moment == "check":
                    relink()
                return raw

            def slow_write(*a: Any, **kw: Any) -> None:
                if moment == "write":
                    relink()
                write(*a, **kw)

            r.site.routes[REFRESH] = lambda _req: refreshed.set() or GRANT
            with mock.patch.object(Path, "read_bytes", slow_read), \
                    mock.patch.object(loyalfans_session, "write_atomic", slow_write):
                r.client.me()
                relinks[0].join(WAIT_S)
            assert r.disk()["token"] == RELINKED, moment


def test_many_callers_and_clients_share_one_refresh() -> None:
    n = 8
    arrived = threading.Event()
    release = threading.Event()

    def slow(_req: Any) -> Any:
        arrived.set()
        assert release.wait(WAIT_S)
        return GRANT

    for tok in (LOW, OUT):
        arrived.clear()
        release.clear()
        with rig(tok, {REFRESH: slow}) as r:
            clients = [r.client, r.another()]
            got: list[dict] = []
            threads = [threading.Thread(target=lambda c=clients[i % 2]: got.append(c.me())) for i in range(n)]
            threads[0].start()
            assert arrived.wait(WAIT_S)
            for t in threads[1:]:
                t.start()
            release.set()
            for t in threads:
                t.join(WAIT_S)
            assert len(got) == n
            assert r.site.calls().count(REFRESH) == 1
            assert r.site.bearers() == [NEW] * n


def test_a_late_refusal_of_the_old_token_uses_the_token_already_refreshed() -> None:
    with rig(OLD) as r:
        other = r.another()

        def refreshed_meanwhile(_req: Any) -> Any:
            r.site.routes[ME] = [EXPIRED, (200, IDENTITY)]
            other.me()
            r.site.routes[ME] = (200, IDENTITY)
            return EXPIRED
        r.site.routes[ME] = refreshed_meanwhile
        r.client.me()
        assert r.site.calls() == [ME, ME, REFRESH, ME, ME]
        assert r.site.bearers() == [OLD, OLD, NEW, NEW] and r.site.bearers(REFRESH) == [OLD]


def test_secrets_reach_no_log_error_repr_or_other_file() -> None:
    def clean(text: str, tok: str) -> None:
        for secret in (tok, NEW, tok.split(".")[1], NEW.split(".")[1], "planted"):
            assert secret not in text

    routes: list[dict[str, Any]] = [{}, {ME: EXPIRED}, {ME: (500, IDENTITY)}, {ME: (200, "planted-secret")}]
    routes += [{REFRESH: answer} for _, answer in PASSING] + [{REFRESH: INVALID}]
    for tok in (LOW, OUT):
        for route in routes:
            with rig(tok, {INBOX: (200, IDENTITY), **route}, proxy_url="http://u:planted-secret@proxy.example:1") as r:
                with logged() as log:
                    for call in (r.client.me, lambda: r.client.request("POST", "v2/messages", json={})):
                        try:
                            clean(repr(call()), tok)
                        except (LoyalFansAPIError, SessionDeadError) as e:
                            clean(spill(e), tok)
                clean(log.getvalue(), tok)
                clean(repr(r.client) + repr(r.client.session), tok)
                assert [p.name for p in r.path.parent.iterdir()] == [r.path.name]
                assert "planted" not in r.path.read_text()


def test_upload_keys_and_the_balance_are_dropped_wherever_they_sit() -> None:
    body = {"adt": 1, "balance": "9.00", "list": [{"adt": {"pk": "planted"}, "balance": {"a": 1}, "keep": 1}],
            "response": {**IDENTITY["response"], "balance": 12}}
    with rig(routes={INBOX: (200, body)}) as r:
        got = r.client.request("POST", "v2/messages", json={})
        assert got == {"list": [{"keep": 1}],
                       "response": {"user": {"uid": UID, "slug": SLUG, "user_type": "model"}}}


OTHER_CALLS = (
    ("GET", f"v2/friendship/follow/{FAN}"), ("POST", "v1/friends/unfollow"), ("POST", "v1/friends/remove"),
    ("GET", f"v1/messages/mark-conversation/read/{FAN}"), ("GET", f"v1/messages/mark-conversation/unread/{FAN}"),
    ("GET", f"v2/messages/gallery/{FAN}"), ("POST", "v2/messages/send-message"),
    ("POST", "v2/upload/image/preview"), ("POST", "v2/user-lists/create"), ("POST", "v2/user-lists/users/add"),
    ("POST", "v2/user-lists/update"), ("POST", "v2/user-lists/users/remove"), ("POST", "v2/user-lists/delete"),
    ("POST", "v2/settings/message-pricing/individual"), ("POST", "v1/auth/refresh-token"),
    ("GET", f"v2/friendship/status/{FAN}"), ("GET", "v2/settings/message-prices"),
    ("GET", "v2/settings/message-pricing/rules"), ("GET", "v2/settings/message-pricing/individual/list"),
    ("POST", "v2/messages/message-pricing"), ("POST", "v2/user-lists"), ("POST", "v2/user-lists/users"),
    ("POST", "v2/followers"),
    ("POST", "v1/auth/user/me"), ("GET", "v2/messages"), ("POST", f"v1/messages/with/{FAN}"),
    ("POST", "v1/messages/unread"), ("DELETE", "v2/messages"), ("get", "v1/auth/user/me"),
    ("GET", "v1/messages/with"), ("GET", "v1/messages/with/"), ("GET", f"v1/messages/with/{FAN}/"),
    ("GET", f"v1/messages/with/{FAN}/x"), ("GET", f"v2/messages/with/{FAN}"), ("GET", f"V1/messages/with/{FAN}"),
    ("GET", f"v1/messages/with/{FAN}?mid={MESSAGE_UID}"), ("GET", "v1/messages/with/" + "a" * 129),
    ("GET", "v1/messages/with/a%2Fb"), ("GET", "v1/messages/with/.."), ("GET", f"v1/messages/with/{FAN}\n"),
    ("GET", f"v2/messages/get-message/{FAN}"), ("GET", f"v2/messages/get-message/{FAN}/{MESSAGE_UID}0"),
    ("GET", f"v2/messages/get-message/{FAN}/{MESSAGE_UID.upper()}"),
)


def test_every_call_outside_the_read_table_is_refused_before_a_session_or_a_request_exists() -> None:
    with rig(LOW) as r, mock.patch("requests.sessions.Request", side_effect=AssertionError("request built")):
        r.path.unlink()
        for method, path in OTHER_CALLS:
            for more in ({}, {"json": {}}, {"json": {"limit": 1}}, {"params": {"mid": MESSAGE_UID}}):
                e = refusal(lambda: r.client.request(method, path, **more))
                assert type(e) is ValueError, (method, path, more, e)
                assert FAN not in str(e)
        assert r.site.seen == []


def test_the_place_where_bytes_leave_refuses_the_same_calls_by_itself() -> None:
    with rig(OLD) as r, mock.patch("requests.sessions.Request", side_effect=AssertionError("request built")):
        for method, path in OTHER_CALLS:
            for more in ({"json": {}}, {"json": {"limit": 1}}, {"params": {"mid": MESSAGE_UID}},
                         *([] if path == "v1/auth/refresh-token" else [{}])):
                if path == "v1/auth/refresh-token" and more == {"json": {}}:
                    continue
                for call in (lambda: r.client._call(method, path, "x", **more),
                             lambda: r.client._send(r.disk(), method, path, "x", timeout=1, **more)):
                    assert type(refusal(call)) is ValueError, (method, path, more)
        assert r.site.seen == []


def test_a_key_the_row_does_not_allow_is_refused_before_a_session_is_read() -> None:
    thread, one = f"v1/messages/with/{FAN}", f"v2/messages/get-message/{FAN}/{MESSAGE_UID}"
    with rig(LOW) as r:
        r.path.unlink()
        for method, path, more in (
                ("GET", thread, {"params": {"mark": "read"}}), ("GET", thread, {"json": {}}),
                ("GET", thread, {"params": {"mid": MESSAGE_UID, "x": 1}}), ("GET", one, {"params": {"mid": "x"}}),
                ("GET", "v1/messages/unread", {"params": {"mid": "x"}}), ("GET", "v1/auth/user/me", {"json": {}}),
                ("GET", "v1/messages/unread/counter", {"json": {"limit": 1}}),
                ("POST", "v2/messages", {"json": {"message": "x"}}), ("POST", "v2/messages", {}),
                ("POST", "v2/messages", {"json": [1]}), ("POST", "v2/messages", {"json": {}, "params": {"limit": 1}})):
            assert type(refusal(lambda: r.client.request(method, path, **more))) is ValueError, (path, more)
        for opener in ("allow", "force", "write", "unsafe"):
            assert type(refusal(lambda: r.client.request("GET", thread, **{opener: True}))) is TypeError
        assert r.site.seen == []


def test_every_listed_read_goes_out_and_is_repeated_once_after_a_refresh() -> None:
    for key, method, path, more in (
            (INBOX, "POST", "v2/messages", {"json": {"limit": 1, "page_token": "t", "search_term": "",
                                                       "user_list_id": "", "user_uid": FAN}}),
            ("GET /api/v1/messages/unread/counter", "GET", "v1/messages/unread/counter", {}),
            ("GET /api/v1/messages/unread", "GET", "v1/messages/unread", {}),
            (f"GET /api/v2/messages/get-message/{FAN}/{MESSAGE_UID}", "GET",
             f"v2/messages/get-message/{FAN}/{MESSAGE_UID}", {}),
            (f"GET /api/v1/messages/with/{FAN}?mid={MESSAGE_UID}&timezone=UTC", "GET", f"v1/messages/with/{FAN}",
             {"params": {"mid": MESSAGE_UID, "timezone": "UTC"}})):
        with rig(OLD, {key: [EXPIRED, (200, {"ok": 1})]}) as r:
            assert r.client.request(method, path, **more) == {"ok": 1}
            assert r.site.calls() == [key, REFRESH, key]


def test_no_fan_or_message_uid_reaches_an_error_text() -> None:
    for answer in ((500, ""), (404, {}), (200, "<html>"), requests.ConnectionError(FAN + MESSAGE_UID)):
        with rig(routes={THREAD: answer, ONE: answer}) as r:
            for call in (lambda: r.client.request("GET", f"v1/messages/with/{FAN}"),
                         lambda: r.client.message(FAN, MESSAGE_UID)):
                text = spill(refusal(call))
                assert FAN not in text and MESSAGE_UID not in text


def fixture(name: str) -> dict:
    return json.loads((HERE / "fixtures" / f"{name}_synthetic.json").read_text())


COUNTER = "GET /api/v1/messages/unread/counter"
UNREAD = "GET /api/v1/messages/unread"
THREAD = f"GET /api/v1/messages/with/{FAN}"
ONE = f"GET /api/v2/messages/get-message/{FAN}/{MESSAGE_UID}"


def test_typed_reads_unwrap_the_captured_answers() -> None:
    with rig(routes={INBOX: (200, fixture("inbox_more")), COUNTER: (200, fixture("counter")),
                     UNREAD: (200, fixture("unread")), ONE: (200, fixture("get_message")),
                     THREAD: (200, fixture("thread")), f"{THREAD}?mid={MESSAGE_UID}": (200, fixture("thread_older"))}) as r:
        rows, token_ = r.client.inbox(page_token="synthetic-page-token")
        assert [row["partner"]["uid"] for row in rows] == [FAN] and token_ == "synthetic-page-token"
        assert json.loads(r.site.seen[0][1].body) == {"limit": 20, "page_token": "synthetic-page-token"}
        assert r.client.chat_row(FAN)["last_message"]["uid"] == MESSAGE_UID
        assert json.loads(r.site.seen[1][1].body) == {"limit": 20, "user_uid": FAN}
        assert r.client.unread_count() == 1
        assert [row["last_message"]["message_uid"] for row in r.client.unread()] == [MESSAGE_UID]
        assert r.client.message(FAN, MESSAGE_UID)["created_at"]["timestamp"] == "1767323045187"
        assert r.client.thread_page(FAN)["mid_token"] == "695731310000000000000f13"
        assert len(r.client.thread_page(FAN, mid=MESSAGE_UID)["messages"]) == 5


def test_a_typed_read_with_an_unexpected_body_is_an_api_error_never_an_empty_answer() -> None:
    for body in ({}, [], "x", {"conversations": None}, {"messages": {}}, {"messages": [1]},
                 {"messages_count": "1"}, {"messages_count": True}, {"message": []},
                 {"conversations": [], "page_token": 5}):
        answer = (200, body)
        with rig(routes={INBOX: answer, COUNTER: answer, UNREAD: answer, ONE: answer, THREAD: answer}) as r:
            for call in (r.client.inbox, r.client.unread_count, r.client.unread,
                         lambda: r.client.message(FAN, MESSAGE_UID), lambda: r.client.thread_page(FAN)):
                if body == {"conversations": [], "page_token": 5} and call == r.client.unread:
                    continue
                assert type(refusal(call)) is LoyalFansAPIError, body


def test_get_message_answering_with_another_message_is_refused() -> None:
    with rig(routes={ONE[:-1] + "1": (200, fixture("get_message"))}) as r:
        assert refusal(lambda: r.client.message(FAN, MESSAGE_UID[:-1] + "1")).status_code == 502


def test_a_chat_the_inbox_does_not_hold_is_none() -> None:
    with rig(routes={INBOX: (200, {"conversations": []})}) as r:
        assert r.client.chat_row(FAN) is None
    with rig(routes={INBOX: (200, fixture("inbox"))}) as r:
        assert r.client.chat_row(FAN[:-1] + "2") is None


def test_a_row_without_its_fan_is_a_fault_not_a_missing_chat() -> None:
    for row in ({}, {"partner": None, "read": True}, {"partner": {}, "read": True}):
        with rig(routes={INBOX: (200, {"conversations": [row]})}) as r:
            assert refusal(lambda: r.client.chat_row(FAN)).status_code == 502, row


SEND = "POST /api/v2/messages/send-message"
RID = "00000000-0000-4000-8000-000000000001"
DELIVERED = (200, {"success": True, "httpCode": 200})


@contextlib.contextmanager
def claimed() -> Iterator[send_tripwire.Budget]:
    budget = send_tripwire.Budget("op", lambda: None)
    token_ = send_tripwire.claim.set(budget)
    try:
        yield budget
    finally:
        send_tripwire.claim.reset(token_)


def test_a_text_is_one_post_with_exactly_the_captured_body() -> None:
    with rig(routes={SEND: DELIVERED}) as r, claimed() as budget:
        r.client.send_text(UID, FAN, "a & b\n<3", RID)
        assert r.site.calls() == [SEND]
        assert json.loads(r.site.seen[0][1].body) == {
            "request_id": RID, "lcm": False, "message": "a & b\n<3", "media": [], "to_uid": FAN}
        assert (budget.sent, budget.last, budget.open) == (1, "2xx", False)


def test_a_text_without_a_claim_makes_no_request() -> None:
    with rig(LOW, routes={SEND: DELIVERED}) as r:
        assert type(refusal(lambda: r.client.send_text(UID, FAN, "x", RID))) is send_tripwire.UnclaimedSend
        assert r.site.seen == []


def test_the_read_path_never_sends() -> None:
    body = {"request_id": RID, "lcm": False, "message": "x", "media": [], "to_uid": FAN}
    route = ("POST", "v2/messages/send-message")
    with rig(routes={SEND: [EXPIRED, DELIVERED]}) as r, claimed():
        for call in (lambda: r.client.request(*route, json=body), lambda: r.client._call(*route, "x", json=body)):
            assert type(refusal(call)) is ValueError
        assert r.site.seen == []


def test_an_unclear_answer_closes_the_claim_after_one_post() -> None:
    for name, answer in (*((n, a) for n, a in PASSING if not n.startswith("200")),
                         ("200 saying it failed", (200, {"success": False})), ("200 not saying it worked", (200, {})),
                         ("200 almost saying it worked", (200, {"success": 1})), ("200 without JSON", (200, "<html>")),
                         ("201", (201, {"success": True}))):
        with rig(routes={SEND: answer}) as r, claimed() as budget:
            e = refusal(lambda: r.client.send_text(UID, FAN, "x", RID))
            assert type(e) is LoyalFansAPIError and "planted" not in spill(e) and FAN not in spill(e), name
            assert r.site.calls() == [SEND], name
            assert (budget.sent, budget.last, budget.open) == (1, "unknown", False), name


def test_a_refused_token_is_a_refused_send_and_is_not_repeated() -> None:
    for answer in (EXPIRED, INVALID):
        with rig(routes={SEND: answer}) as r, claimed() as budget:
            assert refusal(lambda: r.client.send_text(UID, FAN, "x", RID)).status_code == 401
            assert r.site.calls() == [SEND] and budget.upstream_refused()


def test_a_due_refresh_comes_before_the_attempt_and_a_failed_one_sends_nothing() -> None:
    with rig(LOW, routes={SEND: DELIVERED}) as r, claimed() as budget:
        r.client.send_text(UID, FAN, "x", RID)
        assert r.site.calls() == [REFRESH, SEND] and r.site.bearers(SEND) == [NEW] and budget.sent == 1
    with rig(LOW, {SEND: DELIVERED, REFRESH: INVALID}) as r, claimed() as budget:
        assert isinstance(refusal(lambda: r.client.send_text(UID, FAN, "x", RID)), LoyalFansNotSent)
        assert r.site.calls() == [REFRESH] and budget.sent == 0 and budget.open


SALES = "POST /api/v2/funds/transactions-history/list"
DAYS = ("2026-01-01", "2026-01-03")


def test_the_receipts_read_asks_one_exact_path_and_body() -> None:
    with rig(routes={SALES: (200, fixture("receipts"))}) as r:
        rows, total = r.client.sales_page(2, 100, *DAYS)
        assert [row["type"] for row in rows] == ["lcm", "message", "offline_tip", "subscription"] and total == 4
        assert r.site.calls() == [SALES]
        assert json.loads(r.site.seen[0][1].body) == {
            "page": 2, "limit": 100, "date_from": DAYS[0], "date_to": DAYS[1], "timezone": "UTC"}


def test_receipts_that_are_not_a_clear_answer_are_an_error_never_an_empty_list() -> None:
    good = fixture("receipts")
    bad = [{}, [], "x", {**good, "success": False}, {**good, "success": 1}, {**good, "page_meta": None},
           {**good, "page_meta": {}}, {**good, "page_meta": {"total": "4"}}, {**good, "page_meta": {"total": True}},
           {**good, "page_meta": {"total": -1}}, {**good, "transactions": None}, {**good, "transactions": [None]},
           {**good, "transactions": [{"dateKey": "2026-01-02"}]}, {**good, "transactions": [{"transactions": ["x"]}]}]
    for body in bad:
        with rig(routes={SALES: (200, body)}) as r:
            assert isinstance(refusal(lambda: r.client.sales_page(1, 100, *DAYS)), LoyalFansAPIError), body
    empty = {**good, "page_meta": {"total": 0}, "transactions": []}
    with rig(routes={SALES: (200, empty)}) as r:
        assert r.client.sales_page(1, 100, *DAYS) == ([], 0)


def test_the_fan_side_and_the_old_receipts_list_stay_closed() -> None:
    with rig() as r:
        for method, path in (("POST", "v1/funds/transactions-history/list"), ("POST", "v1/funds/transaction-history/list"),
                             ("GET", "v2/funds/transactions-history/list"),
                             ("POST", "v2/funds/transactions-history/list/export")):
            assert refusal(lambda: r.client.request(method, path, json={"page": 1})) is not None, path
        assert refusal(lambda: r.client.request("POST", "v2/funds/transactions-history/list", json={"member_uid": "x"}))
        assert r.site.calls() == []
