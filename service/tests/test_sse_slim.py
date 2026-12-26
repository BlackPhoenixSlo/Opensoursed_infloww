#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import json  # noqa: E402
from pathlib import Path  # noqa: E402

import events  # noqa: E402
import events_wire as ew  # noqa: E402
import push_notice  # noqa: E402

FIX = Path(__file__).resolve().parents[2] / "app/lib/__fixtures__/of"


def case_slim_chat_message_shrinks_real_fixture_and_preserves_ui_fields():
    thread = json.loads((FIX / "messages-thread.json").read_text())["list"]
    user = next(iter(json.loads((FIX / "messages-users-list.json").read_text()).values()))
    raw_msg = {**next(m for m in thread if m.get("media")), "fromUser": user}
    raw_ev = {"api2_chat_message": raw_msg, "__account_id": "1001"}

    slim_ev = ew.slim_sse_event(raw_ev)
    raw_bytes = len(json.dumps(raw_ev).encode())
    slim_bytes = len(json.dumps(slim_ev, separators=(",", ":")).encode())
    assert slim_bytes < raw_bytes * 0.35, (slim_bytes, raw_bytes)

    msg = slim_ev["api2_chat_message"]
    assert msg["id"] == raw_msg["id"]
    assert msg["text"] == raw_msg["text"]
    assert set(msg["fromUser"]) <= {"id", "name", "displayName", "username", "avatar"}
    assert msg["fromUser"]["id"] == user["id"]
    m0 = msg["media"][0]
    assert m0["files"]["thumb"]["url"] == raw_msg["media"][0]["files"]["thumb"]["url"]
    assert m0["files"]["full"]["url"] == raw_msg["media"][0]["files"]["full"]["url"]
    assert "squarePreview" not in m0["files"]
    assert "videoSources" not in m0
    assert push_notice.notices_for(slim_ev)


def case_slim_media_preserves_fallbacks_drm_and_video_sources():
    only_sq = {
        "id": 1, "type": "photo", "canView": True, "isReady": True,
        "files": {"squarePreview": {"url": "https://cdn/sq.jpg", "width": 960}, "source": {"url": "https://cdn/src.jpg"}},
    }
    s1 = ew.slim_media(only_sq)
    assert s1["files"]["squarePreview"] == {"url": "https://cdn/sq.jpg"}
    assert s1["files"]["source"] == {"url": "https://cdn/src.jpg"}

    drm_vid = {
        "id": 2, "type": "video", "canView": True, "isReady": True, "duration": 15,
        "files": {
            "thumb": {"url": "https://cdn/th.jpg", "width": 300},
            "preview": {"url": "https://cdn/pv.jpg", "options": [{"url": "https://cdn/f1.jpg", "width": 100}]},
            "drm": {"manifest": {"hls": "https://cdn/m.m3u8", "dash": "https://cdn/m.mpd"}, "signature": {"secret": "x"}},
        },
        "videoSources": {"720": "https://cdn/720.mp4", "240": None},
    }
    s2 = ew.slim_media(drm_vid)
    assert s2["files"]["preview"]["options"] == [{"url": "https://cdn/f1.jpg"}]
    assert s2["files"]["drm"] == {"manifest": {"hls": "https://cdn/m.m3u8", "dash": "https://cdn/m.mpd"}}
    assert s2["videoSources"] == {"720": "https://cdn/720.mp4"}

    voice_and_source = {
        "id": 3, "type": "audio", "canView": True, "isReady": True,
        "files": {
            "full": {"url": "https://cdn/v.mp3", "duration": 12.5, "width": 0},
            "source": {"url": "https://cdn/v-src.mp3", "size": 99999},
        },
    }
    s3 = ew.slim_media(voice_and_source)
    assert s3["files"]["full"] == {"url": "https://cdn/v.mp3", "duration": 12.5}
    assert s3["files"]["source"] == {"url": "https://cdn/v-src.mp3"}


def case_slim_toasts_and_queue_events():
    user = next(iter(json.loads((FIX / "messages-users-list.json").read_text()).values()))
    me = json.loads((FIX / "profile-me.json").read_text())
    raw_ev = {
        "__account_id": "1001",
        "toasts": [{
            "id": "t1", "type": "tip", "text": "<b>Fan</b> tipped $25",
            "createdAt": "2026-12-10T00:00:00+00:00",
            "data": {"relatedUser": user, "replacements": {"{NAME}": "Fan"}, "extra": "drop"},
            "user": me,
        }],
    }
    slim_ev = ew.slim_sse_event(raw_ev)
    assert len(json.dumps(slim_ev, separators=(",", ":"))) < len(json.dumps(raw_ev)) * 0.25
    assert push_notice.notices_for(slim_ev)
    assert slim_ev["toasts"][0]["data"]["relatedUser"]["id"] == user["id"]

    q_ev = {"__account_id": "1001", "chat_queue_update": {"id": 99, "isCanceled": False, "text": "huge" * 500, "pending": 50, "total": 100}}
    slim_q = ew.slim_sse_event(q_ev)
    assert slim_q["chat_queue_update"] == {"id": 99, "isCanceled": False, "total": 100, "pending": 50}


def case_slim_toast_keeps_the_subtype_and_names_a_chat_tips_message():
    link = "<a href='https://onlyfans.com/my/chats/chat/4242?firstId=987654'>message</a>"
    rows = [
        {"id": 1, "type": "tip", "text": "{NAME} tipped you on {MESSAGE_LINK}", "replacePairs": {"{MESSAGE_LINK}": link}},
        {"id": 2, "type": "tip", "text": f"Fan tipped you on {link}"},
        {"id": 3, "type": "tip", "text": "Fan tipped your post"},
        {"id": 4, "type": "paided_message", "replacePairs": {"{MESSAGE_LINK}": link}},
        {"id": 5, "type": "subscribed", "subType": "new_subscriber", "text": "subscribed"},
        {"id": 6, "type": "tip", "text": "odd row", "data": [1]},
    ]
    slim = ew.slim_sse_event({"__account_id": "1001", "toasts": rows})["toasts"]
    assert [t.get("messageId") for t in slim] == [987654, 987654, None, None, None, None]
    assert slim[4]["subType"] == "new_subscriber"


def case_slim_live_ws_toasts_keep_data_code_as_subtype_and_both_chat_link_shapes():
    fx = json.loads((FIX / "ws-toasts.json").read_text())
    slim = ew.slim_sse_event({"__account_id": "1001", "toasts": fx["raw"]})["toasts"]
    assert slim == fx["slim"], json.dumps(slim, indent=1)
    assert [t.get("subType") for t in slim[1:3]] == ["new_subscriber", "new_subscriber_trial"]
    assert [t.get("messageId") for t in slim[3:]] == [7700123, None]
    assert all("createdAt" not in t for t in slim)
    shapes = ["/my/chats/chat/42?firstId=9001", "/my/chats/chat/42/?firstId=9001", "/my/chats/chat/42/?ref=x&firstId=9001",
              "/my/chats/chat/42/?ref=x&amp;firstId=9001"]
    assert [ew._chat_tip_message_id({"text": f"<a href='https://onlyfans.com{u}'>tip</a>"}) for u in shapes] == [9001] * 4


def case_frame_bytes_stay_at_the_measured_floor():
    fix = lambda name: json.loads((FIX / name).read_text())  # noqa: E731
    user = next(iter(fix("messages-users-list.json").values()))
    sent = lambda event: len(ew.sse_frame(ew.slim_sse_event(event)))  # noqa: E731
    messages = [{**m, "fromUser": user, "toUser": user} for m in fix("messages-thread.json")["list"]]
    tip = {"id": "t", "type": "tip", "data": {"relatedUser": user, "replacements": {"{NAME}": "Fan"}},
           "user": user, "fromUser": user}
    for what, size, ceiling in (
        ("chat messages", sum(sent({"api2_chat_message": m}) for m in messages), 23_864),
        ("live toasts", sent({"toasts": fix("ws-toasts.json")["raw"]}), 3_320),
        ("tip toast", sent({"toasts": [tip]}), 705),
    ):
        assert size <= ceiling, f"{what}: {size} B, was {ceiling}"


def case_a_link_of_the_wrong_kind_never_hides_the_square_preview():
    square = {"squarePreview": {"url": "sq"}}
    for odd in (0, False, [], {}, ""):
        media = {"files": {"thumb": {"url": odd}, "preview": {"url": odd}, "full": {"url": "f", "duration": ""}, **square}}
        assert ew.slim_media(media) == {"files": {**square, "full": {"url": "f", "duration": ""}}}, odd
    assert ew.slim_sse_event({"toasts": [None, {"id": 1, "x": 2}]}) == {"toasts": [None, {"id": 1}]}
    message = {"api2_chat_message": {"id": 1, "media": [None, {"id": 2, "x": 1}]}}
    assert ew.slim_sse_event(message) == {"api2_chat_message": {"id": 1, "media": [None, {"id": 2}]}}


async def case_badge_only_change_still_emits_fresh_dict_for_client_dispatch():
    import shared_refresher
    import unread_total

    old = (unread_total.ENABLED, dict(unread_total._v), dict(unread_total._shown), dict(shared_refresher._at_ms))
    unread_total.ENABLED = True
    unread_total._v["9501"] = 1
    unread_total._shown["9501"] = {}
    shared_refresher._at_ms["9501"] = 100
    events._subs.clear()
    try:
        sub = events._register("all", frozenset({"9501"}), frozenset({"o1"}), True, None, None)
        raw1, state1 = events._ping_delta(sub, shared_refresher, None)
        p1 = json.loads(raw1.split(b"\n")[3][6:])
        assert p1["fresh"] == {"9501": 100} and p1["badge"] == {"9501": 1}

        raw2, state2 = events._ping_delta(sub, shared_refresher, state1)
        p2 = json.loads(raw2.split(b"\n")[3][6:])
        assert set(p2) == {"ts", "__st"}

        unread_total._v["9501"] = 2
        raw3, _ = events._ping_delta(sub, shared_refresher, state2)
        p3 = json.loads(raw3.split(b"\n")[3][6:])
        assert p3["fresh"] == {} and p3["badge"] == {"9501": 2}
    finally:
        unread_total.ENABLED = old[0]
        unread_total._v.clear()
        unread_total._v.update(old[1])
        unread_total._shown.clear()
        unread_total._shown.update(old[2])
        shared_refresher._at_ms.clear()
        shared_refresher._at_ms.update(old[3])
        events._subs.clear()


_harness.run()
