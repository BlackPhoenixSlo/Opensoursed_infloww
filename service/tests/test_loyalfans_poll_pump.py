#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import functools  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import httpx  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import accounts as account_registry  # noqa: E402
import automation_executor  # noqa: E402
import event_transcoder  # noqa: E402
import events_persist  # noqa: E402
import loyalfans_backend  # noqa: E402
import of_ws  # noqa: E402
import platforms  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import get_session  # noqa: E402
from event_transcode_decide import REPLAY  # noqa: E402
from db.models import Account, AccountAiConfig, AutomationRule, Chat, Fan, Message, ScheduledJob  # noqa: E402
import loyalfans_ids  # noqa: E402
import loyalfans_poll  # noqa: E402
from loyalfans_poll import LoyalFansPoller  # noqa: E402
from loyalfans_socket import LoyalFansSocket  # noqa: E402
from test_loyalfans_client import rig  # noqa: E402
from test_loyalfans_poll import Town  # noqa: E402
from test_loyalfans_shim import fan, shim  # noqa: E402

_harness.make_client()
import send_ops  # noqa: E402
import server  # noqa: E402

KEY = platforms.LOYALFANS.key
WORDS = "welcome_chatter_for_info"


class _Ticks:
    def __init__(self, clock) -> None:
        self.clock, self.parked, self.go = clock, asyncio.Event(), asyncio.Event()

    async def sleep(self, seconds: float) -> None:
        self.parked.set()
        await self.go.wait()
        self.go.clear()
        self.clock.t += seconds

    async def quiet(self) -> None:
        await asyncio.wait_for(self.parked.wait(), 30)

    async def tick(self, times: int = 1) -> None:
        for _ in range(times):
            await self.quiet()
            self.parked.clear()
            self.go.set()
            await self.quiet()


async def _until(pred, label: str) -> None:
    for _ in range(500):
        if await pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {label}")


async def _rows(aid: str) -> list[Message]:
    async with get_session() as s:
        return list((await s.execute(select(Message).where(Message.account_id == aid)
                                     .order_by(Message.message_id))).scalars())


async def _jobs(aid: str) -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count(ScheduledJob.id)).where(ScheduledJob.account_id == aid))).scalar_one()


@contextlib.asynccontextmanager
async def _pumping():
    with rig() as r:
        w = Town(r)
        r.site.routes = w
        for n in range(1, 6):
            w.say(fan(n), n)
            w.creator_reads_on_the_site(fan(n))
        client = shim(r)
        aid = client.account_id
        fans = [int(client.fan_alias(fan(n))) for n in (1, 2)]
        async with get_session() as s:
            s.add(Account(id=aid, nickname=aid))
            await s.flush()
            s.add_all(Fan(account_id=aid, fan_id=f) for f in fans)
            s.add(AccountAiConfig(account_id=aid, webhook_config_json=json.dumps({"enabled": True})))
            s.add(AutomationRule(account_id=aid, name=WORDS, kind=WORDS, trigger_json="{}", steps_json="{}"))
        ticks = _Ticks(r.clock)
        poller = functools.partial(LoyalFansPoller, clock=r.clock, now=r.clock, sleep=ticks.sleep)

        def pooled(account_id):
            return loyalfans_backend._pool.setdefault(account_id, client)

        hooked: list[int] = []
        real = webhook_dispatch.on_inbound_message

        async def spy(account_id, fan_id, message_id):
            await real(account_id, fan_id, message_id)
            hooked.append(message_id)

        async def no_line(*_a):
            await asyncio.Event().wait()

        assert events_persist.start_persist_worker(), "persist worker already running"
        with patch.object(LoyalFansSocket, "_dial", no_line), tempfile.TemporaryDirectory(prefix="loyalfans_pump_") as home, \
                patch.multiple(account_registry, get_platform=lambda _aid: KEY, ACCOUNTS_DIR=Path(home),
                               get_account=lambda a: {"id": a, "nickname": a}), \
                patch.multiple(loyalfans_backend, get_client=pooled, LoyalFansPoller=poller), \
                patch.object(webhook_dispatch, "on_inbound_message", spy):
            account_registry.account_dir(aid).mkdir()
            server._start_account_pump(aid)
            try:
                await ticks.quiet()
                yield w, client, ticks, hooked
            finally:
                task = server._account_pumps[aid]
                server._stop_account_pump(aid)
                await asyncio.gather(task, return_exceptions=True)
                loyalfans_poll._LIVE.clear()
                loyalfans_backend._pool.clear()
                await events_persist.stop_persist_worker()


async def case_one_row_per_message_a_second_tick_adds_none_and_no_automation_starts():
    async with _pumping() as (w, client, ticks, hooked):
        aid = client.account_id
        assert await _rows(aid) == [], "the first run stored the inbox"
        w.new.clear()
        w.say(fan(1), 20)
        w.say(fan(1), 21, own=True)
        w.say(fan(2), 22)
        await ticks.tick()

        async def landed():
            return len(await _rows(aid)) == 3 and len(hooked) == 2

        await _until(landed, "three rows and two inbound hooks")
        one, two = (int(client.fan_alias(fan(n))) for n in (1, 2))
        rows = await _rows(aid)
        assert [(r.fan_id, r.direction) for r in rows] == [(one, "in"), (one, "out"), (two, "in")], rows
        assert [loyalfans_ids.message_uid(aid, r.message_id) for r in rows] == w.new
        assert not any(r.price_cents or r.is_paid or r.is_tip for r in rows), rows
        await ticks.tick(3)
        assert len(await _rows(aid)) == 3 and len(hooked) == 2, hooked
        assert await _jobs(aid) == 0, "an automation was enqueued"


async def case_the_live_connection_goes_after_a_failed_tick_and_comes_back():
    async with _pumping() as (w, client, ticks, _hooked):
        aid = client.account_id
        assert of_ws.connected_since(aid) is not None
        w.broken["inbox", None] = (429, {"error": "slow down"})
        await ticks.tick()
        assert of_ws.connected_since(aid) is None
        w.broken.clear()
        await ticks.tick()
        assert of_ws.connected_since(aid) is not None


async def case_a_pump_restart_inside_a_burst_broadcasts_no_taken_message_twice():
    async with _pumping() as (w, client, ticks, hooked):
        aid = client.account_id
        w.new.clear()
        for second in (20, 21, 22):
            w.say(fan(1), second)
        begun, taken, left_open, held, hold = [], [], [], asyncio.Event(), True
        broadcast, events = server._broadcast_event, LoyalFansPoller.events

        async def holding(event):
            message = event.get("api2_chat_message")
            if message is not None:
                begun.append(message["id"])
                if hold and len(begun) == 2:
                    held.set()
                    await asyncio.Event().wait()
            await broadcast(event)
            if message is not None:
                taken.append(message["id"])

        def kept(poller):
            left_open.append(events(poller))
            return left_open[-1]

        with patch.object(server, "_broadcast_event", holding), patch.object(LoyalFansPoller, "events", kept):
            server._restart_account_pump(aid)
            await asyncio.wait_for(held.wait(), 30)
            hold = False
            ticks.parked.clear()
            server._restart_account_pump(aid)
            await ticks.quiet()
            await ticks.tick(2)
        first, second, third = w.new
        assert [loyalfans_ids.message_uid(aid, m) for m in begun] == [first, second, second, third]
        assert [loyalfans_ids.message_uid(aid, m) for m in taken] == w.new

        async def landed():
            return len(await _rows(aid)) == 3 and len(hooked) == 3

        await _until(landed, "three rows and three inbound hooks")
        await left_open[0].aclose()


async def case_a_pump_restart_after_a_failed_write_stores_the_message_and_tells_nobody_twice():
    async with _pumping() as (w, client, ticks, _hooked):
        aid = client.account_id
        w.new.clear()
        w.say(fan(1), 20)
        writing, fail, told = asyncio.Event(), asyncio.Event(), []
        store, broadcast = event_transcoder._transcode_chat_message, server._broadcast_event

        async def failing(*a, **kw):
            if not fail.is_set():
                writing.set()
                await fail.wait()
                raise RuntimeError("database is locked")
            return await store(*a, **kw)

        async def noting(event):
            if "api2_chat_message" in event:
                told.append(bool(event.get(REPLAY)))
            await broadcast(event)

        with patch.object(event_transcoder, "_transcode_chat_message", failing), \
                patch.object(server, "_broadcast_event", noting):
            await ticks.tick()
            await asyncio.wait_for(writing.wait(), 30)
            fail.set()

            async def failed():
                return not events_persist.queued_message_ids(aid)

            await _until(failed, "the failed write")
            ticks.parked.clear()
            server._restart_account_pump(aid)
            await ticks.quiet()
            await ticks.tick()

            async def landed():
                return len(await _rows(aid)) == 1

            await _until(landed, "the row")
        assert told == [False, True], told


async def _unread(aid: str, fan_id: int) -> int | None:
    async with get_session() as s:
        return (await s.execute(select(Chat.unread_count).where(Chat.account_id == aid, Chat.fan_id == fan_id))).scalar()


async def case_a_late_unlock_of_our_message_is_booked_paid_when_the_chat_is_opened():
    async with _pumping() as (w, client, ticks, hooked):
        aid, one = client.account_id, int(client.fan_alias(fan(1)))
        uid = w.say(fan(1), 20, own=True)
        w.money[uid] = {"is_lcm": True, "is_locked": True, "price": 1}

        async def paid():
            return [(loyalfans_ids.message_uid(aid, r.message_id), r.is_paid) for r in await _rows(aid) if r.price_cents]

        async def stored():
            return await paid() == [(uid, False)]

        async def flipped():
            return await paid() == [(uid, True)]

        await ticks.tick()
        await _until(stored, "the locked row")
        unread = await _unread(aid, one)
        w.unlock(fan(1), uid, 200)
        await ticks.tick(3)
        assert await stored(), "the poller books the unlock by itself now"
        with patch.dict(os.environ, ALLOW_ANONYMOUS_ADMIN="1"):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://t",
                                         headers={"X-Account-Id": aid}) as app:
                opened = await app.get(f"/api/of/v2/chats/{one}/messages")
        assert opened.status_code == 200, opened.text
        await _until(flipped, "the paid row")
        assert (await _unread(aid, one), hooked, await _jobs(aid)) == (unread, [], 0)


async def case_a_state_file_unreadable_for_a_moment_is_read_again_and_costs_no_message():
    async with _pumping() as (w, client, ticks, _hooked):
        aid = client.account_id
        task = server._account_pumps[aid]
        server._stop_account_pump(aid)
        await asyncio.gather(task, return_exceptions=True)
        path, = loyalfans_poll._LIVE
        loyalfans_poll._LIVE.clear()
        w.new.clear()
        w.say(fan(1), 20)
        refusals, naps, dead, read, sleep = [], [], [], Path.read_bytes, asyncio.sleep

        def sick(p):
            if p == path and not refusals:
                refusals.append(p)
                raise OSError(5, "synthetic")
            return read(p)

        async def quick(seconds, *a):
            if seconds == 10:
                naps.append(seconds)
            await sleep(0 if seconds == 10 else seconds, *a)

        async def noted(*a, **_kw):
            dead.append(a)

        ticks.parked.clear()
        with patch.object(Path, "read_bytes", sick), patch.object(asyncio, "sleep", quick), \
                patch.object(server.account_health, "mark_session_dead", noted):
            server._start_account_pump(aid)
            await ticks.quiet()
            await ticks.tick()

            async def landed():
                return len(await _rows(aid)) == 1

            await _until(landed, "the message that waited")
        assert (len(refusals), naps, dead) == (1, [10], [])
        assert [loyalfans_ids.message_uid(aid, r.message_id) for r in await _rows(aid)] == w.new


async def case_a_message_the_full_queue_drops_twice_still_ends_stored_and_unread():
    async with _pumping() as (w, client, ticks, _hooked):
        aid, one = client.account_id, int(client.fan_alias(fan(1)))
        w.new.clear()
        w.say(fan(1), 20)
        lines: list[str] = []
        grab = logging.Handler()
        grab.emit = lambda record: lines.append(record.getMessage())
        root = logging.getLogger("of-relay")
        root.addHandler(grab)
        try:
            before, stored_by_then = events_persist._persist_dm_drops, []
            hand_over = loyalfans_backend._hand_over

            async def noting(*a):
                stored_by_then.append(len(await _rows(aid)))
                await hand_over(*a)

            with patch.object(events_persist._persist_queue, "maxsize", 0), \
                    patch.object(loyalfans_backend, "_hand_over", noting):
                await ticks.tick(3)
            assert events_persist._persist_dm_drops == before + 2, "the queue did not drop the message twice"
            assert stored_by_then == [0], "a scrape stored the dropped message silently"

            async def landed():
                return len(await _rows(aid)) == 1

            await _until(landed, "the row")
            await ticks.tick(2)
        finally:
            root.removeHandler(grab)
        assert [loyalfans_ids.message_uid(aid, r.message_id) for r in await _rows(aid)] == w.new
        assert await _unread(aid, one) == 1, "the message is stored but nobody is told"
        assert not [line for line in lines if line.startswith("ALERT")], lines
        assert await _jobs(aid) == 0, "the drop enqueued a scrape"


async def case_no_road_makes_an_automation_row_for_a_loyalfans_creator():
    async with _pumping() as (_w, client, _ticks, _hooked):
        aid, one = client.account_id, int(client.fan_alias(fan(1)))
        assert await webhook_dispatch.enqueue_fan_scrape(aid, one, events_persist.DM_DROPPED_SOURCE) is False
        await automation_executor._materialize_due_rules()
        await automation_executor.park_restore([aid], datetime.utcnow())
        for kind in (WORDS, "scrape_fan", "scrape_chats", "full_ai_chat", "send_message", "scheduled_send", "gen_info"):
            try:
                await automation_executor.enqueue_job(aid, kind, payload={"fan_ids": [one]})
            except send_ops.SendRefused as e:
                assert e.status_code == 501, (kind, e)
            else:
                raise AssertionError(f"{kind} was enqueued")
        assert await _jobs(aid) == 0


async def case_a_job_row_that_is_already_there_sends_a_loyalfans_fan_nothing():
    async with _pumping() as (_w, client, _ticks, _hooked):
        aid, one = client.account_id, int(client.fan_alias(fan(1)))
        async with get_session() as s:
            row = ScheduledJob(account_id=aid, kind="scheduled_send", run_at=datetime.utcnow() - timedelta(minutes=1),
                               payload_json=json.dumps({"fan_id": one, "text": "hi", "send_purpose": "manual"}))
            s.add(row)
            await s.flush()
            job_id = row.id
        sent: list = []
        with patch.object(client, "send_message", lambda *a, **_kw: sent.append(a) or {"id": 1}), \
                patch.object(automation_executor, "_make_client", lambda *_a: client):
            out = await automation_executor.run_once(aid, "scheduled_send")
        assert sent == [], "a stored job texted the fan"
        assert (out["status"], out["reason"], out["job_id"]) == ("skipped", platforms.UNPROVEN_KIND, job_id), out
        async with get_session() as s:
            assert (await s.get(ScheduledJob, job_id)).status not in ("pending", "running"), "the row can run again"


async def case_the_first_kind_to_open_opens_no_other():
    opened = dataclasses.replace(platforms.LOYALFANS, open_kinds=frozenset({"scrape_chats"}))
    async with _pumping() as (_w, client, _ticks, _hooked):
        aid, one = client.account_id, int(client.fan_alias(fan(1)))
        async with get_session() as s:
            s.add_all(AutomationRule(account_id=aid, name=kind, kind=kind, trigger_json='{"every_seconds": 3600}',
                                     steps_json="{}") for kind in ("full_ai_chat", "send_followup"))
        with patch.dict(platforms._BY_KEY, {KEY: opened}):
            await automation_executor.park_restore([aid], datetime.utcnow())
            assert await _jobs(aid) == 0, "a restore made a row for a closed kind"
            asked: list[str] = []
            real = automation_executor.enqueue_job

            async def noting(account_id, kind, **kw):
                asked.append(kind)
                return await real(account_id, kind, **kw)

            with patch.object(automation_executor, "enqueue_job", noting), \
                    patch.object(webhook_dispatch, "burst_refusal", lambda *_a: None):
                await webhook_dispatch.on_inbound_message(aid, one, 1)
                assert await webhook_dispatch.enqueue_fan_scrape(aid, one, events_persist.DM_DROPPED_SOURCE) is False
            assert asked == [], asked
            for kind in (WORDS, "full_ai_chat", "scrape_fan"):
                try:
                    await real(aid, kind, payload={"fan_ids": [one]})
                except send_ops.SendRefused as e:
                    assert e.status_code == 501, (kind, e)
                else:
                    raise AssertionError(f"{kind} was enqueued")
            await real(aid, "scrape_chats", run_at=datetime.utcnow() + timedelta(days=1))
        assert await _jobs(aid) == 1, "the open kind was refused"


_harness.run()
