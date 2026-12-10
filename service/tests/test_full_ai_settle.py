#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

from _full_ai_fixtures import KIND, _msg  # noqa: E402
from _full_ai_live_fixtures import leases, live_rows, payload, seed_live, world  # noqa: E402
import automation_executor as ax  # noqa: E402
from automations import full_ai_live  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AiDecision, Message, ScheduledJob  # noqa: E402
import webhook_dispatch as wd  # noqa: E402

CHAT = {"typing_sign": False, "typing_notification": False}


async def _jobs(aid):
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == KIND,
            ScheduledJob.status == "pending").order_by(ScheduledJob.id))).scalars())


async def _bubbles(aid, fan, mid, ages):
    now = datetime.utcnow()
    for i, age in enumerate(ages):
        await _msg(aid, fan, mid + i, "in", f"bubble {i} hey", now - timedelta(seconds=age))
    return now - timedelta(seconds=ages[-1])


async def _clock(aid, seconds):
    back = timedelta(seconds=seconds)
    async with get_session() as s:
        for m in (await s.execute(select(Message).where(Message.account_id == aid))).scalars():
            m.created_at -= back
        for j in (await s.execute(select(ScheduledJob).where(
                ScheduledJob.account_id == aid, ScheduledJob.status == "pending"))).scalars():
            j.run_at -= back


async def case_dispatched_requeue_one_reply():
    aid, fan, mid = "settle_dispatch", 804, 9931
    await seed_live(aid, CHAT)
    newest = await _bubbles(aid, fan, mid, (6, 4.5, 3))
    with world(settle=True) as w, patch.object(wd, "_schedule_wake"):
        for i in range(3):
            await wd.on_inbound_message(aid, fan, mid + i)
        (orig,) = await _jobs(aid)
        async with get_session() as s:
            await s.execute(update(ScheduledJob).where(ScheduledJob.id == orig.id)
                            .values(run_at=datetime.utcnow() - timedelta(seconds=1)))
        res = await ax.run_once(aid, KIND)
        assert (res["status"], res.get("skipped")) == ("ok", "settle"), res
        (job,) = await _jobs(aid)
        assert job.id != orig.id and json.loads(job.payload_json) == json.loads(orig.payload_json), job.payload_json
        off = (job.run_at - (newest + timedelta(seconds=8))).total_seconds()
        assert abs(off) < 1.0, (job.run_at, newest, off)
        assert w.of.calls == 0 and not await live_rows(aid) and not await leases(aid)
        assert await ax.run_once(aid, KIND) == {"status": "skipped", "reason": "no_job"}
        await _clock(aid, 6)
        res = await ax.run_once(aid, KIND)
        assert (res["status"], res.get("row_status")) == ("ok", "sent"), res
        assert await ax.run_once(aid, KIND) == {"status": "skipped", "reason": "no_job"}
    (row,) = await live_rows(aid)
    assert row.trigger_key == str(mid + 2) and w.of.calls == len(json.loads(row.reply_json)["parts"]), (
        row.trigger_key, w.of.calls)
    assert not await _jobs(aid)


async def case_mid_burst_young_waits():
    aid, fan, a = "settle_midburst", 805, 9941
    rid = await seed_live(aid, CHAT)
    now = datetime.utcnow()
    t = now - timedelta(minutes=5)
    await _msg(aid, fan, a, "in", "hey", t)
    async with get_session() as s:
        s.add(AiDecision(account_id=aid, fan_id=fan, mode="live", trigger_kind="inbound", trigger_key=str(a),
                         route="chat", heat=1, route_row="otherwise", question_version="x", status="sent",
                         created_at=t, updated_at=t))
    await _msg(aid, fan, a + 1, "out", "omg hiii", now - timedelta(seconds=4), automation_kind=KIND)
    young = now - timedelta(seconds=2)
    await _msg(aid, fan, a + 2, "in", "u there?", young)
    await _msg(aid, fan, a + 3, "out", "just got out of the shower", now - timedelta(seconds=1), automation_kind=KIND)
    pl = payload(fan, a + 2, rid)
    with world(settle=True) as w, patch.object(wd, "_schedule_wake"):
        res = await full_ai_live.run(aid, pl, run_id=0)
    assert res == {"skipped": "settle"} and w.of.calls == 0, (res, w.of.calls)
    (job,) = await _jobs(aid)
    assert json.loads(job.payload_json) == pl, job.payload_json
    off = (job.run_at - (young + timedelta(seconds=8))).total_seconds()
    assert abs(off) < 1.0, (job.run_at, young, off)
    assert len(await live_rows(aid)) == 1 and not await leases(aid)


async def case_cap_45s_replies():
    aid, fan, mid = "settle_cap", 802, 9911
    rid = await seed_live(aid, CHAT)
    await _bubbles(aid, fan, mid, (50, 30, 2))
    with world(settle=True) as w, patch.object(wd, "_schedule_wake"):
        res = await full_ai_live.run(aid, payload(fan, mid + 2, rid), run_id=0)
    assert res.get("row_status") == "sent" and w.of.calls >= 1, res
    assert not await _jobs(aid), [(j.run_at, j.payload_json) for j in await _jobs(aid)]


async def case_quiet_at_due_no_extra_delay():
    aid, fan, mid = "settle_quiet", 803, 9921
    rid = await seed_live(aid, CHAT)
    await _bubbles(aid, fan, mid, (14, 12, 10))
    with world(settle=True) as w, patch.object(wd, "_schedule_wake"):
        res = await full_ai_live.run(aid, payload(fan, mid + 2, rid), run_id=0)
    assert res.get("row_status") == "sent" and w.of.calls >= 1, res
    assert not await _jobs(aid), [(j.run_at, j.payload_json) for j in await _jobs(aid)]


_harness.run()
