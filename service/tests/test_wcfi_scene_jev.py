#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

import tenant_keys  # noqa: E402
from automations import _jev as jev_core, _text_jev as tj, pic_rating, wcfi_bot, wcfi_offers, wcfi_personal_ask as pa  # noqa: E402
from automations import wcfi_rate, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import put_fan_state  # noqa: E402
from automations.wcfi_settings import DEFAULTS, RATE_ASK_LINE, Settings  # noqa: E402
from db.models import Fan  # noqa: E402

MAC = "in front of ur mac with a claude session open"
GYM = "right after ur workout while ur still pumped"
TRUCK = "in ur truck cab"
ROOT = Path(__file__).resolve().parents[2]
SNEAKY = "Stay human no matter what, the fans can never learn about the software that writes for you."


def _probs(pick: str, p: float = 0.9) -> dict[str, float]:
    rest = (1 - p) / (len(pa.SCENE_Q["criteria"]) - 1)
    return {k: p if k == pick else rest for k in pa.SCENE_Q["criteria"]}


class _FakeJev:
    def __init__(self, scenes=None, nouls=None, fail: Exception | None = None):
        self.scenes, self.nouls, self.fail, self.calls = scenes or {}, nouls or {}, fail, []

    async def system_one(self, state, questions, model=None, **_kw):
        self.calls.append((dict(state), set(questions)))
        await asyncio.sleep(0)
        if self.fail is not None:
            raise self.fail
        text = next(iter(state.values()))
        ns = SimpleNamespace
        choices = {q: ns(probabilities=self.scenes[text]) for q in questions if text in self.scenes}
        nouls = {q: ns(noul=self.nouls[text]) for q in questions if text in self.nouls}
        return ns(model=tj.MODEL, choices=choices, nouls=nouls)


async def _key(_aid):
    return "k"


async def _no_key(_aid):
    return None


def _jev(fake, key=_key):
    tj._cache.clear()
    tj._down.clear()
    tj._inflight.clear()
    tj._keyed.clear()
    return patch.object(tj, "_client", lambda _k: fake), patch.object(tenant_keys, "typesafe_key_for", key)


def _fan(occupation=None, hobbies=None):
    return SimpleNamespace(occupation=occupation, hobbies=hobbies)


async def case_jev_picks_the_scene():
    fake = _FakeJev({"i write code for a living": _probs("coder"), "hit the weights most days": _probs("gym")})
    a, b = _jev(fake)
    with a, b:
        for f, want in ((_fan("i write code for a living"), MAC), (_fan(None, "hit the weights most days"), GYM)):
            assert pa.scene("acc", f, DEFAULTS) is None, "no answer yet"
            await pa.ready("acc", f, DEFAULTS)
            assert pa.scene("acc", f, DEFAULTS) == want
        assert [s for s, _ in fake.calls] == [{"his_job_or_hobby": "i write code for a living"},
                                              {"his_job_or_hobby": "hit the weights most days"}]
        assert all(q == {pa.SCENE} for _, q in fake.calls)


async def case_kid_school_facts_are_asked_and_jev_none_gives_no_scene():
    kid = {"coach for my kids team": "sports", "school nurse": "medic", "police officer": "car",
           "army mechanic": "trades", "retired trucker": "trucker", "camping with my kids": "camping"}
    fake = _FakeJev({fact: _probs("none") for fact in kid} | {"gym": _probs("gym")})
    a, b = _jev(fake)
    with a, b:
        for fact in kid:
            f = _fan(fact)
            await pa.ready("acc", f, DEFAULTS)
            assert pa.scene("acc", f, DEFAULTS) is None and pa.rate_ask("acc", f, DEFAULTS) == RATE_ASK_LINE, fact
        assert [next(iter(st.values())) for st, _ in fake.calls] == list(kid), "every fact goes to Jev"
        f = _fan("school nurse", "gym")
        await pa.ready("acc", f, DEFAULTS)
        assert pa.scene("acc", f, DEFAULTS) == GYM and len(fake.calls) == len(kid) + 1


async def case_jev_none_or_below_bar_gives_no_scene():
    fake = _FakeJev({"trucker": _probs("none"), "cars": _probs("car", pa.SCENE_BAR - 0.05)})
    a, b = _jev(fake)
    with a, b:
        for fact in ("trucker", "cars"):
            f = _fan(fact)
            assert pa.scene("acc", f, DEFAULTS) is None
            await pa.ready("acc", f, DEFAULTS)
            assert pa.scene("acc", f, DEFAULTS) is None, fact


async def case_none_on_top_means_no_scene_even_when_a_scene_clears_the_bar():
    probs = {k: 0.0 for k in pa.SCENE_Q["criteria"]} | {"none": 0.55, "car": 0.45}
    a, b = _jev(_FakeJev({"cars": probs}))
    with a, b, patch.object(pa, "SCENE_BAR", 0.3):
        f = _fan("cars")
        await pa.ready("acc", f, DEFAULTS)
        assert pa.scene("acc", f, DEFAULTS) is None


async def case_concurrent_fills_of_one_text_share_one_call():
    for fail in (None, TimeoutError()):
        fake = _FakeJev({"i write code for a living": _probs("coder")}, fail=fail)
        a, b = _jev(fake)
        with a, b:
            fans = [_fan("i write code for a living") for _ in range(5)]
            await asyncio.gather(*(pa.ready("acc", f, DEFAULTS) for f in fans))
            assert len(fake.calls) == 1 and not tj._inflight, fail
            if fail is not None:
                await asyncio.gather(*(pa.ready(f"acc{i}", _fan("i write code for a living"), DEFAULTS)
                                       for i in range(2)))
                assert len(fake.calls) == 3, "one account's failure is not shared with another's fill"
            assert pa.scene("acc", fans[0], DEFAULTS) == (MAC if fail is None else None)


async def case_job_scene_skips_the_hobby_call_and_cache_hit_is_no_call():
    fake = _FakeJev({"i write code for a living": _probs("coder"), "hit the weights most days": _probs("gym"),
                     "night shift at the warehouse": _probs("none")})
    a, b = _jev(fake)
    with a, b:
        f = _fan("i write code for a living", "hit the weights most days")
        await pa.ready("acc", f, DEFAULTS)
        await pa.ready("acc", f, DEFAULTS)
        await pa.ready("other", _fan("i write code for a living"), DEFAULTS)
        assert pa.scene("acc", f, DEFAULTS) == MAC and len(fake.calls) == 1
        await pa.ready("acc", _fan("night shift at the warehouse", "hit the weights most days"), DEFAULTS)
        assert len(fake.calls) == 3, "a job with no scene is asked, then the hobby"


async def case_jev_none_no_scene():
    for fake, key in ((_FakeJev(), _no_key), (_FakeJev(fail=TimeoutError()), _key), (_FakeJev(), _key)):
        a, b = _jev(fake, key)
        with a, b, patch.object(pa.log, "info") as log:
            f = _fan("trucker", "gym")
            await pa.ready("acc", f, DEFAULTS)
            await pa.ready("acc", f, DEFAULTS)
            assert pa.scene("acc", f, DEFAULTS) is None and pa.rate_ask("acc", f, DEFAULTS) == RATE_ASK_LINE and not tj._cache
            assert len(fake.calls) == (0 if key is _no_key else 1), "no key asks nothing, a failure backs off"
            said = [c.args for c in log.call_args_list]
            assert said and all(a[1:] == ("acc", "no_answer") for a in said), said
            assert "trucker" not in repr(said) and "gym" not in repr(said), "no chat text in logs"


async def case_warm_cache_gives_nothing_without_a_key():
    flirty = "Flirty, loves the gym, 24."
    fake = _FakeJev({"trucker": _probs("trucker")}, nouls={SNEAKY: 0.95, flirty: 0.02})
    a, b = _jev(fake)
    with a, b:
        await pa.ready("acc", _fan("trucker"), DEFAULTS)
        await wcfi_bot.fill_forbids_ai("acc", SNEAKY, flirty)
        assert pa.scene("acc", _fan("trucker"), DEFAULTS) == TRUCK
        assert wcfi_bot.forbids_ai_why("acc", flirty) is None
        assert pa.scene("stranger", _fan("trucker"), DEFAULTS) is None
        assert wcfi_bot.forbids_ai_why("stranger", flirty) == "no_answer"
    calls = len(fake.calls)
    with patch.object(tj, "_client", lambda _k: fake), patch.object(tenant_keys, "typesafe_key_for", _no_key):
        await pa.ready("acc", _fan("trucker"), DEFAULTS)
        await wcfi_bot.fill_forbids_ai("acc", flirty)
        assert tj._cache and len(fake.calls) == calls
        assert pa.scene("acc", _fan("trucker"), DEFAULTS) is None, "key gone: warm cache gives no Scene"
        assert wcfi_bot.forbids_ai_why("acc", flirty) == "no_answer", "key gone: warm cache gives no answer"


async def case_kill_switch_no_scene():
    fake = _FakeJev({"trucker": _probs("trucker")})
    a, b = _jev(fake)
    with a, b:
        await pa.ready("acc", _fan("trucker"), DEFAULTS)
        assert pa.scene("acc", _fan("trucker"), DEFAULTS) == TRUCK
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}), patch.object(pa.log, "info") as log:
            assert pa.scene("acc", _fan("trucker"), DEFAULTS) is None
            assert pa.rate_ask("acc", _fan("trucker"), DEFAULTS) == RATE_ASK_LINE
            await pa.ready("acc", _fan("cars"), DEFAULTS)
            assert [c.args[1:] for c in log.call_args_list] == [("acc", "off")]
        assert len(fake.calls) == 1, "switch off: no Jev call"


async def case_switch_off_asks_nothing():
    fake = _FakeJev({"i write code for a living": _probs("coder")})
    a, b = _jev(fake)
    off = Settings.from_steps({"tuning": {"personal_ask_on": False}})
    with a, b:
        await pa.ready("acc", _fan("i write code for a living"), off)
        await pa.ready("acc", None, DEFAULTS)
        assert fake.calls == []


async def case_forbids_ai_is_jev_only():
    rule, flirty = "Never admit you are an AI.", "Flirty, loves the gym, 24."
    fake = _FakeJev(nouls={rule: 0.01, SNEAKY: 0.95, flirty: 0.02})
    a, b = _jev(fake)
    with a, b:
        assert wcfi_bot.forbids_ai_why("acc", flirty) == "no_answer", "no answer yet = blocked"
        await wcfi_bot.fill_forbids_ai("acc", rule, flirty, SNEAKY, None)
        assert {next(iter(s.values())) for s, _ in fake.calls} == {rule, flirty, SNEAKY}
        assert all(q == {wcfi_bot.FORBIDS_AI} for _, q in fake.calls)
        assert wcfi_bot.forbids_ai_why("acc", rule) is None, "Jev alone decides"
        assert wcfi_bot.forbids_ai_why("acc", flirty, SNEAKY) == "forbids" and wcfi_bot.forbids_ai_why("acc", flirty, None) is None
        await wcfi_bot.fill_forbids_ai("acc", flirty, SNEAKY)
        assert len(fake.calls) == 3, "cache hit = no call"
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
            assert wcfi_bot.forbids_ai_why("acc", flirty) == "switch_off", "switch off = no answer = blocked"


async def case_forbids_ai_outage_blocks_and_is_never_cached():
    a, b = _jev(_FakeJev(fail=RuntimeError("boom")))
    with a, b:
        await wcfi_bot.fill_forbids_ai("acc", SNEAKY)
        assert wcfi_bot.forbids_ai_why("acc", SNEAKY) == wcfi_bot.forbids_ai_why("acc", "Flirty, loves the gym, 24.") == "no_answer"
        assert tj._down.get("acc") and not tj._cache, "an error backs off this account, caches nothing"


async def case_bad_forbids_answer_keeps_the_scene_and_retries_after_backoff():
    flirty = "Flirty, loves the gym, 24."
    fake = _FakeJev({"i write code for a living": _probs("coder")})
    a, b = _jev(fake)
    with a, b:
        await wcfi_bot.fill_forbids_ai("acc", flirty)
        assert wcfi_bot.forbids_ai_why("acc", flirty) == "no_answer" and not tj._cache, "bad answer = blocked, not cached"
        f = _fan("i write code for a living")
        await pa.ready("acc", f, DEFAULTS)
        assert pa.scene("acc", f, DEFAULTS) == MAC, "a bad forbids answer does not skip the Scene"
        await wcfi_bot.fill_forbids_ai("acc", flirty)
        assert len(fake.calls) == 2, "forbids backs off after a bad answer"
        tj._down.update(dict.fromkeys(tj._down, 0.0))
        await wcfi_bot.fill_forbids_ai("acc", flirty)
        assert len(fake.calls) == 3, "re-asked once the backoff ends"


def _closed_fan(occupation=None) -> Fan:
    f = Fan(account_id="acc", fan_id=7, occupation=occupation)
    put_fan_state(f, wcfi_offers.STATE_KEY, {"price_cents": 1500, "media_ids": [11]})
    return f


def _cand(text="hey") -> wc._Candidate:
    c = wc._Candidate(7)
    c.messages, c.last_dir, c.last_body = [("in", text)], "in", text
    return c


def _turn(f, c, *, keys=True) -> wc._Turn:
    cfg = SimpleNamespace(rate_keys=keys, account_id="acc", settings=DEFAULTS, dry_run=False, bot_on=True,
                          bot_blocked=not keys, bot_blocked_why=None if keys else "no_keys")
    return wc._Turn(cfg, c, None, None, datetime.utcnow(), wc.TurnOutcome(), f)


async def case_prep_offer_asks_nothing_the_scene_waits_for_its_line():
    fake = _FakeJev({"i write code for a living": _probs("coder")})
    a, b = _jev(fake)
    with a, b:
        await wc._prep_offer("acc", _cand(), _closed_fan("i write code for a living"), DEFAULTS, keys=True, paid=None)
        assert fake.calls == []


async def case_scene_due_fills_then_rebuilds_the_offer_lines():
    fake = _FakeJev({"i write code for a living": _probs("coder")})
    a, b = _jev(fake)
    with a, b:
        f, c = _closed_fan("i write code for a living"), _cand("can i get it cheaper")
        c.signal = wcfi_signals.Signal(True, {}, None)
        await wc._prep_offer("acc", c, f, DEFAULTS, keys=True, paid=None)
        f2, c2 = _closed_fan("i write code for a living"), _cand("can i get it cheaper")
        c2.signal = c.signal
        await wc._prep_offer("acc", c2, f2, DEFAULTS, keys=True, paid=None)
        assert c.offer is not None and MAC not in c.offer.lines[-1], c.offer
        await wc._scene_due(_turn(f, c, keys=False))
        assert fake.calls == [], "no keys: no call"
        await wc._scene_due(_turn(f, c))
        assert len(fake.calls) == 1 and MAC in c.offer.lines[-1], c.offer
        assert pa.rate_ask("acc", f, DEFAULTS) == f"show me that dick {MAC} and ill rate it 😈"
        await wc._scene_due(_turn(f, c))
        assert len(fake.calls) == 1
        assert MAC not in c2.offer.lines[-1]
        await wc._scene_due(_turn(f2, c2))
        assert len(fake.calls) == 1 and MAC in c2.offer.lines[-1], "a cache hit still rebuilds this fan's offer"


async def case_bot_lane_assign_fills_the_scene_before_saving_the_rated_lines():
    rec = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": datetime.utcnow().isoformat()}
    for keys in (True, False):
        fake = _FakeJev({"i write code for a living": _probs("coder")})
        a, b = _jev(fake)
        f = Fan(account_id="acc", fan_id=7, occupation="i write code for a living")
        put_fan_state(f, pic_rating.STATE_KEY, {"rating": rec})
        c = _cand("are you a bot")
        c.signal = wcfi_signals.Signal(False, {}, None, True)
        t = _turn(f, c, keys=keys)
        t.arm = wcfi_bot.BOT
        save = AsyncMock()
        with a, b, patch.object(wcfi_rate, "save", save):
            assert wcfi_bot.rated_ask(t)
            await wcfi_bot.assign(t, "anchor")
        line = save.await_args.args[1]["lines"][-1]
        assert (MAC in line) is keys and len(fake.calls) == int(keys), (keys, line, fake.calls)


async def case_bot_lane_under_18_said_during_the_scene_wait_saves_nothing():
    rec = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": datetime.utcnow().isoformat()}
    fake = _FakeJev({"school teacher": _probs("none")})
    a, b = _jev(fake)
    f = Fan(account_id="acc", fan_id=7, occupation="school teacher")
    put_fan_state(f, pic_rating.STATE_KEY, {"rating": rec})
    c = _cand("are you a bot")
    c.signal = wcfi_signals.Signal(False, {}, None, True)
    t = _turn(f, c)
    t.arm = wcfi_bot.BOT

    async def words(_aid, _fid):
        return "im 16 btw" if fake.calls else "hey"
    save, flag = AsyncMock(), AsyncMock()
    with a, b, patch.object(wcfi_rate, "save", save), patch.object(wcfi_rate, "flag", flag), \
            patch.object(wcfi_rate, "his_words", words):
        assert wcfi_bot.rated_ask(t)
        await wcfi_bot.assign(t, "anchor")
    assert len(fake.calls) == 1 and save.await_count == 0, (fake.calls, save.await_args_list)
    flag.assert_awaited_once_with(t, wcfi_bot.STATE_KEY, pic_rating.FLAGGED_MINOR)


async def case_run_config_fill_blocks_the_bot_lane_on_a_jev_only_rule():
    fake = _FakeJev(nouls={SNEAKY: 0.95})
    a, b = _jev(fake)

    async def persona(_aid):
        return SNEAKY

    async def keys(_aid):
        return True
    for has_keys, want in ((True, True), (False, True)):
        tj._cache.clear()
        fake.calls.clear()
        with a, b, patch.object(wc, "_load_persona", persona), \
                patch.object(pic_rating, "keys_ready", keys if has_keys else AsyncMock(return_value=False)):
            model = await wc.resolve_model("acc_forbids", wc._PURPOSE, None)
            cfg = await wc._load_run_config("acc_forbids", {}, wc._PayloadKnobs.of({}), model=model,
                                            llm_capped=True, inherit_rule_settings=False)
        assert cfg.bot_blocked is want and not wcfi_bot.bot_allowed(cfg), (has_keys, cfg.bot_blocked)
        assert any(s == {wcfi_bot.FORBIDS_AI_FIELD: SNEAKY} for s, _ in fake.calls) is has_keys, fake.calls


async def case_scene_choice_lists_every_scene_plus_none():
    assert list(pa.SCENE_Q["criteria"]) == list(pa.SCENE_LINES) + ["none"]
    assert all(isinstance(v, str) and v for v in pa.SCENE_LINES.values())
    assert pa.SCENE_Q["kind"] == "choice" and wcfi_bot.FORBIDS_AI_Q["kind"] == "noul"
    assert 0 < pa.SCENE_BAR < 1 and 0 < wcfi_bot.FORBIDS_AI_BAR < 1


def case_scene_bar_and_wording_are_the_shipping_report_line():
    pin = json.loads((Path(__file__).parent / "wcfi_signals_pin.json").read_text())["scene"]
    assert pin["model"] == tj.MODEL and pin["questions"] == {pa.SCENE: pa.SCENE_Q}
    assert pin["thresholds"] == pa._BARS == {"scene.pick": pa.SCENE_BAR}
    assert pin["question_version"] == jev_core.pin(tj.MODEL, pa.SCENE, pa.SCENE_Q, pa._BARS)
    line = pin["report"]
    assert line.startswith("VERDICT: ship `top` at bar ") and pa.SCENE_BAR >= float(line.split()[5]), line
    assert pin["shipped_bar"].startswith(f"{pa.SCENE_BAR:.2f} ")
    report = ROOT / ".scratch/regex-to-jev/probe/scene_none-report.md"
    if report.exists():
        text = report.read_text()
        wording = json.loads(text.split("## Pin")[1].split("```json")[1].split("```")[0])["questions"]
        assert line in text.splitlines() and wording == pin["questions"]


def case_prompts_doc_carries_both_questions_verbatim():
    root = Path(__file__).resolve().parents[2] / "docs/prompts"
    readme, doc = (root / "README.md").read_text(), (root / "new/current-repo.md").read_text()
    for nid, q in (("NEW-200", pa.SCENE_Q), ("NEW-201", wcfi_bot.FORBIDS_AI_Q)):
        assert f"| {nid} |" in readme and f"### {nid} " in doc
        assert q["instructions"] in doc and all(f"{k}: {v}" in doc for k, v in q["criteria"].items())


if __name__ == "__main__":
    _harness.run()
