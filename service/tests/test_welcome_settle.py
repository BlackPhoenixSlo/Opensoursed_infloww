#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import llm_client  # noqa: E402
import webhook_dispatch  # noqa: E402
import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AutomationRule, Fan, FanLease, Message, ScheduledJob  # noqa: E402

_T0 = datetime(2026, 6, 4, 12, 0, 0)


class FakeOF:
    def __init__(self):
        self.sent: list[str] = []
        self._id = 9_200_000_000_000

    def send_message(self, chat_id, text, **kw) -> dict:
        self.sent.append(text)
        self._id += 1
        return {"id": self._id, "text": text, "createdAt": datetime.utcnow().isoformat() + "+00:00"}

    def set_fan_custom_name(self, user_id, name) -> dict:
        return {"success": True}

    def set_fan_note(self, user_id, note) -> dict:
        return {"success": True}

    def mark_chat_read(self, chat_id) -> dict:
        return {"success": True}


def _info() -> ij.Info:
    return ij.Info({f: 0.1 for f in wc._EXTRACT_FIELDS}, None, [], "standard", None)


async def _seed(aid: str, fid: int, msgs) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        s.add(Fan(account_id=aid, fan_id=fid))
        for i, (d, body, at) in enumerate(msgs):
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + i, direction=d, body=body,
                          created_at=at or _T0 + timedelta(minutes=i)))


async def _add(aid: str, fid: int, i: int, d: str = "in", body: str = "wait one more", at=None, **kw) -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + i, direction=d, body=body,
                      created_at=at or _T0 + timedelta(minutes=i), **kw))


async def _turn(aid: str, fid: int, of, payload: dict | None = None, after_gather=None) -> wc.TurnOutcome:
    payload = payload or {}
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=False)
    c = (await wc._gather(aid, {fid}))[fid]
    if after_gather is not None:
        await after_gather()
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    return await wc._turn(cfg, c, f, None, of, datetime.utcnow(), set())


@contextlib.contextmanager
def _seams(reply: str, *, holds: list | None = None, on_hold=None, wakes: list | None = None):
    calls: list[dict] = []

    def wake(delay_s):
        if wakes is not None:
            wakes.append(delay_s)

    async def lane(t, *a, **kw):
        calls.append({"lane": True})
        return None, None

    async def chat(**kw):
        calls.append(kw)
        if kw.get("response_format"):
            return SimpleNamespace(content="{}", parsed={}, call_id=1)
        return SimpleNamespace(content=reply, call_id=2)

    async def ask(st, *a, **kw):
        calls.append({"jev": st})
        return _info()

    async def hold(account_id, fan_id, seconds, **kw):
        if holds is not None:
            holds.append((seconds, kw.get("quiet_s", 0.0)))
            if on_hold is not None:
                await on_hold(len(holds))

    with patch.object(llm_client, "chat", chat), patch.object(ij, "ask", ask), \
            patch.object(wc, "hold_with_typing", hold), patch.object(wc, "test_mode", lambda: False), \
            patch.object(webhook_dispatch, "_schedule_wake", wake), patch.object(wc.wcfi_bot, "pick", lane):
        yield calls


async def _jobs(aid: str, status: str = "pending") -> list[ScheduledJob]:
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE,
            ScheduledJob.status == status))).scalars())


async def case_fresh_bubble_requeues_at_quiet_without_writer():
    aid, fid = "settle_fresh", 8301
    newest = datetime.utcnow() - timedelta(seconds=3)
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", newest - timedelta(seconds=5)), ("in", "wyd", newest)])
    of, holds, wakes = FakeOF(), [], []
    with _seams("heyy", holds=holds, wakes=wakes) as calls:
        out = await _turn(aid, fid, of, {"force_ids": [fid], "turn_handoff_ids": [fid]})
    assert out.kind == "settle" and not calls and not of.sent and not holds, (out, calls, of.sent, holds)
    assert out.errors == 0 and out.newly_skiplisted == 0 and out.replies_sent == 0, out
    (job,) = await _jobs(aid)
    p = json.loads(job.payload_json)
    assert p["only_fan_ids"] == [fid] and p["replans"] == 0 and p.get("settle_from"), p
    assert p["force_ids"] == [fid] and p["turn_handoff_ids"] == [fid], p
    want = newest + timedelta(seconds=8)
    assert abs((job.run_at - want).total_seconds()) < 1.5, (job.run_at, want)
    assert len(wakes) == 1 and abs(wakes[0] - 5) < 1.5, wakes
    async with get_session() as s:
        assert await s.get(FanLease, (aid, fid)) is None


async def case_followup_keeps_force_and_handoff_ids():
    aid, fid = "settle_keys", 8310
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", datetime.utcnow() - timedelta(seconds=2))])
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name="W", kind=wc._PURPOSE, trigger_json="{}",
                              steps_json=json.dumps({"force_ids": [1]}), is_enabled=True)
        s.add(rule)
        await s.flush()
        rid = rule.id
    await wc._requeue(aid, fid, None, rid, force=True, handoff=True)
    (job,) = await _jobs(aid)
    seen = []

    class Stop(Exception):
        pass

    def of(payload):
        seen.append(payload)
        raise Stop

    tok = wc.job_queue._current_rule_id.set(rid)
    try:
        with patch.object(wc._PayloadKnobs, "of", of), contextlib.suppress(Stop):
            await wc.run(aid, json.loads(job.payload_json), run_id=0)
    finally:
        wc.job_queue._current_rule_id.reset(tok)
    assert seen[0]["force_ids"] == [fid] and seen[0]["turn_handoff_ids"] == [fid], seen


async def case_bubble_after_gather_settles_before_writer():
    aid, fid = "settle_fresh_read", 8311
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", datetime.utcnow() - timedelta(seconds=20))])
    late = datetime.utcnow() - timedelta(seconds=1)

    async def bubble():
        await _add(aid, fid, 7, at=late)

    of = FakeOF()
    with _seams("heyy") as calls:
        out = await _turn(aid, fid, of, after_gather=bubble)
    assert out.kind == "settle" and not calls and not of.sent, (out, calls, of.sent)
    (job,) = await _jobs(aid)
    want = late + timedelta(seconds=8)
    assert abs((job.run_at - want).total_seconds()) < 1.5, (job.run_at, want)


async def case_cap_45s_from_his_first_unanswered_bubble():
    aid, fid = "settle_cap", 8302
    now = datetime.utcnow()
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", now - timedelta(seconds=50)),
                           ("in", "wyd", now - timedelta(seconds=2))])
    of = FakeOF()
    with _seams("heyy"):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and of.sent == ["heyy"], (out, of.sent)

    aid, fid = "settle_cap_reset", 8303
    await _seed(aid, fid, [("in", "hi", now - timedelta(seconds=50)), ("out", "hey u", now - timedelta(seconds=30)),
                           ("in", "wyd", now - timedelta(seconds=2))])
    of = FakeOF()
    with _seams("heyy"):
        out = await _turn(aid, fid, of)
    assert out.kind == "settle" and not of.sent, (out, of.sent)


async def case_own_landed_bubble_keeps_cap_from_first_unanswered():
    aid, fid = "settle_landed", 8309
    first = datetime.utcnow() - timedelta(seconds=50)
    await _seed(aid, fid, [("out", "hey u", first - timedelta(minutes=5)), ("in", "hi", first),
                           ("out", "cut half", first + timedelta(seconds=20)), ("in", "wyd", first + timedelta(seconds=48))])
    c = (await wc._gather(aid, {fid}, landed_ids={fid * 1000 + 2}))[fid]
    assert c.run_first_at == first, c.run_first_at
    c = (await wc._gather(aid, {fid}))[fid]
    assert c.run_first_at == first + timedelta(seconds=48), c.run_first_at


async def case_settled_wait_counts_inside_reply_speed():
    quiet = {}
    for fid, ago in [(8304, None), (8305, 120)]:
        aid = f"settle_pace_{fid}"
        await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
        payload = {} if ago is None else {"settle_from": (datetime.utcnow() - timedelta(seconds=ago)).isoformat()}
        holds = []
        with _seams("heyy", holds=holds), patch.object(wc, "_pace_live", lambda cfg: True):
            out = await _turn(aid, fid, FakeOF(), payload)
        assert out.kind == "sent", out
        quiet[ago] = holds[0][1]
    assert quiet[None] > 0 and quiet[120] == 0, quiet


async def case_double_text_requeue_counts_replans():
    aid, fid = "settle_replan", 8306
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])

    async def on_hold(n):
        if n == 1:
            await _add(aid, fid, 99)

    of, wakes = FakeOF(), []
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold, wakes=wakes):
        out = await _turn(aid, fid, of, {"replans": 1, "force_ids": [fid]})
    assert out.kind == "double_text" and not of.sent, (out, of.sent)
    (job,) = await _jobs(aid)
    p = json.loads(job.payload_json)
    assert p["replans"] == 2 and not p.get("settle_from") and p["force_ids"] == [fid], p
    want = max(0.0, (job.run_at - datetime.utcnow()).total_seconds())
    assert len(wakes) == 1 and abs(wakes[0] - want) < 1.5, (wakes, want)


async def case_second_replan_keeps_prior_landed_ids():
    aid, fid = "settle_union", 8312
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
    prior = fid * 1000

    async def on_hold(n):
        if n == 2:
            await _add(aid, fid, 99)

    of = FakeOF()
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of, {"replans": 1, "landed_message_ids": [prior]})
    assert out.kind == "double_text" and of.sent == ["heyy"], (out, of.sent)
    (job,) = await _jobs(aid)
    assert json.loads(job.payload_json)["landed_message_ids"] == [prior, of._id], job.payload_json


async def case_purchase_mid_hold_stops_without_requeue():
    aid, fid = "settle_paid", 8307
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
    await _add(aid, fid, 50, "out", "unlock me", at=_T0 - timedelta(days=1), price_cents=1500)

    async def on_hold(n):
        if n == 1:
            async with get_session() as s:
                (await s.execute(select(Message).where(Message.account_id == aid, Message.message_id == fid * 1000 + 50))
                 ).scalar_one().purchased_at = datetime.utcnow()

    of = FakeOF()
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of, {"force_ids": [fid], "turn_handoff_ids": [fid]})
    assert out.kind == "paid" and not of.sent, (out, of.sent)
    assert await _jobs(aid) == []


async def case_purchase_mid_hold_stops_at_replan_cap():
    aid, fid = "settle_paid_cap", 8313
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
    await _add(aid, fid, 50, "out", "unlock me", at=_T0 - timedelta(days=1), price_cents=1500)

    async def on_hold(n):
        if n == 1:
            async with get_session() as s:
                (await s.execute(select(Message).where(Message.account_id == aid, Message.message_id == fid * 1000 + 50))
                 ).scalar_one().purchased_at = datetime.utcnow()

    of = FakeOF()
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of, {"replans": 3})
    assert out.kind == "paid" and not of.sent, (out, of.sent)
    assert await _jobs(aid) == []


async def case_at_replan_cap_text_finishes_but_gif_withheld():
    aid, fid = "settle_cap_gif", 8317
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])

    async def on_hold(n):
        if n == 1:
            await _add(aid, fid, 99)

    async def tagged(t, raw, mode, lang="en", purpose=wc._PURPOSE):
        return raw, "flirty"

    of = FakeOF()
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold), \
            patch.object(wc, "_turn_tag_and_finalize", tagged), patch.object(wc.cat_stickers, "pick_gif", return_value="g1"):
        out = await _turn(aid, fid, of, {"replans": 3})
    assert of.sent == ["heyy", "what u up to"] and out.kind == "media_withheld", (of.sent, out)
    assert out.replies_sent == 1 and await _jobs(aid) == [], out


async def case_settle_at_replan_cap_still_waits_for_quiet():
    aid, fid = "settle_cap_quiet", 8318
    now = datetime.utcnow()
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", now - timedelta(seconds=4)),
                           ("in", "wyd", now - timedelta(seconds=2))])
    of = FakeOF()
    with _seams("heyy") as calls:
        out = await _turn(aid, fid, of, {"replans": 3})
    assert out.kind == "settle" and not calls and not of.sent, (out, calls, of.sent)
    (job,) = await _jobs(aid)
    assert json.loads(job.payload_json)["replans"] == 3, job.payload_json


async def case_settle_requeue_failure_fails_the_job():
    aid, fid = "settle_insert_fail", 8319
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", datetime.utcnow() - timedelta(seconds=2))])

    async def boom(*a, **kw):
        raise RuntimeError("db down")

    of = FakeOF()
    with _seams("heyy") as calls, patch.object(wc.job_queue, "enqueue_followup", boom):
        try:
            out = await _turn(aid, fid, of, {"force_ids": [fid]})
        except RuntimeError as e:
            out = e
    assert isinstance(out, RuntimeError) and "settle" in str(out), out
    assert not calls and not of.sent, (calls, of.sent)


async def case_operator_during_settle_stops_before_paid_calls():
    aid, fid = "settle_operator", 8314
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", datetime.utcnow() - timedelta(seconds=20))])

    async def operator():
        await _add(aid, fid, 7, "out", "hey babe", at=datetime.utcnow())

    of = FakeOF()
    with _seams("heyy") as calls:
        out = await _turn(aid, fid, of, after_gather=operator)
    assert out.kind == "operator_replied" and not calls and not of.sent, (out, calls, of.sent)
    assert await _jobs(aid) == []


async def case_sweep_leaves_requeued_fan_to_its_job():
    aid, waiting, free = "settle_sweep", 8315, 8316
    for fid in (waiting, free):
        await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
    await wc._requeue(aid, waiting, datetime.utcnow() + timedelta(seconds=30), None, wc._Carry(replans=1))
    turned = []

    async def turn(cfg, c, *a, **kw):
        turned.append(c.fan_id)
        return wc.TurnOutcome(kind="settle")

    async def key_ok(*a, **kw):
        return True

    async def uncapped(*a, **kw):
        return {"capped": False}

    with _seams("heyy"), patch.object(wc, "_turn", turn), patch.object(llm_client, "llm_key_available", key_ok), \
            patch.object(llm_client, "cap_state", uncapped), patch.object(wc.ax, "_make_client", return_value=FakeOF()):
        await wc.run(aid, {}, run_id=0)
        assert turned == [free], turned
        await wc.run(aid, {"only_fan_ids": [waiting]}, run_id=0)
        assert turned == [free], "a webhook job ran a fan whose requeue is pending"
        await wc.run(aid, {"only_fan_ids": [waiting], "force_ids": [waiting]}, run_id=0)
        assert turned == [free, waiting], turned


async def case_fourth_run_finishes_regardless():
    aid, fid = "settle_fourth", 8308
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None),
                           ("in", "wyd", datetime.utcnow() - timedelta(seconds=1))])
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name="W", kind=wc._PURPOSE, trigger_json="{}",
                              steps_json="{}", is_enabled=True)
        s.add(rule)
        await s.flush()
        rid = rule.id
    await wc._requeue(aid, fid, None, rid, wc._Carry(replans=3))
    async with get_session() as s:
        for job in (await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == aid))).scalars():
            job.run_at = _T0

    async def on_hold(n):
        if n == 1:
            await _add(aid, fid, 99, at=datetime.utcnow())

    of = FakeOF()
    with _seams("heyy\nwhat u up to", holds=[], on_hold=on_hold) as calls, \
            patch.object(wc.ax, "_make_client", return_value=of):
        await wc.ax.run_once(aid, wc._PURPOSE)
    assert of.sent == ["heyy", "what u up to"], (of.sent, calls)
    assert await _jobs(aid) == [], "the capped run requeued again"


_harness.run()
