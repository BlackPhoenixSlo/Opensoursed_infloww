#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio
import contextlib  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from random import Random  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch

from sqlalchemy import select  # noqa: E402

import job_queue
import llm_client  # noqa: E402
import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import _info_jev as ij, wcfi_settings  # noqa: E402
from automations import _welcome_pace as wp  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AutomationRule, Fan, FanLease, Message, ScheduledJob  # noqa: E402

_T0 = datetime(2026, 6, 4, 12, 0, 0)
THINK = dict(wp.THINK_S)


def case_plan_table():
    rows = [
        ("", "simple", [2.0], 0.0, 105.0, (0.0, (0.2, 1.0), (0.2, 1.0))),
        (" ".join(["w"] * 200), "standard", [2.0], 0.0, 105.0, (30.0, (1.0, 3.0), (31.0, 33.0))),
        (" ".join(["w"] * 20), "complex", [3.0], 0.0, 105.0, (6.0, (3.0, 10.0), (9.0, 16.0))),
        (" ".join(["w"] * 20), "sensitive", [3.0], 0.0, 105.0, (6.0, (10.0, 30.0), (16.0, 36.0))),
        (" ".join(["w"] * 20), "sensitive", [3.0], 100.0, 105.0, (6.0, (10.0, 30.0), (0.0, 0.0))),
        (" ".join(["w"] * 20), "sensitive", [100.0], 0.0, 105.0, (6.0, (10.0, 30.0), (5.0, 5.0))),
        (" ".join(["w"] * 20), "sensitive", [200.0], 0.0, 105.0, (6.0, (10.0, 30.0), (0.0, 0.0))),
        ("w " * 20, "sensitive", [50.0, 50.0], 0.0, 105.0, (6.0, (10.0, 30.0), (5.0, 5.0))),
        ("hey there", None, [], 0.0, 105.0, (0.6, (1.0, 3.0), (1.6, 3.6))),
        ("hey there", "bogus", [1.0], 0.0, 105.0, (0.6, (1.0, 3.0), (1.6, 3.6))),
    ]
    for seed in range(20):
        for text, kind, typing, spent, ceil, (read, (tlo, thi), (hlo, hhi)) in rows:
            p = wp.plan(text, kind, typing, spent, wpm=200, think=THINK, rng=Random(seed), ceil_s=ceil)
            row = (text[:10], kind, typing, spent)
            assert abs(p.read_s - read) < 1e-9, (row, p)
            assert tlo <= p.think_s <= thi, (row, p)
            assert hlo - 1e-9 <= p.hold_s <= hhi + 1e-9, (row, p)
            assert p.hold_s + sum(typing) <= max(ceil, sum(typing)), (row, p)
            assert p.kind == (kind if kind in wp.KINDS else wp.FALLBACK_KIND), (row, p)


def case_plan_spent_is_subtracted_once():
    a = wp.plan("hi babe", "complex", [2.0, 4.0], 0.0, wpm=200, think=THINK, rng=Random(1))
    b = wp.plan("hi babe", "complex", [2.0, 4.0], 2.5, wpm=200, think=THINK, rng=Random(1))
    assert abs((a.hold_s - b.hold_s) - 2.5) < 1e-9 and a.typing_s == b.typing_s == (2.0, 4.0), (a, b)
    assert b.to_json()["target_s"] == round(b.read_s + b.think_s, 2), b.to_json()


def case_read_and_think_edges():
    assert wp.read_seconds("a b c", 0) == 0.0
    assert wp.read_seconds("a " * 1000, 200) == wp.READ_MAX_S
    assert wp.think_seconds("simple", {"simple": (4.0, 4.0)}, Random(0)) == 4.0
    assert 1.0 <= wp.think_seconds("nope", THINK, Random(0)) <= 3.0


def _info(fired=(), pick=None, kind="standard", recent=None, fits=None) -> ij.Info:
    stated = {f: (0.9 if f in fired else 0.1) for f in wc._EXTRACT_FIELDS}
    if recent is not None:
        stated["recent_events"] = recent
    return ij.Info(stated, pick, list(fired), kind, fits)


def _cand(msgs) -> wc._Candidate:
    c = wc._Candidate(1)
    c.messages = list(msgs)
    return c


def _fan(**kw) -> Fan:
    f = Fan(account_id="x", fan_id=1)
    for k in (*wc._EXTRACT_FIELDS, "recent_events"):
        setattr(f, k, kw.get(k))
    return f


def case_extract_gate_table():
    msgs = [("out", "hey"), ("in", "hi"), ("out", "lol same"), ("out", "how old are ya"), ("in", "29"), ("in", "u?")]
    c = _cand(msgs)
    rows = [
        (None, {}, "all"),
        (_info(), {}, None),
        (_info(["his_age"]), {}, "turn"),
        (_info(["his_age"]), {"his_age": "29"}, None),
        (_info(["his_age", "hobbies"]), {"his_age": "29"}, "turn"),
        (_info(recent=0.6), {}, "turn"),
        (_info(recent=0.1), {}, None),
        (_info(recent=0.6), {"recent_events": '["new job"]'}, None),
    ]
    for info, stored, want in rows:
        got = wc._extract_gate(_fan(**stored), c, info)
        if want is None:
            assert got is None, (info, stored, got)
        elif want == "all":
            assert got == (c, wc._EXTRACT_HISTORY_TAIL), got
        else:
            sub, tail = got
            assert sub.messages == [("out", "lol same"), ("out", "how old are ya"), ("in", "29"), ("in", "u?")], sub
            assert tail == 4, tail
    claim = _cand([("out", "im 22 and from texas lol"), ("in", "nice")])
    assert wc._extract_gate(_fan(), claim, _info()._replace(states_self_fact=0.9)) is not None, \
        "her self-claim still pulls the extract"
    assert wc._extract_gate(_fan(), claim, _info()) is None, "no Jev self-fact answer skips the extract"


class FakeOF:
    def __init__(self):
        self.sent: list[str] = []
        self._id = 9_100_000_000_000

    def send_message(self, chat_id, text, **kw) -> dict:
        self.sent.append(text)
        self._id += 1
        return {"id": self._id, "text": text, "createdAt": "2026-06-04T12:30:00+00:00"}

    def set_fan_custom_name(self, user_id, name) -> dict:
        return {"success": True}

    def set_fan_note(self, user_id, note) -> dict:
        return {"success": True}

    def mark_chat_read(self, chat_id) -> dict:
        return {"success": True}


async def _seed(aid: str, fan_id: int, msgs, **fan) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        s.add(Fan(account_id=aid, fan_id=fan_id, **fan))
        for i, (d, body) in enumerate(msgs):
            s.add(Message(account_id=aid, fan_id=fan_id, message_id=fan_id * 1000 + i,
                          direction=d, body=body, created_at=_T0 + timedelta(minutes=i)))


async def _inbound(aid: str, fan_id: int, body: str) -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan_id, message_id=fan_id * 1000 + 99, direction="in",
                      body=body, created_at=_T0 + timedelta(minutes=99)))


async def _turn(aid: str, fan_id: int, of) -> wc.TurnOutcome:
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, {}, wc._PayloadKnobs.of({}), model=model, llm_capped=False)
    c = (await wc._gather(aid, {fan_id}))[fan_id]
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
    return await wc._turn(cfg, c, f, None, of, datetime.utcnow(), set())


async def _fan_row(aid: str, fan_id: int) -> Fan:
    async with get_session() as s:
        return await s.get(Fan, (aid, fan_id))


@contextlib.contextmanager
def _seams(reply: str, info=None, *, extract: dict | None = None, holds: list | None = None, on_hold=None):
    calls: list[dict] = []

    async def chat(**kw):
        calls.append(kw)
        if kw.get("response_format"):
            data = extract or {}
            return SimpleNamespace(content=json.dumps(data), parsed=data, call_id=1)
        return SimpleNamespace(content=reply, call_id=2)

    async def ask(st, account_id, offered, *, timeout_s, lead=False, wide=False, kind=False, recent=False, gif=False,
                  talk=()):
        calls.append({"jev": st, "offered": offered, "kind": kind, "recent": recent})
        if info is None:
            raise GateError("no TypeSafe key")
        return info

    async def hold(account_id, fan_id, seconds, **kw):
        if holds is not None:
            holds.append((seconds, kw.get("quiet_s", 0.0)))
        if on_hold is not None:
            await on_hold(len(holds or []))

    real = (llm_client.chat, ij.ask, wc.hold_with_typing)
    llm_client.chat, ij.ask, wc.hold_with_typing = chat, ask, hold
    try:
        yield calls
    finally:
        llm_client.chat, ij.ask, wc.hold_with_typing = real


def _extracts(calls) -> list[dict]:
    return [c for c in calls if c.get("response_format")]


async def case_gate_skips_extract_when_nothing_new():
    aid, fid = "pace_gate_skip", 8101
    await _seed(aid, fid, [("out", "hey u"), ("in", "lol nothing much just chilling")])
    with _seams("haha same tbh", _info()) as calls:
        out = await _turn(aid, fid, FakeOF())
    assert out.kind == "sent", out
    assert not _extracts(calls), "extract ran though Jev saw no new fact"
    jev = [c for c in calls if "jev" in c]
    assert len(jev) == 1 and jev[0]["kind"] is True, jev
    assert jev[0]["jev"]["fan_new_messages"] == ["lol nothing much just chilling"], jev[0]
    assert jev[0]["jev"]["her_last_line"] == "hey u", jev[0]


async def case_gate_extracts_his_turn_when_fired():
    aid, fid = "pace_gate_fire", 8102
    await _seed(aid, fid, [("out", "hey u"), ("in", "hi"), ("out", "how old are ya"), ("in", "im 29")])
    with _seams("ooh 29 nice", _info(["his_age"]), extract={"his_age": "29"}) as calls:
        await _turn(aid, fid, FakeOF())
    (ex,) = _extracts(calls)
    chat_part = ex["messages"][1]["content"].split("Chat (oldest→newest):\n")[1]
    assert chat_part.startswith("YOU: how old are ya\nFAN: im 29\n"), chat_part
    assert "FAN: hi" not in chat_part, chat_part
    assert (await _fan_row(aid, fid)).his_age == "29"


def case_recent_noul_is_opt_in():
    assert "stated_recent_events" in ij._questions([], recent=True)
    assert "stated_recent_events" not in ij._questions([], kind=True)


async def case_recent_question_only_while_open_and_it_gates_the_extract():
    aid = "pace_recent"
    await _seed(aid, 8111, [("out", "hey u"), ("in", "just got back from vegas")])
    with _seams("omg how was it", _info(recent=0.8), extract={"recent_events": ["back from Vegas"]}) as calls:
        await _turn(aid, 8111, FakeOF())
    assert [c["recent"] for c in calls if "jev" in c] == [True]
    assert len(_extracts(calls)) == 1
    assert json.loads((await _fan_row(aid, 8111)).recent_events) == ["back from Vegas"]

    await _seed(aid, 8112, [("out", "hey u"), ("in", "just got back from vegas")], recent_events='["gym"]')
    with _seams("omg how was it", _info()) as calls:
        await _turn(aid, 8112, FakeOF())
    assert [c["recent"] for c in calls if "jev" in c] == [False], "filled: no wasted question"

    off = wcfi_settings.Settings.from_steps({"tuning": {"questions": [{"key": "recent_events", "on": False}]}})
    assert not wc._recent_open(_fan(), off) and wc._recent_open(_fan(), wcfi_settings.DEFAULTS)


async def case_gate_falls_back_to_always_extract():
    aid, fid = "pace_gate_down", 8103
    await _seed(aid, fid, [("out", "hey u"), ("in", "hi"), ("out", "how old are ya"), ("in", "im 29")])
    with _seams("ooh 29 nice", None, extract={"his_age": "29"}) as calls:
        out = await _turn(aid, fid, FakeOF())
    assert out.kind == "sent", out
    (ex,) = _extracts(calls)
    assert "FAN: hi\n" in ex["messages"][1]["content"], "Jev down: the extract reads the last 8 messages"
    assert (await _fan_row(aid, fid)).his_age == "29"


async def case_question_recorded_is_jevs_pick():
    aid, fid = "pace_pick", 8104
    await _seed(aid, fid, [("out", "heyy thanks for subbing"), ("in", "hey gorgeous just got off work")])
    with _seams("long day? what do u do for work", _info(pick="occupation")) as calls:
        await _turn(aid, fid, FakeOF())
    (gen,) = [c for c in calls if "messages" in c and not c.get("response_format")]
    system = gen["messages"][0]["content"]
    assert "what he does for work" in system and "his real name" not in system, system
    assert json.loads((await _fan_row(aid, fid)).questions_asked) == ["job"]


async def case_no_pick_keeps_the_old_list_and_top_key():
    aid, fid = "pace_nopick", 8105
    await _seed(aid, fid, [("out", "heyy thanks for subbing"), ("in", "hey gorgeous just got off work")])
    with _seams("whats ur name babe", _info()) as calls:
        await _turn(aid, fid, FakeOF())
    (gen,) = [c for c in calls if "messages" in c and not c.get("response_format")]
    assert "his real name" in gen["messages"][0]["content"] and "for work" in gen["messages"][0]["content"]
    assert json.loads((await _fan_row(aid, fid)).questions_asked) == ["name"]


async def case_double_text_before_first_bubble_sends_nothing():
    aid, fid = "pace_dbl0", 8106
    await _seed(aid, fid, [("out", "hey u"), ("in", "hi")])

    async def on_hold(n):
        if n == 1:
            await _inbound(aid, fid, "wait one more thing")
    of = FakeOF()
    with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "double_text" and out.replies_sent == 0 and of.sent == [], (out, of.sent)
    f = await _fan_row(aid, fid)
    assert not f.turn_counter and f.last_message_sent_at is None, "the aborted turn burned an attempt"
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE))).scalars().all()
    assert [json.loads(j)["only_fan_ids"] for j in jobs] == [[fid]], jobs


async def case_double_text_mid_reply_keeps_landed_bubble():
    aid, fid = "pace_dbl1", 8107
    await _seed(aid, fid, [("out", "hey u"), ("in", "hi")])

    async def on_hold(n):
        if n == 2:
            await _inbound(aid, fid, "hello??")
    of = FakeOF()
    with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "double_text" and of.sent == ["heyy"], (out, of.sent)
    f = await _fan_row(aid, fid)
    assert f.turn_counter == 1 and f.last_message_sent_at is not None, "the landed bubble was not recorded"
    assert not json.loads(f.questions_asked or "[]"), f.questions_asked
    async with get_session() as s:
        job = (await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE))).scalar_one()
    assert json.loads(job.payload_json)["only_fan_ids"] == [fid], job.payload_json
    assert job.run_at >= f.automation_paused_until


async def case_unattributed_own_bubble_does_not_stop_turn():
    aid, fid = "pace_echo", 8126
    await _seed(aid, fid, [("out", "hey u"), ("in", "hi")])
    of = FakeOF()

    async def on_hold(n):
        if n == 2:
            async with get_session() as s:
                row = (await s.execute(select(Message).where(
                    Message.account_id == aid, Message.message_id == of._id))).scalar_one()
                row.automation_kind = None

    with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and of.sent == ["heyy", "what u up to"], (out, of.sent)


async def case_hold_limits_ownership_polling():
    clock = SimpleNamespace(monotonic=lambda: 0.0)
    checks = []

    async def loss_turn(_):
        checks.append(clock.monotonic())

    async def hold(*args, cut, **kwargs):
        for tick in range(8):
            clock.monotonic = lambda: tick / 2
            assert not cut()
            await asyncio.sleep(0)

    t = SimpleNamespace(cfg=SimpleNamespace(account_id="polling", typing_indicator=False),
                        c=SimpleNamespace(fan_id=8127))
    with patch.object(wc, "time", clock), patch.object(wc, "_turn_loss", loss_turn), \
            patch.object(wc, "hold_with_typing", hold), \
            patch.object(wc, "_turn_loss_stamp", lambda *_a, **_k: object()):
        await wc._hold_turn(t, 4.0, 0.0)
    assert checks == [0.0, 2.0], checks


async def case_real_hold_cuts_on_operator_or_fan_reply():
    from automations._typing_hold import hold_with_typing

    for direction, expected, fid in [("out", "operator_replied", 8120), ("in", "double_text", 8121)]:
        aid = "pace_hold_cut"
        await _seed(aid, fid, [("in", "hi " * 80)])

        async def hold(*args, **kwargs):
            assert args[2] >= 10, args
            async def add_message():
                await asyncio.sleep(0.1)
                async with get_session() as session:
                    session.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 1,
                                        direction=direction, body="hey again", created_at=_T0 + timedelta(seconds=1)))
            async with asyncio.TaskGroup() as group:
                group.create_task(add_message())
                await asyncio.wait_for(hold_with_typing(*args, **kwargs), 4)

        real = wc.test_mode
        wc.test_mode = lambda: False
        of = FakeOF()
        try:
            with _seams("hey there", _info(kind="sensitive")):
                wc.hold_with_typing = hold
                out = await _turn(aid, fid, of)
        finally:
            wc.test_mode = real
        assert out.kind == expected and not of.sent, (out, of.sent)
        async with get_session() as s:
            jobs = (await s.execute(select(ScheduledJob.payload_json).where(
                ScheduledJob.account_id == aid))).scalars().all()
        assert [json.loads(j)["only_fan_ids"] for j in jobs] == ([] if direction == "out" else [[fid]])


async def case_closing_ppv_stops_if_operator_replied_during_eligibility_check():
    from unittest.mock import patch

    aid, fid = "pace_ppv_operator", 8125
    await _seed(aid, fid, [("in", "hey")])
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    payload = {"closing_ppv_media_ids": [11], "closing_ppv_text": "here you go",
               "closing_ppv_price_cents": 1500}
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=True)
    c = (await wc._gather(aid, {fid}))[fid]
    c.close_reason, c.close_msg_n = "too_long", 10

    async def owners(*_args):
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 1,
                          direction="out", body="I'll handle it", created_at=_T0 + timedelta(seconds=1)))
        return []

    of = FakeOF()
    with patch.object(wc.extras, "owners", owners):
        out = await wc._turn(cfg, c, await _fan_row(aid, fid), None, of, datetime.utcnow(), set())
    assert out.kind == "operator_replied" and not of.sent, (out, of.sent)
    f = await _fan_row(aid, fid)
    assert f.gather_close_sending_at is None and f.gather_close_at is None


async def case_requeue_uses_original_rule_and_drops_when_switched_off():
    aid, fid = "pace_rule_off", 8122
    await _seed(aid, fid, [("in", "hey")])
    async with get_session() as s:
        first = AutomationRule(account_id=aid, name="A", kind=wc._PURPOSE, trigger_json="{}",
                               steps_json='{"tuning":{"history_tail":6}}', is_enabled=True)
        second = AutomationRule(account_id=aid, name="B", kind=wc._PURPOSE, trigger_json="{}",
                                steps_json="{}", is_enabled=True)
        s.add_all([first, second])
        await s.flush()
        first_id, second_id = first.id, second.id
    settings, rid = await wc._load_rule_settings(aid, {})
    assert (wcfi_settings.Settings.from_steps(settings).history_tail, rid) == (6, first_id)

    async def on_hold(_):
        async with get_session() as s:
            (await s.get(AutomationRule, second_id)).is_enabled = False
        await _inbound(aid, fid, "another thought")

    with patch.object(job_queue, "current_rule_id", return_value=second_id):
        settings, rid = await wc._load_rule_settings(aid, {})
        assert settings == {} and rid == second_id
        with _seams("hey there", _info(), holds=[], on_hold=on_hold):
            of = FakeOF()
            out = await _turn(aid, fid, of)
    assert out.kind == "rule_disabled" and not of.sent, (out, of.sent)
    async with get_session() as s:
        assert await s.get(FanLease, (aid, fid)) is None
    with patch.object(job_queue, "current_rule_id", return_value=first_id):
        await wc._requeue(aid, fid, None, second_id)
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == aid))).scalars().all()
    assert jobs == []


async def case_jev_and_extract_inputs_are_bounded():
    aid, fid = "pace_input_clip", 8123
    await _seed(aid, fid, [("out", "old"), *(("in", f"{i} " + "x" * 1000) for i in range(12))])
    with _seams("hey there", _info(["his_age"])) as calls:
        await _turn(aid, fid, FakeOF())
    (state,) = [c["jev"] for c in calls if "jev" in c]
    assert len(state["fan_new_messages"]) == 8
    assert not state["thread"] and all(len(m) == wc.MSG_CLIP for m in state["fan_new_messages"])
    (ex,) = _extracts(calls)
    chat = ex["messages"][1]["content"].split("Chat (oldest→newest):\n")[1].split("\n\n")[0]
    assert len(chat.splitlines()) == 8 and all(len(line) <= 5 + wc.MSG_CLIP for line in chat.splitlines())


async def case_unresolvable_sticker_counts_one_attempt():
    from unittest.mock import patch

    aid, fid = "pace_unresolved_sticker", 8124
    await _seed(aid, fid, [("in", "good night babe")])
    of = FakeOF()
    with _seams("STICKER: sleepy", _info()), patch.object(wc, "_turn_gif_mode", return_value=("force", "test")), \
            patch.object(wc.cat_stickers, "pick_gif", return_value=None):
        out = await _turn(aid, fid, of)
    assert out.kind == "sticker_failed" and not of.sent
    assert (await _fan_row(aid, fid)).turn_counter == 1


class GifOF(FakeOF):
    def __init__(self):
        super().__init__()
        self.gifs: list[tuple[int, str]] = []

    def send_message(self, chat_id, text, **kw) -> dict:
        if kw.get("giphy_id"):
            self.gifs.append((len(self.sent), kw["giphy_id"]))
        return super().send_message(chat_id, text, **kw)


async def case_ladder_gif_lands_after_the_text_and_counts():
    from automations.fan_state import fan_state

    fid = 8200
    msgs = [("out", "hey u"), ("in", "hi"), ("out", "whats ur name"), ("in", "im tom haha")]

    async def run(aid, fits, **fan):
        await _seed(aid, fid, msgs, **{"turn_counter": 2, **fan})
        of = GifOF()
        with _seams("cute name tom", _info(fits=fits)):
            out = await _turn(aid, fid, of)
        wc.cat_stickers.restore(aid, fid, None)
        return out, of, fan_state(await _fan_row(aid, fid), wc.GIF_KEY)

    out, of, st = await run("pace_ladder_held", 0.69)
    assert out.kind == "sent" and out.stickers_sent == 0 and not of.gifs and not st, (out, of.sent)
    out, of, first = await run("pace_ladder_1", 0.71)
    assert out.kind == "sent" and out.stickers_sent == 1, out
    assert of.sent[-1] == "" and of.sent[0] and of.gifs == [(len(of.sent) - 1, of.gifs[0][1])], of.sent
    assert first.get("sent_at") and first.get("n") == 1, first
    seen = json.dumps({wc.GIF_KEY: first})
    out, _, st = await run("pace_ladder_2_held", 0.79, turn_counter=4, custom_fields=seen)
    assert out.stickers_sent == 0 and st == first, (out, st)
    out, _, second = await run("pace_ladder_2", 0.81, turn_counter=4, custom_fields=seen)
    assert out.stickers_sent == 1 and second == {"sent_at": first["sent_at"], "n": 2, "tag": second["tag"]}, (out, second)
    assert first.get("tag") and second["tag"] != first["tag"], (first, second)
    done = json.dumps({wc.GIF_KEY: {**first, "n": 3}})
    out, _, st = await run("pace_ladder_done", 0.99, turn_counter=6, custom_fields=done)
    assert out.stickers_sent == 0 and st["n"] == 3, (out, st)


async def case_gif_only_turn_drops_the_text():
    aid = "pace_gif_only"
    fid = 8300
    n = next(k for k in range(8, 400) if wc.ladder_gif(sent_n=1, ladder=(0.7, 0.8), fits=0.9, fan_id=fid,
                                                       reply_n=k + 1, only_pct=5)[0] == "force_solo")
    asked_3 = [("out", "whats ur name?"), ("in", "tom"), ("out", "where u from?"), ("in", "ohio"),
               ("out", "what do u do?")]
    gif_seen = json.dumps({wc.GIF_KEY: {"sent_at": "2026-12-01T00:00:00"}})
    gif_info = _info(fits=0.9)
    await _seed(aid, fid, [*asked_3, ("in", "haha ok")], turn_counter=n, custom_fields=gif_seen)
    of = GifOF()
    with _seams("lol same", gif_info):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and out.stickers_sent == 1 and of.sent == [""] and len(of.gifs) == 1, (out, of.sent)
    wc.cat_stickers.restore(aid, fid, None)
    for i, msgs in enumerate(([("out", "hey u"), ("in", "haha ok")], [*asked_3, ("in", "haha what about u?")])):
        await _seed(f"{aid}_{i}", fid, msgs, turn_counter=n, custom_fields=gif_seen)
        of = GifOF()
        with _seams("lol same", _info()):
            out = await _turn(f"{aid}_{i}", fid, of)
        assert out.kind == "sent" and of.sent == ["lol same"] and not of.gifs, (i, out, of.sent)
        wc.cat_stickers.restore(f"{aid}_{i}", fid, None)


def case_handoff_fan_run_uses_the_admitted_anchor():
    c = _cand([("out", "question"), ("in", "answer"), ("out", "welcome!")])
    c.handoff_index = 1
    assert wc._fan_turn(c) == (1, "question", ["answer"])


async def case_live_pace_holds_quiet_before_first_bubble():
    aid, fid = "pace_live", 8108
    await _seed(aid, fid, [("out", "hey u"), ("in", " ".join(["word"] * 40))])
    holds: list = []
    real = wc.test_mode
    wc.test_mode = lambda: False
    try:
        with _seams("heyy\nwhat u up to", _info(kind="complex"), holds=holds):
            out = await _turn(aid, fid, FakeOF())
    finally:
        wc.test_mode = real
    assert out.kind == "sent" and len(holds) == 2, (out, holds)
    (total0, quiet0), (_, quiet1) = holds
    assert 12.0 - 1.0 <= quiet0 <= 12.0 + 10.0 and quiet1 == 0.0, holds
    assert total0 == quiet0, "test mode keeps typing at 0 wpm"


async def case_pace_off_holds_nothing_extra():
    aid, fid = "pace_off", 8109
    await _seed(aid, fid, [("out", "hey u"), ("in", " ".join(["word"] * 40))])
    async with get_session() as s:
        s.add(wc.AutomationRule(account_id=aid, name="w", kind=wc._PURPOSE, trigger_json="{}",
                                steps_json=json.dumps({"tuning": {"pace_on": False, "gifs_on": False}}), is_enabled=True))
    holds: list = []
    real = wc.test_mode
    wc.test_mode = lambda: False
    try:
        with _seams("heyy", _info(kind="sensitive"), holds=holds) as calls:
            await _turn(aid, fid, FakeOF())
    finally:
        wc.test_mode = real
    assert holds == [(0.0, 0.0)], holds
    assert [c["kind"] for c in calls if "jev" in c] == [False], "reply kind asked with timing off"


async def _message(aid, fid, offset, minutes, direction, kind=None):
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + offset,
                      direction=direction, body="another thought", automation_kind=kind,
                      created_at=_T0 + timedelta(minutes=minutes)))


async def case_partial_reply_does_not_count_unsent_job_ask():
    aid, fid = "pace_partial_job", 8104
    await _seed(aid, fid, [("out", "heyy thanks for subbing"), ("in", "hey gorgeous just got off work")])

    async def on_hold(n):
        if n == 2:
            await _inbound(aid, fid, "wait")

    of = FakeOF()
    with _seams("oh really?\nwhat do u do for work", _info(pick="occupation"),
                holds=[], on_hold=on_hold) as calls:
        out = await _turn(aid, fid, of)
    (gen,) = [c for c in calls if "messages" in c and not c.get("response_format")]
    assert "what he does for work" in gen["messages"][0]["content"], gen
    assert out.kind == "double_text" and of.sent == ["oh really?"], (out, of.sent)
    assert not json.loads((await _fan_row(aid, fid)).questions_asked or "[]")


async def case_operator_takeover_preserves_pause():
    aid, fid = "pace_operator_pause", 8131
    await _seed(aid, fid, [("in", "hey")])
    expiries = []

    async def on_hold(n):
        if n == 2:
            await _message(aid, fid, 1, 60, "out")
            expiries.append(await wc.ax.start_fan_cooldown(aid, fid, cooldown_s=600))

    of = FakeOF()
    with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "operator_replied" and of.sent == ["heyy"], (out, of.sent)
    assert (await _fan_row(aid, fid)).automation_paused_until == expiries[0]


async def case_operator_during_attempt_write_stops_dispatch():
    aid, fid = "pace_operator_bump", 8132
    await _seed(aid, fid, [("in", "hey")])
    bump = wc._bump_attempt

    async def bump_then_reply(*args):
        await bump(*args)
        await _message(aid, fid, 1, 60, "out")

    of = FakeOF()
    with _seams("hey there", _info()), patch.object(wc, "_bump_attempt", bump_then_reply):
        out = await _turn(aid, fid, of)
    assert out.kind == "operator_replied" and not of.sent, (out, of.sent)


async def case_backfilled_operator_message_does_not_take_over():
    aid, fid = "pace_operator_backfill", 8133
    await _seed(aid, fid, [("in", "hey")])

    async def on_hold(_):
        await _message(aid, fid, 1, -1, "out")

    of = FakeOF()
    with _seams("hey there", _info(), holds=[], on_hold=on_hold):
        out = await _turn(aid, fid, of)
    assert out.kind == "sent" and of.sent == ["hey there"], (out, of.sent)


async def _closing_turn(aid, fid, of):
    await _seed(aid, fid, [("in", "hey")])
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    payload = {"closing_ppv_media_ids": [11]}
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=True)
    c = (await wc._gather(aid, {fid}))[fid]
    c.close_reason, c.close_msg_n = "too_long", 10
    with patch.object(wc.extras, "owners", return_value=[]):
        return await wc._turn(cfg, c, await _fan_row(aid, fid), None, of, datetime.utcnow(), set())


async def case_operator_during_ppv_anchor_write_clears_anchor():
    aid, fid = "pace_operator_anchor", 8134
    write = wc._set_close_anchor

    async def write_then_reply(aid, fid, anchor, *args, **kwargs):
        await write(aid, fid, anchor, *args, **kwargs)
        if anchor is not None:
            await _message(aid, fid, 1, 60, "out")

    of = FakeOF()
    with patch.object(wc, "_set_close_anchor", write_then_reply):
        out = await _closing_turn(aid, fid, of)
    assert out.kind == "operator_replied" and not of.sent, (out, of.sent)
    assert (await _fan_row(aid, fid)).gather_close_sending_at is None


async def case_ppv_ownership_read_failure_stays_retryable():
    aid, fid = "pace_ppv_read_failure", 8135
    of = FakeOF()
    with patch.object(wc, "_turn_loss", side_effect=RuntimeError("DB unavailable")):
        out = await _closing_turn(aid, fid, of)
    assert (out.kind, out.errors, out.newly_skiplisted) == ("send_failed", 1, 0), out
    row = await _fan_row(aid, fid)
    assert not of.sent and row.gather_close_sending_at is None
    assert row.automation_paused_until > datetime.utcnow() + timedelta(minutes=30), row.automation_paused_until


async def _bound_followup_preview(payload_dry_run: bool):
    aid, fid = f"pace_followup_dry_run_{payload_dry_run}", 8136
    await _seed(aid, fid, [("in", "hey")])
    await _seed(aid, fid + 1, [("in", "another fan")])
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name="dry", kind=wc._PURPOSE, trigger_json="{}",
                              steps_json=json.dumps({"dry_run": not payload_dry_run, "force_ids": [fid],
                                                     "only_fan_ids": [fid + 1]}), is_enabled=True)
        s.add(rule)
        await s.flush()
        rid = rule.id
    assert await job_queue.enqueue_followup(aid, wc._PURPOSE, payload={"only_fan_ids": [fid], "dry_run": payload_dry_run}, rule_id=rid)
    of = FakeOF()
    force = []

    async def filter_candidates(_, candidates, *, extra_allowed_ids, **kwargs):
        force.append(extra_allowed_ids)
        assert candidates == [fid], candidates
        return candidates

    with _seams("hey there", _info()), patch.object(wc.ax, "_make_client", return_value=of), \
            patch("audience_include.filter_candidates", filter_candidates):
        stats = await wc.ax.run_once(aid, wc._PURPOSE)
    assert stats["dry_run"] and stats["candidates"] == 1 and not of.sent, (stats, of.sent)
    assert force == [{fid}], force


async def case_bound_followup_uses_dry_run_force_ids_and_fan_scope():
    await _bound_followup_preview(False)


async def case_bound_followup_keeps_the_job_dry_run():
    await _bound_followup_preview(True)


async def _run_followup(aid, fid, of, reply, calls=None):
    async with get_session() as s:
        for job in (await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == aid))).scalars():
            job.run_at = _T0
        (await s.get(Fan, (aid, fid))).automation_paused_until = _T0
    with _seams(reply, _info()) as seen, patch.object(wc.ax, "_make_client", return_value=of):
        stats = await wc.ax.run_once(aid, wc._PURPOSE)
    if calls is not None:
        calls.extend(seen)
    return stats


async def case_interrupted_inbound_before_own_bubble_is_resumed_unless_operator_replies():
    for fid, late in [(8138, None), (8139, None), (8141, "image_reply")]:
        operator = fid == 8139
        aid = f"pace_resume_{fid}"
        await _seed(aid, fid, [("in", "hey")])

        async def on_hold(n):
            if n == 2:
                await _message(aid, fid, 1, 15, "in")

        of = FakeOF()
        with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
            out = await _turn(aid, fid, of)
        assert out.kind == "double_text" and of.sent == ["heyy"], (out, of.sent)
        if operator or late:
            await _message(aid, fid, 2, 20, "out", kind=late)
        async with get_session() as s:
            payload = json.loads((await s.execute(
                select(ScheduledJob.payload_json).where(ScheduledJob.account_id == aid))).scalar_one())
        stats = await _run_followup(aid, fid, of, "oh hi again")
        assert stats["candidates"] == (0 if operator else 1), (fid, stats)
        assert of.sent == (["heyy"] if operator else ["heyy", "oh hi again"]), (fid, of.sent)
        await job_queue.enqueue_followup(aid, wc._PURPOSE, payload=payload)
        stats = await _run_followup(aid, fid, of, "duplicate")
        assert stats["candidates"] == 0 and "duplicate" not in of.sent, (fid, stats, of.sent)


async def case_wordless_interrupt_is_answered_not_the_stale_line():
    for fid, minutes in [(8142, 31), (8143, 15)]:
        aid = f"pace_wordless_{fid}"
        await _seed(aid, fid, [("in", "hey")])

        async def on_hold(n):
            if n == 2:
                async with get_session() as s:
                    s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 1, direction="in",
                                  body="", image_desc="a selfie", created_at=_T0 + timedelta(minutes=minutes)))

        of = FakeOF()
        with _seams("heyy\nwhat u up to", _info(), holds=[], on_hold=on_hold):
            out = await _turn(aid, fid, of)
        assert out.kind == "double_text" and of.sent == ["heyy"], (out, of.sent)
        calls: list[dict] = []
        stats = await _run_followup(aid, fid, of, "cute pic", calls)
        assert stats["candidates"] == 1 and of.sent == ["heyy", "cute pic"], (fid, stats, of.sent)
        (jev,) = [c["jev"] for c in calls if "jev" in c]
        run = jev["fan_new_messages"]
        assert run[-1] == "[he sent: a selfie]" and (minutes < 30 or run == run[-1:]), (fid, run)


_harness.run()
