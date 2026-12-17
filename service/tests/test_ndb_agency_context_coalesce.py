import _harness
_harness.bootstrap()

import asyncio
import uuid

from sqlalchemy import event

import agency_context
import auth
import chatters
import permission_cache
from db.engine import engine, get_session
from db.models import Account, Chatter, ChatterUser, Employee, User, UserAccount

_harness.make_client()

OWNER_ID = uuid.uuid4().hex
CHATTER_ID = uuid.uuid4().hex
AID = "acct_ndb_holder_coal"


def _seed():
    async def _go():
        async with get_session() as s:
            s.add(User(id=OWNER_ID, username="ndb_hc_owner", password="pw"))
            s.add(Account(id=AID, nickname="HC Model", color="#aaaaaa"))
            s.add(Chatter(id=CHATTER_ID, username="ndb_hc_ch", password="pw", display_name="Ch"))
            await s.flush()
            s.add(UserAccount(user_id=OWNER_ID, account_id=AID))
            s.add(ChatterUser(chatter_id=CHATTER_ID, user_id=OWNER_ID))
            s.add(Employee(user_id=OWNER_ID, chatter_id=CHATTER_ID, display_name="Ch", color="#aaaaaa"))
    asyncio.run(_go())


def _capture_holder_sql(coro_fn):
    sqls: list[str] = []

    def _before(_conn, _cur, stmt, *_a):
        if "FROM user_accounts" in stmt:
            sqls.append(" ".join(stmt.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        res = asyncio.run(coro_fn())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)
    return res, sqls


def case_allowed_holder_caches_across_agency_context_paths():
    permission_cache.invalidate()
    utok = auth._request_user.set(None)
    ctok = chatters._request_chatter.set(chatters.ChatterIdentity(
        CHATTER_ID, "ndb_hc_ch", "Ch", "#aaaaaa", frozenset({OWNER_ID}), frozenset({AID}),
    ))
    try:
        async def _first():
            async with get_session() as s:
                return await agency_context.agency_contexts(account_id=AID, db_session=s)

        ctxs, sql1 = _capture_holder_sql(_first)
        assert len(ctxs) == 1 and ctxs[0].agency_user_id == OWNER_ID, ctxs
        assert len(sql1) == 1, sql1

        async def _warm_creator():
            async with get_session() as s:
                return await agency_context._chatter_agency_for_creator(
                    CHATTER_ID, frozenset({OWNER_ID}), AID, db_session=s,
                )

        got, sql2 = _capture_holder_sql(_warm_creator)
        assert got == OWNER_ID
        assert not sql2, f"expected cached holder hit on _chatter_agency_for_creator, got {sql2}"

        async def _warm_read():
            async with get_session() as s:
                return await agency_context.read_agency_user_id(account_id=AID, db_session=s)

        got2, sql3 = _capture_holder_sql(_warm_read)
        assert got2 == OWNER_ID
        assert not sql3, f"expected cached holder hit on read_agency_user_id, got {sql3}"

        permission_cache.invalidate()
        got3, sql4 = _capture_holder_sql(_warm_creator)
        assert got3 == OWNER_ID
        assert len(sql4) == 1, f"expected re-query after permission_cache invalidation, got {sql4}"
    finally:
        chatters._request_chatter.reset(ctok)
        auth._request_user.reset(utok)


if __name__ == "__main__":
    _seed()
    _harness.run(case_allowed_holder_caches_across_agency_context_paths)
