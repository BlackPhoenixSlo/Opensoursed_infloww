import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import types  # noqa: E402

from curl_cffi import requests  # noqa: E402
from curl_cffi.const import CurlECode  # noqa: E402

import of_client  # noqa: E402
from _of_wire import fake_wire  # noqa: E402
from of_client import (  # noqa: E402
    API_BASE, FULL_RETRY, INTERACTIVE_READ, INTERACTIVE_RETRY, OFClient, Raise, Retry,
    retry_step,
)

F, I = FULL_RETRY, INTERACTIVE_RETRY
NOCOUNT = FULL_RETRY._replace(counts=False)

TABLE = [
    (F, 0, "proxy", True, Retry(0.4)),
    (F, 1, "proxy", True, Retry(0.8)),
    (F, 2, "proxy", True, Retry(1.6)),
    (F, 3, "proxy", True, Retry(3.2)),
    (F, 3, "proxy", False, Retry(3.2)),
    (I, 0, "proxy", True, Retry(0.2)),
    (F, 4, "proxy", True, Raise(True)),
    (F, 4, "proxy", False, Raise(True)),
    (I, 1, "proxy", True, Raise(False)),
    (NOCOUNT, 4, "proxy", True, Raise(False)),
    (I._replace(counts=True), 1, "proxy", True, Raise(True)),
    (F, 0, "couldnt_connect", True, Raise(True)),
    (F, 0, "couldnt_connect", False, Raise(False)),
    (I, 0, "couldnt_connect", True, Raise(False)),
    (F, 2, "couldnt_connect", True, Raise(True)),
    (F, 0, "connection", True, Raise(False)),
    (I, 0, "connection", False, Raise(False)),
]


def case_retry_step_table():
    for policy, attempt, kind, proxied, want in TABLE:
        got = retry_step(policy, attempt, kind, proxied, rng=lambda: 1.0)
        assert type(got) is type(want) and got == want, (policy, attempt, kind, proxied, got, want)


def case_full_pauses_double_over_five_tries():
    pauses = [s.pause for a in range(F.tries)
              if isinstance(s := retry_step(F, a, "proxy", True, rng=lambda: 1.0), Retry)]
    assert pauses == [0.4, 0.8, 1.6, 3.2], pauses


JITTER = [
    (F, 0, 0.0, 0.2),
    (F, 0, 0.5, 0.3),
    (F, 3, 0.0, 1.6),
    (F, 3, 0.5, 2.4),
    (F, 3, 0.25, 2.0),
    (I, 0, 0.0, 0.1),
    (I, 0, 0.5, 0.15),
]


def case_retry_step_equal_jitter_table():
    for policy, attempt, draw, want in JITTER:
        got = retry_step(policy, attempt, "proxy", True, rng=lambda d=draw: d)
        assert isinstance(got, Retry) and abs(got.pause - want) < 1e-9, (policy, attempt, draw, got, want)
    pauses = {retry_step(F, 3, "proxy", True).pause for _ in range(200)}
    assert all(1.6 <= p < 3.2 for p in pauses) and len(pauses) > 100, sorted(pauses)[:5]
    assert retry_step(F, 4, "proxy", True, rng=lambda: 0.0) == Raise(True)


def _bare(proxy_url="http://u:p@host:1234"):
    c = OFClient.__new__(OFClient)
    c.account_id = c.user_id = "999"
    c.proxy_label = "px1"
    c.proxy_url = proxy_url
    return c


class _Spy:
    def __enter__(self):
        self.sleeps, self.records = [], []
        self._sleep, self._record = of_client.time.sleep, of_client.proxy_health.record
        self._random = of_client.random
        of_client.time.sleep = self.sleeps.append
        of_client.proxy_health.record = lambda *a: self.records.append(a)
        of_client.random = types.SimpleNamespace(random=lambda: 1.0)
        return self

    def __exit__(self, *_):
        of_client.time.sleep, of_client.proxy_health.record = self._sleep, self._record
        of_client.random = self._random


def _raising(exc, calls):
    def fn():
        calls.append(1)
        raise exc
    return fn


def case_proxy_retry_full_sleeps_then_counts_once():
    c, calls = _bare(), []
    err = requests.exceptions.ProxyError("CONNECT 403")
    with _Spy() as spy:
        try:
            c._proxy_retry(_raising(err, calls), what="t", policy=F)
        except requests.exceptions.ProxyError:
            pass
        else:
            raise AssertionError("no raise")
    assert len(calls) == 5, calls
    assert spy.sleeps == [0.4, 0.8, 1.6, 3.2], spy.sleeps
    assert spy.records == [("px1", False, "CONNECT 403")], spy.records


def case_proxy_retry_interactive_does_not_count():
    c, calls = _bare(), []
    with _Spy() as spy:
        try:
            c._proxy_retry(_raising(requests.exceptions.ProxyError("x"), calls), policy=I)
        except requests.exceptions.ProxyError:
            pass
    assert len(calls) == 2 and spy.sleeps == [0.2] and spy.records == [], (calls, spy.sleeps, spy.records)


def case_proxy_retry_curl7_proxied_vs_direct():
    for proxy_url, want in (("http://u:p@h:1", [("px1", False, "refused")]), (None, [])):
        c, calls = _bare(proxy_url), []
        err = requests.exceptions.ConnectionError("refused", code=CurlECode.COULDNT_CONNECT)
        with _Spy() as spy:
            try:
                c._proxy_retry(_raising(err, calls), policy=F)
            except requests.exceptions.ConnectionError:
                pass
        assert len(calls) == 1 and spy.sleeps == [] and spy.records == want, (proxy_url, spy.records)


CONNECT_TIMEOUT = "Failed to perform, curl: (28) Connection timed out after 30002 ms."


def case_proxy_retry_connect_timeout_counts_like_curl7_read_timeout_does_not():
    cases = (
        ("http://u:p@h:1", F, requests.exceptions.Timeout(CONNECT_TIMEOUT, CurlECode.OPERATION_TIMEDOUT), True),
        ("http://u:p@h:1", F, requests.exceptions.ConnectTimeout("connect", CurlECode.OPERATION_TIMEDOUT), True),
        ("http://u:p@h:1", F, requests.exceptions.Timeout(
            "Resolving timed out after 30000 milliseconds", CurlECode.OPERATION_TIMEDOUT), True),
        (None, F, requests.exceptions.Timeout(CONNECT_TIMEOUT, CurlECode.OPERATION_TIMEDOUT), False),
        ("http://u:p@h:1", I, requests.exceptions.Timeout(CONNECT_TIMEOUT, CurlECode.OPERATION_TIMEDOUT), False),
        ("http://u:p@h:1", F, requests.exceptions.Timeout(
            "Operation timed out after 30001 milliseconds with 512 bytes received",
            CurlECode.OPERATION_TIMEDOUT), False),
        ("http://u:p@h:1", F, requests.exceptions.ReadTimeout("read", CurlECode.OPERATION_TIMEDOUT), False),
    )
    for proxy_url, policy, err, counted in cases:
        c, calls = _bare(proxy_url), []
        with _Spy() as spy:
            try:
                c._proxy_retry(_raising(err, calls), policy=policy)
            except BaseException as got:  # noqa: BLE001 — identity is the assertion
                assert got is err, (err, got)
            else:
                raise AssertionError("no raise")
        want = [("px1", False, str(err))] if counted else []
        assert len(calls) == 1 and spy.sleeps == [] and spy.records == want, (proxy_url, err, spy.records)


def case_proxy_retry_other_connection_error_not_counted():
    c, calls = _bare(), []
    err = requests.exceptions.ConnectionError("reset", code=CurlECode.RECV_ERROR)
    with _Spy() as spy:
        try:
            c._proxy_retry(_raising(err, calls), policy=F)
        except requests.exceptions.ConnectionError:
            pass
    assert len(calls) == 1 and spy.records == [], spy.records


def case_proxy_retry_reraises_same_object_and_passes_others_through():
    errs = (requests.exceptions.ProxyError("p"),
            requests.exceptions.ConnectionError("c", code=CurlECode.COULDNT_CONNECT),
            requests.exceptions.ConnectionError("r", code=CurlECode.RECV_ERROR),
            requests.exceptions.Timeout("t"), RuntimeError("boom"))
    for err in errs:
        c, calls = _bare(), []
        with _Spy() as spy:
            try:
                c._proxy_retry(_raising(err, calls), policy=I)
            except BaseException as got:  # noqa: BLE001 — identity is the assertion
                assert got is err, (err, got)
            else:
                raise AssertionError("no raise")
        if isinstance(err, (requests.exceptions.ProxyError, requests.exceptions.ConnectionError)):
            continue
        assert len(calls) == 1 and spy.sleeps == [] and spy.records == [], (err, calls, spy.records)


def case_proxy_retry_recovers_after_a_blip():
    c, n = _bare(), []

    def fn():
        n.append(1)
        if len(n) < 3:
            raise requests.exceptions.ProxyError("blip")
        return "ok"
    with _Spy() as spy:
        assert c._proxy_retry(fn, policy=F) == "ok"
    assert spy.sleeps == [0.4, 0.8] and spy.records == [], (spy.sleeps, spy.records)


def case_interactive_retry_global_read_at_call_time():
    sent = []

    def _get(url, *a, **kw):
        sent.append(url)
        raise requests.exceptions.ProxyError("CONNECT 403")
    c = _bare()
    c.user_agent, c.timeout_s, c._x_hash = "ua", 5, "HASH"
    c._signed_headers = lambda url: {}
    fake_wire(c, types.SimpleNamespace(get=_get))
    saved = of_client.INTERACTIVE_RETRY
    of_client.INTERACTIVE_RETRY = saved._replace(tries=3)
    token = INTERACTIVE_READ.set(True)
    try:
        with _Spy() as spy:
            try:
                c.request("GET", f"{API_BASE}/chats")
            except requests.exceptions.ProxyError:
                pass
    finally:
        INTERACTIVE_READ.reset(token)
        of_client.INTERACTIVE_RETRY = saved
    assert len(sent) == 3 and spy.sleeps == [0.2, 0.4], (sent, spy.sleeps)


_harness.run()
