import _harness  # noqa: F401  (first: temp DB + sys.path)

import os
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
os.environ["OF_CALL_STATS_PATH"] = ""

from curl_cffi.requests.exceptions import ConnectionError as CurlConnectionError
from of_managed_session import ManagedSession
from of_session_registry import Registry

_SEEN = Counter()
_LOCK = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _count(self):
        with _LOCK:
            _SEEN[(self.command, self.path)] += 1

    def _ok(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def do_GET(self):
        self._count()
        self._ok()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._count()
        if self.path == "/drop-ack":
            self.close_connection = True
            return
        if self.path == "/moved":
            self.send_response(307)
            self.send_header("Location", "/moved-here")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._ok()


_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
_server.daemon_threads = True
threading.Thread(target=_server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{_server.server_port}"


def _session():
    reg = Registry(interval=3600)
    return reg, ManagedSession(registry=reg)


def case_lost_ack_on_a_reused_socket_is_sent_once_and_fails():
    reg, session = _session()
    try:
        session.get(URL + "/warm")
        assert reg.timings[-1]["connects"] == 1
        try:
            session.post(URL + "/drop-ack", json={"text": "hi"})
        except CurlConnectionError:
            pass
        else:
            raise AssertionError("lost ack read as a success")
        assert _SEEN[("POST", "/drop-ack")] == 1, f"fan got {_SEEN[('POST', '/drop-ack')]} sends"
        session.get(URL + "/after")
        assert reg.timings[-1]["connects"] == 0, "write's fresh-connect leaked into the next read"
    finally:
        session.drain()
        reg.shutdown()


def case_write_redirect_is_returned_not_followed():
    reg, session = _session()
    try:
        session.get(URL + "/warm")
        for stream in (False, True):
            r = session.post(URL + "/moved", json={"text": "hi"}, stream=stream)
            assert r.status_code == 307, (stream, r.status_code)
            r.close()
        assert _SEEN[("POST", "/moved")] == 2 and _SEEN[("POST", "/moved-here")] == 0, dict(_SEEN)
        session.get(URL + "/after")
        assert reg.timings[-1]["connects"] == 0
    finally:
        session.drain()
        reg.shutdown()


def case_write_connects_fresh_reads_around_it_stay_warm():
    reg, session = _session()
    try:
        session.get(URL + "/warm")
        session.get(URL + "/warm2")
        reused = reg.timings[-1]
        session.post(URL + "/send", json={"text": "hi"})
        fresh = reg.timings[-1]
        session.get(URL + "/after")
        after = reg.timings[-1]
        assert (reused["connects"], fresh["connects"], after["connects"]) == (0, 1, 0), (reused, fresh, after)
        print(f"loopback: reused total {reused['total_s'] * 1000:.2f} ms, fresh-write total {fresh['total_s'] * 1000:.2f} ms, connect {fresh['connect_s'] * 1000:.2f} ms")
    finally:
        session.drain()
        reg.shutdown()


_harness.run()
