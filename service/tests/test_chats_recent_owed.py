#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import sqlite3
from datetime import datetime, timedelta

from sqlalchemy import event

import auth
import chatters
import relay_coalesce
import server
import split_inbox
from automations._skiplist import OF_RESTRICTED_REASON
from db.engine import engine, get_session
from db.models import Account, Chat, Fan, Message, SkipList

A, B = "ow_a", "ow_b"
INDEX = "ix_chats_account_last_msg"

OWED_A = [1, 2, 12]
OWED_B = [101, 102]
EXCLUDED_A = {3: "unread", 4: "head out", 5: "unsent", 6: "tip", 7: "muted", 8: "hidden",
              9: ">7 days", 10: "restricted", 11: "head missing", 13: "gone"}


def _seed() -> None:
    now = datetime.utcnow()

    spec = {
        (A, 1): dict(mins=5),
        (A, 2): dict(mins=10),
        (A, 12): dict(mins=15, fan_row=False),
        (A, 3): dict(mins=1, unread=1),
        (A, 4): dict(mins=2, direction="out"),
        (A, 5): dict(mins=3, unsent=True),
        (A, 6): dict(mins=4, tip=True),
        (A, 7): dict(mins=6, muted=True),
        (A, 8): dict(mins=7, hidden=True),
        (A, 9): dict(mins=8 * 24 * 60),
        (A, 10): dict(mins=9, restricted=True),
        (A, 11): dict(mins=11, head=False),
        (A, 13): dict(mins=12, gone=True),
        (B, 101): dict(mins=7),
        (B, 102): dict(mins=3 * 24 * 60),
        (B, 103): dict(mins=1, direction="out"),
    }

    async def go():
        async with get_session() as s:
            s.add(Account(id=A, nickname="Owed A"))
            s.add(Account(id=B, nickname="Owed B"))
            for (aid, fid), o in spec.items():
                at = now - timedelta(minutes=o["mins"])
                head_id = fid * 10 + 1
                if o.get("fan_row", True):
                    s.add(Fan(account_id=aid, fan_id=fid, of_display_name=f"Fan {fid}", of_username=f"u{fid}",
                              is_muted=o.get("muted", False), of_gone_at=at if o.get("gone") else None))
                s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10, direction="in",
                              body="older", created_at=at - timedelta(minutes=1)))
                if o.get("head", True):
                    s.add(Message(account_id=aid, fan_id=fid, message_id=head_id,
                                  direction=o.get("direction", "in"), body=f"head {fid}",
                                  is_unsent=o.get("unsent", False), is_tip=o.get("tip", False), created_at=at))
                s.add(Chat(account_id=aid, fan_id=fid, last_message_id=head_id, last_message_at=at,
                           last_message_preview=f"head {fid}", unread_count=o.get("unread", 0),
                           hidden_locally=o.get("hidden", False)))
                if o.get("restricted"):
                    s.add(SkipList(account_id=aid, fan_id=fid, reason=OF_RESTRICTED_REASON))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()


_seed()


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def _call(captured: list | None = None, **kw):
    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM chats" in stmt and captured is not None:
            captured.append((stmt, params))

    tok = auth._request_user.set(auth.AuthedUser("u-ow", "ow_owner", frozenset({A, B})))
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        return asyncio.run(server.admin_chats_recent(**{"limit": 25, "account_id": None, **kw}))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        auth._request_user.reset(tok)


def _fans(res) -> list[int]:
    return [int(r["withUser"]["id"]) for r in res["list"]]


def _assert_owed_plan(captured, accounts: int) -> None:
    assert captured, "no chats query captured"
    for sql, params in captured:
        plan = _plan(sql, params)
        assert sum(1 for line in plan if INDEX in line) == accounts, plan
        assert not any(line.startswith("SCAN messages") for line in plan), plan
        msg = [line for line in plan if "messages" in line]
        assert msg and all("PRIMARY KEY" in line or "sqlite_autoindex_messages_1" in line
                       or "ix_messages_chat_seq (account_id=? AND fan_id=? AND created_at>?)" in line
                       for line in msg), plan


def case_single_account_owed_only_matching_rows_newest_first():
    captured: list = []
    res = _call(captured, account_id=A, owed=True)
    assert _fans(res) == OWED_A, (_fans(res), EXCLUDED_A)
    for r in res["list"]:
        assert r["lastMessage"]["fromUser"] == {"id": r["withUser"]["id"]}, r
        assert r["hasUnread"] is False and r["isMutedNotifications"] is False, r
    _assert_owed_plan(captured, 1)


def case_multi_account_owed_union():
    captured: list = []
    res = _call(captured, owed=True)
    assert _fans(res) == [1, 101, 2, 12, 102], _fans(res)
    assert {r["__accountId"] for r in res["list"]} == {A, B}
    _assert_owed_plan(captured, 2)
    res_lim = _call(owed=True, limit=2)
    assert _fans(res_lim) == [1, 101], _fans(res_lim)


def case_owed_false_shape_unchanged():
    res = _call(account_id=A)
    assert _fans(res)[:3] == [3, 4, 5], _fans(res)
    assert len(res["list"]) == 12, _fans(res)
    for r in res["list"]:
        assert set(r) == {"__accountId", "withUser", "lastMessage", "hasUnread", "unreadMessagesCount",
                          "isMutedNotifications"}, r
        assert set(r["lastMessage"]) == {"id", "text", "createdAt"}, r
    assert res == _call(account_id=A, owed=False)


def case_split_inbox_scope_filters_owed():
    cid = "ow_split_chatter"
    split_inbox.remember(A, {"group_count": 2, "assignments": {"1": 1, "2": 2, "12": 1},
                             "chatter_groups": {cid: 1}})
    ident = chatters.ChatterIdentity(
        id_=cid, username="ow_sp", display_name=None, color=None,
        owner_user_ids=frozenset({"u-ow"}), account_ids=frozenset({A}),
    )
    tok = chatters._request_chatter.set(ident)
    try:
        res = asyncio.run(server.admin_chats_recent(limit=25, account_id=A, owed=True))
    finally:
        chatters._request_chatter.reset(tok)
        split_inbox._configs.pop(A, None)
    assert _fans(res) == [1, 12], _fans(res)


def case_coalesce_key_separates_owed_and_ai_replies_ignores_owed():
    keys: list[tuple] = []
    orig = relay_coalesce.coalesce

    async def spy(key, fetcher):
        keys.append(key)
        return await orig(key, fetcher)

    relay_coalesce.coalesce = spy
    try:
        tok = auth._request_user.set(auth.AuthedUser("u-ow", "ow_owner", frozenset({A, B})))
        try:
            async def both():
                return await asyncio.gather(
                    server.admin_chats_recent(limit=25, account_id=A, owed=True),
                    server.admin_chats_recent(limit=25, account_id=A),
                )
            owed, plain = asyncio.run(both())
            ai_plain = asyncio.run(server.admin_chats_recent(limit=25, account_id=A, ai_replies=True))
            ai_owed = asyncio.run(server.admin_chats_recent(limit=25, account_id=A, ai_replies=True, owed=True))
        finally:
            auth._request_user.reset(tok)
    finally:
        relay_coalesce.coalesce = orig
    assert keys[0] != keys[1], keys
    assert _fans(owed) == OWED_A and len(plain["list"]) == 12, (_fans(owed), _fans(plain))
    assert keys[2] == keys[3], keys
    assert ai_plain == ai_owed


_harness.run()
