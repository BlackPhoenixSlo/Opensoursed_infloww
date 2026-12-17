#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import json  # noqa: E402
import logging  # noqa: E402
from urllib.parse import parse_qs, urlsplit  # noqa: E402

from _sse import next_non_ping  # noqa: E402
import event_transcoder  # noqa: E402
import events  # noqa: E402
import events_decide as ed  # noqa: E402
import events_persist  # noqa: E402
import purchase_notifications as pn  # noqa: E402
import push_send  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from purchase_poll_decide import Outcome  # noqa: E402
from db import write_telemetry  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message  # noqa: E402

_ACC = "acc_pn"
_FAN = 800000741
_MSG = 10491720677794
_NOW = datetime(2026, 7, 21, 15, 26, 0)
_OK = Outcome("ok")

_REAL = {
    "id": 117301756206,
    "type": "paided_message",
    "subType": "subscriber_pay_for_chat_message",
    "createdAt": "2026-07-21T15:26:00+00:00",
    "isRead": True,
    "text": ("has purchased your <a href='https://onlyfans.com/my/chats/chat/"
             "800000741?firstId=10491720677794'>message</a> for $6.00!"),
    "replacePairs": {
        "{NAME}": "Daniel",
        "{MESSAGE_LINK}": ("<a href='https://onlyfans.com/my/chats/chat/"
                           "800000741?firstId=10491720677794'>message</a>"),
        "{AMOUNT}": "$6.00",
    },
    "canGoToProfile": True,
}


class _FakeClient:
    def __init__(self, items): self.items = items; self.calls = 0
    def get_json(self, path):
        self.calls += 1
        assert "type=purchases" in path, path
        return {"list": self.items}


async def _seed(*, msg_id: int = _MSG, fan_id: int = _FAN,
                direction: str = "out", price_cents: int = 600) -> None:
    async with get_session() as s:
        if await s.get(Account, _ACC) is None:
            s.add(Account(id=_ACC))
        if await s.get(Fan, (_ACC, fan_id)) is None:
            s.add(Fan(account_id=_ACC, fan_id=fan_id))
        s.add(Message(account_id=_ACC, fan_id=fan_id, message_id=msg_id,
                      direction=direction, price_cents=price_cents,
                      is_paid=False, created_at=_NOW))
        await s.commit()


async def _is_paid(msg_id: int = _MSG, fan_id: int = _FAN) -> bool:
    async with get_session() as s:
        m = await s.get(Message, (_ACC, fan_id, msg_id))
    return bool(m.is_paid) if m else False



async def case_parses_real_payload() -> None:
    p = pn.parse_purchase(_REAL)
    assert p is not None, "the real captured payload must parse"
    assert p["fan_id"] == _FAN, p
    assert p["message_id"] == _MSG, p
    assert p["amount_cents"] == 600, p
    assert p["notif_id"] == 117301756206, p


async def case_ignores_non_chat_and_junk() -> None:
    other = dict(_REAL, subType="subscriber_pay_for_post")
    assert pn.parse_purchase(other) is None, "non-chat subtype must be ignored"
    assert pn.parse_purchase(dict(_REAL, type="favorited")) is None
    assert pn.parse_purchase({"type": "paided_message", "text": "hi"}) is None
    for junk in (None, "", 42, [], {}):
        assert pn.parse_purchase(junk) is None, junk


_POST = {"id": 5, "type": "paided_post", "subType": "your_post_purchased",
         "replacePairs": {"{POST_URL}": "https://onlyfans.com/123456/handle",
                          "{PRICE}": "$10.00"},
         "user": {"id": 77}}

_CLASSIFY_TABLE = [
    ("real chat buy", _REAL, "chat_purchase"),
    ("chat, subType missing", {k: v for k, v in _REAL.items() if k != "subType"},
     "chat_purchase"),
    ("chat, link only in text", {k: v for k, v in _REAL.items() if k != "replacePairs"},
     "chat_purchase"),
    ("chat, foreign subType", dict(_REAL, subType="subscriber_pay_for_post"), "other"),
    ("chat, no link", {"type": "paided_message", "text": "hi"}, "other"),
    ("wall post buy", _POST, "post_purchase"),
    ("post, subType missing", {k: v for k, v in _POST.items() if k != "subType"},
     "post_purchase"),
    ("post, foreign subType", dict(_POST, subType="stream_purchased"), "other"),
    ("post, no fan", {k: v for k, v in _POST.items() if k != "user"}, "other"),
    ("post, no url", dict(_POST, replacePairs={}), "other"),
    ("unlock, no chat link", {"id": 6, "type": "paided_message", "text": "unlocked", "user": {"id": 78}}, "unlock"),
    ("unlock, foreign subType", dict(_REAL, subType="subscriber_pay_for_post", user={"id": 79}), "unlock"),
    ("favorited", dict(_REAL, type="favorited"), "other"),
    ("None", None, "other"),
    ("str", "", "other"),
    ("int", 42, "other"),
    ("list", [], "other"),
    ("empty dict", {}, "other"),
]


async def case_classify_table() -> None:
    for name, item, want in _CLASSIFY_TABLE:
        got = pn.classify(item)
        assert got == want, f"{name}: classify -> {got!r}, want {want!r}"



async def case_flip_and_idempotent() -> None:
    await _seed()
    assert not await _is_paid(), "starts unpaid"

    client = _FakeClient([_REAL])
    r1 = await pn.poll_purchases(_ACC, client)
    assert r1 == {"seen": 1, "flipped": 1, "posts": 0, "stamped": 0, "unresolved": 0, "outcome": _OK}, r1
    assert await _is_paid(), "the purchased message must be marked paid"

    r2 = await pn.poll_purchases(_ACC, client)
    assert r2 == {"seen": 1, "flipped": 0, "posts": 0, "stamped": 0, "unresolved": 0, "outcome": _OK}, r2
    assert await _is_paid()


async def case_never_flips_inbound_or_free() -> None:
    inbound_msg, free_msg = 555001, 555002
    await _seed(msg_id=inbound_msg, direction="in", price_cents=600)
    await _seed(msg_id=free_msg, direction="out", price_cents=0)

    for off, mid in enumerate((inbound_msg, free_msg)):
        n = dict(_REAL, id=117301756300 + off, replacePairs=dict(
            _REAL["replacePairs"],
            **{"{MESSAGE_LINK}": f"/chats/chat/{_FAN}?firstId={mid}"}))
        res = await pn.poll_purchases(_ACC, _FakeClient([n]))
        assert res["flipped"] == 0, (mid, res)
        assert not await _is_paid(mid), (
            "an inbound or free message must never be marked purchased")


async def case_scoped_to_the_right_fan() -> None:
    other_fan = 999888
    await _seed(msg_id=777001, fan_id=other_fan)
    n = dict(_REAL, id=117301756400, replacePairs=dict(
        _REAL["replacePairs"],
        **{"{MESSAGE_LINK}": f"/chats/chat/{_FAN}?firstId=777001"}))
    res = await pn.poll_purchases(_ACC, _FakeClient([n]))
    assert res["flipped"] == 0, res
    assert not await _is_paid(777001, other_fan), "wrong-fan row must stay unpaid"



async def case_poll_survives_a_broken_feed() -> None:
    class _Boom:
        def get_json(self, path): raise RuntimeError("OF 500")
    _empty = {"seen": 0, "flipped": 0, "posts": 0, "stamped": 0, "unresolved": 0}
    assert await pn.poll_purchases(_ACC, _Boom()) == {**_empty, "outcome": Outcome("error")}
    assert await pn.poll_purchases(_ACC, _FakeClient("not-a-list")) == {**_empty, "outcome": _OK}


class _Resp:
    def __init__(self, status: int, body, headers=None):
        self.status_code, self._body = status, body
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.headers = headers or {}
        self.url = "https://onlyfans.com/api2/v2/users/notifications"

    def json(self):
        return json.loads(self.text)


class _Answers:
    def __init__(self, status: int, body, headers=None): self.r = _Resp(status, body, headers); self.calls = 0
    def get_json(self, path):
        self.calls += 1
        raise OFAPIError(f"{self.r.status_code} for {self.r.url}\n{self.r.text[:500]}", response=self.r)


async def case_poll_outcome_per_answer() -> None:
    too_many = {"error": {"code": 0, "message": "Too many requests. Please allow 7 seconds"}}
    rows = [
        (_FakeClient([]), _OK),
        (_Answers(429, {"error": {"code": 0, "message": "Too many requests."}}, {"Retry-After": "45"}),
         Outcome("rate_limited", retry_after_s=45.0)),
        (_Answers(429, too_many, {"Retry-After": "12"}), Outcome("rate_limited", retry_after_s=12.0)),
        (_Answers(429, too_many), Outcome("rate_limited", retry_after_s=7.0)),
        (_Answers(429, too_many, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
         Outcome("rate_limited", retry_after_s=7.0)),
        (_Answers(429, {"error": {"code": 0, "message": "Too many requests."}}), Outcome("rate_limited")),
        (_Answers(400, {"error": {"code": 301, "message": "Wrong user."}}), Outcome("dead", reason="wrong_user")),
        (_Answers(400, {"error": {"code": 101, "message": "Confirm", "payload": {"otpState": {}, "strong": False}}}),
         Outcome("dead", reason="otp_required")),
        (_Answers(401, {"error": {"code": 401, "message": "Unauthorized"}}), Outcome("unauthorized")),
        (_Answers(500, {"error": {"code": 0, "message": "internal"}}), Outcome("error")),
        (_Answers(403, "<html>cf</html>"), Outcome("error")),
    ]
    for client, want in rows:
        got = await pn.poll_purchases(_ACC, client)
        assert got["outcome"] == want, (client, got, want)
        assert got["seen"] == 0 or want == _OK


class _Paged:
    def __init__(self, items): self.items = items; self.offsets = []
    def get_json(self, path):
        q = parse_qs(urlsplit(path).query)
        off, lim = int(q["offset"][0]), int(q["limit"][0])
        self.offsets.append(off)
        return {"list": self.items[off:off + lim]}


async def case_catch_up_pages_back_to_a_seen_notification() -> None:
    base_msg, base_id = 991_000, 117_400_000
    await _seed(msg_id=base_msg)
    old = _fresh_notif(base_id, fan_id=_FAN, msg_id=base_msg, age_s=600)
    assert (await pn.poll_purchases(_ACC, _Paged([old])))["flipped"] == 1
    new = []
    for i in range(1, 13):
        await _seed(msg_id=base_msg + i)
        new.append(_fresh_notif(base_id + i, fan_id=_FAN, msg_id=base_msg + i, age_s=60 - i))
    new.reverse()
    tail = [_fresh_notif(base_id - j, fan_id=_FAN, msg_id=1 + j, age_s=900) for j in range(1, 20)]
    feed = _Paged(new + [old] + tail)
    got = await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert feed.offsets == [0, 10], f"stops at the page holding the seen one, read {feed.offsets}"
    assert got["flipped"] == 12 and got["outcome"] == _OK, got
    for i in range(1, 13):
        assert await _is_paid(base_msg + i), i
    many = [_fresh_notif(117_500_000 + i, fan_id=_FAN, msg_id=992_000 + i) for i in range(40)]
    feed = _Paged(many)
    got = await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert feed.offsets == [0, 10, 20] and got["seen"] == 30, (feed.offsets, got)
    feed = _Paged(many)
    await pn.poll_purchases(_ACC, feed, limit=10)
    assert feed.offsets == [0], feed.offsets
    feed = _Paged(many[:4])
    await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert feed.offsets == [0], feed.offsets
    class _Second(_Paged):
        def get_json(self, path):
            if self.offsets:
                self.offsets.append(-1)
                raise OFAPIError("429 for x\n{}", response=_Resp(429, {"error": {"message": "Too many"}}))
            return super().get_json(path)
    feed = _Second([_fresh_notif(117_600_000 + i, fan_id=_FAN, msg_id=993_000 + i) for i in range(15)])
    got = await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert got["seen"] == 10 and got["outcome"] == Outcome("rate_limited"), got


async def case_failed_catch_up_resumes_past_its_own_pages() -> None:
    base_msg, base_id = 994_000, 117_700_000
    items = []
    for i in range(15):
        await _seed(msg_id=base_msg + i)
        items.append(_fresh_notif(base_id - i, fan_id=_FAN, msg_id=base_msg + i, age_s=60 + i))

    class _FailOnce(_Paged):
        failed = False
        def get_json(self, path):
            if self.offsets and not _FailOnce.failed:
                _FailOnce.failed = True
                self.offsets.append(-1)
                raise OFAPIError("500 for x\n{}", response=_Resp(500, {"error": {"message": "x"}}))
            return super().get_json(path)

    got = await pn.poll_purchases(_ACC, _FailOnce(items), limit=10, pages=3)
    assert got["flipped"] == 10 and got["outcome"] == Outcome("error"), got
    feed = _FailOnce(items)
    got = await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert feed.offsets == [0, 10], f"the retry must read page 1, read {feed.offsets}"
    assert got["flipped"] == 5 and got["outcome"] == _OK, got
    for i in range(15):
        assert await _is_paid(base_msg + i), i
    feed = _Paged(items)
    await pn.poll_purchases(_ACC, feed, limit=10, pages=3)
    assert feed.offsets == [0], f"a finished catch-up stops at the memo again, read {feed.offsets}"


def _fresh_notif(notif_id: int, *, fan_id: int, msg_id: int, age_s: int = 5) -> dict:
    when = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    link = (f"<a href='https://onlyfans.com/my/chats/chat/{fan_id}"
            f"?firstId={msg_id}'>message</a>")
    return {**_REAL, "id": notif_id, "createdAt": when.isoformat(),
            "text": f"has purchased your {link} for $6.00!",
            "replacePairs": {**_REAL["replacePairs"], "{MESSAGE_LINK}": link}}


async def _drain(q) -> list:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            break
    return out


async def case_live_poll_announces_the_buy_once() -> None:
    fan, msg = 5551, 991001
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900001, fan_id=fan, msg_id=msg)
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        first = await _drain(q)
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        second = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert len(first) == 1, f"a fresh buy must announce once, got {len(first)}"
    p = first[0]["purchase_notified"]
    assert first[0]["__account_id"] == _ACC, first[0]
    assert p["notif_id"] == "900001", p
    assert p["fan_id"] == fan and p["message_id"] == msg, p
    assert p["amount_cents"] == 600 and p["name"] == "Daniel", p
    assert second == [], f"a re-sighting must stay silent, got {second}"


async def case_backfill_never_announces() -> None:
    fan, msg = 5552, 991002
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900002, fan_id=fan, msg_id=msg)
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.backfill_purchases(_ACC, _FakeClient([item]), page_size=50)
        evs = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert evs == [], f"backfill must be silent, got {evs}"
    assert await _is_paid(msg, fan), "backfill must still flip is_paid"


async def case_stale_purchase_is_not_announced() -> None:
    fan, msg = 5553, 991003
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900003, fan_id=fan, msg_id=msg, age_s=6 * 60 * 60)
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        evs = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert evs == [], f"a 6h-old purchase must not toast, got {evs}"
    assert await _is_paid(msg, fan), "stale or not, it must still flip is_paid"


async def case_announce_does_not_wait_on_the_flip() -> None:
    fan, msg = 5554, 991004
    item = _fresh_notif(900004, fan_id=fan, msg_id=msg)
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        first = await _drain(q)
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        second = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert not await _is_paid(msg, fan), "precondition: nothing to flip"
    assert len(first) == 1, f"an unflippable buy must still announce, got {len(first)}"
    assert second == [], f"a retrying buy must not re-toast, got {second}"


async def case_name_is_coerced_at_the_wire_edge() -> None:
    fan_a, fan_b = 5555, 5556
    weird = _fresh_notif(900005, fan_id=fan_a, msg_id=991005)
    weird["replacePairs"] = {**weird["replacePairs"], "{NAME}": 12345}
    nameless = _fresh_notif(900006, fan_id=fan_b, msg_id=991006)
    nameless["replacePairs"] = {k: v for k, v in nameless["replacePairs"].items()
                                if k != "{NAME}"}
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([weird, nameless]))
        evs = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert len(evs) == 2, f"both buys must announce, got {len(evs)}"
    by_id = {e["purchase_notified"]["notif_id"]: e["purchase_notified"] for e in evs}
    assert by_id["900005"]["name"] == "12345", by_id["900005"]
    assert by_id["900006"]["name"] is None, by_id["900006"]


async def case_a_buy_with_nobody_watching_pings_when_a_tab_arrives() -> None:
    fan, msg = 5557, 991007
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900007, fan_id=fan, msg_id=msg)

    # SSE has no mailbox: with no tab the ping stays unclaimed and is re-offered on the next poll
    await pn.poll_purchases(_ACC, _FakeClient([item]))
    assert await _is_paid(msg, fan), "the unheard poll must still do its real job"

    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        arrived = await _drain(q)
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        after = await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)

    assert len(arrived) == 1, f"the buy must ping once a tab is open, got {len(arrived)}"
    assert arrived[0]["purchase_notified"]["notif_id"] == "900007", arrived[0]
    assert after == [], f"and exactly once — got {after}"


async def case_an_all_scope_tab_counts_as_somebody_watching() -> None:
    fan, msg = 5558, 991008
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900008, fan_id=fan, msg_id=msg)
    q = await events.subscribe("all")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        first = await _drain(q)
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        second = await _drain(q)
    finally:
        await events.unsubscribe("all", q)

    assert len(first) == 1, f"an all-scope tab must be pinged, got {len(first)}"
    assert second == [], f"and the claim must stick, got {second}"


async def _poll_watched(item: dict) -> list:
    q = await events.subscribe(f"model:{_ACC}")
    try:
        await pn.poll_purchases(_ACC, _FakeClient([item]))
        return await _drain(q)
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)


def _fresh_ring() -> None:
    pn._RINGED_NOTIFS.clear()
    events._ring = events.ed.Rings(events._EPOCH)


class _Req:
    headers: dict = {}

    async def is_disconnected(self) -> bool:
        return False


async def case_pop_up_window_is_thirty_minutes() -> None:
    for n, (age_min, want) in enumerate(((11, 1), (29, 1), (31, 0))):
        fan, msg = 5620 + n, 991120 + n
        await _seed(msg_id=msg, fan_id=fan)
        got = await _poll_watched(_fresh_notif(900120 + n, fan_id=fan, msg_id=msg, age_s=age_min * 60))
        assert len(got) == want, f"{age_min} min old sale: want {want} pop-up, got {got}"
        assert await _is_paid(msg, fan), f"{age_min} min: still flips is_paid"


async def case_post_buy_and_linkless_unlock_announce() -> None:
    import ownership
    when = datetime.now(timezone.utc).isoformat()
    post = {**_POST, "id": 900201, "createdAt": when}
    unlock = {"id": 900202, "type": "paided_message", "createdAt": when, "text": "unlocked",
              "user": {"id": 5701}, "replacePairs": {"{AMOUNT}": "$4.00"}}
    real = ownership.try_stamp_post

    async def _stamp(*_a, **_k):
        return {"stamped": 0, "resolved": True}
    ownership.try_stamp_post = _stamp
    try:
        got = [f["purchase_notified"] for f in await _poll_watched(post) + await _poll_watched(unlock)]
        again = await _poll_watched(post)
    finally:
        ownership.try_stamp_post = real
    assert [(g["notif_id"], g["fan_id"], g["amount_cents"]) for g in got] == [
        ("900201", 77, 1000), ("900202", 5701, 400)], got
    assert got[0]["post_id"] == 123456 and "message_id" not in got[0], got[0]
    assert "message_id" not in got[1] and "post_id" not in got[1], got[1]
    assert again == [], f"a re-seen post buy stays silent, got {again}"


async def case_late_flip_pokes_followup_without_pop_up() -> None:
    import automation_executor
    fan, msg = 5609, 991109
    await _seed(msg_id=msg, fan_id=fan)
    poked: list = []
    real = automation_executor.poke_rule
    automation_executor.poke_rule = lambda acc, kind: poked.append((acc, kind))
    try:
        got = await _poll_watched(_fresh_notif(900109, fan_id=fan, msg_id=msg, age_s=45 * 60))
    finally:
        automation_executor.poke_rule = real
    assert got == [], f"a 45 min old sale must not pop up, got {got}"
    assert poked == [(_ACC, "purchase_followup")], f"a 45 min old flip must poke the follow-up, got {poked}"


def _ringed(notif_id: str) -> int:
    return sum(1 for ring in events._ring.rings.values() for _seq, f in ring
               if (f.get("purchase_notified") or {}).get("notif_id") == notif_id)


async def case_unheard_polls_ring_the_sale_once() -> None:
    fan, msg = 5606, 991106
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900106, fan_id=fan, msg_id=msg)
    _fresh_ring()
    offered: list = []
    real = push_send.offer
    push_send.offer = lambda frame: (offered.append(frame), real(frame))[1]
    try:
        for _ in range(10):
            await pn.poll_purchases(_ACC, _FakeClient([item]))
        arrived = await _poll_watched(item)
        again = await _poll_watched(item)
    finally:
        push_send.offer = real
    assert _ringed("900106") == 1, f"10 unheard polls must ring one copy, got {_ringed('900106')}"
    assert len(arrived) == 1 and arrived[0]["purchase_notified"]["notif_id"] == "900106", arrived
    assert again == [], f"a tab that connects later gets it once, got {again}"
    pushed = [f for f in offered if "purchase_notified" in f]
    assert len(pushed) == 11, f"push is offered every broadcast as before (it dedupes per device), got {len(pushed)}"


async def case_a_reconnect_replays_an_unheard_sale_once() -> None:
    fan, msg = 5618, 991118
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900118, fan_id=fan, msg_id=msg)
    _fresh_ring()

    def stream(last=None):
        return events.sse_stream(_Req(), f"model:{_ACC}", accounts=frozenset({_ACC}), last_event_id=last, tab=True)

    gen = stream()
    await next_non_ping(gen)
    head = await next_non_ping(gen)
    await gen.aclose()
    last = head.decode().partition("id: ")[2].split("\n")[0]
    assert last, head
    for _ in range(3):
        await pn.poll_purchases(_ACC, _FakeClient([item]))
    gen = stream(last)
    got = b""
    try:
        with contextlib.suppress(TimeoutError):
            while True:
                got += await next_non_ping(gen, timeout=0.5)
    finally:
        await gen.aclose()
    assert got.count(b"900118") == 1, got


def _ws_frame(item: dict) -> dict:
    return {"new_message": {**item, "id": str(item["id"])}, "__account_id": _ACC}


async def _watch(*steps) -> list[list]:
    q = await events.subscribe(f"model:{_ACC}")
    out = []
    try:
        for step in steps:
            await step()
            out.append(await _drain(q))
    finally:
        await events.unsubscribe(f"model:{_ACC}", q)
    return out


async def _transcode_all(*frames) -> None:
    for f in frames:
        await events.handle_event(f)


async def case_live_frame_announces_then_poll_stays_silent() -> None:
    fan, msg = 5561, 991011
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900011, fan_id=fan, msg_id=msg)
    live, poll = await _watch(
        lambda: events.handle_event(_ws_frame(item)),
        lambda: pn.poll_purchases(_ACC, _FakeClient([item])))

    assert len(live) == 1, f"the live new_message frame must announce, got {live}"
    p = live[0]["purchase_notified"]
    assert p["notif_id"] == "900011" and p["fan_id"] == fan and p["message_id"] == msg, p
    assert p["amount_cents"] == 600 and p["name"] == "Daniel", p
    assert poll == [], f"the poll must not re-announce a live-announced buy, got {poll}"
    assert await _is_paid(msg, fan), "the poll still flips is_paid"


async def case_poll_then_live_frame_stays_silent() -> None:
    fan, msg = 5562, 991012
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900012, fan_id=fan, msg_id=msg)
    poll, live = await _watch(
        lambda: pn.poll_purchases(_ACC, _FakeClient([item])),
        lambda: events.handle_event(_ws_frame(item)))

    assert len(poll) == 1, f"the poll must announce, got {poll}"
    assert live == [], f"a late live frame must not re-announce, got {live}"


async def case_live_frame_missing_fields_leaves_it_to_the_poll() -> None:
    fan, msg = 5563, 991013
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900013, fan_id=fan, msg_id=msg)
    broken = {k: v for k, v in item.items() if k not in ("replacePairs", "text")}
    live, poll = await _watch(
        lambda: events.handle_event(_ws_frame(broken)),
        lambda: pn.poll_purchases(_ACC, _FakeClient([item])))

    assert live == [], f"a frame without the message link cannot announce, got {live}"
    assert len(poll) == 1, f"the poll must still announce it, got {poll}"


async def case_other_new_message_frames_stay_silent() -> None:
    tip = {**_fresh_notif(900014, fan_id=5564, msg_id=991014), "type": "tip", "subType": "new_tips"}
    sub = {**_fresh_notif(900015, fan_id=5565, msg_id=991015), "type": "subscribed",
           "subType": "new_subscriber"}
    (got,) = await _watch(lambda: _transcode_all(_ws_frame(tip), _ws_frame(sub)))
    assert got == [], f"only chat purchases announce here (tips toast live already), got {got}"


async def _watch_with_push(*steps) -> tuple[list[list], list]:
    offered: list = []
    real = push_send.offer
    push_send.offer = lambda frame: (offered.append(frame), real(frame))[1]
    try:
        got = await _watch(*steps)
    finally:
        push_send.offer = real
    return got, [f for f in offered if "purchase_notified" in f]


async def case_replayed_live_frame_stays_silent() -> None:
    fan, msg = 5566, 991016
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900016, fan_id=fan, msg_id=msg)
    (replay, poll), pushed = await _watch_with_push(
        lambda: events.handle_event({**_ws_frame(item), "__replay": True}),
        lambda: pn.poll_purchases(_ACC, _FakeClient([item])))

    assert replay == [], f"a replayed new_message frame must not announce, got {replay}"
    assert len(poll) == 1, f"the replay must not claim the sale from the poll, got {poll}"
    assert len(pushed) == 1, f"only the poll's announce may push, got {pushed}"


async def case_bad_live_shapes_raise_nothing() -> None:
    fan, msg = 5567, 991017
    item = _fresh_notif(900017, fan_id=fan, msg_id=msg)
    zero_fan = "<a href='https://onlyfans.com/my/chats/chat/0?firstId=991017'>message</a>"
    shapes = {
        "no id": {k: v for k, v in item.items() if k != "id"},
        "None": None,
        "list": [item],
        "string": "paided_message",
        "junk link": {**item, "text": "junk", "replacePairs": {**item["replacePairs"], "{MESSAGE_LINK}": "junk"}},
        "non-numeric user id": {**item, "text": zero_fan, "user": {"id": "abc"},
                                "replacePairs": {**item["replacePairs"], "{MESSAGE_LINK}": zero_fan}},
    }
    for name, payload in shapes.items():
        try:
            (got,), pushed = await _watch_with_push(lambda p=payload: _expect_none(pn.announce_live(_ACC, p)))
        except Exception as e:  # noqa: BLE001
            raise AssertionError(f"{name}: announce_live raised {e!r}") from e
        assert got == [] and pushed == [], f"{name}: must not announce, got {got} pushed {pushed}"


async def _expect_none(coro) -> None:
    res = await coro
    assert res is None, f"announce_live returns None, got {res!r}"


async def case_degraded_live_frame_leaves_it_to_the_poll() -> None:
    for n, (name, degrade) in enumerate({
        "blank id": lambda it: {**it, "id": ""},
        "missing amount": lambda it: {**it, "replacePairs": {k: v for k, v in it["replacePairs"].items()
                                                             if k != "{AMOUNT}"}},
        "$0 amount": lambda it: {**it, "replacePairs": {**it["replacePairs"], "{AMOUNT}": "$0.00"}},
    }.items()):
        fan, msg = 5570 + n, 991020 + n
        await _seed(msg_id=msg, fan_id=fan)
        item = _fresh_notif(900020 + n, fan_id=fan, msg_id=msg)
        live, poll = await _watch(
            lambda: pn.announce_live(_ACC, {**degrade(item), "id": str(degrade(item)["id"])}),
            lambda: pn.poll_purchases(_ACC, _FakeClient([item])))
        assert live == [], f"{name}: a degraded live frame must stay silent, got {live}"
        assert len(poll) == 1, f"{name}: the poll must still announce once, got {poll}"


async def case_two_live_frames_announce_once() -> None:
    fan, msg = 5575, 991025
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900025, fan_id=fan, msg_id=msg)
    first, second = await _watch(
        lambda: events.handle_event(_ws_frame(item)),
        lambda: events.handle_event(_ws_frame(item)))
    assert len(first) == 1, f"the first live frame must announce, got {first}"
    assert second == [], f"a second live frame for the same sale must stay silent, got {second}"


async def case_stale_live_frame_stays_silent() -> None:
    fan, msg = 5576, 991026
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900026, fan_id=fan, msg_id=msg, age_s=pn._ANNOUNCE_MAX_AGE_S + 60)
    (live,) = await _watch(lambda: events.handle_event(_ws_frame(item)))
    assert live == [], f"a live frame older than the freshness window must stay silent, got {live}"


class _AnnounceLines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if msg.startswith("purchase_announce "):
            self.lines.append(msg)


async def case_announce_log_line_names_its_source() -> None:
    logger = logging.getLogger("of-relay.purchase_notif")
    seen = _AnnounceLines()
    level = logger.level
    logger.addHandler(seen)
    logger.setLevel(logging.INFO)
    try:
        def step(name, fn):
            async def run():
                before = len(seen.lines)
                await fn()
                got[name] = seen.lines[before:]
            return run

        got: dict[str, list[str]] = {}
        items = []
        for n in range(5):
            await _seed(msg_id=991030 + n, fan_id=5580 + n)
            age = pn._ANNOUNCE_MAX_AGE_S + 60 if n == 3 else 5
            items.append(_fresh_notif(900030 + n, fan_id=5580 + n, msg_id=991030 + n, age_s=age))
        live, poll_only, replay, stale, degraded = items
        await _watch(
            step("live", lambda: events.handle_event(_ws_frame(live))),
            step("live again", lambda: events.handle_event(_ws_frame(live))),
            step("poll after live", lambda: pn.poll_purchases(_ACC, _FakeClient([live]))),
            step("poll", lambda: pn.poll_purchases(_ACC, _FakeClient([poll_only]))),
            step("replay", lambda: events.handle_event({**_ws_frame(replay), "__replay": True})),
            step("stale", lambda: events.handle_event(_ws_frame(stale))),
            step("degraded", lambda: events.handle_event(
                _ws_frame({**degraded, "replacePairs": {**degraded["replacePairs"], "{AMOUNT}": "$0.00"}}))),
        )
    finally:
        logger.removeHandler(seen)
        logger.setLevel(level)

    assert len(got["live"]) == 1 and "source=live" in got["live"][0] and "notif=900030" in got["live"][0], got
    assert len(got["poll"]) == 1 and "source=poll" in got["poll"][0] and "notif=900031" in got["poll"][0], got
    for name in ("live again", "poll after live", "replay", "stale", "degraded"):
        assert got[name] == [], f"{name}: no purchase_announce line, got {got[name]}"
    assert len(seen.lines) == 2, seen.lines


async def case_payload_names_source_and_tier() -> None:
    pn._LAST_POLL_TIER.pop(_ACC, None)
    items = []
    for n in range(4):
        await _seed(msg_id=991040 + n, fan_id=5590 + n)
        items.append(_fresh_notif(900040 + n, fan_id=5590 + n, msg_id=991040 + n))
    live_untiered, poll_fast, live_slow, poll_slow = items

    def tiered(tier, fn):
        async def run():
            pn.note_poll_tier(_ACC, tier)
            await fn()
        return run
    try:
        got = await _watch(
            lambda: events.handle_event(_ws_frame(live_untiered)),
            tiered("fast", lambda: pn.poll_purchases(_ACC, _FakeClient([poll_fast]))),
            tiered("slow", lambda: events.handle_event(_ws_frame(live_slow))),
            tiered("slow", lambda: pn.poll_purchases(_ACC, _FakeClient([poll_slow]))),
        )
    finally:
        pn._LAST_POLL_TIER.pop(_ACC, None)
    payloads = [[f["purchase_notified"] for f in step] for step in got]
    assert all(len(p) == 1 for p in payloads), payloads
    (a,), (b,), (c,), (d,) = payloads
    assert a["source"] == "live" and "tier" not in a, a
    assert b["source"] == "poll" and b["tier"] == "fast", b
    assert c["source"] == "live" and c["tier"] == "slow", c
    assert d["source"] == "poll" and d["tier"] == "slow", d


async def case_a_poll_notes_its_tier_before_the_feed_read() -> None:
    import purchase_poll as pp
    seen: list = []
    real = pp.run_fast_tick

    async def tick(account_id):
        seen.append(pn._LAST_POLL_TIER.get(account_id))
        return {}
    pp.run_fast_tick = tick
    try:
        await pp._poll_once(_ACC, "slow")
        await pp._poll_once(_ACC, "fast")
    finally:
        pp.run_fast_tick = real
        pp._poll_state.pop(_ACC, None)
        pn._LAST_POLL_TIER.pop(_ACC, None)
    assert seen == ["slow", "fast"], seen


async def _blocked_worker(gate: asyncio.Event, entered: asyncio.Event):
    real_insert, real_queue = events_persist.insert_events, events_persist._persist_queue

    async def held(rows):
        entered.set()
        await gate.wait()
        return await real_insert(rows)

    events_persist.insert_events = held
    events_persist._persist_queue = events_persist._Lanes(100)
    worker = asyncio.create_task(events_persist._persist_worker_loop())

    def undo():
        worker.cancel()
        events_persist.insert_events, events_persist._persist_queue = real_insert, real_queue
    return undo


async def case_live_announce_beats_a_blocked_persist_batch() -> None:
    fan, msg = 5590, 991090
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900090, fan_id=fan, msg_id=msg)
    tip = {**_fresh_notif(900190, fan_id=5690, msg_id=991190), "type": "tip", "subType": "new_tips"}
    gate, entered = asyncio.Event(), asyncio.Event()
    undo = await _blocked_worker(gate, entered)
    try:
        await events.handle_event(_ws_frame(tip))
        await asyncio.wait_for(entered.wait(), 2)
        (live,) = await _watch(lambda: events.handle_event(_ws_frame(item)))
    finally:
        gate.set()
        await asyncio.sleep(0.1)
        undo()
    assert len(live) == 1 and live[0]["purchase_notified"]["notif_id"] == "900090", live


async def case_full_persist_queue_still_announces() -> None:
    fan, msg = 5591, 991091
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900091, fan_id=fan, msg_id=msg)
    real_queue = events_persist._persist_queue
    full = events_persist._Lanes(1)
    full.dms.append((0, ed.PersistItem(_ACC, "chat_message", {}, {}, True)))
    events_persist._persist_queue = full
    try:
        (live,) = await _watch(lambda: events.handle_event(_ws_frame(item)))
    finally:
        events_persist._persist_queue = real_queue
    assert full.qsize() == 1 and not full.rest, "the frame itself was dropped by the full queue"
    assert len(live) == 1 and live[0]["purchase_notified"]["notif_id"] == "900091", live


async def case_a_failing_live_announce_still_persists_and_broadcasts() -> None:
    fan, msg = 5592, 991092
    item = _fresh_notif(900092, fan_id=fan, msg_id=msg)
    frame = _ws_frame(item)
    sent: list = []
    drops: list = []

    async def broken(*a):
        raise RuntimeError("announce blew up")

    async def spy(event):
        sent.append(event)
        return 0

    real = (pn.announce_live, events.broadcast, events_persist._persist_queue, write_telemetry.drop)
    queue = events_persist._Lanes(100)
    pn.announce_live, events.broadcast, events_persist._persist_queue = broken, spy, queue
    write_telemetry.drop = lambda reason, *a, **kw: drops.append(reason)
    try:
        await events.handle_event(frame)
    finally:
        pn.announce_live, events.broadcast, events_persist._persist_queue, write_telemetry.drop = real
    assert [it.event for _seq, it in queue.rest] == [frame], "the frame must still be queued to persist"
    assert sent == [frame], f"the frame must still be broadcast, got {sent}"
    assert drops == ["announce_exception"], drops


async def case_one_announce_per_live_frame_at_receipt() -> None:
    fan, msg = 5593, 991093
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900093, fan_id=fan, msg_id=msg)
    logger = logging.getLogger("of-relay.purchase_notif")
    seen, level = _AnnounceLines(), logger.level
    logger.addHandler(seen)
    logger.setLevel(logging.INFO)
    me = asyncio.current_task()
    calls: list[bool] = []
    real_announce = pn.announce_live

    async def counted(*a):
        calls.append(asyncio.current_task() is me)
        return await real_announce(*a)

    pn.announce_live = counted
    gate, entered = asyncio.Event(), asyncio.Event()
    gate.set()
    undo = await _blocked_worker(gate, entered)
    try:
        async def drained():
            await events.handle_event(_ws_frame(item))
            for _ in range(100):
                if events_persist._persist_queue.empty() and not events_persist._inflight_items:
                    break
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.1)
        (got,) = await _watch(drained)
    finally:
        undo()
        pn.announce_live = real_announce
        logger.removeHandler(seen)
        logger.setLevel(level)
    assert entered.is_set(), "the worker must have persisted the frame"
    assert calls == [True], f"one announce, at receipt in handle_event, got {calls}"
    assert len([f for f in got if "purchase_notified" in f]) == 1, got
    assert len(seen.lines) == 1 and "source=live" in seen.lines[0], seen.lines


async def case_a_raising_fan_touch_still_announces_live() -> None:
    fan, msg = 5594, 991094
    await _seed(msg_id=msg, fan_id=fan)
    item = _fresh_notif(900094, fan_id=fan, msg_id=msg)
    touched: list[int] = []
    real_touch = event_transcoder._touch_fan_from_event

    async def broken(*a):
        touched.append(1)
        raise RuntimeError("fan touch blew up")

    event_transcoder._touch_fan_from_event = broken
    gate, entered = asyncio.Event(), asyncio.Event()
    gate.set()
    undo = await _blocked_worker(gate, entered)
    try:
        async def drained():
            await events.handle_event(_ws_frame(item))
            for _ in range(100):
                if events_persist._persist_queue.empty() and not events_persist._inflight_items:
                    break
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.1)
        (got,) = await _watch(drained)
    finally:
        undo()
        event_transcoder._touch_fan_from_event = real_touch
    assert touched == [1], f"the worker must have run the raising fan touch, got {touched}"
    buys = [f for f in got if "purchase_notified" in f]
    assert len(buys) == 1 and buys[0]["purchase_notified"]["notif_id"] == "900094", got


_harness.run(
    case_parses_real_payload,
    case_ignores_non_chat_and_junk,
    case_classify_table,
    case_flip_and_idempotent,
    case_never_flips_inbound_or_free,
    case_scoped_to_the_right_fan,
    case_poll_survives_a_broken_feed,
    case_poll_outcome_per_answer,
    case_catch_up_pages_back_to_a_seen_notification,
    case_failed_catch_up_resumes_past_its_own_pages,
    case_live_poll_announces_the_buy_once,
    case_backfill_never_announces,
    case_stale_purchase_is_not_announced,
    case_announce_does_not_wait_on_the_flip,
    case_name_is_coerced_at_the_wire_edge,
    case_a_buy_with_nobody_watching_pings_when_a_tab_arrives,
    case_an_all_scope_tab_counts_as_somebody_watching,
    case_pop_up_window_is_thirty_minutes,
    case_post_buy_and_linkless_unlock_announce,
    case_late_flip_pokes_followup_without_pop_up,
    case_unheard_polls_ring_the_sale_once,
    case_a_reconnect_replays_an_unheard_sale_once,
    case_live_frame_announces_then_poll_stays_silent,
    case_poll_then_live_frame_stays_silent,
    case_live_frame_missing_fields_leaves_it_to_the_poll,
    case_other_new_message_frames_stay_silent,
    case_replayed_live_frame_stays_silent,
    case_bad_live_shapes_raise_nothing,
    case_degraded_live_frame_leaves_it_to_the_poll,
    case_two_live_frames_announce_once,
    case_stale_live_frame_stays_silent,
    case_announce_log_line_names_its_source,
    case_payload_names_source_and_tier,
    case_a_poll_notes_its_tier_before_the_feed_read,
    case_live_announce_beats_a_blocked_persist_batch,
    case_full_persist_queue_still_announces,
    case_a_failing_live_announce_still_persists_and_broadcasts,
    case_one_announce_per_live_frame_at_receipt,
    case_a_raising_fan_touch_still_announces_live,
)
