#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import asyncio  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
from db.models import Fan  # noqa: E402
from automations import _daylog, _text_jev, welcome_chatter_for_info  # noqa: E402
from automations._persona import (  # noqa: E402
    SELF_FACT_BAR, _column_for_topic, claims_to_scalars, merge_persona_claims,
    parse_persona_claims, persona_claims_block, verify_self_consistency,
)

_MARK = "YOU HAVE ALREADY TOLD HIM"


def _mk_of_candidate(fan_id, msgs):
    c = welcome_chatter_for_info._Candidate(fan_id)
    c.messages = list(msgs)
    c.last_body = msgs[-1][1] if msgs else ""
    return c



def case_extract_gate_follows_the_answer():
    saturated = Fan(account_id="a", fan_id=1, real_name="JH", his_age="27",
                    home_country="Mexico", home_city="Cancun", hobbies="beer",
                    occupation="builder", fetishes="ass",
                    recent_events='["went drinking"]')

    quiet = _mk_of_candidate(1, [("in", "hola"), ("out", "jaja hola vos")])
    assert welcome_chatter_for_info._extract_worthwhile(saturated, quiet, False) is False, \
        "saturated + no claim must stay skipped — that is the cost saving"

    spoke = _mk_of_candidate(1, [("in", "de donde sos?"),
                                 ("out", "crecí acá en argentina con mis primos")])
    assert welcome_chatter_for_info._extract_worthwhile(saturated, spoke, True) is True, \
        "saturated + she made a claim must extract"
    assert welcome_chatter_for_info._extract_worthwhile(saturated, spoke, False) is False, \
        "no Jev answer: no regex reads her line, saturated skips"

    fan_only = _mk_of_candidate(1, [("in", "i grew up in texas and i live alone")])
    assert welcome_chatter_for_info._extract_worthwhile(saturated, fan_only, True) is False, \
        "the FAN's own claims must not trigger the creator-claims extract"

    empty = Fan(account_id="a", fan_id=2)
    assert welcome_chatter_for_info._extract_worthwhile(empty, quiet, False) is True



def case_merge_is_latest_wins_and_capped():
    prior = [{"topic": "hometown", "claim": "soy argentina", "at": "2026-07-25T00:12:24"}]
    newer = [{"topic": "hometown", "claim": "estoy acá en Chile"}]
    merged = merge_persona_claims(prior, newer, now_iso="2026-07-25T01:31:08")
    assert len(merged) == 1, merged
    assert merged[0]["claim"] == "estoy acá en Chile", merged

    many = [{"topic": f"t{i}", "claim": f"c{i}", "at": f"2026-07-25T00:00:{i:02d}"}
            for i in range(30)]
    capped = merge_persona_claims([], many, now_iso="x")
    assert len(capped) == 20, len(capped)
    assert capped[-1]["topic"] == "t29", capped[-1]
    assert "t0" not in [c["topic"] for c in capped], "stalest must be dropped"


def case_merge_is_idempotent():
    claims = [{"topic": "hometown", "claim": "soy de rosario"}]
    once = merge_persona_claims(None, claims, now_iso="2026-07-25T10:00:00")
    twice = merge_persona_claims(once, claims, now_iso="2026-07-25T10:00:00")
    thrice = merge_persona_claims(twice, claims, now_iso="2026-07-25T10:00:00")
    assert once == twice == thrice, (once, twice, thrice)
    assert len(thrice) == 1


def case_parse_is_defensive():
    for junk in (None, "", "not json", "{}", '"a string"', "[1,2,3]",
                 '[{"topic":"x"}]', '[{"claim":"y"}]', 42):
        assert parse_persona_claims(junk) == [], repr(junk)
    good = parse_persona_claims('[{"topic":"hometown","claim":"rosario","at":"t"}]')
    assert good == [{"topic": "hometown", "claim": "rosario", "at": "t"}], good



def case_claims_block_renders_and_is_empty_by_default():
    for blank in (None, "", "[]", "junk"):
        assert persona_claims_block(blank) == "", repr(blank)

    block = persona_claims_block(
        '[{"topic":"upbringing","claim":"crecí en argentina con mis primos"}]',
        age_claimed="22")
    assert _MARK in block, block
    assert "- your age: 22" in block, block
    assert "- upbringing: crecí en argentina con mis primos" in block, block
    assert "NEVER give him a different version" in block, block

    dup = persona_claims_block(
        '[{"topic":"hometown","claim":"en c\u00f3rdoba, cora"}]',
        location_claimed="en c\u00f3rdoba, cora")
    assert dup.count("cora") == 1, dup
    assert "- hometown:" not in dup, dup

    solo = persona_claims_block('[{"topic":"her dog","claim":"Luna"}]',
                                location_claimed="buenos aires")
    assert "- where you are: buenos aires" in solo, solo
    assert "- her dog: Luna" in solo, solo


def case_claims_reach_the_engine():
    f = Fan(account_id="a", fan_id=3, of_display_name="JH",
            persona_claims_json='[{"topic":"hometown","claim":"crecí en argentina"}]',
            persona_age_claimed="22")
    msgs = [("in", "y donde creciste?")]

    of_m, _ = welcome_chatter_for_info._build_messages("p", f, _mk_of_candidate(3, msgs), set())
    for name, m in (("welcome_chatter_for_info", of_m),):
        user = m[1]["content"]
        assert _MARK in user, f"{name}: claims block missing"
        assert "crecí en argentina" in user, f"{name}: claim text missing"
        assert _MARK not in m[0]["content"], (
            f"{name}: claims belong in the USER message — the system prompt is "
            "prefix-cached and a per-fan block there fragments it")

    plain = Fan(account_id="a", fan_id=4, of_display_name="JH")
    of_n, _ = welcome_chatter_for_info._build_messages("p", plain, _mk_of_candidate(4, msgs), set())
    assert _MARK not in of_n[1]["content"], "no-deviation fan must be unchanged"


def case_extract_prompt_asks_for_deviations_only():
    sys_prompt = welcome_chatter_for_info._EXTRACT_SYSTEM
    assert "her_claims" in sys_prompt
    assert "DEVIATIONS-ONLY" in sys_prompt, "must be deviations-only, not a transcript"
    assert "empty list" in sys_prompt, "an empty list must be the expected answer"

    f = Fan(account_id="a", fan_id=5, of_display_name="JH")
    msgs = welcome_chatter_for_info._extract_messages(f, _mk_of_candidate(5, [("in", "hi")]),
                                        persona="Ella, 22, from Rosario.")
    assert "HER PROFILE" in msgs[1]["content"], "canon must reach the extractor"
    assert "Rosario" in msgs[1]["content"]


def case_scalars_are_an_operator_override_not_a_second_copy():
    rows = [{"topic": "city", "claim": "en córdoba", "at": "1"},
            {"topic": "her ex", "claim": "un tipo de rosario", "at": "2"}]
    raw = json.dumps(rows)

    mirrored = persona_claims_block(
        raw, location_claimed=claims_to_scalars(rows)["persona_location_claimed"])
    assert mirrored.count("en córdoba") == 1, mirrored
    assert "- where you are: en córdoba" in mirrored, mirrored
    assert "- city:" not in mirrored, mirrored
    assert "- her ex: un tipo de rosario" in mirrored, mirrored

    corrected = persona_claims_block(raw, location_claimed="en rosario")
    assert "- where you are: en rosario" in corrected, corrected
    assert "en córdoba" not in corrected, "the corrected claim must not survive"
    assert "- her ex: un tipo de rosario" in corrected, corrected

    plain = persona_claims_block(raw)
    assert "- city: en córdoba" in plain, plain
    assert "where you are" not in plain, plain


def case_topic_lookup_is_shared_by_writer_and_renderer():
    assert _column_for_topic("hometown") == "persona_location_claimed"
    assert _column_for_topic("current location") == "persona_location_claimed"
    assert _column_for_topic("her age") == "persona_age_claimed"
    assert _column_for_topic("her job") == "persona_job_claimed"
    assert _column_for_topic("her dog") is None
    assert _column_for_topic("") is None
    written = set(claims_to_scalars(
        [{"topic": t, "claim": "x", "at": "1"}
         for t in ("hometown", "her age", "her job")]))
    assert written == {"persona_location_claimed", "persona_age_claimed",
                       "persona_job_claimed"}, written


def case_claims_to_scalars_is_newest_wins():
    merged = [
        {"topic": "hometown", "claim": "soy de rosario", "at": "1"},
        {"topic": "her job", "claim": "trabajo en un bar", "at": "2"},
        {"topic": "current location", "claim": "estoy en chile", "at": "3"},
        {"topic": "her age", "claim": "tengo 22", "at": "4"},
    ]
    out = claims_to_scalars(merged)
    assert out["persona_location_claimed"] == "estoy en chile", out
    assert out["persona_job_claimed"] == "trabajo en un bar", out
    assert out["persona_age_claimed"] == "tengo 22", out

    assert claims_to_scalars([{"topic": "her dog", "claim": "Luna", "at": "1"}]) == {}
    assert claims_to_scalars([]) == {}


def case_ledger_and_scalars_reach_the_drawer():
    import asyncio

    from db.engine import get_session
    from db.models import Account
    from fans import FanUpdateBody, _row_to_dict, get_fan, update_fan

    async def go():
        aid, fid = "acc_claims_ui", 9101
        ledger = [{"topic": "current location", "claim": "estoy acá en Chile", "at": "2026-07-25T19:00:00"},
                  {"topic": "city", "claim": "en córdoba", "at": "2026-07-25T20:44:39"}]
        async with get_session() as s:
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid))
            if await s.get(Fan, (aid, fid)) is None:
                s.add(Fan(account_id=aid, fan_id=fid,
                          persona_claims_json=json.dumps(ledger),
                          persona_location_claimed="en córdoba"))
            await s.commit()

        got = await get_fan(aid, fid)
        assert got["persona_claims"] == ledger, got.get("persona_claims")

        block = persona_claims_block(json.dumps(ledger), location_claimed="en córdoba")
        printed = [ln[2:] for ln in block.splitlines() if ln.startswith("- ")]
        shown = [f"{r['label']}: {r['value']}" for r in got["persona_claims_resolved"]]
        assert shown == printed, (shown, printed)
        assert "where you are: en córdoba" in shown, shown
        assert not any(s.startswith("current location:") for s in shown), shown
        cols = {r["label"]: r["column"] for r in got["persona_claims_resolved"]}
        assert cols["where you are"] == "persona_location_claimed", cols
        assert got["persona_location_claimed"] == "en córdoba", got
        assert got["persona_age_claimed"] is None and got["persona_job_claimed"] is None, got

        await update_fan(aid, fid, FanUpdateBody(persona_location_claimed="en rosario"))
        after = await get_fan(aid, fid)
        assert after["persona_location_claimed"] == "en rosario", after
        assert after["persona_claims"] == ledger, "correcting a claim rewrote the ledger"

        patched = await update_fan(aid, fid, FanUpdateBody(persona_job_claimed="barista"))
        assert "persona_claims_resolved" in patched and "persona_claims" in patched, \
            sorted(patched)
        assert any(r["value"] == "barista" for r in patched["persona_claims_resolved"]), \
            patched["persona_claims_resolved"]

        async with get_session() as s:
            one = _row_to_dict(await s.get(Fan, (aid, fid)))
        assert "persona_claims" not in one and "persona_claims_resolved" not in one, \
            "the row serializer is paying for two keys nothing but the drawer reads"
        assert one["persona_location_claimed"] == "en rosario", one

        long_claim = "vivo sola en un depto chiquito " * 9
        async with get_session() as s:
            row = await s.get(Fan, (aid, fid))
            row.persona_claims_json = json.dumps(
                [{"topic": "living situation", "claim": long_claim, "at": "2026-07-25T20:00:00"}])
            row.persona_location_claimed = None
            row.persona_job_claimed = None
            await s.commit()
        got = await get_fan(aid, fid)
        ledger_text = got["persona_claims"][0]["claim"]
        merged_text = next(r["value"] for r in got["persona_claims_resolved"]
                           if r["label"] == "living situation")
        assert ledger_text == merged_text, (len(ledger_text), len(merged_text))

        async with get_session() as s:
            row = await s.get(Fan, (aid, fid))
            row.persona_claims_json = "{not json"
            await s.commit()
        assert (await get_fan(aid, fid))["persona_claims"] == []

    asyncio.run(go())


_PERSONA = "Ella, 20, Argentine.\n\nTHESE ARE THE FACTS ABOUT YOU.\n- Lives in: Buenos Aires"
_DAY = {"date": "2026-08-06", "weekday": "Thursday",
        "beats": [{"id": "m2", "slot": "morning_2", "text": "took the pups up the ridge trail"}], "covers": []}


class _DraftJev:
    def __init__(self, p=None, fail=None):
        self.p, self.fail, self.calls = p, fail, []

    async def system_one(self, state, questions, model=None, **_kw):
        self.calls.append((dict(state), set(questions)))
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(model=_text_jev.MODEL, nouls={q: SimpleNamespace(noul=self.p) for q in questions},
                               choices={})


async def _key(_aid):
    return "test-key-not-real"


async def _no_key(_aid):
    return None


def _check(draft, jev, asked=None, key=_key):
    calls = []

    async def chat(**kw):
        calls.append(kw)
        return SimpleNamespace(content='{"contradicts": false}', parsed=None)

    _text_jev._cache.clear()
    _text_jev._down.clear()
    _text_jev._inflight.clear()
    f = Fan(account_id="acc", fan_id=1)
    with patch.object(llm_client, "chat", chat), patch.object(_text_jev, "_client", lambda _k: jev), \
            patch.object(tenant_keys, "typesafe_key_for", key):
        asyncio.run(verify_self_consistency("acc", 1, f, draft, _PERSONA, "m", "welcome_chatter_for_info",
                                            asked_about_her=asked))
    return len(calls)


def case_draft_jev_decides_the_check():
    draft = "lol im a nurse"
    yes = _DraftJev(p=0.9)
    assert _check(draft, yes) == 1
    assert yes.calls == [({"her_last_line": draft}, {"states_self_fact"})], yes.calls
    assert _check(draft, _DraftJev(p=SELF_FACT_BAR - 0.01)) == 0, "draft states no fact: skipped"
    assert _check(draft, _DraftJev(p=SELF_FACT_BAR)) == 1
    asked = _DraftJev(p=0.0)
    assert _check(draft, asked, asked=True) == 1 and asked.calls == [], "his question alone runs it"


def case_jev_none_runs_consistency():
    for jev in (_DraftJev(fail=TimeoutError("slow")), _DraftJev(p=float("nan"))):
        assert _check("i grew up by the sea", jev) == 1, "draft Jev None must run the check"
        assert len(jev.calls) == 1, jev.calls
    no_key = _DraftJev(p=0.0)
    assert _check("haha", no_key, key=_no_key) == 1 and no_key.calls == [], "no key: check runs, no Jev call"
    wc = welcome_chatter_for_info
    c = _mk_of_candidate(1, [("in", "how was your day?")])
    c.last_dir = "in"

    def user(info):
        asks = wc._said(info, "asks_her_day", wc.DAY_ASK_BAR)
        return wc._build_messages("p", Fan(account_id="a", fan_id=1), c, set(),
                                  day=_daylog.Day(_DAY, 10), asks_day=asks)[0][1]["content"]
    assert "HE ASKED ABOUT YOUR DAY" not in user(None), "fan-side None must add no day block"
    assert "HE ASKED ABOUT YOUR DAY" in user(SimpleNamespace(asks_her_day=wc.DAY_ASK_BAR))


def case_kill_switch_runs_consistency():
    jev = _DraftJev(p=0.0)
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        assert _check("haha", jev) == 1
    assert jev.calls == [], "kill switch: no Jev call"


CASES = [
    case_extract_gate_follows_the_answer,
    case_merge_is_latest_wins_and_capped,
    case_merge_is_idempotent,
    case_parse_is_defensive,
    case_claims_block_renders_and_is_empty_by_default,
    case_claims_reach_the_engine,
    case_extract_prompt_asks_for_deviations_only,
    case_claims_to_scalars_is_newest_wins,
    case_scalars_are_an_operator_override_not_a_second_copy,
    case_topic_lookup_is_shared_by_writer_and_renderer,
    case_ledger_and_scalars_reach_the_drawer,
    case_draft_jev_decides_the_check,
    case_jev_none_runs_consistency,
    case_kill_switch_runs_consistency,
]

if __name__ == "__main__":
    for c in CASES:
        c()
        print(f"  ok  {c.__name__}")
    print("all cases passed")
