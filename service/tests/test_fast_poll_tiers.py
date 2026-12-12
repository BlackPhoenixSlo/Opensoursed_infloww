#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import logging  # noqa: E402
import dataclasses  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from datetime import datetime  # noqa: E402

import platforms  # noqa: E402
import relay_hooks  # noqa: E402
import purchase_poll_decide as decide  # noqa: E402
import purchase_poll as pp  # noqa: E402
import transaction_ingest as ti  # noqa: E402
import view_lease  # noqa: E402
from db.engine import get_session  # noqa: E402
from revenue_tick import TickResult  # noqa: E402
from db.models import Account, AutomationRule, Chatter, ChatterUser, User, UserAccount  # noqa: E402

AUTO, FUNNEL, FU, QUIET, OLD, OFF, LEASED, IDLE, F_SELL, F_IDLE = (f"88{i:02d}" for i in range(10))
ACCOUNTS = [AUTO, FUNNEL, FU, QUIET, OLD, OFF, LEASED, IDLE, F_SELL, F_IDLE]
FANSLY = {F_SELL, F_IDLE}
RULES = [(AUTO, "purchase_followup", True), (FUNNEL, "reply_mass_funnel", True), (FU, "purchase_followup", True),
         (OLD, "ppv_send", True), (OLD, "reengage_buyers", True),
         (OLD, "welcome_chatter_for_info", True), (OFF, "purchase_followup", False),
         (F_SELL, "purchase_followup", True)]
FANSLY_TICKS: list[str] = []
REAL_FAST_TICK = pp.run_fast_tick
ORDER: list[str] = []


async def _seed() -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        for a in ACCOUNTS:
            s.add(Account(id=a, nickname=a))
        s.add(User(id="tier-admin", username="tier-admin", password="x", is_admin=True, last_seen_at=now))
        s.add(User(id="tier-owner", username="tier-owner", password="x", last_seen_at=now))
        s.add(Chatter(id="tier-chatter", username="tier-chatter", password="x", is_active=True, last_seen_at=now))
        await s.flush()
        for a in ACCOUNTS:
            s.add(UserAccount(user_id="tier-owner", account_id=a))
        s.add(ChatterUser(chatter_id="tier-chatter", user_id="tier-owner"))
        for a, kind, on in RULES:
            s.add(AutomationRule(account_id=a, name=kind, kind=kind, trigger_json="{}", steps_json="[]",
                                 is_enabled=on))


DEAD: dict[str, object] = {}


@contextlib.asynccontextmanager
async def _patched(fake_tick, live=ACCOUNTS, stagger=0.0, concurrency=5):
    async def _none(*_a, **_k):
        return None

    async def _off():
        return set()

    async def _dead():
        return dict(DEAD)

    async def _false(_aid):
        return False

    real_tick = pp.run_fast_tick

    async def _tick(aid):
        return await (real_tick(aid) if aid in FANSLY else fake_tick(aid))

    async def _fansly_tick(aid):
        FANSLY_TICKS.append(aid)
        ORDER.append(aid)
        return TickResult(rows_inserted=0)

    saved = {(m, k): getattr(m, k) for m, k in ((pp, "run_fast_tick"), (pp, "boot_grace"), (ti, "_is_paused"),
                                                (pp, "_FAST_POLL_STAGGER_S"), (pp, "_FAST_POLL_CONCURRENCY"))}
    saved_list, saved_off = ti.account_registry.list_accounts, ti.account_health.deactivated_ids
    saved_dead = ti.account_health.dead_session_map
    ti.account_health.dead_session_map = _dead
    saved_for_account = platforms.for_account
    fansly = dataclasses.replace(platforms.FANSLY, backend=types.SimpleNamespace(revenue_tick=_fansly_tick))
    pp.run_fast_tick, pp.boot_grace, ti._is_paused = _tick, _none, _false
    platforms.for_account = lambda a: fansly if a in FANSLY else saved_for_account(a)
    pp._FAST_POLL_STAGGER_S, pp._FAST_POLL_CONCURRENCY = stagger, concurrency
    ti.account_registry.list_accounts = lambda: [{"id": a, "has_session": True} for a in live]
    ti.account_health.deactivated_ids = _off
    try:
        yield
    finally:
        for (m, k), v in saved.items():
            setattr(m, k, v)
        ti.account_registry.list_accounts, ti.account_health.deactivated_ids = saved_list, saved_off
        ti.account_health.dead_session_map = saved_dead
        platforms.for_account = saved_for_account


async def _one_cycle(outcomes=None, poll=None, **kw) -> list[str]:
    FANSLY_TICKS.clear()
    ORDER.clear()

    async def _tick(aid):
        ORDER.append(aid)
        if poll is not None:
            return await REAL_FAST_TICK(aid)
        return {"outcome": (outcomes or {}).get(aid, decide.Outcome("ok"))}

    saved = ti._client_for, ti.purchase_notifications.poll_purchases
    if poll is not None:
        ti._client_for, ti.purchase_notifications.poll_purchases = (lambda _aid: object()), poll
    try:
        async with _patched(_tick, **kw):
            task = asyncio.create_task(pp.start_fast_poll())
            await asyncio.sleep(0.5)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    finally:
        ti._client_for, ti.purchase_notifications.poll_purchases = saved
    return list(ORDER)


async def case_tiers_ignore_presence():
    await _seed()
    view_lease._holders.clear()
    view_lease.renew(("user", "tier-owner", "t1"), [LEASED], LEASED)
    sellers = await ti._seller_account_ids()
    assert sellers == {AUTO, FUNNEL, FU, F_SELL}, sorted(sellers)
    pp._poll_state.clear()
    ago = time.monotonic() - 20
    pp._poll_state.update({a: decide.PollState(ago) for a in ACCOUNTS})
    polled = await _one_cycle()
    assert sorted(polled) == sorted([AUTO, FUNNEL, FU, LEASED, F_SELL]), sorted(polled)
    assert FANSLY_TICKS == [F_SELL], f"through the Fansly lane: {FANSLY_TICKS}"
    view_lease._holders.clear()


async def case_idle_still_polled():
    view_lease._holders.clear()
    pp._poll_state.clear()
    pp._poll_state[QUIET] = decide.PollState(time.monotonic() - decide.SLOW_S)
    pp._poll_state[OLD] = decide.PollState(time.monotonic() - 20)
    polled = await _one_cycle()
    assert QUIET in polled, sorted(polled)
    assert OLD not in polled, "Idle polled 20 s ago: not due"
    for aid in (IDLE, OFF, F_IDLE):
        assert aid in pp._poll_state, aid
        phase_now = decide.due(decide.first_idle_state(aid, 0.0, None), "slow", 0.0)
        assert (aid in polled) is phase_now, (aid, phase_now, sorted(polled))


async def case_demand_first():
    view_lease._holders.clear()
    long_ago = time.monotonic() - 2 * decide.SLOW_S
    pp._poll_state.clear()
    pp._poll_state.update({a: decide.PollState(long_ago) for a in ACCOUNTS})
    polled = await _one_cycle(stagger=0.01, concurrency=1)
    fast = {AUTO, FUNNEL, FU, F_SELL}
    assert sorted(polled) == sorted(ACCOUNTS), sorted(polled)
    first_idle = min(i for i, a in enumerate(polled) if a not in fast)
    assert all(a in fast for a in polled[:first_idle]) and not fast & set(polled[first_idle:]), polled


async def case_poll_now_single_flight():
    reads: list[str] = []
    gate = asyncio.Event()

    async def _tick(aid):
        reads.append(aid)
        await gate.wait()
        return {"aid": aid}

    real_single_flight = pp._single_flight
    joins: list[asyncio.Task | None] = []
    joined = asyncio.Event()

    def _counting_single_flight(account_id, tier):
        t = real_single_flight(account_id, tier)
        joins.append(t)
        if len(joins) == 2:
            joined.set()
        return t

    async with _patched(_tick, live=[AUTO, IDLE]):
        pp._poll_inflight.clear()
        loop_poll = pp._single_flight(AUTO, "fast")
        pp._single_flight = _counting_single_flight
        try:
            a = asyncio.create_task(pp.poll_now(AUTO))
            b = asyncio.create_task(pp.poll_now(AUTO))
            await asyncio.wait_for(joined.wait(), 10)
            assert joins == [loop_poll, loop_poll], "both joined the loop's poll"
            assert reads == [AUTO], reads
            gate.set()
            assert await a == {"aid": AUTO} and await b == {"aid": AUTO}
            assert await loop_poll == {"aid": AUTO}
        finally:
            pp._single_flight = real_single_flight
        assert reads == [AUTO], f"one feed read, got {reads}"
        assert AUTO not in pp._poll_inflight
        assert await pp.poll_now(LEASED) is None, "no live session: skipped"
        assert await pp.poll_now(IDLE) == {"aid": IDLE} and reads == [AUTO, IDLE]


def _all_polled_long_ago() -> None:
    view_lease._holders.clear()
    pp._poll_state.clear()
    ago = time.monotonic() - 2 * decide.SLOW_S
    pp._poll_state.update({a: decide.PollState(ago) for a in ACCOUNTS})


async def case_dead_session_skipped():
    _all_polled_long_ago()
    DEAD.clear()
    DEAD[AUTO] = object()
    try:
        polled = await _one_cycle()
        assert AUTO not in polled and FUNNEL in polled, sorted(polled)
        assert AUTO not in await ti.live_account_ids(), "the ledger supervisor, chargebacks, post sweep: same set"
        reads: list[str] = []

        async def _tick(aid):
            reads.append(aid)
            return {}
        async with _patched(_tick):
            assert await pp.poll_now(AUTO) is None and reads == [], "a Select refresh honours the dead set"
    finally:
        DEAD.clear()
    polled = await _one_cycle()
    assert AUTO in polled, "flag cleared: polled on the next cycle, no poll-state reset needed"


async def case_429_holds_the_creator():
    _all_polled_long_ago()
    polled = await _one_cycle({AUTO: decide.Outcome("rate_limited", retry_after_s=90.0)})
    assert AUTO in polled
    st = pp._poll_state[AUTO]
    assert st.step == 1 and st.hold_s == 90.0, st
    _all_polled_long_ago()
    pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], step=st.step, held_at=st.held_at,
                                               hold_s=st.hold_s)
    polled = await _one_cycle()
    assert AUTO not in polled and FUNNEL in polled, sorted(polled)
    reads: list[str] = []

    async def _tick(aid):
        reads.append(aid)
        return {}
    async with _patched(_tick):
        assert await pp.poll_now(AUTO) is None and reads == [], "poll_now inside a backoff: no call"
    pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], held_at=st.held_at - 90)
    polled = await _one_cycle()
    assert AUTO in polled and pp._poll_state[AUTO].step == 0 and pp._poll_state[AUTO].held_at is None


async def case_dead_outcome_flags_unauthorized_does_not():
    _all_polled_long_ago()
    marked: list[tuple] = []
    failures: list[str] = []

    async def _mark(aid, reason):
        marked.append((aid, reason))
        return True

    async def _fail(aid, *_a, **_k):
        failures.append(aid)

    saved = ti.account_health.mark_session_dead, ti._record_failure
    ti.account_health.mark_session_dead, ti._record_failure = _mark, _fail
    try:
        await _one_cycle({AUTO: decide.Outcome("dead", reason="wrong_user"), FUNNEL: decide.Outcome("unauthorized")})
    finally:
        ti.account_health.mark_session_dead, ti._record_failure = saved
    assert marked == [(AUTO, "wrong_user")], marked
    assert failures == [], f"feed outcomes never count toward the supervisor's pause: {failures}"
    assert pp._poll_state[AUTO].held_at is None, "dead holds no poll state"
    assert pp._poll_state[FUNNEL].step == 1 and pp._poll_state[FUNNEL].hold_s == decide.BACKOFF_BASE_S


async def case_poll_now_stamps_last_ok_not_the_schedule():
    _all_polled_long_ago()
    before = pp._poll_state[AUTO]
    answer = [decide.Outcome("ok")]
    reads: list[str] = []

    async def _tick(aid):
        reads.append(aid)
        return {"outcome": answer[0]}
    async with _patched(_tick):
        t0 = time.monotonic()
        await pp.poll_now(AUTO)
        st = pp._poll_state[AUTO]
        assert st.last_s == before.last_s, "the loop's schedule is not moved"
        assert st.last_ok_s is not None and st.last_ok_s >= t0, st
        answer[0] = decide.Outcome("rate_limited", retry_after_s=600.0)
        await pp.poll_now(AUTO)
        t1 = time.monotonic()
        st2 = pp._poll_state[AUTO]
        assert st2.held_at <= t1 and st2.held_at >= st.last_ok_s and st2.last_ok_s == st.last_ok_s, st2
        answer[0] = decide.Outcome("ok")
        cap = decide.BACKOFF_DEMAND_MAX_S
        pp._poll_state[AUTO] = dataclasses.replace(st2, held_at=time.monotonic() - cap + decide.FAST_S / 2)
        n = len(reads)
        assert await pp.poll_now(AUTO) is None and len(reads) == n, "inside the cap, the next tick past it: no call"
        pp._poll_state[AUTO] = dataclasses.replace(st2, held_at=time.monotonic() - cap)
        assert await pp.poll_now(AUTO) is not None and len(reads) == n + 1, "the cap reached: polled"


async def case_cap_poll_starts_at_the_hold_end():
    _all_polled_long_ago()
    cap = decide.BACKOFF_DEMAND_MAX_S
    starts: list[tuple[str, float]] = []

    async def _tick(aid):
        starts.append((aid, time.monotonic()))
        return {"outcome": decide.Outcome("ok")}
    end = time.monotonic() + 0.2
    pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], step=6, held_at=end - cap, hold_s=600.0)
    async with _patched(_tick):
        task = asyncio.create_task(pp.start_fast_poll())
        await asyncio.sleep(0.6)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    at = [t for a, t in starts if a == AUTO]
    assert len(at) == 1 and end <= at[0] < end + 0.2, (at, end)
    assert FUNNEL in [a for a, _ in starts] and AUTO not in pp._poll_timers
    assert pp._poll_state[AUTO].step == 0, "the ok at the hold's end resets the ladder"
    pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], step=1, held_at=time.monotonic() - cap + 5.0,
                                               hold_s=600.0)
    async with _patched(_tick):
        pp._poll_at_hold_end(AUTO, "fast")
        first = pp._poll_timers[AUTO]
        pp._poll_at_hold_end(AUTO, "fast")
        assert pp._poll_timers[AUTO] is first and len(pp._poll_timers) == 1
        pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], held_at=time.monotonic() - cap)
        await pp._single_flight(AUTO, "fast")
        assert first.cancelled() and AUTO not in pp._poll_timers


async def case_hold_end_timer_rechecks_eligibility():
    _all_polled_long_ago()
    cap = decide.BACKOFF_DEMAND_MAX_S
    starts: list[str] = []

    async def _tick(aid):
        starts.append(aid)
        return {"outcome": decide.Outcome("ok")}

    def _held(aid):
        pp._poll_state[aid] = dataclasses.replace(pp._poll_state[aid], step=6,
                                                  held_at=time.monotonic() + 0.1 - cap, hold_s=600.0)
    view_lease._holders.clear()
    view_lease.renew(("user", "tier-owner", "t1"), [LEASED], None)
    paused = {FU}
    async with _patched(_tick):
        async def _paused(aid):
            return aid in paused
        ti._is_paused = _paused
        for aid in (AUTO, FU, LEASED, FUNNEL):
            _held(aid)
            pp._poll_at_hold_end(aid, "fast")
        DEAD[AUTO] = object()
        view_lease._holders.clear()
        try:
            await asyncio.sleep(0.4)
        finally:
            DEAD.clear()
    assert starts == [FUNNEL], f"only the still-eligible Demand Creator is polled at its hold's end: {starts}"
    assert not pp._poll_timers, pp._poll_timers


async def case_held_past_next_tick_starts_at_the_hold_end():
    _all_polled_long_ago()
    cap = decide.BACKOFF_DEMAND_MAX_S
    starts: list[float] = []

    async def _tick(aid):
        if aid == AUTO:
            starts.append(time.monotonic())
        return {"outcome": decide.Outcome("ok")}
    fast, decide.FAST_S = decide.FAST_S, 0.2
    try:
        end = time.monotonic() + 0.3
        pp._poll_state[AUTO] = dataclasses.replace(pp._poll_state[AUTO], step=6, held_at=end - cap, hold_s=600.0)
        async with _patched(_tick):
            task = asyncio.create_task(pp.start_fast_poll())
            await asyncio.sleep(0.6)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    finally:
        decide.FAST_S = fast
    assert len(starts) == 1 and end <= starts[0] < end + 0.1, (starts, end)


async def case_catch_up_after_a_gap():
    read: list[int] = []

    async def _poll(account_id, client, *, limit, pages=1, urgent=False):
        read.append(pages)
        return {"seen": 0, "flipped": 0, "posts": 0, "stamped": 0, "outcome": decide.Outcome("ok")}
    view_lease._holders.clear()
    pp._poll_state.clear()
    await _one_cycle(poll=_poll, live=[AUTO])
    now = time.monotonic()
    pp._poll_state[AUTO] = decide.PollState(now - decide.SLOW_S, now - 1)
    await _one_cycle(poll=_poll, live=[AUTO])
    pp._poll_state[AUTO] = decide.PollState(now - decide.SLOW_S, now - decide.SLOW_S)
    await _one_cycle(poll=_poll, live=[AUTO])
    assert read == [decide.CATCHUP_MAX_PAGES, 1, decide.CATCHUP_MAX_PAGES], read



class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _reconnect_lines():
    h = _Lines()
    lg = logging.getLogger("of-relay.ingest_tx")
    lg.addHandler(h)
    saved = lg.level
    lg.setLevel(logging.INFO)
    try:
        yield h.lines
    finally:
        lg.removeHandler(h)
        lg.setLevel(saved)


def _poll_lines(lines: list[str]) -> list[str]:
    return [ln for ln in lines if ln.startswith("ingest_tx_reconnect_poll ")]


def _wired():
    if not any(getattr(h, "__module__", "") == "purchase_poll_wiring" for h in relay_hooks.socket_reconnected):
        relay_hooks.import_wirings()
    assert sum(getattr(h, "__module__", "") == "purchase_poll_wiring" for h in relay_hooks.socket_reconnected) == 1


async def _reconnect(*aids: str) -> None:
    _wired()
    for a in aids:
        relay_hooks.fire_socket_reconnected(a)
    while pp._reconnect_tasks:
        await asyncio.gather(*list(pp._reconnect_tasks))


def _ok_tick(reads: list[str]):
    async def _tick(aid):
        reads.append(aid)
        return {"outcome": decide.Outcome("ok")}
    return _tick


async def case_socket_reconnect_polls_once_per_minute():
    _all_polled_long_ago()
    reads: list[str] = []
    DEAD[OFF] = "2fa"
    try:
        async with _patched(_ok_tick(reads), live=[AUTO, IDLE, OFF]):
            for _ in range(5):
                await _reconnect(AUTO)
            assert reads == [AUTO], reads
            await _reconnect(IDLE, OFF, LEASED)
            assert reads == [AUTO, IDLE], "Idle polled; dead session and no live session: none"
            pp._poll_state[AUTO] = dataclasses.replace(
                pp._poll_state[AUTO], last_reconnect_s=time.monotonic() - decide.RECONNECT_GAP_S)
            await _reconnect(AUTO)
            assert reads == [AUTO, IDLE, AUTO], "a minute on: one more"
    finally:
        DEAD.pop(OFF, None)


async def case_reconnect_skips_held_and_paused():
    _all_polled_long_ago()
    now = time.monotonic()
    pp._poll_state[AUTO] = decide.after(pp._poll_state[AUTO], decide.Outcome("unauthorized"), now, now)
    held, idle = pp._poll_state[AUTO], pp._poll_state[QUIET]
    reads: list[str] = []

    async def _paused(aid):
        return aid == QUIET
    with _reconnect_lines() as lines:
        async with _patched(_ok_tick(reads), live=[AUTO, QUIET]):
            ti._is_paused = _paused
            await _reconnect(AUTO, QUIET)
    assert reads == [], reads
    assert _poll_lines(lines) == [], lines
    assert pp._poll_state[AUTO] == held and pp._poll_state[QUIET] == idle, "allowance untouched"


async def case_two_reconnects_in_one_tick_poll_once():
    _all_polled_long_ago()
    reads: list[str] = []
    with _reconnect_lines() as lines:
        async with _patched(_ok_tick(reads), live=[AUTO]):
            await _reconnect(AUTO, AUTO)
    assert reads == [AUTO], reads
    assert len(_poll_lines(lines)) == 1, lines
    assert pp._poll_state[AUTO].last_reconnect_s is not None


async def case_reconnect_waits_for_the_poll_in_flight():
    _all_polled_long_ago()
    feed: list[str] = []
    reads: list[list[str]] = []
    gate = asyncio.Event()

    async def _tick(aid):
        reads.append(list(feed))
        if len(reads) == 1:
            await gate.wait()
        return {"outcome": decide.Outcome("ok")}
    with _reconnect_lines() as lines:
        async with _patched(_tick, live=[AUTO]):
            pp._poll_inflight.clear()
            in_flight = pp._single_flight(AUTO, "fast")
            while not reads:
                await asyncio.sleep(0)
            feed.append("sale")
            _wired()
            relay_hooks.fire_socket_reconnected(AUTO)
            await asyncio.sleep(0.3)
            assert pp._poll_state[AUTO].last_reconnect_s is None, "joining the poll in flight spends nothing"
            gate.set()
            await in_flight
            await _reconnect()
    assert reads == [[], ["sale"]], reads
    assert len(_poll_lines(lines)) == 1, lines
    assert pp._poll_state[AUTO].last_reconnect_s is not None


async def case_fleet_reconnect_runs_five_at_a_time():
    fleet = [f"89{i:02d}" for i in range(12)]
    pp._poll_state.clear()
    running, peak, reads = [0], [0], []

    async def _tick(aid):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        await asyncio.sleep(0.05)
        running[0] -= 1
        reads.append(aid)
        return {"outcome": decide.Outcome("ok")}
    async with _patched(_tick, live=fleet):
        await _reconnect(*fleet)
    assert sorted(reads) == fleet, reads
    assert peak[0] <= 5, peak


async def case_reconnect_rereads_the_tier_after_the_poll_in_flight():
    _all_polled_long_ago()
    reads: list[str] = []
    gate = asyncio.Event()

    async def _tick(aid):
        reads.append(aid)
        if len(reads) == 1:
            await gate.wait()
            DEAD[aid] = "otp_required"
            return {"outcome": decide.Outcome("dead", reason="otp_required")}
        return {"outcome": decide.Outcome("ok")}
    try:
        async with _patched(_tick, live=[AUTO]):
            pp._poll_inflight.clear()
            in_flight = pp._single_flight(AUTO, "fast")
            while not reads:
                await asyncio.sleep(0)
            _wired()
            relay_hooks.fire_socket_reconnected(AUTO)
            await asyncio.sleep(0.1)
            gate.set()
            await in_flight
            await _reconnect()
    finally:
        DEAD.pop(AUTO, None)
    assert reads == [AUTO], f"the poll in flight found the session dead: no second GET, got {reads}"


async def case_reconnect_rereads_the_tier_inside_the_fleet_limit():
    _all_polled_long_ago()
    reads: list[str] = []
    try:
        async with _patched(_ok_tick(reads), live=[AUTO]):
            pp._poll_limit = None
            sem = pp._limiter()
            for _ in range(pp._FAST_POLL_CONCURRENCY):
                await sem.acquire()
            _wired()
            relay_hooks.fire_socket_reconnected(AUTO)
            await asyncio.sleep(0.1)
            DEAD[AUTO] = "otp_required"
            for _ in range(pp._FAST_POLL_CONCURRENCY):
                sem.release()
            await _reconnect()
    finally:
        DEAD.pop(AUTO, None)
    assert reads == [], f"dead while waiting for a slot: no GET, got {reads}"


async def case_a_failing_listener_never_costs_the_purchase_poll():
    _all_polled_long_ago()
    reads: list[str] = []

    def _boom(_aid):
        raise RuntimeError("listener down")
    _wired()
    relay_hooks.socket_reconnected.insert(0, _boom)
    try:
        async with _patched(_ok_tick(reads), live=[AUTO]):
            await _reconnect(AUTO)
    finally:
        relay_hooks.socket_reconnected.remove(_boom)
    assert reads == [AUTO], reads


@contextlib.asynccontextmanager
async def _failing_feed(gate: asyncio.Event, failures: list[str]):
    async def _tick(aid):
        await gate.wait()
        raise RuntimeError("feed down")

    async def _fail(aid, *_a, **_k):
        failures.append(aid)
    saved = ti._record_failure
    ti._record_failure = _fail
    try:
        async with _patched(_tick, live=[AUTO]):
            _wired()
            yield
    finally:
        ti._record_failure = saved


async def case_reconnect_poll_failure_is_recorded():
    _all_polled_long_ago()
    gate, failures = asyncio.Event(), []
    gate.set()
    async with _failing_feed(gate, failures):
        await _reconnect(AUTO)
    assert failures == [AUTO], failures


async def case_a_joined_failure_is_recorded_once():
    _all_polled_long_ago()
    gate, failures = asyncio.Event(), []
    async with _failing_feed(gate, failures):
        relay_hooks.fire_socket_reconnected(AUTO)
        while AUTO not in pp._poll_inflight:
            await asyncio.sleep(0.01)
        joined = asyncio.ensure_future(pp._run_poll(AUTO, "fast", lambda st: decide.polled(st, time.monotonic())))
        await asyncio.sleep(0)
        gate.set()
        await joined
        await _reconnect()
    assert failures == [AUTO], failures


async def case_poll_now_failure_is_recorded_once():
    _all_polled_long_ago()
    gate, failures = asyncio.Event(), []
    async with _failing_feed(gate, failures):
        a = asyncio.ensure_future(pp.poll_now(AUTO))
        b = asyncio.ensure_future(pp.poll_now(AUTO))
        while AUTO not in pp._poll_inflight:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        gate.set()
        assert await a is None and await b is None
    assert failures == [AUTO], failures

_harness.run()
