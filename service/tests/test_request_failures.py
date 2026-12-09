#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import employees  # noqa: E402
import request_failures  # noqa: E402
import server  # noqa: E402 — mounts the routes
from db.engine import get_session  # noqa: E402
from db.models import PerfEventRow, RequestFailure  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
CHATTER_A = fx.login_chatter("chatter_a")
OWNER_A = fx.login_owner("agency_a_owner")
MIRROR_A = asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color=None))
FROZEN = datetime(2026, 12, 9, 12, 0, 30)
FAR = datetime(2100, 1, 1)


async def _boom_write(status: int = 409):
    raise HTTPException(status_code=status, detail="send refused")

server.app.add_api_route("/admin/__rf_boom", _boom_write, methods=["POST"])
server.app.add_api_route("/admin/login/__rf_boom", _boom_write, methods=["POST"])


class _Creds(BaseModel):
    username: str
    password: int


async def _creds_write(body: _Creds):
    return {"ok": True}

server.app.add_api_route("/admin/__rf_creds", _creds_write, methods=["POST"])


def _reset() -> None:
    request_failures._now = lambda: FROZEN
    request_failures._last_flush = time.monotonic()
    request_failures._buckets.clear()

    async def go():
        async with get_session() as s:
            await s.execute(delete(RequestFailure))
            await s.execute(delete(PerfEventRow))
    asyncio.run(go())


def _failures() -> list[RequestFailure]:
    asyncio.run(request_failures.flush(before=FAR))

    async def go():
        async with get_session() as s:
            return list((await s.execute(select(RequestFailure).order_by(RequestFailure.id))).scalars())
    return asyncio.run(go())


def _perf() -> list[PerfEventRow]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(PerfEventRow).order_by(PerfEventRow.id))).scalars())
    return asyncio.run(go())


def _ev(op: str, meta=None) -> dict:
    return {"opId": op, "kind": "k", "phase": "start", "ts": 1, "meta": meta}


def case_perflog_chatter_without_headers_gets_mirror_employee():
    _reset()
    r = CHATTER_A.post("/admin/perflog/ingest", json={"tabId": "t1", "events": [_ev("o1")]})
    assert r.json()["ok"], r.text
    assert [(p.employee_id, p.account_id) for p in _perf()] == [(MIRROR_A, None)]


def case_perflog_meta_account_kept_when_visible_dropped_when_foreign():
    _reset()
    r = CHATTER_A.post("/admin/perflog/ingest", json={"tabId": "t1", "events": [
        _ev("own", {"accountId": A}), _ev("foreign", {"accountId": B}), _ev("bad", {"accountId": 7})]})
    assert r.json()["ok"], r.text
    assert [(p.op_id, p.account_id, p.employee_id) for p in _perf()] == [
        ("own", A, MIRROR_A), ("foreign", None, MIRROR_A), ("bad", None, MIRROR_A)]


def case_failed_write_recorded_with_actor_and_detail():
    _reset()
    r = CHATTER_A.post("/admin/__rf_boom", headers={"X-Account-Id": A}, json={"secret": "x"})
    assert r.status_code == 409 and r.json()["detail"] == "send refused", r.text
    rows = _failures()
    assert [(f.employee_id, f.account_id, f.method, f.path, f.status, f.count) for f in rows] == [
        (MIRROR_A, A, "POST", "/admin/__rf_boom", 409, 1)], [(f.employee_id, f.account_id, f.status) for f in rows]
    assert "send refused" in rows[0].detail and "secret" not in rows[0].detail, rows[0].detail


def case_repeats_in_one_minute_compact_to_one_row():
    _reset()
    for _ in range(3):
        assert CHATTER_A.post("/admin/__rf_boom?status=500", headers={"X-Account-Id": A}).status_code == 500
    rows = _failures()
    assert [(f.status, f.count) for f in rows] == [(500, 3)], [(f.status, f.count) for f in rows]


def case_422_keeps_field_and_type_never_the_input():
    _reset()
    r = CHATTER_A.post("/admin/__rf_creds", headers={"X-Account-Id": A},
                       json={"username": "u", "password": "hunter2-secret"})
    assert r.status_code == 422 and "hunter2-secret" in r.text, r.text
    rows = _failures()
    assert [(f.status, f.detail) for f in rows] == [(422, "body.password:int_parsing")], [
        (f.status, f.detail) for f in rows]


def case_guard_refusal_recorded_once():
    _reset()
    r = CHATTER_A.post("/admin/__rf_boom", headers={"X-Account-Id": B})
    assert r.status_code == 403, r.text
    rows = _failures()
    assert [(f.employee_id, f.status, f.count) for f in rows] == [(MIRROR_A, 403, 1)], [
        (f.employee_id, f.status, f.count, f.detail) for f in rows]


def case_drain_flushes_current_minute():
    _reset()
    request_failures.record(None, None, "POST", "/now", 500, None)
    assert asyncio.run(request_failures.flush()) == 0
    assert asyncio.run(request_failures.drain()) == 1


def case_get_404_not_stored():
    _reset()
    assert CHATTER_A.get("/admin/__rf_nope").status_code == 404
    assert _failures() == []


def case_skip_prefix_not_stored():
    _reset()
    assert OWNER_A.post("/admin/login/__rf_boom", json={"password": "pw"}).status_code == 409
    assert _failures() == []


def case_anonymous_401_not_stored():
    _reset()
    anon = _harness.make_client()
    assert anon.post("/auth/login", json={"username": "agency_a_owner", "password": "wrong"}).status_code == 401
    assert _failures() == []


def case_cap_counts_into_overflow():
    _reset()
    old = request_failures.MAX_KEYS
    request_failures.MAX_KEYS = 2
    try:
        for i in range(4):
            request_failures.record(None, None, "POST", f"/p{i}", 500, "d")
    finally:
        request_failures.MAX_KEYS = old
    assert sorted((f.path, f.count) for f in _failures()) == [("(overflow)", 2), ("/p0", 1), ("/p1", 1)]


def case_prune_drops_31_day_old_rows():
    _reset()
    request_failures._now = datetime.utcnow
    now = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            for age in (31, 1):
                t = now - timedelta(days=age)
                s.add(RequestFailure(first_at=t, last_at=t, method="POST", path=f"/d{age}", status=500, count=1))
    asyncio.run(seed())
    assert asyncio.run(request_failures.prune()) == 1
    assert [f.path for f in _failures()] == ["/d1"]


_harness.run()
