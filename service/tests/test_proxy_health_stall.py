#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import os  # noqa: E402
import random  # noqa: E402
import types  # noqa: E402

from curl_cffi import requests as curl_requests  # noqa: E402

import proxies  # noqa: E402
import proxy_failover  # noqa: E402
import proxy_health  # noqa: E402
import proxy_health_decide  # noqa: E402
from of_client import OFClient, RetryPolicy  # noqa: E402
from _of_wire import fake_wire  # noqa: E402
from _proxy_health_fixtures import _CLOCK, _Events, _Lines, _Watch, _advance, _on, _pool, _registry, legacy_shared_proxies  # noqa: E402
from _stall_timelines import BLACKHOLE, EVERY_CLEAN_PROXY_STALL_ON_ONE, OK_EVERY_S  # noqa: E402


def _bare_client(get, label="hu-1", account_id="101"):
    c = OFClient.__new__(OFClient)
    c.account_id = account_id
    c.user_id = account_id
    c.proxy_label = label
    c.proxy_url = "http://u:p@198.51.100.1:8080"
    c.timeout_s = 5
    c._x_hash = "x"
    fake_wire(c, types.SimpleNamespace(get=get))
    c._signed_headers = lambda url: {}
    c._proxy_retry = lambda fn, **kw: OFClient._proxy_retry(c, fn, **{**kw, "policy": RetryPolicy(1, 0.0, True)})
    c._persist_cf_cookies = lambda r: None
    return c


def case_op_timeouts_and_resets_through_a_proxy_count_as_stalls():
    _registry()
    from curl_cffi.const import CurlECode
    timeout, conn = curl_requests.exceptions.Timeout, curl_requests.exceptions.ConnectionError
    rows = [
        (timeout("curl: (28) Operation timed out after 30002 milliseconds with 0 bytes received",
                 CurlECode.OPERATION_TIMEDOUT), True),
        (conn("curl: (56) Recv failure: Connection reset by peer", CurlECode.RECV_ERROR), True),
        (timeout("curl: (28) Operation timed out after 10001 milliseconds with 0 bytes received",
                 CurlECode.OPERATION_TIMEDOUT), False),
        (timeout("curl: (28) Operation timed out after 60001 milliseconds with 0 bytes received",
                 CurlECode.OPERATION_TIMEDOUT), False),
        (timeout("curl: (28) Operation timed out after 300002 milliseconds with 0 bytes received",
                 CurlECode.OPERATION_TIMEDOUT), False),
        (timeout("curl: (28) Connection timed out after 30002 milliseconds", CurlECode.OPERATION_TIMEDOUT), False),
        (conn("Failed to connect to 198.51.100.1 port 8080", CurlECode.COULDNT_CONNECT), False),
    ]
    with _Events():
        for exc, stalled in rows:
            proxy_health._tele.clear()

            def _get(url, exc=exc, **kw):
                raise exc
            try:
                _bare_client(_get)._http_call("GET", "https://onlyfans.com/api2/v2/users/me")
            except type(exc):
                pass
            else:
                raise AssertionError("the error must still reach the caller")
            w = proxy_health._window("hu-1")
            assert (w.stalled, w.calls, w.stall_accounts) == ((1, 1, 1) if stalled else (0, 0, 0)), (exc, w)


def _replay(label: str, stalls: list[int]) -> int | None:
    t0, i, t = _CLOCK[0], 0, 0
    aids = _on(label) or ["1"]
    account = aids[0]
    while t <= stalls[-1]:
        while i < len(stalls) and stalls[i] <= t:
            _CLOCK[0] = t0 + stalls[i]
            proxy_health._sample(label, False, True, aids[i % len(aids)])
            i += 1
            if proxy_health.snapshot(label)["down"]:
                return stalls[i - 1]
        _CLOCK[0] = t0 + t
        proxy_health._sample(label, False, False, account)
        if proxy_health.snapshot(label)["down"]:
            return t
        t += OK_EVERY_S
    return None


def case_stall_cluster_marks_bad_by_its_first_spread_burst_and_fails_over():
    a, b, c = _pool()
    os.environ[proxy_health.RECHECK_ENV] = "5"
    try:
        with _Events() as ev, _Watch():
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            tripped = _replay(a, BLACKHOLE)
            t_trip = _CLOCK[0]
            assert tripped is not None and tripped <= 753, tripped
            snap = proxy_health.snapshot(a)
            assert snap["state"] == "bad" and snap["bad_reason"] == "flapping" and len(spawned) == 1, snap
            assert [(e[1]["account_id"], e[1]["down"]) for e in ev.seen] == [("1", True), ("4", True)], ev.seen
            spawned[0]()
            t_back = _CLOCK[0]
    finally:
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    assert _on(a) == [] and sorted(_on(b) + _on(c)) == ["1", "2", "3", "4", "5", "6"], "moved at the failed recheck"
    snap = proxy_health.snapshot(a)
    assert snap["failed_over"] == 2 and snap["state"] == "healthy", "back as standby after the re-trip gap"
    assert t_back - t_trip >= proxy_health_decide.STALL_MOVE_GAP_S, (t_trip, t_back)


def case_stall_clean_day_never_marks_bad():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        spawned = []
        proxy_health._spawn = lambda fn, name: spawned.append(fn)
        assert _replay(a, EVERY_CLEAN_PROXY_STALL_ON_ONE) is None
    assert ev.seen == [] and spawned == [] and proxy_health.snapshot(a)["state"] == "healthy"


def case_one_creator_stalling_on_a_shared_proxy_moves_nobody():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        for aid in ("1", "4") * 10:
            proxy_health._sample(a, False, False, aid)
        for _ in range(proxy_health_decide.STALL_BUCKETS):
            for _ in range(2):
                proxy_health._sample(a, False, True, "1")
            _advance(proxy_health.window_s() / 10)
        w = proxy_health._window(a)
        assert w.stalled == 2 * proxy_health_decide.STALL_BUCKETS and w.accounts == 2 and not proxy_health.snapshot(a)["down"], w
        assert ev.seen == []
        proxy_health._sample(a, False, True, "4")
        assert proxy_health.snapshot(a)["down"], "a second Creator stalling makes it the proxy"
    for n, moves in ((3, False), (6, True)):
        a = _pool(n)[0]
        with _Events(), _Watch():
            proxy_health._spawn = lambda fn, name: None
            for _ in range(20):
                proxy_health._sample(a, False, False, "1")
            for _ in range(proxy_health_decide.STALL_MIN):
                proxy_health._sample(a, False, True, "1")
                _advance(proxy_health.window_s() / 10)
            assert proxy_health.snapshot(a)["down"] is moves, (_on(a), "only a Creator alone on its proxy moves it")


def case_an_ok_call_completing_the_stall_rule_trips():
    a = _pool(6)[0]
    with _Events(), _Watch():
        proxy_health._spawn = lambda fn, name: None
        m, sm = proxy_health_decide.FLAP_MIN_CALLS, proxy_health_decide.STALL_MIN
        for _ in range(m - 1 - sm):
            proxy_health._sample(a, False, False, "1")
        for _ in range(sm):
            proxy_health._sample(a, False, True, "1")
            _advance(proxy_health.window_s() / 10)
        assert proxy_health._window(a).calls == m - 1 and not proxy_health.snapshot(a)["down"]
        proxy_health._sample(a, False, False, "1")
        assert proxy_health.snapshot(a)["down"], "the last call is a success, the rule holds: it trips"


def _stall_together(labels) -> None:
    for lb in labels:
        for _ in range(20):
            proxy_health._sample(lb, False)
    first = proxy_health_decide.STALL_MIN - proxy_health_decide.STALL_BUCKETS + 1
    k = 0
    for n in (first, *[1] * (proxy_health_decide.STALL_BUCKETS - 1)):
        for lb in labels:
            aids = _on(lb) or [None]
            for i in range(n):
                proxy_health._sample(lb, False, True, aids[(k + i) % len(aids)])
        k += n
        _advance(proxy_health.window_s() / 10)


def case_stalls_on_three_proxies_at_once_move_nobody():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        _stall_together((a, b, c))
        for _ in range(5):
            proxy_health._sample(a, False)
    assert ev.seen == [] and not any(proxy_health.snapshot(lb)["down"] for lb in (a, b, c))
    assert proxy_health._window(a).stalled == proxy_health_decide.STALL_MIN, "the rule would trip: the guard held it"
    a, b, c = _pool()
    with _Events(), _Watch():
        proxy_health._spawn = lambda fn, name: None
        _stall_together((a, b))
    assert proxy_health.snapshot(a)["down"], "two proxies are not a herd"


def case_stall_knob_on_by_default_zero_turns_it_off():
    os.environ.pop(proxy_health.STALL_ENV, None)
    assert proxy_health.stall_on()
    a, b, c = _pool()
    os.environ[proxy_health.STALL_ENV] = "0"
    try:
        with _Events() as ev, _Watch():
            proxy_health._spawn = lambda fn, name: None
            for refused in [False] * 20 + [None] * 3:
                proxy_health.attempt_start(a)
                proxy_health.attempt_end(a, refused, refused is None, "1")
                _advance(proxy_health.window_s() / 10 if refused is None else 0)
            assert not proxy_health.still_flapping(a)
        assert ev.seen == [] and not proxy_health.snapshot(a)["down"]
        assert proxy_health._window(a).calls == 20, "off: a stall-only attempt never dilutes the refusal rate"
    finally:
        os.environ.pop(proxy_health.STALL_ENV, None)


def case_stall_trip_holds_for_the_hour_even_with_an_empty_window():
    a, b, c = _pool()
    with _Events(), _Watch(True, True, True):
        proxy_health._spawn = lambda fn, name: None
        _stall_together((a,))
        assert proxy_health.snapshot(a)["down"]
        _advance(proxy_health.window_s() + 1)
        assert proxy_health._window(a).calls == 0 and proxy_health.still_flapping(a), "held with nothing in the window"
        proxy_health.record(a, True)
        assert proxy_health.snapshot(a)["down"], "a call getting through does not bring it back within the hour"
        for aid in ("7", "8", "9"):
            p, _ = proxy_health.assign_pool(aid, random.Random(1))
            assert p["label"] != a, "never a placement target while held"
        _advance(proxy_health_decide.STALL_MOVE_GAP_S)
        assert not proxy_health.still_flapping(a)
    proxy_health._state[a] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "flapping",
                              "stall_trip": False, "stall_at": _CLOCK[0]}
    assert not proxy_health.still_flapping(a), "a refusal trip is not held by the stall rule"


def _herd_on(labels) -> None:
    for lb in labels:
        for _ in range(20):
            proxy_health._sample(lb, False)
        for _ in range(2):
            proxy_health._sample(lb, False, True)


def case_herd_forming_after_a_stall_trip_brings_it_back_unmoved():
    a, b, c = _pool()
    os.environ[proxy_health.RECHECK_ENV] = "5"
    try:
        with _Events(), _Watch():
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            _stall_together((a,))
            assert proxy_health.snapshot(a)["down"] and len(spawned) == 1
            _herd_on((b, "elsewhere-1"))
            spawned[0]()
    finally:
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    snap = proxy_health.snapshot(a)
    assert snap["state"] == "healthy" and snap.get("failed_over", 0) == 0 and _on(a) == ["1", "4"], snap


def case_herd_with_failing_probes_after_a_stall_trip_moves_nobody():
    a, b, c = _pool()
    os.environ[proxy_health.RECHECK_ENV] = "5"
    try:
        with _Events(), _Watch(False, False, False, True) as w:
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            _stall_together((a,))
            _herd_on((b, "elsewhere-1"))
            spawned[0]()
    finally:
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    snap = proxy_health.snapshot(a)
    assert w.probed.count(a) >= 4, w.probed
    assert snap["state"] == "healthy" and snap.get("failed_over", 0) == 0 and _on(a) == ["1", "4"], snap


BURST_APART_S = 600.0


def _burst_stall(label: str, calls: int = proxy_health_decide.FLAP_MIN_CALLS, by: str = "1",
                 others: tuple[str, ...] = ()) -> None:
    for i in range(calls - 1):
        proxy_health._sample(label, False, False, (by, *others)[i % (1 + len(others))])
    proxy_health._sample(label, False, True, by)


def _ripen(*labels: str) -> None:
    _advance(proxy_health_decide.STALL_BURST_GAP_S)
    for lb in labels:
        proxy_health._sample(lb, False)


def case_stall_bursts_minutes_apart_mark_bad_and_fail_over_at_the_first_failed_recheck():
    a, b, c = _pool()
    os.environ[proxy_health.RECHECK_ENV] = "5"
    try:
        with _Lines() as lines, _Events(), _Watch() as w:
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            for i in range(proxy_health_decide.STALL_BURSTS):
                assert not proxy_health.snapshot(a)["down"], i
                _advance(BURST_APART_S if i else 0)
                _burst_stall(a, by=_on(a)[i % 2], others=(_on(a)[1 - i % 2],))
            assert not proxy_health.snapshot(a)["down"], "the newest burst is judged once a herd could have shown"
            _ripen(a)
            snap = proxy_health.snapshot(a)
            assert snap["state"] == "bad" and snap["bad_reason"] == "flapping" and len(spawned) == 1, snap
            want = (f"proxy {a} is DOWN ({proxy_health_decide.STALL_BURSTS} stall bursts in "
                    f"{int(proxy_health_decide.STALL_BURST_WINDOW_S // 60)} min)")
            assert want in lines, lines
            spawned[0]()
            assert not proxy_health._tele[a]["bursts"], "a failover spends the burst evidence"
    finally:
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    r = proxy_health_decide.FAILOVER_AFTER_RECHECKS
    assert w.probed[:r] == [a] * r and sorted(w.probed[r:r + 2]) == sorted([b, c]), w.probed
    assert _on(a) == [] and sorted(_on(b) + _on(c)) == ["1", "2", "3", "4", "5", "6"]
    assert proxy_health.snapshot(a)["failed_over"] == 2


def case_stall_bursts_short_of_the_count_in_the_window_do_not_trip():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        for i in range(proxy_health_decide.STALL_BURSTS - 1):
            _advance(BURST_APART_S if i else 0)
            _burst_stall(a)
        assert not proxy_health.snapshot(a)["down"]
        _advance(proxy_health_decide.STALL_BURST_WINDOW_S - BURST_APART_S * (proxy_health_decide.STALL_BURSTS - 2))
        _burst_stall(a)
        assert len(proxy_health._tele[a]["bursts"]) == proxy_health_decide.STALL_BURSTS - 1
    assert ev.seen == [] and not proxy_health.snapshot(a)["down"], "the first burst aged out"


def case_stalls_under_a_minute_apart_are_one_burst():
    a, b, c = _pool()
    with _Events(), _Watch():
        proxy_health._spawn = lambda fn, name: None
        for i in range(proxy_health_decide.STALL_BURSTS):
            _advance(BURST_APART_S if i else 0)
            _burst_stall(a, by=_on(a)[i % 2], others=(_on(a)[1 - i % 2],))
            _advance(proxy_health_decide.STALL_BURST_GAP_S - 1)
            _burst_stall(a, calls=1)
            if i < proxy_health_decide.STALL_BURSTS - 1:
                assert len(proxy_health._tele[a]["bursts"]) == i + 1, proxy_health._tele[a]["bursts"]
        _ripen(a)
    assert proxy_health.snapshot(a)["down"], "the count is of bursts, so the last one still trips"


def case_stall_burst_shared_by_a_herd_is_not_counted():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        for i in range(proxy_health_decide.STALL_BURSTS):
            _advance(BURST_APART_S if i else 0)
            for lb in (a, b, c):
                _burst_stall(lb)
                _advance(1)
        _ripen(a, b, c)
    assert all(not proxy_health.snapshot(lb)["down"] for lb in (a, b, c)), ev.seen


def case_stall_bursts_from_one_creator_on_a_shared_proxy_move_nobody():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        for i in range(proxy_health_decide.STALL_BURSTS):
            _advance(BURST_APART_S if i else 0)
            _burst_stall(a, others=("4",))
        _ripen(a)
        assert ev.seen == [] and not proxy_health.snapshot(a)["down"], "one Creator's bursts can be its own OnlyFans side"
        _advance(BURST_APART_S)
        _burst_stall(a, by="4", others=("1",))
        _ripen(a)
    assert proxy_health.snapshot(a)["down"], "a second Creator's burst makes it the proxy"


def case_stall_bursts_with_few_calls_do_not_trip():
    a, b, c = _pool()
    with _Events() as ev, _Watch():
        proxy_health._spawn = lambda fn, name: None
        for i in range(proxy_health_decide.STALL_BURSTS):
            _advance(BURST_APART_S if i else 0)
            _burst_stall(a, calls=proxy_health_decide.FLAP_MIN_CALLS - 1)
        assert len(proxy_health._tele[a]["bursts"]) == proxy_health_decide.STALL_BURSTS
    assert ev.seen == [] and not proxy_health.snapshot(a)["down"]




def case_stall_bursts_from_the_only_caller_move_it_only_when_alone_on_its_proxy():
    for n, moves in ((3, False), (6, True)):
        a = _pool(n)[0]
        with _Events(), _Watch():
            proxy_health._spawn = lambda fn, name: None
            for i in range(proxy_health_decide.STALL_BURSTS):
                _advance(BURST_APART_S if i else 0)
                _burst_stall(a, by="1")
            _ripen(a)
            assert proxy_health.snapshot(a)["down"] is moves, (_on(a), "a bound Creator that never called still counts")
def _tripped(label: str, due: bool = True) -> None:
    proxy_health._state[label] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "flapping",
                                  "stall_trip": True, "stall_at": _CLOCK[0],
                                  "rechecks_failed": proxy_health_decide.FAILOVER_AFTER_RECHECKS if due else 0}


def _herd_while_verifying(labels):
    def verify(p, **_):
        if not proxy_health._herd(_CLOCK[0]) >= proxy_health_decide.STALL_HERD:
            _herd_on(labels)
        return True
    return verify


def case_herd_forming_while_picking_targets_moves_nobody():
    a, b, c = _pool()
    os.environ[proxy_health.RECHECK_ENV] = "5"
    real, first = proxy_failover.failover_pool, []

    def failover_pool(*args, **kw):
        out = real(*args, **kw)
        first.append((out, _on(a))) if not first else None
        return out
    try:
        with _Events(), _Watch(*[False] * 8):
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            _stall_together((a,))
            proxy_health.verify_pick = _herd_while_verifying((b, "elsewhere-1"))
            proxy_failover.failover_pool = failover_pool
            spawned[0]()
    finally:
        proxy_failover.failover_pool = real
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    assert first and first[0] == (None, ["1", "4"]), first


def case_relogin_never_moves_off_a_stall_trip_while_a_herd_stalls():
    a, b, c = _pool()
    with _Events(), _Watch():
        _tripped(a)
        _herd_on((a, b, c))
        p, kept = proxy_health.assign_pool("1", random.Random(1))
        assert (p["label"], kept) == (a, True), "herd already there"
    a, b, c = _pool()
    with _Events(), _Watch():
        _tripped(a)
        for lb in (a, b, c):
            for _ in range(20):
                proxy_health._sample(lb, False)
        proxy_health.verify_pick = _herd_while_verifying((a, b, c))
        p, kept = proxy_health.assign_pool("1", random.Random(1))
        assert (p["label"], kept) == (a, True), "herd formed while probing targets"
        assert _on(a) == ["1", "4"]


def case_stalls_seen_in_a_herd_never_trip_after_it_clears():
    import logging
    seen = []
    h = logging.Handler()
    h.emit = lambda r: seen.append(r.getMessage())
    proxy_health.log.addHandler(h)
    a, b, c = _pool()
    try:
        with _Events(), _Watch():
            proxy_health._spawn = lambda fn, name: None
            _herd_on((b, "elsewhere-1"))
            _advance(proxy_health.window_s() / 2)
            for aid in ("1", "4") * 10:
                proxy_health._sample(a, False, False, aid)
            for aid in ("1", "4", "1"):
                proxy_health._sample(a, False, True, aid)
                _advance(proxy_health.window_s() / 10)
            for _ in range(5):
                proxy_health._sample(a, False, True, "4")
            assert not proxy_health.snapshot(a)["down"]
            assert sum("stall at once" in m for m in seen) <= 1, seen
            _advance(proxy_health.window_s() / 2 - 3 * proxy_health.window_s() / 10 + 1)
            assert proxy_health._herd(_CLOCK[0]) < proxy_health_decide.STALL_HERD
            assert proxy_health._window(a).stalled >= proxy_health_decide.STALL_MIN
            proxy_health._sample(a, False, False, "1")
            assert not proxy_health.snapshot(a)["down"], "a success never replays stalls a herd explained"
    finally:
        proxy_health.log.removeHandler(h)


def case_a_new_login_never_lands_on_a_stall_held_proxy():
    a, b, c = _pool()
    proxies.assign_account(b, "7")
    with _Events(), _Watch():
        _tripped(a, due=False)
        proxy_health._state[b] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "flapping",
                                  "stall_trip": False}
        proxy_health._state[c] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "down"}
        for seed in range(5):
            p, _ = proxy_health.assign_pool(f"9{seed}", random.Random(seed))
            assert p["label"] == b, (seed, p["label"])


def case_stalls_seen_in_a_herd_no_peer_can_trip_never_trip_later():
    a, b, c = _pool()
    with _Events(), _Watch():
        proxy_health._spawn = lambda fn, name: None
        for lb in (b, c):
            for aid in _on(lb):
                proxy_health._sample(lb, False, True, aid)
        _advance(200)
        for aid in ("1", "4") * 3:
            proxy_health._sample(a, False, False, aid)
        for aid in ("1", "4", "1"):
            proxy_health._sample(a, False, True, aid)
            _advance(proxy_health.window_s() / 10)
        _advance(proxy_health.window_s() - 200 - 3 * proxy_health.window_s() / 10 + 1)
        assert proxy_health._herd(_CLOCK[0]) < proxy_health_decide.STALL_HERD
        for aid in ("1", "4") * 6:
            proxy_health._sample(a, False, False, aid)
        w = proxy_health._window(a)
        assert w.calls >= 20 and w.stalled >= proxy_health_decide.STALL_MIN, w
        assert not proxy_health.snapshot(a)["down"], "stalls a herd explained never trip once it ages out"


def case_a_deactivated_creator_never_shields_a_black_holing_proxy():
    import account_health
    a, b, c = _pool()
    before = account_health._writes_off
    account_health._writes_off = frozenset({"4"})
    os.environ[proxy_health.RECHECK_ENV] = "5"
    try:
        with _Events(), _Watch():
            spawned = []
            proxy_health._spawn = lambda fn, name: spawned.append(fn)
            for _ in range(20):
                proxy_health._sample(a, False, False, "1")
            for _ in range(3):
                proxy_health._sample(a, False, True, "1")
                _advance(proxy_health.window_s() / 10)
            assert proxy_health.snapshot(a)["down"], "only one active Creator is bound: its stalls are the proxy"
            spawned[0]()
    finally:
        account_health._writes_off = before
        os.environ.pop(proxy_health.RECHECK_ENV, None)
    assert "1" not in _on(a), _on(a)


def case_herd_cutoff_discards_old_bursts():
    a, b, c = _pool()
    with _Events(), _Watch():
        proxy_health._spawn = lambda *_: None
        start = _CLOCK[0]
        events = {0: a, 160: a, 165: b, 175: b, 320: a, 325: c, 335: c}
        for t in range(501):
            _CLOCK[0] = start + t
            if label := events.get(t):
                proxy_health._sample(label, False, True, _on(label)[int(t == 160)])
            proxy_health._sample(a, False, False, _on(a)[1])
        assert not proxy_health.snapshot(a)["down"]


def case_stall_evidence_survives_high_traffic():
    a, b, c = _pool()
    with _Events(), _Watch():
        proxy_health._sample(b, False, True, "2")
        proxy_health._sample(c, False, True, "3")
        proxy_health._sample(a, False, True, "1")
        start = _CLOCK[0]
        for i in range(2100):
            _CLOCK[0] = start + i / 100
            proxy_health._sample(a, False, True, "1")
        assert proxy_health_decide.herd_free([start], proxy_health._recent_stalls) == []

def case_spread_stalls_during_repeated_herds_never_trip_afterwards():
    a, b, c = _pool()
    for herd in (False, True):
        proxy_health._tele.clear()
        proxy_health._state.clear()
        proxy_health._recent_stalls.clear()
        with _Events(), _Watch():
            proxy_health._spawn = lambda *_: None
            start = _CLOCK[0]
            for t in (0, 400, 800):
                if herd:
                    for tick in (t, t + 10):
                        _CLOCK[0] = start + tick
                        for label in (b, c, "elsewhere"):
                            proxy_health._sample(label, False, True, "2")
                _CLOCK[0] = start + t + 200
                proxy_health._sample(a, False, True, "4" if t == 400 else "1")
                for aid in ("1", "4") * 4:
                    proxy_health._sample(a, False, False, aid)
            _CLOCK[0] = start + 1101
            assert proxy_health._herd(_CLOCK[0]) < proxy_health_decide.STALL_HERD
            proxy_health._sample(a, False, False, "1")
            assert proxy_health.snapshot(a)["down"] is not herd, f"unexpected stall trip state with herd={herd}"


if __name__ == "__main__":
    with legacy_shared_proxies():
        _harness.run()
