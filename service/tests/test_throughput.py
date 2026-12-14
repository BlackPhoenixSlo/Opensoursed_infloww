#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import of_call_counter  # noqa: E402
import server  # noqa: E402
import throughput  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import ThroughputMinute  # noqa: E402

fx.seed_two_agencies()
MASTER = fx.login_owner("agency_master")
OWNER = fx.login_owner("agency_a_owner")
NOW = 1_800_000_000.0


async def _item(item_id: str, status: int = 200):
    from fastapi.responses import JSONResponse
    return JSONResponse({"ok": True}, status_code=status)

server.app.add_api_route("/admin/__tp/{item_id}/things", _item, methods=["GET"])
server.app.add_api_route("/api/of/v2/__tp/{item_id}/msgs", _item, methods=["GET"])


@contextmanager
def _at(t: float):
    real = time.time
    time.time = lambda: t
    try:
        yield
    finally:
        time.time = real


def _reset() -> None:
    throughput._rows.clear()

    async def go():
        async with get_session() as s:
            await s.execute(delete(ThroughputMinute))
    asyncio.run(go())


def _db() -> list[ThroughputMinute]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(ThroughputMinute).order_by(ThroughputMinute.id))).scalars())
    return asyncio.run(go())


def case_groups_are_templates_without_ids():
    assert throughput.group("/admin/__tp/{item_id}/things") == "/admin/__tp"
    assert throughput.group("/api/of/v2/chats/{chat_id}/messages") == "/api/of/v2/chats"
    assert throughput.group("/admin/system/runs") == "/admin/system"
    assert throughput.group(None) == "(unmatched)"
    assert throughput.group("/api2/v2/chats/{}/messages", 1) == "/api2/v2/chats"


def case_requests_land_in_minute_rows_by_route_group():
    _reset()
    for i in range(3):
        assert MASTER.get(f"/admin/__tp/{9000 + i}/things").status_code == 200
    assert MASTER.get("/admin/__tp/77/things?status=503").status_code == 503
    assert MASTER.get("/api/of/v2/__tp/123456/msgs?status=404").status_code == 404
    asyncio.run(throughput.drain())
    got = {(r.kind, r.grp): (r.n, r.n4xx, r.n5xx) for r in _db()}
    assert got[("in", "/admin/__tp")] == (4, 0, 1), got
    assert got[("in", "/api/of/v2/__tp")] == (1, 1, 0), got
    assert set(got) == {("in", "/admin/__tp"), ("in", "/api/of/v2/__tp")}, got
    assert all(r.hist for r in _db() if r.kind == "in"), [r.hist for r in _db()]


def case_flag_off_records_nothing():
    _reset()
    throughput.ENABLED = False
    try:
        assert MASTER.get("/admin/__tp/1/things").status_code == 200
        of_call_counter.record("1", "GET", "https://onlyfans.com/api2/v2/chats/1/messages", 200)
    finally:
        throughput.ENABLED = True
    assert throughput._rows == {}, throughput._rows


def case_outbound_of_calls_count_403_429_and_failures():
    _reset()
    url = "https://onlyfans.com/api2/v2/chats/15891843/messages?limit=10"
    with _at(NOW):
        for status in (200, 200, 403, 429, 429, None):
            of_call_counter.record("1", "GET", url, status)
    (key, r), = throughput._rows.items()
    assert key[1:] == ("out", "of /api2/v2/chats") and r[:5] == [6, 3, 1, 1, 2], (key, r)


def case_view_merges_db_and_unflushed_minutes_and_skips_current():
    _reset()
    with _at(NOW - 600):
        for ms in range(1, 101):
            throughput._add("in", "/admin/x", 200, float(ms))
        throughput._add("in", "/admin/x", 500, 5.0)
    asyncio.run(throughput.flush(before=int(NOW // 60)))
    with _at(NOW - 60):
        throughput._add("in", "/admin/y", 200, 2000.0)
        throughput._add("out", "of /api2/v2/chats", 429, None)
    with _at(NOW):
        throughput._add("in", "/admin/z", 200, 1.0)
    v = asyncio.run(throughput.view(1, now=NOW))
    routes = {r["group"]: r for r in v["routes"]}
    assert set(routes) == {"/admin/x", "/admin/y"}, routes
    x = routes["/admin/x"]
    assert x["n"] == 101 and x["err5"] == 1 and 85 <= x["p95_ms"] <= 105 and 40 <= x["p50_ms"] <= 60, x
    assert 1800 <= routes["/admin/y"]["p95_ms"] <= 2200, routes["/admin/y"]
    t = v["totals"]
    assert t["req_per_min"] == round(102 / 60, 2) and t["out_429"] == 1 and t["out_per_min"] == round(1 / 60, 2), t
    assert len(v["series"]) == 12 and v["bucket_minutes"] == 5, v["series"]
    assert sum(b["req_per_min"] * b["minutes"] for b in v["series"]) == 102, v["series"]
    assert v["outbound"] == [{"group": "of /api2/v2/chats", "n": 1, "per_min": round(1 / 60, 2),
                              "n403": 0, "n429": 1, "fail": 0}], v["outbound"]
    assert len(asyncio.run(throughput.view(24, now=NOW))["series"]) == 24


def case_prune_keeps_seven_days():
    _reset()

    async def seed():
        async with get_session() as s:
            for age in (8, 1):
                s.add(ThroughputMinute(minute=datetime.utcnow() - timedelta(days=age), kind="in", grp=f"/d{age}",
                                       n=1, n4xx=0, n5xx=0, n403=0, n429=0))
    asyncio.run(seed())
    assert asyncio.run(throughput.prune()) == 1
    assert [r.grp for r in _db()] == ["/d1"]


def case_view_is_master_only():
    _reset()
    r = MASTER.get("/admin/system/throughput?hours=24")
    assert r.status_code == 200 and r.json()["hours"] == 24 and r.json()["enabled"] is True, r.text
    assert OWNER.get("/admin/system/throughput").status_code == 403


def case_loop_tick_flushes_ended_minutes_and_prunes():
    _reset()

    async def seed():
        async with get_session() as s:
            s.add(ThroughputMinute(minute=datetime.utcnow() - timedelta(days=8), kind="in", grp="/old",
                                   n=1, n4xx=0, n5xx=0, n403=0, n429=0))
    asyncio.run(seed())
    with _at(time.time() - 120):
        throughput._add("in", "/admin/ended", 200, 3.0)
    real, calls = asyncio.sleep, []

    async def fake_sleep(delay, *a, **kw):
        if delay < 1:
            return await real(delay, *a, **kw)
        calls.append(delay)
        if len(calls) > 1:
            raise asyncio.CancelledError
        await real(0)

    async def go():
        asyncio.sleep = fake_sleep
        try:
            await throughput._loop()
        except asyncio.CancelledError:
            pass
        finally:
            asyncio.sleep = real
    asyncio.run(go())
    assert len(calls) == 2 and 1.0 <= calls[0] <= 61, calls
    assert [(r.grp, r.n) for r in _db()] == [("/admin/ended", 1)], [(r.grp, r.n) for r in _db()]
    assert throughput._rows == {}, throughput._rows


def case_drain_waits_for_the_flush_in_flight():
    _reset()
    with _at(time.time() - 120):
        throughput._add("in", "/admin/inflight", 200, 3.0)

    async def go():
        throughput._flushing = asyncio.get_running_loop().create_task(throughput.flush())
        throughput._task = asyncio.get_running_loop().create_task(asyncio.sleep(3600))
        await asyncio.sleep(0)
        await throughput.drain()
        return throughput._flushing.done()
    try:
        assert asyncio.run(go()) is True
    finally:
        throughput._task = throughput._flushing = None
    assert [r.grp for r in _db()] == ["/admin/inflight"], [r.grp for r in _db()]


def case_folded_counter_key_still_names_the_route():
    _reset()
    saved = dict(of_call_counter._counts)
    of_call_counter._counts.clear()
    of_call_counter._counts.update({(f"k{i}", "x", "-", "2xx"): 1 for i in range(of_call_counter.MAX_ROWS)})
    try:
        of_call_counter.record("1", "GET", "https://onlyfans.com/api2/v2/chats/15891843/messages", 200)
        assert ("other", "other", "1", "2xx") in of_call_counter._counts
    finally:
        of_call_counter._counts.clear()
        of_call_counter._counts.update(saved)
    assert [k[2] for k in throughput._rows] == ["of /api2/v2/chats"], throughput._rows


def case_view_leaves_out_a_current_minute_row_already_in_the_db():
    _reset()
    cur = int(NOW // 60)

    async def seed():
        async with get_session() as s:
            for m, grp in ((cur, "/now"), (cur - 1, "/ended")):
                s.add(ThroughputMinute(minute=datetime.utcfromtimestamp(m * 60), kind="in", grp=grp,
                                       n=7, n4xx=0, n5xx=0, n403=0, n429=0, hist='{"10":7}'))
    asyncio.run(seed())
    v = asyncio.run(throughput.view(1, now=NOW))
    assert [r["group"] for r in v["routes"]] == ["/ended"], v["routes"]
    assert v["series"][-1]["req_per_min"] == round(7 / 5, 2), v["series"][-1]


def case_only_last_hour_and_last_day():
    assert MASTER.get("/admin/system/throughput?hours=168").status_code == 422
    assert MASTER.get("/admin/system/throughput?hours=2").status_code == 422


def case_failed_flush_requeues_recent_minute_for_retry():
    _reset()
    with _at(time.time() - 120):
        throughput._add("in", "/admin/retry", 500, 10.0)
    import importlib
    db_engine = importlib.import_module("db.engine")
    real = db_engine.get_session
    def broken():
        raise RuntimeError("db busy")
    db_engine.get_session = broken
    try:
        assert asyncio.run(throughput.flush()) == 0
    finally:
        db_engine.get_session = real
    assert len(throughput._rows) == 1, "failed flush must retain recent minute for retry"
    assert asyncio.run(throughput.flush()) == 1
    assert [(r.grp, r.n, r.n5xx) for r in _db()] == [("/admin/retry", 1, 1)]


def case_retention_prunes_throughput_even_when_flag_off():
    import db_retention
    import os
    _reset()
    async def seed():
        async with get_session() as s:
            for age in (8, 1):
                s.add(ThroughputMinute(minute=datetime.utcnow() - timedelta(days=age), kind="in", grp=f"/r{age}",
                                       n=1, n4xx=0, n5xx=0, n403=0, n429=0))
    asyncio.run(seed())
    os.environ["THROUGHPUT_RETAIN_S"] = "0"
    try:
        assert asyncio.run(throughput.prune()) == 0
        assert "throughput_minutes" not in asyncio.run(db_retention.evict_audit_logs_once())
    finally:
        os.environ.pop("THROUGHPUT_RETAIN_S", None)
    throughput.ENABLED = False
    try:
        out = asyncio.run(db_retention.evict_audit_logs_once())
    finally:
        throughput.ENABLED = True
    assert out["throughput_minutes"] == 1, out
    assert [r.grp for r in _db()] == ["/r1"]


def case_drain_bounds_wait_under_sqlite_writer_lock():
    import sqlite3
    import error_groups
    _reset()
    with _at(time.time() - 120):
        throughput._add("in", "/admin/locked", 200, 1.0)
    error_groups._add("log", "ERROR", "f:a", "m", "s", "k_lock")
    conn = sqlite3.connect(_harness.DB_PATH, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    t0 = time.monotonic()
    try:
        async def run():
            return await asyncio.gather(throughput.drain(), error_groups.drain())
        res = asyncio.run(run())
        elapsed = time.monotonic() - t0
    finally:
        conn.execute("ROLLBACK")
        conn.close()
    assert res == [0, 0] and elapsed < 1.5, (res, elapsed)
    assert len(throughput._rows) == 1 and len(error_groups._pending) == 1


_harness.run()
