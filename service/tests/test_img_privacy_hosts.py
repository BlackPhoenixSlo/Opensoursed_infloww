#!/usr/bin/env python3
from __future__ import annotations

import _harness

import atexit  # noqa: E402
import base64  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import quote  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"img_privacy_test_{uuid.uuid4().hex}"
os.environ["IMG_CACHE_DIR"] = str(_TMP / "cache")
os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)

from fastapi.testclient import TestClient  # noqa: E402

import cdn_resign  # noqa: E402
import privacy_backend  # noqa: E402
import server  # noqa: E402 — after _harness (DB) + the cache dir are bound
import img_api  # noqa: E402
from privacy_client import PrivacySession  # noqa: E402



def _token(uid: int) -> str:
    return "h." + base64.urlsafe_b64encode(json.dumps({"uid": uid}).encode()).decode().rstrip("=") + ".sig"


TOKEN = _token(4242)
AVATAR = "https://image.privacy.com.br/w64/eyJidWNrZXQiOiJiIiwia2V5IjoiYXZhdGFyIn0="
CHAT = "https://service.privacy.com.br/media/image/chat/view/{id}?roomId=r1&messageId=m1"


class _Resp:
    def __init__(self, status: int, body: bytes = b"", headers: dict | None = None):
        self.status_code = status
        self._body = body
        self.headers = {"Content-Type": "image/webp", "Content-Length": str(len(body)), **(headers or {})}

    def iter_content(self, chunk_size=65536):
        yield self._body

    def close(self):
        pass


class _Wire:
    def __init__(self, routes: dict[str, _Resp]):
        self.routes = routes
        self.calls: list[dict] = []

    def get(self, url, **kw):
        self.calls.append({"url": url, **kw})
        return self.routes.get(url) or _Resp(404)


def _fetch(u: str, routes: dict[str, _Resp], *, client_cls=privacy_backend.Shim, uid=4242, fresh=True, prep=None,
           extra: str = "", headers: dict | None = None):
    if fresh:
        shutil.rmtree(_TMP, ignore_errors=True)
    wire = _Wire(routes)
    client = client_cls(PrivacySession({"token": _token(uid)}), http=wire, check_send_route=lambda: None)
    if prep is not None:
        prep(client)
    saved = server._get_client
    server._get_client = lambda *a, **k: client
    try:
        tc = TestClient(server.app)
        resps = [tc.get(f"/img?u={quote(u, safe='')}{extra}", headers={"x-account-id": str(uid), **(headers or {})})
                 for _ in range(2)]
    finally:
        server._get_client = saved
    return resps, wire


def _auth(call: dict) -> str | None:
    return (call.get("headers") or {}).get("Authorization")


def _cached_files() -> list[Path]:
    return list((_TMP / "cache").rglob("*.bin"))


def case_avatar_on_image_host_is_200_without_bearer():
    (first, _), wire = _fetch(AVATAR, {AVATAR: _Resp(200, b"webp-avatar")})
    assert first.status_code == 200 and first.content == b"webp-avatar", (first.status_code, first.text)
    (call,) = wire.calls
    assert _auth(call) is None, "the Bearer goes to the API host only"


def case_chat_image_on_service_host_sends_bearer():
    u = CHAT.format(id="c1")
    (first, _), wire = _fetch(u, {u: _Resp(200, b"chat-bytes")})
    assert first.status_code == 200 and first.content == b"chat-bytes", (first.status_code, first.text)
    (call,) = wire.calls
    assert _auth(call) == f"Bearer {TOKEN}", call
    assert call["allow_redirects"] is False, call


def case_avatar_redirect_on_service_host_follows_to_image_host():
    u = "https://service.privacy.com.br/media/avatar/4242"
    (first, _), wire = _fetch(u, {u: _Resp(301, headers={"Location": AVATAR}), AVATAR: _Resp(200, b"av")})
    assert first.status_code == 200 and first.content == b"av", first.status_code
    assert [c["url"] for c in wire.calls] == [u, AVATAR], wire.calls
    assert _auth(wire.calls[1]) is None, "Bearer left the API host on a redirect"


def case_unlisted_hosts_are_400_before_any_fetch():
    for u in ("https://evil.example/x.webp", "https://privacy.com.br/favicon.ico",
              "https://x.privacy.com.br/a.webp", "https://image.privacy.com.br.evil.example/a.webp",
              "https://evilprivacy.com.br/a.webp"):
        (first, _), wire = _fetch(u, {u: _Resp(200, b"x")})
        assert first.status_code == 400, (u, first.status_code)
        assert wire.calls == [], (u, wire.calls)


def case_unlisted_urls_on_listed_hosts_are_400_before_any_fetch():
    for u in ("https://service.privacy.com.br/auth/identity/refresh-token",
              "https://service.privacy.com.br/profile/Users",
              "https://service.privacy.com.br/media/avatar/../../auth/identity/refresh-token",
              "https://service.privacy.com.br/media/avatar/%2e%2e/auth/identity/refresh-token",
              "http://image.privacy.com.br/w64/x", "http://service.privacy.com.br/media/avatar/4242",
              "https://image.privacy.com.br:8443/w64/x", "https://service.privacy.com.br:443/media/avatar/4242",
              "https://u:p!@image.privacy.com.br/w64/x", "https://evil.example!@service.privacy.com.br/media/avatar/1"):
        (first, _), wire = _fetch(u, {u: _Resp(200, b"x")})
        assert first.status_code == 400, (u, first.status_code)
        assert wire.calls == [], (u, wire.calls)


def case_redirect_to_unlisted_host_is_refused_and_bearer_never_sent_there():
    for target in ("https://evil.example/steal", "https://x.privacy.com.br/a", "https://privacy.com.br/a",
                   "http://service.privacy.com.br/media/image/chat/view/c9", "http://image.privacy.com.br/w64/x",
                   "/auth/identity/refresh-token", "https://image.privacy.com.br:8443/w64/x",
                   "https://u:p!@image.privacy.com.br/w64/x"):
        u = CHAT.format(id="c2")
        (first, _), wire = _fetch(u, {u: _Resp(302, headers={"Location": target}), target: _Resp(200, b"x")})
        assert first.status_code == 502, (target, first.status_code)
        assert [c["url"] for c in wire.calls] == [u, u], (target, wire.calls)
        assert _cached_files() == [], target


def case_public_host_redirect_to_service_host_is_502_without_bearer():
    target = "https://service.privacy.com.br/media/image/chat/view/c3?roomId=r1&messageId=m1"
    for start in (AVATAR, "https://cdn.privacy.com.br/static/a.png"):
        (first, _), wire = _fetch(start, {start: _Resp(302, headers={"Location": target}), target: _Resp(200, b"x")})
        assert first.status_code == 502, (start, first.status_code)
        assert [c["url"] for c in wire.calls] == [start, start], (start, wire.calls)
        assert _cached_files() == [], start


def case_more_than_three_redirects_is_502():
    hops = [f"https://service.privacy.com.br/media/avatar/{n}" for n in range(6)]
    routes = {a: _Resp(302, headers={"Location": b}) for a, b in zip(hops, hops[1:])}
    (first, _), wire = _fetch(hops[0], routes)
    assert first.status_code == 502, first.status_code
    assert [c["url"] for c in wire.calls] == hops[:4] * 2, [c["url"] for c in wire.calls]


def case_token_refresh_is_checked_before_a_media_fetch():
    order: list[str] = []

    def prep(client):
        client.refresh_if_due = lambda: order.append("refresh")
        get = client.http.get
        client.http.get = lambda url, **kw: (order.append("get"), get(url, **kw))[1]

    u = CHAT.format(id="fresh")
    (first, _), _wire = _fetch(u, {u: _Resp(200, b"b")}, prep=prep)
    assert first.status_code == 200 and order == ["refresh", "get"], (first.status_code, order)


def case_service_host_cache_is_per_account():
    u = CHAT.format(id="mine")
    (a1, a2), wire_a = _fetch(u, {u: _Resp(200, b"a-bytes")}, uid=4242)
    assert a1.headers["X-Img-Cache"] == "MISS" and a2.headers["X-Img-Cache"] == "HIT"
    (b1, _), wire_b = _fetch(u, {u: _Resp(200, b"b-bytes")}, uid=777, fresh=False)
    assert b1.headers["X-Img-Cache"] == "MISS" and b1.content == b"b-bytes", (b1.headers, b1.content)
    (call,) = wire_b.calls
    assert _auth(call) == f"Bearer {_token(777)}", call


def case_service_host_cache_key_includes_the_query():
    a = "https://service.privacy.com.br/media/image/chat/view/same?roomId=r1&messageId=m1"
    b = "https://service.privacy.com.br/media/image/chat/view/same?messageId=m2&roomId=r2"
    (a1, _), _ = _fetch(a, {a: _Resp(200, b"a")})
    (b1, b2), wire_b = _fetch(b, {b: _Resp(200, b"b")}, fresh=False)
    assert a1.headers["X-Img-Cache"] == "MISS" and b1.headers["X-Img-Cache"] == "MISS", (a1.headers, b1.headers)
    assert b1.content == b"b" and b2.headers["X-Img-Cache"] == "HIT" and len(wire_b.calls) == 1
    dup = "https://service.privacy.com.br/media/image/chat/view/same?roomId=r1&roomId=r2"
    rev = "https://service.privacy.com.br/media/image/chat/view/same?roomId=r2&roomId=r1"
    (d1, _), _ = _fetch(dup, {dup: _Resp(200, b"d")}, fresh=False)
    (e1, _), wire_e = _fetch(rev, {rev: _Resp(200, b"e")}, fresh=False)
    assert d1.headers["X-Img-Cache"] == e1.headers["X-Img-Cache"] == "MISS", (d1.headers, e1.headers)
    assert e1.content == b"e" and len(wire_e.calls) == 1


def case_service_host_responses_are_never_browser_cached():
    u = CHAT.format(id="nostore")
    (miss, hit), _ = _fetch(u, {u: _Resp(200, b"bytes")})
    v = CHAT.format(id="clip")
    (clip, _), _ = _fetch(v, {v: _Resp(200, b"clip-bytes")}, headers={"Range": "bytes=0-"})
    assert (miss.headers["X-Img-Cache"], hit.headers["X-Img-Cache"], clip.headers["X-Img-Cache"]) == (
        "MISS", "HIT", "FILLED"), (miss.headers, hit.headers, clip.headers)
    for r in (miss, hit, clip):
        assert r.headers["Cache-Control"] == "private, no-store", r.headers
    (pub, pub_hit), _ = _fetch(AVATAR, {AVATAR: _Resp(200, b"av")})
    assert pub.headers["Cache-Control"] == pub_hit.headers["Cache-Control"] == img_api._CACHE_CONTROL


def case_expired_signed_url_shape_403_passes_through_without_resign():
    u = CHAT.format(id="expired")
    resigns: list = []
    saved = cdn_resign.resign

    async def resign(*a, **k):
        resigns.append(a)
        return None

    cdn_resign.resign = resign
    try:
        (first, second), wire = _fetch(u, {u: _Resp(403, b"{}")}, extra="&media_id=5")
    finally:
        cdn_resign.resign = saved
    assert first.status_code == second.status_code == 403, (first.status_code, second.status_code)
    assert resigns == [] and len(wire.calls) == 2 and _cached_files() == [], (resigns, wire.calls)


def case_image_host_cache_is_shared():
    (a1, _), _ = _fetch(AVATAR, {AVATAR: _Resp(200, b"av")}, uid=4242)
    (b1, _), wire_b = _fetch(AVATAR, {AVATAR: _Resp(200, b"av")}, uid=777, fresh=False)
    assert a1.headers["X-Img-Cache"] == "MISS" and b1.headers["X-Img-Cache"] == "HIT" and wire_b.calls == []


def case_dead_token_401_is_non_2xx_and_not_cached():
    u = CHAT.format(id="dead")
    (first, second), wire = _fetch(u, {u: _Resp(401, b'{"code":401}', {"Content-Type": "application/json"})})
    assert first.status_code == 401 and second.status_code == 401, (first.status_code, second.status_code)
    assert len(wire.calls) == 2, "a 401 must not be cached"
    assert _cached_files() == []


def case_cold_cache_miss_then_hit():
    u = CHAT.format(id="cold")
    (first, second), wire = _fetch(u, {u: _Resp(200, b"cold-bytes")})
    assert first.headers["X-Img-Cache"] == "MISS" and second.headers["X-Img-Cache"] == "HIT", (
        first.headers.get("X-Img-Cache"), second.headers.get("X-Img-Cache"))
    assert second.content == b"cold-bytes"
    assert len(wire.calls) == 1, wire.calls


def case_non_privacy_account_cannot_fetch_privacy_hosts():
    class _NotPrivacy:
        def __init__(self, _session, *, http, check_send_route):
            self.http, self.timeout_s, self.account_id = http, 30, "4242"

    for u in (AVATAR, CHAT.format(id="c1")):
        (first, _), wire = _fetch(u, {u: _Resp(200, b"x")}, client_cls=_NotPrivacy)
        assert first.status_code == 400 and wire.calls == [], (u, first.status_code, wire.calls)


def case_non_privacy_account_gets_no_warm_privacy_bytes():
    class _NotPrivacy:
        def __init__(self, _session, *, http, check_send_route):
            self.http, self.timeout_s, self.account_id = http, 30, "4242"

    u = CHAT.format(id="warm")
    _fetch(u, {u: _Resp(200, b"secret")})
    (first, _), _wire = _fetch(u, {}, client_cls=_NotPrivacy, fresh=False)
    assert first.status_code == 400, first.status_code


_harness.run()
