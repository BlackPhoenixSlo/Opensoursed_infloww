#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402

from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.responses import StreamingResponse  # noqa: E402

import _agency_fixtures as fx  # noqa: E402

CLIENT = _harness.make_client()
import diag_api  # noqa: E402
import request_log  # noqa: E402
import server  # noqa: E402
import throughput  # noqa: E402
from of_client import READ_TIMING  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER_A = fx.login_owner("agency_a_owner")


@server.app.get("/__reqlog/{account_id}/echo")
def _echo(account_id: str, request: Request):
    return {"rid": request.state.request_id}


@server.app.get("/__reqlog_slow")
def _slow():
    time.sleep(0.02)
    return {"ok": True}


@server.app.get("/__reqlog_sse")
async def _sse():
    async def frames():
        yield b"data: one\n\n"
    return StreamingResponse(frames(), media_type="text/event-stream")


@server.app.get("/__reqlog_bad_timing/{v}")
async def _bad_timing(v: str):
    READ_TIMING.get()["call_s"] = {"str": "x", "nan": float("nan"), "inf": float("inf")}[v]
    return {"ok": True}


@server.app.get("/__reqlog_late_stream")
async def _late_stream():
    async def frames():
        await asyncio.sleep(5)
        yield b"late"
    return StreamingResponse(frames(), media_type="image/jpeg")


@server.app.get("/__reqlog_boom")
def _boom():
    raise RuntimeError("reqlog-boom")


class _Tap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[tuple[int, str]] = []

    def emit(self, record):
        msg = record.getMessage()
        if msg.startswith("req id="):
            self.lines.append((record.levelno, msg))


def _logged(client, path, **kw):
    tap = _Tap()
    logging.getLogger("of-relay").addHandler(tap)
    try:
        r = client.get(path, **kw)
    finally:
        logging.getLogger("of-relay").removeHandler(tap)
    return r, tap.lines


def case_one_line_with_id_template_status_ms_and_state():
    r, lines = _logged(CLIENT, "/__reqlog/12345678/echo")
    assert r.status_code == 200, r.text
    rid = r.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{10}", rid), rid
    assert r.json()["rid"] == rid, "request.state.request_id is the echoed id"
    assert len(lines) == 1, lines
    level, line = lines[0]
    assert level == logging.INFO, lines
    assert re.fullmatch(rf"req id={rid} method=GET path=/__reqlog/{{account_id}}/echo "
                        r"status=200 ms=\d+\.\d acct=12345678 q=-", line), line


def case_query_key_names_only_sorted_and_cleaned():
    r, lines = _logged(CLIENT, "/__reqlog/1/echo?zeta=secret%40mail.com&bust=987654&bust=1&fl%3Bag&a+b=x")
    assert r.status_code == 200, r.text
    line = lines[0][1]
    assert line.endswith(" acct=1 q=ab,bust,flag,zeta"), line
    assert "secret" not in line and "987654" not in line, line


def case_incoming_id_honoured_and_cleaned():
    r, lines = _logged(CLIENT, "/__reqlog/1/echo", headers={"X-Request-Id": "abc123"})
    assert r.headers["x-request-id"] == "abc123", r.headers
    assert lines[0][1].startswith("req id=abc123 "), lines
    r, lines = _logged(CLIENT, "/__reqlog/1/echo", headers={"X-Request-Id": "a b;c=" + "x" * 99})
    assert r.headers["x-request-id"] == "abc" + "x" * 61, r.headers


def case_generated_ids_always_pass_the_perf_rid_rule():
    saved, seq = request_log.secrets.token_hex, iter(["1234567890", "0987654321", "12345abcde"])
    request_log.secrets.token_hex = lambda n: next(seq)
    try:
        r = CLIENT.get("/__reqlog/1/echo")
    finally:
        request_log.secrets.token_hex = saved
    assert r.headers["x-request-id"] == "12345abcde", r.headers
    ids = [request_log._new_rid() for _ in range(5000)]
    assert [i for i in ids if not diag_api._PERFLOG_RID.fullmatch(i)] == [], ids[:5]


def case_signed_in_owner_is_user():
    r, lines = _logged(OWNER_A, "/__reqlog/1/echo")
    assert r.status_code == 200, r.text
    assert f" user={IDS['agency_a_owner']}" in lines[0][1], lines


def case_health_probes_not_logged():
    for path in ("/livez", "/health"):
        r, lines = _logged(CLIENT, path)
        assert lines == [], (path, lines)
        assert "x-request-id" not in r.headers, (path, r.headers)


def case_slow_threshold_flips_to_warning():
    os.environ["CHATTERLY_SLOW_REQ_MS"] = "1"
    try:
        _r, lines = _logged(CLIENT, "/__reqlog_slow")
        _r, sse = _logged(CLIENT, "/__reqlog_sse")
    finally:
        os.environ.pop("CHATTERLY_SLOW_REQ_MS")
    assert lines[0][0] == logging.WARNING, lines
    assert sse[0][0] == logging.INFO and sse[0][1].endswith(" stream=1 q=-"), sse
    _r, lines = _logged(CLIENT, "/__reqlog_slow")
    assert lines[0][0] == logging.INFO, lines


def case_server_timing_on_plain_responses_never_on_streams():
    plain = CLIENT.get("/__reqlog/123456789/echo")
    assert re.fullmatch(r"up;dur=0, upn;dur=0, lane;dur=0, sign;dur=0, total;dur=\d+", plain.headers["server-timing"]), \
        plain.headers
    sse = CLIENT.get("/__reqlog_sse")
    assert "server-timing" not in sse.headers and sse.headers.get("x-request-id"), sse.headers


def case_total_is_the_whole_server_time_to_first_byte():
    t0 = time.perf_counter()
    r = CLIENT.get("/__reqlog_slow")
    wall = (time.perf_counter() - t0) * 1000
    parts = dict(p.split(";dur=") for p in r.headers["server-timing"].split(", "))
    total = int(parts.pop("total"))
    assert 20 <= total <= wall and all(total >= int(v) for v in parts.values()), (total, wall, parts)


def case_background_request_line_says_pri_bg():
    _r, bg = _logged(CLIENT, "/__reqlog/12345678/echo", headers={"X-Priority": "Background"})
    _r, user = _logged(CLIENT, "/__reqlog/12345678/echo", headers={"X-Priority": "user"})
    assert bg[0][1].endswith(" acct=12345678 pri=bg q=-"), bg
    assert " pri=" not in user[0][1], user
    _r, forced = _logged(CLIENT, server._ONLINE_IDS_PATH, headers={"X-Account-Id": "12345678"})
    assert " pri=bg " in forced[0][1] and f"path={server._ONLINE_IDS_PATH} " in forced[0][1], forced


def case_bad_timing_value_skips_server_timing_but_serves_the_request():
    for v in ("str", "nan", "inf"):
        r = CLIENT.get(f"/__reqlog_bad_timing/{v}")
        assert r.status_code == 200 and r.json() == {"ok": True}, (v, r.status_code, r.text)
        assert "server-timing" not in r.headers and r.headers.get("x-request-id"), (v, r.headers)


def case_404_gets_a_line_and_the_header():
    r, lines = _logged(CLIENT, "/no/such/route")
    assert r.status_code == 404, r.status_code
    assert r.headers.get("x-request-id"), r.headers
    assert " path=/no/such/route status=404 " in lines[0][1], lines


def case_unhandled_error_logs_500_and_reraises():
    client = TestClient(server.app, raise_server_exceptions=False)
    r, lines = _logged(client, "/__reqlog_boom")
    assert r.status_code == 500, r.status_code
    assert " path=/__reqlog_boom status=500 " in lines[0][1], lines
    rid = lines[0][1].split()[1].removeprefix("id=")
    errs = fx.login_owner("agency_master").get("/admin/errors").json()
    mine = [e for e in errs["list"] if "reqlog-boom" in (e.get("message") or "")]
    assert mine and mine[0]["context"] == {"request_id": rid}, (rid, mine)


def case_browser_gone_before_first_byte_logs_499_and_no_5xx():
    async def receive():
        return {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)

    async def drop():
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
                 "path": "/__reqlog_late_stream", "raw_path": b"/__reqlog_late_stream", "root_path": "",
                 "query_string": b"", "headers": [(b"host", b"testserver")],
                 "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
        try:
            await server.app(scope, receive, send)
        except RuntimeError as err:
            return str(err)

    sent: list = []
    throughput._rows.clear()
    tap = _Tap()
    logging.getLogger("of-relay").addHandler(tap)
    try:
        err = asyncio.run(drop())
    finally:
        logging.getLogger("of-relay").removeHandler(tap)
    assert err == "No response returned.", err
    assert " path=/__reqlog_late_stream status=499 " in tap.lines[0][1], tap.lines
    rows = [r for (_, kind, grp), r in throughput._rows.items() if grp == "/__reqlog_late_stream"]
    assert rows and rows[0][:3] == [1, 1, 0], rows


def case_real_exception_after_disconnect_still_logs_500_and_5xx():
    async def receive():
        return {"type": "http.disconnect"}

    async def send(msg):
        pass

    async def inner(scope, recv, snd):
        assert (await recv())["type"] == "http.disconnect"
        raise ValueError("real-backend-crash")

    async def run():
        from types import SimpleNamespace
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
                 "path": "/__reqlog_disconnect_then_boom", "raw_path": b"/__reqlog_disconnect_then_boom",
                 "root_path": "", "query_string": b"", "headers": [(b"host", b"testserver")],
                 "route": SimpleNamespace(path="/__reqlog_disconnect_then_boom"),
                 "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
        try:
            await request_log.RequestLog(inner)(scope, receive, send)
        except ValueError as err:
            return str(err)

    throughput._rows.clear()
    tap = _Tap()
    logging.getLogger("of-relay").addHandler(tap)
    try:
        err = asyncio.run(run())
    finally:
        logging.getLogger("of-relay").removeHandler(tap)
    assert err == "real-backend-crash", err
    assert " path=/__reqlog_disconnect_then_boom status=500 " in tap.lines[0][1], tap.lines
    rows = [r for (_, kind, grp), r in throughput._rows.items() if grp == "/__reqlog_disconnect_then_boom"]
    assert rows and rows[0][:3] == [1, 0, 1], rows


def case_non_ascii_query_keys_keep_response_and_log():
    r, lines = _logged(CLIENT, "/__reqlog/1/echo?%FF=1&%E2%82%AC=2&caf%C3%A9=3&bust=4")
    assert r.status_code == 200 and lines[0][1].endswith(" acct=1 q=bust,caf"), lines


def case_large_query_preserves_safety_keys():
    query = "&".join(f"a{i:04d}=" + "x" * 80 for i in range(120)) + "&%62ust=1&refresh"
    r, lines = _logged(CLIENT, "/__reqlog/1/echo?" + query)
    keys = lines[0][1].rsplit(" q=", 1)[1]
    assert r.status_code == 200 and len(keys) <= 128
    assert {"bust", "refresh", "!"} <= set(keys.split(",")), keys


def case_throwing_request_logger_preserves_response_and_app_exception():
    class BrokenLog(logging.Handler):
        def emit(self, record):
            if record.getMessage().startswith("req id="):
                raise ValueError("logger broke")

    logger, sink = logging.getLogger("of-relay"), BrokenLog()
    logger.addHandler(sink)
    try:
        assert CLIENT.get("/__reqlog/1/echo").status_code == 200
        try:
            CLIENT.get("/__reqlog_boom")
        except RuntimeError as err:
            assert str(err) == "reqlog-boom"
        else:
            raise AssertionError("expected original application exception")
    finally:
        logger.removeHandler(sink)


_harness.run()
