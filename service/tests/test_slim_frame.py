#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import sqlite3  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import create_engine, select  # noqa: E402

import messages_unsent  # noqa: E402
from db.models import raw_json_merge  # noqa: E402
from automations import full_ai_settle  # noqa: E402
from inbound_describe import _MAX_IMAGES, _still_urls  # noqa: E402
from of_shapes import MAX_STILLS, giphy_dm_id, has_video, queue_id, reply_to_id, slim_frame  # noqa: E402

CDN = "https://cdn2.onlyfans.com/files/a/b/c/{}.jpg?Tag=2&Policy=" + "x" * 300
FROM = {"id": 4242, "name": "Fan", "username": "u4242", "avatar": CDN.format("av"), "isVerified": False}
PHOTO = {"id": 11, "type": "photo", "canView": True, "convertedToVideo": False,
         "files": {"full": {"url": CDN.format("full"), "width": 1440, "height": 1920},
                   "thumb": {"url": CDN.format("thumb"), "width": 300, "height": 300},
                   "preview": {"url": CDN.format("prev"), "width": 960, "height": 1280}}}
VIDEO_POSTER = {"id": 12, "type": "video", "files": {"full": {"url": CDN.format("v").replace(".jpg", ".mp4")},
                                                     "preview": {"url": CDN.format("poster")}}}
VIDEO_BARE = {"id": 13, "type": "video", "files": {"full": {"url": CDN.format("v2").replace(".jpg", ".mp4")}}}
AUDIO = {"id": 14, "type": "audio", "files": {"full": {"url": CDN.format("a").replace(".jpg", ".mp3")}}}
LOOSE = {"id": 15, "type": "photo", "url": CDN.format("loose")}
GIF = {"id": 16, "type": "gif", "files": {"full": {"url": CDN.format("g").replace(".jpg", ".mp4")},
                                          "thumb": {"url": CDN.format("gthumb")}}}

BASE = {"id": 900001, "text": "<p>hey</p>", "price": 0, "isTip": False, "isOpened": True, "isFree": True,
        "isNew": True, "mediaCount": 0, "createdAt": "2026-11-30T21:00:00+00:00", "fromUser": FROM,
        "responseType": "message", "previews": [], "lockedText": False, "media": []}


def F(**kw) -> dict:
    return {**BASE, **kw}


FRAMES = [
    ("plain text", F()),
    ("blast copy int qid", F(queueId=7712345, isFromQueue=True)),
    ("blast copy str qid", F(queueId="7712346", isFromQueue=True)),
    ("bool qid", F(queueId=True)),
    ("junk qid", F(queueId="abc")),
    ("null qid", F(queueId=None)),
    ("giphy dm", F(giphyId="xT9IgG50Fb7Mi0prBC", media=[])),
    ("giphy no media key", {k: v for k, v in F(giphyId="xT9IgG50Fb7Mi0prBC").items() if k != "media"}),
    ("giphy with media", F(giphyId="abc", media=[PHOTO], mediaCount=1)),
    ("blank giphy", F(giphyId="  ")),
    ("quote reply", F(replyToMessage={"id": 501, "text": "for u", "media": [VIDEO_BARE, PHOTO],
                                      "fromUser": FROM})),
    ("reply id str", F(replyToMessageId="601")),
    ("reply both", F(replyToMessage={"id": 77, "text": "x"}, replyToMessageId=99)),
    ("reply junk", F(replyToMessage={"id": "nope"}, replyToMessageId=0)),
    ("photo", F(media=[PHOTO], mediaCount=1)),
    ("video poster", F(media=[VIDEO_POSTER], mediaCount=1)),
    ("video no poster", F(media=[VIDEO_BARE], mediaCount=1)),
    ("audio", F(media=[AUDIO], mediaCount=1)),
    ("loose url", F(media=[LOOSE], mediaCount=1)),
    ("gif media", F(media=[GIF], mediaCount=1)),
    ("six photos", F(media=[{**PHOTO, "id": i} for i in range(6)], mediaCount=6)),
    ("mixed past cap", F(media=[AUDIO, PHOTO, VIDEO_BARE, PHOTO, PHOTO, VIDEO_POSTER, PHOTO], mediaCount=7)),
    ("media junk items", F(media=[None, "x", 3, PHOTO])),
    ("media not list", F(media={"id": 1})),
    ("everything", F(queueId=88, giphyId="g", replyToMessageId=5, media=[VIDEO_POSTER, PHOTO])),
]


def _readers(frame: dict, raw: str | None) -> dict:
    media = frame.get("media") if isinstance(frame.get("media"), list) else []
    return {
        "queue_id": queue_id(frame),
        "unsent_qid": messages_unsent._queue_id_of(raw),
        "giphy": giphy_dm_id(frame),
        "reply": reply_to_id(frame),
        "stills": _still_urls(media),
        "settle_mass": full_ai_settle._mass(SimpleNamespace(mass_run_id=None, raw_json=raw)),
    }


_SQL = {
    "like_qid": "SELECT ? LIKE '%queueId%'",
    "like_qid_quoted": "SELECT ? LIKE '%\"queueId\"%'",
    "json_qid": "SELECT json_extract(?, '$.queueId')",
    "like_giphy": "SELECT ? LIKE '%giphyId%'",
}


def _sql(db: sqlite3.Connection, raw: str | None, frame: dict) -> dict:
    out = {k: db.execute(q, (raw,)).fetchone()[0] for k, q in _SQL.items()}
    qid = queue_id(frame)
    if qid is not None:
        out["like_this_qid"] = db.execute("SELECT ? LIKE ?", (raw, f"%{qid}%")).fetchone()[0]
    return out


def case_inbound_slim_reads_like_the_full_frame():
    db = sqlite3.connect(":memory:")
    for name, frame in FRAMES:
        full_raw = json.dumps(frame)
        slim_raw = slim_frame(frame, inbound=True)
        slim = json.loads(slim_raw) if slim_raw else {}
        assert _readers(slim, slim_raw) == _readers(frame, full_raw), (name, slim_raw)
        got, want = _sql(db, slim_raw, frame), _sql(db, full_raw, frame)
        if queue_id(frame) is not None:
            assert got == {**want, "like_giphy": got["like_giphy"]}, (name, got, want)
        else:
            assert got["json_qid"] is None, (name, got)
        if giphy_dm_id(frame) is not None:
            assert got["like_giphy"] == 1, (name, got)


def case_outbound_drops_media_keeps_ids():
    for name, frame in FRAMES:
        slim_raw = slim_frame(frame, inbound=False)
        slim = json.loads(slim_raw) if slim_raw else {}
        assert slim.get("media", []) == [], (name, slim)
        assert (queue_id(slim), giphy_dm_id(slim), reply_to_id(slim)) == (
            queue_id(frame), giphy_dm_id(frame), reply_to_id(frame)), (name, slim)


def case_has_video_matches_when_every_video_has_a_poster():
    for name, frame in FRAMES:
        media = frame.get("media") if isinstance(frame.get("media"), list) else []
        if any(m is VIDEO_BARE for m in media) or len(media) > MAX_STILLS:
            continue
        slim = json.loads(slim_frame(frame, inbound=True) or "{}")
        assert has_video(slim.get("media", [])) == has_video(media), name


def case_nothing_to_keep_is_none():
    for frame in (F(), F(queueId=True), F(giphyId="  "), F(media=[AUDIO, VIDEO_BARE]), {}, None, "x", []):
        assert slim_frame(frame, inbound=True) is None, frame
    assert slim_frame(F(media=[PHOTO]), inbound=False) is None


def case_fat_outbound_ppv_slims_small():
    ppv = F(queueId=7712345, isFromQueue=True, price=25, isOpened=False, mediaCount=6, fromUser={"id": 1},
            media=[{**PHOTO, "id": i} for i in range(6)], previews=list(range(6)),
            replyToMessage={"id": 1234567890123, "media": [PHOTO]}, text="<p>" + "x" * 2000 + "</p>")
    raw = slim_frame(ppv, inbound=False)
    assert len(json.dumps(ppv)) > 5000 and len(raw) < 200, (len(json.dumps(ppv)), raw)
    assert json.loads(raw) == {"queueId": 7712345, "replyToMessage": {"id": 1234567890123}}, raw


def case_bad_media_url_is_skipped_not_raised():
    for bad in (123, ["x"], "u" * 5000):
        assert slim_frame(F(queueId=9, media=[{"type": "photo", "url": bad}]), inbound=True) == '{"queueId": 9}', bad


def case_slim_reply_overrides_legacy_alias_on_merge():
    stills = json.loads(slim_frame(F(media=[PHOTO]), inbound=True))["media"]
    legacy = {"replyToMessage": {"id": 42, "text": "x"}, "media": stills}
    slim = slim_frame(F(replyToMessageId=43, giphyId="g", media=[]), inbound=False)
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE messages (raw_json TEXT)")
        conn.exec_driver_sql("INSERT INTO messages VALUES (?)", (json.dumps(legacy),))
        merged = json.loads(conn.scalar(select(raw_json_merge(slim))))
    assert reply_to_id(merged) == 43, merged
    assert merged["giphyId"] == "g" and merged["media"] == stills, merged
    assert giphy_dm_id(merged) is None, merged


def case_inbound_cap_matches_describe():
    assert MAX_STILLS == _MAX_IMAGES


_harness.run()
