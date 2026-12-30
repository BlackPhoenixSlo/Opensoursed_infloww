#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import http.client  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import quote  # noqa: E402

import anyio.to_thread  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
import uvicorn  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"img_stream_rel_{uuid.uuid4().hex}"
os.environ["IMG_CACHE_DIR"] = str(_TMP / "cache")

import admission  # noqa: E402
import img_wire  # noqa: E402
import server  # noqa: E402
import img_api  # noqa: E402

_ACCT = "acct-stream-rel"


class _FakeResp:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        ct: str = "image/jpeg",
        status: int = 200,
        delay_s: float = 0.04,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = chunks
        self._delay_s = delay_s
        self.status_code = status
        self.headers = {"Content-Type": ct, **(headers or {})}
        self.started = False
        self.closes = 0
        self._lock = threading.Lock()

    def iter_content(self, chunk_size: int = 65536):
        self.started = True
        for chunk in self._chunks:
            if self._delay_s:
                time.sleep(self._delay_s)
            yield chunk

    def close(self) -> None:
        with self._lock:
            self.closes += 1


class _FakeClient:
    timeout_s = 30
    account_id = _ACCT

    def __init__(self, handler) -> None:
        self.http = self
        self._handler = handler

    def get(self, u, timeout=None, stream=False, headers=None):
        return self._handler(u, headers or {})


@contextlib.contextmanager
def _rig(handler, *, img_cap: int = 8, img_wait_s: float = 0.4, video_cap: int = 4, video_wait_s: float = 0.4):
    real_img = admission.IMG_FETCH
    real_vid = admission.VIDEO_STREAM
    real_client = server._get_client
    real_gate = server._gate_request_account
    admission.IMG_FETCH = img_lane = admission.Lane("img_fetch", "NO_SUCH_ENV", img_cap, img_wait_s)
    admission.VIDEO_STREAM = vid_lane = admission.Lane("video_stream", "NO_SUCH_ENV", video_cap, video_wait_s)
    server._gate_request_account = lambda req: _ACCT
    server._get_client = lambda req: _FakeClient(handler)
    try:
        yield img_lane, vid_lane
    finally:
        admission.IMG_FETCH = real_img
        admission.VIDEO_STREAM = real_vid
        server._get_client = real_client
        server._gate_request_account = real_gate


@contextlib.contextmanager
def _uvicorn_app(*, with_middleware: bool):
    app = FastAPI()
    app.include_router(img_api.router)
    if with_middleware:
        async def _passthrough(request, call_next):
            return await call_next(request)

        app.add_middleware(BaseHTTPMiddleware, dispatch=_passthrough)
        app.add_middleware(server._CutShortStreams)

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(cfg)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.01)
    assert srv.started, "uvicorn test server failed to start"
    try:
        yield port
    finally:
        srv.should_exit = True
        thread.join(timeout=5)


def _url(name: str) -> str:
    return f"https://cdn2.onlyfans.com/files/sr/{name}/photo.jpg?Policy=P&Signature=s1&Key-Pair-Id=K1"


def _rst_mid_download(port: int, path: str, headers: dict[str, str] | None = None) -> bytes:
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    hdr_lines = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    req = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n{hdr_lines}\r\n".encode("ascii")
    s.sendall(req)
    first = s.recv(4096)
    s.close()
    return first


def _rst_before_headers(port: int, path: str) -> None:
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    req = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii")
    s.sendall(req)
    time.sleep(0.02)
    s.close()


def _http_req(port: int, method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _wait_zero(lane: admission.Lane, timeout_s: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if lane.busy == 0:
            return True
        time.sleep(0.02)
    return lane.busy == 0


def case_real_uvicorn_socket_resets_release_slots():
    for with_mw in (True, False):
        tag = "mw" if with_mw else "bare"
        created: list[_FakeResp] = []
        lock = threading.Lock()
        slow_chunks = [b"X" * 65536 for _ in range(20)]
        fast_payload = b"FRESH-OK-" + (b"Y" * 2048)

        def handler(u: str, hdrs: dict[str, str]):
            if f"/pre-{tag}-" in u:
                time.sleep(0.08)
            if f"/fresh-{tag}/" in u:
                r = _FakeResp(
                    [fast_payload],
                    delay_s=0.0,
                    headers={"Content-Length": str(len(fast_payload))},
                )
            else:
                r = _FakeResp(
                    slow_chunks,
                    delay_s=0.04,
                    headers={"Content-Length": str(sum(len(c) for c in slow_chunks))},
                )
            with lock:
                created.append(r)
            return r

        with _rig(handler, img_cap=8, img_wait_s=0.4) as (img_lane, _):
            active_before = img_api._img_active
            with _uvicorn_app(with_middleware=with_mw) as port:
                aborted_urls = [_url(f"rst-{tag}-{i}") for i in range(8)]
                for u in aborted_urls:
                    head = _rst_mid_download(port, f"/img?u={quote(u, safe='')}")
                    assert head.startswith(b"HTTP/1.1 200"), (tag, head[:60])

                for i in range(4):
                    _rst_before_headers(port, f"/img?u={quote(_url(f'pre-{tag}-{i}'), safe='')}")

                released = _wait_zero(img_lane, timeout_s=2.0)
                busy_live = img_lane.busy
                fresh_u = _url(f"fresh-{tag}")
                status, _, body = _http_req(port, "GET", f"/img?u={quote(fresh_u, safe='')}")

            assert released, (
                f"[{tag}] 8 socket resets leaked IMG_FETCH slots: busy={busy_live}/{img_lane.cap}, "
                f"9th image status={status}"
            )
            assert status == 200 and body == fast_payload, (tag, status, len(body))
            assert img_lane.busy == 0 and img_lane.rejected == 0, (tag, img_lane.busy, img_lane.rejected)
            assert img_api._img_active == active_before, (tag, img_api._img_active, active_before)
            assert all(r.closes == 1 for r in created), (tag, [r.closes for r in created])
            for u in aborted_urls:
                assert img_api._img_cache_lookup(u, _ACCT) is None, f"[{tag}] partial aborted image was cached: {u}"


def case_unstarted_body_releases_slot_with_starved_pool():
    created: list[_FakeResp] = []

    def handler(u: str, hdrs: dict[str, str]):
        r = _FakeResp([b"never-read"], delay_s=0.0, headers={"Content-Length": "10"})
        created.append(r)
        return r

    class _FakeReq:
        headers: dict[str, str] = {}
        query_params: dict[str, str] = {}

    with _rig(handler, img_cap=2, img_wait_s=0.4) as (img_lane, _):
        async def _go():
            lim = anyio.to_thread.current_default_thread_limiter()
            orig_tokens = lim.total_tokens
            gate = threading.Event()
            holder_entered = threading.Event()

            def _hog():
                holder_entered.set()
                gate.wait(timeout=5.0)

            try:
                resp1 = await img_api.proxy_image(_FakeReq(), u=_url("unstarted-disconnect"))
                resp2 = await img_api.proxy_image(_FakeReq(), u=_url("unstarted-send-err"))
                assert img_lane.busy == 2

                lim.total_tokens = 1
                hog = asyncio.create_task(anyio.to_thread.run_sync(_hog))
                while not holder_entered.is_set():
                    await asyncio.sleep(0.005)

                async def _immediate_disconnect():
                    return {"type": "http.disconnect"}

                async def _noop_send(msg):
                    pass

                scope = {"type": "http", "method": "GET", "asgi": {"spec_version": "2.3"}}
                await asyncio.wait_for(resp1(scope, _immediate_disconnect, _noop_send), timeout=2.0)

                async def _failing_send(msg):
                    raise ConnectionResetError("peer reset before headers")

                async def _never_receive():
                    await asyncio.sleep(10)
                    return {"type": "http.disconnect"}

                scope24 = {"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}}
                try:
                    await asyncio.wait_for(resp2(scope24, _never_receive, _failing_send), timeout=2.0)
                except Exception:
                    pass

                busy_while_pool_full = img_lane.busy
                closes_while_pool_full = [r.closes for r in created]
                started_flags = [r.started for r in created]
            finally:
                gate.set()
                await hog
                lim.total_tokens = orig_tokens
            return busy_while_pool_full, closes_while_pool_full, started_flags

        busy, closes, started = asyncio.run(_go())

    assert busy == 0, f"unstarted bodies leaked IMG_FETCH slots while 1-thread pool was busy: busy={busy}"
    assert closes == [1, 1], f"expected each unstarted upstream closed once, got {closes}"
    assert started == [False, False], f"expected generators never started, got {started}"


def case_webp_overflow_stream_releases_slot():
    real_max = img_wire.MAX_TRANSCODE_BYTES
    img_wire.MAX_TRANSCODE_BYTES = 1024
    created: list[_FakeResp] = []

    def handler(u: str, hdrs: dict[str, str]):
        r = _FakeResp([b"P" * 2048] + [b"Q" * 65536 for _ in range(12)], ct="image/png", delay_s=0.04)
        created.append(r)
        return r

    try:
        with _rig(handler, img_cap=2, img_wait_s=0.4) as (img_lane, _):
            with _uvicorn_app(with_middleware=True) as port:
                for i in range(2):
                    u = _url(f"webp-ovf-{i}")
                    head = _rst_mid_download(
                        port,
                        f"/img?u={quote(u, safe='')}&w=120",
                        headers={"Accept": "image/webp"},
                    )
                    assert head.startswith(b"HTTP/1.1 200"), head[:60]
                released = _wait_zero(img_lane, timeout_s=2.0)
                busy_live = img_lane.busy
            assert released and busy_live == 0, f"webp overflow disconnect leaked slot: busy={busy_live}"
            assert [r.closes for r in created] == [1, 1], [r.closes for r in created]
    finally:
        img_wire.MAX_TRANSCODE_BYTES = real_max


def case_normal_range_head_and_cached_unchanged():
    fetches: list[tuple[str, dict[str, str]]] = []
    created: list[_FakeResp] = []
    img_bytes = b"NORMAL-IMG-" + (b"N" * 4096)
    vid_bytes = bytes(range(256)) * 2000

    def handler(u: str, hdrs: dict[str, str]):
        fetches.append((u, dict(hdrs)))
        if "Range" in hdrs:
            r = _FakeResp(
                [vid_bytes[:65536], vid_bytes[65536:131072], vid_bytes[131072:196608]],
                ct="video/mp4",
                status=206,
                delay_s=0.03 if "rst-range" in u else 0.0,
                headers={
                    "Content-Range": f"bytes 0-196607/{10 * 1024 * 1024}",
                    "Content-Length": "196608",
                    "Accept-Ranges": "bytes",
                },
            )
        else:
            r = _FakeResp(
                [img_bytes[:1024], img_bytes[1024:]],
                ct="image/jpeg",
                status=200,
                delay_s=0.0,
                headers={"Content-Length": str(len(img_bytes))},
            )
        created.append(r)
        return r

    with _rig(handler, img_cap=4, video_cap=2) as (img_lane, vid_lane):
        with _uvicorn_app(with_middleware=True) as port:
            u_norm = _url("normal-cached")
            st1, h1, b1 = _http_req(port, "GET", f"/img?u={quote(u_norm, safe='')}")
            assert st1 == 200 and b1 == img_bytes and h1.get("x-img-cache") == "MISS", (st1, h1, len(b1))
            assert _wait_zero(img_lane, timeout_s=1.0), f"normal GET left slot busy: {img_lane.busy}"

            fetches_after_miss = len(fetches)
            st2, h2, b2 = _http_req(port, "GET", f"/img?u={quote(u_norm, safe='')}")
            assert st2 == 200 and b2 == img_bytes and h2.get("x-img-cache") == "HIT", (st2, h2, len(b2))
            assert len(fetches) == fetches_after_miss, "cached HIT went upstream"
            assert img_lane.busy == 0, f"cached HIT took slot: {img_lane.busy}"

            u_rng = _url("normal-range")
            st3, h3, b3 = _http_req(
                port,
                "GET",
                f"/img?u={quote(u_rng, safe='')}",
                headers={"Range": "bytes=0-196607"},
            )
            assert st3 == 206 and len(b3) == 196608 and h3.get("x-img-cache") == "BYPASS", (st3, h3, len(b3))
            assert h3.get("content-range", "").startswith("bytes 0-196607/"), h3
            assert _wait_zero(vid_lane, timeout_s=1.0) and img_lane.busy == 0, (img_lane.busy, vid_lane.busy)

            for i in range(2):
                u_rr = _url(f"rst-range-{i}")
                head = _rst_mid_download(
                    port,
                    f"/img?u={quote(u_rr, safe='')}",
                    headers={"Range": "bytes=0-196607"},
                )
                assert head.startswith(b"HTTP/1.1 206"), head[:60]
            assert _wait_zero(vid_lane, timeout_s=2.0), f"range reset leaked VIDEO_STREAM slot: {vid_lane.busy}"

            fetches_before_head = len(fetches)
            st_h, _, b_h = _http_req(port, "HEAD", f"/img?u={quote(u_norm, safe='')}")
            assert st_h == 405 and b_h == b"", (st_h, b_h)
            assert len(fetches) == fetches_before_head, (len(fetches), fetches_before_head)

        class _FakeReq:
            headers: dict[str, str] = {}
            query_params: dict[str, str] = {}

        async def _head_asgi():
            resp = await img_api.proxy_image(_FakeReq(), u=_url("direct-head-asgi"))
            sent: list[dict] = []

            async def _send(msg):
                sent.append(msg)

            async def _recv():
                await asyncio.sleep(10)
                return {"type": "http.disconnect"}

            await resp({"type": "http", "method": "HEAD", "asgi": {"spec_version": "2.3"}}, _recv, _send)
            return sent

        sent = asyncio.run(_head_asgi())
        assert sent and sent[0]["type"] == "http.response.start" and sent[0]["status"] == 200, sent
        assert img_lane.busy == 0 and vid_lane.busy == 0, (img_lane.busy, vid_lane.busy)
        assert all(r.closes == 1 for r in created), [r.closes for r in created]


_harness.run(
    case_real_uvicorn_socket_resets_release_slots,
    case_unstarted_body_releases_slot_with_starved_pool,
    case_webp_overflow_stream_releases_slot,
    case_normal_range_head_and_cached_unchanged,
)
