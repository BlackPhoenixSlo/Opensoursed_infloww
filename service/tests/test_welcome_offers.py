#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import update  # noqa: E402

import automation_rules_api as rules_api  # noqa: E402
import llm_client  # noqa: E402
import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij, _voice  # noqa: E402
from automations import wcfi_bundle as wb  # noqa: E402
from automations import wcfi_offers as wo, wcfi_sell  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message, SkipList, VaultSend  # noqa: E402
from of_rich_text import is_of_html, sanitize_of_html  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_sell, "plan", lambda t, ppv: wcfi_sell.SellPlan(wcfi_sell.OFF)).start()
patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()

OFFERS = [{"label": "feet", "ref": "vf:7", "caption": "my feet just for u 🙈"},
          {"label": "ass", "ref": "of:88", "caption": ""}]
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500, "tuning": {"old_fan_warmup": 0}}
NOBUNDLE = {"bundle_photos": 0, "bundle_videos": 0}


FOLDERS = {"vf:7": [601, 602, 603, 604, 605], "of:88": [610, 611]}
FEET_P, FEET_V = list(range(1001, 1031)), list(range(1101, 1109))
ASS_P, ASS_V = list(range(1201, 1216)), list(range(1301, 1306))
BIG = {"vf:7": [*FEET_P, *FEET_V], "of:88": [*ASS_P, *ASS_V]}
TEASE = {**{m: ("photo", "suggestive") for m in FEET_P}, **{m: ("video", "sfw") for m in FEET_V},
         **{m: ("photo", "sfw") for m in ASS_P}, **{m: ("video", "suggestive") for m in ASS_V}}


async def _seed_tease(aid: str, items: dict | None = None, *, people: int | None = 1, overrides: dict | None = None):
    from db.models import VaultItem
    async with get_session() as s:
        for mid, (kind, tier) in (TEASE if items is None else items).items():
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=datetime(2026, 7, 1),
                            explicitness_tier=tier, description=f"a lil look number {mid}",
                            ai_fields_json=json.dumps({} if people is None else {"people_count": people}),
                            operator_overrides_json=json.dumps((overrides or {}).get(mid, {}))))


class FakeOfferJev:
    def __init__(self, choice: str | Exception, p: float | None = 0.9):
        self.choice, self.p = choice, p
        self.calls: list[dict] = []

    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        self.calls.append({"state": state, "criteria": dict(questions["offer"].criteria)})
        if isinstance(self.choice, Exception):
            raise self.choice
        return SimpleNamespace(choices={"offer": SimpleNamespace(
            choice=self.choice, probabilities={} if self.p is None else {self.choice: self.p})})


def _jev(fake: FakeOfferJev):
    async def key(_aid):
        return "test-key-not-real"
    return patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: fake)


def _folders(folders=FOLDERS, groups=()):
    async def media(_aid, ref):
        return list(folders.get(ref, []))

    async def dupes(_aid):
        return [list(g) for g in groups]
    return patch.object(wo, "folder_media", media), patch.object(wo, "dupe_groups", dupes)


def case_validate_offers():
    assert wo.validate_offers(OFFERS) == {}
    assert wo.validate_offers([]) == {}
    assert wo.validate_offers([{"label": "a", "refs": ["vf:1", "of:2"], "caption": ""}]) == {}
    bad = {
        "not a list": ({"label": "x"}, "closing_offers"),
        "too many": ([{"label": f"o{i}", "ref": f"vf:{i + 1}"} for i in range(7)], "closing_offers"),
        "blank label": ([{"label": " ", "ref": "vf:1"}], "closing_offers[0].label"),
        "long label": ([{"label": "x" * 41, "ref": "vf:1"}], "closing_offers[0].label"),
        "bad ref": ([{"label": "a", "ref": "folder 3"}], "closing_offers[0].refs"),
        "zero id": ([{"label": "a", "ref": "vf:0"}], "closing_offers[0].refs"),
        "no refs": ([{"label": "a", "refs": []}], "closing_offers[0].refs"),
        "same ref twice": ([{"label": "a", "refs": ["vf:1", "vf:1"]}], "closing_offers[0].refs"),
        "too many refs": ([{"label": "a", "refs": [f"vf:{i + 1}" for i in range(7)]}], "closing_offers[0].refs"),
        "bad ref in list": ([{"label": "a", "refs": ["vf:1", "x"]}], "closing_offers[0].refs"),
        "long caption": ([{"label": "a", "ref": "vf:1", "caption": "x" * 501}], "closing_offers[0].caption"),
        "same label": ([{"label": "Feet", "ref": "vf:1"}, {"label": "feet ", "ref": "vf:2"}], "closing_offers"),
    }
    for name, (raw, key) in bad.items():
        assert key in wo.validate_offers(raw), name


def case_offers_clamped_on_read():
    raw = [{"label": " feet ", "ref": "vf:7"}, {"label": "bad", "ref": "x"}, {"label": "FEET", "ref": "vf:8"},
           *({"label": f"o{i}", "ref": f"of:{i + 1}"} for i in range(8))]
    got = wo.offers_of(raw)
    assert len(got) == wo.OFFERS_MAX, got
    assert got[0] == wo.Offer("feet", ("vf:7",), ""), got
    assert wo.offers_of([{"label": "a", "refs": ["vf:1", "of:2"]}]) == [wo.Offer("a", ("vf:1", "of:2"), "")]
    assert [o.label for o in got[1:]] == ["o0", "o1", "o2", "o3", "o4"], got
    assert wo.offers_of(None) == [] and wo.offers_of("x") == []


def case_prices_validate_and_read():
    assert wo.validate_prices([95, 145]) == {} and wo.validate_prices([]) == {}
    for bad in ([2], [201], [9.5], ["95"], [True], [95, 95], [3, 4, 5, 6, 7], 95):
        assert wo.validate_prices(bad), bad
    assert wo.prices_of([95, 145]) == [9500, 14500]
    assert wo.prices_of([95, "x", 1000, 95]) == [9500]
    assert wo.prices_of(None) == []


def case_price_arm_is_per_fan_and_stable():
    assert wo.price_arm([], 5) is None
    arms = [9500, 14500]
    picks = {fid: wo.price_arm(arms, fid) for fid in range(1, 201)}
    assert all(wo.price_arm(list(reversed(arms)), fid) == p for fid, p in picks.items())
    n = sum(1 for p in picks.values() if p == 9500)
    assert 60 < n < 140, n


def case_choose_media_filters():
    ids = FOLDERS["vf:7"]
    pick = wo.choose_media(ids, [], set(), "seed")
    assert len(pick) == 3 and set(pick) <= set(ids), pick
    assert pick == wo.choose_media(ids, [], set(), "seed")
    assert set(wo.choose_media(ids, [], {601, 602, 603}, "s")) == {604, 605}
    assert wo.choose_media(ids, [], set(ids), "s") == []
    assert wo.choose_media(ids, [[604, 701]], {601, 602, 603, 701}, "s") == [605]
    assert wo.choose_media([1, 2, 3, 4], [[1, 2], [3, 4]], set(), "s") == [1, 3]
    assert wo.choose_media([], [], set(), "s") == []


async def case_folder_media_takes_any_photo_or_video_in_the_folder():
    from db.models import VaultFolder, VaultFolderItem, VaultItem
    aid = "acc_wo_fm"
    await _seed_account(aid)
    at = datetime(2026, 7, 1)
    async with get_session() as s:
        for mid, kind, of_ids, removed in ((1, "photo", None, None), (2, "video", "[88]", None),
                                           (3, "audio", "[88]", None), (4, "photo", "[880, 8]", None),
                                           (5, "photo", "[88]", at), (6, "gif", None, None)):
            s.add(VaultItem(account_id=aid, media_id=mid, kind=kind, created_at=at, of_folder_ids=of_ids,
                            removed_at=removed))
        s.add(VaultFolder(id=7001, account_id=aid, name="feet", created_by="operator"))
        s.add(VaultFolder(id=7002, account_id=aid, name="gone", created_by="operator", deleted_at=at))
        for fid, mid in ((7001, 1), (7001, 2), (7001, 3), (7001, 5), (7001, 6), (7002, 4)):
            s.add(VaultFolderItem(account_id=aid, folder_id=fid, media_id=mid))
    assert sorted(await wo.folder_media(aid, "vf:7001")) == [1, 2]
    assert await wo.folder_media(aid, "vf:7002") == []
    assert sorted(await wo.folder_media(aid, "of:88")) == [2]
    assert await wo.folder_media(aid, "of:8") == [4]
    assert await wo.folder_media("acc_other", "vf:7001") == []


def case_tally():
    recs = [{"fan_id": 1, "offer": "feet", "price_cents": 9500, "msg_id": 1, "bundle": "25+7", "arm": "bundle", "sell_arm": "sell"},
            {"fan_id": 5, "offer": "feet", "price_cents": 9500, "msg_id": 5, "bundle": "25+7", "arm": "bundle", "sell_arm": "sell"},
            {"fan_id": 2, "offer": "feet", "price_cents": 14500, "msg_id": 2, "bundle": "25+7", "arm": "bundle", "sell_arm": "sell"},
            {"fan_id": 3, "offer": None, "price_cents": 9500, "msg_id": 3, "bundle": None, "arm": "standard", "sell_arm": "off"},
            {"fan_id": 4, "offer": None, "price_cents": 9500, "msg_id": 4, "bundle": None, "arm": "standard", "sell_arm": "off"}]
    got = wo.tally(recs, {(1, 1), (3, 3), (2, 3)})
    assert (got["sent"], got["bought"]) == (5, 2), got
    arms = {g["key"]: g for g in got["price_arms"]}
    assert (arms[9500]["sent"], arms[9500]["bought"], arms[9500]["usd_per_fan"]) == (2, 1, 47.5), arms
    assert arms[9500]["buy_rate"] == 0.5 and arms[14500]["bought"] == 0, arms
    by_arm = {g["key"]: (g["sent"], g["bought"]) for g in got["arms"]}
    assert by_arm == {"bundle": (3, 1), "standard": (2, 1)}, by_arm
    offers = {g["key"]: g for g in got["offers"]}
    assert (offers["feet"]["sent"], offers["feet"]["bought"], offers["feet"]["usd_per_fan"]) == (3, 1, 31.67)
    assert (offers[None]["sent"], offers[None]["bought"]) == (2, 1), offers
    bundles = {g["key"]: g for g in got["bundles"]}
    assert (bundles["25+7"]["sent"], bundles["25+7"]["bought"], bundles[None]["sent"]) == (3, 1, 2), bundles
    assert wo.tally([], set()) == {"sent": 0, "bought": 0, "arms": [], "price_arms": [], "offers": [],
                                   "bundles": [], "sell_arms": []}
    assert [wo._arm_of(v) for v in ({"bundle": {"photos": 1, "videos": 1}}, {"offer": "feet"}, {}, {"arm": "x"},
                                    {"arm": "standard", "bundle": {"photos": 1, "videos": 1}})] == [
        "bundle", "offer", "standard", "standard", "standard"]
    assert wo.bundle_key({"photos": 25, "videos": 7}) == "25+7" and wo.bundle_key(None) is None
    assert wo.bundle_key({"photos": "x"}) is None


async def case_jev_pick_offer():
    thread = [{"from": "fan", "text": "i love feet"}]
    for choice, p, want in (("offer_1", 0.9, 0), ("offer_2", 0.6, 1), ("offer_2", 0.4, None),
                            ("none_clear", 0.9, None)):
        fake = FakeOfferJev(choice, p)
        k, c = _jev(fake)
        with k, c:
            idx, got_choice, got_p = await ij.pick_offer(thread, {"fetishes": "feet"}, ["feet", "ass"], "a",
                                                         timeout_s=5)
        assert (idx, got_choice, got_p) == (want, choice, p), (choice, p, idx)
        assert fake.calls[0]["criteria"] == {"offer_1": "feet", "offer_2": "ass",
                                             "none_clear": ij.OFFER_PICK["none_clear"]}, fake.calls
        assert fake.calls[0]["state"] == {"thread": thread, "fan_facts": {"fetishes": "feet"}}, fake.calls
    for bad in (FakeOfferJev("offer_9"), FakeOfferJev(TimeoutError("slow"))):
        k, c = _jev(bad)
        with k, c:
            try:
                await ij.pick_offer(thread, {}, ["feet"], "a", timeout_s=5)
            except ij.GateError:
                pass
            else:
                raise AssertionError("no GateError")


async def _seed_done(aid: str, fan_id: int, steps: dict, *, n: int = 1) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", "i really love feet") for _ in range(n)])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        for k, v in {"real_name": "Jack", "his_age": "31", "home_city": "Austin", "home_country": "USA",
                     "hobbies": "hiking", "occupation": "engineer", "likes_boobs": True,
                     "recent_events": '["a trip"]', "fetishes": "feet"}.items():
            setattr(f, k, v)
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])


async def _seed_folder_items(aid: str) -> None:
    from db.models import VaultItem
    async with get_session() as s:
        for mid in {m for ids in FOLDERS.values() for m in ids}:
            await s.merge(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime(2026, 7, 1),
                                    explicitness_tier="sfw", ai_fields_json=json.dumps({"people_count": 1}),
                                    operator_overrides_json="{}"))


async def _close(aid: str, fan_id: int, payload: dict, fake_jev: FakeOfferJev, folders=FOLDERS):
    await _seed_folder_items(aid)
    fake = _use_fake()
    _patch_llm()
    k, c = _jev(fake_jev)
    m, d = _folders(folders)
    with k, c, m, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    assert res["status"] == "ok", res
    return res, fake


async def _state(aid: str, fan_id: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (aid, fan_id)), wo.STATE_KEY)


async def case_close_without_bundle_sends_the_picked_offer_at_the_standard_price():
    aid, fan = "acc_wo1", 8101
    await _seed_done(aid, fan, {})
    jev = FakeOfferJev("offer_1")
    res, fake = await _close(aid, fan, {**STANDARD, **NOBUNDLE, "closing_offers": OFFERS,
                                        "closing_prices": [95, 145]}, jev)
    assert res["closing_ppvs_sent"] == 1, res
    assert len(fake.sent) == 1, fake.sent
    _, text, kw = fake.sent[0]
    want_price = 1500
    assert text == "my feet just for u 🙈", text
    assert len(kw["media_files"]) == 3 and set(kw["media_files"]) <= {601, 602, 603, 604, 605}, kw
    assert kw["price"] == want_price / 100, kw
    assert jev.calls[0]["state"]["fan_facts"] == {"fetishes": "feet", "likes": "boobs"}, jev.calls
    assert jev.calls[0]["state"]["thread"][-1] == {"from": "fan", "text": "i really love feet"}, jev.calls
    st = await _state(aid, fan)
    assert (st["offer"], st["price_cents"]) == ("feet", want_price), st
    assert st["msg_id"] == fake._next_id and st["sent_at"], st
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "info"
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == st["msg_id"])
                        .values(is_paid=True))
    got = await wo.results(aid)
    assert got["sent"] == 1 and got["bought"] == 1, got
    assert got["arms"] == [{"key": "offer", "sent": 1, "bought": 1, "cents": want_price,
                            "buy_rate": 1.0, "usd_per_fan": want_price / 100}], got
    assert got["price_arms"] == [] and [g["key"] for g in got["offers"]] == ["feet"], got


async def case_offer_caption_falls_back_to_standard_text():
    aid, fan = "acc_wo2", 8102
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, **NOBUNDLE, "closing_offers": OFFERS}, FakeOfferJev("offer_2"))
    _, text, kw = fake.sent[0]
    assert text == "standard gift" and sorted(kw["media_files"]) == [610, 611] and kw["price"] == 15.0, fake.sent
    assert (await _state(aid, fan))["offer"] == "ass"


async def case_jev_down_retries_without_sending_or_graduating():
    aid, fan = "acc_wo_jev_down", 8392
    await _seed_done(aid, fan, {})
    payload = {**STANDARD, "closing_offers": OFFERS}
    res, fake = await _close(aid, fan, payload, FakeOfferJev(TimeoutError("slow")))
    assert not fake.sent and not res["newly_skiplisted"], (fake.sent, res)
    res, fake = await _close(aid, fan, payload, FakeOfferJev("none_clear"))
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][1] == "my feet just for u 🙈", (fake.sent, res)


async def case_jev_missing_offer_score_holds_the_close():
    aid, fan = "acc_wo_missing_score", 8393
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1", None))
    assert not fake.sent and not res["newly_skiplisted"], (fake.sent, res)


async def case_jev_unsure_ladders_from_the_first_offer():
    for i, jev in enumerate((FakeOfferJev("none_clear"),
                             FakeOfferJev("offer_1", 0.3))):
        aid, fan = f"acc_wo3_{i}", 8103
        await _seed_done(aid, fan, {})
        res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, jev)
        assert res["closing_ppvs_sent"] == 1, res
        _, text, kw = fake.sent[0]
        assert text == "my feet just for u 🙈" and kw["price"] == 15.0, fake.sent
        assert len(kw["media_files"]) == 3 and set(kw["media_files"]) <= set(FOLDERS["vf:7"]), fake.sent
        st = await _state(aid, fan)
        assert st["offer"] == "feet" and st["price_cents"] == 1500, st


async def case_folder_already_sent_falls_back_to_standard():
    aid, fan = "acc_wo4", 8104
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 1000 + 50, direction="out", body="pics",
                      media_ids=json.dumps([601, 602, 603, 604, 605]), created_at=datetime(2026, 6, 4, 11)))
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert fake.sent[0][2]["media_files"] == [501, 502], fake.sent


async def case_folder_skips_owned_media():
    from db.models import VaultSend
    aid, fan = "acc_wo5", 8105
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        for mid in (601, 602, 603, 604):
            s.add(VaultSend(account_id=aid, fan_id=fan, media_id=mid, price_cents=900, was_purchased=True))
    res, fake = await _close(aid, fan, {**STANDARD, **NOBUNDLE, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert fake.sent[0][2]["media_files"] == [605], fake.sent


async def case_offers_without_standard_media_close_or_stop():
    aid, fan = "acc_wo6", 8106
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**NOBUNDLE, "closing_offers": OFFERS, "closing_ppv_price_cents": 4000}, FakeOfferJev("offer_2"))
    assert res["closing_ppvs_sent"] == 1 and sorted(fake.sent[0][2]["media_files"]) == [610, 611], fake.sent
    assert fake.sent[0][2]["price"] == 40.0, fake.sent


async def case_no_standard_and_no_clear_pick_sends_the_first_offer_with_items():
    cases = (
        ("none_clear", FOLDERS, "feet", {601, 602, 603, 604, 605}),
        ("offer_1", {"vf:7": [], "of:88": [610, 611]}, "ass", {610, 611}),
        ("none_clear", {"vf:7": [], "of:88": [610]}, "ass", {610}),
    )
    for i, (choice, folders, want_offer, want_media) in enumerate(cases):
        aid, fan = f"acc_wo7_{i}", 8107
        await _seed_done(aid, fan, {})
        res, fake = await _close(aid, fan, {**NOBUNDLE, "closing_offers": OFFERS, "closing_prices": [95]},
                                 FakeOfferJev(choice), folders=folders)
        assert res["closing_ppvs_sent"] == 1, (i, res)
        media = fake.sent[0][2]["media_files"]
        assert set(media) <= want_media and len(media) == min(3, len(want_media)), (i, fake.sent)
        assert fake.sent[0][2]["price"] == 10.0, fake.sent
        assert (await _state(aid, fan))["offer"] == want_offer
    aid, fan = "acc_wo7_empty", 8107
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**NOBUNDLE, "closing_offers": OFFERS}, FakeOfferJev("none_clear"),
                             folders={"vf:7": [601], "of:88": []})
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][2]["media_files"] == [601], fake.sent
    aid, fan = "acc_wo7_none", 8107
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**NOBUNDLE, "closing_offers": OFFERS}, FakeOfferJev("none_clear"),
                             folders={})
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], fake.sent
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "info"


async def case_unpriced_folder_items_go_at_the_closing_price_and_undescribed_stay_out():
    from db.models import VaultFolder, VaultFolderItem, VaultItem
    aid, fan = "acc_wo10", 8110
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        s.add(VaultFolder(id=7100, account_id=aid, name="feet", created_by="operator"))
        for mid, fields in ((901, {"people_count": 1}), (902, None)):
            s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime(2026, 7, 1),
                            explicitness_tier="sfw" if fields else None,
                            ai_fields_json=json.dumps(fields) if fields else None))
            s.add(VaultFolderItem(account_id=aid, folder_id=7100, media_id=mid))
    fake = _use_fake()
    _patch_llm()
    k, c = _jev(FakeOfferJev("offer_1"))
    with k, c:
        res = await run_once(aid, "welcome_chatter_for_info", payload={
            **STANDARD, **NOBUNDLE, "closing_offers": [{"label": "feet", "ref": "vf:7100", "caption": ""}],
            "closing_prices": [145]})
    assert res["status"] == "ok" and res["closing_ppvs_sent"] == 1, res
    _, _, kw = fake.sent[0]
    assert sorted(kw["media_files"]) == [901] and kw["price"] == 15.0, fake.sent


async def case_cutoff_close_runs_the_same_pick():
    aid, fan = "acc_wo8", 8108
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    jev = FakeOfferJev("offer_1")
    res, fake = await _close(aid, fan, {**STANDARD, **NOBUNDLE, "closing_offers": OFFERS}, jev)
    assert res["closing_ppvs_sent"] == 1 and len(jev.calls) == 1, (res, jev.calls)
    assert fake.sent[0][1] == "my feet just for u 🙈", fake.sent
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "too_long"


async def case_no_offers_means_no_offer_jev():
    aid, fan = "acc_wo9", 8109
    await _seed_done(aid, fan, {})
    jev = FakeOfferJev("offer_1")
    res, fake = await _close(aid, fan, dict(STANDARD), jev)
    assert jev.calls == [] and fake.sent[0][2]["media_files"] == [501, 502], fake.sent
    assert (await _state(aid, fan))["offer"] is None


def case_save_validation():
    v = rules_api._validate_payload_for_kind
    for bad in ({"closing_offers": [{"label": "x", "ref": "nope"}]}, {"closing_offers": "x"},
                {"closing_prices": [2]}, {"closing_prices": [95, 95]}, {"closing_prices": [json.loads("1e400")]},
                {"closing_prices": [float("nan")]}, {"closing_prices": [float("-inf")]}):
        try:
            v("welcome_chatter_for_info", bad)
        except HTTPException as e:
            assert e.status_code == 422, e
        else:
            raise AssertionError(f"{bad} saved")
    ok = {"closing_offers": OFFERS, "closing_prices": [95, 145]}
    assert v("welcome_chatter_for_info", dict(ok)) == ok


def case_non_finite_prices_never_raise():
    for raw in ([json.loads("1e400")], [float("nan")], [float("inf"), 95], [10 ** 400]):
        assert wo.validate_prices(raw), raw
    assert wo.prices_of([json.loads("1e400"), float("nan"), 95]) == [9500]
    assert wo.record(1, {"offer": "feet", "price_cents": json.loads("1e400"), "msg_id": 5}) is None
    assert wo.record(1, {"offer": None, "price_cents": 900, "msg_id": None})["msg_id"] is None


async def case_jev_setup_errors_and_nan_fail_closed():
    import typesafe_sdk
    thread = [{"from": "fan", "text": "feet"}]

    def broken(**_kw):
        raise TypeError("sdk changed")
    with patch.object(typesafe_sdk, "Choice", broken):
        try:
            await ij.pick_offer(thread, {}, ["feet"], "a", timeout_s=5)
        except ij.GateError:
            pass
        else:
            raise AssertionError("setup error escaped GateError")
    for p in (float("nan"), 1.5, -0.1):
        k, c = _jev(FakeOfferJev("offer_1", p))
        with k, c:
            try:
                await ij.pick_offer(thread, {}, ["feet"], "a", timeout_s=5)
            except ij.GateError:
                continue
        raise AssertionError(f"probability {p} accepted")

    async def no_key(_aid):
        raise RuntimeError("key store down")
    aid, fan = "acc_wo11", 8111
    await _seed_done(aid, fan, {})
    fake = _use_fake()
    _patch_llm()
    m, d = _folders()
    with patch.object(tenant_keys, "typesafe_key_for", no_key), m, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "closing_offers": OFFERS})
    assert res["closing_ppvs_sent"] == 0 and not fake.sent, (res, fake.sent)
    aid, fan = "acc_wo12", 8112
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1", float("nan")))
    assert res["closing_ppvs_sent"] == 0 and not fake.sent, (res, fake.sent)


async def case_any_send_to_him_counts_as_sent():
    from db.models import VaultSend
    aid, fan = "acc_wo13", 8113
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        s.add(VaultSend(account_id=aid, fan_id=fan, media_id=601, price_cents=900, was_purchased=False))
        s.add(VaultSend(account_id=aid, fan_id=fan + 1, media_id=602, price_cents=900, was_purchased=False))
    assert await wo.sent_media(aid, fan) == {601}
    res, fake = await _close(aid, fan, {**STANDARD, **NOBUNDLE, "closing_offers": OFFERS}, FakeOfferJev("offer_1"),
                             folders={"vf:7": [601, 602]})
    assert fake.sent[0][2]["media_files"] == [602], fake.sent


async def case_paid_is_matched_per_fan():
    aid = "acc_wo14"
    await _seed_account(aid)
    at = datetime(2026, 6, 4, 12)
    for fan in (8141, 8142):
        await _seed_fan(aid, fan)
    async with get_session() as s:
        for fan, paid in ((8141, False), (8142, True)):
            s.add(Message(account_id=aid, fan_id=fan, message_id=777, direction="out", body="x",
                          price_cents=9500, is_paid=paid, created_at=at))
        f = await s.get(Fan, (aid, 8141))
        f.custom_fields = json.dumps({wo.STATE_KEY: wo.close_record(offer="feet", price_cents=9500, msg_id=777,
                                                                    at=at, close_reason="info", close_msg_n=10)})
    got = await wo.results(aid)
    assert (got["sent"], got["bought"]) == (1, 0), got


async def case_reconciled_send_is_counted_and_recovered():
    import send_ops
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wo15", 8115
    await _seed_done(aid, fan, {})

    class Reconciling:
        def send_message(self, *_a, **_kw):
            return send_ops.RECONCILED
    ppv = wc._ClosingPPV("t", [601], 9500, "feet", "")
    assert await wc._send_closing_ppv(Reconciling(), aid, fan, ppv, dry_run=False, anchor_at=None, stamps=wc._CloseStamps(aid, fan, reason="info", msg_n=10)) == "already"
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.gather_close_at is not None
        rec = fan_state(f, wo.STATE_KEY)
        assert rec["offer"] == "feet" and rec["msg_id"] is None, rec
        at = datetime.fromisoformat(rec["sent_at"])
        s.add(Message(account_id=aid, fan_id=fan, message_id=4241, direction="out", body="other", price_cents=9500,
                      media_ids="[777]", is_paid=True, created_at=at))
    got = await wo.results(aid)
    assert (got["sent"], got["bought"]) == (1, 0), got
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=4242, direction="out", body="t", price_cents=9500,
                      media_ids="[601]", is_paid=True, created_at=at))
    got = await wo.results(aid)
    assert (got["sent"], got["bought"]) == (1, 1), got
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=4243, direction="out", body="t", price_cents=9500,
                      media_ids="[601]", is_paid=False, created_at=at))
    got = await wo.results(aid)
    assert (got["sent"], got["bought"]) == (1, 0), got
    legacy = {k: v for k, v in rec.items() if k != "media_ids"}
    assert wo.record(fan, legacy)["media_ids"] is None


async def case_legacy_close_recovers_only_a_unique_price_and_time_match():
    aid, fan = "acc_wo_legacy", 8393
    await _seed_done(aid, fan, {})
    at = datetime.utcnow()
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        f.custom_fields = json.dumps({wo.STATE_KEY: {"price_cents": 9500, "sent_at": at.isoformat()}})
        s.add(Message(account_id=aid, fan_id=fan, message_id=4271, direction="out", body="gift",
                      price_cents=9500, is_paid=True, created_at=at))
    got = await wo.results(aid)
    assert got["bought"] == 1, got
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=4272, direction="out", body="different gift",
                      price_cents=9500, is_paid=False, created_at=at))
    got = await wo.results(aid)
    assert got["bought"] == 0, got


async def case_retry_reuses_the_payload_held_with_the_anchor():
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wo16", 8116
    await _seed_done(aid, fan, {})
    at = datetime(2026, 6, 4, 12, 0, 1)
    await wc._set_close_anchor(aid, fan, at, wc._ClosingPPV("held caption", [603, 604], 14500, "feet", "Jev feet"))
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
    held = await wc._closing_for(SimpleNamespace(f=f))
    assert (held.text, held.media_ids, held.price_cents, held.offer) == ("held caption", [603, 604], 14500, "feet")
    stale = SimpleNamespace(gather_close_sending_at=None, custom_fields=f.custom_fields)
    assert wc._pending_ppv(stale).text == "held caption"
    bodies = []

    async def dispatch(_aid, _fan, ppv, anchor, send):
        bodies.append(({"text": ppv.text, "media_ids": list(ppv.media_ids), "price_cents": ppv.price_cents}, anchor))
        return wc.send_ops.Sent(await asyncio.to_thread(send), False)
    fake = _use_fake()
    with patch.object(wc.send_ops, "cells", lambda: ["c1"]), patch.object(wc, "_dispatch_closing_ppv", dispatch):
        assert await wc._send_closing_ppv(fake, aid, fan, held, dry_run=False, anchor_at=None, stamps=wc._CloseStamps(aid, fan, reason="info", msg_n=10)) == "sent"
    assert bodies == [({"text": "held caption", "media_ids": [603, 604], "price_cents": 14500}, at.isoformat())], bodies
    st = await _state(aid, fan)
    assert (st["offer"], st["price_cents"]) == ("feet", 14500), st
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert fan_state(f, wo.PENDING_KEY) == {} and f.gather_close_sending_at is None


async def case_preflight_checks_the_resolved_payload():
    from automations import welcome_chatter_for_info as wc
    checked = []

    def refusal(_aid, _fan, parts=()):
        parts = list(parts)
        checked.append(parts)
        return "too_pricey" if any(p.get("price") == 15.0 for p in parts) else None
    aid, fan = "acc_wo17", 8117
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    with patch.object(wc, "burst_refusal", refusal):
        res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "closing_prices": [95]},
                                 FakeOfferJev("offer_1"), folders=BIG)
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][2]["price"] == 95.0, (res, fake.sent)
    assert any(p and p[0]["price"] == 95.0 for p in checked), checked
    aid, fan = "acc_wo18", 8118
    await _seed_done(aid, fan, {})
    with patch.object(wc, "burst_refusal", refusal):
        res, fake = await _close(aid, fan, dict(STANDARD), FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], fake.sent


class _Rejected(Exception):
    response = SimpleNamespace(status_code=400)


class _Busy(Exception):
    response = SimpleNamespace(status_code=429)


async def case_unsent_cutoff_close_stays_for_retry():
    aid, fan = "acc_wo19", 8119
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    fake = _use_fake()

    def boom(*_a, **_kw):
        raise _Busy("OF busy")
    _patch_llm()
    k, c = _jev(FakeOfferJev("offer_1"))
    m, d = _folders()
    with patch.object(fake, "send_message", boom), k, c, m, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "closing_offers": OFFERS})
    assert res["closing_ppvs_sent"] == 0, res
    async with get_session() as s:
        assert await s.get(SkipList, (aid, fan)) is None
        f = await s.get(Fan, (aid, fan))
        assert f.gather_close_at is None and f.gather_close_sending_at is None
        assert f.automation_paused_until is not None
        f.automation_paused_until = None
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1, res
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "too_long"


async def case_unsent_finish_lane_close_stays_for_retry():
    aid, fan = "acc_wo20", 8120
    await _seed_done(aid, fan, {})
    fake = _use_fake()

    def boom(*_a, **_kw):
        raise _Busy("OF busy")
    _patch_llm()
    k, c = _jev(FakeOfferJev("offer_1"))
    m, d = _folders()
    with patch.object(fake, "send_message", boom), k, c, m, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "closing_offers": OFFERS})
    assert (res["closing_ppvs_sent"], res["errors"], res["newly_skiplisted"]) == (0, 1, 0), res
    async with get_session() as s:
        assert await s.get(SkipList, (aid, fan)) is None
        f = await s.get(Fan, (aid, fan))
        assert f.gather_close_at is None and f.gather_close_sending_at is None
        assert f.automation_paused_until is not None
        f.automation_paused_until = None
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1, res
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "info"


def _items() -> dict:
    return {m: wb.Tease(k, f"note {m}") for m, (k, _) in TEASE.items()}


def case_bundle_counts_and_validation():
    assert wb.counts_of({}) == (25, 7)
    assert wb.counts_of({"bundle_photos": 30, "bundle_videos": 5}) == (30, 5)
    assert wb.counts_of({"bundle_photos": "x", "bundle_videos": True}) == (25, 7)
    assert wb.counts_of({"bundle_photos": 0, "bundle_videos": 0}) == (0, 0)
    assert wb.counts_of({"bundle_photos": 35, "bundle_videos": 10}) == (25, 7)
    assert wb.validate_counts({}) == {} and wb.validate_counts({"bundle_photos": 33, "bundle_videos": 7}) == {}
    for bad in ({"bundle_photos": 41}, {"bundle_videos": 11}, {"bundle_photos": -1}, {"bundle_photos": True},
                {"bundle_videos": 2.5}, {"bundle_photos": 35, "bundle_videos": 10}, {"bundle_photos": 36}):
        assert wb.validate_counts(bad), bad
    v = rules_api._validate_payload_for_kind
    for bad in ({"bundle_photos": 41}, {"bundle_photos": 35, "bundle_videos": 10}):
        try:
            v("welcome_chatter_for_info", bad)
        except HTTPException as e:
            assert e.status_code == 422, e
        else:
            raise AssertionError(f"{bad} saved")
    assert v("welcome_chatter_for_info", {"bundle_photos": 20, "bundle_videos": 5}) == {
        "bundle_photos": 20, "bundle_videos": 5}


def case_bundle_pick_counts_order_and_short_pool():
    items = _items()
    b = wb.pick([BIG["vf:7"], BIG["of:88"]], items, [], set(), 25, 7, "s")
    assert len(b.photos) == 25 and set(b.photos) <= set(FEET_P), b
    assert len(b.videos) == 7 and set(b.videos) <= set(FEET_V), b
    assert b == wb.pick([BIG["vf:7"], BIG["of:88"]], items, [], set(), 25, 7, "s")
    assert b.media_ids == [*b.photos, *b.videos] and len(b.notes) == wb.NOTES_MAX, b
    top = wb.pick([BIG["vf:7"], BIG["of:88"]], items, [], set(), 33, 10, "s")
    assert set(FEET_P) <= set(top.photos) and len(set(top.photos) & set(ASS_P)) == 3, top
    assert set(FEET_V) <= set(top.videos) and len(set(top.videos) & set(ASS_V)) == 2, top
    nine = {m: items[m] for m in [*FEET_P[:9], *FEET_V]}
    assert wb.pick([BIG["vf:7"]], nine, [], set(), 25, 7, "s") is None
    assert len(wb.pick([BIG["vf:7"]], nine, [], set(), 5, 7, "s").photos) == 5
    one_vid = {m: items[m] for m in [*FEET_P, FEET_V[0]]}
    assert wb.pick([BIG["vf:7"]], one_vid, [], set(), 25, 7, "s").videos == [FEET_V[0]]
    assert wb.pick([BIG["vf:7"]], one_vid, [], set(), 25, 0, "s").videos == []
    assert wb.pick([BIG["vf:7"]], one_vid, [], set(), 25, 1, "s").videos == [FEET_V[0]]


def case_bundle_pick_drops_gone_dupes_and_untiered():
    items = _items()
    gone = set(FEET_P[:20])
    b = wb.pick([BIG["vf:7"], BIG["of:88"]], items, [[FEET_P[25], 9999]], gone | {9999}, 25, 7, "s")
    assert not set(b.photos) & (gone | {FEET_P[25]}), b
    assert set(FEET_P[20:25] + FEET_P[26:] + ASS_P) == set(b.photos), b
    groups = [[FEET_P[0], ASS_P[0]], [FEET_V[0], FEET_V[1]]]
    b = wb.pick([BIG["vf:7"], BIG["of:88"]], items, groups, set(), 45 - 5, 0, "s")
    assert not {FEET_P[0], ASS_P[0]} <= set(b.photos), b
    b = wb.pick([BIG["vf:7"]], items, groups, set(), 0, 8, "s")
    assert len(b.videos) == 7 and not {FEET_V[0], FEET_V[1]} <= set(b.videos), b
    b = wb.pick([[*BIG["vf:7"], 5555], [5555, *BIG["of:88"]]], items, [], set(), 40, 0, "s")
    assert 5555 not in b.photos and len(b.photos) == 40 == len(set(b.photos)), b


async def case_tease_items_reads_tier_solo_and_overrides():
    from db.models import VaultItem
    aid = "acc_wb1"
    await _seed_account(aid)
    rows = {1: ("photo", "sfw"), 2: ("video", "suggestive"), 3: ("photo", "explicit"), 4: ("photo", "hardcore"),
            5: ("photo", None), 6: ("gif", "sfw"), 7: ("photo", "sfw"), 8: ("photo", "explicit")}
    await _seed_tease(aid, rows, overrides={7: {"explicitness_tier": "explicit"}, 8: {"explicitness_tier": "sfw"}})
    await _seed_tease(aid, {20: ("photo", "sfw")}, people=2)
    await _seed_tease(aid, {21: ("photo", "sfw")}, people=None)
    async with get_session() as s:
        s.add(VaultItem(account_id=aid, media_id=22, kind="photo", created_at=datetime(2026, 7, 1),
                        explicitness_tier="sfw", ai_fields_json=json.dumps({"people_count": 1}),
                        removed_at=datetime(2026, 7, 2)))
    got = await wb.tease_items(aid, [1, 2, 3, 4, 5, 6, 7, 8, 20, 21, 22, 404])
    assert sorted(got) == [1, 2, 8], got
    assert got[2] == wb.Tease("video", "a lil look number 2", "suggestive"), got
    assert await wb.tease_items("acc_other", [1, 2]) == {}


def case_bundle_caption_parse_and_render():
    ok = '{"lines": ["- my fav lil dress", "• u said u like legs 😉", "caught me getting ready", "extra"]}'
    assert wb.parse_lines("sure! " + ok) == ["my fav lil dress", "u said u like legs 😉", "caught me getting ready"]
    for bad in ("", "no json", '{"lines": "x"}', '{"lines": ["only one"]}',
                '{"lines": ["' + "x" * 71 + '", "b"]}', '{"text": ["a", "b"]}'):
        assert wb.parse_lines(bad) is None, bad
    for claim in ("25 pics", "$95 only", "all nude", "ten videos", "fully naked for u", "a dozen looks",
                  "my new photos", "a lil clip", "seventeen ways", "exclusive set"):
        assert wb.claims(claim), claim
    for clean in ("my fav lil dress", "u said u like legs 😉", "caught me getting ready", "this one's for u"):
        assert not wb.claims(clean), clean
    assert wb.counts_line(25, 7) == "25 pics + 7 vids inside 👀"
    assert wb.counts_line(1, 0) == "1 pic inside 👀" and wb.counts_line(0, 1) == "1 vid inside 👀"
    full = wb.render("for u 🙈", 25, 7, ["a", "b<3"])
    assert full == ('<p><span class="m-editor-fs__l"><strong>for u 🙈</strong></span></p>'
                    '<p><span class="m-editor-fc__blue-1"><strong>25 pics + 7 vids inside 👀</strong></span>'
                    '<br>• a<br>• b&lt;3</p>'), full
    assert wb.render(" ", 3, 0, ["a"]) == '<p><span class="m-editor-fc__blue-1"><strong>3 pics inside 👀</strong></span><br>• a</p>'
    assert sanitize_of_html(full) == full and is_of_html(full)
    for third in ("she looks back over her shoulder", "holding her top", "She's deciding", "all herself"):
        assert wb.third_person(third), third
    for mine in ("me looking back over my shoulder", "the hero shot", "shell pink set", "where u at"):
        assert not wb.third_person(mine), mine
    for explicit in (False, True):
        assert "I, me, my" in wb.system(explicit) and "Never write she, her or herself" in wb.system(explicit)
    assert wb.him_lines("Jack", "feet", "boobs") == ["his name: Jack", "into: feet", "likes: boobs"]
    assert wb.him_lines("", "", "") == []


class FakeWriter:
    def __init__(self, lines: list[str] | None = None, fail: bool = False):
        self.lines, self.fail = lines, fail
        self.calls: list[dict] = []

    async def __call__(self, **kw):
        if kw.get("purpose") == wcfi_caption.CHAT_PURPOSE:
            return SimpleNamespace(content="", call_id=1)
        if kw.get("purpose") != wb.PURPOSE:
            return SimpleNamespace(content="heyy what are you up to tonight? 😏", call_id=1)
        self.calls.append(kw)
        if self.fail:
            raise TimeoutError("slow writer")
        return SimpleNamespace(content=json.dumps({"lines": self.lines}), call_id=1)


async def case_teaser_lines_guards_and_fallbacks():
    writer = FakeWriter(["my fav lil dress 🙈", "u wanted a peek"])
    with patch.object(llm_client, "chat", writer):
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["red dress"], ["into: feet"], banned_words=[],
                                    restrict_lang=None, v=_voice.HER)
        assert got == (["my fav lil dress 🙈", "u wanted a peek"], "writer"), got
        assert writer.calls[0]["purpose"] == wb.PURPOSE and "red dress" in writer.calls[0]["messages"][1]["content"]
        assert "into: feet" in writer.calls[0]["messages"][1]["content"], writer.calls
        assert "GROUND TRUTH" in writer.calls[0]["messages"][0]["content"], writer.calls
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["red dress"], [], banned_words=["peek"],
                                    restrict_lang=None, v=_voice.HER)
        assert got == (list(wb.FALLBACK_LINES), "template: banned word"), got
        n = len(writer.calls)
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", [], [], banned_words=[], restrict_lang=None, v=_voice.HER)
        assert got[1] == "template: no item notes" and len(writer.calls) == n, got
    with patch.object(llm_client, "chat", FakeWriter(fail=True)):
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["x"], [], banned_words=[], restrict_lang=None, v=_voice.HER)
        assert got == (list(wb.FALLBACK_LINES), "template: writer failed"), got
    for lines in (["25 pics for u", "b"], ["all nude", "b"], ["ten videos", "b"], ["a", "my naked set"]):
        with patch.object(llm_client, "chat", FakeWriter(lines)):
            got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["x"], [], banned_words=[], restrict_lang=None, v=_voice.HER)
            assert got == (list(wb.FALLBACK_LINES), "template: content claim"), (lines, got)
    with patch.object(llm_client, "chat", FakeWriter(["ok", "x" * 80])):
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["x"], [], banned_words=[], restrict_lang=None, v=_voice.HER)
        assert got[1] == "template: bad writer reply", got
    with patch.object(llm_client, "chat", FakeWriter(["caught mid-undress", "she's holding her top"])):
        got = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["x"], [], banned_words=[], restrict_lang=None, v=_voice.HER)
        assert got == (list(wb.FALLBACK_LINES), "template: third person"), got
    assert "never say pics, vids, photos or videos" in wb.system(), wb.system()


async def case_teaser_lines_guard_off_platform_output():
    with patch.object(llm_client, "chat", FakeWriter(["add me on snapchat", "u wanted a peek"])):
        lines, _ = await wb.teaser_lines("a", 1, "deepseek-v4-flash", ["red dress"], [], banned_words=[],
                                         restrict_lang=None, v=_voice.HER)
    assert lines == list(wb.FALLBACK_LINES), lines


async def case_bundle_close_sends_the_tease_bundle_at_the_fans_arm():
    from automations import full_ai_owned
    aid, fan = "acc_wb2", 8201
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"), folders=BIG)
    assert res["closing_ppvs_sent"] == 1 and len(fake.sent) == 1, (res, fake.sent)
    _, text, kw = fake.sent[0]
    want_price = wo.price_arm([9500, 14500], fan)
    media = kw["media_files"]
    assert kw["price"] == want_price / 100, kw
    assert len(media) == 32 and len(set(media)) == 32 and set(media) <= set(BIG["vf:7"]), media
    assert len(set(media) & set(FEET_V)) == 7, media
    assert text == wb.render("my feet just for u 🙈", 25, 7, list(wb.FALLBACK_LINES)), text
    st = await _state(aid, fan)
    assert (st["offer"], st["price_cents"], st["bundle"]) == ("feet", want_price, {"photos": 25, "videos": 7}), st
    async with get_session() as s:
        from sqlalchemy import select
        rows = (await s.execute(select(VaultSend).where(VaultSend.account_id == aid, VaultSend.fan_id == fan))).scalars().all()
    assert sorted(r.media_id for r in rows) == sorted(media), rows
    assert {(r.message_id, r.price_cents, r.was_purchased) for r in rows} == {(st["msg_id"], want_price, None)}, rows
    sold = await full_ai_owned.load_sold(aid, fan)
    assert set(media) <= full_ai_owned.sent_live([], sold.vault_media), sold
    assert not set(media) & sold.cross, sold
    got = await wo.results(aid)
    assert [g["key"] for g in got["bundles"]] == ["25+7"] and got["price_arms"][0]["key"] == want_price, got


async def case_bundle_caption_comes_from_the_writer():
    aid, fan = "acc_wb3", 8202
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    writer = FakeWriter(["my fav lil set 🙈", "u said feet, so"])
    fake = _use_fake()
    k, c = _jev(FakeOfferJev("offer_2"))
    m, d = _folders(BIG)
    with patch.object(llm_client, "chat", writer), k, c, m, d:
        res = await run_once(aid, "welcome_chatter_for_info", payload={
            **STANDARD, "closing_offers": OFFERS, "closing_prices": [], "bundle_photos": 15, "bundle_videos": 5})
    assert res["closing_ppvs_sent"] == 1, res
    _, text, kw = fake.sent[0]
    assert text == wb.render("standard gift", 15, 5, ["my fav lil set 🙈", "u said feet, so"]), text
    assert kw["price"] == 15.0 and sorted(kw["media_files"]) == sorted(BIG["of:88"]), kw
    user = writer.calls[0]["messages"][1]["content"]
    assert "into: feet" in user and "likes: boobs" in user and "his name: Jack" in user, user
    assert (await _state(aid, fan))["bundle"] == {"photos": 15, "videos": 5}


async def case_bundle_tops_up_from_the_other_offers_folders():
    aid, fan = "acc_wb4", 8203
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "bundle_photos": 33, "bundle_videos": 7},
                             FakeOfferJev("offer_1"), folders=BIG)
    media = set(fake.sent[0][2]["media_files"])
    assert set(FEET_P) <= media and len(media & set(ASS_P)) == 3 and len(media & set(FEET_V)) == 7, media
    aid, fan = "acc_wb5", 8204
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    two = [{"label": "feet", "refs": ["vf:7", "of:88"], "caption": ""}]
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": two, "bundle_photos": 40, "bundle_videos": 0},
                             FakeOfferJev("offer_1"), folders=BIG)
    media = set(fake.sent[0][2]["media_files"])
    assert len(media) == 40 and set(FEET_P) <= media and len(media & set(ASS_P)) == 10, media


async def case_bundle_skips_owned_seen_and_sent():
    aid, fan = "acc_wb6", 8205
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 1000 + 50, direction="out", body="pics",
                      media_ids=json.dumps(FEET_P[:10]), created_at=datetime(2026, 6, 4, 11)))
        s.add(VaultSend(account_id=aid, fan_id=fan, media_id=FEET_V[0], price_cents=900, was_purchased=True))
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"), folders=BIG)
    media = set(fake.sent[0][2]["media_files"])
    assert not media & {*FEET_P[:10], FEET_V[0]}, media
    assert set(FEET_P[10:]) <= media and len(media & set(ASS_P)) == 5 and set(FEET_V[1:]) <= media, media


async def case_short_pool_falls_to_the_offer_at_the_small_price():
    for i, (payload, price) in enumerate((({**STANDARD, "closing_offers": OFFERS}, 1500),
                                          ({"closing_offers": OFFERS}, 1000))):
        aid, fan = f"acc_wb7_{i}", 8206
        await _seed_done(aid, fan, {})
        await _seed_tease(aid, {m: TEASE[m] for m in [*FEET_P[:9], *FEET_V]})
        res, fake = await _close(aid, fan, payload, FakeOfferJev("offer_1"), folders=BIG)
        assert res["closing_ppvs_sent"] == 1, (i, res)
        _, text, kw = fake.sent[0]
        assert text == "my feet just for u 🙈" and kw["price"] == price / 100, fake.sent
        assert len(kw["media_files"]) == 3 and set(kw["media_files"]) <= set(BIG["vf:7"]), fake.sent
        st = await _state(aid, fan)
        assert (st["offer"], st["price_cents"], st["bundle"], st["arm"]) == ("feet", price, None, "offer"), st


async def case_no_standard_and_no_clear_pick_bundles_from_the_first_offer():
    aid, fan = "acc_wb9", 8208
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {"closing_offers": OFFERS}, FakeOfferJev("none_clear"), folders=BIG)
    media = set(fake.sent[0][2]["media_files"])
    assert media <= set(BIG["vf:7"]) and len(media) == 32, media
    assert fake.sent[0][2]["price"] == wo.price_arm([9500, 14500], fan) / 100, fake.sent
    assert (await _state(aid, fan))["offer"] == "feet"


async def case_held_bundle_survives_the_retry():
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wb10", 8209
    await _seed_done(aid, fan, {})
    at = datetime(2026, 6, 4, 12, 0, 1)
    await wc._set_close_anchor(aid, fan, at, wc._ClosingPPV("cap", [1, 2], 9500, "feet", "w", (1, 1)))
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
    held = wc._pending_ppv(f)
    assert (held.media_ids, held.bundle, held.price_cents) == ([1, 2], (1, 1), 9500), held



async def case_failed_bundle_falls_to_the_folder_picker():
    calls = []

    async def picker(*a, **_kw):
        calls.append(a)
        return [601]
    aid, fan = "acc_wc1", 8301
    await _seed_done(aid, fan, {})
    await _seed_tease(aid, {601: ("photo", "sfw")})
    with patch.object(wo, "offer_media", picker):
        res, fake = await _close(aid, fan, {"closing_offers": OFFERS}, FakeOfferJev("offer_1"), folders=BIG)
    assert [(kw["media_files"], kw["price"]) for _, _, kw in fake.sent] == [([601], 10.0)], fake.sent
    assert [c[2] for c in calls] == [("vf:7",)], calls
    aid, fan = "acc_wc2", 8302
    await _seed_done(aid, fan, {})
    await _seed_tease(aid, {601: ("photo", "sfw")})
    with patch.object(wo, "offer_media", picker):
        res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("none_clear"),
                                 folders=BIG)
    assert fake.sent[0][2]["media_files"] == [601] and fake.sent[0][2]["price"] == 15.0, fake.sent
    assert (await _state(aid, fan))["arm"] == "offer"


async def _fails(aid: str, fan: int, payload: dict, err: Exception) -> tuple[dict, list[str]]:
    fake = _use_fake()
    tried: list[str] = []

    def boom(_fan, text, **_kw):
        tried.append(text)
        raise err
    _patch_llm()
    with patch.object(fake, "send_message", boom):
        res = await run_once(aid, "welcome_chatter_for_info", payload=payload)
    return res, tried


async def case_transient_unsent_keeps_the_payload_then_gives_up_after_three_tries():
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wc3", 8303
    await _seed_done(aid, fan, {})
    first, _ = await _fails(aid, fan, dict(STANDARD), _Busy("busy"))
    assert first["errors"] == 1, first
    for n in (1, 2):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fan))
            assert await s.get(SkipList, (aid, fan)) is None
            held = fan_state(f, wo.PENDING_KEY)
            assert held["tries"] == n and held["ppv"]["text"] == "standard gift", held
            assert f.gather_close_sending_at is None and f.gather_close_at is None
            assert f.automation_paused_until is not None
            f.automation_paused_until = None
        res, tried = await _fails(aid, fan, {**STANDARD, "closing_ppv_text": "changed caption"}, _Busy("busy"))
        assert tried == ["standard gift"], tried
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert fan_state(f, wo.PENDING_KEY) == {} and f.gather_close_at is None, f.custom_fields
        assert (await s.get(SkipList, (aid, fan))).reason == "info"
    assert wc._CLOSE_TRIES == 3


async def case_permanent_rejection_ends_the_close():
    aid, fan = "acc_wc4", 8304
    await _seed_done(aid, fan, {})
    res, tried = await _fails(aid, fan, dict(STANDARD), _Rejected("no"))
    assert len(tried) == 1, tried
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert fan_state(f, wo.PENDING_KEY) == {} and f.gather_close_sending_at is None
        assert (await s.get(SkipList, (aid, fan))).reason == "info"
    aid, fan = "acc_wc5", 8305
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    res, tried = await _fails(aid, fan, dict(STANDARD), _Rejected("no"))
    assert len(tried) == 1, tried
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "too_long"
    from automations import welcome_chatter_for_info as wc

    class _Gone(Exception):
        response = SimpleNamespace(status_code=401)
    assert wc._rejected_for_good(_Rejected("x")) and not wc._rejected_for_good(_Busy("x"))
    assert not wc._rejected_for_good(_Gone("x")) and not wc._rejected_for_good(TimeoutError("x"))


async def case_stale_held_bundle_falls_back_to_standard():
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wc_stale", 8391
    await _seed_done(aid, fan, {})
    await _seed_tease(aid, {1001: ("photo", "explicit"), 1002: ("photo", "sfw")})
    held = wc._ClosingPPV("held bundle", [1001, 1002], 9500, "feet", "w", (2, 0))
    await wc._set_close_anchor(aid, fan, None, held, tries=1)
    res, fake = await _close(aid, fan, STANDARD, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1, res
    assert [(text, kw["media_files"], kw["price"]) for _, text, kw in fake.sent] == [
        ("standard gift", [501, 502], 15.0)]


async def case_pending_close_resolves_after_the_settings_are_cleared():
    from automations import welcome_chatter_for_info as wc
    aid, fan = "acc_wc6", 8306
    await _seed_done(aid, fan, {})
    held = wc._ClosingPPV("held bundle", [1001, 1002], 9500, "feet", "w", (1, 1))
    await _seed_tease(aid)
    await wc._set_close_anchor(aid, fan, None, held, tries=1)
    res, fake = await _close(aid, fan, {"closing_offers": []}, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1, res
    _, text, kw = fake.sent[0]
    assert (text, kw["media_files"], kw["price"]) == ("held bundle", [1001, 1002], 95.0), fake.sent
    st = await _state(aid, fan)
    assert (st["arm"], st["bundle"], st["media_ids"]) == ("bundle", {"photos": 1, "videos": 1}, [1001, 1002]), st
    aid, fan = "acc_wc7", 8307
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    await _seed_tease(aid)
    await wc._set_close_anchor(aid, fan, None, held)
    res, fake = await _close(aid, fan, {"tuning": {"old_fan_warmup": 0}}, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][1] == "held bundle", (res, fake.sent)


async def case_topped_up_bundle_drops_the_offer_caption():
    aid, fan = "acc_wc8", 8308
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "bundle_photos": 33, "bundle_videos": 7},
                             FakeOfferJev("offer_1"), folders=BIG)
    assert fake.sent[0][1] == wb.render("standard gift", 33, 7, list(wb.FALLBACK_LINES)), fake.sent
    aid, fan = "acc_wc9", 8309
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {"closing_offers": OFFERS, "bundle_photos": 33, "bundle_videos": 7},
                             FakeOfferJev("offer_1"), folders=BIG)
    from automations import welcome_chatter_for_info as wc
    assert fake.sent[0][1] == wb.render(wc._CLOSING_PPV_DEFAULT_TEXT, 33, 7, list(wb.FALLBACK_LINES)), fake.sent


async def case_close_record_stores_the_arm_and_the_media():
    aid, fan = "acc_wc10", 8310
    await _seed_done(aid, fan, {})
    await _seed_tease(aid)
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"), folders=BIG)
    st = await _state(aid, fan)
    assert st["arm"] == "bundle" and st["media_ids"] == sorted(fake.sent[0][2]["media_files"]), st
    aid, fan = "acc_wc11", 8311
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "closing_prices": [15]},
                             FakeOfferJev("none_clear"))
    st = await _state(aid, fan)
    assert (st["arm"], st["price_cents"]) == ("offer", 1500) and set(st["media_ids"]) <= set(FOLDERS["vf:7"]), st
    got = await wo.results(aid)
    assert got["price_arms"] == [] and [g["key"] for g in got["arms"]] == ["offer"], got


_harness.run()
