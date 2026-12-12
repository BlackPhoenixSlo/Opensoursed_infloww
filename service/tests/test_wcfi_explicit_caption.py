#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
import welcome_chat_test_api as api  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import _voice  # noqa: E402
from automations import wcfi_bundle as wb  # noqa: E402
from automations import wcfi_offers as wo  # noqa: E402
from automations import wcfi_rules, wcfi_sell  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, VaultItem  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()
patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()

_ROOT = Path(__file__).resolve().parents[2]
EXP_P, EXP_V = list(range(3001, 3031)), list(range(3101, 3108))
SFW_P, SFW_V = list(range(3301, 3313)), list(range(3401, 3404))
TOP_EXP_P = list(range(3601, 3611))
ITEMS = {**{m: ("photo", "explicit") for m in EXP_P}, **{m: ("video", "hardcore") for m in EXP_V},
         **{m: ("photo", "sfw") for m in SFW_P}, **{m: ("video", "suggestive") for m in SFW_V},
         **{m: ("photo", "explicit") for m in TOP_EXP_P}}
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500, "closing_prices": []}
NUDE = ["my nude set just for u 🙈", "all explicit, all me"]


class FakeWriter:
    def __init__(self, lines: list[str]):
        self.lines = lines
        self.calls: list[dict] = []

    async def __call__(self, **kw):
        if kw.get("purpose") == wcfi_caption.CHAT_PURPOSE:
            return SimpleNamespace(content="", call_id=1)
        if kw.get("purpose") != wb.PURPOSE:
            return SimpleNamespace(content="heyy what are you up to tonight? 😏", call_id=1)
        self.calls.append(kw)
        return SimpleNamespace(content=json.dumps({"lines": self.lines}), call_id=1)


class FakeOfferJev:
    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        return SimpleNamespace(choices={"offer": SimpleNamespace(choice="offer_1", probabilities={"offer_1": 0.9})})


def _offers(lead_explicit: bool, top_explicit: bool = False) -> list[dict]:
    return [{"label": "feet", "refs": ["vf:7"], "caption": "", "explicit": lead_explicit},
            {"label": "ass", "ref": "of:88", "caption": "", "explicit": top_explicit}]


async def _seed(aid: str, fan_id: int) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", "i really love feet")])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        for k, v in {"real_name": "Jack", "his_age": "31", "home_city": "Austin", "home_country": "USA",
                     "hobbies": "hiking", "occupation": "engineer", "likes_boobs": True,
                     "recent_events": '["a trip"]', "fetishes": "feet"}.items():
            setattr(f, k, v)
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])
        for mid, (kind, tier) in ITEMS.items():
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps({"people_count": 1}), operator_overrides_json="{}"))


async def _close(aid: str, fan_id: int, offers: list[dict], folders: dict, photos: int, videos: int, prep=None):
    await _seed(aid, fan_id)
    if prep is not None:
        await prep(aid, fan_id)
    fake = _use_fake()
    _patch_llm()
    writer = FakeWriter(NUDE)

    async def key(_aid):
        return "test-key-not-real"

    async def media(_aid, ref):
        return list(folders.get(ref, []))

    async def dupes(_aid):
        return []
    with patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: FakeOfferJev()), \
            patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes), \
            patch.object(llm_client, "chat", writer):
        res = await run_once(aid, "welcome_chatter_for_info", payload={
            **STANDARD, "closing_offers": offers, "bundle_photos": photos, "bundle_videos": videos})
    assert res["status"] == "ok" and res["closing_ppvs_sent"] == 1, res
    return fake.sent[0], writer


def case_explicit_rules_variant():
    plain, explicit = wb.system(), wb.system(explicit=True)
    assert plain == wb.system(False) and "Never call it explicit" in plain, plain
    assert explicit != plain and "Never call it explicit" not in explicit, explicit
    assert "GROUND TRUTH" in explicit and wb.JSON_CONTRACT in explicit, explicit
    assert wb.messages(["x"], [], explicit=True)[0]["content"] == explicit
    assert wb.messages(["x"], [])[0]["content"] == plain


async def case_teaser_lines_explicit_keeps_nude_lines():
    writer = FakeWriter(NUDE)
    with patch.object(llm_client, "chat", writer):
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["topless on the bed"], [], banned_words=[],
                                    restrict_lang=None, v=_voice.HER, explicit=True)
        assert got == (NUDE, "writer"), got
        assert writer.calls[-1]["messages"][0]["content"] == wb.system(True), writer.calls[-1]
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["topless on the bed"], [], banned_words=[],
                                    restrict_lang=None, v=_voice.HER)
        assert got == (list(wb.FALLBACK_LINES), "template: content claim"), got
        assert writer.calls[-1]["messages"][0]["content"] == wb.system(False), writer.calls[-1]
    with patch.object(llm_client, "chat", FakeWriter(["add me on snapchat", "u wanted a peek"])):
        lines, _ = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["x"], [], banned_words=[],
                                         restrict_lang=None, v=_voice.HER, explicit=True)
    assert lines == list(wb.FALLBACK_LINES), lines


async def _explicit_lines(lines: list[str]) -> tuple[list[str], str]:
    with patch.object(llm_client, "chat", FakeWriter(lines)):
        return await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["topless on the bed"], [], banned_words=[],
                                     restrict_lang=None, v=_voice.HER, explicit=True)


async def case_explicit_variant_still_rejects_prices_and_numbers():
    for lines in (["unlock this set for $5", "all explicit, all me"], ["just five bucks babe", "all explicit"],
                  ["my nude set", "only 10 tonight"]):
        got = await _explicit_lines(lines)
        assert got[0] == list(wb.FALLBACK_LINES) and got[1] == "template: number", (lines, got)
    assert wb.prices("unlock this for $5") and not wb.prices("my nude set just for u")


async def case_explicit_variant_scans_the_joined_lines_for_contact_details():
    for lines in (["save my", "number babe 🙈"], ["call nine one seven", "five five five"]):
        got = await _explicit_lines(lines)
        assert got[0] == list(wb.FALLBACK_LINES), (lines, got)
    got = await _explicit_lines(["save my", "number babe 🙈"])
    assert got[1] == "template: outbound guard", got


async def case_held_explicit_caption_is_revalidated_before_send():
    from automations import welcome_chatter_for_info as wc
    held_text = "held explicit caption"

    def prep_with(reclassify: bool):
        async def prep(aid, fan):
            if reclassify:
                async with get_session() as s:
                    for mid in (3001, 3002):
                        (await s.get(VaultItem, (aid, mid))).explicitness_tier = "sfw"
            held = wc._ClosingPPV(held_text, [3001, 3002], 9500, "feet", "w", (2, 0),
                                  tiers=wb.tiers_of(True), explicit=True)
            await wc._set_close_anchor(aid, fan, None, held, tries=1)
        return prep
    table = [("items reclassified sfw", "acc_xc8", 8608, _offers(True), True, False),
             ("lead offer unflagged", "acc_xc9", 8609, _offers(False), False, False),
             ("both still hold", "acc_xc10", 8610, _offers(True), False, True)]
    for name, aid, fan, offers, reclassify, kept in table:
        (_, text, kw), _ = await _close(aid, fan, offers, {"vf:7": [*EXP_P, *EXP_V]}, 25, 7,
                                        prep=prep_with(reclassify))
        assert (text == held_text) is kept, (name, text)
        if kept:
            assert kw["media_files"] == [3001, 3002], (name, kw)


async def case_explicit_lead_with_explicit_items_gets_the_variant():
    (_, text, kw), writer = await _close("acc_xc1", 8601, _offers(True), {"vf:7": [*EXP_P, *EXP_V]}, 25, 7)
    assert set(kw["media_files"]) <= {*EXP_P, *EXP_V}, kw
    assert writer.calls[0]["messages"][0]["content"] == wb.system(True), writer.calls[0]
    assert text == wb.render("standard gift", 25, 7, NUDE), text


async def case_every_other_bundle_keeps_the_tease_rules_and_guard():
    table = [
        ("explicit lead, only tease items", "acc_xc2", 8602, _offers(True), {"vf:7": [*SFW_P, *SFW_V]}, 12, 3),
        ("plain lead", "acc_xc3", 8603, _offers(False), {"vf:7": [*EXP_P, *EXP_V, *SFW_P, *SFW_V]}, 12, 3),
        ("plain lead, explicit top-up", "acc_xc4", 8604, _offers(False, True),
         {"vf:7": [*SFW_P, *SFW_V], "of:88": TOP_EXP_P}, 20, 3),
    ]
    for name, aid, fan, offers, folders, photos, videos in table:
        (_, text, kw), writer = await _close(aid, fan, offers, folders, photos, videos)
        assert writer.calls[0]["messages"][0]["content"] == wb.system(False), name
        assert text == wb.render("standard gift", photos, videos, list(wb.FALLBACK_LINES)), (name, text)
        if name == "plain lead, explicit top-up":
            assert set(kw["media_files"]) & set(TOP_EXP_P), (name, kw)


async def case_bundle_flags_explicit_items():
    aid, fan = "acc_xc5", 8605
    await _seed(aid, fan)

    async def media(_aid, ref):
        return list({"vf:7": [*EXP_P, *EXP_V], "of:88": [*SFW_P, *SFW_V]}.get(ref, []))

    async def dupes(_aid):
        return []
    with patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes):
        b, _ = await wb.assemble(aid, fan, wo.offers_of(_offers(True)), 0, 5, 1)
        assert b is not None and b.explicit, b
        b, _ = await wb.assemble(aid, fan, wo.offers_of(_offers(True)), 1, 5, 1)
        assert b is not None and set(b.media_ids) <= {*SFW_P, *SFW_V} and not b.explicit, b


async def _bundle_rows(aid: str, offers: list[dict]) -> tuple[str, list[str]]:
    await _seed_account(aid)
    cfg = await api._config(aid, {"closing_offers": offers}, "deepseek-v4-flash", llm_capped=True)
    node = next(n for n in wcfi_rules.rules(cfg)["nodes"] if n["id"] == "offer_pick")
    call = next(b for b in node["blocks"] if b["label"] == "Call")
    bundle = next(r[1] for r in call["rows"] if r[0] == "bundle")
    return bundle, [b.get("text", "") for b in node["blocks"]]


async def case_rules_page_tiers_follow_the_explicit_flag():
    bundle, texts = await _bundle_rows("acc_xc6", _offers(False))
    assert "sfw / suggestive only" in bundle and wb.system(True) not in texts, bundle
    bundle, texts = await _bundle_rows("acc_xc7", _offers(True))
    assert "sfw / suggestive only" not in bundle and "explicit" in bundle, bundle
    assert wb.system(True) in texts and wb.system(False) in texts, texts


def case_variant_wording_in_catalog():
    src = (_ROOT / "service" / "automations" / "wcfi_bundle.py").read_text(encoding="utf-8")
    block = "RULES_EXPLICIT = (" + src.split("RULES_EXPLICIT = (", 1)[1].split(")\n", 1)[0] + ")"
    doc = (_ROOT / "docs" / "prompts" / "new" / "current-repo.md").read_text(encoding="utf-8")
    entry = doc.split("### NEW-181 ", 1)[1].split("\n### ", 1)[0]
    assert block in entry, block
    readme = (_ROOT / "docs" / "prompts" / "README.md").read_text(encoding="utf-8")
    row = next(ln for ln in readme.splitlines() if ln.startswith("| NEW-181 |"))
    assert "RULES_EXPLICIT" in row, row


_harness.run()
