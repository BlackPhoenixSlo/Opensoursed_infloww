#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import logging  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select  # noqa: E402

import server  # noqa: E402,F401 — loads accounts_admin_api for the bump's restricted-fan context
import accounts  # noqa: E402
import events  # noqa: E402
import of_pacing  # noqa: E402
import open_catchup as oc  # noqa: E402
import open_catchup_decide as d  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message, ScheduledJob  # noqa: E402


class PagedOF:

    def __init__(self, rows: list[dict], *, after_first=None, short: int | None = None, on_read=None):
        self.rows, self.calls, self.after_first = list(rows), [], after_first
        self.short, self.on_read = short, on_read
        self.unpaced, self.budgets = 0, []

    def list_chats(self, *, limit=10, offset=0, order="recent", **_kw) -> dict:
        budget = of_pacing._READ_BUDGET.get()
        self.budgets.append(budget)
        if not _in_absorb or budget is None or budget > oc.READ_BUDGET_S:
            self.unpaced += 1
        self.calls.append((limit, offset, order))
        if self.on_read:
            self.on_read()
        n = min(limit, self.short or limit)
        page = {"list": self.rows[offset:offset + n], "hasMore": offset + n < len(self.rows)}
        if len(self.calls) == 1 and self.after_first:
            self.after_first(self.rows)
        return page


_in_absorb = False


def _ago(minutes: float) -> datetime:
    return datetime.utcnow() - timedelta(minutes=minutes)


def chat(fan: int, mid: int, at: datetime, *, unread: int = 1) -> dict:
    return {"withUser": {"id": fan}, "unreadMessagesCount": unread,
            "lastMessage": {"id": mid, "fromUser": {"id": fan}, "text": "hey",
                            "createdAt": at.isoformat() + "+00:00"}}


@contextmanager
def caught():
    prios: list[int] = []
    real = (events._fanout, accounts.is_watcher, oc._sleep, of_pacing.absorb_429)
    real_absorb = of_pacing.absorb_429

    async def no_sleep(_s):
        return None

    def absorb(aid, call, **kw):
        global _in_absorb
        prios.append(kw.get("prio"))
        _in_absorb = True
        try:
            return real_absorb(aid, call, **kw)
        finally:
            _in_absorb = False
    events._fanout = lambda f, **_kw: 1
    accounts.is_watcher = lambda aid: False
    oc._sleep = no_sleep
    of_pacing.absorb_429 = absorb
    try:
        yield prios
    finally:
        events._fanout, accounts.is_watcher, oc._sleep, of_pacing.absorb_429 = real


async def _account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _store(aid: str, fan: int, mid: int, at: datetime, *, ingested: datetime | None = None,
                 direction: str = "in") -> None:
    await _account(aid)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction=direction, body="old", created_at=at,
                      **({"ingested_at": ingested} if ingested else {})))


def blast(fan: int, mid: int, at: datetime) -> dict:
    row = chat(fan, mid, at, unread=0)
    row["lastMessage"]["fromUser"] = {"id": 999_999}
    return row


async def _scrapes(aid: str) -> list[int]:
    async with get_session() as s:
        jobs = (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == "scrape_fan"))).scalars().all()
    assert all(json.loads(p).get("peek_only") is True for p in jobs), jobs
    fans = [json.loads(p)["fan_ids"][0] for p in jobs]
    assert len(fans) == len(set(fans)), fans
    return sorted(fans)


def case_more_and_offsets_table():
    anchor = _ago(60)
    rows = [
        ("no anchor", [chat(1, 11, _ago(1))], None, False),
        ("fan row after anchor", [chat(1, 11, _ago(1))], anchor, True),
        ("fan row inside overlap", [chat(1, 11, anchor - d.WINDOW_OVERLAP / 2)], anchor, True),
        ("fan row before overlap", [chat(1, 11, anchor - d.WINDOW_OVERLAP * 2)], anchor, False),
        ("outbound last message", [blast(1, 11, _ago(1))], anchor, True),
        ("outbound before overlap", [blast(1, 11, anchor - d.WINDOW_OVERLAP * 2)], anchor, False),
        ("no createdAt", [{"withUser": {"id": 1}, "lastMessage": {"id": 11, "fromUser": {"id": 1}}}], anchor, False),
        ("no lastMessage", [{"withUser": {"id": 1}}], anchor, False),
        ("one recent among old", [chat(1, 11, _ago(500)), chat(2, 12, _ago(1))], anchor, True),
    ]
    for name, page, at, want in rows:
        assert d.more(page, at) is want, (name, d.more(page, at), want)
    assert 0 < d.OVERLAP < d.ROWS
    assert d.next_offset(0, d.ROWS) == d.ROWS - d.OVERLAP
    assert d.next_offset(5, 1) == 6, "always progresses"


async def case_thread_older_than_account_anchor_still_backfilled():
    aid = "oct_anchor"
    await _store(aid, 1, 100, _ago(240))
    await _store(aid, 2, 900, _ago(30))
    held_tail = [chat(f, f * 10, _ago(300 + f)) for f in range(30, 45)]
    for f in range(30, 45):
        await _store(aid, f, f * 10, _ago(300 + f))
    gap = [chat(f, f * 10, _ago(5)) for f in range(10, 10 + d.ROWS)]
    of = PagedOF(gap + [chat(1, 150, _ago(10)), chat(2, 900, _ago(30))] + held_tail)
    with caught() as prios:
        res = await oc.run(aid, of, datetime.utcnow())
    assert 1 in await _scrapes(aid), "thread whose newest row is older than the account anchor"
    assert set(range(10, 10 + d.ROWS)) <= set(await _scrapes(aid))
    assert of.calls[0] == (d.ROWS, 0, "recent") and of.calls[1][1] == d.ROWS - d.OVERLAP, of.calls
    assert len(of.calls) < 1 + len(of.rows) // (d.ROWS - d.OVERLAP), "stops once a page is past the window"
    assert of.unpaced == 0 and prios and all(p == of_pacing.BACKGROUND for p in prios), (of.unpaced, prios)
    assert res["saved"] == d.ROWS + 1, res


async def case_held_first_page_does_not_hide_an_outage_row():
    aid = "oct_held_head"
    await _store(aid, 2, 900, _ago(60), ingested=_ago(59))
    opened = datetime.utcnow()
    head = [chat(f, f * 10, _ago(1)) for f in range(10, 10 + d.ROWS)]
    for f in range(10, 10 + d.ROWS):
        await _store(aid, f, f * 10, _ago(1), ingested=opened + timedelta(seconds=1))
    for f in range(30, 45):
        await _store(aid, f, f * 10, _ago(300 + f), ingested=_ago(299))
    of = PagedOF(head + [chat(3, 333, _ago(20))] + [chat(f, f * 10, _ago(300 + f)) for f in range(30, 45)])
    with caught():
        await oc.run(aid, of, opened)
    got = await _scrapes(aid)
    assert 3 in got and len(got) == d.MAX_PEEKS, (got, of.calls)


async def case_outbound_page_one_continues_to_a_fan_dm_on_page_two():
    aid = "oct_blast"
    await _store(aid, 2, 900, _ago(60), ingested=_ago(59))
    opened = datetime.utcnow()
    head = [blast(f, 7000 + f, _ago(1)) for f in range(100, 100 + d.ROWS)]
    for f in range(100, 100 + d.ROWS):
        await _store(aid, f, 7000 + f, _ago(1), ingested=_ago(1), direction="out")
    tail = [chat(f, f * 10, _ago(300 + f)) for f in range(30, 45)]
    for f in range(30, 45):
        await _store(aid, f, f * 10, _ago(300 + f), ingested=_ago(299))
    of = PagedOF(head + [chat(3, 333, _ago(2))] + tail)
    with caught():
        await oc.run(aid, of, opened)
    assert await _scrapes(aid) == [3], (await _scrapes(aid), of.calls)
    assert 1 < len(of.calls) < d.MAX_PAGES, of.calls


async def case_blast_wave_peeks_stay_capped():
    aid = "oct_blast_wave"
    await _store(aid, 2, 900, _ago(60))
    of = PagedOF([blast(f, 7000 + f, _ago(1)) for f in range(100, 150)])
    seen: list[str] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = lambda rec: seen.append(rec.getMessage())
    oc.log.addHandler(handler)
    try:
        with caught():
            await oc.run(aid, of, datetime.utcnow())
    finally:
        oc.log.removeHandler(handler)
    assert len(of.calls) == d.MAX_PAGES, of.calls
    assert any("page_cap" in m and aid in m for m in seen), seen
    assert len(await _scrapes(aid)) == d.MAX_PEEKS


async def case_ws_follow_up_does_not_hide_an_earlier_gap_dm():
    aid = "oct_follow_up"
    await _store(aid, 2, 900, _ago(60), ingested=_ago(59))
    opened = datetime.utcnow()
    late = opened + timedelta(seconds=1)
    await _store(aid, 5, 502, _ago(0.1), ingested=late)
    await _store(aid, 6, 601, _ago(10), ingested=late)
    await _store(aid, 6, 602, _ago(0.1), ingested=late)
    await _store(aid, 7, 702, _ago(30), ingested=_ago(29))
    await _store(aid, 8, 802, _ago(0.1), ingested=late, direction="out")
    rows = [chat(5, 502, _ago(0.1)), chat(6, 602, _ago(0.1)), blast(8, 802, _ago(0.1)),
            chat(7, 702, _ago(30)), chat(2, 900, _ago(60))]
    of = PagedOF(rows)
    frames: list[dict] = []
    with caught():
        events._fanout = lambda f, **_kw: frames.append(f) or 1
        res = await oc.run(aid, of, opened)
    assert await _scrapes(aid) == [5, 8], await _scrapes(aid)
    signalled = [f["chat_gap_filled"]["fan_id"] for f in frames if "chat_gap_filled" in f]
    assert signalled == [5, 8], frames
    assert res["bumped"] == 0, res


async def case_peek_cap_holds_under_a_wave_and_real_misses_go_first():
    aid = "oct_wave"
    await _store(aid, 2, 900, _ago(60), ingested=_ago(59))
    opened = datetime.utcnow()
    late = opened + timedelta(seconds=1)
    rows = []
    for f in range(100, 130):
        await _store(aid, f, f * 10, _ago(1), ingested=late)
        rows.append(chat(f, f * 10, _ago(1)))
    real = [chat(f, f * 10, _ago(2)) for f in (7, 8, 9)]
    of = PagedOF(rows + real + [chat(2, 900, _ago(60))])
    with caught():
        await oc.run(aid, of, opened)
    got = await _scrapes(aid)
    assert len(got) == d.MAX_PEEKS and {7, 8, 9} <= set(got), got
    assert len(of.calls) <= d.MAX_PAGES, of.calls


async def case_one_deadline_across_the_scan():
    aid = "oct_deadline"
    await _store(aid, 2, 900, _ago(60))
    now = [0.0]
    real = oc._clock
    oc._clock = lambda: now[0]
    of = PagedOF([chat(f, f * 10, _ago(1 + f / 100)) for f in range(1000, 1200)],
                 on_read=lambda: now.__setitem__(0, now[0] + oc.READ_BUDGET_S * 0.6))
    try:
        with caught():
            await oc.run(aid, of, datetime.utcnow())
    finally:
        oc._clock = real
    assert len(of.calls) == 2, of.calls
    assert of.budgets[0] == oc.READ_BUDGET_S and 0 < of.budgets[1] < oc.READ_BUDGET_S, of.budgets


async def case_each_upstream_read_takes_its_own_gate_turn():
    aid = "oct_short"
    await _store(aid, 2, 900, _ago(60))
    of = PagedOF([chat(f, f * 10, _ago(1 + f / 100)) for f in range(1000, 1060)], short=4)
    with caught() as prios:
        await oc.run(aid, of, datetime.utcnow())
    assert len(prios) == len(of.calls), (len(prios), of.calls)


async def case_overlap_catches_a_row_that_shifted_up_and_dups_are_noops():
    aid = "oct_overlap"
    for f in range(60, 75):
        await _store(aid, f, f * 10, _ago(300 + f))
    gap = [chat(f, f * 10, _ago(5)) for f in range(10, 10 + d.ROWS)]
    rows = gap + [chat(50, 500, _ago(60))] + [chat(f, f * 10, _ago(300 + f)) for f in range(60, 75)]
    of = PagedOF(rows, after_first=lambda r: r.pop(0))
    with caught():
        res = await oc.run(aid, of, datetime.utcnow())
    scraped = await _scrapes(aid)
    assert 50 in scraped, (scraped, of.calls)
    assert scraped == sorted(set(range(10, 10 + d.ROWS)) | {50}), scraped
    assert res["saved"] == d.ROWS + 1, res


async def case_synthetic_row_does_not_count_as_held():
    aid = "oct_synth"
    await _store(aid, 1, 5_000_000_000_000_001, _ago(1))
    for f in range(30, 45):
        await _store(aid, f, f * 10, _ago(300 + f))
    gap = [chat(f, f * 10, _ago(5)) for f in range(10, 10 + d.ROWS)]
    of = PagedOF(gap + [chat(1, 150, _ago(10))] + [chat(f, f * 10, _ago(300 + f)) for f in range(30, 45)])
    with caught():
        await oc.run(aid, of, datetime.utcnow())
    assert 1 in await _scrapes(aid)


async def case_page_cap_bounds_reads():
    aid = "oct_cap"
    await _store(aid, 2, 900, _ago(60))
    of = PagedOF([chat(f, f * 10, _ago(1 + f / 100)) for f in range(1000, 1200)])
    seen: list[str] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = lambda rec: seen.append(rec.getMessage())
    oc.log.addHandler(handler)
    try:
        with caught():
            await oc.run(aid, of, datetime.utcnow())
    finally:
        oc.log.removeHandler(handler)
    assert len(of.calls) == d.MAX_PAGES, of.calls
    assert any("page_cap" in m and aid in m for m in seen), seen


_harness.run()
