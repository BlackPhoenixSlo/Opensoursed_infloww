#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import random  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from automations import _welcome_pace as wp  # noqa: E402
from automations import wcfi_settings as ws  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.wcfi_settings import DEFAULTS, Settings  # noqa: E402


def _fan(**set_) -> SimpleNamespace:
    base = dict.fromkeys(("real_name", "custom_nickname", "his_age", "home_country", "home_city",
                          "occupation", "hobbies", "fetishes", "recent_events"), "")
    rest = dict(likes_boobs=False, likes_ass=False, turn_counter=0, persona_claims_json=None,
                generated_nickname=None, of_display_name=None, of_username=None, language=None,
                custom_fields=None)
    return SimpleNamespace(**{**base, **rest, **set_})


def _q(*keys_on, wording=None) -> list[dict]:
    on = set(keys_on)
    return [{"key": k, "on": k in on, **({"wording": wording[k]} if wording and k in wording else {})}
            for k in ws.QUESTION_KEYS]



def case_clamps_and_invalid_fall_back():
    s = Settings.from_steps({"tuning": {"max_turns": 500, "reply_temperature": -1, "reply_max_chars": 5,
                                        "history_tail": 99}})
    assert (s.max_turns, s.reply_temperature, s.reply_max_chars, s.history_tail) == (60, 0.0, 100, 40)
    s = Settings.from_steps({"tuning": {"max_turns": "12", "reply_temperature": True, "reply_max_chars": 2.5,
                                        "history_tail": float("nan")}})
    assert (s.max_turns, s.reply_temperature, s.reply_max_chars, s.history_tail) == (30, 0.85, 600, 20)
    s = Settings.from_steps({"tuning": {"style_variants": [], "breather_variants": ["", "x" * 301, "ok"]}})
    assert s.style_variants == DEFAULTS.style_variants and s.breather_variants == ("ok",)
    s = Settings.from_steps({"tuning": {"style_variants": [f"s{i}" for i in range(12)]}})
    assert len(s.style_variants) == ws.VARIANTS_MAX


def case_legacy_top_level_history_tail():
    assert Settings.from_steps({"history_tail": 12}).history_tail == 12
    assert Settings.from_steps({"history_tail": 80}).history_tail == 40
    assert Settings.from_steps({"history_tail": 12, "tuning": {"history_tail": 7}}).history_tail == 7


def case_questions_all_off_falls_back_and_unknown_dropped():
    assert Settings.from_steps({"tuning": {"questions": _q()}}).questions == DEFAULTS.questions
    s = Settings.from_steps({"tuning": {"questions": [{"key": "nope"}, {"key": "job", "on": True},
                                                      {"key": "job", "on": False}]}})
    assert [q.key for q in s.questions] == ["job", "name", "age", "location", "hobbies", "recent_events",
                                            "boobs_ass"]
    assert all(q.on for q in s.questions)


def case_location_group_toggles_three_lines():
    s = Settings.from_steps({"tuning": {"questions": _q("name", "job")}})
    assert s.ask_order == ("name", "job")
    for f in (_fan(), _fan(home_city="Austin"), _fan(home_country="USA")):
        assert [k for k, _ in wc._questions_still_needed(f, set(), s)] == ["name", "job"]
    s = Settings.from_steps({"tuning": {"questions": _q("location")}})
    assert s.ask_order == ("location", "country_from_city", "city")
    assert wc._questions_still_needed(_fan(home_city="Austin"), set(), s) == [
        ("country_from_city", "- He mentioned Austin but you don't know which country. Confirm or guess the country.")]


def case_order_drives_prompt_and_primary_target():
    order = ["job", "hobbies", "name", "age", "location", "recent_events", "boobs_ass"]
    s = Settings.from_steps({"tuning": {"questions": [{"key": k} for k in order]}})
    got = [k for k, _ in wc._questions_still_needed(_fan(), set(), s)]
    assert got == order, got
    assert wc._primary_ask_target(["name", "hobbies", "job"], s) == "job"
    assert wc._primary_ask_target(["name", "hobbies", "job"]) == "name"
    c = wc._Candidate(1)
    c.messages = [("out", "hey"), ("in", "hey there cutie, long day at work today")]
    c.last_dir, c.last_body = "in", c.messages[-1][1]
    for seed in range(64):
        (sys_msg, _), presented = wc._build_messages("persona", _fan(), c, set(), settings=s, rng=random.Random(seed))
        if presented:
            break
    body = sys_msg["content"]
    assert body.index("what he does for work") < body.index("his hobbies") < body.index("his real name"), body


def case_wording_edits_reach_the_prompt():
    s = Settings.from_steps({"tuning": {"questions": _q("location", wording={
        "location": ["Where is he?", "In {city}, which country?", "{country}, which city?"]})}})
    assert wc._questions_still_needed(_fan(home_country="Spain"), set(), s) == [("city", "- Spain, which city?")]
    bad = Settings.from_steps({"tuning": {"questions": _q("location", wording={"location": ["one line"]})}})
    assert bad.questions[2].wording == ws.QUESTION_WORDING["location"]


def case_variants_reach_the_prompt():
    s = Settings.from_steps({"tuning": {"style_variants": ["ZZSTYLE"], "breather_variants": ["ZZBREATHE"]}})
    c = wc._Candidate(1)
    c.messages = [("out", "hey"), ("in", "hey there cutie, long day at work today")]
    c.last_dir, c.last_body = "in", c.messages[-1][1]
    seen = set()
    for seed in range(64):
        (sys_msg, _), presented = wc._build_messages("persona", _fan(), c, set(), settings=s, rng=random.Random(seed))
        assert "STYLE FOR THIS MESSAGE — ZZSTYLE" in sys_msg["content"]
        seen.add(bool(presented) or "ZZBREATHE" in sys_msg["content"])
    assert seen == {True}


def case_max_turns_ends_gather():
    s = Settings.from_steps({"tuning": {"max_turns": 2}})
    f = _fan(turn_counter=2)
    assert wc._gather_done(f, set(), s) and not wc._gather_done(f, set())


def case_external_callers_unchanged():
    f = _fan(home_city="Austin")
    assert wc._questions_still_needed(f, {"name:2"}) == wc._questions_still_needed(f, {"name:2"}, DEFAULTS)
    assert wc._good_examples(f, set(), False) == wc._good_examples(f, set(), False, DEFAULTS)


def case_welcome_line_default_and_override():
    assert DEFAULTS.welcome_line == "Hey bb thanks for the sub, what brought you here?? 😄"
    assert DEFAULTS.to_json()["welcome_line"] == DEFAULTS.welcome_line
    assert Settings.from_steps({"tuning": {"welcome_line": " yo "}}).welcome_line == "yo"
    assert Settings.from_steps({"tuning": {"welcome_line": " "}}).welcome_line == DEFAULTS.welcome_line
    assert ws.validate({"welcome_line": "x" * 301}) == {"welcome_line": "1 to 300 characters"}


def case_validate_on_save():
    assert ws.validate({}) == {} and ws.validate(DEFAULTS.to_json()) == {}
    assert ws.validate([]) == {"tuning": "must be an object"}
    got = ws.validate({"bogus": 1, "max_turns": 61, "reply_temperature": "hot", "reply_max_chars": 99.5,
                       "style_variants": [], "breather_variants": ["ok", " "],
                       "questions": _q()})
    assert got == {"bogus": "unknown setting", "max_turns": "must be 1 to 60",
                   "reply_temperature": "must be a number", "reply_max_chars": "must be a whole number",
                   "style_variants": "needs 1 to 8 lines", "breather_variants.1": "1 to 300 characters",
                   "questions": "turn at least one question on"}, got
    got = ws.validate({"questions": [{"key": "location", "wording": ["a"]}, {"key": "location"},
                                     {"key": "zzz"}, {"key": "age", "on": "yes", "wording": ["x" * 301]}]})
    assert got == {"questions.0.wording": "needs 3 lines", "questions.1": "listed twice",
                   "questions.2": "unknown question", "questions.3.on": "must be true or false",
                   "questions.3.wording.0": "1 to 300 characters"}, got
    assert ws.validate({"questions": [{"key": "age", "on": False}]}) == {}
    detail = ws.error_detail({"max_turns": "must be 1 to 60"})
    assert detail["error"] == "invalid_tuning" and "max_turns" in detail["message"], detail



def case_unhashable_question_keys_and_huge_integers():
    for key in ([], {}):
        tuning = {"questions": [{"key": key}], "max_turns": 10**400,
                  "reply_temperature": 10**400, "think_s": {"simple": [0, 10**400]}}
        errors = ws.validate(tuning)
        assert set(errors) == {"questions.0", "max_turns", "reply_temperature", "think_s.simple"}, errors
        settings = ws.Settings.from_steps({"tuning": tuning})
        assert settings.questions == ws.DEFAULTS.questions
        assert settings.max_turns == 60 and settings.reply_temperature == 1.5
        assert settings.think["simple"] == (0.0, ws.THINK_MAX_S)


def case_pace_knobs():
    assert (DEFAULTS.pace_on, DEFAULTS.read_wpm) == (True, 200)
    assert DEFAULTS.think == {"simple": (0.2, 1.0), "standard": (1.0, 3.0), "complex": (3.0, 10.0),
                              "sensitive": (10.0, 30.0)}
    s = Settings.from_steps({"tuning": {"pace_on": False, "read_wpm": 5000,
                                        "think_s": {"simple": [2, 1], "complex": [0, 99], "sensitive": "x"}}})
    assert (s.pace_on, s.read_wpm) == (False, 1000), s
    assert s.think == {**DEFAULTS.think, "simple": (1.0, 2.0), "complex": (0.0, 60.0)}, s.think
    assert Settings.from_steps({"tuning": {"pace_on": "no", "read_wpm": 2.5}}).pace_on is True
    assert Settings.from_steps({"tuning": DEFAULTS.to_json()}) == DEFAULTS
    got = ws.validate({"pace_on": "on", "read_wpm": 10, "think_s": {"simple": [3, 1], "zzz": [1, 2],
                                                                     "complex": [1, 61], "standard": [1]}})
    assert got == {"pace_on": "must be true or false", "read_wpm": "must be 60 to 1000",
                   "think_s.simple": "needs [low, high] seconds, 0 to 60, low first",
                   "think_s.zzz": "unknown reply kind",
                   "think_s.complex": "needs [low, high] seconds, 0 to 60, low first",
                   "think_s.standard": "needs [low, high] seconds, 0 to 60, low first"}, got
    assert ws.validate({"think_s": []}) == {"think_s": "must be an object"}
    assert ws.validate({"pace_on": False, "read_wpm": 250, "think_s": {"sensitive": [5, 12.5]}}) == {}
    lim = ws.limits_json()
    assert lim["read_wpm"] == [60, 1000] and lim["think_max"] == 60 and lim["kinds"] == list(wp.KINDS), lim


def case_nopic_knobs():
    assert (DEFAULTS.rate_nopic_asks, DEFAULTS.rate_nopic_wait_min) == (2, 120)
    assert "{pct}" not in DEFAULTS.rate_nopic_caption and DEFAULTS.rate_reask_line
    assert DEFAULTS.rate_discount_headline == "{pct}% OFF 😈" and DEFAULTS.rich_rate_on is True
    s = Settings.from_steps({"tuning": {"rate_nopic_asks": 9, "rate_nopic_wait_min": 1,
                                        "rate_nopic_caption": "x {pct}", "rate_reask_line": "again"}})
    assert (s.rate_nopic_asks, s.rate_nopic_wait_min, s.rate_nopic_caption, s.rate_reask_line) == (5, 15, "x {pct}",
                                                                                                   "again"), s
    assert Settings.from_steps({"tuning": {"rate_nopic_asks": 0}}).rate_nopic_asks == 0
    assert Settings.from_steps({"tuning": DEFAULTS.to_json()}) == DEFAULTS
    assert ws.validate({"rate_nopic_asks": 6, "rate_nopic_wait_min": 10}) == {
        "rate_nopic_asks": "must be 0 to 5", "rate_nopic_wait_min": "must be 15 to 1440"}
    lim = ws.limits_json()
    assert lim["rate_nopic_asks"] == [0, 5] and lim["rate_nopic_wait_min"] == [15, 1440], lim


def case_bot_chat_cap_knob():
    assert DEFAULTS.bot_max_fan_messages == 30 and DEFAULTS.to_json()["bot_max_fan_messages"] == 30
    assert Settings.from_steps({"tuning": {"bot_max_fan_messages": 500}}).bot_max_fan_messages == 100
    assert ws.validate({"bot_max_fan_messages": -1}) == {"bot_max_fan_messages": "must be 0 to 100"}
    assert ws.validate({"bot_max_fan_messages": 0}) == {}
    assert ws.limits_json()["bot_max_fan_messages"] == [0, 100]


def case_second_discount_trigger_choice():
    assert DEFAULTS.second_discount_when == "any" and DEFAULTS.to_json()["second_discount_when"] == "any"
    for when in ws.SECOND_DISCOUNT_WHEN:
        assert Settings.from_steps({"tuning": {"second_discount_when": when}}).second_discount_when == when
        assert ws.validate({"second_discount_when": when}) == {}
    for bad in ("sometimes", 1, None, ["any"]):
        assert Settings.from_steps({"tuning": {"second_discount_when": bad}}).second_discount_when == "any", bad
        assert ws.validate({"second_discount_when": bad}) == {"second_discount_when": "must be one of any, ask, never"}


def case_gif_and_emoji_knobs():
    assert (DEFAULTS.gifs_on, DEFAULTS.gif_pct, DEFAULTS.emojis_on, DEFAULTS.emoji_pct) == (True, None, False, None)
    s = Settings.from_steps({"tuning": {"gifs_on": False, "gif_pct": 30, "emojis_on": False, "emoji_pct": 70.0}})
    assert (s.gifs_on, s.gif_pct, s.emojis_on, s.emoji_pct) == (False, 30, False, 70), s
    assert type(s.emoji_pct) is int
    bad = Settings.from_steps({"tuning": {"gifs_on": "no", "gif_pct": 101, "emoji_pct": 2.5}})
    assert (bad.gifs_on, bad.gif_pct, bad.emoji_pct) == (True, None, None), bad
    assert Settings.from_steps({"tuning": s.to_json()}) == s
    assert ws.validate({"gifs_on": 1, "gif_pct": -1, "emojis_on": True, "emoji_pct": None}) == {
        "gifs_on": "must be true or false", "gif_pct": "must be a whole percent from 0 to 100, or empty"}
    assert ws.validate({"gif_pct": 0, "emoji_pct": 100}) == {}
    huge = 10**400
    assert set(ws.validate({"gif_pct": huge, "emoji_pct": -huge, "max_turns": huge, "reply_temperature": huge,
                            "think_s": {"simple": [0, huge]}})) == {
        "gif_pct", "emoji_pct", "max_turns", "reply_temperature", "think_s.simple"}
    big = Settings.from_steps({"tuning": {"gif_pct": huge, "max_turns": huge, "think_s": {"simple": [huge, huge]}}})
    assert big.gif_pct is None and big.max_turns == ws.LIMITS["max_turns"][1], big


def case_pct_hit_is_seeded():
    assert all(ws.pct_hit(None, str(i)) for i in range(50))
    assert not any(ws.pct_hit(0, str(i)) for i in range(50))
    assert all(ws.pct_hit(100, str(i)) for i in range(50))
    hits = [ws.pct_hit(30, f"s{i}") for i in range(2000)]
    assert hits == [ws.pct_hit(30, f"s{i}") for i in range(2000)], "same seed, same roll"
    assert 0.25 < sum(hits) / len(hits) < 0.35, sum(hits)


def case_turn_gif_mode_table():
    from automations import _info_jev as ij
    info = lambda fits, alone: ij.Info({}, None, [], "simple", fits, alone)  # noqa: E731
    def mode(info, opener=None, on=True, tuning=None, fan=1):
        cfg = SimpleNamespace(account_id="gifmode", sticker_cfg=SimpleNamespace(enabled=on, gap_min=0.0),
                              settings=Settings.from_steps({"tuning": tuning or {}}))
        t = SimpleNamespace(cfg=cfg, info=info, f=_fan(custom_fields=None, gather_close_at=None, turn_counter=2),
                            c=SimpleNamespace(fan_id=fan, last_in_id="9", last_body="lol", rate=None,
                                              messages=[("in", "lol")]))
        return wc._turn_gif_mode(t, opener)[0]
    yes = info(0.9, 0.1)
    assert mode(yes) == "force" and mode(info(0.69, 0.9)) == "held"
    assert mode(yes, opener=object()) == mode(yes, on=False) == mode(None) == "skip"
    assert mode(yes, tuning={"gifs_on": False}) == "skip" and mode(yes, tuning={"gif_pct": 0}) == "held"
    assert mode(ij.Info({}, None, [], "sensitive", 0.9, 0.9)) == "skip"
    kept = sum(mode(yes, tuning={"gif_pct": 40}, fan=i) == "force" for i in range(1000))
    assert 330 < kept < 470, kept
    good = {"gif_fits": 0.7, "gif_alone": 0.2, "upset_now": 0.1, "sexual_now": 0.3}
    ns = lambda d: SimpleNamespace(nouls={q: SimpleNamespace(noul=v) for q, v in d.items()})  # noqa: E731
    assert ij._gif_probs(ns(good)) == (0.7, 0.2, 0.1, 0.3)
    for bad in ({}, {"gif_fits": 0.7}, {**good, "gif_fits": "x"}, {**good, "gif_alone": float("nan")},
                {k: v for k, v in good.items() if k != "upset_now"}, {**good, "sexual_now": 1.5}):
        assert ij._gif_probs(ns(bad)) == (None, None, None, None), bad
    from automations._router_jev import QUESTIONS as RQ
    assert ij.GIF_GUARDS["sexual_now"] == RQ["sexual_now"]
    assert set(ij.GIF_GUARDS) == {"upset_now", "sexual_now"} and set(ij.GIF_QS) == {"gif_fits", "gif_alone"}


def case_gif_ladder_settings():
    assert (DEFAULTS.gif_ladder, DEFAULTS.gif_only_pct) == ((0.7, 0.8, 0.9), 5)
    s = Settings.from_steps({"tuning": {"gif_ladder": [0.4, 0.6], "gif_only_pct": 0}})
    assert (s.gif_ladder, s.gif_only_pct) == ((0.4, 0.6), 0)
    assert Settings.from_steps({"tuning": s.to_json()}) == s
    for bad in ([], [0.5] * 6, [1.2], [-0.1], ["x"], 0.7, None, [True], [float("nan")]):
        assert Settings.from_steps({"tuning": {"gif_ladder": bad}}).gif_ladder == DEFAULTS.gif_ladder, bad
        if bad is not None:
            assert "gif_ladder" in ws.validate({"gif_ladder": bad}), bad
    assert ws.validate({"gif_ladder": [0.4, 0.8, 0.95]}) == {}
    assert ws.limits_json()["ladder_max"] == 5 and "gif_first_by" not in ws.limits_json()


def case_legacy_gif_first_by():
    s = Settings.from_steps({"tuning": {"gif_first_by": 4, "gif_only_pct": 0}})
    assert (s.gif_ladder, s.gif_only_pct) == (DEFAULTS.gif_ladder, 0), s
    assert ws.validate({"gif_first_by": 4}) == {} == ws.validate({"gif_first_by": "junk"})
    assert ws.canonical_steps({"turns": 3, "tuning": {"gif_first_by": 4, "gif_pct": 50}}) == {
        "turns": 3, "tuning": {"gif_pct": 50}}
    assert ws.canonical_steps({"history_tail": 9, "tuning": {"gif_first_by": 4}}) == {"tuning": {"history_tail": 9}}
    plain = {"tuning": {"gif_pct": 50}}
    assert ws.canonical_steps(plain) is plain


def case_ladder_gif_table():
    f = lambda sent, fits, ladder=(0.7, 0.8, 0.9), n=3, pct=0: wc.ladder_gif(  # noqa: E731
        sent_n=sent, ladder=ladder, fits=fits, fan_id=7, reply_n=n, only_pct=pct)
    rows = [
        ((0, 0.69), ("held", "#1 needs 0.70, fits 0.69")),
        ((0, 0.7), ("force", "#1, Jev fits 0.70 ≥ 0.70")),
        ((0, 0.91), ("force", "#1, Jev fits 0.91 ≥ 0.70")),
        ((1, 0.78), ("held", "#2 needs 0.80, fits 0.78")),
        ((1, 0.83), ("force", "#2, Jev fits 0.83 ≥ 0.80")),
        ((2, 0.89), ("held", "#3 needs 0.90, fits 0.89")),
        ((2, 0.95), ("force", "#3, Jev fits 0.95 ≥ 0.90")),
        ((3, 0.99), ("skip", "ladder done, 3 sent")),
        ((0, None), ("skip", "no Jev")),
        ((0, 0.45, (0.4,)), ("force", "#1, Jev fits 0.45 ≥ 0.40")),
        ((1, 0.99, (0.4,)), ("skip", "ladder done, 1 sent")),
    ]
    for args, want in rows:
        assert f(*args) == want, (args, f(*args))
    assert f(0, 0.99, pct=100) == ("force", "#1, Jev fits 0.99 ≥ 0.70"), "first GIF never alone"
    assert f(1, 0.99, pct=100)[0] == "force_solo"
    hits = sum(wc.ladder_gif(sent_n=1, ladder=(0.1, 0.1), fits=0.9, fan_id=7, reply_n=n, only_pct=5)[0]
               == "force_solo" for n in range(2, 4002))
    assert 120 < hits < 290, hits
    assert wc.gif_mode_when_asking("force_solo", ["name"]) == "force"
    assert wc.gif_mode_when_asking("force_solo", []) == "force_solo"


def case_gif_count():
    from automations.fan_state import put_fan_state
    f = _fan(custom_fields=None)
    assert wc.gif_count(f) == 0 and wc.gif_count(None) == 0
    put_fan_state(f, wc.GIF_KEY, {"sent_at": "2026-12-09T00:00:00"})
    assert wc.gif_count(f) == 1, "old state: sent_at only"
    put_fan_state(f, wc.GIF_KEY, {"sent_at": "2026-12-09T00:00:00", "n": 2})
    assert wc.gif_count(f) == 2


def _gif_turn(*, fan_in="haha ok", kind="standard", rate=None, turns=3, sent=0, fid=1, tuning=None,
              enabled=True, fits=0.95, upset=None, sext=None):
    from automations import _info_jev as ij
    from automations.fan_state import put_fan_state
    f = _fan(custom_fields=None, gather_close_at=None, turn_counter=turns)
    if sent:
        put_fan_state(f, wc.GIF_KEY, {"sent_at": "2026-12-09T00:00:00", "n": sent})
    cfg = SimpleNamespace(account_id="gifcad", sticker_cfg=SimpleNamespace(enabled=enabled, gap_min=0.0),
                          settings=Settings.from_steps({"tuning": tuning or {}}))
    return SimpleNamespace(cfg=cfg, info=ij.Info({}, None, [], kind, fits, None, upset, sext), f=f,
                           c=SimpleNamespace(fan_id=fid, last_in_id="9", last_body=fan_in, rate=rate,
                                             messages=[("out", "hey"), ("in", "so"), ("in", fan_in)]))


def case_gif_eligibility_table():
    fid = 1
    rows = [
        ({}, None, "force"),
        ({"turns": 0}, None, "force"),
        ({"fan_in": "this is a scam, i want a refund", "upset": 0.9}, None, "skip"),
        ({"fan_in": "ur making me so horny rn", "sext": 0.9}, None, "skip"),
        ({"upset": 0.2, "sext": 0.2}, None, "force"),
        ({"kind": "sensitive"}, None, "skip"),
        ({"rate": "chat"}, None, "skip"),
        ({}, object(), "skip"),
        ({"tuning": {"gifs_on": False}}, None, "skip"),
        ({"enabled": False}, None, "skip"),
        ({"fits": None}, None, "skip"),
        ({"fits": 0.6}, None, "held"),
        ({"sent": 1, "tuning": {"gif_only_pct": 0}}, None, "force"),
        ({"sent": 1, "fits": 0.79}, None, "held"),
        ({"sent": 1, "tuning": {"gif_only_pct": 100}}, None, "force_solo"),
        ({"sent": 1, "tuning": {"gif_only_pct": 100}, "fan_in": "wtf", "upset": 0.8}, None, "skip"),
        ({"sent": 1, "tuning": {"gif_only_pct": 100}, "fan_in": "what do u do for fun?"}, None, "force"),
        ({"sent": 3}, None, "skip"),
        ({"sent": 3, "tuning": {"gif_ladder": [0.5] * 4}}, None, "force"),
        ({"fits": 0.45, "tuning": {"gif_ladder": [0.4]}}, None, "force"),
    ]
    for kw, opener, want in rows:
        got = wc._turn_gif_mode(_gif_turn(fid=fid, **kw), opener)
        assert got[0] == want, (kw, got)
    assert wc._turn_gif_mode(_gif_turn(fid=fid), None) == ("force", "#1, Jev fits 0.95 ≥ 0.70")
    assert wc._turn_gif_mode(_gif_turn(fid=fid, kind="sensitive"), None) == ("skip", "sensitive")
    from automations import wcfi_bot
    from automations.fan_state import put_fan_state
    for rated_at, want in ((None, "skip"), ("2026-12-09T00:00:00", "force")):
        t = _gif_turn(fid=fid)
        put_fan_state(t.f, wcfi_bot.STATE_KEY, {"arm": wcfi_bot.BOT, "sent_at": "2026-12-09T00:00:00",
                                                "rated_at": rated_at})
        assert wc._turn_gif_mode(t, None)[0] == want, rated_at
    upset_or_sext = ("u ignored me all day", "this is a scam, i want a refund", "wtf", "send nudes", "fuck me",
                     "ur making me so horny rn")
    for words in ("ok fine", "work sucks today", "ignore the noise lol", *upset_or_sext):
        assert wc.gif_blocked(_gif_turn(fan_in=words, upset=0.1, sext=0.1), None, False) is None, words
    ub, sb = wc.GIF_UPSET_BAR, wc.GIF_SEXT_BAR
    for upset, sext, why in ((ub, 0.0, "upset"), (ub - 0.01, 0.0, None), (0.0, sb, "sext"), (0.0, sb - 0.01, None),
                             (0.9, 0.9, "upset"), (None, None, None)):
        assert wc.gif_blocked(_gif_turn(fan_in="ok", upset=upset, sext=sext), None, False) == why, (upset, sext)
    low = {"tuning": {"gif_ladder": [0.4]}, "fits": 0.95}
    assert wc._turn_gif_mode(_gif_turn(**low, upset=0.9, sext=0.1), None) == ("skip", "upset")
    assert wc._turn_gif_mode(_gif_turn(**low, upset=0.1, sext=0.9), None) == ("skip", "sext")
    assert wc._turn_gif_mode(_gif_turn(**low, upset=0.1, sext=0.1), None)[0] == "force"
    for words in upset_or_sext:
        assert wc._turn_gif_mode(_gif_turn(fan_in=words, fits=None), None) == ("skip", "no Jev"), words
    assert wc._turn_gif_mode(_gif_turn(fan_in="haha ok", fits=0.9, upset=0.1, sext=0.1), None)[0] == "force"


async def case_forced_tag_fallback_and_replace():
    from unittest.mock import patch

    async def fin(raw, **_kw):
        return raw, None

    def turn(voice="her"):
        t = _gif_turn()
        t.cfg = SimpleNamespace(**vars(t.cfg), voice_blocks=SimpleNamespace(voice=voice), strip_emoji_on=False,
                                consistency_on=False, model="m", persona="")
        return t
    rows = [
        ("haha same", "force", "her", ("haha same", "flirty")),
        ("haha same\nSTICKER: laugh", "force", "her", ("haha same", "laugh")),
        ("haha same\nSTICKER: love", "force", "him", ("haha same", "flirty")),
        ("haha same\nSTICKER: nonsense", "force", "her", ("haha same", "flirty")),
        ("haha same", "force_solo", "her", ("", "flirty")),
        ("haha same\nSTICKER: laugh", "force_solo", "her", ("", "laugh")),
        ("haha same\nSTICKER: laugh", "held", "her", ("haha same", None)),
        ("haha same\nSTICKER: laugh", "skip", "her", ("haha same", None)),
    ]
    with patch.object(wc, "finalize_draft", fin):
        for raw, mode, voice, want in rows:
            wc.cat_stickers.restore("gifcad", 1, None)
            got = await wc._turn_tag_and_finalize(turn(voice), raw, mode)
            assert got == want, (raw, mode, voice, got)
        wc.cat_stickers.mark_sent("gifcad", 1, tag="laugh", gif_id="x")
        assert await wc._turn_tag_and_finalize(turn(), "ok\nSTICKER: laugh", "force") == ("ok", "laugh"), \
            "a forced GIF keeps a repeat tag"
        assert await wc._turn_tag_and_finalize(turn(), "ok\nSTICKER: laugh", "skip") == ("ok", None)
        wc.cat_stickers.restore("gifcad", 1, None)


def case_forced_prompt_wording():
    cs = wc.cat_stickers
    assert "MOST replies need NO sticker" in cs.prompt_block("allow")
    for mode in cs.FORCED:
        block = cs.prompt_block(mode)
        assert "MOST replies need NO sticker" not in block and "STICKER: <tag>" in block, mode
    assert "MUST end with a STICKER line" in cs.prompt_block("force")
    assert "it can BE the whole reply" not in cs.prompt_block("force")
    assert "ONLY the STICKER line, no text" in cs.prompt_block("force_solo")
    assert cs.has_gifs("love") and not cs.has_gifs("love", "him") and cs.has_gifs(cs.FALLBACK_TAG, "him")
    assert not cs.has_gifs(None) and not cs.has_gifs("nonsense")


def _legacy_to_json(s: Settings) -> dict:
    return {"max_turns": s.max_turns,
            "questions": [{"key": q.key, "on": q.on, "wording": list(q.wording)} for q in s.questions],
            "style_variants": list(s.style_variants), "breather_variants": list(s.breather_variants),
            "reply_temperature": s.reply_temperature, "reply_max_chars": s.reply_max_chars,
            "history_tail": s.history_tail, "pace_on": s.pace_on, "read_wpm": s.read_wpm,
            "think_s": {k: list(v) for k, v in s.think.items()},
            "gifs_on": s.gifs_on, "gif_pct": s.gif_pct,
            "gif_ladder": list(s.gif_ladder), "gif_only_pct": s.gif_only_pct,
            "emojis_on": s.emojis_on, "emoji_pct": s.emoji_pct, "rate_pic": s.rate_pic,
            "rate_after_exchanges": s.rate_after_exchanges, "rate_discount_pct": s.rate_discount_pct,
            "rate_ask_line": s.rate_ask_line, "rate_discount_caption": s.rate_discount_caption,
            "rate_unclear_line": s.rate_unclear_line, "rate_nopic_asks": s.rate_nopic_asks,
            "rate_nopic_wait_min": s.rate_nopic_wait_min,
            "bot_max_fan_messages": s.bot_max_fan_messages, "old_fan_warmup": s.old_fan_warmup,
            "rate_nopic_caption": s.rate_nopic_caption,
            "rate_reask_line": s.rate_reask_line, "rate_discount_headline": s.rate_discount_headline,
            "bot_opener_pct": s.bot_opener_pct, "bot_opener_lines": list(s.bot_opener_lines),
            "bot_rated_lines": list(s.bot_rated_lines), "welcome_line": s.welcome_line,
            "early_close": s.early_close, "early_close_lead": s.early_close_lead,
            "early_tease_turns": s.early_tease_turns, "haggle_tease_pct": s.haggle_tease_pct,
            "haggle_nudge_on": s.haggle_nudge_on, "haggle_max_nudges": s.haggle_max_nudges,
            "sell_on": s.sell_on, "sell_min": s.sell_min, "sell_max": s.sell_max,
            "sell_pct": s.sell_pct, "personal_caption_on": s.personal_caption_on,
            "personal_ask_on": s.personal_ask_on, "rich_rate_on": s.rich_rate_on,
            "react_first_on": s.react_first_on, "second_discount_when": s.second_discount_when}


def _assert_same_shape(a, b, path=""):
    assert type(a) is type(b), (path, type(a), type(b))
    if isinstance(a, dict):
        assert list(a.keys()) == list(b.keys()), (path, list(a.keys()), list(b.keys()))
        for k in a:
            _assert_same_shape(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list):
        assert len(a) == len(b), (path, len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            _assert_same_shape(x, y, f"{path}[{i}]")
    else:
        assert a == b, (path, a, b)


def case_to_json_matches_legacy_keys_order_and_types():
    custom = Settings.from_steps({"tuning": {
        "max_turns": 7, "reply_temperature": 0.45, "pace_on": False, "gifs_on": False,
        "gif_pct": 25, "gif_ladder": [0.4, 0.8], "emojis_on": True, "emoji_pct": 60,
        "sell_min": 15, "sell_max": 80, "second_discount_when": "ask",
        "style_variants": ["short"], "think_s": {"simple": [1.0, 2.5]},
    }})
    for s in (Settings(), custom):
        _assert_same_shape(s.to_json(), _legacy_to_json(s))


if __name__ == "__main__":
    _harness.run()
