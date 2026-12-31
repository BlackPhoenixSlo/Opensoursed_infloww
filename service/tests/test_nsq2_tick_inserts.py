#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime  # noqa: E402

from sqlalchemy import event as sa_event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402,F401
import request_failures as rf  # noqa: E402
import throughput  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import RequestFailure, ThroughputMinute  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    _sql.append((statement, params))


def _hits(part: str) -> list[tuple[str, object]]:
    return [q for q in _sql if part in q[0]]


async def _all(stmt) -> list:
    async with get_session() as s:
        return list((await s.execute(stmt)).scalars())


async def case_throughput_minute_is_one_insert():
    throughput._rows.clear()
    for i in range(30):
        for status, ms in ((200, 12.0), (429, None)):
            throughput._add("in", f"/g{i}", status, ms if i % 2 else None)
    _sql.clear()
    assert await throughput.flush(before=2 ** 40) == 30
    assert len(_hits("INSERT INTO throughput_minutes")) == 1, len(_hits("INSERT INTO throughput_minutes"))
    rows = {r.grp: r for r in await _all(select(ThroughputMinute).where(ThroughputMinute.grp.like("/g%")))}
    assert len(rows) == 30, len(rows)
    assert all((r.kind, r.n, r.n4xx, r.n5xx, r.n403, r.n429) == ("in", 2, 1, 0, 0, 1) for r in rows.values())
    assert rows["/g0"].hist is None and rows["/g1"].hist, (rows["/g0"].hist, rows["/g1"].hist)


async def case_request_failures_flush_is_one_insert():
    rf._buckets.clear()
    actor = rf.FailureActor(None, "", (), None)
    for i in range(12):
        rf.record(actor if i % 2 else None, AID if i % 3 else None, "POST", f"/p{i}", 409,
                  "some_code" if i % 2 else None)
    rf.record(None, None, "POST", "/p0", 409, None)
    _sql.clear()
    assert await rf.flush(before=datetime.max) == 12
    assert len(_hits("INSERT INTO request_failures")) == 1, len(_hits("INSERT INTO request_failures"))
    rows = {r.path: r for r in await _all(select(RequestFailure).where(RequestFailure.path.like("/p%")))}
    assert len(rows) == 12 and rows["/p0"].count == 2, rows
    assert (rows["/p1"].detail, rows["/p1"].account_id, rows["/p1"].status) == ("some_code", AID, 409)
    assert (rows["/p0"].detail, rows["/p0"].account_id) == (None, None)


_harness.run()
