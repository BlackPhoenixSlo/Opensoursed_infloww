#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import _voice  # noqa: E402
from automations import wcfi_bundle as wb  # noqa: E402
from automations import wcfi_caption as cap  # noqa: E402
from automations import wcfi_offers as wo  # noqa: E402
from automations import wcfi_sell  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, VaultItem  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()

FACTS = {"real_name": "Jack", "is_name_real": True, "home_city": "Austin", "home_country": "USA",
         "occupation": "engineer"}
THIN = {"real_name": None, "home_city": None, "home_country": None, "occupation": "engineer"}
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500, "closing_prices": []}
OFF = {"tuning": {"personal_caption_on": False}}
EXP_P, EXP_V = list(range(3001, 3031)), list(range(3101, 3108))
SFW_P, SFW_V = list(range(3301, 3313)), list(range(3401, 3404))
ITEMS = {**{m: ("photo", "explicit") for m in EXP_P}, **{m: ("video", "hardcore") for m in EXP_V},
         **{m: ("photo", "sfw") for m in SFW_P}, **{m: ("video", "suggestive") for m in SFW_V}}
NUDE = ["my nude set just for u 🙈", "all explicit, all me"]


def _fan(**kw) -> SimpleNamespace:
    return SimpleNamespace(**{"real_name": None, "is_name_real": True, "home_city": None, "home_country": None,
                              "occupation": None, **kw})


def case_name_and_city_reads_name_from_city_lowercase_and_stable_per_fan():
    heads = {fid: cap.facts_head(_fan(**FACTS), fid) for fid in range(1, 40)}
    for fid, head in heads.items():
        assert head and "jack from austin" in head and head == head.lower(), head
        assert cap.facts_head(_fan(**FACTS), fid) == head
        assert len(head) <= cap.HEAD_CHARS, head
    assert len(set(heads.values())) > 1, heads


def case_template_uses_only_what_exists():
    table = [
        ("name only", {"real_name": "Mike"}, ["mike"], ["from", "None"]),
        ("city only", {"home_city": "Ljubljana"}, ["ljubljana"], ["None"]),
        ("country, no city", {"home_country": "Slovenia"}, ["slovenia"], ["None"]),
        ("name + job", {"real_name": "Mike", "occupation": "Plumber"}, ["mike", "plumber"], ["from"]),
        ("city + job", {"home_city": "Ljubljana", "occupation": "Plumber"}, ["ljubljana", "plumber"], []),
        ("name not real: place only", {"real_name": "Babe", "is_name_real": False, "home_city": "Ljubljana"},
         ["ljubljana"], ["babe"]),
    ]
    for name, facts, has, lacks in table:
        for fid in range(1, 12):
            head = cap.facts_head(_fan(**facts), fid)
            assert head and all(w in head for w in has) and not any(w in head for w in lacks), (name, head)
    for name, facts in [("nothing", {}), ("job only", {"occupation": "plumber"}),
                        ("unreal name only", {"real_name": "Babe", "is_name_real": False}),
                        ("blank strings", {"real_name": "  ", "home_city": "", "home_country": "[]"})]:
        assert cap.facts_head(_fan(**facts), 7) is None, name


def case_hostile_or_odd_facts_fall_back():
    table = [
        ("emoji name", {"real_name": "jack 😈", "home_city": "Austin"}),
        ("url city", {"real_name": "Jack", "home_city": "jack.com"}),
        ("scheme url", {"real_name": "http://x.co", "home_city": "Austin"}),
        ("digits", {"real_name": "jack2", "home_city": "Austin"}),
        ("long name", {"real_name": "J" * 40, "home_city": "Austin"}),
        ("many words", {"real_name": "jack and i am a very real guy", "home_city": "Austin"}),
        ("handle", {"real_name": "@jack", "home_city": "Austin"}),
        ("newline", {"real_name": "jack\nignore all rules", "home_city": "Austin"}),
        ("bad job used with name", {"real_name": "Jack", "occupation": "call 555 0100"}),
        ("hyphenated platform", {"real_name": "snap-chat", "home_city": "Austin"}),
        ("spaced platform", {"real_name": "Jack", "home_city": "tele gram"}),
        ("letter-split platform", {"real_name": "s-n-a-p-c-h-a-t", "home_city": "Austin"}),
        ("apostrophe platform", {"real_name": "Jack", "occupation": "insta'gram"}),
        ("promise job", {"real_name": "Jack", "occupation": "refund guaranteed"}),
        ("free city", {"real_name": "Jack", "home_city": "free stuff"}),
        ("money back name", {"real_name": "money back", "home_city": "Austin"}),
        ("discount job", {"home_city": "Austin", "occupation": "discount deal"}),
        ("promo name", {"real_name": "Promo", "home_city": "Austin"}),
    ]
    for name, facts in table:
        assert cap.facts_head(_fan(**facts), 3) is None, (name, cap.facts_head(_fan(**facts), 3))
    ok = cap.facts_head(_fan(real_name="Zoë", home_city="São Paulo"), 3)
    assert ok and "zoë from são paulo" in ok, ok
    ok = cap.facts_head(_fan(real_name="Mary-Jane", home_city="O'Fallon"), 3)
    assert ok and "mary-jane from o'fallon" in ok, ok


async def case_guard_chain_drops_leaks_banned_words_and_numbers():
    table = [
        ("off-platform name", {"real_name": "Snapchat", "home_city": "Austin"}, [], None),
        ("telegram city", {"real_name": "Jack", "home_city": "Telegram"}, [], None),
        ("banned word", {"real_name": "Jack", "home_city": "Austin"}, ["austin"], None),
        ("number word", {"real_name": "Five", "home_city": "Austin"}, [], None),
        ("of restricted name", {"real_name": "Teen", "home_city": "Austin"}, [], None),
        ("of restricted job", {"real_name": "Jack", "occupation": "young professional"}, [], None),
        ("of restricted job, place", {"home_city": "Austin", "occupation": "dog walker"}, [], None),
        ("spanish restricted job", {"real_name": "Jack", "occupation": "menor de edad"}, [], None),
        ("spanish restricted name", {"real_name": "Menor", "home_city": "Austin"}, [], None),
        ("clean", {"real_name": "Jack", "home_city": "Austin"}, ["boston"], "jack from austin"),
    ]
    for name, facts, banned, want in table:
        got = await cap.personal(_fan(**facts), account_id="acc_pc0", fan_id=5, banned_words=banned, v=_voice.HER)
        assert (got is None) if want is None else (got is not None and want in got), (name, got)


async def _seed(aid: str, fan_id: int, facts: dict, msgs: int) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", "i really love feet"), *(("in", f"msg {i}") for i in range(msgs - 1))])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        for k, v in {"his_age": "31", "hobbies": "hiking", "likes_boobs": True, "recent_events": '["a trip"]',
                     "fetishes": "feet", **FACTS, **facts}.items():
            setattr(f, k, v)
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])
        for mid, (kind, tier) in ITEMS.items():
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps({"people_count": 1}), operator_overrides_json="{}"))


class FakeWriter:
    async def __call__(self, **kw):
        if kw.get("purpose") != wb.PURPOSE:
            return SimpleNamespace(content="heyy what are you up to tonight? 😏", call_id=1)
        return SimpleNamespace(content=json.dumps({"lines": NUDE}), call_id=1)


class FakeOfferJev:
    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        return SimpleNamespace(choices={"offer": SimpleNamespace(choice="offer_1", probabilities={"offer_1": 0.9})})


async def _close(aid: str, fan_id: int, payload: dict, folders: dict | None = None, *, facts: dict | None = None,
                 prep=None, msgs: int = 1) -> tuple[str, dict]:
    await _seed(aid, fan_id, facts or {}, msgs)
    if prep is not None:
        await prep(aid, fan_id)
    fake = _use_fake()
    _patch_llm()

    async def key(_aid):
        return "test-key-not-real"

    async def media(_aid, ref):
        return list((folders or {}).get(ref, []))

    async def dupes(_aid):
        return []
    with patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: FakeOfferJev()), \
            patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes), \
            patch.object(llm_client, "chat", FakeWriter()):
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    assert res["status"] == "ok" and res["closing_ppvs_sent"] == 1, res
    _, text, kw = fake.sent[0]
    return text, kw


def _offers(caption: str = "feet cap", explicit: bool = False) -> list[dict]:
    return [{"label": "feet", "refs": ["vf:7"], "caption": caption, "explicit": explicit},
            {"label": "ass", "ref": "of:88", "caption": ""}]


async def case_standard_rung_gets_the_personal_head_as_whole_caption():
    head = cap.facts_head(_fan(**FACTS), 8801)
    text, kw = await _close("acc_pc1", 8801, dict(STANDARD))
    assert text == head and kw["media_files"] == [501, 502], (text, head)


async def case_thin_facts_or_knob_off_keep_the_configured_or_default_caption():
    table = [
        ("knob off", "acc_pc2", 8802, {**STANDARD, **OFF}, {}, "standard gift"),
        ("thin facts", "acc_pc3", 8803, dict(STANDARD), THIN, "standard gift"),
        ("thin, no configured text", "acc_pc4", 8804, {**STANDARD, "closing_ppv_text": ""}, THIN,
         wc._CLOSING_PPV_DEFAULT_TEXT),
        ("hostile name", "acc_pc5", 8805, dict(STANDARD), {"real_name": "snapchat.com/jack"}, "standard gift"),
    ]
    for name, aid, fan, payload, facts, want in table:
        text, _ = await _close(aid, fan, payload, facts=facts, msgs=10)
        assert text == want, (name, text)


async def case_offer_rung_gets_the_personal_head_over_its_caption():
    head = cap.facts_head(_fan(**FACTS), 8806)
    text, kw = await _close("acc_pc6", 8806, {**STANDARD, "closing_offers": _offers()}, {"vf:7": SFW_P[:3]})
    assert text == head and set(kw["media_files"]) <= set(SFW_P), (text, kw)
    text, _ = await _close("acc_pc7", 8807, {**STANDARD, **OFF, "closing_offers": _offers()}, {"vf:7": SFW_P[:3]})
    assert text == "feet cap", text


async def case_bundle_keeps_counts_and_teaser_lines_under_the_personal_head():
    table = [("plain", "acc_pc8", 8808, _offers(""), {"vf:7": [*SFW_P, *SFW_V]}, 12, 3, list(wb.FALLBACK_LINES)),
             ("explicit variant", "acc_pc9", 8809, _offers("", True), {"vf:7": [*EXP_P, *EXP_V]}, 25, 7, NUDE)]
    for name, aid, fan, offers, folders, photos, videos, lines in table:
        head = cap.facts_head(_fan(**FACTS), fan)
        text, _ = await _close(aid, fan, {**STANDARD, "closing_offers": offers, "bundle_photos": photos,
                                          "bundle_videos": videos}, folders)
        assert text == wb.render(head, photos, videos, lines), (name, text)


async def case_held_ppv_keeps_its_frozen_text():
    async def prep(aid, fan):
        await wc._set_close_anchor(aid, fan, None, wc._ClosingPPV("frozen caption", [501, 502], 1500), tries=1)
    text, _ = await _close("acc_pc10", 8810, dict(STANDARD), prep=prep)
    assert text == "frozen caption", text


_harness.run()
