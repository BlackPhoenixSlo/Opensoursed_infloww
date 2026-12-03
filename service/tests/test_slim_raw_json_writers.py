#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

import event_transcoder as et  # noqa: E402
import webhook_dispatch  # noqa: E402
from automations import scrape_chats  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message  # noqa: E402

_AID = "9999301"
_OWN = _AID
PHOTO = {"id": 11, "type": "photo", "files": {"full": {"url": "https://cdn.example/full.jpg"},
                                              "thumb": {"url": "https://cdn.example/thumb.jpg"}}}


async def _noop(*a, **k):
    return None


webhook_dispatch.on_inbound_message = _noop  # type: ignore[assignment]
webhook_dispatch.on_inbound_image = _noop    # type: ignore[assignment]
webhook_dispatch.on_inbound_tip = _noop      # type: ignore[assignment]


async def _seed() -> None:
    async with get_session() as s:
        if await s.get(Account, _AID) is None:
            s.add(Account(id=_AID))


def _dm(fan: int, mid: int, **kw) -> dict:
    m = {"id": mid, "text": "<p>hi</p>", "price": 0, "isTip": False, "fromUser": {"id": fan, "name": "F"},
         "createdAt": "2026-11-30T21:00:00+00:00", "responseType": "message", **kw}
    return {"api2_chat_message": m, "__account_id": _AID}


def _echo(fan: int, mid: int, **kw) -> dict:
    m = {"id": mid, "text": "<p>on it</p>", "price": 0, "isTip": False, "isFromQueue": False,
         "chatUserId": fan, "toUser": {"id": fan}, "createdAt": "2026-11-30T21:00:00+00:00", **kw}
    return {"api2_chat_message": m, "__account_id": _AID}


async def _raw(fan: int, mid: int):
    async with get_session() as s:
        return (await s.execute(select(Message.raw_json).where(
            Message.account_id == _AID, Message.fan_id == fan, Message.message_id == mid))).scalar_one()


async def _set_raw(fan: int, mid: int, raw: str | None) -> None:
    async with get_session() as s:
        await s.execute(update(Message).where(
            Message.account_id == _AID, Message.fan_id == fan, Message.message_id == mid).values(raw_json=raw))


async def case_ws_inbound_stores_slim_then_merges():
    await _seed()
    fan, mid = 81001, 5_100_001
    await et.transcode(_dm(fan, mid, media=[PHOTO], mediaCount=1, replyToMessage={"id": 42, "text": "x"}))
    assert json.loads(await _raw(fan, mid)) == {
        "replyToMessage": {"id": 42}, "media": [{"type": "photo", "url": "https://cdn.example/full.jpg"}]}
    await et.transcode(_dm(fan, mid, media=[PHOTO], mediaCount=1, replyToMessageId=43, queueId=9))
    assert json.loads(await _raw(fan, mid)) == {
        "replyToMessage": {"id": 43}, "queueId": 9, "media": [{"type": "photo", "url": "https://cdn.example/full.jpg"}]}
    await et.transcode(_dm(fan, mid, text="<p>edited</p>"))
    assert json.loads(await _raw(fan, mid))["queueId"] == 9, "an empty frame never nulls"


async def case_ws_partial_media_preserves_stills():
    await _seed()
    fan, mid = 81005, 5_100_005
    other = {"type": "photo", "url": "https://cdn.example/other.jpg"}
    await et.transcode(_dm(fan, mid, media=[PHOTO, other], mediaCount=2))
    before = json.loads(await _raw(fan, mid))["media"]
    await et.transcode(_dm(fan, mid, media=[other], mediaCount=1, queueId=9))
    assert json.loads(await _raw(fan, mid)) == {"media": before, "queueId": 9}


async def case_ws_slim_still_replaces_legacy_videos():
    await _seed()
    fan, mid = 81007, 5_100_007
    await et.transcode(_dm(fan, mid))
    videos = [{"id": i, "type": "video", "files": {"full": {"url": f"https://cdn.example/{i}.mp4"}}}
              for i in (1, 2)]
    await _set_raw(fan, mid, json.dumps({"media": videos, "queueId": 7}))
    await et.transcode(_dm(fan, mid, media=[PHOTO], mediaCount=1, queueId=9))
    assert json.loads(await _raw(fan, mid)) == {
        "media": [{"type": "photo", "url": "https://cdn.example/full.jpg"}], "queueId": 9}


async def case_ws_giphy_projection_preserves_stills():
    await _seed()
    fan, mid = 81006, 5_100_006
    await et.transcode(_dm(fan, mid, media=[PHOTO], mediaCount=1, replyToMessageId=42))
    before = json.loads(await _raw(fan, mid))["media"]
    await et.transcode(_dm(fan, mid, media=[], giphyId="g", replyToMessageId=43))
    assert json.loads(await _raw(fan, mid)) == {"media": before, "replyToMessage": {"id": 43}, "giphyId": "g"}


async def case_ws_inbound_merges_into_old_full_and_bad_rows():
    await _seed()
    fan, mid = 81002, 5_100_002
    await et.transcode(_dm(fan, mid))
    assert await _raw(fan, mid) is None
    full = json.dumps({"id": mid, "text": "old", "fromUser": {"id": fan}, "queueId": 7})
    await _set_raw(fan, mid, full)
    await et.transcode(_dm(fan, mid))
    assert await _raw(fan, mid) == full
    await et.transcode(_dm(fan, mid, giphyId="g1", media=[]))
    got = json.loads(await _raw(fan, mid))
    assert got["giphyId"] == "g1" and got["queueId"] == 7 and got["text"] == "old", got
    await _set_raw(fan, mid, '{"queueId": 555')
    await et.transcode(_dm(fan, mid, giphyId="g2", media=[]))
    assert json.loads(await _raw(fan, mid)) == {"giphyId": "g2", "media": []}


async def case_echo_stores_slim_without_media():
    await _seed()
    fan, mid = 81003, 5_100_003
    await et.transcode(_echo(fan, mid, media=[PHOTO], mediaCount=1, price=10, replyToMessageId=77))
    assert json.loads(await _raw(fan, mid)) == {"replyToMessage": {"id": 77}}


async def case_scrape_stores_slim_and_merges():
    await _seed()
    fan, mid_in, mid_out = 81004, 5_100_004, 5_100_005
    inbound = {"id": mid_in, "text": "hi", "fromUser": {"id": fan}, "media": [PHOTO], "mediaCount": 1,
               "createdAt": "2026-11-30T21:00:00+00:00"}
    outbound = {"id": mid_out, "text": "ppv", "fromUser": {"id": int(_OWN)}, "media": [PHOTO], "mediaCount": 1,
                "price": 10, "queueId": 333, "isFromQueue": True, "createdAt": "2026-11-30T21:01:00+00:00"}
    await scrape_chats.upsert_message(_AID, fan, _OWN, inbound)
    await scrape_chats.upsert_message(_AID, fan, _OWN, outbound)
    assert json.loads(await _raw(fan, mid_in)) == {"media": [{"type": "photo", "url": "https://cdn.example/full.jpg"}]}
    assert json.loads(await _raw(fan, mid_out)) == {"queueId": 333}
    await scrape_chats.upsert_message(_AID, fan, _OWN, {**outbound, "queueId": None, "replyToMessageId": 9})
    assert json.loads(await _raw(fan, mid_out)) == {"queueId": 333, "replyToMessage": {"id": 9}}
    await scrape_chats.save_thread_page(_AID, fan, _OWN, [{**inbound, "replyToMessageId": 10}], peek_head=True)
    assert json.loads(await _raw(fan, mid_in)) == {
        "media": [{"type": "photo", "url": "https://cdn.example/full.jpg"}], "replyToMessage": {"id": 10}}
    await scrape_chats.save_thread_page(_AID, fan, _OWN, [{**inbound, "media": []}], peek_head=True)
    assert json.loads(await _raw(fan, mid_in))["replyToMessage"]["id"] == 10, "peek_head UPDATE never nulls"


_harness.run()
