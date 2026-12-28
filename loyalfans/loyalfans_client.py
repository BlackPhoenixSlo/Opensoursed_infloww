from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.cookiejar import DefaultCookiePolicy
from typing import Any, Callable, NamedTuple

import requests
from requests.cookies import RequestsCookieJar

import relay_shim
import send_tripwire
from loyalfans_session import BAD_GATEWAY, UNAVAILABLE, LoyalFansAPIError, LoyalFansSession, token_refused

BASE = "https://www.loyalfans.com/api/"
REFERER = "https://www.loyalfans.com/"
API_VERSION = "3.4.4"
UID_RULE = r"[A-Za-z0-9_-]{1,128}"
CREATOR_RULE = r"[A-Za-z0-9_-]{40,128}"
MESSAGE_RULE = r"[0-9a-f]{24}"
INBOX_PAGE = 20


class Read(NamedTuple):
    method: str
    template: str
    query: frozenset[str] = frozenset()
    body: frozenset[str] | None = None

    def allows(self, method: str, path: str) -> bool:
        rule = self.template.replace("{fan}", UID_RULE).replace("{uid}", MESSAGE_RULE)
        return method == self.method and re.fullmatch(rule, path) is not None


IDENTITY = Read("GET", "v1/auth/user/me")
INBOX = Read("POST", "v2/messages",
             body=frozenset({"limit", "page_token", "search_term", "user_list_id", "user_uid"}))
COUNTER = Read("GET", "v1/messages/unread/counter")
UNREAD = Read("GET", "v1/messages/unread")
MESSAGE = Read("GET", "v2/messages/get-message/{fan}/{uid}")
THREAD = Read("GET", "v1/messages/with/{fan}", query=frozenset({"mid", "timezone"}))
SALES = Read("POST", "v2/funds/transactions-history/list",
             body=frozenset({"page", "limit", "date_from", "date_to", "timezone"}))
READS = (IDENTITY, INBOX, COUNTER, UNREAD, MESSAGE, THREAD, SALES)
REFRESH = Read("POST", "v1/auth/refresh-token", body=frozenset())
SEND = Read("POST", "v2/messages/send-message",
            body=frozenset({"request_id", "lcm", "message", "media", "to_uid"}))
DEFAULT_TIMEOUT_S = 30
REFRESH_TIMEOUT_S = 10


class LoyalFansNotSent(LoyalFansAPIError, relay_shim.BroadcastPreparationFailed):
    pass


@contextmanager
def nothing_sent() -> Iterator[None]:
    try:
        yield
    except LoyalFansNotSent:
        raise
    except Exception as e:
        raise LoyalFansNotSent(f"LoyalFans text not sent: {type(e).__name__}",
                               status_code=getattr(e, "status_code", BAD_GATEWAY)) from e


class _Answer(NamedTuple):
    status_code: int
    body: Any


def _drop_private(node: dict[str, Any]) -> dict[str, Any]:
    node.pop("adt", None)
    node.pop("balance", None)
    return node


def _listed(method: str, path: str, params: Any, json: Any, rows: tuple[Read, ...] = READS) -> Read:
    row = next((r for r in rows if r.allows(method, path)), None)
    if row is None:
        raise ValueError("LoyalFans call is not in the read table")
    if params is not None and not (isinstance(params, dict) and params.keys() <= row.query):
        raise ValueError(f"{row.method} {row.template}: query key not in the read table")
    if row.body is None:
        if json is not None:
            raise ValueError(f"{row.method} {row.template}: takes no body")
    elif not (isinstance(json, dict) and json.keys() <= row.body):
        raise ValueError(f"{row.method} {row.template}: body key not in the read table")
    return row


def _field(read: Read, body: Any, key: str, kind: type) -> Any:
    value = body.get(key) if isinstance(body, dict) else None
    if type(value) is not kind:
        raise LoyalFansAPIError(f"{read.method} {read.template}: no usable {key}")
    return value


def _rows(read: Read, body: Any) -> list[dict[str, Any]]:
    return [row if isinstance(row, dict) else {} for row in _field(read, body, "conversations", list)]


class LoyalFansClient:
    def __init__(self, session: LoyalFansSession, *, http: requests.Session | None = None,
                 now: Callable[[], float] = time.time, timeout: float = DEFAULT_TIMEOUT_S,
                 proxy_url: str | None = None) -> None:
        self.session = session
        self.http = http if http is not None else requests.Session()
        self.http.cookies = RequestsCookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
        self.http.headers.clear()
        self.http.trust_env = False
        if proxy_url:
            self.http.proxies = {"http": proxy_url, "https": proxy_url}
        self.now = now
        self.timeout = timeout
        self._sent_at: list[float] = []
        self._sent_lock = threading.Lock()

    def _last_minute(self, now: float) -> list[float]:
        return [t for t in self._sent_at if 0 <= now - t < 60]

    def calls_last_minute(self) -> int:
        with self._sent_lock:
            return len(self._last_minute(self.now()))

    def _send(self, data: dict[str, Any], method: str, path: str, label: str, *, params: Any = None, json: Any = None,
              timeout: float) -> tuple[int, Any]:
        if _listed(method, path, params, json, (*READS, REFRESH, SEND)) is SEND and json.keys() != SEND.body:
            raise ValueError(f"{SEND.method} {SEND.template}: not the whole body")
        headers = {"Authorization": f"Bearer {data['token']}", "Referer": REFERER, "X-Api-Version": API_VERSION,
                   "User-Agent": data["user_agent"]}
        failure = None
        with self._sent_lock:
            now = self.now()
            self._sent_at = [*self._last_minute(now), now]
        try:
            response = self.http.request(method, BASE + path, params=params, json=json, headers=headers,
                                         timeout=timeout, allow_redirects=False)
        except requests.RequestException as e:
            failure = type(e).__name__
        if failure is not None:
            raise LoyalFansAPIError(f"{method} {label} -> {failure}", status_code=UNAVAILABLE)
        try:
            return response.status_code, response.json(object_hook=_drop_private)
        except (ValueError, RecursionError):
            return response.status_code, None

    def picture(self, url: str, *, timeout: float, headers: dict[str, str] | None = None) -> requests.Response:
        sent = {**(headers or {}), "User-Agent": self.session.read()["user_agent"]}
        try:
            return self.http.get(url, headers=sent, timeout=timeout, stream=True, allow_redirects=False)
        except requests.RequestException as e:
            failure = type(e).__name__
        raise LoyalFansAPIError(f"GET picture -> {failure}", status_code=UNAVAILABLE)

    def _ask_refresh(self, data: dict[str, Any]) -> tuple[int, Any]:
        return self._send(data, REFRESH.method, REFRESH.template, REFRESH.template, json={},
                          timeout=min(self.timeout, REFRESH_TIMEOUT_S))

    def _call(self, method: str, path: str, label: str, *, params: Any = None, json: Any = None) -> Any:
        _listed(method, path, params, json)

        def send(data: dict[str, Any]) -> tuple[int, Any]:
            return self._send(data, method, path, label, params=params, json=json, timeout=self.timeout)

        data = self.session.fresh(self._ask_refresh, self.now)
        status, body = send(data)
        if token_refused(status, body):
            status, body = send(self.session.refresh(data, self._ask_refresh, self.now))
        if not 200 <= status < 300:
            raise LoyalFansAPIError(f"{method} {label} -> {status}", status_code=status if status >= 400 else BAD_GATEWAY)
        if body is None:
            raise LoyalFansAPIError(f"{method} {label} -> {status}, no JSON body")
        return body

    def request(self, method: str, path: str, *, params: Any = None, json: Any = None) -> Any:
        row = _listed(method, path, params, json)
        return self._call(method, path, row.template, params=params, json=json)

    def send_text(self, account: str, fan: str, text: str, request_id: str) -> None:
        if send_tripwire.budget() is None:
            raise send_tripwire.UnclaimedSend("send_message")
        with nothing_sent():
            data = self.session.fresh(self._ask_refresh, self.now)
            if data["uid"] != account:
                raise LoyalFansNotSent("the LoyalFans session is another creator's now", status_code=409)
        body = {"request_id": request_id, "lcm": False, "message": text, "media": [], "to_uid": fan}
        failed = f"{SEND.method} {SEND.template} -> "

        def post() -> _Answer:
            got = _Answer(*self._send(data, SEND.method, SEND.template, SEND.template, json=body,
                                      timeout=self.timeout))
            if token_refused(*got):
                return got
            if got.status_code != 200:
                raise LoyalFansAPIError(f"{failed}{got.status_code}")
            if not (isinstance(got.body, dict) and got.body.get("success") is True):
                raise LoyalFansAPIError(f"{failed}200, not saying it worked")
            return got

        if (status := send_tripwire.leave(post, delivery=True).status_code) != 200:
            raise LoyalFansAPIError(f"{failed}{status}", status_code=status)

    def identity(self) -> dict[str, Any]:
        body = self.request(IDENTITY.method, IDENTITY.template)
        response = body.get("response") if isinstance(body, dict) else None
        user = response.get("user") if isinstance(response, dict) else None
        if isinstance(user, dict):
            uid, slug, user_type = user.get("uid"), user.get("slug"), user.get("user_type")
            if all(isinstance(v, str) and v for v in (uid, slug, user_type)) and re.fullmatch(UID_RULE, uid):
                return user
        raise LoyalFansAPIError("identity -> no uid, slug and user_type")

    def me(self) -> dict[str, str]:
        user = self.identity()
        return {key: user[key] for key in ("uid", "slug", "user_type")}

    def _inbox(self, **body: Any) -> dict[str, Any]:
        got = self.request(INBOX.method, INBOX.template, json={"limit": INBOX_PAGE, **body})
        rows = _rows(INBOX, got)
        return {**got, "conversations": rows}

    def inbox(self, *, page_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        got = self._inbox(**({"page_token": page_token} if page_token is not None else {}))
        token = got.get("page_token")
        if token is not None and not isinstance(token, str):
            raise LoyalFansAPIError(f"{INBOX.method} {INBOX.template}: no usable page_token")
        return got["conversations"], token or None

    def chat_row(self, fan: str) -> dict[str, Any] | None:
        rows = self._inbox(user_uid=fan)["conversations"]
        named = {r["partner"].get("uid"): r for r in rows if isinstance(r.get("partner"), dict)}
        if fan not in named and (len(named) < len(rows) or not all(named)):
            raise LoyalFansAPIError(f"{INBOX.method} {INBOX.template}: a row without its fan")
        return named.get(fan)

    def unread_count(self) -> int:
        return _field(COUNTER, self.request(COUNTER.method, COUNTER.template), "messages_count", int)

    def unread(self) -> list[dict[str, Any]]:
        return _rows(UNREAD, self.request(UNREAD.method, UNREAD.template))

    def sales_page(self, page: int, limit: int, date_from: str, date_to: str) -> tuple[list[dict[str, Any]], int]:
        got = self.request(SALES.method, SALES.template, json={
            "page": page, "limit": limit, "date_from": date_from, "date_to": date_to, "timezone": "UTC"})
        total = _field(SALES, _field(SALES, got, "page_meta", dict), "total", int)
        rows = [row for day in _field(SALES, got, "transactions", list) for row in _field(SALES, day, "transactions", list)]
        if got.get("success") is not True or total < 0 or not all(isinstance(row, dict) for row in rows):
            raise LoyalFansAPIError(f"{SALES.method} {SALES.template}: no usable receipts")
        return rows, total

    def message(self, fan: str, uid: str) -> dict[str, Any]:
        path = MESSAGE.template.replace("{fan}", fan).replace("{uid}", uid)
        got = _field(MESSAGE, self.request(MESSAGE.method, path), "message", dict)
        if got.get("uid") != uid:
            raise LoyalFansAPIError(f"{MESSAGE.method} {MESSAGE.template}: answered with another message")
        return got

    def thread_page(self, fan: str, *, mid: str | None = None) -> dict[str, Any]:
        body = self.request(THREAD.method, THREAD.template.replace("{fan}", fan),
                            params=None if mid is None else {"mid": mid})
        if not all(isinstance(m, dict) for m in _field(THREAD, body, "messages", list)):
            raise LoyalFansAPIError(f"{THREAD.method} {THREAD.template}: a message is not an object")
        return body
