#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import importlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select  # noqa: E402

import automation_executor as ax  # noqa: E402
import of_pacing  # noqa: E402
import of_ws  # noqa: E402
import owe_verify as ov  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Fan, Message, ScrapeHistory  # noqa: E402
from _of_fixtures import of_error  # noqa: E402
from of_paging import UNLISTABLE  # noqa: E402
from owed_chats import owed_filter  # noqa: E402

OWN_ID = "999"


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _of_msg(mid: int, fan: int, *, out: bool, at: datetime) -> dict:
    from_user = {"id": int(OWN_ID), "username": "me"} if out else {"id": fan, "username": f"u{fan}"}
    return {"id": mid, "text": f"<p>m{mid}</p>", "price": 0, "isTip": False, "mediaCount": 0, "media": [],
            "fromUser": from_user, "createdAt": _iso(at)}


class FakeOF:
    def __init__(self):
        self.user_id = OWN_ID
        self.pages: dict[int, list[dict]] = {}
        self.calls: list[int] = []
        self.peeks: list[bool] = []
        self.walks: list[str | None] = []
        self.fail: dict[int, Exception] = {}
        self.gated = False

    def get_messages(self, chat_id, *, limit=10, order="desc", before_id=None, peek=False, **kw):
        if self.gated:
            return of_pacing.paced(of_pacing._WALK.get().account_id, lambda: self._page(chat_id, limit, before_id, peek))
        return self._page(chat_id, limit, before_id, peek)

    def _page(self, chat_id, limit, before_id, peek):
        self.calls.append(int(chat_id))
        if int(chat_id) in self.fail:
            raise self.fail[int(chat_id)]
        self.peeks.append(peek is True)
        w = of_pacing._WALK.get()
        self.walks.append(w.kind if w else None)
        if before_id is not None:
            return {"list": [], "hasMore": False}
        return {"list": list(self.pages.get(int(chat_id), []))[:limit], "hasMore": False}


class Logs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


async def _seed(aid: str, fans: list[int], fake: FakeOF) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid))
        for i, fan in enumerate(fans):
            at = now - timedelta(minutes=i + 1)
            head = fan * 10 + 1
            s.add(Message(account_id=aid, fan_id=fan, message_id=head, direction="in", body="hi", created_at=at))
            s.add(Chat(account_id=aid, fan_id=fan, last_message_id=head, last_message_at=at,
                       last_message_preview="hi", unread_count=0))
            s.add(ScrapeHistory(account_id=aid, fan_id=fan, last_message_id=head))
            fake.pages[fan] = [_of_msg(head, fan, out=False, at=at)]


async def _owed(aid: str) -> list[int]:
    async with get_session() as s:
        rows = await s.execute(owed_filter(select(Chat.fan_id).where(Chat.account_id == aid), datetime.utcnow()))
        return sorted(r[0] for r in rows)


class Env:
    def __init__(self, aid: str, fans: list[int], *, gap: float = 0.0, idle: float = 0.0, live: bool = True):
        self.aid, self.fans, self.gap, self.idle, self.live = aid, fans, gap, idle, live
        self.fake = FakeOF()
        self.logs = Logs()

    async def __aenter__(self):
        await _seed(self.aid, self.fans, self.fake)
        self.real = (ax._make_client, ov.PEEK_GAP_S, ov.IDLE_GAP_S)
        ax._make_client = lambda _aid: self.fake
        ov.PEEK_GAP_S, ov.IDLE_GAP_S = self.gap, self.idle
        ov._confirmed.clear()
        ov._retry_at.clear()
        ov._next_at.clear()
        if self.live:
            of_ws.register_pump(self.aid, SimpleNamespace(connected_at=100.0))
        lg = logging.getLogger("of-relay.owe_verify")
        self.level = lg.level
        lg.setLevel(logging.INFO)
        lg.addHandler(self.logs)
        return self

    async def __aexit__(self, *exc):
        ax._make_client, ov.PEEK_GAP_S, ov.IDLE_GAP_S = self.real
        of_ws.unregister_pump(self.aid)
        of_pacing._last_user.pop(self.aid, None)
        lg = logging.getLogger("of-relay.owe_verify")
        lg.removeHandler(self.logs)
        lg.setLevel(self.level)

    async def ticks(self, n: int = 1) -> None:
        for _ in range(n):
            await ov.tick()


async def case_socket_down_user_active_kill_switch_make_zero_peeks():
    async with Env("ov_down", [11], live=False) as e:
        await e.ticks(3)
        assert e.fake.calls == [], e.fake.calls
    async with Env("ov_busy", [12]) as e:
        of_pacing.note_user("ov_busy")
        await e.ticks(3)
        assert e.fake.calls == [], e.fake.calls
    try:
        os.environ["OWE_VERIFY"] = "off"
        importlib.reload(ov)
        assert ov.ENABLED is False and ov.start() is None
        os.environ.pop("OWE_VERIFY")
        importlib.reload(ov)
        assert ov.ENABLED is True
    finally:
        os.environ.pop("OWE_VERIFY", None)
        importlib.reload(ov)


async def case_one_peek_per_creator_per_gap_and_every_read_peeks():
    assert 3.0 <= ov.PEEK_GAP_S <= 10.0, ov.PEEK_GAP_S
    async with Env("ov_gap", [21, 22], gap=ov.PEEK_GAP_S) as e:
        await e.ticks(3)
        assert e.fake.calls == [21], e.fake.calls
        ov._next_at["ov_gap"] = 0.0
        await e.ticks(1)
        assert e.fake.calls == [21, 22], e.fake.calls
        assert all(e.fake.peeks) and set(e.fake.walks) == {"owe_verify"}, (e.fake.peeks, e.fake.walks)


async def case_idle_creator_queries_suspects_once_per_idle_gap():
    assert ov.IDLE_GAP_S >= 30.0, ov.IDLE_GAP_S
    real, queries = ov._suspects, []

    async def spy(aid):
        queries.append(aid)
        return await real(aid)
    ov._suspects = spy
    try:
        for aid, fans in (("ov_idle_none", []), ("ov_idle_seen", [24])):
            async with Env(aid, fans, idle=ov.IDLE_GAP_S) as e:
                await e.ticks(20)
                assert e.fake.calls == fans, (aid, e.fake.calls)
                assert queries.count(aid) == len(fans) + 1, (aid, queries)
    finally:
        ov._suspects = real


async def case_at_most_ten_newest_suspects_per_creator():
    fans = list(range(301, 313))
    async with Env("ov_ten", fans) as e:
        await e.ticks(15)
        assert sorted(e.fake.calls) == fans[:10], e.fake.calls
        assert all(e.fake.peeks)


async def case_confirmed_not_repeeked_until_head_or_socket_epoch_changes():
    aid, fan = "ov_seen", 41
    async with Env(aid, [fan]) as e:
        await e.ticks(3)
        assert e.fake.calls == [fan], e.fake.calls
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 10 + 5, direction="in", body="again",
                          created_at=now))
            row = await s.get(Chat, (aid, fan))
            row.last_message_id, row.last_message_at = fan * 10 + 5, now
        e.fake.pages[fan].insert(0, _of_msg(fan * 10 + 5, fan, out=False, at=now))
        await e.ticks(2)
        assert e.fake.calls == [fan, fan], e.fake.calls
        of_ws.register_pump(aid, SimpleNamespace(connected_at=200.0))
        await e.ticks(2)
        assert e.fake.calls == [fan, fan, fan], e.fake.calls


async def case_reply_from_of_drops_and_fan_last_confirms():
    aid = "ov_verdict"
    async with Env(aid, [51, 52]) as e:
        e.fake.pages[51].insert(0, _of_msg(51 * 10 + 2, 51, out=True, at=datetime.utcnow()))
        assert await _owed(aid) == [51, 52]
        await e.ticks(4)
        assert sorted(e.fake.calls) == [51, 52], e.fake.calls
        assert await _owed(aid) == [52]
        assert f"owe_verify account={aid} fan=51 verdict=dropped" in e.logs.lines, e.logs.lines
        assert f"owe_verify account={aid} fan=52 verdict=confirmed" in e.logs.lines, e.logs.lines


async def case_user_active_mid_pass_yields_before_next_peek():
    aid = "ov_yield"
    async with Env(aid, [61, 62]) as e:
        await e.ticks(1)
        assert e.fake.calls == [61], e.fake.calls
        of_pacing.note_user(aid)
        await e.ticks(3)
        assert e.fake.calls == [61], e.fake.calls
        of_pacing._last_user.pop(aid)
        await e.ticks(1)
        assert e.fake.calls == [61, 62], e.fake.calls


async def case_failed_peek_backs_off_that_fan_and_other_suspects_keep_moving():
    aid = "ov_fail"
    async with Env(aid, [71, 72, 73, 74]) as e:
        e.fake.fail = {71: of_error(404, UNLISTABLE[404], "/api2/v2/chats/71/messages"), 72: TimeoutError(),
                       73: of_error(404, "Not Found", "/api2/v2/chats/73/messages")}
        await e.ticks(8)
        assert e.fake.calls == [71, 72, 73, 74], e.fake.calls
        assert ov._confirmed[aid][71] == (100.0, 711) and {72, 73} <= set(ov._retry_at[aid]), (ov._confirmed,
                                                                                              ov._retry_at)
        assert any("fan=71" in ln and "gone=1" in ln for ln in e.logs.lines), e.logs.lines
        assert any("fan=72" in ln and "gone=0" in ln for ln in e.logs.lines), e.logs.lines
        assert any("fan=73" in ln and "gone=0" in ln for ln in e.logs.lines), e.logs.lines
        async with get_session() as s:
            assert (await s.get(Fan, (aid, 71))).of_gone_at is not None
            assert await s.get(Fan, (aid, 73)) is None
        e.fake.fail.clear()
        ov._retry_at[aid][72] = 0.0
        await e.ticks(3)
        assert e.fake.calls == [71, 72, 73, 74, 72], e.fake.calls
        assert f"owe_verify account={aid} fan=72 verdict=confirmed" in e.logs.lines, e.logs.lines


async def case_cooling_gate_skips_creator_without_backing_off_suspects():
    try:
        async with Env("ov_cool", [81]) as cool, Env("ov_open", [82]) as ok:
            ok.fake.gated = True
            of_pacing._gates["ov_cool"] = of_pacing._Gate(closed=True, cool_until=time.monotonic() + 120.0)
            t0 = time.monotonic()
            await ov.tick()
            assert time.monotonic() - t0 < ov.READ_BUDGET_S + 1.0, time.monotonic() - t0
            assert cool.fake.calls == [] and ok.fake.calls == [82], (cool.fake.calls, ok.fake.calls)
            assert 81 not in ov._retry_at.get("ov_cool", {}), ov._retry_at
    finally:
        of_pacing._gates.pop("ov_cool", None)


async def case_one_request_per_peek_even_with_history_gap():
    aid, fan = "ov_onereq", 91
    async with Env(aid, [fan]) as e:
        async with get_session() as s:
            hist = await s.get(ScrapeHistory, (aid, fan))
            hist.gap_after_id, hist.gap_before_id = 100, 500
        await e.ticks(2)
        assert e.fake.calls == [fan], e.fake.calls
        async with get_session() as s:
            hist = await s.get(ScrapeHistory, (aid, fan))
            assert (hist.gap_after_id, hist.gap_before_id) == (100, 500), (hist.gap_after_id, hist.gap_before_id)


async def case_chatter_or_new_socket_during_setup_yields_before_request():
    for aid, fan, flip in (("ov_race_user", 92, lambda a: of_pacing.note_user(a)),
                           ("ov_race_sock", 93, lambda a: of_ws.register_pump(a, SimpleNamespace(connected_at=300.0)))):
        async with Env(aid, [fan]) as e:
            ax._make_client = lambda a: (flip(a), e.fake)[1]
            await e.ticks(1)
            assert e.fake.calls == [], (aid, e.fake.calls)
            assert fan not in ov._retry_at.get(aid, {}) and fan not in ov._confirmed.get(aid, {}), aid


async def case_caches_only_a_head_the_response_showed():
    aid = "ov_head"
    async with Env(aid, [94, 95]) as e:
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=94, message_id=949, direction="in", body="new", created_at=now))
            row = await s.get(Chat, (aid, 94))
            row.last_message_id, row.last_message_at = 949, now
        e.fake.pages[95] = []
        await e.ticks(4)
        assert sorted(e.fake.calls) == [94, 95], e.fake.calls
        assert 94 not in ov._confirmed.get(aid, {}) and 95 not in ov._confirmed.get(aid, {}), ov._confirmed
        assert {94, 95} <= set(ov._retry_at.get(aid, {})), ov._retry_at
        assert {f"owe_verify account={aid} fan={f} verdict=unverified" for f in (94, 95)} <= set(e.logs.lines), \
            e.logs.lines


def case_registered_as_background_loop():
    import relay_hooks
    relay_hooks.import_wirings()
    assert sum(h.__module__ == "owe_verify" and h.__name__ == "start"
               for h in relay_hooks.background_loops) == 1


if __name__ == "__main__":
    _harness.run()
