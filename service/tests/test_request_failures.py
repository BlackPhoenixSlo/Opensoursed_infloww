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
CHATTER_AB = fx.login_chatter("chatter_ab")
OWNER_A = fx.login_owner("agency_a_owner")
MIRROR_A = asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color=None))
MIRROR_AB = {o: asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_ab"], IDS[o], display_name="chatter_ab", color=None)) for o in ("agency_a_owner", "agency_b_owner")}
FROZEN = datetime(2026, 12, 9, 12, 0, 30)
FAR = datetime(2100, 1, 1)
TAB = "0f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1b"


async def _boom_write(status: int = 409):
    raise HTTPException(status_code=status, detail="send_refused")


async def _typed_boom():
    raise HTTPException(status_code=400, detail="hey babe want my new video for 15891843")


async def _word_boom():
    raise HTTPException(status_code=403, detail="hello")


async def _fan_boom():
    raise HTTPException(status_code=409, detail="fan_15891843")

server.app.add_api_route("/admin/__rf_boom", _boom_write, methods=["POST"])
server.app.add_api_route("/admin/login/__rf_boom", _boom_write, methods=["POST"])
server.app.add_api_route("/admin/__rf_typed", _typed_boom, methods=["POST"])
server.app.add_api_route("/admin/__rf_fan", _fan_boom, methods=["POST"])
server.app.add_api_route("/admin/__rf_word", _word_boom, methods=["POST"])


async def _odd_types():
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": [{"type": "private_text"}, {"type": "fan_1234"}, {"type": "missing"}]},
                        status_code=422)

server.app.add_api_route("/admin/__rf_odd", _odd_types, methods=["POST"])


async def _item_boom(item_id: str):
    raise HTTPException(status_code=500, detail="item broke")

server.app.add_api_route("/admin/__rf_item/{item_id}", _item_boom, methods=["POST"])
server.app.add_api_route("/admin/__rf_ord/{x}", _item_boom, methods=["GET"])
server.app.add_api_route("/admin/__rf_ord/fixed", _boom_write, methods=["POST"])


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
    return {"opId": op, "kind": "chat.open", "phase": "start", "ts": 1, "meta": meta}


def case_perflog_chatter_without_headers_gets_mirror_employee():
    _reset()
    r = CHATTER_A.post("/admin/perflog/ingest", json={"tabId": TAB, "events": [_ev("chat.open:1:o1")]})
    assert r.json()["ok"], r.text
    assert [(p.employee_id, p.account_id) for p in _perf()] == [(MIRROR_A, None)]


def case_perflog_meta_account_kept_when_visible_dropped_when_foreign():
    _reset()
    r = CHATTER_A.post("/admin/perflog/ingest", json={"tabId": TAB, "events": [
        _ev("chat.open:1:own", {"accountId": A}), _ev("chat.open:2:foreign", {"accountId": B}),
        _ev("chat.open:3:bad", {"accountId": 7})]})
    assert r.json()["ok"], r.text
    assert [(p.op_id, p.account_id, p.employee_id) for p in _perf()] == [
        ("chat.open:1:own", A, MIRROR_A), ("chat.open:2:foreign", None, MIRROR_A), ("chat.open:3:bad", None, MIRROR_A)]


def case_failed_write_recorded_with_actor_and_detail():
    _reset()
    r = CHATTER_A.post("/admin/__rf_boom", headers={"X-Account-Id": A}, json={"secret": "x"})
    assert r.status_code == 409 and r.json()["detail"] == "send_refused", r.text
    rows = _failures()
    assert [(f.employee_id, f.account_id, f.method, f.path, f.status, f.count) for f in rows] == [
        (MIRROR_A, A, "POST", "/admin/__rf_boom", 409, 1)], [(f.employee_id, f.account_id, f.status) for f in rows]
    assert rows[0].detail is None, rows[0].detail


def case_free_text_and_id_details_never_stored():
    _reset()
    assert CHATTER_A.post("/admin/__rf_typed", headers={"X-Account-Id": A}).status_code == 400
    assert OWNER_A.post("/admin/__rf_fan", headers={"X-Account-Id": A}).status_code == 409
    assert CHATTER_A.post("/admin/__rf_word", headers={"X-Account-Id": A}).status_code == 403
    rows = _failures()
    assert sorted((f.status, f.detail) for f in rows) == [(400, None), (403, None), (409, None)], [
        (f.status, f.detail) for f in rows]


def case_detail_kept_only_as_machine_code():
    _reset()
    for path, d in (("/a", "ValueError"), ("/b", "platform_lacks:follow_user"), ("/c", "fan 15891843"),
                    ("/d", "u15891843"), ("/e", "x" * 49), ("/f", "user@example.com")):
        request_failures.record(None, None, "POST", path, 500, d)
    got = [(f.path, f.detail) for f in _failures()]
    assert got == [("/a", "ValueError"), ("/b", "platform_lacks:follow_user"), ("/c", None), ("/d", None),
                   ("/e", None), ("/f", None)], got


def case_repeats_in_one_minute_compact_to_one_row():
    _reset()
    for _ in range(3):
        assert CHATTER_A.post("/admin/__rf_boom?status=500", headers={"X-Account-Id": A}).status_code == 500
    rows = _failures()
    assert [(f.status, f.count) for f in rows] == [(500, 3)], [(f.status, f.count) for f in rows]


def case_422_keeps_only_error_types():
    _reset()
    r = CHATTER_A.post("/admin/__rf_creds", headers={"X-Account-Id": A},
                       json={"username": "u", "password": "hunter2-secret"})
    assert r.status_code == 422 and "hunter2-secret" in r.text, r.text
    rows = _failures()
    assert [(f.status, f.detail) for f in rows] == [(422, "int_parsing")], [
        (f.status, f.detail) for f in rows]


def case_422_unknown_types_collapse():
    _reset()
    assert CHATTER_A.post("/admin/__rf_odd", headers={"X-Account-Id": A}).status_code == 422
    rows = _failures()
    assert [(f.status, f.detail) for f in rows] == [(422, "missing,other")], [
        (f.status, f.detail) for f in rows]


def case_guard_refusal_recorded_once():
    _reset()
    r = CHATTER_A.post("/admin/__rf_boom", headers={"X-Account-Id": B})
    assert r.status_code == 403, r.text
    rows = _failures()
    assert [(f.employee_id, f.account_id, f.status, f.count) for f in rows] == [(MIRROR_A, None, 403, 1)], [
        (f.employee_id, f.account_id, f.status, f.count, f.detail) for f in rows]


def case_multi_owner_chatter_attribution_matches_owned_attribution():
    _reset()
    assert CHATTER_AB.post("/admin/__rf_boom", headers={"X-Account-Id": A}).status_code == 409
    assert CHATTER_AB.post("/admin/__rf_boom").status_code == 409
    got = sorted(((f.account_id or ""), f.employee_id) for f in _failures())
    assert got == [("", None), (A, MIRROR_AB["agency_a_owner"])], got


def case_path_keyed_by_route_template():
    _reset()
    for item in ("111", "222"):
        assert CHATTER_A.post(f"/admin/__rf_item/{item}", headers={"X-Account-Id": A}).status_code == 500
    assert [(f.path, f.count) for f in _failures()] == [("/admin/__rf_item/{item_id}", 2)]


def case_guard_refusal_keyed_by_route_template():
    _reset()
    assert CHATTER_A.post("/admin/__rf_item/333", headers={"X-Account-Id": B}).status_code == 403
    assert [f.path for f in _failures()] == ["/admin/__rf_item/{item_id}"]


def case_guard_refusal_prefers_full_route_match():
    _reset()
    assert CHATTER_A.post("/admin/__rf_ord/fixed", headers={"X-Account-Id": B}).status_code == 403
    assert [f.path for f in _failures()] == ["/admin/__rf_ord/fixed"]


def case_route_fallback_scans_once_per_path():
    from starlette.routing import Match
    scans = []

    class _Route:
        path_format = "/x/{id}"

        def matches(self, scope):
            scans.append(scope["path"])
            return Match.FULL, {}
    request_failures._route_memo.clear()
    scope = {"method": "POST", "path": "/x/1", "app": type("A", (), {"router": type("R", (), {"routes": [_Route()]})})}
    assert [request_failures.route_key(dict(scope)) for _ in range(3)] == ["/x/{id}"] * 3
    assert scans == ["/x/1"], scans


def case_one_failed_employee_lookup_keeps_the_batch():
    _reset()
    real = employees.existing_employee_id

    async def flaky(s, key, owners, acct):
        if key == "bad-key":
            raise RuntimeError("lookup down")
        return await real(s, key, owners, acct)
    employees.existing_employee_id = flaky
    try:
        request_failures.record(request_failures.FailureActor(None, "bad-key", ("x",), None),
                                None, "POST", "/a", 500, None)
        request_failures.record(request_failures.FailureActor(None, IDS["chatter_a"], (IDS["agency_a_owner"],),
                                                                  IDS["chatter_a"]),
                                None, "POST", "/b", 500, None)
        rows = _failures()
    finally:
        employees.existing_employee_id = real
    assert sorted((f.path, f.employee_id) for f in rows) == [("/a", None), ("/b", MIRROR_A)], rows


def case_drain_flushes_current_minute():
    _reset()
    request_failures.record(None, None, "POST", "/now", 500, None)
    assert asyncio.run(request_failures.flush()) == 0
    assert asyncio.run(request_failures.drain()) == 1


def case_get_404_not_stored():
    _reset()
    assert CHATTER_A.get("/admin/__rf_nope").status_code == 404
    assert _failures() == []


def case_login_failure_stored_without_body():
    _reset()
    assert OWNER_A.post("/admin/login/__rf_boom", json={"password": "pw-secret"}).status_code == 409
    rows = _failures()
    assert [(f.path, f.detail) for f in rows] == [("/admin/login/__rf_boom", None)], rows


def case_health_not_stored():
    _reset()
    assert not request_failures.wanted("POST", "/health/x", 500, has_actor=True)


def case_anonymous_401_not_stored():
    _reset()
    anon = _harness.make_client()
    assert anon.post("/auth/login", json={"username": "agency_a_owner", "password": "wrong"}).status_code == 401
    assert _failures() == []


def case_anonymous_4xx_not_stored_5xx_kept():
    _reset()
    anon = _harness.make_client()
    assert anon.post("/auth/login", json={"username": 1}).status_code == 422
    assert _failures() == []
    assert request_failures.wanted("POST", "/auth/login", 500, has_actor=False)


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
