#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from contextlib import ExitStack, contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import automation_executor as ax  # noqa: E402
import dm_rate  # noqa: E402
import fan_lease  # noqa: E402
import llm_client  # noqa: E402
import of_write  # noqa: E402
import read_cache  # noqa: E402
from automations import (  # noqa: E402
    _typing_hold, purchase_followup, rhythm, scheduled_send,
    send_followup, send_welcome, unsend_messages, welcome_compose,
)
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, AutomationRule, Employee, Fan,
    FanReplyControl, FollowupState, Message, ScheduledJob,
)


class _Clock:
    def __init__(self, start: datetime):
        self.now = start
        self.mono = 10_000.0

    def set(self, dt: datetime) -> None:
        if dt > self.now:
            self.mono += (dt - self.now).total_seconds()
        self.now = dt

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)
        self.mono += seconds


_CLK = _Clock(datetime(2026, 3, 4, 15, 0, 0))


class _VDateTime(datetime):
    @classmethod
    def utcnow(cls) -> datetime:
        n = _CLK.now
        return datetime(n.year, n.month, n.day, n.hour, n.minute, n.second, n.microsecond)


class _SimOF:
    def __init__(self, aid: str, subs: list[dict] | None = None):
        self.account_id = aid
        self.user_id = f"creator_{aid}"
        self._subs = subs or []
        self.sent: list[tuple[int, str, list[int]]] = []
        self.unsent: list[tuple[int, int]] = []
        self._id = 8_700_000

    def notifications(self, *, limit: int = 10, offset: int = 0, type=None, **kw) -> dict:
        return {"list": [{"user": s} for s in self._subs], "hasMore": False}

    def send_message(self, chat_id, text, *, media_files=None, **kw) -> dict:
        self._id += 1
        self.sent.append((int(chat_id), str(text or ""), list(media_files or [])))
        return {"id": self._id, "text": f"<p>{text or ''}</p>",
                "createdAt": _CLK.now.isoformat() + "+00:00"}

    def unsend_message(self, chat_id, message_id) -> dict:
        self.unsent.append((int(chat_id), int(message_id)))
        return {"success": True}

    def get_user(self, user_id) -> dict:
        return {"id": int(user_id), "subscribedOn": True}

    def mark_chat_read(self, chat_id) -> dict:
        return {"success": True}


@contextmanager
def _virtual_runtime(clients: dict[str, _SimOF], *, llm_fn=None, dm_fn=None):
    async def _fast_hold(account_id, fan_id, seconds, **kw):
        _CLK.advance(float(seconds or 0.0))

    async def _fast_paced(account_id, fn, *, before_write=None, **kw):
        if before_write is not None:
            await before_write()
        return await fn() if asyncio.iscoroutinefunction(fn) else fn()

    async def _default_dm(account_id, **kw):
        return 0.0

    async def _default_llm(**kw):
        return SimpleNamespace(content="thinking of u babe", call_id=1)

    async def _key_ok(*a, **kw):
        return True

    stack = ExitStack()
    for mod in (ax, fan_lease, send_followup, send_welcome, purchase_followup,
                scheduled_send, unsend_messages, rhythm, welcome_compose):
        if hasattr(mod, "datetime"):
            stack.enter_context(patch.object(mod, "datetime", _VDateTime))
    stack.enter_context(patch.object(time, "monotonic", lambda: _CLK.mono))
    stack.enter_context(patch.object(ax, "_make_client", lambda aid: clients[str(aid)]))
    stack.enter_context(patch.object(_typing_hold, "hold_with_typing", _fast_hold))
    stack.enter_context(patch.object(send_welcome, "hold_with_typing", _fast_hold))
    stack.enter_context(patch.object(ax, "of_write_paced", _fast_paced))
    stack.enter_context(patch.object(of_write, "of_write_paced", _fast_paced))
    stack.enter_context(patch.object(dm_rate, "turn", dm_fn or _default_dm))
    stack.enter_context(patch.object(llm_client, "chat", llm_fn or _default_llm))
    stack.enter_context(patch.object(llm_client, "llm_key_available", _key_ok))
    with stack:
        yield


async def case_send_followup_aborts_on_human_stall_and_reply_control_during_llm_and_dm_wait():
    aid = "nac3_fu_wire"
    _CLK.set(datetime(2026, 3, 10, 15, 0, 0))
    old_ts = _CLK.now - timedelta(hours=30)
    async with get_session() as s:
        if await s.get(Employee, 7) is None:
            s.add(Employee(id=7, display_name="Chatter7", color="#112233", is_active=True))
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(account_id=aid, timezone="America/New_York"))
        for idx, fid in enumerate((6001, 6002, 6003), start=1):
            s.add(Fan(account_id=aid, fan_id=fid, real_name=f"Fan{fid}",
                      of_display_name=f"Fan{fid}", lifetime_spend_cents=500, total_likes=2))
            s.add(Message(account_id=aid, fan_id=fid, message_id=61000 + idx,
                          direction="out", body="hey earlier", created_at=old_ts))
            s.add(FollowupState(account_id=aid, fan_id=fid, phase="tracking",
                                cycle=1, silence_started_at=old_ts, messages_sent="{}"))
    read_cache.invalidate_all()

    fake = _SimOF(aid)
    dm_target = {"fid": None}

    async def _llm_with_human_race(**kw):
        fid = int(kw["fan_id"])
        dm_target["fid"] = fid
        _CLK.advance(25)
        if fid == 6001:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=6001, message_id=61099, direction="out",
                              body="chatter stepped in!", sent_by_employee_id=7, created_at=_CLK.now))
            await fan_lease.start_fan_cooldown(aid, 6001, cooldown_s=1800)
        return SimpleNamespace(content="thinking of u!", call_id=fid)

    async def _dm_with_reply_control_race(account_id, **kw):
        _CLK.advance(10)
        if dm_target["fid"] == 6002:
            async with get_session() as s:
                s.add(FanReplyControl(account_id=aid, fan_id=6002, mode="human",
                                      version=1, changed_at=_CLK.now))
        return 0.0

    with _virtual_runtime({aid: fake}, llm_fn=_llm_with_human_race, dm_fn=_dm_with_reply_control_race):
        res = await ax.run_once(aid, "send_followup", payload={"with_image": False})

    sent_fids = [fid for fid, _t, _m in fake.sent]
    assert sent_fids == [6003], f"raced fans 6001/6002 must abort, only 6003 should send: {sent_fids}, {res}"
    assert res["followups_sent"] == 1 and res["skipped_cooldown"] == 1, res


async def _run_7day_order(order: str) -> dict:
    acct_ny, acct_eu = f"nac3_sim_{order}_ny", f"nac3_sim_{order}_eu"
    start = datetime(2026, 3, 4, 15, 0, 0)
    _CLK.set(start)
    slots = {k: 501 for k in welcome_compose._SLOT_KEYS}
    async with get_session() as s:
        if await s.get(Employee, 7) is None:
            s.add(Employee(id=7, display_name="Chatter7", color="#112233", is_active=True))
        for aid, tz in ((acct_ny, "America/New_York"), (acct_eu, "Europe/Ljubljana")):
            s.add(Account(id=aid, nickname=aid))
            s.add(AccountAiConfig(
                account_id=aid, timezone=tz, utc_offset=None, location="Miami, FL",
                time_images_json=json.dumps(slots),
            ))
            s.add(AutomationRule(
                account_id=aid, name=f"{aid}:pf", kind="purchase_followup",
                trigger_json=json.dumps({"every_seconds": 300}),
                steps_json=json.dumps({
                    "enabled": True, "text": "thanks babe!",
                    "enabled_at": (start - timedelta(days=1)).isoformat() + "Z",
                    "delay_minutes": 1, "frequency": "every",
                }), is_enabled=True,
            ))
            for fid in (7001, 7002, 7003, 7004, 7005):
                s.add(Fan(account_id=aid, fan_id=fid, real_name=f"Fan{fid}",
                          of_display_name=f"Fan{fid}", lifetime_spend_cents=500, total_likes=3))
    read_cache.invalidate_all()

    clients = {
        acct_ny: _SimOF(acct_ny, subs=[{"id": 7001, "name": "Alex", "username": "alex7001"}]),
        acct_eu: _SimOF(acct_eu, subs=[{"id": 7001, "name": "Alex", "username": "alex7001"}]),
    }
    llm_hook = {"fn": None}

    async def _llm(**kw):
        if llm_hook["fn"] is not None:
            return await llm_hook["fn"](kw)
        return SimpleNamespace(content="hey babe missed u", call_id=1)

    with _virtual_runtime(clients, llm_fn=_llm):
        creators = (acct_ny, acct_eu) if order == "fwd" else (acct_eu, acct_ny)
        for aid in creators:
            rw = await ax.run_once(aid, "send_welcome", payload={"with_image": True, "time_only": True})
            assert rw["welcomes_sent"] == 1, (aid, rw)
            w_msgs = [x for x in clients[aid].sent if x[0] == 7001]
            assert len(w_msgs) >= 2 and w_msgs[0][2] == [501] and w_msgs[1][2] == [], (aid, w_msgs)

        _CLK.set(datetime(2026, 3, 6, 15, 0, 0))
        old_ts = _CLK.now - timedelta(hours=30)
        async with get_session() as s:
            for aid in (acct_ny, acct_eu):
                for fid, mid in ((7002, 72001), (7003, 73001)):
                    s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction="out",
                                  body="earlier", created_at=old_ts))
                    s.add(FollowupState(account_id=aid, fan_id=fid, phase="tracking",
                                        cycle=1, silence_started_at=old_ts, messages_sent="{}"))
        await fan_lease.start_fan_cooldown(acct_ny, 7002, cooldown_s=3600)

        async def _stall_on_7003(kw):
            if kw.get("account_id") == acct_ny and int(kw.get("fan_id") or 0) == 7003:
                _CLK.advance(15)
                async with get_session() as s:
                    s.add(Message(account_id=acct_ny, fan_id=7003, message_id=73099, direction="out",
                                  body="human answer", sent_by_employee_id=7, created_at=_CLK.now))
                await fan_lease.start_fan_cooldown(acct_ny, 7003, cooldown_s=1800)
            return SimpleNamespace(content="followup line", call_id=2)

        llm_hook["fn"] = _stall_on_7003
        for aid in creators:
            await ax.run_once(aid, "send_followup", payload={"with_image": False})
        llm_hook["fn"] = None

        ny_fu = [x[0] for x in clients[acct_ny].sent if x[0] in (7002, 7003)]
        eu_fu = sorted(x[0] for x in clients[acct_eu].sent if x[0] in (7002, 7003))
        assert ny_fu == [], f"ny paused/raced fans should not send: {ny_fu}"
        assert eu_fu == [7002, 7003], f"eu shared fan IDs must stay isolated: {eu_fu}"

        _CLK.set(datetime(2026, 3, 8, 8, 30, 0))
        async with get_session() as s:
            s.add(Message(account_id=acct_ny, fan_id=7004, message_id=74001, direction="out",
                          body="ppv", price_cents=2500, is_paid=True,
                          created_at=_CLK.now - timedelta(minutes=5),
                          purchased_at=_CLK.now - timedelta(minutes=2)))
        await ax.run_once(acct_ny, "purchase_followup", payload={})
        await ax.run_once(acct_ny, "purchase_followup", payload={})
        pf_sends = [x for x in clients[acct_ny].sent if x[0] == 7004]
        assert len(pf_sends) == 1, pf_sends

        _CLK.set(datetime(2026, 3, 9, 15, 0, 0))
        r_ss = await ax.run_once(acct_ny, "scheduled_send", payload={
            "fan_id": 7005, "text": "scheduled hi", "send_purpose": "manual", "sent_by_employee_id": 7,
        })
        r_un = await ax.run_once(acct_ny, "unsend_messages", payload={
            "targets": [{"fan_id": 7005, "message_id": r_ss["message_id"]}]
        })
        assert r_un.get("unsent") == 1 and clients[acct_eu].unsent == [], (r_un, clients[acct_eu].unsent)

        _CLK.set(datetime(2026, 3, 11, 15, 0, 0))
        async with get_session() as s:
            j_rec = ScheduledJob(account_id=acct_ny, kind="send_followup", payload_json="{}",
                                 run_at=_CLK.now, status="running")
            j_one = ScheduledJob(account_id=acct_ny, kind="scheduled_send", payload_json="{}",
                                 run_at=_CLK.now, status="running")
            s.add_all([j_rec, j_one])
            await s.flush()
            rec_id, one_id = j_rec.id, j_one.id
        await ax._reconcile_orphans()
        async with get_session() as s:
            assert (await s.get(ScheduledJob, rec_id)).status == "pending"
            assert (await s.get(ScheduledJob, one_id)).status == "error"

    return {
        "days": round((_CLK.now - start).total_seconds() / 86400.0, 2),
        "ny_sends": len(clients[acct_ny].sent),
        "eu_sends": len(clients[acct_eu].sent),
        "ny_unsent": len(clients[acct_ny].unsent),
        "eu_unsent": len(clients[acct_eu].unsent),
    }


async def case_seven_day_two_creator_clash_simulation_both_orders():
    fwd = await _run_7day_order("fwd")
    rev = await _run_7day_order("rev")
    assert fwd["days"] >= 7.0 and fwd == rev, (fwd, rev)


_harness.run(
    case_send_followup_aborts_on_human_stall_and_reply_control_during_llm_and_dm_wait,
    case_seven_day_two_creator_clash_simulation_both_orders,
)
