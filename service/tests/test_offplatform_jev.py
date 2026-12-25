#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
import run_slot  # noqa: E402
import tenant_keys  # noqa: E402
from db.models import Fan  # noqa: E402
from automations import _jev as jev_core, _outbound, _text_jev, _voice, full_ai_turn  # noqa: E402
from automations._outbound import ConsistencyCtx, finalize_draft  # noqa: E402

CLEAN_LEAK = "lets grab coffee when ur in town"
CLEAN = "mmm i love when u tease me like that"
REGEX_HIT = "add me on snapchat babe"


ROOT = Path(__file__).resolve().parents[2]


class _Jev:
    def __init__(self, p=None, fail=None, sleep=0.0):
        self.p, self.fail, self.calls, self.sleep = p, fail, [], sleep

    async def system_one(self, state, questions, model=None, **_kw):
        self.calls.append((dict(state), set(questions)))
        await asyncio.sleep(self.sleep)
        if self.fail is not None:
            raise self.fail
        p = self.p.get(state["her_draft"], 0.0) if isinstance(self.p, dict) else self.p
        return SimpleNamespace(model=_text_jev.MODEL, nouls={q: SimpleNamespace(noul=p) for q in questions},
                               choices={})


async def _key(_aid):
    return "test-key-not-real"


async def _no_key(_aid):
    return None


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _run(text, jev, key=_key, fresh=True, **kw):
    if fresh:
        _text_jev._cache.clear()
        _text_jev._down.clear()
        _text_jev._inflight.clear()
    logs = _Logs()
    lg = logging.getLogger("of-relay.automation.outbound")
    lg.addHandler(logs)
    lg.setLevel(logging.INFO)
    try:
        with patch.object(_text_jev, "_client", lambda _k: jev), patch.object(tenant_keys, "typesafe_key_for", key):
            out, leak = asyncio.run(finalize_draft(text, account_id="acc", fan_id=1, purpose="autoreply", **kw))
    finally:
        lg.removeHandler(logs)
    return out, leak, logs.lines


def _deflection(text):
    return random.Random(f"1:{text}").choice(_voice.HER.off_deflections)


def case_bar_is_pinned_to_the_probe_report_and_the_rescore_decision():
    pin = json.loads((Path(__file__).parent / "wcfi_signals_pin.json").read_text())["offplatform_meaning"]
    qid, q, bar = _outbound.OFFPLATFORM_MEANING, _outbound.OFFPLATFORM_MEANING_Q, _outbound.OFFPLATFORM_BAR
    bars = {f"{qid}.true": bar}
    assert pin["model"] == _text_jev.MODEL and pin["questions"] == {qid: q} and pin["thresholds"] == bars
    assert pin["question_version"] == jev_core.pin(_text_jev.MODEL, qid, q, bars)
    assert q["kind"] == "noul" and set(q["criteria"]) == {"true", "false"}, q
    line = (Path(__file__).resolve().parent / "fixtures/regex_to_jev/probe/offplatform_draft-report.md").read_text().splitlines()[2]
    assert line == pin["report"] == "VERDICT: no shape meets the bar on the tune split", line
    assert bar == float(pin["shipped_bar"].split()[0]) == 0.96, (bar, pin["shipped_bar"])
    decision = pin["shipped_bar"].split(" ", 1)[1]
    assert decision.startswith("ASSUMPTION (22 bar): ship `offplatform_meaning` in union at bar 0.96:"), decision
    assert f"- {decision}" in (Path(__file__).resolve().parent / "fixtures/regex_to_jev/map.md").read_text().splitlines()


def case_jev_yes_blocks_a_regex_clean_draft():
    jev = _Jev(p=0.99)
    out, leak, logs = _run(CLEAN_LEAK, jev)
    assert jev.calls == [({"her_draft": CLEAN_LEAK}, {"offplatform_meaning"})], jev.calls
    assert out == _deflection(CLEAN_LEAK), out
    assert leak == ["offplatform_jev"], leak
    hit = [ln for ln in logs if "off-platform leak guarded" in ln]
    assert len(hit) == 1 and "reasons=['offplatform_jev']" in hit[0], logs
    assert not any(CLEAN_LEAK in ln or "coffee" in ln for ln in logs), "draft text must never reach the log"
    out, leak, _ = _run(CLEAN_LEAK, _Jev(p=_outbound.OFFPLATFORM_BAR))
    assert leak == ["offplatform_jev"], "at the bar blocks"


def case_jev_no_keeps_the_draft():
    for p in (0.0, _outbound.OFFPLATFORM_BAR - 0.01):
        jev = _Jev(p=p)
        out, leak, logs = _run(CLEAN, jev)
        assert (out, leak) == (CLEAN, []), (p, out, leak)
        assert len(jev.calls) == 1 and not any("leak guarded" in ln for ln in logs), (jev.calls, logs)


def case_regex_hit_does_not_ask_jev():
    jev = _Jev(p=0.0)
    out, leak, _ = _run(REGEX_HIT, jev)
    assert jev.calls == [], "a regex hit must not ask Jev"
    assert leak and "offplatform_jev" not in leak and out == _deflection(REGEX_HIT), (out, leak)


def case_jev_none_regex_only():
    for jev, key in ((_Jev(fail=TimeoutError("slow")), _key), (_Jev(p=float("nan")), _key), (_Jev(p=1.0), _no_key)):
        out, leak, _ = _run(CLEAN_LEAK, jev, key=key)
        assert (out, leak) == (CLEAN_LEAK, []), (out, leak)
        out, leak, _ = _run(REGEX_HIT, jev, key=key)
        assert leak and "offplatform_jev" not in leak and out == _deflection(REGEX_HIT), (out, leak)


def case_kill_switch_regex_only():
    jev = _Jev(p=1.0)
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        assert _run(CLEAN_LEAK, jev)[:2] == (CLEAN_LEAK, [])
        _, leak, _ = _run(REGEX_HIT, jev)
    assert leak and "offplatform_jev" not in leak, leak
    assert jev.calls == [], "kill switch: no Jev call"


def case_opt_out_never_asks():
    jev = _Jev(p=1.0)
    assert _run(CLEAN_LEAK, jev, offplatform_jev=False)[:2] == (CLEAN_LEAK, [])
    assert jev.calls == [], jev.calls


def case_consistency_rewrite_is_asked_again():
    fix = "whats the best way to reach u outside of here?"

    async def chat(**_kw):
        return SimpleNamespace(content=json.dumps({"contradicts": True, "which": "x", "fix": fix}), parsed=None)

    f = Fan(account_id="acc", fan_id=1)
    f.persona_claims_json = '[{"topic":"hometown","claim":"soy de buenos aires","at":"1"}]'
    ctx = ConsistencyCtx(fan=f, persona="Ella, 20.", model="m", asked_about_her=True)
    jev = _Jev(p=0.0)
    with patch.object(llm_client, "chat", chat):
        out, leak, _ = _run(CLEAN, jev, consistency=ctx)
    assert [s for s, _ in jev.calls] == [{"her_draft": CLEAN}, {"her_draft": fix}], jev.calls
    assert (out, leak) == (fix, []), (out, leak)
    jev = _Jev(p={fix: 0.99})
    with patch.object(llm_client, "chat", chat):
        out, leak, _ = _run(CLEAN, jev, consistency=ctx)
    assert leak == ["offplatform_jev"] and out == random.Random(f"1:{fix}").choice(_voice.HER.off_deflections), \
        (out, leak)


def case_warm_cache_without_a_key_is_regex_only():
    jev = _Jev(p=0.99)
    assert _run(CLEAN_LEAK, jev)[1] == ["offplatform_jev"]
    assert _run(CLEAN_LEAK, jev, key=_no_key, fresh=False)[:2] == (CLEAN_LEAK, [])
    assert _text_jev._cache and len(jev.calls) == 1, "warm cache, key gone: no verdict, no call"


def case_no_call_never_touches_the_run_slot():
    async def lost(aw, **_kw):
        aw.close()
        raise run_slot.SlotLost()

    qid, q, bar = _outbound.OFFPLATFORM_MEANING, _outbound.OFFPLATFORM_MEANING_Q, _outbound.OFFPLATFORM_BAR

    async def ask(aid="acc"):
        return await _text_jev.noul_at(aid, qid, q, bar, "her_draft", CLEAN_LEAK)

    async def go():
        jev = _Jev(p=0.99)
        with patch.object(_text_jev, "_client", lambda _k: jev), patch.object(run_slot, "freed", lost):
            with patch.object(tenant_keys, "typesafe_key_for", _key), patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
                assert await ask() is None, "switch off"
            with patch.object(tenant_keys, "typesafe_key_for", _no_key):
                assert await ask() is None, "no key"
            with patch.object(tenant_keys, "typesafe_key_for", _key):
                _text_jev._down["acc"] = time.monotonic() + 60
                assert await ask() is None, "backed off"
                _text_jev._down.clear()
                _text_jev._down[f"acc\0{qid}"] = time.monotonic() + 60
                assert await ask() is None, "question backed off"
                _text_jev._down.clear()
                _text_jev._cache[_text_jev._key(qid, q, {f"{qid}.true": bar}, CLEAN_LEAK)] = 0.99
                assert await ask() is True, "cached"
                _text_jev._cache.clear()
                try:
                    await ask()
                except run_slot.SlotLost:
                    pass
                else:
                    raise AssertionError("a real call goes through the run slot")
        assert jev.calls == []
    _text_jev._cache.clear()
    _text_jev._down.clear()
    _text_jev._inflight.clear()
    asyncio.run(go())


def case_turn_deadline_bounds_the_jev_wait():
    with patch.object(_outbound, "time", SimpleNamespace(monotonic=lambda: 1000.0)):
        jev = _Jev(p=0.99)
        assert _run(CLEAN_LEAK, jev, jev_by=1000.0)[:2] == (CLEAN_LEAK, []) and jev.calls == [], "no time left"
        _, leak, _ = _run(REGEX_HIT, jev, jev_by=999.0)
        assert leak and "offplatform_jev" not in leak and jev.calls == [], "regex still blocks"
    jev, t0 = _Jev(p=0.99, sleep=5.0), time.monotonic()
    assert _run(CLEAN_LEAK, jev, jev_by=t0 + 0.2)[:2] == (CLEAN_LEAK, []), "late Jev = regex verdict"
    assert len(jev.calls) == 1 and time.monotonic() - t0 < 2.0
    assert _run(CLEAN_LEAK, _Jev(p=0.99), jev_by=time.monotonic() + 5.0)[1] == ["offplatform_jev"]


def case_turn_chain_stops_the_jev_a_margin_before_its_stage_deadline():
    seen = []

    async def fake_finalize(raw, **kw):
        seen.append(kw["jev_by"])
        return "", []
    facts = SimpleNamespace(account_id="acc", fan_id=1, config={"strip_emojis": True}, lang="en")
    with patch.object(full_ai_turn, "finalize_draft", fake_finalize):
        reply = {}
        assert asyncio.run(full_ai_turn._chain("hey", facts, reply, by=500.0)) == []
    assert seen == [500.0 - full_ai_turn.JEV_MARGIN_S] and reply["dropped_reason"] == "empty", seen


def case_late_jev_in_a_held_slot_keeps_the_slot_and_ships_the_regex_verdict():
    facts = SimpleNamespace(account_id="acc", fan_id=1, config={"strip_emojis": True}, lang="en", fan_info={},
                            cut_rows=[], pick=None)

    async def go():
        jev = _Jev(p=0.99, sleep=5.0)
        pool = run_slot.SlotPool(1)
        with patch.object(_text_jev, "_client", lambda _k: jev), patch.object(tenant_keys, "typesafe_key_for", _key):
            async with run_slot.hold(pool) as slot:
                t0, reply = time.monotonic(), {"typo_state": {}}
                parts = await full_ai_turn._chain(CLEAN_LEAK, facts, reply,
                                                  by=t0 + full_ai_turn.JEV_MARGIN_S + 0.2)
                assert time.monotonic() - t0 < 2.0 and len(jev.calls) == 1
                assert parts and reply["leak"] == [], (parts, reply)
                assert slot.held and not slot.lost, "a late Jev never loses the run's slot"
                async with run_slot.released(5.0, budget_s=1.0):
                    pass
                assert slot.held and not slot.lost, "the next send in this turn still goes out"
    _text_jev._cache.clear()
    _text_jev._down.clear()
    _text_jev._inflight.clear()
    asyncio.run(go())


CASES = [
    case_bar_is_pinned_to_the_probe_report_and_the_rescore_decision,
    case_late_jev_in_a_held_slot_keeps_the_slot_and_ships_the_regex_verdict,
    case_warm_cache_without_a_key_is_regex_only,
    case_no_call_never_touches_the_run_slot,
    case_turn_deadline_bounds_the_jev_wait,
    case_turn_chain_stops_the_jev_a_margin_before_its_stage_deadline,
    case_jev_yes_blocks_a_regex_clean_draft,
    case_jev_no_keeps_the_draft,
    case_regex_hit_does_not_ask_jev,
    case_jev_none_regex_only,
    case_kill_switch_regex_only,
    case_opt_out_never_asks,
    case_consistency_rewrite_is_asked_again,
]

if __name__ == "__main__":
    for c in CASES:
        c()
        print(f"  ok  {c.__name__}")
    print("all cases passed")
