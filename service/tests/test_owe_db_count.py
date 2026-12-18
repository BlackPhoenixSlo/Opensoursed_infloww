#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
from datetime import datetime, timedelta

import server  # noqa: F401
import accounts_admin_api as aa
import owed_chats
import relay_cache
import split_inbox
import unread_total
from automations._skiplist import OF_RESTRICTED_REASON
from db.engine import get_session
from db.models import Account, Chat, Fan, Message, SkipList
from unread_total_decide import WINDOW_KEY

A = "owe_db_a"
ME = 999
OWED = list(range(1, 31))
REPLIED_LATE = 31
MUTED = 32
RESTRICTED = 33
UNREAD = 34


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=A, nickname="Owe DB"))
            for i, fid in enumerate(OWED + [REPLIED_LATE, MUTED, RESTRICTED, UNREAD]):
                at = now - timedelta(minutes=i + 1)
                s.add(Fan(account_id=A, fan_id=fid, of_display_name=f"F{fid}", of_username=f"f{fid}",
                          is_muted=fid == MUTED))
                s.add(Message(account_id=A, fan_id=fid, message_id=fid * 10, direction="in",
                              body="hi", created_at=at))
                s.add(Chat(account_id=A, fan_id=fid, last_message_id=fid * 10, last_message_at=at,
                           last_message_preview="hi", unread_count=1 if fid == UNREAD else 0))
                if fid == RESTRICTED:
                    s.add(SkipList(account_id=A, fan_id=fid, reason=OF_RESTRICTED_REASON))
            s.add(Message(account_id=A, fan_id=REPLIED_LATE, message_id=REPLIED_LATE * 10 + 5,
                          direction="out", body="from the OF app", created_at=now))
            await s.commit()

    asyncio.run(go())


_seed()


def _hold_window(rows: list[dict]) -> None:
    relay_cache.invalidate("list_chats", A)
    asyncio.run(relay_cache.get_or_fetch("list_chats", A, WINDOW_KEY, ttl_seconds=600,
                                         fetcher=lambda: {"list": rows, "hasMore": True}))


def _row(fid: int, unread: int = 0, sender: int | None = None) -> dict:
    return {"withUser": {"id": fid}, "unreadMessagesCount": unread,
            "lastMessage": {"fromUser": {"id": sender if sender is not None else fid}}}


def case_owe_count_is_the_full_db_count_past_the_window():
    n, by_group = asyncio.run(owed_chats.owed_counts(A))
    assert (n, by_group) == (len(OWED), {}), (n, by_group)


def case_fold_publishes_db_owe_not_the_window():
    split_inbox._configs.pop(A, None)
    aa._owed_memo.pop(A, None)
    _hold_window([_row(f, sender=ME) for f in OWED[:25]])
    real = unread_total.ENABLED
    unread_total.ENABLED = True
    try:
        out = asyncio.run(aa.fold_held_roster_window(A, str(ME)))
        amber = unread_total._amber.get(A)
    finally:
        unread_total.ENABLED = real
        relay_cache.invalidate("list_chats", A)
    assert out["owe_reply"] == len(OWED), out
    assert amber is not None and amber[0] == len(OWED), amber


def case_groups_split_the_db_owe_count():
    cfg = split_inbox.clean({"group_count": 2, "assignments": {"2": 2}, "chatter_groups": {}})
    n, by_group = asyncio.run(owed_chats.owed_counts(A, cfg))
    two = [f for f in OWED if f % 2 == 1 or f == 2]
    assert by_group == {1: len(OWED) - len(two), 2: len(two)}, by_group
    assert n == len(OWED)


def case_group_counts_give_every_inbox_to_the_owner_and_one_to_a_bound_chatter():
    split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {"c_bound": 2}})
    aa._owed_memo.pop(A, None)
    aa._amber_ctx[A] = (str(ME), frozenset())
    _hold_window([_row(2, unread=1), _row(3, unread=1), _row(5, unread=2), _row(4, sender=ME)])
    real_actor = split_inbox.acting_chatter_id
    try:
        split_inbox.acting_chatter_id = lambda: None
        owner = asyncio.run(aa._group_counts({A: {"unread": 3, "owe_reply": 30, "as_of": 1}}))[A]
        split_inbox.acting_chatter_id = lambda: "c_bound"
        bound = asyncio.run(aa._group_counts({A: {"unread": 3, "owe_reply": 30, "as_of": 1}}))[A]
    finally:
        split_inbox.acting_chatter_id = real_actor
        split_inbox._configs.pop(A, None)
        aa._amber_ctx.pop(A, None)
        relay_cache.invalidate("list_chats", A)
    even = sum(1 for f in OWED if f % 2 == 0)
    assert owner["unread"] == 3 and owner["owe_reply"] == 30, owner
    assert owner["groups"] == {"1": {"unread": 1, "owe_reply": even},
                               "2": {"unread": 2, "owe_reply": len(OWED) - even}}, owner["groups"]
    assert bound["unread"] == 2 and bound["owe_reply"] == len(OWED) - even, bound
    assert set(bound["groups"]) == {"2"}, bound


def case_a_picked_inbox_skips_muted_unread_and_keeps_owe_on_a_db_error():
    split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {}})
    aa._owed_memo.pop(A, None)
    aa._amber_ctx[A] = (str(ME), frozenset())
    _hold_window([_row(3, unread=1), {**_row(5, unread=1), "isMutedNotifications": True}])
    real_actor, real_owed = split_inbox.acting_chatter_id, owed_chats.owed_counts
    try:
        split_inbox.acting_chatter_id = lambda: None
        first = asyncio.run(aa._group_counts({A: {"unread": 1, "owe_reply": 0, "as_of": 1}}))[A]["groups"]
        aa._owed_memo.pop(A, None)

        async def broken(*_a, **_k):
            raise RuntimeError("db down")
        owed_chats.owed_counts = broken
        second = asyncio.run(aa._group_counts({A: {"unread": 1, "owe_reply": 0, "as_of": 1}}))[A]["groups"]
        aa._owed_good.pop(A, None)
        never = asyncio.run(aa._group_counts({A: {"unread": 1, "owe_reply": 0, "as_of": 1}}))[A]["groups"]
    finally:
        split_inbox.acting_chatter_id, owed_chats.owed_counts = real_actor, real_owed
        split_inbox._configs.pop(A, None)
        aa._amber_ctx.pop(A, None)
        aa._owed_good.pop(A, None)
        relay_cache.invalidate("list_chats", A)
    assert first["2"]["unread"] == 1, first
    assert second == first, (first, second)
    assert {g: v["owe_reply"] for g, v in never.items()} == {"1": None, "2": None}, never


def case_a_mute_made_on_of_reaches_the_db_count():
    import messages
    at = datetime.utcnow().isoformat() + "Z"

    def row(muted: bool) -> dict:
        return {"withUser": {"id": 1}, "isMutedNotifications": muted, "unreadMessagesCount": 0,
                "lastMessage": {"id": 10, "fromUser": {"id": 1}, "text": "hi", "createdAt": at}}

    asyncio.run(messages.reconcile_chats_from_of(A, [row(True)]))
    muted, _ = asyncio.run(owed_chats.owed_counts(A))
    asyncio.run(messages.reconcile_chats_from_of(A, [row(False)]))
    back, _ = asyncio.run(owed_chats.owed_counts(A))
    assert (muted, back) == (len(OWED) - 1, len(OWED)), (muted, back)


def case_a_count_begun_before_a_refresh_is_not_kept():
    split_inbox._configs.pop(A, None)
    aa._owed_memo.pop(A, None)
    real = owed_chats.owed_counts
    seen: list[int] = []

    async def go():
        gate = asyncio.Event()

        async def slow(aid, split=None):
            seen.append(1)
            await gate.wait()
            return 7, {}

        owed_chats.owed_counts = slow
        first = asyncio.ensure_future(aa.owed_counts(A))
        while not seen:
            await asyncio.sleep(0)
        aa.amber_refresh(A)
        gate.set()
        await first
        owed_chats.owed_counts = real
        return await aa.owed_counts(A)

    try:
        n, _ = asyncio.run(go())
    finally:
        owed_chats.owed_counts = real
        aa._owed_memo.pop(A, None)
    assert (seen, n) == ([1], len(OWED)), (seen, n)


def case_an_unsent_later_reply_does_not_clear_the_fan():
    B, fid = "owe_db_b", 1
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Account(id=B, nickname="Owe DB B"))
            s.add(Fan(account_id=B, fan_id=fid, of_display_name="F", of_username="f"))
            s.add(Message(account_id=B, fan_id=fid, message_id=10, direction="in", body="hi",
                          created_at=now - timedelta(minutes=1)))
            s.add(Chat(account_id=B, fan_id=fid, last_message_id=10, last_message_at=now - timedelta(minutes=1),
                       last_message_preview="hi", unread_count=0))
            s.add(Message(account_id=B, fan_id=fid, message_id=15, direction="out", body="oops",
                          created_at=now, is_unsent=True))
            await s.commit()
        return await owed_chats.owed_counts(B)

    n, _ = asyncio.run(go())
    assert n == 1, n


_harness.run()
