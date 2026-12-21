import _harness  # noqa: F401  (first: temp DB + sys.path)

import gc
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
os.environ["OF_CALL_STATS_PATH"] = ""

import of_client
import of_upload
from of_managed_session import ManagedSession
from of_session_registry import Registry

_CONNS = []
_SEEN = []
_BODY = os.urandom(4096)
_BIG = os.urandom(256 * 1024)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        _CONNS.append(self.client_address)

    def do_GET(self):
        _SEEN.append(("GET", self.path, None))
        body = _BIG * 64 if self.path == "/big" else _BODY
        self.send_response(200)
        self.send_header("Content-Length", str(len(body) + (1000 if self.path == "/cut" else 0)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        if self.path == "/cut":
            self.close_connection = True

    def do_POST(self):
        _SEEN.append(("POST", self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("ETag", f'"{self.path[1:]}"')
        self.send_header("Content-Length", "0")
        self.end_headers()


_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
_server.daemon_threads = True
threading.Thread(target=_server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{_server.server_port}"


def _session():
    registry = Registry(interval=3600)
    return registry, ManagedSession(registry=registry)


def _read_stream(session, path):
    response = session.get(URL + path, stream=True)
    try:
        return b"".join(response.iter_content())
    finally:
        response.close()


def case_consecutive_stream_gets_reuse_one_connection():
    registry, session = _session()
    try:
        before = len(_CONNS)
        for i in range(5):
            assert _read_stream(session, f"/img/{i}") == _BODY
        connects = [r["connects"] for r in registry.timings]
        assert connects == [1, 0, 0, 0, 0], connects
        assert len(_CONNS) - before == 1, "each stream opened its own socket"
        assert len(session._slots) == 1
    finally:
        session.drain()
        registry.shutdown()


def case_stream_handle_comes_back_clean_and_warm():
    registry, session = _session()
    try:
        _read_stream(session, "/img/a")
        (slot,) = session._slots
        assert slot.state == "IDLE" and slot.clean and not slot.pins and not slot.active, vars(slot)
        before = len(_SEEN)
        session.post(URL + "/write", data=b"xy")
        assert _SEEN[before:] == [("POST", "/write", b"xy")], _SEEN[before:]
        assert session.get(URL + "/plain").content == _BODY
        assert [r["connects"] for r in registry.timings] == [1, 1, 0], list(registry.timings)
    finally:
        session.drain()
        registry.shutdown()


def case_open_stream_pins_its_slot_until_closed():
    registry, session = _session()
    try:
        response = session.get(URL + "/img/held", stream=True)
        (slot,) = session._slots
        assert slot.pins == 1 and slot.state == "STREAMING", vars(slot)
        assert session.get(URL + "/plain").content == _BODY
        assert len(session._slots) == 2, "a request reused a handle an open stream owns"
        assert b"".join(response.iter_content()) == _BODY
        response.close()
        assert slot.state == "IDLE" and not slot.pins and slot.clean, vars(slot)
    finally:
        session.drain()
        registry.shutdown()


class _Uploader(of_upload.UploadMixin):
    timeout_s = 30

    def __init__(self, parts):
        self.http = ManagedSession()
        self.parts = parts

    def request_signed_upload(self, **kw):
        return {"key": "k", "uploadToken": "t", "uploadId": "u",
                "keys": [{"part": n, "putUrl": f"{URL}/{n}"} for n in range(1, self.parts + 1)]}

    def finish_signed_upload(self, *, parts, **kw):
        self.finished = parts
        return {"ETag": "e"}

    def _claim_uploaded(self, **kw):
        return {"ready": True, "rejected": False, "error": None, "send_with": [{}], "claim": {}}


def _upload(parts, workers):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "f.bin"
        path.write_bytes(b"\0" * (100 * (parts - 1) + 10))
        up = _Uploader(parts)
        before = len(_CONNS)
        try:
            with patch.object(of_upload, "_PART_SIZE", 100), \
                    patch.object(of_upload, "_PART_CONCURRENCY", workers):
                assert up.upload_media(path, check_dedupe=False)["ready"]
        finally:
            up.http.drain()
        assert up.finished == [{"ETag": str(n), "PartNumber": n} for n in range(1, parts + 1)], up.finished
        return len(_CONNS) - before


def case_upload_parts_share_one_connection_per_worker():
    assert _upload(6, 1) == 1, "each part opened its own socket"
    assert _upload(12, 3) <= 3


def case_upload_workers_share_one_proxy_snapshot():
    seen = []
    real = of_client.requests.Session

    def recording(*a, proxies=None, **kw):
        seen.append(dict(proxies or {}))
        current.http.proxies.clear()
        current.http.proxies["https"] = f"http://moved-{len(seen)}.invalid:1"
        return real(*a, **kw)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "f.bin"
        path.write_bytes(b"\0" * 910)
        current = _Uploader(10)
        current.http.proxies["https"] = "http://first.invalid:1"
        try:
            with patch.object(of_upload, "_PART_SIZE", 100), \
                    patch.object(of_upload, "_PART_CONCURRENCY", 3), \
                    patch.object(of_client.requests, "Session", recording):
                assert current.upload_media(path, check_dedupe=False)["ready"]
        finally:
            current.http.proxies.clear()
            current.http.drain()
    assert seen and all(p == {"https": "http://first.invalid:1"} for p in seen), seen


def _posts():
    return sum(1 for m, _, _ in _SEEN if m == "POST")


def _after_abort_a_write_gets_one_fresh_socket(registry, session):
    until = time.monotonic() + 5
    while any(sl.pins or sl.active for sl in session._slots) and time.monotonic() < until:
        registry.finish_completed_streams(session)
        time.sleep(0.01)
    before = _posts()
    session.post(URL + "/after", data=b"z")
    assert _posts() - before == 1, "write sent more or less than once"
    assert registry.timings[-1]["connects"] == 1, list(registry.timings)[-1]
    assert all(sl.state == "IDLE" and sl.clean and not sl.pins for sl in session._slots), \
        [vars(sl) for sl in session._slots]


def case_closing_a_large_stream_after_one_chunk():
    registry, session = _session()
    try:
        response = session.get(URL + "/big", stream=True)
        assert next(response.iter_content())
        response.close()
        _after_abort_a_write_gets_one_fresh_socket(registry, session)
    finally:
        session.drain()
        registry.shutdown()


def case_an_unread_stream_buffers_a_bounded_amount_then_reads_whole():
    import of_session_stream

    registry, session = _session()
    try:
        response = session.get(URL + "/big", stream=True)
        time.sleep(0.5)
        held = sum(len(c) for c in list(response.queue.queue) if isinstance(c, bytes))
        assert held <= of_session_stream.STREAM_BUFFER_BYTES + 256 * 1024, held
        assert b"".join(response.iter_content()) == _BIG * 64
        response.close()
    finally:
        session.drain()
        registry.shutdown()


def case_dropping_an_unread_stream():
    registry, session = _session()
    try:
        response = session.get(URL + "/big", stream=True)
        del response
        gc.collect()
        _after_abort_a_write_gets_one_fresh_socket(registry, session)
    finally:
        session.drain()
        registry.shutdown()


def case_server_cuts_the_stream_mid_body():
    registry, session = _session()
    try:
        response = session.get(URL + "/cut", stream=True)
        try:
            b"".join(response.iter_content())
        except Exception:
            pass
        else:
            raise AssertionError("cut body read as complete")
        response.close()
        _after_abort_a_write_gets_one_fresh_socket(registry, session)
    finally:
        session.drain()
        registry.shutdown()


def case_streamed_write_on_a_warm_socket_connects_fresh():
    registry, session = _session()
    try:
        session.get(URL + "/warm")
        before = _posts()
        response = session.post(URL + "/w", data=b"x", stream=True)
        b"".join(response.iter_content())
        response.close()
        assert _posts() - before == 1
        assert registry.timings[-1]["connects"] == 1, "warm socket reused for a streamed write"
    finally:
        session.drain()
        registry.shutdown()


_harness.run()
