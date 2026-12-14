#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import gzip  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import struct  # noqa: E402
import time  # noqa: E402
import tracemalloc  # noqa: E402
import zlib  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import leak_tracker  # noqa: E402
import leak_tracker_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, LeakWatch, UserAccount  # noqa: E402

from test_leak_tracker_api import (  # noqa: E402
    CHATTER_A, CREATOR, EMP_A, ERR_401, FANSLY, IDS, KEY_1, MIA_W, OWNER_A, ROWAN_W, SCOPED, SECOND, TRACKER, _connect, _golden, _live,
    _setup, _tracker, _watches,
)
from test_leak_tracker_leaks import CREATOR_LEAKS, LEAKS, MIA_LEAKS, TEAM_LEADER, _all, _drill, _enrol_two, _gets  # noqa: E402


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00")) + chunk(b"IEND", b""))


PNG = _png()
PREVIEW_ONLY = _golden("leaks_preview_only")
MEDIA = next(x for x in CREATOR_LEAKS["response"]["leaks"] if x["preview"])
LEAK_ID = MEDIA["leak_id"]
UPSTREAM = f"/v1/creators/{MIA_W}/leaks/{LEAK_ID}/thumb"
THUMB = {"method": "GET", "path": UPSTREAM, "status": 200, "raw": PNG, "headers": {"content-type": "image/png"}}
CLOSED = ("private, no-store", "nosniff")


@contextmanager
def _previews(value: str | None):
    saved = os.environ.get("LEAK_TRACKER_PREVIEWS")
    if value is None:
        os.environ.pop("LEAK_TRACKER_PREVIEWS", None)
    else:
        os.environ["LEAK_TRACKER_PREVIEWS"] = value
    try:
        yield
    finally:
        if saved is None:
            os.environ.pop("LEAK_TRACKER_PREVIEWS", None)
        else:
            os.environ["LEAK_TRACKER_PREVIEWS"] = saved


def _thumb(account: str = CREATOR, leak_id: str = LEAK_ID, client=OWNER_A, params: dict | None = None):
    return client.get(f"/admin/leaks/watches/{account}/leaks/{leak_id}/thumb", params=params)


def _closed(r) -> tuple[str | None, str | None]:
    return r.headers.get("cache-control"), r.headers.get("x-content-type-options")


def _thumbs(t) -> list:
    return [c for c in t.calls if c.url.path.endswith("/thumb")]


def _no_streams() -> None:
    assert sum(leak_tracker_api._thumbs.values()) == 0, leak_tracker_api._thumbs


def case_switch_unset_streams_the_thumb_and_off_hides_it_with_no_call():
    for value in (None, ""):
        _connect()
        with _tracker() as t, _live({}), _previews(value):
            _enrol_two(t)
            t.routes[UPSTREAM] = THUMB
            r = _thumb()
            assert (r.status_code, r.headers["content-type"], r.content) == (200, "image/png", PNG), (value, r.text)
            assert _closed(r) == CLOSED, r.headers
            assert len(_thumbs(t)) == 1
            assert _setup()["previews"] is True
    for value in ("0", "off", "false"):
        _connect()
        with _tracker() as t, _live({}), _previews(value):
            _enrol_two(t)
            t.routes[UPSTREAM] = THUMB
            t.routes[MIA_LEAKS] = CREATOR_LEAKS
            t.routes["/v1/leaks"] = {**LEAKS, "path": "/v1/leaks"}
            r = _thumb()
            strip = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
            drill = _drill().json()
            listed = _all()
            setup = _setup()
            assert not _thumbs(t), value
        assert (r.status_code, r.json(), _closed(r)) == (404, {"detail": "Not Found"}, CLOSED), r.text
        assert setup["previews"] is False, setup
        assert (strip.status_code, strip.json()) == (404, {"detail": "Not Found"}), strip.text
        assert drill["leaks"] and all(x["preview"] is None for x in drill["leaks"]), drill["leaks"]
        assert listed["leaks"] and all(x["preview"] is None for x in listed["leaks"]), listed["leaks"]


def case_the_drill_in_passes_the_preview_through_with_the_switch_on():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[MIA_LEAKS] = CREATOR_LEAKS
        body = _drill().json()
    assert [x["preview"] for x in body["leaks"]] == [x["preview"] for x in CREATOR_LEAKS["response"]["leaks"]], body
    assert next(x for x in body["leaks"] if x["leak_id"] == LEAK_ID)["preview"] == MEDIA["preview"]


def case_non_string_page_kinds_are_dropped_without_dropping_leaks():
    rows = [{**x, "page_kind": bad} for x, bad in zip(CREATOR_LEAKS["response"]["leaks"], ([], {}))]
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[MIA_LEAKS] = {**CREATOR_LEAKS, "response": {**CREATOR_LEAKS["response"], "leaks": rows}}
        response = _drill()
    assert response.status_code == 200, response.text
    assert [x["page_kind"] for x in response.json()["leaks"]] == [None, None]


def case_supported_page_kinds_pass_through():
    kinds = ("search", "numbered", "profile", "listing")
    base = CREATOR_LEAKS["response"]["leaks"][0]
    rows = [{**base, "leak_id": f"{base['leak_id']}_{k}", "page_kind": k} for k in kinds]
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[MIA_LEAKS] = {**CREATOR_LEAKS, "response": {**CREATOR_LEAKS["response"], "leaks": rows}}
        response = _drill()
    assert response.status_code == 200, response.text
    assert [x["page_kind"] for x in response.json()["leaks"]] == list(kinds)


def case_a_leak_site_image_passes_as_vertical_site_and_unknown_verticals_drop():
    site = {"vertical": "site", "seen_at": "2026-11-30T00:00:00Z"}
    rows = [{**x, "preview": site if i == 0 else {"vertical": "gifs", "seen_at": "2026-11-30T00:00:00Z"} if i == 1 else x["preview"]}
            for i, x in enumerate(CREATOR_LEAKS["response"]["leaks"])]
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[MIA_LEAKS] = {**CREATOR_LEAKS, "response": {**CREATOR_LEAKS["response"], "leaks": rows}}
        got = [x["preview"] for x in _drill().json()["leaks"]]
        with _previews("off"):
            off = [x["preview"] for x in _drill().json()["leaks"]]
    assert got[:2] == [site, None], got
    assert off == [None] * len(rows), off


def case_the_google_view_reads_preview_only_pages_with_no_detail_calls():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes["/v1/leaks"] = {**PREVIEW_ONLY, "path": "/v1/leaks",
                                 "response": {**PREVIEW_ONLY["response"], "next_cursor": "c2"}}
        calls = len(t.calls)
        first = OWNER_A.get(f"/admin/leaks/watches/{CREATOR}", params={"preview": 1})
        second = OWNER_A.get(f"/admin/leaks/watches/{CREATOR}", params={"preview": 1, "cursor": "c2"})
        urls = [str(c.url) for c in t.calls[calls:]]
    assert first.status_code == 200 and second.status_code == 200, (first.text, second.text)
    q1, q2 = (httpx.URL(u).params for u in urls)
    assert [httpx.URL(u).path for u in urls] == ["/v1/leaks", "/v1/leaks"], urls
    assert (q1.get_list("watch_id"), q1.get("preview_only"), q1.get("limit"), q1.get("cursor")) == ([MIA_W], "1", "100", None)
    assert (q2.get("preview_only"), q2.get("cursor")) == ("1", "c2"), q2
    body = first.json()
    (leak,) = body["leaks"]
    assert (leak["leak_id"], leak["preview"], body["next_cursor"]) == (LEAK_ID, MEDIA["preview"], "c2")
    assert "events" not in leak and "watch_id" not in leak and body["lanes"] is None and body["offer"] is None, body
    with _tracker() as t, _live({}), _previews("off"):
        r = OWNER_A.get(f"/admin/leaks/watches/{CREATOR}", params={"preview": 1})
        assert not t.calls
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"}), r.text


def case_scoped_google_view_omits_sibling_watch_rows():
    _connect(TEAM_LEADER)
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        own = PREVIEW_ONLY["response"]["leaks"][0]
        t.routes["/v1/leaks"] = {**PREVIEW_ONLY, "path": "/v1/leaks", "response": {
            "leaks": [own, {**own, "watch_id": ROWAN_W, "leak_id": "sibling_preview"}], "next_cursor": None,
        }}
        r = SCOPED.get(f"/admin/leaks/watches/{CREATOR}", params={"preview": 1})
    assert r.status_code == 200
    assert [row["leak_id"] for row in r.json()["leaks"]] == [LEAK_ID]


def case_a_chatter_another_agency_a_missing_grant_or_watch_gets_404_before_egress():
    _connect({**TEAM_LEADER, "assignments": {**TEAM_LEADER["assignments"], str(EMP_A): "creator"}})
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = THUMB
        calls = len(t.calls)
        refused = {
            "creator role": _thumb(client=CHATTER_A),
            "creator of another agency": _thumb(IDS["creator_b"]),
            "missing grant": _thumb(SECOND, client=SCOPED),
            "untracked": _thumb(FANSLY),
            "bad leak id": _thumb(leak_id="lk_0005..x"),
        }
        assert len(t.calls) == calls, [str(c.url) for c in t.calls[calls:]]
        assert _thumb(client=SCOPED).status_code == 200
    for label, r in refused.items():
        assert (r.status_code, _closed(r)) == (404, CLOSED), (label, r.status_code, r.text)


def case_a_caller_url_is_ignored_and_the_outbound_request_carries_only_bearer():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = THUMB
        r = _thumb(params={"u": "https://evil.example/x.png", "url": "https://evil.example/y.png"})
        (call,) = _thumbs(t)
    assert r.status_code == 200, r.text
    assert (str(call.url), call.method) == (TRACKER + UPSTREAM, "GET"), call.url
    assert call.headers["authorization"] == f"Bearer {KEY_1}"
    assert set(call.headers) <= {"host", "authorization", "accept-encoding", "connection"}, dict(call.headers)
    assert call.headers["accept-encoding"] == "identity"


def case_a_non_image_answer_is_404_and_every_status_is_no_store_nosniff():
    for label, answer in [
        ("html", {**THUMB, "raw": b"<html>hi</html>", "headers": {"content-type": "text/html"}}),
        ("svg", {**THUMB, "raw": b"<svg/>", "headers": {"content-type": "image/svg+xml"}}),
        ("no type", {**THUMB, "headers": {}}),
        ("too big", {**THUMB, "headers": {"content-type": "image/png", "content-length": str(3 * 1024 * 1024 + 1)}}),
        ("redirect", {**THUMB, "status": 302, "headers": {"location": "https://evil.example/a.png"}}),
        ("404", {**THUMB, "status": 404, "raw": b'{"error":"not_found"}', "headers": {"content-type": "application/json"}}),
        ("down", httpx.ConnectError("refused")),
    ]:
        _connect()
        with _tracker() as t, _live({}), _previews(None):
            _enrol_two(t)
            t.routes[UPSTREAM] = answer
            r = _thumb()
            assert len(_thumbs(t)) == 1, label
            _no_streams()
        assert (r.status_code, r.json(), _closed(r)) == (404, {"detail": "Not Found"}, CLOSED), (label, r.text)
    for value, ctype in (("image/jpeg", "image/jpeg"), ("image/webp; q=1", "image/webp"), ("IMAGE/GIF", "image/gif")):
        _connect()
        with _tracker() as t, _live({}), _previews(None):
            _enrol_two(t)
            t.routes[UPSTREAM] = {**THUMB, "headers": {"content-type": value}}
            r = _thumb()
        assert (r.status_code, r.headers["content-type"], _closed(r)) == (200, ctype, CLOSED), (value, r.headers)


def case_an_upstream_429_is_429_and_more_than_the_agency_cap_is_429_with_no_call():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 429, "raw": b'{"error":"rate_limited"}',
                              "headers": {"content-type": "application/json"}}
        limited = _thumb()
        t.routes[UPSTREAM] = THUMB
        served = _thumb()
        _no_streams()
        agency = IDS["agency_a_owner"]
        leak_tracker_api._thumbs[agency] = leak_tracker_api.THUMBS_MAX
        try:
            calls = len(t.calls)
            over = _thumb()
            assert len(t.calls) == calls
        finally:
            leak_tracker_api._thumbs[agency] = 0
    assert (limited.status_code, _closed(limited)) == (429, CLOSED), limited.text
    assert served.status_code == 200
    assert (over.status_code, over.json(), _closed(over)) == (429, {"detail": "Too Many Requests"}, CLOSED), over.text


def case_a_stream_with_no_length_stops_at_3_mib():
    async def endless():
        for _ in range(64):
            yield b"x" * (64 * 1024)

    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "raw": endless()}
        r = _thumb()
        _no_streams()
    assert r.status_code == 200 and "content-length" not in r.headers, r.headers
    assert len(r.content) <= leak_tracker_api.THUMB_MAX, len(r.content)


def case_the_thumb_stream_stops_at_its_deadline():
    closed = []

    class StalledThumb(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * leak_tracker_api.CHUNK
            await asyncio.Event().wait()

        async def aclose(self):
            await asyncio.sleep(0.03)
            closed.append(True)

    _connect()
    saved = leak_tracker_api.THUMB_FOR_S
    leak_tracker_api.THUMB_FOR_S = 0.25
    try:
        with _tracker() as t, _live({}), _previews(None):
            _enrol_two(t)
            t.routes[UPSTREAM] = {**THUMB, "stream": StalledThumb()}
            r = _thumb()
            _no_streams()
    finally:
        leak_tracker_api.THUMB_FOR_S = saved
    assert (r.status_code, r.content) == (200, b"x" * leak_tracker_api.CHUNK), (r.status_code, len(r.content))
    assert closed == [True]


def case_thumb_deadline_includes_response_headers():
    _connect()
    real = httpx.AsyncClient
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = THUMB

        async def delayed(request):
            await asyncio.sleep(0.15)
            return t.handler(request)

        httpx.AsyncClient = lambda **kw: real(**kw, transport=httpx.MockTransport(delayed))
        saved = leak_tracker_api.THUMB_FOR_S
        leak_tracker_api.THUMB_FOR_S = 0.05
        try:
            r = _thumb()
            _no_streams()
        finally:
            leak_tracker_api.THUMB_FOR_S = saved
    assert (r.status_code, _closed(r)) == (404, CLOSED), r.status_code


def case_a_large_compressed_410_never_expands_in_the_relay():
    cap = leak_tracker_api.THUMB_GONE_BODY_MAX
    compressed = gzip.compress(b" " * (16 * 1024 * 1024))
    assert len(compressed) > cap
    reads = []

    class Compressed410(httpx.AsyncByteStream):
        async def __aiter__(self):
            for offset in range(0, len(compressed), cap):
                reads.append(offset)
                yield compressed[offset:offset + cap]

    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 410, "stream": Compressed410(),
                              "headers": {"content-encoding": "gzip"}}
        tracemalloc.start()
        try:
            assert _thumb().status_code == 404
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert peak < 1024 * 1024, peak
        assert reads == [], reads
        assert _thumbs(t)[0].headers["accept-encoding"] == "identity"
        _no_streams()
    assert MIA_W in [w.watch_id for w in _watches()]


def case_an_identity_410_drops_the_watch_after_stream_cleanup():
    closed = []

    class Identity410(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"error":"watch_deleted"}'

        async def aclose(self):
            await asyncio.sleep(0.03)
            closed.append(True)

    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 410, "stream": Identity410(),
                              "headers": {"content-type": "application/json"}}
        assert _thumb().status_code == 404
        _no_streams()
    assert closed == [True]
    assert MIA_W not in [w.watch_id for w in _watches()]


def case_thumb_does_not_treat_an_oversized_410_as_a_deleted_watch():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 410, "stream": httpx.ByteStream(b'{"error":"watch_deleted"}' + b" " * 4096)}
        assert _thumb().status_code == 404
        _no_streams()
    assert MIA_W in [w.watch_id for w in _watches()]


def case_an_upstream_401_marks_the_key_invalid_and_a_410_drops_the_watch_both_404():
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 401, "raw": json.dumps(ERR_401["response"]).encode(),
                              "headers": {"content-type": "application/json"}}
        r = _thumb()
        key = _setup()["key"]
        calls = len(_thumbs(t))
        again = _thumb()
        assert len(_thumbs(t)) == calls, "a known-invalid key makes no call"
        _no_streams()
    assert (r.status_code, _closed(r), key, again.status_code) == (404, CLOSED, "invalid", 404), (r.text, key)
    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 410, "stream": httpx.ByteStream(b'{"error":"watch_deleted"}'),
                              "headers": {"content-type": "application/json"}}
        r = _thumb()
        _no_streams()
    assert (r.status_code, _closed(r)) == (404, CLOSED), r.text
    assert MIA_W not in [w.watch_id for w in _watches()], "a 410 drops the local watch"

    class Broken410(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"error":'
            raise httpx.ReadError("cut")

    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        t.routes[UPSTREAM] = {**THUMB, "status": 410, "stream": Broken410(), "headers": {"content-type": "application/json"}}
        r = _thumb()
        _no_streams()
    assert (r.status_code, _closed(r)) == (404, CLOSED), r.text
    assert MIA_W in [w.watch_id for w in _watches()], "an unreadable 410 keeps the watch"


ROWAN_ROW = {**PREVIEW_ONLY["response"]["leaks"][0], "watch_id": ROWAN_W, "leak_id": "rowan_preview"}


def _per_watch(t, answers: dict) -> None:
    real = t.handler

    def handler(request: httpx.Request) -> httpx.Response:
        (watch,) = request.url.params.get_list("watch_id") or [None]
        answer = answers.get(watch)
        if request.url.path != "/v1/leaks" or answer is None:
            return real(request)
        t.calls.append(request)
        if isinstance(answer, Exception):
            raise answer
        if "wait" in answer:
            return answer["wait"]()
        return httpx.Response(answer.get("status", 200), json=answer["body"])
    t.handler = handler


def _rows(*leaks) -> dict:
    return {"body": {"leaks": list(leaks), "next_cursor": None}}


def case_the_strip_reads_each_granted_watch_with_preview_only_so_every_creator_shows():
    _connect(TEAM_LEADER)
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        _per_watch(t, {MIA_W: _rows(PREVIEW_ONLY["response"]["leaks"][0]), ROWAN_W: _rows(ROWAN_ROW)})
        calls = len(t.calls)
        body = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
        owner_urls = [str(c.url) for c in t.calls[calls:]]
        scoped = SCOPED.get("/admin/leaks/all", params={"preview": 1})
        urls = _gets(t)
        paged = OWNER_A.get("/admin/leaks/all", params={"preview": 1, "cursor": "c2"})
        assert _gets(t) == urls, "preview plus cursor makes no call"
    assert paged.status_code == 422, paged.text
    assert body.status_code == 200 and scoped.status_code == 200, (body.text, scoped.text)
    qs = [httpx.URL(u).params for u in owner_urls]
    assert sorted(q.get("watch_id") for q in qs) == sorted([MIA_W, ROWAN_W]), owner_urls
    assert all((len(q.get_list("watch_id")), q.get("preview_only"), q.get("limit")) == (1, "1", "24") for q in qs), owner_urls
    assert sorted((x["leak_id"], x["account_id"]) for x in body.json()["leaks"]) == sorted(
        [(LEAK_ID, CREATOR), ("rowan_preview", SECOND)]), body.json()
    assert body.json()["next_cursor"] is None and body.json()["stale"] is False
    scoped_q = httpx.URL(urls[-1]).params
    assert (scoped_q.get_list("watch_id"), scoped_q.get("preview_only"), scoped_q.get("limit")) == ([MIA_W], "1", "24")
    (leak,) = scoped.json()["leaks"]
    assert (leak["leak_id"], leak["account_id"], leak["preview"]) == (LEAK_ID, CREATOR, MEDIA["preview"]), leak
    assert "watch_id" not in leak and scoped.json()["next_cursor"] is None


def _strip_with(answers: dict, clear: bool = True):
    _connect()
    if clear:
        leak_tracker.drop_copies(IDS["agency_a_owner"])
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        _per_watch(t, answers)
        calls = len(t.calls)
        r = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
        return r, t.calls[calls:]


def case_one_failed_creator_drops_out_of_the_strip_and_marks_it_stale():
    mia = _rows(PREVIEW_ONLY["response"]["leaks"][0])
    for broken in (httpx.ConnectError("x"), {"body": {"leaks": "nope"}}, _rows({**ROWAN_ROW, "watch_id": MIA_W})):
        r, _ = _strip_with({MIA_W: mia, ROWAN_W: broken})
        assert r.status_code == 200, (broken, r.text)
        assert [x["account_id"] for x in r.json()["leaks"]] == [CREATOR] and r.json()["stale"] is True, (broken, r.json())
    r, _ = _strip_with({MIA_W: httpx.ConnectError("x"), ROWAN_W: {"body": {"leaks": "nope"}}})
    assert (r.status_code, r.json()["leaks"]) == (200, None), r.text


def case_a_deleted_watch_drops_out_of_the_strip_without_marking_it_stale():
    forget = leak_tracker.forget_watch
    finished = False

    async def slow_forget(agency, watch_id):
        nonlocal finished
        await asyncio.sleep(1)
        await forget(agency, watch_id)
        finished = True

    async def wait_for_cleanup():
        async with asyncio.timeout(5):
            while not finished:
                await asyncio.sleep(0.01)

    with OWNER_A, patch.object(leak_tracker, "forget_watch", slow_forget), patch.object(leak_tracker_api, "STRIP_FOR_S", 0.3):
        r, _ = _strip_with({MIA_W: _rows(PREVIEW_ONLY["response"]["leaks"][0]),
                            ROWAN_W: {"status": 410, "body": {"error": "watch_deleted"}}})
        returned_before_cleanup = not finished
        OWNER_A.portal.call(wait_for_cleanup)
    assert returned_before_cleanup, "strip waited for watch cleanup"

    assert r.status_code == 200, r.text
    assert [x["account_id"] for x in r.json()["leaks"]] == [CREATOR] and r.json()["stale"] is False, r.json()
    assert ROWAN_W not in [w.watch_id for w in _watches()], "a 410 drops the local watch"


def case_a_hung_creator_is_cut_at_the_strip_deadline_and_marks_it_stale():
    async def hang():
        await asyncio.sleep(5)
        return httpx.Response(200, json={"leaks": [], "next_cursor": None})

    saved, leak_tracker_api.STRIP_FOR_S = leak_tracker_api.STRIP_FOR_S, 0.3
    try:
        start = time.monotonic()
        r, _ = _strip_with({MIA_W: _rows(PREVIEW_ONLY["response"]["leaks"][0]), ROWAN_W: {"wait": hang}})
        took = time.monotonic() - start
    finally:
        leak_tracker_api.STRIP_FOR_S = saved
    assert r.status_code == 200, r.text
    assert [x["account_id"] for x in r.json()["leaks"]] == [CREATOR] and r.json()["stale"] is True, r.json()
    assert took < 3, took


def case_a_slow_strip_rotates_who_makes_the_deadline():
    calls = 0

    def slow(answer):
        async def respond():
            nonlocal calls
            calls += 1
            if calls % 2 == 0:
                await asyncio.sleep(5)
            return httpx.Response(200, json=answer["body"])
        return {"wait": respond}

    _connect()
    with _tracker() as t, _live({}), _previews(None):
        _enrol_two(t)
        _per_watch(t, {MIA_W: slow(_rows(PREVIEW_ONLY["response"]["leaks"][0])), ROWAN_W: slow(_rows(ROWAN_ROW))})
        seen = set()
        with patch.multiple(leak_tracker_api, STRIP_CALLS=1, STRIP_FOR_S=0.3):
            for _ in range(2):
                leak_tracker.drop_copies(IDS["agency_a_owner"])
                response = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["stale"] is True and len(body["leaks"]) == 1, body
                seen.add(body["leaks"][0]["account_id"])
        assert seen == {CREATOR, SECOND}


def case_strip_rotation_is_independent_per_agency():
    async def run():
        for agency in ("rotation-a", "rotation-b", "rotation-a"):
            gates = leak_tracker.Gates(SimpleNamespace(agency_user_id=agency), KEY_1, True, False, False)
            await leak_tracker_api._strip(gates, [MIA_W, ROWAN_W])

    with _tracker() as t:
        _per_watch(t, {MIA_W: _rows(PREVIEW_ONLY["response"]["leaks"][0]), ROWAN_W: _rows(ROWAN_ROW)})
        asyncio.run(run())
    calls = [c.url.params["watch_id"] for c in t.calls if c.url.path == "/v1/leaks"]
    assert len(calls) == 6 and calls[0] == calls[2] and calls[0] != calls[4], calls


def case_a_refused_key_on_one_creator_answers_409_and_stops_calling():
    r, calls = _strip_with({MIA_W: _rows(PREVIEW_ONLY["response"]["leaks"][0]), ROWAN_W: {"status": 401, "body": ERR_401["response"]}})
    assert (r.status_code, r.json()["detail"]) == (409, leak_tracker_api.KEY_INVALID), r.text
    assert 1 <= len([c for c in calls if c.url.path == "/v1/leaks"]) <= 2, [str(c.url) for c in calls]
    with _tracker() as t, _live({}), _previews(None):
        again = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
        assert not [c for c in t.calls if c.url.path == "/v1/leaks"], "an invalid key makes no more strip calls"
    assert again.status_code == 409, again.text


MANY = [str(2_000_000 + i) for i in range(50)]


async def _seed_many(n: int) -> None:
    now = datetime.utcnow()
    agency = IDS["agency_a_owner"]
    async with get_session() as s:
        await s.execute(delete(LeakWatch))
        for aid in MANY:
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid, nickname=f"creator_{aid}", color="#aaaaaa"))
    async with get_session() as s:
        if not await s.scalar(select(UserAccount).where(UserAccount.account_id == MANY[0])):
            s.add_all(UserAccount(user_id=agency, account_id=aid) for aid in MANY)
        s.add_all(LeakWatch(agency_user_id=agency, account_id=aid, watch_id=f"w_many_{aid}", platform="onlyfans",
                            username=f"many{aid}", consent_at=now, consent_by=agency, synced_at=now) for aid in MANY[:n])


async def _drop_many() -> None:
    async with get_session() as s:
        await s.execute(delete(LeakWatch).where(LeakWatch.account_id.in_(MANY)))
        await s.execute(delete(UserAccount).where(UserAccount.account_id.in_(MANY)))
        await s.execute(delete(Account).where(Account.id.in_(MANY)))


def case_every_creator_gets_its_own_call_with_the_same_limit_at_15_and_50():
    try:
        for n in (15, 50):
            _connect()
            asyncio.run(_seed_many(n))
            with _tracker() as t, _live({}), _previews(None):
                t.routes["/v1/leaks"] = {**PREVIEW_ONLY, "path": "/v1/leaks", "response": {"leaks": [], "next_cursor": None}}
                r = OWNER_A.get("/admin/leaks/all", params={"preview": 1})
                qs = [c.url.params for c in t.calls if c.url.path == "/v1/leaks"]
            assert (r.status_code, r.json()["leaks"], r.json()["stale"]) == (200, [], False), (n, r.text)
            assert sorted(q["watch_id"] for q in qs) == sorted(f"w_many_{aid}" for aid in MANY[:n]), n
            assert {(len(q.get_list("watch_id")), q["preview_only"], q["limit"]) for q in qs} == {(1, "1", "24")}, (n, qs)
    finally:
        asyncio.run(_drop_many())


def case_no_log_line_holds_a_key_url_or_handle():
    lines: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.name.startswith("of-relay"):
                lines.append(record.getMessage())

    grab = Grab(level=logging.DEBUG)
    root = logging.getLogger()
    root.addHandler(grab)
    level, root.level = root.level, logging.DEBUG
    try:
        _connect()
        with _tracker() as t, _live({}), _previews(None):
            _enrol_two(t)
            for answer in (THUMB, {**THUMB, "headers": {"content-type": "text/html"}}, httpx.ConnectError("x")):
                t.routes[UPSTREAM] = answer
                _thumb()
    finally:
        root.removeHandler(grab)
        root.setLevel(level)
    thumb_lines = [x for x in lines if "thumb" in x]
    assert thumb_lines, lines
    for line in lines:
        for secret in (KEY_1, TRACKER, "127.0.0.1:9", UPSTREAM, "miavale", LEAK_ID):
            assert secret not in line, (secret, line)


if __name__ == "__main__":
    _harness.run()
