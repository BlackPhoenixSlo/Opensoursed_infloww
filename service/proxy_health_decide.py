# A watcher step with nothing of its own left goes through _resume, the only place Unwatch is emitted: no proxy is left bad or at DOWN_AFTER with nobody watching; except a proxy nobody is on (IdleErr): bad and unwatched until its next call event starts a watcher.
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Sequence, Union

DOWN_AFTER = 3
FAILOVER_AFTER_RECHECKS = 1
RECHECK_MAX_S = 600.0  # the recheck's doubling stops here (6 probes an hour for a proxy that stays dead)
FLAP_MIN_CALLS = 10
FLAP_BUCKETS = 4  # refusals must land in this many tenths of the window (>60 s apart at the 300 s default, past prod's longest blip, 32 s), else a blip; a short full outage sits in a few and the confirm path owns it
STALL_MIN = 3
STALL_BUCKETS = 3
STALL_HERD = 3  # this many proxies each with STALL_HERD_EACH stalls at once is OnlyFans or our host, not one proxy: nobody moves
STALL_HERD_EACH = 2
STALL_MOVE_GAP_S = 1200.0
STALL_BURST_GAP_S = 60.0
STALL_BURSTS = 3
STALL_BURST_WINDOW_S = 1800.0  # AE 2026-12 (measured): a bad proxy stalled once every 5-20 min, never 3 in one 5-min window

MOVE_COOLDOWN_S = 1200.0
MOVES_PER_HOUR = 2
MOVES_PER_DAY = 6
HOUR_S = 3600.0
DAY_S = 24 * HOUR_S
AVOID_RECENT_BAD_S = 6 * HOUR_S

State = Optional[dict[str, Any]]


def move_held(times: Sequence[float], now: float, *, cooldown: float, per_hour: int, per_day: int,
              dead: bool, refusing: bool = False) -> bool:
    recent = [t for t in times if now - t < DAY_S]
    hour = sum(now - t < HOUR_S for t in recent)
    if refusing:
        per_hour = per_hour + 1 if per_hour else 0
        if not hour:
            per_day *= 2
    if per_day and len(recent) >= per_day:
        return True
    if per_hour and hour >= per_hour:
        return True
    # A confirmed-dead proxy serves nothing, so only the caps hold its Creators there.
    return not (dead or refusing) and cooldown > 0 and bool(recent) and now - max(recent) < cooldown


@dataclass(frozen=True)
class WindowStats:
    calls: int
    refused: int
    spread: int
    stalled: int = 0
    stall_spread: int = 0
    accounts: int = 0
    stall_accounts: int = 0

    @property
    def pct(self) -> float:
        return round(100.0 * self.refused / self.calls, 1) if self.calls else 0.0


def flap_trips(w: WindowStats, knob: float) -> bool:
    return flap_guards(w, knob) and w.refused * 100.0 >= knob * w.calls


# Hysteresis with no recency rule: a flap-bad proxy returns only once its window drains, so a burst minutes ago cannot read clean and re-trip on the next refusal (each trip is a move).
def flap_holds(w: WindowStats, knob: float) -> bool:
    return bool(knob) and w.calls >= FLAP_MIN_CALLS and w.refused * 200.0 >= knob * w.calls


def flap_guards(w: WindowStats, knob: float) -> bool:
    # Herd guard: one blip (<= 2 tenths) never holds a clean proxy out of rotation for the whole window.
    return flap_holds(w, knob) and w.spread >= FLAP_BUCKETS


def stall_accounts_enough(stalling: int, total: int) -> bool:
    return stalling >= min(2, total)


# Stalls from one Creator on a shared proxy can be that Creator's OnlyFans side, so a proxy with two Creators bound (or calling) needs two stalling.
def stall_trips(w: WindowStats, bound: int = 0) -> bool:
    return (w.calls >= FLAP_MIN_CALLS and w.stalled >= STALL_MIN and w.stall_spread >= STALL_BUCKETS
            and stall_accounts_enough(w.stall_accounts, max(bound, w.accounts)))


def burst_trips(bursts: Sequence[float], now: float, calls: int, stall_accounts: int = 0, accounts: int = 0) -> bool:
    return (calls >= FLAP_MIN_CALLS and sum(now - t < STALL_BURST_WINDOW_S for t in bursts) >= STALL_BURSTS
            and stall_accounts_enough(stall_accounts, accounts))


def herd_free(bursts: Sequence[float], stalls: Sequence[tuple[float, str]]) -> list[float]:
    return [t for t in bursts
            if len({lb for s, lb in stalls if abs(s - t) < STALL_BURST_GAP_S}) < STALL_HERD]


# A stall trip stays down for its re-trip gap, so it reaches its failover and is never a placement target while the cap would stop a re-trip; a herd releases it.
def stall_holds(st: State, now: float, herd: int) -> bool:
    at = (st or {}).get("stall_at")
    return bool((st or {}).get("stall_trip")) and at is not None and now - at < STALL_MOVE_GAP_S and herd < STALL_HERD


def stall_due(st: State, now: float) -> bool:
    at = (st or {}).get("stall_at")
    return not (st or {}).get("down") and (at is None or now - at >= STALL_MOVE_GAP_S)


@dataclass(frozen=True)
class CallOk:
    now: float
    flapping: bool


@dataclass(frozen=True)
class FlapBad:
    now: float
    watching: bool
    pct: float
    calls: int
    stalled: int = 0
    herd: int = 0
    bursts: int = 0


@dataclass(frozen=True)
class CallErr:
    now: float
    error: Optional[str]
    watching: bool


@dataclass(frozen=True)
class IdleErr:
    now: float
    error: Optional[str]


@dataclass(frozen=True)
class ConfirmDue:
    now: float
    gap: float


@dataclass(frozen=True)
class ConfirmResult:
    now: float
    ok: bool
    streak: int


@dataclass(frozen=True)
class RecheckWait:
    now: float
    base: float


@dataclass(frozen=True)
class RecheckDue:
    pass


@dataclass(frozen=True)
class RecheckResult:
    now: float
    ok: bool
    flapping: bool
    herd: int = 0


@dataclass(frozen=True)
class Gone:
    pass


@dataclass(frozen=True)
class FailedOver:
    now: float
    moved: tuple[tuple[str, str], ...]


Event = Union[CallOk, FlapBad, CallErr, IdleErr, ConfirmDue, ConfirmResult, RecheckWait, RecheckDue, RecheckResult,
              Gone, FailedOver]


@dataclass(frozen=True)
class Watch:
    pass


@dataclass(frozen=True)
class Unwatch:
    pass


@dataclass(frozen=True)
class Announce:
    down: bool


@dataclass(frozen=True)
class Failover:
    pass


@dataclass(frozen=True)
class Log:
    level: int
    msg: str
    args: tuple = ()


Effect = Union[Watch, Unwatch, Announce, Failover, Log]


@dataclass(frozen=True)
class Wait:
    s: float
    then: type


@dataclass(frozen=True)
class Confirm:
    streak: int


@dataclass(frozen=True)
class Recheck:
    pass


@dataclass(frozen=True)
class ArmRecheck:
    pass


Next = Optional[Union[Wait, Confirm, Recheck, ArmRecheck]]


def blank() -> dict[str, Any]:
    return {"errors": 0, "first_error_at": None, "streak": 0, "down": False, "bad_reason": None, "last_error": None,
            "last_error_at": None}


_UP = {"errors": 0, "first_error_at": None, "down": False, "bad_reason": None, "rechecks_failed": 0,
       "next_recheck_at": None, "rechecking": False, "stall_trip": False}


def failover_due(st: State) -> bool:
    return bool(st and st["down"] and st.get("rechecks_failed", 0) >= FAILOVER_AFTER_RECHECKS)


def custom_failover_ready(st: State) -> bool:
    if not (st and st["down"]):
        return False
    return st.get("bad_reason") == "down" or (failover_due(st) and (st.get("probe") or {}).get("ok") is False)


def recheck_delay(base: float, failed: int) -> float:
    return base if failed <= 0 else min(base * 2 ** min(failed, 64), RECHECK_MAX_S)


def _resume(st: State) -> tuple[list[Effect], Next]:
    if st is not None and st["down"]:
        return [], ArmRecheck()
    if st is not None and st["errors"] >= DOWN_AFTER:
        return [], Wait(0.0, ConfirmDue)
    return [Unwatch()], None


def decide(st: State, ev: Event) -> tuple[State, list[Effect], Next]:
    if isinstance(ev, CallOk):
        cur = st if st is not None else blank()
        if cur["bad_reason"] == "flapping" and ev.flapping:
            return {**cur, "errors": 0, "first_error_at": None}, [], None
        if cur["down"]:
            return {**cur, **_UP, "recovered_at": ev.now}, [Log(logging.WARNING, "proxy %s is back up"), Announce(False)], None
        return {**cur, **_UP}, [], None

    if isinstance(ev, FlapBad):
        cur = st if st is not None else blank()
        if cur["down"] or cur["errors"] >= DOWN_AFTER:
            return st, [] if ev.watching else [Watch()], None
        nxt = {**cur, "down": True, "bad_reason": "flapping", "bad_since": ev.now, "rechecks_failed": 0,
               "stall_trip": bool(ev.stalled)}
        why = Log(logging.WARNING, "proxy %s is DOWN (refusing %.0f%% of %d calls)", (ev.pct, ev.calls))
        if ev.stalled:
            if ev.herd >= STALL_HERD:
                return st, [Log(logging.WARNING, "proxy %s: %d timeouts/resets in %d calls, but %d proxies stall at "
                                "once (OnlyFans or our side); not marked bad", (ev.stalled, ev.calls, ev.herd))], None
            last = cur.get("stall_at")
            if last is not None and ev.now - last < STALL_MOVE_GAP_S:
                return st, [Log(logging.INFO, "proxy %s: %d timeouts/resets in %d calls within %d min of its last "
                                "stall trip; not marked bad", (ev.stalled, ev.calls, STALL_MOVE_GAP_S // 60))], None
            nxt["stall_at"] = ev.now
            why = Log(logging.WARNING, "proxy %s is DOWN (%d timeouts/resets in %d calls)", (ev.stalled, ev.calls))
            if ev.bursts:
                why = Log(logging.WARNING, "proxy %s is DOWN (%d stall bursts in %d min)",
                          (ev.bursts, STALL_BURST_WINDOW_S // 60))
        return nxt, [why, Announce(True), *([] if ev.watching else [Watch()])], None

    if isinstance(ev, (CallErr, IdleErr)):
        cur = st if st is not None else blank()
        nxt = {**cur, "errors": cur["errors"] + 1, "last_error": (ev.error or "error")[:200],
               "last_error_at": ev.now}
        if not cur["errors"]:
            nxt.update(first_error_at=ev.now, streak=cur["streak"] + 1)
        if isinstance(ev, IdleErr):
            if nxt["errors"] < DOWN_AFTER or nxt["down"]:
                return nxt, [], None
            nxt.update(down=True, bad_reason="down", bad_since=ev.now, rechecks_failed=0)
            return nxt, [Log(logging.WARNING, "proxy %s is DOWN (%d failed background probes, nobody on it)",
                             (DOWN_AFTER,)), Announce(True)], None
        if nxt["errors"] >= DOWN_AFTER and not ev.watching:
            return nxt, [Watch()], None
        return nxt, [], None

    if isinstance(ev, ConfirmDue):
        if not st or st["down"] or st["errors"] < DOWN_AFTER:
            return (st, *_resume(st))
        wait = st["first_error_at"] + ev.gap - ev.now
        return st, [], Confirm(st["streak"]) if wait <= 0 else Wait(wait, ConfirmDue)

    if isinstance(ev, ConfirmResult):
        if st is None:
            return (None, *_resume(None))
        if ev.ok:
            nxt = {**st, "errors": 0, "first_error_at": None}
            effects, then = _resume(nxt)
            return nxt, [Log(logging.INFO, "proxy %s: %d errors in a row but the probe answers; not marked bad",
                             (DOWN_AFTER,)), *effects], then
        if st["down"]:
            return (st, *_resume(st))
        if not st["errors"] or st["streak"] != ev.streak:
            effects, then = _resume(st)
            return st, [Log(logging.INFO, "proxy %s: a call got through during the confirm probe; not marked bad"),
                        *effects], then
        nxt = {**st, "down": True, "bad_reason": "down", "bad_since": ev.now, "rechecks_failed": 0}
        effects, then = _resume(nxt)
        return nxt, [Log(logging.WARNING, "proxy %s is DOWN (confirmed by probe)"), Announce(True), *effects], then

    if isinstance(ev, RecheckWait):
        if not (st or blank())["down"]:
            return (st, *_resume(st))
        delay = recheck_delay(ev.base, st.get("rechecks_failed", 0))
        return {**st, "next_recheck_at": ev.now + delay}, [], Wait(delay, RecheckDue)

    if isinstance(ev, RecheckDue):
        if not (st or blank())["down"]:
            return (st, *_resume(st))
        return {**st, "rechecking": True, "next_recheck_at": None}, [], Recheck()

    if isinstance(ev, RecheckResult):
        # Written whatever happened during the probe: an answer brings it up and is announced even when a call already did.
        cur = {**(st or blank()), "rechecking": False}
        if ev.ok and not (cur["bad_reason"] == "flapping" and ev.flapping):
            nxt: State = {**cur, **_UP} if st is not None else None
            if nxt is not None and cur["down"]:
                nxt["recovered_at"] = ev.now
            effects, then = _resume(nxt)
            return nxt, [Log(logging.WARNING, "proxy %s is back up (recheck)"), Announce(False), *effects], then
        if st is not None and cur.get("stall_trip") and ev.herd >= STALL_HERD:
            effects, then = _resume(cur)
            return cur, [Log(logging.WARNING, "proxy %s: %d proxies stall at once (OnlyFans or our side); not moving",
                             (ev.herd,)), *effects], then
        nxt = {**cur, "rechecks_failed": cur.get("rechecks_failed", 0) + 1} if st is not None else None
        effects, then = _resume(nxt)
        return nxt, ([Failover()] if failover_due(nxt) else []) + effects, then

    if isinstance(ev, Gone):
        effects, then = _resume(None)
        return None, [Log(logging.INFO, "proxy %s is gone from the registry; its watcher ends"), *effects], then

    if isinstance(ev, FailedOver):
        cur = st if st is not None else blank()
        nxt = {**cur, "failed_over": cur.get("failed_over", 0) + len(ev.moved)}
        if ev.moved:
            nxt["failed_over_at"] = ev.now
            nxt["last_failover"] = {"at": ev.now, "moved": [{"account_id": a, "to": t} for a, t in ev.moved]}
            return nxt, [Log(logging.WARNING, "proxy %s: %d Creator(s) moved to healthy proxies: %s",
                             (len(ev.moved), [a for a, _ in ev.moved]))], None
        return nxt, [Log(logging.WARNING,
                         "proxy %s: nobody moved (no proxy in its group answers); retried at the next failed recheck")], None

    raise TypeError(f"unknown proxy health event {ev!r}")
