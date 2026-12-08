#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from _full_ai_fixtures import QUIET, _msg  # noqa: E402
from _full_ai_live_fixtures import LiveOF, live_rows, payload, seed_live, world  # noqa: E402
from _full_ai_live_helpers import clear_pause, fan_row, get_fan  # noqa: E402
from automations import full_ai_live, full_ai_rerate, wcfi_rate  # noqa: E402
from automations.full_ai_decide import Decision  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402

PIC_RAW = json.dumps({"media": [{"type": "photo", "files": {"full": {"url": "https://cdn.example/d.jpg"}}}]})
RATING = "ooo u want another rate 😏\nthis one looks even thicker babe\n9/10 easy"
FIELDS = {"length_band": "6-7in", "girth": "thick", "circumcised": "cut", "state": "hard", "balls": "shaved",
          "pubes": "trimmed", "photo_quality": "clear", "stands_out": ["veins"]}
NEW_DESC = "a close-up of an erect veiny penis in good light"
_RID: dict[str, int] = {}


def _rec(at: str, desc: str = "an older pic, average and soft", bucket: str = "nice") -> dict:
    return {"bucket": bucket, "score": wcfi_rate.SCORES[bucket], "desc": desc,
            "fields": {**FIELDS, "girth": "average", "state": "soft", "stands_out": []}, "at": at}


class Fakes:
    def __init__(self, bucket: str | None = "big"):
        self.bucket = bucket
        self.reads: list[str] = []
        self.jev: list[str] = []

    @contextlib.contextmanager
    def on(self):
        real = (wcfi_rate.keys_ready, wcfi_rate.read_pic, wcfi_rate.classify, wcfi_rate.download_frames)

        async def keys(_aid):
            return True

        async def read(_aid, image, *, fan_id, words, purpose=None):
            self.reads.append(words)
            return wcfi_rate.PicRead(NEW_DESC, dict(FIELDS), wcfi_rate.READ_MODEL)

        async def classify(_aid, image, desc, words):
            self.jev.append(desc)
            if self.bucket is None:
                raise GateError("down")
            return self.bucket, {self.bucket: 0.9}

        async def frames(_client, urls):
            return ["data:image/jpeg;base64,AAAA"]

        def shrink(url, edge):
            return "data:image/jpeg;base64,BBBB"
        real_shrink = wcfi_rate.shrink_data_url
        (wcfi_rate.keys_ready, wcfi_rate.read_pic, wcfi_rate.classify, wcfi_rate.download_frames,
         wcfi_rate.shrink_data_url) = keys, read, classify, frames, shrink
        try:
            yield self
        finally:
            (wcfi_rate.keys_ready, wcfi_rate.read_pic, wcfi_rate.classify,
             wcfi_rate.download_frames) = real
            wcfi_rate.shrink_data_url = real_shrink


async def _fan(aid: str, fan: int, ratings: list[dict] | None) -> None:
    _RID[aid] = await seed_live(aid, {})
    cf = {}
    if ratings:
        cf = {wcfi_rate.STATE_KEY: {"rating": ratings[0], "history": ratings[1:], "done_at": "x",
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
    return fan_state(f, wcfi_rate.STATE_KEY)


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
    assert {k: rr[k] for k in ("pic_id", "bucket", "score", "whole")} == {
        "pic_id": str(mid), "bucket": "big", "score": 9, "whole": True}, rr
    assert rr["record"]["bucket"] == "big" and rr["record"]["desc"] == NEW_DESC[:wcfi_rate.DESC_KEEP], rr
    assert not any("ppv" in p for p in reply["parts"]), reply["parts"]
    st = _st(await get_fan(aid, fan))
    assert st["rating"]["bucket"] == "big" and st["rating"]["desc"] == NEW_DESC[:wcfi_rate.DESC_KEEP], st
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
    assert st["rating"] == old and not st.get("seen"), st


async def case_history_keeps_the_latest_and_three_before():
    aid, fan, mid = "fa_rr_cap", 9104, 91041
    olds = [_rec(f"2026-12-0{d}T10:00:00", desc=f"pic {d}") for d in (4, 3, 2, 1)]
    await _fan(aid, fan, olds)
    _res, _w, row, _ = await _turn(aid, fan, mid)
    assert row.route_row == "rerate", row.route_row
    st = _st(await get_fan(aid, fan))
    assert st["rating"]["desc"] == NEW_DESC and st["history"] == olds[:wcfi_rate.HISTORY_MAX], st["history"]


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
    fakes = Fakes()
    rid = _RID[aid]
    await _msg(aid, fan, mid, "in", "im 17 btw", datetime.utcnow() - timedelta(seconds=30), media_count=1,
               raw_json=PIC_RAW)
    with fakes.on(), world(line="ok:" + RATING) as w:
        res = await full_ai_live.run(aid, payload(fan, mid, rid), run_id=0)
    assert res == {"skipped": "rerate_flagged"} and w.of.sent == [] and fakes.reads == [], res
    f = await get_fan(aid, fan)
    assert f.automation_paused_until > datetime.utcnow() + timedelta(days=29)
    assert wcfi_rate.FLAG_TAG in json.loads(f.tags or "[]")
    st = _st(f)
    assert st["rating"] == old and st["seen"] == [str(mid)], st
    assert await live_rows(aid, fan) == []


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
    assert len(reply["parts"]) >= 2 and reply["cut"]["index"] == 1 and reply["rerate"]["whole"] is False, reply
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


def case_rerate_overrides_only_ordinary_routes():
    def d(route, row):
        return Decision(route, 1, row, frozenset())
    yes = [d("chat", "otherwise"), d("chat", "jev_failed"), d("sext", "sexual_now"), d("sell_now", "sell"),
           d("tease", "tease_price")]
    no = [d("no_send", "promo"), d("no_send", "says_under_18"), d("make_right", "complains_now"),
          d("ai_dare", "asks_if_ai"), d("chat", "stop"), d("chat", "offer_details")]
    assert all(full_ai_rerate.overrides(x) for x in yes) and not any(full_ai_rerate.overrides(x) for x in no)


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
