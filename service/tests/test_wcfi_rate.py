#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import base64  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

import inbound_describe  # noqa: E402
import llm_client  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import wcfi_offers, wcfi_rate  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AutomationRule, Fan, Message, SkipList, VaultItem, VaultSend  # noqa: E402
import automation_executor as ax  # noqa: E402
from _gc_fixtures import FakeOF, _add_msgs, _enable_welcome, _seed_account, _seed_fan  # noqa: E402
from fans import _pic_rating  # noqa: E402

KIND = "welcome_chatter_for_info"
CLOSING = {"closing_ppv_text": "a little goodbye gift 😘", "closing_ppv_media_ids": [501, 502],
           "closing_ppv_price_cents": 1500}
RATING = "omg ok wow 😳\nthat's honestly so nice\nlove how thick it looks\n9/10 easy"
CHAT = "hehe what are you up to tonight"
ASK = "send me a pic of ur dick and ill rate it 😏"
PIC_URL = "https://cdn.example/p/full.jpg"


def _jpeg() -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 150, 120)).save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class Fakes:
    def __init__(self, bucket: str | None = "big"):
        self.bucket = bucket
        self.jev: list[tuple[str, str]] = []
        self.llm: list[dict] = []
        self.downloads: list[list[str]] = []

    def install(self) -> "Fakes":
        async def keys(_aid):
            return True

        async def classify(_aid, image, desc, words):
            assert isinstance(image, bytes) and image
            self.jev.append((desc, words))
            if self.bucket is None:
                raise GateError("down")
            return self.bucket

        async def describe(_aid, images, *, fan_id, his_words, purpose):
            return "a close-up of an erect penis, good light", "qwen"

        async def frames(_client, urls):
            self.downloads.append(list(urls))
            return [_jpeg()]

        async def chat(**kw):
            self.llm.append(kw)
            system = kw["messages"][0]["content"]
            return SimpleNamespace(content=RATING if "rate it" in system else CHAT, call_id=1)
        wcfi_rate.keys_ready, wcfi_rate.classify, wcfi_rate.download_frames = keys, classify, frames
        inbound_describe.describe_images = describe
        llm_client.chat = chat
        return self


class NowOF(FakeOF):
    def send_message(self, chat_id, text, **kw) -> dict:
        return {**super().send_message(chat_id, text, **kw),
                "createdAt": datetime.utcnow().isoformat() + "+00:00"}


def _use_fake() -> NowOF:
    fake = NowOF()
    ax._make_client = lambda account_id: fake
    return fake


async def _graduate_fan(aid: str, fid: int) -> None:
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    await _add_msgs(aid, fid, [("in", "hey")])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.real_name, f.his_age, f.home_city, f.home_country = "Jack", "31", "Austin", "USA"
        f.hobbies, f.occupation, f.likes_boobs, f.recent_events = "hiking", "engineer", True, '["a trip"]'
        f.fetishes = "feet"
        f.questions_asked = json.dumps(["name", "age", "location", "country_from_city", "city", "job", "hobbies",
                                        "boobs_ass", "recent_events"])


_SEQ = {"n": 0}


async def _say(aid: str, fid: int, body: str = "ok", *, pic: bool = False) -> int:
    _SEQ["n"] += 1
    mid = fid * 10_000 + 5000 + _SEQ["n"]
    raw = {"media": [{"type": "photo", "files": {"full": {"url": PIC_URL}}}]} if pic else {}
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction="in", body=body,
                      media_count=1 if pic else 0, raw_json=json.dumps(raw),
                      created_at=datetime.utcnow()))
    return mid


async def _st(aid: str, fid: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (aid, fid)), wcfi_rate.STATE_KEY)


async def _listed(aid: str, fid: int) -> SkipList | None:
    async with get_session() as s:
        return await s.get(SkipList, (aid, fid))


async def _tick(aid: str, **extra) -> dict:
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid,
                                          Fan.automation_paused_until < datetime.utcnow() + timedelta(days=1))
                        .values(automation_paused_until=None))
    res = await run_once(aid, KIND, payload={**CLOSING, **extra})
    assert res["status"] == "ok", res
    return res


async def _entered(aid: str, fid: int):
    await _graduate_fan(aid, fid)
    fake = _use_fake()
    fakes = Fakes().install()
    res = await _tick(aid)
    assert res["closing_ppvs_sent"] == 1 and res["newly_skiplisted"] == 0, res
    return fake, fakes


def _texts(fake) -> list[str]:
    return [t for _, t, _ in fake.sent]


async def case_close_enters_the_step_and_defers_the_skiplist():
    aid, fid = "acc_rate1", 8101
    fake, _ = await _entered(aid, fid)
    assert _texts(fake) == [CLOSING["closing_ppv_text"]], fake.sent
    assert await _listed(aid, fid) is None
    st = await _st(aid, fid)
    assert st["close_reason"] == "info" and st["close_msg_id"] and not st.get("done_at"), st
    async with get_session() as s:
        rec = fan_state(await s.get(Fan, (aid, fid)), wcfi_offers.STATE_KEY)
    assert rec["price_cents"] == 1500 and rec["media_ids"] == [501, 502] and str(rec["msg_id"]) == st["close_msg_id"], rec


async def case_cutoff_close_enters_with_too_long():
    aid, fid = "acc_rate2", 8102
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    await _add_msgs(aid, fid, [("in", f"msg {i}") for i in range(10)])
    _use_fake()
    Fakes().install()
    res = await _tick(aid)
    assert res["closing_ppvs_sent"] == 1 and res["newly_skiplisted"] == 0, res
    assert (await _st(aid, fid))["close_reason"] == "too_long"
    assert await _listed(aid, fid) is None


async def case_chat_then_ask_once_then_no_pic_graduates():
    aid, fid = "acc_rate3", 8103
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "thanks babe")
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT, fake.sent
    await _say(aid, fid, "what are u doing")
    await _tick(aid)
    assert _texts(fake)[-1] == ASK, fake.sent
    assert (await _st(aid, fid)).get("rate_asked_at")
    await _say(aid, fid, "haha no")
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and _texts(fake).count(ASK) == 1, fake.sent
    await _say(aid, fid, "nah")
    n = len(fake.sent)
    res = await _tick(aid)
    assert len(fake.sent) == n and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _listed(aid, fid)).reason == "info"
    assert (await _st(aid, fid))["done_reason"] == "graduated"
    assert fakes.jev == []


async def case_pic_before_ask_rates_then_discount_ppv():
    aid, fid = "acc_rate4", 8104
    fake, fakes = await _entered(aid, fid)
    mid = await _say(aid, fid, "here u go", pic=True)
    res = await _tick(aid)
    assert res["newly_skiplisted"] == 1, res
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1].count("\n") >= 2 and "9/10" in rating[1], rating
    assert disc[1] == "ok u get 60% off cause i like ur dick 😈", disc
    assert disc[2].get("media_files") == [501, 502] and disc[2].get("price") == 6.0, disc
    assert fakes.downloads == [[PIC_URL]] and fakes.jev[0][1] == "here u go", fakes.jev
    st = await _st(aid, fid)
    assert st["rating"]["bucket"] == "big" and "penis" in st["rating"]["desc"], st
    assert st["discount_at"] and st["done_reason"] == "rated", st
    async with get_session() as s:
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None, "rate read leaked into history"
        f = await s.get(Fan, (aid, fid))
        assert "rate" not in (f.notes or "") and "penis" not in (f.notes or ""), f.notes
    assert _pic_rating(f.custom_fields)["bucket"] == "big"
    n = len(fake.sent)
    await _say(aid, fid, "thanks")
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent[n:]


async def case_discount_resends_the_recorded_close_payload():
    aid, fid = "acc_rate22", 8122
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_offers.STATE_KEY] = {**cf[wcfi_offers.STATE_KEY], "media_ids": [701, 702, 703], "price_cents": 9500,
                                     "bundle": [2, 1], "offer": "feet"}
        f.custom_fields = json.dumps(cf)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    disc = fake.sent[-1]
    assert disc[2].get("media_files") == [701, 702, 703] and disc[2].get("price") == 38.0, disc
    assert disc[1] == "ok u get 60% off cause i like ur dick 😈", disc


async def case_discount_never_goes_under_three_dollars():
    aid, fid = "acc_rate23", 8123
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_offers.STATE_KEY] = {**cf[wcfi_offers.STATE_KEY], "price_cents": 500}
        f.custom_fields = json.dumps(cf)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    disc = fake.sent[-1]
    assert disc[2].get("price") == 3.0 and disc[1] == "ok u get 40% off cause i like ur dick 😈", disc


async def case_bought_graduates_without_a_message():
    aid, fid = "acc_rate5", 8105
    fake, _ = await _entered(aid, fid)
    st = await _st(aid, fid)
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid,
                                              Message.message_id == int(st["close_msg_id"])).values(is_paid=True))
    await _say(aid, fid, "omg so hot")
    res = await _tick(aid)
    assert len(fake.sent) == 1 and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _st(aid, fid))["done_reason"] == "graduated"


async def case_silent_fan_graduates_after_the_ttl():
    aid, fid = "acc_rate6", 8106
    fake, _ = await _entered(aid, fid)
    old = (datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=1)).isoformat(timespec="seconds")
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_rate.STATE_KEY]["close_at"] = old
        f.custom_fields = json.dumps(cf)
        await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fid)
                        .values(created_at=datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=2)))
    res = await _tick(aid)
    assert len(fake.sent) == 1 and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _listed(aid, fid)) is not None


async def case_minor_or_unclear_pauses_flags_and_stores_nothing():
    aid, fid = "acc_rate7", 8107
    fake, fakes = await _entered(aid, fid)
    fakes.bucket = "minor_or_unclear"
    mid = await _say(aid, fid, "rate me", pic=True)
    res = await _tick(aid)
    assert len(fake.sent) == 1, fake.sent
    assert res["newly_skiplisted"] == 1, res
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.automation_paused_until and f.automation_paused_until > datetime.utcnow() + timedelta(days=20)
        assert wcfi_rate.FLAG_TAG in json.loads(f.tags or "[]"), f.tags
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None
    st = await _st(aid, fid)
    assert st["done_reason"] == "flagged" and "rating" not in st, st


async def case_jev_down_flags_and_says_nothing():
    aid, fid = "acc_rate8", 8108
    fake, fakes = await _entered(aid, fid)
    fakes.bucket = None
    mid = await _say(aid, fid, "look", pic=True)
    await _tick(aid)
    assert len(fake.sent) == 1, fake.sent
    st = await _st(aid, fid)
    assert st["done_reason"] == "flagged" and "rating" not in st, st
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.automation_paused_until > datetime.utcnow() + timedelta(days=20)
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None


async def case_describe_down_flags_and_says_nothing():
    aid, fid = "acc_rate12", 8112
    fake, fakes = await _entered(aid, fid)

    async def down(*_a, **_k):
        raise llm_client.LLMError("qwen down")
    inbound_describe.describe_images = down
    await _say(aid, fid, "look", pic=True)
    await _tick(aid)
    assert len(fake.sent) == 1 and fakes.jev == [], fake.sent
    assert (await _st(aid, fid))["done_reason"] == "flagged"


async def case_not_a_dick_pic_gets_a_normal_reply_once():
    aid, fid = "acc_rate9", 8109
    fake, fakes = await _entered(aid, fid)
    fakes.bucket = "not_dick_pic"
    mid = await _say(aid, fid, "my dog lol", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and len(fake.sent) == 2, fake.sent
    assert not any("penis" in str(kw.get("messages")) for kw in fakes.llm), "rate read reached the chat prompt"
    async with get_session() as s:
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None
    await _say(aid, fid, "cute right")
    await _tick(aid)
    assert len(fakes.jev) == 1, fakes.jev


async def case_discount_screens_every_pending_attachment():
    aid, fid = "acc_rate_discount_screen", 8210
    fake, fakes = await _rated(aid, fid)
    mid = await _say(aid, fid, "two photos", pic=True)
    async with get_session() as s:
        row = await s.get(Message, (aid, fid, mid))
        raw = json.loads(row.raw_json)
        raw["media"] *= 2
        row.raw_json, row.media_count = json.dumps(raw), 2
    classify = wcfi_rate.classify

    async def second_is_flagged(*args):
        fakes.bucket = "minor_or_unclear" if fakes.jev else "big"
        return await classify(*args)

    wcfi_rate.classify = second_is_flagged
    await _tick(aid)
    assert len(fake.sent) == 1 and len(fakes.jev) == 2, fake.sent
    assert (await _st(aid, fid))["done_reason"] == "flagged"


async def case_photo_screening_resumes_after_the_per_pass_limit():
    aid, fid = "acc_rate_photo_batch", 8213
    fake, fakes = await _entered(aid, fid)
    for i in range(wcfi_rate._PICS_PER_PASS + 1):
        await _say(aid, fid, f"photo {i}", pic=True)
    await _tick(aid)
    assert len(fake.sent) == 1 and len(fakes.jev) == wcfi_rate._PICS_PER_PASS
    assert len((await _st(aid, fid))["photo_verdicts"]) == wcfi_rate._PICS_PER_PASS
    fakes.bucket = "minor_or_unclear"
    await _tick(aid)
    assert len(fake.sent) == 1 and len(fakes.jev) == wcfi_rate._PICS_PER_PASS + 1
    assert fakes.jev[-1][1] == "photo 0"
    assert (await _st(aid, fid))["done_reason"] == "flagged"


async def case_bundle_discount_rechecks_media_and_allows_its_original_send():
    for fid, tier in [(8211, "explicit"), (8212, "suggestive")]:
        aid = f"acc_rate_bundle_{fid}"
        fake, _ = await _rated(aid, fid)
        async with get_session() as s:
            fan = await s.get(Fan, (aid, fid))
            fields = json.loads(fan.custom_fields)
            close = fields[wcfi_offers.STATE_KEY]
            close.update(arm="bundle", bundle={"photos": 2, "videos": 0})
            fan.custom_fields = json.dumps(fields)
            for mid in close["media_ids"]:
                s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime.utcnow(),
                                explicitness_tier=tier, ai_fields_json='{"people_count": 1}'))
            assert close["msg_id"] is not None
            assert (await s.execute(select(VaultSend).where(
                VaultSend.account_id == aid, VaultSend.message_id == close["msg_id"]))).scalars().all()
        await _tick(aid)
        assert len(fake.sent) == (1 if tier == "explicit" else 2), fake.sent
        assert (await _st(aid, fid))["done_reason"] == "rated"


async def case_restart_after_rating_sends_the_discount_once():
    aid, fid = "acc_rate10", 8110
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_rate.STATE_KEY]["rated_at"] = datetime.utcnow().isoformat(timespec="seconds")
        f.custom_fields = json.dumps(cf)
    await _tick(aid)
    assert len(fake.sent) == 2 and fake.sent[-1][2].get("price") == 6.0, fake.sent
    await _say(aid, fid, "hey")
    await _tick(aid)
    assert len(fake.sent) == 2, fake.sent


async def case_full_ai_release_graduates_quietly():
    aid, fid = "acc_rate11", 8111
    fake, _ = await _entered(aid, fid)
    assert await wcfi_rate.release(aid, [fid]) == 1
    assert await wcfi_rate.release(aid, [fid]) == 0
    assert (await _listed(aid, fid)).reason == "info"
    assert (await _st(aid, fid))["done_reason"] == "full_ai" and len(fake.sent) == 1


def case_discount_offer_rows():
    for price, pct, want in [(1500, 60, (600, 60)), (500, 60, (300, 40)), (300, 60, None), (1000, 90, (300, 70)),
                             (2000, 10, (1800, 10))]:
        got = wcfi_rate.discount_offer(price, pct, "{pct}% off")
        assert (got[:2] if got else None) == want, (price, pct, got)
        if got:
            assert got[2] == f"{want[1]}% off", got


def case_bucket_of_fails_closed():
    assert wcfi_rate.bucket_of("big", {"big": 0.8, "minor_or_unclear": 0.05}) == "big"
    assert wcfi_rate.bucket_of("big", {"big": 0.6, "minor_or_unclear": 0.2}) == "minor_or_unclear"
    assert wcfi_rate.bucket_of("minor_or_unclear", {"minor_or_unclear": 0.01}) == "minor_or_unclear"
    assert wcfi_rate.bucket_of("big", {"minor_or_unclear": 0.15}) == "minor_or_unclear"
    for probs in ({}, {"minor_or_unclear": float("nan")}, {"minor_or_unclear": None},
                  {"minor_or_unclear": "x"}, {"minor_or_unclear": -0.01}, {"minor_or_unclear": 1.01}):
        try:
            wcfi_rate.bucket_of("big", probs)
        except GateError:
            continue
        raise AssertionError(f"invalid age probability accepted: {probs}")
    try:
        wcfi_rate.bucket_of("tiny", {})
    except GateError:
        pass
    else:
        raise AssertionError("an unknown choice must not pass")


def case_photo_url_skips_video_and_gif():
    assert wcfi_rate.photo_url(json.dumps({"media": [{"type": "video", "files": {"full": {"url": "a.jpg"}}},
                                                     {"type": "photo", "files": {"full": {"url": PIC_URL}}}]})) == PIC_URL
    assert wcfi_rate.photo_url(json.dumps({"media": [{"type": "gif", "url": "b.jpg"}]})) is None
    assert wcfi_rate.photo_url("not json") is None


def case_pic_rating_reads_only_the_rating():
    assert _pic_rating(None) is None and _pic_rating('{"x": 1}') is None
    raw = json.dumps({wcfi_rate.STATE_KEY: {"close_at": "x", "rating": {"bucket": "nice", "desc": "d" * 300}}})
    assert _pic_rating(raw) == {"bucket": "nice", "desc": "d" * 200}


def case_flags_and_discount_outcome_rows():
    for bucket, want in [(None, True), ("minor_or_unclear", True), ("big", False), ("not_dick_pic", False)]:
        assert wcfi_rate.flags(bucket) is want, bucket
    for outcome, want in [("sent", True), ("already", True), ("owned", True), ("ineligible", True),
                          ("uncertain", True), ("failed", True), ("stale_payload", True),
                          ("dry_run", False), ("unsent", False)]:
        assert wcfi_rate.discount_settled(outcome) is want, outcome


async def _rated(aid: str, fid: int):
    fake, fakes = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_rate.STATE_KEY]["rated_at"] = datetime.utcnow().isoformat()
        f.custom_fields = json.dumps(cf)
    return fake, fakes


async def case_operator_already_replied_before_discount_retry():
    aid, fid = "acc_rate_operator_snapshot", 8191
    fake, _ = await _rated(aid, fid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9999,
                      direction="out", body="I'll take it from here", created_at=datetime.utcnow()))
    await _tick(aid)
    assert len(fake.sent) == 1, fake.sent
    assert (await _st(aid, fid))["done_at"]


async def case_sweep_skips_preview_and_respects_fan_scope():
    aid, first, second = "acc_rate_sweep_scope", 8192, 8193
    await _entered(aid, first)
    await _entered(aid, second)
    await _tick(aid, dry_run=True, only_fan_ids=[first], tuning={"rate_pic": False})
    assert not (await _st(aid, first)).get("done_at")
    async with get_session() as s:
        for fid in (first, second):
            f = await s.get(Fan, (aid, fid))
            cf = json.loads(f.custom_fields)
            cf[wcfi_rate.STATE_KEY]["close_at"] = "2020-01-01T00:00:00"
            f.custom_fields = json.dumps(cf)
    await _tick(aid, dry_run=True, only_fan_ids=[first])
    assert await _listed(aid, first) is None and await _listed(aid, second) is None
    await _tick(aid, only_fan_ids=[first])
    assert await _listed(aid, first) is not None and await _listed(aid, second) is None


async def case_operator_reply_during_the_wait_holds_the_discount():
    aid, fid = "acc_rate24", 8124
    fake, _ = await _rated(aid, fid)
    real = wc.dm_rate.turn

    async def operator_mid_wait(account_id, **kw):
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9999, direction="out",
                          body="hey its me", created_at=datetime.utcnow() + timedelta(seconds=5)))
        return await real(account_id, **kw)
    wc.dm_rate.turn = operator_mid_wait
    try:
        await _tick(aid)
    finally:
        wc.dm_rate.turn = real
    st = await _st(aid, fid)
    assert len(fake.sent) == 1 and not st.get("discount_at") and not st.get("done_at"), (fake.sent, st)
    assert not st.get("discount_sending_at"), st


async def case_bought_during_the_pacing_wait_skips_the_discount():
    aid, fid = "acc_rate13", 8113
    fake, _ = await _rated(aid, fid)
    st = await _st(aid, fid)
    real = wc.dm_rate.turn

    async def pay_mid_wait(account_id, **kw):
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid,
                                                  Message.message_id == int(st["close_msg_id"])).values(is_paid=True))
        return await real(account_id, **kw)
    wc.dm_rate.turn = pay_mid_wait
    try:
        await _tick(aid)
    finally:
        wc.dm_rate.turn = real
    assert len(fake.sent) == 1, fake.sent
    assert (await _st(aid, fid))["done_reason"] == "rated"


async def case_owned_during_the_pacing_wait_skips_the_discount():
    aid, fid = "acc_rate14", 8114
    fake, _ = await _rated(aid, fid)
    real, calls = wc.extras.owners, []

    async def owners(account_id, media, price, fans):
        calls.append(price)
        return {fid} if len(calls) > 1 else set()
    wc.extras.owners = owners
    try:
        await _tick(aid)
    finally:
        wc.extras.owners = real
    assert calls == [600, 600] and len(fake.sent) == 1, (calls, fake.sent)
    assert (await _st(aid, fid))["done_reason"] == "rated"


async def case_close_stamp_and_rate_state_land_together():
    aid, fid = "acc_rate15", 8115
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=77015, direction="out", body="gift",
                      price_cents=1500, media_ids="[501]", created_at=now - timedelta(minutes=2)))
        s.add(Message(account_id=aid, fan_id=fid, message_id=77016, direction="out", body="other gift",
                      price_cents=1500, media_ids="[777]", created_at=now - timedelta(minutes=1)))
    rate = {"close_reason": "info"}
    await wc._CloseStamps(aid, fid, rate).done(now, None, wc._ClosingPPV("gift", [501], 1500))
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    st = fan_state(f, wcfi_rate.STATE_KEY)
    assert f.gather_close_at is not None and st["close_msg_id"] == "77015" and wcfi_rate.active(st), st
    assert st["close_at"] == (now - timedelta(minutes=2)).isoformat()
    t = SimpleNamespace(cfg=SimpleNamespace(rate_on=True, account_id=aid), c=SimpleNamespace(fan_id=fid),
                        f=Fan(account_id=aid, fan_id=fid), close_outcome="already",
                        out=SimpleNamespace(kind=None))
    assert await wcfi_rate.enter(t) and t.out.kind == "rate_wait"
    t.close_outcome = "failed"
    assert not await wcfi_rate.enter(t)


async def case_ask_and_rating_have_their_own_op_keys():
    aid, fid = "acc_rate16", 8116
    fake, _ = await _entered(aid, fid)
    real, anchors = wc.send_ops.automated_sync, []

    def spy(account, kind, target, anchor, send, **kw):
        anchors.append(anchor)
        return real(account, kind, target, anchor, send, **kw)
    wc.send_ops.automated_sync = spy
    try:
        await _say(aid, fid, "hey")
        await _tick(aid)
        await _say(aid, fid, "u there")
        await _tick(aid)
        mid = await _say(aid, fid, "rate it", pic=True)
        await _tick(aid)
    finally:
        wc.send_ops.automated_sync = real
    close_at = (await _st(aid, fid))["close_at"]
    assert anchors[0].startswith(f"wcfi:{fid}:"), anchors
    assert anchors[1] == f"wcfi_rate_ask:{fid}:{close_at}", anchors
    assert anchors[2] == f"wcfi_rate:{fid}:{mid}", anchors
    assert _texts(fake)[-2].count("\n") >= 2, fake.sent


async def case_dry_run_never_graduates_a_pending_discount():
    aid, fid = "acc_rate17", 8117
    fake, _ = await _rated(aid, fid)
    res = await _tick(aid, dry_run=True)
    assert res["replies_sent"] == 1 and len(fake.sent) == 1, (res, fake.sent)
    st = await _st(aid, fid)
    assert not st.get("done_at") and not st.get("discount_at"), st
    assert await _listed(aid, fid) is None


class _Refused(Exception):
    response = SimpleNamespace(status_code=429)


async def case_failed_discount_retries_next_tick():
    aid, fid = "acc_rate18", 8118
    fake, _ = await _rated(aid, fid)
    real, n = fake.send_message, {"fail": 1}

    def flaky(chat_id, text, **kw):
        if kw.get("price") and n["fail"]:
            n["fail"] -= 1
            raise _Refused("slow down")
        return real(chat_id, text, **kw)
    fake.send_message = flaky
    await _tick(aid)
    st = await _st(aid, fid)
    assert len(fake.sent) == 1 and not st.get("done_at"), (fake.sent, st)
    await _tick(aid, tuning={"rate_discount_pct": 20, "rate_discount_caption": "new caption"})
    assert len(fake.sent) == 2 and fake.sent[-1][2].get("price") == 6.0, fake.sent
    assert (await _st(aid, fid))["done_reason"] == "rated"


async def case_rating_retry_reuses_the_photo_verdict():
    aid, fid = "acc_rate_reuse_verdict", 8194
    fake, fakes = await _entered(aid, fid)
    real = fake.send_message

    def flaky(chat_id, text, **kw):
        if text == RATING:
            fake.send_message = real
            raise _Refused("slow down")
        return real(chat_id, text, **kw)

    fake.send_message = flaky
    pic = await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["pending_rating"]["pic_id"] == str(pic)
    await _tick(aid)
    assert _texts(fake).count(RATING) == 1 and len(fakes.downloads) == len(fakes.jev) == 1, fake.sent
    assert (await _st(aid, fid))["pending_rating"] is None


async def case_unreadable_photo_keeps_the_earlier_rating_retry():
    aid, fid = "acc_rate_independent_retries", 8195
    fake, _ = await _entered(aid, fid)
    real_send = fake.send_message

    def refuse_rating(chat_id, text, **kw):
        if text == RATING:
            raise _Refused("slow down")
        return real_send(chat_id, text, **kw)

    fake.send_message = refuse_rating
    first = await _say(aid, fid, "first", pic=True)
    await _tick(aid)
    pending = (await _st(aid, fid))["pending_rating"]
    assert pending["pic_id"] == str(first) and pending["tries"] == 1

    async def unavailable(*_args):
        return []

    wcfi_rate.download_frames = unavailable
    second = await _say(aid, fid, "second", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert st["pending_rating"] == pending, st
    assert st["photo_verdicts"][f"{second}:0:"]["tries"] == 1, st
    assert _texts(fake).count(RATING) == 0


async def case_sweep_runs_before_the_llm_key_gate():
    aid, fid = "acc_rate19", 8119
    fake, _ = await _entered(aid, fid)
    old = (datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=1)).isoformat()
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_rate.STATE_KEY]["close_at"] = old
        f.custom_fields = json.dumps(cf)
        await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fid)
                        .values(created_at=datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=2)))
    real = llm_client.llm_key_available

    async def no_key(*_a, **_k):
        return False
    llm_client.llm_key_available = no_key
    try:
        res = await run_once(aid, KIND, payload=dict(CLOSING))
    finally:
        llm_client.llm_key_available = real
    assert (await _st(aid, fid))["done_reason"] == "graduated", res
    assert (await _listed(aid, fid)) is not None and len(fake.sent) == 1


async def case_full_ai_release_reaches_fans_outside_the_audience():
    aid, fid = "acc_rate20", 8120
    fake, _ = await _entered(aid, fid)
    import audience_include
    from automations import full_ai_owner_io
    real_f, real_c = audience_include.filter_candidates, full_ai_owner_io.claimed_ids

    async def nobody(*_a, **_k):
        return []

    async def claimed(_aid, fan_ids, **_k):
        return {int(x) for x in fan_ids if int(x) == fid}
    audience_include.filter_candidates, full_ai_owner_io.claimed_ids = nobody, claimed
    try:
        await _tick(aid)
    finally:
        audience_include.filter_candidates, full_ai_owner_io.claimed_ids = real_f, real_c
    assert (await _st(aid, fid))["done_reason"] == "full_ai" and len(fake.sent) == 1


async def case_cutoff_close_pushes_nick_and_notes():
    aid, fid = "acc_rate21", 8121
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.real_name, f.hobbies = "Jack", "hiking"
    await _add_msgs(aid, fid, [("in", f"msg {i}") for i in range(10)])
    fake = _use_fake()
    Fakes().install()
    pushed = []
    fake.set_fan_note = lambda user_id, note: pushed.append(("note", note)) or {"success": True}
    fake.set_fan_custom_name = lambda user_id, name: pushed.append(("nick", name)) or {"success": True}
    await _tick(aid)
    assert (await _st(aid, fid))["close_reason"] == "too_long"
    assert [k for k, _ in pushed] == ["nick", "note"] and "hiking" in pushed[1][1], pushed


async def case_ruleless_run_preserves_active_rate_funnel():
    aid, fid = "acc_rate_ruleless", 8210
    fake, _ = await _entered(aid, fid)
    before = await _st(aid, fid)
    await _say(aid, fid, "hey again")
    async with get_session() as s:
        await s.execute(update(AutomationRule).where(AutomationRule.account_id == aid).values(is_enabled=False))
    await _tick(aid)
    assert await _st(aid, fid) == before
    assert await _listed(aid, fid) is None and len(fake.sent) == 1


async def case_missing_photo_keys_park_pending_photo_sends():
    aid, fid = "acc_rate_nokeys", 8211
    fake, fakes = await _entered(aid, fid)

    async def no_keys(_aid):
        return False

    wcfi_rate.keys_ready = no_keys
    await _say(aid, fid, "thanks babe")
    await _tick(aid)
    await _say(aid, fid, "what are u doing")
    await _tick(aid)
    assert _texts(fake)[1:] == [CHAT, ASK], fake.sent
    await _say(aid, fid, "here", pic=True)
    for _ in range(3):
        res = await _tick(aid)
        assert res["newly_skiplisted"] == 0, res
    st = await _st(aid, fid)
    assert len(fake.sent) == 3 and not fakes.downloads and not fakes.jev, fake.sent
    assert not st.get("done_at") and not st.get("pending_rating") and not st.get("seen"), st
    assert await _listed(aid, fid) is None
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert wcfi_rate.FLAG_TAG not in json.loads(f.tags or "[]") and f.automation_paused_until is None
        cf = json.loads(f.custom_fields)
        cf[wcfi_rate.STATE_KEY]["rated_at"] = datetime.utcnow().isoformat(timespec="seconds")
        f.custom_fields = json.dumps(cf)
    await _tick(aid)
    assert len(fake.sent) == 3 and not fakes.jev, fake.sent
    assert not (await _st(aid, fid)).get("done_at")
    fakes.install()
    await _tick(aid)
    assert len(fake.sent) == 4 and fake.sent[-1][2].get("price") == 6.0, fake.sent
    assert (await _st(aid, fid))["done_reason"] == "rated"


def case_subminimum_standard_closing_price_uses_legacy_default():
    ppv = wc._closing_ppv_of({**CLOSING, "closing_ppv_price_cents": 100})
    assert ppv.price_cents == 1000


if __name__ == "__main__":
    _harness.run()
