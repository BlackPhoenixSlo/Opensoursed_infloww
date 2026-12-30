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
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402
from PIL import Image  # noqa: E402
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
import uvicorn  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"img_sf_test_{uuid.uuid4().hex}"
os.environ["IMG_CACHE_DIR"] = str(_TMP / "cache")

import admission  # noqa: E402
import server  # noqa: E402
import img_api  # noqa: E402


class _FakeRequest:
    def __init__(self, headers: dict[str, str] | None = None, account: str = "acct-a",
                 query_params: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self.account = account
        self.query_params = query_params or {}


class _FakeResp:
    def __init__(self, chunks: list[bytes], ct: str = "image/jpeg", status: int = 200,
                 hold_s: float = 0.04, content_length: int | None = None,
                 on_close=None) -> None:
        self._chunks = chunks
        self._hold_s = hold_s
        self._on_close = on_close
        self.status_code = status
        self.headers = {"Content-Type": ct}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def iter_content(self, chunk_size: int = 65536):
        for chunk in self._chunks:
            if self._hold_s:
                time.sleep(self._hold_s)
            yield chunk

    def close(self) -> None:
        if self._on_close:
            self._on_close()


class _FakeClient:
    def __init__(self, account_id: str, handler) -> None:
        self.account_id = account_id
        self.timeout_s = 30
        self.http = self
        self._handler = handler

    def get(self, u, timeout=None, stream=False, headers=None):
        return self._handler(self.account_id, u, headers or {})


@contextlib.contextmanager
def _rig(handler, *, cap: int = 8, wait_s: float = 5.0):
    real_lane = admission.IMG_FETCH
    real_get_client = server._get_client
    real_gate = server._gate_request_account
    admission.IMG_FETCH = lane = admission.Lane("img_fetch", "NO_SUCH_ENV", cap, wait_s)
    server._gate_request_account = lambda req: getattr(req, "account", "acct-a")
    server._get_client = lambda req: _FakeClient(getattr(req, "account", "acct-a"), handler)
    try:
        yield lane
    finally:
        admission.IMG_FETCH = real_lane
        server._get_client = real_get_client
        server._gate_request_account = real_gate


async def _read_body(resp) -> bytes:
    if isinstance(resp, FileResponse):
        return Path(resp.path).read_bytes()
    it = getattr(resp, "body_iterator", None)
    if it is not None:
        parts = []
        async for chunk in it:
            parts.append(chunk if isinstance(chunk, bytes) else chunk.encode("utf-8"))
        return b"".join(parts)
    body = getattr(resp, "body", b"")
    return bytes(body)


async def _fetch(req: _FakeRequest, u: str):
    resp = await img_api.proxy_image(req, u=u)
    body = await _read_body(resp)
    return resp, body


def _url(name: str, sig: str = "s0") -> str:
    return f"https://cdn2.onlyfans.com/files/sf/{name}/photo.jpg?Policy=P&Signature={sig}&Key-Pair-Id=K1"


def case_same_key_herd_does_one_upstream_fetch():
    lock = threading.Lock()
    fetches: list[str] = []
    payload = b"JPEGDATA-" + (b"A" * 1024)

    def handler(acct, u, hdrs):
        with lock:
            fetches.append(u)
        return _FakeResp([payload[:256], payload[256:]], hold_s=0.06, content_length=len(payload))

    before_collapsed = img_api._img_cache_collapsed
    with _rig(handler, cap=8) as lane:
        async def _go():
            pairs = await asyncio.gather(*(
                _fetch(_FakeRequest(account="acct-herd"), _url("same", f"sig{i}"))
                for i in range(12)
            ))
            return [p[0] for p in pairs], [p[1] for p in pairs]

        resps, bodies = asyncio.run(_go())

    assert len(fetches) == 1, f"expected 1 upstream fetch for 12 same-key misses, got {len(fetches)}"
    assert all(b == payload for b in bodies), "mismatch in served bytes"
    caches = [r.headers.get("X-Img-Cache") for r in resps]
    assert caches.count("COLLAPSED") == 11, f"expected 11 COLLAPSED, got {caches}"
    collapsed_resps = [r for r in resps if r.headers.get("X-Img-Cache") == "COLLAPSED"]
    assert all(isinstance(r, FileResponse) for r in collapsed_resps), "collapsed responses must be FileResponse"
    assert len({id(r) for r in collapsed_resps}) == 11, "responses must be distinct objects"
    assert not any(isinstance(r, StreamingResponse) for r in collapsed_resps)
    assert img_api._img_cache_collapsed - before_collapsed == 11
    stats = img_api.admin_streams()
    assert lane.busy == 0 and lane.rejected == 0 and stats["img_inflight"] == 0


def case_different_accounts_never_share_flight_or_bytes():
    lock = threading.Lock()
    fetches: list[str] = []

    def handler(acct, u, hdrs):
        with lock:
            fetches.append(acct)
        body = f"secret-for-{acct}".encode("utf-8")
        return _FakeResp([body], hold_s=0.08, content_length=len(body))

    u = _url("shared-path", "sig1")
    with _rig(handler, cap=8) as lane:
        async def _go():
            (_, ba), (_, bb) = await asyncio.gather(
                _fetch(_FakeRequest(account="acct-A"), u),
                _fetch(_FakeRequest(account="acct-B"), u),
            )
            return ba, bb

        ba, bb = asyncio.run(_go())

    assert sorted(fetches) == ["acct-A", "acct-B"], f"expected per-account upstream fetch, got {fetches}"
    assert ba == b"secret-for-acct-A" and bb == b"secret-for-acct-B"
    assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0


def case_range_requests_bypass_single_flight():
    lock = threading.Lock()
    fetches: list[dict] = []

    def handler(acct, u, hdrs):
        with lock:
            fetches.append(dict(hdrs))
        body = b"R" * 512
        return _FakeResp([body], ct="video/mp4", status=206, hold_s=0.05, content_length=512)

    u = _url("range-video", "sig1")
    with _rig(handler, cap=8) as lane:
        free_before = lane.free()

        async def _go():
            await asyncio.gather(*(
                _fetch(
                    _FakeRequest(headers={"range": "bytes=0-511"}, account="acct-range"),
                    u,
                )
                for _ in range(3)
            ))

        asyncio.run(_go())
        assert lane.free() == free_before

    assert len(fetches) == 3, f"Range requests must not collapse into IMG_FETCH single-flight: {len(fetches)}"
    assert img_api.admin_streams().get("img_inflight", 0) == 0


def case_leader_error_abort_and_cancel_release_cleanly():
    lock = threading.Lock()
    calls = {"err": 0, "abort": 0, "cancel": 0, "f_cancel": 0}
    started_cancel = threading.Event()
    release_cancel = threading.Event()

    def handler(acct, u, hdrs):
        if "/err/" in u:
            with lock:
                calls["err"] += 1
                n = calls["err"]
            time.sleep(0.05)
            if n == 1:
                return _FakeResp([], status=502, hold_s=0.0)
            return _FakeResp([b"recovered-err"], hold_s=0.01, content_length=13)
        if "/abort/" in u:
            with lock:
                calls["abort"] += 1
                n = calls["abort"]
            if n == 1:
                return _FakeResp([b"part1", b"part2"], hold_s=0.04, content_length=10)
            return _FakeResp([b"after-abort"], hold_s=0.01, content_length=11)
        if "/cancel/" in u:
            with lock:
                calls["cancel"] += 1
                n = calls["cancel"]
            if n == 1:
                started_cancel.set()
                release_cancel.wait(timeout=2.0)
                return _FakeResp([b"late"], hold_s=0.0, content_length=4)
            return _FakeResp([b"after-cancel"], hold_s=0.01, content_length=12)
        with lock:
            calls["f_cancel"] += 1
        return _FakeResp([b"leader-ok"], hold_s=0.08, content_length=9)

    with _rig(handler, cap=4) as lane:
        async def _err_case():
            u = _url("err", "s1")
            t1 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            await asyncio.sleep(0.01)
            t2 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            r1, r2 = await asyncio.gather(t1, t2, return_exceptions=True)
            assert isinstance(r1, HTTPException) and r1.status_code == 502, r1
            assert not isinstance(r2, BaseException), r2
            assert r2[1] == b"recovered-err"

        asyncio.run(_err_case())
        assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0

        async def _abort_case():
            u = _url("abort", "s1")
            r1 = await img_api.proxy_image(_FakeRequest(account="acct-e"), u=u)
            t2 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            await asyncio.sleep(0.02)
            it = r1.body_iterator
            await it.__anext__()
            await it.aclose()
            _, b2 = await t2
            assert b2 == b"after-abort"

        asyncio.run(_abort_case())
        assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0

        async def _leader_cancel_case():
            u = _url("cancel", "s1")
            t1 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            while not started_cancel.is_set():
                await asyncio.sleep(0.005)
            t2 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            await asyncio.sleep(0.02)
            t1.cancel()
            try:
                await t1
            except asyncio.CancelledError:
                pass
            release_cancel.set()
            _, b2 = await asyncio.wait_for(t2, timeout=3.0)
            assert b2 == b"after-cancel"
            for _ in range(100):
                if lane.busy == 0:
                    break
                await asyncio.sleep(0.01)

        asyncio.run(_leader_cancel_case())
        assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0

        async def _follower_cancel_case():
            u = _url("f-cancel", "s1")
            t1 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            await asyncio.sleep(0.01)
            t2 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            t3 = asyncio.create_task(_fetch(_FakeRequest(account="acct-e"), u))
            await asyncio.sleep(0.01)
            t2.cancel()
            try:
                await t2
            except asyncio.CancelledError:
                pass
            (_, b1), (_, b3) = await asyncio.gather(t1, t3)
            assert b1 == b"leader-ok" and b3 == b"leader-ok"

        asyncio.run(_follower_cancel_case())
        assert calls["f_cancel"] == 1, f"expected 1 upstream fetch after follower cancel, got {calls['f_cancel']}"
        assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0


def case_follower_of_refused_leader_takes_its_own_turn():
    payload = b"FOLLOWER-OK"
    u = _url("refused-leader", "s1")
    with _rig(lambda a, _u, h: _FakeResp([payload], hold_s=0.0, content_length=len(payload)),
              cap=1, wait_s=0.5) as lane:
        async def _go():
            assert lane.enter("saturate")
            try:
                leader = asyncio.create_task(_fetch(_FakeRequest(account="acct-busy"), u))
                while img_api.admin_streams()["img_inflight"] == 0:
                    await asyncio.sleep(0.005)
                await asyncio.sleep(0.1)
                follower = asyncio.create_task(_fetch(_FakeRequest(account="acct-busy"), u))
                refused = (await asyncio.gather(leader, return_exceptions=True))[0]
            finally:
                lane.exit()
            return refused, (await asyncio.gather(follower, return_exceptions=True))[0]

        refused, got = asyncio.run(_go())

    assert isinstance(refused, HTTPException) and refused.status_code == 503, refused
    assert not isinstance(got, BaseException), f"follower inherited the leader's refusal: {got!r}"
    assert got[0].status_code == 200 and got[1] == payload, got
    assert lane.busy == 0 and img_api.admin_streams()["img_inflight"] == 0


def case_webp_resize_single_flight():
    buf = io.BytesIO()
    Image.new("RGB", (240, 240), (30, 120, 210)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    lock = threading.Lock()
    fetches = 0

    def handler(acct, u, hdrs):
        nonlocal fetches
        with lock:
            fetches += 1
        return _FakeResp([png_bytes], ct="image/png", hold_s=0.06, content_length=len(png_bytes))

    u = _url("webp-herd", "s1")
    with _rig(handler, cap=8) as lane:
        async def _go():
            pairs = await asyncio.gather(*(
                _fetch(
                    _FakeRequest(
                        headers={"accept": "image/webp"},
                        account="acct-w",
                        query_params={"w": "120"},
                    ),
                    u,
                )
                for _ in range(6)
            ))
            return [p[0] for p in pairs], [p[1] for p in pairs]

        resps, bodies = asyncio.run(_go())

    assert fetches == 1, f"expected 1 upstream fetch for webp resize herd, got {fetches}"
    assert sum(1 for r in resps if r.headers.get("X-Img-Cache") == "COLLAPSED") == 5
    assert all(r.media_type == "image/webp" for r in resps)
    assert all(len(b) > 0 for b in bodies)
    assert lane.busy == 0 and img_api.admin_streams()["img_inflight"] == 0


def case_oversize_uncacheable_releases_followers_early():
    big = b"Z" * (img_api._IMG_CACHE_MAX_BYTES + 1024)
    lock = threading.Lock()
    fetches = 0

    def handler(acct, u, hdrs):
        nonlocal fetches
        with lock:
            fetches += 1
        return _FakeResp([big[:65536], big[65536:]], hold_s=0.03, content_length=len(big))

    u = _url("oversize", "s1")
    with _rig(handler, cap=8) as lane:
        async def _go():
            (r1, b1), (r2, b2) = await asyncio.gather(
                _fetch(_FakeRequest(account="acct-big"), u),
                _fetch(_FakeRequest(account="acct-big"), u),
            )
            return b1, b2, r1.headers.get("X-Img-Cache"), r2.headers.get("X-Img-Cache")

        b1, b2, c1, c2 = asyncio.run(_go())

    assert fetches == 2, f"uncacheable >2MB bodies must release follower to stream directly: {fetches}"
    assert len(b1) == len(big) and len(b2) == len(big)
    assert c1 == "MISS" and c2 == "MISS"
    assert lane.busy == 0 and img_api.admin_streams().get("img_inflight", 0) == 0


@contextlib.contextmanager
def _uvicorn_app():
    app = FastAPI()
    app.include_router(img_api.router)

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


def _http_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _rst_mid_load(port: int, path: str) -> bytes:
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
    head = s.recv(4096)
    s.close()
    return head


def case_slow_leader_never_blocks_or_503s_fast_follower():
    chunk = b"S" * 65536
    chunks = [chunk] * 30
    total = len(chunk) * len(chunks)
    lock = threading.Lock()
    fetches = 0
    leader_started = threading.Event()
    stop_leader = threading.Event()

    def handler(acct, u, hdrs):
        nonlocal fetches
        with lock:
            fetches += 1
            n = fetches
        if n == 1:
            leader_started.set()
            return _FakeResp(chunks, hold_s=0.18, content_length=total)
        return _FakeResp(chunks, hold_s=0.0, content_length=total)

    u = _url("slow-leader", "s1")
    path = f"/img?u={quote(u, safe='')}"
    with _rig(handler, cap=4, wait_s=4.0) as lane:
        with _uvicorn_app() as port:
            def _slow_reader():
                s = socket.create_connection(("127.0.0.1", port), timeout=10)
                try:
                    try:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
                    except OSError:
                        pass
                    s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
                    while not stop_leader.is_set():
                        data = s.recv(16384)
                        if not data:
                            break
                        stop_leader.wait(0.16)
                finally:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    s.close()

            lt = threading.Thread(target=_slow_reader, daemon=True)
            lt.start()
            assert leader_started.wait(timeout=3.0), "leader never reached upstream"
            time.sleep(0.2)

            t0 = time.monotonic()
            st, _, body = _http_get(port, path)
            elapsed = time.monotonic() - t0
            stop_leader.set()
            lt.join(timeout=3.0)

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and (lane.busy > 0 or img_api.admin_streams()["img_inflight"] > 0):
                time.sleep(0.02)
            busy_live = lane.busy
            inflight_live = img_api.admin_streams()["img_inflight"]

    assert st == 200, f"fast follower got {st} after {elapsed:.2f}s behind slow leader (expected 200)"
    assert len(body) == total, (len(body), total)
    assert elapsed <= 2.5, f"fast follower waited {elapsed:.2f}s behind slow leader (must fall back in 1-2s)"
    assert fetches == 2, f"expected follower to fetch on its own after fallback, got {fetches}"
    assert busy_live == 0 and inflight_live == 0, (busy_live, inflight_live)


def case_real_uvicorn_leader_reset_unblocks_followers_and_future_viewers():
    slow_chunks = [b"D" * 65536 for _ in range(20)]
    payload = b"RECOVERED-" + (b"R" * 4096)
    lock = threading.Lock()
    counts: dict[str, int] = {}
    leader_streaming = threading.Event()

    def handler(acct, u, hdrs):
        with lock:
            counts[u] = counts.get(u, 0) + 1
            n = counts[u]
        if n == 1:
            if "/live-waiter/" in u:
                leader_streaming.set()
            return _FakeResp(slow_chunks, hold_s=0.06, content_length=sum(len(c) for c in slow_chunks))
        return _FakeResp([payload], hold_s=0.0, content_length=len(payload))

    with _rig(handler, cap=8, wait_s=2.5) as lane:
        with _uvicorn_app() as port:
            urls = [_url(f"rst-pic-{i}", f"s{i}") for i in range(4)]
            for u in urls:
                head = _rst_mid_load(port, f"/img?u={quote(u, safe='')}")
                assert head.startswith(b"HTTP/1.1 200"), head[:60]

            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and (lane.busy > 0 or img_api.admin_streams()["img_inflight"] > 0):
                time.sleep(0.02)
            inflight_after_4 = img_api.admin_streams()["img_inflight"]
            busy_after_4 = lane.busy

            re_results = []
            for u in urls:
                t0 = time.monotonic()
                st, _, body = _http_get(port, f"/img?u={quote(u, safe='')}")
                re_results.append((st, len(body), time.monotonic() - t0))

            u_live = _url("live-waiter", "s1")
            p_live = f"/img?u={quote(u_live, safe='')}"
            s_lead = socket.create_connection(("127.0.0.1", port), timeout=5)
            s_lead.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            s_lead.sendall(f"GET {p_live} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
            head_live = s_lead.recv(4096)
            assert head_live.startswith(b"HTTP/1.1 200"), head_live[:60]
            assert leader_streaming.wait(timeout=2.0)

            follower_out: dict[str, object] = {}

            def _run_follower():
                t0 = time.monotonic()
                st, _, body = _http_get(port, p_live)
                follower_out["st"] = st
                follower_out["body"] = body
                follower_out["dt"] = time.monotonic() - t0

            ft = threading.Thread(target=_run_follower, daemon=True)
            ft.start()
            time.sleep(0.1)
            s_lead.close()
            ft.join(timeout=5.0)

            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and (lane.busy > 0 or img_api.admin_streams()["img_inflight"] > 0):
                time.sleep(0.02)
            busy_end = lane.busy
            inflight_end = img_api.admin_streams()["img_inflight"]

    assert inflight_after_4 == 0 and busy_after_4 == 0, (
        f"4 leader socket resets leaked state: busy={busy_after_4} img_inflight={inflight_after_4} re={re_results}"
    )
    assert all(st == 200 and n == len(payload) and dt < 0.8 for st, n, dt in re_results), re_results
    assert follower_out.get("st") == 200 and follower_out.get("body") == payload, follower_out
    assert float(follower_out["dt"]) < 0.9, (
        f"follower took {follower_out['dt']:.2f}s after leader reset (flight was not ended on response exit)"
    )
    assert busy_end == 0 and inflight_end == 0, (busy_end, inflight_end)

    async def _unstarted_body_releases_flight():
        lim = anyio.to_thread.current_default_thread_limiter()
        orig = lim.total_tokens
        gate = threading.Event()
        entered = threading.Event()

        def _hog():
            entered.set()
            gate.wait(timeout=5.0)

        with _rig(lambda a, u, h: _FakeResp([b"ok"], hold_s=0.0, content_length=2), cap=2, wait_s=1.0) as l2:
            resp = await img_api.proxy_image(_FakeRequest(account="acct-unstarted"), u=_url("unstarted-sf", "s1"))
            assert l2.busy == 1 and img_api.admin_streams()["img_inflight"] == 1
            lim.total_tokens = 1
            hog = asyncio.create_task(anyio.to_thread.run_sync(_hog))
            while not entered.is_set():
                await asyncio.sleep(0.005)
            try:
                async def _disc():
                    return {"type": "http.disconnect"}

                async def _noop(msg):
                    pass

                await asyncio.wait_for(
                    resp({"type": "http", "method": "GET", "asgi": {"spec_version": "2.3"}}, _disc, _noop),
                    timeout=2.0,
                )
                return l2.busy, img_api.admin_streams()["img_inflight"]
            finally:
                gate.set()
                await hog
                lim.total_tokens = orig

    u_busy, u_inflight = asyncio.run(_unstarted_body_releases_flight())
    assert u_busy == 0 and u_inflight == 0, f"unstarted body leaked slot={u_busy} flight={u_inflight}"


_harness.run(
    case_same_key_herd_does_one_upstream_fetch,
    case_different_accounts_never_share_flight_or_bytes,
    case_range_requests_bypass_single_flight,
    case_leader_error_abort_and_cancel_release_cleanly,
    case_follower_of_refused_leader_takes_its_own_turn,
    case_webp_resize_single_flight,
    case_oversize_uncacheable_releases_followers_early,
    case_slow_leader_never_blocks_or_503s_fast_follower,
    case_real_uvicorn_leader_reset_unblocks_followers_and_future_viewers,
)
