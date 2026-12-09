#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_chat_paging_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"p" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue  # noqa: E402
from account_health import is_session_dead_error  # noqa: E402
from fanvue_chats import CursorBook  # noqa: E402
from fanvue_client import FanvueCursorLost  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from fanvue_lists import list_ref  # noqa: E402
import relay_shim  # noqa: E402

HTTP = _harness.make_client().__enter__()

FAKE = FakeFanvue()
BIG = "00000000-0000-4000-8000-000c00000003"
FANS = [f"00000000-0000-4000-8000-0012{i:08x}" for i in range(300)]
_DAY = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
FAKE.add_creator(BIG, "big", "Big", "big@example.invalid")
for _i, _f in enumerate(FANS):
    FAKE.add_fan(BIG, _f, f"fan_{_i:03d}", f"Fan {_i:03d}")
    FAKE.add_message(BIG, _f, f"00000000-0000-4000-8000-0013{_i:08x}", _DAY + timedelta(seconds=_i),
                     from_creator=_i % 3 != 0, text=f"hello {_i}")
NEWEST = FANS[::-1]
VIP, SKIP = "00000000-0000-4000-8000-001400000001", "00000000-0000-4000-8000-001400000002"
FAKE.add_custom_list(BIG, VIP, "VIP", _DAY - timedelta(days=2), tuple(FANS[:10]))
FAKE.add_custom_list(BIG, SKIP, "Skip", _DAY - timedelta(days=1), tuple(FANS[10:12]))
FAKE.creators[BIG].smart_lists["subscribers"] = FANS[:5]
MEDIA_FAN = FANS[299]
MESSAGES = [f"00000000-0000-4000-8000-0015{i:08x}" for i in range(8)]
for _i, _m in enumerate(MESSAGES):
    for _k in range(2):
        FAKE.add_chat_media(BIG, MEDIA_FAN, f"00000000-0000-4000-8000-0016{_i * 2 + _k:08x}", _m, BIG,
                            _DAY + timedelta(minutes=_i))
MIXED_FAN = "00000000-0000-4000-8000-001700000001"
MSG_A, MSG_B, MSG_C = (f"00000000-0000-4000-8000-00180000000{k}" for k in (3, 2, 1))
FAKE.add_fan(BIG, MIXED_FAN, "mixed", "Mixed")
for _media, _msg, _at in (("3", MSG_A, _DAY), ("2", MSG_B, _DAY), ("1", MSG_A, _DAY),
                          ("0", MSG_C, _DAY - timedelta(minutes=1))):
    FAKE.add_chat_media(BIG, MIXED_FAN, f"00000000-0000-4000-8000-00190000000{_media}", _msg, BIG, _at)
OWNED_FAN = "00000000-0000-4000-8000-001c00000001"
OWNED = [f"00000000-0000-4000-8000-001d0000000{k}" for k in range(5)]
FAKE.add_fan(BIG, OWNED_FAN, "owned", "Owned")
for _k, _owner in enumerate((BIG, OWNED_FAN, OWNED_FAN, BIG, BIG)):
    FAKE.add_chat_media(BIG, OWNED_FAN, f"00000000-0000-4000-8000-001e0000000{_k}", OWNED[_k], _owner,
                        _DAY + timedelta(minutes=_k))
DYNAMIC = "00000000-0000-4000-8000-001a00000001"
FAKE.add_dynamic_list(BIG, DYNAMIC, "Dynamic", tuple(FANS[:3]))

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(BIG, {"id": BIG, "platform": "fanvue", "nickname": "big"})
_verifier = "verifier-big-" + "x" * 20
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(BIG, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(BIG)).write_new(_tokens, FAKE.client_id, 1)


def case_a_repeated_thread_page_reports_an_incomplete_walk():
    client = fanvue_backend.get_client(BIG)
    fan = fanvue_ids.to_alias(BIG, "fan", FANS[0])
    page = {"data": [{"uuid": MESSAGES[0], "sentAt": _DAY.isoformat()}], "dateFilter": {}}
    with patch.object(client, "_get", side_effect=[page] * 4) as read:
        try:
            client.get_messages(fan, limit=2)
        except FanvueCursorLost:
            assert read.call_count == 4
        else:
            raise AssertionError("repeated thread page was accepted")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_pager", password="pw")
        s.add_all([owner, Account(id=BIG, nickname="big")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=BIG))

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_pager", "password": "pw"}).status_code == 200


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(BIG, "fan", fan_uuid)


def _client():
    return fanvue_backend.get_client(BIG)


def _fresh():
    fanvue_backend.drop(BIG)
    return _client()


def _asks(since: int, path: str = "/v1/chats") -> list[dict]:
    return [q for _m, p, _b, q in FAKE.calls[since:] if p == path]


def _fans(page: dict) -> list[int]:
    return [r["withUser"]["id"] for r in page["list"]]


def _get(path: str, **params):
    return HTTP.get(path, headers={"X-Account-Id": BIG, "X-List-Intent": "explicit"}, params=params)


def case_offset_zero_reads_one_page_and_the_known_next_offset_reads_one_more():
    client, n = _fresh(), len(FAKE.calls)
    head = client.list_chats(limit=10, offset=0)
    assert _fans(head) == [_fan(f) for f in NEWEST[:10]] and head["hasMore"] is True, head
    assert _asks(n) == [{"size": 10}], _asks(n)
    n = len(FAKE.calls)
    nxt = client.list_chats(limit=10, offset=10)
    assert _fans(nxt) == [_fan(f) for f in NEWEST[10:20]], nxt
    assert _asks(n) == [{"size": 10, "cursor": "10"}], _asks(n)


def case_an_unknown_offset_within_five_pages_walks_the_cursor_then_reads_the_page():
    client, n = _fresh(), len(FAKE.calls)
    page = client.list_chats(limit=10, offset=250)
    assert _fans(page) == [_fan(f) for f in NEWEST[250:260]], page
    assert [q["size"] for q in _asks(n)] == [50] * 5 + [10], _asks(n)
    n = len(FAKE.calls)
    page = client.list_chats(limit=10, offset=130)
    assert _fans(page) == [_fan(f) for f in NEWEST[130:140]], page
    assert _asks(n) == [{"size": 30, "cursor": "100"}, {"size": 10, "cursor": "130"}], _asks(n)


def case_an_offset_more_than_five_pages_past_the_nearest_mark_answers_409_before_any_read():
    client, n = _fresh(), len(FAKE.calls)
    try:
        client.list_chats(limit=10, offset=251)
        raise AssertionError("expected FanvueCursorLost")
    except FanvueCursorLost:
        pass
    assert _asks(n) == [], _asks(n)
    r = _get("/api/of/v2/chats", limit=10, offset=260, refresh="true")
    assert r.status_code == 409 and r.json()["detail"] == {"error": "cursor_lost",
                                                           "message": "Reload the chat list from the top"}, r.text
    assert _asks(n) == [], _asks(n)
    assert is_session_dead_error(FanvueCursorLost("/v1/chats", "x")) is None


def case_a_walk_that_hits_the_end_answers_an_empty_last_page():
    client, n = _fresh(), len(FAKE.calls)
    tail = client.list_chats(limit=50, offset=250)
    assert _fans(tail) == [_fan(f) for f in NEWEST[250:]] and tail["hasMore"] is False, tail
    assert len(_asks(n)) == 6, _asks(n)


def case_the_app_paging_through_the_route_never_hits_409():
    _fresh()
    seen, offset = [], 0
    while True:
        r = _get("/api/of/v2/chats", limit=50, offset=offset, refresh="true")
        assert r.status_code == 200, r.text
        seen += _fans(r.json())
        if not r.json()["hasMore"]:
            break
        offset = len(seen)
    assert seen == [_fan(f) for f in NEWEST], len(seen)


def case_unread_list_and_search_filters_reach_fanvue_as_its_query():
    client = _fresh()
    vip, subs = fanvue_ids.to_alias(BIG, "list", VIP), fanvue_ids.to_alias(BIG, "list", "subscribers")
    for kw, sent, want in (
            ({"filter": "unread"}, {"filter": "unread"}, [f for i, f in enumerate(NEWEST) if (299 - i) % 3 == 0][:10]),
            ({"list_id": str(vip)}, {"customListId": VIP}, FANS[:10][::-1]),
            ({"list_id": str(subs)}, {"smartListIds": "subscribers"}, FANS[:5][::-1]),
            ({"query": "FAN_29"}, {"search": "FAN_29"}, NEWEST[:10])):
        n = len(FAKE.calls)
        page = client.list_chats(limit=10, **kw)
        assert _asks(n) == [{**sent, "size": 10}], (kw, _asks(n))
        assert _fans(page) == [_fan(f) for f in want], (kw, page)


def case_pinned_priority_and_other_filters_answer_501_platform_lacks():
    n = len(FAKE.calls)
    for what, reason in (("pinned", "chat_filter_pinned"), ("priority", "chat_filter_priority"),
                         ("online", "chat_filter")):
        r = _get("/api/of/v2/chats", limit=10, filter=what, refresh="true")
        assert r.status_code == 501 and r.json()["detail"] == f"platform_lacks:{reason}", r.text
    assert _asks(n) == [], _asks(n)


def case_a_dynamic_list_filter_answers_501_and_a_custom_list_key_goes_lowercase():
    n = len(FAKE.calls)
    r = _get("/api/of/v2/chats", limit=10, list_id=fanvue_ids.to_alias(BIG, "list", list_ref("dynamic", DYNAMIC)),
             refresh="true")
    assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:chat_filter_dynamic_list"), r.text
    assert FAKE.calls[n:] == [], FAKE.calls[n:]
    client, n = _fresh(), len(FAKE.calls)
    client.list_chats(limit=10, list_id=fanvue_ids.to_alias(BIG, "list", VIP.upper()))
    assert _asks(n) == [{"customListId": VIP, "size": 10}], _asks(n)
    try:
        client.list_chats(limit=10, list_id=fanvue_ids.to_alias(BIG, "list", "00000000-0000-4000-8000-001400000009"))
        raise AssertionError("a custom list Fanvue lost must refuse")
    except relay_shim.ListGone:
        pass


def case_each_filter_view_keeps_its_own_cursor_marks():
    client = _fresh()
    client.list_chats(limit=10, offset=10)
    n = len(FAKE.calls)
    client.list_chats(limit=10, offset=10, filter="unread")
    assert _asks(n) == [{"filter": "unread", "size": 10}, {"filter": "unread", "size": 10, "cursor": "10"}], _asks(n)


def case_a_new_chat_at_the_head_drops_the_views_deeper_marks():
    client = _fresh()
    client.list_chats(limit=2, offset=0)
    client.list_chats(limit=2, offset=2)
    FAKE.add_message(BIG, FANS[1], "00000000-0000-4000-8000-001b00000001", _DAY + timedelta(days=1),
                     from_creator=True, text="newest")
    try:
        head = client.list_chats(limit=2, offset=0)
        assert _fans(head)[0] == _fan(FANS[1]), head
        n = len(FAKE.calls)
        page = client.list_chats(limit=2, offset=4)
        assert _asks(n) == [{"size": 2, "cursor": "2"}, {"size": 2, "cursor": "4"}], _asks(n)
        assert _fans(page) == [_fan(f) for f in NEWEST[3:5]], page
    finally:
        FAKE.creators[BIG].messages[FANS[1]].pop()


def case_the_cursor_book_bounds_views_and_marks_by_recency_and_drops_stale_walks():
    book = CursorBook()
    for v in range(64):
        book.put(v, 1, "c", book.marks(v)[0])
    assert book.marks(0)[1] == {1: "c"}
    book.put(64, 1, "c", book.marks(64)[0])
    assert book.marks(0)[1] == {1: "c"} and book.marks(1)[1] == {}
    gen = book.marks("one")[0]
    for m in range(257):
        book.put("one", m, str(m), gen)
    assert sorted(book.marks("one")[1]) == list(range(1, 257))
    old = book.head("one", "fan-a", gen)
    new = book.head("one", "fan-b", old)
    assert new != old and book.marks("one")[1] == {}
    book.put("one", 5, "stale", old)
    assert book.marks("one")[1] == {}
    book.put("one", 5, "fresh", new)
    assert book.marks("one")[1] == {5: "fresh"}


def case_folders_are_the_custom_lists_in_of_shape_with_aliased_ids():
    r = _get("/api/of/v2/chats/folders", limit=50)
    assert r.status_code == 200, r.text
    rows = r.json()["list"]
    assert [(f["id"], f["name"], f["usersCount"], f["isPinnedToChat"]) for f in rows] == [
        (fanvue_ids.to_alias(BIG, "list", VIP), "VIP", 10, False),
        (fanvue_ids.to_alias(BIG, "list", SKIP), "Skip", 2, False)], rows
    assert r.json()["hasMore"] is False


def case_one_chat_answers_the_list_row_shape_with_aliased_ids():
    fan = _fan(FANS[7])
    r = _get(f"/api/of/v2/chats/{fan}")
    assert r.status_code == 200, r.text
    row = next(c for c in _client().list_chats(limit=50, list_id=str(fanvue_ids.to_alias(BIG, "list", VIP)))["list"]
               if c["withUser"]["id"] == fan)
    assert r.json() == row, (r.json(), row)
    assert r.json()["lastMessage"]["fromUser"]["id"] == BIG, r.json()


def case_pinned_messages_and_chat_search_answer_501_platform_lacks():
    fan = _fan(FANS[7])
    pinned = _get(f"/api/of/v2/chats/{fan}/pinned")
    search = _get(f"/api/of/v2/chats/{fan}/messages/search", query="hello")
    assert (pinned.status_code, pinned.json()["detail"]) == (501, "platform_lacks:get_pinned_messages"), pinned.text
    assert (search.status_code, search.json()["detail"]) == (501, "platform_lacks:search_chat"), search.text


def _media_pages(client, limit: int) -> list[dict]:
    pages, last = [client.chat_media(_fan(MEDIA_FAN), limit=limit)], None
    while pages[-1]["hasMore"]:
        last = pages[-1]["nextLastId"]
        pages.append(client.chat_media(_fan(MEDIA_FAN), limit=limit, last_id=last))
    return pages


def case_deeper_media_pages_walk_the_cursor_and_never_split_a_message():
    client, n = _fresh(), len(FAKE.calls)
    pages = _media_pages(client, 3)
    path = f"/v1/chats/{MEDIA_FAN}/media"
    assert [len(p["list"]) for p in pages] == [3, 3, 2], pages
    rows = [r for p in pages for r in p["list"]]
    assert all(r["mediaCount"] == 2 == len(r["media"]) for r in rows), rows
    assert [r["id"] for r in rows] == sorted({r["id"] for r in rows}, reverse=True), rows
    assert len(rows) == len(MESSAGES), rows
    assert all(p["nextLastId"] == p["list"][-1]["id"] for p in pages[:-1]), pages
    assert [q.get("cursor") for q in _asks(n, path)] == [None, "3", "6", "6", "9", "12", "12", "15"], _asks(n, path)


def case_a_media_last_id_without_a_mark_walks_from_the_top_within_five_pages_else_409():
    path = f"/v1/chats/{MEDIA_FAN}/media"
    top, want = _media_pages(_fresh(), 3)[:2]
    client, n = _fresh(), len(FAKE.calls)
    got = client.chat_media(_fan(MEDIA_FAN), limit=3, last_id=top["nextLastId"])
    assert got["list"] == want["list"], (got, want)
    assert [q.get("cursor") for q in _asks(n, path)] == [None, "3", "6", "9", "12"], _asks(n, path)
    n = len(FAKE.calls)
    try:
        _fresh().chat_media(_fan(MEDIA_FAN), limit=1, last_id=min(r["id"] for r in want["list"]))
        raise AssertionError("expected FanvueCursorLost")
    except FanvueCursorLost:
        pass
    assert len(_asks(n, path)) == 6, _asks(n, path)
    _fresh()
    r = _get(f"/api/of/v2/chats/{_fan(MEDIA_FAN)}/media", limit=1, last_id=min(r["id"] for r in want["list"]))
    assert r.status_code == 409 and r.json()["detail"] == {"error": "cursor_lost",
                                                           "message": "Reload the chat media from the top"}, r.text


def case_interleaved_attachments_never_split_or_skip_a_message():
    for limit in (1, 2, 3):
        fan, pages = _fan(MIXED_FAN), []
        client, last = _fresh(), None
        while not pages or pages[-1]["hasMore"]:
            pages.append(client.chat_media(fan, limit=limit, last_id=last))
            last = pages[-1]["nextLastId"]
        rows = [r for p in pages for r in p["list"]]
        assert [(r["mediaCount"], len(r["media"])) for r in rows] == [(2, 2), (1, 1), (1, 1)], (limit, rows)
        assert [r["id"] for r in rows] == [fanvue_ids.to_alias(BIG, "message", m) for m in (MSG_A, MSG_B, MSG_C)], rows


def case_a_page_of_only_filtered_out_media_does_not_end_the_walk():
    client, fan, pages, last = _fresh(), _fan(OWNED_FAN), [], None
    while not pages or pages[-1]["hasMore"]:
        pages.append(client.chat_media(fan, limit=2, last_id=last, from_user=BIG))
        last = pages[-1]["nextLastId"]
    assert [r["id"] for p in pages for r in p["list"]] == [
        fanvue_ids.to_alias(BIG, "message", OWNED[k]) for k in (4, 3, 0)], pages


def case_a_media_offset_stays_not_built():
    r = _get(f"/api/of/v2/chats/{_fan(MEDIA_FAN)}/media", offset=20)
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:chat_media"), r.text


if __name__ == "__main__":
    _harness.run()
