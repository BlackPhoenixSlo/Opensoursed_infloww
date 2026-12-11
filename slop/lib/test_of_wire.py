from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

import pytest

from slop.lib import of_wire

AID = "7"
THREAD = "GET /api2/v2/chats/{id}/messages"


def _get(fake, fan: int) -> int:
    req = urllib.request.Request(f"{fake.origin}/api2/v2/chats/{fan}/messages?limit=10", headers={"User-ID": AID})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        assert json.loads(e.read()) == of_wire.TOO_MANY_BODY
        return e.code


def test_rate_window_sixth_read_in_window_is_429():
    with of_wire.FakeOF(latency_s=0.0) as fake:
        fake.messages[AID] = {f: [] for f in range(1, 9)}
        fake.rate_window[(AID, THREAD)] = (5, 1.0)
        assert [_get(fake, f) for f in range(1, 7)] == [200] * 5 + [429]
        assert [c["status"] for c in fake.calls] == [200] * 5 + [429]


def test_rate_window_rolls():
    fake = of_wire.FakeOF(latency_s=0.0)
    key = (AID, THREAD)
    fake.rate_window[key] = (5, 1.0)
    assert [fake.window_ok(key, t) for t in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5)] == [True] * 5 + [False]
    assert fake.window_ok(key, 1.05)
    assert not fake.window_ok(key, 1.06)
    assert fake.window_ok(key, 1.25)
    assert fake.window_ok(("8", THREAD), 1.25)


def test_no_rate_knobs_never_429():
    with of_wire.FakeOF(latency_s=0.0) as fake:
        fake.messages[AID] = {f: [] for f in range(1, 9)}
        assert [_get(fake, f) for f in range(1, 9)] == [200] * 8


def test_min_gap_429_spends_no_window_hit():
    with of_wire.FakeOF(latency_s=0.0) as fake:
        fake.messages[AID] = {f: [] for f in range(1, 9)}
        fake.min_gap[(AID, THREAD)] = 60.0
        fake.rate_window[(AID, THREAD)] = (5, 60.0)
        assert [_get(fake, f) for f in range(1, 4)] == [200, 429, 429]
        assert len(fake._window_hits[(AID, THREAD)]) == 1


def _post(fake, fan: int, text: str):
    req = urllib.request.Request(f"{fake.origin}/api2/v2/chats/{fan}/messages", method="POST",
                                 data=json.dumps({"text": text}).encode(),
                                 headers={"User-ID": AID, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()
        return r.status


@pytest.mark.parametrize("mode, error", [("close", (http.client.RemoteDisconnected, urllib.error.URLError,
                                                    ConnectionError)),
                                         ("cut", http.client.IncompleteRead)])
def test_drop_ack_records_the_send_and_never_answers(mode, error):
    with of_wire.FakeOF(latency_s=0.0) as fake:
        fake.messages[AID] = {5: []}
        fake.drop_ack[(AID, "POST /api2/v2/chats/{id}/messages")] = [mode]
        with pytest.raises(error):
            _post(fake, 5, "a")
        assert _post(fake, 5, "b") == 200
        assert [s["text"] for s in fake.sends[AID]] == ["a", "b"]
        assert [m["text"] for m in fake.messages[AID][5]] == ["b", "a"]
        assert [c.get("dropped") for c in fake.calls] == [mode, None]


def _status(fake, fan: int) -> int:
    req = urllib.request.Request(f"{fake.origin}/api2/v2/chats/{fan}/messages?limit=10", headers={"User-ID": AID})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_path_scoped_status_and_hold_hit_only_that_chat():
    with of_wire.FakeOF(latency_s=0.0) as fake:
        fake.messages[AID] = {1: [], 2: [], 3: []}
        fake.status[(AID, "/api2/v2/chats/1/messages")] = (429, 1)
        fake.hold[(AID, "/api2/v2/chats/2/messages")] = [0.3]
        assert [_status(fake, f) for f in (1, 2, 2, 3)] == [429, 200, 200, 200]
        assert [c["t"] - c["t0"] >= 0.3 for c in fake.calls] == [False, True, False, False]
