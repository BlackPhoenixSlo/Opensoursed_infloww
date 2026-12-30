#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, event  # noqa: E402

import messages  # noqa: E402
import thread_heads  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Message  # noqa: E402

AID, OTHER = "acct-heads", "acct-heads-other"
T0 = datetime.utcnow() - timedelta(days=1)
TIP_BASE, MASS_BASE = 6_000_000_000_000_000, 5_000_000_000_000_000


async def _reset(*msgs):
    async with get_session() as s:
        for aid in (AID, OTHER):
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid))
        await s.execute(delete(Message).where(Message.account_id.in_((AID, OTHER))))
        for m in msgs:
            s.add(m)
        await s.commit()


def _msg(fan, mid, minutes, *, aid=AID, at=None, **kw):
    return Message(account_id=aid, fan_id=fan, message_id=mid, direction=kw.pop("direction", "in"),
                   body=kw.pop("body", f"m{mid}"), created_at=at or T0 + timedelta(minutes=minutes), **kw)


def _row(fan, unread=1, minute=0, **wu):
    return {"withUser": {"id": fan, **wu}, "unreadMessagesCount": unread,
            "lastMessage": {"createdAt": f"2026-12-10T10:{minute:02d}:00+00:00"}}


class _Statements:
    def __enter__(self):
        self.n = 0
        self.sqls: list[str] = []
        event.listen(engine.sync_engine, "before_cursor_execute", self._count)
        return self

    def _count(self, _conn, _cursor, statement, *_a):
        self.n += 1
        self.sqls.append(statement)

    def __exit__(self, *_a):
        event.remove(engine.sync_engine, "before_cursor_execute", self._count)


def case_top_unread_ranks_by_last_message_and_caps():
    rows = [_row(1, minute=5), _row(2, unread=0, minute=59), _row(3, minute=40), _row(4, minute=50, badgeExcluded=True),
            _row("x", minute=58), {"withUser": {"id": 5}, "hasUnread": True, "lastMessage": {"createdAt": ""}},
            _row(3, minute=40)]
    assert thread_heads.top_unread((AID, r) for r in rows) == [(AID, 3), (AID, 1), (AID, 5)]
    many = [_row(100 + i, minute=i) for i in range(30)]
    got = thread_heads.top_unread((AID, r) for r in many)
    assert len(got) == thread_heads.HEAD_CHATS == 15 and got[0] == (AID, 129) and got[-1] == (AID, 115), got


async def case_load_is_one_query_newest_first_capped_per_chat():
    await _reset(
        *(_msg(7, 100 + i, i) for i in range(6)),
        _msg(7, 99, 10, is_unsent=True),
        _msg(7, TIP_BASE + 1, -60, is_tip=True, price_cents=500),
        _msg(7, MASS_BASE + 1, 20),
        _msg(8, 200, 1, direction="out", sender_name="Me", media_count=2, price_cents=1500, is_paid=True),
        _msg(8, TIP_BASE + 2, 3, is_tip=True, price_cents=700),
        _msg(8, MASS_BASE + 2, 0, at=datetime.utcnow() - timedelta(minutes=5)),
        _msg(7, 300, 50, aid=OTHER),
        _msg(10, 7_700_000_000_000_000_001, 0),
    )
    with _Statements() as st:
        got = await thread_heads.load([(AID, 7), (AID, 8), (AID, 9), (AID, 10)])
    assert st.n == 1, f"{st.n} statements, want one batched read"
    assert [m["message_id"] for m in got[(AID, 7)]] == [105, 104, 103, 102], got[(AID, 7)]
    assert [m["message_id"] for m in got[(AID, 8)]] == [MASS_BASE + 2, TIP_BASE + 2, 200], got[(AID, 8)]
    assert (AID, 9) not in got
    out = got[(AID, 8)][2]
    assert out == {"message_id": 200, "direction": "out", "sender_name": "Me", "body": "m200", "media_count": 2,
                   "price_cents": 1500, "is_tip": False, "is_paid": True,
                   "created_at": (T0 + timedelta(minutes=1)).isoformat()}, out
    assert got[(AID, 10)][0]["message_id"] == "7700000000000000001", "ids past 2^53 go out as text"
    assert await thread_heads.load([]) == {}


async def case_with_heads_adds_top_unread_heads_on_a_copy():
    await _reset(*(_msg(fan, fan * 10 + i, i) for fan in range(1, 20) for i in range(5)))
    page = {"list": [_row(f, unread=int(f != 2), minute=f) for f in range(1, 20)], "hasMore": True}
    out = await thread_heads.with_heads(AID, page, wait_s=30)
    assert "threadHeads" not in page and out["list"] is page["list"] and out["hasMore"] is True
    fans = [h["fan_id"] for h in out["threadHeads"]]
    assert fans == list(range(19, 4, -1)), fans
    assert all(len(h["messages"]) == thread_heads.HEAD_MESSAGES for h in out["threadHeads"])
    assert out["threadHeads"][0]["messages"][0]["message_id"] == 194
    size = len(json.dumps(out["threadHeads"]))
    assert size < 15 * 4 * 300, size


async def case_nothing_unread_or_nothing_stored_returns_the_page_itself():
    await _reset()
    page = {"list": [_row(1, unread=0)], "hasMore": False}
    assert await thread_heads.with_heads(AID, page) is page
    unread = {"list": [_row(1)], "hasMore": False}
    assert await thread_heads.with_heads(AID, unread) is unread
    assert await thread_heads.with_heads(AID, {}) == {}


async def case_a_failed_read_leaves_the_page_alone():
    page = {"list": [_row(1)], "hasMore": False}
    real = thread_heads.load

    async def boom(*_a, **_k):
        raise RuntimeError("db gone")
    thread_heads.load = boom
    try:
        assert await thread_heads.with_heads(AID, page) is page
        answers = [{"accountId": AID, "read": "chats", "body": page}]
        await thread_heads.screen_heads(answers, fetch=boom)
        assert answers[0]["body"] is page
    finally:
        thread_heads.load = real


async def case_screen_heads_pick_the_top_unread_across_creators():
    await _reset(*(_msg(f, f * 10, 0) for f in range(1, 21)),
                 *(_msg(f, f * 10, 0, aid=OTHER) for f in range(21, 26)))
    a_body = {"list": [_row(f, minute=f) for f in range(1, 21)], "hasMore": False}
    o_body = {"list": [_row(f, minute=f + 30) for f in range(21, 26)], "hasMore": False}
    answers = [{"accountId": None, "read": "accounts", "body": {"accounts": []}},
               {"accountId": AID, "read": "chats", "body": a_body, "etag": 'W/"pre-heads"'},
               {"accountId": OTHER, "read": "chats", "body": o_body},
               {"accountId": AID, "read": "splitInbox", "body": {}},
               {"accountId": OTHER, "read": "chats", "status": 504, "detail": {}}]
    with _Statements() as st:
        await thread_heads.screen_heads(answers)
    assert st.n == 1, st.n
    assert [h["fan_id"] for h in answers[2]["body"]["threadHeads"]] == [25, 24, 23, 22, 21]
    assert [h["fan_id"] for h in answers[1]["body"]["threadHeads"]] == list(range(20, 10, -1))
    assert "threadHeads" not in a_body and answers[1]["body"]["list"] is a_body["list"]
    assert "body" not in answers[4] and answers[3]["body"] == {}
    assert "etag" not in answers[1], answers[1].keys()


async def case_heads_hide_what_the_seed_route_hides_and_match_its_rows():
    await _reset(
        _msg(7, 100, 0, direction="out", sender_name="Me", media_count=1, price_cents=900, is_paid=False),
        _msg(7, 101, 1, is_unsent=True),
        _msg(7, MASS_BASE + 1, 2),
        _msg(7, TIP_BASE + 1, 3, is_tip=True, price_cents=500),
    )
    heads = (await thread_heads.load([(AID, 7)], per_chat=10))[(AID, 7)]
    os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
    try:
        seed = (await messages.list_messages(AID, 7, limit=50, before_id=None))["messages"]
    finally:
        os.environ.pop("ALLOW_ANONYMOUS_ADMIN")
    assert {m["message_id"] for m in heads} == {m["message_id"] for m in seed} == {100, TIP_BASE + 1}
    by_id = {m["message_id"]: m for m in seed}
    assert all(h == {k: by_id[h["message_id"]][k] for k in h} for h in heads), (heads, seed)


async def case_load_selects_only_head_columns_and_isolates_cache_copies():
    await _reset(_msg(11, 501, 0, body="hello"))
    with _Statements() as st:
        first = await thread_heads.load([(AID, 11)])
    assert st.n == 1, st.n
    sql = st.sqls[0]
    for unused in ("media_ids", "unsent_reason", "purchased_at", "sent_by_employee_id"):
        assert unused not in sql, f"thread_heads selected unused column {unused}: {sql[:200]}"
    first[(AID, 11)][0]["body"] = "mutated"
    second = await thread_heads.load([(AID, 11)])
    assert second[(AID, 11)][0]["body"] == "hello", second


_harness.run()
