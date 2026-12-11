#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import pathlib  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
import automations.welcome_chatter_for_info as wc  # noqa: E402
from automations import _daylog, _info_jev as ij, _jev, _outbound, _persona  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message  # noqa: E402

_DAY = {
    "date": "2026-08-06", "weekday": "Thursday",
    "beats": [
        {"id": "m1", "slot": "morning_1", "text": "up early, dogs wouldn't let me sleep in"},
        {"id": "m2", "slot": "morning_2", "text": "took the pups up the ridge trail before it got hot"},
        {"id": "a1", "slot": "afternoon_1", "text": "back home, legs are dead but worth it"},
        {"id": "a2", "slot": "afternoon_2", "text": "made a huge iced coffee and did nothing"},
        {"id": "e1", "slot": "evening", "text": "heading out two-steppin later if i can move"},
        {"id": "n1", "slot": "night", "text": "home, boots off, dog on my feet"},
    ],
    "covers": [],
}
_ASKED = "HE ASKED ABOUT YOUR DAY"
_PERSONA = "Ella, 20, Argentine.\n\nTHESE ARE THE FACTS ABOUT YOU.\n- Lives in: Buenos Aires"
_TALK = ("asks_her_day", "asks_about_her", "states_self_fact")


def _info(**talk) -> ij.Info:
    return ij.Info({f: 0.05 for f in wc._EXTRACT_FIELDS}, None, [], "standard", **talk)


def _cand(msgs) -> wc._Candidate:
    c = wc._Candidate(1)
    c.messages = list(msgs)
    c.last_dir = msgs[-1][0]
    c.last_body = msgs[-1][1]
    return c


def _full_fan() -> Fan:
    f = Fan(account_id="x", fan_id=1)
    for k in wc._EXTRACT_FIELDS:
        setattr(f, k, "known")
    f.recent_events = '["new job"]'
    return f


class _Res:
    def __init__(self, content="{}", parsed=None):
        self.content, self.parsed = content, parsed


def case_shared_functions_keep_regex_without_an_answer():
    assert _ASKED in _daylog.day_ask_block(_DAY, 10, "hows your day going babe")
    assert _daylog.day_ask_block(_DAY, 10, "you're gorgeous") == ""
    day = _daylog.Day(_DAY, 10)
    assert _ASKED in day.user_block(None, "what are you up to")
    assert _ASKED not in day.user_block(None, "you look amazing today")
    assert not set(_TALK) & set(ij._questions(["hobbies"], kind=True, gif=True))
    assert all(getattr(_info(), q) is None for q in _TALK)


def case_day_line_follows_the_answer():
    assert _ASKED in _daylog.day_ask_block(_DAY, 10, "hows ur day been", asked=True)
    assert _daylog.day_ask_block(_DAY, 10, "hows your day going babe", asked=False) == ""
    assert _daylog.day_ask_block(_DAY, None, "hbu", asked=True) == "", "no hour still means no day line"
    assert _daylog.day_ask_block({}, 10, "hbu", asked=True) == ""
    day = _daylog.Day(_DAY, 10)
    assert _ASKED in day.user_block(None, "hbu", asked=True)
    assert _ASKED not in day.user_block(None, "what are you up to", asked=False)
    for asks_day, last, want in ((True, "hbu", True), (False, "hows your day going", False),
                                 (None, "hows your day going", True), (None, "hbu", False)):
        msgs, _ = wc._build_messages("You are Ava.", Fan(account_id="x", fan_id=1), _cand([("in", last)]),
                                     set(), day=day, asks_day=asks_day)
        assert (_ASKED in msgs[1]["content"]) is want, (asks_day, last)
    msgs, _ = wc._build_messages("You are Ava.", Fan(account_id="x", fan_id=1),
                                 _cand([("in", "hbu"), ("out", "heyy")]), set(), day=day, asks_day=True)
    assert _ASKED not in msgs[1]["content"], "her own last line never earns the day line"


def _gen_turn(info):
    cfg = SimpleNamespace(
        persona="You are Ava.", settings=wc.DEFAULTS, style_on=False, nonnative_on=False, painful_on=True,
        factground_on=False, clock_tz=None, day=_daylog.Day(_DAY, 10), voice_blocks=wc._voice.HER,
        guardrail=wc.ONPLATFORM_GUARDRAIL, fan_address=None, model="m", account_id="acc")
    return SimpleNamespace(cfg=cfg, c=_cand([("out", "heyy"), ("in", "hows ur day been")]),
                           f=Fan(account_id="acc", fan_id=1), profile=None, info=info,
                           out=SimpleNamespace(kind=None, errors=0))


async def case_welcome_turn_passes_the_day_answer():
    seen = []

    def build(*a, **kw):
        seen.append(kw.get("asks_day", "missing"))
        return [{"role": "system", "content": ""}, {"role": "user", "content": ""}], []

    async def chat(**_kw):
        return _Res("hii")

    with patch.object(wc, "_build_messages", build), patch.object(wc, "freed_chat", chat):
        for info, want in ((_info(asks_her_day=0.9), True), (_info(asks_her_day=0.1), False),
                           (_info(), None), (None, None)):
            seen.clear()
            await wc._turn_generate(_gen_turn(info), set(), None, "en", "skip")
            assert seen == [want], (info, seen)


def _consistency(draft, last, asked):
    import asyncio
    calls = []

    async def chat(**kw):
        calls.append(kw)
        return _Res(json.dumps({"contradicts": False, "which": "", "fix": ""}))

    f = Fan(account_id="acc", fan_id=1)
    with patch.object(llm_client, "chat", chat):
        asyncio.run(_persona.verify_self_consistency(
            "acc", 1, f, draft, _PERSONA, "m", "welcome_chatter_for_info", last_inbound=last,
            asked_about_her=asked))
    return len(calls)


def case_consistency_gate_follows_the_answer():
    assert _consistency("guess 😏", "wat do u do for fun", True) == 1
    assert _consistency("guess 😏", "how old are you", False) == 0
    assert _consistency("guess 😏", "how old are you", None) == 1, "no answer = regex"
    assert _consistency("guess 😏", "wat do u do for fun", None) == 0, "regex misses this one"
    assert _consistency("i live alone babe", "send me a pic", False) == 1, "her draft side stays regex"


async def case_finalize_draft_forwards_the_answer():
    seen = []

    async def verify(*a, **kw):
        seen.append(kw.get("asked_about_her", "missing"))
        return a[3]

    ctx = _outbound.ConsistencyCtx(fan=Fan(account_id="a", fan_id=1), persona="p", model="m",
                                   last_inbound="x", asked_about_her=True)
    with patch.object(_outbound, "verify_self_consistency", verify):
        await _outbound.finalize_draft("hi", account_id="a", fan_id=1, purpose="p", consistency=ctx)
    assert seen == [True], seen
    assert _outbound.ConsistencyCtx(fan=None, persona="", model="").asked_about_her is None


async def case_welcome_turn_passes_the_about_answer():
    seen = []

    async def fin(raw, **kw):
        seen.append(kw["consistency"])
        return raw, None

    def turn(info, on=True):
        cfg = SimpleNamespace(account_id="acc", settings=wc.DEFAULTS, strip_emoji_on=False, consistency_on=on,
                              model="m", persona="p", voice_blocks=wc._voice.HER)
        c = _cand([("in", "wat do u do for fun")])
        c.last_in_id = 1
        return SimpleNamespace(cfg=cfg, c=c, f=Fan(account_id="acc", fan_id=1), info=info)

    with patch.object(wc, "finalize_draft", fin):
        for info, want in ((_info(asks_about_her=0.9), True), (_info(asks_about_her=0.2), False),
                           (_info(), None), (None, None)):
            seen.clear()
            await wc._turn_tag_and_finalize(turn(info), "haha", "skip")
            assert seen[0].asked_about_her is want and seen[0].last_inbound == "wat do u do for fun", (info, seen)
        seen.clear()
        await wc._turn_tag_and_finalize(turn(_info(asks_about_her=0.9), on=False), "haha", "skip")
        assert seen == [None]


def case_extract_gate_follows_the_answer():
    f = _full_fan()
    nurse = _cand([("in", "hey"), ("out", "lol im a nurse"), ("in", "nice")])
    sea = _cand([("in", "hey"), ("out", "i grew up by the sea"), ("in", "nice")])
    assert wc._extract_gate(f, nurse, _info(states_self_fact=0.9)) is not None
    assert wc._extract_gate(f, sea, _info(states_self_fact=0.1)) is None
    assert wc._extract_gate(f, sea, _info()) is not None, "no answer = regex"
    assert wc._extract_gate(f, nurse, _info()) is None, "regex misses this one"
    assert wc._extract_gate(f, sea, None) == (sea, wc._EXTRACT_HISTORY_TAIL)
    gate = wc._extract_gate(f, nurse, _info(states_self_fact=0.9))
    sub, _ = gate
    assert wc._extract_worthwhile(f, sub, self_fact=True)
    assert not wc._extract_worthwhile(f, sub, self_fact=False)
    assert not wc._extract_worthwhile(f, sub), "the shared default stays regex"
    assert wc._extract_worthwhile(f, wc._extract_gate(f, sea, _info())[0])


async def case_welcome_turn_passes_the_self_fact_answer():
    calls = []

    async def chat(**kw):
        calls.append(kw)
        return _Res("{}", {})

    def turn(msgs):
        cfg = SimpleNamespace(account_id="acc", model="m", persona="p")
        return SimpleNamespace(cfg=cfg, c=_cand(msgs), f=_full_fan(), info=None, extract_ran=False)

    nurse = [("in", "hey"), ("out", "lol im a nurse"), ("in", "nice")]
    sea = [("in", "hey"), ("out", "i grew up by the sea"), ("in", "nice")]
    for msgs, info, want in ((nurse, _info(states_self_fact=0.9), 1), (sea, _info(states_self_fact=0.1), 0),
                             (sea, _info(), 1), (nurse, _info(), 0)):
        calls.clear()

        async def jev(*_a, info=info):
            return info

        t = turn(msgs)
        with patch.object(wc, "_ask_jev", jev), patch.object(wc, "freed_chat", chat):
            await wc._turn_fill_facts(t, save=False)
        assert len(calls) == want and t.extract_ran is bool(want), (msgs, info, calls)


class _FakeJev:
    def __init__(self, talk):
        self.talk, self.calls = talk, []

    async def system_one(self, state, questions, model=None):
        self.calls.append(questions)
        nouls = {q: SimpleNamespace(noul=0.05) for q in questions if q.startswith("stated_")}
        nouls.update({q: SimpleNamespace(noul=v) for q, v in self.talk.items() if q in questions})
        choices = {"reply_kind": SimpleNamespace(choice="standard", probabilities={"standard": 0.9}),
                   "next_question": SimpleNamespace(choice="none", probabilities={"none": 0.9})}
        return SimpleNamespace(model=ij.MODEL, nouls=nouls, choices=choices)


async def case_ask_returns_each_answer_or_none():
    async def key(_aid):
        return "test-key-not-real"

    jev = _FakeJev({"asks_her_day": 0.8, "asks_about_her": float("nan")})
    with patch.object(ij, "_client", lambda _k: jev), patch.object(tenant_keys, "typesafe_key_for", key):
        got = await ij.ask({}, "acc", [], timeout_s=5, talk=_TALK)
    q = jev.calls[0]
    for qid, wording in (("asks_her_day", ij.ASKS_HER_DAY), ("asks_about_her", ij.ASKS_ABOUT_HER),
                         ("states_self_fact", ij.STATES_SELF_FACT)):
        assert q[qid].instructions == wording["instructions"], qid
    assert ij.SELF_TALK == {"asks_her_day": ij.ASKS_HER_DAY, "asks_about_her": ij.ASKS_ABOUT_HER,
                            "states_self_fact": ij.STATES_SELF_FACT}
    assert (got.asks_her_day, got.asks_about_her, got.states_self_fact) == (0.8, None, None), got
    assert got.stated and got.pick is None, "a bad talk answer drops only that answer"


async def case_welcome_asks_about_her_only_with_the_check_on():
    seen = []

    async def ask(*_a, **kw):
        seen.append(kw.get("talk"))
        return _info()

    def cfg(on):
        return SimpleNamespace(account_id="acc", settings=wc.DEFAULTS, consistency_on=on,
                               sticker_cfg=SimpleNamespace(enabled=False))

    c = _cand([("out", "heyy"), ("in", "hows ur day been")])
    with patch.object(ij, "ask", ask):
        await wc._ask_jev(cfg(True), c, Fan(account_id="acc", fan_id=1), set())
        await wc._ask_jev(cfg(False), c, Fan(account_id="acc", fan_id=1), set())
    assert set(seen[0]) == set(_TALK), seen
    assert set(seen[1]) == {"asks_her_day", "states_self_fact"}, seen


def case_bars_are_named():
    for bar in (wc.DAY_ASK_BAR, wc.ABOUT_HER_BAR, wc.SELF_FACT_BAR):
        assert 0.0 < bar < 1.0
    assert wc._said(None, "asks_her_day", 0.5) is None
    assert wc._said(_info(), "asks_her_day", 0.5) is None
    assert wc._said(_info(asks_her_day=0.5), "asks_her_day", 0.5) is True
    assert wc._said(_info(asks_her_day=0.49), "asks_her_day", 0.5) is False


def case_docs_name_the_questions():
    root = pathlib.Path(__file__).resolve().parents[2] / "docs" / "prompts"
    readme = (root / "README.md").read_text()
    repo = (root / "new" / "current-repo.md").read_text()
    for nid, q in (("NEW-197", ij.ASKS_HER_DAY), ("NEW-198", ij.ASKS_ABOUT_HER), ("NEW-199", ij.STATES_SELF_FACT)):
        assert nid in readme and nid in repo, nid
        for text in (q["instructions"], q["criteria"]["true"], q["criteria"]["false"]):
            assert text in repo, (nid, text[:40])


class _CountingJev:
    def __init__(self, **nouls):
        self.nouls, self.calls = nouls, []

    async def system_one(self, state, questions, model=None, **_kw):
        from typesafe_sdk import Choice
        self.calls.append(set(questions))
        nouls, choices = {}, {}
        for q, spec in questions.items():
            if isinstance(spec, Choice):
                crit = list(spec.criteria)
                pick = next((k for k in ("none", "standard", "false") if k in crit), crit[0])
                choices[q] = SimpleNamespace(choice=pick, probabilities={k: float(k == pick) for k in crit})
            else:
                nouls[q] = SimpleNamespace(noul=self.nouls.get(q, 0.05))
        return SimpleNamespace(model=ij.MODEL, nouls=nouls, choices=choices)


class _FakeOF:
    def __init__(self):
        self.sent, self._id = [], 9_200_000_000_000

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


async def _live(fid, msgs, jev, consistency=False, reply="haha guess"):
    aid, t0 = f"talk_live_{fid}", datetime(2026, 6, 4, 12, 0, 0)
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add(Fan(account_id=aid, fan_id=fid))
        for i, (d, body) in enumerate(msgs):
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + i, direction=d, body=body,
                          created_at=t0 + timedelta(minutes=i)))
    calls = []

    async def chat(**kw):
        calls.append(kw)
        if kw.get("response_format"):
            return SimpleNamespace(content="{}", parsed={}, call_id=1)
        return SimpleNamespace(content=reply, call_id=2)

    async def hold(*_a, **_kw):
        return None

    async def key(_aid):
        return "test-key-not-real"

    async def day(*_a, **_kw):
        return _daylog.Day(_DAY, 10)

    async def flags(_aid):
        return {wc._PURPOSE: consistency}

    async def persona(_aid):
        return _PERSONA

    with patch.object(llm_client, "chat", chat), patch.object(wc, "hold_with_typing", hold), \
            patch.object(_jev, "client", lambda *_a, **_k: jev), patch.object(tenant_keys, "typesafe_key_for", key), \
            patch.object(_daylog, "load_day", day), patch.object(wc, "load_consistency_flags", flags), \
            patch.object(wc, "_load_persona", persona):
        model = await wc.resolve_model(aid, wc._PURPOSE, None)
        cfg = await wc._load_run_config(aid, {}, wc._PayloadKnobs.of({}), model=model, llm_capped=False)
        c = (await wc._gather(aid, {fid}))[fid]
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
        out = await wc._turn(cfg, c, f, None, _FakeOF(), datetime.utcnow(), set())
    assert out.kind == "sent", out
    return _split(calls)


def _split(calls):
    writer = [c for c in calls if not c.get("response_format")]
    check = [c for c in calls if c.get("response_format")
             and c["messages"][0]["content"] == _persona._CONSISTENCY_SYSTEM]
    extract = [c for c in calls if c.get("response_format") and c not in check]
    assert len(writer) == 1, writer
    return "\n".join(m["content"] for m in writer[0]["messages"]), len(check), len(extract)


async def case_live_turn_day_line_follows_the_one_jev_call():
    for fid, last, p, want in ((9301, "hbu", 0.9, True), (9302, "hows your day going babe", 0.05, False)):
        jev = _CountingJev(asks_her_day=p)
        prompt, _, _ = await _live(fid, [("out", "heyy"), ("in", last)], jev)
        assert len(jev.calls) == 1, jev.calls
        assert {"asks_her_day", "states_self_fact"} <= jev.calls[0] and "asks_about_her" not in jev.calls[0]
        assert (_ASKED in prompt) is want, (last, p)


async def case_live_turn_about_answer_decides_the_check():
    for fid, last, on, p, want in ((9311, "wat do u do for fun", True, 0.9, 1),
                                   (9312, "how old are you", True, 0.05, 0),
                                   (9313, "how old are you", False, 0.9, 0)):
        jev = _CountingJev(asks_about_her=p)
        _, checks, _ = await _live(fid, [("out", "heyy"), ("in", last)], jev, consistency=on)
        assert len(jev.calls) == 1 and ("asks_about_her" in jev.calls[0]) is on, jev.calls
        assert checks == want, (last, on, p, checks)


async def case_live_turn_self_fact_answer_decides_the_extract():
    for fid, hers, p, want in ((9321, "lol im a nurse", 0.9, 1), (9322, "i grew up by the sea", 0.05, 0)):
        jev = _CountingJev(states_self_fact=p)
        _, _, extracts = await _live(fid, [("in", "hey"), ("out", hers), ("in", "nice")], jev)
        assert len(jev.calls) == 1 and "states_self_fact" in jev.calls[0], jev.calls
        assert extracts == want, (hers, p, extracts)


if __name__ == "__main__":
    _harness.run()
