#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cell_hold
import send_ops
import send_tripwire

send_ops.install(f"sqlite:///{_harness.DB_PATH}")


def case_claim_keeps_full_sync_and_pool_reuses_connections():
    with send_ops._connect() as db:
        assert db.execute("PRAGMA synchronous").fetchone() == (2,)
    aid = "acc_pool_sync"
    real_connect = sqlite3.connect
    connects = [0]

    def counted(*args, **kwargs):
        connects[0] += 1
        return real_connect(*args, **kwargs)

    with patch.object(send_ops.sqlite3, "connect", counted):
        for i in range(6):
            sent = send_ops.dispatch(
                "onlyfans", aid, f"op-sync-{i}", "composer", str(100 + i), f"dig-{i}",
                lambda i=i: {"id": 5000 + i}, ledger=True,
            )
            assert not sent.replay and sent.result["id"] == 5000 + i
    assert connects[0] <= 2, f"expected pooled reuse (<=2 connects), got {connects[0]}"
    assert len(send_ops._pool[True]) >= 1 and len(send_ops._pool[True]) <= send_ops._POOL_MAX
    assert len(send_ops._pool[False]) >= 1 and len(send_ops._pool[False]) <= send_ops._POOL_MAX
    assert send_ops._pool[True][0].execute("PRAGMA synchronous").fetchone() == (2,)
    assert send_ops._pool[False][0].execute("PRAGMA synchronous").fetchone() == (1,)
    errs = []
    def worker(i: int):
        try:
            s = send_ops.dispatch("onlyfans", aid, f"op-thr-{i}", "composer", str(150 + i), f"dt-{i}",
                                  lambda: {"id": 5500 + i}, ledger=True)
            assert s.result["id"] == 5500 + i
        except BaseException as e:
            errs.append(e)
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in ts: t.start()
    for t in ts: t.join(5)
    assert not errs, errs


def case_pooled_connections_come_from_connect_and_its_failure_refuses():
    aid, opened = "acc_pool_connect", []
    connect = send_ops._connect

    def counted(**kw):
        opened.append(kw)
        return connect(**kw)

    send_ops._clear_pool()
    with patch.object(send_ops, "_connect", counted):
        for i in range(4):
            send_ops.dispatch("onlyfans", aid, f"op-conn-{i}", "composer", str(700 + i), f"dig-{i}",
                              lambda i=i: {"id": 5700 + i}, ledger=True)
    assert len(opened) == 2, f"claims and marks reuse one connection each, opened {len(opened)}"
    assert sorted(kw["durable"] for kw in opened) == [False, True], opened
    send_ops._clear_pool()
    with patch.object(send_ops, "_connect", side_effect=sqlite3.OperationalError("disk I/O error")):
        try:
            send_ops.begin("onlyfans", aid, "op-conn-dead", "composer", "710", "d", ledger=True)
            raise AssertionError("claimed without a store")
        except send_ops.SendRefused as e:
            assert e.detail["error"] == "claim_failed", e.detail


def case_a_busy_read_is_retried():
    aid, busy = "acc_busy_read", []
    send_ops.dispatch("onlyfans", aid, "op-busy", "composer", "720", "dig-b", lambda: {"id": 5800}, ledger=True)

    class BusyOnce(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("SELECT") and busy:
                raise sqlite3.OperationalError(busy.pop())
            return super().execute(sql, *args)

    real_connect = sqlite3.connect
    with patch.object(send_ops.sqlite3, "connect", lambda *a, **kw: real_connect(*a, factory=BusyOnce, **kw)):
        for read, want in ((lambda: send_ops.op_state(aid, "op-busy"), "sent"),
                           (lambda: send_ops.completed(aid, "op-busy", "dig-b").result, {"id": 5800})):
            send_ops._clear_pool()
            busy.append("database is locked")
            assert read() == want
            assert not busy
    send_ops._clear_pool()


def case_install_and_path_swap_clear_pooled_connections():
    keep = send_ops._path
    try:
        send_ops.dispatch("onlyfans", "acc_swap", "op-swap-1", "composer", "201", "d1",
                          lambda: {"id": 6001}, ledger=True)
        assert send_ops._pool[True] or send_ops._pool[False]
        send_ops._path = None
        try:
            send_ops.begin("onlyfans", "acc_swap", "op-swap-2", "composer", "202", "d2", ledger=True)
            raise AssertionError("begin succeeded with _path=None")
        except send_ops.SendRefused as e:
            assert e.detail["error"] == "claim_failed", e.detail
        tmp_db = Path(tempfile.mkdtemp(prefix="nsl3_so_")) / "alt.db"
        send_ops.install(f"sqlite:///{tmp_db}")
        assert not send_ops._pool[True] and not send_ops._pool[False]
        s = send_ops.dispatch("onlyfans", "acc_swap", "op-alt", "composer", "203", "d3",
                              lambda: {"id": 6002}, ledger=True)
        assert s.result["id"] == 6002
    finally:
        send_ops.install(f"sqlite:///{keep}")


def case_replay_conflict_and_cell_hold_never_leak_open_tx():
    aid = "acc_pool_safety"
    first = send_ops.dispatch("onlyfans", aid, "op-idem", "composer", "301", "dig-a",
                              lambda: {"id": 7001}, ledger=True)
    again = send_ops.dispatch("onlyfans", aid, "op-idem", "composer", "301", "dig-a",
                              lambda: (_ for _ in ()).throw(AssertionError("re-sent")), ledger=True)
    assert not first.replay and again.replay and again.result["id"] == 7001
    try:
        send_ops.begin("onlyfans", aid, "op-idem", "composer", "301", "dig-other", ledger=True)
        raise AssertionError("digest conflict not raised")
    except send_ops.SendRefused as e:
        assert e.detail["error"] == "op_conflict", e.detail
    with patch.object(cell_hold, "blocking", return_value=SimpleNamespace(why="held-test")):
        try:
            send_ops.begin("onlyfans", aid, "op-held", "composer", "302", "dig-h", ledger=True)
            raise AssertionError("CellHeld not raised")
        except send_tripwire.CellHeld:
            pass
    for bucket in send_ops._pool.values():
        assert all(not c.in_transaction for c in bucket)
    ok = send_ops.dispatch("onlyfans", aid, "op-after-hold", "composer", "302", "dig-h",
                           lambda: {"id": 7002}, ledger=True)
    assert ok.result["id"] == 7002


def case_anchor_skips_siblings_alive_when_ledger_on_or_no_header():
    calls = [0]
    real = send_ops.siblings_alive

    def counted():
        calls[0] += 1
        return real()

    with patch.object(send_ops, "siblings_alive", counted):
        req_with = SimpleNamespace(headers={"x-op-id": "abc"})
        req_without = SimpleNamespace(headers={})
        assert send_ops.anchor(req_with, "composer", ledger=True) == "abc"
        assert send_ops.anchor(req_without, "composer") is None
        assert send_ops.anchor(None, "composer") is None
    assert calls[0] == 0, f"siblings_alive called {calls[0]} times on fast path"


def case_contended_dispatch_avoids_busy_oversleep():
    stop = threading.Event()
    db_path = str(_harness.DB_PATH)

    def bg_writer(idx: int):
        con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
        k = 0
        while not stop.is_set():
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute("UPDATE send_ops SET attempts = attempts WHERE account = ?", (f"bg_{idx}_{k}",))
                time.sleep(0.004)
                con.execute("COMMIT")
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
            k += 1
            time.sleep(0.002)
        con.close()

    threads = [threading.Thread(target=bg_writer, args=(j,), daemon=True) for j in range(2)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    times_ms = []
    try:
        for i in range(10):
            t0 = time.perf_counter()
            s = send_ops.dispatch("onlyfans", "acc_contend", f"op-c-{i}", "composer", str(400 + i), f"dc-{i}",
                                  lambda i=i: {"id": 8000 + i}, ledger=True)
            times_ms.append((time.perf_counter() - t0) * 1000.0)
            assert s.result["id"] == 8000 + i
    finally:
        stop.set()
        for t in threads:
            t.join(2)
    times_ms.sort()
    p95 = times_ms[int(0.95 * (len(times_ms) - 1))]
    assert p95 < 120, f"send_ops dispatch stalled under 4ms bg writers: p95={p95:.1f}ms all={times_ms}"


if __name__ == "__main__":
    _harness.run()
