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
import tenant_keys  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _info_jev as ij  # noqa: E402
from automations import wcfi_offers as wo  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message, SkipList  # noqa: E402
from _gc_fixtures import _add_msgs, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

OFFERS = [{"label": "feet", "ref": "vf:7", "caption": "my feet just for u 🙈"},
          {"label": "ass", "ref": "of:88", "caption": ""}]
STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1500}


FOLDERS = {"vf:7": [601, 602, 603, 604, 605], "of:88": [610, 611]}


class FakeOfferJev:
    def __init__(self, choice: str | Exception, p: float = 0.9):
        self.choice, self.p = choice, p
        self.calls: list[dict] = []

    async def system_one(self, state, questions, model=None):
        if "offer" not in questions:
            raise RuntimeError("info questions not faked here")
        self.calls.append({"state": state, "criteria": dict(questions["offer"].criteria)})
        if isinstance(self.choice, Exception):
            raise self.choice
        return SimpleNamespace(choices={"offer": SimpleNamespace(
            choice=self.choice, probabilities={self.choice: self.p})})


def _jev(fake: FakeOfferJev):
    async def key(_aid):
        return "test-key-not-real"
    return patch.object(tenant_keys, "typesafe_key_for", key), patch.object(ij, "_client", lambda _k: fake)


def _folders(folders=FOLDERS, groups=()):
    async def media(_aid, ref):
        return list(folders.get(ref, []))

    async def dupes(_aid):
        return [list(g) for g in groups]
    return patch.object(wo, "folder_media", media), patch.object(wo, "_dupe_groups", dupes)


def case_validate_offers():
    assert wo.validate_offers(OFFERS) == {}
    assert wo.validate_offers([]) == {}
    bad = {
        "not a list": ({"label": "x"}, "closing_offers"),
        "too many": ([{"label": f"o{i}", "ref": f"vf:{i + 1}"} for i in range(7)], "closing_offers"),
        "blank label": ([{"label": " ", "ref": "vf:1"}], "closing_offers[0].label"),
        "long label": ([{"label": "x" * 41, "ref": "vf:1"}], "closing_offers[0].label"),
        "bad ref": ([{"label": "a", "ref": "folder 3"}], "closing_offers[0].ref"),
        "zero id": ([{"label": "a", "ref": "vf:0"}], "closing_offers[0].ref"),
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
    assert got[0] == wo.Offer("feet", "vf:7", ""), got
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
    recs = [{"fan_id": 1, "offer": "feet", "price_cents": 9500, "msg_id": 1},
            {"fan_id": 2, "offer": "feet", "price_cents": 14500, "msg_id": 2},
            {"fan_id": 3, "offer": None, "price_cents": 9500, "msg_id": 3},
            {"fan_id": 4, "offer": None, "price_cents": 9500, "msg_id": 4}]
    got = wo.tally(recs, {(1, 1), (3, 3), (2, 3)})
    assert (got["sent"], got["bought"]) == (4, 2), got
    arms = {g["key"]: g for g in got["price_arms"]}
    assert (arms[9500]["sent"], arms[9500]["bought"], arms[9500]["usd_per_fan"]) == (3, 2, 63.33), arms
    assert arms[9500]["buy_rate"] == 0.6667 and arms[14500]["bought"] == 0, arms
    offers = {g["key"]: g for g in got["offers"]}
    assert (offers["feet"]["sent"], offers["feet"]["bought"], offers["feet"]["usd_per_fan"]) == (2, 1, 47.5)
    assert (offers[None]["sent"], offers[None]["bought"]) == (2, 1), offers
    assert wo.tally([], set()) == {"sent": 0, "bought": 0, "price_arms": [], "offers": []}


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
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", "i really love feet") for _ in range(n)])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        f.real_name = "Jack"; f.his_age = "31"; f.home_city = "Austin"
        f.home_country = "USA"; f.hobbies = "hiking"; f.occupation = "engineer"
        f.likes_boobs = True; f.recent_events = '["a trip"]'; f.fetishes = "feet"
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])


async def _close(aid: str, fan_id: int, payload: dict, fake_jev: FakeOfferJev, folders=FOLDERS):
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


async def case_close_sends_the_picked_offer_at_the_fans_price_arm():
    aid, fan = "acc_wo1", 8101
    await _seed_done(aid, fan, {})
    jev = FakeOfferJev("offer_1")
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "closing_prices": [95, 145]}, jev)
    assert res["closing_ppvs_sent"] == 1, res
    assert len(fake.sent) == 1, fake.sent
    _, text, kw = fake.sent[0]
    want_price = wo.price_arm([9500, 14500], fan)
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
    assert got["price_arms"] == [{"key": want_price, "sent": 1, "bought": 1, "cents": want_price,
                                  "buy_rate": 1.0, "usd_per_fan": want_price / 100}], got
    assert [g["key"] for g in got["offers"]] == ["feet"], got


async def case_offer_caption_falls_back_to_standard_text():
    aid, fan = "acc_wo2", 8102
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_2"))
    _, text, kw = fake.sent[0]
    assert text == "standard gift" and sorted(kw["media_files"]) == [610, 611] and kw["price"] == 15.0, fake.sent
    assert (await _state(aid, fan))["offer"] == "ass"


async def case_jev_down_or_unsure_sends_standard():
    for i, jev in enumerate((FakeOfferJev(TimeoutError("slow")), FakeOfferJev("none_clear"),
                             FakeOfferJev("offer_1", 0.3))):
        aid, fan = f"acc_wo3_{i}", 8103
        await _seed_done(aid, fan, {})
        res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, jev)
        assert res["closing_ppvs_sent"] == 1, res
        _, text, kw = fake.sent[0]
        assert (text, kw["media_files"], kw["price"]) == ("standard gift", [501, 502], 15.0), fake.sent
        st = await _state(aid, fan)
        assert st["offer"] is None and st["price_cents"] == 1500, st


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
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert fake.sent[0][2]["media_files"] == [605], fake.sent


async def case_offers_without_standard_media_close_or_stop():
    aid, fan = "acc_wo6", 8106
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {"closing_offers": OFFERS}, FakeOfferJev("offer_2"))
    assert res["closing_ppvs_sent"] == 1 and sorted(fake.sent[0][2]["media_files"]) == [610, 611], fake.sent
    assert fake.sent[0][2]["price"] == 10.0, fake.sent


async def case_no_standard_and_no_clear_pick_sends_the_first_offer_with_items():
    cases = (
        ("none_clear", FOLDERS, "feet", {601, 602, 603, 604, 605}),
        ("offer_1", {"vf:7": [], "of:88": [610, 611]}, "ass", {610, 611}),
        ("none_clear", {"vf:7": [], "of:88": [610]}, "ass", {610}),
    )
    for i, (choice, folders, want_offer, want_media) in enumerate(cases):
        aid, fan = f"acc_wo7_{i}", 8107
        await _seed_done(aid, fan, {})
        res, fake = await _close(aid, fan, {"closing_offers": OFFERS, "closing_prices": [95]},
                                 FakeOfferJev(choice), folders=folders)
        assert res["closing_ppvs_sent"] == 1, (i, res)
        media = fake.sent[0][2]["media_files"]
        assert set(media) <= want_media and len(media) == min(3, len(want_media)), (i, fake.sent)
        assert fake.sent[0][2]["price"] == 95.0, fake.sent
        assert (await _state(aid, fan))["offer"] == want_offer
    aid, fan = "acc_wo7_empty", 8107
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {"closing_offers": OFFERS}, FakeOfferJev("none_clear"),
                             folders={"vf:7": [601], "of:88": []})
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][2]["media_files"] == [601], fake.sent
    aid, fan = "acc_wo7_none", 8107
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {"closing_offers": OFFERS}, FakeOfferJev("none_clear"), folders={})
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], fake.sent
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "info"


async def case_unpriced_undescribed_folder_items_go_at_the_closing_price():
    from db.models import VaultFolder, VaultFolderItem, VaultItem
    aid, fan = "acc_wo10", 8110
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        s.add(VaultFolder(id=7100, account_id=aid, name="feet", created_by="operator"))
        for mid in (901, 902):
            s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime(2026, 7, 1)))
            s.add(VaultFolderItem(account_id=aid, folder_id=7100, media_id=mid))
    fake = _use_fake()
    _patch_llm()
    k, c = _jev(FakeOfferJev("offer_1"))
    with k, c:
        res = await run_once(aid, "welcome_chatter_for_info", payload={
            **STANDARD, "closing_offers": [{"label": "feet", "ref": "vf:7100", "caption": ""}],
            "closing_prices": [145]})
    assert res["status"] == "ok" and res["closing_ppvs_sent"] == 1, res
    _, _, kw = fake.sent[0]
    assert sorted(kw["media_files"]) == [901, 902] and kw["price"] == 145.0, fake.sent


async def case_cutoff_close_runs_the_same_pick():
    aid, fan = "acc_wo8", 8108
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    jev = FakeOfferJev("offer_1")
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, jev)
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
    assert wo._record(1, {"offer": "feet", "price_cents": json.loads("1e400"), "msg_id": 5}) is None
    assert wo._record(1, {"offer": None, "price_cents": 900, "msg_id": None})["msg_id"] is None


async def case_jev_setup_errors_and_nan_fall_back():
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
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][2]["media_files"] == [501, 502], fake.sent
    aid, fan = "acc_wo12", 8112
    await _seed_done(aid, fan, {})
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1", float("nan")))
    assert fake.sent[0][2]["media_files"] == [501, 502], fake.sent


async def case_any_send_to_him_counts_as_sent():
    from db.models import VaultSend
    aid, fan = "acc_wo13", 8113
    await _seed_done(aid, fan, {})
    async with get_session() as s:
        s.add(VaultSend(account_id=aid, fan_id=fan, media_id=601, price_cents=900, was_purchased=False))
        s.add(VaultSend(account_id=aid, fan_id=fan + 1, media_id=602, price_cents=900, was_purchased=False))
    assert await wo.sent_media(aid, fan) == {601}
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"),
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
                                                                    at=at)})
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
    assert await wc._send_closing_ppv(Reconciling(), aid, fan, ppv, dry_run=False) == "already"
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.gather_close_at is not None
        rec = fan_state(f, wo.STATE_KEY)
        assert rec["offer"] == "feet" and rec["msg_id"] is None, rec
        s.add(Message(account_id=aid, fan_id=fan, message_id=4242, direction="out", body="t", price_cents=9500,
                      is_paid=True, created_at=datetime.fromisoformat(rec["sent_at"])))
    got = await wo.results(aid)
    assert (got["sent"], got["bought"]) == (1, 1), got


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
    stale = SimpleNamespace(gather_close_sending_at=datetime(2026, 6, 4, 12, 0, 2), custom_fields=f.custom_fields)
    assert wc._pending_ppv(stale) is None
    bodies = []

    async def dispatch(_aid, _fan, ppv, anchor, send):
        bodies.append(({"text": ppv.text, "media_ids": list(ppv.media_ids), "price_cents": ppv.price_cents}, anchor))
        return await asyncio.to_thread(send)
    fake = _use_fake()
    with patch.object(wc.send_ops, "cells", lambda: ["c1"]), patch.object(wc, "_dispatch_closing_ppv", dispatch):
        assert await wc._send_closing_ppv(fake, aid, fan, held, dry_run=False) == "sent"
    assert bodies == [({"text": "held caption", "media_ids": [603, 604], "price_cents": 14500}, at)], bodies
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
    with patch.object(wc, "burst_refusal", refusal):
        res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS, "closing_prices": [95]},
                                 FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1 and fake.sent[0][2]["price"] == 95.0, (res, fake.sent)
    assert any(p and p[0]["price"] == 95.0 for p in checked), checked
    aid, fan = "acc_wo18", 8118
    await _seed_done(aid, fan, {})
    with patch.object(wc, "burst_refusal", refusal):
        res, fake = await _close(aid, fan, dict(STANDARD), FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 0 and fake.sent == [], fake.sent


class _Rejected(Exception):
    response = SimpleNamespace(status_code=400)


async def case_unsent_cutoff_close_stays_for_retry():
    aid, fan = "acc_wo19", 8119
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    fake = _use_fake()

    def boom(*_a, **_kw):
        raise _Rejected("OF said no")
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
    res, fake = await _close(aid, fan, {**STANDARD, "closing_offers": OFFERS}, FakeOfferJev("offer_1"))
    assert res["closing_ppvs_sent"] == 1, res
    async with get_session() as s:
        assert (await s.get(SkipList, (aid, fan))).reason == "too_long"


_harness.run()
