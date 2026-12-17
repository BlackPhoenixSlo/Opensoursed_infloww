import _harness
_harness.bootstrap()

import asyncio
import uuid
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import event

import auth
import read_cache
import vault
from db.engine import engine, get_session
from db.models import Account, User, UserAccount, VaultSend

_harness.make_client()

OWNER_ID = uuid.uuid4().hex
AID = "acct_ndb_vault_keyset"


def _seed():
    async def _go():
        now = datetime(2026, 12, 10, 12, 0, 0)
        async with get_session() as s:
            s.add(User(id=OWNER_ID, username="ndb_vk_owner", password="pw"))
            s.add(Account(id=AID, nickname="VK Model", color="#aaaaaa"))
            s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
            for i in range(1, 215):
                s.add(VaultSend(
                    account_id=AID, fan_id=1000 + (i % 5), media_id=50_000 + i,
                    message_id=900_000 + i, price_cents=500 if i % 2 == 0 else 0,
                    was_purchased=(i % 4 == 0), sent_at=now,
                ))
    asyncio.run(_go())


def _capture(coro_fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, *_a):
        sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = asyncio.run(coro_fn())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_vault_media_stats_keyset_paginates_and_coalesces():
    read_cache.invalidate_all()
    tok = auth._request_user.set(auth.AuthedUser(OWNER_ID, "ndb_vk_owner", frozenset({AID}), False))
    try:
        res, sqls = _capture(lambda: vault.vault_media_stats(account_id=AID))
        assert len(res["by_media"]) == 214, len(res["by_media"])
        vs_sqls = [q for q in sqls if "FROM vault_sends" in q]
        assert len(vs_sqls) >= 2, f"expected >=2 keyset pages for 214 media, got {len(vs_sqls)}: {vs_sqls}"
        assert all("LIMIT " in q.upper() for q in vs_sqls), vs_sqls
        assert any("media_id >" in q for q in vs_sqls[1:]), vs_sqls

        read_cache.invalidate_all()

        async def _concurrent():
            execs = 0
            gate = asyncio.Event()
            orig = vault._query_media_stats

            async def _slow(aid):
                nonlocal execs
                execs += 1
                await gate.wait()
                return await orig(aid)

            with patch.object(vault, "_query_media_stats", _slow):
                tasks = [asyncio.create_task(vault.vault_media_stats(account_id=AID)) for _ in range(4)]
                await asyncio.sleep(0.05)
                gate.set()
                outs = await asyncio.gather(*tasks)
            return execs, outs

        execs, outs = asyncio.run(_concurrent())
        assert execs == 1, f"expected 4 concurrent calls to coalesce to 1 DB query, got {execs}"
        assert all(o == res for o in outs)
    finally:
        auth._request_user.reset(tok)


def case_waiter_cancel_and_midflight_invalidation():
    read_cache.invalidate_all()
    tok = auth._request_user.set(auth.AuthedUser(OWNER_ID, "ndb_vk_owner", frozenset({AID}), False))
    try:
        async def _go():
            execs = 0
            started = asyncio.Event()
            gate = asyncio.Event()
            orig = vault._query_media_stats

            async def _slow(aid):
                nonlocal execs
                execs += 1
                started.set()
                await gate.wait()
                return await orig(aid)

            with patch.object(vault, "_query_media_stats", _slow):
                leader = asyncio.create_task(vault.vault_media_stats(account_id=AID))
                waiter1 = asyncio.create_task(vault.vault_media_stats(account_id=AID))
                waiter2 = asyncio.create_task(vault.vault_media_stats(account_id=AID))
                await started.wait()
                await asyncio.sleep(0.02)
                waiter1.cancel()
                try:
                    await waiter1
                except asyncio.CancelledError:
                    pass
                read_cache.invalidate_tables(("vault_sends",))
                after_inv = asyncio.create_task(vault.vault_media_stats(account_id=AID))
                await asyncio.sleep(0.02)
                gate.set()
                r_lead, r_w2, r_post = await asyncio.gather(leader, waiter2, after_inv)
            return execs, r_lead, r_w2, r_post

        execs, r_lead, r_w2, r_post = asyncio.run(_go())
        assert execs == 2, f"expected pre + post invalidation flights, got {execs}"
        assert len(r_lead["by_media"]) == 214 and r_w2 == r_lead and r_post == r_lead
    finally:
        auth._request_user.reset(tok)


if __name__ == "__main__":
    _seed()
    _harness.run(
        case_vault_media_stats_keyset_paginates_and_coalesces,
        case_waiter_cancel_and_midflight_invalidation,
    )
