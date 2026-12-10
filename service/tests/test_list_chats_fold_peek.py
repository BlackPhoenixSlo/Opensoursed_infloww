#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds a temp DB)

_harness.bootstrap()

from types import SimpleNamespace  # noqa: E402

import server  # noqa: E402
import accounts_admin_api  # noqa: E402
import client_pool  # noqa: E402
import relay_cache  # noqa: E402
import unread_total  # noqa: E402
from unread_total_decide import WINDOW  # noqa: E402

_AID = "acct-fold-peek"
_KW = dict(limit=WINDOW, offset=0, order="recent", filter=None, list_id=None, query=None, search=None, refresh=False)


async def _fold_user(pooled) -> tuple[list[str], int]:
    folds: list[str] = []
    gets = 0

    def _get_client(*_a):
        nonlocal gets
        gets += 1
        return SimpleNamespace(user_id="from-get")

    async def _fold(aid, me):
        folds.append(me)

    orig = (server._resolve_account_id, server._get_client, server._assemble_chats_page,
            client_pool.peek, accounts_admin_api.fold_held_roster_window, unread_total.ENABLED)
    server._resolve_account_id = lambda _req: _AID
    server._get_client = _get_client
    server._assemble_chats_page = lambda _client, **_kw: {"list": [], "hasMore": False}
    client_pool.peek = lambda aid: pooled if aid == _AID else None
    accounts_admin_api.fold_held_roster_window = _fold
    unread_total.ENABLED = True
    relay_cache.invalidate("list_chats", _AID)
    try:
        await server.list_chats(**_KW)
    finally:
        (server._resolve_account_id, server._get_client, server._assemble_chats_page,
         client_pool.peek, accounts_admin_api.fold_held_roster_window, unread_total.ENABLED) = orig
        relay_cache.invalidate("list_chats", _AID)
    return folds, gets


async def case_fold_reads_user_id_from_the_pooled_client():
    folds, gets = await _fold_user(SimpleNamespace(user_id="from-pool"))
    assert (folds, gets) == (["from-pool"], 1), (folds, gets)


async def case_fold_falls_back_to_get_client_when_not_pooled():
    folds, gets = await _fold_user(None)
    assert (folds, gets) == (["from-get"], 2), (folds, gets)


_harness.run()
