from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Iterable

import account_health
import proxies
import proxy_failover
import proxy_group
import proxy_health
import proxy_holds
import speed_probe
from env_knob import env_float

log = logging.getLogger("of-relay.proxy-health")

SLOW_INTERVAL_ENV = "PROXY_SLOW_INTERVAL_S"
SLOW_INTERVAL_S = 1800.0
_MIN_SLOW_INTERVAL_S = 600.0
CLEAN_LIVE_SKIP_ENV = "PROXY_QUALITY_LIVE_SKIP_S"
CLEAN_LIVE_SKIP_S = 14400.0
SPEED_WORKERS = 4
SPEED_CAP_S = 120
SPEED_ROTATE = 12
SHARED_FAILURE_MIN = 4
MOVE_AFTER_PASSES = 2
TARGET_SPEED_PROBES = 3
MOVE_SOURCES_PER_PASS = 3
POOL_MOVE_RESERVE_S = 45.0
MOVE_KINDS = (*speed_probe.SOFT_KINDS, "watch")

_speed: dict[str, dict[str, Any]] = {}
_speed_lock = threading.Lock()
_speed_pass_at: float | None = None


def slow_interval_s() -> float:
    v = env_float(SLOW_INTERVAL_ENV, SLOW_INTERVAL_S)
    return SLOW_INTERVAL_S if v <= 0 else max(v, _MIN_SLOW_INTERVAL_S)


def _speed_one(p: dict[str, Any], deadline: float) -> dict[str, Any]:
    from curl_cffi import requests as curl_requests
    with curl_requests.Session() as s:
        return speed_probe.probe_one(lambda url, routes, timeout: speed_probe.curl_get(s, url, routes, timeout),
                                     proxies.proxies_dict_for_requests(p), deadline, p.get("verified_ip"),
                                     big=speed_probe.big_probe(p))


def clean_live_skip_s() -> float:
    return env_float(CLEAN_LIVE_SKIP_ENV, CLEAN_LIVE_SKIP_S, 0.0)


def _skip_clean_live(p: dict[str, Any], marks: dict[str, str], now: float) -> bool:
    skip_s = clean_live_skip_s()
    label = p["label"]
    if skip_s <= 0 or label in marks or not proxies.ids_on(p):
        return False
    st = _speed.get(label)
    if not st or st.get("streak", 0) > 0 or st.get("level") != "ok":
        return False
    at = st.get("at")
    if at is None or now - at < 0 or now - at >= skip_s:
        return False
    return proxy_health.clean_live(label, slow_interval_s())


def _speed_jobs(data: dict[str, Any], marks: dict[str, str], now: float | None = None) -> list[dict[str, Any]]:
    down = proxy_health.down_labels()
    live = [p for p in data.get("proxies", []) if p.get("label") and p["label"] not in down]
    pool = [p for p in live if proxies.is_pool(p)]
    custom = [p for p in live if not proxies.is_pool(p)]
    def last(p: dict[str, Any]) -> float:
        return (_speed.get(p["label"]) or {}).get("at", float("-inf"))
    bound = [p for p in pool if proxies.ids_on(p) and (now is None or not _skip_clean_live(p, marks, now))]
    marked = [p for p in pool if p["label"] in marks and not proxies.ids_on(p)]
    idle_pool = sorted((p for p in pool if p["label"] not in marks and speed_probe.is_free(p, proxies.ids_on)),
                       key=last)
    held = [p for p in custom if (proxies.ids_on(p) or p["label"] in marks)
            and (now is None or not _skip_clean_live(p, marks, now))]
    idle_custom = sorted((p for p in custom if p not in held and not p.get("assigned_session")
                          and not proxies.ids_on(p) and p["label"] not in marks), key=last)
    return bound + marked + idle_pool[:SPEED_ROTATE] + sorted(held + idle_custom[:SPEED_ROTATE], key=last)


def _why(kind: str, r: dict[str, Any]) -> str:
    if kind == "dead":
        return str(r.get("error"))
    if kind == "rotating":
        return "exit_changed"
    return f"{r.get('small_ms')}ms" if r.get("mbit") is None else f"{r['mbit']}Mbit/{r.get('small_ms')}ms"


def forget(label: str) -> None:
    with _speed_lock:
        _speed.pop(label, None)


def _st(p: dict[str, Any]) -> dict[str, Any] | None:
    with _speed_lock:
        if not proxies.same_endpoint(proxies.get_by_label(p["label"]), p):
            return None
        return _speed.setdefault(p["label"], {"streak": 0})


def _read(p: dict[str, Any], r: dict[str, Any]) -> str | None:
    if (st := _st(p)) is None:
        return None
    kind = speed_probe.quality(r, st.get("exit"))
    if kind is not None:
        st["level"] = speed_probe.level(r) if kind == "clean" else kind
    if r.get("exit_id"):
        st["exit"] = r["exit_id"]
    proxy_health.note_speed(p, r)
    return kind


def _marked_now(seen: dict[str, tuple[dict[str, Any], str | None]]) -> set[str]:
    marks = proxies.quality_marks()
    for label, (_r, kind) in seen.items():
        if kind == "clean":
            marks.pop(label, None)
        elif kind in speed_probe.QUALITY_KINDS:
            marks[label] = kind
    return set(marks)


def _no_move_why(label: str, moved: dict[str, str] | None, refused: list[str]) -> str:
    if moved is None:
        return "source down" if label in proxy_health.down_labels() else "all held or deactivated"
    return "all held or deactivated" if refused and set(refused) == {"held"} else "no ok target"


def _quality_move(label: str, kind: str, seen: dict[str, tuple[dict[str, Any], str | None]],
                  deadline: float, passed: set[str], clock: Callable[[], float]) -> tuple[list[str], int]:
    deactivated = account_health.write_gate_snapshot()
    budget, spent = TARGET_SPEED_PROBES, 0
    refused: list[str] = []

    def target_ok(p: dict[str, Any]) -> bool:
        nonlocal budget, spent
        if p["label"] in passed:
            return True
        left = deadline - clock()
        if left < 1 or budget <= 0:
            return False
        if not proxy_health.verify_pick(p, timeout_s=min(15, int(left)), region=False) or deadline - clock() < 1:
            return False
        budget -= 1
        r = _speed_one(p, deadline)
        spent += r.get("bytes") or 0
        got = _read(p, r)
        if got is not None:
            seen[p["label"]] = (r, got)
        if got == "clean" and speed_probe.level(r) == "ok":
            passed.add(p["label"])
        return p["label"] in passed

    def keep(aid: str, to: str) -> bool:
        if aid in proxy_health.held_ids() | account_health.write_gate_snapshot():
            refused.append("held")
            return False
        if to in proxy_health.unusable_labels(proxy_health.bad_reasons()):
            refused.append("target down")
            return False
        return True
    sluggish = {lb for lb, (r, k) in seen.items() if k == "clean" and speed_probe.level(r) != "ok"}
    bad = (proxy_health.unusable_labels(proxy_health.bad_reasons()) | proxy_holds.foreign_labels()
           | _marked_now(seen) | sluggish)
    moved = proxy_failover.failover_pool(label, bad=bad, geo=proxy_health.last_geo, verify=target_ok, deactivated=deactivated,
                                  braked=proxy_health.held_ids() | deactivated,
                                  avoid=proxy_health.recently_bad_labels(),
                                  hold=lambda: label in proxy_health.down_labels(), keep=keep,
                                  speed=proxy_health.fresh_ttfb)
    if not moved:
        log.info("proxy quality move: %s nobody moved (%s)", label, _no_move_why(label, moved, refused))
        return [], spent
    proxy_health.note_moves(list(moved))
    for aid, to in moved.items():
        log.info("proxy quality move: moved %s %s -> %s (%s)", aid, label, to, kind)
    return list(moved), spent


def _done(idx: Iterable[int], results: list[dict[str, Any]]) -> int:
    return sum(results[i].get("error") != "cap" for i in idx)


def _shared_failure(idx: Iterable[int], results: list[dict[str, Any]], readings: list[str | None]) -> bool:
    done = _done(idx, results)
    return done >= SHARED_FAILURE_MIN and sum(readings[i] == "dead" for i in idx) * 2 > done


def speed_pass(clock: Callable[[], float] = time.monotonic) -> dict[str, Any] | None:
    global _speed_pass_at
    now = clock()
    if not proxy_health.marks_live() or (_speed_pass_at is not None and now - _speed_pass_at < slow_interval_s()):
        return None
    _speed_pass_at = now
    data = proxies.load()
    marks = proxies.quality_marks(data)
    jobs = _speed_jobs(data, marks, now)

    def one(p: dict[str, Any], deadline: float) -> dict[str, Any]:
        if p["label"] in proxy_health.down_labels():
            return {"error": "cap", "bytes": 0}
        if not proxies.is_pool(p):
            deadline -= POOL_MOVE_RESERVE_S
        if (st := _st(p)) is None:
            return {"error": "cap", "bytes": 0}
        if clock() < deadline:
            st["at"] = now
        return _speed_one(p, deadline)
    deadline = clock() + SPEED_CAP_S
    results = speed_probe.probe_many(jobs, one, workers=SPEED_WORKERS, cap_s=SPEED_CAP_S, clock=clock)
    readings = [_read(p, r) for p, r in zip(jobs, results)]
    finished = sum(r.get("error") != "cap" for r in results)
    groups: dict[tuple[bool, Any], list[int]] = {}
    for i, p in enumerate(jobs):
        groups.setdefault(proxy_group.group_key(p), []).append(i)
    shared_idx = set()
    cell_shared = _shared_failure(range(len(jobs)), results, readings)
    for idx in groups.values():
        if _shared_failure(idx, results, readings) or (cell_shared and _done(idx, results) < SHARED_FAILURE_MIN):
            shared_idx.update(idx)
    shared = bool(shared_idx)
    readings = [None if k == "dead" and i in shared_idx else k for i, k in enumerate(readings)]
    seen = {p["label"]: (r, kind) for p, r, kind in zip(jobs, results, readings)}
    movable = ["watch" if k == "clean" and speed_probe.level(r) == "watch" else k for k, r in zip(readings, results)]
    for p, kind in zip(jobs, movable):
        if kind is not None and (st := _st(p)) is not None:
            st["streak"] = st["streak"] + 1 if kind in MOVE_KINDS else 0
    pool_idx = groups.get(proxy_group.group_key({"pool": True}), [])
    bad_reads = sum(readings[i] in speed_probe.SOFT_KINDS for i in pool_idx)
    herd = bad_reads * 2 > sum(results[i].get("error") != "cap" for i in pool_idx)
    moved: list[str] = []
    sources, passed = 0, set()
    spent = sum(r.get("bytes") or 0 for r in results)
    for p, kind in ([] if herd else zip(jobs, movable)):
        if (kind not in MOVE_KINDS or not proxies.is_pool(p) or not proxies.ids_on(p)
                or _speed.get(p["label"], {}).get("streak", 0) < MOVE_AFTER_PASSES):
            continue
        if sources >= MOVE_SOURCES_PER_PASS:
            log.info("proxy quality move: %s nobody moved (pass cap)", p["label"])
            continue
        got, mb = _quality_move(p["label"], kind, seen, deadline, passed, clock)
        spent += mb
        if got:
            moved += got
            sources += 1
    changes: dict[str, str | None] = {}
    why: dict[str, str] = {}
    for label, (r, kind) in seen.items():
        if kind is None:
            continue
        new = None if kind == "clean" else kind
        if marks.get(label) != new:
            changes[label] = new
            if new:
                why[label] = _why(new, r)
    out = {"probed": len(jobs), "dead": readings.count("dead"), "rotating": readings.count("rotating"),
           "slow": readings.count("slow"), "capped": len(results) - finished, "moved": len(moved),
           "mb": round(spent / 1e6, 1)}
    log.info("proxy speed pass: probed=%d dead=%d rotating=%d slow=%d capped=%d mb=%s%s%s", out["probed"],
             out["dead"], out["rotating"], out["slow"], out["capped"], out["mb"],
             " shared_failure=1" if shared else "", " herd=1" if herd else "")
    applied = proxies.set_quality_marks(changes, {p["label"]: p for p in jobs}) if changes else {}
    for label, new in applied.items():
        if new:
            log.info("proxy quality: %s marked %s (%s)", label, new, why[label])
        else:
            log.info("proxy quality: %s mark cleared", label)
    return out
