from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import events
import proxies
import proxy_health
import proxy_health_decide
import proxy_probe
import proxy_quality


def legacy_shared_proxies():
    return patch.object(proxies, "ADMITTED_PLATFORMS", frozenset())


def _registry() -> None:
    proxies.REGISTRY_PATH = Path(tempfile.mkdtemp(prefix="proxyhealth_")) / "proxies.json"
    proxies.upsert({"label": "hu-1", "scheme": "http", "host": "198.51.100.1", "port": 8080,
                    "username": "u", "password": "p"})
    proxies.upsert({"label": "spare", "scheme": "http", "host": "198.51.100.2", "port": 8080})
    proxies.assign_account("hu-1", "101")
    proxies.assign_account("hu-1", "102")
    _restart()
    proxy_health.verify_pick = lambda p, **_: True


def _restart() -> None:
    proxy_health._state.clear()
    proxy_health._watchers.clear()
    proxy_health._tele.clear()
    proxy_health._moves.clear()
    proxy_health._recent_stalls.clear()
    proxy_quality._speed.clear()
    proxy_quality._speed_pass_at = None


_CLOCK = [0.0]


def _advance(s: float) -> None:
    _CLOCK[0] += max(s, 0)


def _then(*steps):
    it = iter(steps)

    def sleep(_s):
        _advance(_s)
        step = next(it, None)
        if step:
            step()
    return sleep


_REAL_VERIFY = proxy_health.verify_pick


class _Watch:
    def __init__(self, *answers: bool, geo: dict[str, str] | None = None, dead: set[str] = frozenset()):
        self.answers, self.probed, self.slept, self.geo = list(answers), [], [], geo or {}
        self.dead = set(dead)

    def __enter__(self):
        self._real = (proxy_health._spawn, proxy_health._sleep, proxy_probe.probe, proxy_health._now,
                      proxy_probe.probe_of)
        proxy_health._spawn = lambda fn, name: fn()
        _CLOCK[0] = time.time()
        proxy_health._now = lambda: _CLOCK[0]

        def _sleep(s):
            self.slept.append(s)
            _advance(s)
        proxy_health._sleep = _sleep

        def _probe(p, timeout_s=15):
            self.probed.append(p["label"])
            ok = False if p["label"] in self.dead else (self.answers.pop(0) if self.answers else True)
            return ({"ok": True, "ttfb_ms": 80, "error": None}
                    if ok else {"ok": False, "ttfb_ms": None,
                                "error": "proxy_probe_failed: CONNECT tunnel failed, response 403", "refused": True})

        def _trace(p, timeout_s=15):
            self.traced.append(p["label"])
            return {"ok": True, "ip": "203.0.113.7", "geo": self.geo.get(p["label"], "HU"), "colo": "BUD",
                    "ttfb_ms": 80, "error": None}
        self.traced = []
        proxy_probe.probe_of, proxy_probe.probe = _probe, _trace
        return self

    def __exit__(self, *_):
        (proxy_health._spawn, proxy_health._sleep, proxy_probe.probe, proxy_health._now,
         proxy_probe.probe_of) = self._real


def _fail(label: str, n: int = proxy_health_decide.DOWN_AFTER) -> None:
    for _ in range(n):
        proxy_health.record(label, False, "CONNECT tunnel failed, response 403")


class _Events:
    def __enter__(self):
        self.seen, self._real = [], events.publish_state
        events.publish_state = lambda t, **kw: self.seen.append((t, kw))
        return self

    def __exit__(self, *_):
        events.publish_state = self._real


def _pool(n: int = 3, tier_break: int | None = None) -> list[str]:
    proxies.REGISTRY_PATH = Path(tempfile.mkdtemp(prefix="proxyfail_")) / "proxies.json"
    items = [f"socks5://pool-{i}.invalid:{9000 + i}" for i in range(n)]
    if tier_break is not None:
        items.insert(tier_break, proxies.POOL_TIER_BREAK)
    proxies.sync_pool(",".join(items))
    labels = [p["label"] for p in proxies.pool_entries()]
    for i, aid in enumerate(("1", "2", "3", "4", "5", "6")):
        proxies.assign_account(labels[i % n], aid)
    _restart()
    proxy_health.verify_pick = _REAL_VERIFY
    return labels


def _on(label: str) -> list[str]:
    return sorted(proxies.ids_on(proxies.get_by_label(label)))


def _bad(label: str, due: bool = False) -> None:
    proxy_health._state[label] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "down",
                                  "rechecks_failed": proxy_health_decide.FAILOVER_AFTER_RECHECKS if due else 0}


def _recently_bad(label: str, ago: float = 60.0) -> None:
    proxy_health._state[label] = {**proxy_health_decide.blank(), "recovered_at": proxy_health._now() - ago}


def _spread_refusals(label: str, ok: int, refused: int, buckets: int = proxy_health_decide.FLAP_BUCKETS) -> None:
    for _ in range(ok):
        proxy_health._sample(label, False)
    for i in range(refused):
        if i and i % max(refused // buckets, 1) == 0:
            _advance(proxy_health.window_s() / 10)
        proxy_health._sample(label, True)


DOWN_PROBES = (False,) * (1 + proxy_health_decide.FAILOVER_AFTER_RECHECKS)


def _herd_guard(label: str) -> None:
    refused = proxy_health_decide.FLAP_BUCKETS
    calls = round(refused * 150 / proxy_health.FLAP_PCT_DEFAULT)
    _spread_refusals(label, calls - refused, refused)


class _Lines:
    def __enter__(self):
        self.lines, self._h = [], logging.Handler()
        self._h.emit = lambda r: self.lines.append(r.getMessage())
        proxy_health.log.addHandler(self._h)
        return self.lines

    def __exit__(self, *_):
        proxy_health.log.removeHandler(self._h)


CLEAN = {"small_ms": 120, "mbit": 80.0, "bytes": 1_000_200}


def _clock() -> float:
    return _CLOCK[0]


class _Speed:
    def __init__(self, script: dict[str, list[dict]] | None = None, default: dict = CLEAN, before=None):
        self.script, self.probed, self.default = {k: list(v) for k, v in (script or {}).items()}, [], default
        self.before = before

    def __enter__(self):
        self._real = proxy_quality._speed_one

        def _one(p, deadline):
            got = self.before(p, deadline) if self.before else None
            self.probed.append(p["label"])
            if got is not None:
                return got
            left = self.script.get(p["label"])
            return dict(left.pop(0) if left else self.default)
        proxy_quality._speed_one = _one
        return self

    def __exit__(self, *_):
        proxy_quality._speed_one = self._real
