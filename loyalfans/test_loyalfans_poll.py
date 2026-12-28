from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))
import _harness

_harness.bootstrap()
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import pytest
import requests

import loyalfans_ids
import loyalfans_poll
import sends_inflight
from event_transcode_decide import REPLAY
from loyalfans_poll import LoyalFansPoller
from loyalfans_session import SessionDeadError
from test_loyalfans_client import Rig, logged, rig
from test_loyalfans_shim import fan, shim
from test_loyalfans_thread import S0, World, raw

BUSY = (429, {"error": "slow down"})
GONE = (404, {"success": False})
AVATAR = "https://public-cdn2.loyalfans.com/synthetic/medium.jpg"


class Town(World):
    """The measured inbox on top of World: two or more pages, rows oldest first inside a page, seconds only."""

    def __init__(self, r: Rig, page: int = 3) -> None:
        super().__init__()
        self.r, self.page = r, page
        self.new: list[str] = []
        self.own: set[str] = set()
        self.money: dict[str, dict] = {}
        self.sold: dict[str, int] = {}
        self.unlock_moves_up = True
        self.at: list[float] = []
        self.tokens: list[str | None] = []
        self.lag = 0.0
        self._n = 0

    def say(self, f: str, second: int, *, own: bool = False, ms: int = 100, n: int | None = None) -> str:
        self._n += 1
        u = f"{S0 + second:08x}{self._n if n is None else n:016x}"
        chat = self.chats.setdefault(f, {"rows": [], "read": True, "counted": False})
        chat["rows"].append((u, (S0 + second) * 1000 + ms))
        if own:
            self.own.add(u)
        else:
            chat["read"] = False
            self.counter += not chat["counted"]
            chat["counted"] = True
        self.new.append(u)
        return u

    def unlock(self, f: str, u: str, second: int) -> None:
        rows = self.chats[f]["rows"]
        rows[[r[0] for r in rows].index(u)] = (u, (S0 + second) * 1000 + 100)
        self.money[u] = {**self.money[u], "is_locked": False}

    def newest(self, f: str) -> tuple[str, int]:
        return max(self.chats[f]["rows"], key=(lambda r: (r[1], r[0])) if self.unlock_moves_up else (lambda r: r[0]))

    def _inbox_row(self, f: str) -> dict:
        u, ms = self.newest(f)
        second = ms // 1000 - S0
        return {"read": self.chats[f]["read"],
                "partner": {"uid": f, "display_name": f"Fan {f[-2:]}", "slug": f"fan-{f[-2:]}",
                            "profile_photo": {"images": {"medium": AVATAR}}},
                "last_message": {"uid": u, "message": "synthetic message", "own": u in self.own,
                                 "sent_at": {"date": f"2026-01-02 {3 + (245 + second) // 3600:02d}:"
                                                     f"{(245 + second) % 3600 // 60:02d}:{(245 + second) % 60:02d}",
                                             "timezone": "UTC"}}}

    def answer(self, key: str, request: requests.PreparedRequest) -> Any:
        self.at.append(self.r.clock.t)
        self.r.clock.t += self.lag
        if key.endswith("/api/v2/messages"):
            body = json.loads(request.body)  # type: ignore[arg-type]
            if "user_uid" not in body:
                return self._inbox(body.get("page_token"))
        answer = super().answer(key, request)
        if isinstance(answer, Exception):
            return answer
        status, body = answer
        if status == 200 and "messages" in body:
            body["messages"] = [{**m, "own": m["uid"] in self.own,
                                 **self.money.get(m["uid"], {})} for m in body["messages"]]
        return status, body

    def _inbox(self, token: str | None) -> Any:
        name = "inbox" if token is None else "inbox more"
        self.calls.append(name)
        self.tokens.append(token)
        if (step := self.before.pop(name, None)) and (instead := step()) is not None:
            return instead
        if (name, None) in self.broken:
            return self.broken[name, None]
        chats = sorted(self.chats, key=lambda f: self.newest(f)[::-1], reverse=True)
        if token is not None:
            chats = [f for f in chats if self.newest(f)[1] < int(token)]
        shown = chats[:self.page]
        body: dict[str, Any] = {"conversations": [self._inbox_row(f) for f in reversed(shown)]}
        if len(chats) > self.page:
            body["page_token"] = str(self.newest(shown[-1])[1])
        return 200, body


class PumpAndDatabase:
    def __init__(self, w: Town, r: Rig) -> None:
        self.w, self.r, self.client = w, r, shim(r)
        self.state = r.path.with_name("poll.json")
        self.loop = asyncio.new_event_loop()
        self.db: set[int] = set()
        self.flying: set[int] = set()
        self.lost: set[int] = set()
        self.got: list[dict] = []
        self.replays: list[dict] = []
        self.counters: list[int] = []
        self.stories: list[tuple[int, list[int]]] = []
        self.history_works, self.saves_while_asked = True, False
        self.naps: list[float] = []
        self.heard: list[float] = []
        self.on_frame: Any = None
        self.left_open: list[Any] = []
        self.ears: list[Any] = []
        self.start()

    def start(self) -> None:
        self.poller = LoyalFansPoller(
            self.client, clock=self.r.clock, now=self.r.clock, sleep=self._sleep, state_path=self.state,
            dead_error=lambda e: RuntimeError("dead") if isinstance(e, SessionDeadError) else None,
            committed=self._committed, in_flight=lambda: set(self.flying), history=self._history,
            heard=lambda: self.heard.append(self.r.clock.t), listen=self._listen)
        self.until = self.r.clock.t
        self.parked, self.go = asyncio.Event(), asyncio.Event()
        self.task = self.loop.create_task(self._pump())

    async def _listen(self, ring: Any) -> None:
        self.ears.append(asyncio.current_task())
        await asyncio.Event().wait()

    def ring(self, times: int = 1) -> None:
        for _ in range(times):
            self.poller.ring()
        self.loop.run_until_complete(asyncio.sleep(0.01))

    def listening(self) -> int:
        return sum(not ear.done() for ear in self.ears)

    async def _committed(self, ids: Any) -> set[int]:
        assert all(type(i) is int for i in ids)
        found = self.db & set(ids)
        if self.saves_while_asked:
            self.db |= self.flying
            self.flying.clear()
        return found

    async def _history(self, f: int, rows: list[dict]) -> None:
        self.stories.append((f, [r["id"] for r in rows]))
        if self.history_works:
            self.db |= {r["id"] for r in rows}

    async def _sleep(self, s: float) -> None:
        self.naps.append(s)
        while self.r.clock.t + s > self.until:
            self.parked.set()
            self.go.clear()
            await self.go.wait()
        self.r.clock.t += s

    async def _pump(self) -> None:
        self.events = self.poller.events()
        async for event in self.events:
            if "chat_messages" in event:
                self.counters.append(event["chat_messages"])
                continue
            m = event["api2_chat_message"]
            if event.get(REPLAY):
                self.replays.append(m)
            else:
                self.got.append(m)
            if self.on_frame is not None:
                await self.on_frame(m)
            if m["id"] not in self.lost:
                self.db.add(m["id"])

    def run(self, seconds: float = 0) -> None:
        async def go() -> None:
            self.until = max(self.until, self.r.clock.t) + seconds
            self.parked.clear()
            self.go.set()
            parked = asyncio.ensure_future(self.parked.wait())
            await asyncio.wait({parked, self.task}, return_when=asyncio.FIRST_COMPLETED)
            parked.cancel()
            if self.task.done():
                self.task.result()

        self.loop.run_until_complete(asyncio.wait_for(go(), 30))

    def end(self, *, crash: bool = False) -> None:
        disk = self.state.read_bytes() if self.state.exists() else None
        self.task.cancel()
        self.loop.run_until_complete(asyncio.gather(self.task, return_exceptions=True))
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        loyalfans_poll._LIVE.clear()
        if crash and disk is not None:
            self.state.write_bytes(disk)

    def restart(self, *, crash: bool = False) -> None:
        self.end(crash=crash)
        self.start()

    def relink(self) -> None:
        self.task.cancel()
        self.loop.run_until_complete(asyncio.gather(self.task, return_exceptions=True))
        self.left_open.append(self.events)
        self.start()

    def backfill(self) -> None:
        for f in self.w.chats:
            self.db |= {int(m["id"]) for m in self.client.get_messages(self.client.fan_alias(f))["list"]}

    def uids(self, frames: list[dict] | None = None) -> list[str]:
        return [loyalfans_ids.message_uid(self.client.account_id, m["id"])
                for m in (self.got if frames is None else frames)]

    def exact(self, twice: tuple[str, ...] = ()) -> None:
        assert Counter(self.uids()) == Counter([*self.w.new, *twice])

    def disk(self) -> dict:
        return json.loads(self.state.read_text())


@contextlib.contextmanager
def town(chats: int = 5, *, opened: bool = True, page: int = 3) -> Iterator[tuple[Town, PumpAndDatabase]]:
    with rig() as r:
        w = Town(r, page)
        r.site.routes = w  # type: ignore[assignment]
        for n in range(1, chats + 1):
            w.say(fan(n), n)
            w.creator_reads_on_the_site(fan(n))
        w.new.clear()
        d = PumpAndDatabase(w, r)
        try:
            if opened:
                d.run()
                assert d.got == [] and d.poller.connected_at == r.clock.t
            yield w, d
            assert set(w.calls) <= {"inbox", "inbox more", "thread", "counter", "row"}
            assert "get-message" not in " ".join(r.site.calls())
        finally:
            d.end()
            d.loop.close()


def settled(d: PumpAndDatabase) -> bool:
    return d.disk()["owed"] == {}


def test_the_first_run_hands_on_nothing_and_what_comes_after_it() -> None:
    with town(opened=False) as (w, d):
        w.say(fan(1), 10)
        w.new.clear()
        d.run(60)
        assert d.got == [] and "thread" not in w.calls
        w.say(fan(2), 20)
        d.run(60)
        d.exact()


def test_a_message_in_the_second_the_first_run_ended_on_is_new() -> None:
    with town() as (w, d):
        w.say(fan(1), 5)
        d.run(60)
        d.exact()


def test_the_first_message_of_an_empty_inbox_is_new() -> None:
    with town(0) as (w, d):
        w.say(fan(1), int(d.r.clock.t) - S0 + 5)
        with mock.patch.object(Town, "_inbox_row", _today):
            d.run(60)
        d.exact()


def _today(self: Town, f: str) -> dict:
    from datetime import datetime, timezone
    u, ms = self.newest(f)
    at = datetime.fromtimestamp(ms // 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return {"read": self.chats[f]["read"], "partner": {"uid": f},
            "last_message": {"uid": u, "sent_at": {"date": at, "timezone": "UTC"}}}


def test_a_burst_in_one_chat_comes_oldest_first_once() -> None:
    with town() as (w, d):
        for i in range(4):
            w.say(fan(1), 20 + i)
        d.run(60)
        assert d.uids() == w.new
        d.run(600)
        d.exact()
        assert settled(d)


def test_the_frame_is_the_house_frame() -> None:
    with town() as (w, d):
        w.say(fan(2), 20)
        w.say(fan(2), 21, own=True)
        d.run(60)
        theirs, ours = d.got
        alias = int(d.client.fan_alias(fan(2)))
        assert theirs == {"id": ((S0 + 20) * 1000 + 100) * 1000 + 500, "text": "synthetic message",
                          "createdAt": "2026-01-02T03:04:25.100+00:00",
                          "fromUser": {"id": alias, "name": "Fan 02", "username": "fan-02", "avatar": AVATAR}}
        assert ours == {"id": ((S0 + 21) * 1000 + 100) * 1000 + 500, "text": "synthetic message",
                        "createdAt": "2026-01-02T03:04:26.100+00:00", "chatUserId": alias, "toUser": {"id": alias}}


def test_equal_times_in_two_chats_and_in_one() -> None:
    with town() as (w, d):
        for f in (fan(1), fan(1), fan(2)):
            w.say(f, 20)
        d.run(15)
        late = w.say(fan(1), 20, ms=50, n=0)
        w.say(fan(1), 20, ms=900)
        d.run(600)
        d.exact()
        assert late in d.uids() and settled(d)


def test_a_moved_chat_on_the_second_page_is_found() -> None:
    with town(5) as (w, d):
        for n in (1, 2, 3, 4, 5):
            w.say(fan(n), 20 + n)
        d.run(600)
        d.exact()
        assert settled(d)


def test_a_message_during_a_poll() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.before["thread"] = lambda: w.say(fan(2), 21) and None
        d.run(300)
        d.exact()


def test_a_chat_that_moves_again_while_it_waits_for_the_database_stays_owed() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.before["thread"] = lambda: None

        async def hold(m: dict) -> None:
            d.flying.add(m["id"])
            d.lost.add(m["id"])

        d.on_frame = hold
        d.run(20)
        w.say(fan(1), 25)
        d.run(60)
        d.exact()
        assert not settled(d)
        d.db |= d.flying
        d.flying.clear()
        d.run(20)
        d.exact()
        assert settled(d) and d.replays == []


def test_a_restart_repeats_nothing_and_loses_nothing() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.run(60)
        d.end()
        w.say(fan(1), 700)
        w.say(fan(4), 710)
        d.start()
        d.run(300)
        d.restart()
        d.run(300)
        d.exact()
        assert d.replays == [] and settled(d)


def test_the_state_is_ids_and_numbers_only() -> None:
    with town() as (w, d):
        u = w.say(fan(1), 20)
        d.run(12)
        doc = d.disk()
        assert set(doc) == {"uid", "floor", "next", "handed", "owed", "first"} and doc["uid"] == d.client.account_id
        assert doc["handed"][u] == [fan(1), (S0 + 20) * 1000 + 100]
        assert "synthetic message" not in d.state.read_text() and "Fan " not in d.state.read_text()


def test_another_creators_or_an_unreadable_state_starts_afresh() -> None:
    for spoil in (lambda doc: json.dumps({**doc, "uid": "SYNTHETIC-someone-else"}), lambda doc: "{", lambda doc: "[]",
                  lambda doc: json.dumps({**doc, "owed": {fan(1): "x"}}),
                  lambda doc: json.dumps({**doc, "handed": {"x": 1}})):
        with town() as (w, d):
            d.end()
            d.state.write_text(spoil(d.disk()))
            w.say(fan(1), 20)
            w.new.clear()
            with logged() as log:
                d.start()
                d.run(60)
            assert d.got == [] and "loyalfans_poll_state" in log.getvalue() and fan(1) not in log.getvalue()
            w.say(fan(1), 30)
            d.run(60)
            d.exact()


def test_the_settled_time_waits_for_a_chat_still_owed_and_is_unknown_without_our_state() -> None:
    with town() as (w, d):
        def before() -> int | None:
            return loyalfans_poll.settled_before(d.state, d.client.account_id)

        first = (S0 + 4) * 1000
        assert before() == first
        w.broken["thread", fan(1)] = (500, {})
        w.say(fan(1), 20)
        w.say(fan(2), 900)
        d.run(300)
        assert fan(1) in d.disk()["owed"] and d.disk()["floor"] > first
        assert before() == first
        w.broken.clear()
        d.run(900)
        assert settled(d) and before() == (d.disk()["floor"] // 1000 - 1) * 1000 > first
        assert loyalfans_poll.settled_before(d.state, "SYNTHETIC-someone-else") is None
        d.end()
        d.state.write_text("{")
        with logged() as log:
            assert before() is None and "loyalfans_poll_state" in log.getvalue()
        d.state.unlink()
        assert before() is None


def test_the_settled_message_was_deleted() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.run(60)
        w.chats[fan(1)]["rows"].pop()
        d.run(60)
        w.say(fan(1), 30)
        d.run(300)
        d.exact()
        assert settled(d)


def test_thread_page_two_fails_once_in_a_long_burst() -> None:
    for fault in ((500, {}), BUSY, requests.ReadTimeout("x")):
        with town() as (w, d):
            for i in range(45):
                w.say(fan(1), 20 + i)
            w.before["thread"] = lambda: w.before.update(thread=lambda: fault)
            d.run(12)
            assert d.got == []
            d.run(300)
            d.exact()
            assert d.uids() == w.new and settled(d)


def test_the_fan_writes_just_before_our_send() -> None:
    with town() as (w, d):
        theirs = w.say(fan(1), 20)
        ours = w.say(fan(1), 21, own=True)
        d.run(60)
        assert d.uids() == [theirs, ours]
        d.exact()


def test_a_restart_between_two_inbox_pages() -> None:
    with town(6) as (w, d):
        d.backfill()
        for n in range(1, 7):
            w.say(fan(n), 20 + n)

        def dies() -> None:
            raise requests.ConnectionError("x")

        w.before["inbox more"] = dies
        d.run(12)
        d.restart()
        d.run(600)
        d.exact()
        assert settled(d)


def test_a_broken_walk_keeps_the_chats_it_found_and_moves_no_boundary() -> None:
    with town(6) as (w, d):
        d.run(40)
        before = d.disk()
        w.broken["inbox more", None] = (500, {})
        w.say(fan(1), 900)
        d.run(12)
        after = d.disk()
        assert (after["floor"], after["next"]) == (before["floor"], before["next"])
        d.exact()
        w.broken.clear()
        d.run(300)
        d.exact()


def test_a_chat_on_page_two_fails_once() -> None:
    with town(6) as (w, d):
        for n in range(1, 7):
            w.say(fan(n), 20 + n)
        w.broken["thread", fan(1)] = (500, {})
        d.run(400)
        assert Counter(d.uids()) == Counter(u for u in w.new if u != w.newest(fan(1))[0])
        w.broken.clear()
        d.run(1000)
        d.exact()
        assert settled(d)


def test_a_crash_before_a_frame_is_taken() -> None:
    with town() as (w, d):
        for i in range(3):
            w.say(fan(1), 20 + i)

        async def never(_m: dict) -> None:
            raise AssertionError("no frame may be taken")

        d.on_frame = never

        def dies() -> None:
            d.loop.call_soon_threadsafe(d.task.cancel)

        w.before["thread"] = dies
        with pytest.raises(asyncio.CancelledError):
            d.run(20)
        d.on_frame = None
        d.restart(crash=True)
        d.run(60)
        d.exact()


def test_a_crash_between_two_frames_hands_on_only_the_one_nobody_took() -> None:
    with town() as (w, d):
        first = w.say(fan(1), 20)
        w.say(fan(1), 21)
        w.say(fan(2), 22)
        stuck = asyncio.Event()

        async def second_blocks(m: dict) -> None:
            if d.uids() == [w.new[2], first, w.new[1]]:
                d.got.pop()
                d.parked.set()
                await stuck.wait()

        d.on_frame = second_blocks
        d.run(60)
        d.on_frame = None
        d.restart(crash=True)
        d.run(60)
        d.exact()


def test_a_crash_right_after_a_frame_was_taken_hands_it_on_again_only_if_nobody_stored_it() -> None:
    for stored in (True, False):
        with town() as (w, d):
            u = w.say(fan(1), 20)

            async def dies(m: dict) -> None:
                if stored:
                    d.db.add(m["id"])
                d.parked.set()
                await asyncio.Event().wait()

            d.on_frame = dies
            d.run(60)
            assert d.uids() == [u] and u in d.disk()["handed"] and fan(1) in d.disk()["owed"]
            d.on_frame = None
            d.restart(crash=True)
            d.run(60)
            d.exact(twice=() if stored else (u,))
            assert d.replays == [] and settled(d)


def test_a_pump_stopped_inside_a_frame_hands_it_on_again_only_if_nobody_stored_it() -> None:
    for stop in ("end", "relink"):
        for stored in (True, False):
            with town() as (w, d):
                u = w.say(fan(1), 20)

                async def stopped_inside(m: dict) -> None:
                    if stored:
                        d.db.add(m["id"])
                    d.parked.set()
                    await asyncio.Event().wait()

                d.on_frame = stopped_inside
                d.run(60)
                d.on_frame = None
                d.restart() if stop == "end" else d.relink()
                d.run(60)
                d.exact(twice=() if stored else (u,))
                assert d.replays == [] and settled(d), (stop, stored)


def test_a_stopped_pump_saves_what_it_took() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.say(fan(1), 21)
        stuck = asyncio.Event()

        async def second_blocks(m: dict) -> None:
            if len(d.got) == 2:
                d.got.pop()
                d.parked.set()
                await stuck.wait()

        d.on_frame = second_blocks
        d.run(60)
        d.on_frame = None
        d.restart()
        d.run(60)
        d.exact()


def test_a_chat_jumps_from_page_two_to_page_one_during_a_walk() -> None:
    with town(6) as (w, d):
        d.run(60)
        w.say(fan(1), 600)
        for n in (2, 3, 4):
            w.say(fan(n), 1000 + n)
        w.before["inbox more"] = lambda: w.say(fan(1), 1010) and None
        d.run(900)
        d.exact()
        assert settled(d)


def test_a_fan_writes_again_between_the_inbox_and_the_thread_read() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.before["thread"] = lambda: w.say(fan(1), 21) and None
        d.run(60)
        d.exact()
        assert settled(d)


def test_an_old_failed_chat_gets_its_turn_while_fresh_chats_keep_coming() -> None:
    with town(12, page=20) as (w, d):
        w.say(fan(1), 20)
        w.before["thread"] = lambda: (500, {})
        d.run(5)
        for i in range(72):
            for n in range(3):
                w.say(fan(2 + (3 * i + n) % 11), 30 + i)
            d.run(5)
        assert w.new[0] in d.uids()
        d.run(1500)
        d.exact()


def test_a_chat_that_answers_404_is_let_go_after_8_tries_and_is_owed_again_when_it_moves() -> None:
    with town() as (w, d), logged() as log:
        w.say(fan(1), 20)
        w.broken["thread", fan(1)] = GONE
        d.run(3 * 3600)
        assert w.calls.count("thread") == 8 and d.disk()["owed"].keys() == {fan(1)}
        assert log.getvalue().count("ALERT") == 1 and fan(1) not in log.getvalue()
        w.broken.clear()
        w.say(fan(1), 30)
        d.run(120)
        d.exact()
        assert settled(d)


def test_a_chat_whose_inbox_message_was_deleted_is_let_go_after_8_tries_and_is_owed_again_when_it_moves() -> None:
    with town() as (w, d), logged() as log:
        gone = w.say(fan(1), 20)
        thread = w.chats[fan(1)]["rows"][:1]
        w.broken["thread", fan(1)] = (200, {"messages": [raw(*r) for r in thread]})
        d.run(3 * 3600)
        assert w.calls.count("thread") == 8 and d.disk()["owed"].keys() == {fan(1)}
        assert log.getvalue().count("ALERT") == 1 and d.got == []
        w.broken.clear()
        w.chats[fan(1)]["rows"].pop()
        w.new.remove(gone)
        w.say(fan(1), 30)
        d.run(120)
        d.exact()
        assert settled(d)


def test_a_chat_that_moves_gets_8_tries_for_the_new_message() -> None:
    with town() as (w, d), logged() as log:
        w.say(fan(1), 20)
        w.broken["thread", fan(1)] = GONE
        while w.calls.count("thread") < 7:
            d.run(10)
        w.say(fan(1), 30)
        d.run(60)
        assert w.calls.count("thread") == 8 and "ALERT" not in log.getvalue()
        w.broken.clear()
        d.run(1000)
        d.exact()


def test_a_chat_let_go_is_read_from_the_old_time_when_it_moves_after_the_floor_passed_it() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.backfill()
        w.calls.clear()
        w.broken["thread", fan(1)] = GONE
        d.run(3 * 3600)
        for second in (1000, 2000, 3000):
            w.say(fan(2), second)
            d.run(60)
        assert d.disk()["floor"] > (S0 + 20) * 1000 + 999
        w.broken.clear()
        w.say(fan(1), 3010)
        d.run(120)
        d.exact()
        assert settled(d)


def test_a_chat_that_keeps_failing_otherwise_is_never_let_go() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.broken["thread", fan(1)] = (500, {})
        d.run(6 * 3600)
        assert 20 < w.calls.count("thread") < 40 and not settled(d)
        assert d.poller.connected_at is not None
        w.broken.clear()
        d.run(1000)
        d.exact()


def test_an_inbox_message_the_thread_does_not_show_yet_is_waited_for() -> None:
    with town() as (w, d):
        u = w.say(fan(1), 20)
        hidden = w.chats[fan(1)]["rows"]
        w.before["thread"] = lambda: (200, {"messages": [raw(*r) for r in hidden[:1]]})
        d.run(20)
        assert d.got == [] and not settled(d)
        d.run(120)
        assert d.uids() == [u] and settled(d)


def test_busy_answers_back_off_and_the_live_connection_goes_and_comes_back() -> None:
    for name in ("inbox", "counter"):
        for fault in (BUSY, (500, {}), (408, {}), requests.ConnectionError("x")):
            with town() as (w, d):
                d.run(60)
                w.broken[name, None] = fault
                w.say(fan(1), 20)
                since = len(w.at)
                d.naps.clear()
                if name == "inbox":
                    d.run(20 + 40 + 80 + 160 + 300 + 300 + 15)
                    assert d.poller.connected_at is None
                    assert [n for n in d.naps if n >= 20][:6] == [20, 40, 80, 160, 300, 300]
                    assert len(w.at) - since <= 7
                else:
                    seen = []
                    for _ in range(70):
                        d.run(1)
                        seen.append(d.poller.connected_at is None)
                    assert True in seen and False in seen
                w.broken.clear()
                d.run(320)
                assert d.poller.connected_at is not None
                d.exact()


def test_a_busy_thread_backs_off_the_whole_poller() -> None:
    for fault in (BUSY, (408, {}), (503, {}), requests.ReadTimeout("x")):
        with town() as (w, d):
            w.say(fan(1), 20)
            w.before["thread"] = lambda: fault
            d.run(12)
            assert d.poller.connected_at is None and d.naps[-1] == 20
            d.run(120)
            assert d.poller.connected_at is not None
            d.exact()


def test_a_dead_session_ends_the_events() -> None:
    with town() as (w, d):
        with mock.patch.object(d.client, "inbox_page", side_effect=SessionDeadError("session_expired")):
            with pytest.raises(RuntimeError, match="dead"):
                d.run(30)
        assert d.poller.connected_at is None


def test_the_counter_comes_once_a_minute() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.run(600)
        assert 10 <= len(d.counters) <= 11 and d.counters[-1] == 1


def most_in_a_minute(at: list[float]) -> int:
    return max(sum(t <= u < t + 60 for u in at) for t in at)


def test_twelve_chats_at_once_stay_under_thirty_calls_in_any_minute() -> None:
    with town(12, page=20) as (w, d):
        w.lag = 0.6
        for n in range(1, 13):
            w.say(fan(n), 20 + n)
        start = d.r.clock.t
        d.run(900)
        d.exact()
        assert settled(d) and most_in_a_minute(w.at) <= 30
        inboxes = [t for t, name in zip(w.at, w.calls) if name == "inbox" and t >= start]
        assert max(b - a for a, b in zip(inboxes, inboxes[1:])) < 40


def test_a_long_queue_of_chats_does_not_hold_up_the_inbox() -> None:
    with town(40, page=50) as (w, d):
        w.lag = 0.6
        for n in range(1, 41):
            w.say(fan(n), 50 + n)
        start = d.r.clock.t
        d.run(600)
        d.exact()
        assert settled(d) and most_in_a_minute(w.at) <= 30
        inboxes = [t for t, name in zip(w.at, w.calls) if name == "inbox" and t >= start]
        assert max(b - a for a, b in zip(inboxes, inboxes[1:])) < 15


def test_clicks_filling_the_window_do_not_starve_a_new_message() -> None:
    with town() as (w, d):
        def clicks(seconds: int) -> None:
            for _ in range(seconds):
                d.client.unread_total()
                d.run(1)

        clicks(90)
        before = len(w.at)
        w.say(fan(1), 20)
        clicks(120)
        d.exact()
        assert len(w.at) - before <= 120 + 2 * 3


def test_an_uncommitted_message_is_sent_again_then_saved_as_history_until_the_database_has_it() -> None:
    for history_works in (True, False):
        with town() as (w, d), logged() as log:
            d.history_works = history_works

            async def lose(m: dict) -> None:
                d.lost.add(m["id"])

            d.on_frame = lose
            w.say(fan(1), 20)
            d.run(120)
            d.exact()
            assert d.uids(d.replays) == w.new
            story = (int(d.client.fan_alias(fan(1))), [d.got[0]["id"]])
            assert all(s == story for s in d.stories) and settled(d) is history_works
            d.run(7200)
            assert len(d.stories) == 1 if history_works else 8 <= len(d.stories) <= 14
            assert log.getvalue().count("ALERT loyalfans_poll_gap") == (not history_works)
            d.history_works = True
            d.run(1000)
            assert d.got[0]["id"] in d.db and settled(d)
            tries = len(d.stories)
            d.run(2000)
            assert len(d.stories) == tries and d.uids(d.replays) == w.new
            d.exact()


def test_messages_the_database_keeps_refusing_hold_up_no_other_chat() -> None:
    with town() as (w, d):
        looks: list[int] = []

        async def slow(f: int, rows: list[dict]) -> None:
            d.stories.append((f, []))
            looks.append(w.calls.count("inbox"))
            d.r.clock.t += 30
            raise RuntimeError("database is locked")

        async def lose(m: dict) -> None:
            d.lost.add(m["id"])

        d.on_frame, d.poller._history = lose, slow
        for n in range(1, 4):
            w.say(fan(n), 20 + n)
        d.run(1200)
        assert len(looks) >= 6 and len(set(looks)) == len(looks), "two slow saves without a look at the inbox"
        d.on_frame = None
        for i in range(5):
            u = w.say(fan(4), 2000 + 300 * i)
            d.run(100)
            assert u in d.uids()
        assert d.disk()["owed"].keys() == {fan(1), fan(2), fan(3)}
        d.lost.clear()
        d.restart()
        d.run(120)
        assert settled(d) and {loyalfans_ids.message_uid(d.client.account_id, m) for m in d.db} == set(w.new)


def test_a_message_saved_while_the_poller_asks_is_not_sent_again() -> None:
    with town() as (w, d):
        async def queue(m: dict) -> None:
            d.lost.add(m["id"])
            d.flying.add(m["id"])

        d.on_frame, d.saves_while_asked = queue, True
        w.say(fan(1), 20)
        d.run(60)
        d.exact()
        assert d.replays == [] and settled(d)


def test_after_a_restart_a_handed_but_unsaved_message_is_a_plain_frame_again() -> None:
    with town() as (w, d):
        async def queue(m: dict) -> None:
            d.lost.add(m["id"])
            d.flying.add(m["id"])

        d.on_frame = queue
        first = w.say(fan(1), 20)
        d.run(30)
        assert not settled(d)
        d.end()
        d.flying.clear()
        d.lost.clear()
        d.on_frame = None
        d.start()
        d.run(60)
        d.exact(twice=(first,))
        assert d.replays == [] and settled(d)


def test_a_message_a_chatter_already_stored_is_still_handed_on() -> None:
    with town() as (w, d):
        u = w.say(fan(1), 20)
        d.backfill()
        d.run(60)
        assert d.uids() == [u]


def test_a_message_a_chatter_stored_is_handed_on_after_a_stop_before_it_was_taken() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.backfill()
        stuck = asyncio.Event()

        async def blocks(m: dict) -> None:
            d.got.pop()
            d.parked.set()
            await stuck.wait()

        d.on_frame = blocks
        d.run(60)
        d.on_frame = None
        d.restart()
        d.run(60)
        d.exact()


def test_an_owed_chat_older_than_the_pages_still_names_its_fan_after_a_restart() -> None:
    with town(6) as (w, d):
        w.say(fan(1), 20)
        w.broken["thread", fan(1)] = (500, {})
        d.run(30)
        for i in range(8):
            for n in range(2, 7):
                w.say(fan(n), 1000 + 400 * i + n)
            d.run(200)
        d.restart()
        w.broken.clear()
        d.run(600)
        d.exact()
        theirs = next(m for m in d.got if m["fromUser"]["id"] == int(d.client.fan_alias(fan(1))))
        assert theirs["fromUser"]["name"] == "Fan 01"


def test_old_entries_leave_the_state() -> None:
    with town() as (w, d):
        for i in range(30):
            w.say(fan(1 + i % 5), 100 + 60 * i)
            d.run(60)
        d.run(60)
        d.exact()
        doc = d.disk()
        assert doc["floor"] == (S0 + 100 + 60 * 29) * 1000 - 300_000
        assert len(doc["handed"]) == 6 and doc["first"] == []


def test_a_state_that_cannot_be_saved_does_not_stop_the_poller() -> None:
    with town() as (w, d), mock.patch.object(loyalfans_poll, "write_atomic", side_effect=OSError("disk")), \
            logged() as log:
        w.say(fan(1), 20)
        d.run(120)
        d.exact()
        assert "loyalfans_poll_state_unwritten" in log.getvalue()


def test_stop_ends_the_events_and_typing_is_not_sent() -> None:
    with town() as (w, d):
        calls = len(w.at)
        assert d.loop.run_until_complete(d.poller.send_typing(1)) is False and len(w.at) == calls
        d.poller.stop()
        d.loop.run_until_complete(asyncio.wait_for(d.task, 5))


def test_a_long_backlog_is_handed_on_whole_and_a_new_message_does_not_wait_for_it() -> None:
    for pages in (35, 60):
        chats = 2 * pages
        with town(chats, page=2) as (w, d):
            w.lag = 0.6
            for n in range(1, chats + 1):
                w.say(fan(n), 200 + n)
            d.run(30)
            assert w.calls.count("inbox more") < pages - 1
            new = w.say(fan(1), 1000)
            start = d.r.clock.t
            while new not in d.uids():
                d.run(1)
            assert d.r.clock.t - start < 75
            assert w.calls.count("inbox more") < pages - 1
            d.run(1800)
            d.exact()
            assert settled(d) and most_in_a_minute(w.at) <= 30


def test_the_next_boundary_comes_from_the_first_page_of_the_walk_that_ended() -> None:
    with town(80, page=2) as (w, d):
        for n in range(1, 81):
            w.say(fan(n), 1000 + n)
        d.run(12)
        before = d.disk()
        w.say(fan(80), 9000)
        d.run(30)
        after = d.disk()
        assert (after["floor"], after["next"]) == (before["floor"], before["next"])
        while d.disk()["next"] == before["next"]:
            d.run(1)
        assert d.disk()["next"] == (S0 + 1080) * 1000 - 300_000
        d.run(1800)
        d.exact()


def test_a_walk_goes_on_after_a_busy_page_and_starts_over_after_a_broken_one() -> None:
    for fault, again in ((BUSY, True), ((500, {}), False)):
        with town(80, page=2) as (w, d):
            w.lag = 0.6
            for n in range(1, 81):
                w.say(fan(n), 200 + n)
            d.run(12)
            assert w.calls.count("inbox more") > 3
            w.broken["inbox more", None] = fault
            asked = len(w.tokens)
            while w.tokens[asked:].count(None) == len(w.tokens[asked:]):
                d.run(1)
            failed = w.tokens[-1]
            w.broken.clear()
            asked = len(w.tokens)
            while w.tokens[asked:].count(None) == len(w.tokens[asked:]):
                d.run(1)
            assert (next(t for t in w.tokens[asked:] if t is not None) == failed) is again
            d.run(2400)
            d.exact()


def test_a_long_backlog_goes_on_while_clicks_fill_the_window() -> None:
    with town(12, page=2) as (w, d):
        for n in range(1, 13):
            w.say(fan(n), 200 + n)
        for _ in range(900):
            d.client.unread_total()
            d.run(1)
        d.exact()


def test_an_inbox_slower_than_its_own_pace_does_not_keep_the_threads_unread() -> None:
    with town(9) as (w, d):
        w.lag = 11.0
        w.calls.clear()
        for n in range(1, 4):
            w.say(fan(n), 20 + n)
        d.run(300)
        d.exact()
        assert w.calls.count("thread") == 3 and settled(d)
        assert w.calls[:w.calls.index("thread")].count("inbox") == 1


def test_an_inbox_slower_than_its_own_pace_still_finds_a_moved_chat_on_a_later_page() -> None:
    with town(9) as (w, d):
        w.lag = 11.0
        w.calls.clear()
        before = d.disk()["floor"]
        for n in range(1, 8):
            w.say(fan(n), 1000 + n)
        d.run(600)
        d.exact()
        assert settled(d) and d.disk()["floor"] > before
        w.calls.clear()
        d.run(600)
        inbox = [c for c in w.calls if c.startswith("inbox")]
        assert inbox.count("inbox more") > 5 and ("inbox more", "inbox more") not in set(zip(inbox, inbox[1:]))


def test_a_repeated_page_token_is_refused() -> None:
    with town(6) as (w, d), logged() as log:
        w.lag = 0.1
        for n in range(1, 7):
            w.say(fan(n), 20 + n)
        before = d.disk()
        w.broken["inbox more", None] = (200, {"conversations": [w._inbox_row(fan(1))], "page_token": "7"})
        d.run(12)
        assert w.calls.count("inbox more") == 2 and "came twice" in log.getvalue()
        assert (d.disk()["floor"], d.disk()["next"]) == (before["floor"], before["next"])
        w.broken.clear()
        d.run(600)
        d.exact()
        assert settled(d)


def test_an_owed_chat_keeps_its_first_time_when_it_moves_again() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        w.broken["thread", fan(1)] = (500, {})
        d.run(30)
        for second in (1000, 2000, 3000):
            w.say(fan(2), second)
            d.run(60)
        assert d.disk()["floor"] > (S0 + 20) * 1000 + 999
        w.say(fan(1), 3010)
        d.run(30)
        w.broken.clear()
        d.run(1000)
        d.exact()


def _queued(d: PumpAndDatabase) -> Any:
    async def queue(m: dict) -> None:
        d.lost.add(m["id"])
        d.flying.add(m["id"])

    return queue


def test_a_message_still_queued_after_a_restart_is_not_handed_on_again() -> None:
    with town() as (w, d):
        d.on_frame = _queued(d)
        w.say(fan(1), 20)
        d.run(30)
        d.restart()
        d.run(60)
        d.exact()
        d.db |= d.flying
        d.flying.clear()
        d.run(60)
        d.exact()
        assert d.replays == [] and settled(d)


def test_a_message_saved_while_a_restarted_poller_asks_is_not_handed_on_again() -> None:
    with town() as (w, d):
        d.on_frame = _queued(d)
        w.say(fan(1), 20)
        d.run(30)
        d.end()
        d.saves_while_asked = True
        d.start()
        d.run(60)
        d.exact()
        assert d.replays == [] and settled(d)


def test_a_dead_session_on_a_thread_read_ends_the_events() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        with mock.patch.object(d.client, "thread_since", side_effect=SessionDeadError("session_expired")):
            with pytest.raises(RuntimeError, match="dead"):
                d.run(30)
        assert d.poller.connected_at is None


def test_threads_are_read_in_one_place_of_the_poller() -> None:
    text = Path(loyalfans_poll.__file__).read_text()
    assert text.count("thread_since") == 1 and "get_messages" not in text


def test_a_pump_restart_in_the_running_relay_hands_no_taken_message_on_twice() -> None:
    with town() as (w, d):
        for i in range(3):
            w.say(fan(1), 20 + i)
        stuck = asyncio.Event()

        async def second_blocks(m: dict) -> None:
            if len(d.got) == 2:
                d.got.pop()
                d.parked.set()
                await stuck.wait()

        d.on_frame = second_blocks
        d.run(60)
        d.on_frame = None
        d.relink()
        d.run(60)
        assert d.uids() == w.new and d.replays == []
        before = d.disk()
        assert before["handed"].keys() >= set(w.new)
        d.end()
        assert d.disk() == before
        d.start()
        d.run(60)
        d.exact()


def test_an_older_save_still_running_at_a_pump_restart_never_lands_last() -> None:
    with town() as (w, d):
        real, slow = loyalfans_poll.write_atomic, [True]

        def write(*a: Any, **kw: Any) -> None:
            if slow:
                slow.clear()
                d.loop.call_soon_threadsafe(d.parked.set)
                time.sleep(0.4)
            real(*a, **kw)

        w.say(fan(1), 20)
        with mock.patch.object(loyalfans_poll, "write_atomic", write):
            d.run(60)
            assert not slow
            d.relink()
            w.say(fan(2), 30)
            d.run(60)
            time.sleep(0.6)
        d.exact()
        assert d.disk()["handed"].keys() >= set(w.new) and settled(d)


def test_a_relink_to_another_creator_does_not_take_the_live_state_over() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        d.run(60)
        old = loyalfans_poll._LIVE[d.state].state
        old.uid = "SYNTHETIC-someone-else"
        d.state.write_text(json.dumps(old.doc()))
        with logged() as log:
            d.relink()
            d.run(60)
        assert "of_another_creator" in log.getvalue() and d.disk()["uid"] == d.client.account_id
        d.exact()


def test_another_creators_live_state_is_replaced_whole() -> None:
    with town() as (w, d):
        old = loyalfans_poll._LIVE[d.state]
        old.state.uid = "SYNTHETIC-someone-else"
        old.state.sent["SYNTHETIC"] = loyalfans_poll._Sent(fan(1), 1, {}, {})
        d.relink()
        d.run(60)
        new = loyalfans_poll._LIVE[d.state]
        assert new is not old and new.state.sent == {}
        w.say(fan(1), 20)
        d.run(60)
        d.exact()


def test_history_that_raises_does_not_stop_the_creator() -> None:
    with town() as (w, d), logged() as log:
        async def lose(m: dict) -> None:
            d.lost.add(m["id"])

        async def broken(f: int, rows: list[dict]) -> None:
            d.stories.append((f, []))
            raise RuntimeError("database is locked")

        d.on_frame, d.poller._history = lose, broken
        w.say(fan(1), 20)
        d.run(120)
        assert d.stories and max(d.naps) <= 10 and d.poller.connected_at is not None
        assert "loyalfans_poll_history_failed" in log.getvalue() and "ALERT loyalfans_poll_gap" in log.getvalue()
        d.on_frame = None
        w.say(fan(2), 30)
        d.run(60)
        d.exact()
        assert d.disk()["owed"].keys() == {fan(1)}


def test_a_continued_page_that_stays_busy_does_not_hold_up_new_messages() -> None:
    for fault in (BUSY, (503, {}), requests.ReadTimeout("x")):
        with town(6) as (w, d):
            w.broken["inbox more", None] = fault
            d.run(1500)
            assert d.naps[-1] == 300
            for i in range(6):
                new = [w.say(fan(1 + i), 2000 + 400 * i), w.say(fan(1 + (i + 1) % 6), 2001 + 400 * i)]
                d.run(400)
                assert set(new) <= set(d.uids())
            assert w.calls.count("inbox more") > 6
            w.broken.clear()
            d.run(900)
            d.exact()
            assert settled(d)


def test_quiet_chats_on_later_pages_get_their_turn_while_busy_ones_keep_writing() -> None:
    with town(42, page=20) as (w, d):
        quiet = {w.say(fan(n), 100 + n) for n in range(13, 43)}
        for i in range(180):
            for n in range(1, 13):
                w.say(fan(n), 200 + 5 * i)
            d.run(5)
        assert quiet <= set(d.uids())
        d.run(900)
        d.exact()
        assert settled(d)


def test_a_retried_chat_does_not_repeat_a_message_older_than_the_floor() -> None:
    with town() as (w, d):
        a, b = w.say(fan(1), 20), w.say(fan(1), 21)
        w.broken["thread", fan(1)] = (200, {"messages": [raw(*r) for r in reversed(w.chats[fan(1)]["rows"][:2])]})
        w.new.remove(b)
        d.run(30)
        assert d.uids() == [a]
        for second in (1000, 2000, 3000):
            w.say(fan(2), second)
            d.run(60)
        reads = w.calls.count("thread")
        assert d.disk()["floor"] > (S0 + 20) * 1000 + 999 and d.disk()["owed"].keys() == {fan(1)}
        d.run(3600)
        assert w.calls.count("thread") > reads
        d.exact()


def test_a_late_save_of_the_old_poller_does_not_bring_another_creators_state_back() -> None:
    with town() as (w, d):
        w.say(fan(1), 20)
        stuck = asyncio.Event()

        async def blocks(m: dict) -> None:
            d.parked.set()
            await stuck.wait()

        d.on_frame = blocks
        d.run(60)
        d.on_frame = None
        old = loyalfans_poll._LIVE[d.state].state
        old.uid = "SYNTHETIC-someone-else"
        d.state.write_text(json.dumps(old.doc()))
        real, saved = loyalfans_poll.write_atomic, []

        def write(path: Path, doc: dict, **kw: Any) -> None:
            saved.append(doc["uid"])
            real(path, doc, **kw)

        with mock.patch.object(loyalfans_poll, "write_atomic", write):
            d.relink()
            d.run(60)
            d.loop.run_until_complete(d.left_open[0].aclose())
            d.run(60)
        assert set(saved) == {d.client.account_id} == {d.disk()["uid"]}


def test_a_pump_restart_after_a_failed_save_goes_on_with_the_repeat() -> None:
    with town() as (w, d):
        d.on_frame = _queued(d)
        u = w.say(fan(1), 20)
        d.run(30)
        d.on_frame = None
        d.relink()
        d.flying.clear()
        d.lost.clear()
        d.run(60)
        d.exact()
        assert d.uids(d.replays) == [u] and d.stories == [] and settled(d)


def test_a_pump_restart_after_every_save_failed_does_not_tell_chatters_again() -> None:
    with town() as (w, d):
        async def lose(m: dict) -> None:
            d.lost.add(m["id"])

        d.on_frame, d.history_works = lose, False
        w.say(fan(1), 20)
        for _ in range(60):
            if not d.stories:
                d.run(1)
        assert d.stories and not settled(d)
        d.relink()
        d.run(120)
        d.exact()


def test_a_pump_restart_during_the_repeat_or_the_history_save_loses_nothing() -> None:
    for during in ("repeat", "history"):
        with town() as (w, d), logged() as log:
            async def hang(*_a: Any) -> None:
                d.parked.set()
                await asyncio.Event().wait()

            async def lose(m: dict) -> None:
                d.lost.add(m["id"])
                if during == "repeat" and d.replays:
                    await hang()

            d.on_frame = lose
            if during == "history":
                d.poller._history = hang
            u = w.say(fan(1), 20)
            d.run(60)
            assert d.uids(d.replays) == [u] and d.stories == []
            d.on_frame = None
            if during == "repeat":
                d.lost.clear()
            d.relink()
            d.run(60)
            d.exact()
            assert d.uids(d.replays) == [u] * (2 if during == "repeat" else 1)
            assert len(d.stories) == (during == "history") and "ALERT" not in log.getvalue() and settled(d)


def test_after_a_restart_the_first_polls_newest_message_is_still_not_new() -> None:
    with town() as (w, d):
        d.restart()
        d.run(60)
        d.restart()
        w.say(fan(5), 20)
        d.run(60)
        d.exact()
        assert settled(d)


def test_a_state_file_without_the_first_ids_still_loads() -> None:
    with town() as (w, d), logged() as log:
        d.end()
        doc = d.disk()
        del doc["first"]
        d.state.write_text(json.dumps(doc))
        w.say(fan(1), 20)
        d.start()
        d.run(60)
        d.exact()
        assert "loyalfans_poll_state" not in log.getvalue()


def test_our_own_text_waits_until_its_send_is_settled() -> None:
    with town() as (w, d):
        account, alias = d.client.account_id, d.client.fan_alias(fan(1))
        pending = sends_inflight.begin(account, alias)
        ours = w.say(fan(1), 20, own=True)
        d.run(60)
        assert d.got == [] and d.replays == [] and not settled(d)
        w.say(fan(1), 30)
        w.say(fan(2), 31, own=True)
        d.run(60)
        assert sorted(d.uids()) == sorted(u for u in w.new if u != ours) and d.replays == []
        d.db |= {int(m["id"]) for m in d.client.get_messages(alias, peek=True)["list"] if d.uids([m]) == [ours]}
        sends_inflight.post_finished(account, alias, pending)
        d.run(60)
        assert d.uids().count(ours) == 1 and d.replays == [] and settled(d)


def test_an_own_text_nobody_stored_is_handed_on_once_the_send_is_over() -> None:
    with town() as (w, d):
        account, alias = d.client.account_id, d.client.fan_alias(fan(1))
        pending = sends_inflight.begin(account, alias)
        w.say(fan(1), 20, own=True)
        d.run(60)
        sends_inflight.post_finished(account, alias, pending)
        d.run(60)
        d.exact()
        assert d.replays == [] and settled(d)


def test_an_own_text_already_handed_on_is_not_replayed_while_a_send_is_pending() -> None:
    with town() as (w, d):
        account, alias = d.client.account_id, d.client.fan_alias(fan(1))
        w.say(fan(1), 20, own=True)
        pending: list[Any] = []

        async def send_now(m: dict) -> None:
            d.lost.add(m["id"])
            pending.append(sends_inflight.begin(account, alias))

        d.on_frame = send_now
        d.run(60)
        assert d.uids() == w.new and d.replays == []
        d.on_frame = None
        d.lost.clear()
        sends_inflight.post_finished(account, alias, pending[0])
        d.run(60)
        assert d.uids(d.replays) == w.new and settled(d)


@pytest.mark.parametrize("moves_up", (True, False))
def test_an_unlock_is_no_new_message(moves_up: bool) -> None:
    with town() as (w, d):
        w.unlock_moves_up = moves_up
        u = w.say(fan(1), 20, own=True)
        w.money[u] = {"is_lcm": True, "is_locked": True, "price": 1}
        d.run(60)
        w.say(fan(1), 90)
        w.say(fan(2), 91)
        d.run(60)
        d.exact()
        heard = len(d.heard)
        w.unlock(fan(1), u, 200)
        d.run(3000)
        d.exact()
        assert len(d.heard) == heard and settled(d)
        d.restart()
        d.run(3000)
        d.exact()


@pytest.mark.parametrize("moves_up", (True, False))
@pytest.mark.parametrize("sent", (20, 900))
def test_a_text_just_before_an_unlock_is_still_heard(sent: int, moves_up: bool) -> None:
    with town() as (w, d):
        w.unlock_moves_up = moves_up
        u = w.say(fan(1), sent, own=True)
        w.money[u] = {"is_lcm": True, "is_locked": True, "price": 1}
        d.run(1000)
        text = w.say(fan(1), 1000)
        w.unlock(fan(1), u, 1002)
        d.run(60)
        assert text in d.uids(d.got)
        d.exact()
        d.run(3000)
        d.exact()
        assert settled(d)
        d.restart()
        d.run(3000)
        d.exact()


def test_the_frame_carries_a_tip_and_a_price() -> None:
    with town() as (w, d):
        w.money[w.say(fan(2), 20)] = {"has_tips": True, "tips_value": 0.8, "tips_gross_value": 1}
        w.money[w.say(fan(2), 21, own=True)] = {"is_lcm": True, "is_locked": True, "price": 1}
        d.run(60)
        tip, lcm = d.got
        assert (tip["isTip"], tip["tipAmount"]) == (True, 1) and "price" not in tip
        assert (lcm["price"], lcm["isFree"], lcm["isOpened"]) == (1, False, False) and "isTip" not in lcm


def test_new_messages_of_either_side_are_heard_and_silence_is_not() -> None:
    with town() as (w, d):
        d.run(600)
        assert d.heard == []
        w.say(fan(1), 20)
        d.run(60)
        assert len(d.heard) == 1
        w.say(fan(1), 90, own=True)
        d.run(60)
        assert len(d.heard) == 2


def inboxes(w: Town) -> list[float]:
    return [t for t, name in zip(w.at, w.calls) if name == "inbox"]


def test_a_ring_brings_the_next_look_forward_and_the_message_comes_once() -> None:
    with town() as (w, d):
        d.run(60)
        d.ring()
        d.run(5)
        looked = inboxes(w)[-1]
        w.say(fan(1), 90)
        d.ring()
        d.run(3)
        assert inboxes(w)[-1] - looked <= 3 and d.uids() == w.new
        d.run(600)
        d.exact()


def test_without_a_ring_the_look_waits_its_ten_seconds() -> None:
    with town() as (w, d):
        d.run(60)
        d.run(300)
        gaps = [b - a for a, b in zip(inboxes(w), inboxes(w)[1:])]
        assert min(gaps[1:]) >= 10


@pytest.mark.parametrize("calls,rung", [(20, True), (21, False)])
def test_a_ring_waits_when_a_whole_thread_would_no_longer_fit_after_the_look(calls: int, rung: bool) -> None:
    with town() as (w, d):
        d.run(60)
        d.ring()
        d.run(5)
        before = len(inboxes(w))
        with mock.patch.object(type(d.poller.client), "calls_last_minute", lambda _: calls):
            d.ring()
            d.run(3)
        assert len(inboxes(w)) == before + rung


def test_a_ring_alone_makes_no_message() -> None:
    with town() as (w, d):
        d.run(60)
        before = len(inboxes(w))
        d.ring()
        d.run(3)
        assert len(inboxes(w)) == before + 1 and d.got == [] and d.replays == []


def test_ringing_without_end_neither_hammers_the_site_nor_starves_the_poll() -> None:
    with town() as (w, d):
        d.run(60)
        for second in range(300):
            if second % 50 == 0:
                w.say(fan(1 + second // 50 % 5), 100 + second)
            d.ring(5)
            d.run(1)
        looks = inboxes(w)
        assert most_in_a_minute(w.at) <= 30
        assert min(b - a for a, b in zip(looks[2:], looks[3:])) >= 2
        assert max(b - a for a, b in zip(looks, looks[1:])) <= 21
        d.run(300)
        d.exact()


def test_a_ring_during_a_failed_look_does_not_shorten_the_wait() -> None:
    with town() as (w, d):
        d.run(60)
        w.broken["inbox", None] = BUSY
        d.run(12)
        before = len(inboxes(w))
        d.ring()
        d.run(5)
        assert len(inboxes(w)) == before


def test_it_listens_after_the_first_good_page_with_one_ear_and_stops_with_the_poll() -> None:
    with town(opened=False) as (w, d):
        w.broken["inbox", None] = BUSY
        d.run(5)
        assert d.ears == []
        w.broken.clear()
        d.run(300)
        assert len(d.ears) == d.listening() == 1
        d.relink()
        d.run(60)
        assert (len(d.ears), d.listening()) == (2, 1)
        d.poller.stop()
        d.run(1)
        assert d.listening() == 0


def test_an_ear_that_breaks_leaves_the_poll_running() -> None:
    async def broken(_ring: Any) -> None:
        raise RuntimeError("synthetic")

    with mock.patch.object(PumpAndDatabase, "_listen", lambda _self, ring: broken(ring)), town() as (w, d):
        w.say(fan(1), 20)
        d.run(60)
        d.exact()
