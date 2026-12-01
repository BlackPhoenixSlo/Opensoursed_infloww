#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

# Bind a throwaway DB before importing service modules (PROD-fallback guard).
_TMP_DB = Path(tempfile.gettempdir()) / f"chatterly_acctdel_{uuid.uuid4().hex}.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["SHARE_TOKEN"] = ""
os.environ.setdefault("SESSION_SECRET", "test-session-secret-do-not-use-in-prod")
os.environ.setdefault("CHATTER_SESSION_SECRET", "test-chatter-secret-do-not-use-in-prod")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password")

HERE = Path(__file__).resolve().parent
SERVICE_ROOT = HERE.parent
sys.path.insert(0, str(SERVICE_ROOT))

from db.engine import init_db  # noqa: E402

asyncio.run(init_db())

from fastapi import HTTPException  # noqa: E402

import server  # noqa: E402
import accounts_admin_api  # noqa: E402
import relay_cache  # noqa: E402
import vault_cache  # noqa: E402
import accounts as account_registry  # noqa: E402
import notifications_api  # noqa: E402
import auth  # noqa: E402
from db import account_purge  # noqa: E402

_TEST_AID = "acctDelTest"
_MISSING_AID = "not-a-real-account"


def _install_recorders(deleted: dict):
    relay_calls: list[str] = []
    vault_calls: list[str] = []

    server._stop_account_pump = lambda aid: None
    server._invalidate_client = lambda aid: None
    server._kick_db_sync = lambda reason: None

    def _get_account(aid):
        return {"id": aid, "nickname": aid} if aid == _TEST_AID else None
    account_registry.get_account = _get_account
    account_registry.delete_account = lambda aid: deleted.setdefault(aid, True)

    def _relay_inv(aid):
        relay_calls.append(aid)
        return 0
    relay_cache.invalidate_account = _relay_inv

    async def _vault_inv(aid):
        vault_calls.append(aid)
        return 0
    vault_cache.invalidate = _vault_inv

    return relay_calls, vault_calls


async def _remove_as_owner(aid: str) -> dict:
    owner = auth.AuthedUser("owner", "owner", frozenset({_TEST_AID, _MISSING_AID}))
    token = auth._request_user.set(owner)
    try:
        with patch.object(server, "_spawn_bg", side_effect=lambda coro, name: coro.close()):
            return await accounts_admin_api.admin_accounts_remove(aid)
    finally:
        auth._request_user.reset(token)
        if account_purge.pending(aid):
            await account_purge.clear_mark(aid)


async def main() -> None:
    deleted: dict = {}
    relay_calls, vault_calls = _install_recorders(deleted)

    res = await _remove_as_owner(_TEST_AID)
    assert res.get("ok") is True, f"case1: endpoint did not report ok: {res}"
    assert relay_calls == [_TEST_AID], f"case1: relay_cache.invalidate_account not called with id: {relay_calls}"
    assert vault_calls == [_TEST_AID], f"case1: vault_cache.invalidate not called with id: {vault_calls}"
    assert deleted.get(_TEST_AID) is True, "case1: account_registry.delete_account not called"

    relay_calls.clear()
    vault_calls.clear()
    raised = False
    try:
        await _remove_as_owner(_MISSING_AID)
    except HTTPException as e:
        raised = True
        assert e.status_code == 404, f"case2: wrong status {e.status_code}"
    assert raised, "case2: expected HTTPException(404) for unknown account"
    assert relay_calls == [], f"case2: relay invalidate fired for unknown account: {relay_calls}"
    assert vault_calls == [], f"case2: vault invalidate fired for unknown account: {vault_calls}"

    deleted.clear()

    def _boom(aid):
        raise RuntimeError("relay cache exploded")
    relay_cache.invalidate_account = _boom

    res = await _remove_as_owner(_TEST_AID)
    assert res.get("ok") is True, f"case3: a cache failure broke the delete: {res}"
    assert deleted.get(_TEST_AID) is True, "case3: delete_account skipped after cache failure"

    deleted.clear()
    real_drop = notifications_api.drop_pinned
    async def _drop_boom(_aid):
        raise RuntimeError("database is locked")
    notifications_api.drop_pinned = _drop_boom
    try:
        res = await _remove_as_owner(_TEST_AID)
    finally:
        notifications_api.drop_pinned = real_drop
    assert res.get("ok") is True and deleted.get(_TEST_AID) is True, res

    print("[account_delete_cache] all cases passed")


if __name__ == "__main__":
    asyncio.run(main())
    sys.exit(0)
