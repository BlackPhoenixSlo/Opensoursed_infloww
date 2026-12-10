#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

from _full_ai_fixtures import _msg  # noqa: E402
from _full_ai_live_fixtures import LiveOF, dm, live_rows, payload, seed_live, world  # noqa: E402
import llm_client  # noqa: E402
import webhook_dispatch  # noqa: E402
import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import _turn_watch, full_ai_live, full_ai_look, full_ai_owner  # noqa: E402
from automations.full_ai_look import Look  # noqa: E402
from automations.full_ai_owner import OwnerFacts  # noqa: E402
from db.engine import get_session  # noqa: E402
import contextlib  # noqa: E402
from db.models import Account, AutomationRule, Fan, Message, ScheduledJob  # noqa: E402

os.environ.setdefault("NANOGPT_API_KEY", "test-nanogpt-house-key")
os.environ.setdefault("OPENROUTER_API_KEY", "test-openrouter-house-key")
T = datetime(2026, 6, 4, 12, 0, 0)


def _item(mid: int, fan: int, text: str, ago_s: int = 30, *, unsent: bool = False) -> dict:
    return {"id": mid, "text": text, "fromUser": {"id": fan}, "isUnsent": unsent,
            "createdAt": (datetime.utcnow() - timedelta(seconds=ago_s)).isoformat() + "Z"}


class WelcomeOF:
    def __init__(self):
        self.sent: list[str] = []
        self._id = 9_300_000_000_000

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


async def _seed(aid: str, fid: int, msgs) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        s.add(Fan(account_id=aid, fan_id=fid))
        for i, (d, body, at) in enumerate(msgs):
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + i, direction=d, body=body,
                          created_at=at or T + timedelta(minutes=i)))


async def _turn(aid: str, fid: int, of, payload: dict | None = None) -> wc.TurnOutcome:
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, {}, wc._PayloadKnobs.of(payload or {}), model=model, llm_capped=False)
    c = (await wc._gather(aid, {fid}))[fid]
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    return await wc._turn(cfg, c, f, None, of, datetime.utcnow(), set())


@contextlib.contextmanager
def _seams(reply: str, *, on_hold=None):
    holds = []

    async def lane(t, *a, **kw):
        return None, None

    async def chat(**kw):
        if kw.get("response_format"):
            return SimpleNamespace(content="{}", parsed={}, call_id=1)
        return SimpleNamespace(content=reply, call_id=2)

    async def ask(st, *a, **kw):
        return ij.Info({f: 0.1 for f in wc._EXTRACT_FIELDS}, None, [], "standard", None)

    async def hold(account_id, fan_id, seconds, **kw):
        holds.append(seconds)
        if on_hold is not None:
            await on_hold(len(holds))

    with patch.object(llm_client, "chat", chat), patch.object(ij, "ask", ask), \
            patch.object(wc, "hold_with_typing", hold), patch.object(wc, "test_mode", lambda: False), \
            patch.object(webhook_dispatch, "_schedule_wake", lambda d: None), patch.object(wc.wcfi_bot, "pick", lane):
        yield


async def _welcome_jobs(aid: str) -> list[ScheduledJob]:
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE,
            ScheduledJob.status == "pending"))).scalars())


async def _unsend(aid: str, mid: int) -> None:
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == mid)
                        .values(is_unsent=True))


async def _is_unsent(aid: str, mid: int) -> bool:
    async with get_session() as s:
        return bool((await s.execute(select(Message.is_unsent).where(
            Message.account_id == aid, Message.message_id == mid))).scalar_one())


async def _fa_jobs(aid: str) -> list[dict]:
    async with get_session() as s:
        return [json.loads(p) for p in (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == full_ai_live.KIND,
            ScheduledJob.status == "pending"))).scalars()]


def _reply(row) -> dict:
    return json.loads(row.reply_json)


def _facts(gone=frozenset()) -> OwnerFacts:
    return OwnerFacts(off=None, listed=True, hard_skip=False, audience_ok=True, human=None, human_at=None,
                      walk_advancing=False, spend_cents=None, top_spend_cents=0, fan_unsent=frozenset(gone))


def case_of_items_with_isunsent_are_not_his_newest():
    fan, at = 501, T - timedelta(minutes=1)
    live = {"id": 11, "fromUser": {"id": fan}, "createdAt": T.isoformat() + "Z", "text": "hi"}
    gone = {"id": 12, "fromUser": {"id": fan}, "createdAt": (T + timedelta(seconds=5)).isoformat() + "Z",
            "text": "oops", "isUnsent": True}
    ours = {"id": 13, "fromUser": {"id": 999}, "createdAt": T.isoformat() + "Z", "isUnsent": True}
    assert full_ai_owner.fan_after([live, gone, ours], fan_id=fan, anchor_at=at)["id"] == 11
    assert full_ai_owner.fan_after([gone], fan_id=fan, anchor_at=at) is None
    assert full_ai_owner.fan_unsent([live, gone, ours], fan_id=fan) == {12}


async def case_db_newest_inbound_skips_unsent():
    aid, fan = "fu_newest", 502
    await _msg(aid, fan, 1, "in", "hi", T)
    await _msg(aid, fan, 2, "in", "oops", T + timedelta(seconds=5), is_unsent=True)
    assert tuple(await full_ai_look.newest_inbound(aid, fan)) == (T, 1)


def case_unsent_look_goes_through_decide():
    def look(gone, sent, turn=(1, 2), last=2, ev=None):
        return Look("a", 1, (T, 2), None, None, None, 0, sent, {"off_switch": _facts(gone), "mid_burst": ev},
                    turn=turn, last_worded=last)
    db = _turn_watch.Events(T, 0, None, None, False, False, False, True, False, last_worded_unsent=True)
    rows = [
        (look({1}, 0), "turn_unsent"),
        (look({2}, 0), "turn_unsent"),
        (look({9}, 0), None),
        (look(set(), 0), None),
        (look({2}, 1), "last_worded_unsent"),
        (look({1}, 1), None),
        (look({1}, 1, last=1), "last_worded_unsent"),
        (look({1, 2}, 0, turn=()), None),
        (look(set(), 1, ev=db), "last_worded_unsent"),
    ]
    for lk, want in rows:
        assert full_ai_look.mid_burst(lk) == want, (lk.facts["off_switch"].fan_unsent, lk.sent, want)
    assert "fan_unsent" not in [n for n, _l, _c in full_ai_look.LAST_LOOK]


def case_turn_ids_take_his_trailing_run_and_last_worded():
    def m(mid, d, body):
        return Message(account_id="a", fan_id=1, message_id=mid, direction=d, body=body, created_at=T)
    rows = [m(1, "in", "old"), m(2, "out", "hey"), m(3, "in", "hi"), m(4, "in", "")]
    assert full_ai_look.turn_ids(rows) == ((3, 4), 3, (1, 3, 4))
    assert full_ai_look.turn_ids(rows[:2]) == ((), None, (1,))


async def _first_bubble_unsend(aid: str, fan: int, mid: int, replans: int) -> LiveOF:
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    of = LiveOF()

    async def hold(*_a, **_k):
        of.chat = [_item(mid, fan, "im so bored rn", 40, unsent=True)]
    with world(of), patch.object(full_ai_live, "hold_with_typing", hold):
        res = await full_ai_live.run(aid, {**payload(fan, mid + 1, rid), "replans": replans}, run_id=0)
    assert res == {"skipped": "fan_unsent"}, res
    assert (of.calls, of.reads, await live_rows(aid)) == (0, 2, []), (of.calls, of.reads)
    assert await _is_unsent(aid, mid)
    (job,) = await _fa_jobs(aid)
    assert job["replans"] == replans + 1 and job["only_fan_ids"] == [fan], job
    return of


async def case_full_ai_first_bubble_unsend_replans_past_cap():
    await _first_bubble_unsend("fu_fa_first_cap", 510, 9671, _turn_watch.FULL_AI.replan_cap)


async def case_full_ai_unsent_turn_line_before_reply_rebuilds_turn():
    aid, fan, mid = "fu_fa_before", 503, 9501
    of = await _first_bubble_unsend(aid, fan, mid, 0)
    (job,) = await _fa_jobs(aid)
    with world(of) as w:
        res = await full_ai_live.run(aid, job, run_id=0)
    (row,) = await live_rows(aid)
    assert (row.status, row.trigger_key) == ("sent", str(mid + 1)), res
    state = json.dumps(w.jev.calls[0]["state"], ensure_ascii=False)
    assert "how was your day" in state and "bored" not in state, state


async def case_full_ai_turn_of_only_unsent_lines_sends_nothing():
    aid, fan, mid = "fu_fa_only", 504, 9601
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "hey u up")
    of = LiveOF()
    of.chat = [_item(mid, fan, "hey u up", unsent=True)]
    with world(of) as w:
        res = await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
    assert res == {"skipped": "fan_unsent"}, res
    assert (w.jev.calls, w.writer.requests, of.calls, of.reads) == ([], [], 0, 1)
    (job,) = await _fa_jobs(aid)
    with world(of) as w:
        res = await full_ai_live.run(aid, job, run_id=0)
    assert res == {"skipped": "no_turn"}, res
    assert (of.calls, await live_rows(aid)) == (0, [])


async def case_full_ai_pre_look_unsend_replans_past_cap():
    aid, fan, mid = "fu_fa_cap", 508, 9651
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    of = LiveOF()
    of.chat = [_item(mid, fan, "im so bored rn", 40, unsent=True)]
    with world(of) as w:
        res = await full_ai_live.run(aid, {**payload(fan, mid + 1, rid), "replans": 3}, run_id=0)
    assert res == {"skipped": "fan_unsent"} and (w.jev.calls, of.calls, await live_rows(aid)) == ([], 0, []), res
    (job,) = await _fa_jobs(aid)
    assert job["replans"] == 4, job
    with world(of) as w:
        res = await full_ai_live.run(aid, job, run_id=0)
    (row,) = await live_rows(aid)
    assert row.status == "sent" and await _fa_jobs(aid) == [job], res
    state = json.dumps(w.jev.calls[0]["state"], ensure_ascii=False)
    assert "how was your day" in state and "bored" not in state, state


async def case_full_ai_replan_cap_only_unsent_lines_sends_nothing():
    aid, fan, mid = "fu_fa_cap_only", 509, 9661
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "hey u up")
    of = LiveOF()
    of.chat = [_item(mid, fan, "hey u up", unsent=True)]
    with world(of):
        res = await full_ai_live.run(aid, {**payload(fan, mid, rid), "replans": 3}, run_id=0)
    assert res == {"skipped": "fan_unsent"}, res
    (job,) = await _fa_jobs(aid)
    with world(of) as w:
        res = await full_ai_live.run(aid, job, run_id=0)
    assert res == {"skipped": "no_turn"}, res
    assert (w.jev.calls, w.writer.requests, of.calls, await live_rows(aid), await _fa_jobs(aid)) == ([], [], 0, [], [job])


async def _mid_reply(aid: str, fan: int, mid: int, unsend: int) -> tuple[dict, LiveOF]:
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    loop = asyncio.get_running_loop()

    def after(call, _text):
        if call == 1:
            asyncio.run_coroutine_threadsafe(_unsend(aid, unsend), loop).result()
    of = LiveOF(after=after)
    with world(of):
        await full_ai_live.run(aid, payload(fan, mid + 1, rid), run_id=0)
    (row,) = await live_rows(aid)
    return _reply(row), of


async def case_full_ai_mid_reply_last_worded_unsent_stops():
    mid = 9701
    reply, of = await _mid_reply("fu_fa_last", 505, mid, mid + 1)
    assert len(reply["parts"]) >= 2 and of.calls == 1, (reply["parts"], of.calls)
    assert reply["cut"] == {"check": "mid_burst", "reason": "last_worded_unsent", "index": 1}, reply.get("cut")


async def case_full_ai_mid_reply_earlier_line_unsent_finishes():
    mid = 9801
    reply, of = await _mid_reply("fu_fa_early", 506, mid, mid)
    assert of.calls == len(reply["parts"]) >= 2 and "cut" not in reply, (reply, of.calls)


async def case_full_ai_unsent_answered_line_leaves_the_context():
    aid, fan, mid = "fu_fa_answered", 507, 9901
    rid = await seed_live(aid)
    await _msg(aid, fan, mid - 5, "in", "whats ur fav color", datetime.utcnow() - timedelta(seconds=600))
    await _msg(aid, fan, mid - 4, "out", "pink obv", datetime.utcnow() - timedelta(seconds=500))
    await dm(aid, fan, mid, "hey you, how was your day")
    of = LiveOF()
    of.chat = [_item(mid - 5, fan, "whats ur fav color", 600, unsent=True)]
    with world(of):
        res = await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
    assert res == {"skipped": "fan_unsent"} and (of.calls, await live_rows(aid)) == (0, []), res
    (job,) = await _fa_jobs(aid)
    with world(of) as w:
        res = await full_ai_live.run(aid, job, run_id=0)
    (row,) = await live_rows(aid)
    reply = _reply(row)
    assert row.status == "sent" and "cut" not in reply and "stood_down" not in reply, res
    assert of.calls == len(reply["parts"]) and await _fa_jobs(aid) == [job]
    state = json.dumps(w.jev.calls[0]["state"], ensure_ascii=False)
    assert "how was your day" in state and "fav color" not in state, state


async def _job_runs(aid: str) -> list[datetime]:
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob.run_at).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == full_ai_live.KIND,
            ScheduledJob.status == "pending"))).scalars())


async def case_full_ai_unsaved_tombstone_retries_late_then_stops_at_cap():
    def broken(*_a, **_k):
        raise RuntimeError("db down")
    for aid, fan, mid, replans, unsaved in (("fu_fa_unsaved", 511, 9681, 0, 0),
                                            ("fu_fa_unsaved_replans", 515, 9731, 3, 0),
                                            ("fu_fa_unsaved_cap", 512, 9691, 0, full_ai_live.BUSY_RUNS - 1)):
        rid = await seed_live(aid)
        await dm(aid, fan, mid, "im so bored rn", ago_s=40)
        await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
        of = LiveOF()
        of.chat = [_item(mid, fan, "im so bored rn", 40, unsent=True)]
        with world(of), patch.object(full_ai_look, "update", broken):
            res = await full_ai_live.run(aid, {**payload(fan, mid + 1, rid), "replans": replans, "unsaved": unsaved},
                                         run_id=0)
        assert not await _is_unsent(aid, mid), aid
        runs = await _job_runs(aid)
        if unsaved + 1 < full_ai_live.BUSY_RUNS:
            assert res == {"skipped": "fan_unsent"}, res
            (at,) = runs
            assert at >= datetime.utcnow() + timedelta(seconds=full_ai_live.BUSY_RETRY_S / 2), at
            (job,) = await _fa_jobs(aid)
            assert (job["replans"], job["unsaved"]) == (replans + 1, unsaved + 1), job
        else:
            assert res == {"skipped": "fan_unsent_unsaved"} and runs == [], (res, runs)


async def case_full_ai_gate_replan_delay_comes_from_the_gate_look():
    def broken(*_a, **_k):
        raise RuntimeError("db down")
    aid, fan, mid = "fu_fa_gate_saved", 516, 9741
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    of = LiveOF()
    of.chat = [_item(4242, fan, "not in this chat", 40, unsent=True)]
    real = full_ai_live._reserve

    async def reserve(row, anchor):
        got = await real(row, anchor)
        await _unsend(aid, mid)
        return got
    with world(of), patch.object(full_ai_look, "update", broken), patch.object(full_ai_live, "_reserve", reserve):
        res = await full_ai_live.run(aid, payload(fan, mid + 1, rid), run_id=0)
    assert res == {"skipped": "fan_unsent"} and (of.calls, await live_rows(aid)) == (0, []), res
    (at,) = await _job_runs(aid)
    assert at < datetime.utcnow() + timedelta(seconds=full_ai_live.BUSY_RETRY_S / 2), at
    (job,) = await _fa_jobs(aid)
    assert "unsaved" not in job, job


async def case_full_ai_db_unsend_before_first_bubble_replans():
    aid, fan, mid = "fu_fa_db_first", 513, 9711
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    of = LiveOF()

    async def hold(*_a, **_k):
        await _unsend(aid, mid)
    with world(of), patch.object(full_ai_live, "hold_with_typing", hold):
        res = await full_ai_live.run(aid, payload(fan, mid + 1, rid), run_id=0)
    assert res == {"skipped": "fan_unsent"} and (of.calls, await live_rows(aid)) == (0, []), res
    (job,) = await _fa_jobs(aid)
    assert job["replans"] == 1, job


async def case_full_ai_unsend_at_write_gate_releases_row_and_replans():
    aid, fan, mid = "fu_fa_gate", 514, 9721
    rid = await seed_live(aid)
    await dm(aid, fan, mid, "im so bored rn", ago_s=40)
    await dm(aid, fan, mid + 1, "how was your day", ago_s=30)
    of = LiveOF()
    real = full_ai_live._reserve

    async def reserve(row, anchor):
        got = await real(row, anchor)
        await _unsend(aid, mid)
        return got
    with world(of), patch.object(full_ai_live, "_reserve", reserve):
        res = await full_ai_live.run(aid, payload(fan, mid + 1, rid), run_id=0)
    assert res == {"skipped": "fan_unsent"} and (of.calls, await live_rows(aid)) == (0, []), res
    (job,) = await _fa_jobs(aid)
    with world(of) as w:
        await full_ai_live.run(aid, job, run_id=0)
    (row,) = await live_rows(aid)
    state = json.dumps(w.jev.calls[0]["state"], ensure_ascii=False)
    assert row.status == "sent" and "bored" not in state, state


async def _welcome_unsend_before(aid: str, fid: int, replans: int) -> None:
    await _seed(aid, fid, [("out", "hey u", None), ("in", "im so bored rn", None), ("in", "wyd", None)])

    async def on_hold(n):
        if n == 1:
            await _unsend(aid, fid * 1000 + 1)
    of = WelcomeOF()
    with _seams("heyy\nwhat u up to", on_hold=on_hold):
        out = await _turn(aid, fid, of, {"replans": replans})
    assert out.kind == "double_text" and not of.sent, (out, of.sent)
    (job,) = await _welcome_jobs(aid)
    assert json.loads(job.payload_json)["replans"] == replans + 1, job.payload_json
    c = (await wc._gather(aid, {fid}))[fid]
    assert c.turn_ids == [fid * 1000 + 2], c.turn_ids


async def case_welcome_unsent_turn_line_before_reply_replans():
    await _welcome_unsend_before("fu_wc_before", 8501, 0)


async def case_welcome_unsend_before_reply_replans_past_cap():
    await _welcome_unsend_before("fu_wc_cap", 8507, _turn_watch.WELCOME.replan_cap)


async def case_welcome_mid_reply_last_worded_unsent_replans():
    aid, fid = "fu_wc_last", 8502
    await _seed(aid, fid, [("out", "hey u", None), ("in", "im so bored rn", None), ("in", "wyd", None)])

    async def on_hold(n):
        if n == 2:
            await _unsend(aid, fid * 1000 + 2)
    of = WelcomeOF()
    with _seams("heyy\nwhat u up to", on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "double_text" and of.sent == ["heyy"], (out, of.sent)


async def case_welcome_mid_reply_earlier_line_unsent_finishes():
    aid, fid = "fu_wc_early", 8503
    await _seed(aid, fid, [("out", "hey u", None), ("in", "im so bored rn", None), ("in", "wyd", None)])

    async def on_hold(n):
        if n == 2:
            await _unsend(aid, fid * 1000 + 1)
    of = WelcomeOF()
    with _seams("heyy\nwhat u up to", on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and of.sent == ["heyy", "what u up to"], (out, of.sent)


async def case_welcome_unsent_answered_line_is_ignored():
    aid, fid = "fu_wc_answered", 8506
    await _seed(aid, fid, [("in", "whats ur fav color", None), ("out", "pink obv", None), ("in", "wyd", None)])

    async def on_hold(n):
        if n == 1:
            await _unsend(aid, fid * 1000)
    of = WelcomeOF()
    with _seams("heyy\nwhat u up to", on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and of.sent == ["heyy", "what u up to"], (out, of.sent)


async def _welcome_run(aid: str, fid: int, unsent: bool) -> WelcomeOF:
    await _seed(aid, fid, [("out", "hey u", None), ("in", "hi", None)])
    if unsent:
        await _unsend(aid, fid * 1000 + 1)
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name="W", kind=wc._PURPOSE, trigger_json="{}",
                              steps_json="{}", is_enabled=True)
        s.add(rule)
        await s.flush()
        rid = rule.id
    await wc._requeue(aid, fid, None, rid)
    async with get_session() as s:
        for job in (await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == aid))).scalars():
            job.run_at = T
    of = WelcomeOF()
    with _seams("heyy"), patch.object(wc.ax, "_make_client", return_value=of):
        await wc.ax.run_once(aid, wc._PURPOSE)
    return of


async def case_welcome_turn_of_only_unsent_lines_sends_nothing():
    assert (await _welcome_run("fu_wc_ctrl", 8504, False)).sent == ["heyy"]
    assert (await _welcome_run("fu_wc_only", 8505, True)).sent == []


_harness.run()
