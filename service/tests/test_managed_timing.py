import _harness  # noqa: F401  (first: temp DB + sys.path)

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
os.environ["OF_CALL_STATS_PATH"] = ""

import of_managed_session
from of_managed_session import ManagedSession
from of_session_registry import Registry


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ab")


_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
_server.daemon_threads = True
threading.Thread(target=_server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{_server.server_port}"


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _session():
    registry = Registry(age=10**6)
    return registry, ManagedSession(registry=registry)


def _close(registry, session):
    session.drain()
    registry.shutdown()


def _stream(session, path, out):
    response = session.get(URL + path, stream=True)
    try:
        out.append(b"".join(response.iter_content()))
    finally:
        response.close()


def _lease_boom(*_):
    raise RuntimeError("lease boom")


def case_idle_is_per_handle_and_never_stale():
    registry, session = _session()
    base = time.monotonic()
    clock = _Clock(base)
    fake_time = SimpleNamespace(monotonic=clock, time=time.time, sleep=time.sleep)
    try:
        with patch.object(of_managed_session, "time", fake_time):
            session.get(URL + "/a/1")
            clock.now = base + 3
            session.upkeep()
            clock.now = base + 7.5
            session.get(URL + "/a/2")
            out = []
            _stream(session, "/s/3", out)
            assert out == [b"ab"], out
            registry.hooks["reserved"] = _lease_boom
            try:
                session.delete(URL + "/x/4")
            except RuntimeError:
                pass
            else:
                raise AssertionError("failed lease did not raise")
            registry.hooks.clear()
            clock.now = base + 10
            session.get(URL + "/b/5")
        assert getattr(session._managed_local, "timing", None) is None
        cold, warm, streamed, last = rows = list(registry.timings)
        assert [r["path"] for r in rows] == ["GET /a/{}", "GET /a/{}", "GET /s/{}", "GET /b/{}"], rows
        assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows), rows
        assert cold["idle_s"] is None and cold["connects"] == 1, cold
        assert warm["idle_s"] == 7.5 and warm["connects"] == 0, "upkeep must not reset idle"
        assert streamed["idle_s"] == 0.0 and streamed["connects"] == 0, "stream must reuse the warm handle"
        assert last["idle_s"] == 2.5 and last["connects"] == 0, last
        assert warm["http"] == 2 and warm["total_s"] >= warm["ttfb_s"] >= warm["connect_s"] >= 0, warm
    finally:
        _close(registry, session)


def case_fresh_handle_after_sweep_has_no_idle():
    registry, session = _session()
    try:
        session.get(URL + "/a/1")
        (slot,) = session._slots
        assert registry.retire(slot, terminal=True)
        session.get(URL + "/a/2")
        assert [r["idle_s"] for r in registry.timings] == [None, None], list(registry.timings)
    finally:
        _close(registry, session)


class _Boom:
    def append(self, row):
        raise RuntimeError("telemetry boom")


def case_telemetry_failure_never_breaks_requests():
    registry, session = _session()
    registry.timings = _Boom()
    try:
        assert session.get(URL + "/a/1").content == b"ab"
        out = []
        worker = threading.Thread(target=_stream, args=(session, "/s/2", out), daemon=True)
        worker.start()
        worker.join(5)
        assert not worker.is_alive() and out == [b"ab"], out
    finally:
        _close(registry, session)


def case_ring_is_bounded():
    registry = Registry(age=10**6)
    try:
        assert registry.timings.maxlen == 1024
    finally:
        registry.shutdown()


_harness.run()
