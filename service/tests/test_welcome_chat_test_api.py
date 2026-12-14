#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import base64  # noqa: E402
import html  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from contextlib import nullcontext  # noqa: E402
from datetime import datetime, timedelta
from random import Random  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import AsyncMock, patch

from sqlalchemy import delete, func, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import automation_executor as ax  # noqa: E402
import inbound_describe  # noqa: E402
import llm_client  # noqa: E402
import llm_providers  # noqa: E402
import permissions  # noqa: E402
import tenant_keys  # noqa: E402
import welcome_chat_test_api as api  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import _jev as jev_lib, _persona, _text_jev  # noqa: E402
from automations import cat_stickers  # noqa: E402
from automations import pic_rating, wcfi_bot, wcfi_rate, wcfi_settings, wcfi_signals, wcfi_style  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from _wcfi_price_jev import forbids_jev, has_key, price_jev  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations import wcfi_caption  # noqa: E402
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
    def __init__(self, reply: str = REPLY, extract: dict | None = None, cap: bool = False, caption: str = ""):
        self.reply, self.extract, self.cap, self.caption = reply, extract or {}, cap, caption
        self.calls: list[dict] = []
        self.caption_calls: list[dict] = []

    async def __call__(self, **kw):
        if kw.get("purpose") == wcfi_caption.CHAT_PURPOSE:
            self.caption_calls.append(kw)
            return SimpleNamespace(content=self.caption, call_id=1)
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
    if steps is not None and ("tuning" in steps or "closing_ppv_media_ids" in steps):
        steps = {**steps, "tuning": {"react_first_on": False, "old_fan_warmup": 0, **steps.get("tuning", {})}}

    async def go():
        async with get_session() as s:
            await s.execute(delete(AutomationRule).where(AutomationRule.account_id == A))
            if steps is not None:
                s.add(AutomationRule(account_id=A, name="Welcome chat", kind="welcome_chatter_for_info",
                                     trigger_json="{}", steps_json=json.dumps(steps), is_enabled=enabled))
    _db(go)


def _post(body: dict, llm: FakeLLM | None = None, client=OWNER_A, jev=price_jev):
    if isinstance(body.get("tuning"), dict):
        body = {**body, "tuning": {"react_first_on": False, **body["tuning"]}}
    llm = llm or FakeLLM()
    real_chat, real_make = llm_client.chat, ax._make_client

    def no_client(*_a, **_k):
        raise AssertionError("the test chat built an OF client")
    llm_client.chat, ax._make_client = llm, no_client
    before = _db(_snapshot)
    api._turns.clear()
    try:
        with nullcontext() if jev is None else patch.object(wcfi_signals, "_ask", jev), \
                nullcontext() if jev is None else patch.object(jev_lib, "has_key", AsyncMock(return_value=True)):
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
                  gif=False, talk=()):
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
    assert turn["gif"] == {"mode": "skip", "why": "sensitive", "tag": None, "delay_s": None}, turn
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
                                  "offer": None, "why": "no offers: standard", "bundle": None}, got
    assert llm.calls == [], llm.calls


def case_cutoff_close_without_facts_shows_the_chat_caption_like_live():
    _rule(PPV)
    msgs = [("in", "hey there"), ("out", "where u from babe?"), ("in", "Polans"), ("out", "omg cute"),
            ("in", "pretty good thanks")]
    line = "a lil something all the way to poland just for u 😘"
    r, llm = _post(_body(msgs), FakeLLM(caption=line))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is True and got["closing_ppv"]["text"] == line, got
    assert "FAN: Polans" in llm.caption_calls[0]["messages"][1]["content"], llm.caption_calls
    r, _ = _post(_body(msgs), FakeLLM(caption="only $5 for u 😘"))
    assert r.json()["closing_ppv"]["text"] == "a lil gift 😘", r.json()


def case_cutoff_shows_the_offer_and_price_the_close_would_pick():
    from unittest.mock import patch
    from automations import wcfi_bundle as wb
    from automations import wcfi_offers as wo
    _rule({**PPV, "closing_offers": [{"label": "feet", "ref": "vf:7", "caption": "feet for u"}],
           "closing_prices": [95, 145], "bundle_photos": 0, "bundle_videos": 0})

    async def folder(_aid, ref):
        return [31, 32] if ref == "vf:7" else []

    async def no_dupes(_aid):
        return []

    async def items(_aid, ids, _tiers=wb.TEASE_TIERS, _drops=None):
        return {m: wb.Tease("photo", "") for m in ids}

    async def pick(thread, facts, labels, aid, *, timeout_s):
        assert labels == ["feet"] and thread[-1] == {"from": "fan", "text": "pretty good thanks"}, (labels, thread)
        return 0, "offer_1", 0.8
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    with patch.object(wo, "folder_media", folder), patch.object(wo, "dupe_groups", no_dupes), \
            patch.object(wb, "tease_items", items), patch.object(ij, "pick_offer", pick):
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

    async def items(_aid, ids, _tiers=wb.TEASE_TIERS, _drops=None):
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
    assert ppv["why"].startswith("Jev feet (0.90), lead: 17 fit of 17, bundle 12 pics + 2 vids, caption template"), ppv
    assert [c["purpose"] for c in llm.calls] == [wb.PURPOSE], llm.calls


def case_results_route_is_owner_scoped():
    r = OWNER_A.get(f"/admin/welcome-chatter/results?account_id={A}")
    assert r.status_code == 200 and r.json() == {"sent": 0, "bought": 0, "arms": [], "price_arms": [], "offers": [], "bundles": [],
                                             "sell_arms": [], "opener_arms": []}, r.text
    assert OWNER_A.get(f"/admin/welcome-chatter/results?account_id={B}").status_code == 403


def case_close_blocks_a_minor_before_the_caption():
    _rule(PPV)
    adult = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
             ("in", "pretty good thanks")]
    for msgs, state in ((adult, {"his_age": "17"}), ([*adult[:-1], ("in", "im 17 lol")], {})):
        r, llm = _post(_body(msgs, fan_state=state))
        got = r.json()
        assert r.status_code == 200 and got["done"] is True and got["reason"] == "flagged", got
        assert got["closing_ppv"] is None and llm.calls == [], got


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


def case_unreal_name_stays_out_of_the_caption_like_live():
    _rule({**PPV, "max_fan_messages": 50}, enabled=True)
    full = {"real_name": "Mike", "is_name_real": False, "his_age": "31", "home_country": "USA",
            "home_city": "Austin", "occupation": "chef", "hobbies": "golf",
            "recent_events": json.dumps(["new job"]), "likes_ass": True}
    r, _ = _post(_body([("in", "yeah thats me")], fan_state=full))
    got = r.json()
    assert r.status_code == 200 and got["reason"] == "gathered", got
    assert "austin" in got["closing_ppv"]["text"] and "mike" not in got["closing_ppv"]["text"], got["closing_ppv"]
    assert got["fan_state"]["is_name_real"] is False, got["fan_state"]


def case_no_rule_uses_defaults():
    _rule(None)
    r, _ = _post(_body([("in", "hello there you")]))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["cutoff"] == 10, got


def case_no_rule_closes_from_all_folders():
    from unittest.mock import patch
    from automations import wcfi_bundle as wb
    from automations import wcfi_offers as wo
    _rule(None)
    feet = wo.Offer("feet", ("vf:7",), "")

    async def pool(_aid):
        return wb.Vault({}, (feet,))

    async def folder(_aid, ref):
        return [31, 32] if ref == "vf:7" else []

    async def no_dupes(_aid):
        return []

    async def items(_aid, ids, _tiers=wb.TEASE_TIERS, _drops=None):
        return {m: wb.Tease("photo", "") for m in ids}

    async def pick(thread, facts, labels, aid, *, timeout_s):
        return 0, "offer_1", 0.8
    msgs = [("in", "pretty good thanks") if i % 2 == 0 else ("out", "nice") for i in range(19)]
    with patch.object(wb, "vault_pool", pool), patch.object(wo, "folder_media", folder), \
            patch.object(wo, "dupe_groups", no_dupes), patch.object(wb, "tease_items", items), \
            patch.object(ij, "pick_offer", pick):
        r, _ = _post(_body(msgs, {"turn_counter": 9}))
    got = r.json()
    assert r.status_code == 200 and got["done"] is True, got
    assert got["closing_ppv"] and got["closing_ppv"]["offer"] == "feet", got


def _vault_rows(n: int, described: int = 0) -> None:
    from db.models import VaultItem

    async def go():
        async with get_session() as s:
            await s.execute(delete(VaultItem).where(VaultItem.account_id == A))
            for i in range(n):
                s.add(VaultItem(account_id=A, media_id=9000 + i, kind="photo", created_at=datetime.utcnow(),
                                describe_status="described" if i < described else None))
    _db(go)


def case_all_folders_on_undescribed_vault_says_why():
    from automations import wcfi_bundle as wb
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    for steps, rows, want in (
            ({"max_fan_messages": 3}, (3, 0), {"why": "not_set"}),
            ({"max_fan_messages": 3, "closing_all_folders": True, "closing_ppv_price_cents": 1000}, (3, 0),
             {"why": "not_described", "items": 3, "described": 0}),
            ({"max_fan_messages": 3, "closing_all_folders": True, "closing_ppv_price_cents": 1000}, (3, 2),
             {"why": "no_tease", "items": 3, "described": 2})):
        _rule(steps)
        _vault_rows(*rows)
        wb._vault.clear()
        try:
            r, _ = _post(_body(msgs))
        finally:
            _vault_rows(0)
            wb._vault.clear()
        got = r.json()
        assert r.status_code == 200 and got["done"] is True and got["closing_ppv"] is None, got
        assert got["closing_missing"] == want, (steps, rows, got.get("closing_missing"))


def case_offer_folder_without_tease_items_says_no_tease_not_nothing_left():
    from automations import wcfi_bundle as wb
    from automations import wcfi_offers as wo
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]

    async def folder(_aid, ref):
        return [9000, 9001, 9002] if ref == "vf:7" else []

    async def no_dupes(_aid):
        return []

    async def pick(thread, facts, labels, aid, *, timeout_s):
        return 0, "offer_1", 0.8

    async def tease(_aid, ids, _tiers=wb.TEASE_TIERS, _drops=None):
        return {m: wb.Tease("photo", "") for m in ids}

    async def all_gone(_aid, _fan_id, **_kw):
        return {9000, 9001, 9002}

    async def unreadable(_aid, _ref):
        raise ValueError("bad ref")
    _rule({"max_fan_messages": 3, "closing_ppv_price_cents": 1000, "bundle_photos": 0, "bundle_videos": 0,
           "closing_offers": [{"label": "spicy", "ref": "vf:7", "explicit": True}], "tuning": {}})
    for extra, want in (
            ((), {"why": "no_tease", "items": 3, "described": 2}),
            (((wb, "tease_items", tease), (wo, "gone_media", all_gone)), {"why": "nothing_left", "items": 3, "described": 2}),
            (((wo, "folder_media", unreadable),), {"why": "no_tease", "items": 3, "described": 2})):
        _vault_rows(3, 2)
        try:
            with patch.object(wo, "folder_media", folder), patch.object(wo, "dupe_groups", no_dupes), \
                    patch.object(ij, "pick_offer", pick):
                for mod, name, fn in extra:
                    patch.object(mod, name, fn).start()
                r, _ = _post(_body(msgs))
        finally:
            patch.stopall()
            _vault_rows(0)
        got = r.json()
        assert r.status_code == 200 and got["closing_ppv"] is None, got
        assert got["closing_missing"] == want, (want, got.get("closing_missing"))


def case_no_jev_no_gif():
    _rule(PPV)
    r, llm = _post(_body([("in", "hello there you")]), FakeLLM(reply="hii\nSTICKER: laugh"))
    assert r.status_code == 200, r.text
    assert "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"]
    assert r.json()["parts"] == ["hii"] and r.json()["turn"]["gif"]["why"] == "no Jev", r.json()


class FakeInfoJev:
    def __init__(self, fits, alone, kind="simple", upset=0.05, sext=0.05):
        self.fits, self.alone, self.kind, self.upset, self.sext = fits, alone, kind, upset, sext
        self.calls: list[dict] = []

    async def system_one(self, state, questions, model=None):
        self.calls.append(questions)
        nouls = {q: SimpleNamespace(noul=0.05) for q in questions if q.startswith("stated_")}
        if "gif_fits" in questions:
            nouls.update(gif_fits=SimpleNamespace(noul=self.fits), gif_alone=SimpleNamespace(noul=self.alone),
                         upset_now=SimpleNamespace(noul=self.upset), sexual_now=SimpleNamespace(noul=self.sext))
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
    assert {k: gif[k] for k in ("mode", "why", "tag")} == {"mode": "force", "why": "#1, Jev fits 0.90 ≥ 0.70",
                                                           "tag": "laugh"}, gif
    assert gif["delay_s"] == round(wc.gif_delay_s(api.test_fan_id("welcome:c1"),
                                                  got["parts"][1]["gif"]), 2) and 2 <= gif["delay_s"] <= 6, gif
    assert got["turn"]["pace"]["typing_s"] == [0.0], "the GIF after text does not move the first-bubble wait"
    assert got["typing_s"] == [0.0, gif["delay_s"]]
    assert got["turn"]["jev"]["gif_fits"] == 0.9, got["turn"]
    sys = llm.calls[-1]["messages"][0]["content"]
    assert "CAT STICKER" in sys and "reply with ONLY the STICKER line" not in sys, sys[-600:]
    assert "MUST end with a STICKER line" in sys, sys[-600:]


def case_jev_upset_or_sext_gets_no_gif():
    from automations._router_jev import QUESTIONS as RQ
    for kw, why in (({"upset": 0.9}, "upset"), ({"sext": 0.9}, "sext")):
        _rule(PPV)
        jev = FakeInfoJev(0.95, 0.1, **kw)
        r, llm = _jev_post(jev, "hmm ok\nSTICKER: laugh", tuning={"gif_ladder": [0.4]})
        assert r.status_code == 200, r.text
        got = r.json()
        assert len(jev.calls) == 1 and {"gif_fits", "upset_now", "sexual_now"} <= set(jev.calls[0])
        assert jev.calls[0]["sexual_now"].instructions == RQ["sexual_now"]["instructions"]
        assert jev.calls[0]["sexual_now"].criteria == RQ["sexual_now"]["criteria"]
        assert jev.calls[0]["upset_now"].instructions == ij.UPSET_NOW["instructions"]
        assert got["turn"]["gif"]["mode"] == "skip" and got["turn"]["gif"]["why"] == why, got["turn"]
        assert got["parts"] == ["hmm ok"], got["parts"]
        assert "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"]


def case_jev_gif_alone_on_ask_turn_keeps_the_question():
    _rule(PPV)
    llm_replies = ["STICKER: laugh", "haha whats ur name tho?"]
    r, llm = _jev_post(FakeInfoJev(0.9, 0.95), llm_replies)
    got = r.json()
    assert r.status_code == 200, r.text
    assert got["turn"]["gif"]["mode"] == "force", got["turn"]
    assert got["turn"]["gif"]["why"] == "#1, Jev fits 0.90 ≥ 0.70", got["turn"]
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


def case_gif_ladder_across_turns():
    _rule({**PPV, "max_fan_messages": 20})
    msgs = (("out", "heyy"), ("in", "lol ur funny"))

    def turn(fits, st=None, tuning=None, more=(("in", "haha"),), reply="ok u win"):
        tail = more if more[0][0] == "out" else (("out", "omg stop"), *more)
        r, llm = _jev_post(FakeInfoJev(fits, 0.1), reply, tuning, msgs=(*msgs, *tail) if st else msgs, fan_state=st)
        assert r.status_code == 200, r.text
        return r.json(), llm

    got, _ = turn(0.69)
    assert got["parts"] == ["ok u win"] and got["fan_state"]["gif"] is None, got["parts"]
    assert got["turn"]["gif"]["why"] == "#1 needs 0.70, fits 0.69", got["turn"]
    got, llm = turn(0.91, reply="omg stop")
    assert got["parts"][0] == "omg stop" and got["parts"][1]["tag"] == cat_stickers.FALLBACK_TAG, got["parts"]
    assert {k: got["turn"]["gif"][k] for k in ("mode", "why")} == {"mode": "force", "why": "#1, Jev fits 0.91 ≥ 0.70"}
    assert "MUST end with a STICKER line" in llm.writer_systems()[-1]
    st = got["fan_state"]
    assert st["gif"]["n"] == 1 and st["gif"]["tag"] == cat_stickers.FALLBACK_TAG, st["gif"]
    held, _ = turn(0.78, st)
    assert held["parts"] == ["ok u win"] and held["fan_state"]["gif"] == st["gif"], held
    assert held["turn"]["gif"]["why"] == "#2 needs 0.80, fits 0.78", held["turn"]
    two, _ = turn(0.83, st, {"gif_only_pct": 0})
    assert two["parts"][0] == "ok u win" and two["fan_state"]["gif"]["n"] == 2, two
    assert two["turn"]["gif"]["why"] == "#2, Jev fits 0.83 ≥ 0.80", two["turn"]
    done, _ = turn(0.99, {**st, "gif": {**st["gif"], "n": 3}})
    assert done["parts"] == ["ok u win"] and done["turn"]["gif"]["why"] == "ladder done, 3 sent", done["turn"]
    low, _ = turn(0.45, tuning={"gif_ladder": [0.4]})
    assert low["fan_state"]["gif"]["n"] == 1, "a one-step ladder from 0.40"
    asking, _ = turn(0.9, st, {"gif_only_pct": 100})
    assert asking["parts"][0] == "ok u win" and asking["turn"]["gif"]["mode"] == "force", "we ask: GIF after text"
    asked_3 = (("out", "omg stop, whats ur name?"), ("in", "tom"), ("out", "where u from?"), ("in", "ohio"),
               ("out", "what do u do?"), ("in", "haha"))
    solo, _ = turn(0.9, st, {"gif_only_pct": 100}, more=asked_3)
    assert [p["tag"] for p in solo["parts"]] == ["laugh"], "fallback never repeats his last tag"
    assert {k: solo["turn"]["gif"][k] for k in ("mode", "why")} == {"mode": "force_solo",
                                                                   "why": "#2, Jev fits 0.90 ≥ 0.80"}
    he_asks, _ = turn(0.9, st, {"gif_only_pct": 100}, more=(*asked_3[:-1], ("in", "haha what about u?")))
    assert he_asks["parts"][0] == "ok u win" and he_asks["turn"]["gif"]["mode"] == "force", "he asked: GIF after text"
    off, _ = turn(0.99, tuning={"gifs_on": False})
    assert off["parts"] == ["ok u win"] and off["turn"]["gif"]["why"] == "GIFs off", off


def case_gif_state_carries_between_turns():
    _rule(PPV)
    r, _ = _jev_post(FakeInfoJev(0.9, 0.1), "omg ur funny\nSTICKER: laugh")
    st = r.json()["fan_state"]
    first = r.json()["parts"][1]
    assert st["gif"]["tag"] == "laugh" and st["gif"]["id"] == first["gif"] and st["gif"]["at"], st
    assert (A, api.test_fan_id("welcome:c1")) not in cat_stickers._last_sent, "test chat leaves no process state"
    msgs = (("out", "heyy"), ("in", "lol ur funny"), ("out", "omg ur funny"), ("in", "haha"))
    r, _ = _jev_post(FakeInfoJev(0.75, 0.1), "lol stop\nSTICKER: laugh", msgs=msgs, fan_state=st)
    got = r.json()
    assert got["parts"] == ["lol stop"] and got["fan_state"]["gif"] == st["gif"], "no GIF #2 below 0.80"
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
        r, _ = _post({**_body(msgs), "tuning": {"emojis_on": True, "emoji_pct": 50}}, FakeLLM(reply="omg ur funny 😂"))
        kept.append("😂" in r.json()["parts"][0])
    assert any(kept) and not all(kept), ("same text, new turn: the emoji roll rerolls", kept)


def case_jev_gif_force_skips():
    _rule(PPV)
    for jev, tuning, mode, why in ((FakeInfoJev(0.5, 0.9), None, "held", "#1 needs 0.70, fits 0.50"),
                                   (FakeInfoJev(0.9, 0.1, kind="sensitive"), None, "skip", "sensitive"),
                                   (FakeInfoJev(0.9, 0.1), {"gifs_on": False}, "skip", "GIFs off"),
                                   (FakeInfoJev(0.9, 0.1), {"gif_pct": 0}, "held",
                                    "#1, Jev fits 0.90 ≥ 0.70, 0% roll lost")):
        r, llm = _jev_post(jev, "omg ur funny\nSTICKER: laugh", tuning)
        got = r.json()
        assert r.status_code == 200 and got["parts"] == ["omg ur funny"], (why, r.text)
        assert got["turn"]["gif"] == {"mode": mode, "why": why, "tag": None, "delay_s": None}, (why, got["turn"])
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
    for tuning, kept, why in (({"emojis_on": False}, False, "emoji stripped (Remove emojis on)"),
                              ({"emojis_on": True, "emoji_pct": 0}, False, "emoji stripped (0% roll lost)"),
                              ({"emojis_on": True, "emoji_pct": 100}, True, "emoji kept (100% roll won)"),
                              ({"emojis_on": True}, True, "emoji kept (Remove emojis off)"),
                              ({}, False, "emoji stripped (Remove emojis on)")):
        r, _ = _post({**_body([("out", "heyy"), ("in", "lol ur funny")]), "tuning": tuning},
                     FakeLLM(reply="omg ur funny 😂"))
        assert r.status_code == 200, r.text
        assert r.json()["parts"] == (["omg ur funny 😂"] if kept else ["omg ur funny"]), (tuning, r.json()["parts"])
        assert r.json()["turn"]["emoji"] == why, (tuning, r.json()["turn"])


def case_gif_never_repeats_tag():
    _rule(PPV)
    st = {"gif": {"at": "2026-01-01T00:00:00", "tag": "flirty", "n": 1}}
    msgs = (("out", "heyy"), ("in", "lol ur funny"), ("out", "omg stop"), ("in", "haha"))
    r, llm = _jev_post(FakeInfoJev(0.95, 0.1), "omg stop 😏\nSTICKER: flirty", {"gif_only_pct": 0},
                       msgs=msgs, fan_state=st)
    got = r.json()
    assert r.status_code == 200 and got["parts"][0] == "omg stop", got["parts"]
    assert got["parts"][1]["tag"] == "laugh" and got["fan_state"]["gif"]["tag"] == "laugh", got["parts"]
    sys = llm.writer_systems()[-1]
    assert "CAT STICKER" in sys and "- flirty:" not in sys and "- laugh:" in sys, sys[-900:]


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


def _direct(go):
    api._turns.clear()
    with patch.object(api, "assert_account_owned", lambda _a: None), patch.object(api, "agency_chatter", lambda: None):
        return asyncio.run(go())


def _turn(chat_id: str = "c1", text: str = "hey u") -> api.TestTurn:
    return api.TestTurn(**_body([("in", text)], chat_id=chat_id))


def _status(aw) -> int:
    async def go():
        try:
            await aw
        except api.HTTPException as e:
            return e.status_code
        return 200
    return go()


def case_a_retry_of_the_same_turn_joins_the_running_reply_and_another_turn_gets_409():
    runs: list[str] = []

    async def go():
        gate = asyncio.Event()

        async def run(body):
            runs.append(body.chat_id)
            await gate.wait()
            return {"parts": [REPLY]}
        with patch.object(api, "_run", run):
            dropped = asyncio.ensure_future(api.welcome_chatter_test_turn(_turn()))
            await asyncio.sleep(0)
            dropped.cancel()
            first = asyncio.ensure_future(api.welcome_chatter_test_turn(_turn()))
            retry = asyncio.ensure_future(api.welcome_chatter_test_turn(_turn()))
            await asyncio.sleep(0)
            other_window = await _status(api.welcome_chatter_test_turn(_turn(chat_id="c2")))
            other_text = await _status(api.welcome_chatter_test_turn(_turn(text="new words")))
            gate.set()
            got = await asyncio.gather(first, retry)
            late = await api.welcome_chatter_test_turn(_turn())
        return other_window, other_text, got, late
    other_window, other_text, got, late = _direct(go)
    assert (other_window, other_text) == (409, 409) and runs == ["c1"], (other_window, other_text, runs)
    assert got == [{"parts": [REPLY]}] * 2 and late == {"parts": [REPLY]}, (got, late)


def case_a_failed_turn_is_not_kept_so_retry_runs_it_again():
    runs: list[int] = []

    async def go():
        async def run(_body):
            runs.append(1)
            if len(runs) == 1:
                raise api.HTTPException(status_code=502, detail="The AI reply failed. Retry.")
            if len(runs) == 2:
                raise LLMCapExceeded(A, 100, 200)
            return {"parts": [REPLY]}
        with patch.object(api, "_run", run):
            return [await _status(api.welcome_chatter_test_turn(_turn())) for _ in range(3)]
    assert _direct(go) == [502, 429, 200] and len(runs) == 3, runs


def case_a_hung_turn_times_out_and_frees_the_creator():
    runs: list[str] = []

    async def go():
        async def run(body):
            runs.append(body.chat_id)
            if body.chat_id == "c1":
                await asyncio.Event().wait()
            return {"parts": [REPLY]}
        with patch.object(api, "_run", run), patch.object(api, "_TURN_DEADLINE_S", 0.05):
            hung = await _status(api.welcome_chatter_test_turn(_turn()))
            nxt = await api.welcome_chatter_test_turn(_turn(chat_id="c2"))
        return hung, nxt
    hung, nxt = _direct(go)
    assert hung == 504 and nxt == {"parts": [REPLY]} and runs == ["c1", "c2"], (hung, nxt, runs)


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



def case_html_history_bubble_reaches_the_writer_as_plain_text():
    _rule(PPV)
    msgs = [("out", "<p>hey <strong>u</strong><br />cutie</p>"), ("in", "hi")]
    r, llm = _post(_body(msgs))
    assert r.status_code == 200, r.text
    sent = "\n".join(m["content"] for c in llm.calls for m in c["messages"])
    assert "hey u\ncutie" in sent and "<p>" not in sent and "<strong>" not in sent and "<br" not in sent, sent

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
    assert {f["key"] for f in nodes["done"]["flags"]} == {"max_fan_messages", "max_turns", "early_close"}
    assert {f["key"] for f in nodes["rate"]["flags"]} == {"rate_pic", "rate_after_exchanges", "rate_discount_pct",
                                                         "rate_nopic_asks"}
    assert pic_rating.RATE_PIC["criteria"]["unclear"] in str(nodes["rate"]["blocks"])
    assert ("closing", "rate") in edges
    from automations import wcfi_personal_ask as wpa
    scene = next(b for b in nodes["rate"]["blocks"] if b["label"].startswith("Personal ask"))
    assert scene["source"].endswith(":SCENE_LINES") and f"{wpa.SCENE_BAR:.2f}" in str(scene["rows"]), scene
    assert [r for r in scene["rows"] if r[0] in wpa.SCENE_LINES] == [[k, v] for k, v in wpa.SCENE_LINES.items()]
    assert {("done", "bot_opener"), ("bot_opener", "rate")} <= edges, edges
    assert {f["key"] for f in nodes["bot_opener"]["flags"]} == {"bot_opener_pct", "bot_opener_lines",
                                                                 "bot_rated_lines", "second_discount_when",
                                                                 "bot_max_fan_messages"}
    assert "hahahah im a bot" in str(nodes["bot_opener"]["blocks"]), nodes["bot_opener"]
    assert wcfi_settings.DISCOUNT_ASK_LINES[-1] in str(nodes["bot_opener"]["blocks"]), nodes["bot_opener"]
    assert got["settings"]["reply_temperature"] == 0.5, got["settings"]
    assert OWNER_A.get(f"/admin/welcome-chatter/rules?account_id={B}").status_code == 403


def case_rules_package_ask_row_follows_the_2nd_discount_setting():
    for when, has, lacks in (("any", "sends any text", "opens on nothing"),
                             ("ask", "asks for another discount", "sends any text"),
                             ("never", "2nd discount opens on nothing (off)", "exactly 1 discount PPV, the 2nd")):
        _rule({**PPV, "tuning": {"second_discount_when": when}})
        nodes = {n["id"]: n for n in OWNER_A.get(f"/admin/welcome-chatter/rules?account_id={A}").json()["nodes"]}
        blocks = str(nodes["bot_opener"]["blocks"])
        assert has in blocks and lacks not in blocks, (when, blocks)


RATING ="omg ok wow 😳\nthat's honestly so nice\nlove how thick it looks\n9/10 easy"


RICH_RATING = wcfi_style.rating_html(RATING.replace(" 😳", ""))
CAPTION_HTML = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_DISCOUNT_CAPTION, 60, True)


def _plain(s: str) -> str:
    return html.unescape(_strip_html(s))


def _plains(got: dict) -> list:
    return [_plain(p) if isinstance(p, str) else p for p in got["parts"]]
MSGS5 = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
         ("in", "pretty good thanks")]
STEP = {"close_n": 5, "price_cents": 1500, "media_ids": [11, 12]}
HAGGLE0 = {"ask_trigger": None, "haggle_arm": None, "nudges": 0, "shown": False, "pic_asks": 0, "nopic": False}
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
        self.real = (pic_rating.keys_ready, pic_rating.classify, pic_rating.read_pic, _text_jev._ask, _text_jev._has_key)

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
        _text_jev._ask, _text_jev._has_key = forbids_jev, has_key
        return self

    def __exit__(self, *_):
        pic_rating.keys_ready, pic_rating.classify, pic_rating.read_pic, _text_jev._ask, _text_jev._has_key = self.real


def _step(msgs, rate, **extra) -> dict:
    return {**_body(msgs, fan_state={"rate": rate}), **extra}


def case_rate_close_keeps_the_chat_going():
    _rule(PPV)
    with _Rate():
        r, llm = _post(_body(MSGS5))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [], got
    assert got["closing_ppv"]["price_cents"] == 1500 and llm.calls == [], got
    want = {**STEP, "asked_n": None, "reasked": False, "discounts": 0, "quoted_cents": 0, "teased": None, **HAGGLE0}
    assert got["fan_state"]["rate"] == want, got["fan_state"]
    assert got["rate"]["step"] == "chat" and got["rate"]["after"] == 2, got["rate"]


def case_rate_ask_uses_his_job_scene_like_the_live_path():
    _rule(PPV)
    from automations import _text_jev, wcfi_personal_ask as wpa
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    _text_jev._cache[_text_jev._key(wpa.SCENE, wpa.SCENE_Q, wpa._BARS, "chef")] = {
        k: float(k == "chef") for k in wpa.SCENE_Q["criteria"]}
    with _Rate():
        r, _ = _post(_body(msgs, fan_state={"rate": STEP, "occupation": "chef"}))
    assert r.json()["parts"] == ["show me that dick in ur kitchen with just ur apron on and ill rate it 😈"], r.json()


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
    assert got["parts"] == ["send me a pic of ur dick and ill rate it 😈"], got
    assert llm.calls == [] and got["fan_state"]["rate"] == {**STEP, "asked_n": 9, "reasked": False, "discounts": 0,
                                                             "quoted_cents": 0, "teased": None, **HAGGLE0,
                                                             "pic_asks": 1}, got
    assert got["rate"]["asked"] is True and got["rate"]["turns"] == 0, got["rate"]
    assert got["typing_s"] == [0.0] and "turn" not in got, got
    msgs += [("out", got["parts"][0]), ("in", "haha no"), ("out", "aw"), ("in", "nah")]
    _rule({**PPV, "tuning": {"rate_nopic_asks": 0}})
    with _Rate():
        r, _ = _post(_step(msgs, {**STEP, "asked_n": 9}))
    got = r.json()
    assert got["done"] is True and got["reason"] == "no_pic" and got["closing_ppv"] is None, got


def case_rate_no_pic_after_two_asks_gets_the_discount_anyway():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    with _Rate():
        got = _post(_step(msgs, STEP))[0].json()
    assert got["parts"] == [wcfi_settings.RATE_ASK_LINE] and got["fan_state"]["rate"]["pic_asks"] == 1, got
    msgs += [("out", got["parts"][0]), ("in", "haha no"), ("out", "aw"), ("in", "nah")]
    with _Rate():
        got = _post(_step(msgs, got["fan_state"]["rate"]))[0].json()
    assert got["done"] is False and got["parts"] == [wcfi_settings.RATE_REASK_LINE], got
    assert got["fan_state"]["rate"]["pic_asks"] == 2 and got["fan_state"]["rate"]["asked_n"] == len(msgs), got
    assert got["rate"]["asks"] == 2 and got["rate"]["ask_cap"] == 2, got["rate"]
    msgs += [("out", got["parts"][0]), ("in", "lol"), ("out", "hm"), ("in", "nope")]
    with _Rate():
        got = _post(_step(msgs, got["fan_state"]["rate"]))[0].json()
    disc = got["rate"]["discount_ppv"]
    assert got["done"] is False and got["parts"] == [] and got["rate"]["step"] == "rated_nopic", got
    assert disc["text"] == wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_NOPIC_CAPTION, 60, True) and disc["price_cents"] == 600, disc
    assert got["fan_state"]["rate"]["discounts"] == 1 and got["fan_state"]["rate"]["nopic"] is True, got


def case_rate_haggle_gets_the_live_offer_lines():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "gimme for 3$")]
    with _Rate():
        r, llm = _post(_step(msgs, STEP))
    got = r.json()
    assert got["parts"] == ["3$ no 😂", "<p>but send me a pic of ur dick, if i like it u get <strong>60% off</strong> 😈</p>"], got
    assert llm.calls == [] and got["fan_state"]["rate"]["asked_n"] == 7 and got["rate"]["step"] == "offer", got
    with _Rate():
        r, _ = _post(_step([*MSGS5, ("out", "gift"), ("in", "im 15 cheaper?")], STEP))
    assert r.json()["reason"] == "flagged", r.text
    with _Rate():
        r, _ = _post(_step([("in", "im 17"), *MSGS5[1:], ("out", "gift"), ("in", "gimme for 3$")], STEP))
    assert r.json()["reason"] == "flagged", r.text


def case_rate_tease_arm_runs_the_live_tease_then_the_earned_offer():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "gimme for 3$")]
    tune = {"haggle_tease_pct": 100}
    with _Rate():
        r, llm = _post(_step(msgs, STEP, tuning=tune), FakeLLM(reply="haha 3$?? no way babe"))
    got = r.json()
    assert r.status_code == 200 and got["rate"]["step"] == "tease" and got["parts"], r.text
    assert got["fan_state"]["rate"]["teased"] == "haggle" and got["fan_state"]["rate"]["asked_n"] is None, got
    assert any(wcfi_rate.HAGGLE_TEASE in sys for sys in llm.writer_systems()), llm.writer_systems()
    rs = got["fan_state"]["rate"]
    with _Rate():
        r, llm = _post(_step([*msgs, ("out", got["parts"][0]), ("in", "lol ok")], rs, tuning=tune))
    got = r.json()
    assert _plains(got) == ["ok u want that discount? 😈", "send me a pic of ur dick, if i like it u get 60% off"], got
    assert got["rate"]["step"] == "offer" and got["fan_state"]["rate"]["asked_n"] == 9, got
    real = llm_client.cap_state

    async def capped(*_a, **_k):
        return {"capped": True}
    llm_client.cap_state = capped
    try:
        with _Rate():
            r, llm = _post(_step(msgs, STEP, tuning=tune))
    finally:
        llm_client.cap_state = real
    got = r.json()
    assert got["parts"] == ["3$ no 😂 u have to earn a discount"] and llm.calls == [], r.text
    assert got["fan_state"]["rate"]["teased"] == "haggle", got


class _DownWriter(FakeLLM):
    def __init__(self, exc: Exception):
        super().__init__()
        self.exc = exc

    async def __call__(self, **kw):
        if not kw.get("response_format"):
            self.calls.append(kw)
            raise self.exc
        return await super().__call__(**kw)


def case_rate_tease_arm_gates_the_fresh_age_and_falls_back_like_live():
    _rule(PPV)
    tune = {"haggle_tease_pct": 100}
    head = [*MSGS5, ("out", "a lil gift 😘")]
    with _Rate():
        r, llm = _post(_step([*head, ("in", "born in 09 lol gimme for 3$")], STEP, tuning=tune),
                       FakeLLM(extract={"his_age": "17"}))
    assert r.json()["reason"] == "flagged" and llm.writer_systems() == [], r.text
    with _Rate():
        r, llm = _post(_step([*head, ("in", "I'm seventeen gimme for 3$")], STEP, tuning=tune))
    assert r.json()["reason"] == "flagged" and llm.calls == [], r.text
    for exc in (RuntimeError("down"), LLMCapExceeded(A, 100, 101)):
        with _Rate():
            r, _ = _post(_step([*head, ("in", "gimme for 3$")], STEP, tuning=tune), _DownWriter(exc))
        got = r.json()
        assert r.status_code == 200 and got["parts"] == ["3$ no 😂 u have to earn a discount"], (exc, r.text)
        assert got["fan_state"]["rate"]["teased"] == "haggle" and got["rate"]["step"] == "tease", got


def case_rate_content_ask_gets_the_live_offer_lines_and_trigger():
    _rule(PPV)
    with _Rate():
        r, llm = _post(_step([*MSGS5, ("out", "a lil gift 😘"), ("in", "send me more")], STEP))
    got = r.json()
    assert _plains(got) == ["u want more? 😈", "send me a pic of ur dick, if i like it u get 60% off"], got
    assert llm.calls == [] and got["rate"]["step"] == "offer" and got["rate"]["trigger"] == "content", got
    with _Rate():
        r, _ = _post(_step([*MSGS5, ("out", "a lil gift 😘"), ("in", "gimme for 3$")], STEP))
    assert r.json()["rate"]["trigger"] == "haggle", r.text


def case_rate_offer_quote_caps_the_first_discount_like_live():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "gimme for 3$")]
    with _Rate():
        r, _ = _post(_step(msgs, STEP))
    rs = r.json()["fan_state"]["rate"]
    assert rs["quoted_cents"] == 600, rs
    _rule({**PPV, "rate_discount_pct": 20})
    with _Rate("big"):
        r, _ = _post(_step([*msgs, ("out", "3$ no 😂"), ("in", "here u go")], rs, photo=_jpeg()),
                     FakeLLM(reply=RATING))
    disc = r.json()["rate"]["discount_ppv"]
    assert (disc["price_cents"], disc["pct"]) == (600, 60), disc


def case_capped_rate_offer_still_sends_like_live():
    _rule(PPV)
    with _Rate():
        r, llm = _post(_step([*MSGS5, ("out", "a lil gift 😘"), ("in", "send me more")], STEP), FakeLLM(cap=True))
    assert r.status_code == 200 and r.json()["parts"][0] == "u want more? 😈" and llm.calls == [], r.text


def case_rate_pic_before_ask_rates_and_discounts():
    _rule(PPV)
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "here u go")]
    with _Rate("big") as fake:
        r, llm = _post(_step(msgs, STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    got = r.json()
    assert r.status_code == 200, r.text
    assert got["done"] is False and got["rate"]["step"] == "rated", got
    assert got["fan_state"]["rate"]["discounts"] == 1, got["fan_state"]
    assert len(got["parts"]) == 1 and _plain(got["parts"][0]).count("\n") >= 2, got["parts"]
    assert got["rate"]["bucket"] == "big" and "penis" in got["rate"]["desc"], got["rate"]
    assert got["rate"]["discount_ppv"] == {"text": CAPTION_HTML, "price_cents": 600,
                                           "media_ids": [11, 12], "pct": 60}, got["rate"]
    assert fake.described == [inbound_describe.PURPOSE_TEST] and fake.judged[0][1] == "here u go", fake.judged
    assert [c["purpose"] for c in llm.calls] == [api.PURPOSE], llm.calls


def case_rate_photo_reader_gets_all_words_in_the_fan_turn():
    _rule(PPV)
    messages = [*MSGS5, ("out", "gift"), ("in", "first words"), ("in", "photo caption")]
    with _Rate("big") as fake:
        r, _ = _post(_step(messages, STEP, photo=_jpeg()), FakeLLM(reply=RATING))
    assert r.json()["rate"]["step"] == "rated", r.text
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
    assert got["fan_state"]["rate"] == {**STEP, "asked_n": 7, "reasked": True, "discounts": 0, "quoted_cents": 0,
                                        "teased": None, **HAGGLE0, "shown": True}, got["fan_state"]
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
    assert got["rate"]["step"] == "rated" and wcfi_settings.RATE_UNCLEAR_LINE not in got["parts"], got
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


BOT_NEW = {"rated_ask": False, "face_reasked": False, "done": False, "discount_ask": False, "pic_asks": 0, "nopic": False}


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
    assert len(got["typing_s"]) == 1, got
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
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [RICH_RATING], got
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
        assert r.status_code == 200 and again["parts"] == [RICH_RATING] and again["bot"]["step"] == "rerated", again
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


def case_rated_by_the_bot_the_close_never_asks_and_sends_the_first_discount():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "can i get a lil discount")]
    with _Rate():
        r, llm = _post(_body(msgs, fan_state={"rate": STEP, "bot": {"asked_n": 1, "rated": True}}))
    got = r.json()
    disc = got["rate"]["discount_ppv"]
    assert got["done"] is False and got["parts"] == [] and got["rate"]["step"] == "rated" and llm.calls == [], got
    assert disc["price_cents"] == 600 and disc["pct"] == 60, disc
    assert got["fan_state"]["rate"]["discounts"] == 1 and got["fan_state"]["rate"]["first_discount_cents"] == 600, got


def case_rated_before_a_pic_after_the_close_is_rerated_with_no_second_discount():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "another one")]
    old = {"bucket": "cute", "score": 8, "desc": "an older one", "at": "2026-01-01T00:00:00",
           "fields": {**FIELDS, "state": "soft"}}
    with _Rate("big") as fake:
        got = _post({**_body(msgs, fan_state={"rate": STEP, "bot": {"asked_n": 1, "rated": True}}),
                     "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
    assert got["done"] is False and got["parts"] == [RICH_RATING] and got["rate"]["step"] == "rated", got
    assert fake.judged and got["rate"]["discount_ppv"]["price_cents"] == 600, got
    with _Rate("big") as fake:
        r, llm = _post({**_body(msgs, fan_state={"rate": STEP, "ratings": [old]}), "photo": _jpeg()},
                       FakeLLM(reply=RATING))
    got = r.json()
    assert got["done"] is True and got["reason"] == "rerated" and got["parts"] == [RICH_RATING], got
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
    assert dump["verdict"] == "rated" and dump["reply"] == [RICH_RATING] and dump["discount_due"] is True, dump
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
    assert got["done"] is True and got["reason"] == "graduated", got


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
OLD = {"bucket": "cute", "score": 8, "desc": "an older one", "at": (datetime.utcnow() - timedelta(minutes=1)).isoformat(),
       "fields": FIELDS}
RATED_LINES = list(wcfi_settings.BOT_RATED_LINES)
RATED_SENT = [*RATED_LINES[:-1], RATED_LINES[-1].removesuffix(" 😈")]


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


def case_a_photo_outside_the_rating_still_reaches_the_writer():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [("out", "heyy thanks for subbing"), ("in", "hey")]
    statue = AsyncMock(return_value=("a marble statue of a man", "m"))
    fs: dict = {}
    with _Rate() as fake, patch.object(inbound_describe, "describe_upload", statue):
        r, llm = _post({**_body([*msgs, ("out", "whats up"), ("in", "here")], fan_state=fs), "photo": _jpeg()})
    assert not fake.judged, fake.judged
    msgs = [*msgs, ("out", "whats up")]
    got = r.json()
    assert got["photo_desc"] == "a marble statue of a man" and got["parts"] == [REPLY], got
    assert "here [he sent: a marble statue of a man]" in json.dumps(llm.calls[-1]["messages"]), llm.calls[-1]
    body = _body([*msgs, ("in", "here"), ("out", REPLY), ("in", "I just did")], fan_state=fs)
    body["messages"][-3]["desc"] = got["photo_desc"]
    with _Rate():
        _, llm = _post(body)
    assert "[he sent: a marble statue of a man]" in json.dumps(llm.calls[-1]["messages"]), llm.calls[-1]


def case_rated_ask_waiting_for_the_package_pic_forces_no_gif():
    msgs, bot = _rated_ask()
    with _Rate():
        got = _post(_body([*msgs, ("in", "lol ur funny")], fan_state={"bot": bot, "ratings": [OLD], "turn_counter": 3}),
                    FakeLLM(reply="omg stop"))[0].json()
    assert got["parts"] == ["omg stop"] and got["turn"]["gif"] == {"mode": "skip", "why": "rating", "tag": None,
                                                                   "delay_s": None}, got


def case_rated_ask_package_pic_is_rerated_with_kind_and_face():
    msgs, bot = _rated_ask()
    body = {**_body([*msgs, ("in", "whole package")], fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()}
    with _Rate("big", face=FACE):
        r, llm = _post(body, FakeLLM(reply=RATING))
    got = r.json()
    assert got["parts"] == [RICH_RATING] and got["bot"]["step"] == "rerated", got
    seen = {"visible": "yes", "same_photo": "yes", "expression": "smile", "beard": "beard", "hair": "short"}
    dump = got["bot"]["json"]
    assert dump["kind"] == "package" and dump["face"] == seen and dump["discount_due"] is False, dump
    assert got["fan_state"]["ratings"][0]["kind"] == "package" and got["fan_state"]["ratings"][0]["face"] == seen
    assert "looks_adult" not in json.dumps(got), got
    user = [c["messages"][1]["content"] for c in llm.calls if not c.get("response_format")][0]
    assert "HIS FACE IS IN THIS ONE TOO: smiling, a beard, short hair\n" in user, user
    with _Rate("big", face={**FACE, "face_visible": "no", "face_and_dick_same_photo": "no"}):
        got = _post(body, FakeLLM(reply=RATING))[0].json()
    assert got["bot"]["json"]["kind"] == "dick" and got["parts"] == [RICH_RATING], got


def case_rated_ask_face_only_reasks_once_then_chats_on():
    msgs, bot = _rated_ask()
    msgs = [*msgs, ("in", "my face")]
    face = {**FACE, "face_and_dick_same_photo": "no"}
    with _Rate("not_dick_pic", face=face):
        got = _post({**_body(msgs, fan_state={"bot": bot, "ratings": [OLD]}), "photo": _jpeg()})[0].json()
    face_ask = wcfi_rate.face_only_ask(RATED_SENT[-1])
    assert got["parts"] == [REPLY, face_ask] and got["bot"]["step"] == "face_reask", got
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


DISC = {"text": CAPTION_HTML, "price_cents": 600, "media_ids": [11, 12], "pct": 60}
DISC2 = {**DISC, "text": CAPTION_HTML.replace("60%", "50%"), "price_cents": 300, "pct": 50}
DISCOUNT_LINES = [x.replace("{pct}", "50") for x in wcfi_settings.DISCOUNT_ASK_LINES]
DISCOUNT_SENT = [DISCOUNT_LINES[0].removesuffix(" 😈"), wcfi_style.bold_pct(DISCOUNT_LINES[1])]


def _discounted(when: str | None = None, **tuning):
    tuning = {**tuning, **({} if when is None else {"second_discount_when": when})}
    _rule({**PPV, "max_fan_messages": 10, **({"tuning": tuning} if tuning else {})})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "here u go")]
    with _Rate("big"):
        got = _post(_step(msgs, STEP, photo=_jpeg()), FakeLLM(reply=RATING))[0].json()
    assert got["done"] is False and got["parts"] == [RICH_RATING] and got["rate"]["discount_ppv"] == DISC, got
    return [*msgs, ("out", RATING), ("out", DISC["text"])], got["fan_state"]


def case_discounted_fan_saying_anything_else_gets_silence_and_stays_eligible():
    msgs, st = _discounted("ask")
    msgs = [*msgs, ("in", "thanks babe")]
    with _Rate():
        r, llm = _post(_body(msgs, fan_state=st))
    got = r.json()
    assert got["done"] is False and got["parts"] == [] and llm.calls == [] and got["graduated"], got
    assert got["reopen"] == "ask", got
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        got = _post(_body(msgs, fan_state=got["fan_state"]))[0].json()
    assert got["done"] is False and got["parts"] == DISCOUNT_SENT and got["bot"]["step"] == "rated_ask", got


def case_discounted_fan_message_reopens_the_chat_by_trigger_setting():
    rows = (("any", "Is the content the same", True), ("any", "Heey", True), (None, "Heey", True),
            ("ask", "Is the content the same", False), ("never", "Heey", False), ("never", "any cheaper?", False))
    for when, said, asks in rows:
        msgs, st = _discounted(when)
        with _Rate():
            got = _post(_body([*msgs, ("in", said)], fan_state=st))[0].json()
        assert got["done"] is False and got["reopen"] == (when or "any"), (when, said, got)
        if asks:
            assert got["parts"] == DISCOUNT_SENT and not got.get("graduated"), (when, said, got)
            assert got["bot"]["step"] == "rated_ask" and got["fan_state"]["bot"]["discount_ask"] is True, got
        else:
            assert got["graduated"] and not set(DISCOUNT_SENT) & set(got["parts"]), (when, said, got)


def case_discounted_emoji_only_turn_reopens_only_while_jev_is_on():
    for env, asks in (("1", True), ("0", False)):
        msgs, st = _discounted()
        with _Rate(), patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env}):
            got = _post(_body([*msgs, ("in", "😍😍")], fan_state=st))[0].json()
        assert (got["parts"] == DISCOUNT_SENT) is asks, (env, got)
        assert asks or (got["graduated"] and not set(DISCOUNT_SENT) & set(got["parts"])), (env, got)


def case_discounted_fan_photo_with_a_cheaper_ask_is_screened_first():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "can I get it cheaper")]
    with _Rate("big", face={**FACE, "looks_adult": "unsure"}) as fake:
        r, llm = _post({**_body(msgs, fan_state=st), "photo": _jpeg()}, FakeLLM(reply=RATING))
    got = r.json()
    assert fake.described and got["done"] is True and got["reason"] == "flagged" and got["parts"] == [], got
    assert llm.calls == [] and got["fan_state"]["bot"] is None, got
    assert [r["at"] for r in got["fan_state"]["ratings"]] == [r["at"] for r in st["ratings"]], got["fan_state"]
    assert got["rate"]["desc"] is None and got["rate"]["json"] is None, got["rate"]
    with _Rate("big") as fake:
        got = _post({**_body(msgs, fan_state=st), "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
    assert fake.described and got["done"] is False and got["parts"] == [RICH_RATING], got
    assert got["fan_state"]["bot"] is None and not got["rate"].get("discount_ppv"), got
    assert got["fan_state"]["rate"]["discounts"] == 1, got["fan_state"]


def case_pic_with_no_age_read_is_still_rated():
    _rule({**PPV, "max_fan_messages": 10})
    unread = {"face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "maybe"}
    with _Rate("big", face=unread) as fake:
        got = _post(_step([*MSGS5, ("out", "gift"), ("in", "here")], STEP, photo=_jpeg()))[0].json()
    assert fake.described and fake.judged and got["rate"]["bucket"] == "big", got


def case_bought_fan_gets_no_second_discount_ppv():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        st = _post(_body(msgs, fan_state=st))[0].json()["fan_state"]
    msgs = [*msgs, *(("out", x) for x in DISCOUNT_LINES), ("in", "both")]
    with _Rate("big", face=FACE):
        got = _post({**_body(msgs, fan_state=st), "photo": _jpeg(), "bought": True}, FakeLLM(reply=RATING))[0].json()
    assert got["parts"] == [RICH_RATING] and got["bot"]["step"] == "rerated", got
    assert not got["bot"].get("discount_ppv") and got["fan_state"]["rate"]["discounts"] == 1, got


def case_discounted_fan_asking_cheaper_gets_the_package_ask_then_one_second_discount():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "can i get it for 3$")]
    with _Rate():
        r, llm = _post(_body(msgs, fan_state=st))
    got = r.json()
    assert got["done"] is False and got["parts"] == DISCOUNT_SENT, got
    assert all(c.get("response_format") for c in llm.calls), llm.calls
    assert got["bot"]["step"] == "rated_ask" and got["fan_state"]["bot"]["discount_ask"] is True, got
    st = got["fan_state"]
    msgs = [*msgs, *(("out", x) for x in DISCOUNT_LINES), ("in", "whole package")]
    with _Rate("big", face=FACE):
        got = _post({**_body(msgs, fan_state=st), "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
    assert got["done"] is False and got["parts"] == [RICH_RATING], got
    assert got["bot"]["step"] == "rerated" and got["bot"]["kind"] == "package", got["bot"]
    assert got["bot"]["discount_ppv"] == DISC2 and got["bot"]["json"]["discount_due"] is True, got["bot"]
    assert got["fan_state"]["rate"]["discounts"] == 2, got["fan_state"]
    st = got["fan_state"]
    msgs = [*msgs, ("out", RATING), ("out", DISC2["text"]), ("in", "can i get it for 2$")]
    with _Rate("big", face=FACE):
        got = _post(_body(msgs, fan_state=st))[0].json()
    assert got["parts"] == [REPLY] and not (got["bot"] or {}).get("discount_ppv"), got
    assert not (got["rate"] or {}).get("discount_ppv") and got["fan_state"]["rate"]["discounts"] == 2, got
    with _Rate("big", face=FACE):
        got = _post({**_body([*msgs, ("out", REPLY), ("in", "another")], fan_state=got["fan_state"]),
                     "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
    assert got["parts"] == [RICH_RATING] and not got["bot"].get("discount_ppv"), got


def case_discounted_fan_asking_if_bot_gets_the_rated_lines_and_the_second_discount():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "wait r u a bot")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    assert got["parts"] == RATED_SENT and got["fan_state"]["bot"]["discount_ask"] is False, got
    msgs = [*msgs, *(("out", x) for x in RATED_LINES), ("in", "both")]
    with _Rate("big", face=FACE):
        got = _post({**_body(msgs, fan_state=got["fan_state"]), "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
    assert got["bot"]["discount_ppv"] == DISC2 and got["fan_state"]["rate"]["discounts"] == 2, got


def case_second_discount_gate_is_the_live_predicate_not_the_debug_dump():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        st = _post(_body(msgs, fan_state=st))[0].json()["fan_state"]
    msgs = [*msgs, *(("out", x) for x in DISCOUNT_LINES), ("in", "both")]
    pic_turn = api._pic_turn

    async def no_dump_due(*a, **kw):
        got = await pic_turn(*a, **kw)
        (got[2]["json"] or {}).pop("discount_due", None)
        return got

    for live, want in ((wcfi_bot.second_discount_due, DISC2), (lambda f: False, None)):
        with _Rate("big", face=FACE), patch.object(api, "_pic_turn", no_dump_due), \
                patch.object(wcfi_bot, "second_discount_due", live):
            got = _post({**_body(msgs, fan_state=st), "photo": _jpeg()}, FakeLLM(reply=RATING))[0].json()
        assert got["bot"]["step"] == "rerated" and got["bot"].get("discount_ppv") == want, got["bot"]


def case_package_ask_without_a_pic_reasks_then_sends_the_second_discount():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    assert got["parts"] == DISCOUNT_SENT, got
    msgs, st, seen = [*msgs, *(("out", x) for x in DISCOUNT_LINES)], got["fan_state"], []
    for text in ("haha", "nah", "lol", "still no"):
        msgs = [*msgs, ("in", text)]
        with _Rate():
            got = _post(_body(msgs, fan_state=st))[0].json()
        st, seen = got["fan_state"], [*seen, (got["bot"] or {}).get("step")]
        msgs = [*msgs, *(("out", x) for x in got["parts"])]
    assert seen[1] == "rate_pic_reasked" and (wcfi_settings.RATE_REASK_LINE in [t for d, t in msgs if d == "out"]), seen
    nopic = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_NOPIC_CAPTION, 50, True)
    assert seen[3] == "rated_nopic" and got["bot"]["discount_ppv"] == {**DISC2, "text": nopic}, got
    assert got["fan_state"]["rate"]["discounts"] == 2 and got["fan_state"]["bot"]["nopic"] is True, got["fan_state"]


def case_a_fan_who_bought_after_the_package_ask_gets_no_no_pic_reask_or_discount():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    msgs, st, seen = [*msgs, *(("out", x) for x in DISCOUNT_LINES)], got["fan_state"], []
    for text in ("haha", "nah", "lol", "still no"):
        msgs = [*msgs, ("in", text)]
        with _Rate():
            got = _post({**_body(msgs, fan_state=st), "bought": True})[0].json()
        st, seen = got["fan_state"], [*seen, (got["bot"] or {}).get("step")]
        msgs = [*msgs, *(("out", x) for x in got["parts"])]
    assert not {"rate_pic_reasked", "rated_nopic"} & set(seen), seen
    assert wcfi_settings.RATE_REASK_LINE not in [t for d, t in msgs if d == "out"], msgs
    assert got["fan_state"]["rate"]["discounts"] == 1, got["fan_state"]

def case_discount_ask_face_only_reasks_with_the_discount_line():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    assert got["parts"] == DISCOUNT_SENT, got
    msgs = [*msgs, *(("out", x) for x in DISCOUNT_LINES), ("in", "my face")]
    with _Rate("not_dick_pic", face={**FACE, "face_and_dick_same_photo": "no"}):
        got = _post({**_body(msgs, fan_state=got["fan_state"]), "photo": _jpeg()})[0].json()
    face_sent = wcfi_style.bold_pct(wcfi_rate.face_only_ask(DISCOUNT_LINES[-1]))
    assert got["parts"] == [REPLY, face_sent] and got["bot"]["step"] == "face_reask", got
    assert not got["bot"].get("discount_ppv"), got
    st2 = got["fan_state"]
    msgs = [*msgs, *(("out", x) for x in got["parts"])]
    for text in ("I just did", "??", "lol", "still no"):
        msgs = [*msgs, ("in", text)]
        with _Rate():
            got = _post(_body(msgs, fan_state=st2))[0].json()
        st2 = got["fan_state"]
        msgs = [*msgs, *(("out", x) for x in got["parts"])]
        if (got.get("bot") or {}).get("step") == "rated_nopic":
            break
    face_nopic = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_FACE_NOPIC_CAPTION, 50, True)
    assert got["bot"]["step"] == "rated_nopic" and got["bot"]["discount_ppv"] == {**DISC2, "text": face_nopic}, got


def case_test_chat_cap_zero_and_quoted_floor_and_recorded_first_cents():
    msgs, st = _discounted()
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_max_fan_messages": 0}})
    msgs = [*msgs, ("in", "any cheaper?")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    assert got["parts"] == DISCOUNT_SENT, got
    st_asked = got["fan_state"]
    msgs_asked = [*msgs, *(("out", x) for x in got["parts"])]
    with _Rate():
        chat = _post(_body([*msgs_asked, ("in", "just chatting")], fan_state=st_asked))[0].json()
    assert chat["graduated"] is True and chat["parts"] == [], chat
    with _Rate("big", face=FACE):
        pic = _post({**_body([*msgs_asked, ("in", "both")], fan_state=st_asked), "photo": _jpeg()},
                    FakeLLM(reply=RATING))[0].json()
    assert pic["bot"]["discount_ppv"] == DISC2 and pic["fan_state"]["rate"]["discounts"] == 2, pic
    quoted_st = {**st, "rate": {**st["rate"], "quoted_cents": 300, "first_discount_cents": 0}}
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"rate_discount_pct": 20}})
    with _Rate():
        floored = _post(_body([*msgs[:-1], ("in", "any cheaper?")], fan_state=quoted_st))[0].json()
    assert floored["graduated"] is True and floored["parts"] == [], floored
    rec_st = {**st, "rate": {**st["rate"], "price_cents": 14500, "first_discount_cents": 5800}}
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"rate_discount_pct": 60}})
    with _Rate():
        ask60 = _post(_body([*msgs[:-1], ("in", "any cheaper?")], fan_state=rec_st))[0].json()
    assert "60% off" in ask60["parts"][-1] and ask60["fan_state"]["bot"]["quoted_cents"] == 2320, ask60
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"rate_discount_pct": 20}})
    msgs60 = [*msgs[:-1], ("in", "any cheaper?"), *(("out", x) for x in ask60["parts"]), ("in", "both")]
    with _Rate("big", face=FACE):
        ppv_honored = _post({**_body(msgs60, fan_state=ask60["fan_state"]), "photo": _jpeg()},
                            FakeLLM(reply=RATING))[0].json()
    assert ppv_honored["bot"]["discount_ppv"]["price_cents"] == 2320 and ppv_honored["bot"]["discount_ppv"]["pct"] == 60
    with _Rate():
        ask20 = _post(_body([*msgs[:-1], ("in", "any cheaper?")], fan_state=rec_st))[0].json()
    assert "20% off" in ask20["parts"][-1], ask20
    msgs20 = [*msgs[:-1], ("in", "any cheaper?"), *(("out", x) for x in ask20["parts"]), ("in", "both")]
    with _Rate("big", face=FACE):
        ppv20 = _post({**_body(msgs20, fan_state=ask20["fan_state"]), "photo": _jpeg()},
                      FakeLLM(reply=RATING))[0].json()
    assert ppv20["bot"]["discount_ppv"]["price_cents"] == 4640 and ppv20["bot"]["discount_ppv"]["pct"] == 20, ppv20
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"bot_max_fan_messages": 0}})
    msgs_cap = [*msgs_asked, ("in", "nah"), ("in", "nope")]
    async def capped(*_a, **_k):
        return {"capped": True}
    with _Rate(), patch.object(llm_client, "cap_state", capped):
        r_cap, _ = _post(_body(msgs_cap, fan_state=st_asked))
    assert r_cap.status_code == 200 and r_cap.json()["bot"]["step"] == "rate_pic_reasked", r_cap.text


def case_discount_ask_and_its_face_reask_carry_the_jev_scene():
    from automations import _text_jev, wcfi_personal_ask as wpa
    job, mac = "i write code for a living", "in front of ur mac with a claude session open"
    asked: list = []

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wpa.SCENE not in questions:
            raise error("no TypeSafe key (test)")
        asked.append(dict(st))
        probs = {k: 0.0 for k in wpa.SCENE_Q["criteria"]} | {"coder": 1.0}
        return SimpleNamespace(choices={wpa.SCENE: SimpleNamespace(probabilities=probs)}), 5
    msgs, st = _discounted()
    msgs, st = [*msgs, ("in", "any cheaper?")], {**st, "occupation": job}
    _text_jev._cache.clear()
    with _Rate(), patch.object(jev_lib, "ask_one", ask_one):
        got = _post(_body(msgs, fan_state=st))[0].json()
    sent = wcfi_style.bold_pct(wpa.PACKAGE_ASK.replace("{scene}", mac).replace("{pct}", "50"))
    assert got["parts"] == [DISCOUNT_SENT[0], sent] and asked == [{wpa.SCENE_FIELD: job}], (got["parts"], asked)
    msgs = [*msgs, *(("out", x) for x in got["parts"]), ("in", "my face")]
    _text_jev._cache.clear()
    with _Rate("not_dick_pic", face={**FACE, "face_and_dick_same_photo": "no"}), \
            patch.object(jev_lib, "ask_one", ask_one):
        got = _post({**_body(msgs, fan_state=got["fan_state"]), "photo": _jpeg()})[0].json()
    face_sent = wcfi_style.bold_pct(wcfi_rate.face_only_ask(wpa.PACKAGE_ASK.replace("{scene}", mac).replace("{pct}", "50")))
    assert got["bot"]["step"] == "face_reask" and got["parts"] == [REPLY, face_sent], got
    assert len(asked) == 2, asked
    _text_jev._cache.clear()


def case_a_flagged_turn_asks_no_scene():
    from automations import _text_jev, wcfi_personal_ask as wpa
    asked: list = []

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wpa.SCENE not in questions:
            raise error("no TypeSafe key (test)")
        asked.append(dict(st))
        probs = {k: 0.0 for k in wpa.SCENE_Q["criteria"]} | {"none": 1.0}
        return SimpleNamespace(choices={wpa.SCENE: SimpleNamespace(probabilities=probs)}), 5
    msgs, st = _discounted()
    msgs, st = [*msgs, ("in", "any cheaper?")], {**st, "occupation": "school teacher"}
    _text_jev._cache[_text_jev._key(wpa.SCENE, wpa.SCENE_Q, wpa._BARS, "school teacher")] = {
        k: float(k == "none") for k in wpa.SCENE_Q["criteria"]}
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    msgs = [*msgs, *(("out", x) for x in got["parts"]), ("in", "im 16 btw")]
    _text_jev._cache.clear()
    with _Rate("not_dick_pic", face={**FACE, "face_and_dick_same_photo": "no"}), \
            patch.object(jev_lib, "ask_one", ask_one):
        got = _post({**_body(msgs, fan_state=got["fan_state"]), "photo": _jpeg()})[0].json()
    assert got["reason"] == "flagged" and asked == [], (got, asked)
    _text_jev._cache.clear()


def case_rate_offer_and_plain_ask_carry_the_jev_scene():
    from automations import _text_jev, wcfi_personal_ask as wpa
    job, mac = "i write code for a living", "in front of ur mac with a claude session open"
    asked: list = []

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        if wpa.SCENE not in questions:
            raise error("no TypeSafe key (test)")
        asked.append(dict(st))
        probs = {k: 0.0 for k in wpa.SCENE_Q["criteria"]} | {"coder": 1.0}
        return SimpleNamespace(choices={wpa.SCENE: SimpleNamespace(probabilities=probs)}), 5
    _rule(PPV)
    offer = [*MSGS5, ("out", "a lil gift 😘"), ("in", "gimme for 3$")]
    ask = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    pic = wcfi_style.bold_pct(wpa.PIC_OFFER.replace("{scene}", mac).replace("{pct}", "60"))
    for msgs, want in ((offer, ["3$ no 😂", pic]), (ask, [wpa.RATE_ASK.replace("{scene}", mac)])):
        _text_jev._cache.clear()
        asked.clear()
        with _Rate(), patch.object(jev_lib, "ask_one", ask_one):
            got = _post(_body(msgs, fan_state={"rate": STEP, "occupation": job}))[0].json()
        assert got["parts"] == want and asked == [{wpa.SCENE_FIELD: job}], (got["parts"], asked)
    _text_jev._cache.clear()


def case_discount_ask_package_pic_that_may_show_a_minor_flags_and_returns_no_judge_details():
    msgs, st = _discounted()
    msgs = [*msgs, ("in", "can u do it cheaper")]
    with _Rate():
        got = _post(_body(msgs, fan_state=st))[0].json()
    ratings = got["fan_state"]["ratings"]
    msgs = [*msgs, *(("out", x) for x in DISCOUNT_LINES), ("in", "both")]
    with _Rate("big", face={**FACE, "looks_adult": "unsure"}):
        r, llm = _post({**_body(msgs, fan_state=got["fan_state"]), "photo": _jpeg()})
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and got["parts"] == [] and llm.calls == [], got
    assert got["bot"]["step"] == "flagged" and "discount_ppv" not in got["bot"], got["bot"]
    assert all(got["bot"][k] is None for k in ("bucket", "desc", "fields", "probs", "score", "json")), got["bot"]
    assert got["fan_state"]["ratings"] == ratings, got
    with _Rate("big", desc="a photo of a child"):
        got = _post(_step([*MSGS5, ("out", "gift"), ("in", "here")], STEP, photo=_jpeg()))[0].json()
    assert got["reason"] == "flagged" and got["rate"]["json"] is None and got["rate"]["desc"] is None, got


def _early_msgs(ask: str = "send me a pic", early: str = "just chilling") -> list[tuple[str, str]]:
    msgs: list[tuple[str, str]] = []
    for i in range(7):
        msgs += [("out", f"hey {i}"), ("in", f"{early} {i}" if i == 2 else f"just chilling {i}")]
    return [*msgs, ("out", "nice"), ("in", ask)]


def _early_post(body: dict, llm: FakeLLM | None = None):
    with patch.object(wc, "_ask_jev", AsyncMock(return_value=None)):
        return _post(body, llm)


def _teased() -> tuple[list[tuple[str, str]], dict]:
    msgs = _early_msgs()
    got = _early_post(_body(msgs), FakeLLM(reply="mm patience im making u something"))[0].json()
    return [*msgs, *(("out", p) for p in got["parts"]), ("in", "come on")], got["fan_state"]


def case_early_ask_teases_then_closes_like_live():
    from automations import wcfi_early
    _rule({**PPV, "max_fan_messages": 10})
    msgs = _early_msgs()
    r, llm = _early_post(_body(msgs), FakeLLM(reply="mm patience im making u something"))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"], got
    assert got["early"] == {"step": "tease", "asked_n": 8} and got["fan_msg_n"] == 8, got
    assert got["fan_state"]["early"] == {"asked_n": 8, "teased_n": 1}, got["fan_state"]
    assert wcfi_early.TEASE in _prompt(llm) and not got.get("closing_ppv"), got
    msgs = [*msgs, *(("out", p) for p in got["parts"]), ("in", "come on")]
    r, llm = _early_post(_body(msgs, fan_state=got["fan_state"]))
    got = r.json()
    assert r.status_code == 200 and got["done"] is True and got["reason"] == "early_ask", got
    assert got["early"] == {"step": "close", "asked_n": 8}, got
    assert got["closing_ppv"]["media_ids"] == [11, 12], got
    assert all(c.get("response_format") for c in llm.calls), llm.calls


def case_early_close_off_chats_on():
    _rule({**PPV, "max_fan_messages": 10, "tuning": {"early_close": False}})
    r, llm = _early_post(_body(_early_msgs()))
    got = r.json()
    assert r.status_code == 200 and got["done"] is False and got["parts"] == [REPLY], got
    assert got["early"] is None and got["fan_state"]["early"] is None, got


def case_early_ask_before_the_window_chats_on():
    _rule({**PPV, "max_fan_messages": 20})
    got = _early_post(_body(_early_msgs()))[0].json()
    assert got["early"] is None and got["parts"] == [REPLY], got


def case_early_ask_with_an_age_disclosure_flags_before_any_model():
    _rule({**PPV, "max_fan_messages": 10})
    for msgs in (_early_msgs("im 16 send me a pic"), _early_msgs(early="im 16 lol")):
        r, llm = _early_post(_body(msgs))
        got = r.json()
        assert got["done"] is True and got["reason"] == "flagged" and not llm.calls, got
    r, llm = _early_post(_body(_early_msgs("im 15 send me a pic")), FakeLLM(extract={"his_age": "15"}))
    got = r.json()
    assert got["done"] is True and got["reason"] == "flagged" and not llm.writer_systems(), got
    assert got["closing_ppv"] is None and got["early"] is None, got


def case_early_close_after_an_age_disclosure_flags():
    _rule({**PPV, "max_fan_messages": 10})
    msgs, st = _teased()
    for m, extract in (([*msgs[:-1], ("in", "im 16 come on")], {}), (msgs, {"his_age": "15"})):
        r, llm = _early_post(_body(m, fan_state=st), FakeLLM(extract=extract))
        got = r.json()
        assert got["done"] is True and got["reason"] == "flagged" and got["closing_ppv"] is None, got
    old = [*msgs[:5], ("in", "im 16 lol"), *msgs[6:]]
    r, llm = _early_post(_body(old, fan_state=st))
    assert r.json()["reason"] == "flagged" and not llm.calls, r.json()


def case_capped_early_close_previews_the_ppv_like_live():
    _rule({**PPV, "max_fan_messages": 10})
    msgs, st = _teased()

    async def capped(*_a, **_k):
        return {"capped": True}
    with patch.object(llm_client, "cap_state", capped):
        r, llm = _early_post(_body(msgs, fan_state=st))
        got = r.json()
        assert r.status_code == 200 and got["done"] is True and got["reason"] == "early_ask", got
        assert got["closing_ppv"]["media_ids"] == [11, 12] and not llm.calls, got
        assert _early_post(_body(_early_msgs()))[0].status_code == 429


def case_early_tease_with_only_a_gif_is_dropped_like_live():
    _rule({**PPV, "max_fan_messages": 10})
    picked, real = [], cat_stickers.pick_gif

    def pick(*a, **k):
        picked.append(gid := real(*a, **k))
        return gid
    info = ij.Info({f: 0.1 for f in wc._EXTRACT_FIELDS}, None, [], "simple", 0.9, 0.1)
    cat_stickers._last_pick.clear()
    with patch.object(cat_stickers, "pick_gif", pick), patch.object(wc, "_ask_jev", AsyncMock(return_value=info)):
        r, _ = _post(_body(_early_msgs()), FakeLLM(reply="STICKER: laugh"))
    assert r.status_code == 502 and r.json()["detail"] == "The reply was dropped (no text). Retry.", r.text
    assert any(picked), picked



def case_unsent_line_never_reaches_the_writer_and_counts_no_turn():
    _rule(PPV)
    body = _body([("out", "heyy"), ("in", "im from paris"), ("in", "lol ur funny")])
    body["messages"][1]["unsent"] = True
    r, llm = _post(body)
    assert r.status_code == 200 and r.json()["parts"], r.text
    assert "paris" not in _prompt(llm) and "lol ur funny" in _prompt(llm)
    assert r.json()["fan_msg_n"] == 1, r.json()


def case_turn_of_only_unsent_lines_gets_no_reply():
    _rule(PPV)
    body = _body([("out", "heyy"), ("in", "hey im mike"), ("out", "haha"), ("in", "oops"), ("in", "wrong chat")])
    for m in body["messages"][3:]:
        m["unsent"] = True
    r, llm = _post(body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is False and got["parts"] == [] and got["typing_s"] == [] and not llm.calls, got
    assert got["fan_msg_n"] == 1, got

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

    def info_calls(self) -> list[set]:
        from automations import wcfi_signals
        other = [q for q in self.calls
                 if not q <= set(wcfi_signals.QUESTIONS) and q not in ({"states_self_fact"}, {"offplatform_meaning"})]
        assert all("stated_his_age" in q for q in other), self.calls
        return other


_DAY = {"date": "2026-08-06", "weekday": "Thursday", "covers": [],
        "beats": [{"id": b, "slot": slot, "text": "took the pups up the ridge trail"}
                  for b, slot in (("m1", "morning_1"), ("m2", "morning_2"), ("a1", "afternoon_1"),
                                  ("a2", "afternoon_2"), ("e1", "evening"), ("n1", "night"))]}


def _talk_post(msgs, jev, consistency=False):
    _rule(PPV)

    async def key(_aid):
        return "test-key-not-real"

    async def day(*_a, **_kw):
        return wc._daylog.Day(_DAY, 10)

    async def flags(_aid):
        return {wc._PURPOSE: consistency}

    async def persona(_aid):
        return "Ella, 20, Argentine.\n\nTHESE ARE THE FACTS ABOUT YOU.\n- Lives in: Buenos Aires"

    with patch.object(jev_lib, "client", lambda *_a, **_k: jev), patch.object(tenant_keys, "typesafe_key_for", key), \
            patch.object(wc._daylog, "load_day", day), patch.object(wc, "load_consistency_flags", flags), \
            patch.object(wc, "_load_persona", persona):
        r, llm = _post(_body(msgs), FakeLLM(reply="haha guess"))
    assert r.status_code == 200 and r.json()["parts"], r.text
    assert len(jev.info_calls()) == 1, jev.calls
    check = [c for c in llm.calls if c.get("response_format")
             and c["messages"][0]["content"] == _persona._CONSISTENCY_SYSTEM]
    extract = [c for c in llm.calls if c.get("response_format") and c not in check]
    return _prompt(llm), len(check), len(extract)


def case_test_chat_day_line_follows_the_one_jev_call():
    for last, p, want in (("hbu", 0.9, True), ("hows your day going babe", 0.05, False)):
        jev = _CountingJev(asks_her_day=p)
        prompt, _, _ = _talk_post([("out", "heyy"), ("in", last)], jev)
        (q,) = jev.info_calls()
        assert {"asks_her_day", "states_self_fact"} <= q and "asks_about_her" not in q, q
        assert ("HE ASKED ABOUT YOUR DAY" in prompt) is want, (last, p)


def case_test_chat_about_answer_decides_the_check():
    for last, on, p, want in (("wat do u do for fun", True, 0.9, 1), ("how old are you", True, 0.05, 0),
                              ("how old are you", False, 0.9, 0)):
        jev = _CountingJev(asks_about_her=p)
        _, checks, _ = _talk_post([("out", "heyy"), ("in", last)], jev, consistency=on)
        (q,) = jev.info_calls()
        assert ("asks_about_her" in q) is on and checks == want, (last, on, p, checks)


def case_test_chat_self_fact_answer_decides_the_extract():
    for hers, p, want in (("lol im a nurse", 0.9, 1), ("i grew up by the sea", 0.05, 0)):
        jev = _CountingJev(states_self_fact=p)
        _, _, extracts = _talk_post([("in", "hey"), ("out", hers), ("in", "nice")], jev)
        (q,) = jev.info_calls()
        assert "states_self_fact" in q and extracts == want, (hers, p, extracts)


def case_test_chat_owed_matches_live_not_unrated_bot_or_asked_rated():
    _rule({**PPV, "max_fan_messages": 10})
    old = {"bucket": "cute", "score": 8, "desc": "an older one", "at": "2026-01-01T00:00:00",
           "fields": {**FIELDS, "state": "soft"}}
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "nice"), ("out", "hehe"), ("in", "so what else")]
    for bad_bot in ({"asked_n": 1, "rated": False}, {"asked_n": 1, "rated": True, "rated_ask": True}):
        with _Rate():
            got = _post(_body(msgs, fan_state={"rate": STEP, "bot": bad_bot, "ratings": [old]}))[0].json()
        assert got["done"] is True and got["reason"] == "graduated", (bad_bot, got)
        assert (got.get("rate") or {}).get("discount_ppv") is None, (bad_bot, got)


def case_test_chat_skip_rate_reuses_photo_desc_without_second_vision_call():
    _rule({**PPV, "max_fan_messages": 10})
    msgs = [*MSGS5, ("out", "a lil gift 😘"), ("in", "check this out")]
    desc_calls: list[str] = []

    async def spy_desc(aid, photo, words):
        desc_calls.append(words)
        return "second vision call"

    with _Rate("not_dick_pic", desc="a red sports car"), patch.object(api, "_photo_desc", spy_desc):
        r, llm = _post({**_body(msgs, fan_state={"rate": STEP}), "photo": _jpeg()})
    got = r.json()
    assert r.status_code == 200 and desc_calls == [], (desc_calls, got)
    assert got["photo_desc"] == "a red sports car" and "a red sports car" in _prompt(llm), got

    cutoff = [*[(d, f"m{i}") for i in range(10) for d in ("in", "out")][:-1], ("in", "look")]
    with patch.object(api, "_photo_desc", spy_desc):
        r2, _ = _post({**_body(cutoff, fan_state={"turn_counter": 2}), "photo": _jpeg()})
    got2 = r2.json()
    assert r2.status_code == 200 and got2["photo_desc"] == "second vision call" and len(desc_calls) == 1, (desc_calls, got2)


def case_test_chat_candidate_excludes_photo_desc_from_typed_words():
    msgs = [api.Msg(dir="in", text="", desc="a beach sunset"), api.Msg(dir="in", text="hey there")]
    c = api._candidate(1, msgs, photo=False)
    assert "beach sunset" not in wcfi_signals.typed_words(c) and "hey there" in wcfi_signals.typed_words(c)


if __name__ == "__main__":
    _harness.run()
