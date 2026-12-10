import _harness  # noqa: F401  (first: temp DB + sys.path)

import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
os.environ["OF_CALL_STATS_PATH"] = ""

import client_pool
import of_managed_session
import of_session_registry
from curl_cffi import Curl
from curl_cffi.const import CurlOpt
from of_client import OFSessionRetired
from of_managed_session import ManagedSession
from of_session_registry import Life, Registry, Slot

_OPEN = set()
_OPEN_LOCK = threading.Lock()
_STREAM_GO = threading.Event()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        with _OPEN_LOCK:
            _OPEN.add(self.client_address)

    def finish(self):
        with _OPEN_LOCK:
            _OPEN.discard(self.client_address)
        super().finish()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        if self.path == "/held-body":
            self.wfile.flush()
            _STREAM_GO.wait(5)
        self.wfile.write(b"ab")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.do_GET()


_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
_server.daemon_threads = True
threading.Thread(target=_server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{_server.server_port}"


class _Curl:
    closed = False

    def close(self):
        self.closed = True


def _quiet_registry():
    return Registry(interval=3600)


def _sockets_closed(timeout=2):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        with _OPEN_LOCK:
            if not _OPEN:
                return True
        time.sleep(0.01)
    return False


def _rejected(session):
    try:
        session.get(URL + "/late")
    except OFSessionRetired:
        return True
    return False


def case_idle_handle_survives_359s_and_is_swept_at_360s():
    reg = _quiet_registry()
    clock = SimpleNamespace(now=1000.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now, time=time.time)
    try:
        assert reg.age == 360, reg.age
        s = Slot(Life())
        s.curl = curl = _Curl()
        s.state, s.last = "IDLE", 1000.0
        reg.add(s)
        with patch.object(of_session_registry, "time", fake_time):
            for idle in (120, 290, 359.9):
                clock.now = 1000.0 + idle
                assert not reg.retire(s) and s.curl is curl and not curl.closed, idle
            clock.now = 1360.0
            assert reg.retire(s) and s.curl is None and curl.closed
    finally:
        reg.stop_event.set()
        reg.thread.join(2)


def case_handles_never_reuse_a_connection_past_the_idle_age():
    reg = _quiet_registry()
    session = ManagedSession(registry=reg)
    seen = []
    real = Curl.setopt

    def setopt(self, option, value):
        if option == CurlOpt.MAXAGE_CONN:
            seen.append(value)
        return real(self, option, value)

    try:
        with patch.object(Curl, "setopt", setopt):
            session.get(URL + "/a")
        assert seen == [360], seen
    finally:
        session.drain()
        reg.shutdown()


def _client():
    from of_client import OFClient

    rules = dict(static_param="l", start="a", end="b", checksum_indexes=[0], checksum_constant=1)
    return OFClient(dict(
        headers=dict(user_id="101", x_bc="l", x_of_rev="l", user_agent="l"),
        signing=dict(signed_ok_at=1, rules=rules),
        cookies=[],
    ))


def case_retired_client_drops_pooled_connections_at_once():
    client = _client()
    session = client.http
    session.get(URL + "/a")
    (slot,) = session._slots
    assert slot.curl is not None
    client.close_signed_sessions()
    assert slot.curl is None and slot.state == "EMPTY", "old-proxy handle kept after retire"
    assert _sockets_closed(), "idle old-proxy socket still open after retire"
    assert _rejected(session), "retired client accepted a new lease"
    session.drain()


def case_cutover_lets_a_reserved_lease_finish_then_closes_its_socket():
    client = _client()
    session = client.http
    session.get(URL + "/warm")
    (slot,) = session._slots
    reserved, go, out = threading.Event(), threading.Event(), []
    worker = threading.Thread(target=lambda: out.append(session.get(URL + "/a").status_code))

    def hold(s, generation):
        if threading.current_thread() is worker:
            reserved.set()
            go.wait(5)

    session.registry.hooks["reserved"] = hold
    try:
        worker.start()
        assert reserved.wait(5)
        client.close_signed_sessions()
        assert slot.curl is not None, "retire closed a handle a lease still owns"
        assert _rejected(session), "retired client accepted a new lease mid-cutover"
        go.set()
        worker.join(5)
        assert out == [200], out
        assert slot.curl is None and slot.state == "EMPTY"
        assert _sockets_closed(), "old socket kept after the in-flight lease released"
    finally:
        go.set()
        session.registry.hooks.pop("reserved", None)
        session.drain()


def case_cutover_lets_a_pinned_stream_finish_then_closes_its_socket():
    _STREAM_GO.clear()
    client = _client()
    session = client.http
    try:
        response = session.get(URL + "/held-body", stream=True)
        assert any(s.pins for s in session._slots)
        client.close_signed_sessions()
        assert _rejected(session), "retired client accepted a new lease while a stream was pinned"
        with _OPEN_LOCK:
            assert _OPEN, "pinned stream socket closed before the body was read"
        _STREAM_GO.set()
        assert b"".join(response.iter_content()) == b"ab"
        response.close()
        assert all(s.curl is None and not s.pins for s in session._slots), "stream release kept the handle"
        assert _sockets_closed(), "stream socket kept after release"
    finally:
        _STREAM_GO.set()
        session.drain()


def case_evict_retires_the_old_client_before_a_replacement_can_publish():
    client = _client()
    saw = []
    real = client.close_signed_sessions

    def close():
        saw.append(client_pool._LOCK.locked())
        real()

    client.close_signed_sessions = close
    saved = dict(client_pool._POOL)
    client_pool._POOL.clear()
    client_pool._POOL["acct"] = client
    try:
        client_pool.evict("acct")
        assert saw == [True], "old client retired after the pool lock was released"
    finally:
        client_pool._POOL.clear()
        client_pool._POOL.update(saved)
        client.http.drain()


def _ages_and_connects(session, method):
    seen = []
    real = Curl.setopt

    def setopt(self, option, value):
        if option == CurlOpt.MAXAGE_CONN:
            seen.append(value)
        return real(self, option, value)

    with patch.object(Curl, "setopt", setopt):
        session.request(method, URL + "/x", **({"json": {}} if method == "POST" else {}))
    return seen, session.registry.timings[-1]["connects"]


def case_stale_write_gets_a_fresh_socket_reads_stay_warm():
    reg = _quiet_registry()
    session = ManagedSession(registry=reg)
    try:
        with patch.object(of_managed_session, "FRESH_WRITE_IDLE_S", 1):
            session.get(URL + "/cold")
            time.sleep(1.5)
            assert _ages_and_connects(session, "POST") == ([360, 1], 1)
            assert _ages_and_connects(session, "POST") == ([360, 1], 0)
            time.sleep(1.5)
            assert _ages_and_connects(session, "GET") == ([360], 0)
    finally:
        session.drain()
        reg.shutdown()


def case_live_client_keeps_its_handle_between_requests():
    client = _client()
    session = client.http
    try:
        session.get(URL + "/a")
        (slot,) = session._slots
        handle = slot.curl
        session.get(URL + "/b")
        assert session._slots == [slot] and slot.curl is handle
    finally:
        session.drain()


def case_failed_stream_never_resets_a_handle_another_lease_took():
    reg = _quiet_registry()
    session = ManagedSession(registry=reg)
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    dead_url = f"http://127.0.0.1:{dead.getsockname()[1]}/x"
    dead.close()
    reserved, go, out, resets = threading.Event(), threading.Event(), [], []
    worker = threading.Thread(target=lambda: out.append(session.get(URL + "/b").status_code))
    real_finish, real_reset = of_managed_session.StreamState.finish, Curl.reset

    def finish(state):
        real_finish(state)
        if not worker.is_alive() and not out:
            worker.start()
            assert reserved.wait(5)

    def hold(s, generation):
        if threading.current_thread() is worker:
            reserved.set()
            go.wait(5)

    def reset(c):
        if reserved.is_set() and not go.is_set():
            resets.append(c)
        return real_reset(c)

    try:
        session.get(URL + "/warm")
        (slot,) = session._slots
        reg.hooks["reserved"] = hold
        with patch.object(of_managed_session.StreamState, "finish", finish), patch.object(Curl, "reset", reset):
            try:
                session.get(dead_url, stream=True)
            except Exception:
                pass
            else:
                raise AssertionError("dead stream did not fail")
            assert resets == [], "failed stream reset a handle another lease owns"
            assert slot.active == 1 and slot.state == "LEASED" and not slot.pins, vars(slot)
            go.set()
            worker.join(5)
        assert out == [200], out
        assert session._slots == [slot] and not slot.active and not slot.pins and slot.state == "IDLE", vars(slot)
    finally:
        go.set()
        reg.hooks.pop("reserved", None)
        session.drain()
        reg.shutdown()


_harness.run()
