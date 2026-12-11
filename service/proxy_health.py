from __future__ import annotations

import asyncio
import collections
import logging
import math
import os
import random
import threading
import time
from typing import Any, Callable

import account_health
import proxies
import proxy_health_decide as ph
import proxy_holds
import proxy_probe
import speed_probe
from env_knob import env_float

log = logging.getLogger("of-relay.proxy-health")

INTERVAL_ENV = "PROXY_HEALTH_INTERVAL_S"
_MIN_INTERVAL_S = 600
RECHECK_ENV = "PROXY_RECHECK_S"
RECHECK_S = 20.0
_MIN_RECHECK_S = 1.0
# Confirm waits past prod's longest blip (32 s) minus a full chain's ~7.7 s, so a blip is not failed over.
CONFIRM_GAP_S = 30.0

FLAP_PCT_ENV = "PROXY_FLAP_BAD_PCT"
FLAP_WINDOW_ENV = "PROXY_FLAP_WINDOW_S"
WINDOW_S = 300.0
# AE 2026-12 (measured): clean proxies stay under 1 % failed attempts; a bad one ran 17-30 % in 2026-11.
FLAP_PCT_DEFAULT = 10.0
STALL_ENV = "PROXY_STALL_FAILOVER"
_WINDOW_CAP = 50_000

_lock = threading.Lock()
_state: dict[str, dict[str, Any]] = {}
# Taken after _lock, never around it.
_tele_lock = threading.Lock()
_tele: dict[str, dict[str, Any]] = {}
_recent_stalls: collections.deque[tuple[float, str]] = collections.deque()
BURST_CHECK_EVERY_S = 5.0
# Claimed before the watcher thread starts, released in the lock section of its last step: one watcher per label.
_watchers: set[str] = set()


def _spawn_thread(fn: Callable[[], None], name: str) -> None:
    threading.Thread(target=fn, name=name, daemon=True).start()


_spawn: Callable[[Callable[[], None], str], None] = _spawn_thread
_sleep: Callable[[float], None] = time.sleep
_monotonic: Callable[[], float] = time.monotonic


def _now() -> float:
    return time.time()


def recheck_s() -> float:
    try:
        v = float(os.environ.get(RECHECK_ENV) or 0)
    except ValueError:
        return RECHECK_S
    return RECHECK_S if v <= 0 else max(v, _MIN_RECHECK_S)


def window_s() -> float:
    try:
        v = float(os.environ.get(FLAP_WINDOW_ENV) or 0)
    except ValueError:
        return WINDOW_S
    return WINDOW_S if v <= 0 else v


def flap_bad_pct() -> float:
    raw = os.environ.get(FLAP_PCT_ENV)
    if raw is None or not raw.strip():
        return FLAP_PCT_DEFAULT
    try:
        return max(float(raw), 0.0)
    except ValueError:
        return FLAP_PCT_DEFAULT


MOVE_COOLDOWN_ENV = "PROXY_MOVE_COOLDOWN_S"
MOVES_PER_HOUR_ENV = "PROXY_MOVES_PER_HOUR"
MOVES_PER_DAY_ENV = "PROXY_MOVES_PER_DAY"
AVOID_RECENT_BAD_ENV = "PROXY_AVOID_RECENT_BAD_S"
_moves_lock = threading.Lock()
_moves: dict[str, list[float]] = {}


def _env_num(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    try:
        return max(float(raw), 0.0) if raw else default
    except ValueError:
        return default


def note_moves(account_ids: list[str] | tuple[str, ...]) -> None:
    now = _now()
    with _moves_lock:
        for aid in account_ids:
            _moves[str(aid)] = [t for t in _moves.get(str(aid), []) if now - t < ph.DAY_S] + [now]


def held_ids(dead: bool = False, refusing: bool = False) -> frozenset[str]:
    now = _now()
    cooldown = _env_num(MOVE_COOLDOWN_ENV, ph.MOVE_COOLDOWN_S)
    per_hour = int(_env_num(MOVES_PER_HOUR_ENV, ph.MOVES_PER_HOUR))
    per_day = int(_env_num(MOVES_PER_DAY_ENV, ph.MOVES_PER_DAY))
    with _moves_lock:
        return frozenset(aid for aid, times in _moves.items()
                         if ph.move_held(times, now, cooldown=cooldown, per_hour=per_hour, per_day=per_day,
                                         dead=dead, refusing=refusing))


def _refusing(label: str | None) -> bool:
    with _lock:
        st = dict(_state.get(label) or {}) if label else {}
    if not st.get("down") or st.get("stall_trip"):
        return False
    return (st.get("probe") or {}).get("ok") is False or ph.flap_holds(_window(label), flap_bad_pct())


def recently_bad_labels() -> frozenset[str]:
    q, now = _env_num(AVOID_RECENT_BAD_ENV, ph.AVOID_RECENT_BAD_S), _now()
    if not q:
        return frozenset()
    with _lock:
        return frozenset(label for label, st in _state.items()
                         if not st["down"] and st.get("recovered_at") is not None and now - st["recovered_at"] < q)


def stall_on() -> bool:
    return (os.environ.get(STALL_ENV) or "").strip() != "0"


def _tele_entry(label: str) -> dict[str, Any]:
    e = _tele.get(label)
    if e is None:
        e = _tele[label] = {"q": collections.deque(), "refused": 0, "tenths": collections.Counter(),
                            "stalled": 0, "stall_tenths": collections.Counter(), "accts": collections.Counter(),
                            "stall_accts": collections.Counter(), "inflight": 0, "inflight_peak": 0,
                            "bursts": collections.deque(), "last_stall": None, "burst_checked": 0.0}
    return e


def _dec(c: collections.Counter, key: Any) -> None:
    c[key] -= 1
    if not c[key]:
        del c[key]


def _drop(e: dict[str, Any], count: str, tenths: str, tenth: int) -> None:
    e[count] -= 1
    _dec(e[tenths], tenth)


def _prune(e: dict[str, Any], now: float) -> None:
    q, edge = e["q"], now - window_s()
    while q and (q[0][0] < edge or len(q) > _WINDOW_CAP):
        _, refused, stalled, tenth, account, _ = q.popleft()
        if refused:
            _drop(e, "refused", "tenths", tenth)
        if stalled:
            _drop(e, "stalled", "stall_tenths", tenth)
        if account is not None:
            _dec(e["accts"], account)
            if stalled:
                _dec(e["stall_accts"], account)


def _stats(e: dict[str, Any] | None, now: float) -> ph.WindowStats:
    if not e:
        return ph.WindowStats(0, 0, 0)
    _prune(e, now)
    return ph.WindowStats(len(e["q"]), e["refused"], len(e["tenths"]), e["stalled"], len(e["stall_tenths"]),
                          len(e["accts"]), len(e["stall_accts"]))


def _window(label: str) -> ph.WindowStats:
    with _tele_lock:
        return _stats(_tele.get(label), _now())


def attempt_start(label: str | None) -> None:
    if not label:
        return
    with _tele_lock:
        e = _tele_entry(label)
        e["inflight"] += 1
        e["inflight_peak"] = max(e["inflight_peak"], e["inflight"])


def attempt_end(label: str | None, refused: bool | None, stalled: bool = False, account: str | None = None) -> None:
    if not label:
        return
    with _tele_lock:
        _tele_entry(label)["inflight"] -= 1
    stalled = stalled and stall_on()
    if refused is not None or stalled:
        _sample(label, bool(refused), stalled, account)


def _sample(label: str, refused: bool, stalled: bool = False, account: str | None = None) -> None:
    due = ph.stall_due(_state.get(label), _now())
    with _tele_lock:
        e, now = _tele_entry(label), _now()
        tenth = int(now // (window_s() / 10))
        e["q"].append((now, refused, stalled, tenth, account, False))
        if refused:
            e["refused"] += 1
            e["tenths"][tenth] += 1
        bursts = 0
        if stalled:
            e["stalled"] += 1
            e["stall_tenths"][tenth] += 1
        if account is not None:
            e["accts"][account] += 1
            if stalled:
                e["stall_accts"][account] += 1
        w = _stats(e, now)
        herd = _herd(now) if stalled else 0
        if stalled:
            in_herd = herd >= ph.STALL_HERD
            if in_herd:
                e["q"][-1] = (now, refused, stalled, tenth, account, True)
            _burst(e, label, now, account, in_herd)
        sw = _since_herd(e, w) if due and ph.stall_trips(w) else None
        free = _ripe_bursts(e, now, w) if due else None
        if not stalled and (sw is not None or free):
            herd = _herd(now)
        if stalled and herd >= ph.STALL_HERD:
            for o in _tele.values():
                if _stats(o, now).stalled >= ph.STALL_HERD_EACH:
                    o["herd_at"] = now
    trip = sw is not None and ph.stall_trips(sw, len(_bound(label)) if sw.stall_accounts < 2 else 0)
    if not trip and free:
        n = len({a for _, a in free})
        if ph.burst_trips([t for t, _ in free], now, w.calls, n, max(w.accounts, len(_bound(label)) if n < 2 else 0)):
            trip, bursts = True, len(free)
    stall_n = sw.stalled if sw is not None and not bursts else (w.stalled or bursts)
    if refused and ph.flap_trips(w, flap_bad_pct()):
        _step(label, lambda: ph.FlapBad(_now(), label in _watchers, w.pct, w.calls))
    elif trip and (stalled or herd < ph.STALL_HERD):
        _step(label, lambda: ph.FlapBad(_now(), label in _watchers, w.pct, w.calls, stall_n, herd, bursts))


def _burst(e: dict[str, Any], label: str, now: float, account: str | None, in_herd: bool) -> None:
    rs = _recent_stalls
    rs.append((now, label))
    while rs and now - rs[0][0] >= ph.STALL_BURST_WINDOW_S + ph.STALL_BURST_GAP_S:
        rs.popleft()
    last, e["last_stall"] = e["last_stall"], now
    if not in_herd and (last is None or now - last >= ph.STALL_BURST_GAP_S):
        e["bursts"].append((now, account))


# A burst is judged only once STALL_BURST_GAP_S old, so stalls other proxies log just after it can still make it a herd.
def _ripe_bursts(e: dict[str, Any], now: float, w: ph.WindowStats) -> list[tuple[float, str | None]] | None:
    b = e["bursts"]
    cutoff = e.get("herd_at", float("-inf"))
    while b and (b[0][0] <= cutoff or now - b[0][0] >= ph.STALL_BURST_WINDOW_S):
        b.popleft()
    if len(b) < ph.STALL_BURSTS or w.calls < ph.FLAP_MIN_CALLS or now - e["burst_checked"] < BURST_CHECK_EVERY_S:
        return None
    e["burst_checked"] = now
    ripe = [(t, a) for t, a in b if now - t >= ph.STALL_BURST_GAP_S]
    keep = set(ph.herd_free([t for t, _ in ripe], _recent_stalls))
    free = [(t, a) for t, a in ripe if t in keep]
    return free if len(free) >= ph.STALL_BURSTS else None


def _since_herd(e: dict[str, Any], w: ph.WindowStats) -> ph.WindowStats:
    at = e.get("herd_at", float("-inf"))
    st = [x for x in e["q"] if x[2] and x[0] > at and not x[5]]
    return ph.WindowStats(w.calls, w.refused, w.spread, len(st), len({x[3] for x in st}), w.accounts,
                          len({x[4] for x in st if x[4] is not None}))


def _bound(label: str) -> list[str]:
    p = proxies.get_by_label(label)
    off = account_health.write_gate_snapshot()
    return [x for x in proxies._ids_on(p) if x not in off] if p else []


def refusals(label: str) -> dict[str, Any]:
    w = _window(label)
    return {"window_s": window_s(), "refused": w.refused, "calls": w.calls, "pct": w.pct}


def _herd(now: float) -> int:
    return sum(_stats(o, now).stalled >= ph.STALL_HERD_EACH for o in _tele.values())


def _held(label: str) -> tuple[bool, int]:
    st = _state.get(label)
    with _tele_lock:
        now = _now()
        w = _stats(_tele.get(label), now)
        herd = _herd(now)
    return (stall_on() and ph.stall_holds(st, now, herd)) or ph.flap_holds(w, flap_bad_pct()), herd


def still_flapping(label: str) -> bool:
    return _held(label)[0]


def herd_guarded(label: str) -> bool:
    return ph.flap_guards(_window(label), flap_bad_pct())


def confirm_gap_s() -> float:
    return CONFIRM_GAP_S * recheck_s() / RECHECK_S


def record(label: str | None, ok: bool, error: str | None = None) -> None:
    if not label:
        return
    st = _state.get(label)
    if ok and (st is None or (st["errors"] == 0 and not st["down"])):
        return
    _step(label, lambda: ph.CallOk(_now(), still_flapping(label)) if ok else ph.CallErr(_now(), error, label in _watchers))


def _step(label: str, event: Callable[[], ph.Event]) -> ph.Next:
    with _lock:
        st, effects, nxt = ph.decide(_state.get(label), event())
        if st is None:
            _state.pop(label, None)
        else:
            _state[label] = st
        rest = []
        for e in effects:
            if isinstance(e, ph.Watch):
                _watchers.add(label)
            elif isinstance(e, ph.Unwatch):
                _watchers.discard(label)
            else:
                rest.append(e)
    if ph.Watch() in effects:
        _spawn(lambda: _watch(label), f"proxy-watch-{label}")
    for e in rest:
        if isinstance(e, ph.Log):
            log.log(e.level, e.msg, label, *e.args)
        elif isinstance(e, ph.Announce):
            _announce(label, e.down)
        elif isinstance(e, ph.Failover):
            _failover(label)
        else:
            raise TypeError(f"unknown proxy health effect {e!r}")
    return nxt


def last_geo(p: dict[str, Any]) -> str | None:
    with _lock:
        return ((_state.get(p.get("label") or "") or {}).get("trace") or {}).get("geo")


TTFB_FRESH_S = 6 * 3600.0


def _fresh_ms(ms: Any, at: float | None) -> float | None:
    if not isinstance(ms, (int, float)) or at is None or _now() - at > TTFB_FRESH_S:
        return None
    return ms


def fresh_ttfb(p: dict[str, Any]) -> float | None:
    with _lock:
        st = _state.get(p.get("label") or "") or {}
        probe, at, small, small_at = st.get("probe") or {}, st.get("probed_at"), st.get("small_ms"), st.get("small_at")
    ttfb = _fresh_ms(probe.get("ttfb_ms"), at) if probe.get("ok") else None
    return ttfb if ttfb is not None else _fresh_ms(small, small_at)


def note_speed(label: str, result: dict[str, Any]) -> None:
    ms = result.get("small_ms")
    if result.get("error") or not isinstance(ms, (int, float)):
        return
    with _lock:
        st = _state.setdefault(label, ph.blank())
        st["small_ms"], st["small_at"] = ms, _now()


def verify_pick(p: dict[str, Any], timeout_s: int = 15, region: bool = True) -> bool:
    label = p.get("label") or ""
    result = proxy_probe.probe_of(p, timeout_s=timeout_s)
    if label:
        record_probe(label, result)
        if region and result.get("ok") and last_geo(p) is None:
            note_trace(label, proxy_probe.probe(p, timeout_s=timeout_s))
    return bool(result.get("ok"))


def failover_due(label: str) -> bool:
    with _lock:
        return ph.failover_due(_state.get(label))


def _due_labels() -> set[str]:
    with _lock:
        return {label for label, state in _state.items() if ph.failover_due(state)}


def _herd_vetoed(label: str | None) -> bool:
    st = _state.get(label) if label else None
    if not (stall_on() and st and st.get("stall_trip")):
        return False
    with _tele_lock:
        return _herd(_now()) >= ph.STALL_HERD


def _failover_held(label: str) -> bool:
    if not _herd_vetoed(label):
        return False
    log.warning("proxy %s: proxies started stalling together while picking targets (OnlyFans or our side); "
                "not moving", label)
    return True


def _stall_held() -> set[str]:
    with _lock:
        tripped = {label: st for label, st in _state.items() if st.get("down") and st.get("stall_trip")}
    if not (tripped and stall_on()):
        return set()
    with _tele_lock:
        now = _now()
        herd = _herd(now)
    return {label for label, st in tripped.items() if ph.stall_holds(st, now, herd)}


ATTACH_PROBE_TIMEOUT_S = 5


def assign_pool(account_id: str, rng: random.Random | None = None) -> tuple[dict[str, Any], bool]:
    reasons = bad_reasons()
    cur = proxies._pool_entry_of(proxies.load(), str(account_id))
    cur_label = cur.get("label") if cur else None
    target, kept = proxies.assign_pool(account_id, bad=unusable_labels(reasons) | excluded_labels(),
                                       dead={lb for lb, why in reasons.items() if why == "down"}, due=_due_labels(),
                                       held=_stall_held(), hold=_herd_vetoed,
                                       geo=last_geo, speed=fresh_ttfb,
                                       verify=lambda p: verify_pick(p, timeout_s=ATTACH_PROBE_TIMEOUT_S, region=False),
                                       rng=rng, deactivated=account_health.write_gate_snapshot(),
                                       braked=held_ids(refusing=_refusing(cur_label)), avoid=avoid_labels())
    if not kept and cur_label:
        note_moves([str(account_id)])
        log.info("proxy assign: moved %s %s -> %s", account_id, cur_label, target.get("label"))
    return target, kept


def record_probe(label: str, result: dict[str, Any]) -> None:
    _keep_probe(label, result)
    record(label, bool(result.get("ok")), result.get("error"))


def note_trace(label: str, result: dict[str, Any]) -> None:
    if not result.get("ok"):
        return
    with _lock:
        st = _state.setdefault(label, ph.blank())
        st["trace"] = {k: result.get(k) for k in ("ip", "geo", "colo")}


def _keep_probe(label: str, result: dict[str, Any], sample: bool = True) -> None:
    with _lock:
        st = _state.setdefault(label, ph.blank())
        st["probe"] = {k: result.get(k) for k in ("ok", "ttfb_ms", "error")}
        st["probed_at"] = _now()
    if sample and (result.get("ok") or result.get("refused")):
        _sample(label, not result.get("ok"))


def _probe(label: str) -> bool | None:
    p = proxies.get_by_label(label)
    if p is None:
        _step(label, ph.Gone)
        with _tele_lock:
            if (_tele.get(label) or {}).get("inflight", 0) <= 0:
                _tele.pop(label, None)
        return None
    result = proxy_probe.probe_of(p)
    _keep_probe(label, result)
    return bool(result.get("ok"))


def _watch(label: str) -> None:
    try:
        _watch_inner(label)
    except Exception:
        log.warning("proxy watcher for %s failed", label, exc_info=True)
        with _lock:
            _watchers.discard(label)


def _confirm_due(label: str) -> ph.Next:
    return _step(label, lambda: ph.ConfirmDue(_now(), confirm_gap_s()))


def _watch_inner(label: str) -> None:
    nxt = _confirm_due(label)
    while nxt is not None:
        if isinstance(nxt, ph.Wait):
            _sleep(nxt.s)
            nxt = _confirm_due(label) if nxt.then is ph.ConfirmDue else _step(label, ph.RecheckDue)
        elif isinstance(nxt, ph.Confirm):
            streak, ok = nxt.streak, _probe(label)
            nxt = None if ok is None else _step(label, lambda: ph.ConfirmResult(_now(), ok, streak))
        elif isinstance(nxt, ph.Recheck):
            ok = _probe(label)
            nxt = None if ok is None else _step(label, lambda: ph.RecheckResult(_now(), ok, *_held(label)))
        elif isinstance(nxt, ph.ArmRecheck):
            nxt = _arm_recheck(label)
        else:
            raise TypeError(f"unknown proxy watcher step {nxt!r}")


def _arm_recheck(label: str) -> ph.Next:
    return _step(label, lambda: ph.RecheckWait(_now(), recheck_s()))


def _failover(label: str) -> list[str]:
    reasons = bad_reasons()
    p = proxies.get_by_label(label)
    custom = p is not None and not proxies.is_pool(p)
    if custom and reasons.get(label) != "down":
        return []
    held = held_ids(dead=reasons.get(label) == "down", refusing=_refusing(label))
    deactivated = account_health.write_gate_snapshot()
    stay = [aid for aid in (proxies._ids_on(p) if p else []) if aid in held and aid not in deactivated]
    with _tele_lock:
        if e := _tele.get(label):
            e["bursts"].clear()
    if stay:
        log.warning("proxy %s: %d Creator(s) stay, moved too recently: %s", label, len(stay), stay)
    unusable, excluded = unusable_labels(reasons), excluded_labels()
    failed: set[str] = set()

    def verify(p: dict[str, Any], **kw: Any) -> bool:
        ok = verify_pick(p, **kw)
        if not ok:
            failed.add(p.get("label") or "")
        return ok

    def hold() -> bool:
        return (custom and bad_reasons().get(label) != "down") or _failover_held(label)

    def attempt(bad: set[str], avoid: frozenset[str]) -> dict[str, str] | None:
        return proxies.failover_pool(label, bad=bad, geo=last_geo, verify=verify, deactivated=deactivated,
                                     braked=held, avoid=avoid, hold=hold, speed=fresh_ttfb)
    moved = attempt(unusable | excluded, avoid_labels())
    foreign = proxy_holds.foreign_labels() if custom else frozenset()
    if moved == {} and excluded - foreign - (unusable := unusable_labels(bad_reasons())):
        log.warning("proxy %s: no target outside excluded labels, retrying with them avoided", label)
        moved = attempt(unusable | failed | foreign, avoid_labels() | excluded)
    if moved is None:
        return []
    ids = list(moved)
    note_moves([aid for aid in ids if aid not in deactivated])
    _step(label, lambda: ph.FailedOver(_now(), tuple(moved.items())))
    _publish_switched(ids)
    return ids


def forget(label: str) -> None:
    with _lock:
        _state.pop(label, None)
    with _tele_lock:
        if (_tele.get(label) or {}).get("inflight", 0) <= 0:
            _tele.pop(label, None)


def snapshot(label: str) -> dict[str, Any]:
    with _lock:
        st = dict(_state.get(label) or {})
    st.setdefault("down", False)
    st.setdefault("errors", 0)
    st.pop("first_error_at", None)
    st.pop("streak", None)
    if not st.get("bad_reason"):
        st.pop("bad_reason", None)
    st["refusals"] = refusals(label)
    with _tele_lock:
        e = _tele.get(label) or {}
        st["inflight"], st["inflight_peak"] = e.get("inflight", 0), e.get("inflight_peak", 0)
    if st["down"]:
        st["state"] = "rechecking" if st.pop("rechecking", False) else "bad"
    else:
        st.pop("rechecking", None)
        st["state"] = "suspect" if st["errors"] else "healthy"
    return st


def down_labels() -> set[str]:
    return set(bad_reasons())


def bad_reasons() -> dict[str, str]:
    with _lock:
        return {label: st["bad_reason"] for label, st in _state.items() if st["down"]}


def unusable_labels(reasons: dict[str, str]) -> set[str]:
    with _tele_lock:
        seen = list(_tele)
    return set(reasons) | {lb for lb in seen if herd_guarded(lb)}


def _announce(label: str, down: bool) -> None:
    try:
        p = proxies.get_by_label(label)
    except Exception:
        log.warning("proxy health announce failed for %s", label, exc_info=True)
        return
    _publish_switched(proxies._ids_on(p) if p else [], down=down)


def _publish_switched(account_ids: list[str], **fields: Any) -> None:
    try:
        import events
        for aid in account_ids:
            events.publish_state("proxy_switched", account_id=aid, proxied=True, **fields)
    except Exception:
        log.warning("proxy health announce failed for %s", account_ids, exc_info=True)


def probe_targets() -> list[dict[str, Any]]:
    return [p for p in proxies.list_proxies()
            if p.get("label") and (not proxies.is_pool(p) or proxies._ids_on(p))]


PROBE_TIMEOUT_S = 15
PROBE_PASS_CAP_S = 120.0
PROBE_WORKERS = 4


def _background_probe(p: dict[str, Any], deadline: float) -> dict[str, Any]:
    if deadline - time.monotonic() < PROBE_TIMEOUT_S:
        return {"error": "cap"}
    res = proxy_probe.probe_of(p, timeout_s=PROBE_TIMEOUT_S)
    if res.get("ok") and last_geo(p) is None and deadline - time.monotonic() >= PROBE_TIMEOUT_S:
        res = {**res, "trace": proxy_probe.probe(p, timeout_s=PROBE_TIMEOUT_S)}
    return res


def _record_background(sent: dict[str, Any], res: dict[str, Any]) -> bool:
    label = sent["label"]
    cur = proxies.get_by_label(label)
    if cur is None or proxies.proxy_url(cur) != proxies.proxy_url(sent):
        return False
    _keep_probe(label, res, sample=False)
    if res.get("trace"):
        note_trace(label, res["trace"])
    if res.get("ok") or proxies._ids_on(cur):
        record(label, bool(res.get("ok")), res.get("error"))
    else:
        _step(label, lambda: ph.IdleErr(_now(), res.get("error")))
    return True


def probe_all() -> int:
    targets = probe_targets()
    with _lock:
        targets.sort(key=lambda p: (_state.get(p["label"]) or {}).get("probed_at") or float("-inf"))
    results = speed_probe.probe_many(targets, _background_probe, workers=PROBE_WORKERS, cap_s=PROBE_PASS_CAP_S)
    return sum(res.get("error") != "cap" and _record_background(p, res) for p, res in zip(targets, results))


REBALANCE_INTERVAL_ENV = "PROXY_REBALANCE_INTERVAL_S"
REBALANCE_INTERVAL_S = 600.0
REBALANCE_TIERS_ENV = "PROXY_REBALANCE_TIERS"


def rebalance_interval_s() -> float:
    v = env_float(REBALANCE_INTERVAL_ENV, REBALANCE_INTERVAL_S)
    return 0.0 if v <= 0 else max(v, REBALANCE_INTERVAL_S)


def rebalance_tiers() -> tuple[int, ...]:
    raw = (os.environ.get(REBALANCE_TIERS_ENV) or "").strip()
    try:
        return tuple(int(x) for x in raw.split(",") if x.strip()) if raw else (0,)
    except ValueError:
        return (0,)


def _failed_over_since(t: float) -> bool:
    with _lock:
        return any((st.get("failed_over_at") or 0) >= t for st in _state.values())


def rebalance(since: float) -> tuple[str, str, str] | None:
    if _failed_over_since(since):
        return None
    moved = proxies.rebalance_step(bad=unusable_labels(bad_reasons()), due=_due_labels(), geo=last_geo,
                                   verify=verify_pick, deactivated=account_health.write_gate_snapshot(),
                                   tiers=rebalance_tiers(), braked=held_ids(), avoid=avoid_labels() | excluded_labels(),
                                   speed=fresh_ttfb)
    if moved:
        note_moves([moved[0]])
        log.info("proxy rebalance: moved %s %s -> %s", *moved)
    return moved


QUALITY_MARK_ENV = "PROXY_QUALITY_MARK"


def quality_mark_on() -> bool:
    return (os.environ.get(QUALITY_MARK_ENV) or "").strip() != "0"


def marks_live() -> bool:
    return quality_mark_on() and rebalance_interval_s() > 0


def excluded_labels() -> frozenset[str]:
    held = proxy_holds.foreign_labels()
    if not marks_live():
        return held
    return held | {label for label, kind in proxies.quality_marks().items() if kind == "dead"}


def avoid_labels() -> frozenset[str]:
    if not marks_live():
        return recently_bad_labels()
    return recently_bad_labels() | {label for label, kind in proxies.quality_marks().items()
                                    if kind in speed_probe.SOFT_KINDS}


_holds_lock = threading.Lock()


def write_holds(_switched: list[str] | None = None) -> None:
    if proxy_holds.holds_dir() is None:
        return
    with _holds_lock:
        proxy_holds.write(proxies.load())


HOLDS_TICK_S = 600.0


async def _publish_holds() -> None:
    try:
        await asyncio.to_thread(write_holds)
    except Exception:
        log.warning("proxy holds write failed", exc_info=True)


async def _rebalance_pass(since: float) -> float:
    import proxy_quality
    start = _now()
    try:
        await asyncio.to_thread(rebalance, since)
    except Exception:
        log.warning("proxy rebalance pass failed", exc_info=True)
    try:
        await asyncio.to_thread(proxy_quality.speed_pass)
    except Exception:
        log.warning("proxy speed pass failed", exc_info=True)
    return start


async def rebalance_loop() -> None:
    period = rebalance_interval_s()
    holds = proxy_holds.holds_dir() is not None
    if not period and not holds:
        return
    if period:
        log.info("proxy rebalance every %.0fs", period)
    since = _now()
    if not holds:
        while True:
            await asyncio.sleep(period)
            since = await _rebalance_pass(since)
    next_holds = _monotonic()
    next_pass = next_holds + period if period else math.inf
    while True:
        now, wall = _monotonic(), _now()
        if now >= next_holds:
            await _publish_holds()
            while next_holds <= now:
                next_holds += HOLDS_TICK_S
        if now >= next_pass:
            while next_pass <= now:
                next_pass += period
            await _rebalance_pass(since)
            since = wall
        await asyncio.sleep(max(0.0, min(next_holds, next_pass) - _monotonic()))


def interval_s() -> float:
    v = env_float(INTERVAL_ENV, _MIN_INTERVAL_S)
    return 0.0 if v <= 0 else max(v, _MIN_INTERVAL_S)


async def probe_loop() -> None:
    period = interval_s()
    if not period:
        return
    log.info("proxy health probe every %.0fs", period)
    while True:
        await asyncio.sleep(period)
        try:
            n = await asyncio.to_thread(probe_all)
            log.info("proxy health: probed %d proxy(ies)", n)
        except Exception:
            log.warning("proxy health probe pass failed", exc_info=True)
