from __future__ import annotations

import ast
import contextlib
import copy
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))
import _harness

_harness.bootstrap()
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import requests

import fanvue_ids
import loyalfans_ids
import loyalfans_refused
from loyalfans_session import LoyalFansAPIError
from loyalfans_shim import LoyalFansBlocked, LoyalFansShimClient
from side_effect_gate import classify
from test_loyalfans_client import COUNTER, FAN, INBOX, ME, MESSAGE_UID, ONE, THREAD, UNREAD, Rig, fixture, logged, rig
from test_loyalfans_session import refusal
from test_loyalfans_thread import S0, uid, world

CREATOR = "SYNTHETIC-creator-uid-000000000000000000000b2"
AVATAR = "https://public-cdn2.loyalfans.com/synthetic/medium.jpg"
NEWEST = 1767323045187500
PICTURE = next(m for v in fixture("thread").values() if isinstance(v, list) for m in v if m.get("media"))
UTC_MS = re.compile(r"2026-01-02T\d\d:\d\d:\d\d\.\d{3}\+00:00")

_accounts = iter(range(1, 1000))


def shim(r: Rig, account: str | None = None) -> LoyalFansShimClient:
    doc = {**r.disk(), "uid": account or f"SYNTHETIC-Creator-{next(_accounts)}"}
    r.path.write_text(json.dumps(doc))
    c = r.another()
    return LoyalFansShimClient(c.session, http=c.http, now=c.now)


@contextlib.contextmanager
def site(**routes: Any) -> Iterator[tuple[LoyalFansShimClient, Rig]]:
    base = {ME: (200, fixture("me")), INBOX: (200, fixture("inbox")), UNREAD: (200, fixture("unread")),
            COUNTER: (200, fixture("counter")), ONE: (200, fixture("get_message")), THREAD: (200, fixture("thread"))}
    with rig(routes={**base, **routes.pop("routes", {})}) as r:
        yield shim(r, **routes), r


def row(fan: str, message: str = MESSAGE_UID, **more: Any) -> dict:
    got = copy.deepcopy(fixture("inbox_more")["conversations"][0])
    got["partner"]["uid"], got["last_message"]["uid"] = fan, message
    return {**got, **more}


def inbox(*rows: dict, token: str | None = None) -> tuple[int, dict]:
    return 200, {"conversations": list(rows), **({"page_token": token} if token else {})}


def fan(n: int) -> str:
    return f"SYNTHETIC-fan-uid-0000000000000000000000000{n:02x}"


def one_of(fan_uid: str, message: str) -> str:
    return f"GET /api/v2/messages/get-message/{fan_uid}/{message}"


def test_account_id_is_the_bare_uid_with_its_case_and_needs_no_request() -> None:
    with site(account="SYNTHETIC-Creator_aB") as (c, r):
        assert c.account_id == c.user_id == "SYNTHETIC-Creator_aB"
        assert r.site.seen == []


def test_the_proxy_reaches_the_connection_and_the_relay_can_read_it() -> None:
    with site() as (c, r):
        assert c.proxy_url is None and c.proxy_label is None
        http = requests.Session()
        c = LoyalFansShimClient(r.client.session, http=http, proxy_url="http://proxy.example.test:1")
        assert c.proxy_url == "http://proxy.example.test:1" and http.proxies["https"] == c.proxy_url


def test_me_is_the_house_user_with_the_bare_uid() -> None:
    with site() as (c, _):
        assert c.me() == {"id": CREATOR, "name": "Synthetic User", "username": "synthetic-user", "avatar": None,
                          "isOnline": None}


def test_list_chats_is_the_house_chat(monkeypatch) -> None:
    monkeypatch.setattr(fanvue_ids, "_clock", lambda: 0)
    with site(routes={INBOX: (200, fixture("inbox_unread"))}) as (c, r):
        page = c.list_chats(limit=10)
        assert page == {"hasMore": False, "list": [{
            "id": "100000000000000",
            "withUser": {"id": "100000000000000", "name": "Synthetic User", "username": "synthetic-user",
                         "avatar": AVATAR, "isOnline": None},
            "lastMessage": {"id": str(NEWEST), "text": "synthetic message", "fromUser": {"id": "100000000000000"},
                            "createdAt": "2026-01-02T03:04:05.187+00:00", "media": [], "mediaCount": 0},
            "unreadMessagesCount": 1, "hasUnreadMessages": True, "canSendMessage": True,
            "isMutedNotifications": False, "isPinned": False}]}
        assert r.site.calls() == [INBOX, UNREAD]


def test_an_inbox_row_takes_milliseconds_from_get_message_when_the_unread_list_lacks_it() -> None:
    with site(routes={INBOX: (200, fixture("inbox")), UNREAD: (200, {"conversations": []})}) as (c, r):
        chat = c.list_chats(limit=1)["list"][0]
        assert chat["lastMessage"]["id"] == str(NEWEST) and chat["unreadMessagesCount"] == 0
        assert r.site.calls() == [INBOX, UNREAD, ONE]
        c.list_chats(limit=1)
        assert r.site.calls() == [INBOX, UNREAD, ONE, INBOX]


def test_a_last_message_the_site_no_longer_answers_for_does_not_hide_the_inbox() -> None:
    gone = {INBOX: inbox(row(FAN)), UNREAD: (200, {"conversations": []}), ONE: (404, {"success": False})}
    with site(routes=gone) as (c, _):
        assert c.list_chats()["list"][0]["lastMessage"] is None
    with site(routes={**gone, ONE: (500, {})}) as (c, _):
        assert refusal(c.list_chats).status_code == 500


def test_a_chat_row_reads_block_mute_own_and_media_from_the_row() -> None:
    last = {**row(FAN)["last_message"], "own": True, "has_media": True}
    with site(routes={INBOX: inbox(row(FAN, mute=True, blocked=True, last_message=last))}) as (c, _):
        chat = c.list_chats()["list"][0]
        assert chat["isMutedNotifications"] and not chat["canSendMessage"]
        assert chat["lastMessage"]["fromUser"] == {"id": c.account_id} and chat["lastMessage"]["mediaCount"] == 1


def test_list_chats_walks_pages_newest_first_and_past_an_empty_one() -> None:
    known = {one_of(fan(n), MESSAGE_UID): (200, fixture("get_message")) for n in range(1, 7)}
    pages = [inbox(row(fan(2)), row(fan(1)), token="t1"), inbox(token="t2"),
             inbox(row(fan(4)), row(fan(1)), row(fan(3)))]
    with site(routes={**known, INBOX: list(pages)}) as (c, r):
        page = c.list_chats(limit=10)
        assert [json.loads(q.body).get("page_token") for k, q, _ in r.site.seen if k == INBOX] == [None, "t1", "t2"]
        assert [c.fan_uid(x["id"]) for x in page["list"]] == [fan(1), fan(2), fan(3), fan(4)]
        assert page["hasMore"] is False
    with site(routes={**known, INBOX: list(pages)}) as (c, r):
        page = c.list_chats(limit=1, offset=0)
        assert [c.fan_uid(x["id"]) for x in page["list"]] == [fan(1)] and page["hasMore"] is True
        assert r.site.calls().count(INBOX) == 1
    with site(routes={**known, INBOX: list(pages)}) as (c, _):
        page = c.list_chats(limit=2, offset=2)
        assert [c.fan_uid(x["id"]) for x in page["list"]] == [fan(3), fan(4)] and page["hasMore"] is False


def test_an_inbox_that_repeats_its_page_token_is_an_error_not_a_loop() -> None:
    with site(routes={INBOX: inbox(row(FAN), token="t1")}) as (c, _):
        assert isinstance(refusal(lambda: c.list_chats(limit=5)), LoyalFansAPIError)


BAD_ROWS = [row(FAN, partner=p) for p in (None, {}, {"uid": "a b"}, {"uid": "a" * 129}, {"uid": ""}, {"uid": 7})]
BAD_ROWS += [row(FAN, read=read) for read in (None, "no", 1)] + [None, 1, []]


def test_one_bad_inbox_row_is_left_out_and_the_rest_of_the_list_stays() -> None:
    known = {one_of(fan(n), MESSAGE_UID): (200, fixture("get_message")) for n in (1, 3)}
    for bad in BAD_ROWS:
        page = inbox(row(fan(3)), bad, row(fan(1)))
        with site(routes={**known, INBOX: page}) as (c, _), logged() as log:
            got = c.list_chats(limit=2)
            assert [c.fan_uid(x["id"]) for x in got["list"]] == [fan(1), fan(3)] and got["hasMore"] is False, bad
            assert log.getvalue().count("left out") == 1 and "1 " in log.getvalue()
            assert "SYNTHETIC-fan" not in log.getvalue() and MESSAGE_UID not in log.getvalue()
            assert c.list_chats(limit=1)["hasMore"] is True
            assert [c.fan_uid(x["id"]) for x in c.list_chats(limit=1, offset=1)["list"]] == [fan(3)]
        with site(routes={INBOX: inbox(row(fan(3)), bad, row(fan(1)), token="t1")}) as (c, _), logged() as log:
            rows, token = c.inbox_page()
            assert [x["fan_uid"] for x in rows] == [fan(1), fan(3)] and token == "t1", bad
            assert log.getvalue().count("left out") == 1


def test_an_inbox_row_with_an_unusable_last_message_keeps_its_chat() -> None:
    for last in (None, {}, [], {**row(FAN)["last_message"], "uid": "x"}, {**row(FAN)["last_message"], "own": None}):
        with site(routes={INBOX: inbox(row(FAN, last_message=last), row(FAN))}) as (c, _):
            c.list_chats()
        with site(routes={INBOX: inbox(row(FAN, last_message=last))}) as (c, _):
            chat, = c.list_chats()["list"]
            assert c.fan_uid(chat["id"]) == FAN and chat["lastMessage"] is None, last


def test_a_poller_row_without_a_message_stays_and_one_with_an_unusable_message_is_left_out() -> None:
    with site(routes={INBOX: inbox(row(FAN, last_message=None))}) as (c, _):
        got, = c.inbox_page()[0]
        assert (got["fan_uid"], got["message_uid"], got["ms"]) == (FAN, None, None)
    good = row(FAN)["last_message"]
    for last in ({}, [], {**good, "uid": "x"}, {**good, "sent_at": None}, {**good, "sent_at": {}},
                 {**good, "sent_at": {"date": "yesterday", "timezone": "UTC"}},
                 {**good, "sent_at": {**good["sent_at"], "timezone": "Europe/Paris"}}):
        with site(routes={INBOX: inbox(row(FAN, last_message=last), row(fan(2)))}) as (c, _), logged() as log:
            assert [r["fan_uid"] for r in c.inbox_page()[0]] == [fan(2)], last
            assert log.getvalue().count("left out") == 1 and FAN not in log.getvalue()


def test_one_bad_unread_row_is_left_out_and_the_rest_stay() -> None:
    good = fixture("unread")["conversations"][0]
    last = good["last_message"]
    for bad in ({**good, "partner": {"uid": "a b"}}, {**good, "partner": None}, {**good, "last_message": None},
                {**good, "last_message": {**last, "message_uid": "x"}}, None, 1,
                {**good, "last_message": {**last, "sent_at": {"timestamp": "9999999999999"}}},
                {**good, "last_message": {**last, "sent_at": {}}}):
        rows = [{**good, "partner": {"uid": fan(1)}}, bad, {**good, "partner": {"uid": fan(3)}}]
        with site(routes={UNREAD: (200, {"conversations": rows})}) as (c, _), logged() as log:
            assert [x["fan_uid"] for x in c.unread_rows()] == [fan(1), fan(3)], bad
            assert log.getvalue().count("left out") == 1 and FAN not in log.getvalue()


def test_one_chat_with_an_unusable_row_is_still_refused() -> None:
    for bad in (row(FAN, read=None), row(FAN, last_message={"uid": "x"})):
        with site() as (c, r):
            alias = c.fan_alias(FAN)
            r.site.routes[INBOX] = inbox(bad)
            assert refusal(lambda: c.get_chat(alias)).status_code == 502


def test_get_message_answering_with_another_message_mints_no_alias() -> None:
    other = fixture("get_message")
    other["message"]["uid"] = "695735a50000000000000f01"
    with site(routes={INBOX: inbox(row(FAN)), UNREAD: (200, {"conversations": []}), ONE: (200, other)}) as (c, r):
        assert c.list_chats()["list"][0]["lastMessage"] is None
        assert ONE in r.site.calls()
        for message in (MESSAGE_UID, other["message"]["uid"]):
            assert loyalfans_ids.known_message(c.account_id, message) is None


def test_unproven_list_and_thread_options_refuse_with_a_reason_before_any_request() -> None:
    with site() as (c, r):
        for call, why in ((lambda: c.list_chats(filter="unread"), "platform_lacks:list_chats:filter"),
                          (lambda: c.list_chats(order="old"), "platform_lacks:list_chats:order"),
                          (lambda: c.list_chats(list_id=5), "platform_lacks:list_chats:list_id"),
                          (lambda: c.list_chats(query="x"), "platform_lacks:list_chats:query"),
                          (lambda: c.get_messages("1", order="asc"), "platform_lacks:get_messages:order"),
                          (lambda: c.get_messages("1", offset=5), "platform_lacks:get_messages:offset")):
            e = refusal(call)
            assert type(e) is LoyalFansBlocked and e.status_code == 501 and e.reason == why
        assert r.site.seen == []
        assert c.list_chats(filter="all", order="recent", skip_users="all")["list"]


def test_get_chat_and_get_user_read_the_one_inbox_row() -> None:
    with site(routes={INBOX: inbox(row(FAN))}) as (c, r):
        alias = c.list_chats()["list"][0]["id"]
        r.site.seen.clear()
        chat = c.get_chat(alias)
        assert chat["id"] == alias and chat["lastMessage"]["id"] == str(NEWEST)
        assert c.get_user(alias) == chat["withUser"]
        assert [json.loads(q.body)["user_uid"] for _, q, _ in r.site.seen] == [FAN, FAN]
        r.site.routes[INBOX] = inbox()
        for call in (c.get_chat, c.get_user):
            assert refusal(lambda: call(alias)).status_code == 404


def test_a_locked_picture_hands_out_no_link() -> None:
    with site() as (c, _):
        locked = copy.deepcopy(PICTURE)
        locked["media"][0]["is_locked"] = True
        assert c._message(locked, "1", "2", 0)["media"] == [
            {"type": "photo", "canView": False, "width": 640, "height": 640}]


def test_an_id_we_never_handed_out_is_404_before_any_request() -> None:
    with site() as (c, r):
        for call in (c.get_chat, c.get_user, c.get_messages):
            for bad in ("5", "someone", FAN, "", "-1", "9" * 30):
                assert refusal(lambda: call(bad)).status_code == 404, bad
        assert r.site.seen == []


def opened(c: LoyalFansShimClient, r: Rig) -> str:
    alias = c.list_chats(limit=1)["list"][0]["id"]
    r.site.seen.clear()
    return alias


def test_opening_a_chat_is_one_plain_thread_read_in_house_shape() -> None:
    with site() as (c, r):
        alias = opened(c, r)
        page = c.get_messages(alias, limit=10)
        assert r.site.calls() == [THREAD]
        assert page["hasMore"] is True and len(page["list"]) == 10
        first, photo = page["list"][:2]
        assert first == {"id": str(NEWEST), "text": "synthetic message", "fromUser": {"id": alias},
                         "createdAt": "2026-01-02T03:04:05.187+00:00", "media": [], "mediaCount": 0}
        [shown], [wire] = photo["media"], PICTURE["media"]
        full, thumb = {"url": wire["asset"]}, {"url": wire["image_cover"]}
        assert shown == {"type": "photo", "canView": True, "width": 640, "height": 640,
                         "files": {"full": full, "source": full, "preview": full, "thumb": thumb}}
        assert photo["mediaCount"] == 1
        assert page["list"][2]["fromUser"] == {"id": c.account_id}
        ids = [m["id"] for m in page["list"]]
        assert all(isinstance(i, str) for i in ids) and ids == sorted(ids, key=int, reverse=True)
        assert all(UTC_MS.fullmatch(m["createdAt"]) for m in page["list"])


def test_message_text_stays_the_sites_html() -> None:
    html = '<a href="https://example.test" class="inner-link">x</a> &amp; y'
    body = fixture("thread_older")
    body["messages"][0]["message"] = html
    with site(routes={THREAD: (200, body)}) as (c, r):
        assert c.get_messages(opened(c, r))["list"][0]["text"] == html


def test_a_page_never_cuts_a_second_in_two() -> None:
    with site() as (c, r):
        page = c.get_messages(opened(c, r), limit=4)
        assert [m["createdAt"][19:23] for m in page["list"]] == [".187", ".224", ".261", ".732", ".004"]


def test_paging_back_reaches_every_message_once_with_falling_ids() -> None:
    with world() as (w, r):
        w.chats[FAN]["rows"].clear()
        for s in range(0, 45 * 7, 7):
            w.fan_writes(FAN, s)
        w.chats[FAN]["rows"].insert(22, (uid(21 * 7, 9), (S0 + 21 * 7) * 1000 + 3))
        w.chats[FAN]["read"] = True
        c = shim(r)
        alias = c.fan_alias(FAN)
        seen, before = [], None
        for _ in range(20):
            page = c.get_messages(alias, limit=6, before_id=before)
            seen += [int(m["id"]) for m in page["list"]]
            if not page["hasMore"]:
                break
            before = page["list"][-1]["id"]
        assert len(seen) == 46 and seen == sorted(set(seen), reverse=True)
        assert set(w.calls) == {"thread"}


def test_before_an_id_we_never_handed_out_is_404_before_any_request() -> None:
    with site() as (c, r):
        alias = opened(c, r)
        for bad in ("5", MESSAGE_UID, alias):
            assert refusal(lambda: c.get_messages(alias, before_id=bad)).status_code == 404
        assert r.site.seen == []


def test_a_background_read_is_the_same_single_thread_read_as_a_chatters_open() -> None:
    for peek in (False, True):
        with world() as (w, r):
            c = shim(r)
            assert len(c.get_messages(c.fan_alias(FAN), peek=peek)["list"]) == 2
            assert w.calls == ["thread"], peek


def test_a_thread_that_does_not_read_whole_raises_instead_of_looking_empty() -> None:
    for peek in (False, True):
        with world() as (w, r):
            c = shim(r)
            w.before["thread"] = lambda: (404, {"success": False})
            assert refusal(lambda: c.get_messages(c.fan_alias(FAN), peek=peek)).status_code == 404


def test_an_empty_first_page_is_a_fault_on_a_background_read_and_an_empty_chat_on_a_chatters_open() -> None:
    with world() as (w, r):
        c = shim(r)
        w.broken["thread", FAN] = (200, {"messages": []})
        assert refusal(lambda: c.get_messages(c.fan_alias(FAN), peek=True)).status_code == 502
        assert c.get_messages(c.fan_alias(FAN)) == {"list": [], "hasMore": False}


def test_the_poller_reads_answer_by_uid() -> None:
    with site() as (c, r):
        assert c.unread_total() == 1
        assert c.unread_rows() == [{"fan_uid": FAN, "message_uid": MESSAGE_UID, "born_ms": 1767323045187}]
        r.site.routes[INBOX] = inbox(row(fan(2), read=False), row(FAN), token="t1")
        rows, token = c.inbox_page()
        users = [r.pop("user") for r in rows]
        assert rows == [{"fan_uid": FAN, "message_uid": MESSAGE_UID, "ms": 1767323045000,
                         "born_ms": 1767323045000, "read": True},
                        {"fan_uid": fan(2), "message_uid": MESSAGE_UID, "ms": 1767323045000,
                         "born_ms": 1767323045000, "read": False}]
        assert token == "t1" and [u["id"] for u in users] == [c.fan_alias(FAN), c.fan_alias(fan(2))]
        assert (users[0]["name"], users[0]["username"], users[0]["avatar"]) == ("Synthetic User", "synthetic-user", AVATAR)
        c.inbox_page("t1")
        assert json.loads(r.site.seen[-1][1].body)["page_token"] == "t1"


def test_an_unlocked_last_message_keeps_both_the_unlock_second_and_its_birth() -> None:
    last = {**row(FAN)["last_message"], "uid": uid(-60, 1)}
    with site(routes={INBOX: inbox(row(FAN, last_message=last))}) as (c, _):
        got, = c.inbox_page()[0]
        assert (got["ms"], got["born_ms"]) == (1767323045000, (S0 - 60) * 1000)


def test_the_poller_can_ask_how_many_requests_the_last_minute_had() -> None:
    with site() as (c, r):
        assert c.calls_last_minute() == 0
        c.unread_total()
        r.clock.t += 30
        c.list_chats(limit=1)
        assert c.calls_last_minute() == len(r.site.seen) == 3
        r.clock.t += 30
        assert c.calls_last_minute() == 2
        r.clock.t -= 3600
        assert c.calls_last_minute() == 0
        r.site.routes[COUNTER] = requests.ReadTimeout("x")
        refusal(c.unread_total)
        assert c.calls_last_minute() == 1


def test_the_background_walk_brings_what_came_from_the_settled_second_on() -> None:
    with world() as (w, r):
        c = shim(r)
        rows = c.thread_since(FAN, (S0 + 3) * 1000)
        assert [(x["uid"], x["ms"]) for x in rows] == [(uid(70, 1), (S0 + 70) * 1000 + 187)]
        assert rows[0]["message"]["id"] == str(((S0 + 70) * 1000 + 187) * 1000 + 500)
        assert rows[0]["request_id"] is None and w.calls == ["thread"]
        assert len(c.thread_since(FAN, (S0 + 2) * 1000 + 999)) == len(c.thread_since(FAN, None)) == 2


def test_every_other_client_name_the_relay_reaches_is_refused_with_a_reason() -> None:
    import test_platform_capability as capability
    surface, routes = capability.scan()
    unreached = {name: "see UNREACHED in test_platform_capability" for name in (
        "_proxy_ip", "close_signed_sessions", "get", "post", "get_json", "session_path", "request",
        "unread_chat_fan_ids")}
    module = SimpleNamespace(__name__="loyalfans_backend", Shim=LoyalFansShimClient)
    assert capability.failures([module], surface, routes, {"loyalfans_backend": unreached}) == []


def test_only_the_reads_and_a_text_are_built() -> None:
    import test_platform_capability as capability
    built = {n for n in capability.scan()[0] if classify(LoyalFansShimClient, n)[0] == "built"}
    assert {n for n in built if not n.startswith("__")} == {
        "account_id", "proxy_label", "proxy_url", "egress_ip", "me", "list_chats", "get_chat", "get_user",
        "get_messages", "send_message"}


def test_a_refused_name_makes_no_request_and_says_why() -> None:
    with site() as (c, r):
        for name, reason in loyalfans_refused.REFUSED.items():
            e = refusal(lambda: getattr(c, name)("1", text="x"))
            assert type(e) is LoyalFansBlocked and e.status_code == 501 and str(e) == f"{name}: {reason}"
            assert e.reason == f"not_built:{name}"
            assert classify(c, name) == ("blocked", reason) and len(reason) > 20
        assert {"send_mass_message", "schedule_message", "follow_user", "mark_chat_read", "mark_chat_unread",
                "chat_media", "block_user", "vault_media"} <= loyalfans_refused.REFUSED.keys()
        assert r.site.seen == []


def test_the_gate_hears_which_send_is_refused_before_a_claim() -> None:
    asked = {"text": "hi", "locked_text": False, "price": 0, "media_files": [], "previews": [], "is_forward": False,
             "reply_to_message_id": None, "tagged_users": [], "giphy_id": None, "rf_guest": [], "rf_partner": [],
             "auto_tag": False, "saved_reply_id": 7, "accept_consent": False}
    refuse = LoyalFansShimClient.send_refusal
    assert refuse(asked) is None and refuse({"text": "hi"}) is None and refuse({"accept_consent": False}) is None
    for name, value, reason in (
            ("price", 5, "price"), ("media_files", [1], "media_files"), ("previews", [1], "previews"),
            ("locked_text", True, "locked_text"), ("reply_to_message_id", 1, "reply_to_message_id"),
            ("is_forward", True, "forward_message"), ("tagged_users", [1], "tagged_users"),
            ("tagged_users", True, "tagged_users"), ("giphy_id", "x", "gif_lookup"), ("rf_guest", [1], "rf_guest"),
            ("rf_partner", [1], "rf_partner"), ("auto_tag", True, "auto_tag"),
            ("accept_consent", True, "accept_consent"), ("something_new", 1, "something_new")):
        assert refuse({**asked, name: value}) == f"platform_lacks:{reason}", name
    for text in ("", None, "  \n"):
        assert refuse({**asked, "text": text}) == "platform_lacks:text_length", text


def service_code() -> list[Path]:
    return [p for p in (ROOT / "loyalfans").glob("*.py") if not p.name.startswith("test_")]


def test_nothing_in_service_names_the_socket_host() -> None:
    files = [p for p in (ROOT / "service").rglob("*.py")
             if not p.name.startswith("test_") and "tests" not in p.relative_to(ROOT / "service").parts]
    assert "server.py" in {p.name for p in files}
    assert [str(p) for p in files if "interact.loyalfans" in p.read_text(encoding="utf-8").lower()] == []


def test_no_service_code_names_the_calls_that_mark_a_chat() -> None:
    for path in service_code():
        text = path.read_text()
        assert "mark-conversation" not in text and "messages/gallery" not in text, path.name


def test_one_file_opens_the_socket_it_sends_no_event_and_has_no_flag() -> None:
    files = service_code()
    assert {"loyalfans_shim.py", "loyalfans_client.py", "loyalfans_thread.py", "loyalfans_socket.py"} <= {
        p.name for p in files}
    for path in files:
        text = path.read_text()
        assert not re.search(r"environ|getenv", text), path.name
        if path.name == "loyalfans_socket.py":
            assert "private-message-seen" not in text and '"42' not in text
            assert re.findall(r"\.send\((.*)\)\n", text) == ['"3"', '"40" + json.dumps({"clientId": self._client_id})']
            continue
        for word in ("interact.loyalfans", "socket.io", "wss:", "websocket", "engineio", "socketio"):
            assert word not in text.lower(), (path.name, word)
        for node in ast.walk(ast.parse(text)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not {n.split(".")[0] for n in names} & {"websockets", "websocket", "socketio", "wsproto", "socket"}


def test_a_tip_an_unlocked_message_and_a_paid_text_reach_the_app_as_what_they_are() -> None:
    with site(routes={THREAD: (200, fixture("thread_money"))}) as (c, _):
        tip, lcm, paid = c.get_messages(c.fan_alias(FAN))["list"]
    money = ("price", "isFree", "isOpened", "isTip", "tipAmount")
    assert {k: tip[k] for k in money if k in tip} == {"isTip": True, "tipAmount": 1} and tip["text"] == ""
    assert {k: lcm[k] for k in money if k in lcm} == {"price": 1, "isFree": False, "isOpened": True}
    assert not [k for k in money if k in paid]
    assert lcm["createdAt"].startswith("2026-01-02T03:05:45")


def test_a_message_keeps_its_id_and_time_over_the_unlock() -> None:
    sent = fixture("thread_money")
    row_ = sent["messages"][0]
    sold = S0 + 100
    row_.update(is_locked=True, created_at={**row_["created_at"], "timestamp": str(sold * 1000 + 187)})
    with site(routes={THREAD: (200, sent)}) as (c, r):
        before = next(m for m in c.get_messages(c.fan_alias(FAN))["list"] if m.get("price"))
        r.site.routes[THREAD] = (200, fixture("thread_money"))
        after = next(m for m in c.get_messages(c.fan_alias(FAN))["list"] if m.get("price"))
    assert (before["isOpened"], after["isOpened"]) == (False, True)
    assert before["id"] == after["id"] and before["createdAt"][:19] == after["createdAt"][:19]


def test_a_tip_without_a_usable_gross_shows_as_a_tip_without_an_amount() -> None:
    for gross in (None, "1", True, 0, -1, float("inf")):
        body = fixture("thread_money")
        body["messages"][1]["tips_gross_value"] = gross
        with site(routes={THREAD: (200, body)}) as (c, _):
            tip = c.get_messages(c.fan_alias(FAN))["list"][0]
        assert tip["isTip"] is True and "tipAmount" not in tip, gross


def test_our_own_tip_flag_and_a_priceless_locked_message_claim_no_money() -> None:
    body = fixture("thread_money")
    body["messages"][0]["price"] = 0
    body["messages"][1]["own"] = True
    with site(routes={THREAD: (200, body)}) as (c, _):
        assert not [k for m in c.get_messages(c.fan_alias(FAN))["list"] for k in ("price", "isTip", "tipAmount") if k in m]
