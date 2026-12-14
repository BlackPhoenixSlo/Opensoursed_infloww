#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
from datetime import datetime  # noqa: E402
from itertools import count  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

import auto_mute_wiring  # noqa: E402,F401
import automation_executor as ax  # noqa: E402
import relay_hooks  # noqa: E402
from automations import auto_mute_never_buyers as amn  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AutoMute, Fan, MassRun, Message, ScrapeHistory, Transaction, User, UserAccount, UserSetting,
)

_REAL_PACED = ax.of_write_paced
_REAL_MAKE_CLIENT = ax._make_client
_REAL_BUDGET = amn._MAX_WRITES_PER_RUN
_IDS = count(1)
_MSG = count(5_000_000)
PURPOSES: list = []
FIRED: list = []
_PACED = {"in": False}
BEFORE: list = []


class FakeOF:
    def __init__(self, *, refuse=False, during=None, raise_on=()):
        self.calls: list[tuple] = []
        self.refuse = refuse
        self.during = during
        self.raise_on = set(raise_on)

    def _call(self, name, fan):
        assert _PACED["in"], f"{name} outside of_write_paced"
        self.calls.append((name, int(fan)))
        if self.during is not None:
            self.during(name, int(fan))
        if int(fan) in self.raise_on:
            raise RuntimeError("connection dropped")
        refused = self.refuse is True or (isinstance(self.refuse, set) and int(fan) in self.refuse)
        return {"success": False} if refused else {"success": True}

    def mute_chat(self, chat_id):
        return self._call("mute_chat", chat_id)

    def unmute_chat(self, chat_id):
        return self._call("unmute_chat", chat_id)


async def _unpaced(account_id, fn, **kw):
    PURPOSES.append(kw.get("send_purpose"))
    _PACED["in"] = True
    if BEFORE:
        await BEFORE.pop(0)()
    try:
        return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})
    finally:
        _PACED["in"] = False


def _record(aid, chat_id, muted):
    FIRED.append((aid, int(chat_id), muted))


def _use(fake):
    ax._make_client = lambda account_id: fake
    ax.of_write_paced = _unpaced
    PURPOSES.clear()
    FIRED.clear()
    BEFORE.clear()
    relay_hooks.mute.append(_record)
    return fake


def _restore():
    ax._make_client = _REAL_MAKE_CLIENT
    ax.of_write_paced = _REAL_PACED
    amn._MAX_WRITES_PER_RUN = _REAL_BUDGET
    if _record in relay_hooks.mute:
        relay_hooks.mute.remove(_record)


async def _account(settings: dict | None = None) -> str:
    n = next(_IDS)
    aid = f"amn_{n}"
    async with get_session() as s:
        s.add(Account(id=aid))
        if settings is not None:
            uid = f"amn_owner_{n}"
            s.add(User(id=uid, username=uid, password="x"))
            await s.flush()
            s.add(UserAccount(user_id=uid, account_id=aid))
            s.add(UserSetting(user_id=uid, tab="messaging", config_json=json.dumps(settings)))
    return aid


async def _fan(aid, fid, *, ppvs=50, bought=0, mass=0, **kw):
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fid, **kw))
        run = None
        if mass:
            run = MassRun(account_id=aid)
            s.add(run)
            await s.flush()
        for i in range(ppvs + mass):
            s.add(Message(account_id=aid, fan_id=fid, message_id=next(_MSG), direction="out", price_cents=1000,
                          is_paid=i < bought, mass_run_id=run.id if i >= ppvs else None,
                          created_at=datetime(2026, 12, 1)))


async def _tip(aid, fid, cents=500, status="cleared"):
    async with get_session() as s:
        s.add(Transaction(account_id=aid, fan_id=fid, kind="tip", amount_cents=cents, status=status,
                          occurred_at=datetime(2026, 12, 2)))


async def _set_muted(aid, fid, muted):
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=muted))


async def _row(aid, fid):
    async with get_session() as s:
        return await s.get(AutoMute, (aid, fid))


async def _muted(aid, fid):
    async with get_session() as s:
        return (await s.execute(select(Fan.is_muted).where(Fan.account_id == aid, Fan.fan_id == fid))).scalar_one()


async def _run(aid):
    return await amn.run(aid, {}, run_id=0)


async def _settle():
    await asyncio.gather(*list(amn._tasks))


async def _put_row(aid, fid, state, **kw):
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=50, bought=0, state=state,
                       changed_at=now, **kw))


async def _scraped(aid, fid, muted):
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=muted))
        await s.merge(ScrapeHistory(account_id=aid, fan_id=fid, last_scrape_at=datetime.utcnow()))


async def case_never_buyer_not_muted_without_spend_proof():
    fake = _use(FakeOF())
    try:
        aid = await _account()
        await _fan(aid, 11)
        await _fan(aid, 12)
        await _tip(aid, 12, status="failed")
        stats = await _run(aid)
        assert stats["status"] == "ok" and stats["muted"] == 0 and "reason" not in stats, stats
        assert fake.calls == [] and PURPOSES == [], (fake.calls, PURPOSES)
        assert await _row(aid, 11) is None and await _muted(aid, 11) is False
    finally:
        _restore()


async def case_not_muted():
    fake = _use(FakeOF())
    try:
        aid = await _account()
        await _fan(aid, 21, ppvs=49)
        await _fan(aid, 22)
        await _tip(aid, 22)
        await _fan(aid, 23, bought=1)
        await _fan(aid, 24, ppvs=0, mass=60)
        await _fan(aid, 25, lifetime_spend_cents=1500)
        await _fan(aid, 27, source="creator_we_follow")
        await _fan(aid, 28, is_muted=True)
        stats = await _run(aid)
        assert fake.calls == [], fake.calls
        assert stats["muted"] == 0, stats
        for fid in (21, 22, 23, 24, 25, 27, 28):
            assert await _row(aid, fid) is None, fid
        assert await _muted(aid, 28) is True
    finally:
        _restore()


async def case_setting_off():
    fake = _use(FakeOF())
    try:
        aid = await _account({"auto_mute_never_buyers": False})
        await _fan(aid, 41)
        stats = await _run(aid)
        assert stats == {"status": "skipped", "reason": "auto_mute_off"}, stats
        assert fake.calls == [] and await _row(aid, 41) is None
    finally:
        _restore()


async def case_chatter_unmute_before_any_sweep_is_never_muted():
    fake = _use(FakeOF())
    try:
        aid = await _account()
        await _fan(aid, 72)
        relay_hooks.fire_mute(72, False, account_id=aid)
        await asyncio.gather(*list(amn._tasks))
        assert (await _row(aid, 72)).state == "unmuted_by_hand"
        await _run(aid)
        assert fake.calls == [], fake.calls
    finally:
        _restore()


async def case_pending_waits_for_fresh_scrape():
    fake = _use(FakeOF())
    try:
        aid = await _account()
        await _fan(aid, 136)
        await _put_row(aid, 136, "pending", attempts=1)
        await _run(aid)
        assert (await _row(aid, 136)).state == "pending"
        assert fake.calls == [], fake.calls
    finally:
        _restore()


async def case_buyer_unmute_goes_first():
    fake = _use(FakeOF())
    try:
        aid = await _account()
        await _fan(aid, 137, is_muted=True, bought=1)
        await _put_row(aid, 137, "muted")
        for fid in (138, 139):
            await _fan(aid, fid)
        amn._MAX_WRITES_PER_RUN = 1
        await _run(aid)
        assert fake.calls == [("unmute_chat", 137)], fake.calls
    finally:
        _restore()


async def case_run_line_logged():
    fake = _use(FakeOF())
    lines: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            if record.getMessage().startswith("auto_mute_run "):
                lines.append(record.getMessage())

    grab = Grab(level=logging.INFO)
    amn.log.addHandler(grab)
    level = amn.log.level
    amn.log.setLevel(logging.INFO)
    try:
        aid = await _account()
        await _run(aid)
        await _fan(aid, 191)
        await _run(aid)
        assert lines == [f"auto_mute_run account={aid} muted=0 unmuted=0 by_hand=0 failed=0",
                         f"auto_mute_run account={aid} muted=0 unmuted=0 by_hand=0 failed=0"], lines
        assert fake.calls == []
    finally:
        amn.log.removeHandler(grab)
        amn.log.setLevel(level)
        _restore()



async def case_tick_needs_the_host_env():
    os.environ.pop("MANUAL_PPV_LEVELS", None)
    called: list[str] = []
    real = amn._live_ids

    async def spy():
        called.append("live")
        return await real()

    amn._live_ids = spy
    try:
        assert await amn.tick() == {"live": 0, "enqueued": 0}
        assert called == []
    finally:
        amn._live_ids = real


_harness.run()
