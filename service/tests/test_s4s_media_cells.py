from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import mimetypes  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _cell_cross_reads as x  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
import public_links  # noqa: E402
import s4s_cells  # noqa: E402
import s4s_media  # noqa: E402
import server  # noqa: E402
import vault_download_api  # noqa: E402,F401
from automations import s4s_post  # noqa: E402
from _cell_cross_reads import A, B, C, OWNER, _cell, _env, client  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import S4SMedia, S4SProfile, S4SRequest, S4SSlot  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from sqlalchemy import select  # noqa: E402
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.applications import Starlette  # noqa: E402

CONTROL = {**x._CELL_ENV, "OI_CELL_ROLE": "control", "OI_CELL_ID": "ctl", "OI_ACCOUNTS": ""}
KEY_FILE = "OI_CELL_ACTOR_KEY_FILE"
READS: list[tuple[str, int]] = []


def _fake_still(account_id: str, vault_id: int):
    READS.append((account_id, vault_id))
    if vault_id == 500:
        raise TimeoutError("cdn")
    return None if vault_id == 404 else (f"still {account_id}/{vault_id}".encode(), "image/png")


s4s_media._still = _fake_still
OPENED: list[_Upstream] = []
OPEN_KW: list[dict] = []


class _Upstream:
    def __init__(self, body: bytes, headers: dict | None = None, cut: bool = False) -> None:
        self.body, self.closed, self.cut = body, False, cut
        self.headers = {"Content-Type": "video/mp4", "Content-Length": str(len(body))} if headers is None else headers

    def iter_content(self, chunk_size: int):
        for i in range(0, len(self.body), 4096):
            yield self.body[i:i + 4096]
        if self.cut:
            raise OSError("curl: (18) transfer closed with outstanding read data remaining")

    def close(self) -> None:
        self.closed = True


class _FakeOF:
    def __init__(self, status: int) -> None:
        self.status_code = status


def _fake_open(account_id: str, vault_id: int, **get_kw):
    OPEN_KW.append(get_kw)
    if vault_id == 404:
        raise s4s_media.MediaMissing(vault_id)
    if vault_id in (429, 503, 403):
        raise s4s_media.MediaMissing(vault_id) from OFAPIError(f"{vault_id}", response=_FakeOF(vault_id))
    if vault_id == 500:
        raise RuntimeError("OnlyFans media download answered 503")
    body = f"video {account_id}/{vault_id};".encode() * 5000
    if vault_id == 801:
        up = _Upstream(body, {"Content-Type": "video/mp4", "Content-Length": "123", "Content-Encoding": "gzip"})
    elif vault_id == 803:
        up = _Upstream(body, {"Content-Type": "application/octet-stream", "Content-Length": str(len(body))})
    elif vault_id == 802:
        up = _Upstream(body, {"Content-Type": "video/mp4"}, cut=True)
    else:
        up = _Upstream(body)
    OPENED.append(up)
    if vault_id == 804:
        return up, "https://cdn2.onlyfans.com/p.webp", "photo"
    return up, "https://cdn2.onlyfans.com/v.mp4", "video"


s4s_media.open_media = _fake_open


async def _mirror(account_id: str, vault_id: int) -> int:
    async with get_session() as s:
        row = S4SMedia(account_id=account_id, vault_media_id=vault_id, media_type="photo")
        s.add(row)
        await s.flush()
        return row.id


B_ROW = asyncio.run(_mirror(B, 77))


async def _opt(account_id: str, on: bool) -> None:
    async with get_session() as s:
        row = (await s.execute(select(S4SProfile).where(S4SProfile.account_id == account_id))).scalar_one_or_none()
        if row is None:
            s.add(S4SProfile(account_id=account_id, opted_in=on, display_name="b", username="b"))
        else:
            row.opted_in = on


asyncio.run(_opt(B, True))
C_ROW = asyncio.run(_mirror(C, 78))
COPY = {"s02": "cell-s02-copy-credential-0123456789abcdef", "s03": "cell-s03-copy-credential-0123456789abcdef"}
COPY_KEYS = ",".join(f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in COPY.items())


async def _slot(status: str) -> int:
    async with get_session() as s:
        req = S4SRequest(from_account_id=B, to_account_id=A, slot_at=datetime.utcnow(), from_caption="b",
                         to_caption="a", from_projection_json="{}", to_projection_json="{}",
                         from_media_json=json.dumps([{"id": B_ROW, "media_type": "video"}]), status="accepted")
        s.add(req)
        await s.flush()
        slot = S4SSlot(request_id=req.id, poster_account_id=A, partner_account_id=B, text="b",
                       slot_at=datetime.utcnow(), status=status)
        s.add(slot)
        await s.flush()
        return slot.id


POSTING = asyncio.run(_slot("posting"))
SCHEDULED = asyncio.run(_slot("scheduled"))


@contextlib.contextmanager
def _control():
    try:
        with _env(**CONTROL, **{KEY_FILE: str(x._tmp / "keys" / "actor_ed25519.pem")}):
            actor_token.configure("acme")
            yield
    finally:
        os.environ.pop(KEY_FILE, None)
        actor_token.configure("acme")


@contextlib.contextmanager
def _http(answer):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        got = answer(request)
        if isinstance(got, Exception):
            raise got
        return got
    httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    try:
        yield seen
    finally:
        httpx.AsyncClient = real


def _get(path: str, user: str = OWNER):
    client.cookies.clear()
    if cell_mode.cells_on() and not cell_mode.is_control():
        client.cookies.set(actor_token.COOKIE, x.ACTOR[user])
    else:
        client.cookies.set(auth.COOKIE_NAME, auth._make_cookie(user))
    return client.get(path)


def _cell_answer(request: httpx.Request) -> httpx.Response:
    assert actor_token.call_ok(request.headers.get("authorization"), s4s_cells.STILL_AUD)
    return httpx.Response(200, content=b"from s03", headers={"content-type": "image/webp"})


def case_control_serves_a_mirror_row_still_from_the_owners_cell() -> None:
    READS.clear()
    with _control(), _http(_cell_answer) as seen:
        r = _get(f"/admin/s4s/media/{B_ROW}")
    assert r.status_code == 200, (r.status_code, r.text[:300])
    assert (r.content, r.headers["content-type"]) == (b"from s03", "image/webp")
    assert [str(q.url) for q in seen] == [f"http://127.0.0.1:3/fleet/s4s/stills/{B}/77"]
    assert READS == [], "Control holds no OF session for another Cell's Creator"


def case_control_authorizes_on_its_mirror_before_asking_a_cell() -> None:
    with _control(), _http(_cell_answer) as seen:
        assert _get(f"/admin/s4s/media/{C_ROW}").status_code == 404
        assert _get("/admin/s4s/media/999999").status_code == 404
    assert seen == []


def case_owners_cell_down_or_refusing_reads_as_no_preview() -> None:
    for answer in (lambda _r: httpx.ConnectError("down"), lambda _r: httpx.Response(409, json={})):
        with _control(), _http(answer):
            r = _get(f"/admin/s4s/media/{B_ROW}")
        assert r.status_code == 404, (r.status_code, r.text[:300])


def case_the_cell_streams_its_own_creators_still_for_a_control_call_only() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.STILL_AUD)}"}
        other = {"Authorization": f"Bearer {actor_token.mint_call('leak-creator')}"}
    READS.clear()
    with _cell("s03"):
        client.cookies.clear()
        r = client.get(f"/fleet/s4s/stills/{B}/77", headers=good)
        assert r.status_code == 200 and r.content == f"still {B}/77".encode(), (r.status_code, r.text[:300])
        assert r.headers["content-type"] == "image/png"
        assert client.get(f"/fleet/s4s/stills/{B}/77", headers=other).status_code == 403
        assert client.get(f"/fleet/s4s/stills/{B}/77").status_code == 403
        assert client.get(f"/fleet/s4s/stills/{B}/404", headers=good).status_code == 404
        assert client.get(f"/fleet/s4s/stills/{B}/500", headers=good).status_code == 404
    with _cell("s02"):
        assert client.get(f"/fleet/s4s/stills/{B}/77", headers=good).status_code == 409
    assert READS == [(B, 77), (B, 404), (B, 500)]


def case_the_cell_streams_its_own_creators_full_media_for_a_media_call_only() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"}
        still = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.STILL_AUD)}"}
    OPENED.clear()
    with _cell("s03"):
        client.cookies.clear()
        r = client.get(f"/fleet/s4s/media/{B}/77", headers=good)
        assert r.status_code == 200, (r.status_code, r.text[:300])
        assert r.content == f"video {B}/77;".encode() * 5000
        assert r.headers["content-type"] == "video/mp4"
        assert client.get(f"/fleet/s4s/media/{B}/77", headers=still).status_code == 403
        assert client.get(f"/fleet/s4s/media/{B}/77").status_code == 403
        for bad in ("Bearer nope", f"Bearer {COPY['s03']}"):
            assert client.get(f"/fleet/s4s/media/{B}/77", headers={"Authorization": bad}).status_code == 403
        assert client.get(f"/fleet/s4s/media/{B}/404", headers=good).status_code == 404
        assert client.get(f"/fleet/s4s/media/{B}/403", headers=good).status_code == 404
        assert client.get(f"/fleet/s4s/media/{B}/429", headers=good).status_code == 502
        assert client.get(f"/fleet/s4s/media/{B}/503", headers=good).status_code == 502
        assert client.get(f"/fleet/s4s/media/{B}/500", headers=good).status_code == 502
    with _cell("s02"):
        assert client.get(f"/fleet/s4s/media/{B}/77", headers=good).status_code == 409
    assert len(OPENED) == 1 and OPENED[0].closed


def case_the_cell_refuses_media_of_a_creator_who_opted_out_since_controls_last_sync() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"}
    OPENED.clear()
    asyncio.run(_opt(B, False))
    try:
        with _cell("s03"):
            r = client.get(f"/fleet/s4s/media/{B}/77", headers=good)
    finally:
        asyncio.run(_opt(B, True))
    assert r.status_code == 409 and "partner_opted_out" in r.text, (r.status_code, r.text)
    assert OPENED == []


def case_the_cell_names_the_media_type_from_the_vault_item_not_the_cdn() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"}
    with _cell("s03"):
        r = client.get(f"/fleet/s4s/media/{B}/803", headers=good)
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4", (r.status_code, r.headers)


@contextlib.contextmanager
def _no_system_mime_files():
    bare = mimetypes.MimeTypes(filenames=())
    with patch.object(mimetypes, "guess_type", bare.guess_type), \
            patch.object(mimetypes, "guess_extension", bare.guess_extension):
        assert mimetypes.guess_type("a.webp") == (None, None)
        yield


def case_webp_media_crosses_cells_on_a_host_without_system_mime_files() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"}
    with _no_system_mime_files():
        with _cell("s03"):
            r = client.get(f"/fleet/s4s/media/{B}/804", headers=good)
        assert r.status_code == 200 and r.headers["content-type"] == "image/webp", (r.status_code, r.headers)
        answer = lambda _r: httpx.Response(200, content=b"webp bytes", headers={"content-type": "image/webp"})  # noqa: E731
        with _on_cell("s02", answer) as (up, _fetched, _seen):
            out = asyncio.run(s4s_post._copy(A, B, POSTING, [77]))
    assert out == [{"processId": "77.webp"}] and up.got == [("77.webp", b"webp bytes")], (out, up.got)


def case_a_cut_is_marked_on_a_cold_relay_that_never_loaded_vault_downloads() -> None:
    async def cut():
        yield b"c" * 10
        raise OSError("upstream cut")

    async def closed():
        return None

    async def route(_request):
        return s4s_cells._streamed(cut(), closed, {}, "video/mp4", "cold")
    app = server._CutShortStreams(Starlette(routes=[Route("/m", route)]))
    with patch.dict(sys.modules):
        sys.modules.pop("vault_download_api", None)
        sent, _err = _raw(app, "/m", "")
    assert sent and sent[0]["status"] == 200, sent[:1]
    assert not _ended_ok(sent), "a cut stream on a cold relay ended as a complete 200"


def _raw(app, path: str, auth: str) -> tuple[list[dict], BaseException | None]:
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": [(b"host", b"testserver"), (b"authorization", auth.encode())],
             "server": ("testserver", 80), "client": ("testclient", 1), "app": app}
    try:
        asyncio.run(app(scope, receive, send))
    except Exception as e:  # noqa: BLE001
        return sent, e
    return sent, None


def _ended_ok(sent: list[dict]) -> bool:
    return any(m["type"] == "http.response.body" and not m.get("more_body", False) for m in sent)


def case_the_cell_asks_the_cdn_for_identity_and_drops_an_encoded_length() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"}
    OPEN_KW.clear()
    with _cell("s03"):
        client.cookies.clear()
        r = client.get(f"/fleet/s4s/media/{B}/801", headers=good)
    assert r.status_code == 200 and r.content == f"video {B}/801;".encode() * 5000, r.status_code
    assert "content-length" not in r.headers or r.headers["content-length"] != "123", r.headers
    assert OPEN_KW == [{"accept_encoding": "identity"}], OPEN_KW


def case_a_cdn_cut_without_length_never_ends_the_cells_body_as_complete() -> None:
    with _control():
        auth_ = f"Bearer {actor_token.mint_call(s4s_cells.MEDIA_AUD)}"
    with _cell("s03"):
        sent, _err = _raw(server.app, f"/fleet/s4s/media/{B}/802", auth_)
    assert sent and sent[0]["type"] == "http.response.start" and sent[0]["status"] == 200, sent[:1]
    assert any(m.get("body") for m in sent[1:]), "no bytes streamed"
    assert not _ended_ok(sent), "a cut stream ended as a complete 200"


def _media_answer(request: httpx.Request) -> httpx.Response:
    assert actor_token.call_ok(request.headers.get("authorization"), s4s_cells.MEDIA_AUD)
    return httpx.Response(200, content=b"full video from s03", headers={"content-type": "video/mp4"})


_control_app = FastAPI()
_control_app.include_router(s4s_cells.router)
control_client = TestClient(_control_app)


def _relay(slot: int, vault_id: int, cell: str | None = "s02"):
    headers = {"Authorization": f"Bearer {COPY[cell]}"} if cell else {}
    return control_client.get(f"/fleet/s4s/slots/{slot}/media/{vault_id}", headers=headers)


@contextlib.contextmanager
def _keys():
    with _control(), patch.dict(os.environ, {"OI_CELL_COPY_KEYS": COPY_KEYS}):
        yield


def case_control_relays_a_posting_slots_partner_media_from_the_owners_cell() -> None:
    with _keys(), _http(_media_answer) as seen:
        r = _relay(POSTING, 77)
    assert r.status_code == 200, (r.status_code, r.text[:300])
    assert (r.content, r.headers["content-type"]) == (b"full video from s03", "video/mp4")
    assert [str(q.url) for q in seen] == [f"http://127.0.0.1:3/fleet/s4s/media/{B}/77"]


def case_control_refuses_media_outside_the_callers_slot() -> None:
    with _keys(), _http(_media_answer) as seen:
        assert _relay(POSTING, 77, None).status_code == 403
        assert control_client.get(f"/fleet/s4s/slots/{POSTING}/media/77",
                                  headers={"Authorization": "Bearer nope"}).status_code == 403
        not_placed = _relay(POSTING, 77, "s03")
        assert not_placed.status_code == 404 and "not_placed" in not_placed.text, not_placed.text
        assert _relay(999999, 77).status_code == 404
        assert _relay(POSTING, 78).status_code == 404
        assert _relay(SCHEDULED, 77).status_code == 404
    assert seen == []


def case_owners_cell_missing_down_or_refusing() -> None:
    for answer, want in ((lambda _r: httpx.Response(404, json={}), 404),
                         (lambda _r: httpx.ConnectError("down"), 502),
                         (lambda _r: httpx.Response(409, json={}), 502)):
        with _keys(), _http(answer):
            r = _relay(POSTING, 77)
        assert r.status_code == want, (want, r.status_code, r.text[:300])


class _Body(httpx.AsyncByteStream):
    def __init__(self, delay: float = 0.0) -> None:
        self.delay, self.closed = delay, False

    async def __aiter__(self):
        for _ in range(5):
            await asyncio.sleep(self.delay)
            yield b"chunk;"

    async def aclose(self) -> None:
        self.closed = True


class _CutBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"c" * s4s_cells.MEDIA_CHUNK
        raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")


async def _passthrough(request, call_next):
    return await call_next(request)


def case_an_owner_cell_cut_never_ends_the_relayed_body_as_complete() -> None:
    app = server._CutShortStreams(BaseHTTPMiddleware(_control_app, dispatch=_passthrough))
    with _keys(), _http(lambda _r: httpx.Response(200, stream=_CutBody(), headers={"content-type": "video/mp4"})):
        sent, _err = _raw(app, f"/fleet/s4s/slots/{POSTING}/media/77", f"Bearer {COPY['s02']}")
    assert sent and sent[0]["status"] == 200, sent[:1]
    assert b"".join(m.get("body", b"") for m in sent[1:]) == b"c" * s4s_cells.MEDIA_CHUNK
    assert not _ended_ok(sent), "a cut relay ended as a complete 200"


def case_a_media_relay_over_its_wall_clock_cap_stops_and_closes_the_owner_cells_stream() -> None:
    up = _Body(delay=0.2)
    with _keys(), _http(lambda _r: httpx.Response(200, stream=up)), \
            patch.object(s4s_cells, "MEDIA_MAX_S", 0.3):
        try:
            r = _relay(POSTING, 77)
        except TimeoutError:
            r = None
    assert r is None or len(r.content) < len(b"chunk;") * 5, r.content
    assert up.closed


def case_a_fan_gone_before_the_first_byte_still_closes_the_owner_cells_stream() -> None:
    up = _Body()

    async def receive():
        await asyncio.sleep(3600)

    async def send(_msg):
        raise OSError("client gone")
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": f"/fleet/s4s/slots/{POSTING}/media/77",
             "raw_path": f"/fleet/s4s/slots/{POSTING}/media/77".encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", b"testserver"), (b"authorization", f"Bearer {COPY['s02']}".encode())],
             "server": ("testserver", 80), "client": ("testclient", 1)}
    with _keys(), _http(lambda _r: httpx.Response(200, stream=up)) as seen, contextlib.suppress(Exception):
        asyncio.run(_control_app(scope, receive, send))
    assert len(seen) == 1 and up.closed


def case_media_relays_use_their_own_connection_pool() -> None:
    async def both():
        return public_links._media_client(), public_links._http_client()
    media, calls = asyncio.run(both())
    assert media is not calls and media._transport._pool._max_connections == public_links.MEDIA_CONNECTIONS


def case_box_reads_the_still_with_the_owners_own_session() -> None:
    READS.clear()
    with _env(), _http(lambda _r: AssertionError("a Box calls no Cell")) as seen:
        r = _get(f"/admin/s4s/media/{B_ROW}")
    assert r.status_code == 200 and r.content == f"still {B}/77".encode(), (r.status_code, r.text[:300])
    assert READS == [(B, 77)] and seen == []


CONTROL_URL = "http://ctl.test"


class _Uploader:
    def __init__(self) -> None:
        self.got: list[tuple[str, bytes]] = []

    def upload_media(self, p):
        self.got.append((Path(p).name, Path(p).read_bytes()))
        return {"ready": True, "send_with": [{"processId": Path(p).name}]}


@contextlib.contextmanager
def _on_cell(sid: str, answer):
    up, fetched = _Uploader(), []

    def fake_fetch(aid, vid, folder):
        fetched.append((aid, vid))
        p = folder / f"{vid}.jpg"
        p.write_bytes(b"same cell")
        return p

    async def paced(_aid, fn, **_kw):
        return fn()
    with _cell(sid), patch.dict(os.environ, {"OI_CELL_CONTROL_URL": CONTROL_URL, "OI_CELL_COPY_KEY": COPY.get(sid, "")}), \
            patch.object(s4s_post.ax, "_make_client", lambda _a: up), \
            patch.object(s4s_post.ax, "of_write_paced", paced), patch.object(s4s_post, "fetch_to", fake_fetch), \
            _http(answer) as seen:
        yield up, fetched, seen


def _from_control(request: httpx.Request) -> httpx.Response:
    assert request.headers["authorization"] == f"Bearer {COPY['s02']}", request.headers
    return httpx.Response(200, content=b"full video via control", headers={"content-type": "video/mp4"})


def case_control_accepts_media_between_cells_and_refuses_an_unplaced_creator() -> None:
    with _control():
        assert s4s_cells.media_unplaced(A, B) is None
        assert s4s_cells.media_unplaced(B, C) is None
        assert s4s_cells.media_unplaced(A, "999") == s4s_cells.UNPLACED
        assert s4s_cells.media_unplaced("999", B) == s4s_cells.UNPLACED


def case_a_data_cell_copies_a_remote_partners_media_through_control() -> None:
    with _on_cell("s02", _from_control) as (up, fetched, seen):
        out = asyncio.run(s4s_post._copy(A, B, POSTING, [77]))
    assert out == [{"processId": "77.mp4"}], out
    assert up.got == [("77.mp4", b"full video via control")] and fetched == []
    assert [str(q.url) for q in seen] == [f"{CONTROL_URL}/fleet/s4s/slots/{POSTING}/media/77"]


def case_a_same_cell_partner_still_reads_its_own_vault() -> None:
    with _on_cell("s03", lambda _r: AssertionError("no Control call")) as (up, fetched, seen):
        out = asyncio.run(s4s_post._copy(B, C, POSTING, [78]))
    assert out == [{"processId": "78.jpg"}] and fetched == [(C, 78)] and seen == [], (out, fetched, seen)


def case_control_missing_down_or_cut_fails_the_copy_and_uploads_nothing() -> None:
    for answer, want in ((lambda _r: httpx.Response(404, json={}), "media_missing"),
                         (lambda _r: httpx.ConnectError("down"), "media_fetch_failed"),
                         (lambda _r: httpx.Response(502, json={}), "media_fetch_failed"),
                         (lambda _r: httpx.Response(200, stream=_CutBody()), "media_fetch_failed"),
                         (lambda _r: httpx.Response(200, stream=_Body(), headers={"content-length": "999",
                                                                                   "content-type": "video/mp4"}),
                          "media_fetch_failed"),
                         (lambda _r: httpx.Response(200, content=b"", headers={"content-type": "video/mp4"}),
                          "media_fetch_failed"),
                         (lambda _r: httpx.Response(200, content=b"<html>login</html>",
                                                    headers={"content-type": "text/html"}), "media_fetch_failed"),
                         (lambda _r: httpx.Response(200, content=b"\x00\x00\x00 ftypmp4",
                                                    headers={"content-type": "application/octet-stream"}),
                          "media_fetch_failed")):
        with _on_cell("s02", answer) as (up, fetched, _seen):
            out = asyncio.run(s4s_post._copy(A, B, POSTING, [77]))
        assert (out, up.got, fetched) == (want, [], []), (want, out, up.got)


def case_a_cut_or_short_body_leaves_no_partial_file() -> None:
    for answer in (lambda _r: httpx.Response(200, stream=_CutBody(), headers={"content-type": "video/mp4"}),
                   lambda _r: httpx.Response(200, stream=_Body(), headers={"content-length": "999",
                                                                           "content-type": "video/mp4"})):
        with tempfile.TemporaryDirectory() as t, _on_cell("s02", answer) as (_up, _fetched, seen):
            try:
                asyncio.run(s4s_cells.media_from_control(POSTING, 77, Path(t)))
            except Exception:  # noqa: BLE001
                pass
            else:
                raise AssertionError("a cut body was taken as complete")
            assert len(seen) == 1 and list(Path(t).iterdir()) == [], seen


_harness.run()
