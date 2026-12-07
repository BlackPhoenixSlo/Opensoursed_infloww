#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import delete, func, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
import permissions  # noqa: E402
import welcome_chat_test_api as api  # noqa: E402
from automations import cat_stickers  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AutomationRule, AutomationRun  # noqa: E402
from llm_client import LLMCapExceeded  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
OWNER_A = fx.login_owner("agency_a_owner")
TURN = "/admin/welcome-chatter/test/turn"
REPLY = "omg hiii how old are u btw?"
_SNAPSHOT = ("fans", "skip_list", "messages", "fan_lease", "scheduled_jobs", "vault_sends")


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
        return SimpleNamespace(content=self.reply, call_id=1)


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


def case_cutoff_closes_with_the_ppv():
    _rule(PPV)
    msgs = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
            ("in", "pretty good thanks")]
    r, llm = _post(_body(msgs))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["done"] is True and got["reason"] == "cutoff", got
    assert got["closing_ppv"] == {"text": "a lil gift 😘", "price_cents": 1500, "media_ids": [11, 12]}, got
    assert llm.calls == [], llm.calls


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


def case_stickers_stay_off():
    _rule(PPV)
    seen = []
    real = cat_stickers.roll_mode
    cat_stickers.roll_mode = lambda *a, **k: seen.append(1) or "solo"
    try:
        r, llm = _post(_body([("in", "hello there you")]))
    finally:
        cat_stickers.roll_mode = real
    assert r.status_code == 200 and seen == [], (r.text, seen)
    assert "CAT STICKER" not in llm.calls[-1]["messages"][0]["content"]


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


def case_one_turn_per_chat_at_a_time():
    api._running.add((A, "busy"))
    try:
        r, llm = _post(_body(chat_id="busy"))
    finally:
        api._running.discard((A, "busy"))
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


if __name__ == "__main__":
    _harness.run()

