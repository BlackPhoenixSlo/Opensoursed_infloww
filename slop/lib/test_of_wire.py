from __future__ import annotations

import json
import urllib.error
import urllib.request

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
