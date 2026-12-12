#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import wcfi_bundle as wb  # noqa: E402
from automations import wcfi_offers as wo, wcfi_sell  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, VaultItem  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()

ALL = ("sfw", "suggestive", "explicit", "hardcore")
SOLO = {"people_count": 1}
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500}
OFFERS = [{"label": "feet", "refs": ["vf:7"], "caption": "feet cap"}, {"label": "ass", "ref": "of:88", "caption": ""}]
SMALL = {"bundle_photos": 12, "bundle_videos": 2}
ARMS = {9500, 14500}

LEAD_P, LEAD_V = list(range(3001, 3013)), [3101, 3102]
HALF_P, TOP_P = list(range(3201, 3207)), list(range(3301, 3309))
EXP_P = list(range(3401, 3406))


def _photos(ids, tier="sfw", fields=SOLO):
    return {m: ("photo", tier, fields) for m in ids}


ITEMS = {**_photos(LEAD_P), **{m: ("video", "suggestive", SOLO) for m in LEAD_V}, **_photos(HALF_P),
         **_photos(TOP_P, "suggestive"), **_photos(EXP_P, "explicit")}


async def _seed_items(aid: str, items: dict) -> None:
    async with get_session() as s:
        for mid, (kind, tier, fields) in items.items():
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps(fields), operator_overrides_json="{}"))


class FakeOfferJev:
    def __init__(self, choice: str):
        self.choice = choice

    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        return SimpleNamespace(choices={"offer": SimpleNamespace(choice=self.choice,
                                                                  probabilities={self.choice: 0.9})})


async def _seed_done(aid: str, fan_id: int, msgs: tuple[str, ...] = ("i really love feet",)) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", m) for m in msgs])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        for k, v in {"real_name": "Jack", "his_age": "31", "home_city": "Austin", "home_country": "USA",
                     "hobbies": "hiking", "occupation": "engineer", "likes_boobs": True,
                     "recent_events": '["a trip"]', "fetishes": "feet"}.items():
            setattr(f, k, v)
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])


async def _close(aid: str, payload: dict, folders: dict, jev: str = "offer_1", media=None):
    async def key(_aid):
        return "test-key-not-real"

    async def _media(_aid, ref):
        return list(folders.get(ref, []))
    media = media or _media

    async def dupes(_aid):
        return []
    seen: list = []
    real = wc._close_with_ppv

    async def spy(t, ppv, reason, msg_n):
        seen.append(ppv)
        return await real(t, ppv, reason, msg_n)
    fake = _use_fake()
    _patch_llm()
    fake_jev = FakeOfferJev(jev)
    with patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: fake_jev), \
            patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes), \
            patch.object(wc, "_close_with_ppv", spy):
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    assert res["status"] == "ok", res
    return res, fake, seen


async def case_each_rung_fires_when_the_one_above_is_short():
    table = [
        ("bundle", STANDARD, {"vf:7": [*LEAD_P, *LEAD_V], "of:88": TOP_P}, "offer_1", "bundle",
         lambda m, kw: m <= {*LEAD_P, *LEAD_V} and len(m) == 14 and kw["price"] * 100 in ARMS),
        ("topped bundle", STANDARD, {"vf:7": HALF_P, "of:88": TOP_P}, "offer_1", "bundle",
         lambda m, kw: set(HALF_P) <= m and len(m & set(TOP_P)) == 6 and kw["price"] * 100 in ARMS),
        ("offer at the small price", STANDARD, {"vf:7": HALF_P, "of:88": []}, "offer_1", "offer",
         lambda m, kw: m <= set(HALF_P) and len(m) == 3 and kw["price"] == 15.0),
        ("offer, no legacy set", {}, {"vf:7": HALF_P, "of:88": []}, "offer_1", "offer",
         lambda m, kw: m <= set(HALF_P) and len(m) == 3 and kw["price"] == 10.0),
        ("jev unsure: first offer leads", STANDARD, {"vf:7": HALF_P, "of:88": []}, "none_clear", "offer",
         lambda m, kw: m <= set(HALF_P) and len(m) == 3 and kw["price"] == 15.0),
        ("unflagged explicit folder: legacy, never its explicit items", STANDARD, {"vf:7": EXP_P, "of:88": []},
         "offer_1", "legacy", lambda m, kw: m == {501, 502}),
        ("legacy set", STANDARD, {"vf:7": [], "of:88": TOP_P}, "offer_1", "legacy",
         lambda m, kw: m == {501, 502} and kw["price"] == 15.0),
        ("nothing", {}, {}, "offer_1", None, None),
    ]
    for i, (name, std, folders, jev, rung, check) in enumerate(table):
        aid, fan = f"acc_cl1_{i}", 8600 + i
        await _seed_done(aid, fan)
        await _seed_items(aid, ITEMS)
        res, fake, seen = await _close(aid, {**std, **SMALL, "closing_offers": OFFERS}, folders, jev)
        if rung is None:
            assert res["closing_ppvs_sent"] == 0 and fake.sent == [] and seen == [None], (name, fake.sent, seen)
            continue
        assert res["closing_ppvs_sent"] == 1 and len(fake.sent) == 1, (name, res, fake.sent)
        _, _, kw = fake.sent[0]
        assert check(set(kw["media_files"]), kw), (name, kw)
        assert seen[-1].rung == rung, (name, seen[-1].rung, seen[-1].why)
        assert ("topped up" in seen[-1].why) == (name == "topped bundle"), (name, seen[-1].why)


async def case_why_carries_lead_fit_and_skip_counts():
    fit, explicit, duo = list(range(4001, 4005)), list(range(4101, 4153)), list(range(4201, 4206))
    items = {**_photos(fit), **_photos(explicit, "explicit"), **_photos(duo, "suggestive", {"people_count": 2})}
    aid, fan = "acc_cl2", 8620
    await _seed_done(aid, fan)
    await _seed_items(aid, items)
    res, fake, seen = await _close(aid, {**STANDARD, **SMALL, "closing_offers": OFFERS},
                                   {"vf:7": [*fit, *explicit, *duo], "of:88": []})
    ppv = seen[-1]
    assert "lead: 4 fit of 61 (52 explicit, 5 not solo)" in ppv.why, ppv.why
    assert "too few tease items" in ppv.why and ppv.rung == "offer", (ppv.rung, ppv.why)


async def case_assemble_counts_every_skip_reason():
    aid, fan = "acc_cl3", 8630
    await _seed_done(aid, fan)
    await _seed_items(aid, {
        **_photos(LEAD_P), 4301: ("photo", "explicit", SOLO), 4302: ("photo", "sfw", {"people_count": 3}),
        4303: ("photo", "sfw", {"people_count": 1, "sellable": False}), 4304: ("photo", "sfw", {}),
        4305: ("photo", None, {}), 4306: ("photo", None, SOLO), 4307: ("photo", "sfw", SOLO),
        9001: ("photo", "sfw", SOLO)})
    async with get_session() as s:
        (await s.get(VaultItem, (aid, 4307))).removed_at = datetime(2026, 7, 2)

    async def media(_aid, ref):
        return {"vf:7": [*LEAD_P, *range(4301, 4309)], "of:88": [9001]}.get(ref, [])

    async def dupes(_aid):
        return []
    with patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes):
        b, lead = await wb.assemble(aid, fan, wo.offers_of(OFFERS), 0, 12, 0)
        assert b is not None and set(b.photos) == set(LEAD_P), b
        assert (lead.fit, lead.total) == (12, 20), lead
        assert lead.skips == {"explicit": 1, "not solo": 1, "not sellable": 1, "no AI fields": 2, "no tier": 1,
                              "not in vault": 2}, lead
        assert lead.fit + sum(lead.skips.values()) == lead.total, lead
        assert str(lead) == ("12 fit of 20 (2 no AI fields, 2 not in vault, 1 explicit, 1 no tier, 1 not sellable, "
                             "1 not solo)"), lead
        b, lead = await wb.assemble(aid, fan, wo.offers_of(OFFERS), 1, 12, 0)
        assert b is not None and lead == wb.Lead(1, 1, {}) and str(lead) == "1 fit of 1", (b, lead)
    assert await wb.assemble(aid, fan, [], 0, 12, 0) == (None, None)


def case_short_bundle_needs_photos_only():
    photos = {m: wb.Tease("photo", f"n{m}") for m in range(5001, 5032)}
    b = wb.pick([list(photos)], photos, [], set(), 25, 7, "s")
    assert b is not None and len(b.photos) == 25 and b.videos == [], b
    vids = {**photos, **{m: wb.Tease("video", "") for m in (5101, 5102, 5103)}}
    b = wb.pick([list(vids)], vids, [], set(), 25, 7, "s")
    assert len(b.photos) == 25 and sorted(b.videos) == [5101, 5102, 5103], b
    nine = {m: photos[m] for m in range(5001, 5010)}
    assert wb.pick([list(nine)], {**nine, **{m: vids[m] for m in (5101, 5102, 5103)}}, [], set(), 25, 7, "s") is None
    only_vids = {m: vids[m] for m in (5101, 5102, 5103)}
    assert sorted(wb.pick([list(only_vids)], only_vids, [], set(), 0, 7, "s").videos) == [5101, 5102, 5103]
    assert wb.pick([[5101]], {5101: vids[5101]}, [], set(), 0, 7, "s") is None


async def case_noclie_like_folders_bundle_at_the_arms():
    tease_p, exp_p = list(range(6001, 6032)), list(range(6101, 6108))
    folders = {"of:18332527": [*tease_p[:15], *exp_p[:4]], "of:18227593": [*tease_p[15:19], *exp_p[4:]],
               "of:18353106": tease_p[19:]}
    aid, fan = "acc_cl4", 8640
    await _seed_done(aid, fan)
    await _seed_items(aid, {**_photos(tease_p, "suggestive"), **_photos(exp_p, "explicit")})
    noclie = [{"label": "Noclie", "refs": list(folders), "caption": ""}]
    legacy = {"closing_ppv_text": "gift", "closing_ppv_media_ids": list(range(7001, 7025)),
              "closing_ppv_price_cents": 1000}
    res, fake, seen = await _close(aid, {**legacy, "closing_offers": noclie, "bundle_photos": 25,
                                         "bundle_videos": 7}, folders)
    _, _, kw = fake.sent[0]
    assert kw["price"] * 100 in ARMS and len(kw["media_files"]) == 25, kw
    assert set(kw["media_files"]) <= set(tease_p), kw
    assert seen[-1].rung == "bundle" and seen[-1].bundle == (25, 0), seen[-1].why
    assert "lead: 31 fit of 38 (7 explicit)" in seen[-1].why, seen[-1].why


async def case_rung_rides_the_held_payload():
    aid, fan = "acc_cl5", 8650
    await _seed_done(aid, fan)
    for rung, ppv in (("bundle", wc._ClosingPPV("cap", [1, 2], 9500, "feet", "w", bundle=(2, 0))),
                      ("offer", wc._ClosingPPV("cap", [1, 2], 1000, "feet", "w")),
                      ("legacy", wc._ClosingPPV("cap", [1, 2], 1000))):
        assert ppv.rung == rung and ppv.held()["rung"] == rung, (rung, ppv.arm)
        await wc._set_close_anchor(aid, fan, None, ppv, tries=1)
        async with get_session() as s:
            assert wc._pending_ppv(await s.get(Fan, (aid, fan))).rung == rung


async def case_unconfigured_account_sends_nothing():
    aid, fan = "acc_cl6", 8660
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)
    res, fake, seen = await _close(aid, {}, {"vf:7": LEAD_P})
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], (res, fake.sent)


async def case_close_record_keeps_the_bundle_tiers():
    rec = wo.close_record(offer="feet", price_cents=9500, msg_id=1, at=datetime(2026, 7, 1), bundle=(1, 0),
                          arm="bundle", media_ids=[1], tiers=ALL, close_reason="info", close_msg_n=10)
    assert rec["tiers"] == list(ALL), rec
    assert wo.close_record(offer=None, price_cents=1000, msg_id=1, at=datetime(2026, 7, 1), close_reason="info",
                           close_msg_n=10)["tiers"] == list(wb.TEASE_TIERS)
    aid, fan = "acc_cl7", 8670
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)
    explicit = [{**OFFERS[0], "explicit": True}, OFFERS[1]]
    res, fake, _ = await _close(aid, {**STANDARD, "closing_offers": explicit, "bundle_photos": 12,
                                      "bundle_videos": 0}, {"vf:7": [*HALF_P, *EXP_P, *LEAD_P[:1]]})
    async with get_session() as s:
        st = fan_state(await s.get(Fan, (aid, fan)), wo.STATE_KEY)
    assert st["arm"] == "bundle" and st["tiers"] == list(ALL), st


async def case_offer_rung_applies_the_folders_eligibility():
    duo, bare = list(range(4401, 4404)), list(range(4501, 4504))
    items = {**_photos(HALF_P[:2]), **_photos(EXP_P, "explicit"), **_photos(duo, "sfw", {"people_count": 2}),
             **_photos(bare, "sfw", {})}
    folder = {"vf:7": [*HALF_P[:2], *EXP_P, *duo, *bare], "of:88": []}
    for i, (explicit, want) in enumerate(((False, set(HALF_P[:2])), (True, None))):
        aid, fan = f"acc_cl8_{i}", 8680 + i
        await _seed_done(aid, fan)
        await _seed_items(aid, items)
        offers = [{**OFFERS[0], "explicit": explicit}, OFFERS[1]]
        res, fake, seen = await _close(aid, {**STANDARD, **SMALL, "closing_offers": offers}, folder)
        got = set(fake.sent[0][2]["media_files"])
        assert seen[-1].rung == "offer", (explicit, seen[-1].why)
        if want is not None:
            assert got == want, (explicit, got)
        else:
            assert len(got) == 3 and got <= {*HALF_P[:2], *EXP_P}, got


async def case_mixed_bundle_recheck_is_per_item():
    aid, fan = "acc_cl9", 8690
    await _seed_done(aid, fan)
    await _seed_items(aid, {**_photos([4601]), 4602: ("photo", "explicit", SOLO), 4603: ("photo", "explicit", SOLO)})

    async def dupes(_aid):
        return []
    with patch.object(wo, "dupe_groups", dupes):
        assert await wb.still_eligible(aid, fan, [4601, 4602], tiers=ALL, wide=[4602])
        assert not await wb.still_eligible(aid, fan, [4601, 4603], tiers=ALL, wide=[4601]), "reclassified item"
        assert await wb.still_eligible(aid, fan, [4601, 4603], tiers=ALL)
    pools = [[4602], [4601]]
    teases = {4601: wb.Tease("photo", ""), 4602: wb.Tease("photo", "")}
    b = wb.pick(pools, teases, [], set(), 1, 0, "s", [ALL, wb.TEASE_TIERS])
    assert b.wide == (4602,) and b.tiers == ALL, b


async def case_stale_held_bundle_resumes_at_the_offer_rung():
    aid, fan = "acc_cl10", 8700
    await _seed_done(aid, fan)
    await _seed_items(aid, {**ITEMS, 4701: ("photo", "explicit", SOLO)})
    held = wc._ClosingPPV("held bundle", [4701, *HALF_P[:1]], 9500, "feet", "w", (2, 0))
    await wc._set_close_anchor(aid, fan, None, held, tries=1)
    res, fake, seen = await _close(aid, {**STANDARD, **SMALL, "closing_offers": OFFERS},
                                   {"vf:7": HALF_P, "of:88": []})
    assert len(fake.sent) == 1 and set(fake.sent[0][2]["media_files"]) <= set(HALF_P), fake.sent
    assert fake.sent[0][2]["price"] == 15.0, fake.sent
    async with get_session() as s:
        st = fan_state(await s.get(Fan, (aid, fan)), wo.STATE_KEY)
    assert st["rung"] == "offer" and "held bundle no longer eligible" in st["why"], st


async def case_unreadable_top_up_folder_keeps_the_lead_bundle():
    aid, fan = "acc_cl11", 8710
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)

    async def media(_aid, ref):
        if ref == "of:88":
            raise RuntimeError("folder read failed")
        return [*LEAD_P, *LEAD_V]
    res, fake, seen = await _close(aid, {**STANDARD, **SMALL, "closing_offers": OFFERS}, {}, media=media)
    assert seen[-1].rung == "bundle" and len(fake.sent[0][2]["media_files"]) == 14, seen[-1].why


async def case_sent_close_keeps_why_and_rung():
    aid, fan = "acc_cl12", 8720
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)
    await _close(aid, {**STANDARD, **SMALL, "closing_offers": OFFERS}, {"vf:7": [*LEAD_P, *LEAD_V], "of:88": []})
    async with get_session() as s:
        st = fan_state(await s.get(Fan, (aid, fan)), wo.STATE_KEY)
    assert st["rung"] == "bundle" and "lead: 14 fit of 14" in st["why"], st
    aid, fan = "acc_cl13", 8730
    await _seed_done(aid, fan)
    await _close(aid, dict(STANDARD), {})
    async with get_session() as s:
        st = fan_state(await s.get(Fan, (aid, fan)), wo.STATE_KEY)
    assert st["rung"] == "legacy" and st["why"] == "no offers: standard", st


async def case_standard_close_types_before_the_ppv():
    aid, fan = "acc_cl16", 8770
    await _seed_done(aid, fan)
    holds: list = []

    async def hold(_t, delay, quiet, stop=None):
        holds.append(delay)
        return False
    with patch.object(wc, "_hold_turn", hold):
        _res, fake, seen = await _close(aid, dict(STANDARD), {})
    assert seen[-1].bundle is None and len(fake.sent) == 1, (seen, fake.sent)
    assert holds, "no typing hold before the standard closing PPV"


async def case_already_sent_items_are_a_skip_reason():
    from db.models import VaultSend
    aid, fan = "acc_cl14", 8740
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)
    async with get_session() as s:
        s.add_all(VaultSend(account_id=aid, fan_id=fan, media_id=m, price_cents=900) for m in LEAD_P[:5])

    async def media(_aid, ref):
        return {"vf:7": LEAD_P, "of:88": []}.get(ref, [])

    async def dupes(_aid):
        return []
    with patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes):
        b, lead = await wb.assemble(aid, fan, wo.offers_of(OFFERS), 0, 12, 0)
    assert b is None and lead == wb.Lead(7, 12, {"already sent": 5}), (b, lead)


async def case_minor_at_the_close_is_flagged_before_any_write():
    from automations import pic_rating
    cases = [("gathered", ("i really love feet", "im 17")),
             ("cutoff", (*(f"feet pics? {i}" for i in range(10)), "im 17"))]
    for i, (name, msgs) in enumerate(cases):
        aid, fan = f"acc_cl15_{i}", 8750 + i
        await _seed_done(aid, fan, msgs)
        await _seed_items(aid, ITEMS)
        if name == "cutoff":
            async with get_session() as s:
                (await s.get(Fan, (aid, fan))).his_age = None
        res, fake, seen = await _close(aid, {**STANDARD, **SMALL, "closing_offers": OFFERS}, {"vf:7": LEAD_P})
        assert fake.sent == [] and res["closing_ppvs_sent"] == 0 and seen == [], (name, fake.sent, res)
        async with get_session() as s:
            assert pic_rating.flagged(await s.get(Fan, (aid, fan))), name
    aid, fan = "acc_cl15_facts", 8760
    await _seed_done(aid, fan, ("i really love feet", "im 17"))
    async with get_session() as s:
        (await s.get(Fan, (aid, fan))).his_age = None

    async def no_jev(*_a, **_k):
        return None

    async def extract(*_a, **_k):
        return {"his_age": "17"}
    with patch.object(wc, "_ask_jev", no_jev), patch.object(wc, "_extract_facts", extract):
        res, fake, seen = await _close(aid, dict(STANDARD), {})
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert pic_rating.flagged(f) and f.his_age is None and fake.sent == [], (f.his_age, fake.sent)


_harness.run()
