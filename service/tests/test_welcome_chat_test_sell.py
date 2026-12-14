#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, func, select, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
import welcome_chat_test_api as api  # noqa: E402
from automations import pic_rating, wcfi_caption, wcfi_sell, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._typing_hold import typing_delay_seconds  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AutomationRule, AutomationRun  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
OWNER_A = fx.login_owner("agency_a_owner")
TURN = "/admin/welcome-chatter/test/turn"
PPV = {"closing_ppv_media_ids": [11, 12], "closing_ppv_text": "a lil gift 😘",
       "closing_ppv_price_cents": 1500, "max_fan_messages": 3}
MSGS = [("in", "hey there"), ("out", "hii"), ("in", "how are you doing"), ("out", "good u?"),
        ("in", "pretty good thanks")]
_SNAPSHOT = ("fans", "skip_list", "messages", "fan_lease", "scheduled_jobs", "vault_sends", "account_ai_config")

patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()


def _db(fn):
    return asyncio.run(fn())


async def _snapshot() -> dict:
    out = {}
    async with get_session() as s:
        for t in _SNAPSHOT:
            out[t] = [tuple(r) for r in (await s.execute(text(f"SELECT * FROM {t}"))).all()]
        out["automation_runs"] = (await s.execute(select(func.count()).select_from(AutomationRun))).scalar_one()
    return out


def _rule(steps: dict | None) -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(AutomationRule).where(AutomationRule.account_id == A))
            if steps is not None:
                warm = {**steps, "tuning": {"old_fan_warmup": 0, **steps.get("tuning", {})}}
                s.add(AutomationRule(account_id=A, name="Welcome chat", kind="welcome_chatter_for_info",
                                     trigger_json="{}", steps_json=json.dumps(warm), is_enabled=False))
    _db(go)


class _Spy:
    def __init__(self):
        self.plans: list[wcfi_sell.SellPlan] = []
        self.shaped: list[list[str]] = []


@contextmanager
def _spy(keys: bool = False):
    spy, real_plan, real_shape = _Spy(), wcfi_sell.plan, wcfi_sell.shape

    def plan(t, ppv):
        out = real_plan(t, ppv)
        spy.plans.append(out)
        return out

    async def shape(t, lines):
        out = await real_shape(t, lines)
        spy.shaped.append(out)
        return out

    async def keys_ready(_aid):
        return keys
    with patch.object(wcfi_sell, "plan", plan), patch.object(wcfi_sell, "shape", shape), \
            patch.object(pic_rating, "keys_ready", keys_ready):
        yield spy


def _post(tuning: dict | None = None, msgs=MSGS, *, llm: bool = False, **extra) -> dict:
    calls: list[dict] = []

    async def no_key(_aid):
        return ""

    async def no_llm(**kw):
        if kw.get("purpose") == wcfi_caption.CHAT_PURPOSE:
            return SimpleNamespace(content="", call_id=1)
        calls.append(kw)
        return SimpleNamespace(content="ok", call_id=1)

    def no_client(*_a, **_k):
        raise AssertionError("the test chat built an OF client")
    body = {"account_id": A, "chat_id": "s1", "messages": [{"dir": d, "text": t} for d, t in msgs],
            "fan_state": {}, **({"tuning": {"old_fan_warmup": 0, **tuning}} if tuning is not None else {}), **extra}
    before = _db(_snapshot)
    api._turns.clear()
    with patch.object(llm_client, "chat", no_llm), patch.object(ax, "_make_client", no_client), \
            patch.object(tenant_keys, "typesafe_key_for", no_key):
        r = OWNER_A.post(TURN, json=body)
    assert _db(_snapshot) == before, "the test chat wrote a row"
    assert r.status_code == 200, r.text
    assert llm or calls == [], calls
    return r.json()


def case_close_carries_the_live_sell_plan_and_shaped_bubbles():
    async def wpm(_aid):
        return 60.0
    _rule(PPV)
    with _spy() as spy, patch.object(wc, "load_typing_wpm", wpm):
        got = _post({"rate_pic": False})
    assert got["done"] is True and got["closing_ppv"]["price_cents"] == 1500, got
    (sp,), (parts,) = spy.plans, spy.shaped
    assert sp.arm == wcfi_sell.SELL and 2 <= len(sp.lines) <= 7, sp
    assert {k: got["sell"][k] for k in ("arm", "n", "parts")} == {"arm": "sell", "n": len(sp.lines), "parts": parts}
    assert parts and all(isinstance(p, str) and p for p in parts), parts
    typing = got["sell"]["typing_s"]
    assert typing == [round(typing_delay_seconds(p, 60.0), 2) for p in parts] and all(typing), typing


def case_rate_close_still_shows_the_sell_bubbles():
    _rule(PPV)
    with _spy(keys=True) as spy:
        got = _post()
    assert got["done"] is False and got["rate"]["step"] == "chat", got
    assert {k: got["sell"][k] for k in ("arm", "n", "parts")} == \
        {"arm": "sell", "n": len(spy.plans[0].lines), "parts": spy.shaped[0]}, got["sell"]


def case_buy_after_full_sell_on_a_cutoff_long_chat_fits_the_limit():
    _rule({**PPV, "max_fan_messages": 100})
    msgs = [*[m for i in range(99) for m in (("in", f"pretty good thanks {i:03d}"), ("out", "a"), ("out", "b"),
                                                ("out", "c"))], ("out", "d"), ("in", "pretty good thanks 99")]
    cap = wcfi_settings.SELL_CAP
    with _spy(keys=True):
        got = _post({"sell_min": cap, "sell_max": cap}, msgs=msgs)
        assert got["sell"]["n"] == cap and got["rate"]["step"] == "chat", got
        after = [*msgs, ("out", got["closing_ppv"]["text"]), *(("out", p) for p in got["sell"]["parts"]),
                 ("in", "ok")]
        assert len(after) == len(msgs) + cap + 2, len(after)
        bought = _post({"sell_min": cap, "sell_max": cap}, msgs=after, bought=True,
                       fan_state=got["fan_state"])
    assert bought["done"] is True and bought["reason"] == "bought", bought


def case_knob_bounds_set_n():
    _rule(PPV)
    with _spy():
        got = _post({"rate_pic": False, "sell_min": 3, "sell_max": 3})
    assert got["sell"]["arm"] == "sell" and got["sell"]["n"] == 3, got["sell"]


def case_control_arm_shows_arm_without_bubbles():
    _rule(PPV)
    with _spy() as spy:
        got = _post({"rate_pic": False, "sell_pct": 0})
    assert got["sell"] == {"arm": "control", "n": 0, "parts": [], "typing_s": []}, got["sell"]
    assert spy.shaped == [], spy.shaped


def case_off_arm_shows_arm_without_bubbles():
    _rule(PPV)
    with _spy() as spy:
        got = _post({"rate_pic": False, "sell_on": False})
    assert got["sell"] == {"arm": "off", "n": 0, "parts": [], "typing_s": []}, got["sell"]
    assert spy.shaped == [], spy.shaped


def case_no_ppv_no_sell():
    _rule({"max_fan_messages": 3})
    with _spy() as spy:
        got = _post({"rate_pic": False})
    assert got["done"] is True and got["closing_ppv"] is None and got["sell"] is None, got
    assert spy.shaped == [], spy.shaped


def case_mid_chat_turn_has_no_sell_key():
    _rule({**PPV, "max_fan_messages": 50})
    got = _post({"rate_pic": False}, msgs=[("in", "hey")], llm=True)
    assert got["done"] is False and "sell" not in got, got


def case_flagged_close_has_no_sell():
    _rule(PPV)
    got = _post({"rate_pic": False}, msgs=[*MSGS[:-1], ("in", "im 17 lol")])
    assert got["reason"] == "flagged" and got.get("sell") is None, got


if __name__ == "__main__":
    _harness.run()
