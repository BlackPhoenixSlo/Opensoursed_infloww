#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timedelta

import test_fanvue_webhook as w
from sqlalchemy import func, select

import _harness
import event_transcoder
import events
import events_persist
import fanvue_backend
import fanvue_client
import fanvue_ids
import fanvue_poll
import fanvue_revenue_decide as decide
import fanvue_webhook as fw
import fanvue_webhook_api as api
import purchase_poll
import read_flip
import server
from db.engine import get_session
from db.models import Chat, Fan, FanvueId, FanvueWebhookEvent, Message, Transaction
from fake_fanvue import _uuid
from messages_unsent import mark_unsent

A, FAN1, FAN2 = w.A, w.FAN1, w.FAN2
_frames: list[dict] = []
_real_fanout = events._fanout


def _recording(event, **kw):
    _frames.append(event)
    return _real_fanout(event, **kw)


events._fanout = _recording


def _of(kind: str) -> list[dict]:
    return [f[kind] for f in _frames if kind in f]


async def _create(uuid: str, at: datetime, fan: str = FAN2, text: str = "hi"):
    return await w._deliver(w._env(fw.RECEIVED, w._msg_data(uuid, at, fan=fan, text=text)))


def _delete(uuid: str, fan: str = FAN2) -> dict:
    return w._env(fw.DELETED, {"uuid": uuid, "sender": "creator", "created_at": None,
                               "deleted_at": w._iso(datetime.utcnow()),
                               "fan": {"uuid": fan, "display_name": "Willow", "handle": "willow_fan"}})


def _badge(kind: str, fan: str, at: datetime, unread: int) -> dict:
    key, extra = ("read_at", {"read_messages_count": 1}) if kind == fw.READ else ("marked_at", {})
    return w._env(kind, {key: w._iso(at), "unread_messages_count": unread, **extra,
                         "fan": {"uuid": fan, "display_name": "Willow", "handle": "willow_fan"}})


async def _tombstoned(uuid: str) -> bool:
    async with get_session() as s:
        return (await s.execute(select(FanvueId.tombstoned_at).where(
            FanvueId.account_id == A, FanvueId.kind == "message", FanvueId.uuid == uuid))).scalar() is not None


async def _applied(body: dict) -> bool:
    row = await w._stored(body["id"])
    return row is not None and row.applied_at is not None


async def _chat(fan: int) -> Chat | None:
    async with get_session() as s:
        return await s.get(Chat, (A, fan))


async def _seed_chat(fan: int, unread: int) -> None:
    async with get_session() as s:
        row = await s.get(Chat, (A, fan))
        if row is None:
            s.add(Chat(account_id=A, fan_id=fan, unread_count=unread))
        else:
            row.unread_count = unread


async def _tx_count() -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count()).select_from(Transaction))).scalar_one()


@contextlib.contextmanager
def _waking():
    woken: list[tuple[str, tuple[str, ...]]] = []
    real = api.wake_revenue
    api.wake_revenue = lambda aid, ids: woken.append((aid, ids))
    try:
        yield woken
    finally:
        api.wake_revenue = real


async def case_a_delete_before_its_create_leaves_the_message_unsent_after_the_create_arrives():
    await w._ensure_account()
    w._reset()
    uuid = _uuid(0x5, 0x01)
    gone = _delete(uuid)
    assert (await w._deliver(gone)).status_code == 200 and await _applied(gone)
    assert await w._message(uuid) is None
    assert (await _create(uuid, w._day(20), text="regret")).status_code == 200
    await w._settle()
    m = await w._message(uuid)
    assert m is not None and m.is_unsent and m.unsent_reason == api.UNSENT_REASON, m
    assert await _tombstoned(uuid)
    assert w._hooked == [] and w._relay == [] and w._broadcast == [], (w._hooked, w._relay, w._broadcast)


async def case_boot_replay_of_a_create_after_its_delete_leaves_it_unsent():
    await w._ensure_account()
    boot = datetime.utcnow()
    uuid, other = _uuid(0x5, 0x02), _uuid(0x5, 0x03)
    rows = [(_delete(uuid), boot - timedelta(seconds=9)),
            (w._env(fw.RECEIVED, w._msg_data(uuid, w._day(21), text="replayed")), boot - timedelta(seconds=8)),
            (w._env(fw.RECEIVED, w._msg_data(other, w._day(21), text="kept")), boot - timedelta(seconds=7))]
    async with get_session() as s:
        for body, received in rows:
            s.add(FanvueWebhookEvent(event_id=body["id"], account_id=A, type=body["type"], raw=w._raw(body),
                                         received_at=received))
    assert await api.replay_unapplied(boot) == 3
    m, kept = await w._message(uuid), await w._message(other)
    assert m is not None and m.is_unsent and m.unsent_reason == api.UNSENT_REASON, m
    assert kept is not None and not kept.is_unsent, kept
    assert await _tombstoned(uuid) and not await _tombstoned(other)


async def case_a_delete_after_its_create_tombstones_unsends_and_evicts_it():
    await w._ensure_account()
    uuid = _uuid(0x5, 0x04)
    assert (await _create(uuid, w._day(22))).status_code == 200
    await w._settle()
    assert not (await w._message(uuid)).is_unsent
    _frames.clear()
    gone = _delete(uuid)
    assert (await w._deliver(gone)).status_code == 200 and await _applied(gone)
    await w._settle()
    m = await w._message(uuid)
    assert m.is_unsent and m.unsent_reason == api.UNSENT_REASON, m
    assert await _tombstoned(uuid)
    assert _of("chat_message_deleted") == [{"id": w._alias(uuid), "fan_id": w._fan(FAN2)}], _frames


async def case_the_echo_of_our_own_unsend_keeps_the_manual_reason():
    await w._ensure_account()
    uuid = _uuid(0x5, 0x05)
    assert (await _create(uuid, w._day(23), text="oops")).status_code == 200
    await w._settle()
    await mark_unsent(A, w._alias(uuid), fan_id=w._fan(FAN2))
    assert (await w._deliver(_delete(uuid))).status_code == 200
    assert (await w._message(uuid)).unsent_reason == "manual:chat"


async def case_a_delete_of_an_unseen_message_reserves_a_tombstoned_alias_and_writes_nothing():
    uuid = _uuid(0x5, 0x06)
    gone = _delete(uuid)
    assert (await w._deliver(gone)).status_code == 200 and await _applied(gone)
    assert fanvue_ids.lookup(A, "message", uuid) is not None and await _tombstoned(uuid)
    assert await w._message(uuid) is None


async def case_a_delete_while_the_webhook_create_is_queued_leaves_it_unsent():
    await w._ensure_account()
    w._reset()
    _frames.clear()
    uuid = _uuid(0x5, 0x07)
    reached, release = asyncio.Event(), asyncio.Event()
    real = event_transcoder.transcode_strict

    async def held(*a, **kw):
        reached.set()
        await release.wait()
        return await real(*a, **kw)

    event_transcoder.transcode_strict = held
    try:
        receiver = asyncio.create_task(_create(uuid, w._day(25), text="queued"))
        await asyncio.wait_for(reached.wait(), 30)
        assert (await w._deliver(_delete(uuid))).status_code == 200
        assert await w._message(uuid) is None and _of("chat_message_deleted") == [], _frames
        release.set()
        assert (await receiver).status_code == 200
    finally:
        event_transcoder.transcode_strict = real
    await w._settle()
    m = await w._message(uuid)
    assert m is not None and m.is_unsent and m.unsent_reason == api.UNSENT_REASON, m
    assert _of("chat_message_deleted") == [{"id": w._alias(uuid), "fan_id": w._fan(FAN2)}], _frames


async def case_a_delete_while_the_poller_write_is_queued_leaves_it_unsent():
    uuid, at = _uuid(0x5, 0x08), w._day(26)
    held: list[tuple] = []
    real = events_persist.enqueue

    def hold(account_id, event_type, persistable, event, prior):
        if (event.get("api2_chat_message") or {}).get("text") == "poll queued":
            held.append((account_id, event_type, persistable, event, prior))
        else:
            real(account_id, event_type, persistable, event, prior)

    events_persist.enqueue = hold
    try:
        async with w._pumping() as ticker:
            w.FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="poll queued")
            await ticker.tick()
            assert len(held) == 1 and await w._message(uuid) is None, held
            _frames.clear()
            assert (await w._deliver(_delete(uuid))).status_code == 200
            assert await w._message(uuid) is None and _of("chat_message_deleted") == [], _frames
            real(*held[0])
            await w._settle()
            assert not (await w._message(uuid)).is_unsent
            await ticker.tick()
    finally:
        events_persist.enqueue = real
    m = await w._message(uuid)
    assert m.is_unsent and m.unsent_reason == api.UNSENT_REASON, m
    assert _of("chat_message_deleted") == [{"id": w._alias(uuid), "fan_id": w._fan(FAN2)}], _frames


async def case_read_and_mark_unread_deliveries_flip_the_chat_row_and_the_later_one_wins():
    await w._ensure_account()
    fan = w._fan(FAN1)
    await _seed_chat(fan, 3)
    t0 = datetime.utcnow() - timedelta(minutes=10)
    steps = [
        (_badge(fw.READ, FAN1, t0, 0), 0, True),
        (_badge(fw.MARKED_UNREAD, FAN1, t0 + timedelta(seconds=20), 0), 1, True),
        (_badge(fw.READ, FAN1, t0 + timedelta(seconds=10), 0), 1, False),
        (_badge(fw.READ, FAN1, t0 + timedelta(seconds=30), 2), 2, True),
        (_badge(fw.MARKED_UNREAD, FAN1, t0 + timedelta(seconds=40), 4), 4, True),
    ]
    for body, want, flips in steps:
        _frames.clear()
        rev = (await _chat(fan)).rev
        assert (await w._deliver(body)).status_code == 200 and await _applied(body)
        row = await _chat(fan)
        assert row.unread_count == want, (body["type"], body["data"], row.unread_count, want)
        assert (row.rev != rev) == flips, (body["type"], rev, row.rev)
        assert [f["unread"] for f in _of("chat_read_changed")] == ([want] if flips else []), _frames


async def case_a_read_older_than_a_local_flip_or_a_newer_fan_message_is_ignored():
    await w._ensure_account()
    fan = w._fan(_uuid(0xF, 3))
    await _seed_chat(fan, 1)
    past = datetime.utcnow() - timedelta(minutes=5)
    read_flip._land(A, read_flip._begin(A, fan))
    assert (await w._deliver(_badge(fw.READ, _uuid(0xF, 3), past, 0))).status_code == 200
    assert (await _chat(fan)).unread_count == 1
    fan4 = w._fan(_uuid(0xF, 4))
    await _seed_chat(fan4, 2)
    async with get_session() as s:
        s.add(Fan(account_id=A, fan_id=fan4, last_message_received_at=past + timedelta(seconds=5)))
    _frames.clear()
    assert (await w._deliver(_badge(fw.READ, _uuid(0xF, 4), past, 0))).status_code == 200
    assert (await _chat(fan4)).unread_count == 2 and _of("chat_read_changed") == [], _frames


async def case_a_read_for_a_fan_we_never_saw_creates_nothing():
    stranger = _uuid(0xF, 0x77)
    body = _badge(fw.MARKED_UNREAD, stranger, datetime.utcnow(), 0)
    assert (await w._deliver(body)).status_code == 200 and await _applied(body)
    assert fanvue_ids.lookup(A, "fan", stranger) is None


async def case_mass_sent_writes_no_message_and_pulls_the_sweep_forward():
    async with w._pumping() as ticker:
        await ticker.tick()
        p = fanvue_backend.poller(A)
        assert w.CLOCK.now() - p._rotated_at < fanvue_poll.ROTATE_EVERY_S
        reads: list = []
        real = p._read

        def spy(fans, since):
            reads.append(list(fans))
            return real(fans, since)

        p._read = spy
        body = w._env(fw.MASS_SENT, {"uuid": _uuid(0x5, 0x10), "text": "hey all", "sent_at": w._iso(w._day(24))})
        async with get_session() as s:
            before = (await s.execute(select(func.count()).select_from(Message))).scalar_one()
        assert (await w._deliver(body)).status_code == 200 and await _applied(body)
        async with get_session() as s:
            assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == before
        assert w.CLOCK.now() - p._rotated_at >= fanvue_poll.ROTATE_EVERY_S
        await ticker.tick()
        assert reads, "the nudged tick swept no chat"
    assert w._relay == [] and w._broadcast == [], (w._relay, w._broadcast)


async def case_money_deliveries_wake_revenue_with_their_ids_and_bank_nothing():
    await w._ensure_account()
    cases = [
        ("creator.payment.succeeded", {"id": "FV-12345", "amount": 1000}, ("FV-12345",)),
        ("creator.refund.created", {"id": "RF-1", "payment_id": "FV-12345"}, ("RF-1", "FV-12345")),
        ("creator.dispute.created", {"id": "DP-1", "payment": {"id": "FV-9"}}, ("FV-9",)),
        ("creator.reward.reversed", {"id": "RW-1", "source_payment_id": "FV-12345"}, ()),
        ("creator.payment.pending", {"id": "FV-7", "payment_id": "FV-7"}, ()),
    ]
    before = await _tx_count()
    with _waking() as woken:
        for kind, data, ids in cases:
            body = w._env(kind, data)
            assert (await w._deliver(body)).status_code == 200 and await _applied(body)
            assert woken[-1] == (A, ids), (kind, woken)
        for kind in ("creator.follow.created", "creator.subscription.renewed", "creator.message.read_by_fan",
                     "creator.dispute.flagged"):
            body = w._env(kind, {"id": "FV-55"})
            assert (await w._deliver(body)).status_code == 200 and await _applied(body)
    assert len(woken) == len(cases), woken
    assert await _tx_count() == before


@contextlib.contextmanager
def _naps(blocking: bool):
    real = fanvue_backend.poll_sleep

    async def nap(s: float) -> None:
        until = w.CLOCK.now() + s
        if not blocking:
            w.CLOCK.skipped += s
        while w.CLOCK.now() < until:
            await asyncio.sleep(0.001)

    fanvue_backend.poll_sleep = nap
    api._woke_at.clear()
    try:
        yield
    finally:
        fanvue_backend.poll_sleep = real


async def case_the_wake_runs_one_revenue_poll_at_a_time_and_once_more_after_a_burst():
    calls: list[float] = []
    gate = asyncio.Event()
    real = purchase_poll.poll_now

    async def poll_now(aid):
        calls.append(w.CLOCK.now())
        await gate.wait()

    purchase_poll.poll_now = poll_now
    try:
        with _naps(blocking=False):
            for n in range(5):
                api.wake_revenue(A, (f"FV-{n}",))
                await asyncio.sleep(0)
            assert len(calls) == 1, calls
            gate.set()
            await asyncio.wait_for(asyncio.gather(*api._waking.values()), 5)
    finally:
        purchase_poll.poll_now = real
    assert len(calls) == 2 and calls[1] - calls[0] >= api.WAKE_SPACING_S and not api._waking, (calls, api._waking)


async def case_fifty_payments_in_ten_seconds_stay_inside_the_revenue_budget():
    await w._ensure_account()
    gets: list[float] = []
    runs: list[tuple[float, int]] = []
    transport, real = fanvue_backend.transport, purchase_poll.poll_now

    class Counting:
        def request(self, method, url, *a, **k):
            if "/insights/earnings" in str(url):
                gets.append(w.CLOCK.now())
            return transport.request(method, url, *a, **k)

    async def poll_now(aid):
        start, n = w.CLOCK.now(), len(gets)
        await fanvue_backend.revenue_tick(aid)
        runs.append((start, len(gets) - n))

    fanvue_backend.transport, purchase_poll.poll_now = Counting(), poll_now
    fanvue_backend._pool.pop(A, None)
    try:
        with _naps(blocking=True):
            for n in range(50):
                assert (await w._deliver(w._env("creator.payment.succeeded", {"id": f"FV-50{n:02d}"}))).status_code == 200
                w.CLOCK.skipped += 0.2
            for _ in range(400):
                if not api._waking:
                    break
                w.CLOCK.skipped += 0.25
                await asyncio.sleep(0.005)
    finally:
        fanvue_backend.transport, purchase_poll.poll_now = transport, real
        fanvue_backend._pool.pop(A, None)
    assert not api._waking and len(runs) == 2, runs
    assert runs[1][0] - runs[0][0] >= api.WAKE_SPACING_S, runs
    assert all(0 < n <= decide.CALL_REQUESTS for _, n in runs), runs
    p3 = fanvue_client.DEFAULT_LIMIT * fanvue_client.SHARES[fanvue_client.P3] // sum(fanvue_client.SHARES)
    assert len(gets) <= p3 and all(sum(1 for t in gets if s <= t < s + fanvue_client.WINDOW_S) <= p3 for s in gets), gets


async def case_a_read_that_failed_to_land_applies_when_it_comes_again():
    await w._ensure_account()
    fan = w._fan(FAN1)
    await _seed_chat(fan, 3)
    at = w._iso(datetime.utcnow() - timedelta(minutes=1))
    real = read_flip.set_local_unread

    async def failed(*_a, **_k):
        return False

    read_flip.set_local_unread = failed
    try:
        await api._read_state(A, FAN1, 0, at)
    finally:
        read_flip.set_local_unread = real
    assert (await _chat(fan)).unread_count == 3
    await api._read_state(A, FAN1, 0, at)
    assert (await _chat(fan)).unread_count == 0


class _Naps(w._Ticker):
    def __init__(self) -> None:
        super().__init__()
        self.naps: list[float] = []

    async def sleep(self, s: float) -> None:
        self.naps.append(s)
        await super().sleep(s)


async def case_a_burst_of_deliveries_leaves_the_idle_beat_unchanged():
    await w._ensure_account()
    ticker = _Naps()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        await ticker.tick()
        w.CLOCK.skipped += fanvue_poll.IDLE_AFTER_S + 1
        await ticker.tick()
        assert ticker.naps[-1] == fanvue_poll.IDLE_TICK_S, ticker.naps
        ticker.naps.clear()
        fan = w._fan(FAN1)
        burst = [_badge(fw.READ, FAN1, datetime.utcnow(), 0), _badge(fw.MARKED_UNREAD, FAN1, datetime.utcnow(), 0),
                 w._env(fw.MASS_SENT, {"uuid": _uuid(0x5, 0x20)}), _delete(_uuid(0x5, 0x21)),
                 w._env("creator.follow.created", {})]
        burst += [w._env("creator.payment.succeeded", {"id": f"FV-{n}"}) for n in range(10)]
        await _seed_chat(fan, 0)
        with _waking():
            for body in burst:
                assert (await w._deliver(body)).status_code == 200
        await w._settle()
        assert ticker.naps == [], ticker.naps
        await ticker.tick()
        await ticker.tick()
        assert ticker.naps == [fanvue_poll.IDLE_TICK_S] * 2, ticker.naps
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


_harness.run()
