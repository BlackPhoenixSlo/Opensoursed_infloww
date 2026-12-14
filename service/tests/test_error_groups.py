#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, false, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import db_retention  # noqa: E402
import diag_api  # noqa: E402
import error_groups  # noqa: E402
import server  # noqa: E402 — mounts the routes
from db.engine import get_session  # noqa: E402
from db.models import Action, AppError, ErrorGroup  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER_A = fx.login_owner("agency_a_owner")
MASTER = fx.login_owner("agency_master")
CHATTER_A = fx.login_chatter("chatter_a")
FAN = "hey babe want my new video 15891843"


async def _eg_boom():
    raise KeyError(FAN)

server.app.add_api_route("/__eg_boom", _eg_boom, methods=["GET"])


def _reset() -> None:
    error_groups.install()
    error_groups._pending.clear()
    diag_api._app_error_buckets = diag_api.Buckets(10_000)

    async def go():
        async with get_session() as s:
            await s.execute(delete(ErrorGroup))
            await s.execute(delete(AppError))
    asyncio.run(go())


def _rows() -> list[ErrorGroup]:
    asyncio.run(error_groups.flush())

    async def go():
        async with get_session() as s:
            return list((await s.execute(select(ErrorGroup).order_by(ErrorGroup.id))).scalars())
    return asyncio.run(go())


def _no_fan_text(g: ErrorGroup) -> None:
    for part in (g.message, g.sample or "", g.frame or ""):
        assert "babe" not in part and "15891843" not in part, part


def case_a_relay_exception_groups_into_one_row_with_its_frame():
    _reset()
    c = TestClient(server.app, raise_server_exceptions=False)
    for _ in range(2):
        assert c.get("/__eg_boom").status_code == 500
    rows = [g for g in _rows() if g.source == "server"]
    assert len(rows) == 1, [(g.kind, g.frame, g.count) for g in rows]
    g = rows[0]
    assert (g.kind, g.count, g.message) == ("KeyError", 2, "GET /__eg_boom"), (g.kind, g.count, g.message)
    assert g.frame == "tests/test_error_groups.py:_eg_boom", g.frame
    _no_fan_text(g)


def case_loop_errors_and_logged_exceptions_are_grouped_once():
    _reset()
    error_groups.install()
    lg = logging.getLogger("of-relay.some_loop")
    for i in range(3):
        lg.error("tick failed for fan %s", FAN)
        lg.error(f"send failed: {FAN} #{i}")
    try:
        raise ValueError(FAN)
    except ValueError as exc:
        lg.exception("loop crashed")
        error_groups.capture_exc(exc, "server")
    lg.warning("not an error")
    rows = {g.kind: g for g in _rows()}
    errs = sorted(((g.message, g.count) for g in _rows() if g.kind == "ERROR"))
    assert errs == [("-", 3), ("tick failed for fan %s", 3)], "an f-string line is one group, its text dropped"
    rows = {g.kind: g for g in _rows()}
    assert set(rows) == {"ERROR", "ValueError"}, set(rows)
    assert rows["ValueError"].count == 1, "the server path must not count a logged exception twice"
    assert rows["ValueError"].message == "-", rows["ValueError"].message
    assert "logged at tests/test_error_groups.py:" in rows["ValueError"].sample, rows["ValueError"].sample
    for g in _rows():
        assert g.source == "log", g.source
        _no_fan_text(g)


def case_a_log_inside_the_lock_does_not_deadlock():
    _reset()
    with error_groups._lock:
        logging.getLogger("of-relay.reentrant").error("nested %s", 1)
    assert [g.count for g in _rows()] == [1]


def case_browser_errors_group_and_drop_fan_text():
    _reset()
    stack1 = ("TypeError: Cannot read properties of undefined\n"
              "    at renderChat (https://app.example/_next/static/chunks/app/messages-pro/page-a1b2c3d4.js?v=9:1:200)\n"
              "    at x (https://app.example/_next/static/chunks/472-deadbeef.js:2:3)")
    stack2 = ("TypeError: Cannot read properties of undefined\n"
              "    at e (https://app.example/_next/static/chunks/app/messages-pro/page-9999aaaa.js?v=10:1:200)")
    for n, stack in enumerate((stack1, stack2)):
        r = OWNER_A.post("/admin/errors", json={
            "kind": "error",
            "message": f"Cannot read properties of undefined (reading 'hi babe') {n}: {FAN}",
            "stack": stack,
        })
        assert r.json()["ok"], r.text
    rows = _rows()
    assert len(rows) == 1, [(g.kind, g.frame, g.message) for g in rows]
    g = rows[0]
    assert (g.source, g.kind, g.count) == ("browser", "TypeError", 2), (g.source, g.kind, g.count)
    assert g.message == "Cannot read properties of undefined", g.message
    assert g.frame == "error /_next/static/chunks/app/messages-pro/page.js", g.frame
    assert "app.example" not in g.sample and "?v=" not in g.sample and "a1b2c3d4" not in g.sample, g.sample
    _no_fan_text(g)


def case_browser_handles_emails_plain_prose_and_forged_fields_never_survive():
    _reset()
    stack = ("SecretFanLeak: hey babe send me your private pic\n"
             "    at fanHandleName (https://app.example/users/secret_fan/fan_file.js:1:2)\n"
             "fanHandleTwo@https://app.example/_next/static/chunks/app/messages-pro/page-0123abcd.js?token=abc:3:4\n"
             "ping @fanname at jane.doe@example.com:1:2 now\n"
             "    at reply @fanname jane.doe@example.com:1:2")
    r = OWNER_A.post("/admin/errors", json={
        "kind": "forged_fan_prose_kind",
        "message": "hey babe mail jane.doe@example.com or @fanname",
        "stack": stack,
    })
    assert r.json()["ok"], r.text
    (g,) = _rows()
    for part in (g.message, g.sample, g.frame, g.kind):
        for secret in ("babe", "fanname", "jane", "example.com", "secret_fan", "forged", "SecretFanLeak",
                       "token", "fanHandle", "fan_file", "0123abcd"):
            assert secret not in part, (secret, part)
    assert (g.kind, g.frame, g.message) == ("error", "error /_next/static/chunks/app/messages-pro/page.js", "-"), (
        g.kind, g.frame, g.message)
    assert g.sample.splitlines() == [
        "at /_next/static/chunks/app/messages-pro/page.js:3:4",
        "error: -",
    ], g.sample


def case_browser_and_server_fingerprints_separate_components_and_routes():
    _reset()
    for chunk in ("app/messages-pro/%5BaccountId%5D/%5BfanId%5D/page-1111aaaa.js", "app/settings/page-2222bbbb.js"):
        stack = f"TypeError: Cannot read properties of undefined\n    at e (https://app.example/_next/static/chunks/{chunk}:1:2)"
        error_groups.capture_browser("error", "Cannot read properties of undefined", stack)
    def shared_helper():
        raise KeyError("boom")
    for route in ("GET /admin/one", "GET /admin/two"):
        try:
            shared_helper()
        except KeyError as exc:
            error_groups.capture_exc(exc, "server", route)
    rows = _rows()
    assert sorted((g.source, g.frame, g.message) for g in rows) == [
        ("browser", "error /_next/static/chunks/app/messages-pro/[dyn]/[dyn]/page.js", "Cannot read properties of undefined"),
        ("browser", "error /_next/static/chunks/app/settings/page.js", "Cannot read properties of undefined"),
        ("server", "tests/test_error_groups.py:shared_helper", "GET /admin/one"),
        ("server", "tests/test_error_groups.py:shared_helper", "GET /admin/two"),
    ], [(g.source, g.frame, g.message) for g in rows]


def case_browser_oversize_media_type_nested_json_and_scrub_is_linear():
    import time
    _reset()
    big = OWNER_A.post("/admin/errors", content=b'{"message":"' + b"a" * (300 * 1024) + b'"}',
                       headers={"content-type": "application/json"})
    assert big.status_code == 413 and big.json() == {"ok": False, "too_big": True}, (big.status_code, big.text)
    plain = OWNER_A.post("/admin/errors", content=b'{"message":"x"}', headers={"content-type": "text/plain"})
    assert plain.status_code == 415, plain.status_code
    deep = OWNER_A.post("/admin/errors", content=b"[" * 5000 + b"]" * 5000,
                        headers={"content-type": "application/json"})
    assert deep.status_code == 422, deep.status_code
    t0 = time.perf_counter()
    error_groups.scrub("a" * 50_000)
    assert time.perf_counter() - t0 < 0.2, "scrub regex went superlinear"


def case_browser_posts_are_rate_limited_per_client():
    _reset()
    async def clear_actions():
        async with get_session() as s:
            await s.execute(delete(Action))
    asyncio.run(clear_actions())
    got = [CHATTER_A.post("/admin/errors", json={"message": "x"}).json() for _ in range(35)]
    limited = [b for b in got if b.get("limited")]
    assert len(limited) == 5 and not any(b["ok"] for b in limited), len(limited)
    async def error_actions():
        async with get_session() as s:
            return list((await s.execute(select(Action).where(Action.action == "POST /admin/errors"))).scalars())
    acts = asyncio.run(error_actions())
    assert len(acts) == 30, f"rate-limited POSTs must not write actions: {len(acts)}"
    assert all(not a.payload_json for a in acts), "POST /admin/errors must not snapshot raw bodies into actions"
    assert OWNER_A.post("/admin/errors", json={"message": "x"}).json()["ok"], "another client keeps its own budget"
    _reset()
    anon = _harness.make_client()
    anon.post("/admin/errors", json={"message": "anon"})
    assert error_groups._pending == {}, "an anonymous report is never grouped"


def case_rate_limiter_respects_max_keys_cap():
    _reset()
    diag_api._app_error_buckets = diag_api.Buckets(1)
    for client in (OWNER_A, MASTER, CHATTER_A):
        assert client.post("/admin/errors", json={"message": "x"}).json()["ok"]
    assert len(diag_api._app_error_buckets) == 2, len(diag_api._app_error_buckets)
    assert "__overflow__" in diag_api._app_error_buckets._store
    for k in list(diag_api._app_error_buckets._store):
        tok, at, _ = diag_api._app_error_buckets._store[k]
        diag_api._app_error_buckets._store[k] = (tok, at, 0.0)
    assert CHATTER_A.post("/admin/errors", json={"message": "x"}).json()["ok"]
    assert any(k.startswith("chatter:") for k in diag_api._app_error_buckets._store)


def case_warning_with_exc_info_captured_and_lineno_shift_keeps_fingerprint():
    _reset()
    root = logging.getLogger()
    def loop_a():
        raise ValueError("a")
    def loop_b():
        raise RuntimeError("b")
    for fn in (loop_a, loop_b):
        try:
            fn()
        except Exception:
            logging.getLogger("of-relay").warning("%s cycle failed", fn.__name__, exc_info=True)
    logging.getLogger("of-relay").warning("ordinary warning without exc")
    r1 = root.makeRecord("of-relay.shift", logging.ERROR, __file__, 100, "same %s", (1,), None, func="same_fn")
    r2 = root.makeRecord("of-relay.shift", logging.ERROR, __file__, 250, "same %s", (2,), None, func="same_fn")
    root.handle(r1)
    root.handle(r2)
    rows = _rows()
    by_kind = {(g.kind, g.frame): g.count for g in rows}
    assert by_kind[("ValueError", "tests/test_error_groups.py:loop_a")] == 1, by_kind
    assert by_kind[("RuntimeError", "tests/test_error_groups.py:loop_b")] == 1, by_kind
    assert by_kind[("ERROR", "tests/test_error_groups.py:same_fn")] == 2, by_kind
    assert "WARNING" not in {g.kind for g in rows}, by_kind


def case_drain_flushes_pending_and_requeue_handles_cancel_and_overflow():
    _reset()
    logging.getLogger("of-relay.drain").error("before stop %s", 1)
    assert asyncio.run(error_groups.drain()) == 1
    assert error_groups._pending == {}
    assert len(_rows()) == 1
    _reset()
    old_cap = error_groups.MAX_PENDING
    error_groups.MAX_PENDING = 1
    try:
        error_groups._add("log", "ERROR", "f:a", "m1", "s", "k1")
        batch = dict(error_groups._pending)
        error_groups._pending.clear()
        error_groups._add("log", "ERROR", "f:b", "m2", "s", "k2")
        error_groups._requeue(batch)
        assert error_groups.OVERFLOW in error_groups._pending, error_groups._pending
        assert error_groups._pending[error_groups.OVERFLOW]["n"] == 1
    finally:
        error_groups.MAX_PENDING = old_cap


def case_new_groups_past_the_cap_fold_into_overflow():
    _reset()
    old = error_groups.MAX_GROUPS
    error_groups.MAX_GROUPS = 3
    try:
        root = logging.getLogger()
        for i in range(5):
            root.handle(root.makeRecord("of-relay.cap", logging.ERROR, __file__, 900 + i,
                                        f"kind_{i} %s", (i,), None, func=f"fn_{i}"))
        rows = _rows()
    finally:
        error_groups.MAX_GROUPS = old
    assert len(rows) == 4, [(g.fingerprint, g.count) for g in rows]
    over = [g for g in rows if g.fingerprint == error_groups.OVERFLOW]
    assert len(over) == 1 and over[0].count == 2, [(g.fingerprint, g.count) for g in rows]


def case_browser_groups_have_their_own_cap():
    _reset()
    old = error_groups.MAX_BROWSER_GROUPS
    error_groups.MAX_BROWSER_GROUPS = 2
    try:
        for i in range(4):
            stack = f"TypeError: Cannot read properties of undefined\n    at e (https://app.example/_next/static/chunks/{100 + i}.js:1:2)"
            error_groups.capture_browser("error", "Cannot read properties of undefined", stack)
        logging.getLogger("of-relay.cap").error("server side %s", 1)
        rows = _rows()
    finally:
        error_groups.MAX_BROWSER_GROUPS = old
    got = sorted((g.source, g.fingerprint == error_groups.OVERFLOW_BROWSER, g.count) for g in rows)
    assert got == [("browser", False, 1), ("browser", False, 1), ("browser", True, 2), ("log", False, 1)], got


def case_a_row_another_process_wrote_meanwhile_is_merged():
    _reset()
    for _ in range(2):
        logging.getLogger("of-relay.race").error("raced %s", 1)
    (fp,) = error_groups._pending
    t = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            s.add(ErrorGroup(fingerprint=fp, source="log", kind="ERROR", message="m", count=5, first_seen=t,
                             last_seen=t))
    asyncio.run(seed())
    real, calls = error_groups.select, []

    def racing_select(*a):
        q = real(*a)
        calls.append(1)
        return q.where(false()) if len(calls) == 1 else q
    error_groups.select = racing_select
    try:
        rows = _rows()
    finally:
        error_groups.select = real
    assert [(g.fingerprint, g.count) for g in rows] == [(fp, 7)]


def case_a_failed_flush_keeps_its_batch():
    _reset()
    def err():
        logging.getLogger("of-relay.retry").error("retry %s", 1)
    err()
    real = error_groups.get_session

    def broken():
        raise RuntimeError("db down")
    error_groups.get_session = broken
    try:
        asyncio.run(error_groups.flush())
    finally:
        error_groups.get_session = real
    err()
    assert [g.count for g in _rows()] == [2]


def case_retention_drops_31_day_old_rows():
    _reset()
    old = datetime.utcnow() - timedelta(days=31)

    async def seed():
        async with get_session() as s:
            s.add(ErrorGroup(fingerprint="old", source="log", kind="ERROR", message="m", count=1,
                             first_seen=old, last_seen=old))
            s.add(ErrorGroup(fingerprint="new", source="log", kind="ERROR", message="m", count=1,
                             first_seen=old, last_seen=datetime.utcnow()))
            s.add(AppError(source="browser", kind="error", message="old", occurred_at=old))
            s.add(AppError(source="browser", kind="error", message="new"))
    asyncio.run(seed())
    os.environ["ERROR_TRACKER"] = "0"
    try:
        out = asyncio.run(db_retention.evict_audit_logs_once())
    finally:
        os.environ.pop("ERROR_TRACKER")
    assert (out["error_groups"], out["app_errors"]) == (1, 1), out
    assert [g.fingerprint for g in _rows()] == ["new"]

    async def left():
        async with get_session() as s:
            return [e.message for e in (await s.execute(select(AppError))).scalars()]
    assert asyncio.run(left()) == ["new"]


def case_the_list_is_master_only():
    _reset()
    logging.getLogger("of-relay.list").error("listed %s", 1)
    _rows()
    assert OWNER_A.get("/admin/errors/groups").status_code == 403
    assert CHATTER_A.get("/admin/errors/groups").status_code == 403
    assert _harness.make_client().get("/admin/errors/groups").status_code == 401
    r = MASTER.get("/admin/errors/groups")
    assert r.status_code == 200, r.text
    assert [(g["kind"], g["message"], g["count"]) for g in r.json()["list"]] == [("ERROR", "listed %s", 1)], r.json()


def case_switch_off_captures_nothing():
    _reset()
    os.environ["ERROR_TRACKER"] = "0"
    try:
        assert error_groups.install() is False
        error_groups.capture_exc(RuntimeError("x"))
        error_groups.capture_browser("error", "x", None)
        assert error_groups._pending == {}
    finally:
        os.environ.pop("ERROR_TRACKER")


_harness.run()
