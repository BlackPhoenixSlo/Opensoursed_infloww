from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Awaitable, Callable, TYPE_CHECKING, assert_never

from sqlalchemy import case, func, literal, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from db.engine import get_session
from db.models import (
    Account,
    AccountAiConfig,
    AccountHealth,
    AutomationRule,
    AutomationRun,
    MASS_RUN_INTERRUPTED,
    MASS_RUN_OK,
    MASS_RUN_RUNNING,
    MassRun,
    ScheduledJob,
)

from of_client import OUTBOUND_TEXT_GUARD, OFClient, proxy_refused
import client_pool
import of_call_counter
import accounts as account_registry  # noqa: F401
import platforms
from automation_registry import (get_automation, canonical_kind,
                                 kind_family, load_automation_plugins,
                                 failed_plugins, held_reasons_for, requeues_on_refusal)
from automations import rhythm
import account_health
import account_page

import lane_config
import run_slot
import dispatch_plan
import run_decide
import send_ops
from side_effect_gate import broadcast_gated, write_refusal
from of_coerce import cents_or_zero as _to_cents, strip_tags as _strip_html  # noqa: F401 — ax._to_cents / ax._strip_html importers
from fan_lease import (  # noqa: F401 — re-exports
    _FAN_COOLDOWN_S,
    _LEASE_TTL_S,
    _sweep_expired_leases,
    acquire_fan_lease,
    fan_on_cooldown,
    fans_on_cooldown,
    release_fan_lease,
    start_fan_cooldown,
)
from of_write import (  # noqa: F401 — re-exports
    _OF_WRITE_GAP_S,
    _RATE_LIMIT_MARK,
    _RUN_WRITE,
    _may_have_sent,
    _tracked,
    _write_gate,
    _write_gates,
    is_rate_limited,
    of_write_paced,
    of_write_with_retry,
)
from job_queue import (  # noqa: F401 — re-exports
    ANY_FAN,
    FOLLOWUP_MARK,
    JOB_FAN,
    JOB_CANCELLED,
    MISSED_WHILE_OFF_REASON,
    RULE_OFF_REASON,
    _FOLLOW_UP_JOB,
    _automation_employee,
    _by_operator,
    _claim_due_job,
    _current_job_id,
    _current_rule_id,
    _finalize_run,
    _mark_job,
    _mark_job_failure,
    _open_run,
    _park_failed_job,
    _release_job,
    cancel_jobs_missed_while_off,
    current_rule_id,
    enabled_rule_id,
    enabled_rules_snapshot,
    enqueue_followup,
    enqueue_job,
    rule_is_live,
    rule_last_fired_at,
    rules_last_fired_at,
)

if TYPE_CHECKING:
    import cell_hold

import cell_mode
from send_tripwire import UnclaimedSend

_CELLS = bool(os.environ.get("OI_CELL_MAP"))

log = logging.getLogger("of-relay.automation")

_TICK_INTERVAL_S = 30
_WAKE_MIN_GAP_S = 1.0
_HOUSEKEEPING_GAP_S = 10.0
_MAX_CONCURRENT_RUNS = lane_config.resolve("AUTOMATION_MAX_CONCURRENT_RUNS", 4)
_MAX_CONCURRENT_BULK = lane_config.resolve("AUTOMATION_MAX_CONCURRENT_BULK", 2)
_OPERATOR_RESERVED_BULK = 1
_OPERATOR_RESERVED_RUNS = lane_config.resolve("AUTOMATION_OPERATOR_RESERVED_RUNS", 2)
# The kinds whose run is a person's own content, sent when they said: only
# these take the operator tier (the slot queue, the write gate, the DM rate
# limiter's pass) when an operator enqueued them. Who clicked does not make a
# run an operator's: Run now on autoreply (or any automation kind) is the
# automation's own work and queues, spaces and rate-limits as automation.
_OPERATOR_KINDS: frozenset[str] = frozenset({
    "scheduled_send", "mass_premade", "unsend_messages", "priority_mass",
})
_FULL_AI_PER_CREATOR = 4
_PER_FAN_KINDS: frozenset[str] = frozenset({"full_ai_chat"})


def _per_fan_caps() -> dict[str, int]:
    cap = lane_config.resolve_live("AUTOMATION_FULL_AI_PER_CREATOR", _FULL_AI_PER_CREATOR)
    return dict.fromkeys(_PER_FAN_KINDS, cap)


_per_fan_caps()
_BULK_KINDS: frozenset[str] = frozenset({
    "scrape_chats", "process_old_fans",
    "smart_list_sync", "auto_mute_never_buyers",
    "priority_mass",   # ~2-min legs of paced per-fan DMs (automations/priority_mass)
})
_SESSION_PROBE_INTERVAL_S = 600

_KIND_PRIORITY: dict[str, int] = {
    "send_welcome": 1,
    "welcome_chatter_for_info": 3,
    "send_followup": 4,
    "reply_mass_funnel": 5,
    "send_mass_message": 6,
}
_DEFAULT_PRIORITY = 50

_UNKNOWN_RULE_WARNED: set[tuple[int, str]] = set()
_REFUSED_RULE_WARNED: set[tuple[int, str]] = set()


def kind_priority(kind: str) -> int:
    return _KIND_PRIORITY.get(canonical_kind(kind), _DEFAULT_PRIORITY)


_wake_event: asyncio.Event | None = None
_urgent_wake_event: asyncio.Event | None = None


def mark_operator_wake() -> None:
    uev = _urgent_wake_event
    if uev is not None:
        uev.set()


def wake_supervisor(*, urgent: bool = False) -> None:
    if urgent:
        mark_operator_wake()
    ev = _wake_event
    if ev is not None:
        ev.set()


_poked: set[tuple[str, str]] = set()


def poke_rule(account_id: Any, kind: str) -> None:
    _poked.add((str(account_id), canonical_kind(kind)))
    wake_supervisor(urgent=True)


_run_sem: run_slot.SlotPool | None = None
_bulk_sem: run_slot.SlotPool | None = None
_inflight_pairs: set[tuple] = set()
_last_served: dict[str, float] = {}
_inflight_tasks: set = set()


# ── Shutdown drain ───────────────────────────────────────────────────
# A restart is safe at any moment. On SIGTERM the
# relay's SIGTERM handler calls `stop_claiming()` (no new run or send from
# then on) and its shutdown hook calls `drain()` first: every run that has
# claimed a send (or holds an open send_ops claim) is waited for, up to `DRAIN_S` (`PREDRAINED_DRAIN_S` once a
# relay_drain pre-drain reached idle), until the send is settled. A pass calls
# `begin_send()` right before its claim and `end_send()` once the send is
# recorded and the next planned (the follow-up after it is not waited for); once draining `begin_send`
# answers False, a new automated send_ops claim refuses 'draining', and the pass leaves its planned send as it is, to fire after
# the restart. A run the bound cuts off, or a SIGKILL, is the crash case the
# automation's next pass heals. DRAIN_S sits
# inside the compose `stop_grace_period`, with uvicorn's graceful timeout
# (Dockerfile) before it.
DRAIN_S = float(os.environ.get("RELAY_DRAIN_S", "45"))
PREDRAINED_DRAIN_S = 30.0
DRAIN_FLOOR_S = 10.0
_draining = False
_final = False
_drain_t0: float | None = None
_predrain_idle = False
_sends_open: dict = {}
_admitted_task: contextvars.ContextVar = contextvars.ContextVar("ax_admitted_task", default=None)
CLAIM_POLL_S = 0.05


def begin_send() -> bool:
    if _draining:
        return False
    task = asyncio.current_task()
    if task is not None and task not in _sends_open:
        _sends_open[task] = asyncio.get_running_loop().create_future()
        task.add_done_callback(end_send)
    _admitted_task.set(task)
    return True


def send_admitted() -> bool:
    fut = _sends_open.get(_admitted_task.get())
    return fut is not None and not fut.done()


def stop_claiming(*, final: bool = True) -> None:
    global _draining, _final, _drain_t0, _predrain_idle
    if not final and not _draining:
        _drain_t0 = time.monotonic()
        _predrain_idle = False
    _draining = True
    _final = _final or final


def resume_claiming() -> bool:
    global _draining, _drain_t0, _predrain_idle
    if _final:
        return False
    _draining = False
    _drain_t0 = None
    _predrain_idle = False
    wake_supervisor()
    return True


def draining() -> bool:
    return _draining


def end_send(task=None) -> None:
    fut = _sends_open.pop(task or asyncio.current_task(), None)
    if fut is not None and not fut.done():
        fut.set_result(None)


def _open_sends() -> set:
    return {f for f in _sends_open.values() if not f.done()}


def sends_open() -> int:
    return len(_open_sends()) + send_ops.claims_open()


async def _settle(pending: set, timeout_s: float) -> int:
    t_end = time.monotonic() + timeout_s
    left: set = set()
    if pending:
        _done, left = await asyncio.wait(pending, timeout=timeout_s)
    while send_ops.claims_open() and (rest := t_end - time.monotonic()) > 0:
        await asyncio.sleep(min(CLAIM_POLL_S, rest))
    return len(left) + send_ops.claims_open()


def drain_elapsed() -> float:
    return 0.0 if _drain_t0 is None else time.monotonic() - _drain_t0


async def wait_idle(timeout_s: float) -> bool:
    global _predrain_idle
    left = await _settle(_open_sends() | {t for t in _inflight_tasks if not t.done()}, timeout_s)
    _predrain_idle = not left and _drain_t0 is not None
    return not left


async def drain(timeout_s: float | None = None) -> dict:
    stop_claiming()
    pending = _open_sends()
    t0 = time.monotonic()
    base = DRAIN_S if timeout_s is None else timeout_s
    if _predrain_idle:
        base = min(base, PREDRAINED_DRAIN_S)
    cap = max(base - drain_elapsed(), min(DRAIN_FLOOR_S, base))
    claims = send_ops.claims_open()
    if pending or claims:
        log.info("relay_drain waiting for %d send(s) and %d ledger claim(s) not yet settled", len(pending), claims)
    left = await _settle(pending, cap)
    out = {"waited": len(pending), "claims": claims, "left": left, "s": round(time.monotonic() - t0, 2)}
    (log.warning if left else log.info)("relay_drain done %s", out)
    return out


async def _join_inflight_runs() -> None:
    if _inflight_tasks:
        await asyncio.gather(*list(_inflight_tasks), return_exceptions=True)


_run_locks: dict[tuple, asyncio.Lock] = defaultdict(asyncio.Lock)


def runs_inflight() -> int:
    return sum(lock.locked() for lock in _run_locks.values())



from isotime import parse_iso as _parse_iso  # noqa: E402 — OF ISO 8601 → naive UTC (callers use ax._parse_iso)


def _media_ids(media: list | None) -> list[int]:
    if not isinstance(media, list):
        return []
    out: list[int] = []
    for m in media:
        mid = m.get("vaultMediaId") or m.get("id") if isinstance(m, dict) else None
        if isinstance(mid, int):
            out.append(mid)
        elif isinstance(mid, str) and mid.isdigit():
            out.append(int(mid))
    return out



_CELL_HELD = "cell_held"
_HoldNotes = dict[str, tuple[str, "cell_hold.Hold"]]


def _json_field(stats_json, field):
    return case((func.json_valid(stats_json), func.json_extract(stats_json, f"$.{field}")))


def _is_hold_note(run):
    return (run.status == "skipped") & (_json_field(run.stats_json, "reason") == _CELL_HELD) & (
        _json_field(run.stats_json, "hold_id").is_not(None))


async def _record_hold_notes(notes: _HoldNotes) -> None:
    if not notes:
        return
    run = AutomationRun.__table__
    hold_id_col = _json_field(run.c.stats_json, "hold_id")
    aids = list(notes)
    hids = list({hold.id for _k, hold in notes.values()})
    async with get_session() as s:
        existing = set((await s.execute(
            select(run.c.account_id, hold_id_col).where(
                run.c.account_id.in_(aids),
                _is_hold_note(run.c),
                hold_id_col.in_(hids),
            )
        )).all())
    missing = {aid: val for aid, val in notes.items() if (aid, val[1].id) not in existing}
    if not missing:
        return
    now = datetime.utcnow()
    from db.of_writer import immediate_session
    async with immediate_session() as s:
        for account_id, (kind, hold) in missing.items():
            noted = select(run.c.id).where(run.c.account_id == account_id, _is_hold_note(run.c),
                                          hold_id_col == hold.id)
            stats = json.dumps({"reason": _CELL_HELD, "why": hold.why, "hold_id": hold.id})
            values = dict(account_id=account_id, kind=canonical_kind(kind), status="skipped",
                          started_at=now, completed_at=now, stats_json=stats)
            await s.execute(run.insert().from_select(list(values), select(*(
                literal(value, type_=run.c[key].type) for key, value in values.items()
            )).where(~noted.exists())))


def _held_accounts(pairs, notes: _HoldNotes | None) -> set[str]:
    import cell_hold

    rows = cell_hold.holds()
    if not rows:
        return set()
    owned = cell_mode._owned_platforms()
    held = set()
    for aid, kind in pairs:
        aid = str(aid)
        if aid not in held and aid in owned and (hold := cell_hold.blocking(rows, owned[aid], aid, True)):
            held.add(aid)
            if notes is not None:
                notes.setdefault(aid, (kind, hold))
    return held


async def _due_job_pairs(notes: _HoldNotes | None = None) -> list[dispatch_plan.Pair]:
    now = datetime.utcnow()
    off = await account_health.deactivated_ids()
    per_fan = [k for kind in _PER_FAN_KINDS for k in kind_family(kind)]
    fan = case((ScheduledJob.kind.in_(per_fan), JOB_FAN), else_=None)
    async with get_session() as s:
        raw = (
            await s.execute(
                select(ScheduledJob.account_id, ScheduledJob.kind,
                       ScheduledJob.created_by_employee_id,
                       func.min(ScheduledJob.run_at), fan)
                .where(
                    ScheduledJob.status == "pending",
                    ScheduledJob.run_at <= now,
                    *(_owned_only(ScheduledJob.account_id) if _CELLS else ()),
                )
                .group_by(ScheduledJob.account_id, ScheduledJob.kind,
                          ScheduledJob.created_by_employee_id, fan)
            )
        ).all()
        if not raw:
            return []
        auto_emp = await _automation_employee()
        grouped: dict[tuple, list] = {}
        for acct, kind, emp_id, run_at, fan_val in raw:
            key = (acct, kind, fan_val)
            is_op = emp_id is not None and emp_id != auto_emp
            ep = _epoch(run_at)
            cur = grouped.get(key)
            if cur is None:
                grouped[key] = [is_op, ep]
            else:
                if is_op:
                    cur[0] = True
                if ep < cur[1]:
                    cur[1] = ep
        rows = [(k[0], k[1], v[0], v[1], k[2]) for k, v in grouped.items()]
        held = _held_accounts(((r[0], r[1]) for r in rows), notes) if _CELLS else frozenset()
    return [dispatch_plan.Pair(r[0], r[1], bool(r[2]) and canonical_kind(r[1]) in _OPERATOR_KINDS,
                               r[3], r[4])
            for r in rows if r[0] not in off and str(r[0]) not in held]


def _epoch(dt: datetime | str) -> float:
    if isinstance(dt, str):
        dt = _parse_iso(dt)
    return (dt - datetime(1970, 1, 1)).total_seconds()


_QUIET_HOURS_NO_CLOCK_WARNED: set[str] = set()


async def _account_clock(account_id, offsets: dict, now: datetime) -> int | None:
    if account_id not in offsets:
        from automations._ai_config import load_ai_config_row
        row = await load_ai_config_row(account_id)
        acct_off, acct_tz = (row.utc_offset, row.timezone) if row else (None, None)
        offsets[account_id] = rhythm.tz_offset_for(acct_tz, acct_off, now)
    return offsets[account_id]


async def _busy_pairs(s, aids, kinds, now: datetime) -> dict[tuple[str, str], dispatch_plan.Busy]:
    busy: dict[tuple[str, str], dispatch_plan.Busy] = {}
    for aid, k, st in (await s.execute(
        select(ScheduledJob.account_id, ScheduledJob.kind, ScheduledJob.status)
        .where(
            ScheduledJob.account_id.in_(aids),
            ScheduledJob.kind.in_(kinds),
            ScheduledJob.status.in_(("pending", "running")),
            ScheduledJob.run_at <= now,
            ~_FOLLOW_UP_JOB,
        )
    )).all():
        pk = (str(aid), canonical_kind(k))
        if st == "running" or pk not in busy:
            busy[pk] = st
    return busy


async def _pair_busy(s, rule: AutomationRule, now: datetime) -> dispatch_plan.Busy | None:
    busy = await _busy_pairs(s, [rule.account_id], kind_family(rule.kind), now)
    return busy.get((str(rule.account_id), canonical_kind(rule.kind)))


def _rule_trigger(rule: AutomationRule) -> dispatch_plan.Trigger | None:
    try:
        trigger = json.loads(rule.trigger_json or "{}")
    except (TypeError, ValueError):
        log.warning("automation_rule_bad_trigger rule_id=%s", rule.id)
        return None
    return dispatch_plan.parse_trigger(trigger) if isinstance(trigger, dict) else None


async def _materialize_due_rules(notes: _HoldNotes | None = None) -> int:
    load_automation_plugins()
    now = datetime.utcnow()
    poked = set(_poked)
    _poked.clear()
    offsets: dict[str, int | None] = {}
    all_rules = await enabled_rules_snapshot()
    owned = cell_mode.owned_set() if _CELLS else None
    rules = [r for r in all_rules if owned is None or r.account_id in owned]
    if not rules:
        return 0
    held = _held_accounts(((r.account_id, r.kind) for r in rules), notes) if _CELLS else frozenset()
    eligible: list[tuple[Any, dispatch_plan.Trigger]] = []
    for rule in rules:
        if str(rule.account_id) in held:
            continue
        if refused := platforms.sweep_refusal(str(rule.account_id), rule.kind):
            if (rule.id, refused) not in _REFUSED_RULE_WARNED:
                _REFUSED_RULE_WARNED.add((rule.id, refused))
                log.warning("automation_rule_refused rule_id=%s account=%s kind=%s reason=%s — rule skipped",
                            rule.id, rule.account_id, rule.kind, refused)
            continue
        if get_automation(rule.kind) is None:
            failed = rule.kind in failed_plugins()
            if (rule.id, rule.kind) not in _UNKNOWN_RULE_WARNED:
                _UNKNOWN_RULE_WARNED.add((rule.id, rule.kind))
                if failed:
                    log.error(
                        "automation_rule_kind_import_failed rule_id=%s account=%s"
                        " kind=%s — plugin crashed on import; materializing so"
                        " the error runs stay visible",
                        rule.id, rule.account_id, rule.kind,
                    )
                else:
                    log.warning(
                        "automation_rule_unknown_kind rule_id=%s account=%s kind=%s"
                        " — rule skipped (no registered runner)",
                        rule.id, rule.account_id, rule.kind,
                    )
            if not failed:
                continue
        trig = _rule_trigger(rule)
        if trig is None:
            continue
        if (method := run_decide.write_method(rule.kind)) and write_refusal(str(rule.account_id), method):
            continue
        eligible.append((rule, trig))
    if not eligible:
        return 0

    all_aids = sorted({r.account_id for r, _ in eligible})
    all_kinds = sorted({k for r, _ in eligible for k in kind_family(r.kind)})
    rule_ids = [r.id for r, _ in eligible]
    max_run_rules = [(r, t) for r, t in eligible if t.max_runs is not None]
    counts: dict[tuple[str, str], int] = {}

    async with get_session() as s:
        busy_by_pair = await _busy_pairs(s, all_aids, all_kinds, now)
        last_by_rule = await rules_last_fired_at(s, rule_ids)

        if max_run_rules:
            mr_aids = sorted({r.account_id for r, _ in max_run_rules})
            mr_kinds = sorted({canonical_kind(r.kind) for r, _ in max_run_rules})
            cadence_runs = (func.coalesce(_is_hold_note(AutomationRun), False).is_(False),) if _CELLS else ()
            counts = {
                (str(a), str(k)): int(c) for a, k, c in (await s.execute(
                    select(AutomationRun.account_id, AutomationRun.kind, func.count())
                    .where(
                        AutomationRun.account_id.in_(mr_aids),
                        AutomationRun.kind.in_(mr_kinds),
                        *cadence_runs,
                    )
                    .group_by(AutomationRun.account_id, AutomationRun.kind)
                )).all()
            }

    to_disable: list[int] = []
    to_enqueue: list[Any] = []
    for rule, trig in eligible:
        pair = (str(rule.account_id), canonical_kind(rule.kind))
        pending = busy_by_pair.get(pair)
        last_rule_job_at = last_by_rule.get(rule.id)
        run_count = counts.get(pair, 0) if trig.max_runs is not None else None
        acct = rule.account_id
        plan = dispatch_plan.plan_rule(
            trig, busy=pending, poked=pair in poked, last_fired=last_rule_job_at,
            run_count=run_count, quiet_hours_json=rule.quiet_hours_json, now=now, kind=pair[1])
        if isinstance(plan, dispatch_plan.CheckQuiet):
            plan = dispatch_plan.quiet_plan(
                plan.band, await _account_clock(acct, offsets, now), now)
        match plan:
            case dispatch_plan.Repoke():
                _poked.add(pair)
                continue
            case dispatch_plan.Skip(reason="quiet_hours"):
                if pair in poked and pair[1] in dispatch_plan.REPOKE_KINDS:
                    _poked.add(pair)
                log.info("automation_rule_quiet_hours rule_id=%s account=%s kind=%s",
                         rule.id, acct, rule.kind)
                continue
            case dispatch_plan.Skip():
                continue
            case dispatch_plan.Disable(runs=runs, limit=limit):
                to_disable.append(rule.id)
                log.info("automation_rule_run_limit_reached rule_id=%s runs=%s/%s",
                         rule.id, runs, limit)
                continue
            case dispatch_plan.Enqueue(no_clock=True):
                if acct not in _QUIET_HOURS_NO_CLOCK_WARNED:
                    _QUIET_HOURS_NO_CLOCK_WARNED.add(acct)
                    log.warning("automation_rule_quiet_hours_no_clock rule_id=%s "
                                "account=%s kind=%s — no clock on the account, so the "
                                "band cannot apply and this rule fires 24/7. Set it in "
                                "the Brain (Creator clock).", rule.id, acct, rule.kind)
            case dispatch_plan.Enqueue():
                pass
            case _:
                assert_never(plan)
        to_enqueue.append(rule)
        busy_by_pair[pair] = "pending"

    if to_disable or to_enqueue:
        from db.of_writer import immediate_session
        async with immediate_session() as s:
            if to_enqueue:
                taken = await _busy_pairs(
                    s, sorted({r.account_id for r in to_enqueue}),
                    sorted({k for r in to_enqueue for k in kind_family(r.kind)}), datetime.utcnow())
                to_enqueue = [r for r in to_enqueue
                              if (str(r.account_id), canonical_kind(r.kind)) not in taken]
            if to_disable:
                await s.execute(
                    update(AutomationRule)
                    .where(AutomationRule.id.in_(to_disable))
                    .values(is_enabled=False)
                )
            for rule in to_enqueue:
                s.add(
                    ScheduledJob(
                        account_id=rule.account_id,
                        kind=canonical_kind(rule.kind),
                        payload_json=rule.steps_json or "{}",
                        run_at=now,
                        status="pending",
                        rule_id=rule.id,
                    )
                )
    enqueued = len(to_enqueue)
    if enqueued:
        log.info("automation_rules_materialized count=%d", enqueued)
    return enqueued




def _make_client(account_id: str) -> OFClient:
    backend = platforms.require_account(account_id).backend
    if backend is not None:
        return backend.get_client(account_id)
    return client_pool.get(account_id)



_SCRAPE_NAMES: frozenset[str] = frozenset({
    "_scrape_one_chat", "_upsert_fan_identity",
    "_SCRAPE_PAGE_SIZE", "_SCRAPE_MAX_PAGES",
})


def __getattr__(name: str) -> Any:
    if name in _SCRAPE_NAMES:
        from automations import scrape_chats
        return getattr(scrape_chats, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")



_session_skip_log_last: dict[str, float] = {}
_session_probe_task: asyncio.Task | None = None


def _log_session_dead_skip(account_id: str, kind: str) -> None:
    now = time.monotonic()
    last = _session_skip_log_last.get(account_id)
    if last is not None and now - last < _SESSION_PROBE_INTERVAL_S:
        return
    _session_skip_log_last[account_id] = now
    log.info(
        "automation_paused_session_dead account=%s kind=%s — runs skipped "
        "until the recovery probe or a re-capture clears it",
        account_id, kind,
    )


async def _probe_dead_sessions() -> None:
    try:
        aids = await account_health.due_probe_ids(_SESSION_PROBE_INTERVAL_S)
        if _CELLS:
            aids = cell_mode.owned_only(aids)
        for aid in aids:
            platform = platforms.for_account(aid)
            if not platform.dead_session_probe:
                clear = getattr(platform.backend, "clear_key_loss", None)
                if clear is not None and await clear(aid):
                    log.info("account_session_recovered account=%s via=key-restored — automations resume", aid)
                continue
            await account_health.stamp_probe(aid)
            try:
                # Evict, don't bypass the pool: a fresh-client probe would clear the flag while runs keep the stale pooled client, fail, and re-flag forever.
                client_pool.evict(aid)
                client = _make_client(aid)
                me = await asyncio.to_thread(client.me)
            except Exception as e:
                log.info("session_probe_still_dead account=%s err=%s", aid, repr(e)[:200])
                continue
            account_page.prime(aid, me)
            if await account_health.clear_session_dead(aid):
                log.info("account_session_recovered account=%s — automations resume", aid)
    except Exception:
        log.warning("session_probe_sweep_failed", exc_info=True)


async def _outbound_guard(account_id: str):
    from automations import _wordfilter
    try:
        return _wordfilter.outbound_guard(*await _wordfilter.load_banned_words(account_id))
    except Exception:
        log.warning("outbound_guard_load_failed account=%s", account_id, exc_info=True)
        return None



async def run_once(
    account_id: str,
    kind: str,
    *,
    payload: dict | None = None,
    job_id: int | None = None,
    job_only: bool = True,
    fan: Any = ANY_FAN,
) -> dict:
    load_automation_plugins()
    kind = canonical_kind(kind)
    fn = get_automation(kind)
    if fn is None:
        err = (f"automation plugin failed to import: {kind}"
               if kind in failed_plugins()
               else f"unknown automation kind: {kind}")
        log.warning("automation_unknown_kind account=%s kind=%s", account_id, kind)
        if payload is None and job_id is None:
            claimed = await _claim_due_job(account_id, kind)
            job_id = claimed.id if claimed is not None else None
        run_id = await _open_run(account_id, kind)
        status, job_status, err = run_decide.outcome("unknown_kind", None, err)
        await _finalize_run(run_id, status, None, err, job_id=job_id, job_status=job_status)
        return {"status": "error", "reason": "unknown_kind", "run_id": run_id}

    lock = _run_locks[dispatch_plan.run_key(account_id, kind, fan, () if fan is ANY_FAN else _PER_FAN_KINDS)]
    if lock.locked():
        return {"status": "skipped", "reason": "in_flight"}

    try:
        if await account_health.is_session_dead(account_id):
            _log_session_dead_skip(account_id, kind)
            return {"status": "skipped", "reason": "session_unlinked"}
    except Exception:
        log.warning("session_dead_check_failed account=%s", account_id, exc_info=True)
    try:
        if await account_health.is_deactivated(account_id):
            return {"status": "skipped", "reason": "account_deactivated"}
    except Exception:
        log.warning("deactivated_check_failed account=%s", account_id, exc_info=True)

    if _CELLS:
        import cell_hold
        if (hold := cell_hold.held(account_id)) is not None:
            if job_id is not None:
                await _release_job(job_id)
            await _record_hold_notes({str(account_id): (kind, hold)})
            return {"status": "skipped", "reason": _CELL_HELD, "why": hold.why}

    if lock.locked():
        return {"status": "skipped", "reason": "in_flight"}
    async with lock:
        if send_ops.paused():
            result = {"status": "skipped", "reason": "writes_paused"}
            if job_id is None:
                return result
            await _release_job(job_id)
            run_id = await _open_run(account_id, kind)
            await _finalize_run(run_id, "skipped", {"reason": "writes_paused"}, None)
            return {**result, "run_id": run_id}
        if _draining:
            if job_id is not None:
                await _release_job(job_id)
            return {"status": "skipped", "reason": "draining"}
        rule_id: int | None = None
        if payload is None and job_id is None:
            claimed = await _claim_due_job(account_id, kind, fan=fan)
            if claimed is not None:
                payload = run_decide.parse_payload(claimed.payload_json)
                job_id = claimed.id
                check = run_decide.tagged_rule(payload, claimed.rule_id) or claimed.rule_id
                live = None
                if check is not None:
                    async with get_session() as s:
                        live = await rule_is_live(s, check)
                match claim := run_decide.bind_claim(claimed.payload_json, claimed.rule_id, live):
                    case run_decide.Drop(rule_id=tagged):
                        await _mark_job(job_id, JOB_CANCELLED, RULE_OFF_REASON)
                        log.info("automation_job_dropped_rule_off account=%s "
                                 "kind=%s job=%s rule=%s",
                                 account_id, kind, job_id, tagged)
                        return {"status": "skipped", "reason": "rule_disabled",
                                "job_id": job_id}
                    case run_decide.Bind(rule_id=bound):
                        rule_id = bound
                    case _:
                        assert_never(claim)
            elif job_only:
                return {"status": "skipped", "reason": "no_job"}
        payload = payload or {}

        run_id = await _open_run(account_id, kind)
        if refused := platforms.job_refusal(account_id, kind) or (
                (method := run_decide.write_method(kind)) and write_refusal(account_id, method)):
            status, job_status, reason = run_decide.outcome("ok", None, plugin_reason=refused)
            stats = {"status": status, "reason": reason}
            await _finalize_run(run_id, status, stats, None, job_id=job_id, job_status=job_status)
            log.info("automation_run_skipped account=%s kind=%s run_id=%s job=%s reason=%s",
                     account_id, kind, run_id, job_id, reason)
            return {**stats, "run_id": run_id, "job_id": job_id}
        t0 = time.monotonic()
        rule_token = _current_rule_id.set(rule_id)
        job_token = _current_job_id.set(job_id)
        write = run_decide.RunWrites()
        write_token = _RUN_WRITE.set(write)
        once = run_decide.sends_once(kind)
        from automations._wordfilter import OutboundWordsBlocked
        guard = await _outbound_guard(account_id)
        guard_token = OUTBOUND_TEXT_GUARD.set(guard)
        reset_admission = platforms.set_admission_priority(account_id, "automation")
        try:
            ran = "ok"
            try:
                if _CELLS and kind in ("send_mass_message", "mass_premade"):
                    import restore_reconcile
                    dry_mass = kind in ("send_mass_message", "mass_premade") and payload.get("dry_run")
                    if restore_reconcile.active() and not dry_mass:
                        await asyncio.to_thread(restore_reconcile.refuse_queue,
                                                platforms.for_account(account_id).key, "mass_job")
                with of_call_counter.caller(f"auto:{kind}"):
                    stats = await fn(account_id, payload, run_id=run_id) or {}
            except OutboundWordsBlocked:
                stats = {}
                ran = "words_blocked"
            stats["duration_ms"] = int((time.monotonic() - t0) * 1000)
            guard_status = None
            if guard is not None and guard.blocked:
                stats.update(guard.summary())
                guard_status = guard.run_status()
            status, job_status, skip_reason = run_decide.outcome(
                ran, guard_status, plugin_reason=stats.get("reason"), plugin_status=stats.get("status"),
                held_reasons=held_reasons_for(kind))
            plugin_skipped = status == "skipped" and guard_status != "skipped"
            if plugin_skipped:
                stats.update(status="skipped", reason=skip_reason)
            await _finalize_run(run_id, status, stats, None, job_id=job_id, job_status=job_status)
            if status == "skipped":
                if not plugin_skipped:
                    log.info("automation_run_skipped account=%s kind=%s run_id=%s job=%s "
                             "blocked word(s) %r", account_id, kind, run_id, job_id, guard.hits)
                    return {"status": "skipped", "reason": "sensitive_words",
                            **stats, "run_id": run_id, "job_id": job_id}
                log.info("automation_run_skipped account=%s kind=%s run_id=%s job=%s reason=%s",
                         account_id, kind, run_id, job_id, skip_reason)
                return {**stats, "run_id": run_id, "job_id": job_id}
            log.info(
                "automation_run_%s account=%s kind=%s run_id=%s job=%s stats=%s",
                status, account_id, kind, run_id, job_id, stats,
            )
            return {"status": "ok", **stats, "run_id": run_id, "job_id": job_id}
        except asyncio.CancelledError:
            status, job_status, err = run_decide.outcome(
                "cancelled", None, "cancelled", once=once, wrote=write.state)
            _log_parked(job_status, account_id, kind, run_id, job_id, write.state)
            await _finalize_run(run_id, status, None, err,
                                job_id=job_id, job_status=job_status)
            raise
        except Exception as e:
            reason = send_ops.refusal_reason(e) if _CELLS or write.state == "none" else None
            retry_claim = (reason == "claim_failed" and kind in ("send_mass_message", "mass_premade")
                           and broadcast_gated(account_id))
            plugin_retry = _CELLS and requeues_on_refusal(kind)
            if reason and not retry_claim and (write.state == "none" or reason == _CELL_HELD or plugin_retry):
                defer = _CELLS and (plugin_retry or reason in send_ops._FAN_REFUSALS)
                await _release_job(job_id, defer_s=run_decide.JOB_RETRY_BACKOFF_S if defer else 0)
                await _finalize_run(run_id, "skipped", {"reason": reason}, None)
                return {"status": "skipped", "reason": reason, "run_id": run_id, "job_id": job_id}
            err = repr(e)[:2000]
            log.warning(
                "automation_run_failed account=%s kind=%s run_id=%s",
                account_id, kind, run_id, exc_info=True,
            )
            dead_reason = account_health.is_session_dead_error(e)
            if dead_reason:
                err = platforms.reconnect_message(e) or err
                try:
                    if await account_health.mark_session_dead(account_id, dead_reason,
                                                              current=account_health.still_current(e)):
                        log.warning(
                            "account_session_dead account=%s kind=%s reason=%s — "
                            "pausing this account's automations until the session probe recovers",
                            account_id, kind, dead_reason,
                        )
                except Exception:
                    log.warning("mark_session_dead_failed account=%s", account_id, exc_info=True)
            status, job_status, err = run_decide.outcome(
                "exception", None, err, once=once, wrote=write.state)
            if isinstance(e, UnclaimedSend) and write.state == "none" and not retry_claim:
                job_status = "error"
            else:
                _log_parked(job_status, account_id, kind, run_id, job_id, write.state)
            refused = run_decide.defers_refusal(kind, proxy_refused(e), write.state)
            await _finalize_run(run_id, status, None, err, job_id=job_id,
                                job_status=job_status, refused=refused)
            return {"status": "error", "run_id": run_id, "job_id": job_id, "error": err}
        finally:
            OUTBOUND_TEXT_GUARD.reset(guard_token)
            _RUN_WRITE.reset(write_token)
            _current_rule_id.reset(rule_token)
            if reset_admission is not None:
                reset_admission()
            _current_job_id.reset(job_token)


def _log_parked(job_status: str, account_id: str, kind: str, run_id: int,
                job_id: int | None, wrote: str) -> None:
    if job_status == "error":
        log.warning("automation_job_parked_may_have_sent account=%s kind=%s run_id=%s "
                    "job=%s write=%s", account_id, kind, run_id, job_id, wrote)




def _owned_only(col) -> tuple:
    owned = cell_mode.owned_set()
    return () if owned is None else (col.in_(sorted(owned)),)


async def park_restore(account_ids: list[str], cutoff: datetime, *, data_gen: int | None = None) -> int:
    kinds = run_decide.restore_family(in_cells=send_ops.cells())
    async with get_session() as s:
        parked = (await s.execute(
            update(ScheduledJob)
            .where(ScheduledJob.account_id.in_(account_ids), ScheduledJob.status.in_(("pending", "running")),
                   ScheduledJob.run_at <= cutoff,
                   or_(ScheduledJob.kind.in_(kinds), ScheduledJob.rule_id.is_not(None),
                       _json_field(ScheduledJob.payload_json, "_rule_id").is_not(None)))
            .values(status="error", last_error=run_decide.RESTORE_REASON)
        )).rowcount
        rules = (await s.execute(select(AutomationRule).where(
            AutomationRule.is_enabled.is_(True), AutomationRule.account_id.in_(account_ids),
        ))).scalars().all()
        for rule in rules:
            trigger = _rule_trigger(rule)
            if trigger is None:
                continue
            last_fired = await rule_last_fired_at(s, rule.id)
            due = dispatch_plan.next_due(trigger, last_fired, cutoff, run_count=0)
            if due is None or due > cutoff:
                continue
            s.add(ScheduledJob(account_id=rule.account_id, kind=canonical_kind(rule.kind),
                               payload_json=rule.steps_json or "{}", run_at=due, created_at=cutoff,
                               rule_id=rule.id, status="error", last_error=run_decide.RESTORE_REASON))
            parked += 1
        if data_gen is not None:
            await s.execute(text("UPDATE cell_meta SET last_data_gen=:gen"), {"gen": data_gen})
    return parked


async def _interrupt_orphan_mass_runs(s, now: datetime) -> list[int]:
    ids = list((await s.execute(
        select(MassRun.id).where(MassRun.status == MASS_RUN_RUNNING, *_owned_only(MassRun.account_id))
        .order_by(MassRun.id))).scalars())
    if ids:
        await s.execute(update(MassRun).where(MassRun.id.in_(ids), MassRun.status == MASS_RUN_RUNNING)
                        .values(status=MASS_RUN_INTERRUPTED, completed_at=now))
    return ids


async def _heal_stranded_broadcasts(s) -> list[tuple[str, str, int]]:
    from automations.send_mass_message import heal_stranded_runs

    try:
        async with s.begin_nested():
            return await heal_stranded_runs(s, cell_mode.owned_set())
    except SQLAlchemyError:
        log.warning("mass_runs_heal_failed", exc_info=True)
        return []


async def _reconcile_orphans() -> None:
    from automations.send_mass_message import job_op_id

    now = datetime.utcnow()
    running = (ScheduledJob.status == "running", *_owned_only(ScheduledJob.account_id))
    one_shot = (*running, ScheduledJob.kind.in_(run_decide.one_shot_family()))
    async with get_session() as s:
        healed = await _heal_stranded_broadcasts(s)
        ops = {j.id: (j.account_id, op) for j in (await s.scalars(select(ScheduledJob).where(*one_shot))).all()
               if (op := job_op_id(j.account_id, j.id, canonical_kind(j.kind),
                                   run_decide.parse_payload(j.payload_json)))}
        delivered = await send_ops.jobs_with_run(s, ops, MASS_RUN_OK)
        if delivered:
            await s.execute(update(ScheduledJob).where(ScheduledJob.id.in_(delivered)).values(status="done"))
            await s.execute(update(AutomationRun).where(AutomationRun.id.in_([r for r in delivered.values() if r]),
                                                        AutomationRun.status == "running")
                            .values(status="ok", completed_at=now))
        parked = await s.execute(
            update(ScheduledJob).where(*one_shot).values(status="error", last_error=run_decide.ORPHAN_REASON)
        )
        jobs = await s.execute(update(ScheduledJob).where(*running).values(status="pending"))
        runs = await s.execute(
            update(AutomationRun)
            .where(text("automation_runs.status = 'running'"), *_owned_only(AutomationRun.account_id))
            .values(status="error", completed_at=now,
                    error_text="interrupted (relay restart)")
        )
        masses = await _interrupt_orphan_mass_runs(s, now)
    if healed or delivered:
        log.warning("mass_runs_healed ids=%s completed_jobs=%s (ledger holds the receipt)",
                    [run for _a, _o, run in healed], sorted(delivered))
    if masses:
        log.warning("mass_runs_interrupted ids=%s (may have sent; not resent)", masses)
    log.info("reconciled_orphans requeued_jobs=%s parked_jobs=%s interrupted_runs=%s "
             "interrupted_masses=%s", jobs.rowcount, parked.rowcount, runs.rowcount, len(masses))


async def _active_models() -> int:
    import permission_cache
    import read_cache
    owned = frozenset(cell_mode.owned_set() or ()) if _CELLS else None
    tables = ("accounts", "account_health")
    ckey = ("active_models", _CELLS, owned)
    hit, cached = read_cache.get(tables, ckey, ttl_s=permission_cache.SEND_GATE_TTL_S)
    if hit:
        return cached
    st = read_cache.stamp(tables)
    off = select(AccountHealth.account_id).where(AccountHealth.deactivated_at.is_not(None))
    async with get_session() as s:
        count = int((await s.execute(
            select(func.count()).select_from(Account).where(Account.id.not_in(off), *_owned_only(Account.id))
        )).scalar_one())
    read_cache.store(tables, ckey, count, st, ttl_s=permission_cache.SEND_GATE_TTL_S)
    return count


async def _size_slots(pool: run_slot.SlotPool, knob: str, auto, event: str) -> None:
    if lane_config.overridden(knob):
        return
    models = await _active_models()
    n = auto(models)
    if n != pool.n:
        log.info("%s from=%d to=%d active_models=%d", event, pool.n, n, models)
        pool.resize(n)
    lane_config.resolve(knob, n)
    lane_config.record_live(knob, n)


async def _size_run_slots(pool: run_slot.SlotPool) -> None:
    await _size_slots(pool, "AUTOMATION_MAX_CONCURRENT_RUNS", run_slot.auto_runs,
                      "automation_run_slots_resized")


async def _size_bulk_slots(pool: run_slot.SlotPool) -> None:
    await _size_slots(pool, "AUTOMATION_MAX_CONCURRENT_BULK", run_slot.auto_bulk,
                      "automation_bulk_slots_resized")


async def _drain_due_jobs_once(*, housekeeping: bool = True) -> tuple[bool, bool]:
    if send_ops.paused():
        return False, False
    notes: _HoldNotes = {}
    if housekeeping:
        try:
            await _materialize_due_rules(notes)
        except Exception:
            log.warning("automation_rule_materialize_failed", exc_info=True)
        try:
            await _sweep_expired_leases()
        except Exception:
            log.warning("automation_lease_sweep_failed", exc_info=True)

        global _session_probe_task
        if _session_probe_task is None or _session_probe_task.done():
            _session_probe_task = asyncio.create_task(_probe_dead_sessions())

    pairs = await _due_job_pairs(notes)
    if notes:
        await _record_hold_notes(notes)
    if not pairs:
        return False, False
    has_operator = any(p.operator for p in pairs)

    served = dict(_last_served)

    global _run_sem, _bulk_sem
    if _run_sem is None:
        _run_sem = run_slot.SlotPool(_MAX_CONCURRENT_RUNS, reserve=_OPERATOR_RESERVED_RUNS)
    if _bulk_sem is None:
        _bulk_sem = run_slot.SlotPool(_MAX_CONCURRENT_BULK, reserve=_OPERATOR_RESERVED_BULK)
    try:
        await _size_run_slots(_run_sem)
    except Exception:
        log.warning("automation_run_slots_size_failed", exc_info=True)
    try:
        await _size_bulk_slots(_bulk_sem)
    except Exception:
        log.warning("automation_bulk_slots_size_failed", exc_info=True)

    per_fan = _per_fan_caps()

    async def _one(aid: str, kind: str, operator: bool, bulk: bool, key: tuple, per_fan_run: bool) -> None:
        sem = _bulk_sem if bulk else _run_sem
        ran = False
        try:
            async with run_slot.hold(sem, operator=operator):
                if _draining:
                    return
                _last_served[aid] = asyncio.get_running_loop().time()
                res = await run_once(aid, kind, **({"fan": key[2]} if per_fan_run else {}))
                ran = isinstance(res, dict) and res.get("status") in ("ok", "error")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning(
                "automation_run_dispatch_failed account=%s kind=%s",
                aid, kind, exc_info=True,
            )
        finally:
            _inflight_pairs.discard(key)
            if per_fan_run:
                _run_locks.pop(key, None)
                if ran:
                    wake_supervisor()

    for sp in dispatch_plan.plan_dispatch(pairs, _inflight_pairs, served, kind_priority, _BULK_KINDS, per_fan):
        key = dispatch_plan.run_key(sp.account_id, sp.kind, sp.fan, per_fan)
        _inflight_pairs.add(key)
        t = asyncio.create_task(_one(sp.account_id, sp.kind, sp.operator, sp.bulk, key, sp.kind in per_fan))
        _inflight_tasks.add(t)
        t.add_done_callback(_inflight_tasks.discard)
    return True, has_operator


async def automation_supervisor() -> None:
    import read_cache

    global _wake_event, _urgent_wake_event
    _wake_event = asyncio.Event()
    _urgent_wake_event = asyncio.Event()
    log.info(
        "automation_supervisor_started tick=%ds max_concurrent=%d",
        _TICK_INTERVAL_S, _MAX_CONCURRENT_RUNS,
    )
    try:
        await _reconcile_orphans()
    except Exception:
        log.warning("reconcile_orphans_failed", exc_info=True)
    last_housekeeping = 0.0
    last_rules_stamp: tuple | None = None
    last_wake_cycle = 0.0
    last_had_pairs = False
    last_had_operator = False
    while True:
        try:
            cycle_started = time.monotonic()
            _wake_event.clear()
            _urgent_wake_event.clear()
            rules_stamp = read_cache.stamp(("automation_rules",))
            need_housekeeping = (
                last_housekeeping == 0.0
                or bool(_poked)
                or rules_stamp != last_rules_stamp
                or (cycle_started - last_housekeeping) >= _HOUSEKEEPING_GAP_S
            )
            last_had_pairs, last_had_operator = await _drain_due_jobs_once(housekeeping=need_housekeeping)
            if need_housekeeping:
                last_housekeeping = time.monotonic()
                last_rules_stamp = rules_stamp
            elapsed = time.monotonic() - cycle_started
            woken = False
            try:
                await asyncio.wait_for(
                    _wake_event.wait(), timeout=max(0.0, _TICK_INTERVAL_S - elapsed)
                )
                woken = True
            except asyncio.TimeoutError:
                pass
            if woken and _WAKE_MIN_GAP_S > 0:
                now_m = time.monotonic()
                if (
                    not _poked
                    and not _urgent_wake_event.is_set()
                    and not last_had_operator
                    and (last_had_pairs or (now_m - last_wake_cycle) < _WAKE_MIN_GAP_S)
                ):
                    gap = _WAKE_MIN_GAP_S - (now_m - cycle_started)
                    if gap > 0:
                        try:
                            await asyncio.wait_for(_urgent_wake_event.wait(), timeout=gap)
                        except asyncio.TimeoutError:
                            pass
                last_wake_cycle = time.monotonic()
        except asyncio.CancelledError:
            return
        except Exception:
            log.warning("automation supervisor cycle failed", exc_info=True)
            await asyncio.sleep(_TICK_INTERVAL_S)


from automations import scrape_chats as _scrape_chats  # noqa: E402,F401
