from __future__ import annotations

import asyncio
import collections
import itertools
import logging
import math
import os
import random
import threading
import time
from typing import Any, Callable, NamedTuple

import account_health
import proxies
import proxy_failover
import proxy_group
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
_last_ok: dict[str, float] = {}
# Taken after _lock, never around it.
_tele_lock = threading.Lock()
_tele: dict[str, dict[str, Any]] = {}
_recent_stalls: collections.deque[tuple[float, str]] = collections.deque()
BURST_CHECK_EVERY_S = 5.0
# Claimed before the watcher thread starts, released in the lock section of its last step: one watcher per label.
_watchers: dict[str, int] = {}
_gens = itertools.count(1)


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
    if (mk := _tally(label, refused, stalled, account)) is not None:
        _step(label, mk)


def _tally(label: str, refused: bool, stalled: bool = False,
           account: str | None = None) -> Callable[[], ph.Event] | None:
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
        return lambda: ph.FlapBad(_now(), label in _watchers, w.pct, w.calls)
    if trip and (stalled or herd < ph.STALL_HERD):
        return lambda: ph.FlapBad(_now(), label in _watchers, w.pct, w.calls, stall_n, herd, bursts)
    return None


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
    return [x for x in proxies.ids_on(p) if x not in off] if p else []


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


def _quiet(st: ph.State) -> bool:
    return st is None or (st["errors"] == 0 and not st["down"])


def record(label: str | None, ok: bool, error: str | None = None) -> None:
    if label and ok:
        _last_ok[label] = _now()
    if label and not (ok and _quiet(_state.get(label))):
        _step(label, lambda: _call_event(label, ok, error))


def clean_live(label: str | None, within_s: float, now: float | None = None) -> bool:
    if not label or within_s <= 0:
        return False
    t = _now() if now is None else now
    ok_at = _last_ok.get(label)
    if ok_at is None or t - ok_at < 0 or t - ok_at >= within_s:
        return False
    with _lock:
        st = _state.get(label)
        if st is not None and (st.get("down") or st.get("errors") or st.get("bad_reason")):
            return False
    with _tele_lock:
        w = _stats(_tele.get(label), t)
    return w.refused == 0 and w.stalled == 0


def _call_event(label: str, ok: bool, error: str | None) -> ph.Event | None:
    if ok and _quiet(_state.get(label)):
        return None
    return ph.CallOk(_now(), still_flapping(label)) if ok else ph.CallErr(_now(), error, label in _watchers)


def _decide(label: str, ev: ph.Event | None) -> tuple[list[ph.Effect], ph.Next]:
    if ev is None:
        return [], None
    st, effects, nxt = ph.decide(_state.get(label), ev)
    if st is None:
        _state.pop(label, None)
    else:
        _state[label] = st
    for e in effects:
        if isinstance(e, ph.Watch):
            _watchers[label] = next(_gens)
        elif isinstance(e, ph.Unwatch):
            _watchers.pop(label, None)
    return [_Spawn(_watchers[label]) if isinstance(e, ph.Watch) else e for e in effects], nxt


class _Spawn(NamedTuple):
    gen: int


def _step(label: str, event: Callable[[], ph.Event | None], gen: int | None = None) -> ph.Next:
    with _lock:
        if gen is not None and _watchers.get(label) != gen:
            return None
        effects, nxt = _decide(label, event())
    return _run(label, effects, nxt)


def _step_if_listed(sent: dict[str, Any], event: Callable[[dict[str, Any]], ph.Event | None] = lambda _cur: None,
                    probe: dict[str, Any] | None = None, trace: dict[str, Any] | None = None,
                    since: float | None = None, sample: bool | None = None,
                    gen: int | None = None) -> tuple[bool, ph.Next]:
    label, pre = sent["label"], ([], None)
    with _lock:
        cur = proxies.get_by_label(label)
        if gen is not None and _watchers.get(label) != gen:
            return False, None
        if cur is None:
            effects, nxt = _decide(label, ph.Gone())
        elif not proxies.same_endpoint(cur, sent) or (since is not None and _changed_since(label, since)):
            if gen is not None:
                _watchers.pop(label, None)
            return False, None
        else:
            if probe is not None:
                _store_probe(label, probe)
            if trace and trace.get("ok"):
                _store_trace(label, trace)
            if sample is not None and (mk := _tally(label, sample)) is not None:
                pre = _decide(label, mk())
            effects, nxt = _decide(label, event(cur))
    if cur is None:
        _drop_tele(label)
    _run(label, *pre, sent)
    return cur is not None, _run(label, effects, nxt, sent)


def _run(label: str, effects: list[ph.Effect], nxt: ph.Next, sent: dict[str, Any] | None = None) -> ph.Next:
    for e in effects:
        if isinstance(e, _Spawn):
            _spawn(lambda g=e.gen: _watch(label, g), f"proxy-watch-{label}")
    for e in effects:
        if isinstance(e, (_Spawn, ph.Unwatch)):
            continue
        if isinstance(e, ph.Log):
            log.log(e.level, e.msg, label, *e.args)
        elif isinstance(e, ph.Announce):
            _announce(label, e.down)
        elif isinstance(e, ph.Failover):
            _failover(label, sent)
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


def note_speed(p: dict[str, Any], result: dict[str, Any]) -> None:
    ms = result.get("small_ms")
    if result.get("error") or not isinstance(ms, (int, float)):
        return
    with _lock:
        if proxies.same_endpoint(proxies.get_by_label(p["label"]), p):
            st = _state.setdefault(p["label"], ph.blank())
            st["small_ms"], st["small_at"] = ms, _now()


def verify_pick(p: dict[str, Any], timeout_s: int = 15, region: bool = True) -> bool:
    label = p.get("label") or ""
    result = proxy_probe.probe_of(p, timeout_s=timeout_s)
    ok = bool(result.get("ok"))
    if label:
        _keep_probe(p, result, lambda _cur: _call_event(label, ok, result.get("error")))
        if region and ok and last_geo(p) is None:
            _step_if_listed(p, trace=proxy_probe.probe(p, timeout_s=timeout_s))
    return ok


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


def park_pool(account_id: str, rng: random.Random | None = None, *,
              keep_custom: bool = True) -> tuple[dict[str, Any] | None, bool]:
    marks = proxies.quality_marks() if marks_live() else {}
    target, kept = proxies.park_pool(account_id, slow={lb for lb, kind in marks.items() if kind == "slow"},
                                     bad=unusable_labels(bad_reasons()), foreign=proxy_holds.foreign_labels(),
                                     keep_custom=keep_custom, rng=rng)
    if not kept:
        log.info("proxy park: deactivated %s -> %s", account_id, target.get("label") if target else "none")
    return target, kept


def _pool_or_direct(account_id: str) -> proxies.Proxy | proxies.Direct | None:
    import accounts
    if not proxies.pool_entries():
        return None
    session = accounts.latest_session_path(account_id)
    route = proxies.egress(proxies.registry(), account_id, session.name if session else None)
    if isinstance(route, proxies.Direct) or (isinstance(route, proxies.Proxy) and proxies.is_pool(route.entry)):
        return route
    return None


def park_deactivated(account_id: str) -> None:
    if _pool_or_direct(account_id) is not None:
        park_pool(account_id)


def unpark(account_id: str) -> None:
    route = _pool_or_direct(account_id)
    if isinstance(route, proxies.Direct) or (route is not None and route.entry.get("quality") == "slow"):
        assign_pool(account_id, leave=True)


def assign_pool(account_id: str, rng: random.Random | None = None, *,
                leave: bool = False) -> tuple[dict[str, Any] | None, bool]:
    if not leave and str(account_id) in account_health.write_gate_snapshot():
        return park_pool(account_id, rng, keep_custom=False)
    reasons = bad_reasons()
    cur = proxies._pool_entry_of(proxies.load(), str(account_id))
    cur_label = cur.get("label") if cur else None
    due = _due_labels() | ({cur_label} if leave and cur_label else set())
    target, kept = proxies.assign_pool(account_id, bad=unusable_labels(reasons) | excluded_labels(),
                                       dead={lb for lb, why in reasons.items() if why == "down"}, due=due,
                                       held=_stall_held(), hold=_herd_vetoed,
                                       geo=last_geo, speed=fresh_ttfb,
                                       verify=lambda p: verify_pick(p, timeout_s=ATTACH_PROBE_TIMEOUT_S, region=False),
                                       rng=rng, deactivated=account_health.write_gate_snapshot(),
                                       braked=held_ids(refusing=_refusing(cur_label)), avoid=avoid_labels())
    if not kept and cur_label:
        note_moves([str(account_id)])
        log.info("proxy assign: moved %s %s -> %s", account_id, cur_label, target.get("label"))
    return target, kept


def _first_picks(platform: str) -> list[dict[str, Any]]:
    skip = unusable_labels(bad_reasons()) | excluded_labels()
    return [p for p in proxies.unbound_pool(platform) if p.get("label") not in skip]


def first_pick(platform: str, rng: random.Random | None = None) -> dict[str, Any] | None:
    return proxies.pick_answering(_first_picks(platform), proxies.load(), "", rng or random, like=None, geo=last_geo,
                                  verify=lambda _p: True, checked={}, avoid=avoid_labels(), speed=fresh_ttfb,
                                  deactivated=account_health.write_gate_snapshot())


def first_pick_free(platform: str, label: str) -> bool:
    return bool(label) and any(p.get("label") == label for p in _first_picks(platform))


def _store_trace(label: str, result: dict[str, Any]) -> None:
    _state.setdefault(label, ph.blank())["trace"] = {k: result.get(k) for k in ("ip", "geo", "colo")}


def _store_probe(label: str, result: dict[str, Any]) -> None:
    st = _state.setdefault(label, ph.blank())
    st["probe"] = {k: result.get(k) for k in ("ok", "ttfb_ms", "error")}
    st["probed_at"] = _now()


def note_probe(p: dict[str, Any], result: dict[str, Any], trace: dict[str, Any] | None = None) -> bool:
    return _step_if_listed(p, probe=result, trace=trace)[0]


def _keep_probe(p: dict[str, Any], result: dict[str, Any],
                event: Callable[[dict[str, Any]], ph.Event | None] = lambda _cur: None,
                gen: int | None = None) -> ph.Next:
    counted = result.get("ok") or result.get("refused")
    return _step_if_listed(p, event, probe=result, sample=not result.get("ok") if counted else None, gen=gen)[1]


def _probed_step(label: str, event: Callable[[bool], ph.Event], gen: int | None = None) -> ph.Next:
    p = proxies.get_by_label(label)
    if p is None:
        forget(label)
        return None
    result = proxy_probe.probe_of(p)
    return _keep_probe(p, result, lambda _cur: event(bool(result.get("ok"))), gen)


def _watch(label: str, gen: int | None = None) -> None:
    try:
        _watch_inner(label, gen)
    except Exception:
        log.warning("proxy watcher for %s failed", label, exc_info=True)
        with _lock:
            if gen is None or _watchers.get(label) == gen:
                _watchers.pop(label, None)


def _confirm_due(label: str, gen: int | None = None) -> ph.Next:
    return _step(label, lambda: ph.ConfirmDue(_now(), confirm_gap_s()), gen)


def _arm_recheck(label: str, gen: int | None = None) -> ph.Next:
    return _step(label, lambda: ph.RecheckWait(_now(), recheck_s()), gen)


def _watch_inner(label: str, gen: int | None = None) -> None:
    nxt = _confirm_due(label, gen)
    while nxt is not None:
        if isinstance(nxt, ph.Wait):
            _sleep(nxt.s)
            nxt = _confirm_due(label, gen) if nxt.then is ph.ConfirmDue else _step(label, ph.RecheckDue, gen)
        elif isinstance(nxt, ph.Confirm):
            streak = nxt.streak
            nxt = _probed_step(label, lambda ok: ph.ConfirmResult(_now(), ok, streak), gen)
        elif isinstance(nxt, ph.Recheck):
            nxt = _probed_step(label, lambda ok: ph.RecheckResult(_now(), ok, *_held(label)), gen)
        elif isinstance(nxt, ph.ArmRecheck):
            nxt = _arm_recheck(label, gen)
        else:
            raise TypeError(f"unknown proxy watcher step {nxt!r}")


class _Policy(NamedTuple):
    ready: Callable[[str], bool]
    never: Callable[[], frozenset[str]]


def _custom_ready(label: str) -> bool:
    with _lock:
        return ph.custom_failover_ready(_state.get(label))


def _policy(p: dict[str, Any] | None) -> _Policy:
    if p is None or proxies.is_pool(p):
        return _Policy(lambda _label: True, frozenset)
    return _Policy(_custom_ready, proxy_holds.foreign_labels)


FAILOVER_DEADLINE_S = 120.0


def _failover(label: str, sent: dict[str, Any] | None = None) -> list[str]:
    reasons = bad_reasons()
    p = proxies.get_by_label(label)
    policy = _policy(p)
    if not policy.ready(label):
        return []
    held = held_ids(dead=reasons.get(label) == "down", refusing=_refusing(label))
    deactivated = account_health.write_gate_snapshot()
    stay = [aid for aid in (proxies.ids_on(p) if p else []) if aid in held and aid not in deactivated]
    braked = frozenset(held) | deactivated
    with _tele_lock:
        if e := _tele.get(label):
            e["bursts"].clear()
    if stay:
        log.warning("proxy %s: %d Creator(s) stay, moved too recently: %s", label, len(stay), stay)
    unusable, excluded = unusable_labels(reasons), excluded_labels()
    failed: set[str] = set()
    deadline = _monotonic() + FAILOVER_DEADLINE_S

    def verify(p: dict[str, Any], **kw: Any) -> bool:
        if _monotonic() >= deadline:
            return False
        ok = verify_pick(p, **kw)
        if not ok:
            failed.add(p.get("label") or "")
        return ok

    for aid in deactivated.intersection(proxies.ids_on(p) if p else []):
        park_pool(aid)

    def hold() -> bool:
        return not policy.ready(label) or _failover_held(label)

    def attempt(bad: set[str], avoid: frozenset[str]) -> dict[str, str] | None:
        return proxy_failover.failover_pool(label, bad=bad, geo=last_geo, verify=verify, deactivated=deactivated,
                                            braked=braked, avoid=avoid, hold=hold, speed=fresh_ttfb, sent=sent)
    moved = attempt(unusable | excluded, avoid_labels())
    never = policy.never()
    own = {q.get("label") for q in proxy_group.failover_group(proxies.load(), p)} if p else set()
    if moved == {} and (excluded & own) - never - (unusable := unusable_labels(bad_reasons())):
        log.warning("proxy %s: no target outside excluded labels, retrying with them avoided", label)
        moved = attempt(unusable | failed | never, avoid_labels() | excluded)
    if moved is None:
        return []
    ids = list(moved)
    note_moves([aid for aid in ids if aid not in deactivated])
    if p:
        _step_if_listed(p, lambda _cur: ph.FailedOver(_now(), tuple(moved.items())))
    _publish_switched(ids)
    return ids


def _drop_tele(label: str) -> None:
    with _tele_lock:
        if (_tele.get(label) or {}).get("inflight", 0) <= 0:
            _tele.pop(label, None)


def forget(label: str) -> None:
    import proxy_quality
    _last_ok.pop(label, None)
    _step(label, ph.Gone)
    _drop_tele(label)
    proxy_quality.forget(label)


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
    _publish_switched(proxies.ids_on(p) if p else [], down=down)


def _publish_switched(account_ids: list[str], **fields: Any) -> None:
    try:
        import events
        for aid in account_ids:
            events.publish_state("proxy_switched", account_id=aid, proxied=True, **fields)
    except Exception:
        log.warning("proxy health announce failed for %s", account_ids, exc_info=True)


def probe_targets() -> list[dict[str, Any]]:
    import proxy_quality
    live_s = interval_s() or float(_MIN_INTERVAL_S)
    skip_s, now = proxy_quality.clean_live_skip_s(), _now()
    out: list[dict[str, Any]] = []
    for p in proxies.list_proxies():
        label = p.get("label")
        if not label or (proxies.is_pool(p) and not proxies.ids_on(p)):
            continue
        with _lock:
            probed = (_state.get(label) or {}).get("probed_at")
        if (probed is not None and 0 <= now - probed < skip_s and proxies.ids_on(p) and last_geo(p) is not None
                and clean_live(label, live_s, now)):
            continue
        out.append(p)
    return out


PROBE_TIMEOUT_S = 15
PROBE_PASS_CAP_S = 120.0
PROBE_WORKERS = 4


def _background_probe(p: dict[str, Any], deadline: float) -> dict[str, Any]:
    if deadline - time.monotonic() < PROBE_TIMEOUT_S:
        return {"error": "cap"}
    started = _now()
    res = proxy_probe.probe_of(p, timeout_s=PROBE_TIMEOUT_S)
    if res.get("ok") and last_geo(p) is None and deadline - time.monotonic() >= PROBE_TIMEOUT_S:
        res = {**res, "trace": proxy_probe.probe(p, timeout_s=PROBE_TIMEOUT_S)}
    return {**res, "started": started}


def _changed_since(label: str, t: float) -> bool:
    st = _state.get(label) or {}
    return max(st.get(k) or float("-inf") for k in ("bad_since", "recovered_at", "probed_at", "last_error_at")) > t


def _record_background(sent: dict[str, Any], res: dict[str, Any]) -> bool:
    label = sent["label"]

    def event(cur: dict[str, Any]) -> ph.Event | None:
        if res.get("ok") or proxies.ids_on(cur):
            return _call_event(label, bool(res.get("ok")), res.get("error"))
        return ph.IdleErr(_now(), res.get("error"))
    return _step_if_listed(sent, event, probe=res, trace=res.get("trace"), since=res["started"])[0]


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
    pool = {p.get("label") for p in proxies.pool_entries()}
    with _lock:
        return any((st.get("failed_over_at") or 0) >= t for label, st in _state.items() if label in pool)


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
