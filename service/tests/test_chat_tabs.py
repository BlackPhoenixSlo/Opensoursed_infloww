#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import server  # noqa: F401
import accounts_admin_api as aa
import badge_reads
import badge_reads_decide as decide
import chat_tabs
import relay_cache
import split_inbox
import unread_total
from automations._skiplist import set_of_restricted_skip
from db.engine import engine, get_session
from db.models import Account, Chat, Fan, Message
from sqlalchemy import event, select
from unread_total_decide import WINDOW_KEY

A = "tabs_a"
U_PLAIN, U_PINNED, U_CREATOR, U_MUTED, U_NO_SEND = 11, 12, 13, 14, 15
O_TIPPED, O_PINNED, O_PLAIN, TIPPED_DONE = 21, 22, 23, 24


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=A, nickname="Tabs"))
            for i, fid in enumerate((U_PLAIN, U_PINNED, U_CREATOR, U_MUTED, U_NO_SEND, O_TIPPED, O_PINNED, O_PLAIN,
                                     TIPPED_DONE)):
                at = now - timedelta(minutes=i + 1)
                s.add(Fan(account_id=A, fan_id=fid, of_display_name=f"F{fid}", of_username=f"f{fid}",
                          is_performer=fid == U_CREATOR))
                s.add(Message(account_id=A, fan_id=fid, message_id=fid * 10, body="hi", created_at=at,
                              direction="out" if fid == TIPPED_DONE else "in"))
                s.add(Chat(account_id=A, fan_id=fid, last_message_id=fid * 10, last_message_at=at,
                           last_message_preview="hi", unread_count=int(fid < 20)))
            for fid in (O_TIPPED, TIPPED_DONE):
                s.add(Message(account_id=A, fan_id=fid, message_id=fid * 10 - 5, body="tip", direction="in", is_tip=True,
                              created_at=now - timedelta(hours=2)))
            await s.commit()

    asyncio.run(go())


_seed()


def _row(fid: int, **kw) -> dict:
    return {"withUser": {"id": fid}, "unreadMessagesCount": 1, "countPinnedMessages": 0, "hasUnreadTips": False, **kw}


UNREAD = [_row(U_PLAIN, hasUnreadTips=True), _row(U_PINNED, countPinnedMessages=2), _row(U_CREATOR),
          _row(U_MUTED, isMutedNotifications=True),
          _row(U_NO_SEND, canSendMessage=False, canNotSendReason="chat_unavailable")]


def _groups(n: int) -> None:
    split_inbox.remember(A, {"group_count": n, "assignments": {}, "chatter_groups": {}})


def _hold(unread: list[dict] | None, groups: int = 1) -> None:
    _groups(groups)
    chat_tabs._memo.clear()
    badge_reads._sets.pop(A, None)
    if unread is not None:
        badge_reads._sets[A] = decide.replace_set(None, unread, 1000, True)


def _of_calls_banned():
    real = aa._load_client

    def boom(_aid):
        raise AssertionError("an OF client was asked for")
    aa._load_client = boom
    return lambda: setattr(aa, "_load_client", real)


def _note(rows: list[dict], tab: str | None) -> None:
    asyncio.run(chat_tabs.note_page(A, rows, tab))
    chat_tabs._memo.clear()


def _flags(fid: int) -> tuple[bool, bool]:
    async def go():
        async with get_session() as s:
            return (await s.execute(select(Chat.is_pinned, Chat.has_tipped).where(
                Chat.account_id == A, Chat.fan_id == fid))).one()
    return tuple(asyncio.run(go()))


def case_every_tab_counts_unread_and_owed_chats_without_an_of_call():
    _hold(UNREAD)
    restore = _of_calls_banned()
    try:
        got = asyncio.run(chat_tabs.counts(A))
    finally:
        restore()
    assert got == {1: {"priority": 2, "who_tipped": 1, "pinned": 1, "unread_tips": 1}}, got


def case_a_listed_page_teaches_the_pinned_and_tipped_chats():
    _hold(UNREAD)
    _note([_row(O_PINNED, unreadMessagesCount=0, countPinnedMessages=1)], "pinned")
    _note([_row(O_PLAIN, unreadMessagesCount=0)], "who_tipped")
    got = asyncio.run(chat_tabs.counts(A))[1]
    assert (got["pinned"], got["who_tipped"]) == (2, 2), got
    assert _flags(O_PINNED) == (True, False) and _flags(O_PLAIN) == (False, True)
    _note([_row(O_PINNED, unreadMessagesCount=0), _row(O_PLAIN, unreadMessagesCount=0)], None)
    assert _flags(O_PINNED) == (False, False), "an unpinned chat stays marked"
    assert _flags(O_PLAIN) == (False, True), "a page of another tab forgot the tip"


def case_split_inbox_gives_each_group_its_own_tabs():
    _hold(UNREAD, groups=2)
    answer = {A: {"unread": 3, "owe_reply": 3, "groups": {"1": {"unread": 1}, "2": {"unread": 2}}}}
    bound = {A: {"unread": 2, "owe_reply": 2, "groups": {"2": {"unread": 2}}}}
    whole = asyncio.run(chat_tabs.with_tabs(answer))[A]
    one = asyncio.run(chat_tabs.with_tabs(bound))[A]
    assert whole["groups"]["1"]["tabs"]["priority"] == 1 and whole["groups"]["2"]["tabs"]["priority"] == 1, whole
    assert whole["groups"]["1"]["tabs"]["who_tipped"] == 0 and whole["groups"]["2"]["tabs"]["who_tipped"] >= 1, whole
    assert whole["tabs"]["priority"] == 2, whole
    assert one["tabs"] == one["groups"]["2"]["tabs"], one


def case_the_held_window_answers_before_the_first_unread_read():
    _hold(None)
    assert asyncio.run(chat_tabs.counts(A)) is None
    asyncio.run(relay_cache.get_or_fetch("list_chats", A, WINDOW_KEY, ttl_seconds=600,
                                         fetcher=lambda: {"list": UNREAD, "hasMore": True}))
    try:
        got = asyncio.run(chat_tabs.counts(A))[1]
    finally:
        relay_cache.invalidate("list_chats", A)
    assert got["priority"] == 2 and got["pinned"] == 1, got


def case_a_tip_sent_after_the_first_count_is_seen():
    _hold(UNREAD)
    before = asyncio.run(chat_tabs.counts(A))[1]["who_tipped"]

    async def tip():
        async with get_session() as s:
            s.add(Message(account_id=A, fan_id=U_PLAIN, message_id=U_PLAIN * 10 + 5, body="tip", direction="in",
                          is_tip=True, created_at=datetime.utcnow()))
            (await s.get(Chat, (A, U_PLAIN))).last_message_id = U_PLAIN * 10 + 5
            await s.commit()

    asyncio.run(tip())
    chat_tabs._memo.clear()
    after = asyncio.run(chat_tabs.counts(A))[1]["who_tipped"]
    assert after == before + 1, (before, after)


def _with_chat(aid: str, fid: int, head: int) -> None:
    async def go():
        now = datetime.utcnow()
        async with get_session() as s:
            s.add(Account(id=aid, nickname=aid))
            s.add(Fan(account_id=aid, fan_id=fid, of_display_name="T", of_username="t"))
            s.add(Message(account_id=aid, fan_id=fid, message_id=1000, body="hi", created_at=now, direction="in"))
            s.add(Chat(account_id=aid, fan_id=fid, last_message_id=head, last_message_at=now, unread_count=1))
            await s.commit()

    asyncio.run(go())
    split_inbox.remember(aid, {"group_count": 1, "assignments": {}, "chatter_groups": {}})
    badge_reads._sets[aid] = decide.replace_set(None, [_row(fid)], 1000, True)


def _tip_row(aid: str, fid: int, mid: int, head: int | None = None) -> None:
    async def go():
        async with get_session() as s:
            await s.merge(Message(account_id=aid, fan_id=fid, message_id=mid, body="tip", direction="in", is_tip=True,
                                  created_at=datetime.utcnow() - timedelta(minutes=5)))
            if head is not None:
                (await s.get(Chat, (aid, fid))).last_message_id = head
            await s.commit()

    asyncio.run(go())


def _tipped_after(aid: str, seconds: float) -> int:
    chat_tabs._memo.clear()
    real = chat_tabs.time
    chat_tabs.time = SimpleNamespace(monotonic=lambda: time.monotonic() + seconds)
    try:
        return asyncio.run(chat_tabs.counts(aid))[1]["who_tipped"]
    finally:
        chat_tabs.time = real


def _tip_scans(run) -> int:
    sqls: list[str] = []

    def grab(_c, _cur, stmt, _params, _ctx, _many):
        if "is_tip IS 1" in stmt and "EXISTS" in stmt:
            sqls.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", grab)
    try:
        run()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", grab)
    return len(sqls)


def _late_tip_is_counted(aid: str, head: int, tip: int, *, moved_to: int | None = None, seconds: float = chat_tabs._NO_TIP_RECHECK_S + 1) -> None:
    _with_chat(aid, 7, head)
    assert _tipped_after(aid, 0) == 0
    _tip_row(aid, 7, tip, moved_to)
    got = _tipped_after(aid, seconds)
    assert got == 1, f"{aid}: who_tipped={got} after the tip was stored"


def case_a_no_tip_answer_is_reused_until_the_recheck():
    _with_chat("tabs_reuse", 7, 1000)
    assert _tipped_after("tabs_reuse", 0) == 0
    asked = _tip_scans(lambda: _tipped_after("tabs_reuse", chat_tabs._NO_TIP_RECHECK_S - 1))
    assert asked == 0, f"{asked} tip scans for an unchanged chat"
    asked = _tip_scans(lambda: _tipped_after("tabs_reuse", chat_tabs._NO_TIP_RECHECK_S + 1))
    assert asked == 1, asked


def case_a_tip_scraped_in_below_the_head_is_seen():
    _late_tip_is_counted("tabs_older", 1000, 900)


def case_a_tip_flag_set_on_the_head_message_is_seen():
    _late_tip_is_counted("tabs_flip", 1000, 1000)


def case_a_tip_after_a_mass_placeholder_head_is_seen_at_once():
    _late_tip_is_counted("tabs_mass", 5_000_000_000_000_001, 1001, moved_to=1001, seconds=0)


def case_a_ledger_tip_that_leaves_the_head_alone_is_seen():
    _late_tip_is_counted("tabs_ledger", 1000, 6_000_000_000_000_001)


def case_a_full_memo_drops_no_tipper():
    _with_chat("tabs_full", 7, 1000)
    _tip_row("tabs_full", 7, 900)
    assert _tipped_after("tabs_full", 0) == 1

    async def another():
        async with get_session() as s:
            s.add(Fan(account_id="tabs_full", fan_id=8, of_display_name="N", of_username="n"))
            s.add(Chat(account_id="tabs_full", fan_id=8, last_message_id=5, last_message_at=datetime.utcnow(),
                       unread_count=1))
            await s.commit()

    asyncio.run(another())
    badge_reads._sets["tabs_full"] = decide.replace_set(None, [_row(7), _row(8)], 1000, True)
    real, chat_tabs._SEEN_MAX = chat_tabs._SEEN_MAX, 1
    try:
        got = _tipped_after("tabs_full", 0)
    finally:
        chat_tabs._SEEN_MAX = real
    assert got == 1, got


def case_an_old_tipper_listed_before_its_chat_row_exists_is_flagged_on_the_next_read():
    late = 31
    _hold(UNREAD)
    _note([_row(late, unreadMessagesCount=0)], "who_tipped")

    async def add_chat():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=late, of_display_name="L", of_username="l"))
            s.add(Chat(account_id=A, fan_id=late, last_message_id=5, last_message_at=datetime.utcnow(), unread_count=0))
            await s.commit()

    asyncio.run(add_chat())
    _note([_row(late, unreadMessagesCount=0)], "who_tipped")
    assert _flags(late) == (False, True), f"flags={_flags(late)} after the row exists and the list was read again"


def case_a_count_error_keeps_the_other_counts():
    real = chat_tabs.counts

    async def boom(_aid):
        raise RuntimeError("db")
    chat_tabs.counts = boom
    try:
        got = asyncio.run(chat_tabs.with_tabs({A: {"unread": 3, "owe_reply": 1}}))
    finally:
        chat_tabs.counts = real
    assert got == {A: {"unread": 3, "owe_reply": 1}}, got


def case_cold_tip_scan_batches_instead_of_n_plus_one():
    b = "tabs_batch"
    now = datetime.utcnow()
    fids = list(range(1001, 1031))
    tipped_fids = set(fids[:10])

    async def seed_b():
        async with get_session() as s:
            s.add(Account(id=b, nickname="Batch"))
            for i, fid in enumerate(fids):
                at = now - timedelta(minutes=i + 1)
                s.add(Fan(account_id=b, fan_id=fid, of_display_name=f"B{fid}", of_username=f"b{fid}"))
                s.add(Message(account_id=b, fan_id=fid, message_id=fid * 10, body="hi", created_at=at, direction="in"))
                if fid in tipped_fids:
                    s.add(Message(account_id=b, fan_id=fid, message_id=fid * 10 - 1, body="tip", direction="in",
                                  is_tip=True, created_at=at - timedelta(minutes=1)))
                s.add(Chat(account_id=b, fan_id=fid, last_message_id=fid * 10, last_message_at=at,
                           last_message_preview="hi", unread_count=1))
            await s.commit()

    asyncio.run(seed_b())
    split_inbox.remember(b, {"group_count": 1, "assignments": {}, "chatter_groups": {}})
    badge_reads._sets[b] = decide.replace_set(None, [_row(fid) for fid in fids], 1000, True)
    chat_tabs._memo.clear()
    for fid in fids:
        chat_tabs._tip_scan.pop((b, fid), None)

    sqls: list[str] = []

    def grab(_c, _cur, stmt, _params, _ctx, _many):
        if "messages" in stmt:
            sqls.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", grab)
    try:
        got = asyncio.run(chat_tabs.counts(b))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", grab)

    assert got == {1: {"priority": 30, "who_tipped": 10, "pinned": 0, "unread_tips": 0}}, got
    assert len(sqls) <= 2, f"expected batched tip scan (<=2 messages queries), got {len(sqls)}"

    async def late_tip():
        fid = fids[-1]
        async with get_session() as s:
            s.add(Message(account_id=b, fan_id=fid, message_id=fid * 10 + 1, body="tip", direction="in",
                          is_tip=True, created_at=datetime.utcnow()))
            (await s.get(Chat, (b, fid))).last_message_id = fid * 10 + 1
            await s.commit()

    asyncio.run(late_tip())
    chat_tabs._memo.clear()
    after = asyncio.run(chat_tabs.counts(b))[1]["who_tipped"]
    assert after == 11, after


S = "tabs_short"


def _seed_short() -> None:
    async def go():
        async with get_session() as s:
            s.add(Account(id=S, nickname="Short"))
            for fid in (90, 91):
                s.add(Fan(account_id=S, fan_id=fid, of_display_name=f"F{fid}", of_username=f"f{fid}"))
                s.add(Chat(account_id=S, fan_id=fid, unread_count=1))
            await s.commit()
        await set_of_restricted_skip(S, 90, True)

    asyncio.run(go())
    split_inbox.remember(S, {"group_count": 1, "assignments": {}, "chatter_groups": {}})


_seed_short()
MUTED = {"isMutedNotifications": True}


def _short(rows: list[dict], of_total: int | None, *, window: bool = False, has_more: bool = True,
           read: int | None = None, answer: dict | None = None) -> bool:
    for held in (badge_reads._sets, unread_total._held, unread_total._r, unread_total._shown, chat_tabs._memo):
        held.pop(S, None)
    now = int(time.time() * 1000)
    if window:
        asyncio.run(relay_cache.get_or_fetch("list_chats", S, WINDOW_KEY, ttl_seconds=600,
                                             fetcher=lambda: {"list": rows, "hasMore": has_more}))
    else:
        badge_reads._sets[S] = decide.replace_set(None, rows, now, True)
    badge_reads.rescore(S, rows, frozenset({90}), now)
    if of_total is not None:
        unread_total.observe_poll(S, of_total, now)
    if read is not None:
        badge_reads.on_read_flip(S, read, 0, now + 1)
    restore = _of_calls_banned()
    try:
        got = asyncio.run(chat_tabs.with_tabs({S: answer or {"unread": 3, "owe_reply": 1}}))[S]
    finally:
        restore()
        relay_cache.invalidate("list_chats", S)
    assert "tabs" in got and got.get("tabs_short") in (None, True), got
    return "tabs_short" in got


def case_tabs_are_short_only_when_the_held_rows_miss_unread_chats():
    plain = [_row(f) for f in range(101, 126)]
    some_muted = [_row(f, **MUTED) for f in range(101, 106)] + plain[5:]
    restricted = [_row(90), *plain[1:]]
    for name, want, rows, total, kw in (
        ("window of 25, OF counts 57", True, plain, 57, {"window": True}),
        ("window of 25, OF counts 25", False, plain, 25, {"window": True}),
        ("window, OF's number unknown, an unread chat below it", True, plain, None, {"window": True}),
        ("window, OF's number unknown, only the restricted chat below it", False, [_row(91), *plain[1:]], None, {"window": True}),
        ("window is the whole inbox", False, plain, 57, {"window": True, "has_more": False}),
        ("window, 5 muted, OF leaves them out", False, some_muted, 20, {"window": True}),
        ("window, 1 restricted, OF counts it", False, restricted, 25, {"window": True}),
        ("window, the gap is the restricted chat below it", False, plain, 26, {"window": True}),
        ("set of 20, OF counts 57", True, plain[:20], 57, {}),
        ("set of 20, OF counts 20", False, plain[:20], 20, {}),
        ("set of 20, OF's number unknown, an unread chat not in it", True, plain[:20], None, {}),
        ("set of 20, OF's number unknown, nothing else unread", False, [_row(91), *plain[1:20]], None, {}),
        ("set of 12, OF's number unknown", False, plain[:12], None, {}),
        ("set of 20, 5 muted", False, some_muted[:20], 15, {}),
        ("set of 20, 5 muted, more below", True, some_muted[:20], 50, {}),
        ("set of 20, the gap is the restricted chat below it", False, plain[:20], 21, {}),
        ("set of 20, one read since", True, plain[:20], 56, {"read": 101}),
        ("set of 12 was never cut", False, plain[:12], 57, {}),
    ):
        got = _short(rows, total, **kw)
        assert got is want, f"{name}: short={got}"


def case_a_failed_short_check_keeps_the_tab_counts():
    real = chat_tabs._short

    async def boom(_aid):
        raise RuntimeError("db")
    chat_tabs._short = boom
    try:
        assert not _short([_row(f) for f in range(101, 121)], 57)
    finally:
        chat_tabs._short = real


def case_the_short_flag_follows_the_number_inside_the_memo_time_and_changes_the_etag():
    rows = [_row(f) for f in range(101, 121)]
    assert not _short(rows, 20)
    before = asyncio.run(chat_tabs.with_tabs({S: {"unread": 20}}))
    assert S in chat_tabs._memo and "tabs_short" not in before[S], before
    unread_total.observe_poll(S, 57, int(time.time() * 1000) + 5)
    after = asyncio.run(chat_tabs.with_tabs({S: {"unread": 20}}))
    assert after[S].pop("tabs_short") is True and after == before, after
    assert aa._roster_etag({"counts": before}) != aa._roster_etag({"counts": {S: {**after[S], "tabs_short": True}}})


def case_a_bound_chatter_gets_the_short_flag_without_the_whole_number():
    split_inbox.remember(S, {"group_count": 2, "assignments": {}, "chatter_groups": {}})
    try:
        assert _short([_row(f) for f in range(101, 121)], 57, answer={"unread": 2, "groups": {"2": {"unread": 2}}})
        got = asyncio.run(chat_tabs.with_tabs({S: {"unread": 2, "groups": {"2": {"unread": 2}}}}))[S]
    finally:
        split_inbox.remember(S, {"group_count": 1, "assignments": {}, "chatter_groups": {}})
    assert set(got) == {"unread", "groups", "tabs", "tabs_short"} and set(got["groups"]) == {"2"}, got
    assert set(got["groups"]["2"]) == {"unread", "tabs"} and "57" not in repr(got), got


def case_another_platform_is_short_when_its_window_has_more():
    rows = [_row(f) for f in range(101, 111)]
    real, unread_total._lacks = unread_total._lacks, lambda _aid: True
    try:
        assert _short(rows, None, window=True)
        assert not _short([_row(91), *rows], None, window=True)
        assert not _short(rows, None, window=True, has_more=False)
    finally:
        unread_total._lacks = real


_harness.run()
