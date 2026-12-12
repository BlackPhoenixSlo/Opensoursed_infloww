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
from db.engine import get_session  # noqa: E402
from db.models import Fan, VaultFolder, VaultFolderItem, VaultItem  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()
patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()

SOLO = {"people_count": 1}
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500}
OFFERS = [{"label": "feet", "refs": ["vf:7"], "caption": ""}, {"label": "ass", "ref": "of:88", "caption": ""}]
SMALL = {"bundle_photos": 12, "bundle_videos": 2}
ARMS = {9500, 14500}
ON = {"closing_all_folders": True}

HALF_P, TOP_P = list(range(3201, 3207)), list(range(3301, 3309))
VAULT_P, VAULT_V = list(range(3501, 3531)), [3601, 3602, 3603]
EXP_P = list(range(3401, 3406))
REAL_FOLDER_MEDIA = wo.folder_media


def _items(ids, kind="photo", tier="sfw", fields=SOLO):
    return {m: (kind, tier, fields) for m in ids}


ITEMS = {**_items(HALF_P), **_items(TOP_P, tier="suggestive"), **_items(VAULT_P), **_items(VAULT_V, "video"),
         **_items(EXP_P, tier="explicit")}


async def _seed_items(aid: str, items: dict, of_lists: dict[int, tuple[str, list[int]]] | None = None) -> None:
    of_of: dict[int, list[dict]] = {}
    for lid, (name, ids) in (of_lists or {}).items():
        for m in ids:
            of_of.setdefault(m, []).append({"id": lid, "type": "custom", "name": name, "hasMedia": True})
    async with get_session() as s:
        for mid, (kind, tier, fields) in items.items():
            ls = of_of.get(mid, [])
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps(fields), operator_overrides_json="{}",
                            raw_json=json.dumps({"id": mid, "listStates": ls}),
                            of_folder_ids=json.dumps([x["id"] for x in ls])))


async def _seed_folder(aid: str, name: str, ids: list[int], deleted: bool = False) -> int:
    async with get_session() as s:
        f = VaultFolder(account_id=aid, name=name, deleted_at=datetime(2026, 7, 2) if deleted else None)
        s.add(f)
        await s.flush()
        s.add_all(VaultFolderItem(account_id=aid, folder_id=f.id, media_id=m) for m in ids)
        return f.id


class FakeOfferJev:
    def __init__(self, choice: str):
        self.choice = choice
        self.labels: list[list[str]] = []

    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        self.labels.append(list(questions["offer"].choices) if hasattr(questions["offer"], "choices") else [])
        return SimpleNamespace(choices={"offer": SimpleNamespace(choice=self.choice,
                                                                  probabilities={self.choice: 0.9})})


async def _seed_done(aid: str, fan_id: int, msgs: tuple[str, ...] = ("i really love feet",),
                     account: bool = True) -> None:
    if account:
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


async def _close(aid: str, payload: dict, folders: dict | None, jev: str = "offer_1"):
    async def key(_aid):
        return "test-key-not-real"

    async def _media(_aid, ref):
        return list(folders.get(ref, []))

    async def dupes(_aid):
        return []
    seen: list = []
    real = wc._close_with_ppv

    async def spy(t, ppv, reason, msg_n):
        seen.append(ppv)
        return await real(t, ppv, reason, msg_n)
    fake = _use_fake()
    _patch_llm()
    jev_client = FakeOfferJev(jev)
    with patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: jev_client), \
            patch.object(wo, "folder_media", REAL_FOLDER_MEDIA if folders is None else _media), \
            patch.object(wo, "dupe_groups", dupes), patch.object(wc, "_close_with_ppv", spy):
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    assert res["status"] == "ok", res
    return res, fake, seen


async def case_key_absent_or_off_is_the_03_ladder():
    table = [
        ("no folders, no legacy", {}, {}, None, None),
        ("no folders, legacy", STANDARD, {}, "legacy", lambda m, kw: m == {501, 502} and kw["price"] == 15.0),
        ("short folders, legacy", {**STANDARD, "closing_offers": OFFERS}, {"vf:7": HALF_P, "of:88": []}, "offer",
         lambda m, kw: m <= set(HALF_P) and len(m) == 3 and kw["price"] == 15.0),
        ("key false", {**STANDARD, "closing_offers": OFFERS, "closing_all_folders": False},
         {"vf:7": HALF_P, "of:88": []}, "offer", lambda m, kw: m <= set(HALF_P) and len(m) == 3),
        ("key false, nothing listed", {"closing_all_folders": False}, {}, None, None),
    ]
    for i, (name, std, folders, rung, check) in enumerate(table):
        aid, fan = f"acc_af1_{i}", 9100 + i
        await _seed_done(aid, fan)
        await _seed_items(aid, ITEMS, {101: ("Strip tease", VAULT_P)})
        await _seed_folder(aid, "Lingerie", VAULT_P[:10])
        res, fake, seen = await _close(aid, {**std, **SMALL}, folders)
        if rung is None:
            assert res["closing_ppvs_sent"] == 0 and fake.sent == [] and seen == [None], (name, fake.sent, seen)
            continue
        assert res["closing_ppvs_sent"] == 1 and len(fake.sent) == 1, (name, res, fake.sent)
        _, _, kw = fake.sent[0]
        assert check(set(kw["media_files"]), kw), (name, kw)
        assert seen[-1].rung == rung, (name, seen[-1].rung, seen[-1].why)


async def case_listed_folders_first_then_whole_vault():
    table = [
        ("short listed folders top up from the vault", {"vf:7": HALF_P, "of:88": []},
         lambda m: set(HALF_P) <= m and len(m - set(HALF_P)) == 8 and m - set(HALF_P) <= {*VAULT_P, *VAULT_V}),
        ("listed folders fill the photos: vault gives only the missing videos", {"vf:7": HALF_P, "of:88": TOP_P},
         lambda m: set(HALF_P) <= m and len(m & set(TOP_P)) == 6 and not m & set(VAULT_P)
         and len(m & set(VAULT_V)) == 2),
    ]
    for i, (name, folders, check) in enumerate(table):
        aid, fan = f"acc_af2_{i}", 9200 + i
        await _seed_done(aid, fan)
        await _seed_items(aid, ITEMS)
        res, fake, seen = await _close(aid, {**STANDARD, **SMALL, **ON, "closing_offers": OFFERS}, folders)
        assert len(fake.sent) == 1, (name, fake.sent, seen)
        _, _, kw = fake.sent[0]
        m = set(kw["media_files"])
        assert check(m), (name, sorted(m))
        assert not m & set(EXP_P), (name, m)
        assert seen[-1].rung == "bundle" and kw["price"] * 100 in ARMS, (name, seen[-1].why)
        assert seen[-1].offer == "feet" and "topped up" in seen[-1].why, (name, seen[-1].why)


AUTO = [("of", 101, "Strip tease", 9, 4), ("of", 102, "Shower", 3, 0), ("vf", 0, "Lingerie", 7, 0),
        ("vf", 0, "Feet", 5, 1), ("of", 103, "Gym", 2, 10), ("of", 104, "Beach", 4, 0), ("vf", 0, "Bed", 1, 0)]


async def _seed_auto(aid: str) -> dict[str, str]:
    items, of_lists, vfs, nxt = {}, {}, {}, 7001
    for kind, lid, name, fit, explicit in AUTO:
        ids = list(range(nxt, nxt + fit + explicit))
        nxt += 100
        items.update(_items(ids[:fit]))
        items.update(_items(ids[fit:], tier="explicit"))
        if kind == "of":
            of_lists[lid] = (name, ids)
        else:
            vfs[name] = ids
    await _seed_items(aid, items, of_lists)
    refs = {name: f"of:{lid}" for lid, (name, _) in of_lists.items()}
    for name, ids in vfs.items():
        refs[name] = f"vf:{await _seed_folder(aid, name, ids)}"
    await _seed_folder(aid, "Deleted", list(range(7001, 7010)), deleted=True)
    return refs


async def case_no_folders_listed_auto_offers_top_six_by_eligible_count():
    aid, fan = "acc_af3", 9300
    await _seed_done(aid, fan)
    refs = await _seed_auto(aid)
    offers = await wb.auto_offers(aid)
    want = ["Strip tease", "Lingerie", "Feet", "Beach", "Shower", "Gym"]
    assert [o.label for o in offers] == want, offers
    assert [o.refs for o in offers] == [(refs[n],) for n in want], (offers, refs)
    assert all(o.caption == "" and o.explicit is False for o in offers), offers
    res, fake, seen = await _close(aid, {**STANDARD, **SMALL, **ON}, None, jev="none_clear")
    assert len(fake.sent) == 1, (fake.sent, seen)
    ppv = seen[-1]
    assert ppv.rung == "bundle" and ppv.offer == "Strip tease", (ppv.rung, ppv.offer, ppv.why)
    m = set(fake.sent[0][2]["media_files"])
    assert set(range(7001, 7010)) <= m and len(m) == 12, sorted(m)


async def case_all_on_with_nothing_to_offer_sends_nothing():
    aid, fan = "acc_af4", 9400
    await _seed_done(aid, fan)
    await _seed_items(aid, _items(EXP_P, tier="explicit"), {105: ("Spicy", EXP_P)})
    assert await wb.auto_offers(aid) == []
    payload = {**SMALL, **ON}
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=True)
    assert cfg.offers == [] and not wc._closing_set(cfg) and not cfg.rate_on, cfg.offers
    probed: list = []
    real = wc.burst_refusal

    def spy(aid_, fan_, parts):
        probed.append(parts)
        return real(aid_, fan_, parts)
    with patch.object(wc, "burst_refusal", spy):
        res, fake, seen = await _close(aid, payload, None)
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], (res, fake.sent)
    assert all(p is None for p in seen), seen
    assert not any(p == list(wc._OFFER_PROBE) for p in probed), probed


async def case_whole_vault_pool_is_cached_per_account():
    aid = "acc_af5"
    await _seed_done(aid, 9500)
    await _seed_done(aid, 9501, account=False)
    await _seed_auto(aid)
    calls: list[str] = []
    real = wb._scan_vault

    async def counted(account_id):
        calls.append(account_id)
        return await real(account_id)
    with patch.object(wb, "_scan_vault", counted):
        await _close(aid, {**STANDARD, **SMALL, **ON}, None, jev="none_clear")
        await _close(aid, {**STANDARD, **SMALL, **ON}, None, jev="none_clear")
        await wb.auto_offers(aid)
        await wb.vault_pool(aid)
    assert calls == [aid], calls
    other = "acc_af5_other"
    await _seed_done(other, 9502)
    with patch.object(wb, "_scan_vault", counted):
        await wb.vault_pool(other)
    assert calls == [aid, other], calls


async def case_minor_at_an_all_folders_close_is_flagged_before_any_write():
    from automations import pic_rating
    for i, (msgs, age) in enumerate([(("i really love feet", "im 17"), "31"), (("i really love feet",), "15"),
                                     (("i really love feet",), "17 i think")]):
        aid, fan = f"acc_af6_{i}", 9600 + i
        await _seed_done(aid, fan, msgs)
        async with get_session() as s:
            (await s.get(Fan, (aid, fan))).his_age = age
        await _seed_auto(aid)
        res, fake, seen = await _close(aid, {**STANDARD, **SMALL, **ON}, None)
        assert fake.sent == [] and res["closing_ppvs_sent"] == 0 and seen == [], (msgs, age, fake.sent, res, seen)
        async with get_session() as s:
            assert pic_rating.flagged(await s.get(Fan, (aid, fan))), (msgs, age)


def case_recorded_age_under_18_is_a_minor():
    from automations import pic_rating
    for age, want in [("15", True), ("17", True), (" 16 ", True), ("17 i think", True), ("18", False), ("31", False),
                      ("", False), (None, False), ("old enough", False), ("118", False)]:
        assert pic_rating.recorded_minor(SimpleNamespace(his_age=age)) is want, age


async def case_create_payload_alone_never_starts_a_paid_close():
    from automation_catalog import _CREATE_PAYLOAD
    aid, fan = "acc_af7", 9700
    await _seed_done(aid, fan)
    await _seed_auto(aid)
    payload = dict(_CREATE_PAYLOAD["welcome_chatter_for_info"])
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=True)
    assert cfg.all_folders and cfg.offers == [] and not wc._closing_set(cfg) and not cfg.rate_on, cfg.offers
    for p in (payload, {**payload, **SMALL}):
        res, fake, seen = await _close(aid, p, None)
        assert res["closing_ppvs_sent"] == 0 and fake.sent == [] and all(x is None for x in seen), (p, fake.sent)


async def case_editor_saved_price_counts_as_a_configured_close():
    aid, fan = "acc_af7b", 9710
    await _seed_done(aid, fan)
    await _seed_auto(aid)
    payload = {**ON, **SMALL, "closing_ppv_price_cents": 1000, "closing_ppv_media_ids": []}
    model = await wc.resolve_model(aid, wc._PURPOSE, None)
    cfg = await wc._load_run_config(aid, payload, wc._PayloadKnobs.of(payload), model=model, llm_capped=True)
    assert cfg.closing is None and [o.label for o in cfg.offers][:1] == ["Strip tease"] and wc._closing_set(cfg), cfg.offers
    res, fake, seen = await _close(aid, payload, None, jev="none_clear")
    assert len(fake.sent) == 1 and seen[-1].rung == "bundle", (fake.sent, seen)
    off = {**SMALL, "closing_ppv_price_cents": 1000}
    cfg = await wc._load_run_config(aid, off, wc._PayloadKnobs.of(off), model=model, llm_capped=True)
    assert cfg.offers == [] and not wc._closing_set(cfg), cfg.offers


async def case_folder_only_close_uses_the_saved_caption():
    cap = {"closing_ppv_text": "my caption", "closing_ppv_price_cents": 1500, "closing_offers": OFFERS}
    table = [("small offer", {**cap, "bundle_photos": 0, "bundle_videos": 0}, "offer", lambda t: t == "my caption"),
             ("topped-up bundle", {**cap, **SMALL, **ON}, "bundle", lambda t: "<strong>my caption</strong></span></p><p>" in t)]
    for i, (name, payload, rung, check) in enumerate(table):
        aid, fan = f"acc_af7c_{i}", 9720 + i
        await _seed_done(aid, fan)
        await _seed_items(aid, ITEMS)
        res, fake, seen = await _close(aid, payload, {"vf:7": HALF_P, "of:88": []})
        assert len(fake.sent) == 1 and seen[-1].rung == rung, (name, fake.sent, seen)
        assert check(seen[-1].text), (name, seen[-1].text)


PROBE = {"people_count": 1, "explicitness": "sfw", "clothing_state": "dressed", "underwear_visible": False,
         "breasts_vis": "bare", "vulva_vis": "covered", "anus_vis": "not_in_frame"}
PROBE_P = [3801, 3802, 3803]


async def case_settled_explicit_tier_is_never_a_tease_item():
    from vault_ai_brief import sellability
    assert sellability(PROBE)["tier"] == "explicit"
    aid, fan = "acc_af8", 9800
    await _seed_done(aid, fan)
    await _seed_items(aid, {**_items(VAULT_P[:3]), **_items(PROBE_P, fields=PROBE)}, {109: ("Mixed", VAULT_P[:3] + PROBE_P)})
    pool = await wb.vault_pool(aid)
    assert set(pool.items) == set(VAULT_P[:3]), sorted(pool.items)
    assert [(o.label, o.refs) for o in pool.offers] == [("Mixed", ("of:109",))], pool.offers
    assert set(await wb.tease_items(aid, VAULT_P[:3] + PROBE_P)) == set(VAULT_P[:3])
    assert set(await wb.tease_items(aid, PROBE_P, wb.ALL_TIERS)) == set(PROBE_P)
    with patch.object(wo, "dupe_groups", lambda _a: _async([])):
        assert await wb.still_eligible(aid, fan, VAULT_P[:3])
        assert not await wb.still_eligible(aid, fan, [VAULT_P[0], PROBE_P[0]])


async def _async(v):
    return v


async def case_same_truncated_label_folders_share_one_offer():
    aid = "acc_af9"
    await _seed_done(aid, 9900)
    long = "x" * wo.LABEL_MAX
    items, of_lists, nxt = {}, {}, 7801
    for lid, name, n in [(201, long + " one", 9), (202, long + " two", 8), (203, "B", 7), (204, "C", 6), (205, "D", 5),
                         (206, "E", 4), (207, "F", 3), (208, "G", 2)]:
        ids = list(range(nxt, nxt + n))
        nxt += 20
        items.update(_items(ids))
        of_lists[lid] = (name, ids)
    await _seed_items(aid, items, of_lists)
    offers = await wb.auto_offers(aid)
    assert [(o.label, o.refs) for o in offers] == [
        (long, ("of:201", "of:202")), ("B", ("of:203",)), ("C", ("of:204",)), ("D", ("of:205",)),
        ("E", ("of:206",)), ("F", ("of:207",))], offers


async def case_small_offer_rechecks_media_before_send():
    import dm_rate
    from sqlalchemy import update
    aid, fan = "acc_af11", 9920
    await _seed_done(aid, fan)
    await _seed_items(aid, ITEMS)
    real = dm_rate.turn

    async def reclassify(account_id, *a, **kw):
        async with get_session() as s:
            await s.execute(update(VaultItem).where(VaultItem.account_id == aid, VaultItem.media_id.in_(HALF_P))
                            .values(explicitness_tier="explicit"))
        return await real(account_id, *a, **kw)
    payload = {**STANDARD, "bundle_photos": 0, "bundle_videos": 0, "closing_offers": OFFERS}
    with patch.object(dm_rate, "turn", reclassify):
        res, fake, seen = await _close(aid, payload, {"vf:7": HALF_P, "of:88": []})
    assert seen[0].rung == "offer" and set(seen[0].media_ids) <= set(HALF_P), seen[0].why
    assert len(fake.sent) == 1 and set(fake.sent[0][2]["media_files"]) == {501, 502}, fake.sent


def case_save_rejects_a_non_bool_knob_and_only_new_rules_default_on():
    from fastapi import HTTPException
    import automation_rules_api as api
    from automation_catalog import _CATALOG, _CREATE_PAYLOAD
    for bad in ("yes", 1, [True], None):
        try:
            api._validate_payload_for_kind("welcome_chatter_for_info", {"closing_all_folders": bad})
        except HTTPException as e:
            assert e.status_code == 422 and "closing_all_folders" in e.detail, e.detail
        else:
            raise AssertionError(f"accepted {bad!r}")
    for ok in (True, False):
        out = api._validate_payload_for_kind("welcome_chatter_for_info", {"closing_all_folders": ok})
        assert out["closing_all_folders"] is ok, out
    knob = next(k for k in _CATALOG["welcome_chatter_for_info"]["knobs"] if k["key"] == "closing_all_folders")
    assert knob["type"] == "bool" and knob["default"] is not True, knob
    assert _CREATE_PAYLOAD["welcome_chatter_for_info"]["closing_all_folders"] is True, _CREATE_PAYLOAD
    assert "closing_all_folders" in wc._RULE_SETTING_KEYS


_harness.run()
