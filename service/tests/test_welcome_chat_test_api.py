#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import base64  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta
from random import Random  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch

from sqlalchemy import delete, func, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import automation_executor as ax  # noqa: E402
import inbound_describe  # noqa: E402
import llm_client  # noqa: E402
import llm_providers  # noqa: E402
import permissions  # noqa: E402
import welcome_chat_test_api as api  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import cat_stickers  # noqa: E402
from automations import pic_rating, wcfi_bot, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AccountAiConfig, AutomationRule, AutomationRun  # noqa: E402
from llm_client import LLMCapExceeded  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
OWNER_A = fx.login_owner("agency_a_owner")
TURN = "/admin/welcome-chatter/test/turn"
REPLY = "omg hiii how old are u btw?"
_SNAPSHOT = ("fans", "skip_list", "messages", "fan_lease", "scheduled_jobs", "vault_sends", "account_ai_config")


def _db(fn):
    return asyncio.run(fn())


class FakeLLM:
    def __init__(self, reply: str = REPLY, extract: dict | None = None, cap: bool = False):
        self.reply, self.extract, self.cap = reply, extract or {}, cap
        self.calls: list[dict] = []

    async def __call__(self, **kw):
        self.calls.append(kw)
        if self.cap:
            raise LLMCapExceeded(kw.get("account_id"), 100, 200)
        if kw.get("response_format"):
            return SimpleNamespace(content=json.dumps(self.extract), parsed=self.extract, call_id=1)
        reply = self.reply.pop(0) if isinstance(self.reply, list) else self.reply
        return SimpleNamespace(content=reply, call_id=1)

    def writer_systems(self) -> list[str]:
        return [c["messages"][0]["content"] for c in self.calls if not c.get("response_format")]


async def _snapshot() -> dict:
    out = {}
    async with get_session() as s:
        for t in _SNAPSHOT:
            out[t] = [tuple(r) for r in (await s.execute(text(f"SELECT * FROM {t}"))).all()]
        out["automation_runs"] = (await s.execute(select(func.count()).select_from(AutomationRun))).scalar_one()
    return out


def _rule(steps: dict | None, enabled: bool = False) -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(AutomationRule).where(AutomationRule.account_id == A))
            if steps is not None:
                s.add(AutomationRule(account_id=A, name="Welcome chat", kind="welcome_chatter_for_info",
                                     trigger_json="{}", steps_json=json.dumps(steps), is_enabled=enabled))
    _db(go)


def _post(body: dict, llm: FakeLLM | None = None, client=OWNER_A):
    llm = llm or FakeLLM()
    real_chat, real_make = llm_client.chat, ax._make_client

    def no_client(*_a, **_k):
        raise AssertionError("the test chat built an OF client")
    llm_client.chat, ax._make_client = llm, no_client
    before = _db(_snapshot)
    try:
        r = client.post(TURN, json=body)
    finally:
        llm_client.chat, ax._make_client = real_chat, real_make
    assert _db(_snapshot) == before, "the test chat wrote a fan/skip/message/lease/job row"
    return r, llm


def _body(messages=(), fan_state=None, chat_id="c1", aid=A) -> dict:
    return {"account_id": aid, "chat_id": chat_id,
            "messages": [{"dir": d, "text": t} for d, t in messages], "fan_state": fan_state or {}}


PPV = {"closing_ppv_media_ids": [11, 12], "closing_ppv_text": "a lil gift 😘",
       "closing_ppv_price_cents": 1500, "max_fan_messages": 3}


def case_opener_on_empty_chat():
    _rule(PPV)
    r, llm = _post(_body())
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is False and got["parts"], got
    assert got["fan_msg_n"] == 0 and got["cutoff"] == 3, got
    assert [c["purpose"] for c in llm.calls] == [api.PURPOSE], [c["purpose"] for c in llm.calls]
    assert all(c["fan_id"] < 0 for c in llm.calls), llm.calls
    assert got["fan_state"]["turn_counter"] == 1, got["fan_state"]


def case_turn_extracts_facts_and_records_the_ask():
    _rule(PPV)
    msgs = [("out", "heyy"), ("in", "hey im mike, from texas")]
    r, llm = _post(_body(msgs), FakeLLM(extract={"real_name": "Mike", "home_country": "USA"}))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is False and got["parts"], got
    st = got["fan_state"]
    assert st["real_name"] == "Mike" and st["home_country"] == "USA", st
    assert got["facts"] == {"real_name": "Mike", "home_country": "USA"}, got["facts"]
    assert [c["purpose"] for c in llm.calls] == [api.PURPOSE, api.PURPOSE], llm.calls
    assert got["fan_msg_n"] == 1, got
    assert set(st["questions_asked"]) <= {"age", "job", "hobbies", "city", "recent_events", "boobs_ass"}, st
    r2, _ = _post(_body([*msgs, ("out", "nice"), ("in", "im 31")], fan_state=st),
                  FakeLLM(extract={"his_age": "31"}))
    assert r2.status_code == 200, r2.text
    st2 = r2.json()["fan_state"]
    assert (st2["real_name"], st2["his_age"], st2["turn_counter"]) == ("Mike", "31", 2), st2


def _jev(info):
    async def ask(st, account_id, offered, *, timeout_s, lead=False, wide=False, kind=False, recent=False,
                  gif=False):
        if info is None:
            raise ij.GateError("no TypeSafe key")
        return info
    return ask


def case_turn_returns_the_timing_split():
    _rule(PPV)
    info = ij.Info({f: 0.9 if f == "his_age" else 0.1 for f in wc._EXTRACT_FIELDS}, "occupation", ["his_age"],
                   "sensitive")
    msgs = [("out", "heyy"), ("in", " ".join(["word"] * 20) + " im 31")]
    real, ij.ask = ij.ask, _jev(info)
    try:
        t0 = time.monotonic()
        r, llm = _post(_body(msgs), FakeLLM(extract={"his_age": "31"}))
        took = time.monotonic() - t0
    finally:
        ij.ask = real
    assert r.status_code == 200, r.text
    turn = r.json()["turn"]
    pace = turn["pace"]
    anchor = f"pace:{api.test_fan_id('welcome:c1')}:test{len(msgs) - 1}"
    assert pace["on"] is True and pace["kind"] == "sensitive", pace
    assert pace["think_s"] == round(Random(anchor).uniform(10, 30), 2), pace
    assert pace["read_s"] == round(22 / 200 * 60, 2) and pace["target_s"] >= 16, pace
    assert abs(pace["hold_s"] - max(0.0, pace["target_s"] - pace["spent_s"])) <= 0.02, pace
    assert len(pace["typing_s"]) == len(r.json()["parts"]), pace
    assert took < 10, f"the test route slept the hold ({took:.1f} s)"
    assert turn["jev"] == {"kind": "sensitive", "pick": "occupation", "fired": ["his_age"],
                           "gif_fits": None, "gif_alone": None}, turn
    assert turn["gif"] == {"mode": "skip", "why": "no Jev", "tag": None, "delay_s": None}, turn
    assert turn["extract_ran"] is True and r.json()["facts"]["his_age"] == "31", turn
    assert turn["asked"] in (None, "job"), turn


def case_reply_splits_at_every_comma_and_sentence_end():
    _rule(PPV)
    r, _ = _post(_body([("out", "heyy"), ("in", "hey")]), FakeLLM(reply="omg hiii, im mia. it costs $9.99, how old are u?"))
    got = r.json()
    assert r.status_code == 200 and got["parts"] == ["omg hiii", "im mia", "it costs $9.99", "how old are u?"], got
    assert len(got["typing_s"]) == 4 and got["typing_s"] == got["turn"]["pace"]["typing_s"], got


def case_turn_without_jev_extracts_every_turn():
    _rule(PPV)
    real, ij.ask = ij.ask, _jev(None)
    try:
        r, llm = _post(_body([("out", "heyy"), ("in", "hey whats up")]))
    finally:
        ij.ask = real
    assert r.status_code == 200, r.text
    turn = r.json()["turn"]
    assert turn["jev"] is None and turn["extract_ran"] is True and turn["pace"]["kind"] == "standard", turn
    assert [c for c in llm.calls if c.get("response_format")], "Jev down: the extract must still run"


def case_turn_skips_extract_when_jev_sees_nothing_new():
    _rule(PPV)
    info = ij.Info({f: 0.1 for f in wc._EXTRACT_FIELDS}, None, [], "simple")
    real, ij.ask = ij.ask, _jev(info)
    try:
        r, llm = _post(_body([("out", "heyy"), ("in", "lol")]))
    finally:
        ij.ask = real
    assert r.status_code == 200, r.text
    assert r.json()["turn"]["extract_ran"] is False, r.json()["turn"]
    assert not [c for c in llm.calls if c.get("response_format")], llm.calls


def case_cutoff_closes_with_the_ppv():
    _rule(PPV)
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    r, llm = _post(_body(msgs))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is True and got["reason"] == "cutoff", got
    assert got["closing_ppv"] == {"text": "a lil gift 😘", "price_cents": 1500, "media_ids": [11, 12],
                                  "offer": None, "why": "", "bundle": None}, got
    assert llm.calls == [], llm.calls


def case_cutoff_shows_the_offer_and_price_the_close_would_pick():
    from unittest.mock import patch
    from automations import wcfi_offers as wo
    _rule({**PPV, "closing_offers": [{"label": "feet", "ref": "vf:7", "caption": "feet for u"}],
           "closing_prices": [95, 145], "bundle_photos": 0, "bundle_videos": 0})

    async def folder(_aid, ref):
        return [31, 32] if ref == "vf:7" else []

    async def no_dupes(_aid):
        return []

    async def pick(thread, facts, labels, aid, *, timeout_s):
        assert labels == ["feet"] and thread[-1] == {"from": "fan", "text": "pretty good thanks"}, (labels, thread)
        return 0, "offer_1", 0.8
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    with patch.object(wo, "folder_media", folder), patch.object(wo, "dupe_groups", no_dupes), \
            patch.object(ij, "pick_offer", pick):
        r, _ = _post(_body(msgs))
    assert r.status_code == 200, r.text
    ppv = r.json()["closing_ppv"]
    fan_id = api.test_fan_id("welcome:c1")
    assert ppv == {"text": "feet for u", "media_ids": [31, 32], "offer": "feet", "why": "Jev feet (0.80)",
                   "price_cents": 1500, "bundle": None}, ppv


def case_cutoff_shows_the_bundle_counts_and_caption():
    from unittest.mock import patch
    from automations import wcfi_bundle as wb
    from automations import wcfi_offers as wo
    _rule({**PPV, "closing_offers": [{"label": "feet", "refs": ["vf:7", "of:8"], "caption": "feet for u"}],
           "bundle_photos": 12, "bundle_videos": 2})
    folders = {"vf:7": list(range(100, 110)), "of:8": [*range(200, 205), 300, 301]}

    async def folder(_aid, ref):
        return folders.get(ref, [])

    async def no_dupes(_aid):
        return []

    async def items(_aid, ids):
        return {m: wb.Tease("video" if m >= 300 else "photo", f"look {m}") for m in ids}

    async def pick(thread, facts, labels, aid, *, timeout_s):
        return 0, "offer_1", 0.9
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    with patch.object(wo, "folder_media", folder), patch.object(wo, "dupe_groups", no_dupes), \
            patch.object(wb, "tease_items", items), patch.object(ij, "pick_offer", pick):
        r, llm = _post(_body(msgs))
    assert r.status_code == 200, r.text
    ppv = r.json()["closing_ppv"]
    fan_id = api.test_fan_id("welcome:c1")
    assert ppv["bundle"] == {"photos": 12, "videos": 2} and len(ppv["media_ids"]) == 14, ppv
    assert set(range(100, 110)) <= set(ppv["media_ids"]) and {300, 301} <= set(ppv["media_ids"]), ppv
    assert ppv["price_cents"] == wo.price_arm([9500, 14500], fan_id), ppv
    assert ppv["text"] == wb.render("feet for u", 12, 2, list(wb.FALLBACK_LINES)), ppv
    assert ppv["why"].startswith("Jev feet (0.90), bundle 12 pics + 2 vids, caption template"), ppv
    assert [c["purpose"] for c in llm.calls] == [wb.PURPOSE], llm.calls


def case_results_route_is_owner_scoped():
    r = OWNER_A.get(f"/admin/welcome-chatter/results?account_id={A}")
    assert r.status_code == 200 and r.json() == {"sent": 0, "bought": 0, "arms": [], "price_arms": [], "offers": [], "bundles": [],
                                             "opener_arms": []}, r.text
    assert OWNER_A.get(f"/admin/welcome-chatter/results?account_id={B}").status_code == 403


def case_cutoff_without_ppv_ends_plainly():
    _rule({"max_fan_messages": 3})
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    r, _ = _post(_body(msgs))
    got = r.json()
    assert r.status_code == 200 and got["done"] is True and got["closing_ppv"] is None, got


def case_gathered_closes():
    _rule({**PPV, "max_fan_messages": 50}, enabled=True)
    full = {"real_name": "Mike", "his_age": "31", "home_country": "USA", "home_city": "Austin",
            "occupation": "chef", "hobbies": "golf", "recent_events": json.dumps(["new job"]),
            "likes_ass": True}
    r, llm = _post(_body([("in", "yeah thats me")], fan_state=full))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is True and got["reason"] == "gathered", got
    assert got["closing_ppv"]["media_ids"] == [11, 12], got
    assert got["facts"]["recent_events"] == "new job" and got["facts"]["likes_ass"] is True, got["facts"]
    assert all(c["purpose"] == api.PURPOSE for c in llm.calls), llm.calls


def case_no_rule_uses_defaults():
    _rule(None)
    r, _ = _post(_body([("in", "hello there you")]))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["cutoff"] == 10, got


def case_no_jev_no_gif():
    _rule(PPV)
    r, llm = _post(_body([("in", "hello there you")]), FakeLLM(reply="hii\nSTICKER: laugh"))
    assert r.status_code == 200, r.text
    assert "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"]
    assert r.json()["parts"] == ["hii"] and r.json()["turn"]["gif"]["why"] == "no Jev", r.json()


class FakeInfoJev:
    def __init__(self, fits, alone, kind="simple"):
        self.fits, self.alone, self.kind = fits, alone, kind
        self.calls: list[dict] = []

    async def system_one(self, state, questions, model=None):
        self.calls.append(questions)
        nouls = {q: SimpleNamespace(noul=0.05) for q in questions if q.startswith("stated_")}
        if "gif_fits" in questions:
            nouls.update(gif_fits=SimpleNamespace(noul=self.fits), gif_alone=SimpleNamespace(noul=self.alone))
        choices = {"reply_kind": SimpleNamespace(choice=self.kind, probabilities={self.kind: 0.9})}
        if "next_question" in questions:
            choices["next_question"] = SimpleNamespace(choice="none", probabilities={"none": 0.9})
        return SimpleNamespace(model=ij.MODEL, nouls=nouls, choices=choices)


def _jev_post(jev, reply, tuning=None, msgs=(("out", "heyy"), ("in", "lol ur funny")), fan_state=None):
    real_client, real_key = ij._client, llm_providers.typesafe_key
    ij._client, llm_providers.typesafe_key = (lambda key: jev), (lambda: "test-key-not-real")
    cat_stickers._last_pick.clear()
    try:
        return _post({**_body(list(msgs), fan_state=fan_state), **({"tuning": tuning} if tuning is not None else {})},
                     FakeLLM(reply=reply))
    finally:
        ij._client, llm_providers.typesafe_key = real_client, real_key


def case_jev_gif_add_rides_after_text():
    _rule(PPV)
    jev = FakeInfoJev(0.9, 0.1)
    r, llm = _jev_post(jev, "omg ur funny\nSTICKER: laugh")
    assert r.status_code == 200, r.text
    got = r.json()
    assert {"gif_fits", "gif_alone", "reply_kind"} <= set(jev.calls[0]), list(jev.calls[0])
    assert jev.calls[0]["gif_fits"].instructions == ij.GIF_FITS["instructions"]
    assert got["parts"][0] == "omg ur funny" and got["parts"][1]["tag"] == "laugh", got["parts"]
    assert got["parts"][1]["gif"] in cat_stickers._CATALOG["laugh"][1], got["parts"]
    gif = got["turn"]["gif"]
    assert {k: gif[k] for k in ("mode", "why", "tag")} == {"mode": "allow", "why": "Jev fits 0.90, alone 0.10",
                                                           "tag": "laugh"}, gif
    assert gif["delay_s"] == round(wc.gif_delay_s(api.test_fan_id("welcome:c1"),
                                                  got["parts"][1]["gif"]), 2) and 2 <= gif["delay_s"] <= 6, gif
    assert got["turn"]["pace"]["typing_s"] == [0.0], "the GIF after text does not move the first-bubble wait"
    assert got["typing_s"] == [0.0, gif["delay_s"]]
    assert got["turn"]["jev"]["gif_fits"] == 0.9, got["turn"]
    sys = llm.calls[-1]["messages"][0]["content"]
    assert "CAT STICKER" in sys and "reply with ONLY the STICKER line" not in sys, sys[-600:]


def case_jev_gif_alone_is_solo():
    _rule(PPV)
    r, llm = _jev_post(FakeInfoJev(0.9, 0.7), "STICKER: laugh", msgs=(("out", "heyy"), ("in", "lol whats up?")))
    got = r.json()
    assert r.status_code == 200 and got["turn"]["gif"]["mode"] == "solo", r.text
    assert len(got["parts"]) == 1 and got["parts"][0]["tag"] == "laugh", got["parts"]
    assert got["turn"]["asked"] is None and "reply with ONLY the STICKER line" in llm.writer_systems()[-1]
    delay = got["turn"]["gif"]["delay_s"]
    assert 2 <= delay <= 6 and got["turn"]["pace"]["typing_s"] == [delay], got["turn"]
    assert got["typing_s"] == [delay]


def case_jev_gif_alone_on_ask_turn_keeps_the_question():
    _rule(PPV)
    llm_replies = ["STICKER: laugh", "haha whats ur name tho?"]
    r, llm = _jev_post(FakeInfoJev(0.9, 0.95), llm_replies)
    got = r.json()
    assert r.status_code == 200, r.text
    assert got["turn"]["gif"]["mode"] == "allow", got["turn"]
    assert got["turn"]["gif"]["why"] == "Jev fits 0.90, alone 0.95, asks a question", got["turn"]
    first, retry = llm.writer_systems()
    assert "CAT STICKER" in first and "reply with ONLY the STICKER line" not in first
    assert "THIS message: if ANY sticker fits" not in first
    assert "CAT STICKER" not in retry, "retry is text-only"
    assert first.split("STYLE FOR")[0] == retry.split("STYLE FOR")[0], "the retry keeps the same ask"
    assert got["parts"][0] == "haha whats ur name tho?" and got["parts"][1]["tag"] == "laugh", got["parts"]
    assert got["turn"]["asked"] == "name", got["turn"]


def case_marker_only_retry_that_fails_keeps_the_gif():
    _rule(PPV)
    r, llm = _jev_post(FakeInfoJev(0.9, 0.1), ["STICKER: laugh", "STICKER: laugh"])
    got = r.json()
    assert r.status_code == 200 and len(llm.writer_systems()) == 2, r.text
    assert [p["tag"] for p in got["parts"]] == ["laugh"] and got["turn"]["asked"] is None, got


def case_forced_first_gif_rides_after_text():
    _rule(PPV)
    k = wc.first_gif_turn(api.test_fan_id("welcome:c1"), 7)
    msgs = (("out", "heyy"), ("in", "lol ur funny"))
    r, llm = _post(_body(msgs, fan_state={"turn_counter": k - 1}), FakeLLM(reply="omg stop"))
    got = r.json()
    assert r.status_code == 200, r.text
    assert got["parts"][0] == "omg stop" and got["parts"][1]["tag"] == cat_stickers.FALLBACK_TAG, got["parts"]
    assert {k: got["turn"]["gif"][k] for k in ("mode", "why")} == {"mode": "force", "why": "first 7"}, got["turn"]
    assert "MUST end with a STICKER line" in llm.writer_systems()[-1]
    assert got["fan_state"]["gif"]["tag"] == cat_stickers.FALLBACK_TAG
    r, _ = _post({**_body((*msgs, ("out", "omg stop"), ("in", "haha")), fan_state=got["fan_state"]),
                  "tuning": {"gif_only_pct": 0}}, FakeLLM(reply="ok u win"))
    assert r.json()["parts"] == ["ok u win"] and r.json()["turn"]["gif"]["mode"] == "skip", "never forced twice"
    r, _ = _post({**_body((*msgs, ("out", "omg stop"), ("in", "haha")), fan_state=got["fan_state"]),
                  "tuning": {"gif_only_pct": 100}}, FakeLLM(reply="ok u win"))
    after = r.json()
    assert after["parts"] == ["ok u win"], "we ask this turn: no GIF-only"
    assert {k: after["turn"]["gif"][k] for k in ("mode", "why")} == {"mode": "allow", "why": "100%, asks a question"}
    asked_3 = (("out", "omg stop, whats ur name?"), ("in", "tom"), ("out", "where u from?"), ("in", "ohio"),
               ("out", "what do u do?"))
    _rule({**PPV, "max_fan_messages": 20})
    r, _ = _post({**_body((*msgs, *asked_3, ("in", "haha")), fan_state=got["fan_state"]),
                  "tuning": {"gif_only_pct": 100}}, FakeLLM(reply="ok u win"))
    after = r.json()
    assert r.status_code == 200 and [p["tag"] for p in after["parts"]] == [cat_stickers.FALLBACK_TAG], after
    assert {k: after["turn"]["gif"][k] for k in ("mode", "why")} == {"mode": "force_solo", "why": "100%"}
    r, _ = _post({**_body((*msgs, *asked_3, ("in", "haha what about u?")), fan_state=got["fan_state"]),
                  "tuning": {"gif_only_pct": 100}}, FakeLLM(reply="ok u win"))
    assert r.json()["parts"] == ["ok u win"], "he asked us: no GIF-only"
    r, _ = _post({**_body(msgs, fan_state={"turn_counter": k - 1}), "tuning": {"gifs_on": False}},
                 FakeLLM(reply="omg stop"))
    assert r.json()["parts"] == ["omg stop"] and r.json()["turn"]["gif"]["why"] == "GIFs off", r.json()


def case_gif_state_carries_between_turns():
    _rule(PPV)
    r, _ = _jev_post(FakeInfoJev(0.9, 0.1), "omg ur funny\nSTICKER: laugh")
    st = r.json()["fan_state"]
    first = r.json()["parts"][1]
    assert st["gif"]["tag"] == "laugh" and st["gif"]["id"] == first["gif"] and st["gif"]["at"], st
    assert (A, api.test_fan_id("welcome:c1")) not in cat_stickers._last_sent, "test chat leaves no process state"
    msgs = (("out", "heyy"), ("in", "lol ur funny"), ("out", "omg ur funny"), ("in", "haha"))
    r, _ = _jev_post(FakeInfoJev(0.9, 0.1), "lol stop\nSTICKER: laugh", msgs=msgs, fan_state=st)
    got = r.json()
    assert got["parts"] == ["lol stop"] and got["fan_state"]["gif"] == st["gif"], "same tag after text is dropped"
    r, _ = _jev_post(FakeInfoJev(0.9, 0.1), "STICKER: laugh", msgs=(("out", "heyy"), ("in", "lol whats up?")),
                     fan_state=st)
    again = r.json()["parts"]
    assert len(again) == 1 and again[0]["gif"] != first["gif"], "a repeat tag gets a fresh clip"

    async def gap(v):
        async with get_session() as s:
            await s.execute(delete(AccountAiConfig).where(AccountAiConfig.account_id == A))
            if v is not None:
                s.add(AccountAiConfig(account_id=A, style_config_json=json.dumps(v)))
    _db(lambda: gap({"cat_sticker_gap_min": 30}))
    try:
        r, _ = _jev_post(FakeInfoJev(0.9, 0.1), "omg\nSTICKER: shocked", msgs=msgs, fan_state=st)
        old = {**st, "gif": {**st["gif"], "at": "2026-01-01T00:00:00"}}
        r_old, _ = _jev_post(FakeInfoJev(0.9, 0.1), "omg\nSTICKER: shocked", msgs=msgs, fan_state=old)
    finally:
        _db(lambda: gap(None))
    assert r.json()["turn"]["gif"]["why"].endswith(", gap") and r.json()["parts"] == ["omg"], r.json()["turn"]
    assert r_old.json()["parts"][1]["tag"] == "shocked", r_old.json()


def case_test_turns_get_their_own_inbound_id():
    ids = [api._candidate(1, [api.Msg(dir=d, text=t) for d, t in m]).last_in_id
           for m in ([("in", "lol")], [("in", "lol"), ("out", "x"), ("in", "lol")], [("in", "lol")])]
    assert ids[0] == ids[2] != ids[1], ids
    _rule({**PPV, "max_fan_messages": 20})
    kept = []
    for n in range(1, 9):
        msgs = [("out", "hey"), ("in", "lol ur funny")] * n
        r, _ = _post({**_body(msgs), "tuning": {"emoji_pct": 50}}, FakeLLM(reply="omg ur funny 😂"))
        kept.append("😂" in r.json()["parts"][0])
    assert any(kept) and not all(kept), ("same text, new turn: the emoji roll rerolls", kept)


def case_jev_gif_force_skips():
    _rule(PPV)
    for jev, tuning, why in ((FakeInfoJev(0.5, 0.9), None, "Jev fits 0.50, alone 0.90"),
                             (FakeInfoJev(0.9, 0.1, kind="sensitive"), None, "sensitive"),
                             (FakeInfoJev(0.9, 0.1), {"gifs_on": False}, "GIFs off"),
                             (FakeInfoJev(0.9, 0.1), {"gif_pct": 0}, "Jev fits 0.90, alone 0.10, 0% roll lost")):
        r, llm = _jev_post(jev, "omg ur funny\nSTICKER: laugh", tuning)
        got = r.json()
        assert r.status_code == 200 and got["parts"] == ["omg ur funny"], (why, r.text)
        assert got["turn"]["gif"] == {"mode": "skip", "why": why, "tag": None, "delay_s": None}, (why, got["turn"])
        assert "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"], why
        if tuning == {"gifs_on": False}:
            assert "gif_fits" not in jev.calls[0], "GIFs off: Jev is not asked"


def case_jev_bad_gif_answer_is_no_gif():
    _rule(PPV)
    r, _ = _jev_post(FakeInfoJev(1.7, 0.1), "omg ur funny\nSTICKER: laugh")
    got = r.json()
    assert r.status_code == 200 and got["parts"] == ["omg ur funny"], r.text
    assert got["turn"]["jev"]["kind"] == "simple" and got["turn"]["gif"]["why"] == "no Jev", got["turn"]


def case_account_switches_win():
    _rule(PPV)

    async def style(v):
        async with get_session() as s:
            await s.execute(delete(AccountAiConfig).where(AccountAiConfig.account_id == A))
            if v is not None:
                s.add(AccountAiConfig(account_id=A, style_config_json=json.dumps(v)))
    _db(lambda: style({"cat_stickers": False, "strip_emojis": True}))
    try:
        jev = FakeInfoJev(0.9, 0.95)
        r, llm = _jev_post(jev, "omg ur funny 😂\nSTICKER: laugh",
                           {"gifs_on": True, "emojis_on": True, "emoji_pct": 100})
    finally:
        _db(lambda: style(None))
    got = r.json()
    assert r.status_code == 200 and got["parts"] == ["omg ur funny"], r.text
    assert got["turn"]["gif"] == {"mode": "skip", "why": "account GIFs off", "tag": None, "delay_s": None}, got["turn"]
    assert "gif_fits" not in jev.calls[0] and "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"]


def case_emojis_off_and_pct():
    _rule(PPV)
    for tuning, kept in (({"emojis_on": False}, False), ({"emoji_pct": 0}, False), ({"emoji_pct": 100}, True),
                         ({}, True)):
        r, _ = _post({**_body([("out", "heyy"), ("in", "lol ur funny")]), "tuning": tuning},
                     FakeLLM(reply="omg ur funny 😂"))
        assert r.status_code == 200, r.text
        assert r.json()["parts"] == (["omg ur funny 😂"] if kept else ["omg ur funny"]), (tuning, r.json()["parts"])


def case_cap_is_429():
    _rule(PPV)
    r, _ = _post(_body([("in", "hello there you")]), FakeLLM(cap=True))
    assert r.status_code == 429 and "limit" in r.json()["detail"], r.text


def case_bad_bodies_422():
    for body in (_body([("in", "hi"), ("out", "hey")]), _body([("in", "x" * 2001)]),
                 {**_body(), "chat_id": "../x"},
                 _body([("in", "hi")] * (api.MAX_MESSAGES + 1))):
        r, llm = _post(body)
        assert r.status_code == 422 and llm.calls == [], r.text


def case_blank_creator_is_422():
    for value in ("", " "):
        r, llm = _post(_body(aid=value))
        assert r.status_code == 422 and not llm.calls, r.text
        r = OWNER_A.get("/admin/welcome-chatter/rules", params={"account_id": value})
        assert r.status_code == 422, r.text


def case_test_day_log_uses_stored_timezone_without_generating():
    async def seed():
        async with get_session() as s:
            row = await s.get(AccountAiConfig, A)
            if row is None:
                row = AccountAiConfig(account_id=A)
                s.add(row)
            old = row.persona, row.timezone, row.style_config_json, row.day_log_json
            row.persona = "I bake bread every morning."
            row.timezone = "UTC"
            row.style_config_json = json.dumps({wc._daylog.DAY_LOG_ENABLED_KEY: True})
            row.day_log_json = None
        return old

    async def restore(old):
        async with get_session() as s:
            row = await s.get(AccountAiConfig, A)
            row.persona, row.timezone, row.style_config_json, row.day_log_json = old

    old = _db(seed)
    try:
        day = {"beats": [{"id": "b1", "slot": wc._daylog.SLOT_KEYS[0], "text": "Baked rye bread"}]}
        r, llm = _post(_body(), FakeLLM(extract=day))
        assert r.status_code == 200 and [c["purpose"] for c in llm.calls] == [api.PURPOSE], r.text

        async def cache(now):
            day["date"] = wc._daylog.local_date_str(0, now)
            async with get_session() as s:
                row = await s.get(AccountAiConfig, A)
                row.day_log_json = json.dumps(day)

        now = datetime.utcnow()
        for cached_at, expected in ((now, True), (now - timedelta(days=1), False)):
            _db(lambda: cache(cached_at))
            with patch.object(wc, "load_clock_tz", return_value=-1440):
                r, llm = _post(_body())
            assert r.status_code == 200 and [c["purpose"] for c in llm.calls] == [api.PURPOSE], r.text
            assert ("Baked rye bread" in llm.calls[0]["messages"][0]["content"]) == expected
    finally:
        _db(lambda: restore(old))


def case_unknown_state_keys_are_dropped():
    _rule(PPV)
    r, _ = _post(_body([("in", "hello there you")], fan_state={"custom_fields": "{}", "gather_close_at": "x"}))
    assert r.status_code == 200, r.text
    assert "custom_fields" not in r.json()["fan_state"], r.json()["fan_state"]


def case_other_agencys_creator_403():
    r, llm = _post(_body(aid=B))
    assert r.status_code == 403 and llm.calls == [], r.text


def case_route_is_gated_by_the_welcome_chat_page():
    assert permissions.route_pages(TURN, "POST") == ("/growth/get-to-know-fans",)
    assert permissions.PAGE_MAP["/growth/get-to-know-fans"][0] == "Welcome chat"


def case_one_turn_per_account_at_a_time():
    api._running.add(A)
    try:
        r, llm = _post(_body(chat_id="different-window"))
    finally:
        api._running.discard(A)
    assert r.status_code == 409 and llm.calls == [], r.text


def case_shared_cutoff_predicate():
    from automations import wcfi_decide
    assert wcfi_decide.past_cutoff(False, 3, 3) and not wcfi_decide.past_cutoff(True, 9, 3)
    assert not wcfi_decide.past_cutoff(False, 2, 3)
    assert wc._asked_after("age", {"age"}) == ["age", "age:2"]


def case_chatter_session_403():
    real = api.agency_chatter
    api.agency_chatter = lambda: object()
    try:
        r, llm = _post(_body())
    finally:
        api.agency_chatter = real
    assert r.status_code == 403 and llm.calls == [], r.text


def _reply_call(llm: FakeLLM) -> dict:
    return next(c for c in llm.calls if not c.get("response_format"))


def _prompt(llm: FakeLLM) -> str:
    return "\n".join(m["content"] for m in _reply_call(llm)["messages"])


def case_fan_name_reaches_the_reply_and_builds_the_nickname():
    _rule(PPV)
    msgs = [("out", "heyy"), ("in", "hey from berlin, im 31")]
    r, llm = _post({**_body(msgs), "fan_name": " Mike "}, FakeLLM(extract={"home_city": "Berlin", "his_age": "31"}))
    assert r.status_code == 200, r.text
    got = r.json()
    assert "name/nickname: Mike" in _prompt(llm)
    assert got["nickname"] == "Mike/Berlin/31", got
    r2, llm2 = _post(_body(msgs))
    assert r2.json()["nickname"] == "" and "name/nickname" not in _prompt(llm2)
    assert _post({**_body(msgs), "fan_name": "x" * 61})[0].status_code == 422


def case_saved_tuning_drives_the_turn():
    _rule({**PPV, "tuning": {"reply_temperature": 0.4, "style_variants": ["ZZSAVED"]}})
    r, llm = _post(_body([("in", "hello there you")]))
    assert r.status_code == 200, r.text
    call = _reply_call(llm)
    assert call["temperature"] == 0.4 and "ZZSAVED" in call["messages"][0]["content"], call


def case_draft_tuning_overrides_saved():
    _rule({**PPV, "tuning": {"reply_temperature": 0.4}})
    body = {**_body([("in", "hello there you")]),
            "tuning": {"reply_temperature": 1.2, "style_variants": ["ZZDRAFT"],
                       "questions": [{"key": "job"}, {"key": "name", "on": False}]}}
    r, llm = _post(body)
    assert r.status_code == 200, r.text
    call = _reply_call(llm)
    sys_prompt = call["messages"][0]["content"]
    assert call["temperature"] == 1.2 and "ZZDRAFT" in sys_prompt, call
    assert "his real name" not in sys_prompt, sys_prompt
    asked = r.json()["fan_state"]["questions_asked"]
    assert asked in ([], ["job"]), asked


def case_draft_default_history_replaces_legacy_history():
    _rule({"history_tail": 40})
    msgs = [("out", f"History message {i:02d}") for i in range(21)]
    with patch.object(ij, "ask", _jev(None)):
        r, llm = _post({**_body([*msgs, ("in", "hello there you")]), "tuning": {}})
    assert r.status_code == 200, r.text
    prompt = _reply_call(llm)["messages"][-1]["content"]
    assert "YOU: History message 01" not in prompt
    assert "YOU: History message 02" in prompt


def case_bad_draft_tuning_422():
    _rule(PPV)
    r, llm = _post({**_body(), "tuning": {"max_turns": 99, "questions": [{"key": k, "on": False} for k in
                                                                          ("name", "age", "location", "job",
                                                                           "hobbies", "recent_events", "boobs_ass")]}})
    assert r.status_code == 422 and llm.calls == [], r.text
    d = r.json()["detail"]
    assert d["error"] == "invalid_tuning" and set(d["fields"]) == {"max_turns", "questions"}, d


def _rule_id() -> int:
    async def go():
        async with get_session() as s:
            return (await s.execute(select(AutomationRule.id).where(AutomationRule.account_id == A))).scalar_one()
    return _db(go)


def case_rule_save_validates_tuning():
    _rule(PPV)
    rid = _rule_id()
    r = OWNER_A.patch(f"/admin/automation-rules/{rid}", json={"payload": {**PPV, "tuning": {"history_tail": 41}}})
    assert r.status_code == 422 and r.json()["detail"]["fields"] == {"history_tail": "must be 1 to 40"}, r.text
    good = {"max_turns": 12, "questions": [{"key": "age", "on": True, "wording": ["how old?"]}]}
    r = OWNER_A.patch(f"/admin/automation-rules/{rid}", json={"payload": {**PPV, "tuning": good}})
    assert r.status_code == 200, r.text
    assert r.json()["payload"]["tuning"] == good, r.json()
    r = OWNER_A.post("/admin/automation-rules", json={
        "account_id": A, "kind": "welcome_chatter_for_info", "name": "x", "every_seconds": 60,
        "payload": {"tuning": {"style_variants": []}}})
    assert r.status_code == 422 and "style_variants" in r.json()["detail"]["fields"], r.text
    huge = {"gif_pct": 10**400, "emoji_pct": -10**400, "max_turns": 10**400}
    r = OWNER_A.patch(f"/admin/automation-rules/{rid}", json={"payload": {**PPV, "tuning": huge}})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == set(huge), r.text
    r, llm = _post({**_body(), "tuning": huge})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == set(huge) and llm.calls == [], r.text


def case_legacy_history_reads_raw_and_canonicalizes_on_save():
    _rule({"history_tail": 33})
    listed = OWNER_A.get("/admin/automation-rules", params={"account_id": A})
    assert listed.status_code == 200, listed.text
    (rule,) = [row for row in listed.json()["rules"] if row["kind"] == wc._PURPOSE]
    assert rule["payload"] == {"history_tail": 33}, rule
    effective = OWNER_A.get("/admin/welcome-chatter/rules", params={"account_id": A})
    assert effective.status_code == 200 and effective.json()["settings"]["history_tail"] == 33, effective.text
    r = OWNER_A.patch(f"/admin/automation-rules/{rule['id']}", json={"payload": rule["payload"]})
    assert r.status_code == 200 and r.json()["payload"] == {"tuning": {"history_tail": 33}}, r.text
    r = OWNER_A.patch(f"/admin/automation-rules/{rule['id']}", json={"payload": {}})
    assert r.status_code == 200 and r.json()["payload"] == {}, r.text


def case_rules_route_renders_effective_settings():
    _rule({**PPV, "tuning": {"questions": [{"key": "hobbies"}, {"key": "name"}, {"key": "boobs_ass", "on": False}],
                             "reply_temperature": 0.5, "breather_variants": ["ZZBREATHE"]}})
    llm = FakeLLM()
    real = llm_client.chat
    llm_client.chat = llm
    try:
        r = OWNER_A.get(f"/admin/welcome-chatter/rules?account_id={A}")
    finally:
        llm_client.chat = real
    assert r.status_code == 200, r.text
    assert llm.calls == [], llm.calls
    got = r.json()
    nodes = {n["id"]: n for n in got["nodes"]}
    assert list(nodes) == ["fan_msg", "jev", "extract", "needed", "done", "offer_pick", "closing", "rate",
                           "bot_opener", "goal", "reply", "chain", "pace", "send"]
    edges = {(e["from"], e["to"]) for e in got["edges"]}
    assert {("done", "goal"), ("goal", "reply"), ("done", "offer_pick"), ("offer_pick", "closing"),
            ("fan_msg", "offer_pick"), ("reply", "chain"), ("fan_msg", "jev"),
            ("jev", "extract"), ("chain", "pace"), ("pace", "send")} <= edges, edges
    jev = str(nodes["jev"]["blocks"])
    assert ij.REPLY_KIND["instructions"] in jev and ij.STATED["stated_his_age"]["instructions"] in jev, jev
    assert {f["key"] for f in nodes["pace"]["flags"]} == {"pace_on", "read_wpm", "think_s"}
    assert not any(e["from"] == "reply" and e["to"] == "done" for e in got["edges"])
    ask = nodes["needed"]["blocks"][0]["items"]
    assert [i.split(":")[0] for i in ask][:2] == ["hobbies", "name"], ask
    assert nodes["needed"]["blocks"][1]["items"] == ["boobs_ass"], nodes["needed"]["blocks"][1]
    reply_sys = nodes["reply"]["blocks"][0]["text"]
    assert reply_sys.index("his hobbies") < reply_sys.index("his real name"), reply_sys
    assert "ZZBREATHE" in str(nodes["goal"]["blocks"]), nodes["goal"]
    assert any(f["key"] == "reply_temperature" and "0.5" in f["label"] for f in nodes["reply"]["flags"])
    assert {f["key"] for f in nodes["done"]["flags"]} == {"max_fan_messages", "max_turns"}
    assert {f["key"] for f in nodes["rate"]["flags"]} == {"rate_pic", "rate_after_exchanges", "rate_discount_pct"}
    assert pic_rating.RATE_PIC["criteria"]["unclear"] in str(nodes["rate"]["blocks"])
    assert ("closing", "rate") in edges
    assert {("done", "bot_opener"), ("bot_opener", "rate")} <= edges, edges
    assert {f["key"] for f in nodes["bot_opener"]["flags"]} == {"bot_opener_pct", "bot_opener_lines",
                                                                 "bot_rated_lines"}
    assert "hahahah im a bot" in str(nodes["bot_opener"]["blocks"]), nodes["bot_opener"]
    assert got["settings"]["reply_temperature"] == 0.5, got["settings"]
    assert OWNER_A.get(f"/admin/welcome-chatter/rules?account_id={B}").status_code == 403


RATING = "omg ok wow 😳\nthat's honestly so nice\nlove how thick it looks\n9/10 easy"
MSGS5 = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
         ("in", "pretty good thanks")]
STEP = {"close_n": 5, "price_cents": 1500, "media_ids": [11, 12]}
FIELDS = {"length_band": "unclear", "girth": "thick", "circumcised": "cut", "state": "hard", "balls": "shaved",
          "pubes": "trimmed", "photo_quality": "clear", "stands_out": ["veins"]}


def _jpeg() -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 150, 120)).save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class _Rate:
    def __init__(self, bucket: str | None = "big", keys: bool = True, probs: dict[str, float] | None = None,
                 fields: dict | None = None, face: dict | None = None, desc: str = "a close-up of an erect penis"):
        self.bucket, self.keys, self.probs, self.desc = bucket, keys, probs, desc
        self.face = face or {"face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a"}
        self.fields = fields or (pic_rating.blank_fields() if bucket in pic_rating.TRUST_READ else FIELDS)
        self.judged: list[tuple[str, str]] = []
        self.described: list[str] = []

    def __enter__(self):
        self.real = (pic_rating.keys_ready, pic_rating.classify, pic_rating.read_pic)

        async def keys(_aid):
            return self.keys

        async def classify(_aid, image, desc, words):
            assert isinstance(image, bytes) and image, image
            self.judged.append((desc, words))
            if self.bucket is None:
                from automations._router_jev import GateError
                raise GateError("down")
            return self.bucket, self.probs or {self.bucket: 0.8}

        async def read(_aid, image, *, fan_id, words, purpose):
            self.described.append(purpose)
            return pic_rating.PicRead(self.desc, dict(self.fields), pic_rating.READ_MODEL,
                                      raw={"description": self.desc, **self.fields}, face=self.face)
        pic_rating.keys_ready, pic_rating.classify, pic_rating.read_pic = keys, classify, read
        return self

    def __exit__(self, *_):
        pic_rating.keys_ready, pic_rating.classify, pic_rating.read_pic = self.real


def _step(msgs, rate, **extra) -> dict:
    return {**_body(msgs, fan_state={"rate": rate}), **extra}


def case_rate_close_keeps_the_chat_going():
    _rule(PPV)
    with _Rate():
        r, llm = _post(_body(MSGS5))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [], got
    assert got["closing_ppv"]["price_cents"] == 1500 and llm.calls == [], got
    assert got["fan_state"]["rate"] == {**STEP, "asked_n": None, "reasked": False}, got["fan_state"]
    assert got["rate"]["step"] == "chat" and got["rate"]["after"] == 2, got["rate"]


def case_rate_off_without_keys_or_toggle():
    _rule(PPV)
    with _Rate(keys=False):
        assert _post(_body(MSGS5))[0].json()["done"] is True
    _rule({**PPV, "tuning": {"rate_pic": False}})
    with _Rate():
        assert _post(_body(MSGS5))[0].json()["done"] is True


def case_rate_chat_then_ask_then_no_pic():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice")]
    with _Rate():
        r, llm = _post(_step(msgs, STEP))
    got = r.json()
    assert got["done"] is False and got["parts"] and got["rate"]["step"] == "chat", got
    assert got["rate"]["turns"] == 1 and got["fan_state"]["rate"]["asked_n"] is None, got
    msgs += [("out", "hehe"), ("in", "so what else")]
    with _Rate():
        r, llm = _post(_step(msgs, STEP))
    got = r.json()
    assert got["parts"] == ["send me a pic of ur dick and ill rate it 😏"], got
    assert llm.calls == [] and got["fan_state"]["rate"] == {**STEP, "asked_n": 9, "reasked": False}, got
    assert got["rate"]["asked"] is True and got["rate"]["turns"] == 0, got["rate"]
    assert got["typing_s"] == [0.0] and "turn" not in got, got
    msgs += [("out", got["parts"][0]), ("in", "haha no"), ("out", "aw"), ("in", "nah")]
    with _Rate():
        r, _ = _post(_step(msgs, {**STEP, "asked_n": 9}))
    got = r.json()
    assert got["done"] is True and got["reason"] == "no_pic" and got["closing_ppv"] is None, got


def case_rate_pic_before_ask_rates_and_discounts():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "here u go")]
    with _Rate("big") as fake:
        r, llm = _post(_step(msgs, STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    got = r.json()
    assert r.status_code == 200, r.text
    assert got["done"] is True and got["reason"] == "rated", got
    assert len(got["parts"]) == 1 and got["parts"][0].count("\n") >= 2, got["parts"]
    assert got["rate"]["bucket"] == "big" and "penis" in got["rate"]["desc"], got["rate"]
    assert got["rate"]["discount_ppv"] == {"text": "ok u get 60% off cause i like ur dick 😈", "price_cents": 600,
                                           "media_ids": [11, 12], "pct": 60}, got["rate"]
    assert fake.described == [inbound_describe.PURPOSE_TEST] and fake.judged[0][1] == "here u go", fake.judged
    assert [c["purpose"] for c in llm.calls] == [api.PURPOSE], llm.calls


def case_rate_photo_reader_gets_all_words_in_the_fan_turn():
    _rule(PPV)
    messages = [*MSGS5, ("out", "gift"), ("in", "first words"), ("in", "photo caption")]
    with _Rate("big") as fake:
        r, _ = _post(_step(messages, STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    assert r.json()["reason"] == "rated", r.text
    assert fake.judged[0][1] == "first words\nphoto caption", fake.judged


def case_text_only_time_keeps_the_normal_test_chat_reply():
    _rule(PPV)
    r, _ = _post(_body([("out", "hey"), ("in", "see u at 16:00")]))
    assert r.json()["parts"] == [REPLY], r.text


def case_rate_under_18_words_flag_without_a_reply():
    _rule(PPV)
    with _Rate("big") as fake:
        r, llm = _post(_step([*MSGS5, ("out", "gift"), ("in", "im 16 lol")], STEP, photo=_jpeg()))
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [], got
    assert got["rate"]["desc"] is None and llm.calls == [] and fake.judged == [], got


def case_rate_jev_down_chats_on_without_a_rating():
    _rule(PPV)
    with _Rate(None, fields=pic_rating.blank_fields()) as fake:
        r, llm = _post(_step([*MSGS5, ("out", "gift"), ("in", "pic")], STEP, photo=_jpeg()))
    got = r.json()
    assert got["done"] is False and got["parts"] == [REPLY] and len(fake.judged) == 1, got
    assert got["rate"]["bucket"] is None and got["rate"]["score"] is None, got["rate"]


def case_rate_jev_down_after_a_read_that_saw_a_penis_rates_the_fallback():
    _rule(PPV)
    with _Rate(None):
        r, _ = _post(_step([*MSGS5, ("out", "gift"), ("in", "pic")], STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    got = r.json()["rate"]
    assert got["bucket"] == pic_rating.FALLBACK and got["score"] == pic_rating.SCORES[pic_rating.FALLBACK], got


def case_rate_shows_the_field_grid_score_and_probs():
    _rule(PPV)
    with _Rate("nice"):
        r, _ = _post(_step([*MSGS5, ("out", "gift"), ("in", "rate it")], STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    got = r.json()["rate"]
    assert got["fields"] == FIELDS and got["score"] == 8.5 and got["probs"] == {"nice": 0.8}, got


def case_rate_unclear_asks_once_then_chats_on():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "gift"), ("in", "rate it")]
    with _Rate("unclear"):
        r, llm = _post(_step(msgs, STEP, photo=_jpeg()))
    got = r.json()
    assert got["done"] is False and got["parts"] == [wcfi_settings.RATE_UNCLEAR_LINE] and llm.calls == [], got
    assert got["fan_state"]["rate"] == {**STEP, "asked_n": 7, "reasked": True}, got["fan_state"]
    assert got["rate"]["step"] == "reask" and got["rate"]["bucket"] == "unclear", got["rate"]
    msgs += [("out", got["parts"][0]), ("in", "better?")]
    with _Rate("unclear"):
        got = _post(_step(msgs, got["fan_state"]["rate"], photo=_jpeg()))[0].json()
    assert got["done"] is False and got["parts"] == [REPLY], got


def case_rate_unclear_top_with_a_penis_in_the_read_is_rated():
    _rule(PPV)
    probs = {"unclear": 0.61, "not_dick_pic": 0.2, "cute": 0.08, "nice": 0.05}
    soft = {**pic_rating.blank_fields(), "state": "soft", "pubes": "natural"}
    with _Rate("unclear", probs=probs, fields=soft):
        r, _ = _post(_step([*MSGS5, ("out", "gift"), ("in", "rate it")], STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    got = r.json()
    assert got["reason"] == "rated" and wcfi_settings.RATE_UNCLEAR_LINE not in got["parts"], got
    assert got["rate"]["bucket"] == "cute" and got["rate"]["score"] == 8 and got["rate"]["probs"] == probs, got
    with _Rate("unclear", probs=probs, fields=pic_rating.blank_fields()):
        got = _post(_step([*MSGS5, ("out", "gift"), ("in", "rate it")], STEP, photo=_jpeg()))[0].json()
    assert got["parts"] == [wcfi_settings.RATE_UNCLEAR_LINE] and got["rate"]["step"] == "reask", got


def case_rated_fan_with_an_unclear_pic_is_never_reasked():
    _rule({**PPV, "max_fan_messages": 10})
    old = {"bucket": "cute", "score": 8, "desc": "x", "at": "2026-01-01T00:00:00", "fields": {}}
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "another one")]
    for state in ({"rate": STEP, "ratings": [old]}, {"rate": STEP, "bot": {"asked_n": 1, "rated": True}}):
        with _Rate("unclear"):
            got = _post({**_body(msgs, fan_state=state), "photo": _jpeg()})[0].json()
        assert wcfi_settings.RATE_UNCLEAR_LINE not in got["parts"], (state, got)
        assert (got.get("rate") or {}).get("step") != "reask" and not got["fan_state"]["rate"].get("reasked"), got


BOT_NEW = {"rated_ask": False, "face_reasked": False, "done": False}


def case_bot_unclear_asks_once_for_a_clearer_pic():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*OPENED, *(("out", x) for x in BOT_LINES), ("in", "here")]
    with _Rate("unclear"):
        got = _post({**_body(msgs, fan_state={"bot": {"asked_n": 2}}), "photo": _jpeg()})[0].json()
    assert got["parts"] == [wcfi_settings.RATE_UNCLEAR_LINE] and got["bot"]["step"] == "reask", got
    assert got["fan_state"]["bot"] == {"asked_n": 2, "rated": False, "reasked": True, **BOT_NEW}, got


def case_rate_not_a_dick_pic_chats_on():
    _rule(PPV)
    with _Rate("not_dick_pic"):
        r, llm = _post(_step([*MSGS5, ("out", "gift"), ("in", "my dog lol")], STEP, photo=_jpeg()))
    got = r.json()
    assert got["done"] is False and got["parts"] == [REPLY], got
    assert got["rate"]["bucket"] == "not_dick_pic" and "discount_ppv" not in got["rate"], got


def case_rate_bought_graduates():
    _rule(PPV)
    with _Rate():
        r, llm = _post(_step([*MSGS5, ("out", "gift")], STEP, bought=True))
    got = r.json()
    assert got["done"] is True and got["reason"] == "bought" and llm.calls == [], got


def case_photo_outside_the_rate_steps_chats_on_unrated():
    _rule(PPV)
    with _Rate() as fake:
        r, llm = _post({**_body([("out", "heyy"), ("in", "hi")], chat_id=_chat_of(wcfi_bot.NORMAL)), "photo": _jpeg()})
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [REPLY], r.text
    assert fake.judged == [] and got["rate"] is None and got["bot"] is None, got


BOT_LINES = ["hahahah im a bot", "send me a dic pic and im gonna rate it", "bet bots cant do that lololo"]
OPENED = [("out", "heyy thanks for subbing"), ("in", "hey gorgeous")]


ASKED = [("out", "heyy thanks for subbing"), ("in", "wait r u real?")]


def _chat_of(arm: str) -> str:
    return next(c for c in (f"c{i}" for i in range(1, 500))
                if wcfi_bot.arm_for(api.test_fan_id(f"welcome:{c}"), 50) == arm)


def case_bot_arm_chat_gets_the_lines_like_live():
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_opener_pct": 50}})
    with _Rate():
        r, llm = _post(_body(OPENED, chat_id=_chat_of(wcfi_bot.BOT)))
    got = r.json()
    assert r.status_code == 200 and got["parts"] == BOT_LINES, got
    assert llm.writer_systems() == [], llm.calls
    assert got["fan_state"]["bot"] == {"asked_n": 2, "rated": False, "reasked": False, **BOT_NEW}, got
    assert got["bot"]["step"] == "opener" and got["bot"]["trigger"] == "arm", got
    with _Rate():
        r, llm = _post(_body(OPENED, chat_id=_chat_of(wcfi_bot.NORMAL)))
    assert r.json()["parts"] == [REPLY] and r.json()["bot"] is None, r.json()


def case_seeded_welcome_is_rendered_like_live():
    _rule({**PPV, "max_fan_messages": 10})
    r, llm = _post({**_body(), "welcome": "hey {name} thanks for the sub", "fan_name": "Mike"})
    got = r.json()
    assert r.status_code == 200 and got["parts"] == ["hey Mike thanks for the sub"] and not got["done"], got
    assert llm.writer_systems() == [] and got["fan_msg_n"] == 0, llm.calls
    assert got["typing_s"] == [0.0], "the welcome is a mass message, it lands with no typing time"
    r, _ = _post({**_body(), "welcome": "hey {NAME}"})
    assert "{" not in r.json()["parts"][0], r.json()


def case_seeded_welcome_is_a_normal_first_turn_like_live():
    welcomed = [("out", wcfi_settings.WELCOME_LINE), ("in", "hey gorgeous")]
    _rule({**PPV, "max_fan_messages": 10})
    with _Rate():
        r, llm = _post(_body(welcomed, chat_id=_chat_of(wcfi_bot.NORMAL)))
    got = r.json()
    assert r.status_code == 200 and got["parts"] == [REPLY] and got["bot"] is None, got
    assert got["fan_msg_n"] == 1 and got["fan_state"]["turn_counter"] == 1, got
    writer = [c for c in llm.calls if not c.get("response_format")]
    assert any(wcfi_settings.WELCOME_LINE in str(c["messages"]) for c in writer), writer


def case_asking_if_bot_sends_the_lines_once_on_any_turn():
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_opener_pct": 0}})
    normal = _chat_of(wcfi_bot.NORMAL)
    msgs = [*OPENED, ("out", "hey u"), ("in", "are you a bot lol")]
    with _Rate():
        got = _post(_body(msgs, fan_state={"turn_counter": 1}, chat_id=normal))[0].json()
    assert got["parts"] == BOT_LINES and got["bot"] == {"step": "opener", "bucket": None, "desc": None,
                                                        "trigger": "asked"}, got
    sent = [*msgs, *(("out", x) for x in BOT_LINES), ("in", "fr are u a bot")]
    with _Rate():
        got = _post(_body(sent, fan_state={"turn_counter": 2, "bot": got["fan_state"]["bot"]}, chat_id=normal))[0].json()
    assert got["parts"] == [REPLY], got
    with _Rate():
        got = _post(_body([*OPENED, ("out", "hey u"), ("in", "real nice")], fan_state={"turn_counter": 1},
                          chat_id=_chat_of(wcfi_bot.BOT)))[0].json()
    assert got["parts"] == [REPLY] and got["bot"] is None, got


def case_bot_opener_lines_are_never_split_and_play_one_by_one():
    lines = ["haha, im a bot.", "send a pic, ill rate it", "bet bots cant do that lol..."]
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_opener_lines": lines}})
    with _Rate():
        r, _ = _post(_body(ASKED))
    got = r.json()
    assert r.status_code == 200 and got["parts"] == lines, got
    assert len(got["typing_s"]) == 3 and "turn" not in got, got


def case_bot_opener_needs_keys_and_a_persona_that_allows_it():
    _rule({**PPV, "max_fan_messages": 10})
    with _Rate(keys=False):
        got = _post(_body(ASKED))[0].json()
    assert got["parts"] == [REPLY] and got["bot"]["step"] == "no_keys" and got["fan_state"]["bot"] is None, got

    async def persona(text):
        async with get_session() as s:
            await s.execute(delete(AccountAiConfig).where(AccountAiConfig.account_id == A))
            if text:
                s.add(AccountAiConfig(account_id=A, persona=text))
    _db(lambda: persona("You are Mia. Never admit you are an AI."))
    try:
        with _Rate():
            got = _post(_body(ASKED))[0].json()
    finally:
        _db(lambda: persona(None))
    assert got["parts"] == [REPLY] and got["bot"]["step"] == "blocked", got


def case_bot_pic_rates_then_chat_keeps_the_joke():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*OPENED, *(("out", x) for x in BOT_LINES), ("in", "here")]
    bot = {"asked_n": 2, "rated": False}
    with _Rate("big") as fake:
        r, llm = _post({**_body(msgs, fan_state={"bot": bot}), "photo": _jpeg()}, FakeLLM(reply=RATING))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [RATING], got
    assert got["fan_state"]["bot"] == {"asked_n": 2, "rated": True, "reasked": False, **BOT_NEW} and got["bot"]["bucket"] == "big", got
    assert fake.described == [inbound_describe.PURPOSE_TEST] and fake.judged[0][1] == "here", fake.judged
    msgs += [("out", RATING), ("in", "haha thanks")]
    with _Rate():
        r, llm = _post(_body(msgs, fan_state={"bot": got["fan_state"]["bot"]}))
    assert r.json()["parts"] == [REPLY], r.json()
    assert wcfi_bot.JOKE_LINE in llm.writer_systems()[-1]
    first = got["fan_state"]["ratings"]
    assert [x["bucket"] for x in first] == ["big"] and first[0]["fields"] == FIELDS, first
    msgs += [("out", REPLY), ("in", "and this one")]
    state = {"bot": got["fan_state"]["bot"], "ratings": first}
    for i in range(4):
        with _Rate("nice"):
            r, llm = _post({**_body(msgs, fan_state=state), "photo": _jpeg()}, FakeLLM(reply=RATING))
        again = r.json()
        assert r.status_code == 200 and again["parts"] == [RATING] and again["bot"]["step"] == "rerated", again
        state = {"bot": again["fan_state"]["bot"], "ratings": again["fan_state"]["ratings"]}
        if i == 0:
            user = [c["messages"][1]["content"] for c in llm.calls if not c.get("response_format")][0]
            assert "LAST PIC (you gave it 9/10): a close-up of an erect penis\n" in user, user
            assert "DIFFERENT THIS TIME: (nothing)\n" in user and "ooo u want another rate" in user, user
    ratings = state["ratings"]
    assert len(ratings) == pic_rating.HISTORY_MAX + 1 and ratings[0]["bucket"] == "nice", ratings
    assert "big" not in [x["bucket"] for x in ratings], ratings


def case_bot_under_18_flags_and_not_a_dick_pic_chats_on():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*OPENED, *(("out", x) for x in BOT_LINES), ("in", "im 17 haha")]
    body = {**_body(msgs, fan_state={"bot": {"asked_n": 2}}), "photo": _jpeg()}
    with _Rate("big"):
        r, llm = _post(body)
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [] and llm.calls == [], got
    body["messages"][-1]["text"] = "pic"
    with _Rate("not_dick_pic"):
        got = _post(body)[0].json()
    assert got["done"] is False and got["parts"] == [REPLY] and got["fan_state"]["bot"]["rated"] is False, got


def case_rated_by_the_bot_the_close_never_asks():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    with _Rate():
        r, _ = _post(_body(msgs, fan_state={"rate": STEP, "bot": {"asked_n": 1, "rated": True}}))
    got = r.json()
    assert got["done"] is True and got["reason"] == "no_pic", got


def case_rated_before_a_pic_after_the_close_is_rerated_with_no_second_discount():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "another one")]
    old = {"bucket": "cute", "score": 8, "desc": "an older one", "at": "2026-01-01T00:00:00",
           "fields": {**FIELDS, "state": "soft"}}
    for state in ({"bot": {"asked_n": 1, "rated": True}}, {"ratings": [old]}):
        with _Rate("big") as fake:
            r, llm = _post({**_body(msgs, fan_state={"rate": STEP, **state}), "photo": _jpeg()},
                           FakeLLM(reply=RATING))
        got = r.json()
        assert got["done"] is True and got["reason"] == "rerated" and got["parts"] == [RATING], got
        assert fake.judged and got["rate"]["discount_ppv"] is None, got
    user = [c["messages"][1]["content"] for c in llm.calls if not c.get("response_format")][0]
    assert "DIFFERENT THIS TIME: hard this time (last one soft)\n" in user, user
    assert [x["bucket"] for x in got["fan_state"]["ratings"]] == ["big", "cute"], got["fan_state"]
    dump = got["rate"]["json"]
    assert dump["verdict"] == "rerated" and dump["discount_due"] is False and dump["prev"] == old, dump
    assert "hard this time (last one soft)" in dump["changes"] and dump["history"] == [old], dump


def case_rate_json_carries_the_raw_read_and_every_jev_odd():
    _rule(PPV)
    probs = {"big": 0.7, "huge": 0.2, "nice": 0.1}
    with _Rate("big", probs=probs):
        r, _ = _post(_step([*MSGS5, ("out", "gift"), ("in", "here u go")], STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    dump = r.json()["rate"]["json"]
    assert dump["read"] == {"model": pic_rating.READ_MODEL, "desc": "a close-up of an erect penis", "fields": FIELDS,
                            "raw": {"description": "a close-up of an erect penis", **FIELDS}}, dump["read"]
    assert dump["jev"]["probs"] == {**dict.fromkeys(pic_rating.BUCKETS), **probs}, dump["jev"]
    assert dump["jev"]["choice"] == "big" and dump["jev"]["bucket"] == "big" and dump["score"] == 9, dump
    assert dump["verdict"] == "rated" and dump["reply"] == [RATING] and dump["discount_due"] is True, dump
    assert dump["record"]["bucket"] == "big" and dump["history"] == [] and dump["changes"] == [], dump
    assert set(dump["timings_s"]) == {"judge", "write"} and "base64" not in json.dumps(dump), dump


def case_rated_before_the_bot_arm_and_the_ask_never_come():
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_opener_pct": 50}})
    old = {"bucket": "cute", "score": 8, "desc": "x", "at": "2026-01-01T00:00:00", "fields": {}}
    with _Rate():
        got = _post(_body(OPENED, fan_state={"ratings": [old]}, chat_id=_chat_of(wcfi_bot.BOT)))[0].json()
    assert got["parts"] == [REPLY] and got["bot"] is None, got
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    with _Rate():
        got = _post(_body(msgs, fan_state={"rate": STEP, "ratings": [old]}))[0].json()
    assert got["done"] is True and got["reason"] == "no_pic", got


def case_asking_if_bot_checks_keys_even_with_the_arm_off():
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_opener_pct": 0, "rate_pic": False}})
    with _Rate():
        got = _post(_body(ASKED))[0].json()
    assert got["parts"] == BOT_LINES and got["bot"]["step"] == "opener", got
    with _Rate(keys=False):
        got = _post(_body(ASKED))[0].json()
    assert got["parts"] == [REPLY] and got["bot"]["step"] == "no_keys", got


FACE = {"face_visible": "yes", "face_and_dick_same_photo": "yes", "looks_adult": "yes", "expression": "smile",
        "beard": "beard", "hair": "short"}
OLD = {"bucket": "cute", "score": 8, "desc": "an older one", "at": "2026-01-01T00:00:00", "fields": FIELDS}
RATED_LINES = list(wcfi_settings.BOT_RATED_LINES)


def _rated_ask():
    _rule({**PPV, "max_fan_messages": 10})
    with _Rate():
        got = _post(_body(ASKED, fan_state={"ratings": [OLD]}))[0].json()
    assert got["parts"] == RATED_LINES and got["bot"]["step"] == "rated_ask", got
    bot = got["fan_state"]["bot"]
    assert bot == {"asked_n": 2, "rated": False, "reasked": False, **BOT_NEW, "rated_ask": True}, bot
    return [*ASKED, *(("out", x) for x in RATED_LINES)], bot


def case_rated_fan_asking_if_bot_gets_the_rated_lines_once():
    msgs, bot = _rated_ask()
    with _Rate():
        got = _post(_body([*msgs, ("in", "r u a bot tho")], fan_state={"bot": bot, "ratings": [OLD]}))[0].json()
    assert got["parts"] == [REPLY], got
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_rated_lines": []}})
    with _Rate():
        got = _post(_body(ASKED, fan_state={"ratings": [OLD]}))[0].json()
    assert got["parts"] == [REPLY] and got["bot"] is None, got


def case_rated_ask_waiting_for_the_package_pic_forces_no_gif():
    msgs, bot = _rated_ask()
    k = wc.first_gif_turn(api.test_fan_id("welcome:c1"), 7)
    with _Rate():
        got = _post(_body([*msgs, ("in", "lol ur funny")], fan_state={"bot": bot, "ratings": [OLD], "turn_counter": k - 1}),
                    FakeLLM(reply="omg stop"))[0].json()
    assert got["parts"] == ["omg stop"] and got["turn"]["gif"]["mode"] == "skip", got


def case_rated_ask_package_pic_is_rerated_with_kind_and_face():
    msgs, bot = _rated_ask()
    body = {**_body([*msgs, ("in", "whole package")], fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()}
    with _Rate("big", face=FACE):
        r, llm = _post(body, FakeLLM(reply=RATING))
    got = r.json()
    assert got["parts"] == [RATING] and got["bot"]["step"] == "rerated", got
    seen = {"visible": "yes", "same_photo": "yes", "expression": "smile", "beard": "beard", "hair": "short"}
    dump = got["bot"]["json"]
    assert dump["kind"] == "package" and dump["face"] == seen and dump["discount_due"] is False, dump
    assert got["fan_state"]["ratings"][0]["kind"] == "package" and got["fan_state"]["ratings"][0]["face"] == seen
    assert "looks_adult" not in json.dumps(got), got
    user = [c["messages"][1]["content"] for c in llm.calls if not c.get("response_format")][0]
    assert "HIS FACE IS IN THIS ONE TOO: smiling, a beard, short hair\n" in user, user
    with _Rate("big", face={**FACE, "face_visible": "no", "face_and_dick_same_photo": "no"}):
        got = _post(body, FakeLLM(reply=RATING))[0].json()
    assert got["bot"]["json"]["kind"] == "dick" and got["parts"] == [RATING], got


def case_rated_ask_face_only_reasks_once_then_chats_on():
    msgs, bot = _rated_ask()
    msgs = [*msgs, ("in", "my face")]
    face = {**FACE, "face_and_dick_same_photo": "no"}
    with _Rate("not_dick_pic", face=face):
        got = _post({**_body(msgs, fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()})[0].json()
    assert got["parts"] == [REPLY, RATED_LINES[-1]] and got["bot"]["step"] == "face_reask", got
    bot = got["fan_state"]["bot"]
    assert bot["face_reasked"] is True and bot["done"] is False, bot
    msgs = [*msgs, ("out", REPLY), ("out", RATED_LINES[-1]), ("in", "face again")]
    with _Rate("not_dick_pic", face=face):
        got = _post({**_body(msgs, fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()})[0].json()
    assert got["parts"] == [REPLY] and got["bot"]["step"] == "face_only" and got["fan_state"]["bot"]["done"], got


def case_rated_ask_pic_that_may_show_a_minor_flags():
    msgs, bot = _rated_ask()
    body = {**_body([*msgs, ("in", "both")], fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()}
    with _Rate("big", face={**FACE, "looks_adult": "unsure"}):
        r, llm = _post(body)
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [] and llm.calls == [], got
    with _Rate("big", desc="a photo of a child"):
        got = _post({**_body([*OPENED, *(("out", x) for x in BOT_LINES), ("in", "pic")],
                             fan_state={"bot": {"asked_n": 2}}), "photo": _jpeg()})[0].json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [], got


def case_first_turn_age_disclosure_blocks_test_bot_lines_and_models():
    _rule({**PPV, "max_fan_messages": 10})
    with _Rate("big") as fake:
        r, llm = _post(_body([("out", "hey"), ("in", "I'm 17 r u a bot")]))
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [], got
    assert not llm.calls and not fake.judged


def case_photo_without_a_fan_turn_cannot_call_a_model():
    _rule(PPV)
    with _Rate("big") as fake:
        r, llm = _post(_step([], STEP, photo=_jpeg()))
    assert r.status_code == 422 and not llm.calls and not fake.judged, r.text


if __name__ == "__main__":
    _harness.run()

