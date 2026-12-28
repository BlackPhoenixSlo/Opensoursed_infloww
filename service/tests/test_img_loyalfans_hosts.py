#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import atexit  # noqa: E402
import contextlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from email.message import Message  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from urllib.parse import quote  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"img_loyalfans_test_{uuid.uuid4().hex}"
os.environ["IMG_CACHE_DIR"] = str(_TMP / "cache")
os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)

from test_loyalfans_backend import AID, OTHER, TOKEN, UA, _linked, _patched, _world  # noqa: E402

import requests  # noqa: E402
from requests.adapters import BaseAdapter  # noqa: E402
from test_loyalfans_client import Raw  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import admission  # noqa: E402
import accounts  # noqa: E402
import cdn_resign  # noqa: E402
import img_api  # noqa: E402
import loyalfans_backend as backend  # noqa: E402
import platforms  # noqa: E402
import proxies  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, UserAccount  # noqa: E402

AVATAR = "https://public-cdn2.loyalfans.com/synthetic/avatar/medium.jpg"
CHAT = "https://lcm-cdn2.loyalfans.com/synthetic/chat/one.jpg"
SIGNED = CHAT + "?Expires=1&Signature=sig-one&Key-Pair-Id=K1"
RESIGNED = CHAT + "?Expires=2&Signature=sig-two&Key-Pair-Id=K2"
FOREIGN = ("https://cdn2.onlyfans.com/files/a/one.jpg", "https://static2.onlyfans.com/theme/one.jpg",
           "https://public.onlyfans.com/files/a/one.jpg", "https://cdn3.fansly.com/1/one.jpg",
           "https://media.fanvue.com/one.jpg", "https://image.privacy.com.br/w64/one",
           "https://service.privacy.com.br/media/avatar/4242")
PROXY = "http://synthetic-proxy.example:8080"


class Cdn(BaseAdapter):
    def __init__(self, routes: dict) -> None:
        super().__init__()
        self.routes, self.seen, self.answers = routes, [], []

    def send(self, request, **kw):
        self.seen.append((request, kw))
        answer = self.routes.get(request.url, (404, b"", {}))
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        status, body, headers = answer
        response = requests.Response()
        response.status_code, response.raw = status, body if isinstance(body, Raw) else Raw(body)
        if "Set-Cookie" in headers:
            planted = Message()
            planted["Set-Cookie"] = headers["Set-Cookie"]
            response.raw._original_response = SimpleNamespace(msg=planted)
        response.request, response.url = request, request.url
        response.headers.update({"Content-Type": "image/jpeg", "Content-Length": str(len(response.raw.getvalue())), **headers})
        self.answers.append(response)
        return response

    def close(self) -> None:
        pass

    def urls(self) -> list[str]:
        return [r.url for r, _ in self.seen]


def _ok(body: bytes = b"jpeg"):
    return 200, body, {}


def _to(location: str, **headers: str):
    return 302, b"", {"Location": location, **headers}


@contextlib.contextmanager
def _cdn(routes: dict):
    shutil.rmtree(_TMP, ignore_errors=True)
    cdn, real = Cdn(routes), requests.Session

    def session():
        http = real()
        http.mount("https://", cdn)
        http.mount("http://", cdn)
        return http

    with _world(), _patched(requests, Session=session), \
            _patched(proxies, provider_client_proxy=lambda *_a: {"proxies": {"https": PROXY}}):
        _linked()
        _linked(OTHER)
        yield cdn


def _get(u: str, aid: str = AID, *, http=None, params: dict | None = None, headers: dict | None = None):
    http = http or _harness.make_client()
    return http.get("/img", params={"u": u, **(params or {})}, headers={"x-account-id": aid, **(headers or {})})


def _cached_files() -> list[Path]:
    return list((_TMP / "cache").rglob("*.bin"))


def case_both_proved_hosts_load_through_the_accounts_own_proxy():
    for u in (AVATAR, SIGNED):
        with _cdn({u: _ok()}) as cdn:
            r = _get(u)
            assert (r.status_code, r.content) == (200, b"jpeg"), (u, r.status_code, r.text)
            ((_, kw),) = cdn.seen
            assert kw["proxies"]["https"] == PROXY, kw


def case_no_login_leaves_with_a_picture_request():
    hop = "https://lcm-cdn2.loyalfans.com/synthetic/moved.jpg"
    for u in (AVATAR, SIGNED):
        with _cdn({u: _to(hop, **{"Set-Cookie": "sid=planted; Path=/; Domain=loyalfans.com"}), hop: _ok()}) as cdn:
            assert _get(u, headers={"Cookie": "relay=planted", "Authorization": "Bearer planted"}).status_code == 200
            assert cdn.urls() == [u, hop], cdn.urls()
            for request, _ in cdn.seen:
                assert dict(request.headers) == {"User-Agent": UA}, dict(request.headers)
                assert TOKEN not in request.url and request.body is None


def case_look_alike_urls_are_400_before_any_request():
    for good in ("public-cdn2.loyalfans.com", "lcm-cdn2.loyalfans.com"):
        for u in (f"https://x.{good}/a.jpg", f"https://{good}.evil.example/a.jpg", f"https://evil{good}/a.jpg",
                  f"https://{good}:443/a.jpg", f"https://{good}:8443/a.jpg", f"https://{good}:/a.jpg",
                  f"http://{good}/a.jpg", f"https://user@{good}/a.jpg", f"https://u:p@{good}/a.jpg",
                  f"https://{good}@evil.example/a.jpg", f"https://{good}\\@evil.example/a.jpg",
                  f"https://{good.upper()}/a.jpg", f"https://{good}./a.jpg",
                  f" https://{good}/a.jpg", f"https://{good}/a.jpg\n", f"https://{good}\t/a.jpg",
                  f"https://{good[:4]}\r\n{good[4:]}/a.jpg", f"\x01https://{good}/a.jpg", f"https://{good}/a\x7f.jpg"):
            with _cdn({}) as cdn:
                r = _get(u)
                assert (r.status_code, cdn.urls()) == (400, []), (u, r.status_code, cdn.urls())


def case_other_loyalfans_hosts_and_local_addresses_are_400():
    for u in ("https://cdn2.loyalfans.com/a.jpg", "https://www.loyalfans.com/api/v1/user", "https://loyalfans.com/a.jpg",
              "https://localhost/a.jpg", "https://127.0.0.1/a.jpg", "https://[::1]/a.jpg"):
        with _cdn({}) as cdn:
            r = _get(u)
            assert (r.status_code, cdn.urls()) == (400, []), (u, r.status_code, cdn.urls())


def case_accounts_of_every_other_platform_are_refused_these_hosts():
    shims = [server.OFClient, *(b.Shim for b in platforms.backends() if b is not backend)]
    assert len(shims) >= 4, shims
    for shim in shims:
        for u in (AVATAR, SIGNED):
            with _cdn({u: _ok()}) as cdn:
                assert _get(u).status_code == 200
                client = object.__new__(shim)
                with _patched(server, _get_client=lambda *_a, _c=client, **_k: _c):
                    r = _get(u)
                assert (r.status_code, len(cdn.seen)) == (400, 1), (shim, u, r.status_code)


def case_a_loyalfans_account_is_refused_every_other_platforms_host():
    class Direct:
        def get(self, url, **_k):
            raise AssertionError(f"fetched {url}")

    owner = _signed_in("agency_b_owner")
    for u in FOREIGN:
        with _cdn({u: _ok()}) as cdn, _patched(img_api, _DIRECT_HTTP=Direct()):
            for account in (None, AID):
                img_api._img_cache_write(u, "image/jpeg", b"warm", account)
            assert _cached_files(), u
            assert _get(u, http=owner).status_code == 400, u
            if not img_api._DIRECT_CDN_HOST.fullmatch(u.split("/")[2]):
                assert accounts.set_active_account_id(AID)
                assert owner.get("/img", params={"u": u}).status_code == 400, u
                assert _harness.make_client().get("/img", params={"u": u}).status_code == 400, u
            by_header = _get(u)
            by_query = _harness.make_client().get("/img", params={"u": u, "account_id": AID})
            assert (by_header.status_code, by_query.status_code, cdn.urls()) == (400, 400, []), (
                u, by_header.status_code, by_header.text, by_query.status_code, cdn.urls())


def case_a_redirect_is_checked_by_the_same_rule():
    for target in ("https://evil.example/a.jpg", "//evil.example/a.jpg", "https://localhost/a.jpg",
                   "https://127.0.0.1/a.jpg", "https://169.254.169.254/latest", "https://[::1]/a.jpg",
                   "http://lcm-cdn2.loyalfans.com/a.jpg", "https://lcm-cdn2.loyalfans.com:8443/a.jpg",
                   "https://lcm-cdn2.loyalfans.com/a.jpg".replace("://", "://u@"), "https://cdn2.onlyfans.com/a.jpg",
                   "https://www.loyalfans.com/api/v1/user"):
        for u in (AVATAR, SIGNED):
            with _cdn({u: _to(target)}) as cdn:
                r = _get(u)
                assert (r.status_code, cdn.urls(), _cached_files()) == (502, [u], []), (target, r.status_code, cdn.urls())


def case_a_relative_redirect_on_a_proved_host_is_followed():
    with _cdn({SIGNED: _to("/synthetic/moved.jpg"),
               "https://lcm-cdn2.loyalfans.com/synthetic/moved.jpg": _ok(b"moved")}):
        r = _get(SIGNED)
        assert (r.status_code, r.content) == (200, b"moved"), (r.status_code, r.text)


def case_three_redirects_are_followed_and_a_fourth_is_refused():
    hops = [f"https://lcm-cdn2.loyalfans.com/synthetic/hop{n}.jpg" for n in range(6)]
    chain = {a: _to(b) for a, b in zip(hops, hops[1:])}
    with _cdn({**chain, hops[3]: _ok()}) as cdn:
        assert _get(hops[0]).status_code == 200 and cdn.urls() == hops[:4], cdn.urls()
    with _cdn(chain) as cdn:
        r = _get(hops[0])
        assert (r.status_code, cdn.urls()) == (502, hops[:4]), (r.status_code, cdn.urls())


def case_a_redirect_to_nowhere_shows_no_picture():
    with _cdn({SIGNED: _to("")}) as cdn:
        assert (_get(SIGNED).status_code, set(cdn.urls()), _cached_files()) == (502, {SIGNED}, []), cdn.urls()
        assert len(cdn.seen) == backend.MAX_MEDIA_REDIRECTS + 1, cdn.urls()
    with _cdn({SIGNED: (302, b"", {})}) as cdn:
        r = _get(SIGNED)
        assert (r.status_code, r.headers.get("location"), len(cdn.seen), _cached_files()) == (302, None, 1, []), r.headers


def case_an_answer_that_is_no_picture_is_neither_shown_nor_kept():
    for kind in ("text/html", "text/html; charset=utf-8", "image/svg+xml", "IMAGE/SVG+XML", "application/json", ""):
        for status, headers in ((200, {}), (206, {"Range": "bytes=0-1"})):
            with _cdn({SIGNED: (status, b"<script>", {"Content-Type": kind})}) as cdn:
                r = _get(SIGNED, headers=headers)
                assert (r.status_code, b"<script>" in r.content, _cached_files()) == (502, False, []), (kind, r.text)
                assert cdn.answers and all(a.raw.closed for a in cdn.answers), kind
    part = (206, b"01", {"Content-Range": "bytes 0-1/10"})
    with _cdn({SIGNED: lambda q: part if "Range" in q.headers else (
            200, b"<script>00", {"Content-Type": "text/html"})}) as cdn:
        r = _get(SIGNED, headers={"Range": "bytes=0-1"})
        assert (r.status_code, len(cdn.seen), _cached_files()) == (502, 2, []), (r.status_code, r.text)
        assert all(a.raw.closed for a in cdn.answers)
    for kind in ("image/jpeg", "image/png", "image/webp", "video/mp4", "binary/octet-stream"):
        with _cdn({SIGNED: (200, b"jpeg", {"Content-Type": kind})}):
            assert _get(SIGNED).status_code == 200, kind


def case_nobody_signed_in_gets_no_picture():
    for u in (AVATAR, SIGNED):
        with _cdn({u: _ok()}) as cdn:
            assert _get(u).status_code == 200
            os.environ.pop("ALLOW_ANONYMOUS_ADMIN")
            try:
                r = _get(u)
            finally:
                os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
            assert (r.status_code, b"jpeg" in r.content, len(cdn.seen)) == (401, False, 1), (u, r.status_code)


def case_by_hash_never_hands_out_a_loyalfans_picture():
    for u in (AVATAR, SIGNED):
        for headers in ({}, {"Accept": "image/webp"}):
            with _cdn({u: _ok()}), _patched(img_api, _img_hash_map={}):
                r = _get(u, params={"w": 200}, headers=headers)
                assert r.status_code == 200 and "x-img-hash" not in r.headers, r.headers
                by_hash = _harness.make_client().get(
                    f"/img/by-hash/{img_api._img_stable_hash(AID, u)}", headers={"x-account-id": OTHER})
                assert (by_hash.status_code, img_api._img_hash_map) == (404, {}), (u, by_hash.status_code)


class _Broken(Raw):
    def read(self, *_a, **_k):
        raise OSError(f"synthetic break {SIGNED}")


@contextlib.contextmanager
def _logged():
    lines: list[str] = []
    handler = logging.Handler()
    handler.setFormatter(logging.Formatter())
    handler.emit = lambda record: lines.append(handler.format(record))
    relay = logging.getLogger("of-relay")
    relay.addHandler(handler)
    try:
        with _patched(server._api_log_queue, put_nowait=lines.append):
            yield lines
    finally:
        relay.removeHandler(handler)


def _no_link(lines: list[str]) -> None:
    for line in lines:
        assert not any(s in line for s in ("sig-one", "synthetic/chat", "synthetic%2Fchat", "Expires")), line


def case_no_log_line_carries_a_picture_link():
    def full_disk(*_a, **_k):
        raise OSError(f"synthetic full disk {SIGNED}")

    labels: list[str] = []

    async def refuse(label=""):
        labels.append(label)
        return False

    with _cdn({SIGNED: _ok()}), _logged() as lines:
        assert _get(SIGNED).status_code == 200
        assert any(" /img" in line or "/img\n" in line for line in lines), lines
        _no_link(lines)
    with _cdn({SIGNED: _ok()}), _logged() as lines, _patched(img_api, _img_cache_write=full_disk):
        _get(SIGNED)
        assert any("img cache write failed" in line for line in lines), lines
        _no_link(lines)
    with _cdn({SIGNED: (200, _Broken(b"jpeg"), {})}), _logged() as lines:
        with contextlib.suppress(Exception):
            _get(SIGNED)
        assert any("mid-flight" in line for line in lines), lines
        _no_link(lines)
    with _cdn({SIGNED: _ok()}), _logged() as lines, _patched(
            admission, IMG_FETCH=SimpleNamespace(enter_async=refuse, name="img")):
        assert _get(SIGNED).status_code == 503 and labels, labels
        _no_link(lines + labels)


def case_request_logs_drop_only_the_link_of_a_loyalfans_picture():
    for link in (quote(SIGNED, safe=""), SIGNED):
        assert server.redact_url(f"https://relay.example/img?w=200&u={link}") == "https://relay.example/img"
        assert server.redact_url(f"/img?u={link}") == "/img"
        scope = {"path": "/img", "query_string": f"u={link}".encode()}
        assert server._redact_arg(scope) == {"path": "/img", "query_string": b""}
    split = "/img?u=" + quote(SIGNED.replace("lcm-", "lcm\t-"), safe="")
    assert server.redact_url(split) == "/img"
    other = "/img?u=" + quote("https://cdn2.onlyfans.com/files/a/one.jpg?Tag=2", safe="")
    assert server.redact_url(other) == other


def case_a_new_signature_is_a_cache_hit():
    with _cdn({SIGNED: _ok(b"one"), RESIGNED: _ok(b"two")}) as cdn:
        first, second = _get(SIGNED), _get(RESIGNED)
        assert (first.headers["x-img-cache"], second.headers["x-img-cache"]) == ("MISS", "HIT")
        assert second.content == b"one" and cdn.urls() == [SIGNED], cdn.urls()


def case_a_second_account_never_gets_the_first_ones_picture():
    for u in (AVATAR, SIGNED):
        bodies = [b"first", b"second"]
        with _cdn({u: lambda _r, _b=bodies: _ok(_b.pop(0))}) as cdn:
            first, second = _get(u), _get(u, OTHER)
            assert (first.content, second.content) == (b"first", b"second"), (u, first.content, second.content)
            assert second.headers["x-img-cache"] == "MISS" and len(cdn.seen) == 2, (u, second.headers)
            assert _get(u).content == b"first" and len(cdn.seen) == 2, u


def _signed_in(name: str):
    ids = fx.seed_two_agencies()

    async def own():
        async with get_session() as s:
            if await s.get(Account, AID) is None:
                s.add(Account(id=AID, nickname="synthetic", color="#aaaaaa"))
        async with get_session() as s:
            if await s.get(UserAccount, (ids["agency_b_owner"], AID)) is None:
                s.add(UserAccount(user_id=ids["agency_b_owner"], account_id=AID))

    asyncio.run(own())
    return fx.login_owner(name)


def case_another_agency_is_403_before_the_cache_is_read():
    owner, stranger = _signed_in("agency_b_owner"), fx.login_owner("agency_a_owner")
    for u in (AVATAR, SIGNED):
        with _cdn({u: _ok()}) as cdn:
            mine = _get(u, http=owner)
            assert mine.status_code == 200 and len(_cached_files()) == 1, (mine.status_code, mine.text)
            reads: list = []
            with _patched(img_api, _serve_if_cached=lambda *a, **_k: reads.append(a)):
                r = _get(u, http=stranger)
            assert (r.status_code, reads, len(cdn.seen)) == (403, [], 1), (r.status_code, reads, r.text)


def case_an_expired_link_keeps_its_status_and_is_neither_cached_nor_signed_again():
    signed_again: list = []

    async def resign(*a, **_k):
        signed_again.append(a)

    for status in (403, 404, 410):
        with _cdn({SIGNED: (status, b"<Error/>", {})}) as cdn, _patched(cdn_resign, resign=resign):
            got = [_get(SIGNED, params={"media_id": 5}).status_code for _ in range(2)]
            assert (got, len(cdn.seen), _cached_files(), signed_again) == ([status] * 2, 2, [], []), (got, cdn.urls())


def case_a_range_request_reaches_the_site_and_the_whole_picture_is_kept():
    body = b"0123456789"

    def answer(request):
        if "Range" in request.headers:
            return 206, body[:2], {"Content-Range": f"bytes 0-1/{len(body)}"}
        return _ok(body)

    with _cdn({SIGNED: answer}) as cdn:
        r = _get(SIGNED, headers={"Range": "bytes=0-1"})
        assert (r.status_code, r.content, r.headers["content-range"]) == (206, b"01", "bytes 0-1/10"), r.headers
        assert [q.headers.get("Range") for q, _ in cdn.seen] == ["bytes=0-1", None], cdn.seen
        assert all(set(q.headers) <= {"User-Agent", "Range"} for q, _ in cdn.seen)
        later = _get(RESIGNED, headers={"Range": "bytes=2-4"})
        assert (later.status_code, later.content, len(cdn.seen)) == (206, b"234", 2), (later.status_code, later.content)


def case_a_failed_fetch_never_repeats_the_link_or_the_proxy():
    broken = requests.exceptions.ProxyError(f"{PROXY} {SIGNED} planted")
    with _cdn({SIGNED: broken}):
        r = _get(SIGNED)
        assert r.status_code == 502, (r.status_code, r.text)
        assert not any(s in r.text for s in ("synthetic-proxy", "sig-one", "planted")), r.text


_harness.run()
