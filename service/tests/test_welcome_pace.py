#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from random import Random  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select  # noqa: E402

import llm_client  # noqa: E402
import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import _info_jev as ij, wcfi_settings  # noqa: E402
from automations import _welcome_pace as wp  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message, ScheduledJob  # noqa: E402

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
            assert p.hold_s + (typing[0] if typing else 0) <= max(ceil, typing[0] if typing else 0), (row, p)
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


def _info(fired=(), pick=None, kind="standard", recent=None) -> ij.Info:
    stated = {f: (0.9 if f in fired else 0.1) for f in wc._EXTRACT_FIELDS}
    if recent is not None:
        stated["recent_events"] = recent
    return ij.Info(stated, pick, list(fired), kind)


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
    assert wc._extract_gate(_fan(), claim, _info()) is not None, "her self-claim still pulls the extract"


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

    async def ask(st, account_id, offered, *, timeout_s, lead=False, wide=False, kind=False, recent=False):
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
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE))).scalars().all()
    assert [json.loads(j)["only_fan_ids"] for j in jobs] == [[fid]], jobs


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
                                steps_json=json.dumps({"tuning": {"pace_on": False}}), is_enabled=True))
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


_harness.run()
