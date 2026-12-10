#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

from _full_ai_fixtures import KIND, _msg  # noqa: E402
from _full_ai_live_fixtures import LiveOF, dm, live_rows, out_rows, payload, seed_live, world  # noqa: E402
from automations import full_ai_live, full_ai_test  # noqa: E402
from automations.full_ai_sell import Pick  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Message, ScheduledJob  # noqa: E402

os.environ.setdefault("NANOGPT_API_KEY", "test-nanogpt-house-key")
os.environ.setdefault("OPENROUTER_API_KEY", "test-openrouter-house-key")
OFFER_COLS = ("offer_price_cents", "offer_list_cents", "offer_media_json", "offer_item_ref")
PICK = Pick(ref=711, media=(711, 712), previews=(701,), price_cents=1500, list_cents=1500,
            subject="any", format="photo", lane="paid", facts={})


@contextlib.contextmanager
def _patched(obj, name, value):
    real = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, real)


@contextlib.contextmanager
def _offer(calls: list):
    real = full_ai_test.send

    def send(row, parts, pick=None, **kw):
        return real(row, parts, pick or PICK, **kw)

    async def ppv(client, look):
        calls.append(look.bubble)
        return {"id": 9_800_000_000_001, "attributed": True, "offer_dropped": None, "unknown": False}
    with _patched(full_ai_live.full_ai_test, "send", send), \
            _patched(full_ai_live, "BUBBLE_SENDERS", {**full_ai_live.BUBBLE_SENDERS, "ppv": ppv}):
        yield


def _after_first(coro_fn):
    loop = asyncio.get_running_loop()

    def after(call, _text):
        if call == 1:
            asyncio.run_coroutine_threadsafe(coro_fn(), loop).result()
    return LiveOF(after=after)


async def _run(aid, fan, mid, rid, of):
    with world(of=of) as w:
        res = await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
    return res, w


async def _queued(aid: str) -> list[int]:
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == KIND,
            ScheduledJob.status == "pending"))).scalars().all()
    return [json.loads(p)["anchor"] for p in jobs]


def _reply(row) -> dict:
    return json.loads(row.reply_json)


async def case_dm_mid_burst_drops_ppv():
    aid, fan, mid = "fa_bo_ppv", 801, 10101
    rid = await seed_live(aid)
    await dm(aid, fan, mid)
    calls = []
    with _offer(calls):
        res, w = await _run(aid, fan, mid, rid, _after_first(
            lambda: _msg(aid, fan, mid + 1, "in", "wait what", datetime.utcnow())))
    (row,) = await live_rows(aid)
    reply = _reply(row)
    n = len(reply["parts"])
    assert n >= 2 and "ppv" in reply["parts"][-1], reply["parts"]
    assert calls == [] and "message_id" not in reply["parts"][-1], calls
    assert (row.status, w.of.calls, len(await out_rows(aid, fan))) == ("sent", n - 1, n - 1), row.status
    assert reply["cut"] == {"check": "mid_burst", "reason": "fan_spoke", "index": n - 1}, reply["cut"]
    assert reply["offer_dropped"] == "stood_down", reply.get("offer_dropped")
    assert all(getattr(row, c) is None for c in OFFER_COLS), [getattr(row, c) for c in OFFER_COLS]
    assert await _queued(aid) == [mid + 1]


@contextlib.contextmanager
def _gif(calls: list):
    real = full_ai_test.send

    def send(row, parts, pick=None, **kw):
        real(row, parts, pick, **kw)
        row["reply_json"]["parts"].append({"gif": "g1"})

    async def gif(client, look):
        calls.append(look.bubble)
        return {"id": 9_800_000_000_002, "attributed": True, "offer_dropped": None, "unknown": False}
    with _patched(full_ai_live.full_ai_test, "send", send), \
            _patched(full_ai_live, "BUBBLE_SENDERS", {**full_ai_live.BUBBLE_SENDERS, "gif": gif}):
        yield


async def case_dm_mid_burst_drops_gif():
    aid, fan, mid = "fa_bo_gif", 806, 10601
    rid = await seed_live(aid)
    await dm(aid, fan, mid)
    calls = []
    with _gif(calls):
        res, w = await _run(aid, fan, mid, rid, _after_first(
            lambda: _msg(aid, fan, mid + 1, "in", "hm?", datetime.utcnow())))
    (row,) = await live_rows(aid)
    reply = _reply(row)
    n = len(reply["parts"])
    assert n >= 2 and "gif" in reply["parts"][-1] and calls == [], (reply["parts"], calls)
    assert (row.status, w.of.calls) == ("sent", n - 1), row.status
    assert reply["cut"] == {"check": "mid_burst", "reason": "fan_spoke", "index": n - 1}, reply["cut"]
    assert await _queued(aid) == [mid + 1]


async def case_dm_mid_burst_text_still_sent():
    aid, fan, mid = "fa_bo_text", 802, 10201
    rid = await seed_live(aid)
    await dm(aid, fan, mid)
    res, w = await _run(aid, fan, mid, rid, _after_first(
        lambda: _msg(aid, fan, mid + 1, "in", "lol", datetime.utcnow())))
    (row,) = await live_rows(aid)
    n = len(_reply(row)["parts"])
    assert n >= 2 and (row.status, w.of.calls, len(await out_rows(aid, fan))) == ("sent", n, n), row.status
    assert "cut" not in _reply(row)
    assert await _queued(aid) == [mid + 1]


async def case_no_dm_ppv_goes():
    aid, fan, mid = "fa_bo_quiet", 803, 10301
    rid = await seed_live(aid)
    await dm(aid, fan, mid)
    calls = []
    with _offer(calls):
        res, w = await _run(aid, fan, mid, rid, LiveOF())
    (row,) = await live_rows(aid)
    assert len(calls) == 1 and row.status == "sent" and "cut" not in _reply(row), _reply(row)
    assert row.offer_price_cents == 1500 and "offer_dropped" not in _reply(row)


async def case_tip_mid_burst_stops():
    aid, fan, mid = "fa_bo_tip", 804, 10401
    rid = await seed_live(aid)
    await dm(aid, fan, mid)
    res, w = await _run(aid, fan, mid, rid, _after_first(
        lambda: _msg(aid, fan, mid + 1, "in", "", datetime.utcnow(), is_tip=True, price_cents=2000)))
    (row,) = await live_rows(aid)
    reply = _reply(row)
    assert len(reply["parts"]) >= 2 and (row.status, w.of.calls) == ("sent", 1), (row.status, w.of.calls)
    assert reply["cut"] == {"check": "mid_burst", "reason": "fan_money", "index": 1}, reply.get("cut")
    assert await _queued(aid) == [mid + 1]


async def case_purchase_mid_burst_stops():
    aid, fan, mid = "fa_bo_buy", 805, 10501
    rid = await seed_live(aid)
    old = 10500
    await _msg(aid, fan, old, "out", "for u", datetime.utcnow() - timedelta(hours=2), price_cents=1000,
               automation_kind=KIND)
    await dm(aid, fan, mid)

    async def bought():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fan,
                                                  Message.message_id == old).values(purchased_at=datetime.utcnow()))
    res, w = await _run(aid, fan, mid, rid, _after_first(bought))
    (row,) = await live_rows(aid)
    reply = _reply(row)
    assert len(reply["parts"]) >= 2 and (row.status, w.of.calls) == ("sent", 1), (row.status, w.of.calls)
    assert reply["cut"] == {"check": "mid_burst", "reason": "purchased", "index": 1}, reply.get("cut")
    assert await _queued(aid) == []


_harness.run()
