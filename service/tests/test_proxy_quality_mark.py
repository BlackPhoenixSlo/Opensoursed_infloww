#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import types  # noqa: E402
import unittest.mock  # noqa: E402

import proxies  # noqa: E402
import proxy_health  # noqa: E402
import proxy_health_decide  # noqa: E402
import proxy_quality  # noqa: E402
from _proxy_health_fixtures import (  # noqa: E402
    legacy_shared_proxies,
    CLEAN, _CLOCK, _Lines, _clock, _recently_bad, _Speed, _Watch, _advance, _bad, _on, _pool, _restart)
import proxy_probe  # noqa: E402

proxy_health.log.setLevel(logging.INFO)


def _file() -> dict:
    return {p["label"]: p for p in json.loads(proxies.REGISTRY_PATH.read_text())["proxies"]}


def _pass():
    _advance(1800)
    return proxy_quality.speed_pass(clock=_clock)


def slow(mbit=6.5, ms=480, n=1_000_200):
    return {"small_ms": ms, "mbit": mbit, "bytes": n}


def err(name, n=0):
    return {"error": name, "bytes": n}


def exit_at(exit_id):
    return {"small_ms": 120, "mbit": 80.0, "bytes": 1_000_200, "exit_id": exit_id}


def _seed(label, **fields):
    data = json.loads(proxies.REGISTRY_PATH.read_text())
    next(p for p in data["proxies"] if p["label"] == label).update(fields)
    proxies.save(data)


class _Env:
    def __init__(self, **env):
        self.env = env

    def __enter__(self):
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def __exit__(self, *_):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def case_readings_set_change_and_clear_the_mark_and_cap_leaves_it():
    a, b, c = _pool()
    script = {a: [slow(), {**slow(80.0, 120), "exit_changed": True}, err("cap"), {"small_ms": 700, "mbit": 50.0}],
              b: [err("ProxyError", 300)]}
    with _Watch(), _Speed(script), _Lines() as lines:
        _pass()
        assert (_file()[a]["quality"], _file()[b]["quality"]) == ("slow", "dead")
        assert "quality" not in _file()[c] and "quality_since" not in _file()[c]
        _pass()
        assert _file()[a]["quality"] == "rotating"
        _pass()
        assert _file()[a]["quality"] == "rotating"
        _pass()
        assert "quality" not in _file()[a] and "quality_since" not in _file()[a]
    assert f"proxy quality: {a} marked slow (6.5Mbit/480ms)" in lines, lines
    assert f"proxy quality: {b} marked dead (ProxyError)" in lines, lines
    assert f"proxy quality: {a} marked rotating (exit_changed)" in lines, lines
    assert f"proxy quality: {a} mark cleared" in lines, lines
    assert not any(c in ln for ln in lines if ln.startswith("proxy quality:")), "a clean proxy logs no change"



def case_quality_since_stamps_appear_and_change_and_holds_while_the_kind_repeats():
    a, b, c = _pool()
    _seed(b, quality="weird", quality_since="2026-01-01T00:00:00Z")
    _seed(c, quality=None)
    assert proxies.quality_marks() == {}, "unknown or null kind reads unmarked"
    with _Watch(), _Speed({a: [slow(), slow(), {**slow(80.0, 120), "exit_changed": True}], b: [slow()]}):
        _pass()
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", _file()[a]["quality_since"]), _file()[a]
        assert _file()[b]["quality"] == "slow" and _file()[b]["quality_since"] != "2026-01-01T00:00:00Z"
        _seed(a, quality_since="2026-01-01T00:00:00Z")
        _pass()
        assert _file()[a]["quality_since"] == "2026-01-01T00:00:00Z"
        _pass()
        assert _file()[a]["quality"] == "rotating" and _file()[a]["quality_since"] != "2026-01-01T00:00:00Z"


def case_http_status_readings_set_and_clear_nothing_and_count_as_finished():
    a, b, c, d = _pool(4)
    with _Watch(), _Speed({a: [slow(), err("http_429", 4)], b: [CLEAN, err("http_403")],
                           c: [CLEAN, err("http_503")], d: [CLEAN, err("ProxyError")]}):
        _pass()
        since = _file()[a]["quality_since"]
        _seed(a, quality_since="2026-01-01T00:00:00Z")
        _pass()
    assert (_file()[a]["quality"], _file()[a]["quality_since"]) == ("slow", "2026-01-01T00:00:00Z"), since
    assert "quality" not in _file()[b] and "quality" not in _file()[c]
    assert _file()[d]["quality"] == "dead"


def case_most_probes_dead_at_once_marks_nothing_dead():
    labels = _pool(5)
    dead3 = {lb: [err("ConnectionError")] for lb in labels[:3]}
    with _Watch():
        with _Speed(dead3), _Lines() as lines:
            out = _pass()
        assert proxies.quality_marks() == {} and out["dead"] == 0, out
        assert any(ln.startswith("proxy speed pass: ") and ln.endswith(" shared_failure=1") for ln in lines), lines
        with _Speed({lb: [err("ConnectionError")] for lb in labels[:2]}), _Lines() as lines:
            _pass()
    assert proxies.quality_marks() == {labels[0]: "dead", labels[1]: "dead"}
    assert not any("shared_failure" in ln for ln in lines), lines
    for n, script, want in ((3, ["ConnectionError"] * 3, [0, 1, 2]),
                            (4, ["ConnectionError"] * 2 + [None] * 2, [0, 1]),
                            (5, ["cap", "cap", "ConnectionError", "ConnectionError", "ConnectionError"], [2, 3, 4]),
                            (8, ["ConnectionError"] * 4 + ["http_429"] * 4, [0, 1, 2, 3])):
        labels = _pool(n)
        with _Watch(), _Speed({lb: [err(e)] for lb, e in zip(labels, script) if e}), _Lines() as lines:
            _pass()
        assert proxies.quality_marks() == {labels[i]: "dead" for i in want}, (n, proxies.quality_marks())
        assert not any("shared_failure" in ln for ln in lines), (n, lines)


def case_an_exit_that_changes_between_passes_marks_rotating_and_a_restart_forgets_it():
    labels = _pool(7)
    idle = labels[6]
    ea, eb, ec = ("4:" + ch * 16 for ch in "abc")
    with _Watch(), _Speed({idle: [exit_at(ea), exit_at(eb), exit_at(eb), exit_at(ec)]}) as sp, _Lines() as lines:
        _pass()
        assert proxies.quality_marks() == {}
        _pass()
        assert proxies.quality_marks() == {idle: "rotating"}
        _pass()
        assert proxies.quality_marks() == {}
        _restart()
        _pass()
        assert proxies.quality_marks() == {}
    assert sp.probed.count(idle) == 4
    text = proxies.REGISTRY_PATH.read_text() + "\n".join(lines)
    assert not any(e in text or e[2:] in text for e in (ea, eb, ec)), "the exit is never logged or written"


def case_a_proxy_that_goes_down_in_the_queue_is_not_probed():
    labels = _pool(5)

    def first(p, _deadline):
        if p["label"] == labels[0]:
            _bad(labels[4])
    with _Watch(), _Speed({lb: [slow()] for lb in labels}, before=first) as sp:
        real = proxy_quality.SPEED_WORKERS
        proxy_quality.SPEED_WORKERS = 1
        try:
            _pass()
        finally:
            proxy_quality.SPEED_WORKERS = real
    assert labels[4] not in sp.probed and labels[4] not in proxies.quality_marks(), sp.probed


def case_the_pass_line_survives_a_failed_mark_write():
    (a,) = _pool(1)

    def corrupt(_p, _deadline):
        proxies.REGISTRY_PATH.write_text("{not json")
    with _Watch(), _Speed({a: [slow()]}, before=corrupt), _Lines() as lines:
        try:
            _pass()
        except proxies.RegistryUnreadable:
            pass
    assert any(ln.startswith("proxy speed pass: probed=1 ") and " mb=1.0" in ln for ln in lines), lines


def case_jobs_started_past_the_deadline_stay_first_in_line():
    labels = _pool(20)
    bound = set(labels[:6])

    def hog(p, deadline):
        if p["label"] in bound:
            _CLOCK[0] = max(_CLOCK[0], deadline)
        elif _clock() >= deadline:
            return {"error": "cap", "bytes": 0}
    with _Watch(), _Speed(before=hog) as sp:
        out = _pass()
        assert out["capped"] == 12 and set(sp.probed) - bound == set(labels[6:18]), (out, sp.probed)
        sp.before = None
        sp.probed.clear()
        _pass()
    assert set(sp.probed) - bound == set(labels[6:18]), sorted(set(sp.probed) - bound)


def case_an_entry_removed_mid_pass_logs_no_mark():
    a, b, c = _pool()

    def remove_a(p, _deadline):
        if p["label"] == a:
            proxies.remove(a)
    with _Watch(), _Speed({a: [slow()], b: [slow()]}, before=remove_a), _Lines() as lines:
        _pass()
    assert proxies.quality_marks() == {b: "slow"}
    assert f"proxy quality: {b} marked slow (6.5Mbit/480ms)" in lines, lines
    assert not any(a in ln for ln in lines if ln.startswith("proxy quality:")), lines


def case_a_custom_entry_edited_mid_pass_keeps_no_mark_from_the_old_endpoint():
    _pool()
    moved = _custom("moved", "agency-a", "9")
    handed = _custom("handed", "agency-a")

    def edit(p, _deadline):
        if p["label"] == moved:
            proxies.upsert({**proxies.get_by_label(moved), "host": "203.0.113.99"})
        if p["label"] == handed:
            proxies.upsert({**proxies.get_by_label(handed), "user_id": "agency-b"})
    with _Watch(), _Speed({moved: [err("ProxyError")], handed: [err("ProxyError")]}, before=edit), \
            _Lines() as lines:
        _pass()
    assert proxies.quality_marks() == {}, proxies.quality_marks()
    assert not any(ln.startswith("proxy quality:") for ln in lines), lines


def case_pass_probes_bound_marked_and_least_recent_idle_never_down():
    labels = _pool(22)
    proxies.set_quality_marks({labels[21]: "dead"})
    _bad(labels[2])
    _bad(labels[7])
    bound = {labels[i] for i in (0, 1, 3, 4, 5)}
    with _Watch(), _Speed({labels[21]: [err("ProxyError"), err("ProxyError")]}) as sp:
        _pass()
        first = set(sp.probed)
        sp.probed.clear()
        _pass()
        second = set(sp.probed)
    assert first == bound | {labels[21]} | {labels[i] for i in [6] + list(range(8, 19))}, sorted(first)
    assert second == bound | {labels[21]} | {labels[i] for i in [19, 20, 6] + list(range(8, 17))}, sorted(second)


def _custom(label, owner, *aids, **extra):
    n = sum(1 for p in proxies.load()["proxies"] if not proxies.is_pool(p))
    proxies.upsert({"label": label, "scheme": "http", "host": f"203.0.113.{5 + n}", "port": 8000,
                    "user_id": owner, **extra})
    for aid in aids:
        proxies.assign_account(label, aid)
    return label


def case_custom_proxies_are_probed_and_marked_and_cleared():
    _pool()
    own = _custom("own", "agency-a", "9")
    spare = _custom("spare", "agency-a")
    gone = _custom("gone", "agency-b")
    legacy = _custom("legacy", None, assigned_session="s.json")
    _bad(gone)
    with _Watch(), _Speed({own: [err("ProxyError"), CLEAN], spare: [{"small_ms": 2000}] * 2}) as sp:
        _pass()
        assert proxies.quality_marks() == {own: "dead", spare: "slow"}, proxies.quality_marks()
        assert _file()[own]["quality"] == "dead" and _file()[spare]["quality"] == "slow"
        _pass()
    assert {own, spare} <= set(sp.probed) and gone not in sp.probed and legacy not in sp.probed, sp.probed
    assert proxies.quality_marks() == {spare: "slow"} and "quality" not in _file()[own]
    assert spare in proxy_health.avoid_labels()


def case_custom_probe_requests_the_small_url_only():
    import speed_probe
    _pool()
    own = _custom("own", "agency-a", "9")
    urls, real = [], speed_probe.curl_get

    def fake(_s, url, _routes, _timeout):
        urls.append(url)
        return 120.0, 100, "198.51.100.7"
    speed_probe.curl_get = fake
    try:
        r = proxy_quality._speed_one(proxies.get_by_label(own), _clock() + 1e9)
        assert urls and set(urls) == {speed_probe.SMALL_URL}, urls
        assert speed_probe.quality(r) == "clean" and "mbit" not in r and r["small_only"] is True, r
        urls.clear()
        proxy_quality._speed_one(proxies.pool_entries()[0], _clock() + 1e9)
        assert speed_probe.BIG_URL in urls, urls
    finally:
        speed_probe.curl_get = real
    assert speed_probe.quality({"small_ms": 2000, "bytes": 200}) == "slow"


def case_custom_jobs_follow_pool_jobs_least_recently_probed_first():
    pool = _pool(4)
    cs = [_custom(f"c{i}", "agency-a" if i % 2 else "agency-b", *([str(20 + i)] if i < 4 else [])) for i in range(6)]
    proxies.set_quality_marks({cs[5]: "slow"})
    for i, lb in enumerate(cs):
        proxy_quality._speed[lb] = {"streak": 0, "at": float(10 - i)}
    del proxy_quality._speed[cs[2]]["at"]
    jobs = [p["label"] for p in proxy_quality._speed_jobs(proxies.load(), proxies.quality_marks())]
    assert jobs[-6:] == [cs[2], cs[5], cs[4], cs[3], cs[1], cs[0]], jobs
    assert set(jobs[:-6]) == set(pool), jobs


def case_slow_or_rotating_custom_twice_is_marked_and_nobody_moves():
    _pool(8)
    own = _custom("own", "agency-a", "9")
    rot = _custom("rot", "agency-a", "10")
    _custom("spare", "agency-a")
    ea, eb, ec = ("4:" + ch * 16 for ch in "abc")
    slow_small = {"small_ms": 2000, "bytes": 200}
    with _Watch(), _Speed({own: [slow_small] * 3, rot: [exit_at(ea), exit_at(eb), exit_at(ec)]}), _Lines() as lines:
        for _ in range(3):
            out = _pass()
    assert _on(own) == ["9"] and _on(rot) == ["10"] and out["moved"] == 0, out
    assert proxies.quality_marks() == {own: "slow", rot: "rotating"}, proxies.quality_marks()
    assert not any("quality move" in ln for ln in lines), lines
    assert f"proxy quality: {own} marked slow (2000ms)" in lines, lines


def case_custom_jobs_leave_time_for_pool_move_verification():
    labels = _pool(2)
    own = _custom("own", "agency-a", "9")
    got = {}

    def note(p, deadline):
        got[p["label"]] = deadline
    with _Watch(), _Speed(before=note):
        _pass()
    assert got[labels[0]] - got[own] == proxy_quality.POOL_MOVE_RESERVE_S, got


def case_shared_failure_guard_is_per_group():
    labels = _pool(5)
    a = [_custom(f"a{i}", "agency-a") for i in range(2)]
    b = [_custom(f"b{i}", "agency-b") for i in range(4)]
    script = {lb: [err("ConnectionError")] for lb in labels[:3] + a}
    with _Watch():
        with _Speed(script), _Lines() as lines:
            _pass()
        assert proxies.quality_marks() == {x: "dead" for x in a}, proxies.quality_marks()
        assert any(ln.endswith(" shared_failure=1") for ln in lines), lines
        with _Speed({lb: [err("ConnectionError")] for lb in b + labels[:1]}):
            _pass()
    assert proxies.quality_marks() == {labels[0]: "dead"}, proxies.quality_marks()


def case_one_registry_save_per_pass_with_changes_and_none_without_and_no_reconnects():
    a, b, c = _pool()
    saves, switched, real_save = [], [], proxies.save

    def counting_save(data):
        saves.append(1)
        real_save(data)
    proxies.save = counting_save
    proxies.on_switch(switched.append)
    try:
        with _Watch(), _Speed({a: [slow(), slow()], b: [err("ProxyError"), err("ProxyError")]}):
            proxy_health.note_moves(["1", "4"] * proxy_health_decide.MOVES_PER_DAY)
            _pass()
            assert (len(saves), switched) == (1, []), (saves, switched)
            _pass()
            assert len(saves) == 1, saves
        proxies.unbind_account(c, "3")
        assert switched == [["3"]], "the listener is live"
    finally:
        proxies.save = real_save
        proxies._switch_listeners.remove(switched.append)


def case_pool_sync_rewrite_keeps_the_mark_and_marks_survive_a_reload():
    a, b, c = _pool()
    with _Watch(), _Speed({c: [slow()]}):
        _pass()
    since = _file()[c]["quality_since"]
    proxies.sync_pool("socks5://pool-0.invalid:9000,socks5://pool-1.invalid:9001,|,socks5://pool-2.invalid:9002")
    assert _file()[c]["tier"] == 1, "the entry was rewritten"
    assert (_file()[c]["quality"], _file()[c]["quality_since"]) == ("slow", since)
    _restart()
    proxies._last_good_text = None
    assert proxies.quality_marks() == {c: "slow"}


def case_slow_interval_parsing():
    for raw, want in ((None, 1800), ("", 1800), ("soon", 1800), ("0", 1800), ("-5", 1800), ("nan", 1800), ("inf", 1800), ("-inf", 1800), ("1", 600),
                      ("599", 600), ("600", 600), ("3600", 3600)):
        os.environ.pop(proxy_quality.SLOW_INTERVAL_ENV, None)
        if raw is not None:
            os.environ[proxy_quality.SLOW_INTERVAL_ENV] = raw
        try:
            assert proxy_quality.slow_interval_s() == want, (raw, proxy_quality.slow_interval_s())
        finally:
            os.environ.pop(proxy_quality.SLOW_INTERVAL_ENV, None)


def case_speed_pass_waits_out_the_interval():
    _pool()
    with _Watch(), _Speed() as sp:
        assert proxy_quality.speed_pass(clock=_clock) is not None
        n = len(sp.probed)
        _advance(1799)
        assert proxy_quality.speed_pass(clock=_clock) is None and len(sp.probed) == n
        _advance(1)
        assert proxy_quality.speed_pass(clock=_clock) is not None and len(sp.probed) == 2 * n


def case_switched_off_or_moves_off_runs_no_pass():
    a, b, c = _pool()
    for env in ({proxy_health.QUALITY_MARK_ENV: "0"}, {proxy_health.REBALANCE_INTERVAL_ENV: "0"}):
        _restart()
        with _Env(**env), _Watch(), _Speed(default=slow()) as sp:
            assert proxy_quality.speed_pass(clock=_clock) is None
        assert sp.probed == [] and proxies.quality_marks() == {}, (env, sp.probed)
    with _Env(**{proxy_health.REBALANCE_INTERVAL_ENV: "0"}), _Watch(), _Speed(default=slow()) as sp:
        asyncio.run(asyncio.wait_for(proxy_health.rebalance_loop(), 1))
    assert sp.probed == []


class _Stop(Exception):
    pass


def case_one_rebalance_loop_tick_reaches_a_registry_mark():
    a, b, c = _pool()
    slept = []

    async def sleep(s):
        if slept:
            raise _Stop
        slept.append(s)
        _advance(s)
    real = proxy_health.asyncio
    proxy_health.asyncio = types.SimpleNamespace(sleep=sleep, to_thread=asyncio.to_thread)
    try:
        with _Watch(), _Speed({a: [slow()]}):
            try:
                asyncio.run(proxy_health.rebalance_loop())
            except _Stop:
                pass
    finally:
        proxy_health.asyncio = real
    assert slept == [proxy_health.REBALANCE_INTERVAL_S]
    assert proxies.quality_marks() == {a: "slow"}


def case_pass_line_counts_megabytes_and_logs_labels_only():
    _pool()
    proxies.sync_pool(",".join(f"socks5://puser:hunter2pw@pool-{i}.invalid:{9000 + i}" for i in range(3)))
    a, b, c = (p["label"] for p in proxies.pool_entries())
    assert proxies.get_by_label(a)["password"] == "hunter2pw"
    script = {a: [slow(n=1_000_300)], b: [err("ProxyError", 300)], c: [{"small_ms": 120, "mbit": 80.0, "bytes": 250_000}]}
    with _Watch(), _Speed(script), _Lines() as lines:
        out = _pass()
    assert "proxy speed pass: probed=3 dead=1 rotating=0 slow=1 capped=0 mb=1.3" in lines, lines
    assert out == {"probed": 3, "dead": 1, "rotating": 0, "slow": 1, "capped": 0, "moved": 0, "mb": 1.3}, out
    text = "\n".join(lines)
    assert not any(s in text for s in ("pool-", ".invalid", "900", "puser", "hunter2pw")), lines


def case_excluded_labels_reads_dead_marks_and_avoid_labels_the_soft_ones():
    a, b, c, d = _pool(4)
    proxies.set_quality_marks({a: "dead", b: "rotating", c: "slow"})
    _recently_bad(d)
    assert proxy_health.excluded_labels() == {a}
    assert proxy_health.avoid_labels() == {b, c, d}
    for env in ({proxy_health.QUALITY_MARK_ENV: "0"}, {proxy_health.REBALANCE_INTERVAL_ENV: "0"}):
        with _Env(**env):
            assert proxy_health.excluded_labels() == frozenset(), env
            assert proxy_health.avoid_labels() == {d}, env
    assert proxies.quality_marks() == {a: "dead", b: "rotating", c: "slow"}


def _attach(aid, seed=0):
    proxies.unbind_pool(aid)
    return proxy_health.assign_pool(aid, random.Random(seed))


def _marked_pool():
    a, b, c, d = _pool(4)
    for label, aid in ((b, "2"), (b, "6"), (c, "3")):
        proxies.unbind_account(label, aid)
    proxies.set_quality_marks({b: "dead", c: "slow"})
    return a, b, c, d


def case_attach_skips_dead_tries_slow_after_unmarked_and_still_binds():
    a, b, c, d = _marked_pool()
    for seed in range(6):
        with _Watch() as w:
            p, kept = _attach("7", seed)
        assert (p["label"], kept, w.probed) == (d, False, [d]), (seed, p["label"], w.probed)
    with _Watch(dead={d}) as w:
        p, _ = _attach("7")
    assert (p["label"], w.probed) == (c, [d, c]), "the slow one after the unmarked one, never the dead one"
    with _Watch(dead={a, d}) as w:
        p, _ = _attach("7")
    assert p["label"] == c and b not in w.probed, w.probed
    assert proxies.get_for_account("7")["label"] == c
    x, y, z = _pool()
    proxies.unbind_account(z, "3")
    proxies.unbind_account(z, "6")
    proxies.set_quality_marks({x: "dead", y: "dead", z: "dead"})
    with _Watch() as w:
        p, kept = _attach("7")
    assert (p["label"], kept, w.probed) == (z, False, []), "every proxy dead-marked: the fallback still binds"
    assert proxies.get_for_account("7")["label"] == z


def case_attach_marked_tier_zero_wins_over_unmarked_tier_one():
    a, b, c = _pool(tier_break=2)
    proxies.set_quality_marks({a: "slow", b: "rotating"})
    for seed in range(6):
        with _Watch() as w:
            p, kept = _attach("7", seed)
        assert p["label"] in (a, b) and not kept and c not in w.probed, (seed, p["label"], w.probed)


def case_failover_prefers_unmarked_and_never_targets_dead():
    for unreachable, want in ((set(), "d"), ({"d"}, "c")):
        a, b, c, d = _pool(4)
        proxies.set_quality_marks({b: "dead", c: "slow"})
        _bad(a, due=True)
        with _Watch(dead={d} if unreachable else set()) as w:
            moved = proxy_health._failover(a)
        target = {"c": c, "d": d}[want]
        assert sorted(moved) == ["1", "5"] and all(proxies.get_for_account(x)["label"] == target for x in moved), \
            (want, moved, w.probed)
        assert b not in w.probed, w.probed


def case_outage_failover_with_every_other_label_dead_marked_retries_once():
    retry = "proxy {}: no target outside excluded labels, retrying with them avoided"
    a, b, c = _pool()
    proxies.set_quality_marks({b: "dead", c: "dead"})
    _bad(a, due=True)
    with _Watch(dead={b, c}) as w, _Lines() as lines:
        assert proxy_health._failover(a) == [] and _on(a) == ["1", "4"]
    assert sorted(w.probed) == [b, c] and lines.count(retry.format(a)) == 1, (w.probed, lines)
    with _Watch() as w, _Lines() as lines:
        moved = proxy_health._failover(a)
    assert sorted(moved) == ["1", "4"] and _on(a) == [], moved
    assert lines.count(retry.format(a)) == 1, lines
    assert proxies.quality_marks() == {b: "dead", c: "dead"}
    a, b, c = _pool()
    _bad(a, due=True)
    with _Watch(dead={b, c}) as w, _Lines() as lines:
        assert proxy_health._failover(a) == []
    assert sorted(w.probed) == [b, c] and not any("retrying" in ln for ln in lines), (w.probed, lines)
    proxies.set_quality_marks({b: "dead", c: "dead"})
    proxy_health.note_moves(["1", "4"] * proxy_health_decide.MOVES_PER_HOUR)
    with _Watch(), _Lines() as lines:
        assert proxy_health._failover(a) == []
    assert _on(a) == ["1", "4"] and not any("retrying" in ln for ln in lines), lines


def case_outage_retry_rereads_health_so_a_target_that_went_down_is_not_probed_again():
    a, b, c = _pool()
    proxies.set_quality_marks({b: "dead"})
    _bad(a, due=True)
    with _Watch(dead={c}) as w:
        real = proxy_probe.probe_of

        def probe(p, timeout_s=15):
            if p["label"] == c:
                _bad(c)
            return real(p, timeout_s)
        proxy_probe.probe_of = probe
        proxy_health._failover(a)
    assert w.probed.count(c) == 1 and b in w.probed, w.probed


def case_outage_retry_probes_only_the_demoted_labels_not_those_that_just_failed():
    a, b, c = _pool()
    proxies.set_quality_marks({b: "dead"})
    _bad(a, due=True)
    with _Watch(dead={c}) as w, _Lines() as lines:
        moved = proxy_health._failover(a)
    assert w.probed == [c, b] and sorted(moved) == ["1", "4"] and _on(b) == ["1", "2", "4", "5"], (w.probed, moved)
    assert any("retrying" in ln for ln in lines), lines



def case_rebalance_never_targets_any_marked_proxy_and_runs_while_one_is_dead():
    a, b, c, d = _pool(4)
    proxies.unbind_account(c, "3")
    proxies.unbind_account(d, "4")
    proxies.set_quality_marks({a: "dead", c: "dead"})
    with _Watch():
        for seed in range(6):
            random.seed(seed)
            moved = proxy_health.rebalance(since=proxy_health._now() + 1)
            assert moved and moved[2] == d, (seed, moved)
            proxies.assign_account(moved[1], moved[0])
            proxies.unbind_account(d, moved[0])
            proxy_health._moves.clear()
        for kind in ("slow", "rotating", "dead"):
            proxies.set_quality_marks({d: kind})
            assert proxy_health.rebalance(since=proxy_health._now() + 1) is None, kind
    assert _on(c) == [] and _on(d) == []


def case_switched_off_or_moves_off_picks_ignore_marks_and_leave_them():
    for env in ({proxy_health.QUALITY_MARK_ENV: "0"}, {proxy_health.REBALANCE_INTERVAL_ENV: "0"}):
        a, b, c, d = _marked_pool()
        before = proxies.REGISTRY_PATH.read_text()
        firsts = set()
        with _Env(**env), unittest.mock.patch.object(proxy_health, "fresh_ttfb", lambda _p: None):
            for seed in range(8):
                with _Watch() as w:
                    _attach("7", seed)
                firsts.add(w.probed[0])
                proxies.unbind_pool("7")
        assert firsts == {b, c}, (env, firsts)
        assert proxies.REGISTRY_PATH.read_text() == before, env
        x, y, z = _pool()
        proxies.set_quality_marks({y: "dead", z: "dead"})
        _bad(x, due=True)
        with _Env(**env), _Watch(), _Lines() as lines:
            assert sorted(proxy_health._failover(x)) == ["1", "4"], env
        assert not any("retrying" in ln for ln in lines), (env, lines)
        a, b, c, d = _pool(4)
        proxies.unbind_account(c, "3")
        proxies.unbind_account(d, "4")
        proxies.set_quality_marks({c: "dead", d: "slow"})
        since = {lb: _file()[lb]["quality_since"] for lb in (c, d)}
        with _Env(**env), _Watch():
            moved = proxy_health.rebalance(since=proxy_health._now() + 1)
        assert moved and moved[2] in (c, d), (env, moved)
        assert {lb: (_file()[lb]["quality"], _file()[lb]["quality_since"]) for lb in (c, d)} == \
            {c: ("dead", since[c]), d: ("slow", since[d])}, env


def _moved_line(aid, src, kind):
    return f"proxy quality move: moved {aid} {src} -> {proxies.get_for_account(aid)['label']} ({kind})"


def _cred_pool(n):
    _pool(n)
    proxies.sync_pool(",".join(f"socks5://puser:hunter2pw@pool-{i}.invalid:{9000 + i}" for i in range(n)))
    labels = [p["label"] for p in proxies.pool_entries()]
    for i, aid in enumerate(("1", "2", "3", "4", "5", "6")):
        proxies.assign_account(labels[i % n], aid)
    assert proxies.get_by_label(labels[0])["password"] == "hunter2pw"
    return labels


def case_two_slow_passes_in_a_row_move_the_creators_once_and_brake_them():
    labels = _cred_pool(8)
    a = labels[0]
    proxies.assign_account(a, "7")
    switched = []
    proxies.on_switch(switched.append)
    try:
        with _Watch() as w, _Speed({a: [slow(), slow()]}) as sp, _Lines() as lines:
            _pass()
            assert _on(a) == ["1", "7"] and not any("quality move" in ln for ln in lines), lines
            out = _pass()
    finally:
        proxies._switch_listeners.remove(switched.append)
    assert _on(a) == [] and out["moved"] == 2, out
    for aid in ("1", "7"):
        assert proxies.get_for_account(aid)["label"] in labels[6:], aid
        assert _moved_line(aid, a, "slow") in lines, lines
    assert {"1", "7"} <= proxy_health.held_ids()
    assert switched == [["1", "7"]], switched
    assert proxies.quality_marks() == {a: "slow"}
    assert len(sp.probed) == 18 and sorted(w.probed) == sorted(labels[6:]) and w.traced == [], (sp.probed, w.probed)
    assert "proxy speed pass: probed=8 dead=0 rotating=0 slow=1 capped=0 mb=10.0" in lines, lines
    text = "\n".join(lines)
    assert not any(s in text for s in ("pool-", ".invalid", "900", "puser", "hunter2pw")), lines


def case_two_passes_of_a_changing_exit_move_the_creators():
    labels = _pool(8)
    a = labels[0]
    ea, eb, ec = ("4:" + ch * 16 for ch in "abc")
    with _Watch(), _Speed({a: [exit_at(ea), exit_at(eb), exit_at(ec)]}), _Lines() as lines:
        _pass()
        _pass()
        assert _on(a) == ["1"]
        _pass()
    assert _on(a) == [] and _moved_line("1", a, "rotating") in lines, lines


def case_one_bad_pass_or_a_clean_or_dead_one_between_moves_nobody_and_a_restart_costs_one_pass():
    labels = _pool(8)
    a = labels[0]
    with _Watch(), _Speed({a: [slow(), CLEAN, slow(), err("ProxyError"), {**slow(80.0, 120), "exit_changed": True},
                               slow(), slow()]}), _Lines() as lines:
        for _ in range(5):
            _pass()
            assert _on(a) == ["1"]
        _restart()
        _pass()
        assert _on(a) == ["1"] and not any("quality move" in ln for ln in lines), lines
        _pass()
    assert _on(a) == [] and _moved_line("1", a, "slow") in lines, lines


def case_a_streak_of_two_moves_nobody_while_held_down_skipped_or_capped():
    labels = _pool(8)
    a = labels[0]
    with _Watch(), _Speed({a: [slow(), slow(), err("cap"), slow()]}) as sp, _Lines() as lines:
        _pass()
        proxy_health.note_moves(["1"] * proxy_health_decide.MOVES_PER_DAY)
        _pass()
        assert f"proxy quality move: {a} nobody moved (all held or deactivated)" in lines, lines
        proxy_health._moves.clear()
        _bad(a)
        _pass()
        assert a not in sp.probed[16:] and _on(a) == ["1"], sp.probed
        del proxy_health._state[a]
        _pass()
        assert _on(a) == ["1"] and not any("quality move: moved" in ln for ln in lines), lines
        _pass()
    assert _on(a) == [] and _moved_line("1", a, "slow") in lines, lines


def case_held_and_deactivated_creators_stay_and_a_dead_bound_proxy_is_never_moved():
    import account_health
    labels = _pool(8)
    a, b = labels[0], labels[1]
    proxies.assign_account(a, "7")
    proxies.assign_account(a, "8")
    real = account_health._writes_off
    account_health._writes_off = frozenset({"8"})
    try:
        with _Watch(), _Speed({a: [slow(), slow()], b: [slow(), err("ProxyError"), err("ProxyError")]}), \
                _Lines() as lines:
            _pass()
            proxy_health.note_moves(["7"] * proxy_health_decide.MOVES_PER_DAY)
            _pass()
            _pass()
    finally:
        account_health._writes_off = real
    assert _on(a) == ["7", "8"] and _moved_line("1", a, "slow") in lines, lines
    assert _on(b) == ["2"] and not any(f" {b} " in ln for ln in lines if "quality move" in ln), lines
    account_health._writes_off = frozenset({"1"})
    try:
        labels = _pool(8)
        a = labels[0]
        with _Watch(), _Speed({a: [slow(), slow()]}), _Lines() as lines:
            _pass()
            _pass()
    finally:
        account_health._writes_off = real
    assert _on(a) == ["1"] and f"proxy quality move: {a} nobody moved (all held or deactivated)" in lines, lines


def case_a_source_that_goes_down_mid_pass_is_left_to_the_outage_failover():
    labels = _pool(8)
    a = labels[0]
    with _Watch(), _Speed({a: [slow(), slow()]}), _Lines() as lines:
        _pass()
        real = proxy_probe.probe_of

        def probe(p, timeout_s=15):
            _bad(a)
            return real(p, timeout_s)
        proxy_probe.probe_of = probe
        _pass()
    assert _on(a) == ["1"] and not any("quality move: moved" in ln for ln in lines), lines
    assert f"proxy quality move: {a} nobody moved (source down)" in lines, lines


def case_no_ok_target_moves_nobody_after_three_target_probes_and_retries_next_pass():
    a, *rest = _pool(5)
    with _Watch() as w, _Speed({lb: [CLEAN, CLEAN, slow()] for lb in rest} | {a: [slow(), slow(), slow()]}) as sp, \
            _Lines() as lines:
        _pass()
        out = _pass()
        assert _on(a) == ["1", "6"] and out["moved"] == 0, out
        assert f"proxy quality move: {a} nobody moved (no ok target)" in lines, lines
        assert len(sp.probed) == 13 and len(w.probed) == 3, (sp.probed, w.probed)
        assert set(proxies.quality_marks()) == {a, *w.probed} and set(proxies.quality_marks().values()) == {"slow"}
        assert "proxy speed pass: probed=5 dead=0 rotating=0 slow=1 capped=0 mb=8.0" in lines, lines
        _pass()
    assert _on(a) == [] and _moved_line("1", a, "slow") in lines and _moved_line("6", a, "slow") in lines, lines


def case_quality_move_excludes_this_pass_readings_strictly_and_never_retries():
    labels = _pool(8)
    a, x = labels[0], labels[6]
    proxies.assign_account(labels[7], "9")
    with _Watch() as w, _Speed({a: [slow(), slow()], x: [CLEAN, slow()]}):
        _pass()
        _pass()
    assert _on(a) == [] and x not in w.probed and _on(x) == [], w.probed
    assert proxies.quality_marks() == {a: "slow", x: "slow"}
    a, b, c = _pool()
    proxies.set_quality_marks({b: "dead"})
    with _Watch(), _Speed({a: [slow(), slow()], b: [err("http_429")] * 2, c: [slow(), CLEAN]}):
        _pass()
        assert proxies.quality_marks() == {a: "slow", b: "dead", c: "slow"}
        _pass()
    assert (_on(a), _on(c)) == ([], ["1", "3", "4", "6"]), (_on(a), _on(c))
    assert proxies.quality_marks() == {a: "slow", b: "dead"}
    a, b, c = _pool()
    with _Watch() as w, _Speed({a: [slow(), slow()], b: [CLEAN, err("http_429")], c: [CLEAN, err("http_429")]}), \
            _Lines() as lines:
        _pass()
        proxies.set_quality_marks({b: "dead", c: "dead"})
        _pass()
    assert _on(a) == ["1", "4"] and w.probed == [], w.probed
    assert f"proxy quality move: {a} nobody moved (no ok target)" in lines, lines
    assert not any("retrying" in ln for ln in lines), lines


def case_a_target_read_slow_for_one_source_is_neither_reprobed_nor_used_for_the_next():
    a, b, x, y = _pool(4)
    with _Watch() as w, _Speed({a: [slow(), slow()], b: [slow(), slow()], x: [CLEAN, CLEAN, slow()],
                                y: [CLEAN, err("ProxyError")]}) as sp, _Lines() as lines:
        _pass()
        out = _pass()
    assert (_on(a), _on(b), _on(x), out["moved"]) == (["1", "5"], ["2", "6"], ["3"], 0), out
    assert w.probed == [x] and sp.probed.count(x) == 3, (w.probed, sp.probed)
    assert f"proxy quality move: {a} nobody moved (no ok target)" in lines, lines
    assert f"proxy quality move: {b} nobody moved (no ok target)" in lines, lines
    assert proxies.quality_marks() == {a: "slow", b: "slow", x: "slow", y: "dead"}
    assert "proxy speed pass: probed=4 dead=1 rotating=0 slow=2 capped=0 mb=4.0" in lines, lines


def case_a_target_that_passed_this_pass_takes_the_next_source_without_a_second_probe():
    a, b, x, y = _pool(4)
    with _Watch() as w, _Speed({a: [slow(), slow()], b: [slow(), slow()], x: [CLEAN, CLEAN, CLEAN, slow()],
                                y: [CLEAN, err("ProxyError")]}) as sp, _Lines() as lines:
        _pass()
        out = _pass()
    assert (_on(a), _on(b), out["moved"]) == ([], [], 4), (out, lines)
    assert sorted(_on(x)) == ["1", "2", "3", "5", "6"], _on(x)
    assert w.probed == [x] and sp.probed.count(x) == 3, (w.probed, sp.probed)
    assert x not in proxies.quality_marks(), proxies.quality_marks()


def case_a_target_going_down_while_the_next_is_probed_takes_nobody_and_its_mover_retries():
    labels = _pool(8)
    a = labels[0]
    proxies.assign_account(a, "7")
    with _Watch() as w, _Speed({a: [slow(), slow(), slow()]}) as sp, _Lines() as lines:
        _pass()

        def probe(p, _deadline):
            if len(w.probed) == 2 and p["label"] == w.probed[1]:
                _bad(w.probed[0])
        sp.before = probe
        _pass()
        t1, t2 = w.probed
        assert _on(a) == ["1"] and _on(t1) == [] and _on(t2) == ["7"], (_on(a), _on(t1), _on(t2))
        assert _moved_line("7", a, "slow") in lines and not any(" moved 1 " in ln for ln in lines), lines
        sp.before = None
        _pass()
    assert _on(a) == [] and _on(t1) == [] and _moved_line("1", a, "slow") in lines, lines


def case_an_inconclusive_target_probe_keeps_the_clean_job_reading_and_a_dead_one_marks_it():
    for target, want in ((err("cap"), None), (err("http_429"), None), (err("ProxyError"), "dead")):
        a, b, c = _pool()
        with _Watch(dead={c}) as w, _Speed({a: [slow(), slow()], b: [CLEAN, CLEAN, target]}) as sp, \
                _Lines() as lines:
            _pass()
            proxies.set_quality_marks({b: "slow"})
            _pass()
        assert sp.probed.count(b) == 3 and sorted(w.probed) == sorted([b, c]), (target, sp.probed, w.probed)
        assert proxies.quality_marks() == {a: "slow", **({b: want} if want else {})}, (target, proxies.quality_marks())
        assert _on(a) == ["1", "4"] and f"proxy quality move: {a} nobody moved (no ok target)" in lines, lines


def case_a_creator_braked_during_the_target_probe_stays():
    labels = _pool(8)
    a = labels[0]
    proxies.assign_account(a, "7")
    with _Watch() as w, _Speed({a: [slow(), slow()]}) as sp, _Lines() as lines:
        _pass()

        def probe(p, _deadline):
            if p["label"] in w.probed:
                proxy_health.note_moves(["7"] * proxy_health_decide.MOVES_PER_DAY)
        sp.before = probe
        _pass()
    assert _on(a) == ["7"] and _moved_line("1", a, "slow") in lines, lines
    assert not any(" moved 7 " in ln for ln in lines), lines


def case_a_creator_deactivated_during_the_target_probe_stays():
    import account_health
    real = account_health._writes_off
    for off, stay in ((frozenset({"7"}), ["7"]), (frozenset({"1", "7"}), ["1", "7"])):
        labels = _pool(8)
        a = labels[0]
        proxies.assign_account(a, "7")
        try:
            with _Watch() as w, _Speed({a: [slow(), slow()]}) as sp, _Lines() as lines:
                _pass()

                def probe(p, _deadline):
                    if p["label"] in w.probed:
                        account_health._writes_off = off
                sp.before = probe
                _pass()
        finally:
            account_health._writes_off = real
        assert _on(a) == stay and not any(" moved 7 " in ln for ln in lines), lines
        assert "7" not in proxy_health.held_ids(), lines
    assert f"proxy quality move: {a} nobody moved (all held or deactivated)" in lines, lines
    assert not any("no ok target" in ln for ln in lines), lines


def case_target_check_respects_the_pass_deadline():
    for left, verify_s, want in ((0.5, 0.0, []), (1.5, 1.0, [1]), (5.5, 0.0, [5]), (30.0, 0.0, [15])):
        labels = _pool(8)
        a = labels[0]
        timeouts = []
        with _Watch() as w, _Speed({a: [slow(), slow()]}) as sp, _Lines() as lines:
            _pass()

            def near_end(_p, deadline):
                _CLOCK[0] = deadline - left
            sp.before = near_end
            real = proxy_probe.probe_of

            def probe(p, timeout_s=15):
                timeouts.append(timeout_s)
                _CLOCK[0] += verify_s
                return real(p, timeout_s)
            proxy_probe.probe_of = probe
            _pass()
        assert timeouts == want and len(sp.probed) == 16 + (left > 5) and w.traced == [], (left, timeouts, sp.probed)
        if left > 5:
            assert _on(a) == [], (left, _on(a))
        else:
            assert _on(a) == ["1"] and f"proxy quality move: {a} nobody moved (no ok target)" in lines, (left, lines)


def case_herd_of_slow_readings_moves_nobody_but_exactly_half_still_moves():
    a, b, c, d = _pool(4)
    with _Watch() as w, _Speed({a: [slow(), slow()], b: [slow(), slow()], c: [slow(), slow()]}), _Lines() as lines:
        _pass()
        out = _pass()
    assert (_on(a), _on(b), _on(c), out["moved"]) == (["1", "5"], ["2", "6"], ["3"], 0), out
    assert proxies.quality_marks() == {a: "slow", b: "slow", c: "slow"} and w.probed == []
    assert "proxy speed pass: probed=4 dead=0 rotating=0 slow=3 capped=0 mb=4.0 herd=1" in lines, lines
    assert not any("quality move" in ln for ln in lines), lines
    a, b, c, d = _pool(4)
    with _Watch(), _Speed({a: [slow(), slow()], b: [slow(), slow()]}), _Lines() as lines:
        _pass()
        _pass()
    assert _on(a) == [] and _on(b) == [] and not any("herd" in ln for ln in lines), lines


def watch(mbit=11.5, ms=426, n=1_000_200):
    return {"small_ms": ms, "mbit": mbit, "bytes": n}


def case_two_watch_passes_in_a_row_move_onto_an_ok_target_without_marking_the_source():
    labels = _pool(8)
    a = labels[0]
    with _Watch(), _Speed({a: [watch(), watch()]}), _Lines() as lines:
        _pass()
        assert _on(a) == ["1"] and not any("quality move" in ln for ln in lines), lines
        out = _pass()
    assert _on(a) == [] and out["moved"] == 1 and _moved_line("1", a, "watch") in lines, lines
    assert proxies.get_for_account("1")["label"] in labels[6:]
    assert proxies.quality_marks() == {} and a not in proxy_health.avoid_labels()
    assert "proxy speed pass: probed=8 dead=0 rotating=0 slow=0 capped=0 mb=9.0" in lines, lines


def case_one_watch_pass_or_a_clean_one_between_moves_nobody():
    labels = _pool(8)
    a = labels[0]
    with _Watch(), _Speed({a: [watch(), CLEAN, watch(), {**CLEAN, "small_ms": 601}]}), _Lines() as lines:
        _pass()
        assert _on(a) == ["1"]
        _pass()
        _pass()
        assert _on(a) == ["1"] and not any("quality move" in ln for ln in lines), lines
        _pass()
    assert _on(a) == [] and _moved_line("1", a, "watch") in lines, lines


def case_watch_with_no_ok_target_moves_nobody_and_marks_nothing():
    a, *rest = _pool(5)
    with _Watch() as w, _Speed({lb: [CLEAN, CLEAN, watch()] for lb in rest} | {a: [watch(), watch()]}), \
            _Lines() as lines:
        _pass()
        out = _pass()
    assert _on(a) == ["1", "6"] and out["moved"] == 0, out
    assert f"proxy quality move: {a} nobody moved (no ok target)" in lines and len(w.probed) == 3, lines
    assert proxies.quality_marks() == {}


def case_watch_readings_never_trip_the_herd():
    a, b, c, d = _pool(4)
    with _Watch() as w, _Speed({lb: [watch()] * 3 for lb in (a, b, c)}), _Lines() as lines:
        _pass()
        out = _pass()
    assert (_on(a), _on(b), _on(c), out["moved"]) == ([], [], [], 5), (out, lines)
    assert sorted(_on(d)) == ["1", "2", "3", "4", "5", "6"] and w.probed == [d], w.probed
    assert not any("herd" in ln for ln in lines) and proxies.quality_marks() == {}, lines


def case_one_pass_moves_off_at_most_three_sources_and_the_fourth_waits():
    labels = _pool(8)
    src = labels[:4]
    with _Watch(), _Speed({lb: [slow(), slow()] for lb in src[:3]} | {src[3]: [slow(), slow(), slow()]}), \
            _Lines() as lines:
        _pass()
        out = _pass()
        assert [_on(lb) for lb in src] == [[], [], [], ["4"]] and out["moved"] == 3, out
        assert f"proxy quality move: {src[3]} nobody moved (pass cap)" in lines, lines
        _pass()
    assert _on(src[3]) == [] and _moved_line("4", src[3], "slow") in lines, lines


def case_next_tick_rebalance_spreads_others_never_back_onto_the_source_nor_the_moved():
    labels = _pool(8)
    a, b, spare = labels[0], labels[1], labels[7]
    proxies.assign_account(a, "7")
    proxies.assign_account(b, "8")
    with _Watch(dead={spare}), _Speed({a: [slow(), slow()]}):
        _pass()
        _pass()
    assert _on(a) == [] and _on(spare) == []
    with _Watch():
        moved = proxy_health.rebalance(since=proxy_health._now() - proxy_health.REBALANCE_INTERVAL_S)
    assert moved and moved[0] not in ("1", "7") and moved[2] == spare, moved
    assert _on(a) == []


def _health(label):
    st = {k: v for k, v in (proxy_health._state.get(label) or proxy_health_decide.blank()).items()
          if k not in ("small_ms", "small_at")}
    return st, proxy_health._tele.get(label)


def case_speed_pass_small_ms_feeds_the_tie_break_when_no_fresh_probe():
    a, b, c = _pool()
    p = proxies.get_by_label
    assert proxy_health.fresh_ttfb(p(a)) is None
    with _Watch() as w, _Speed({a: [slow(ms=480)], b: [{**CLEAN, "exit_changed": True}]}):
        _pass()
        assert (proxy_health.fresh_ttfb(p(a)), proxy_health.fresh_ttfb(p(b)), proxy_health.fresh_ttfb(p(c))) \
            == (480, 120, 120)
        assert w.probed == []
        for lb in (a, b, c):
            assert _health(lb) == (proxy_health_decide.blank(), None), (lb, proxy_health._state.get(lb))
            assert "probe" not in proxy_health._state[lb] and "probed_at" not in proxy_health._state[lb]


def case_fresh_verify_probe_is_untouched_by_a_speed_pass_and_its_ttfb_wins():
    a, b, c = _pool()
    p = proxies.get_by_label
    with _Watch():
        proxy_health._keep_probe(p(a), {"ok": True, "ttfb_ms": 200, "error": None})
        proxy_health._keep_probe(p(b), {"ok": False, "ttfb_ms": None, "error": "boom"})
        before = {lb: dict(proxy_health._state[lb]) for lb in (a, b)}
        tele = {lb: copy.deepcopy(proxy_health._tele.get(lb)) for lb in (a, b)}
        with _Speed({a: [slow(ms=480)], b: [slow(ms=480)]}):
            _pass()
        for lb in (a, b):
            st = proxy_health._state[lb]
            assert {k: st[k] for k in before[lb]} == before[lb], (lb, before[lb], st)
            assert proxy_health._tele.get(lb) == tele[lb], lb
        assert proxy_health.fresh_ttfb(p(a)) == 200
        assert proxy_health.fresh_ttfb(p(b)) == 480, "failed probe has no ttfb: speed reading is the fallback"
        _advance(proxy_health.TTFB_FRESH_S - 1700)
        with _Speed({a: [slow(ms=60)]}):
            _pass()
        assert proxy_health.fresh_ttfb(p(a)) == 60, "stale probe ttfb loses to a fresh speed reading"


def case_error_readings_set_nothing_and_stale_speed_readings_are_ignored():
    a, b, c = _pool()
    p = proxies.get_by_label
    with _Watch(), _Speed({a: [err("ProxyError", 300)], b: [err("http_429", 4)], c: [slow(ms=480), err("cap")]}):
        _pass()
        assert proxy_health.fresh_ttfb(p(a)) is None and proxy_health.fresh_ttfb(p(b)) is None
        assert not any("small_ms" in (proxy_health._state.get(lb) or {}) for lb in (a, b))
        for lb in (a, b):
            assert _health(lb) == (proxy_health_decide.blank(), None), (lb, proxy_health._state.get(lb))
        assert proxy_health.fresh_ttfb(p(c)) == 480
        _pass()
        assert proxy_health.fresh_ttfb(p(c)) == 480, "an error reading keeps the last good one"
        _advance(proxy_health.TTFB_FRESH_S)
        assert proxy_health.fresh_ttfb(p(c)) is None, "stale"


def case_a_cell_wide_failure_marks_no_small_custom_group_dead():
    labels = _pool(5)
    a = [_custom(f"a{i}", "agency-a", str(10 + i)) for i in range(2)]
    with _Watch(), _Speed({lb: [err("ConnectionError")] for lb in labels + a}), _Lines() as lines:
        _pass()
    assert proxies.quality_marks() == {}, proxies.quality_marks()
    assert all(lb not in proxy_health.excluded_labels() for lb in a)
    assert any(ln.endswith(" shared_failure=1") for ln in lines), lines


def case_an_endpoint_edit_drops_marks_speed_and_health_from_the_old_endpoint():
    _pool()
    own = _custom("own", "agency-a", "9")
    old = proxies.get_by_label(own)
    _seed(own, quality="dead", quality_since="2026-01-01T00:00:00Z")
    assert proxies.upsert_entry({**proxies.get_by_label(own), "verified_geo": "HU"})[2] is False
    assert _file()[own]["quality"] == "dead", "a same-endpoint edit keeps the mark"
    _bad(own)
    proxy_quality._speed[own] = {"streak": 1, "at": 1.0}
    assert proxies.upsert_entry({**old, "host": "203.0.113.250"})[2] is True
    assert "quality" not in _file()[own] and "quality_since" not in _file()[own], _file()[own]
    proxy_health.forget(own)
    assert own not in proxy_health._state and own not in proxy_quality._speed
    with _Watch():
        proxy_health.note_speed(old, {"small_ms": 90})
        assert not proxy_health.note_probe(old, {"ok": True, "ttfb_ms": 5})
        proxy_health._keep_probe(old, {"ok": True, "ttfb_ms": 5})
    assert own not in proxy_health._state and not proxy_health._tele.get(own), proxy_health._state.get(own)


def _replace(label, host="203.0.113.250"):
    proxies.upsert({**proxies.get_by_label(label), "host": host})
    proxy_quality.forget(label)


def case_a_speed_pass_keeps_nothing_for_an_endpoint_replaced_before_its_probe():
    _pool()
    first, later = _custom("first", "agency-a", "9"), _custom("later", "agency-a", "8")

    def edit(p, _deadline):
        if p["label"] == first:
            _replace(later)
    with _Watch(), _Speed({first: [CLEAN], later: [CLEAN]}, before=edit) as sp:
        real = proxy_quality.SPEED_WORKERS
        proxy_quality.SPEED_WORKERS = 1
        try:
            _pass()
        finally:
            proxy_quality.SPEED_WORKERS = real
    assert first in sp.probed and later not in sp.probed and later not in proxy_quality._speed, sp.probed


def case_a_speed_pass_drops_readings_and_streaks_of_an_endpoint_replaced_mid_pass():
    _pool()
    own = _custom("own", "agency-a", "9")

    def edit(p, _deadline):
        if p["label"] == own:
            _replace(own)
    real = proxy_quality._shared_failure

    def edit_late(*a):
        if own in proxy_quality._speed:
            _replace(own, "203.0.113.251")
        return real(*a)
    with _Watch():
        with _Speed({own: [{**err("ProxyError"), "exit_id": "4:aaaa"}]}, before=edit):
            out = _pass()
        assert own not in proxy_quality._speed and out["dead"] == 0, (proxy_quality._speed.get(own), out)
        proxy_quality._shared_failure = edit_late
        try:
            with _Speed({own: [err("ProxyError")]}):
                assert _pass()["dead"] == 1
        finally:
            proxy_quality._shared_failure = real
    assert own not in proxy_quality._speed, proxy_quality._speed.get(own)


def case_custom_failover_retries_only_for_dead_marks_in_its_own_group():
    retry = "proxy {}: no target outside excluded labels, retrying with them avoided"
    pool = _pool()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")
    proxies.set_quality_marks({pool[1]: "dead"})
    _bad(a, due=True)
    with _Watch(dead={a2}), _Lines() as lines:
        assert proxy_health._failover(a) == [] and _on(a) == ["11"]
    assert retry.format(a) not in lines, lines
    proxies.set_quality_marks({a2: "dead"})
    with _Watch(dead={a2}), _Lines() as lines:
        assert proxy_health._failover(a) == []
    assert lines.count(retry.format(a)) == 1, lines


def case_clean_live_bound_proxy_skips_speed_and_health_probes_until_window_or_error():
    pool = _pool(3)
    bound_lbl = pool[0]
    proxies.assign_account(bound_lbl, "acct-live-1")
    proxy_health._last_ok.clear()
    with _Watch():
        with _Speed() as sp:
            assert _pass() is not None
            assert bound_lbl in sp.probed
        _advance(1800)
        proxy_health.record(bound_lbl, True)
        with _Speed() as sp:
            assert proxy_quality.speed_pass(clock=_clock) is not None
            assert bound_lbl not in sp.probed, sp.probed
        proxy_health._step_if_listed(proxies.get_by_label(bound_lbl), probe={"ok": True},
                                     trace={"ok": True, "ip": "1.2.3.4", "geo": "US"})
        assert bound_lbl not in [p["label"] for p in proxy_health.probe_targets()]
        proxy_health.record(bound_lbl, False, "ProxyError")
        assert bound_lbl in [p["label"] for p in proxy_health.probe_targets()]
        with _Speed() as sp:
            assert _pass() is not None
            assert bound_lbl in sp.probed, sp.probed
        _advance(int(proxy_quality.CLEAN_LIVE_SKIP_S) + 10)
        proxy_health.record(bound_lbl, True)
        with _Speed() as sp:
            assert proxy_quality.speed_pass(clock=_clock) is not None
            assert bound_lbl in sp.probed, sp.probed


def case_clean_live_bound_proxy_is_health_probed_once_its_last_probe_is_older_than_the_skip_window():
    pool = _pool(3)
    bound_lbl = pool[0]
    proxies.assign_account(bound_lbl, "acct-live-2")
    proxy_health._last_ok.clear()
    with _Watch():
        proxy_health._step_if_listed(proxies.get_by_label(bound_lbl), probe={"ok": True},
                                     trace={"ok": True, "ip": "1.2.3.4", "geo": "US"})
        proxy_health.record(bound_lbl, True)
        assert bound_lbl not in [p["label"] for p in proxy_health.probe_targets()]
        _advance(int(proxy_quality.CLEAN_LIVE_SKIP_S) + 10)
        proxy_health.record(bound_lbl, True)
        assert proxy_health.clean_live(bound_lbl, proxy_health.interval_s() or 60.0)
        assert bound_lbl in [p["label"] for p in proxy_health.probe_targets()]


if __name__ == "__main__":
    with legacy_shared_proxies():
        _harness.run()
