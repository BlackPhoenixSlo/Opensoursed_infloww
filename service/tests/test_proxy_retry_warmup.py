import sys
import os
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from curl_cffi import requests  # noqa: E402
import of_client  # noqa: E402
from of_client import OFClient  # noqa: E402

_PROXY_403 = "Failed to perform, curl: (56) CONNECT tunnel failed, response 403"


def _bare_client(http):
    c = OFClient.__new__(OFClient)
    c.account_id = "TEST"
    c.user_id = "999"
    c.user_agent = "ua"
    c.timeout_s = 5
    c._x_hash = None
    c._x_hash_lock = threading.Lock()
    c._x_hash_flight = None
    c.proxy_label = "dc"
    c.proxy_url = "http://u:p@host:1234"
    c.http = http
    return c


class _Resp:
    def __init__(self, text="  HASHVAL  ", ok=True):
        self.text = text
        self.ok = ok

    def raise_for_status(self):
        pass


def case_xhash_retries_then_succeeds():
    calls = {"n": 0}

    def flaky_get(url, **kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.exceptions.ProxyError(_PROXY_403)
        return _Resp()

    c = _bare_client(types.SimpleNamespace(get=flaky_get))
    real_random, of_client.random = of_client.random, types.SimpleNamespace(random=lambda: 1.0)
    t0 = time.monotonic()
    try:
        h = c._ensure_x_hash()
    finally:
        of_client.random = real_random
    dt = (time.monotonic() - t0) * 1000
    assert h == "HASHVAL", h
    assert calls["n"] == 3, calls["n"]
    assert dt >= 1200, f"expected 0.4s + 0.8s pauses, got {dt:.0f}ms"


def case_xhash_cached_after_first_fetch():
    calls = {"n": 0}

    def count_get(url, **kw):
        calls["n"] += 1
        return _Resp()

    c = _bare_client(types.SimpleNamespace(get=count_get))
    c._ensure_x_hash()
    c._ensure_x_hash()
    assert calls["n"] == 1, calls["n"]


def case_xhash_persistent_failure_raises_after_five():
    for draw, want in ((1.0, [0.4, 0.8, 1.6, 3.2]), (0.0, [0.2, 0.4, 0.8, 1.6])):
        calls = {"n": 0}
        pauses = []

        def always_fail(url, **kw):
            calls["n"] += 1
            raise requests.exceptions.ProxyError(_PROXY_403)

        c = _bare_client(types.SimpleNamespace(get=always_fail))
        real_sleep, real_random = of_client.time.sleep, of_client.random
        of_client.time.sleep = pauses.append
        of_client.random = types.SimpleNamespace(random=lambda d=draw: d)
        try:
            c._ensure_x_hash()
            assert False, "should have raised ProxyError"
        except requests.exceptions.ProxyError:
            assert calls["n"] == 5, (draw, calls["n"])
            assert pauses == want, (draw, pauses)
        finally:
            of_client.time.sleep, of_client.random = real_sleep, real_random


def case_egress_ip_retries_then_succeeds():
    calls = {"n": 0}

    def flaky_get(url, **kw):
        calls["n"] += 1
        if calls["n"] < 2:
            raise requests.exceptions.ProxyError(_PROXY_403)
        return _Resp(text="1.2.3.4")

    c = _bare_client(types.SimpleNamespace(get=flaky_get))
    ip = c.egress_ip()
    assert ip == "1.2.3.4", ip
    assert calls["n"] == 2, calls["n"]


def case_xhash_concurrent_coalesces():
    calls = {"n": 0}
    entered = threading.Event()
    release = threading.Event()

    def slow_get(url, **kw):
        calls["n"] += 1
        entered.set()
        release.wait(2.0)
        return _Resp(text="COALESCED")

    c = _bare_client(types.SimpleNamespace(get=slow_get))
    out: list[str] = []
    threads = [threading.Thread(target=lambda: out.append(c._ensure_x_hash())) for _ in range(4)]
    for t in threads:
        t.start()
    assert entered.wait(2.0)
    time.sleep(0.05)
    release.set()
    for t in threads:
        t.join(2.0)
    assert calls["n"] == 1, calls["n"]
    assert out == ["COALESCED"] * 4, out


def case_xhash_waiters_share_leader_failure():
    calls = {"n": 0}
    entered, release = threading.Event(), threading.Event()

    def failing_get(url, **kw):
        calls["n"] += 1
        entered.set()
        release.wait(2.0)
        raise requests.exceptions.ProxyError(_PROXY_403)

    c = _bare_client(types.SimpleNamespace(get=failing_get))
    errs: list[BaseException] = []

    def run(policy):
        try:
            c._ensure_x_hash(policy=policy)
        except BaseException as e:
            errs.append(e)

    real_random, of_client.random = of_client.random, types.SimpleNamespace(random=lambda: 0.0)
    try:
        leader = threading.Thread(target=run, args=(of_client.FULL_RETRY,))
        leader.start()
        assert entered.wait(2.0)
        waiters = [threading.Thread(target=run, args=(p,))
                   for p in (of_client.INTERACTIVE_RETRY, of_client.FULL_RETRY, of_client.INTERACTIVE_RETRY)]
        for t in waiters:
            t.start()
        time.sleep(0.05)
        release.set()
        for t in [leader, *waiters]:
            t.join(10.0)
    finally:
        of_client.random = real_random
    assert calls["n"] == of_client.FULL_RETRY.tries, calls["n"]
    assert len(errs) == 4 and all(isinstance(e, requests.exceptions.ProxyError) for e in errs), errs
    assert c._x_hash_flight is None


def case_xhash_waiter_bounded_by_own_policy():
    entered, release = threading.Event(), threading.Event()

    def stuck_get(url, **kw):
        entered.set()
        release.wait(5.0)
        return _Resp()

    c = _bare_client(types.SimpleNamespace(get=stuck_get))
    c.timeout_s = 0.1
    leader = threading.Thread(target=c._ensure_x_hash)
    leader.start()
    try:
        assert entered.wait(2.0)
        t0 = time.monotonic()
        try:
            c._ensure_x_hash(policy=of_client.INTERACTIVE_RETRY)
            assert False, "waiter should time out"
        except requests.exceptions.Timeout:
            pass
        dt = time.monotonic() - t0
        assert 0.3 <= dt < 1.0, dt
    finally:
        release.set()
        leader.join(2.0)
    assert c._ensure_x_hash() == "HASHVAL"


def case_waiter_budget_covers_leader_worst_case():
    for policy, want in ((of_client.FULL_RETRY, 31.0), (of_client.INTERACTIVE_RETRY, 10.2)):
        got = of_client.retry_budget_s(policy, 5)
        assert abs(got - want) < 1e-9, (policy, got)


def _run(*cases):
    for fn in cases:
        fn()
        print(f"[ok] {fn.__name__}")
    print("all proxy-retry warmup tests passed")


if __name__ == "__main__":
    _run(
        case_xhash_retries_then_succeeds,
        case_xhash_cached_after_first_fetch,
        case_xhash_persistent_failure_raises_after_five,
        case_egress_ip_retries_then_succeeds,
        case_xhash_concurrent_coalesces,
        case_xhash_waiters_share_leader_failure,
        case_xhash_waiter_bounded_by_own_policy,
        case_waiter_budget_covers_leader_worst_case,
    )
