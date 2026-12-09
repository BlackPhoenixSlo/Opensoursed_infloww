#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

import send_ops  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from _full_ai_fixtures import QUIET, _msg  # noqa: E402
from _full_ai_live_fixtures import LiveOF, live_rows, payload, seed_live, world  # noqa: E402
from _full_ai_live_helpers import clear_pause, fan_row, get_fan  # noqa: E402
from automations import full_ai_live, full_ai_photo, full_ai_rerate, pic_rating, wcfi_decide, wcfi_rate  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, SkipList  # noqa: E402

PIC_RAW = json.dumps({"media": [{"type": "photo", "files": {"full": {"url": "https://cdn.example/d.jpg"}}}]})
RATING = "ooo u want another rate 😏\nthis one looks even thicker babe\n9/10 easy"
FIELDS = {"length_band": "6-7in", "girth": "thick", "circumcised": "cut", "state": "hard", "balls": "shaved",
          "pubes": "trimmed", "photo_quality": "clear", "stands_out": ["veins"]}
NEW_DESC = "a close-up of an erect veiny penis in good light"
_RID: dict[str, int] = {}


def _rec(at: str, desc: str = "an older pic, average and soft", bucket: str = "nice") -> dict:
    return {"bucket": bucket, "score": pic_rating.SCORES[bucket], "desc": desc,
            "fields": {**FIELDS, "girth": "average", "state": "soft", "stands_out": []}, "at": at}


class Fakes:
    def __init__(self, bucket: str | None = "big"):
        self.bucket = bucket
        self.face: dict[str, str] | None = None
        self.reads: list[str] = []
        self.jev: list[str] = []

    @contextlib.contextmanager
    def on(self):
        real = (pic_rating.keys_ready, pic_rating.fetch_image, pic_rating.judge)

        async def keys(_aid):
            return True

        async def fetch(_client, _url):
            return "data:image/jpeg;base64,AAAA"

        async def judge(_aid, _image, *, fan_id, words):
            self.reads.append(words)
            self.jev.append(NEW_DESC)
            return pic_rating.Judged(pic_rating.PicRead(NEW_DESC, dict(FIELDS), pic_rating.READ_MODEL,
                                                        image="data:image/jpeg;base64,TURNED",
                                                        raw={"description": NEW_DESC, **FIELDS}, face=self.face),
                                    self.bucket, {self.bucket: 0.91234} if self.bucket else None)

        pic_rating.keys_ready, pic_rating.fetch_image, pic_rating.judge = keys, fetch, judge
        try:
            yield self
        finally:
            pic_rating.keys_ready, pic_rating.fetch_image, pic_rating.judge = real


send_ops.install(f"sqlite:///{_harness.DB_PATH}")


async def _fan(aid: str, fan: int, ratings: list[dict] | None) -> None:
    _RID[aid] = await seed_live(aid, {})
    cf = {}
    if ratings:
        cf = {pic_rating.STATE_KEY: {"rating": ratings[0], "history": ratings[1:], "done_at": "x",
                                    "done_reason": "full_ai"}}
    await fan_row(aid, fan, custom_fields=json.dumps(cf))


async def _turn(aid, fan, mid, *, body="rate this one", fakes: Fakes | None = None, rid=None, new_dm=True,
                of=None, jev=(QUIET, 1.0)):
    rid = rid or _RID[aid]
    if new_dm:
        await _msg(aid, fan, mid, "in", body, datetime.utcnow() - timedelta(seconds=30), media_count=1,
                   raw_json=PIC_RAW)
    fakes = fakes or Fakes()
    with fakes.on(), world(of, line="ok:" + RATING, jev=jev) as w:
        try:
            res = await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
        except BaseException as e:  # noqa: BLE001 — the case reads it
            res = e
    await clear_pause(aid, fan)
    rows = await live_rows(aid, fan)
    return res, w, (rows[-1] if rows else None), rid


def _st(f) -> dict:
    return fan_state(f, pic_rating.STATE_KEY)


def _writer_prompts(w) -> list[str]:
    return [m["content"] for r in w.writer.requests for m in (r["body"] or {}).get("messages", [])]


async def case_rerate_fires_with_the_comparison_and_saves_the_rating():
    aid, fan, mid = "fa_rr_fire", 9101, 91011
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    fakes = Fakes()
    res, w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    assert row is not None and row.route_row == "rerate" and row.status == "sent", (res, row and row.route_row)
    assert w.jev.calls, "the Router runs first"
    assert fakes.reads == ["rate this one"] and fakes.jev == [NEW_DESC], (fakes.reads, fakes.jev)
    prompts = "\n".join(_writer_prompts(w))
    assert "He already got your rating for an earlier dick pic" in prompts and "you gave it 8.5/10" in prompts
    assert "looks thicker" in prompts, prompts
    sent = [s["text"] for s in w.of.sent]
    assert sent and all("price" not in s for s in w.of.sent), w.of.sent
    reply = json.loads(row.reply_json)
    rr = reply["rerate"]
    assert {k: rr[k] for k in ("pic_id", "bucket", "score")} == {
        "pic_id": str(mid), "bucket": "big", "score": 9}, rr
    assert "whole" not in rr
    assert rr["record"]["bucket"] == "big" and rr["record"]["desc"] == NEW_DESC[:pic_rating.DESC_KEEP], rr
    assert not any("ppv" in p for p in reply["parts"]), reply["parts"]
    st = _st(await get_fan(aid, fan))
    assert st["rating"]["bucket"] == "big" and st["rating"]["desc"] == NEW_DESC[:pic_rating.DESC_KEEP], st
    assert st["rating"]["probs"]["big"] == 0.912 and st["rating"]["read"] == FIELDS, st["rating"]
    assert st["history"] == [old] and st["seen"] == [str(mid)], st
    assert "discount_at" not in st and "discount_due" not in st, st


async def case_unrated_fan_gets_the_normal_reply():
    aid, fan, mid = "fa_rr_new", 9102, 91021
    await _fan(aid, fan, None)
    fakes = Fakes()
    _res, w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    assert row.route_row != "rerate" and row.status == "sent", row.route_row
    assert fakes.reads == [] and w.jev.calls, "no read for a never-rated fan; the Router ran"
    assert "rerate" not in json.loads(row.reply_json)


async def case_not_a_dick_pic_gets_the_normal_reply():
    aid, fan, mid = "fa_rr_face", 9103, 91031
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    fakes = Fakes("not_dick_pic")
    _res, w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    assert row.route_row != "rerate" and row.status == "sent" and w.jev.calls, row.route_row
    assert fakes.jev == [NEW_DESC]
    st = _st(await get_fan(aid, fan))
    assert st["rating"] == old and st["seen"] == [str(mid)], st


async def case_history_keeps_the_latest_and_three_before():
    aid, fan, mid = "fa_rr_cap", 9104, 91041
    olds = [_rec(f"2026-12-0{d}T10:00:00", desc=f"pic {d}") for d in (4, 3, 2, 1)]
    await _fan(aid, fan, olds)
    _res, _w, row, _ = await _turn(aid, fan, mid)
    assert row.route_row == "rerate", row.route_row
    st = _st(await get_fan(aid, fan))
    assert st["rating"]["desc"] == NEW_DESC and st["history"] == olds[:pic_rating.HISTORY_MAX], st["history"]


async def case_replay_and_a_seen_pic_never_rerate_twice():
    aid, fan, mid = "fa_rr_once", 9105, 91051
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    fakes = Fakes()
    _res, w, row, rid = await _turn(aid, fan, mid, fakes=fakes)
    assert row.route_row == "rerate" and len(w.of.sent) >= 1
    res, w2, _row, _ = await _turn(aid, fan, mid, fakes=fakes, rid=rid, new_dm=False)
    assert res == {"skipped": "no_turn"} and w2.of.sent == [] and len(fakes.reads) == 1, res
    assert len(await live_rows(aid, fan)) == 1
    mid2 = mid + 1
    await _msg(aid, fan, mid2, "in", "same pic again", datetime.utcnow() - timedelta(seconds=20),
               media_count=1, raw_json=PIC_RAW)
    await wcfi_rate._merge(aid, fan, {"seen": [*_st(await get_fan(aid, fan))["seen"], str(mid2)]})
    _res, _w3, row3, _ = await _turn(aid, fan, mid2, fakes=fakes, rid=rid, new_dm=False)
    assert row3.route_row != "rerate" and len(fakes.reads) == 1, row3.route_row


async def case_under_18_words_pause_tag_and_send_nothing():
    aid, fan, mid = "fa_rr_minor", 9106, 91061
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    rid = _RID[aid]
    at = datetime.utcnow() - timedelta(seconds=30)
    await _msg(aid, fan, mid, "in", "im 17 btw", at)
    await _msg(aid, fan, mid + 1, "out", "", at + timedelta(seconds=1), automation_kind="image_reply")
    await _msg(aid, fan, mid + 2, "out", "welcome", at + timedelta(seconds=2), automation_kind=full_ai_live.WELCOME)
    await _msg(aid, fan, mid + 3, "in", "here", at + timedelta(seconds=3), media_count=1, raw_json=PIC_RAW)
    fakes = Fakes()
    vision = []
    real = full_ai_photo.describe_turn

    async def describe(*args):
        vision.append(args)

    full_ai_photo.describe_turn = describe
    try:
        with fakes.on(), world(line="ok:" + RATING) as w:
            res = await full_ai_live.run(aid, payload(fan, mid + 3, rid), run_id=0)
    finally:
        full_ai_photo.describe_turn = real
    assert res == {"skipped": "rerate_flagged"} and not w.of.sent and not fakes.reads, res
    assert not vision and not w.jev.calls and not w.writer.requests
    f = await get_fan(aid, fan)
    assert f.automation_paused_until is not None and f.automation_paused_until > datetime.utcnow() + timedelta(days=29)
    assert pic_rating.FLAG_TAG in json.loads(f.tags or "[]")
    st = _st(f)
    assert st["rating"] == old and st["done_reason"] == pic_rating.FLAGGED_MINOR, st
    async with get_session() as s:
        assert await s.get(SkipList, (aid, fan)) is not None
    [row] = await live_rows(aid, fan)
    assert (row.route, row.route_row, row.status) == ("no_send", "rerate_flagged", "no_send")
    await clear_pause(aid, fan)
    at = datetime.utcnow() - timedelta(seconds=10)
    await _msg(aid, fan, mid + 4, "out", "bye", at)
    await _msg(aid, fan, mid + 5, "in", "hi again", at + timedelta(seconds=1))
    res, w2, _, _ = await _turn(aid, fan, mid + 5, fakes=fakes, new_dm=False)
    assert res == {"skipped": "no_turn"} and not w2.of.sent and not w2.jev.calls, res
    async with get_session() as s:
        stored = await s.get(Fan, (aid, fan))
        stored.tags = "[]"
    res, w3, row, _ = await _turn(aid, fan, mid + 5, fakes=fakes, new_dm=False)
    assert row.status == "sent" and w3.of.sent, res


async def case_photo_that_may_show_a_minor_pauses_and_sends_nothing():
    aid, fan, mid = "fa_rr_minor_face", 9108, 91081
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    fakes = Fakes()
    fakes.face = {"face_visible": "yes", "face_and_dick_same_photo": "yes", "looks_adult": "unsure",
                  "expression": "smile", "beard": "none", "hair": "short"}
    res, w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    assert res == {"skipped": "rerate_flagged"} and not w.of.sent and not w.writer.requests, res
    f = await get_fan(aid, fan)
    st = _st(f)
    assert pic_rating.FLAG_TAG in json.loads(f.tags or "[]") and st["done_reason"] == pic_rating.FLAGGED_MINOR, st
    assert st["rating"] == old and "looks_adult" not in (f.custom_fields or ""), st


async def case_text_only_time_keeps_the_normal_reply():
    aid, fan, mid = "fa_rr_text_time", 9120, 91201
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    await _msg(aid, fan, mid, "in", "see u at 16:00", datetime.utcnow() - timedelta(seconds=30))
    res, w, row, _ = await _turn(aid, fan, mid, new_dm=False)
    assert row is not None and row.status == "sent" and w.of.sent, res
    assert _st(await get_fan(aid, fan))["done_reason"] == "full_ai"


async def case_photo_unavailable_does_not_mute_full_ai_after_pause():
    aid, fan, mid = "fa_rr_unavailable", 9121, 91211
    await _fan(aid, fan, None)
    async with get_session() as s:
        await pic_rating.flag_fan(s, aid, fan, datetime.utcnow() - timedelta(days=31))
    await _msg(aid, fan, mid, "in", "hey again", datetime.utcnow() - timedelta(seconds=30))
    res, w, row, _ = await _turn(aid, fan, mid, new_dm=False)
    assert row is not None and row.status == "sent" and w.of.sent, res


async def case_flag_off_is_the_normal_reply():
    aid, fan, mid = "fa_rr_off", 9107, 91071
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    fakes = Fakes()
    os.environ["FULL_AI_RERATE"] = "0"
    try:
        _res, _w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    finally:
        os.environ.pop("FULL_AI_RERATE", None)
    assert row.route_row != "rerate" and fakes.reads == [], row.route_row


async def case_writer_leak_falls_through_to_the_normal_reply():
    aid, fan, mid = "fa_rr_leak", 9108, 91081
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    rid = _RID[aid]
    await _msg(aid, fan, mid, "in", "rate", datetime.utcnow() - timedelta(seconds=30), media_count=1,
               raw_json=PIC_RAW)
    with Fakes().on(), world(line="ok:WHAT YOU SEE: " + NEW_DESC, jev=(QUIET, 1.0)) as w:
        await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
    rows = await live_rows(aid, fan)
    assert len(rows) == 1 and rows[0].route_row != "rerate", rows
    reply = json.loads(rows[0].reply_json)
    assert reply["rerate_dropped"]["reason"] and "rerate" not in reply, rows[0].reply_json
    assert w.jev.calls
    assert _st(await get_fan(aid, fan))["rating"]["desc"] != NEW_DESC


async def case_promo_from_the_router_sends_nothing():
    aid, fan, mid = "fa_rr_promo", 9109, 91091
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    _res, w, row, _ = await _turn(aid, fan, mid, body="sub to my page", jev=({**QUIET, "promo": 0.95}, 1.0))
    assert (row.route, row.route_row, row.status) == ("no_send", "promo", "no_send"), (row.route, row.route_row)
    assert w.of.sent == [] and w.writer.requests == [], w.of.sent
    st = _st(await get_fan(aid, fan))
    assert st["rating"] == old and not st.get("seen"), st


async def case_cut_burst_saves_nothing_and_leaves_the_pic_unseen():
    aid, fan, mid = "fa_rr_cut", 9110, 91101
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])

    def boom(call, _text):
        if call == 2:
            raise RuntimeError("test: OF down")
    _res, w, row, _ = await _turn(aid, fan, mid, of=LiveOF(before=boom))
    reply = json.loads(row.reply_json)
    assert row.route_row == "rerate" and row.status == "sent" and len(w.of.sent) == 1, (row.status, w.of.sent)
    assert len(reply["parts"]) >= 2 and reply["cut"]["index"] == 1 and "whole" not in reply["rerate"], reply
    st = _st(await get_fan(aid, fan))
    assert st["rating"] == old and not st.get("seen"), st


async def case_crash_mid_burst_saves_nothing_on_retry():
    aid, fan, mid = "fa_rr_crash1", 9111, 91111
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])

    def die(call, _text):
        if call == 1:
            raise asyncio.CancelledError()
    res, w, row, rid = await _turn(aid, fan, mid, of=LiveOF(after=die))
    assert isinstance(res, asyncio.CancelledError) and row.status == "sending", (res, row.status)
    await _msg(aid, fan, mid + 50, "out", f"<p>{w.of.sent[0]['text']}</p>", datetime.utcnow())
    res, w2, row, _ = await _turn(aid, fan, mid, rid=rid, new_dm=False)
    assert res == {"skipped": "no_turn"} and w2.of.sent == [] and row.status == "unconfirmed", res
    st = _st(await get_fan(aid, fan))
    assert st["rating"] == old and not st.get("seen"), st


async def case_crash_after_the_burst_saves_on_retry_without_a_resend():
    aid, fan, mid = "fa_rr_crash2", 9112, 91121
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    real = full_ai_live._after_burst

    async def die(*_a, **_k):
        raise asyncio.CancelledError()
    full_ai_live._after_burst = die
    try:
        res, w, row, rid = await _turn(aid, fan, mid)
    finally:
        full_ai_live._after_burst = real
    assert isinstance(res, asyncio.CancelledError) and row.status == "sending", (res, row.status)
    pending = json.loads(row.reply_json)["rerate"]
    assert pending["record"]["bucket"] == "big" and "whole" not in pending, pending
    assert len(w.of.sent) == len(json.loads(row.reply_json)["parts"]) and _st(await get_fan(aid, fan))["rating"] == old
    res, w2, row, _ = await _turn(aid, fan, mid, rid=rid, new_dm=False)
    assert res == {"skipped": "no_turn"} and w2.of.sent == [] and row.status == "unconfirmed", res
    st = _st(await get_fan(aid, fan))
    assert st["rating"] == pending["record"] and st["history"] == [old] and st["seen"] == [str(mid)], st
    assert await full_ai_rerate.reconcile(aid, fan) == 0, "pic id already seen: reconciled once"


async def case_nonsending_turns_reuse_the_same_photo_verdict():
    for fan, bucket in ((9113, "big"), (9114, "not_dick_pic"), (9115, None)):
        aid, mid = f"fa_rr_cache_{fan}", fan * 10
        await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
        fakes = Fakes(bucket)
        promo = ({**QUIET, "promo": 0.95}, 1.0)
        _, _, first, rid = await _turn(aid, fan, mid, fakes=fakes, jev=promo)
        await _msg(aid, fan, mid + 1, "in", "hello again", datetime.utcnow() - timedelta(seconds=10))
        _, _, second, _ = await _turn(aid, fan, mid + 1, fakes=fakes, jev=promo, rid=rid, new_dm=False)
        assert first.status == second.status == "no_send", (first.status, second.status)
        assert len(fakes.reads) == 1, (bucket, fakes.reads)
        if bucket == "big":
            cached = _st(await get_fan(aid, fan))["rerate_verdicts"][str(mid)]["read"]
            assert "image" not in cached and cached["desc"] == NEW_DESC, cached


async def case_a_cached_read_from_before_the_age_gate_is_read_again():
    for fan, face, route in ((9118, None, "rerate"),
                             (9119, {"face_visible": "yes", "face_and_dick_same_photo": "yes",
                                     "looks_adult": "no"}, None)):
        aid, mid = f"fa_rr_oldcache_{fan}", fan * 10
        await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
        old = {"at": datetime.utcnow().isoformat(), "tries": 1, "bucket": "big",
               "read": {"desc": "an old read", "fields": dict(FIELDS), "model": pic_rating.READ_MODEL}}
        await pic_rating.update_state(aid, fan, lambda f, old=old, mid=mid: {
            pic_rating.STATE_KEY: {"rerate_verdicts": {str(mid): old}}})
        fakes = Fakes()
        fakes.face = face
        res, w, row, _ = await _turn(aid, fan, mid, fakes=fakes)
        assert fakes.reads == ["rate this one"], (fan, fakes.reads)
        if route:
            assert row.route_row == route and row.status == "sent", (res, row.route_row)
        else:
            assert res == {"skipped": "rerate_flagged"} and not w.of.sent, res


async def case_seen_in_the_opener_lane_is_also_seen_by_full_ai():
    aid, fan, mid = "fa_rr_opener_seen", 9116, 91161
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    await pic_rating.update_state(aid, fan, lambda f: {
        wcfi_decide.OPENER_KEY: pic_rating.seen_patch(f, mid, wcfi_decide.OPENER_KEY)})
    fakes = Fakes()
    _, _, row, _ = await _turn(aid, fan, mid, fakes=fakes)
    assert row.route_row != "rerate" and not fakes.reads, row.route_row


async def case_claimed_photo_is_never_rerated_on_a_new_anchor():
    aid, fan, mid = "fa_rr_new_anchor", 9117, 91171
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    fakes = Fakes()

    def die(call, _text):
        if call == 1:
            raise asyncio.CancelledError()

    res, _, row, rid = await _turn(aid, fan, mid, fakes=fakes, of=LiveOF(after=die))
    assert isinstance(res, asyncio.CancelledError) and row.status == "sending", (res, row.status)
    at = datetime.utcnow() - timedelta(seconds=10)
    for i, part in enumerate(json.loads(row.reply_json)["parts"]):
        await _msg(aid, fan, mid + 100 + i, "out", part["text"], at, automation_kind="image_reply")
    await _msg(aid, fan, mid + 1, "in", "anyway", datetime.utcnow() - timedelta(seconds=5))
    _, _, row2, _ = await _turn(aid, fan, mid + 1, fakes=fakes, rid=rid, new_dm=False)
    assert row2.route_row != "rerate" and len(fakes.reads) == 1, (row2.route_row, fakes.reads)
    assert _st(await get_fan(aid, fan))["rating"] == old


async def case_legacy_unconfirmed_rerate_reservation_also_blocks_a_retry():
    aid, fan, mid = "fa_rr_old_ledger", 9118, 91181
    old = _rec("2026-12-01T10:00:00")
    await _fan(aid, fan, [old])
    real = full_ai_live._dm

    async def prior_sender(client, look, text, *, ledger_anchor=None, **kw):
        return await real(client, look, text, **kw)

    def die(call, _text):
        if call == 1:
            raise asyncio.CancelledError()

    full_ai_live._dm = prior_sender
    try:
        res, _, row, rid = await _turn(aid, fan, mid, of=LiveOF(after=die))
    finally:
        full_ai_live._dm = real
    assert isinstance(res, asyncio.CancelledError) and row.status == "sending", (res, row.status)
    await _msg(aid, fan, mid + 1, "in", "anyway", datetime.utcnow() - timedelta(seconds=5))
    _, _, row2, _ = await _turn(aid, fan, mid + 1, rid=rid, new_dm=False)
    assert row2.route_row != "rerate" and _st(await get_fan(aid, fan))["rating"] == old


async def case_an_older_turn_pic_then_a_text_only_age_turn_never_reads_or_rerates():
    aid, fan, mid = "fa_rr_old_pic_age", 9122, 91221
    await _fan(aid, fan, [_rec("2026-12-01T10:00:00")])
    at = datetime.utcnow() - timedelta(seconds=60)
    await _msg(aid, fan, mid, "in", "rate this", at, media_count=1, raw_json=PIC_RAW)
    await _msg(aid, fan, mid + 1, "out", "hmm later babe", at + timedelta(seconds=1),
               automation_kind=full_ai_live.KIND)
    await _msg(aid, fan, mid + 2, "in", "im 17 btw", at + timedelta(seconds=2))
    fakes = Fakes()
    res, w, row, _ = await _turn(aid, fan, mid + 2, fakes=fakes, new_dm=False,
                                 jev=({**QUIET, "says_under_18": 0.99}, 1.0))
    assert not fakes.reads and not w.of.sent and not w.writer.requests, res
    assert (row.status, row.route_row) == ("no_send", "says_under_18"), (row.status, row.route_row)
    assert "rerate" not in json.loads(row.reply_json)


def case_screen_picks_the_newest_unseen_pic_in_his_run():
    from types import SimpleNamespace as N
    def m(mid, direction="in", pic=True):
        return N(message_id=mid, direction=direction, media_count=1 if pic else 0,
                 raw_json=PIC_RAW if pic else "{}", body="x", automation_kind=None)
    rows = [m(1), m(2, "out", False), m(3), m(4, pic=False)]
    assert full_ai_rerate._pic(rows, set()) == 2
    assert full_ai_rerate._pic(rows, {"3"}) is None
    assert full_ai_rerate._pic([m(1, "out", False)], set()) is None


_harness.run()
