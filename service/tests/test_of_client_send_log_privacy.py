import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import logging  # noqa: E402
import threading  # noqa: E402
import types  # noqa: E402

from curl_cffi import requests  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import of_client  # noqa: E402
import server  # noqa: E402
from of_client import API_BASE, OFAPIError, OFClient, OFSessionRetired  # noqa: E402
from _of_wire import fake_wire  # noqa: E402

ACCOUNT = "777000111"
FAN = "424242999"
SENTINEL = "of-raw-body-sentinel"
BODY = '{"error":{"code":0,"message":"' + SENTINEL + '"}}'
URL = f"{API_BASE}/chats/{FAN}/messages"


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _client(exc, cold=False):
    def _fail(*_a, **_kw):
        raise exc
    c = OFClient.__new__(OFClient)
    c.account_id = c.user_id = ACCOUNT
    c.user_agent = "ua"
    c.timeout_s = 5
    c._x_hash = None if cold else "HASH"
    c._x_hash_lock = threading.Lock()
    c._x_hash_flight = None
    c.proxy_label = None
    c.proxy_url = "http://u:p@host:1234"
    c.session_path = None
    c._signed_headers = lambda url: {}
    return fake_wire(c, types.SimpleNamespace(get=_fail, request=_fail))


def _lines(method, call, pool=False):
    seen, root = _Lines(), logging.getLogger()
    level, real_sleep = root.level, of_client.time.sleep
    reg, real = server.proxy_registry, (server._resolve_account_id, server.proxy_registry.get_for_account,
                                        server.proxy_registry.is_pool)
    if pool:
        server._resolve_account_id = lambda _req: ACCOUNT
        reg.get_for_account, reg.is_pool = (lambda _aid: object()), (lambda _p: True)
    root.addHandler(seen)
    root.setLevel(logging.DEBUG)
    of_client.time.sleep = lambda _s: None
    req = types.SimpleNamespace(method=method, headers={}, query_params={})
    token = server._request_ctx.set(req)
    try:
        server._proxy(call)
    except HTTPException:
        pass
    else:
        raise AssertionError("the failing call answered")
    finally:
        server._request_ctx.reset(token)
        server._resolve_account_id, reg.get_for_account, reg.is_pool = real
        of_client.time.sleep = real_sleep
        root.setLevel(level)
        root.removeHandler(seen)
    return seen.lines


def _via_client(method, exc, cold=False, pool=False):
    c = _client(exc, cold)
    return _lines(method, lambda: c.request(method, URL), pool)


_CONNECT_403 = requests.exceptions.ProxyError(f"Failed to perform, curl: (56) CONNECT tunnel failed, response 403 {BODY}", 56)
_ERRORS = (
    (requests.exceptions.ConnectionError(f"Failed to perform, curl: (52) Empty reply {BODY}", 52), "curl_52"),
    (requests.exceptions.Timeout(f"Failed to perform, curl: (28) Operation timed out {BODY}", 28), "timeout"),
    (_CONNECT_403, "connect_403"),
    (OFSessionRetired(), "retired"),
)


def _no_leak(lines):
    for line in lines:
        for leak in (FAN, SENTINEL, "Empty reply", "Operation timed out", "CONNECT tunnel"):
            assert leak not in line, (leak, line)


def case_every_line_of_a_failed_send_incl_retries_has_no_fan_id_or_error_text():
    for exc, token in _ERRORS:
        lines = _via_client("POST", exc)
        assert lines, type(exc).__name__
        _no_leak(lines)
        finals = [ln for ln in lines if ln.startswith(("http_error ", "timeout ", "proxy_error "))]
        assert len(finals) == 1, (token, lines)
        assert f"account={ACCOUNT} " in finals[0] and "url=/api2/v2/chats/:id/messages " in finals[0], finals[0]
        assert finals[0].endswith(f"err={token}"), finals[0]
        for retry in (ln for ln in lines if ln.startswith("proxy_error_retry ")):
            assert f"account={ACCOUNT} " in retry and " POST /api2/v2/chats/:id/messages " in retry, retry
            assert retry.endswith(f"err={token}"), retry


def case_a_send_retries_before_its_final_line():
    lines = _via_client("POST", _CONNECT_403)
    assert sum(ln.startswith("proxy_error_retry ") for ln in lines) >= 1, lines
    assert any(ln == "proxy_unreachable: connect_403" for ln in lines), lines


def case_a_cold_send_warming_its_x_hash_logs_only_the_class():
    lines = _via_client("POST", _CONNECT_403, cold=True)
    _no_leak(lines)
    retries = [ln for ln in lines if ln.startswith("proxy_error_retry ")]
    assert retries and all(" x-hash " in ln and ln.endswith("err=connect_403") for ln in retries), lines


def case_a_pooled_proxy_failure_on_a_send_logs_only_the_class():
    for exc, token in _ERRORS[:3]:
        lines = _via_client("POST", exc, pool=True)
        _no_leak(lines)
        assert f"inflowwww_proxy_error account={ACCOUNT}: {token}" in lines, lines


def case_a_fan_id_length_number_never_reaches_a_send_log():
    big = requests.exceptions.ProxyError(f"Failed to perform, curl: (56) CONNECT tunnel failed, response {FAN}", 56)
    lines = _via_client("POST", big)
    _no_leak(lines)
    assert "proxy_unreachable: connect_other" in lines, lines
    body = '{"error":{"code":' + FAN + ',"message":"x"}}'

    def refuse():
        raise OFAPIError("400", response=types.SimpleNamespace(status_code=400, text=body))
    lines = _lines("POST", refuse)
    _no_leak(lines)
    assert "upstream error: 400 code=other" in lines, lines


def case_of_refusal_of_a_send_logs_status_and_code_only():
    def refuse():
        raise OFAPIError(f"400 for {URL}\n{BODY}", response=types.SimpleNamespace(status_code=400, text=BODY))
    lines = _lines("POST", refuse)
    _no_leak(lines)
    assert "upstream error: 400 code=0" in lines, lines


def case_too_fast_refusal_still_reads_as_one():
    body = '{"error":{"code":0,"message":"Please allow 10 seconds before sending again"}}'

    def refuse():
        raise OFAPIError("400", response=types.SimpleNamespace(status_code=400, text=body))
    assert "upstream error: 400 code=0 (allow 10 seconds)" in _lines("POST", refuse)


def case_read_failure_lines_keep_their_detail():
    lines = _via_client("GET", _CONNECT_403)
    final, = (ln for ln in lines if ln.startswith("proxy_error "))
    assert f"account={ACCOUNT} " in final and f"url=/api2/v2/chats/{FAN}/messages " in final, final
    assert "err=Failed to perform, curl: (56) CONNECT tunnel failed, response 403" in final, final
    assert any(ln.startswith("proxy_unreachable: Failed to perform") for ln in lines), lines
    retry = next(ln for ln in lines if ln.startswith("proxy_error_retry "))
    assert f"GET /api2/v2/chats/{FAN}/messages " in retry and "err=Failed to perform" in retry, retry


def case_curls_trailing_period_after_a_connect_code_still_reads_as_the_code():
    dotted = requests.exceptions.ProxyError(
        "Failed to perform, curl: (56) CONNECT tunnel failed, response 403. See https://curl.se/libcurl/c/libcurl-errors.html", 56)
    assert of_client.err_class(dotted) == "connect_403"
    assert of_client.err_class(requests.exceptions.ProxyError("CONNECT tunnel failed, response ", 56)) == "connect_other"


def case_denied_and_deactivated_write_lines_carry_no_fan_id():
    import account_health
    c = _client(OSError("unused"))
    for url, refuse in ((f"{API_BASE}/log/{FAN}", False), (URL, True)):
        seen, root = _Lines(), logging.getLogger()
        real = account_health.refuses_writes
        account_health.refuses_writes = lambda _aid: refuse
        root.addHandler(seen)
        try:
            c.request("POST", url)
        except (of_client.OFDeniedError, of_client.OFDeactivatedError):
            pass
        else:
            raise AssertionError("the write went out")
        finally:
            account_health.refuses_writes = real
            root.removeHandler(seen)
        mine = [ln for ln in seen.lines if ln.startswith(("denied ", "deactivated "))]
        assert len(mine) == 1 and "/:id" in mine[0], seen.lines
        _no_leak(mine)


def case_a_redirected_write_is_an_error_not_a_send():
    c = _client(OSError("unused"))
    moved = types.SimpleNamespace(ok=True, status_code=302, url=URL, text="", json=lambda: None)
    c.request = lambda *_a, **_kw: moved
    try:
        c.request_json("POST", URL, json_body={"text": "hi"})
    except OFAPIError as e:
        assert e.response is moved
    else:
        raise AssertionError("a 302 on a write read as sent")
    assert c.request_json("GET", URL) is None


_harness.run()
