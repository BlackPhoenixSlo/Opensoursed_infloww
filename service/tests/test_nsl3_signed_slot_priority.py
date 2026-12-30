#!/usr/bin/env python3
from __future__ import annotations

import _harness

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
os.environ["OF_CALL_STATS_PATH"] = ""

LOCK = threading.Lock()
HOLD_STARTED = threading.Semaphore(0)
HOLD_RELEASE = threading.Event()


class _FakeOF(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/hash"):
            return self._reply(b"HASH")
        if path == "/api2/v2/bg_slow":
            time.sleep(0.15)
            return self._reply(b'{"list":[]}')
        if path == "/api2/v2/hold":
            HOLD_STARTED.release()
            HOLD_RELEASE.wait(5)
            return self._reply(b"{}")
        return self._reply(b"{}")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n) if n else b"{}"
        req = json.loads(raw or b"{}")
        return self._reply(json.dumps({"id": 9001, "text": req.get("text", "")}).encode())


SRV = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOF)
SRV.daemon_threads = True
threading.Thread(target=SRV.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{SRV.server_port}"
os.environ["OF_API_ORIGIN"] = URL

import of_client
import of_write
import run_decide
from of_client import INTERACTIVE_READ, OFClient, OFSessionRetired, OFSignedPoolBusy, OUTBOUND_TEXT_GUARD, READ_TIMING
from of_session_registry import Registry

assert of_client.OF_WEB_ORIGIN == URL, of_client.OF_WEB_ORIGIN


def _reset():
    global HOLD_STARTED, HOLD_RELEASE
    HOLD_STARTED = threading.Semaphore(0)
    HOLD_RELEASE = threading.Event()


def _make_client(reg: Registry) -> OFClient:
    with patch.object(Registry, "_instance", reg):
        return OFClient({
            "headers": {"user_id": "55101", "x_bc": "bc", "x_of_rev": "rev", "user_agent": "ua"},
            "signing": {"signed_ok_at": "2026-12-29T00:00:00Z", "rules": {
                "static_param": "s", "start": "a", "end": "b",
                "checksum_indexes": [0], "checksum_constant": 1,
            }},
            "cookies": [],
        })


def case_human_send_never_starves_behind_background_gets():
    _reset()
    reg = Registry()
    c = _make_client(reg)
    c.SIGNED_WAIT_S = 0.4
    stop = threading.Event()

    def bg_worker():
        while not stop.is_set():
            try:
                c.get(URL + "/api2/v2/bg_slow")
            except Exception:
                break

    threads = [threading.Thread(target=bg_worker, daemon=True) for _ in range(10)]
    try:
        assert c.get(URL + "/api2/v2/ok").status_code == 200
        for t in threads:
            t.start()
        time.sleep(0.2)
        waits_ms = []
        for i in range(6):
            timing: dict = {}
            tok = READ_TIMING.set(timing)
            try:
                t0 = time.monotonic()
                res = c.send_message(10001, f"human-{i}", auto_tag=False)
                dt = (time.monotonic() - t0) * 1000
            finally:
                READ_TIMING.reset(tok)
            assert res["id"] == 9001, res
            waits_ms.append(timing.get("signed_wait_s", 0.0) * 1000)
            assert dt < 200, f"human send stalled {dt:.1f}ms behind bg GETs"
        assert max(waits_ms) < 25, f"human send waited on signed slots: {waits_ms}"
    finally:
        stop.set()
        for t in threads:
            t.join(2)
        reg.drain()


def case_automation_write_does_not_take_human_express_slots():
    _reset()
    reg = Registry()
    c = _make_client(reg)
    c.SIGNED_WAIT_S = 0.15
    holders = [threading.Thread(target=lambda: c.get(URL + "/api2/v2/hold")) for _ in range(c.SIGNED_SLOTS)]
    try:
        assert c.get(URL + "/api2/v2/ok").status_code == 200
        for t in holders:
            t.start()
        for _ in range(c.SIGNED_SLOTS):
            assert HOLD_STARTED.acquire(timeout=5)
        for ctx_var, val in ((OUTBOUND_TEXT_GUARD, lambda s: s), (of_write._RUN_WRITE, run_decide.RunWrites())):
            tok = ctx_var.set(val)
            try:
                try:
                    c.send_message(10001, "auto-blocked", auto_tag=False)
                    raise AssertionError("automation write consumed human express slot")
                except OFSignedPoolBusy:
                    pass
            finally:
                ctx_var.reset(tok)
        res = c.send_message(10001, "human-express", auto_tag=False)
        assert res["id"] == 9001, res
    finally:
        HOLD_RELEASE.set()
        for t in holders:
            if t.ident:
                t.join(5)
        reg.drain()


def case_interactive_read_beats_background_get_queue():
    _reset()
    reg = Registry()
    c = _make_client(reg)
    c.SIGNED_WAIT_S = 1.5
    stop = threading.Event()

    def bg_worker():
        while not stop.is_set():
            try:
                c.get(URL + "/api2/v2/bg_slow")
            except Exception:
                break

    threads = [threading.Thread(target=bg_worker, daemon=True) for _ in range(10)]
    try:
        assert c.get(URL + "/api2/v2/ok").status_code == 200
        for t in threads:
            t.start()
        time.sleep(0.2)
        tok = INTERACTIVE_READ.set(True)
        try:
            for _ in range(4):
                r = c.get(URL + "/api2/v2/ok")
                assert r.status_code == 200
        finally:
            INTERACTIVE_READ.reset(tok)
    finally:
        stop.set()
        for t in threads:
            t.join(2)
        reg.drain()


def case_background_waiters_wake_once_the_priority_waiter_is_served():
    bg_n = 6
    for _ in range(3):
        pool = of_client._SignedSlotPool(bg_n + 1, 0)
        for _ in range(bg_n + 1):
            pool.acquire_slot(0)
        def waiter(priority: bool):
            pool.acquire_slot(time.monotonic() + 60, priority=priority)

        threads = [threading.Thread(target=waiter, args=(i == bg_n,), daemon=True) for i in range(bg_n + 1)]
        for t in threads:
            t.start()
        parked_by = time.monotonic() + 30
        while len(pool._cv._waiters) < bg_n + 1:
            assert time.monotonic() < parked_by, "waiters never parked"
            time.sleep(0.001)
        with pool._cv:
            for _ in range(bg_n + 1):
                pool.release_slot("shared")
        served_by = time.monotonic() + 10
        for t in threads:
            t.join(max(0.0, served_by - time.monotonic()))
        assert not any(t.is_alive() for t in threads), "waiters slept beside free slots"


def case_retire_wakes_waiters_immediately():
    _reset()
    reg = Registry()
    c = _make_client(reg)
    c.SIGNED_WAIT_S = 30
    holders = [threading.Thread(target=lambda: c.get(URL + "/api2/v2/hold")) for _ in range(c.SIGNED_SLOTS)]
    out = {}

    def bg_waiter():
        t0 = time.monotonic()
        try:
            c.get(URL + "/api2/v2/ok")
            out["err"] = None
        except OFSessionRetired as e:
            out["err"] = str(e)
        out["s"] = time.monotonic() - t0

    w = threading.Thread(target=bg_waiter)
    try:
        assert c.get(URL + "/api2/v2/ok").status_code == 200
        for t in holders:
            t.start()
        for _ in range(c.SIGNED_SLOTS):
            assert HOLD_STARTED.acquire(timeout=5)
        w.start()
        time.sleep(0.05)
        c.close_signed_sessions()
        w.join(3)
        assert out.get("err") and out["s"] < 0.5, out
    finally:
        HOLD_RELEASE.set()
        for t in holders + [w]:
            if t.ident:
                t.join(5)
        reg.drain()


if __name__ == "__main__":
    try:
        _harness.run()
    finally:
        SRV.shutdown()
        SRV.server_close()
