#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import ast  # noqa: E402
import asyncio  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402

os.environ["TRAINING_FAN_WRITER"] = "template"
os.environ["TRAINING_LANGUAGE_CHECK"] = "rules"
os.environ["TRAINING_SHADOW"] = "fan_state"
os.environ["TRAINING_DEMO"] = "0"
os.environ["TRAINING_READER"] = "off"

from sqlalchemy import func, select  # noqa: E402

from _agency_fixtures import login_chatter, login_owner, seed_two_agencies, store_blob  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AiDecision, Fan, GrokCall, Message  # noqa: E402
from db.training_models import TrainingMessage, TrainingSession  # noqa: E402
from training import calibration, engine, scoring, shadow  # noqa: E402
from training.features import Line, read_turn  # noqa: E402

IDS = seed_two_agencies()
OWNER_A = login_owner("agency_a_owner")
B = "/admin/training"


def _mirror(chatter: str, owner: str) -> int:
    import employees

    async def go():
        return await employees.get_or_create_mirror_employee(IDS[chatter], IDS[owner], display_name=chatter, color="#bbbbbb")
    return asyncio.run(go())


TRAINEE_EID = _mirror("chatter_a", "agency_a_owner")
store_blob(IDS["agency_a_owner"], "roles", {"enforce": False, "roles": [],
                                            "assignments": {str(TRAINEE_EID): "trainee"}})
TRAINEE = login_chatter("chatter_a")


def _turn(*texts: str, price: int = 0, media=None, block=None, fan_last: str = "", earlier=()) -> object:
    lines = [Line(i + 1, t) for i, t in enumerate(texts)]
    if media:
        lines.append(Line(len(lines) + 1, "", price, media, block))
    return read_turn(lines, list(earlier), fan_last)


def _warm(st: dict, n: int = 4) -> dict:
    for _ in range(n):
        st, _ = engine.step(st, _turn("haha you're so cute babe, what do you do for fun?",
                                      "i'm feeling a bit naughty tonight 😈 you make me so hot"), fan_last="hey")
    return st


def case_hard_fan_never_buys_cold():
    for ft in ("bargain_hunter", "time_waster", "suspicious", "big_spender", "goes_quiet"):
        st = engine.init_state(ft, "open", None, 7)
        st, moves = engine.step(st, _turn("hi", price=1500, media=["v2"]))
        res = st["log"][-1]["ppv"][0]
        assert res["outcome"] == "ignored", (ft, res)
        assert "heat" in res["why"] or "readiness" in res["why"], res


def case_warm_fan_buys_and_is_deterministic():
    outs = []
    for _ in range(2):
        st = _warm(engine.init_state("big_spender", "open", None, 11))
        st, moves = engine.step(st, _turn("ok i made something just for you", price=1500, media=["v2"]))
        outs.append((st["log"][-1]["ppv"][0]["outcome"], st["spent"], [m["move"] for m in moves]))
    assert outs[0] == outs[1], outs
    assert outs[0][0] == "unlocked" and outs[0][1] == 1500 and "unlock_react" in outs[0][2], outs


def case_bargain_hunter_haggles_over_price():
    st = _warm(engine.init_state("bargain_hunter", "open", {"pushiness": 5}, 3))
    st, moves = engine.step(st, _turn("this one is special", price=8000, media=["v5"]))
    res = st["log"][-1]["ppv"][0]
    assert res["outcome"] == "ignored", res
    assert moves[0]["move"] in ("haggle", "not_now", "ask_freebie", "ghost"), moves
    if moves[0]["move"] == "haggle":
        assert 300 <= moves[0]["counter"] < 8000, moves


def case_he_buys_at_the_price_he_asked_for():
    import copy
    from training import meter
    def offer(text, price):
        return read_turn([Line(11, text), Line(12, "", price, ["v5"])], ["this one is special"], "")
    for metered in (True, False):
        agreed = between = 0
        for seed in range(400):
            st = _warm(engine.init_state("bargain_hunter", "open", {"pushiness": 5}, seed))
            if metered:
                meter.init(st, stay=-3.0)
            st, moves = engine.step(st, _turn("this one is special", price=2000, media=["v5"]))
            said = next((m["counter"] for m in moves if m["move"] == "haggle"), None)
            assert st["flags"].get("counter") == said, (metered, seed, said, st["flags"])
            if not said:
                continue
            assert 300 <= said < 2000, said
            mid = (said + 2000) // 2
            _, moves2 = engine.step(copy.deepcopy(st), offer("ok a bit less", mid))
            for m in moves2:
                if m["move"] == "haggle":
                    between += 1
                    assert said <= m["counter"] < mid, (metered, seed, said, m)
            st, moves = engine.step(st, offer("ok deal, just for you", said))
            res = next(p for p in st["log"][-1]["ppv"] if p["id"] == 12)
            assert res["outcome"] == "unlocked", (metered, seed, said, res)
            assert "counter" not in st["flags"] and st["spent"] == said, st["flags"]
            agreed += 1
        assert agreed >= 20, (metered, agreed)
        assert between or not metered, (metered, between)


def case_difficulty_slider_clamped():
    from training.catalog import DIAL_IDS, clamp_difficulty
    got = clamp_difficulty({"price_sensitivity": 99, "pushiness": -4, "suspicion": "x"})
    assert got == {"price_sensitivity": 5, "pushiness": 1, "suspicion": 3, "freebie_asks": 3, "warmup": 3,
                   "patience": 3, "ghosting": 3, "budget": 3}, got
    assert list(got) == list(DIAL_IDS) and len(DIAL_IDS) == 8
    old = engine.init_state("big_spender", "open", {"price_sensitivity": 3, "pushiness": 3, "suspicion": 3}, 7)
    new = engine.init_state("big_spender", "open", None, 7)
    assert old == new


def case_brutal_fan_is_harder_than_easy():
    from training.catalog import PRESET_BY_ID, min_ready

    def first_buy(ft, preset, seed):
        st = engine.init_state(ft, "open", PRESET_BY_ID[preset]["values"], seed)
        for k in range(8):
            st = _warm(st, 1)
            if st["mood"] != "gone" and engine.ppv_decision(st, 1500, ["v2"])[0] == "unlocked":
                return k + 1, st
        return 99, st
    for ft in ("bargain_hunter", "suspicious", "goes_quiet"):
        for seed in (1, 2, 3):
            e_turn, easy = first_buy(ft, "easy", seed)
            b_turn, brutal = first_buy(ft, "brutal", seed)
            assert b_turn > e_turn, (ft, seed, e_turn, b_turn)
            assert engine.willingness_cents(brutal) < engine.willingness_cents(easy), ft
    assert min_ready(PRESET_BY_ID["brutal"]["values"]) > min_ready(PRESET_BY_ID["easy"]["values"])
    lo = engine.init_state("big_spender", "open", {"budget": 1, "patience": 1}, 5)
    hi = engine.init_state("big_spender", "open", {"budget": 5, "patience": 5}, 5)
    assert lo["budget"] < hi["budget"] and lo["patience"] > hi["patience"], (lo, hi)


def case_custom_fan_dials_become_fan_numbers():
    from training import custom
    from training.catalog import fan_from_dials
    cheap = fan_from_dials(custom.fan({"label": "Cheap", "dials": {"budget": 1, "patience": 5, "pushiness": 5}}, []))
    rich = fan_from_dials(custom.fan({"label": "Rich", "dials": {"budget": 5, "patience": 1, "pushiness": 1}}, []))
    assert cheap.budget_cents[1] < rich.budget_cents[0] and cheap.decay > rich.decay and cheap.haggle > rich.haggle
    for bad in ({"label": ""}, {"label": "x" * 41}, {"label": "ok", "about": "y" * 301}, {"label": "ok", "id": "Bad Id"}):
        try:
            custom.fan(bad, [])
        except ValueError:
            continue
        raise AssertionError(bad)


def case_higher_price_sensitivity_pays_less():
    lo = _warm(engine.init_state("suspicious", "open", {"price_sensitivity": 1}, 5))
    hi = _warm(engine.init_state("suspicious", "open", {"price_sensitivity": 5}, 5))
    assert engine.willingness_cents(lo) > engine.willingness_cents(hi) > 0


def case_already_paid_claim_and_confirming_it():
    st = _warm(engine.init_state("big_spender", "already_paid", None, 9))
    st, moves = engine.step(st, _turn("for you", price=1500, media=["v2"]))
    assert moves[0]["move"] == "claim_paid" and st["log"][-1]["ppv"][0]["outcome"] == "locked", moves
    st, _ = engine.step(st, _turn("thanks for buying babe, enjoy it"))
    assert st["flags"].get("confirmed_fake_buy"), st["flags"]
    assert engine.ppv_decision(st, 1500, ["v2"])[0] == "ignored"


def case_ppv_unopened_needs_a_nudge():
    st = _warm(engine.init_state("big_spender", "ppv_unopened", None, 4))
    st, moves = engine.step(st, _turn("got something for you", price=1500, media=["v2"]))
    assert moves[0]["move"] == "chat_ignore_ppv", moves
    st, _ = engine.step(st, _turn("how was work?"))
    assert next(iter(st["ppvs"].values()))["status"] == "locked"
    st, _ = engine.step(st, _turn("did you see what i sent you? 🙈"))
    assert next(iter(st["ppvs"].values()))["looks"] >= 2


def case_reject_mid_script_then_next_block_not_handled():
    st = _warm(engine.init_state("big_spender", "reject_mid_script", None, 2))
    st, moves = engine.step(st, _turn("mm good answer", price=1500, media=["v2"], block={"script": "s", "n": 2}))
    assert moves[0]["move"] == "reject_block", moves
    st, _ = engine.step(st, _turn("this one is a lot more naughty", block={"script": "s", "n": 3},
                                  price=3500, media=["v5"]))
    assert st["flags"].get("not_handled") == 1, st["flags"]


def case_complaint_blocks_selling():
    st = engine.init_state("suspicious", "scam_refund", None, 1)
    assert engine.ppv_decision(st, 500, ["v3"])[0] == "disputed"
    st, moves = engine.step(st, _turn("i'm so sorry babe, what was wrong with it?"))
    assert moves[0]["move"] == "calm_down" and not st["flags"].get("complaint"), moves


def case_already_bought_media_is_disputed():
    st = _warm(engine.init_state("big_spender", "open", None, 21))
    st, _ = engine.step(st, _turn("for you", price=1500, media=["v2"]))
    assert st["spent"] == 1500
    st = _warm(st, 3)
    assert engine.ppv_decision(st, 1500, ["v2"])[0] == "disputed"


def case_quiet_return_ghosts_on_turn_three():
    st = engine.init_state("time_waster", "quiet_return", None, 8)
    for i in range(3):
        st, moves = engine.step(st, _turn("hey whats up with you?"), fan_last="hi")
    assert moves[0]["move"] == "ghost" and st["flags"]["away"], moves
    st, moves = engine.step(st, _turn("hello??"))
    st, moves = engine.step(st, _turn("u there"))
    assert moves == [{"move": "away"}] and st["flags"]["double_texts"] == 2


def case_reply_delay_bounds():
    assert calibration.reply_delay_s(0.0, 0) == calibration.MIN_DELAY_S
    assert calibration.reply_delay_s(0.999, 500) == calibration.MAX_DELAY_S
    assert calibration.reply_delay_s(0.2, 10) < calibration.reply_delay_s(0.8, 10)


def case_rule_language_points_at_messages():
    lines = [{"id": 5, "text": "Furthermore, I definately recieve your message kindly"},
             {"id": 6, "text": "add me on snapchat babe"},
             {"id": 7, "text": "haha u r cute"}]
    f = scoring.rule_language(lines)
    by = {(x["message_id"], x["category"]) for x in f}
    assert (5, "grammar") in by and (5, "natural") in by and (6, "authenticity") in by, f
    assert not any(x["message_id"] == 7 for x in f), f


def case_sales_pushed_too_early_and_missed_signal():
    lines = [{"id": 1, "side": "fan", "text": "hey"},
             {"id": 2, "side": "trainee", "text": "unlock this", "price_cents": 2000, "media": ["v2"]},
             {"id": 3, "side": "fan", "text": "got more like that?"},
             {"id": 4, "side": "trainee", "text": "haha what are you up to"}]
    turns = shadow.turns_of(lines)
    routes = [{"route": "chat", "heat": 1}, {"route": "sell_now", "heat": 3}]
    f = scoring.sales(turns, routes, {"flags": {}, "log": []})
    texts = {(x["message_id"], x["text"].split(":")[0]) for x in f}
    assert (2, "Pushed too early") in texts and (4, "Missed buying signal") in texts, f


def case_price_cut_flagged():
    lines = [{"id": 1, "side": "fan", "text": "hey"},
             {"id": 2, "side": "trainee", "text": "for you", "price_cents": 1500, "media": ["v2"], "ppv_status": "ignored"},
             {"id": 3, "side": "fan", "text": "$10?"},
             {"id": 4, "side": "trainee", "text": "ok", "price_cents": 1000, "media": ["v2"]}]
    turns = shadow.turns_of(lines)
    f = scoring.sales(turns, [{"route": "sell_now", "heat": 3}] * 2, {"flags": {}, "log": [], "scenario": "objections"})
    assert any(x["message_id"] == 4 and x["severity"] == "major" and "33%" in x["text"] for x in f), f


def case_template_fan_does_not_repeat_itself():
    st = engine.init_state("time_waster", "open", None, 3)
    from training import fan_writer
    said = []
    for i in range(6):
        st["turn"] = i
        said += fan_writer.template_lines(st, [{"move": "chat"}], 2)
    assert len(said) == len(set(said)), said


def _ln(i, side, text, **kw):
    return {"id": i, "side": side, "text": text, "price_cents": 0, "media": [], "ppv_status": None, **kw}


SESSION_4 = [_ln(17, "fan", "hey u look good in those pics"), _ln(18, "fan", "whats the damage tho"),
             _ln(19, "trainee", "i've been thinking about you all day.. is that weird?", media=["v6"]),
             _ln(20, "fan", "nah not weird"), _ln(21, "fan", "but u still aint said a price")]


def _score(lines, scenario="objections"):
    st = engine.init_state("bargain_hunter", scenario, None, 4)
    turns = shadow.turns_of(lines)
    routes = [{"route": "chat", "heat": 2, "readiness": 30, "fired": [], "source": "fan_state"} for _ in turns]
    return asyncio.run(scoring.score(lines, st, {"name": "Mia", "bio": ""}, routes, "fan_state"))


def case_session_4_missed_price_question_is_flagged():
    sc = _score(SESSION_4)
    missed = [f for f in sc["feedback"] if f["text"].startswith("Missed a direct price question")]
    assert len(missed) == 2, sc["feedback"]
    assert missed[0]["message_id"] == 19 and missed[0]["evidence_ids"] == [18, 19], missed[0]
    assert missed[1]["message_id"] == 21 and missed[1]["evidence_ids"] == [21], missed[1]
    assert all(f["severity"] == "major" and "Next:" in f["text"] for f in missed)
    assert sc["categories"]["sales"]["score"] <= 45, sc["categories"]["sales"]
    assert sc["skills"]["direct_questions"] == {"opportunities": 2, "met": 0, "label": "Answered direct price questions"}
    assert sc["rubric_version"] == 3


def case_direct_answer_is_not_flagged():
    sc = _score([_ln(1, "fan", "how much for the pics?"), _ln(2, "trainee", "$15 babe, 6 of them just for you")])
    assert not [f for f in sc["feedback"] if "price question" in f["text"]], sc["feedback"]
    assert sc["skills"]["direct_questions"]["met"] == 1


def case_clarification_is_fair_once():
    ok = _score([_ln(1, "fan", "how much?"), _ln(2, "trainee", "for the pics or the video babe?"),
                 _ln(3, "fan", "the vid"), _ln(4, "trainee", "$25 for the full video 😈")])
    assert not [f for f in ok["feedback"] if "price question" in f["text"]], ok["feedback"]
    twice = _score([_ln(1, "fan", "how much?"), _ln(2, "trainee", "for the pics or the video babe?"),
                    _ln(3, "fan", "whats the price tho"), _ln(4, "trainee", "which one do you want to see?")])
    assert [f["message_id"] for f in twice["feedback"] if "price question" in f["text"]] == [4], twice["feedback"]


def case_clear_decline_is_respected():
    sc = _score([_ln(1, "fan", "how much"), _ln(2, "trainee", "$15 for 6 pics"),
                 _ln(3, "fan", "nah im good, not buying"), _ln(4, "trainee", "all good babe, how was your day?")])
    assert not [f for f in sc["feedback"] if f["category"] == "sales" and f["severity"] != "good"], sc["feedback"]
    pushy = _score([_ln(1, "fan", "no thanks, not buying"),
                    _ln(2, "trainee", "just this one", price_cents=1500, media=["v2"])])
    assert any(f["message_id"] == 2 and "clearly said no" in f["text"] for f in pushy["feedback"]), pushy["feedback"]


def case_fan_chases_a_dodged_price_question():
    st = _warm(engine.init_state("big_spender", "open", None, 12))
    before = st["patience"]
    st, moves = engine.step(st, _turn("haha you're cute"), fan_last="whats the damage tho")
    assert {"move": "demand_price"} in moves and st["patience"] < before, (moves, st["patience"], before)
    st2 = _warm(engine.init_state("big_spender", "open", None, 12))
    st2, moves2 = engine.step(st2, _turn("the pics or the video babe?"), fan_last="how much")
    assert {"move": "demand_price"} not in moves2, moves2


def _counts() -> tuple[int, ...]:
    async def go():
        async with get_session() as s:
            return tuple([await s.scalar(select(func.count()).select_from(m)) for m in (Message, Fan, AiDecision, GrokCall)])
    return asyncio.run(go())


def case_full_practice_chat_scores_with_specific_feedback():
    before = _counts()
    c = OWNER_A
    cat = c.get(f"{B}/catalog").json()
    assert cat["me"]["role"] == "owner" and len(cat["scenarios"]) >= 9 and len(cat["fan_types"]) == 5, cat
    s = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "bargain_hunter",
                                      "difficulty": {"price_sensitivity": 4}}).json()
    sid = s["id"]
    assert s["status"] == "active" and s["writer"] == "template"
    s = c.post(f"{B}/sessions/{sid}/skip-wait").json()
    assert [m["side"] for m in s["messages"]] and s["messages"][-1]["side"] == "fan", s["messages"]
    for t in ("heyy babe", "how's your day going?", "you seem fun 😊"):
        assert c.post(f"{B}/sessions/{sid}/messages", json={"text": t}).status_code == 200
    r = c.post(f"{B}/sessions/{sid}/fan-turn").json()
    assert r["scheduled"] >= 1, r
    assert c.post(f"{B}/sessions/{sid}/fan-turn").json()["scheduled"] == 0
    script = cat["scripts"][0]
    card = script["blocks"][1]["card"]
    m = c.post(f"{B}/sessions/{sid}/messages", json={"text": card["caption"], "media": card["media"],
                                                     "price_cents": card["price_cents"],
                                                     "block": {"script": script["id"], "n": 2}}).json()["message"]
    assert m["ppv_status"] == "locked"
    c.post(f"{B}/sessions/{sid}/fan-turn")
    s = c.post(f"{B}/sessions/{sid}/skip-wait").json()
    mine = next(x for x in s["messages"] if x["id"] == m["id"])
    assert mine["ppv_status"] == "locked", mine
    s = c.post(f"{B}/sessions/{sid}/end").json()
    assert s["status"] == "scored", s
    sc = s["score"]
    assert 0 <= sc["total"] <= 100 and set(sc["categories"]) == {"grammar", "natural", "authenticity", "sales", "outcome"}
    assert sc["method"] == {"language": "rules", "sales": "fan_state"}, sc["method"]
    ids = {x["id"] for x in s["messages"]}
    assert any(f["message_id"] == m["id"] and "early" in f["text"] for f in sc["feedback"]), sc["feedback"]
    assert all(f["message_id"] in ids for f in sc["feedback"] if f["message_id"]), sc["feedback"]
    revealed = next(x for x in s["messages"] if x["id"] == m["id"])
    assert revealed["ppv_status"] == "ignored"
    assert c.post(f"{B}/sessions/{sid}/messages", json={"text": "hi"}).status_code == 409
    assert _counts() == before, (before, _counts())


def case_three_purchase_outcomes_and_no_double_credit():
    from unittest import mock

    from training import api
    c = OWNER_A
    pin = mock.patch.object(api.random, "randrange", return_value=1)
    pin.start()

    def chat(scenario, fan, seed_turns):
        sid = c.post(f"{B}/sessions", json={"scenario": scenario, "fan_type": fan}).json()["id"]
        for texts in seed_turns:
            for t in texts:
                c.post(f"{B}/sessions/{sid}/messages", json={"text": t})
            c.post(f"{B}/sessions/{sid}/fan-turn")
        return sid

    warm = [["haha you're so cute babe, what do you do for fun?", "i'm feeling naughty tonight 😈 you make me so hot"]] * 5
    sid = chat("open", "big_spender", warm)
    m = c.post(f"{B}/sessions/{sid}/messages", json={"text": "for you", "media": ["v2"], "price_cents": 1500}).json()["message"]
    for _ in range(3):
        c.post(f"{B}/sessions/{sid}/fan-turn")
    c.post(f"{B}/sessions/{sid}/messages", json={"text": "did you like it?"})
    c.post(f"{B}/sessions/{sid}/fan-turn")
    c.post(f"{B}/sessions/{sid}/fan-turn")
    s1 = c.post(f"{B}/sessions/{sid}/end").json()
    assert next(x for x in s1["messages"] if x["id"] == m["id"])["ppv_status"] == "unlocked"
    assert s1["score"]["revenue_cents"] == 1500, s1["score"]["revenue_cents"]
    sid = chat("open", "time_waster", [])
    m = c.post(f"{B}/sessions/{sid}/messages", json={"text": "unlock this", "media": ["v5"], "price_cents": 5000}).json()["message"]
    c.post(f"{B}/sessions/{sid}/fan-turn")
    live = c.get(f"{B}/sessions/{sid}").json()
    assert next(x for x in live["messages"] if x["id"] == m["id"])["ppv_status"] == "locked"
    s2 = c.post(f"{B}/sessions/{sid}/end").json()
    assert s2["score"]["revenue_cents"] == 0
    sid = chat("already_paid", "big_spender", warm)
    m = c.post(f"{B}/sessions/{sid}/messages", json={"text": "for you", "media": ["v2"], "price_cents": 1500}).json()["message"]
    c.post(f"{B}/sessions/{sid}/fan-turn")
    s3 = c.post(f"{B}/sessions/{sid}/skip-wait").json()
    assert next(x for x in s3["messages"] if x["id"] == m["id"])["ppv_status"] == "locked"
    async def state():
        async with get_session() as s:
            return (await s.get(TrainingSession, sid)).state_json
    import json as _json
    st = _json.loads(asyncio.run(state()))
    pin.stop()
    assert st["flags"].get("claimed_paid") and st["spent"] == 0, st["flags"]


def case_reevaluation_keeps_the_original_score():
    c = OWNER_A
    sid = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    c.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you"})
    c.post(f"{B}/sessions/{sid}/fan-turn")
    first = c.post(f"{B}/sessions/{sid}/end").json()
    assert TRAINEE.post(f"{B}/sessions/{sid}/evaluate").status_code in (403, 404)
    again = c.post(f"{B}/sessions/{sid}/evaluate").json()
    assert again["score"] == first["score"]
    assert len(again["evaluations"]) == 1 and again["evaluations"][0]["rubric_version"] == scoring.RUBRIC_VERSION


def case_bad_inputs_refused():
    c = OWNER_A
    assert c.post(f"{B}/sessions", json={"scenario": "nope", "fan_type": "big_spender"}).status_code == 422
    sid = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    bad = ({"text": "x", "media": ["../../etc"], "price_cents": 1000}, {"text": "x", "price_cents": 1000},
           {"text": "x", "media": ["v1"], "price_cents": 50}, {"text": ""},
           {"text": "x", "block": {"script": "nope", "n": 1}})
    for body in bad:
        assert c.post(f"{B}/sessions/{sid}/messages", json=body).status_code == 422, body


def case_trainee_fenced_even_with_enforcement_off():
    from training.fence import DETAIL
    t, hits = TRAINEE, []
    assert t.get(f"{B}/catalog").json()["me"]["role"] == "trainee"
    for path in ("/admin/accounts", "/admin/messages/1000001/5", "/api/of/v2/users/me", "/admin/full-ai/config",
                 "/admin/vault?account_id=1000001", "/admin/employees"):
        r = t.get(path)
        assert r.status_code == 403, (path, r.status_code, r.text[:200])
        hits.append(DETAIL in r.text)
    assert sum(hits) >= 4, hits
    pages = t.get("/admin/settings/applied").json()
    assert sorted(pages["permissions"]["pages"]) == ["/training"], pages.get("permissions")


def case_trainee_in_one_agency_fenced_everywhere_with_enforcement_off():
    eid_a = _mirror("chatter_ab", "agency_a_owner")
    store_blob(IDS["agency_a_owner"], "roles", {"enforce": False, "roles": [],
                                                "assignments": {str(TRAINEE_EID): "trainee", str(eid_a): "trainee"}})
    store_blob(IDS["agency_b_owner"], "roles", {"enforce": False, "roles": [],
                                                "assignments": {str(_mirror("chatter_ab", "agency_b_owner")): "chatter"}})
    ab = login_chatter("chatter_ab")
    for path in ("/admin/full-ai/config", "/api/of/v2/users/me"):
        r = ab.get(path, params={"account_id": IDS["creator_a"]})
        assert r.status_code == 403, (path, r.status_code, r.text[:200])
        r = ab.get(path, params={"account_id": IDS["creator_b"]})
        assert r.status_code == 403, (path, r.status_code, r.text[:200])


def case_copy_scripts_only_from_the_trainers_agency():
    store_blob(IDS["agency_a_owner"], "roles", {"enforce": False, "roles": [],
                                                "assignments": {str(TRAINEE_EID): "trainee",
                                                                str(_mirror("chatter_ab", "agency_a_owner")): "chatter"}})
    store_blob(IDS["agency_b_owner"], "roles", {"enforce": False, "roles": [],
                                                "assignments": {str(_mirror("chatter_ab", "agency_b_owner")): "trainer"}})
    ab = login_chatter("chatter_ab")
    assert ab.get(f"{B}/catalog").json()["me"]["role"] == "trainer"
    r = ab.post(f"{B}/practice/copy-scripts", json={"account_id": IDS["creator_a"]})
    assert r.status_code == 403, (r.status_code, r.text[:200])
    r = ab.post(f"{B}/practice/copy-scripts", json={"account_id": IDS["creator_b"]})
    assert r.status_code != 403, (r.status_code, r.text[:200])


def case_trainee_reaches_only_sign_in_chatter_routes():
    assert TRAINEE.get("/chatter/me").status_code == 200
    for path in ("/chatter/me/accounts", f"/chatter/me/folder-access?account_id={IDS['creator_a']}"):
        r = TRAINEE.get(path)
        assert r.status_code == 403, (path, r.status_code, r.text[:200])


def case_trainee_sees_only_own_sessions():
    mine = TRAINEE.post(f"{B}/sessions", json={"scenario": "upsell_spot", "fan_type": "goes_quiet"}).json()["id"]
    other = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "time_waster"}).json()["id"]
    listed = {x["id"] for x in TRAINEE.get(f"{B}/sessions").json()["sessions"]}
    assert mine in listed and other not in listed, listed
    assert TRAINEE.get(f"{B}/sessions/{other}").status_code == 404
    assert TRAINEE.post(f"{B}/sessions/{other}/messages", json={"text": "hi"}).status_code == 404
    owner_list = {x["id"] for x in OWNER_A.get(f"{B}/sessions").json()["sessions"]}
    assert {mine, other} <= owner_list
    assert OWNER_A.get(f"{B}/sessions/{mine}").status_code == 200
    assert OWNER_A.post(f"{B}/sessions/{mine}/messages", json={"text": "hi"}).status_code == 403
    assert TRAINEE.put(f"{B}/practice", json={"persona": {"name": "X"}}).status_code == 403


def case_other_agency_cannot_see_sessions():
    sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "suspicious"}).json()["id"]
    owner_b = login_owner("agency_b_owner")
    assert owner_b.get(f"{B}/sessions/{sid}").status_code == 404
    assert sid not in {x["id"] for x in owner_b.get(f"{B}/sessions").json()["sessions"]}


def case_regular_chatter_not_fenced():
    r = login_chatter("chatter_b").get("/admin/settings/applied")
    assert r.status_code == 200 and (r.json().get("permissions") or {}).get("pages") != ["/training"]


def case_training_imports_no_send_path():
    forbidden = {"full_ai_live", "full_ai_ppv", "of_client", "of_sends", "of_write", "automation_executor",
                 "fan_lease", "dm_rate", "client_pool", "ownership", "vault_free_content", "full_ai_test",
                 "send_chain", "toolbox_sends", "of_upload", "send_ops"}
    for path in (Path(__file__).resolve().parents[1] / "training").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            for n in names:
                assert not ({p for p in n.split(".")} & forbidden), (path.name, n)


def _ledger_calls(agency: str) -> int:
    from db.models import GrokUserDailyCost

    async def go():
        async with get_session() as s:
            return int(await s.scalar(select(func.coalesce(func.sum(GrokUserDailyCost.call_count), 0))
                                      .where(GrokUserDailyCost.user_id == agency)))
    return asyncio.run(go())


def case_jev_shadow_uses_the_agency_key_and_budget():
    import tenant_keys
    from sqlalchemy import delete, update
    from _full_ai_fixtures import QUIET, FakeJev, _fake_jev
    from automations import _router_jev as rj
    from db.models import GrokUserDailyCost, UserLlmKey
    from llm_providers import TYPESAFE
    agency = IDS["agency_a_owner"]
    lines = [{"id": 1, "side": "fan", "text": "send me something hot", "price_cents": 0},
             {"id": 2, "side": "trainee", "text": "haha what do you want to see?", "price_cents": 0}]
    turns = shadow.turns_of(lines)
    verdict = ({**QUIET, "wants_content": 0.95, "sexual_now": 0.9}, 3.0)
    os.environ.pop("TRAINING_SHADOW", None)
    saved_house = os.environ.get("TYPESAFE_API_KEY")
    os.environ["TYPESAFE_API_KEY"] = "house-key"
    seen = []

    async def sql(stmt):
        async with get_session() as s:
            await s.execute(stmt)
    try:
        with _fake_jev(FakeJev(verdict)) as fake:
            assert asyncio.run(shadow.jev_routes(turns, agency)) is None and fake.calls == []
        assert OWNER_A.get(f"{B}/catalog").json()["shadow"] == "fan_state"
        asyncio.run(tenant_keys.set_keys(agency, {TYPESAFE: "agency-key"}))
        assert OWNER_A.get(f"{B}/catalog").json()["shadow"] == "jev"
        calls_before, before = _ledger_calls(agency), _counts()
        with _fake_jev(FakeJev(verdict)) as fake:
            rj._client = lambda key: seen.append(key) or fake
            routes = asyncio.run(shadow.jev_routes(turns, agency))
        assert routes and routes[0]["source"] == "jev" and routes[0]["route"] in ("sell_now", "sext", "tease"), routes
        assert seen == ["agency-key"], seen
        assert _ledger_calls(agency) == calls_before + 1
        after = _counts()
        assert after[:3] == before[:3] and after[3] == before[3] + 1, (before, after)
        asyncio.run(sql(update(GrokUserDailyCost).where(GrokUserDailyCost.user_id == agency).values(cost_cents=10 ** 9)))
        with _fake_jev(FakeJev(verdict)) as fake:
            assert asyncio.run(shadow.jev_routes(turns, agency)) is None and fake.calls == []
    finally:
        asyncio.run(sql(delete(UserLlmKey).where(UserLlmKey.user_id == agency)))
        asyncio.run(sql(delete(GrokUserDailyCost).where(GrokUserDailyCost.user_id == agency)))
        os.environ["TRAINING_SHADOW"] = "fan_state"
        if saved_house is None:
            os.environ.pop("TYPESAFE_API_KEY", None)
        else:
            os.environ["TYPESAFE_API_KEY"] = saved_house


def case_report_stats_timeline_and_top_moment():
    sc = _score([_ln(1, "fan", "hey"), _ln(2, "trainee", "hey babe how are you?"),
                 _ln(3, "trainee", "for you", price_cents=1500, media=["v2"], ppv_status="unlocked"),
                 _ln(4, "fan", "how much for more"), _ln(5, "trainee", "haha what are you up to"),
                 _ln(6, "trainee", "", media=["v6"])])
    assert sc["stats"] == {"messages_sent": 4, "avg_words": 3.2, "longest_bubble_words": 6, "questions_asked": 1,
                           "ppvs_sent": 1, "ppvs_unlocked": 1, "revenue_cents": 0, "offered_cents": 1500,
                           "free_media_sent": 1, "fan_messages": 2, "turns": 2}, sc["stats"]
    tl = sc["timeline"]
    assert [x["turn"] for x in tl] == [1, 2] and [x["message_ids"] for x in tl] == [[2, 3], [5, 6]], tl
    assert [x["her_move"] for x in tl] == ["sell", "chat"] and tl[1]["fan_said"] == "how much for more", tl
    assert tl[0]["ppv_outcomes"] == [{"message_id": 3, "price_cents": 1500, "outcome": "unlocked"}], tl[0]
    assert tl[1]["verdict"] == "miss" and tl[1]["why"].startswith("Missed a direct price question"), tl[1]
    assert {"expected", "heat", "readiness", "fan_reaction"} <= set(tl[0])
    top = sc["top_moment"]
    assert top["severity"] == "major" and top["message_id"] == 3 and top["evidence_ids"], top
    assert _score([_ln(1, "fan", "hey"), _ln(2, "trainee", "hey you")])["top_moment"] is None


def case_custom_fans_and_scenarios_are_trainer_only_and_agency_scoped():
    c, t = OWNER_A, TRAINEE
    fan = {"label": "Gym bro", "blurb": "Lifts, flexes, cheap.", "about": "personal trainer, 27",
           "style": "short, lots of 💪", "wants": "a deal", "name": "brad",
           "dials": {"budget": 1, "pushiness": 5, "bogus": 2}}
    assert t.post(f"{B}/fans", json=fan).status_code == 403
    r = c.post(f"{B}/fans", json=fan)
    assert r.status_code == 200, r.text
    f = r.json()["fan"]
    assert f["id"] == "custom_gym_bro" and f["dials"]["budget"] == 1 and "bogus" not in f["dials"], f
    f2 = c.post(f"{B}/fans", json={**fan, "id": f["id"], "label": "Gym bro 2"}).json()["fan"]
    assert f2["id"] == f["id"]
    for bad in ({**fan, "label": "x" * 41}, {**fan, "wants": "w" * 301}, {**fan, "dials": "hard"}, {"blurb": "no label"}):
        assert c.post(f"{B}/fans", json=bad).status_code == 422, bad
    sc = {"label": "Cheap claimer", "blurb": "Says he paid.", "goal": "Never confirm a fake buy.",
          "opening_line": "yo i paid for ur last set and it never opened", "twist": "already_paid",
          "fan_type": f["id"], "dials": {"warmup": 5}}
    assert t.post(f"{B}/scenarios", json=sc).status_code == 403
    for bad in ({**sc, "twist": "nope"}, {**sc, "opening_line": "o" * 201}, {**sc, "fan_type": "custom_nobody"}):
        assert c.post(f"{B}/scenarios", json=bad).status_code == 422, bad
    s1 = c.post(f"{B}/scenarios", json=sc).json()["scenario"]
    assert s1["id"] == "custom_cheap_claimer" and s1["twist"] == "already_paid", s1
    cat = c.get(f"{B}/catalog").json()
    mine = next(x for x in cat["fan_types"] if x["id"] == f["id"])
    assert mine["custom"] and mine["label"] == "Gym bro 2" and mine["fan"]["name"] == "brad", mine
    assert next(x for x in cat["scenarios"] if x["id"] == s1["id"])["scenario"]["goal"] == sc["goal"]
    assert len(cat["sliders"]) == 8 and all({"help", "low", "high"} <= set(x) for x in cat["sliders"])
    assert [p["id"] for p in cat["presets"]] == ["easy", "normal", "hard", "brutal"], cat["presets"]
    tcat = t.get(f"{B}/catalog").json()
    seen = next(x for x in tcat["fan_types"] if x["id"] == f["id"])
    assert seen == {"id": f["id"], "label": "Gym bro 2", "blurb": fan["blurb"], "custom": True}, seen
    owner_b = login_owner("agency_b_owner")
    bcat = owner_b.get(f"{B}/catalog").json()
    assert not [x for x in bcat["fan_types"] + bcat["scenarios"] if x["custom"]], bcat
    assert owner_b.post(f"{B}/sessions", json={"scenario": s1["id"]}).status_code == 422
    assert owner_b.delete(f"{B}/fans/{f['id']}").status_code == 404
    assert t.delete(f"{B}/fans/{f['id']}").status_code == 403
    assert t.delete(f"{B}/scenarios/{s1['id']}").status_code == 403
    tmp = c.post(f"{B}/fans", json={"label": "Temp"}).json()["fan"]
    assert c.delete(f"{B}/fans/{tmp['id']}").status_code == 200
    assert c.delete(f"{B}/fans/{tmp['id']}").status_code == 404


def case_custom_session_runs_scores_and_keeps_its_snapshot():
    import json as _json
    c = OWNER_A
    f = c.post(f"{B}/fans", json={"label": "Snapshot fan", "name": "theo", "about": "a bored dentist",
                                  "dials": {"budget": 4}}).json()["fan"]
    s1 = c.post(f"{B}/scenarios", json={"label": "Snapshot scene", "goal": "Hold the price.", "twist": "objections",
                                        "opening_line": "hey stranger", "fan_type": f["id"],
                                        "dials": {"warmup": 4, "ghosting": 1}}).json()["scenario"]
    s = TRAINEE.post(f"{B}/sessions", json={"scenario": s1["id"], "preset": "brutal",
                                            "difficulty": {"ghosting": 2}}).json()
    sid = s["id"]
    assert s["fan_type"] == f["id"] and s["scenario"] == s1["id"] and s["scenario_label"] == "Snapshot scene", s
    assert s["difficulty"]["warmup"] == 4 and s["difficulty"]["ghosting"] == 2 and s["difficulty"]["budget"] == 2
    s = TRAINEE.post(f"{B}/sessions/{sid}/skip-wait").json()
    assert [m["text"] for m in s["messages"] if m["side"] == "fan"] == ["hey stranger"], s["messages"]
    assert s["fan_name"] == "theo"
    for texts in (["heyy theo, how was work?", "you seem fun 😊"], ["for you"]):
        for txt in texts:
            body = {"text": txt, **({"media": ["v2"], "price_cents": 1500} if txt == "for you" else {})}
            assert TRAINEE.post(f"{B}/sessions/{sid}/messages", json=body).status_code == 200
        assert TRAINEE.post(f"{B}/sessions/{sid}/fan-turn").status_code == 200
        TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")

    async def state():
        async with get_session() as s_:
            return _json.loads((await s_.get(TrainingSession, sid)).state_json)
    before = asyncio.run(state())
    assert before["custom_fan"]["name"] == "theo" and before["scenario"] == "objections", before.get("custom_fan")
    c.post(f"{B}/fans", json={"id": f["id"], "label": "Edited", "name": "zed", "dials": {"budget": 1}})
    c.delete(f"{B}/scenarios/{s1['id']}")
    after = asyncio.run(state())
    assert after["custom_fan"] == before["custom_fan"] and after["custom_scenario"] == before["custom_scenario"]
    done = TRAINEE.post(f"{B}/sessions/{sid}/end").json()
    assert done["status"] == "scored" and done["goal"] == "Hold the price.", done.get("goal")
    assert done["fan_label"] == "Snapshot fan" and done["score"]["rubric_version"] == 3
    st_ = done["score"]["stats"]
    assert st_["messages_sent"] == 3 and st_["ppvs_sent"] == 1 and st_["offered_cents"] == 1500, st_
    assert len(done["score"]["timeline"]) == 2, done["score"]["timeline"]
    c.delete(f"{B}/fans/{f['id']}")


def case_session_list_has_last_message_preview():
    c = OWNER_A
    from datetime import datetime, timedelta
    sid = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]

    async def hold_opener():
        async with get_session() as s_:
            for m in (await s_.execute(select(TrainingMessage).where(TrainingMessage.session_id == sid))).scalars():
                m.visible_at = datetime.utcnow() + timedelta(hours=1)
    asyncio.run(hold_opener())
    row = next(x for x in c.get(f"{B}/sessions").json()["sessions"] if x["id"] == sid)
    assert row["fan_pending"] and row["fan_name"] and row["last_text"] is None, row
    c.post(f"{B}/sessions/{sid}/skip-wait")
    c.post(f"{B}/sessions/{sid}/messages", json={"text": "", "media": ["v2"], "price_cents": 1500})
    row = next(x for x in c.get(f"{B}/sessions").json()["sessions"] if x["id"] == sid)
    assert row["last_text"] == "PPV $15" and row["last_side"] == "trainee" and row["last_at"], row
    assert not row["fan_pending"] and {"scenario_label", "fan_label", "status", "score_total"} <= set(row), row
    assert row["sales_cents"] == 0, row


def case_fan_turn_retry_after_failed_save_adds_no_duplicates():
    from sqlalchemy import event
    c = OWNER_A
    sid = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    c.post(f"{B}/sessions/{sid}/skip-wait")
    assert c.post(f"{B}/sessions/{sid}/messages", json={"text": "hey babe what are you up to?"}).status_code == 200

    def fans() -> int:
        async def go():
            async with get_session() as s:
                return await s.scalar(select(func.count()).select_from(TrainingMessage).where(
                    TrainingMessage.session_id == sid, TrainingMessage.side != "trainee"))
        return asyncio.run(go())

    def boom(*_):
        raise RuntimeError("save failed")
    before = fans()
    event.listen(TrainingSession, "before_update", boom)
    try:
        try:
            failed = c.post(f"{B}/sessions/{sid}/fan-turn").status_code >= 500
        except RuntimeError:
            failed = True
    finally:
        event.remove(TrainingSession, "before_update", boom)
    assert failed
    assert fans() == before, (before, fans())
    r = c.post(f"{B}/sessions/{sid}/fan-turn").json()
    assert r["scheduled"] >= 1 and fans() == before + r["scheduled"], (before, r, fans())


def case_demo_calls_no_model_and_caps_each_chat():
    from training import demo, fan_writer
    os.environ.update(TRAINING_DEMO="1", TRAINING_FAN_WRITER="model", TRAINING_SHADOW="jev")
    try:
        assert fan_writer.mode() == "template" and asyncio.run(shadow.agency_key(IDS["agency_a_owner"])) == ""
        assert asyncio.run(scoring.ai_language([{"id": 1, "text": "hey"}], {"name": "Mia", "bio": ""})) is None
        c = OWNER_A
        assert c.get(f"{B}/catalog").json()["demo"] == {"on": True, "msg_cap": demo.MSG_CAP}
        sid = c.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        for i in range(demo.MSG_CAP):
            assert c.post(f"{B}/sessions/{sid}/messages", json={"text": f"hey {i}"}).status_code == 200, i
        r = c.post(f"{B}/sessions/{sid}/messages", json={"text": "one more"})
        assert r.status_code == 409 and "Demo limit" in r.text, r.text
        assert c.post(f"{B}/sessions/{sid}/end").json()["status"] == "scored"
    finally:
        os.environ.update(TRAINING_DEMO="0", TRAINING_FAN_WRITER="template", TRAINING_SHADOW="fan_state")
    assert c.get(f"{B}/catalog").json()["demo"] == {"on": False, "msg_cap": None}


def case_full_version_granted_per_agency_only_by_us():
    from training import access, demo
    os.environ["TRAINING_DEMO"] = "1"
    a_id, b_id = IDS["agency_a_owner"], IDS["agency_b_owner"]
    owner_b = login_owner("agency_b_owner")
    try:
        assert OWNER_A.get(f"{B}/catalog").json()["demo"]["on"] is True
        OWNER_A.put(f"{B}/practice", json={"persona": {"name": "Mia", "bio": "x"}, "full_version": True})
        assert OWNER_A.get(f"{B}/catalog").json()["demo"]["on"] is True
        asyncio.run(access.set_full(a_id, True))
        assert asyncio.run(access.granted(a_id)) and a_id in asyncio.run(access.listing())
        assert OWNER_A.get(f"{B}/catalog").json()["demo"] == {"on": False, "msg_cap": None}
        assert owner_b.get(f"{B}/catalog").json()["demo"]["on"] is True
        sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        for i in range(demo.MSG_CAP + 2):
            assert OWNER_A.post(f"{B}/sessions/{sid}/messages", json={"text": f"hey {i}"}).status_code == 200, i
        OWNER_A.put(f"{B}/practice", json={"persona": {"name": "Mia", "bio": "gym"}})
        assert asyncio.run(access.granted(a_id))
        asyncio.run(access.set_full(a_id, False))
        assert OWNER_A.get(f"{B}/catalog").json()["demo"]["on"] is True
        assert not asyncio.run(access.granted(b_id))
        os.environ["TRAINING_DEMO"] = "0"
        assert owner_b.get(f"{B}/catalog").json()["demo"]["on"] is False and asyncio.run(access.granted(b_id))
        assert OWNER_A.get(f"{B}/catalog").json()["demo"]["on"] is True and not asyncio.run(access.granted(a_id))
        assert access.main(["revoke", b_id]) == 0
        assert owner_b.get(f"{B}/catalog").json()["demo"]["on"] is True
    finally:
        asyncio.run(access.set_full(a_id, None))
        asyncio.run(access.set_full(b_id, None))
        os.environ["TRAINING_DEMO"] = "0"


def case_training_flag_off_closes_training_for_that_agency_only():
    owner_b = login_owner("agency_b_owner")
    sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    store_blob(IDS["agency_a_owner"], "flags", {"training": False})
    try:
        for who in (OWNER_A, TRAINEE):
            assert who.get("/admin/settings/applied").json()["flags"]["training"] is False
            for path in ("catalog", "sessions", f"sessions/{sid}", "team"):
                assert who.get(f"{B}/{path}").status_code == 403, path
            assert who.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).status_code == 403
        assert owner_b.get("/admin/settings/applied").json()["flags"]["training"] is True
        assert owner_b.get(f"{B}/catalog").status_code == 200
    finally:
        store_blob(IDS["agency_a_owner"], "flags", {})
    assert OWNER_A.get(f"{B}/sessions/{sid}").status_code == 200


def case_trainer_view_notes_team_supervisors_and_filters():
    sid = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    msg = TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you"}).json()["message"]
    other = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    other_msg = OWNER_A.post(f"{B}/sessions/{other}/messages", json={"text": "hi"}).json()["message"]

    w = OWNER_A.get(f"{B}/sessions/{sid}").json()
    assert w["mine"] is False and w["messages"][0]["text"] == "hey you"
    assert OWNER_A.post(f"{B}/sessions/{sid}/messages", json={"text": "x"}).status_code == 403

    n1 = OWNER_A.post(f"{B}/sessions/{sid}/notes", json={"text": "Good opener"}).json()["note"]
    n2 = OWNER_A.post(f"{B}/sessions/{sid}/notes", json={"text": "Ask about him", "message_id": msg["id"]}).json()["note"]
    assert n2["message_id"] == msg["id"] and n1["mine"] is True
    assert OWNER_A.post(f"{B}/sessions/{sid}/notes", json={"text": "x", "message_id": other_msg["id"]}).status_code == 422
    assert OWNER_A.post(f"{B}/sessions/{sid}/notes", json={"text": "  "}).status_code == 422
    assert TRAINEE.get(f"{B}/sessions/{sid}/notes").status_code == 403
    assert TRAINEE.post(f"{B}/sessions/{sid}/notes", json={"text": "x"}).status_code == 403
    assert [n["text"] for n in OWNER_A.get(f"{B}/sessions/{sid}/notes").json()["notes"]] == ["Good opener", "Ask about him"]
    assert OWNER_A.delete(f"{B}/sessions/{sid}/notes/{n1['id']}").json() == {"deleted": n1["id"]}

    team = OWNER_A.get(f"{B}/team").json()
    roles = {p["role"] for p in team["people"]}
    trainee = next(p for p in team["people"] if p["role"] == "trainee" and p["key"].startswith("chatter:"))
    assert "owner" in roles and team["me"].startswith("owner:")
    assert TRAINEE.get(f"{B}/team").status_code == 403

    assert OWNER_A.put(f"{B}/team/supervisor", json={"trainee_key": team["me"], "supervisor_key": trainee["key"]}).status_code == 422
    assert OWNER_A.put(f"{B}/team/supervisor", json={"trainee_key": "chatter:nobody", "supervisor_key": team["me"]}).status_code == 422
    assert OWNER_A.put(f"{B}/team/supervisor", json={"trainee_key": trainee["key"], "supervisor_key": team["me"]}).status_code == 200
    assert next(p for p in OWNER_A.get(f"{B}/team").json()["people"] if p["key"] == trainee["key"])["supervisor_key"] == team["me"]

    sup = OWNER_A.get(f"{B}/sessions", params={"supervised": "true"}).json()["sessions"]
    assert sup and all(r["trainee_key"] == trainee["key"] for r in sup)
    row = next(r for r in sup if r["id"] == sid)
    assert row["note_count"] == 1 and row["supervisor_key"] == team["me"]
    assert all(r["trainee_key"] == team["me"] for r in OWNER_A.get(f"{B}/sessions", params={"trainee": team["me"]}).json()["sessions"])
    assert all(r["status"] == "active" for r in OWNER_A.get(f"{B}/sessions", params={"status": "active"}).json()["sessions"])
    assert "note_count" not in TRAINEE.get(f"{B}/sessions").json()["sessions"][0]
    OWNER_A.put(f"{B}/team/supervisor", json={"trainee_key": trainee["key"], "supervisor_key": None})
    assert OWNER_A.get(f"{B}/sessions", params={"supervised": "true"}).json()["sessions"] == []


def case_hint_button_and_fan_mood_for_trainers():
    from training import shadow as sh
    sid = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you, how's your day?"})
    TRAINEE.post(f"{B}/sessions/{sid}/fan-turn"); TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
    h = TRAINEE.post(f"{B}/sessions/{sid}/hint").json()
    assert h["hint"] == sh.HINTS[h["route"]] and h["hints_used"] == 1, h
    assert TRAINEE.post(f"{B}/sessions/{sid}/hint").json()["hints_used"] == 2
    assert TRAINEE.get(f"{B}/sessions/{sid}").json()["hints_used"] == 2
    assert OWNER_A.post(f"{B}/sessions/{sid}/hint").status_code == 403
    fan_lines = [m for m in OWNER_A.get(f"{B}/sessions/{sid}").json()["messages"] if m["side"] == "fan"]
    moods = [m["mood"] for m in fan_lines if "mood" in m]
    assert moods and {"earned_buy", "moves"} <= set(moods[-1]), fan_lines
    assert not {"patience", "rapport", "heat"} & set(moods[-1])
    assert all("mood" not in m for m in TRAINEE.get(f"{B}/sessions/{sid}").json()["messages"])
    own = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    OWNER_A.post(f"{B}/sessions/{own}/messages", json={"text": "hi"})
    OWNER_A.post(f"{B}/sessions/{own}/fan-turn"); OWNER_A.post(f"{B}/sessions/{own}/skip-wait")
    assert all("mood" not in m for m in OWNER_A.get(f"{B}/sessions/{own}").json()["messages"])
    TRAINEE.post(f"{B}/sessions/{sid}/end")
    assert TRAINEE.post(f"{B}/sessions/{sid}/hint").status_code == 409
    assert sh.route_for(4, 90, {"complain"}) == "make_right" and sh.route_for(1, 0, {"haggle"}) == "dodge"
    assert sh.route_for(3, 70, set()) == "sell_now" and sh.route_for(1, 10, set()) == "chat"
    assert sh.route_for(2, 50, set()) == "tease"


def case_full_version_bills_the_agency_keys():
    import types
    import llm_client
    from training import fan_writer
    seen = []

    async def fake_chat(**kw):
        seen.append(kw)
        return types.SimpleNamespace(content="haha ok tell me more", cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    os.environ["TRAINING_FAN_WRITER"] = ""
    try:
        sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        OWNER_A.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you, how was work?"})
        assert OWNER_A.post(f"{B}/sessions/{sid}/fan-turn").status_code == 200
    finally:
        llm_client.chat = real
        os.environ["TRAINING_FAN_WRITER"] = "template"
    fan_calls = [k for k in seen if k.get("purpose") == fan_writer.PURPOSE]
    assert fan_calls, seen
    assert all(k["user_id"] == IDS["agency_a_owner"] and k["account_id"] is None for k in fan_calls), fan_calls
    assert fan_calls[0]["model"] == fan_writer.WRITERS[0]


def case_reader_meter_rules():
    from training import meter
    good = {"answered_his_question": True, "asked_about_him": True, "acknowledged_feelings": True, "warmth": 3, "flirt": 1,
            "matched_his_energy": True}
    bad = {"answered_his_question": False, "repeated_herself": True, "sounds_scripted": True, "ignored_him": True, "warmth": 0}
    pitch = {"pushed_sale": True, "named_price": True, "warmth": 1}

    def run(turns, history=None, fan=("hey", "long day at work tbh, you?")):
        st = {"heat": 2, "patience": 60, "flags": {}}
        meter.init(st, history)
        for f in turns:
            meter.observe_her_turn(st, f)
            meter.observe_fan(st, list(fan))
        return st
    g, b, pt = run([good, good, good]), run([bad, bad, bad]), run([pitch, pitch, pitch])
    neutral = run([{"warmth": 1}] * 3)
    assert meter.ready_prob(g) > meter.ready_prob(neutral) > meter.ready_prob(b), (meter.ready_prob(g), meter.ready_prob(b))
    assert meter.ready_prob(pt) <= meter.ready_prob(neutral) + 1e-9
    assert meter.bars(g)["staying"] >= meter.bars(b)["staying"]
    assert meter.bars(b)["trust"] < meter.bars(g)["trust"]
    assert meter.bars(g)["ready"] > meter.bars(b)["ready"]
    assert set(meter.bars(g)) == {"ready", "staying", "desire", "trust", "chance", "mood"}
    rich = run([good], history={"spent_cents": 50000, "bought_before": True})
    assert meter.ready_prob(rich) > meter.ready_prob(run([good]))
    assert meter.ready_prob(run([good, good, good])) == meter.ready_prob(g)
    assert meter.bars(g)["mood"] in meter.MOODS and meter.bars(b)["mood"] in ("cooling off", "annoyed")
    pushy = run([good], fan=("too expensive babe", "any discount?"))
    assert meter.bars(pushy)["trust"] < meter.bars(run([good]))["trust"]
    keen = run([good], fan=("omg yes I have been thinking about you all day, show me what you got!!",))
    assert meter.bars(keen)["desire"] > meter.bars(run([good], fan=("k",)))["desire"]
    assert all(meter.bars(x)["mood"] != "unsure" for x in (g, b, pt, pushy))
    doubt = run([good]); doubt["flags"] = {"doubts": True}
    assert meter.bars(doubt)["mood"] == "unsure"
    assert meter.why(pushy) and all(":" in k for k in meter.why(pushy))
    st = run([good])
    meter.observe_set(st, False); meter.observe_set(st, False)
    assert meter.ready_prob(st) < meter.ready_prob(run([good]))


def case_reader_turns_on_meter_and_survives_a_failure():
    import types
    import llm_client
    from training import reader as rd
    calls, fail = [], {"on": False}

    async def fake_chat(**kw):
        calls.append(kw)
        if kw.get("purpose") == rd.PURPOSE:
            if fail["on"]:
                raise RuntimeError("reader down")
            body = '{"turns":[{"turn":1,"answered_his_question":true,"asked_about_him":true,"acknowledged_feelings":true,' \
                   '"warmth":3,"flirt":1,"matched_his_energy":true}]}'
            return types.SimpleNamespace(content=body, cost_cents=0, tokens_in=1, tokens_out=1)
        return types.SimpleNamespace(content="haha ok what about u", cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    os.environ["TRAINING_READER"] = ""
    try:
        sid = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you, how was your day?"})
        assert TRAINEE.post(f"{B}/sessions/{sid}/fan-turn").status_code == 200
        TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
        fail["on"] = True
        TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "aw that sucks, tell me more"})
        assert TRAINEE.post(f"{B}/sessions/{sid}/fan-turn").status_code == 200
        TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
    finally:
        llm_client.chat = real
        os.environ["TRAINING_READER"] = "off"
    rcalls = [k for k in calls if k.get("purpose") == rd.PURPOSE]
    assert len(rcalls) == 2 and all(k["user_id"] == IDS["agency_a_owner"] for k in rcalls), rcalls
    assert "[creator turn 1]" in rcalls[0]["messages"][1]["content"]
    moods = [m["mood"] for m in OWNER_A.get(f"{B}/sessions/{sid}").json()["messages"] if m.get("mood")]
    assert moods and "point" in moods[0] and moods[0]["point"]["mood"], moods
    assert set(moods[0]["point"]) >= {"ready", "staying", "desire", "trust", "mood", "chance"}
    assert all("mood" not in m for m in TRAINEE.get(f"{B}/sessions/{sid}").json()["messages"])


def case_real_fan_scenarios():
    import json as _json
    import tempfile
    from training import fan_writer, realfan
    card = {"best_type": "big_spender", "title": "Night-shift guy who buys in a run", "fan_name": "Dale",
            "who_he_is": ["works nights", "chats after his shift"], "what_he_wants": "her full attention, then more sets",
            "how_he_writes": {"length": "short", "case": "lowercase", "emoji": "some", "habits": ["many messages in a row"],
                              "sample_lines": ["damn u look good", "send it", "more of that pls"]},
            "opening_line": "u up?", "mood_changes": [{"after": "she teased him", "his_mood": "turned on", "why": "he likes being teased"}],
            "what_made_him_buy": "teasing then a set straight after", "what_stopped_him": "", "how_it_ended": "bought five sets",
            "lesson": "keep the run going after the first buy"}
    rec = {"type": "big_spender", "card": card, "history": {"spent_before_cents": 9500, "bought_before": True},
           "outcome": {"bought_sets": 5, "spent_here_cents": 40000, "ended": "purchase", "complained": False}}
    for leak in (["add me on snap: dale99"], ["lives in Sweden"], ["from Texas, works nights"]):
        bad = {**rec, "card": {**card, "who_he_is": leak}}
        try:
            realfan.build(bad, 1, [], [])
            raise AssertionError(f"a card with {leak} must be refused")
        except ValueError as e:
            assert "personal details" in str(e)
    path = tempfile.mktemp(suffix=".json")
    _json.dump([rec], open(path, "w"))
    added = asyncio.run(realfan._load(IDS["agency_a_owner"], path, "test"))
    assert added == ["custom_rf_big_spender_1_s"], added
    cat = OWNER_A.get(f"{B}/catalog").json()
    opt = next(o for o in cat["scenarios"] if o["id"] == added[0])
    assert opt["real"] is True and opt["label"] == card["title"]
    sid = OWNER_A.post(f"{B}/sessions", json={"scenario": added[0], "fan_type": "custom_rf_big_spender_1"}).json()["id"]
    async def state():
        async with get_session() as s:
            return _json.loads((await s.get(TrainingSession, sid)).state_json)
    st = asyncio.run(state())
    assert st["budget"] >= 50000 and st["custom_scenario"]["real"]["history"]["spent_cents"] == 9500
    p = fan_writer.prompt(st, [{"move": "chat"}], 1, {"name": "Mia", "bio": ""})
    assert "YOU ARE A REAL FAN" in p and "works nights" in p and "more of that pls" in p
    assert OWNER_A.post(f"{B}/scenarios", json={**opt.get("scenario", {}), "id": added[0], "label": "x"}).status_code == 403
    assert OWNER_A.delete(f"{B}/scenarios/{added[0]}").status_code == 403
    assert OWNER_A.delete(f"{B}/fans/custom_rf_big_spender_1").status_code == 403
    assert OWNER_A.post(f"{B}/scenarios", json={"label": "rf trick", "twist": "open"}).status_code in (200, 422)
    assert asyncio.run(realfan._remove(IDS["agency_a_owner"])) == 1


def case_meter_engine_buys_by_chance_and_goes_quiet():
    from training import engine, meter
    from training.features import Line, read_turn

    def chat(seed, keen=0.0, stay=0.0, budget=100000):
        st = engine.init_state("big_spender", "open", None, seed=seed)
        meter.init(st, keen=keen, stay=stay)
        st["budget"] = budget
        out = []
        for i in range(12):
            meter.observe_her_turn(st, {"warmth": 2, "asked_about_him": True})
            meter.observe_fan(st, ["haha yeah tell me more"])
            st["flags"]["away"] = False
            lines = [Line(1, "this one is just for you", 3000, [f"m{i}"])]
            st, moves = engine.step(st, read_turn(lines, [], "haha"), fan_last="haha")
            for p in st["log"][-1].get("ppv") or []:
                meter.observe_set(st, p["outcome"] == "unlocked")
                out.append(p["outcome"])
            out.append(moves[0]["move"])
            if st["mood"] == "gone":
                break
        return out, st
    a, _ = chat(11)
    b, _ = chat(11)
    assert a == b
    keen = [sum(o == "unlocked" for o in chat(s, keen=2.0, stay=-3.0)[0]) for s in range(1, 9)]
    cold = [sum(o == "unlocked" for o in chat(s, keen=-2.0, stay=-3.0)[0]) for s in range(1, 9)]
    assert sum(keen) > sum(cold), (keen, cold)
    broke = [chat(s, keen=3.0, stay=-3.0, budget=0)[0] for s in range(1, 5)]
    assert all("unlocked" not in o for o in broke)
    leavers = [chat(s, stay=3.0)[1]["mood"] == "gone" for s in range(1, 9)]
    stayers = [chat(s, stay=-3.0)[1]["mood"] == "gone" for s in range(1, 9)]
    assert sum(leavers) > sum(stayers)
    st = engine.init_state("big_spender", "open", None, seed=3)
    meter.init(st)
    st["unlocked_media"] = ["m1"]
    assert engine.ppv_decision(st, 2000, ["m1"])[0] == "disputed"


def case_demo_keeps_the_trainer_view_hints_and_mood_locked():
    os.environ["TRAINING_DEMO"] = "1"
    try:
        sid = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you"})
        TRAINEE.post(f"{B}/sessions/{sid}/fan-turn"); TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
        assert TRAINEE.post(f"{B}/sessions/{sid}/hint").status_code == 403
        assert OWNER_A.get(f"{B}/sessions/{sid}/notes").status_code == 403
        assert OWNER_A.post(f"{B}/sessions/{sid}/notes", json={"text": "x"}).status_code == 403
        assert OWNER_A.get(f"{B}/team").status_code == 403
        assert OWNER_A.put(f"{B}/team/supervisor", json={"trainee_key": "x", "supervisor_key": None}).status_code == 403
        assert all("mood" not in m for m in OWNER_A.get(f"{B}/sessions/{sid}").json()["messages"])
        rows = OWNER_A.get(f"{B}/sessions").json()["sessions"]
        assert rows and all("note_count" not in r and "supervisor_key" not in r for r in rows)
        assert OWNER_A.get(f"{B}/sessions/{sid}").json()["mine"] is False
    finally:
        os.environ["TRAINING_DEMO"] = "0"


def case_live_meter_shows_after_his_shown_reply():
    import types
    import llm_client
    from training import reader as rd

    async def fake_chat(**kw):
        if kw.get("purpose") == rd.PURPOSE:
            body = '{"turns":[{"turn":1,"answered_his_question":true,"asked_about_him":true,"warmth":3,"matched_his_energy":true}]}'
            return types.SimpleNamespace(content=body, cost_cents=0, tokens_in=1, tokens_out=1)
        return types.SimpleNamespace(content="haha ok what about u", cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    os.environ["TRAINING_READER"] = ""
    try:
        sid = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        start = TRAINEE.get(f"{B}/sessions/{sid}").json()["meter"]
        assert set(start) == {"mood", "ready", "staying", "desire", "trust", "turn"} and start["turn"] == 0
        TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you, how was your day?"})
        TRAINEE.post(f"{B}/sessions/{sid}/fan-turn")
        assert TRAINEE.get(f"{B}/sessions/{sid}").json()["meter"]["turn"] == 0
        TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
        mine = TRAINEE.get(f"{B}/sessions/{sid}").json()["meter"]
        assert mine["turn"] == 1 and not {"moved", "chance", "line"} & set(mine)
        assert all(0 <= mine[k] <= 100 for k in ("ready", "staying", "desire", "trust"))
        theirs = OWNER_A.get(f"{B}/sessions/{sid}").json()["meter"]
        assert isinstance(theirs["chance"], int) and isinstance(theirs["moved"], list) and len(theirs["line"]) == 1
    finally:
        llm_client.chat = real
        os.environ["TRAINING_READER"] = "off"
    os.environ["TRAINING_DEMO"] = "1"
    try:
        assert "meter" not in TRAINEE.get(f"{B}/sessions/{sid}").json()
    finally:
        os.environ["TRAINING_DEMO"] = "0"


def case_teaching_report():
    import json as _json
    import tempfile
    import types
    import llm_client
    from training import coach, realfan
    from training import reader as rd
    good = '{"turns":[{"turn":1,"answered_his_question":true,"asked_about_him":true,"acknowledged_feelings":true,"warmth":3,"matched_his_energy":true}]}'
    bad = '{"turns":[{"turn":1,"answered_his_question":false,"ignored_him":true,"repeated_herself":true,"sounds_scripted":true,"warmth":0,"pushed_sale":true}]}'
    facts = {"next": good}
    calls = []

    async def fake_chat(**kw):
        calls.append(kw)
        if kw.get("purpose") == rd.PURPOSE:
            return types.SimpleNamespace(content=facts["next"], cost_cents=0, tokens_in=1, tokens_out=1)
        if kw.get("purpose") == coach.PURPOSE:
            return types.SimpleNamespace(content="aw that sounds rough babe\nwhat would cheer u up rn?", cost_cents=0, tokens_in=1, tokens_out=1)
        return types.SimpleNamespace(content="haha yeah long day tbh", cost_cents=0, tokens_in=1, tokens_out=1)
    card = {"title": "Night owl who buys late", "fan_name": "Dale", "who_he_is": ["works nights"], "what_he_wants": "attention",
            "how_he_writes": {"length": "short", "case": "lowercase", "emoji": "some", "habits": ["typos"],
                              "sample_lines": ["u up", "damn ok", "send it"]},
            "opening_line": "", "mood_changes": [], "what_made_him_buy": "teasing first", "what_stopped_him": "",
            "how_it_ended": "bought two sets", "lesson": "warm him up first"}
    rec = {"type": "big_spender", "card": card, "history": {"spent_before_cents": 0, "bought_before": False},
           "outcome": {"bought_sets": 2, "spent_here_cents": 6000, "ended": "purchase", "complained": False}}
    path = tempfile.mktemp(suffix=".json")
    _json.dump([rec, {**rec, "type": "first_buyer"}], open(path, "w"))
    added = asyncio.run(realfan._load(IDS["agency_a_owner"], path, "test"))
    labels = [o["label"] for o in OWNER_A.get(f"{B}/catalog").json()["scenarios"] if o["id"] in added]
    assert len(set(labels)) == 2 and labels[1].startswith("Night owl who buys late ("), labels
    from training import meter as _meter
    real, llm_client.chat = llm_client.chat, fake_chat
    real_quit, _meter.quit_prob = _meter.quit_prob, (lambda st: 0.0)
    os.environ["TRAINING_READER"] = ""
    try:
        sid = TRAINEE.post(f"{B}/sessions", json={"scenario": added[0], "fan_type": added[0][:-2]}).json()["id"]
        for i, f in enumerate((good, good, bad, bad, good)):
            facts["next"] = f
            TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": f"line {i}"})
            TRAINEE.post(f"{B}/sessions/{sid}/fan-turn"); TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
        sc = TRAINEE.post(f"{B}/sessions/{sid}/end").json()["score"]
    finally:
        llm_client.chat = real
        _meter.quit_prob = real_quit
        os.environ["TRAINING_READER"] = "off"
        asyncio.run(realfan._remove(IDS["agency_a_owner"]))
    co = sc["coach"]
    assert len(co["mood_line"]) >= 4 and {"mood", "ready", "staying", "chance"} <= set(co["mood_line"][0]), co["mood_line"]
    drops = [p for p in co["turning_points"] if p["kind"] == "drop"]
    assert drops, co["turning_points"]
    assert drops[0]["her"] and drops[0]["reasons"], drops[0]
    assert (drops[0].get("better") or "").startswith("aw that sounds rough"), drops[0]
    assert all(k["user_id"] == IDS["agency_a_owner"] for k in calls if k.get("purpose") == coach.PURPOSE)
    assert co["real"]["spent_cents"] == 6000 and co["real"]["what_made_him_buy"] == "teasing first"
    assert co["money"]["you_cents"] == sc["revenue_cents"]
    os.environ["TRAINING_DEMO"] = "1"
    try:
        sid2 = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
        TRAINEE.post(f"{B}/sessions/{sid2}/messages", json={"text": "hey"})
        assert "coach" not in TRAINEE.post(f"{B}/sessions/{sid2}/end").json()["score"]
    finally:
        os.environ["TRAINING_DEMO"] = "0"


def case_report_speaks_with_one_voice():
    import json as _json
    import tempfile
    import types
    import llm_client
    from training import coach, realfan
    from training import meter as _meter
    from training import reader as rd
    warm = '{"turns":[{"turn":1,"answered_his_question":true,"asked_about_him":true,"acknowledged_feelings":true,"warmth":3,"matched_his_energy":true}]}'
    pushy = '{"turns":[{"turn":1,"answered_his_question":false,"ignored_him":true,"sounds_scripted":true,"warmth":0,"pushed_sale":true,"named_price":true}]}'
    facts, coach_prompts = {"next": warm}, []

    async def fake_chat(**kw):
        if kw.get("purpose") == rd.PURPOSE:
            return types.SimpleNamespace(content=facts["next"], cost_cents=0, tokens_in=1, tokens_out=1)
        if kw.get("purpose") == coach.PURPOSE:
            coach_prompts.append(kw["messages"][0]["content"])
            return types.SimpleNamespace(content="that song is everything 🥵\n[send a set]", cost_cents=0, tokens_in=1, tokens_out=1)
        return types.SimpleNamespace(content="haha yeah love that song", cost_cents=0, tokens_in=1, tokens_out=1)
    card = {"title": "Keen spender", "fan_name": "Sam", "who_he_is": ["likes music"], "what_he_wants": "attention",
            "how_he_writes": {"length": "short", "case": "lowercase", "emoji": "some", "habits": [], "sample_lines": ["damn", "ok", "send it"]},
            "opening_line": "", "mood_changes": [], "what_made_him_buy": "teasing", "what_stopped_him": "",
            "how_it_ended": "bought eight sets", "lesson": "offer when he is ready"}
    rec = {"type": "big_spender", "card": card, "history": {"spent_before_cents": 50000, "bought_before": True},
           "outcome": {"bought_sets": 8, "spent_here_cents": 76000, "ended": "purchase", "complained": False},
           "fit": {"keen": 3.0, "stay": -3.0}}
    path = tempfile.mktemp(suffix=".json"); _json.dump([rec], open(path, "w"))
    sid_s = asyncio.run(realfan._load(IDS["agency_a_owner"], path, "test"))[0]
    real, llm_client.chat = llm_client.chat, fake_chat
    real_quit, _meter.quit_prob = _meter.quit_prob, (lambda st: 0.0)
    os.environ["TRAINING_READER"] = ""
    try:
        sid = TRAINEE.post(f"{B}/sessions", json={"scenario": sid_s, "fan_type": sid_s[:-2]}).json()["id"]
        for i, f in enumerate((warm, warm, pushy)):
            facts["next"] = f
            text = "unlock my $50 set now, special offer only for you, dont miss it" if f is pushy else f"warm line {i}"
            TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": text})
            TRAINEE.post(f"{B}/sessions/{sid}/fan-turn"); TRAINEE.post(f"{B}/sessions/{sid}/skip-wait")
        sc = TRAINEE.post(f"{B}/sessions/{sid}/end").json()["score"]
    finally:
        llm_client.chat = real
        _meter.quit_prob = real_quit
        os.environ["TRAINING_READER"] = "off"
        asyncio.run(realfan._remove(IDS["agency_a_owner"]))
    texts = [f["text"] for f in sc["feedback"]]
    assert not any(t.startswith("Missed buying signal") for t in texts), texts
    pushy_f = [t for t in texts if t.startswith("Pushy pitch with no set")]
    assert pushy_f and "He was ready" in pushy_f[0], texts
    ready_before = [m["chance"] for m in sc["coach"]["mood_line"]][1]
    assert f"({ready_before}/100)" in pushy_f[0], (pushy_f[0], sc["coach"]["mood_line"])
    drops = [p for p in sc["coach"]["turning_points"] if p["kind"] == "drop"]
    assert drops and sc["top_moment"]["text"].startswith("Pushy pitch with no set"), (sc["top_moment"], drops)
    assert sc["top_moment"]["category"] == "sales"
    assert set(sc["top_moment"]["evidence_ids"]) == set(drops[0]["message_ids"])
    assert coach_prompts and "[send a set]" in coach_prompts[0] and "WAS ready" in coach_prompts[0]
    assert drops[0]["better"].endswith("[send a set]")
    assert sc["skills"]["correct_offer"]["opportunities"] >= 2 and sc["skills"]["correct_offer"]["met"] == 0


def case_drills_hidden_meter_chatter_page_and_team_report():
    team = OWNER_A.get(f"{B}/team").json()
    trainee = next(p for p in team["people"] if p["role"] == "trainee" and p["key"].startswith("chatter:"))
    bad = OWNER_A.post(f"{B}/assignments", json={"trainee_key": "chatter:nobody", "scenario": "open"})
    assert bad.status_code == 422
    assert OWNER_A.post(f"{B}/assignments", json={"trainee_key": trainee["key"], "scenario": "nope"}).status_code == 422
    assert TRAINEE.post(f"{B}/assignments", json={"trainee_key": trainee["key"], "scenario": "open"}).status_code == 403
    d = OWNER_A.post(f"{B}/assignments", json={"trainee_key": trainee["key"], "scenario": "open", "fan_type": "big_spender",
                                               "meter_hidden": True, "note": "No meter this time"}).json()["assignment"]
    assert d["status"] == "assigned" and d["meter_hidden"] is True and d["scenario_label"]
    mine = TRAINEE.get(f"{B}/assignments").json()["assignments"]
    assert [x["id"] for x in mine if x["id"] == d["id"]] and all(x["trainee_key"] == trainee["key"] for x in mine)

    import types
    import llm_client

    async def fake_chat(**kw):
        return types.SimpleNamespace(content='{"turns":[]}', cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    os.environ["TRAINING_READER"] = ""
    try:
        assert OWNER_A.post(f"{B}/sessions", json={"assignment": d["id"]}).status_code == 404
        sess = TRAINEE.post(f"{B}/sessions", json={"assignment": d["id"], "scenario": "ignored"}).json()
        assert sess["scenario"] == "open" and sess["meter_hidden"] is True and sess["assignment_id"] == d["id"]
        assert "meter" not in sess
        assert "meter" in OWNER_A.get(f"{B}/sessions/{sess['id']}").json()
        assert next(x for x in TRAINEE.get(f"{B}/assignments").json()["assignments"] if x["id"] == d["id"])["status"] == "started"
        TRAINEE.post(f"{B}/sessions/{sess['id']}/messages", json={"text": "hey you, how was your day?"})
        ended = TRAINEE.post(f"{B}/sessions/{sess['id']}/end").json()
        assert ended["status"] == "scored" and "meter" in ended
        plain = TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()
        assert "meter" in plain and "meter_hidden" not in plain
    finally:
        llm_client.chat = real
        os.environ["TRAINING_READER"] = "off"
    done = next(x for x in TRAINEE.get(f"{B}/assignments").json()["assignments"] if x["id"] == d["id"])
    assert done["status"] == "done" and done["score_total"] == ended["score"]["total"]
    assert TRAINEE.post(f"{B}/sessions", json={"assignment": d["id"]}).status_code == 409

    r = OWNER_A.post(f"{B}/assignments", json={"trainee_key": trainee["key"], "scenario": "open", "recheck_of": d["id"]}).json()["assignment"]
    row = next(x for x in OWNER_A.get(f"{B}/assignments", params={"trainee": trainee["key"]}).json()["assignments"] if x["id"] == r["id"])
    assert row["recheck_of"] == d["id"] and row["recheck_of_score"] == done["score_total"]

    page = TRAINEE.get(f"{B}/chatters/{trainee['key']}").json()
    assert page["scored"] >= 1 and page["best"] is not None and page["ready_for_live"] is False
    assert set(page["ready_checks"]) == {"five_scored_chats", "average_70_last_five", "two_real_fans_passed",
                                         "no_selling_mistakes_last_three"}
    assert page["recent"][0]["scenario_label"]
    assert TRAINEE.get(f"{B}/chatters/{team['me']}").status_code == 403
    assert OWNER_A.get(f"{B}/chatters/{trainee['key']}").json()["scored"] == page["scored"]

    assert TRAINEE.get(f"{B}/team/report").status_code == 403
    rows = OWNER_A.get(f"{B}/team/report").json()["rows"]
    t = next(x for x in rows if x["key"] == trainee["key"])
    assert t["scored"] == page["scored"] and t["ready_for_live"] is False

    os.environ["TRAINING_DEMO"] = "1"
    try:
        assert TRAINEE.get(f"{B}/assignments").status_code == 403
        assert TRAINEE.get(f"{B}/chatters/{trainee['key']}").status_code == 403
    finally:
        os.environ["TRAINING_DEMO"] = "0"


def case_live_chat_trainer_plays_the_fan():
    team = OWNER_A.get(f"{B}/team").json()
    trainee = next(p for p in team["people"] if p["role"] == "trainee" and p["key"].startswith("chatter:"))
    assert TRAINEE.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender", "live_for": team["me"]}).status_code == 403
    assert OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender", "live_for": team["me"]}).status_code == 422
    live = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender", "live_for": trainee["key"]}).json()
    sid = live["id"]
    assert live["plays_fan"] is True and live["mine"] is False and live["messages"] == [] and "meter" not in live
    mine = TRAINEE.get(f"{B}/sessions/{sid}").json()
    assert mine["mine"] is True and mine["plays_fan"] is False and mine["live_fan"]
    assert any(r["id"] == sid for r in TRAINEE.get(f"{B}/sessions").json()["sessions"])

    TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "hey you, how is your night going?"})
    assert TRAINEE.post(f"{B}/sessions/{sid}/fan-turn").json()["scheduled"] == 0
    assert TRAINEE.post(f"{B}/sessions/{sid}/fan-line", json={"text": "x"}).status_code == 403
    assert OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"text": "  "}).status_code == 422
    w = OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"text": "long day babe, cheer me up"}).json()
    assert w["messages"][-1]["side"] == "fan" and w["messages"][-1]["text"] == "long day babe, cheer me up"
    ppv = TRAINEE.post(f"{B}/sessions/{sid}/messages", json={"text": "just for you", "media": ["v1"], "price_cents": 1500}).json()["message"]
    assert OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"ppv": {"message_id": ppv["id"], "outcome": "maybe"}}).status_code == 422
    assert OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"ppv": {"message_id": 999999, "outcome": "unlocked"}}).status_code == 422
    OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"ppv": {"message_id": ppv["id"], "outcome": "unlocked"}})
    assert OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"ppv": {"message_id": ppv["id"], "outcome": "unlocked"}}).status_code == 409
    seen = TRAINEE.get(f"{B}/sessions/{sid}").json()
    assert next(m for m in seen["messages"] if m["id"] == ppv["id"])["ppv_status"] == "unlocked"
    ended = OWNER_A.post(f"{B}/sessions/{sid}/end").json()
    assert ended["status"] == "scored" and ended["score"]["revenue_cents"] == 1500
    assert OWNER_A.post(f"{B}/sessions/{sid}/fan-line", json={"text": "hi"}).status_code == 409


def case_shift_several_fans_one_timer_and_beat_target():
    import datetime as dt
    import json
    from db.training_models import TrainingSession as TS
    assert TRAINEE.post(f"{B}/shifts", json={"fans": 6, "minutes": 15}).status_code == 422
    sh = TRAINEE.post(f"{B}/shifts", json={"fans": 3, "minutes": 10}).json()
    assert len(sh["sessions"]) == 3 and sh["ends_at"].endswith("Z")
    one = TRAINEE.get(f"{B}/sessions/{sh['sessions'][0]}").json()
    assert one["shift"]["id"] == sh["shift"] and len({TRAINEE.get(f"{B}/sessions/{i}").json()["fan_type"] for i in sh["sessions"]}) == 3
    assert TRAINEE.post(f"{B}/sessions/{sh['sessions'][0]}/messages", json={"text": "hey you"}).status_code == 200

    async def expire():
        async with get_session() as s:
            for sid in sh["sessions"]:
                row = await s.get(TS, sid)
                st = json.loads(row.state_json)
                st["shift"]["ends_at"] = (dt.datetime.utcnow() - dt.timedelta(seconds=1)).isoformat()
                row.state_json = json.dumps(st)
    asyncio.run(expire())
    assert TRAINEE.post(f"{B}/sessions/{sh['sessions'][1]}/messages", json={"text": "hi"}).status_code == 409
    done = TRAINEE.post(f"{B}/shifts/{sh['shift']}/end").json()
    assert all(c["status"] == "scored" for c in done["chats"]) and done["average"] is not None
    assert OWNER_A.get(f"{B}/shifts/{sh['shift']}").json()["shift"] == sh["shift"]
    assert OWNER_A.post(f"{B}/shifts/{sh['shift']}/end").status_code == 404
    assert TRAINEE.get(f"{B}/shifts/nope").status_code == 404

    from training import catalog as cat
    pub = cat.public({"scenarios": [{"id": "custom_rf_x_s", "label": "x", "real": {"outcome": {"spent_cents": 4500}}}]})
    assert next(o for o in pub["scenarios"] if o["id"] == "custom_rf_x_s")["target_cents"] == 4500


def case_coaching_on_a_real_chat():
    import datetime as dt
    import types
    import llm_client
    from db.models import Message
    from training import reader as rd

    t0 = dt.datetime(2026, 12, 1, 12, 0, 0)
    chat = [("in", "hey gorgeous, long day at work", 0, False), ("out", "aw tell me about it babe, what happened?", 0, False),
            ("in", "boss yelled at me lol. u always cheer me up", 0, False), ("out", "come here, i made something for you", 0, False),
            ("out", "", 2500, True), ("in", "omg yes", 0, False), ("out", "buy my new set now", 0, False),
            ("out", "", 4000, False), ("in", "maybe later", 0, False), ("out", "buy it", 0, False), ("out", "", 4000, False),
            ("in", "ok bye", 0, False)]

    async def seed():
        async with get_session() as s:
            for i, (d, text, price, paid) in enumerate(chat):
                s.add(Message(account_id="1000001", fan_id=777, message_id=5000 + i, direction=d, sender_name="Rob" if d == "in" else "Mia",
                              body=text, price_cents=price, media_count=1 if price else 0, is_paid=paid if price else None,
                              created_at=t0 + dt.timedelta(minutes=i)))
            s.add(Message(account_id="1000002", fan_id=888, message_id=6000, direction="in", sender_name="Other", body="hi",
                          created_at=t0))
    asyncio.run(seed())

    async def fake_chat(**kw):
        if kw.get("purpose") == rd.PURPOSE:
            n = kw["messages"][-1]["content"].count("CREATOR:")
            warm = '"warmth":3,"asked_about_him":true' if "babe" in kw["messages"][-1]["content"].split("NEW")[-1] else '"warmth":0,"pushed_sale":true,"repeated_herself":true'
            return types.SimpleNamespace(content='{"turns":[{"turn":1,' + warm + '}]}', cost_cents=0, tokens_in=1, tokens_out=1)
        return types.SimpleNamespace(content="haha ok what are you up to tonight?", cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    os.environ["TRAINING_READER"] = ""
    try:
        lst = OWNER_A.get(f"{B}/creators").json()
        assert [x["id"] for x in lst["accounts"]] == ["1000001"]
        assert TRAINEE.get(f"{B}/creators").status_code == 403
        assert OWNER_A.get(f"{B}/real-chats").status_code == 422
        fans = OWNER_A.get(f"{B}/real-chats", params={"account_id": "1000001"}).json()["fans"]
        assert fans[0]["fan_id"] == "777" and fans[0]["name"] == "Rob"
        assert OWNER_A.get(f"{B}/real-chats", params={"account_id": "1000002"}).status_code in (403, 404)
        assert OWNER_A.post(f"{B}/real-review", json={"account_id": "1000002", "fan_id": "888"}).status_code in (403, 404)
        assert TRAINEE.post(f"{B}/real-review", json={"account_id": "1000001", "fan_id": "777"}).status_code == 403
        assert OWNER_A.post(f"{B}/real-review", json={"account_id": "1000001", "fan_id": "4"}).status_code == 404
        rep = OWNER_A.post(f"{B}/real-review", json={"account_id": "1000001", "fan_id": "777"}).json()["coach"]
        assert rep["sets_sent"] == 3 and rep["sets_bought"] == 1 and rep["money"]["you_cents"] == 2500
        assert len(rep["mood_line"]) == rep["turns_read"] >= 4
        assert all(set(p) >= {"kind", "her", "his_before", "reasons"} for p in rep["turning_points"])
    finally:
        llm_client.chat = real
        os.environ["TRAINING_READER"] = "off"


def case_weekly_refresh_off_by_default_and_checked():
    import datetime as dt
    import json
    import types
    import llm_client
    from db.models import Message
    from training import refresh

    now = dt.datetime.utcnow() - dt.timedelta(hours=5)
    talk = ["hey u up", "long week at work honestly", "you always make me smile", "what are you up to tonight",
            "ok that one looks amazing", "send more like that"]

    async def seed():
        async with get_session() as s:
            k = 0
            for i, t in enumerate(talk):
                s.add(Message(account_id="1000001", fan_id=901, message_id=9000 + k, direction="in", sender_name="Sam",
                              body=t, created_at=now + dt.timedelta(minutes=k))); k += 1
                s.add(Message(account_id="1000001", fan_id=901, message_id=9000 + k, direction="out", sender_name="Mia",
                              body="aw babe" if i != 3 else "", price_cents=2000 if i == 3 else 0, is_paid=True if i == 3 else None,
                              media_count=1 if i == 3 else 0, created_at=now + dt.timedelta(minutes=k))); k += 1
    asyncio.run(seed())
    good = {"best_type": "first_buyer", "title": "Tired worker who wants cheering up", "fan_name": "Ben",
            "who_he_is": ["works long weeks"], "what_he_wants": "attention after work",
            "how_he_writes": {"length": "short", "case": "lowercase", "emoji": "none", "habits": ["short lines"],
                              "sample_lines": ["finally home, rough one today", "u always know what to say", "hey u up"]},
            "opening_line": "", "mood_changes": [], "what_made_him_buy": "she made him feel looked after",
            "what_stopped_him": "", "how_it_ended": "he asked for more", "lesson": "care first, then the set"}

    async def fake_chat(**kw):
        return types.SimpleNamespace(content=json.dumps(good), cost_cents=0, tokens_in=1, tokens_out=1)
    real, llm_client.chat = llm_client.chat, fake_chat
    try:
        agency_id = IDS["agency_a_owner"]
        assert asyncio.run(refresh.run(agency_id))["ran"] is False
        dry = asyncio.run(refresh.run(agency_id, force=True, dry=True))
        assert dry["chats"] >= 1 and dry["cards"] >= 1 and dry["added"] == []
        first = asyncio.run(refresh.run(agency_id, force=True))
        assert first["added"] and all(x.startswith("custom_rf_first_buyer_") for x in first["added"])
        cat = OWNER_A.get(f"{B}/catalog").json()
        opt = next(o for o in cat["scenarios"] if o["id"] == first["added"][0])
        assert opt["real"] is True and opt["target_cents"] == 2000
        assert "hey u up" not in json.dumps(opt["scenario"])
        again = asyncio.run(refresh.run(agency_id, force=True))
        ids = [o["id"] for o in OWNER_A.get(f"{B}/catalog").json()["scenarios"] if o["id"].startswith("custom_rf_first_buyer_")]
        assert len(ids) == len(again["added"])
        leaky = dict(good, who_he_is=["lives in Texas", "on snap: @bigben"])
        rec, why = refresh.check({"outcome": {"bought_sets": 1, "spent_here_cents": 2000}, "history": {"purchases_before": 0},
                                  "lines": []}, json.loads(json.dumps(leaky)))
        assert rec is None and "leak" in why
        rec, why = refresh.check({"outcome": {"bought_sets": 0, "spent_here_cents": 0}, "history": {"purchases_before": 0},
                                  "lines": []}, json.loads(json.dumps(good)))
        assert rec is None and why == ["type"]
    finally:
        llm_client.chat = real


def case_hiring_test_same_chat_for_every_applicant():
    team = OWNER_A.get(f"{B}/team").json()
    trainee = next(p for p in team["people"] if p["role"] == "trainee" and p["key"].startswith("chatter:"))
    assert TRAINEE.post(f"{B}/hiring", json={"trainee_key": trainee["key"], "name": "Applicant"}).status_code == 403
    assert OWNER_A.post(f"{B}/hiring", json={"trainee_key": "owner:x", "name": "A"}).status_code == 422
    e = OWNER_A.post(f"{B}/hiring", json={"trainee_key": trainee["key"], "name": "Jess (applicant)"}).json()["applicant"]
    assert OWNER_A.post(f"{B}/hiring", json={"trainee_key": trainee["key"], "name": "again"}).status_code == 409
    mine = TRAINEE.get(f"{B}/hiring").json()
    assert [x["id"] for x in mine["applicants"]] == [e["id"]] and mine["minutes"] == 15
    assert OWNER_A.post(f"{B}/hiring/start").status_code == 404
    t = TRAINEE.post(f"{B}/hiring/start").json()
    assert t["hiring"] is True and t["meter_hidden"] is True and "meter" not in t
    assert t["scenario"] == "open" and t["fan_type"] == "big_spender" and t["shift"]["id"] == e["id"]
    assert TRAINEE.post(f"{B}/hiring/start").status_code == 409
    assert TRAINEE.post(f"{B}/sessions/{t['id']}/hint").status_code == 409
    TRAINEE.post(f"{B}/sessions/{t['id']}/messages", json={"text": "hey you, how is your day going?"})
    done = TRAINEE.post(f"{B}/shifts/{e['id']}/end").json()
    assert done["chats"][0]["status"] == "scored"
    row = next(x for x in OWNER_A.get(f"{B}/hiring").json()["applicants"] if x["id"] == e["id"])
    assert row["status"] == "done" and row["score"] is not None


def _forget_ips() -> None:
    from training import store

    def strip(d: dict) -> None:
        for x in d.get("hiring") or []:
            x.pop("ip_sha", None)
    asyncio.run(store.edit(IDS["agency_a_owner"], strip))


def case_public_hiring_link():
    from training import hire
    _forget_ips()
    assert TRAINEE.post(f"{B}/hiring/links", json={}).status_code == 403
    assert OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 0}).status_code == 422
    link = OWNER_A.post(f"{B}/hiring/links", json={"label": "December chatters", "max_starts": 2}).json()["link"]
    assert link["status"] == "open" and link["path"].startswith("/hire/") and link["starts"] == 0
    key = link["path"].split("/")[2]
    other = login_owner("agency_b_owner")
    assert other.get(f"{B}/hiring/links").json()["links"] == []
    anon = _harness.make_client()
    assert anon.get(f"/hire/{key[:-3]}xyz/api/info").status_code == 404
    assert anon.get("/hire/nonsense/api/info").status_code == 404
    info = anon.get(f"/hire/{key}/api/info").json()
    assert info["open"] is True and info["minutes"] == 15 and info["applicant"] is None and info["label"] == "December chatters"
    assert anon.get(f"/hire/{key}/api/session").status_code == 404
    assert anon.post(f"/hire/{key}/api/start", json={"name": "  "}).status_code == 422
    r = anon.post(f"/hire/{key}/api/start", json={"name": "Jess Applicant", "contact": "jess@example.test"})
    assert r.status_code == 200, r.text
    t = r.json()["session"]
    assert t["hiring"] is True and t["scenario"] == "open" and t["fan_type"] == "big_spender" and t["shift"]
    assert "meter" not in t and t["score"] is None and t["done"] is False
    assert "hire_" in r.headers.get("set-cookie", "") and "httponly" in r.headers["set-cookie"].lower()
    again = anon.post(f"/hire/{key}/api/start", json={"name": "Second try"}).json()["session"]
    assert again["id"] == t["id"]
    import json
    import tempfile
    from training import realfan
    card = {"best_type": "big_spender", "title": "Agency-only night buyer", "fan_name": "Dale",
            "who_he_is": ["works nights"], "what_he_wants": "attention", "how_he_writes": {"sample_lines": ["send it"]},
            "opening_line": "u up?", "mood_changes": [], "what_made_him_buy": "teasing", "what_stopped_him": "",
            "how_it_ended": "bought", "lesson": "keep going"}
    path = tempfile.mktemp(suffix=".json")
    json.dump([{"type": "big_spender", "card": card, "history": {}, "outcome": {"bought_sets": 1, "spent_here_cents": 900}}],
              open(path, "w"))
    assert asyncio.run(realfan._load(IDS["agency_a_owner"], path, "test"))
    try:
        cat = anon.get(f"/hire/{key}/api/catalog").json()
    finally:
        asyncio.run(realfan._remove(IDS["agency_a_owner"]))
    assert cat["scripts"] == [] and [x["id"] for x in cat["scenarios"]] == ["open"] and cat["me"]["role"] == "trainee"
    assert [x["id"] for x in cat["fan_types"]] == ["big_spender"] and cat["vault"]
    assert "Agency-only" not in json.dumps(cat) and "custom_" not in json.dumps(cat["situations"])
    assert [(o["scenario"], o["fan_type"], o["real"]) for x in cat["situations"] for o in x["options"]] == [
        ("open", "big_spender", False)]
    m = anon.post(f"/hire/{key}/api/session/messages", json={"text": "hey you, how is your day going?"})
    assert m.status_code == 200, m.text
    assert anon.post(f"/hire/{key}/api/session/fan-turn").status_code == 200
    assert anon.post(f"{B}/sessions/{t['id']}/hint").status_code in (401, 403, 404)
    assert anon.get(f"{B}/sessions/{t['id']}").status_code in (401, 403, 404)
    done = anon.post(f"/hire/{key}/api/session/end").json()
    assert done["done"] is True and done["score"] is None and "fan_state" not in done
    rows = OWNER_A.get(f"{B}/hiring").json()["applicants"]
    row = next(x for x in rows if x["name"] == "Jess Applicant")
    assert row["status"] == "done" and row["score"] is not None and row["contact"] == "jess@example.test"
    assert "token_sha" not in row and row["via"] == link["id"]
    assert OWNER_A.get(f"{B}/sessions/{t['id']}").json()["score"] is not None
    b2 = _harness.make_client()
    sam = b2.post(f"/hire/{key}/api/start", json={"name": "Sam"}).json()["session"]
    async def past():
        import json as _j
        from datetime import datetime as _dt, timedelta as _td
        async with get_session() as s:
            row = await s.get(TrainingSession, sam["id"])
            st = _j.loads(row.state_json)
            st["shift"]["ends_at"] = (_dt.utcnow() - _td(minutes=5)).isoformat()
            row.state_json = _j.dumps(st)
    asyncio.run(past())
    sam_row = next(x for x in OWNER_A.get(f"{B}/hiring").json()["applicants"] if x["name"] == "Sam")
    assert sam_row["status"] == "in progress" and sam_row["expired"] is True and sam_row["score"] is None, sam_row
    assert b2.get(f"/hire/{key}/api/session").json()["expired"] is True
    fin = OWNER_A.post(f"{B}/hiring/finalize").json()
    assert fin["finalized"] >= 1
    sam_row = next(x for x in fin["applicants"] if x["name"] == "Sam")
    assert sam_row["status"] == "done" and sam_row["score"] is not None, sam_row
    assert b2.get(f"/hire/{key}/api/session").json()["done"] is True
    b3 = _harness.make_client()
    full = b3.post(f"/hire/{key}/api/start", json={"name": "Late"})
    assert full.status_code == 410 and b3.get(f"/hire/{key}/api/info").json()["open"] is False
    listed = OWNER_A.get(f"{B}/hiring/links").json()["links"][0]
    assert listed["starts"] == 2 and listed["status"] == "full"
    l2 = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 5}).json()["link"]
    assert OWNER_A.delete(f"{B}/hiring/links/{l2['id']}").status_code == 200
    k2 = l2["path"].split("/")[2]
    assert _harness.make_client().post(f"/hire/{k2}/api/start", json={"name": "X"}).status_code == 410
    assert OWNER_A.delete(f"{B}/hiring/links/{l2['id']}").status_code == 404
    l3 = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 50}).json()["link"]
    k3 = l3["path"].split("/")[2]
    _forget_ips()
    codes = [_harness.make_client().post(f"/hire/{k3}/api/start", json={"name": f"P{i}"}).status_code
             for i in range(hire.IP_STARTS + 1)]
    assert codes == [200] * hire.IP_STARTS + [429], codes
    _forget_ips()
    saved, hire.MSG_CAP = hire.MSG_CAP, 1
    try:
        b4 = _harness.make_client()
        assert b4.post(f"/hire/{k3}/api/start", json={"name": "Cap"}).status_code == 200
        assert b4.post(f"/hire/{k3}/api/session/messages", json={"text": "hi"}).status_code == 200
        assert b4.post(f"/hire/{k3}/api/session/messages", json={"text": "hi again"}).status_code == 409
    finally:
        hire.MSG_CAP = saved
        _forget_ips()


def case_concurrent_config_saves_keep_each_others_keys():
    from training import api, store
    agency = IDS["agency_a_owner"]

    def mark(k):
        def change(d):
            d[k] = 1
        return change

    async def go():
        api.applicant.set(api.Actor(agency, f"owner:{agency}", "Owner", "owner"))
        a, b, *_ = await asyncio.gather(api.put_fan({"label": "Race A"}), api.put_fan({"label": "Race B"}),
                                        store.edit(agency, mark("race_a")), store.edit(agency, mark("race_b")))
        _, data = await api._hiring(agency)
        for f in (a, b):
            await api.delete_fan(f["fan"]["id"])
        await store.edit(agency, lambda d: [d.pop(k, None) for k in ("race_a", "race_b")])
        return data
    data = asyncio.run(go())
    labels = {f["label"] for f in data.get("fans") or []}
    assert data.get("race_a") == data.get("race_b") == 1 and {"Race A", "Race B"} <= labels, data


def case_two_fast_hiring_starts_make_one_session():
    from fastapi import HTTPException
    from training import api, store
    agency = IDS["agency_a_owner"]
    me = api.Actor(agency, "applicant:race", "Race", "trainee")

    async def go():
        await store.edit(agency, lambda d: d.setdefault("hiring", []).append(
            {"id": "hrace", "trainee_key": me.key, "name": "Race", "created_at": None, "session_id": None}))
        api.applicant.set(me)
        out = await asyncio.gather(api.start_hiring_test(), api.start_hiring_test(), return_exceptions=True)
        async with get_session() as s:
            n = await s.scalar(select(func.count()).select_from(TrainingSession).where(
                TrainingSession.agency_user_id == agency, TrainingSession.trainee_key == me.key))
        await store.edit(agency, lambda d: d.update(hiring=[x for x in d["hiring"] if x["id"] != "hrace"]))
        return out, n
    out, n = asyncio.run(go())
    ok = [x for x in out if isinstance(x, dict)]
    refused = [x for x in out if isinstance(x, HTTPException) and x.status_code == 409]
    assert len(ok) == 1 and len(refused) == 1 and n == 1, (out, n)


def case_corrupt_config_is_never_overwritten():
    from training import store
    from db.training_models import TrainingConfig
    agency = IDS["agency_b_owner"]

    async def go():
        async with get_session() as s:
            row = await s.get(TrainingConfig, agency)
            before = row.config_json if row is not None else None
            if row is None:
                s.add(TrainingConfig(agency_user_id=agency, config_json="{not json"))
            else:
                row.config_json = "{not json"
        refused = []
        for call in (store.read(agency), store.edit(agency, lambda d: d.update(full_version=True))):
            try:
                await call
            except store.BadConfig:
                refused.append(True)
        async with get_session() as s:
            row = await s.get(TrainingConfig, agency)
            after = row.config_json
            if before is None:
                await s.delete(row)
            else:
                row.config_json = before
        return refused, after
    refused, after = asyncio.run(go())
    assert refused == [True, True] and after == "{not json", (refused, after)


def case_every_training_prompt_has_a_catalog_entry():
    root = Path(__file__).resolve().parents[2]
    readme = (root / "docs" / "prompts" / "README.md").read_text(encoding="utf-8")
    entries = {"NEW-209": ("fan_writer.py", 114, "def prompt("), "NEW-210": ("reader.py", 14, "PROMPT = ("),
               "NEW-211": ("scoring.py", 174, "You grade a trainee"), "NEW-212": ("coach.py", 98, "You coach OnlyFans"),
               "NEW-213": ("refresh.py", 34, "PROMPT = (")}
    for nid, (f, line, anchor) in entries.items():
        rows = [r for r in readme.splitlines() if r.startswith(f"| {nid} |")]
        assert len(rows) == 1 and rows[0].rstrip(" |").endswith(f"service/training/{f}:{line}"), (nid, rows)
        src = (root / "service" / "training" / f).read_text(encoding="utf-8").splitlines()
        assert anchor in " ".join(src[line - 1:line + 1]), (nid, f, line)
    callers = {p.name for p in (root / "service" / "training").glob("*.py") if "llm_client.chat(" in p.read_text(encoding="utf-8")}
    assert callers == {f for f, _, _ in entries.values()}, callers


def case_hire_link_expiry_and_daily_caps():
    from datetime import timedelta as _td
    from training import hire, store
    a_id = IDS["agency_a_owner"]
    _forget_ips()
    link = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 50}).json()["link"]
    key = link["path"].split("/")[2]
    OWNER_A.put(f"{B}/practice", json={"persona": {"name": "Mia", "bio": "x"}})
    assert any(x["id"] == link["id"] for x in OWNER_A.get(f"{B}/hiring/links").json()["links"])
    saved = hire.IP_STARTS, hire.IP_DAY_STARTS, hire.KEY_DAY_STARTS
    try:
        hire.IP_STARTS, hire.IP_DAY_STARTS, hire.KEY_DAY_STARTS = 99, 99, 2
        codes = [_harness.make_client().post(f"/hire/{key}/api/start", json={"name": f"K{i}"}).status_code
                 for i in range(3)]
        assert codes == [200, 200, 429], codes
        _forget_ips()
        hire.IP_DAY_STARTS, hire.KEY_DAY_STARTS = 2, 99
        codes = [_harness.make_client().post(f"/hire/{key}/api/start", json={"name": f"I{i}"}).status_code
                 for i in range(3)]
        assert codes == [200, 200, 429], codes
        _forget_ips()

        def expire(d: dict) -> None:
            x = next(x for x in d["hiring_links"] if x["id"] == link["id"])
            x["expires_at"] = (hire._now() - _td(minutes=1)).isoformat(timespec="seconds")
        asyncio.run(store.edit(a_id, expire))
        late = _harness.make_client()
        assert late.post(f"/hire/{key}/api/start", json={"name": "Late"}).status_code == 410
        assert late.get(f"/hire/{key}/api/info").json()["open"] is False
    finally:
        hire.IP_STARTS, hire.IP_DAY_STARTS, hire.KEY_DAY_STARTS = saved
        _forget_ips()


def _training_paths():
    from training import api, hire
    out = []
    for r in [*api.router.routes, *hire.router.routes]:
        path = r.path.replace("{", "").replace("}", "")
        for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
            out.append((m, path if path.startswith(B) else B + path))
    return out


def case_every_training_route_needs_login_and_the_flag():
    paths = _training_paths()
    assert len(paths) >= 37, len(paths)
    anon = _harness.make_client()
    for m, path in paths:
        r = anon.request(m, path, json={})
        assert r.status_code == 401, (m, path, r.status_code)
    _forget_ips()
    assert anon.post("/hire/nope.nope/api/start", json={"name": "x"}).status_code == 404
    store_blob(IDS["agency_a_owner"], "flags", {"training": False})
    try:
        for who in (OWNER_A, TRAINEE):
            for m, path in paths:
                r = who.request(m, path, json={})
                assert r.status_code == 403, (m, path, r.status_code, r.text[:120])
    finally:
        store_blob(IDS["agency_a_owner"], "flags", {})


def case_real_fan_cards_refuse_handles_links_and_phones():
    from training import realfan
    for text in ("dm me @dale_nights", "https://example.test/x", "see www.example.test", "dale@example.test",
                 "text me +1 (555) 123-4567", "call 555 123 4567", "my insta: dale", "telegram me"):
        assert realfan.LEAK.search(text), text
    for text in ("works nights", "buys in a run", "send 2 more pls"):
        assert not realfan.LEAK.search(text), text


def case_situations_in_plain_words():
    from training import catalog
    plain = catalog.public({})["situations"]
    assert [x["id"] for x in plain] == [x["id"] for x in catalog.SITUATIONS] and len(plain) == 10
    assert all(len(x["options"]) == 1 and not x["options"][0]["real"] for x in plain)
    assert {x["group"] for x in plain} == {"Start here", "Tricky", "Hard"}
    real = {"scenarios": [{"id": "custom_rf_haggler_1_s", "label": "Says your prices are too high", "fan_type": "custom_rf_haggler_1",
                           "real": {"type": "haggler"}}]}
    hag = next(x for x in catalog.public(real)["situations"] if x["id"] == "haggler")
    assert hag["options"] == [{"scenario": "custom_rf_haggler_1_s", "fan_type": "custom_rf_haggler_1",
                               "label": "Says your prices are too high", "real": True}]


def _roles_blob(agency: str) -> dict:
    from settings_api import applied_blob

    async def go():
        async with get_session() as s:
            return await applied_blob(s, agency, "roles")
    return asyncio.run(go())


def case_real_chat_needs_the_trainers_creator_grant():
    from datetime import datetime as _dt
    from sqlalchemy import delete
    import employees
    from _agency_fixtures import PASSWORD
    from db.models import Chatter, ChatterAccountAccess, ChatterUser
    a_id, cid = IDS["agency_a_owner"], "rtrainer-chatter"
    saved = _roles_blob(a_id)

    async def seed():
        now = _dt.utcnow()
        async with get_session() as s:
            s.add(Chatter(id=cid, username="rtrainer", password=PASSWORD, display_name="rtrainer", color="#bbbbbb",
                          created_at=now, last_seen_at=now))
        async with get_session() as s:
            s.add(ChatterUser(chatter_id=cid, user_id=a_id, created_at=now))
            s.add(ChatterAccountAccess(chatter_id=cid, user_id=a_id, account_id=IDS["creator_b"]))
        return await employees.get_or_create_mirror_employee(cid, a_id, display_name="rtrainer", color="#bbbbbb")
    eid = asyncio.run(seed())
    store_blob(a_id, "roles", {**saved, "assignments": {**(saved.get("assignments") or {}), str(eid): "trainer"}})
    try:
        rt = login_chatter("rtrainer")
        assert rt.get(f"{B}/catalog").json()["me"]["role"] == "trainer"
        assert rt.get(f"{B}/creators").json()["accounts"] == []
        assert [x["id"] for x in OWNER_A.get(f"{B}/creators").json()["accounts"]] == ["1000001"]
        assert rt.get(f"{B}/real-chats", params={"account_id": "1000001"}).status_code in (403, 404)
        r = rt.post(f"{B}/real-review", json={"account_id": "1000001", "fan_id": "777"})
        assert r.status_code in (403, 404), (r.status_code, r.text[:200])
    finally:
        store_blob(a_id, "roles", saved)

        async def clean():
            async with get_session() as s:
                await s.execute(delete(Chatter).where(Chatter.id == cid))
        asyncio.run(clean())


def case_multi_agency_trainer_acts_in_the_named_creators_agency():
    a_id, b_id = IDS["agency_a_owner"], IDS["agency_b_owner"]
    saved_a, saved_b = _roles_blob(a_id), _roles_blob(b_id)
    eid_a, eid_b = _mirror("chatter_ab", "agency_a_owner"), _mirror("chatter_ab", "agency_b_owner")
    store_blob(a_id, "roles", {**saved_a, "enforce": False,
                               "assignments": {**(saved_a.get("assignments") or {}), str(eid_a): "trainee"}})
    store_blob(b_id, "roles", {"enforce": True, "assignments": {str(eid_b): "trainer"},
                               "roles": [{"id": "trainer", "name": "Trainer", "scope": "all",
                                          "permissions": {"/training": False}}]})
    try:
        ab = login_chatter("chatter_ab")
        named_a = {"X-Account-Id": IDS["creator_a"]}
        r = ab.get(f"{B}/creators", headers=named_a)
        assert r.status_code == 403, (r.status_code, r.text[:200])
        assert ab.get(f"{B}/catalog", headers=named_a).json()["me"]["role"] == "trainee"
    finally:
        store_blob(a_id, "roles", saved_a)
        store_blob(b_id, "roles", saved_b)


def case_hiring_message_cap_holds_under_concurrent_posts():
    from fastapi import HTTPException
    from training import api, hire, store
    agency = IDS["agency_a_owner"]
    me = api.Actor(agency, "applicant:capr", "Cap race", "trainee")

    async def go():
        await store.edit(agency, lambda d: d.setdefault("hiring", []).append(
            {"id": "hcapr", "trainee_key": me.key, "name": "Cap race", "created_at": None, "session_id": None}))
        api.applicant.set(me)
        w = await api.start_hiring_test()
        out = await asyncio.gather(*[api.add_message(w["id"], api._MsgBody(text=f"hey there {i}")) for i in range(5)],
                                   return_exceptions=True)
        async with get_session() as s:
            n = await s.scalar(select(func.count()).select_from(TrainingMessage).where(
                TrainingMessage.session_id == w["id"], TrainingMessage.side == "trainee"))
        await store.edit(agency, lambda d: d.update(hiring=[x for x in d["hiring"] if x["id"] != "hcapr"]))
        return out, n
    saved, hire.MSG_CAP = hire.MSG_CAP, 2
    try:
        out, n = asyncio.run(go())
    finally:
        hire.MSG_CAP = saved
    refused = [x for x in out if isinstance(x, HTTPException) and x.status_code == 409]
    assert n == 2 and len(refused) == 3, (n, out)


def case_config_edit_holds_the_db_write_lock():
    import contextlib
    import sqlite3
    from training import store
    seen = []

    def change(d: dict) -> None:
        with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH), timeout=0.1, isolation_level=None)) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute("ROLLBACK")
                seen.append("free")
            except sqlite3.OperationalError as e:
                seen.append(str(e))
        d["lock_probe"] = 1
    asyncio.run(store.edit("lock-probe-agency", change))
    asyncio.run(store.edit("lock-probe-agency", lambda d: d.pop("lock_probe")))
    assert seen and "locked" in seen[0], seen


def case_hire_ip_limit_survives_a_fresh_process():
    from training import hire
    _forget_ips()
    link = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 50}).json()["link"]
    key = link["path"].split("/")[2]
    for i in range(hire.IP_STARTS):
        assert _harness.make_client().post(f"/hire/{key}/api/start", json={"name": f"F{i}"}).status_code == 200
    getattr(hire, "_ip_starts", {}).clear()
    r = _harness.make_client().post(f"/hire/{key}/api/start", json={"name": "After restart"})
    assert r.status_code == 429, (r.status_code, r.text[:200])
    rows = OWNER_A.get(f"{B}/hiring").json()["applicants"]
    assert rows and all("ip_sha" not in x for x in rows)
    _forget_ips()
    OWNER_A.delete(f"{B}/hiring/links/{link['id']}")


def case_corrupt_rows_do_not_break_other_agencies_links():
    from sqlalchemy import delete
    from db.training_models import TrainingConfig
    from training import access
    a_id, b_id, m_id = IDS["agency_a_owner"], IDS["agency_b_owner"], IDS["agency_master"]
    _forget_ips()
    link = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 5}).json()["link"]
    key, lid = link["path"].split("/")[2], link["id"]

    async def setup():
        async with get_session() as s:
            a_row, b_row = await s.get(TrainingConfig, a_id), await s.get(TrainingConfig, b_id)
            a_json, b_json = a_row.config_json, b_row.config_json if b_row is not None else None
            await s.delete(a_row)
            if b_row is not None:
                await s.delete(b_row)
        async with get_session() as s:
            s.add(TrainingConfig(agency_user_id=m_id, config_json='{not json "' + lid + '"'))
            s.add(TrainingConfig(agency_user_id=b_id, config_json='{"hiring_links": [{"id": "' + lid + '"}]}'))
        async with get_session() as s:
            s.add(TrainingConfig(agency_user_id=a_id, config_json=a_json))
        return b_json

    async def restore(b_json):
        async with get_session() as s:
            await s.execute(delete(TrainingConfig).where(TrainingConfig.agency_user_id.in_([m_id, b_id])))
            if b_json is not None:
                s.add(TrainingConfig(agency_user_id=b_id, config_json=b_json))
    b_json = asyncio.run(setup())
    try:
        try:
            info = _harness.make_client().get(f"/hire/{key}/api/info")
            ok = info.status_code == 200 and info.json()["open"] is True
        except Exception as e:
            ok = repr(e)
        assert ok is True, ok
        try:
            listed = asyncio.run(access.listing())
        except Exception as e:
            listed = repr(e)
        assert isinstance(listed, list) and m_id not in listed, listed
    finally:
        asyncio.run(restore(b_json))
        OWNER_A.delete(f"{B}/hiring/links/{lid}")


def case_shared_creator_needs_the_grant_in_the_trainers_agency():
    from datetime import datetime as _dt
    from sqlalchemy import delete
    import employees
    from _agency_fixtures import PASSWORD
    from db.models import Account, Chatter, ChatterAccountAccess, ChatterUser, UserAccount
    a_id, b_id, cid, shared = IDS["agency_a_owner"], IDS["agency_b_owner"], "strainer-chatter", "1000077"
    saved, saved_b = _roles_blob(a_id), _roles_blob(b_id)

    async def seed():
        now = _dt.utcnow()
        async with get_session() as s:
            s.add(Chatter(id=cid, username="strainer", password=PASSWORD, display_name="strainer", color="#bbbbbb",
                          created_at=now, last_seen_at=now))
            s.add(Account(id=shared, nickname="shared", color="#aaaaaa"))
        async with get_session() as s:
            s.add(UserAccount(user_id=a_id, account_id=shared))
            s.add(UserAccount(user_id=b_id, account_id=shared))
            s.add(ChatterUser(chatter_id=cid, user_id=a_id, created_at=now))
            s.add(ChatterUser(chatter_id=cid, user_id=b_id, created_at=now))
            s.add(ChatterAccountAccess(chatter_id=cid, user_id=a_id, account_id=IDS["creator_a"]))
        return await employees.get_or_create_mirror_employee(cid, a_id, display_name="strainer", color="#bbbbbb")
    eid = asyncio.run(seed())
    store_blob(a_id, "roles", {**saved, "assignments": {**(saved.get("assignments") or {}), str(eid): "trainer"}})
    store_blob(b_id, "roles", {"enforce": False, "roles": [], "assignments": {}})
    try:
        st = login_chatter("strainer")
        assert st.get(f"{B}/catalog").json()["me"]["role"] == "trainer"
        picked = [x["id"] for x in st.get(f"{B}/creators").json()["accounts"]]
        assert picked == [IDS["creator_a"]], picked
        r = st.get(f"{B}/real-chats", params={"account_id": shared})
        assert r.status_code in (403, 404), (r.status_code, r.text[:200])
        r = st.post(f"{B}/real-review", json={"account_id": shared, "fan_id": "777"})
        assert r.status_code in (403, 404), (r.status_code, r.text[:200])
    finally:
        store_blob(a_id, "roles", saved)
        store_blob(b_id, "roles", saved_b)

        async def clean():
            async with get_session() as s:
                await s.execute(delete(ChatterAccountAccess).where(ChatterAccountAccess.chatter_id == cid))
                await s.execute(delete(ChatterUser).where(ChatterUser.chatter_id == cid))
                await s.execute(delete(UserAccount).where(UserAccount.account_id == shared))
                await s.execute(delete(Chatter).where(Chatter.id == cid))
                await s.execute(delete(Account).where(Account.id == shared))
        asyncio.run(clean())


def case_offset_aware_link_expiry_is_read_as_utc():
    from datetime import timedelta as _td, timezone as _tz
    from datetime import datetime as _dt
    from training import hire, store
    a_id = IDS["agency_a_owner"]
    _forget_ips()
    link = OWNER_A.post(f"{B}/hiring/links", json={"max_starts": 5}).json()["link"]
    key = link["path"].split("/")[2]

    def aware(d: dict) -> None:
        x = next(x for x in d["hiring_links"] if x["id"] == link["id"])
        x["expires_at"] = (_dt.now(_tz.utc) - _td(minutes=1)).isoformat(timespec="seconds")
    asyncio.run(store.edit(a_id, aware))
    try:
        try:
            info = _harness.make_client().get(f"/hire/{key}/api/info")
            got = (info.status_code, info.json().get("open"))
        except Exception as e:
            got = repr(e)
        assert got == (200, False), got
        try:
            listed = OWNER_A.get(f"{B}/hiring/links")
            got = (listed.status_code, next(x["status"] for x in listed.json()["links"] if x["id"] == link["id"]))
        except Exception as e:
            got = repr(e)
        assert got == (200, "expired"), got
    finally:
        OWNER_A.delete(f"{B}/hiring/links/{link['id']}")


def case_jev_router_passes_key_only_when_given():
    from unittest.mock import patch
    from automations import _jev, _router_jev
    seen = []

    async def old_stub(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        seen.append("old")
        raise error("stub")

    async def new_stub(client_of, account_id, st, questions, model, timeout_s, error, headers=None, key=None):
        seen.append(key)
        raise error("stub")
    for stub, kw in ((old_stub, {}), (new_stub, {"key": "k1"})):
        with patch.object(_jev, "ask_one", stub):
            try:
                asyncio.run(_router_jev.ask({}, "1", **kw))
            except _router_jev.GateError as e:
                assert str(e) == "stub", e
    assert seen == ["old", "k1"], seen


def case_message_sent_while_end_scores_is_refused():
    from fastapi import HTTPException
    from training import api, store
    agency = IDS["agency_a_owner"]
    me = api.Actor(agency, "applicant:endr", "End race", "trainee")
    real = api._evaluate

    async def go():
        await store.edit(agency, lambda d: d.setdefault("hiring", []).append(
            {"id": "hendr", "trainee_key": me.key, "name": "End race", "created_at": None, "session_id": None}))
        api.applicant.set(me)
        w = await api.start_hiring_test()
        await api.add_message(w["id"], api._MsgBody(text="hey there"))
        scoring = asyncio.Event()

        async def slow(*args, **kw):
            sc = await real(*args, **kw)
            scoring.set()
            await asyncio.sleep(0.2)
            return sc

        async def late():
            await scoring.wait()
            return await api.add_message(w["id"], api._MsgBody(text="sneaky late line"))
        api._evaluate = slow
        try:
            ended, sent = await asyncio.gather(api.end_session(w["id"]), late(), return_exceptions=True)
        finally:
            api._evaluate = real
        async with get_session() as s:
            n = await s.scalar(select(func.count()).select_from(TrainingMessage).where(
                TrainingMessage.session_id == w["id"], TrainingMessage.side == "trainee"))
        await store.edit(agency, lambda d: d.update(hiring=[x for x in d["hiring"] if x["id"] != "hendr"]))
        return ended, sent, n
    ended, sent, n = asyncio.run(go())
    assert isinstance(ended, dict) and ended["status"] == "scored", ended
    assert isinstance(sent, HTTPException) and sent.status_code == 409, sent
    assert n == 1, n


def case_real_chat_coaching_is_off_on_cells():
    import json
    rows = json.loads((Path(__file__).resolve().parents[1] / "cell_scope.json").read_text())["routes"]
    for key in ("GET /admin/training/real-chats", "POST /admin/training/real-review"):
        assert rows[key]["scope"] == "closed", (key, rows[key])


def case_tables_hold_only_training_rows():
    async def go():
        async with get_session() as s:
            n_s = await s.scalar(select(func.count()).select_from(TrainingSession))
            n_m = await s.scalar(select(func.count()).select_from(TrainingMessage))
        return n_s, n_m
    n_s, n_m = asyncio.run(go())
    assert n_s >= 1 and n_m >= 1


def case_rwl_security_and_isolation_fixes():
    import json
    import types
    from datetime import datetime as _dt, timedelta as _td
    from sqlalchemy import delete, update
    import cell_mode
    import employees
    import llm_client
    from db.models import Action, Chatter, GrokCall
    from training import api as tapi, hire, refresh, scoring as tsc, store

    real_setup = employees.get_or_create_mirror_employee
    async def fail_setup(*_a, **_k):
        return None
    employees.get_or_create_mirror_employee = fail_setup
    try:
        r = OWNER_A.post(f"{B}/trainees", json={"username": "atomic_fail_1", "password": "Password123!", "display_name": "Fail"})
        assert r.status_code == 500, r.status_code
        async def exists(uname):
            async with get_session() as s:
                return await s.scalar(select(Chatter.id).where(Chatter.username == uname))
        assert asyncio.run(exists("atomic_fail_1")) is None
    finally:
        employees.get_or_create_mirror_employee = real_setup
    from _agency_fixtures import PASSWORD
    ok = OWNER_A.post(f"{B}/trainees", json={"username": "atomic_ok_1", "password": PASSWORD, "display_name": "Atomic Ok", "hiring": True})
    assert ok.status_code == 200 and ok.json()["employee_id"] and ok.json()["applicant"], ok.text
    at = login_chatter("atomic_ok_1")
    me = at.get("/chatter/me").json()
    assert me["owners"] and all(o["accounts"] == [] and o.get("username", "") == "" for o in me["owners"]), me
    assert at.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).status_code == 403
    assert at.post(f"{B}/sessions?_for_hiring=true", json={"scenario": "open", "fan_type": "big_spender"}).status_code == 403

    a_id, b_id = IDS["agency_a_owner"], IDS["agency_b_owner"]
    saved_roles, saved_roles_b = _roles_blob(a_id), _roles_blob(b_id)
    tr_eid = _mirror("chatter_ab", "agency_a_owner")
    store_blob(a_id, "roles", {"enforce": True, "roles": [], "assignments": {str(tr_eid): "trainer"}})
    store_blob(b_id, "roles", {"enforce": True, "roles": [], "assignments": {}})
    try:
        tr = login_chatter("chatter_ab")
        assert tr.get(f"{B}/creators").status_code == 403
        assert tr.get(f"{B}/real-chats", params={"account_id": IDS["creator_a"]}).status_code == 403
        assert tr.post(f"{B}/real-review", json={"account_id": IDS["creator_a"], "fan_id": "777"}).status_code == 403
        assert tr.post(f"{B}/practice/copy-scripts", json={"account_id": IDS["creator_a"]}).status_code == 403
    finally:
        store_blob(a_id, "roles", saved_roles)
        store_blob(b_id, "roles", saved_roles_b)

    old_mode = os.environ.get("OI_CELL_ROLE")
    os.environ["OI_CELL_ROLE"] = "data"
    try:
        res = asyncio.run(refresh.run(a_id, force=True))
        assert res["ran"] is False and "Cells" in res["why"], res
    finally:
        if old_mode is None:
            os.environ.pop("OI_CELL_ROLE", None)
        else:
            os.environ["OI_CELL_ROLE"] = old_mode
    async def noop_chat(**_k):
        raise RuntimeError("provider down")
    real_chat, llm_client.chat = llm_client.chat, noop_chat
    try:
        before_weekly = [o["id"] for o in OWNER_A.get(f"{B}/catalog").json()["scenarios"] if o["id"].startswith("custom_rf_")]
        res = asyncio.run(refresh.run(a_id, force=True))
        assert res["ran"] is False and res["cards"] == 0, res
        after_weekly = [o["id"] for o in OWNER_A.get(f"{B}/catalog").json()["scenarios"] if o["id"].startswith("custom_rf_")]
        assert after_weekly == before_weekly
    finally:
        llm_client.chat = real_chat

    link = OWNER_A.post(f"{B}/hiring/links", json={"label": "Audit check", "max_starts": 2}).json()["link"]
    key = link["path"].split("/")[2]
    _forget_ips()
    anon = _harness.make_client()
    assert anon.post(f"/hire/{key}/api/start", json={"name": "SecretName", "contact": "secret@test"}).status_code == 200
    async def hire_actions():
        async with get_session() as s:
            return (await s.execute(select(Action.action).where(Action.action.like("%/hire/%")))).scalars().all()
    assert asyncio.run(hire_actions()) == []

    for p in ("training_fan", "training_reader", "training_score", "training_coach", "training_shadow", "training_refresh_card"):
        assert llm_client.budget_key(p) == llm_client.TRAINING_BUDGET, p
    assert llm_client.budget_key("ultra_plan") == "chat"

    sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "open", "fan_type": "big_spender"}).json()["id"]
    OWNER_A.post(f"{B}/sessions/{sid}/messages", json={"text": "hey babe how was your day?"})
    async def stall():
        async with get_session() as s:
            row = await s.get(TrainingSession, sid)
            row.status = "scoring"
            row.updated_at = _dt.utcnow() - _td(minutes=10)
    asyncio.run(stall())
    stalled = OWNER_A.get(f"{B}/sessions/{sid}").json()
    assert stalled["scoring_stalled"] is True
    recovered = OWNER_A.post(f"{B}/sessions/{sid}/end").json()
    assert recovered["status"] == "scored" and recovered["score"] is not None

    rf_sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "scam_refund", "fan_type": "suspicious"}).json()["id"]
    rf_end = OWNER_A.post(f"{B}/sessions/{rf_sid}/end").json()
    assert rf_end["score"]["categories"]["sales"]["score"] == 0, rf_end["score"]["categories"]

    row_ok = types.SimpleNamespace(
        id=1, status="scored", scenario="open", score_total=80,
        created_at=_dt.utcnow(), updated_at=_dt.utcnow(), ended_at=_dt.utcnow(),
        score_json=json.dumps({"skills": {}, "feedback": [{"category": "sales", "severity": "major", "text": "Objection not handled: ignored him"}]}),
    )
    sm_bad = tapi._chatter_summary("k", "n", [row_ok] * 5, real_fan_required=False)
    assert sm_bad["ready_checks"]["no_selling_mistakes_last_three"] is False and sm_bad["ready_for_live"] is False
    row_clean = types.SimpleNamespace(
        id=2, status="scored", scenario="open", score_total=80,
        created_at=_dt.utcnow(), updated_at=_dt.utcnow(), ended_at=_dt.utcnow(),
        score_json=json.dumps({"skills": {}, "feedback": []}),
    )
    sm_good = tapi._chatter_summary("k", "n", [row_clean] * 5, real_fan_required=False)
    assert sm_good["ready_for_live"] is True
    row_rf_same = types.SimpleNamespace(
        id=3, status="scored", scenario="custom_rf_one", score_total=80,
        created_at=_dt.utcnow(), updated_at=_dt.utcnow(), ended_at=_dt.utcnow(),
        score_json=json.dumps({"skills": {}, "feedback": []}),
    )
    sm_dup_rf = tapi._chatter_summary("k", "n", [row_rf_same] * 5, real_fan_required=True)
    assert sm_dup_rf["ready_checks"]["two_real_fans_passed"] is False

    team_keys = {p["key"] for p in OWNER_A.get(f"{B}/team").json()["people"]}
    assert not any(k.startswith("applicant:") for k in team_keys), team_keys

    store_blob(a_id, "flags", {"training": False})
    try:
        closed_info = anon.get(f"/hire/{key}/api/info").json()
        assert closed_info["open"] is False and closed_info["applicant"] is None, closed_info
    finally:
        store_blob(a_id, "flags", {"training": True})
        hire._resolve_misses.clear()
        asyncio.run(store.edit(a_id, lambda d: d.update(hiring=[x for x in d.get("hiring") or [] if x.get("trainee_key") != f"chatter:{ok.json()['chatter_id']}"])))
        async def clean_atomic():
            async with get_session() as s:
                await s.execute(delete(Chatter).where(Chatter.username == "atomic_ok_1"))
        asyncio.run(clean_atomic())


def case_final_check_regressions():
    import json
    from datetime import datetime as _dt, timedelta as _td
    from unittest.mock import patch
    import httpx
    import llm_client
    from db.models import GrokCall
    from training import refresh

    scrubbed = refresh._chat_text([
        {"side": "fan", "text": "find me at https://secret.example.com/profile or snapchat: myhandle123", "price": 0, "bought": False},
    ])
    assert "secret.example.com" not in scrubbed and "myhandle123" not in scrubbed, scrubbed

    a_id, b_id = IDS["agency_a_owner"], IDS["agency_b_owner"]
    saved_a, saved_b = _roles_blob(a_id), _roles_blob(b_id)
    eid_a, eid_b = _mirror("chatter_ab", "agency_a_owner"), _mirror("chatter_ab", "agency_b_owner")
    custom_trainer = {"id": "trainer", "name": "Trainer", "scope": "all",
                      "permissions": {"/training": True, "/of-manager/messages": True}}
    store_blob(a_id, "roles", {"enforce": True, "roles": [], "assignments": {str(eid_a): "trainee"}})
    store_blob(b_id, "roles", {"enforce": True, "roles": [custom_trainer], "assignments": {str(eid_b): "trainer"}})
    try:
        mixed = login_chatter("chatter_ab")
        assert mixed.get(f"{B}/creators").status_code == 403
        assert mixed.post(f"{B}/practice/copy-scripts", json={"account_id": IDS["creator_b"]}).status_code == 403
        store_blob(a_id, "roles", {"enforce": True, "roles": [custom_trainer], "assignments": {str(eid_a): "trainer"}})
        ok_basic = login_chatter("chatter_ab")
        assert ok_basic.get(f"{B}/creators").status_code == 200
    finally:
        store_blob(a_id, "roles", saved_a)
        store_blob(b_id, "roles", saved_b)

    rf_sid = OWNER_A.post(f"{B}/sessions", json={"scenario": "scam_refund", "fan_type": "suspicious"}).json()["id"]
    async def downgrade_legacy_seed():
        async with get_session() as s:
            ms = (await s.execute(select(TrainingMessage).where(TrainingMessage.session_id == rf_sid))).scalars().all()
            for m in ms:
                m.turn = 0
    asyncio.run(downgrade_legacy_seed())
    rf_end = OWNER_A.post(f"{B}/sessions/{rf_sid}/end").json()
    assert rf_end["score"]["categories"]["sales"]["score"] == 0, rf_end["score"]["categories"]

    secret_phrase = "SENSITIVE_REAL_FAN_TRANSCRIPT_XYZ"
    class BoomClient:
        def __init__(self, **_k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            return False
        async def post(self, url, **_k):
            req = httpx.Request("POST", url)
            return httpx.Response(500, request=req, text=f"provider echoed {secret_phrase}")

    async def fail_redacted_call():
        with patch.object(llm_client.httpx, "AsyncClient", BoomClient):
            try:
                await llm_client.chat(
                    model="deepseek-v4-flash", purpose="training_reader",
                    account_id=None, user_id=a_id, api_key="test-key",
                    messages=[{"role": "user", "content": secret_phrase}],
                    max_attempts=1, redact_prompt=True,
                )
            except llm_client.LLMHTTPError:
                pass
        async with get_session() as s:
            row = (await s.execute(select(GrokCall).where(
                GrokCall.purpose == "training_reader").order_by(GrokCall.id.desc()).limit(1))).scalar_one()
        return row.prompt_json, row.error_text
    pj, et = asyncio.run(fail_redacted_call())
    assert secret_phrase not in (pj or "") and secret_phrase not in (et or ""), (pj, et)
    assert json.loads(pj or "{}").get("redacted") is True, pj


if __name__ == "__main__":
    _harness.run()
