#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi import Response  # noqa: E402
from sqlalchemy import event  # noqa: E402

import server  # noqa: E402, F401
import accounts as account_registry  # noqa: E402
import accounts_admin_api  # noqa: E402
import auth  # noqa: E402
import read_cache  # noqa: E402
import relay_cache  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402
from automations._skiplist import OF_RESTRICTED_REASON  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, SkipList  # noqa: E402

AIDS = [f"ndb_rst_{i}" for i in range(1, 16)]


def _seed() -> None:
    async def go():
        async with get_session() as s:
            for i, aid in enumerate(AIDS, start=1):
                s.add(Account(id=aid, nickname=f"R{i}"))
                if i % 3 == 0:
                    s.add(SkipList(account_id=aid, fan_id=5000 + i, reason=OF_RESTRICTED_REASON))
            await s.commit()

    asyncio.run(go())
    for aid in AIDS:
        account_registry.upsert_account(aid, nickname=aid)


_seed()


def case_roster_counts_batches_skip_list_lookup():
    read_cache.invalidate_all()
    for i, aid in enumerate(AIDS, start=1):
        relay_cache.put(
            "list_chats", aid, WINDOW_KEY,
            {
                "list": [
                    {
                        "withUser": {"id": 5000 + i},
                        "hasUnread": True,
                        "unreadMessagesCount": 1,
                        "lastMessage": {"id": 900 + i, "fromUser": {"id": 5000 + i}},
                    },
                    {
                        "withUser": {"id": 6000 + i},
                        "hasUnread": True,
                        "unreadMessagesCount": 1,
                        "lastMessage": {"id": 950 + i, "fromUser": {"id": 6000 + i}},
                    },
                ],
                "fetched_at": 1_700_000_000_000,
            },
            300.0,
        )

    orig_load_client = accounts_admin_api._load_client
    accounts_admin_api._load_client = lambda aid: SimpleNamespace(user_id=aid)

    skip_sql: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if "FROM skip_list" in stmt and "FROM chats" not in stmt:
            skip_sql.append(stmt)

    tok = auth._request_user.set(auth.AuthedUser("u-rst", "rst", frozenset(AIDS)))
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res = asyncio.run(accounts_admin_api.admin_accounts_roster_counts(Response()))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        auth._request_user.reset(tok)
        accounts_admin_api._load_client = orig_load_client

    assert len(res["counts"]) == len(AIDS), res
    assert res["counts"][AIDS[2]]["unread"] == 1, "restricted fan 5003 must still be excluded from unread count"
    assert res["counts"][AIDS[0]]["unread"] == 2, "unrestricted fans must both count"
    assert len(skip_sql) == 1, f"expected 1 batched skip_list query for {len(AIDS)} accounts, got {len(skip_sql)}"


def case_fold_restored_windows_skips_creator_filled_mid_run():
    read_cache.invalidate_all()
    a1, a2 = AIDS[0], AIDS[1]
    accounts_admin_api._amber_ctx.pop(a1, None)
    accounts_admin_api._amber_ctx.pop(a2, None)
    for aid in (a1, a2):
        relay_cache.put(
            "list_chats", aid, WINDOW_KEY,
            {"list": [], "fetched_at": 1_700_000_000_000},
            300.0,
        )
    folded: list[str] = []
    live_sentinel = ("live-me", frozenset({999}))
    orig_list = account_registry.list_accounts
    orig_fold = accounts_admin_api.fold_held_roster_window

    async def _fake_fold(aid: str, me: str, restored: bool = False):
        folded.append(aid)
        if aid == a1:
            accounts_admin_api._amber_ctx[a2] = live_sentinel
        return {"unread": 0, "owe_reply": 0}

    account_registry.list_accounts = lambda: [{"id": a1}, {"id": a2}]
    accounts_admin_api.fold_held_roster_window = _fake_fold
    try:
        n = asyncio.run(accounts_admin_api.fold_restored_windows())
    finally:
        account_registry.list_accounts = orig_list
        accounts_admin_api.fold_held_roster_window = orig_fold
        accounts_admin_api._amber_ctx.pop(a1, None)
        accounts_admin_api._amber_ctx.pop(a2, None)

    assert n == 1, f"expected only 1 restored fold when 2nd Creator filled mid-run, got {n}"
    assert folded == [a1], f"2nd Creator should not be folded after live _amber_ctx update: {folded}"


_harness.run(
    case_roster_counts_batches_skip_list_lookup,
    case_fold_restored_windows_skips_creator_filled_mid_run,
)
