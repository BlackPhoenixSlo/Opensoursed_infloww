#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
import send_ops  # noqa: E402
import send_tripwire  # noqa: E402
import sends_inflight  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Message  # noqa: E402
from loyalfans_shim import LoyalFansShimClient  # noqa: E402
from test_loyalfans_client import EXPIRED, INVALID, RELINKED, rig  # noqa: E402
from test_loyalfans_poll import Town  # noqa: E402
from test_loyalfans_session import refusal, saved  # noqa: E402
from test_loyalfans_shim import fan, shim  # noqa: E402

KEY = platforms.LOYALFANS.key
SEND = "POST /api/v2/messages/send-message"
OK = (200, {"success": True, "httpCode": 200})
FAN, OTHER = fan(1), fan(2)

send_ops.install(f"sqlite:///{_harness.DB_PATH}")


def _db(sql: str, args: tuple = ()) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c, c:
        return c.execute(sql, args).fetchall()


class Mail(Town):
    """Town that takes texts: `lands` says how many rows a text makes, and how long after its POST."""

    def __init__(self, r) -> None:
        super().__init__(r)
        self.posts: list[dict] = []
        self.rid: dict[str, str] = {}
        self.reply = OK
        self.lands: list[float] = [0.0]
        self.due: list[tuple[float, dict]] = []
        self.on_post = lambda body: None

    def answer(self, key, request):
        if key == SEND:
            body = json.loads(request.body)
            self.calls.append("send")
            self.posts.append(body)
            self.on_post(body)
            self.due += [(self.r.clock.t + s, body) for s in self.lands]
            return self.reply
        for at, body in [d for d in self.due if d[0] <= self.r.clock.t]:
            self.due.remove((at, body))
            self.rid[self.say(body["to_uid"], 100 + len(self.rid), own=True)] = body["request_id"]
        got = super().answer(key, request)
        if isinstance(got, tuple) and isinstance(got[1], dict) and "messages" in got[1]:
            got[1]["messages"] = [{**m, "request_id": self.rid.get(m["uid"])} for m in got[1]["messages"]]
        return got


class Desk:
    def __init__(self, r) -> None:
        self.w = r.site.routes = Mail(r)
        for n in (1, 2):
            self.w.say(fan(n), n)
        base = shim(r)
        self.r, self.aid, self.naps = r, base.account_id, []
        self.client = LoyalFansShimClient(base._client.session, http=base._client.http, now=r.clock,
                                          sleep=self._sleep, clock=r.clock)
        self.alias = self.client.fan_alias(FAN)
        self.op = uuid.uuid4().hex
        self.w.calls.clear()

    def _sleep(self, s: float) -> None:
        self.naps.append(s)
        self.r.clock.t += s

    def call(self, text: str = "hi", to: str | None = None, **fields):
        return self.client.send_message(to or self.alias, text, **fields)

    def send(self, send=None, *, op: str | None = None, target: str | None = None):
        return send_ops.dispatch(KEY, self.aid, op or self.op, "composer", target or self.alias, "d",
                                 send or self.call, ledger=True)

    def row(self, op: str | None = None) -> tuple[str, dict | None]:
        ((state, result),) = _db("SELECT state, result FROM send_ops WHERE account=? AND op_id=?",
                                 (self.aid, op or self.op))
        return state, None if result is None else json.loads(result)

    def refused_unsent(self, send=None, reads: tuple[str, ...] = ("row",), target: str | None = None) -> Exception:
        self.w.calls.clear()
        e = refusal(lambda: self.send(send, target=target))
        assert self.w.posts == [] and tuple(self.w.calls) == reads, self.w.calls
        assert self.row() == ("refused", None), self.row()
        return e

    def uncertain_after_one_post(self) -> None:
        e = refusal(self.send)
        assert e.detail["op_state"] == "uncertain", e
        assert len(self.w.posts) == 1 and self.w.calls.count("send") == 1
        assert self.row() == ("uncertain", {"request_id": self.w.posts[0]["request_id"]}), self.row()
        assert not sends_inflight.pending(self.aid, self.alias)


@contextlib.contextmanager
def desk():
    with rig() as r:
        d = Desk(r)
        with patch.multiple(account_registry, get_platform=lambda _aid: KEY,
                            get_account=lambda a: {"id": a, "nickname": a}), patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ""}):
            yield d


def case_a_text_is_one_post_and_is_confirmed_by_its_request_id():
    with desk() as d:
        got, replay = d.send(lambda: d.call("hello & bye", price=0, media_files=[], previews=[], locked_text=False,
                                            tagged_users=[], giphy_id=None, auto_tag=False))
        ((post),) = d.w.posts
        assert post == {"request_id": str(uuid.UUID(post["request_id"], version=4)), "lcm": False,
                        "message": "hello & bye", "media": [], "to_uid": FAN}, post
        assert d.w.calls == ["row", "send", "thread"] and d.naps == [1], (d.w.calls, d.naps)
        assert not replay and type(got["id"]) is int and got["fromUser"] == {"id": d.aid}, got
        assert got["isFree"] is True and got["price"] == 0 and got["createdAt"] and got["mediaCount"] == 0, got
        assert d.row() == ("sent", got)
        assert sends_inflight.pending(d.aid, d.alias), "the echo would be taken for a text typed on the site"
        sends_inflight.end(d.aid, d.alias, got["id"])
        assert not sends_inflight.pending(d.aid, d.alias)
        assert d.send() == (got, True) and len(d.w.posts) == 1


def case_a_fan_who_answers_first_does_not_hide_the_text():
    with desk() as d:
        d.w.on_post = lambda _b: [d.w.say(FAN, s) for s in range(40, 75)]
        got = d.send().result
        assert d.w.rid and got["fromUser"] == {"id": d.aid}


def case_a_text_that_shows_only_at_the_last_look_is_confirmed():
    with desk() as d:
        d.w.lands = [7.5]
        assert d.send().result["id"] and d.row()[0] == "sent"
        assert d.naps == [1, 2, 5] and d.w.calls.count("thread") == 3 and len(d.w.posts) == 1


def case_a_failed_early_look_does_not_decide():
    with desk() as d:
        d.w.before["thread"] = lambda: (500, {})
        assert d.send().result["id"] and d.w.calls == ["row", "send", "thread", "thread"]


def case_two_rows_with_our_request_id_stay_uncertain():
    with desk() as d:
        d.w.lands = [0, 0]
        d.uncertain_after_one_post()


def case_the_same_text_typed_on_the_site_is_not_ours():
    with desk() as d:
        d.w.lands = []

        def typed(_body):
            d.w.rid[d.w.say(FAN, 60, own=True)] = str(uuid.uuid4())

        d.w.on_post = typed
        d.uncertain_after_one_post()


def case_a_fans_row_with_our_request_id_is_not_ours():
    with desk() as d:
        d.w.lands = []

        def echoed(body):
            d.w.rid[d.w.say(FAN, 60)] = body["request_id"]

        d.w.on_post = echoed
        d.uncertain_after_one_post()


def case_200_and_never_a_row_stays_uncertain():
    with desk() as d:
        d.w.lands = []
        d.uncertain_after_one_post()
        assert d.naps == [1, 2, 5]


def case_a_last_look_that_fails_or_does_not_reach_back_stays_uncertain():
    for answer in ((500, {}), (404, {"success": False})):
        with desk() as d:
            d.w.broken["thread", FAN] = answer
            d.uncertain_after_one_post()


def case_a_lost_or_unclear_answer_is_one_post_and_uncertain():
    for reply in (requests.ReadTimeout("x"), requests.ConnectionError("x"), (302, ""), (403, {}), (429, {}),
                  (500, {}), (401, {"error": "captcha_required"}), (200, {"success": False})):
        with desk() as d:
            d.w.reply = reply
            d.uncertain_after_one_post()
            assert "thread" not in d.w.calls, reply


def case_a_refused_token_is_refused_after_one_post():
    for reply in (EXPIRED, INVALID):
        with desk() as d:
            d.w.reply, d.w.lands = reply, []
            refusal(d.send)
            assert d.w.calls == ["row", "send"] and d.row() == ("refused", None), d.w.calls


def case_a_crash_after_the_post_is_never_sent_again():
    class Killed(BaseException):
        pass

    with desk() as d:
        def die(_body):
            raise Killed

        d.w.on_post = die
        claim = send_ops.begin(KEY, d.aid, d.op, "composer", d.alias, "d", ledger=True)
        token = send_tripwire.claim.set(claim.budget)
        try:
            d.call()
        except Killed:
            pass
        else:
            raise AssertionError("the POST did not die")
        finally:
            send_tripwire.claim.reset(token)
        first = d.w.posts[0]["request_id"]
        assert d.row() == ("claimed", {"request_id": first})
        assert refusal(d.send).detail["error"] == "op_pending"
        with patch.object(send_ops, "BOOT_ID", "another"):
            assert send_ops.recover_foreign() >= 1
            assert refusal(d.send).detail["error"] == "op_uncertain"
        assert d.row() == ("uncertain", {"request_id": first}) and len(d.w.posts) == 1


def case_the_same_operation_twice_at_once_is_one_post():
    with desk() as d:
        posting, go, out = threading.Event(), threading.Event(), []

        def hold(_body):
            posting.set()
            assert go.wait(30)

        d.w.on_post = hold
        first = threading.Thread(target=lambda: out.append(d.send()))
        first.start()
        assert posting.wait(30)
        assert sends_inflight.pending(d.aid, d.alias)
        assert refusal(d.send).detail["error"] == "op_pending"
        go.set()
        first.join(30)
        assert len(out) == 1 and len(d.w.posts) == 1 and d.row()[0] == "sent"


def case_a_paid_or_media_field_makes_no_request():
    for name, value in (("price", 5), ("media_files", [1]), ("previews", [1]), ("locked_text", True),
                        ("reply_to_message_id", 1), ("is_forward", True), ("tagged_users", [1]), ("giphy_id", "x"),
                        ("rf_guest", [1]), ("rf_partner", [1]), ("auto_tag", True), ("something_new", 1)):
        with desk() as d:
            e = d.refused_unsent(lambda: d.call(**{name: value}), reads=())
            assert e.status_code == 501 and e.reason.startswith("platform_lacks:"), name
    with desk() as d:
        assert d.refused_unsent(lambda: d.call(" "), reads=()).reason == "platform_lacks:text_length"


def case_the_house_text_rules_run_before_anything_leaves():
    with desk() as d:
        d.send(lambda: d.call("<b>hi</b> there"))
        assert d.w.posts[0]["message"] == "hi there"


def case_a_fan_who_is_not_behind_that_chat_is_refused_without_a_thread_read():
    for change in (lambda w: w.chats.pop(FAN),
                   lambda w: w.before.update(row=lambda: (200, {"conversations": [w._inbox_row(OTHER)]})),
                   lambda w: w.before.update(row=lambda: (200, {"conversations": [{**w._inbox_row(FAN), "block": True}]})),
                   lambda w: w.before.update(row=lambda: (200, {"conversations": [{**w._inbox_row(FAN), "blocked": 1}]})),
                   lambda w: w.before.update(row=lambda: (200, {"conversations": [{}]})),
                   lambda w: w.before.update(row=lambda: (500, {})),
                   lambda w: w.before.update(row=lambda: (200, {"conversations": [
                       {**w._inbox_row(FAN), "last_message": {"uid": "x"}}]}))):
        with desk() as d:
            change(d.w)
            d.refused_unsent()


def case_a_creator_switched_between_the_lookup_and_the_send_sends_nothing():
    with desk() as d:
        def switch():
            saved(d.r.path, RELINKED, uid="SYNTHETIC-Creator-other")

        d.w.before["row"] = switch
        assert d.refused_unsent().status_code == 409
        assert d.client.account_id != d.aid


def case_the_fan_is_looked_up_for_the_creator_of_the_claim():
    with desk() as d, patch.object(LoyalFansShimClient, "fan_uid", lambda *_a: OTHER):
        assert d.send().result["id"] and [p["to_uid"] for p in d.w.posts] == [FAN]


def case_a_chat_without_a_message_is_read_whole():
    with desk() as d:
        row = {**d.w._inbox_row(FAN), "last_message": None}
        d.w.before["row"] = lambda: (200, {"conversations": [row]})
        d.w.chats[FAN]["rows"].clear()
        assert d.send().result["id"]


def case_an_unknown_alias_is_refused():
    with desk() as d:
        d.refused_unsent(lambda: d.call(to="123"), reads=(), target="123")


def case_a_second_try_inside_one_claim_keeps_the_first_request_id():
    with desk() as d:
        d.w.reply, d.w.lands = requests.ReadTimeout("x"), []

        def twice():
            refusal(d.call)
            return d.call()

        refusal(lambda: d.send(twice))
        assert len(d.w.posts) == 1
        assert d.row() == ("uncertain", {"request_id": d.w.posts[0]["request_id"]})
    with desk() as d:
        d.w.reply, d.w.lands = EXPIRED, []
        kept = []

        def after_a_401():
            refusal(d.call)
            kept.append(d.row())
            try:
                return d.call()
            finally:
                kept.append(d.row())

        refusal(lambda: d.send(after_a_401))
        assert len(d.w.posts) == 1 and d.row()[0] == "refused"
        assert kept == [("claimed", {"request_id": d.w.posts[0]["request_id"]})] * 2


def case_every_fan_gets_a_text_without_a_grant():
    with desk() as d:
        other = d.client.fan_alias(OTHER)
        for to, uid, op in ((d.alias, FAN, "a"), (other, OTHER, "b")):
            assert d.send(lambda to=to: d.call(to=to), op=op, target=to).result["id"]
            assert d.w.posts[-1]["to_uid"] == uid and d.row(op)[0] == "sent"
        assert len(d.w.posts) == 2


def case_a_send_needs_a_claim():
    with desk() as d:
        assert type(refusal(d.call)) is send_tripwire.UnclaimedSend and d.w.calls == []


def case_a_request_id_that_is_not_written_down_is_not_sent():
    with desk() as d:
        other = d.client.fan_alias(OTHER)
        d.refused_unsent(target=other)
    for broken in (lambda *_a: False, lambda *_a: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error"))):
        with desk() as d, patch.object(send_ops, "pin_request_id", broken):
            d.refused_unsent()


def case_the_request_id_is_written_once_and_only_on_the_open_claim_of_that_fan():
    with desk() as d:
        claim = send_ops.begin(KEY, d.aid, d.op, "composer", d.alias, "d", ledger=True)
        assert not send_ops.pin_request_id(d.aid, d.op, "1", "a")
        assert not send_ops.pin_request_id("someone", d.op, d.alias, "a")
        assert not send_ops.pin_request_id(d.aid, "another", d.alias, "a")
        assert d.row() == ("claimed", None)
        assert send_ops.pin_request_id(d.aid, d.op, d.alias, "a")
        assert not send_ops.pin_request_id(d.aid, d.op, d.alias, "b")
        assert d.row() == ("claimed", {"request_id": "a"})
        claim.abort()
        assert not send_ops.pin_request_id(d.aid, d.op, d.alias, "c")


async def _own_text_a_second_later(d) -> None:
    ((at,),) = _db("SELECT coalesce(claimed_at, created_at) FROM send_ops WHERE op_id=?", (d.op,))
    async with get_session() as s:
        s.add(Message(account_id=d.aid, fan_id=int(d.alias), message_id=7_900_000_000_001, direction="out",
                      body="hi", created_at=datetime.fromisoformat(at) + timedelta(seconds=1)))


async def case_a_crash_before_the_request_id_is_not_settled_by_a_text_near_in_time():
    with desk() as d:
        send_ops.begin(KEY, d.aid, d.op, "composer", d.alias, "d", ledger=True)
        with patch.object(send_ops, "BOOT_ID", "another"):
            assert send_ops.recover_foreign() >= 1
        await _own_text_a_second_later(d)
        assert send_ops.heal_landed() == 0 and d.row() == ("uncertain", None) and d.w.posts == []
        with patch.object(account_registry, "get_platform", lambda _a: "onlyfans"):
            assert send_ops.heal_landed() == 1, "the row was no candidate, so the case proves nothing"


async def case_a_text_near_in_time_settles_nothing():
    with desk() as d:
        d.w.lands = []
        d.uncertain_after_one_post()
        await _own_text_a_second_later(d)
        assert send_ops.heal_landed() == 0 and d.row()[0] == "uncertain"
        with patch.object(account_registry, "get_platform", lambda _a: "onlyfans"):
            assert send_ops.heal_landed() == 0 and d.row()[0] == "uncertain", "a deleted account healed by time"
            _db("UPDATE send_ops SET result=NULL WHERE op_id=?", (d.op,))
            assert send_ops.heal_landed() == 1, "the row was no candidate, so the case proves nothing"


_harness.run()
