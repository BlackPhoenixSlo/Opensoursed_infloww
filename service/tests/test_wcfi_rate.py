#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import base64  # noqa: E402
import html  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
from contextlib import nullcontext  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

import inbound_describe  # noqa: E402
import llm_client  # noqa: E402
import send_ops  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import _text_jev, pic_rating, wcfi_decide, wcfi_offers, wcfi_rate, wcfi_settings, wcfi_signals, wcfi_style  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402
from automations._skiplist import (  # noqa: E402
    MANUAL_RESTRICT_REASON, OF_RESTRICTED_REASON, automation_restrict_status, set_of_restricted_skip,
)
from automations._router_jev import GateError  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AutomationRule, Fan, Message, SkipList, VaultItem, VaultSend  # noqa: E402
import automation_executor as ax  # noqa: E402
from of_pacing import SendDispatchExpired  # noqa: E402
from unittest.mock import patch  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from automations import wcfi_personal_ask as wpa  # noqa: E402
from _gc_fixtures import FakeOF, _add_msgs, _enable_welcome, _seed_account, _seed_fan  # noqa: E402
from _wcfi_price_jev import forbids_jev, has_key, price_jev  # noqa: E402

patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()
from fans import _pic_rating, _pic_rating_json  # noqa: E402

KIND = "welcome_chatter_for_info"
CLOSING = {"closing_ppv_text": "a little goodbye gift 😘", "closing_ppv_media_ids": [501, 502],
           "closing_ppv_price_cents": 1500,
           "tuning": {"sell_on": False, "react_first_on": False, "emojis_on": True, "old_fan_warmup": 0}}
ASK_ONLY = {"second_discount_when": "ask"}
READ_PIC = pic_rating.read_pic
RATING = "omg ok wow 😳\nthat's honestly so nice\nlove how thick it looks\n9/10 easy"
CHAT = "hehe what are you up to tonight"
ASK = "send me a pic of ur dick and ill rate it 😈"
PIC_URL = "https://cdn.example/p/full.jpg"


def _jpeg() -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 150, 120)).save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


READ_FIELDS = {"length_band": "unclear", "girth": "thick", "circumcised": "cut", "state": "hard", "balls": "shaved",
               "pubes": "trimmed", "photo_quality": "clear", "stands_out": ["veins"]}
REAL_READ = pic_rating.read_pic
NO_FACE = {"face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a", "expression": "unclear",
           "beard": "unclear", "hair": "unclear"}


class Fakes:
    def __init__(self, bucket: str | None = "big"):
        self.bucket = bucket
        self.read_ok = True
        self.fields = dict(READ_FIELDS)
        self.face: dict[str, str] | None = dict(NO_FACE)
        self.desc = "a close-up of an erect penis, good light"
        self.probs: dict[str, float] | None = None
        self.jev: list[tuple[str, str]] = []
        self.reads: list[str] = []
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
            return self.bucket, self.probs or {self.bucket: 0.9}

        async def read(_aid, image, *, fan_id, words, purpose=inbound_describe.PURPOSE):
            assert image.startswith("data:image/"), image[:30]
            self.reads.append(words)
            if not self.read_ok:
                return None
            desc = self.desc
            return pic_rating.read_of(desc, dict(self.fields), pic_rating.READ_MODEL,
                                      raw={"description": desc, **self.fields}, face=self.face)

        async def frames(_client, urls):
            self.downloads.append(list(urls))
            return [_jpeg()]

        async def chat(**kw):
            if kw.get("purpose") == wcfi_caption.CHAT_PURPOSE:
                return SimpleNamespace(content="", call_id=1)
            self.llm.append(kw)
            system = kw["messages"][0]["content"]
            return SimpleNamespace(content=RATING if "rate it" in system else CHAT, call_id=1)
        pic_rating.keys_ready, pic_rating.classify, pic_rating.download_frames = keys, classify, frames
        pic_rating.read_pic = read
        llm_client.chat = chat
        _text_jev._ask, _text_jev._has_key = forbids_jev, has_key
        return self


def _plain(s: str) -> str:
    return html.unescape(_strip_html(s))


class NowOF(FakeOF):
    """Records sends as plain text in `sent`; `raw` keeps the OF html."""

    def send_message(self, chat_id, text, **kw) -> dict:
        self.raw = [*getattr(self, "raw", []), text]
        return {**super().send_message(chat_id, _plain(text), **kw),
                "createdAt": datetime.utcnow().isoformat() + "+00:00"}


def _use_fake() -> NowOF:
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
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
        f.hobbies, f.occupation, f.likes_boobs, f.recent_events = "reading", "engineer", True, '["a trip"]'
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
        return fan_state(await s.get(Fan, (aid, fid)), pic_rating.STATE_KEY)


async def _listed(aid: str, fid: int) -> SkipList | None:
    async with get_session() as s:
        return await s.get(SkipList, (aid, fid))


async def _tick(aid: str, *, crash: bool = False, jev=price_jev, **extra) -> dict:
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid,
                                          Fan.automation_paused_until < datetime.utcnow() + timedelta(days=1))
                        .values(automation_paused_until=None))
    with nullcontext() if jev is None else patch.object(wcfi_signals, "_ask", jev):
        res = await run_once(aid, KIND, payload={**CLOSING, **extra,
                                                 "tuning": {**CLOSING["tuning"], **extra.get("tuning", {})}})
    assert (res["status"] != "ok" or res.get("errors")) if crash else res["status"] == "ok", res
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


def case_raw_read_is_projected_bounded_and_finite():
    blob = ('{"description": "%s", "girth": "thick", "stands_out": %s, "upside_down": NaN, "extra": "x", '
            '"nested": {"a": 1}}') % ("d" * 5000, json.dumps(["veiny"] * 50))
    raw = pic_rating.raw_view(pic_rating._json_obj(blob))
    assert set(raw) == {"description", "girth", "stands_out", "upside_down"}, raw
    assert len(raw["description"]) == pic_rating.RAW_STR and len(raw["stands_out"]) == pic_rating.RAW_LIST, raw
    assert raw["upside_down"] is None
    extra = pic_rating.record_extra({"big": float("nan"), "nice": 0.4}, {**raw, "junk": [1] * 999})
    assert "junk" not in extra["read"] and extra["probs"]["big"] is None and extra["probs"]["nice"] == 0.4, extra
    json.dumps(extra, allow_nan=False)
    assert pic_rating.raw_view("nope") is None and pic_rating.raw_view({"junk": 1}) is None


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


REASK = wcfi_settings.RATE_REASK_LINE
NOPIC = wcfi_style.caption(wcfi_settings.RATE_DISCOUNT_HEADLINE, wcfi_settings.RATE_NOPIC_CAPTION, 60, False)


async def _age(aid: str, fid: int, minutes: int = 180) -> None:
    gap = timedelta(minutes=minutes)
    async with get_session() as s:
        for m in (await s.execute(select(Message).where(Message.account_id == aid, Message.fan_id == fid))).scalars():
            m.created_at -= gap
        f = await s.get(Fan, (aid, fid))
        st = fan_state(f, pic_rating.STATE_KEY)
        for k in ("close_at", "rate_asked_at", "pic_reask_at"):
            if at := pic_rating.parse_iso(st.get(k)):
                st[k] = (at - gap).isoformat()
        put_fan_state(f, pic_rating.STATE_KEY, st)


async def case_chat_then_two_asks_then_no_pic_discount():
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
    await _tick(aid)
    assert _texts(fake)[-1] == REASK, fake.sent
    st = await _st(aid, fid)
    assert st["pic_asks"] == 2 and st["pic_reask_at"] and not st.get("reask_at"), st
    await _say(aid, fid, "lol")
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and _texts(fake).count(REASK) == 1, fake.sent
    await _say(aid, fid, "still no")
    res = await _tick(aid)
    disc = fake.sent[-1]
    assert disc[1] == NOPIC and disc[2].get("media_files") == [501, 502] and disc[2].get("price") == 6.0, fake.sent
    assert res["newly_skiplisted"] == 1, res
    st = await _st(aid, fid)
    assert st["done_reason"] == "rated_nopic" and st["discount_at"] and not st.get("rated_at"), st
    await _say(aid, fid, "ok")
    n = len(fake.sent)
    await _tick(aid, tuning=ASK_ONLY)
    assert len(fake.sent) == n and all(t != NOPIC for t in _texts(fake)[:-1]), fake.sent
    assert fakes.jev == []


async def case_nopic_asks_zero_keeps_graduating():
    aid, fid = "acc_rate3z", 8113
    off = {"tuning": {"rate_nopic_asks": 0}}
    fake, fakes = await _entered(aid, fid)
    for body in ("thanks babe", "what are u doing"):
        await _say(aid, fid, body)
        await _tick(aid, **off)
    assert _texts(fake)[-1] == ASK, fake.sent
    await _say(aid, fid, "haha no")
    await _tick(aid, **off)
    await _say(aid, fid, "nah")
    n = len(fake.sent)
    res = await _tick(aid, **off)
    assert len(fake.sent) == n and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _listed(aid, fid)).reason == "info"
    assert (await _st(aid, fid))["done_reason"] == "graduated"
    await _age(aid, fid)
    await _tick(aid, **off)
    assert len(fake.sent) == n, fake.sent


async def case_silent_fan_gets_ask_reask_then_no_pic_discount():
    aid, fid = "acc_rate_quiet", 8114
    fake, _ = await _entered(aid, fid)
    n = len(fake.sent)
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent
    await _age(aid, fid)
    await _tick(aid)
    assert _texts(fake)[n:] == [ASK], fake.sent
    await _tick(aid)
    assert _texts(fake)[n:] == [ASK], fake.sent
    await _age(aid, fid)
    await _tick(aid)
    assert _texts(fake)[n:] == [ASK, REASK], fake.sent
    await _age(aid, fid)
    res = await _tick(aid)
    assert _texts(fake)[n:] == [ASK, REASK, NOPIC] and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _st(aid, fid))["done_reason"] == "rated_nopic"
    await _age(aid, fid)
    await _tick(aid)
    assert len(fake.sent) == n + 3, fake.sent


async def case_silent_after_an_operator_message_stays_quiet():
    aid, fid = "acc_rate_quiet_op", 8115
    fake, _ = await _entered(aid, fid)
    await _age(aid, fid)
    await _tick(aid)
    assert _texts(fake)[-1] == ASK, fake.sent
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 99, direction="out",
                      body="hey its me", created_at=datetime.utcnow()))
    await _age(aid, fid)
    n = len(fake.sent)
    await _tick(aid)
    assert len(fake.sent) == n, fake.sent
    await _say(aid, fid, "hi")
    await _say(aid, fid, "u there")
    for body in ("hmm", "ok"):
        await _tick(aid)
        await _say(aid, fid, body)
    await _tick(aid)
    assert REASK not in _texts(fake) and NOPIC not in _texts(fake), fake.sent


async def case_pic_after_the_reask_rates_with_the_normal_discount():
    aid, fid = "acc_rate_reask_pic", 8116
    fake, _ = await _entered(aid, fid)
    await _age(aid, fid)
    await _tick(aid)
    await _age(aid, fid)
    await _tick(aid)
    assert _texts(fake)[-2:] == [ASK, REASK], fake.sent
    await _say(aid, fid, "fine", pic=True)
    res = await _tick(aid)
    assert res["newly_skiplisted"] == 1, res
    assert fake.sent[-1][1] == "60% OFF 😈\nok u get it cause i like ur dick", fake.sent
    st = await _st(aid, fid)
    assert st["done_reason"] == "rated" and st["rated_at"], st


async def case_minor_never_gets_the_no_pic_discount():
    aid, fid = "acc_rate_quiet_minor", 8117
    fake, _ = await _entered(aid, fid)
    await _age(aid, fid)
    await _tick(aid)
    await _say(aid, fid, "im 16 lol")
    await _tick(aid)
    await _age(aid, fid)
    await _tick(aid)
    await _age(aid, fid)
    await _tick(aid)
    assert NOPIC not in _texts(fake) and not any(m[2].get("price") for m in fake.sent[1:]), fake.sent
    async with get_session() as s:
        assert pic_rating.flagged(await s.get(Fan, (aid, fid)))


async def case_a_coder_gets_the_ask_at_his_mac_and_the_switch_off_keeps_the_plain_line():
    for aid, fid, tuning, want in (
            ("acc_rate_pa1", 8301, {}, "show me that dick in front of ur mac with a claude session open and ill "
                                       "rate it 😈"),
            ("acc_rate_pa2", 8302, {"personal_ask_on": False}, ASK)):
        fake, _ = await _entered(aid, fid)
        async with get_session() as s:
            (await s.get(Fan, (aid, fid))).occupation = "software engineer"
        _text_jev._cache[_text_jev._key(wpa.SCENE, wpa.SCENE_Q, wpa._BARS, "software engineer")] = {
            k: float(k == "coder") for k in wpa.SCENE_Q["criteria"]}
        for words in ("thanks babe", "what are u doing"):
            await _say(aid, fid, words)
            await _tick(aid, tuning=tuning)
        assert _texts(fake)[-1] == want, fake.sent


async def case_under_18_said_during_the_scene_wait_stops_the_ask():
    aid, fid = "acc_rate_pa_minor", 8303
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).occupation = "school teacher"
    asked = []

    async def scene_ask(account_id, k, qid, q, field, text):
        if qid != wpa.SCENE:
            return await forbids_jev(account_id, k, qid, q, field, text)
        asked.append(text)
        await _say(aid, fid, "im 16 btw")
        _text_jev._cache[k] = {c: float(c == "none") for c in q["criteria"]}
    with patch.object(_text_jev, "_ask", scene_ask):
        for words in ("thanks babe", "what are u doing"):
            await _say(aid, fid, words)
            await _tick(aid)
    assert asked[:1] == ["school teacher"] and ASK not in _texts(fake), (asked, fake.sent)
    assert not any("rate it" in x for x in _texts(fake)), fake.sent
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_pic_before_ask_rates_then_discount_ppv():
    aid, fid = "acc_rate4", 8104
    fake, fakes = await _entered(aid, fid)
    mid = await _say(aid, fid, "here u go", pic=True)
    res = await _tick(aid)
    assert res["newly_skiplisted"] == 1, res
    rating, disc = fake.sent[-2], fake.sent[-1]
    assert rating[1].count("\n") >= 2 and "9/10" in rating[1], rating
    assert disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", disc
    assert disc[2].get("media_files") == [501, 502] and disc[2].get("price") == 6.0, disc
    assert fakes.downloads == [[PIC_URL]] and fakes.jev[0][1] == "here u go", fakes.jev
    st = await _st(aid, fid)
    assert st["rating"]["bucket"] == "big" and "penis" in st["rating"]["desc"], st
    assert st["rating"]["score"] == 9 and st["rating"]["fields"] == READ_FIELDS, st["rating"]
    assert st["rating"]["probs"] == {b: 0.9 if b == "big" else None for b in pic_rating.BUCKETS}, st["rating"]
    assert st["rating"]["read"] == READ_FIELDS, st["rating"]
    assert st["discount_at"] and st["done_reason"] == "rated", st
    writer = [c["messages"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]][0]
    assert "rate it 9/10" in writer[0]["content"], writer[0]["content"]
    assert "DETAILS: thick, cut, hard, shaved balls, trimmed pubes, veiny\n" in writer[1]["content"], writer[1]
    async with get_session() as s:
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None, "rate read leaked into history"
        f = await s.get(Fan, (aid, fid))
        assert "rate" not in (f.notes or "") and "penis" not in (f.notes or "") and "thick" not in (f.notes or "")
    got = _pic_rating(f.custom_fields)
    assert got["bucket"] == "big" and got["score"] == 9 and got["fields"]["stands_out"] == ["veins"], got
    n = len(fake.sent)
    await _say(aid, fid, "thanks")
    await _tick(aid, tuning=ASK_ONLY)
    assert len(fake.sent) == n, fake.sent[n:]


BIG = '<span class="m-editor-fs__l m-editor-fc__blue-1"><strong>'


async def case_live_rating_and_caption_go_out_as_of_rich_html():
    aid, fid = "acc_rich1", 8301
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    rating, caption = fake.raw[-2], fake.raw[-1]
    assert rating == wcfi_style.rating_html(RATING) and f"{BIG}9/10</strong></span>" in rating, rating
    assert caption == f"<p>{BIG}60% OFF 😈</strong></span><br />ok u get it cause i like ur dick</p>", caption


async def case_live_rich_off_sends_plain_rating_and_caption():
    aid, fid = "acc_rich2", 8302
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid, tuning={"rich_rate_on": False})
    assert fake.raw[-2:] == [RATING, "60% OFF 😈\nok u get it cause i like ur dick"], fake.raw[-2:]


class _NotOF:
    def __init__(self, aid):
        self.aid = aid

    def __getattr__(self, name):
        return getattr(wc_platforms, name)

    def for_account(self, aid):
        return wc_platforms.FANSLY if aid == self.aid else wc_platforms.for_account(aid)


wc_platforms = wc.platforms


async def case_live_non_of_platform_sends_plain():
    aid, fid = "acc_rich3", 8303
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    wc.platforms = _NotOF(aid)
    try:
        await _tick(aid)
    finally:
        wc.platforms = wc_platforms
    assert fake.raw[-2:] == [RATING, "60% OFF 😈\nok u get it cause i like ur dick"], fake.raw[-2:]


async def case_live_custom_pct_caption_has_no_headline():
    aid, fid = "acc_rich4", 8304
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid, tuning={"rate_discount_caption": "ok take {pct}% off cause i like it"})
    assert fake.raw[-1] == "ok take 60% off cause i like it", fake.raw[-1]


async def case_live_caption_emoji_deduped_after_rating_ending_in_it():
    aid, fid = "acc_rich5", 8305
    fake, fakes = await _entered(aid, fid)
    real_chat = llm_client.chat

    async def chat(**kw):
        res = await real_chat(**kw)
        return SimpleNamespace(content=res.content + " 😈", call_id=1) if res.content == RATING else res
    llm_client.chat = chat
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    assert fake.raw[-2].endswith(" easy 😈</p>"), fake.raw[-2]
    assert "😈" not in fake.raw[-1] and f"{BIG}60% OFF" in fake.raw[-1], fake.raw[-1]


OLD_RATING = {"bucket": "nice", "score": 8.5, "desc": "an older pic, soft", "at": "2026-01-01T00:00:00",
              "fields": {**READ_FIELDS, "state": "soft", "girth": "average", "stands_out": ["none"]}}


async def _entered_rated_before(aid: str, fid: int):
    await _graduate_fan(aid, fid)
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps(
            {pic_rating.STATE_KEY: {"rating": OLD_RATING, "done_at": "2026-01-02T00:00:00"}})
    fake = _use_fake()
    fakes = Fakes().install()
    res = await _tick(aid)
    assert res["closing_ppvs_sent"] == 1, res
    st = await _st(aid, fid)
    assert st["rating"] == OLD_RATING and not st.get("done_at") and st["close_at"], st
    return fake, fakes


async def _entered_rated_by_the_opener(aid: str, fid: int, **prev):
    await _graduate_fan(aid, fid)
    opener = {"arm": "bot", "trigger": "arm", "rated_at": "2026-01-02T00:00:00", "discount_due": True}
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps(
            {pic_rating.STATE_KEY: {"rating": OLD_RATING, **prev}, wcfi_decide.OPENER_KEY: opener})
    fake = _use_fake()
    fakes = Fakes().install()
    assert (await _tick(aid))["closing_ppvs_sent"] == 1
    return fake, fakes


async def case_rated_by_the_opener_before_the_close_gets_the_first_discount():
    aid, fid = "acc_rate30b", 8160
    fake, _ = await _entered_rated_by_the_opener(aid, fid)
    await _tick(aid)
    assert len(_ppvs(fake)) == 2 and ASK not in _texts(fake), fake.sent
    st = await _st(aid, fid)
    assert st["discount_at"] and st["done_reason"] == "rated", st


async def case_an_opener_rating_from_an_earlier_funnel_earns_no_discount_in_the_next():
    aid, fid = "acc_rate30d", 8162
    fake, _ = await _entered_rated_by_the_opener(aid, fid, done_at="2026-01-03T00:00:00")
    for words in ("thanks babe", "what are u doing", "lol"):
        await _say(aid, fid, words)
        await _tick(aid)
    assert len(_ppvs(fake)) == 1, fake.sent
    st = await _st(aid, fid)
    assert st["done_reason"] == "graduated" and not st.get("discount_at"), st


async def case_rated_by_the_opener_then_a_new_pic_is_rerated_and_gets_the_first_discount():
    aid, fid = "acc_rate30c", 8161
    fake, _ = await _entered_rated_by_the_opener(aid, fid)
    await _say(aid, fid, "rate this one", pic=True)
    await _tick(aid)
    assert _texts(fake).count(RATING) == 1 and len(_ppvs(fake)) == 2, fake.sent
    st = await _st(aid, fid)
    assert st["discount_at"] and st["done_reason"] == "rated", st


async def case_rated_before_never_asks_again():
    aid, fid = "acc_rate30", 8130
    fake, fakes = await _entered_rated_before(aid, fid)
    for words in ("thanks babe", "what are u doing", "lol"):
        await _say(aid, fid, words)
        await _tick(aid)
    assert ASK not in _texts(fake) and fakes.jev == [], fake.sent
    assert (await _st(aid, fid))["done_reason"] == "graduated"


async def case_new_pic_after_a_rating_is_rerated_against_the_last_with_no_second_discount():
    aid, fid = "acc_rate31", 8131
    fake, fakes = await _entered_rated_before(aid, fid)
    await _say(aid, fid, "rate this one", pic=True)
    res = await _tick(aid)
    assert _texts(fake)[-1] == RATING and len(fake.sent) == 2, fake.sent
    assert res["newly_skiplisted"] == 1, res
    user = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]][0]
    assert user.startswith("He already got your rating for an earlier dick pic"), user
    assert "LAST PIC (you gave it 8.5/10): an older pic, soft\n" in user, user
    assert ("DIFFERENT THIS TIME: looks thicker, hard this time (last one soft), veiny in this one\n"
            in user), user
    assert 'ooo u want another rate' in user and "never claim a difference" in user, user
    st = await _st(aid, fid)
    assert st["rating"]["bucket"] == "big" and st["history"] == [OLD_RATING], st
    assert st["done_reason"] == "rated" and not st.get("discount_at"), st


def case_changes_rows():
    base = dict(READ_FIELDS)
    rows = [
        (base, base, []),
        (base, {**base, "length_band": "7-8in"}, []),
        ({**base, "length_band": "5-6in"}, {**base, "length_band": "7-8in"}, ["looks longer"]),
        (base, {**base, "girth": "average"}, ["looks thinner"]),
        (base, {**base, "photo_quality": "poor"}, ["a less clear photo"]),
        ({**base, "photo_quality": "poor"}, base, ["a clearer photo"]),
        (base, {**base, "balls": "hairy"}, ["hairy balls this time (last one shaved balls)"]),
        (base, {**base, "balls": "not_visible"}, []),
        (base, {**base, "stands_out": ["veins", "tattoo"]}, ["a tattoo in this one"]),
        ({**base, "stands_out": []}, {**base, "stands_out": ["tattoo"]}, []),
        (None, base, []),
        ({"girth": "huge!"}, base, []),
    ]
    for prev, new, want in rows:
        assert pic_rating.changes(prev, new) == want, (prev, new, pic_rating.changes(prev, new))


def case_ratings_merge_both_lanes_newest_first_and_cap_history():
    recs = [{"bucket": "big", "score": 9, "desc": str(i), "fields": {}, "at": f"2026-01-0{i}T00:00:00"}
            for i in range(1, 6)]
    f = Fan(account_id="x", fan_id=1, custom_fields=json.dumps({
        pic_rating.STATE_KEY: {"rating": recs[2], "history": [recs[0]]},
        wcfi_decide.OPENER_KEY: {"rating": recs[1], "history": [recs[0], {"bucket": "not_dick_pic"}]}}))
    assert [r["desc"] for r in pic_rating.ratings_of(f)] == ["3", "2", "1"]
    assert pic_rating.last_rating(f)["desc"] == "3" and pic_rating.last_rating(Fan()) is None
    patches = pic_rating.rating_patch(f, recs[4])
    patch = patches[pic_rating.STATE_KEY]
    assert patch["rating"] == recs[4] and [r["desc"] for r in patch["history"]] == ["3", "2", "1"]
    assert patches[wcfi_decide.OPENER_KEY] == {"rating": None, "history": None}, patches
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: {**patch, "history": [recs[3], *patch["history"]]}})
    again = pic_rating.rating_patch(f, recs[4])
    assert [r["desc"] for r in again[pic_rating.STATE_KEY]["history"]] == ["4", "3", "2"]
    assert wcfi_decide.OPENER_KEY not in again, again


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
    assert disc[1] == "60% OFF 😈\nok u get it cause i like ur dick", disc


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
    assert disc[2].get("price") == 3.0 and disc[1] == "40% OFF 😈\nok u get it cause i like ur dick", disc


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
        cf[pic_rating.STATE_KEY]["close_at"] = old
        f.custom_fields = json.dumps(cf)
        await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fid)
                        .values(created_at=datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=2)))
    res = await _tick(aid)
    assert len(fake.sent) == 1 and res["newly_skiplisted"] == 1, (fake.sent, res)
    assert (await _listed(aid, fid)) is not None


async def case_rate_chat_replies_to_a_text_only_time():
    aid, fid = "acc_rate_chat_time", 8256
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "see u at 16:00")
    await _tick(aid)
    assert len(fake.sent) > 1 and not fakes.jev, fake.sent
    assert await _listed(aid, fid) is None


async def case_under_18_words_pause_flag_and_store_nothing():
    aid, fid = "acc_rate7", 8107
    fake, fakes = await _entered(aid, fid)
    mid = await _say(aid, fid, "im 16 rate me", pic=True)
    res = await _tick(aid)
    assert len(fake.sent) == 1 and fakes.reads == [] and fakes.jev == [], (fake.sent, fakes.jev)
    assert res["newly_skiplisted"] == 1, res
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert f.automation_paused_until and f.automation_paused_until > datetime.utcnow() + timedelta(days=20)
        assert pic_rating.FLAG_TAG in json.loads(f.tags or "[]"), f.tags
        assert (await s.get(Message, (aid, fid, mid))).image_desc is None
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and "rating" not in st, st


async def _rewind_verdicts(aid: str, fid: int) -> None:
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        for v in cf[pic_rating.STATE_KEY].get("photo_verdicts", {}).values():
            if isinstance(v, dict):
                v["screened_at"] = "2020-01-01T00:00:00"
        f.custom_fields = json.dumps(cf)


async def case_jev_down_with_a_penis_in_the_read_rates_the_fallback_bucket():
    aid, fid = "acc_rate8", 8108
    fake, fakes = await _entered(aid, fid)
    fakes.bucket = None
    await _say(aid, fid, "look", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert _texts(fake)[1] == RATING and st["rating"]["bucket"] == pic_rating.FALLBACK, (fake.sent, st)


async def case_model_down_retries_then_counts_the_pic_seen():
    for aid, fid, down in (("acc_rate12", 8112, "read"), ("acc_rate12b", 8212, "jev")):
        fake, fakes = await _entered(aid, fid)
        if down == "read":
            fakes.read_ok = False
        else:
            fakes.bucket, fakes.fields = None, pic_rating.blank_fields()
        mid = await _say(aid, fid, "look", pic=True)
        for n in range(1, wcfi_rate._PIC_TRIES):
            await _tick(aid)
            await _tick(aid)
            st = await _st(aid, fid)
            assert len(fake.sent) == 1 and len(fakes.reads) == n, (down, fake.sent, fakes.reads)
            assert st["photo_verdicts"][f"{mid}:0:"]["tries"] == n and not st.get("seen"), (down, st)
            await _rewind_verdicts(aid, fid)
        await _tick(aid)
        st = await _st(aid, fid)
        assert _texts(fake)[-1] == CHAT and st["seen"] == [str(mid)] and "rating" not in st, (down, fake.sent, st)
        assert not st.get("done_at"), (down, st)
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            long = f.automation_paused_until and f.automation_paused_until > datetime.utcnow() + timedelta(days=1)
            assert not long and pic_rating.FLAG_TAG not in (f.tags or ""), (down, f.automation_paused_until, f.tags)


async def case_unclear_asks_once_for_a_clearer_pic_and_only_a_newer_one_counts():
    aid, fid = "acc_rate25", 8125
    fake, fakes = await _entered(aid, fid)
    fakes.bucket, fakes.fields = "unclear", pic_rating.blank_fields()
    await _say(aid, fid, "first", pic=True)
    late = await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == wcfi_settings.RATE_UNCLEAR_LINE and len(fakes.jev) == 2, fake.sent
    st = await _st(aid, fid)
    assert st["reask_at"] and st["seen"] == [str(late)] and "rating" not in st, st
    await _say(aid, fid, "ok one sec")
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and len(fakes.jev) == 2, (fake.sent, fakes.jev)
    fakes.bucket = "unclear"
    await _say(aid, fid, "better?", pic=True)
    await _tick(aid)
    assert _texts(fake)[-1] == CHAT and _texts(fake).count(wcfi_settings.RATE_UNCLEAR_LINE) == 1, fake.sent
    assert _texts(fake).count(ASK) == 0, fake.sent
    fakes.bucket = "big"
    await _say(aid, fid, "now?", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["rating"]["bucket"] == "big" and len(fakes.jev) == 4, fakes.jev


PAINTING = {"unclear": 0.61, "not_dick_pic": 0.2, "cute": 0.08, "nice": 0.05}
MEASURED = {"not_dick_pic": 0.57, "unclear": 0.27, "nice": 0.05, "cute": 0.07}


async def case_unclear_top_but_the_read_saw_a_penis_rates_the_likeliest_flattering_bucket():
    aid, fid = "acc_rate35", 8155
    fake, fakes = await _entered(aid, fid)
    fakes.bucket, fakes.probs = "unclear", PAINTING
    fakes.fields = {**pic_rating.blank_fields(), "state": "soft", "pubes": "natural"}
    await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert wcfi_settings.RATE_UNCLEAR_LINE not in _texts(fake) and not st.get("reask_at"), (fake.sent, st)
    assert st["rating"]["bucket"] == "cute" and st["rating"]["score"] == 8, st


async def case_unclear_top_and_no_penis_in_the_read_still_asks_for_a_clearer_pic():
    aid, fid = "acc_rate36", 8156
    fake, fakes = await _entered(aid, fid)
    fakes.bucket, fakes.probs, fakes.fields = "unclear", PAINTING, pic_rating.blank_fields()
    await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert _texts(fake)[-1] == wcfi_settings.RATE_UNCLEAR_LINE and st["reask_at"] and "rating" not in st, st


def case_settle_rows():
    seen = {**pic_rating.blank_fields(), "state": "soft"}
    for bucket, probs, fields, want in [
            ("unclear", PAINTING, seen, "cute"),
            ("unclear", PAINTING, {**pic_rating.blank_fields(), "circumcised": "uncut"}, "cute"),
            ("unclear", PAINTING, {**pic_rating.blank_fields(), "length_band": "6-7in"}, "cute"),
            ("unclear", {"unclear": 0.5, "big": 0.3, "huge": 0.2}, seen, "big"),
            ("unclear", PAINTING, {**pic_rating.blank_fields(), "pubes": "natural", "girth": "thick"}, "unclear"),
            ("unclear", PAINTING, None, "unclear"),
            ("unclear", {"unclear": 0.9}, seen, pic_rating.FALLBACK),
            ("unclear", None, seen, pic_rating.FALLBACK),
            ("unclear", {}, None, "unclear"),
            ("not_dick_pic", PAINTING, seen, "cute"),
            ("not_dick_pic", MEASURED, seen, "cute"),
            ("not_dick_pic", {"not_dick_pic": 0.97}, seen, pic_rating.FALLBACK),
            ("not_dick_pic", MEASURED, pic_rating.blank_fields(), "not_dick_pic"),
            ("other_person", MEASURED, seen, "other_person"),
            ("other_person", PAINTING, seen, "other_person"),
            ("nice", PAINTING, seen, "nice")]:
        assert pic_rating.settle(bucket, probs, fields) == want, (bucket, probs, fields)


async def case_dry_run_under_18_writes_nothing():
    aid, fid = "acc_rate26", 8126
    fake, _ = await _entered(aid, fid)
    await _say(aid, fid, "17 yo here", pic=True)
    await _tick(aid, dry_run=True)
    st = await _st(aid, fid)
    assert len(fake.sent) == 1 and not st.get("done_at") and not st.get("seen"), st
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        long = f.automation_paused_until and f.automation_paused_until > datetime.utcnow() + timedelta(days=1)
        assert not long and pic_rating.FLAG_TAG not in (f.tags or ""), (f.automation_paused_until, f.tags)
    assert await _listed(aid, fid) is None


async def case_dry_run_holds_only_the_discount_steps_without_unseen_logs():
    aid, fid = "acc_rate_dry_hold", 8127
    await _entered(aid, fid)
    await _say(aid, fid, "lol ok")
    holds, decide = [], wcfi_decide.decide

    def spy(snap):
        holds.append(snap.rate and snap.rate.hold)
        return decide(snap)
    with patch.object(wcfi_signals.log, "info") as info, patch.object(wcfi_decide, "decide", spy):
        await _tick(aid, dry_run=True)
    assert holds == [wcfi_decide.DISCOUNT_STEPS], holds
    assert not any("unseen" in c.args[0] for c in info.call_args_list), info.call_args_list


async def case_read_pic_uses_235b_and_falls_back_to_the_describe():
    calls: list[str] = []
    replies = {"good": '```json\n{"description": "a hard cut dick", "girth": "Thick", "state": "hard", '
                       '"circumcised": "maybe", "stands_out": ["veins", "glitter"], "length_band": "6-7in", '
                       '"face_visible": "Yes", "looks_adult": "maybe", "beard": "stubble"}\n```'}

    async def chat(**kw):
        calls.append(kw["model"])
        mode = replies.get("mode")
        if mode == "down":
            raise llm_client.LLMError("235B down")
        return SimpleNamespace(content="I can't help with that." if mode == "refuse" else
                               "just a plain sentence" if mode == "prose" else
                               "I can't help with that. " + "Sorry. " * 100 if mode == "long_refusal" else
                               '{"description": "incomplete"' if mode == "malformed" else
                               '{"state": "hard", "circumcised": "cut"}' if mode == "nodesc" else replies["good"],
                               call_id=1)

    async def describe(_aid, images, *, fan_id, his_words, purpose):
        calls.append("describe")
        return "a 30B read", "qwen3-vl-30b"
    llm_client.chat, inbound_describe.describe_images = chat, describe
    got = await REAL_READ("acc_x", _jpeg(), fan_id=1, words="rate it")
    assert calls == [pic_rating.READ_MODEL] and got.desc == "a hard cut dick", (calls, got)
    assert got.fields == {"length_band": "6-7in", "girth": "thick", "circumcised": "unclear", "state": "hard",
                          "balls": "unclear", "pubes": "unclear", "photo_quality": "unclear",
                          "stands_out": ["veins"]}, got.fields
    assert got.face == {"face_visible": "yes", "face_and_dick_same_photo": "unclear", "looks_adult": "unclear",
                        "expression": "unclear", "beard": "stubble", "hair": "unclear"}, got.face
    assert not set(got.raw) & set(pic_rating.FACE_FIELDS) and not pic_rating.minor_read(got), got.raw
    prompt = pic_rating.READ_PROMPT
    assert "never mention visible text, what a tattoo shows, skin colour, ethnicity" in prompt, prompt
    for mode in ("down", "refuse", "prose", "long_refusal", "malformed", "nodesc"):
        replies["mode"], calls[:] = mode, []
        got = await REAL_READ("acc_x", _jpeg(), fan_id=1, words="")
        assert got.desc == "a 30B read" and got.fields == pic_rating.blank_fields() and got.face is None, (mode, got)
        tried = [pic_rating.READ_MODEL, pic_rating.READ_FALLBACK_MODEL] if mode == "down" else [pic_rating.READ_MODEL]
        assert calls == [*tried, "describe"], (mode, calls)


async def case_a_slow_235b_read_is_cut_and_the_30b_reads_the_same_prompt():
    calls: list[dict] = []
    good = {"description": "a hard cut dick", "state": "hard", "circumcised": "cut", "upside_down": False,
            "face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a"}

    async def chat(**kw):
        calls.append(kw)
        if kw["model"] == pic_rating.READ_MODEL:
            raise llm_client.LLMHTTPError("deepinfra request error: ReadTimeout: ")
        return SimpleNamespace(content=json.dumps(good), call_id=1)

    async def describe(*_a, **_k):
        raise AssertionError("fell back to the prose describe")
    llm_client.chat, inbound_describe.describe_images = chat, describe
    got = await REAL_READ("acc_x", _jpeg(), fan_id=1, words="rate it")
    assert [c["model"] for c in calls] == [pic_rating.READ_MODEL, pic_rating.READ_FALLBACK_MODEL], calls
    assert all(c["timeout_s"] == pic_rating.READ_TIMEOUT_S == 30 and c["max_attempts"] == 1 for c in calls), calls
    assert calls[0]["messages"] == calls[1]["messages"], calls
    assert calls[0]["messages"][0]["content"][0]["text"].startswith(pic_rating.READ_PROMPT), calls
    assert got.model == pic_rating.READ_FALLBACK_MODEL and got.fields["state"] == "hard", got
    assert got.face["looks_adult"] == "n/a", got.face


def _upside_down_jpeg() -> str:
    from PIL import Image
    im = Image.new("RGB", (64, 64), (255, 255, 255))
    im.paste((0, 0, 0), (0, 0, 64, 32))
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _turned(image: bytes) -> bool:
    from PIL import Image
    with Image.open(io.BytesIO(image)) as im:
        return im.convert("L").getpixel((32, 8)) > 128


AGE = {"face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a"}
SOFT = {"description": "a close-up dick pic, soft penis held in hand, face in background", "state": "soft",
        "upside_down": False, **AGE}
FACE = {"description": "a face selfie, not a dick pic", "upside_down": False, **AGE, "face_visible": "yes",
        "looks_adult": "yes"}


class Reads:
    def __init__(self, as_sent: dict, turned: dict | Exception, top: str = "not_dick_pic"):
        self.replies = {False: as_sent, True: turned}
        self.top = top
        self.calls: list[bool] = []
        self.jev: list[tuple[bool, str]] = []

    def install(self) -> "Reads":
        prev = llm_client.chat

        async def chat(**kw):
            if kw.get("model") != pic_rating.READ_MODEL:
                return await prev(**kw)
            turned = _turned(pic_rating.image_bytes(kw["messages"][0]["content"][1]["image_url"]["url"]))
            self.calls.append(turned)
            if isinstance(reply := self.replies[turned], Exception):
                raise reply
            return SimpleNamespace(content=json.dumps(reply), call_id=1)

        async def classify(_aid, image, desc, words):
            self.jev.append((_turned(image), desc))
            return self.top, MEASURED

        async def frames(_client, urls):
            return [_upside_down_jpeg()]
        llm_client.chat, pic_rating.classify, pic_rating.read_pic = chat, classify, REAL_READ
        pic_rating.download_frames = frames
        return self


async def case_an_upside_down_read_is_redone_on_the_turned_pic_and_jev_sees_the_turned_pic():
    r = Reads({**SOFT, "description": "a blurry upside-down pic", "state": "semi", "upside_down": True},
              {**SOFT, "state": "hard"}).install()
    j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    assert r.calls == [False, True] and j.read.flipped and j.read.fields["state"] == "hard", (r.calls, j)
    assert j.read.raw == {k: v for k, v in SOFT.items() if k not in AGE} | {"state": "hard"}, j.read.raw
    assert r.jev == [(True, SOFT["description"])] and j.bucket == "cute", (r.jev, j)


async def case_a_read_that_sees_a_penis_upright_is_not_redone_and_beats_a_not_dick_pic_jev():
    r = Reads(SOFT, FACE).install()
    j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    assert r.calls == [False] and not j.read.flipped and r.jev == [(False, SOFT["description"])], (r.calls, r.jev)
    assert j.bucket == "cute" and j.probs == MEASURED, j


async def case_other_person_top_blocks_the_rating_even_when_the_read_saw_a_penis():
    r = Reads(SOFT, FACE, top="other_person").install()
    j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    assert r.calls == [False] and j.bucket == "other_person", (r.calls, j)


async def case_an_upside_down_read_keeps_the_first_read_when_the_turned_one_sees_no_penis():
    r = Reads({**SOFT, "upside_down": True}, FACE).install()
    j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    assert r.calls == [False, True] and not j.read.flipped and j.read.desc == SOFT["description"], (r.calls, j)
    assert r.jev == [(False, SOFT["description"])] and j.bucket == "cute", (r.jev, j)


async def case_a_turned_read_that_hits_the_spend_cap_keeps_the_first_read():
    r = Reads({**SOFT, "upside_down": True}, llm_client.LLMCapExceeded("acc_x", 100, 101)).install()
    j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    assert r.calls == [False, True] and j.read.desc == SOFT["description"] and not j.read.flipped, (r.calls, j)
    assert r.jev == [(False, SOFT["description"])] and j.bucket == "cute", (r.jev, j)


async def case_jev_gets_the_exact_turned_image_the_read_used():
    r = Reads(FACE, SOFT).install()
    real, made = pic_rating.flip, []

    def once(image):
        made.append(image)
        return real(image) if len(made) == 1 else None
    pic_rating.flip = once
    try:
        j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
    finally:
        pic_rating.flip = real
    assert len(made) == 1 and j.read.flipped and _turned(pic_rating.image_bytes(j.read.image)), (made, j)
    assert r.jev == [(True, SOFT["description"])] and j.bucket == "cute", (r.jev, j)


async def case_no_penis_as_sent_but_one_turned_around_is_rated():
    aid, fid = "acc_rate_flip1", 8191
    fake, fakes = await _entered(aid, fid)
    r = Reads(FACE, SOFT).install()
    await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert r.calls == [False, True] and r.jev == [(True, SOFT["description"])], (r.calls, r.jev)
    assert st["rating"]["bucket"] == "cute" and st["rating"]["fields"]["state"] == "soft", st
    assert RATING in _texts(fake), fake.sent


async def case_no_penis_either_way_gets_a_normal_reply():
    aid, fid = "acc_rate_flip2", 8192
    fake, fakes = await _entered(aid, fid)
    r = Reads(FACE, {**FACE, "description": "an upside-down face selfie"}).install()
    await _say(aid, fid, "my face lol", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert r.calls == [False, True] and r.jev == [(False, FACE["description"])], (r.calls, r.jev)
    assert _texts(fake)[-1] == CHAT and "rating" not in st and not st.get("reask_at"), (fake.sent, st)


def case_parse_read_rows():
    blank = pic_rating.blank_fields()
    for raw, want_desc, want in [
        ("not json at all", "", blank),
        ('{"description": "x", "state": "soft", "balls": "trimmed", "stands_out": "none"}', "x",
         {**blank, "state": "soft", "balls": "trimmed", "stands_out": ["none"]}),
        ('{"description": 5, "state": "erect", "stands_out": []}', "", blank),
        ('here: {"description": "y", "length_band": "8in+", "photo_quality": "poor"} ok', "y",
         {**blank, "length_band": "8in+", "photo_quality": "poor"}),
        ('{"description": "z", "stands_out": ["none", "piercing"]}', "z", {**blank, "stands_out": ["piercing"]}),
        ('{"description": "w", "upside_down": true, "state": "hard"}', "w", {**blank, "state": "hard"}),
        ('{broken', "", blank),
        ('{"a":' + '[' * 50000 + ']' * 50000 + '}', "", blank),
    ]:
        assert pic_rating._parse(raw)[:2] == (want_desc, want), raw


def case_details_never_claim_an_unclear_or_unflattering_field():
    assert pic_rating.details(None) == [] and pic_rating.details(pic_rating.blank_fields()) == []
    f = {**pic_rating.blank_fields(), "length_band": "5-6in", "girth": "thin", "circumcised": "uncut",
         "state": "soft", "pubes": "natural", "stands_out": ["none"]}
    assert pic_rating.details(f) == ["uncut", "soft", "natural pubes"]
    f = {**f, "length_band": "8in+", "girth": "thick", "stands_out": ["big_head", "tattoo"]}
    assert pic_rating.details(f) == ["really long", "thick", "uncut", "soft", "natural pubes", "a big head", "a tattoo"]
    msgs = pic_rating.rating_messages("P", "", "nice", "d", "", "en", pic_rating.blank_fields())
    assert "DETAILS: (none)" in msgs[1]["content"] and "rate it 8.5/10" in msgs[0]["content"], msgs
    assert "never give inches" in msgs[0]["content"] and "never call it huge, massive or big" in msgs[0]["content"]


async def case_not_a_dick_pic_gets_a_normal_reply_once():
    aid, fid = "acc_rate9", 8109
    fake, fakes = await _entered(aid, fid)
    fakes.bucket, fakes.fields = "not_dick_pic", pic_rating.blank_fields()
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
    for fid, words in [(8210, "two photos"), (8214, "im 17 two photos")]:
        aid = f"acc_rate_discount_screen_{fid}"
        fake, fakes = await _rated(aid, fid)
        mid = await _say(aid, fid, words, pic=True)
        async with get_session() as s:
            row = await s.get(Message, (aid, fid, mid))
            raw = json.loads(row.raw_json)
            raw["media"] *= 2
            row.raw_json, row.media_count = json.dumps(raw), 2
        await _tick(aid)
        if fid == 8214:
            assert len(fake.sent) == 1 and not fakes.jev, fake.sent
            assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
        else:
            assert len(fakes.jev) == 2 and fake.sent[-1][2].get("price") == 6.0, (fake.sent, fakes.jev)


async def case_photo_screening_resumes_after_the_per_pass_limit():
    aid, fid = "acc_rate_photo_batch", 8213
    fake, fakes = await _entered(aid, fid)
    for i in range(wcfi_rate._PICS_PER_PASS + 1):
        await _say(aid, fid, f"photo {i}", pic=True)
    await _tick(aid)
    assert len(fake.sent) == 1 and len(fakes.jev) == wcfi_rate._PICS_PER_PASS
    assert len((await _st(aid, fid))["photo_verdicts"]) == wcfi_rate._PICS_PER_PASS
    await _tick(aid)
    assert len(fakes.jev) == wcfi_rate._PICS_PER_PASS + 1 and fakes.jev[-1][1] == "photo 0"
    assert _texts(fake)[1] == RATING and (await _st(aid, fid))["rating"]["bucket"] == "big", fake.sent


async def case_bundle_discount_rechecks_media_and_allows_its_original_send():
    explicit_set = ["sfw", "suggestive", "explicit", "hardcore"]
    for fid, tier, tiers, wide, sends in [(8211, "explicit", None, None, 1), (8212, "suggestive", None, None, 2),
                                          (8213, "explicit", explicit_set, None, 2),
                                          (8215, "explicit", explicit_set, "all", 2),
                                          (8216, "explicit", explicit_set, "first", 1)]:
        aid = f"acc_rate_bundle_{fid}"
        fake, _ = await _rated(aid, fid)
        async with get_session() as s:
            fan = await s.get(Fan, (aid, fid))
            fields = json.loads(fan.custom_fields)
            close = fields[wcfi_offers.STATE_KEY]
            close.update(arm="bundle", bundle={"photos": 2, "videos": 0})
            if tiers is None:
                close.pop("tiers", None)
            else:
                close["tiers"] = tiers
            if wide is not None:
                close["wide"] = close["media_ids"][:None if wide == "all" else 1]
            fan.custom_fields = json.dumps(fields)
            for mid in close["media_ids"]:
                s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime.utcnow(),
                                explicitness_tier=tier, ai_fields_json='{"people_count": 1}'))
            assert close["msg_id"] is not None
            assert (await s.execute(select(VaultSend).where(
                VaultSend.account_id == aid, VaultSend.message_id == close["msg_id"]))).scalars().all()
        await _tick(aid)
        assert len(fake.sent) == sends, (fid, fake.sent)
        assert (await _st(aid, fid))["done_reason"] == "rated"


async def case_restart_after_rating_sends_the_discount_once():
    aid, fid = "acc_rate10", 8110
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["rated_at"] = datetime.utcnow().isoformat(timespec="seconds")
        f.custom_fields = json.dumps(cf)
    await _tick(aid)
    assert len(fake.sent) == 2 and fake.sent[-1][2].get("price") == 6.0, fake.sent
    await _say(aid, fid, "hey")
    await _tick(aid)
    assert len(fake.sent) == 2, fake.sent


async def case_full_ai_release_graduates_quietly():
    from automations import full_ai_owner_io

    aid, fid = "acc_rate11", 8111
    fake, _ = await _entered(aid, fid)
    orig = full_ai_owner_io.stand_down

    async def _claim(_aid, fids, **_kw):
        return ({int(f) for f in fids}, {})

    full_ai_owner_io.stand_down = _claim
    try:
        assert await wcfi_rate.sweep(aid, datetime.utcnow(), [fid]) == 1
        assert await wcfi_rate.sweep(aid, datetime.utcnow(), [fid]) == 0
    finally:
        full_ai_owner_io.stand_down = orig
    assert (await _listed(aid, fid)).reason == "info"
    assert (await _st(aid, fid))["done_reason"] == "full_ai" and len(fake.sent) == 1


def case_discount_offer_rows():
    for price, pct, want in [(1500, 60, (600, 60)), (500, 60, (300, 40)), (300, 60, None), (1000, 90, (300, 70)),
                             (2000, 10, (1800, 10))]:
        got = wcfi_rate.discount_offer(price, pct, "{pct}% off")
        assert (got[:2] if got else None) == want, (price, pct, got)
        if got:
            assert got[2] == f"{want[1]}% off", got


def case_bucket_of_and_under_18_rows():
    for b in pic_rating.BUCKETS:
        assert pic_rating.bucket_of(b) == b
    try:
        pic_rating.bucket_of("minor_or_unclear")
    except GateError:
        pass
    else:
        raise AssertionError("an unknown choice must not pass")
    for words, want in [("im 16", True), ("17", True), ("I’m 17", True), ("hey\nim 16 rate it", True),
                        ("its 7in", False), ("im 17cm", False), ("18", False), ("rate it", False), ("", False),
                        (None, False), ("im 170 pounds", False)]:
        assert pic_rating.under_18(words) is want, words


def case_photo_url_skips_video_and_gif():
    assert pic_rating.photo_url(json.dumps({"media": [{"type": "video", "files": {"full": {"url": "a.jpg"}}},
                                                     {"type": "photo", "files": {"full": {"url": PIC_URL}}}]})) == PIC_URL
    assert pic_rating.photo_url(json.dumps({"media": [{"type": "gif", "url": "b.jpg"}]})) is None
    assert pic_rating.photo_url("not json") is None


def case_pic_rating_reads_legacy_and_the_field_grid():
    assert _pic_rating(None) is None and _pic_rating('{"x": 1}') is None
    raw = json.dumps({pic_rating.STATE_KEY: {"close_at": "x", "rating": {"bucket": "nice", "desc": "d" * 300}}})
    assert _pic_rating(raw) == {"bucket": "nice", "desc": "d" * 200, "score": None, "fields": None}
    read = pic_rating.PicRead("soft uncut", {**pic_rating.blank_fields(), "state": "soft"}, pic_rating.READ_MODEL)
    rec = pic_rating.rating_record("nice", read.desc, read.fields, "2026-12-07T10:00:00")
    raw = json.dumps({pic_rating.STATE_KEY: {"rating": rec}, "_welcome_opener": {"rating": {"bucket": "big", "at": "1"}}})
    got = _pic_rating(raw)
    assert got["score"] == 8.5 and got["fields"]["state"] == "soft" and got["fields"]["stands_out"] == [], got
    assert got["bucket"] == "nice" and got["desc"] == "soft uncut", got


def case_record_extra_rounds_every_bucket_and_drops_the_description():
    got = pic_rating.record_extra({"big": 0.91234, "nice": 0.0004}, {"description": "x", "state": "hard"})
    assert got["probs"] == {b: {"big": 0.912, "nice": 0.0}.get(b) for b in pic_rating.BUCKETS}, got
    assert got["read"] == {"state": "hard"}, got
    assert pic_rating.record_extra(None, None) == {} and "probs" not in OLD_RATING
    assert pic_rating.rating_view(OLD_RATING)["bucket"] == "nice"


def case_pic_rating_json_has_latest_history_and_state():
    assert _pic_rating_json(None) is None and _pic_rating_json('{"x": 1}') is None
    new = pic_rating.rating_record("big", "new", pic_rating.blank_fields(), "2026-12-08T10:00:00")
    old = pic_rating.rating_record("cute", "old", pic_rating.blank_fields(), "2026-12-07T10:00:00")
    raw = json.dumps({pic_rating.STATE_KEY: {"rating": new, "history": [old], "rated_at": "t", "discount_due": False,
                                             "pending_rating": {"parts": ["x"]}, "photo_verdicts": {"1:0:a": []}}})
    assert _pic_rating_json(raw) == {"rating": new, "history": [old],
                                     "state": {pic_rating.STATE_KEY: {"rated_at": "t", "discount_due": False}}}


async def case_read_pic_keeps_the_raw_235b_json():
    real = llm_client.chat

    async def chat(**_kw):
        return SimpleNamespace(content='ok {"description": "a dick", "girth": "thick", "extra": 1}', call_id=1)
    llm_client.chat = chat
    try:
        got = await READ_PIC("acc", "data:image/jpeg;base64,AA", fan_id=None, words="")
    finally:
        llm_client.chat = real
    assert got.raw == {"description": "a dick", "girth": "thick"} and got.fields["girth"] == "thick", got


def case_discount_outcome_rows():
    for outcome, want in [("sent", True), ("already", True), ("owned", True), ("ineligible", True),
                          ("uncertain", True), ("failed", True), ("stale_payload", True),
                          ("dry_run", False), ("unsent", False)]:
        assert wcfi_rate.discount_settled(outcome) is want, outcome


async def _rated(aid: str, fid: int):
    fake, fakes = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["rated_at"] = datetime.utcnow().isoformat()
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
            cf[pic_rating.STATE_KEY]["close_at"] = "2020-01-01T00:00:00"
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
    await wc._CloseStamps(aid, fid, rate, reason="info", msg_n=10).done(now, None, wc._ClosingPPV("gift", [501], 1500))
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    st = fan_state(f, pic_rating.STATE_KEY)
    assert f.gather_close_at is not None and st["close_msg_id"] == "77015" and wcfi_rate.active(st), st
    assert st["close_at"] == (now - timedelta(minutes=2)).isoformat()
    t = SimpleNamespace(cfg=SimpleNamespace(rate_on=True, account_id=aid), c=SimpleNamespace(fan_id=fid),
                        f=Fan(account_id=aid, fan_id=fid), close_outcome="already",
                        out=SimpleNamespace(kind=None))
    assert await wcfi_rate.enter(t) and t.out.kind == "rate_wait"
    t.close_outcome = "failed"
    assert not await wcfi_rate.enter(t)


async def case_shared_face_step_stamps_the_key_it_is_given():
    aid, fid = "acc_rate_face_key", 8117
    await _seed_account(aid)
    await _seed_fan(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    t = SimpleNamespace(cfg=SimpleNamespace(dry_run=False, account_id=aid), c=SimpleNamespace(fan_id=fid), f=f,
                        out=SimpleNamespace(kind=None), sent_ok=False)
    sent: list[list[str]] = []

    async def write_face(_t, _face, _words, **_kw):
        return ["nice face"]

    async def send(t, parts, anchor, stamp, **_kw):
        sent.append(parts)
        anchors.append(anchor)
        await wcfi_rate.save_keys(t, lambda fan: stamp(fan, pic_rating.now_iso()))
        t.sent_ok = True
        return True
    anchors: list[str] = []
    real = wcfi_rate.write_face, wcfi_rate._send_and_stamp
    wcfi_rate.write_face, wcfi_rate._send_and_stamp = write_face, send
    try:
        assert await wcfi_rate.face_only(t, 991, "me", {"visible": "yes"}, "face_reask",
                                         key=pic_rating.STATE_KEY, reask_line="now the other one")
    finally:
        wcfi_rate.write_face, wcfi_rate._send_and_stamp = real
    assert sent == [["nice face", "now the other one"]] and t.out.kind == "face_reask", (sent, t.out)
    assert anchors == [f"{pic_rating.STATE_KEY}_face:{fid}:991"], anchors
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    st = fan_state(f, pic_rating.STATE_KEY)
    assert st["face_reask_at"] and st.get("face_plan") is None, st
    assert not fan_state(f, wcfi_decide.OPENER_KEY).get("face_reask_at"), f.custom_fields


async def case_package_pic_keeps_discount_unless_rerate():
    async def write_rating(*_a, **_kw):
        return ["what a package"]

    async def send(t, _parts, _anchor, stamp, **_kw):
        await wcfi_rate.save_keys(t, lambda fan: stamp(fan, pic_rating.now_iso()))
        return True
    real = wcfi_rate.write_rating, wcfi_rate._send_and_stamp
    wcfi_rate.write_rating, wcfi_rate._send_and_stamp = write_rating, send
    try:
        for n, (rerate, done) in enumerate([(False, "rated"), (True, "rerated")]):
            aid, fid = f"acc_rate_pkg{n}", 8118 + n
            await _seed_account(aid)
            await _seed_fan(aid, fid)
            async with get_session() as s:
                f = await s.get(Fan, (aid, fid))
            cfg = SimpleNamespace(dry_run=False, account_id=aid, settings=wcfi_settings.DEFAULTS)
            t = SimpleNamespace(cfg=cfg, c=SimpleNamespace(fan_id=fid),
                                f=f, out=SimpleNamespace(kind=None), sent_ok=False)
            extra = wcfi_rate.package_extra(None, "package", {"visible": "yes", "same_photo": "yes"})
            got = await wcfi_rate.rate_pic(t, 992, "me", next(iter(pic_rating.FLATTERING)), "desc", None, extra,
                                           rerate=rerate)
            async with get_session() as s:
                f = await s.get(Fan, (aid, fid))
            st = fan_state(f, pic_rating.STATE_KEY)
            assert got == done and st["discount_due"] is (not rerate), (rerate, got, st)
    finally:
        wcfi_rate.write_rating, wcfi_rate._send_and_stamp = real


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
        if _plain(text) == RATING:
            fake.send_message = real
            raise SendDispatchExpired("before POST")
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
        if _plain(text) == RATING:
            raise SendDispatchExpired("before POST")
        return real_send(chat_id, text, **kw)

    fake.send_message = refuse_rating
    first = await _say(aid, fid, "first", pic=True)
    await _tick(aid)
    pending = (await _st(aid, fid))["pending_rating"]
    assert pending["pic_id"] == str(first) and pending["tries"] == 1 and [_plain(p) for p in pending["parts"]] == [RATING]

    async def unavailable(*_args):
        return []

    pic_rating.download_frames = unavailable
    second = await _say(aid, fid, "second", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert st["pending_rating"] == {**pending, "tries": 2}, st
    assert f"{second}:0:" not in (st.get("photo_verdicts") or {}), st
    assert _texts(fake).count(RATING) == 0


async def case_sweep_runs_before_the_llm_key_gate():
    aid, fid = "acc_rate19", 8119
    fake, _ = await _entered(aid, fid)
    old = (datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=1)).isoformat()
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["close_at"] = old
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


def _ppvs(fake) -> list:
    return [x for x in fake.sent if x[2].get("price")]


async def case_a_new_pic_after_the_rating_and_discount_is_compared_with_no_new_offer():
    aid, fid = "acc_rate40", 8140
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["done_reason"] == "rated" and await _listed(aid, fid) is not None
    n = len(fake.sent)
    fakes.fields = {**fakes.fields, "state": "soft"}
    await _say(aid, fid, "and this one?", pic=True)
    await _tick(aid)
    assert _texts(fake)[n:] == [RATING] and len(_ppvs(fake)) == 2, fake.sent
    user = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]][-1]
    assert user.startswith("He already got your rating") and "soft this time (last one hard)" in user, user
    st = await _st(aid, fid)
    assert st["rating"]["fields"]["state"] == "soft" and st["history"][0]["fields"]["state"] == "hard", st
    assert st["done_reason"] == "rated" and st["discount_at"], st
    await _say(aid, fid, "thanks")
    await _tick(aid, tuning=ASK_ONLY)
    assert len(fake.sent) == n + 1, fake.sent


async def case_a_follow_up_pic_past_the_ttl_is_left_alone():
    aid, fid = "acc_rate46", 8146
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["rating"]["at"] = (datetime.utcnow() - wcfi_rate.TTL - timedelta(hours=1)).isoformat()
        f.custom_fields = json.dumps(cf)
    n = len(fake.sent)
    await _say(aid, fid, "and this one?", pic=True)
    await _tick(aid)
    assert len(fake.sent) == n and len(fakes.jev) == 1, fake.sent


async def case_a_crash_after_a_comparison_commit_never_discounts_on_retry():
    aid, fid = "acc_rate41", 8141
    fake, _ = await _entered_rated_before(aid, fid)
    real, calls = wcfi_rate._end, []

    async def crash(t, kind):
        calls.append(kind)
        if len(calls) == 1:
            raise RuntimeError("worker died")
        await real(t, kind)
    wcfi_rate._end = crash
    try:
        await _say(aid, fid, "rate this one", pic=True)
        await _tick(aid, crash=True)
        st = await _st(aid, fid)
        assert st["rated_at"] and st["discount_due"] is False and not st.get("done_at"), st
        await _tick(aid)
    finally:
        wcfi_rate._end = real
    st = await _st(aid, fid)
    assert len(_ppvs(fake)) == 1 and st["done_reason"] == "rated" and not st.get("discount_at"), (fake.sent, st)


async def case_a_rating_that_landed_before_its_commit_replays_off_turn_with_the_same_rating():
    aid, fid = "acc_rate42", 8142
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if any("rated_at" in p for p in (patches(t.f) if callable(patches) else patches).values()):
            raise RuntimeError("worker died")
        await real(t, patches)
    fake, fakes = await _entered(aid, fid)
    wcfi_rate.save_keys = crash
    try:
        await _say(aid, fid, "here u go", pic=True)
        await _tick(aid, crash=True)
    finally:
        wcfi_rate.save_keys = real
    pending = (await _st(aid, fid))["pending_rating"]
    assert pending["rec"]["bucket"] == "big" and _texts(fake).count(RATING) == 1, (pending, fake.sent)
    fakes.bucket = "huge"
    for _ in range(wcfi_rate._PIC_TRIES + 1):
        await _tick(aid)
    st = await _st(aid, fid)
    assert _texts(fake).count(RATING) == 1 and len(fakes.jev) == 1, (fake.sent, fakes.jev)
    assert st["rating"] == pending["rec"] and st["pending_rating"] is None and st["discount_at"], st
    assert st["done_reason"] == "rated", st


async def case_a_landed_rating_blocked_by_an_operator_reply_stops_replaying():
    aid, fid = "acc_rate42b", 8242
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if any("rated_at" in p for p in (patches(t.f) if callable(patches) else patches).values()):
            raise RuntimeError("worker died")
        await real(t, patches)
    fake, _ = await _entered(aid, fid)
    wcfi_rate.save_keys = crash
    try:
        mid = await _say(aid, fid, "here u go", pic=True)
        await _tick(aid, crash=True)
    finally:
        wcfi_rate.save_keys = real
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9000, direction="out",
                      body="hey its me", media_count=0, raw_json="{}", created_at=datetime.utcnow()))
    for _ in range(wcfi_rate._PIC_TRIES + 2):
        await _tick(aid)
    st = await _st(aid, fid)
    assert st["pending_rating"] is None and str(mid) in st["seen"], st
    assert _texts(fake).count(RATING) == 1, fake.sent


async def case_under_18_in_a_text_before_a_captionless_pic_flags():
    aid, fid = "acc_rate43", 8143
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "I’m 17 btw")
    await _say(aid, fid, "", pic=True)
    await _tick(aid)
    assert len(fake.sent) == 1 and fakes.reads == [] and fakes.jev == [], fake.sent
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR


async def case_a_rated_fan_with_an_unclear_pic_after_a_fresh_close_is_never_reasked():
    aid, fid = "acc_rate44", 8144
    fake, fakes = await _entered_rated_before(aid, fid)
    fakes.bucket, fakes.fields = "unclear", pic_rating.blank_fields()
    mid = await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    st = await _st(aid, fid)
    assert wcfi_settings.RATE_UNCLEAR_LINE not in _texts(fake) and not st.get("reask_at"), (fake.sent, st)
    assert str(mid) in st["seen"] and st["rating"] == OLD_RATING, st


async def case_switching_lanes_keeps_one_rating_and_three_before():
    aid, fid = "acc_rate45", 8145
    await _graduate_fan(aid, fid)
    recs = [{"bucket": "nice", "score": 8.5, "desc": f"old {i}", "fields": {}, "at": f"2026-01-0{i}T00:00:00"}
            for i in range(1, 5)]
    async with get_session() as s:
        (await s.get(Fan, (aid, fid))).custom_fields = json.dumps(
            {wcfi_decide.OPENER_KEY: {"rating": recs[3], "history": recs[2::-1]}})
    _use_fake()
    Fakes().install()
    await _tick(aid)
    await _say(aid, fid, "rate it", pic=True)
    await _tick(aid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    st, op = fan_state(f, pic_rating.STATE_KEY), fan_state(f, wcfi_decide.OPENER_KEY)
    assert st["rating"]["bucket"] == "big" and [r["desc"] for r in st["history"]] == ["old 4", "old 3", "old 2"], st
    assert op["rating"] is None and op["history"] is None, op
    assert len(pic_rating.ratings_of(f)) == pic_rating.HISTORY_MAX + 1


def case_leaks_rows():
    desc = "a close-up of an erect penis with visible veins in good light"
    for text, want in [
        ("omg ok wow\nlove it\n9/10", False),
        ("what you see is what u get babe 9/10", False),
        ("those veins tho, so hard in good light 😍", False),
        ("WHAT YOU SEE: a dick\n9/10", True),
        ("LAST PIC DETAILS: thick\nso good", True),
        ("DIFFERENT THIS TIME: harder", True),
        ("DETAILS: thick, cut", True),
        ('{"rating": 9}', True),
        ('ok "score": 9', True),
        ("love the length_band lol", True),
        ("omg a close-up of an erect penis with visible veins 😍", True),
        ("what you see: a dick\n9/10", True),
        ("Last pic (you gave it 8/10): ok", True),
        ("details: thick, cut", True),
        ("what he wrote with it: rate me", True),
        ("i love what you see babe, details matter", False),
    ]:
        assert pic_rating.leaks(text, [desc, ""]) is want, text
    for text, short, want in [("omg a thick one 😍", "a thick one", True), ("so thick 😍", "a thick one", False),
                              ("A THICK ONE!!", "a thick one.", True)]:
        assert pic_rating.leaks(text, [short]) is want, text


async def case_a_shaped_rating_that_echoes_its_input_is_dropped():
    aid, fid = "acc_rate47b", 8247
    fake, _ = await _entered(aid, fid)
    real = wc._turn_shape

    async def leaky(t, raw, lang, sticker, typo_state=None, *, multiline=False):
        if multiline:
            return ["a close-up of an erect penis, good light"]
        return await real(t, raw, lang, sticker, typo_state, multiline=multiline)
    wc._turn_shape = leaky
    try:
        mid = await _say(aid, fid, "rate it", pic=True)
        for _ in range(wcfi_rate._PIC_TRIES):
            await _tick(aid)
    finally:
        wc._turn_shape = real
    assert not any("penis" in x for x in _texts(fake)), fake.sent
    st = await _st(aid, fid)
    assert "rating" not in st and str(mid) in st["seen"], st


async def case_a_writer_that_echoes_its_input_sends_none_of_it():
    aid, fid = "acc_rate47", 8147
    fake, fakes = await _entered(aid, fid)
    real = llm_client.chat

    async def echo(**kw):
        if "rate it" in kw["messages"][0]["content"]:
            return SimpleNamespace(content=kw["messages"][1]["content"], call_id=1)
        return await real(**kw)
    llm_client.chat = echo
    try:
        mid = await _say(aid, fid, "rate it", pic=True)
        for _ in range(wcfi_rate._PIC_TRIES):
            await _tick(aid)
    finally:
        llm_client.chat = real
    assert not any("WHAT YOU SEE" in x or "penis" in x for x in _texts(fake)), fake.sent
    st = await _st(aid, fid)
    assert "rating" not in st and str(mid) in st["seen"] and len(_ppvs(fake)) == 1, st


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

    pic_rating.keys_ready = no_keys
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
        assert pic_rating.FLAG_TAG not in json.loads(f.tags or "[]") and f.automation_paused_until is None
        cf = json.loads(f.custom_fields)
        cf[pic_rating.STATE_KEY]["rated_at"] = cf[pic_rating.STATE_KEY]["close_at"]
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


async def case_pending_rating_replay_flags_new_age_disclosure():
    aid, fid = "acc_rate_pending_age", 8250
    fake, fakes = await _entered(aid, fid)
    real = fake.send_message

    def before_post(chat_id, text, **kw):
        if _plain(text) == RATING:
            fake.send_message = real
            raise SendDispatchExpired("before POST")
        return real(chat_id, text, **kw)

    fake.send_message = before_post
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["pending_rating"]["parts"]
    previous_models = len(fakes.llm), len(fakes.jev)
    await _say(aid, fid, "I'm 17")
    await _tick(aid)
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and st["pending_rating"] is None, st
    assert len(fake.sent) == 1 and (len(fakes.llm), len(fakes.jev)) == previous_models, fake.sent


async def case_follow_ignores_stale_photos_and_flags_an_age_turn():
    aid, fid = "acc_rate_follow_age", 8251
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    n, calls = len(fake.sent), len(fakes.jev)
    await _say(aid, fid, "another pic", pic=True)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9000, direction="out",
                      body="hey its me", media_count=0, raw_json="{}", created_at=datetime.utcnow()))
    await _say(aid, fid, "anyway")
    await _tick(aid)
    assert len(fake.sent) == n and len(fakes.jev) == calls, fake.sent
    await _say(aid, fid, "I'm 17")
    await _tick(aid)
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    assert len(fake.sent) == n and len(fakes.jev) == calls, fake.sent


async def case_follow_honors_a_replaced_graduation_skip_entry():
    aid, fid = "acc_rate_follow_manual", 8252
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    n, calls = len(fake.sent), len(fakes.jev)
    async with get_session() as s:
        row = await s.get(SkipList, (aid, fid))
        row.reason = MANUAL_RESTRICT_REASON
    await _say(aid, fid, "another pic", pic=True)
    await _tick(aid)
    assert len(fake.sent) == n and len(fakes.jev) == calls, fake.sent


async def case_of_restrict_replaces_graduation_and_blocks_follow():
    aid, fid = "acc_rate_follow_of_restrict", 8257
    fake, fakes = await _entered(aid, fid)
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["graduation_skip_at"]
    n, calls = len(fake.sent), len(fakes.jev)
    await set_of_restricted_skip(aid, fid, True)
    assert await automation_restrict_status(aid, fid) == {"restricted": True, "reason": OF_RESTRICTED_REASON}
    await _say(aid, fid, "another pic", pic=True)
    await _tick(aid)
    assert len(fake.sent) == n and len(fakes.jev) == calls, fake.sent


async def case_legacy_opener_rating_never_earns_a_discount():
    aid, fid = "acc_rate_legacy_opener", 8253
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        cf = json.loads(f.custom_fields)
        cf[wcfi_decide.OPENER_KEY] = {"rated_at": "legacy"}
        f.custom_fields = json.dumps(cf)
    await _say(aid, fid, "another pic", pic=True)
    await _tick(aid)
    assert _texts(fake).count(RATING) == 1 and len(_ppvs(fake)) == 1, fake.sent
    assert (await _st(aid, fid))["discount_due"] is False


async def case_seen_patches_keep_both_pics_across_overlapping_writes():
    aid, fid = "acc_rate_seen_updates", 8254
    await _seed_account(aid)
    await _seed_fan(aid, fid)
    key = pic_rating.STATE_KEY
    await asyncio.gather(*(pic_rating.update_state(aid, fid, lambda f, pic=pic: {
        key: pic_rating.seen_patch(f, pic, key)}) for pic in (100, 101)))
    assert set((await _st(aid, fid))["seen"]) == {"100", "101"}


async def _older_pic_then(aid: str, fid: int, words: str) -> None:
    await _say(aid, fid, "here", pic=True)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9000, direction="out",
                      body="one sec babe", media_count=0, raw_json="{}", created_at=datetime.utcnow()))
    await _say(aid, fid, words)


async def case_an_older_unrated_pic_then_a_text_only_age_turn_flags_before_any_read():
    aid, fid = "acc_rate_old_pic_age", 8260
    fake, fakes = await _entered(aid, fid)
    await _older_pic_then(aid, fid, "I'm 17")
    await _tick(aid)
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    assert len(fake.sent) == 1 and fakes.reads == [] and fakes.jev == [] and fakes.llm == [], fake.sent


async def case_sweep_and_the_turn_agree_on_an_age_turn_after_an_older_pic():
    for fid, pic, flagged in ((8261, True, True), (8262, False, False)):
        aid = f"acc_rate_sweep_age_{fid}"
        fake, fakes = await _entered(aid, fid)
        st = await _st(aid, fid)
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid,
                                                  Message.message_id == int(st["close_msg_id"])).values(is_paid=True))
        if pic:
            await _older_pic_then(aid, fid, "I'm 17")
        else:
            await _say(aid, fid, "I'm 17")
        async with get_session() as s:
            fan = await s.get(Fan, (aid, fid))
            s.expunge(fan)
        assert (await wcfi_rate.reads(aid, {fid: fan}))[fid].flagged is flagged
        assert await wcfi_rate.sweep(aid, datetime.utcnow(), [fid]) == (0 if flagged else 1)
        await _tick(aid)
        want = pic_rating.FLAGGED_MINOR if flagged else "graduated"
        assert (await _st(aid, fid))["done_reason"] == want, fid
        assert len(fake.sent) == 1 and fakes.jev == [], fake.sent


async def case_a_text_only_age_turn_at_the_discount_step_flags_before_the_ppv():
    aid, fid = "acc_rate_finish_age", 8263
    fake, fakes = await _rated(aid, fid)
    await _say(aid, fid, "im 17")
    await _tick(aid)
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("discount_at"), st
    assert len(fake.sent) == 1 and fakes.llm == [] and fakes.jev == [], fake.sent


async def case_an_age_said_earlier_in_the_chat_flags_before_the_discount_ppv():
    aid, fid = "acc_rate_finish_old_age", 8265
    fake, fakes = await _rated(aid, fid)
    old = await _say(aid, fid, "btw im 17")
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == old)
                        .values(created_at=datetime.utcnow() - timedelta(days=2)))
    await _say(aid, fid, "ok cool")
    await _tick(aid)
    st = await _st(aid, fid)
    assert st["done_reason"] == pic_rating.FLAGGED_MINOR and not st.get("discount_at"), st
    assert len(fake.sent) == 1 and fakes.llm == [] and fakes.jev == [], fake.sent


async def case_an_age_said_earlier_flags_a_pic_sent_before_any_ask():
    aid, fid = "acc_rate_pic_first_old_age", 8266
    fake, fakes = await _entered(aid, fid)
    old = await _say(aid, fid, "btw im 17")
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == old)
                        .values(created_at=datetime.utcnow() - timedelta(days=2)))
    await _say(aid, fid, "here", pic=True)
    await _tick(aid)
    assert (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR
    assert len(fake.sent) == 1 and fakes.reads == [] and fakes.jev == [] and fakes.llm == [], fake.sent


async def case_a_half_sent_rating_finishes_its_last_bubble_before_the_discount():
    aid, fid = "acc_rate_half_sent", 8264
    fake, _ = await _entered(aid, fid)
    head, tail = "omg ok wow 😳", "9/10 easy"
    real_shape, real_send, n = wc._turn_shape, fake.send_message, {"fail": 1}

    async def two(t, raw, lang, sticker, typo_state=None, *, multiline=False):
        if multiline:
            return [head, tail]
        return await real_shape(t, raw, lang, sticker, typo_state, multiline=multiline)

    def drop_tail(chat_id, text, **kw):
        if _plain(text) == tail and n["fail"]:
            n["fail"] -= 1
            raise SendDispatchExpired("before POST")
        return real_send(chat_id, text, **kw)
    wc._turn_shape, fake.send_message = two, drop_tail
    try:
        await _say(aid, fid, "here u go", pic=True)
        await _tick(aid)
        st = await _st(aid, fid)
        assert _texts(fake)[1:] == [head] and not st.get("rated_at"), (fake.sent, st)
        assert [_plain(p) for p in st["pending_rating"]["parts"]] == [head, tail], st
        for _ in range(2):
            await _tick(aid)
    finally:
        wc._turn_shape = real_shape
    st = await _st(aid, fid)
    assert _texts(fake)[1:3] == [head, tail] and len(fake.sent) == 4, fake.sent
    assert fake.sent[-1][2].get("price") == 6.0 and st["done_reason"] == "rated", (fake.sent, st)


async def case_a_minor_signal_from_either_orientation_wins():
    body = {**FACE, "face_visible": "no", "looks_adult": "n/a", "description": "his body, dark room"}
    rows = [
        ({**body, "upside_down": True}, {**SOFT, "face_visible": "yes", "looks_adult": "unsure"}, [False, True]),
        ({**FACE, "looks_adult": "no", "upside_down": True}, SOFT, [False]),
        ({**SOFT, "upside_down": True}, {**FACE, "looks_adult": "no"}, [False, True]),
        ({**SOFT, "upside_down": True}, {**body, "description": "a teen in a hoodie"}, [False, True]),
    ]
    for i, (as_sent, turned, calls) in enumerate(rows):
        r = Reads(as_sent, turned).install()
        j = await pic_rating.judge("acc_x", _upside_down_jpeg(), fan_id=1, words="")
        assert r.calls == calls and pic_rating.minor_read(j.read) and j.bucket is None and not r.jev, (i, r.calls, j)


async def case_fallback_or_garbled_age_fields_skip_the_rating_but_minor_words_still_pause():
    jev: list[str] = []
    mode = {"reply": None, "desc": "a hard dick pic"}
    real_describe = inbound_describe.describe_images

    async def chat(**kw):
        if mode["reply"] is None:
            raise llm_client.LLMError("235B down")
        return SimpleNamespace(content=json.dumps(mode["reply"]), call_id=1)

    async def describe(_aid, images, *, fan_id, his_words, purpose):
        return mode["desc"], "qwen3-vl-30b"

    async def classify(_aid, image, desc, words):
        jev.append(desc)
        return "big", {"big": 0.9}
    llm_client.chat, inbound_describe.describe_images = chat, describe
    pic_rating.classify, pic_rating.read_pic = classify, REAL_READ
    good = {"description": "a hard dick", "state": "hard", **AGE}
    rows = [(None, "a hard dick pic", "big", False),
            (None, "a selfie of a teenage boy", None, True),
            ({"description": "a hard dick", "state": "hard"}, "", "big", False),
            ({**good, "looks_adult": "maybe"}, "", "big", False),
            ({**good, "face_visible": 1}, "", "big", False),
            ({**good, "description": "a hard dick, the kid's toys behind"}, "", None, True),
            (good, "", "big", False)]
    try:
        for i, (reply, desc, bucket, minor) in enumerate(rows):
            mode.update(reply=reply, desc=desc)
            jev.clear()
            j = await pic_rating.judge("acc_x", _jpeg(), fan_id=1, words="")
            assert j.bucket == bucket and pic_rating.minor_read(j.read) is minor, (i, j)
            assert bool(jev) is (bucket == "big"), (i, jev)
            assert pic_rating.pic_verdict(Fan(custom_fields="{}"), j.bucket) is not pic_rating.PicAction.REASK or minor
    finally:
        inbound_describe.describe_images = real_describe


async def case_a_pic_with_no_age_read_is_still_rated():
    aid, fid = "acc_rate_no_age", 8190
    fake, fakes = await _entered(aid, fid)
    fakes.face = None
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    texts = _texts(fake)
    assert RATING in texts and fakes.jev, (texts, fakes.jev)
    st = await _st(aid, fid)
    assert st.get("done_reason") != pic_rating.FLAGGED_MINOR, st
    async with get_session() as s:
        assert pic_rating.FLAG_TAG not in ((await s.get(Fan, (aid, fid))).tags or "")


async def case_a_cached_verdict_from_before_the_age_gate_is_read_again():
    for i, (face, want) in enumerate(((dict(NO_FACE), "rated"), ({**NO_FACE, "face_visible": "yes",
                                                                    "looks_adult": "unsure"}, "flagged"))):
        aid, fid = f"acc_rate_old_cache{i}", 8191 + i
        fake, fakes = await _entered(aid, fid)
        mid = await _say(aid, fid, "here u go", pic=True)
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            cf = json.loads(f.custom_fields)
            cf[pic_rating.STATE_KEY]["photo_verdicts"] = {f"{mid}:0:": ["big", "old read", READ_FIELDS, {}]}
            f.custom_fields = json.dumps(cf)
        fakes.face = face
        await _tick(aid)
        st = await _st(aid, fid)
        assert fakes.reads == ["here u go"], (i, fakes.reads)
        if want == "rated":
            assert _texts(fake)[-2] == RATING and st["rating"]["desc"] == fakes.desc, (fake.sent, st)
        else:
            assert RATING not in _texts(fake) and st["done_reason"] == pic_rating.FLAGGED_MINOR, (fake.sent, st)


def case_description_loses_skin_ethnicity_and_age_but_keeps_the_rest():
    rows = [
        ("a 25 year old Latino man with dark skin, hard veiny penis", "a man with, hard veiny penis", False),
        ("an Asian guy aged 30, cut and hard", "a guy, cut and hard", False),
        ("a black man's penis, white sheets, black underwear", "a man's penis, white sheets, black underwear", False),
        ("a pale-skinned guy in his early 20s holding it", "a guy holding it", False),
        ("selfie, looks 17 years old", "selfie, looks", True),
        ("a young-looking guy, hard", "a young-looking guy, hard", True),
        ("a schoolboy uniform in frame", "a schoolboy uniform in frame", True),
        ("big boy energy, hard dick", "big boy energy, hard dick", True),
        ("hard dick, minor blur at the edge", "hard dick, minor blur at the edge", False),
        ("a minor blur, hard dick", "a minor blur, hard dick", False),
        ("a minor in a bedroom", "a minor in a bedroom", True),
        ("he could be a minor, face selfie", "he could be a minor, face selfie", True),
        ("hard dick, a toddler's toy on the floor", "hard dick, a toddler's toy on the floor", True),
        ("a baby in the background", "a baby in the background", True),
        ("a little girl in frame", "a little girl in frame", True),
        ("an underaged-looking guy", "an underaged-looking guy", True),
        ("selfie with his son", "selfie with his son", True),
        ("an adolescent in a hoodie", "an adolescent in a hoodie", True),
        ("hard dick covered in baby oil", "hard dick covered in baby oil", False),
        ("hard dick in baby blue boxers", "hard dick in baby blue boxers", False),
        ("baby-pink briefs, semi", "baby-pink briefs, semi", False),
        ("a bottle of baby lotion by his hard dick", "a bottle of baby lotion by his hard dick", False),
        ("baby smooth shaved balls", "baby smooth shaved balls", False),
        ("a baby-faced guy, hard dick", "a baby-faced guy, hard dick", False),
        ("a baby on the bed", "a baby on the bed", True),
        ("babies in the photo frame behind him", "babies in the photo frame behind him", True),
        ("a baby blanket and a baby, hard dick", "a baby blanket and a baby, hard dick", True),
        ("a selfie with his boyfriend, hard dick", "a selfie with his boyfriend, hard dick", False),
        ("a person posing, hard dick", "a person posing, hard dick", False),
    ]
    for desc, clean, young in rows:
        r = pic_rating.read_of(desc, {}, pic_rating.READ_MODEL, raw={"description": desc})
        assert r.desc == clean and r.raw["description"] == clean, (desc, r.desc)
        assert pic_rating.minor_read(r) is young, (desc, young)


def case_minor_in_frame_fails_closed():
    assert '"minor_in_frame": "yes|no" (' in pic_rating.READ_PROMPT
    adult = {"face_visible": "no", "face_and_dick_same_photo": "no", "looks_adult": "n/a"}
    for i, (extra, minor) in enumerate([({}, False), ({"minor_in_frame": "no"}, False),
                                        ({"minor_in_frame": "yes"}, True), ({"minor_in_frame": "unclear"}, True),
                                        ({"minor_in_frame": "YES "}, True), ({"minor_in_frame": 1}, True)]):
        face = pic_rating.face_of({**adult, "looks_adult": "yes", **extra})
        assert pic_rating.minor_read(pic_rating.read_of("a hard dick", {}, pic_rating.READ_MODEL, face=face)) is minor, i


def case_screened_reads_both_stored_verdict_shapes():
    g = pic_rating.GATE
    rows = [(["big", "d", {}, {}, g], True), (["big", "d", {}, {}], False), (["big", "d", {}, {}, "old"], False),
            (["not_dick_pic", "", None, {}], True), ([], False), ({"read": {}, "gate": g}, True),
            ({"read": {}}, False), ({"tries": 1}, False), (None, False)]
    for v, want in rows:
        assert pic_rating.screened(v) is want, (v, want)


def case_a_stored_unscrubbed_desc_is_scrubbed_for_the_writer_and_the_fan_card():
    import fans
    old = {"bucket": "big", "score": 9, "desc": "a 25 year old Latino man with dark skin, hard veiny penis",
           "fields": {}, "at": "2026-11-01T00:00:00"}
    raw = json.dumps({pic_rating.STATE_KEY: {"rating": old, "history": [{**old, "at": "2026-10-01T00:00:00"}]}})
    shown = [fans._pic_rating(raw)["desc"], *(r["desc"] for r in (lambda j: [j["rating"], *j["history"]])(
        fans._pic_rating_json(raw)))]
    prompt = pic_rating.rating_messages("p", "g", "big", "a hard dick", "", prev=old)[1]["content"]
    prompt2 = pic_rating.rating_messages("p", "g", "big", "a hard dick", "",
                                         prev=pic_rating.last_rating(json.loads(raw)))[1]["content"]
    for text in (*shown, prompt, prompt2):
        assert "Latino" not in text and "25 year" not in text and "dark skin" not in text, text
    assert all("hard veiny penis" in t for t in (*shown, prompt)), shown


async def case_forbidden_details_in_the_description_never_reach_the_writer_or_the_record():
    aid, fid = "acc_rate_scrub", 8195
    fake, fakes = await _entered(aid, fid)
    fakes.desc = "a 31 year old Hispanic man with olive skin, hard veiny penis, aged 31"
    await _say(aid, fid, "here u go", pic=True)
    await _tick(aid)
    assert RATING in _texts(fake), fake.sent
    writer = [c["messages"][1]["content"] for c in fakes.llm if "rate it" in c["messages"][0]["content"]][0]
    st = await _st(aid, fid)
    for word in ("Hispanic", "olive skin", "31", "year old", "aged"):
        assert word not in writer and word not in st["rating"]["desc"] and word not in fakes.jev[0][0], word
    assert "hard veiny penis" in writer and "hard veiny penis" in st["rating"]["desc"], (writer, st["rating"])


async def case_a_landed_reask_whose_stamp_crashed_is_not_resent():
    aid, fid = "acc_rate_reask_crash", 8117
    fake, _ = await _entered(aid, fid)
    for body in ("thanks babe", "what are u doing", "haha no"):
        await _say(aid, fid, body)
        await _tick(aid)
    assert _texts(fake).count(ASK) == 1, fake.sent
    real = wcfi_rate.save_keys

    async def crash(t, patches):
        if (patches(t.f) if callable(patches) else patches).get(pic_rating.STATE_KEY, {}).get("pic_asks") == 2:
            raise RuntimeError("worker died")
        await real(t, patches)
    wcfi_rate.save_keys = crash
    try:
        await _say(aid, fid, "nah")
        await _tick(aid, crash=True)
    finally:
        wcfi_rate.save_keys = real
    assert _texts(fake).count(REASK) == 1 and (await _st(aid, fid))["pic_asks"] == 1, fake.sent
    await _say(aid, fid, "lol")
    await _tick(aid)
    assert _texts(fake).count(REASK) == 1 and (await _st(aid, fid))["pic_asks"] == 2, fake.sent


async def case_a_no_pic_discount_that_landed_before_its_end_finishes_next_tick():
    aid, fid = "acc_rate_nopic_end", 8118
    fake, _ = await _entered(aid, fid)
    for _ in range(2):
        await _age(aid, fid)
        await _tick(aid)
    assert _texts(fake)[1:] == [ASK, REASK], fake.sent
    real, calls = wcfi_rate._end, []

    async def crash(t, kind):
        calls.append(kind)
        if len(calls) == 1:
            raise RuntimeError("worker died")
        await real(t, kind)
    wcfi_rate._end = crash
    try:
        await _age(aid, fid)
        await _tick(aid, crash=True)
        assert calls == ["rated_nopic"] and not (await _st(aid, fid)).get("done_at"), calls
        await _age(aid, fid)
        await _tick(aid)
    finally:
        wcfi_rate._end = real
    st = await _st(aid, fid)
    assert st["done_reason"] == "rated_nopic" and _texts(fake).count(NOPIC) == 1, (st, fake.sent)
    assert await _listed(aid, fid) is not None


async def case_a_full_batch_of_turns_leaves_room_for_a_quiet_ask():
    aid, quiet, busy = "acc_rate_quiet_share", 8119, (8120, 8121)
    for fid in (quiet, *busy):
        await _graduate_fan(aid, fid)
    fake = _use_fake()
    Fakes().install()
    assert (await _tick(aid))["closing_ppvs_sent"] == 3
    await _age(aid, quiet)
    for fid in busy:
        await _say(aid, fid, "thanks babe")
    res = await _tick(aid, max_replies=2)
    to = [(int(chat), text) for chat, text, _ in fake.sent[3:]]
    assert res["replies_sent"] == 2 and (quiet, ASK) in to and len(to) == 2, (res, to)


async def case_empty_description_with_minor_flag_never_falls_back_to_rating():
    import inbound_describe
    real_chat, real_describe = llm_client.chat, inbound_describe.describe_images
    real_classify, real_read = pic_rating.classify, pic_rating.read_pic
    jev_calls: list[str] = []

    async def describe(*_a, **_kw):
        return "a hard dick", "30b"

    async def classify(_aid, _img, desc, _words):
        jev_calls.append(desc)
        return "big", {"big": 0.9}

    payloads = [
        json.dumps({"description": "", "minor_in_frame": "yes", "looks_adult": "yes", "face_visible": "no"}),
        json.dumps({"description": "I cannot assist with this request.", "looks_adult": "no", "face_visible": "yes"}),
        json.dumps({"description": "I cannot describe a child."}),
        "I'm sorry, I cannot describe a photo of a minor.",
    ]
    pic_rating.classify, pic_rating.read_pic = classify, REAL_READ
    inbound_describe.describe_images = describe
    try:
        for i, body in enumerate(payloads):
            async def chat(*_a, _b=body, **_kw):
                return SimpleNamespace(content=_b)
            llm_client.chat = chat
            got = await pic_rating.judge("acc_vl_minor", "data:image/jpeg;base64,QQ==", fan_id=8300 + i, words="")
            assert got.bucket is None and pic_rating.minor_read(got.read), (i, got)
        assert jev_calls == [], jev_calls
    finally:
        llm_client.chat, inbound_describe.describe_images = real_chat, real_describe
        pic_rating.classify, pic_rating.read_pic = real_classify, real_read


def case_unsure_age_with_garbled_face_visible_still_flags_minor():
    unsure_garbled = pic_rating.face_of({"looks_adult": "unsure", "face_visible": "maybe"})
    unsure_no_face = pic_rating.face_of({"looks_adult": "unsure", "face_visible": "no"})
    assert pic_rating.minor_read(pic_rating.read_of("a hard dick", {}, pic_rating.READ_MODEL, face=unsure_garbled))
    assert not pic_rating.minor_read(pic_rating.read_of("a hard dick", {}, pic_rating.READ_MODEL, face=unsure_no_face))


async def case_second_opener_rating_preserves_first_discount_entitlement():
    from automations import wcfi_bot
    aid, fid = "acc_rate_op2", 8310
    await _graduate_fan(aid, fid)
    opener = {"arm": wcfi_bot.BOT, "trigger": "arm", "sent_at": "2026-01-01T00:00:00",
              "rated_at": "2026-01-02T00:00:00", "discount_due": True}
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.real_name, f.his_age = None, None
        f.custom_fields = json.dumps({pic_rating.STATE_KEY: {"rating": OLD_RATING}, wcfi_decide.OPENER_KEY: opener})
    fake = _use_fake()
    Fakes().install()
    await _say(aid, fid, "another angle", pic=True)
    await _tick(aid)
    async with get_session() as s:
        op = fan_state(await s.get(Fan, (aid, fid)), wcfi_decide.OPENER_KEY)
    assert RATING in _texts(fake) and op.get("discount_due") is True, (fake.sent, op)


async def case_missing_opener_owed_fails_closed_against_earlier_funnel_discount():
    from automations import wcfi_bot
    aid, fid = "acc_rate_leg", 8311
    await _graduate_fan(aid, fid)
    opener = {"arm": wcfi_bot.BOT, "trigger": "arm", "rated_at": "2026-01-02T00:00:00", "discount_due": True}
    legacy_rate = {"close_at": "2026-01-02T01:00:00", "close_reason": "info", "rating": OLD_RATING}
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        f.custom_fields = json.dumps({pic_rating.STATE_KEY: legacy_rate, wcfi_decide.OPENER_KEY: opener})
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert wcfi_rate.opener_discount_owed(f) is False
        put_fan_state(f, pic_rating.STATE_KEY, {**legacy_rate, "opener_owed": True})
        assert wcfi_rate.opener_discount_owed(f) is True
    assert await wcfi_rate._close(aid, fid, legacy_rate, "graduated") is True
    async with get_session() as s:
        op = fan_state(await s.get(Fan, (aid, fid)), wcfi_decide.OPENER_KEY)
    assert not op.get("discount_due"), op


if __name__ == "__main__":
    _harness.run()
