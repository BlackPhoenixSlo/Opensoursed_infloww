#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import update  # noqa: E402

import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import wcfi_bundle as wb  # noqa: E402
from automations import wcfi_offers as wo, wcfi_sell  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, VaultItem  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()

patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()

ALL = ("sfw", "suggestive", "explicit", "hardcore")
EXP_P, EXP_V = list(range(2001, 2031)), list(range(2101, 2109))
LEAD_SFW_P, LEAD_SFW_V = list(range(2301, 2313)), list(range(2401, 2404))
TOP_SFW_P, TOP_EXP_P = list(range(2501, 2516)), list(range(2601, 2611))
FOLDERS = {"vf:7": [*EXP_P, *EXP_V, *LEAD_SFW_P, *LEAD_SFW_V], "of:88": [*TOP_SFW_P, *TOP_EXP_P]}
ITEMS = {**{m: ("photo", "explicit" if m % 2 else "hardcore") for m in EXP_P},
         **{m: ("video", "explicit") for m in EXP_V}, **{m: ("photo", "sfw") for m in LEAD_SFW_P},
         **{m: ("video", "suggestive") for m in LEAD_SFW_V}, **{m: ("photo", "sfw") for m in TOP_SFW_P},
         **{m: ("photo", "explicit") for m in TOP_EXP_P}}
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500}


def _offers(lead_explicit: bool, top_explicit: bool = False) -> list[dict]:
    return [{"label": "feet", "refs": ["vf:7"], "caption": "", "explicit": lead_explicit},
            {"label": "ass", "ref": "of:88", "caption": "", "explicit": top_explicit}]


async def _seed_items(aid: str, items: dict = ITEMS) -> None:
    async with get_session() as s:
        for mid, (kind, tier) in items.items():
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps({"people_count": 1}), operator_overrides_json="{}"))


class FakeOfferJev:
    def __init__(self, choice: str):
        self.choice = choice

    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        return SimpleNamespace(choices={"offer": SimpleNamespace(choice=self.choice,
                                                                  probabilities={self.choice: 0.9})})


def _patches(folders=FOLDERS, jev: str = "offer_1"):
    async def key(_aid):
        return "test-key-not-real"

    async def media(_aid, ref):
        return list(folders.get(ref, []))

    async def dupes(_aid):
        return []
    fake = FakeOfferJev(jev)
    return (patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: fake),
            patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes))


async def _seed_done(aid: str, fan_id: int) -> None:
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


async def _close(aid: str, payload: dict, folders=FOLDERS):
    fake = _use_fake()
    _patch_llm()
    a, b, c, d = _patches(folders)
    with a, b, c, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    assert res["status"] == "ok", res
    return res, fake


def case_validate_and_read_explicit():
    ok = [{"label": "a", "ref": "vf:1", "explicit": True}, {"label": "b", "ref": "vf:2", "explicit": False}]
    assert wo.validate_offers(ok) == {}
    for bad in ("yes", 1, 0, None, [True]):
        got = wo.validate_offers([{"label": "a", "ref": "vf:1", "explicit": bad}])
        assert "closing_offers[0].explicit" in got, (bad, got)
    got = wo.offers_of([*ok, {"label": "c", "ref": "vf:3"}, {"label": "d", "ref": "vf:4", "explicit": "yes"}])
    assert [(o.label, o.explicit) for o in got] == [("a", True), ("b", False), ("c", False)], got
    assert wo.offers_of([{"label": "a", "ref": "vf:1"}]) == [wo.Offer("a", ("vf:1",), "")]


def case_tiers_of_and_from():
    assert wb.tiers_of(False) == wb.TEASE_TIERS == ("sfw", "suggestive")
    assert wb.tiers_of(True) == ALL
    assert wb.tiers_from(["explicit", "sfw", "hardcore", "suggestive"]) == ALL
    assert wb.tiers_from(["suggestive", "sfw"]) == wb.TEASE_TIERS
    for bad in (None, [], "sfw", ["sfw", "nude"], [1], {"sfw": 1}):
        assert wb.tiers_from(bad) == wb.TEASE_TIERS, bad


async def case_tease_items_reads_at_the_asked_tiers():
    aid = "acc_ct1"
    await _seed_account(aid)
    await _seed_items(aid, {1: ("photo", "sfw"), 2: ("video", "suggestive"), 3: ("photo", "explicit"),
                            4: ("photo", "hardcore"), 5: ("photo", None), 6: ("gif", "explicit")})
    assert sorted(await wb.tease_items(aid, [1, 2, 3, 4, 5, 6])) == [1, 2]
    assert sorted(await wb.tease_items(aid, [1, 2, 3, 4, 5, 6], wb.tiers_of(True))) == [1, 2, 3, 4]


async def case_assemble_keeps_each_pools_tier():
    exp_only = {**FOLDERS, "vf:7": [*EXP_P, *EXP_V]}
    table = [
        ("explicit lead takes every tier", True, False, FOLDERS, 40, 7,
         lambda m: m <= set(FOLDERS["vf:7"]) and len(m & set(EXP_P)) >= 28 and m & set(LEAD_SFW_P), ALL),
        ("explicit lead, plain top-up", True, False, exp_only, 40, 7,
         lambda m: set(EXP_P) <= m and not m & set(TOP_EXP_P) and len(m & set(TOP_SFW_P)) == 10, ALL),
        ("plain lead, plain top-up", False, False, FOLDERS, 25, 3,
         lambda m: not m & {*EXP_P, *EXP_V, *TOP_EXP_P} and set(LEAD_SFW_P) <= m and set(LEAD_SFW_V) <= m,
         wb.TEASE_TIERS),
        ("plain lead, explicit top-up", False, True, FOLDERS, 37, 3,
         lambda m: not m & {*EXP_P, *EXP_V} and set(TOP_EXP_P) <= m and set(TOP_SFW_P) <= m, ALL),
    ]
    for i, (name, lead_x, top_x, folders, photos, videos, check, tiers) in enumerate(table):
        aid, fan = f"acc_ct2_{i}", 8400 + i
        await _seed_done(aid, fan)
        await _seed_items(aid)
        _, _, m, d = _patches(folders)
        with m, d:
            b, _ = await wb.assemble(aid, fan, wo.offers_of(_offers(lead_x, top_x)), 0, photos, videos)
        assert b is not None, name
        media = set(b.media_ids)
        assert len(b.photos) == photos and len(b.videos) == videos, (name, b)
        assert check(media), (name, sorted(media))
        assert b.tiers == tiers, (name, b.tiers)


async def case_overlap_takes_tiers_from_the_pool_picked_from():
    aid, fan = "acc_ct8", 8450
    await _seed_done(aid, fan)
    await _seed_items(aid)
    folders = {"vf:7": [*LEAD_SFW_P, *LEAD_SFW_V], "of:88": [*LEAD_SFW_P, *TOP_EXP_P]}
    _, _, m, d = _patches(folders)
    with m, d:
        b, _ = await wb.assemble(aid, fan, wo.offers_of(_offers(False, True)), 0, 12, 3)
        assert b is not None and set(b.media_ids) == {*LEAD_SFW_P, *LEAD_SFW_V}, b
        assert b.tiers == wb.TEASE_TIERS and not b.topped, b
        async with get_session() as s:
            await s.execute(update(VaultItem).where(VaultItem.account_id == aid,
                                                    VaultItem.media_id == LEAD_SFW_P[0]).values(explicitness_tier="explicit"))
        assert not await wb.still_eligible(aid, fan, b.media_ids, tiers=b.tiers)


async def case_held_round_trip_keeps_tiers():
    aid, fan = "acc_ct3", 8410
    await _seed_done(aid, fan)
    ppv = wc._ClosingPPV("cap", [2001, 2101], 9500, "feet", "w", (1, 1), tiers=ALL)
    assert ppv.held()["tiers"] == list(ALL)
    await wc._set_close_anchor(aid, fan, None, ppv, tries=1)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
    held = wc._pending_ppv(f)
    assert (held.media_ids, held.bundle, held.tiers, held.tries) == ([2001, 2101], (1, 1), ALL, 1), held
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        raw = fan_state(f, wo.PENDING_KEY)
        del raw["ppv"]["tiers"]
        put_fan_state(f, wo.PENDING_KEY, raw)
    async with get_session() as s:
        legacy = wc._pending_ppv(await s.get(Fan, (aid, fan)))
    assert legacy.tiers == wb.TEASE_TIERS and legacy.media_ids == [2001, 2101], legacy
    assert wc._ClosingPPV("x", [1], 100).tiers == wb.TEASE_TIERS


async def case_still_eligible_at_the_bundles_tiers():
    aid, fan = "acc_ct4", 8420
    await _seed_done(aid, fan)
    await _seed_items(aid)
    ids = [2001, 2002, 2101, 2301]
    _, _, m, d = _patches()
    with m, d:
        assert await wb.still_eligible(aid, fan, ids, tiers=ALL)
        assert not await wb.still_eligible(aid, fan, ids)
        async with get_session() as s:
            await s.execute(update(VaultItem).where(VaultItem.account_id == aid, VaultItem.media_id == 2002)
                            .values(removed_at=datetime(2026, 7, 2)))
        assert not await wb.still_eligible(aid, fan, ids, tiers=ALL)


async def case_explicit_bundle_sends():
    aid, fan = "acc_ct5", 8430
    await _seed_done(aid, fan)
    await _seed_items(aid)
    res, fake = await _close(aid, {**STANDARD, "closing_offers": _offers(True)})
    assert res["closing_ppvs_sent"] == 1 and len(fake.sent) == 1, (res, fake.sent)
    _, text, kw = fake.sent[0]
    media = set(kw["media_files"])
    assert len(media) == 32 and media <= set(FOLDERS["vf:7"]) and media & set(EXP_P), media
    assert kw["price"] == wo.price_arm([9500, 14500], fan) / 100, kw
    async with get_session() as s:
        st = fan_state(await s.get(Fan, (aid, fan)), wo.STATE_KEY)
    assert (st["arm"], st["bundle"]) == ("bundle", {"photos": 25, "videos": 7}), st


async def case_held_explicit_bundle_survives_the_recheck():
    held = wc._ClosingPPV("held bundle", [2001, 2101], 9500, "feet", "w", (1, 1), tiers=ALL)
    aid, fan = "acc_ct6", 8440
    await _seed_done(aid, fan)
    await _seed_items(aid)
    await wc._set_close_anchor(aid, fan, None, held, tries=1)
    res, fake = await _close(aid, {**STANDARD, "closing_offers": []})
    assert [(t, kw["media_files"], kw["price"]) for _, t, kw in fake.sent] == [
        ("held bundle", [2001, 2101], 95.0)], fake.sent
    aid, fan = "acc_ct7", 8441
    await _seed_done(aid, fan)
    await _seed_items(aid)
    legacy = wc._ClosingPPV("held bundle", [2001, 2101], 9500, "feet", "w", (1, 1))
    await wc._set_close_anchor(aid, fan, None, legacy, tries=1)
    res, fake = await _close(aid, STANDARD)
    assert [(t, kw["media_files"]) for _, t, kw in fake.sent] == [("standard gift", [501, 502])], fake.sent


_harness.run()
