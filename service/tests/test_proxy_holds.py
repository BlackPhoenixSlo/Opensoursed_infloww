#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import atexit  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import unittest.mock  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

import account_health  # noqa: E402
import proxies  # noqa: E402
import proxy_health  # noqa: E402
import proxy_holds  # noqa: E402
import proxy_quality  # noqa: E402
from _proxy_health_fixtures import _CLOCK, _Lines, _Speed, _Watch, _advance, _bad, _clock, _on, _pool, legacy_shared_proxies  # noqa: E402

proxy_health.log.setLevel(logging.INFO)

FIXED = {"label": "x", "scheme": "socks5", "host": "pool-0.invalid", "port": 9000,
         "username": "u1", "password": "pw"}
SLOW = {"small_ms": 480, "mbit": 6.5, "bytes": 1_000_200}
RETRY = "proxy {}: no target outside excluded labels, retrying with them avoided"
ROOT = Path(tempfile.mkdtemp(prefix="proxyholds_"))
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def _key(ident: str) -> str:
    return hashlib.sha256(ident.encode()).hexdigest()[:16]


def _pool_key(i: int) -> str:
    return _key(f"socks5://@pool-{i}.invalid:{9000 + i}")


class _Env:
    def __init__(self, **env):
        self.env = env

    def __enter__(self):
        self.old = {k: os.environ.get(k) for k in self.env}
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *_):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class _Holds(_Env):
    def __init__(self, cell="cell-a", path=None):
        self.dir, self.cell = Path(path or tempfile.mkdtemp(dir=ROOT)), cell
        super().__init__(PROXY_HOLDS_DIR=str(self.dir), OI_CELL_ID=cell)
        proxy_holds._warned.clear()

    def put(self, name, doc, age_s=0.0):
        path = self.dir / name
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        if age_s:
            t = time.time() - age_s
            os.utime(path, (t, t))
        return path

    def hold(self, *keys, name="cell-b.json"):
        self.put(name, {"v": 1, "keys": list(keys)})

    def own(self):
        return json.loads((self.dir / f"{self.cell}.json").read_text())


class _HoldLog:
    def __enter__(self):
        self.lines, self._h = [], logging.Handler()
        self._h.emit = lambda r: self.lines.append((r.levelno, r.getMessage()))
        proxy_holds.log.addHandler(self._h)
        return self.lines

    def __exit__(self, *_):
        proxy_holds.log.removeHandler(self._h)


def _registry() -> dict:
    return {"proxies": [
        {**FIXED, "label": "infloww-7e3faf85", "pool": True, "assigned_account_ids": ["1", "2"]},
        {"label": "second-user", "scheme": "socks5", "host": "pool-2.invalid", "port": 9002, "username": "u3",
         "password": "pw3", "pool": True, "assigned_account_ids": ["77"]},
        {"label": "legacy-single", "scheme": "http", "host": "203.0.113.4", "port": 8000,
         "assigned_account_id": "55"},
        {"label": "hand-set", "scheme": "http", "host": "203.0.113.9", "port": 3128, "username": "cu",
         "password": "cpw", "assigned_account_ids": ["88"]},
        {"label": "session-only", "scheme": "http", "host": "203.0.113.5", "port": 8001,
         "assigned_session": "s.json"},
        {"label": "same-endpoint", "scheme": "socks5", "host": "pool-0.invalid", "port": 9000, "username": "u1",
         "password": "other", "assigned_account_ids": ["3"]},
        {"label": "idle", "scheme": "http", "host": "203.0.113.6", "port": 8002, "assigned_account_ids": []},
        {"label": "no-host", "host": None, "assigned_account_ids": ["4"]},
    ]}


def case_hold_key_is_label_identity_per_user_and_never_the_password():
    assert proxy_holds.hold_key(FIXED) == "7e3faf8523ce9b8c"
    assert proxy_holds.hold_key({**FIXED, "password": "other"}) == "7e3faf8523ce9b8c"
    assert proxy_holds.hold_key({**FIXED, "username": "u2"}) not in (None, "7e3faf8523ce9b8c")
    assert proxy_holds.hold_key({"label": "x", "host": None}) is None
    out = subprocess.run([sys.executable, "-c", "import json,sys,proxy_holds;"
                          "print(proxy_holds.hold_key(json.loads(sys.argv[1])))", json.dumps(FIXED)],
                         cwd=Path(proxies.__file__).parent, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "7e3faf8523ce9b8c", out
    entries, _ = proxies.parse_pool("socks5://u1:pw@pool-0.invalid:9000,socks5://pool-1.invalid:9001")
    assert [e["label"] for e in entries] == ["infloww-7e3faf85", "infloww-00f75420"]


def case_unset_dir_writes_nothing_and_holds_nothing():
    h = _Holds()
    h.hold(_pool_key(1))
    with _Env(PROXY_HOLDS_DIR=None, OI_CELL_ID="cell-a"):
        proxy_holds.write(_registry())
        assert proxy_holds.foreign_keys() == frozenset()
    with _Env(PROXY_HOLDS_DIR="", OI_CELL_ID="cell-a"):
        proxy_holds.write(_registry())
        assert proxy_holds.foreign_keys() == frozenset()
    assert os.listdir(h.dir) == ["cell-b.json"]


def case_own_file_lists_every_bound_entry_sorted_unique_and_no_endpoint():
    with _Holds() as h:
        proxy_holds.write(_registry())
        assert os.listdir(h.dir) == ["cell-a.json"], os.listdir(h.dir)
        text = (h.dir / "cell-a.json").read_text()
    want = sorted({"7e3faf8523ce9b8c", _key("socks5://u3@pool-2.invalid:9002"), _key("http://@203.0.113.4:8000"),
                   _key("http://cu@203.0.113.9:3128"), _key("http://@203.0.113.5:8001")})
    assert json.loads(text) == {"v": 1, "keys": want}, text
    assert not any(s in text for s in ("invalid", "socks", "http", "203.0.113", "u1", "u3", "cu", "pw")), text


def case_name_falls_back_to_the_sanitised_hostname():
    real = proxy_holds.socket.gethostname
    proxy_holds.socket.gethostname = lambda: "box.local:1"
    try:
        for cell in (None, "", "bad/id", "x" * 65):
            with _Holds() as h, _Env(OI_CELL_ID=cell):
                proxy_holds.write(_registry())
                assert os.listdir(h.dir) == ["box_local_1.json"], (cell, os.listdir(h.dir))
    finally:
        proxy_holds.socket.gethostname = real


def case_reader_skips_own_stale_foreign_and_voids_only_broken_files():
    k = [f"{i:x}" * 16 for i in range(8)]
    with _Holds() as h:
        h.put("cell-a.json", {"v": 1, "keys": [k[0]]})
        h.put("cell-b.json", {"v": 1, "keys": [k[1]]})
        h.put("cell-c.json", {"v": 1, "keys": [k[2]]}, age_s=25 * 3600)
        h.put("cell-c2.json", {"v": 1, "keys": [k[2]]}, age_s=24 * 3600)
        h.put("notes.txt", {"v": 1, "keys": [k[3]]})
        h.put(".cell-z.json.123.tmp", {"v": 1, "keys": [k[3]]})
        h.put("torn.json", '{"v": 1, "keys": ["' + k[4])
        h.put("v2.json", {"v": 2, "keys": [k[4]]})
        h.put("notlist.json", {"v": 1, "keys": k[4]})
        h.put("notobj.json", [k[4]])
        h.put("badkey.json", {"v": 1, "keys": [k[5], "XYZ"]})
        if os.geteuid() != 0:
            h.put("locked.json", {"v": 1, "keys": [k[6]]}).chmod(0)
        h.put("cell-d.json", {"v": 1, "keys": [k[7], k[1]]})
        assert proxy_holds.foreign_keys() == {k[1], k[7]}, proxy_holds.foreign_keys()


def case_reader_ignores_hostile_files_without_raising_or_blocking():
    k = [f"{i:x}" * 16 for i in range(6)]
    with _Holds() as h:
        h.put("cell-b.json", {"v": 1, "keys": [k[0]]})
        h.put("vtrue.json", {"v": True, "keys": [k[1]]})
        h.put("vfloat.json", {"v": 1.0, "keys": [k[1]]})
        h.put("deep.json", "[" * 100_000 + "]" * 100_000)
        h.put("nan.json", '{"v": 1, "keys": ["' + k[4] + '"], "x": NaN}')
        h.put("big.json", json.dumps({"v": 1, "keys": [k[2]]}) + " " * 1_100_000)
        os.mkfifo(h.dir / "fifo.json")
        (h.dir / "sub.json").mkdir()
        outside = ROOT / "outside-holds.json"
        outside.write_text(json.dumps({"v": 1, "keys": [k[3]]}))
        (h.dir / "link.json").symlink_to(outside)
        assert proxy_holds.foreign_keys() == {k[0]}, proxy_holds.foreign_keys()


def case_a_broken_foreign_file_warns_once_by_name_and_a_stale_one_stays_silent():
    k = f"{1:x}" * 16
    with _Holds() as h, _HoldLog() as lines:
        h.put("torn.json", '{"v": 1, "keys": ["' + k)
        h.put("bad.json", {"v": 1, "keys": ["secret-XYZ"]})
        h.put("old.json", "not json", age_s=25 * 3600)
        assert proxy_holds.foreign_keys() == frozenset()
        assert proxy_holds.foreign_keys() == frozenset()
    msgs = sorted(m for _, m in lines)
    assert [lv for lv, _ in lines] == [logging.WARNING] * 2, lines
    assert "'bad.json'" in msgs[0] and "(schema)" in msgs[0], msgs
    assert "'torn.json'" in msgs[1] and "JSONDecodeError" in msgs[1], msgs
    assert not any(s in m for m in msgs for s in (k, "secret", "old.json")), msgs


def case_writer_never_follows_a_planted_temp_symlink():
    with _Holds() as h:
        victim = ROOT / "victim.txt"
        victim.write_text("keep")
        (h.dir / f".cell-a.json.{os.getpid()}.tmp").symlink_to(victim)
        proxy_holds.write(_registry())
        assert victim.read_text() == "keep"
        assert h.own()["v"] == 1
        assert sorted(os.listdir(h.dir)) == [f".cell-a.json.{os.getpid()}.tmp", "cell-a.json"], os.listdir(h.dir)


def case_unwritable_or_missing_dir_warns_once_never_raises_and_still_reads():
    h = _Holds()
    h.hold(_pool_key(1))
    h.dir.chmod(0o555)
    try:
        assert os.geteuid() != 0, "run as a normal user: root writes through mode 555"
        with h, _HoldLog() as lines:
            proxy_holds.write(_registry())
            proxy_holds.write(_registry())
            assert proxy_holds.foreign_keys() == {_pool_key(1)}
        assert sorted(os.listdir(h.dir)) == ["cell-b.json"], os.listdir(h.dir)
        assert [lv for lv, _ in lines] == [logging.WARNING], lines
    finally:
        h.dir.chmod(0o755)
    with _Holds(path=ROOT / "missing"), _HoldLog() as lines:
        proxy_holds.write(_registry())
        assert proxy_holds.foreign_keys() == frozenset()
        assert proxy_holds.foreign_keys() == frozenset()
        assert proxy_holds.foreign_labels() == frozenset()
    assert [lv for lv, _ in lines] == [logging.WARNING, logging.WARNING], lines
    text = "\n".join(m for _, m in lines)
    assert not any(s in text for s in ("invalid", "203.0.113", "cu", "pw")), text


def _attach(aid, seed=0):
    proxies.unbind_pool(aid)
    return proxy_health.assign_pool(aid, random.Random(seed))


def _attach_pool():
    a, b, c = _pool()
    for label, aid in ((b, "2"), (b, "5"), (c, "6")):
        proxies.unbind_account(label, aid)
    return a, b, c


def case_attach_skips_a_held_proxy_unprobed_and_still_binds_when_all_are_held():
    a, b, c = _attach_pool()
    with _Holds() as h:
        with _Watch() as w:
            p, kept = _attach("7")
        assert (p["label"], kept, w.probed) == (b, False, [b]), (p["label"], w.probed)
        h.hold(_pool_key(1))
        with _Watch() as w:
            p, kept = _attach("7")
        assert (p["label"], kept, w.probed) == (c, False, [c]), (p["label"], w.probed)
        h.hold(_pool_key(0), _pool_key(1), _pool_key(2))
        with _Watch() as w:
            p, kept = _attach("7")
        assert (p["label"], kept, w.probed) == (b, False, []), (p["label"], w.probed)
        proxies.unbind_pool("7")
        proxies.assign_account(b, "7")
        with _Watch() as w:
            p, kept = proxy_health.assign_pool("7", random.Random(0))
        assert (p["label"], kept, w.probed) == (b, True, []), (p["label"], w.probed)
    with _Watch() as w:
        p, _ = _attach("7")
    assert (p["label"], w.probed) == (b, [b]), "unset again: the held proxy is pickable"


def case_a_lone_surrogate_in_a_username_still_gets_a_key():
    key = proxy_holds.hold_key({**FIXED, "username": "u\ud800"})
    assert key and re.fullmatch(r"[0-9a-f]{16}", key), key


def case_holds_ignore_the_quality_mark_switch():
    a, b, c = _attach_pool()
    with _Holds() as h, _Env(**{proxy_health.QUALITY_MARK_ENV: "0"}):
        h.hold(_pool_key(1))
        with _Watch() as w:
            p, _ = _attach("7")
    assert (p["label"], w.probed) == (c, [c]), (p["label"], w.probed)


def case_a_custom_entry_held_on_another_relay_matches_the_pool_entry_here():
    a, b, c = _attach_pool()
    custom = {"proxies": [{"label": "ops-hand-set", "scheme": "socks5", "host": "pool-1.invalid", "port": 9001,
                           "username": None, "password": "x", "assigned_account_ids": ["99"]}]}
    with _Holds(cell="cell-b") as h:
        proxy_holds.write(custom)
    with _Holds(cell="cell-a", path=h.dir):
        assert proxy_holds.foreign_labels() == {b}
        with _Watch() as w:
            p, _ = _attach("7")
    assert (p["label"], w.probed) == (c, [c]), (p["label"], w.probed)


def case_foreign_labels_include_a_custom_proxy_and_custom_failover_skips_it():
    _pool()
    for label, host in (("a-dead", "203.0.113.30"), ("a-held", "203.0.113.31"), ("a-free", "203.0.113.32")):
        proxies.upsert({"label": label, "scheme": "http", "host": host, "port": 8080, "user_id": "agency-a"})
    proxies.assign_account("a-dead", "11")
    _bad("a-dead", due=True)
    with _Holds() as h:
        h.hold(_key("http://@203.0.113.31:8080"))
        assert "a-held" in proxy_holds.foreign_labels(), proxy_holds.foreign_labels()
        with _Watch() as w:
            assert proxy_health._failover("a-dead") == ["11"] and _on("a-free") == ["11"]
        assert "a-held" not in w.probed and _on("a-held") == [], w.probed


def case_custom_failover_never_retries_onto_a_custom_proxy_another_cell_holds():
    _pool()
    for label, host in (("a-dead", "203.0.113.30"), ("a-held", "203.0.113.31"), ("a-free", "203.0.113.32")):
        proxies.upsert({"label": label, "scheme": "http", "host": host, "port": 8080, "user_id": "agency-a"})
    proxies.assign_account("a-dead", "11")
    _bad("a-dead", due=True)
    with _Holds() as h:
        h.hold(_key("http://@203.0.113.31:8080"))
        with _Watch(dead={"a-free"}) as w:
            assert proxy_health._failover("a-dead") == [] and _on("a-dead") == ["11"], _on("a-held")
        assert "a-held" not in w.probed and _on("a-held") == [], w.probed


def _failover_pool():
    a, b, c = _pool()
    for aid in ("2", "5"):
        proxies.unbind_account(b, aid)
    _bad(a, due=True)
    return a, b, c


def case_failover_moves_off_a_held_target_and_retries_onto_it_when_nothing_else_answers():
    a, b, c = _failover_pool()
    with _Holds():
        with _Watch():
            assert sorted(proxy_health._failover(a)) == ["1", "4"] and _on(b) == ["1", "4"], _on(b)
    a, b, c = _failover_pool()
    with _Holds() as h:
        h.hold(_pool_key(1))
        with _Watch() as w:
            moved = proxy_health._failover(a)
        assert sorted(moved) == ["1", "4"] and _on(c) == ["1", "3", "4", "6"], (moved, _on(c))
        assert b not in w.probed and _on(b) == [], w.probed
    a, b, c = _failover_pool()
    with _Holds() as h, _Lines() as lines:
        h.hold(_pool_key(1))
        with _Watch(dead={c}):
            moved = proxy_health._failover(a)
    assert sorted(moved) == ["1", "4"] and _on(b) == ["1", "4"] and _on(a) == [], (moved, _on(a))
    assert lines.count(RETRY.format(a)) == 1, lines


def _pass():
    _advance(1800)
    return proxy_quality.speed_pass(clock=_clock)


def case_quality_move_lands_on_an_unheld_target_and_moves_nobody_when_only_held_answers():
    a, b, c = _failover_pool()
    proxy_health._state.clear()
    with _Holds(), _Watch() as w, _Speed({a: [SLOW, SLOW]}):
        _pass()
        _pass()
    assert _on(a) == [] and _on(b) == ["1", "4"] and w.probed == [b], (_on(b), w.probed)
    a, b, c = _failover_pool()
    proxy_health._state.clear()
    with _Holds() as h, _Watch() as w, _Speed({a: [SLOW, SLOW]}):
        h.hold(_pool_key(1))
        _pass()
        _pass()
    assert _on(a) == [] and _on(b) == [] and w.probed == [c], (_on(a), _on(b), w.probed)
    a, b, c = _failover_pool()
    proxy_health._state.clear()
    with _Holds() as h, _Watch(dead={c}) as w, _Speed({a: [SLOW, SLOW]}), _Lines() as lines:
        h.hold(_pool_key(1))
        _pass()
        _pass()
    assert _on(a) == ["1", "4"] and _on(b) == [] and b not in w.probed, (_on(a), w.probed)
    assert f"proxy quality move: {a} nobody moved (no ok target)" in lines, lines
    assert not any("retrying" in ln for ln in lines), lines


def _rebalance_pool():
    a, b, c, d = _pool(4)
    for label, aid in ((b, "2"), (b, "6"), (d, "4")):
        proxies.unbind_account(label, aid)
    return a, b, c, d


def _rebalance_targets():
    targets = []
    with _Watch(), unittest.mock.patch.object(proxy_health, "fresh_ttfb", lambda _p: None):
        for seed in range(8):
            random.seed(seed)
            moved = proxy_health.rebalance(since=proxy_health._now() + 1)
            targets.append(moved and moved[2])
            if moved:
                proxies.unbind_account(moved[2], moved[0])
                proxies.assign_account(moved[1], moved[0])
            proxy_health._moves.clear()
    return targets


def case_rebalance_spreads_never_onto_a_held_proxy_and_does_not_bail():
    a, b, c, d = _rebalance_pool()
    with _Holds() as h:
        assert b in _rebalance_targets()
        h.hold(_pool_key(1))
        assert set(_rebalance_targets()) == {d}
    assert _on(b) == [] and _on(d) == []


def case_write_holds_on_the_switch_listener_publishes_a_binding_change():
    a, b, c = _pool()
    for aid in ("2", "5"):
        proxies.unbind_account(b, aid)
    proxies._switch_listeners.append(proxy_health.write_holds)
    gate = account_health._writes_off
    account_health._writes_off = frozenset({"9"})
    try:
        assert "9" in account_health.write_gate_snapshot()
        with _Holds() as h:
            proxies.assign_account(b, "9")
            assert h.own() == {"v": 1, "keys": sorted([_pool_key(0), _pool_key(1), _pool_key(2)])}, h.own()
            proxies.unbind_account(b, "9")
            assert h.own() == {"v": 1, "keys": sorted([_pool_key(0), _pool_key(2)])}, h.own()
        with _Env(PROXY_HOLDS_DIR=None):
            proxies.assign_account(b, "9")
        assert sorted(os.listdir(h.dir)) == ["cell-a.json"]
        assert h.own()["keys"] == sorted([_pool_key(0), _pool_key(2)]), "unset: the file is left as it was"
    finally:
        account_health._writes_off = gate
        proxies._switch_listeners.remove(proxy_health.write_holds)


class _Stop(Exception):
    pass


def _own_file():
    d = os.environ.get("PROXY_HOLDS_DIR")
    return Path(d) / f"{os.environ.get('OI_CELL_ID')}.json" if d else None


def _run_loop(period, sleeps=3, on_sleep=lambda n: None, speed_s=0.0):
    slept, events = [], []
    real = (proxy_health.asyncio, proxy_health.rebalance, proxy_quality.speed_pass, proxy_health._monotonic)

    async def sleep(s):
        slept.append(s)
        if len(slept) == sleeps:
            raise _Stop
        on_sleep(len(slept))
        _advance(s)

    def rebalance(since):
        path = _own_file()
        events.append(("rebalance", since, path.exists()) if path else ("rebalance", since))

    def speed():
        events.append("speed")
        _advance(speed_s)
    proxy_health.asyncio = types.SimpleNamespace(sleep=sleep, to_thread=asyncio.to_thread)
    proxy_health.rebalance, proxy_quality.speed_pass = rebalance, speed
    proxy_health._monotonic = lambda: _CLOCK[0]
    try:
        with _Env(**{proxy_health.REBALANCE_INTERVAL_ENV: period}), _Watch():
            t0 = _CLOCK[0]
            try:
                asyncio.run(asyncio.wait_for(proxy_health.rebalance_loop(), 5))
            except _Stop:
                pass
    finally:
        proxy_health.asyncio, proxy_health.rebalance, proxy_quality.speed_pass, proxy_health._monotonic = real
    return t0, slept, events


def _consume(seen, then=lambda n: None):
    def on_sleep(n):
        path = _own_file()
        seen.append(path.exists())
        path.unlink(missing_ok=True)
        then(n)
    return on_sleep


def case_rebalance_loop_publishes_on_entry_and_every_tick_and_drops_an_unbound_creator():
    for period in ("600", "0"):
        a, b, c = _pool()
        seen = []
        with _Holds() as h:
            def on_sleep(n):
                path = h.dir / "cell-a.json"
                seen.append(h.own()["keys"] if path.exists() else None)
                path.unlink(missing_ok=True)
                if n == 1:
                    for aid in _on(b):
                        proxies.unbind_account(b, aid)
            _, slept, events = _run_loop(period, sleeps=3, on_sleep=on_sleep)
            seen.append(h.own()["keys"])
        all3, no_b = sorted(_pool_key(i) for i in range(3)), sorted([_pool_key(0), _pool_key(2)])
        assert seen == [all3, no_b, no_b], (period, seen)
        assert slept == [proxy_health.HOLDS_TICK_S] * 3, (period, slept)
        assert events if period == "600" else events == [], (period, events)


def case_rebalance_loop_tick_publishes_a_legacy_session_only_change_the_switch_misses():
    a, b, c = _pool()
    for aid in _on(b):
        proxies.unbind_account(b, aid)
    proxies.upsert({**proxies.get_by_label(b), "assigned_session": "legacy.session"})
    proxies.seed_external()
    all3, no_b = sorted(_pool_key(i) for i in range(3)), sorted([_pool_key(0), _pool_key(2)])
    seen = []
    proxies.on_switch(proxy_health.write_holds)
    try:
        with _Holds() as h:
            def on_sleep(n):
                path = h.dir / "cell-a.json"
                seen.append(h.own()["keys"] if path.exists() else None)
                path.unlink(missing_ok=True)
                if n == 1:
                    proxies.assign(b, None)
                    seen.append(path.exists())
            _run_loop("0", sleeps=3, on_sleep=on_sleep)
    finally:
        proxies._switch_listeners.remove(proxy_health.write_holds)
    assert seen == [all3, False, no_b], seen


def case_merged_loop_writes_holds_then_rebalances_since_the_last_tick_then_speed_passes():
    _pool()
    with _Holds():
        seen = []
        t0, slept, events = _run_loop("600", on_sleep=_consume(seen))
        assert seen == [True, True] and slept == [600] * 3, (seen, slept)
        assert events == [("rebalance", t0, True), "speed", ("rebalance", t0 + 600, True), "speed"], events
        seen = []
        t0, slept, events = _run_loop("0", on_sleep=_consume(seen))
        assert seen == [True, True] and events == [], (seen, events)
        seen = []
        t0, slept, events = _run_loop("1200", sleeps=5, on_sleep=_consume(seen))
        assert slept == [600] * 5 and seen == [True] * 4, (slept, seen)
        assert events == [("rebalance", t0, True), "speed", ("rebalance", t0 + 1200, True), "speed"], events
    with _Env(PROXY_HOLDS_DIR=None):
        t0, slept, events = _run_loop("600")
        assert slept == [600] * 3, slept
        assert events == [("rebalance", t0), "speed", ("rebalance", t0 + 600), "speed"], events
        t0, slept, events = _run_loop("0")
        assert slept == [] and events == [], (slept, events)


def case_slow_speed_pass_does_not_push_the_next_holds_write_past_its_deadline():
    _pool()
    with _Holds():
        seen = []
        t0, slept, events = _run_loop("600", sleeps=4, on_sleep=_consume(seen), speed_s=120)
    assert slept == [600, 480, 480, 480], slept
    assert seen == [True, True, True], seen
    assert events == [("rebalance", t0, True), "speed", ("rebalance", t0 + 600, True), "speed",
                      ("rebalance", t0 + 1200, True), "speed"], events


def case_late_first_wake_past_the_period_runs_the_due_pass_on_that_wake():
    _pool()
    with _Holds():
        seen = []
        t0, slept, events = _run_loop("1200", sleeps=2, on_sleep=_consume(seen, lambda n: _advance(650)))
    assert slept == [600, 550], slept
    assert events == [("rebalance", t0, True), "speed"], events



def case_a_late_wake_keeps_holds_and_pass_on_one_grid_and_since_is_the_wake_time():
    _pool()
    with _Holds():
        seen = []
        t0, slept, events = _run_loop("600", sleeps=3, on_sleep=_consume(seen, lambda n: _advance(5) if n == 1 else None))
    assert slept == [600, 595, 600], slept
    assert events == [("rebalance", t0, True), "speed", ("rebalance", t0 + 605, True), "speed"], events


if __name__ == "__main__":
    with legacy_shared_proxies():
        _harness.run()
