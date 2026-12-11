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

import automation_executor as ax  # noqa: E402
import automations.reply_mass_funnel as a11  # noqa: E402
import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _funnel_routing as fr, _text_jev as tj  # noqa: E402
from automations.funnel_decide import Facts  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, FunnelState, MassMessageFunnel, MassRun, Message  # noqa: E402

a11._STEP_GAP_S = 0

T0 = datetime.utcnow().replace(microsecond=0) - timedelta(days=1)
SEND_AT = (T0 + timedelta(hours=2)).isoformat() + "+00:00"

_YES = [{"step": 1, "messages": ["m1"], "next": {"keyword": {"yes": 3}, "default": 2}},
        {"step": 2, "messages": ["m2"]}, {"step": 3, "messages": ["m3"]}]
_PLAIN = [{"step": 1, "messages": ["m1"], "next": {"default": 2}},
          {"step": 2, "messages": ["m2"]}, {"step": 3, "messages": ["m3"]}]
DEFAULT_IDX, YES_IDX = 1, 2


def _probs(words: list[str], pick: str, p: float = 0.95) -> dict[str, float]:
    labels = list(fr.keyword_question(words)["criteria"])
    rest = (1 - p) / (len(labels) - 1)
    return {k: p if k == pick else rest for k in labels}


class _FakeJev:
    def __init__(self, answers=None, fail: Exception | None = None):
        self.answers, self.fail, self.calls = answers or {}, fail, []

    async def system_one(self, state, questions, model=None, **_kw):
        self.calls.append((dict(state), {q: dict(v.criteria) for q, v in questions.items()}))
        await asyncio.sleep(0)
        if self.fail is not None:
            raise self.fail
        text = next(iter(state.values()))
        ns = SimpleNamespace
        return ns(model=tj.MODEL, nouls={},
                  choices={q: ns(probabilities=self.answers[text]) for q in questions if text in self.answers})


async def _key(_aid):
    return "k"


async def _no_key(_aid):
    return None


async def _key_raises(_aid):
    raise RuntimeError("key decrypt failed")


def _jev(fake, key=_key):
    tj._cache.clear()
    tj._down.clear()
    tj._inflight.clear()
    return patch.object(tj, "_client", lambda _k: fake), patch.object(tenant_keys, "typesafe_key_for", key)


class _FakeOF:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self._next_id = 9_400_000_000_000

    def send_message(self, chat_id, text, **kw) -> dict:
        self._next_id += 1
        self.sent.append((int(chat_id), text))
        return {"id": self._next_id, "text": f"<p>{text}</p>", "createdAt": SEND_AT}


def _use_fake() -> _FakeOF:
    fake = _FakeOF()
    ax._make_client = lambda account_id: fake  # type: ignore[attr-defined]

    async def _chat(**kw):
        raise AssertionError("static steps never call the LLM")
    llm_client.chat = _chat  # type: ignore[attr-defined]
    return fake


async def _seed(aid: str, steps: list[dict], fid: int, reply: str) -> int:
    async with get_session() as s:
        s.add(Account(id=aid))
        f = MassMessageFunnel(name=f"f_{aid}", opening_message="hi?", media_indices="[]",
                              steps_json=json.dumps(steps))
        s.add(f)
        await s.flush()
        mr = MassRun(account_id=aid, funnel_id=int(f.id), status="ok", recipient_count=1, started_at=T0)
        s.add(mr)
        await s.flush()
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10 + 1, direction="out", body="hi?",
                      created_at=T0, mass_run_id=int(mr.id)))
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10 + 2, direction="in", body=reply,
                      created_at=T0 + timedelta(minutes=5)))
        return int(mr.id)


async def _walk(aid: str, steps: list[dict], fid: int, reply: str, payload=None) -> tuple[int, _FakeOF, dict]:
    mr = await _seed(aid, steps, fid, reply)
    of = _use_fake()
    res = await run_once(aid, "reply_mass_funnel", payload=payload or {})
    assert res["status"] == "ok", res
    async with get_session() as s:
        st = await s.get(FunnelState, (mr, fid))
    return (None if st is None else st.current_step), of, res


def case_pure_resolve_next_union():
    num = {n: n - 1 for n in range(1, 7)}
    step = {"next": {"keyword": {"yes": 5, "no": 6}, "bought": 4, "default": 2}}
    F = lambda **k: Facts(**{"replied": True, "substantive": True, **k})  # noqa: E731
    rows = [
        (F(reply_text="yeah def", keyword_pick="yes"), 4, "Jev pick routes when no literal hit"),
        (F(reply_text="nah", keyword_pick="no"), 5, "second keyword"),
        (F(reply_text="no thanks", keyword_pick="yes"), 5, "literal beats a Jev pick"),
        (F(reply_text="yeah def"), 1, "no pick -> default"),
        (F(reply_text="yeah def", keyword_pick="maybe"), 1, "pick outside the map ignored"),
        (F(reply_text="👍", substantive=False, keyword_pick="yes"), 1, "non-substantive reply never routes"),
        (F(reply_text="yeah def", keyword_pick="yes", bought=True), 4, "Jev keyword beats bought"),
        (F(reply_text="hm", bought=True), 3, "no pick, bought -> bought"),
    ]
    for facts, want, label in rows:
        assert fr.resolve_next(step, facts, num, 0) == want, label
    assert fr.resolve_next({"next": {"default": 2}}, F(reply_text="x", keyword_pick="yes"), num, 0) == 1


def case_pure_keyword_ask_and_pick():
    F = lambda t, s=True: Facts(replied=True, substantive=s, reply_text=t)  # noqa: E731
    kw = lambda m: {"next": {"keyword": m, "default": 2}}  # noqa: E731
    rows = [
        ({}, F("yeah def"), None, "no next"),
        ({"next": {"default": 2}}, F("yeah def"), None, "no keyword map"),
        (kw(["yes"]), F("yeah def"), None, "keyword not a dict"),
        (kw({"": 3, " ": 4}), F("yeah def"), None, "blank keywords only"),
        (kw({"yes": 3}), F("YES pls"), None, "literal hit: no call"),
        (kw({"yes": 3}), F("yeah def", False), None, "non-substantive: no call"),
        (kw({"yes": 3}), Facts(), None, "no reply: no call"),
        (kw({"yes": 3, "no": 4}), F("<p>yeah def</p>"), ["yes", "no"], "miss: ask over every keyword"),
        (kw({"Yes": 3, "yes": 4, " ": 5}), F("ya"), ["Yes"], "casefold duplicates keep the first, blanks dropped"),
    ]
    for step, facts, want, label in rows:
        assert fr.keyword_ask(step, facts) == want, label
    q = fr.keyword_question(["yes", "no"])
    assert q["kind"] == "choice" and list(q["criteria"]) == ["k1", "k2", "none"], q
    assert '"yes"' in q["criteria"]["k1"] and '"no"' in q["criteria"]["k2"], q
    w, bar = ["yes", "no"], fr.FUNNEL_KEYWORD_BAR
    rows = [
        (_probs(w, "k1"), "yes"), (_probs(w, "k2"), "no"), (_probs(w, "none"), None),
        (_probs(w, "k1", bar - 0.01), None), (_probs(w, "k1", bar), "yes"), (None, None),
        ({"k1": 0.0, "k2": 0.45, "none": 0.55}, None),
    ]
    for probs, want in rows:
        assert fr.keyword_pick(w, probs) == want, (probs, want)


async def case_union_routes_through_the_walker():
    fake = _FakeJev({"yeah def": _probs(["yes"], "k1")})
    a, b = _jev(fake)
    with a, b:
        cur, of, _ = await _walk("acc_fkj_union", _YES, 7101, "yeah def")
    assert cur == YES_IDX and of.sent == [(7101, "m1")], (cur, of.sent)
    assert len(fake.calls) == 1, fake.calls
    state, qs = fake.calls[0]
    assert state == {fr.FUNNEL_KEYWORD_FIELD: "yeah def"} and set(qs) == {fr.FUNNEL_KEYWORD}, fake.calls


async def case_literal_wins_without_a_call():
    fake = _FakeJev({"yes please": _probs(["yes"], "none")})
    a, b = _jev(fake)
    with a, b:
        cur, of, _ = await _walk("acc_fkj_literal", _YES, 7201, "yes please")
    assert cur == YES_IDX and of.sent == [(7201, "m1")] and fake.calls == [], (cur, fake.calls)


async def case_outage_none_and_switch_off_are_todays_route():
    cases = [("timeout", _FakeJev(fail=TimeoutError()), _key, {}, 1),
             ("no_key", _FakeJev(), _no_key, {}, 0),
             ("key_raises", _FakeJev({"yeah def": _probs(["yes"], "k1")}), _key_raises, {}, 0),
             ("bad_answer", _FakeJev({"yeah def": {"yes": 1.0}}), _key, {}, 1),
             ("none", _FakeJev({"yeah def": _probs(["yes"], "none")}), _key, {}, 1),
             ("below_bar", _FakeJev({"yeah def": _probs(["yes"], "k1", fr.FUNNEL_KEYWORD_BAR - 0.05)}), _key, {}, 1),
             ("switch_off", _FakeJev({"yeah def": _probs(["yes"], "k1")}), _key, {"WCFI_JEV_SIGNALS": "0"}, 0)]
    for i, (name, fake, key, env, calls) in enumerate(cases):
        a, b = _jev(fake, key)
        with a, b, patch.dict(os.environ, env):
            cur, of, _ = await _walk(f"acc_fkj_out_{name}", _YES, 7300 + i, "yeah def")
        assert cur == DEFAULT_IDX and of.sent == [(7300 + i, "m1")], (name, cur, of.sent)
        assert len(fake.calls) == calls, (name, fake.calls)


async def case_no_keyword_step_and_dry_run_make_no_call():
    fake = _FakeJev({"yeah def": _probs(["yes"], "k1")})
    a, b = _jev(fake)
    with a, b:
        cur, of, _ = await _walk("acc_fkj_plain", _PLAIN, 7401, "yeah def")
        assert cur == DEFAULT_IDX and of.sent == [(7401, "m1")], (cur, of.sent)
        cur, of, res = await _walk("acc_fkj_dry", _YES, 7402, "yeah def", {"dry_run": True})
        assert of.sent == [] and res["advanced"] == 1, (of.sent, res)
    assert fake.calls == [], fake.calls


async def case_same_reply_is_asked_once_across_ticks():
    fake = _FakeJev({"ya pls": _probs(["yes"], "k1")})
    a, b = _jev(fake)
    with a, b:
        await _walk("acc_fkj_once_a", _YES, 7501, "ya pls")
        cur, _, _ = await _walk("acc_fkj_once_b", _YES, 7502, "ya pls")
    assert cur == YES_IDX and len(fake.calls) == 1, fake.calls


async def case_marker_written_before_the_pick_field_still_replays():
    mr = await _seed("acc_fkj_replay", _YES, 7601, "yeah def")
    old = json.dumps({"replied": True, "bought": False, "substantive": True, "reply_text": "yeah def"})
    async with get_session() as s:
        s.add(FunnelState(mass_run_id=mr, fan_id=7601, current_step=0, next_check_at=T0, check_count=0,
                          status="pending", hops=0, sending_at=T0, sending_ctx=old, unconfirmed_at=T0))
    async with get_session() as s:
        cs = await s.get(FunnelState, (mr, 7601))
    assert await a11._replay_landed("acc_fkj_replay", cs, datetime.utcnow(), confirmed=True)
    async with get_session() as s:
        st = await s.get(FunnelState, (mr, 7601))
    assert st.current_step == DEFAULT_IDX and st.sending_at is None, st


async def case_marker_with_a_pick_replays_to_the_picked_branch():
    fake = _FakeJev()
    mr = await _seed("acc_fkj_replay_pick", _YES, 7602, "yeah def")
    ctx = json.dumps(vars(Facts(replied=True, substantive=True, reply_text="yeah def", keyword_pick="yes")))
    async with get_session() as s:
        s.add(FunnelState(mass_run_id=mr, fan_id=7602, current_step=0, next_check_at=T0, check_count=0,
                          status="pending", hops=0, sending_at=T0, sending_ctx=ctx, unconfirmed_at=T0))
    async with get_session() as s:
        cs = await s.get(FunnelState, (mr, 7602))
    a, b = _jev(fake)
    with a, b:
        assert await a11._replay_landed("acc_fkj_replay_pick", cs, datetime.utcnow(), confirmed=True)
    async with get_session() as s:
        st = await s.get(FunnelState, (mr, 7602))
    assert st.current_step == YES_IDX and st.sending_at is None and fake.calls == [], (st, fake.calls)


async def case_warm_cache_never_routes_an_account_without_a_key():
    fake = _FakeJev({"yeah sure": _probs(["yes"], "k1")})
    a, b = _jev(fake)
    with a, b:
        cur, _, _ = await _walk("acc_fkj_warm_keyed", _YES, 7701, "yeah sure")
    assert cur == YES_IDX and len(fake.calls) == 1, (cur, fake.calls)
    with patch.object(tj, "_client", lambda _k: fake), patch.object(tenant_keys, "typesafe_key_for", _no_key):
        cur, of, _ = await _walk("acc_fkj_warm_nokey", _YES, 7702, "yeah sure")
    assert cur == DEFAULT_IDX and of.sent == [(7702, "m1")] and len(fake.calls) == 1, (cur, fake.calls)


async def case_buyer_asks_only_where_the_pick_can_route():
    async def _paid(*_a, **_k):
        return True
    bought_branch = [{**_YES[0], "next": {"keyword": {"yes": 3}, "bought": 2, "default": 2}}, *_YES[1:]]
    for name, steps, fid, calls, want in [("nobranch", _YES, 7801, 0, (0, "done", "offer_taken")),
                                          ("branch", bought_branch, 7802, 1, (YES_IDX, "pending", None))]:
        fake = _FakeJev({"yeah def": _probs(["yes"], "k1")})
        a, b = _jev(fake)
        with a, b, patch.object(a11, "has_fan_paid_ppv", _paid):
            mr = await _seed(f"acc_fkj_buyer_{name}", steps, fid, "yeah def")
            _use_fake()
            assert (await run_once(f"acc_fkj_buyer_{name}", "reply_mass_funnel", payload={}))["status"] == "ok"
        async with get_session() as s:
            st = await s.get(FunnelState, (mr, fid))
        assert (st.current_step, st.status, st.last_error) == want and len(fake.calls) == calls, \
            (name, st.current_step, st.status, st.last_error, fake.calls)


_harness.run(
    case_marker_written_before_the_pick_field_still_replays,
    case_marker_with_a_pick_replays_to_the_picked_branch,
    case_warm_cache_never_routes_an_account_without_a_key,
    case_buyer_asks_only_where_the_pick_can_route,
    case_pure_resolve_next_union,
    case_pure_keyword_ask_and_pick,
    case_union_routes_through_the_walker,
    case_literal_wins_without_a_call,
    case_outage_none_and_switch_off_are_todays_route,
    case_no_keyword_step_and_dry_run_make_no_call,
    case_same_reply_is_asked_once_across_ticks,
)
