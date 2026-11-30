from __future__ import annotations

import json
import threading
import time

import pytest

from slop.lib import nightly as nt


def _status_writes(n, monkeypatch, before=None):
    writes, real, clock = [], nt.write_atomic, iter(range(10**6))
    monkeypatch.setattr(nt.time, "strftime", lambda *a: f"T{next(clock)}")

    def spy(path, text):
        if path.name != "status.json":
            return real(path, text)
        beat = threading.current_thread() is not threading.main_thread()
        locked = n._mark_lock.locked()
        if beat and before:
            before()
        real(path, text)
        writes.append({"t": time.monotonic(), "status": json.loads(text), "locked": locked, "beat": beat})
    monkeypatch.setattr(nt, "write_atomic", spy)
    return writes


def test_heartbeat_moves_only_updated_while_the_child_runs(tmp_path, monkeypatch):
    assert nt.HEARTBEAT_S == 600
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    writes = _status_writes(n, monkeypatch)
    n.mark(phase="all", scenario="sweep-pacing", done=3, total=9)
    before = dict(n.status)
    assert n.stream(["sh", "-c", "sleep 1"], tmp_path) == (0, None, "", False, "")
    returned = time.monotonic()
    time.sleep(3 * nt.HEARTBEAT_S)
    beats = writes[1:]
    stamps = {w["status"]["updated"] for w in beats}
    assert len(stamps) >= 2 and before["updated"] not in stamps
    assert all({**w["status"], "updated": None} == {**before, "updated": None} for w in beats)
    assert all(w["locked"] and w["beat"] and w["t"] <= returned + 0.1 for w in beats)


def test_no_child_no_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    n.mark(phase="all")
    st = tmp_path / "status.json"
    at = st.stat().st_mtime_ns
    time.sleep(3 * nt.HEARTBEAT_S)
    assert n.stream(["true"], tmp_path)[0] == 0
    time.sleep(3 * nt.HEARTBEAT_S)
    t0 = time.monotonic()
    assert n.stream(["sh", "-c", "sleep 1 & exit 0"], tmp_path)[0] == 0
    assert time.monotonic() - t0 >= 0.9 and st.stat().st_mtime_ns == at


@pytest.mark.parametrize("deadline", ["timeout", "wall"])
def test_child_past_its_deadline_stops_beating(tmp_path, monkeypatch, deadline):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    writes, hit = _status_writes(n, monkeypatch), []
    monkeypatch.setattr(nt, "kill_tree", lambda p: hit.append(time.monotonic()))
    monkeypatch.setattr(nt, "stop_child", lambda p: hit.append(time.monotonic()))
    kw = {"timeout": 0.7} if deadline == "timeout" else {}
    if deadline == "wall":
        n.t0 = time.time() - nt.WALL_S + 0.7
        n.start_wall()
    t0 = time.monotonic()
    code = n.stream(["sh", "-c", "sleep 1.6"], tmp_path, **kw)[0]
    assert code == 0 and time.monotonic() - t0 >= 1.5 and len(hit) == 1
    assert writes and all(w["t"] < hit[0] + 0.1 for w in writes)


def test_stalled_beat_never_changes_the_stream_result(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    release, hit = threading.Event(), []
    _status_writes(n, monkeypatch, before=lambda: release.wait(10))
    monkeypatch.setattr(nt, "kill_tree", lambda p: hit.append(p))
    t0 = time.monotonic()
    try:
        assert n.stream(["sh", "-c", "sleep 0.5"], tmp_path, timeout=1.0) == (0, None, "", False, "")
        assert time.monotonic() - t0 < 5
        time.sleep(1.0)
        assert hit == []
    finally:
        release.set()


def test_a_failing_log_never_stops_beating(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    tries = []

    def broken(*ln):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(n, "say", broken)

    def flaky():
        tries.append(1)
        if len(tries) <= 2:
            raise OSError(28, "No space left on device")
    writes = _status_writes(n, monkeypatch, before=flaky)
    assert n.stream(["sh", "-c", "sleep 1.3"], tmp_path) == (0, None, "", False, "")
    assert len(tries) >= 4 and len(writes) >= 2


def test_a_failed_beat_is_logged_once_and_beating_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.2)
    n = nt.Night(tmp_path, tee=False)
    said, tries = [], []
    monkeypatch.setattr(n, "say", lambda *ln: said.extend(ln))

    def flaky():
        tries.append(1)
        if len(tries) <= 2:
            raise OSError(28, "No space left on device")
    writes = _status_writes(n, monkeypatch, before=flaky)
    assert n.stream(["sh", "-c", "sleep 1.3"], tmp_path) == (0, None, "", False, "")
    assert len(tries) >= 4 and len(writes) >= 2
    assert [s for s in said if "heartbeat" in s] == ["slop: nightly heartbeat write failed: OSError: [Errno 28] No space left on device"]


def test_slow_beat_writes_keep_the_interval(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "HEARTBEAT_S", 0.4)
    n = nt.Night(tmp_path, tee=False)
    starts = []
    _status_writes(n, monkeypatch, before=lambda: (starts.append(time.monotonic()), time.sleep(0.2)))
    assert n.stream(["sh", "-c", "sleep 2.2"], tmp_path)[0] == 0
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert len(starts) >= 3 and max(gaps) < 0.55
