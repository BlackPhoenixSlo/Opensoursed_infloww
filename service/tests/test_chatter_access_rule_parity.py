#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from sqlalchemy import select  # noqa: E402

import chatters  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, Chatter, ChatterAccountAccess, ChatterFolderAccess, User, UserAccount,
)

OPEN, SCOPED, EMPTY, REVOKED = "par_u_open", "par_u_scoped", "par_u_empty", "par_u_revoked"
OWNERS = (OPEN, SCOPED, EMPTY, REVOKED)
CID, OTHER = "par_c_main", "par_c_other"


async def _seed() -> None:
    async with get_session() as s:
        for uid in OWNERS:
            s.add(User(id=uid, username=uid, password="x"))
        for aid in ("par_o1", "par_o2", "par_s1", "par_s2", "par_s3", "par_r1", "par_r_gone"):
            s.add(Account(id=aid, nickname=aid))
        for cid in (CID, OTHER):
            s.add(Chatter(id=cid, username=cid, password="x"))
        await s.flush()
        for uid, aid in ((OPEN, "par_o1"), (OPEN, "par_o2"), (SCOPED, "par_s1"), (SCOPED, "par_s2"),
                         (SCOPED, "par_s3"), (REVOKED, "par_r1")):
            s.add(UserAccount(user_id=uid, account_id=aid))
        for cid, uid, aid in ((CID, SCOPED, "par_s1"), (CID, SCOPED, "par_s3"), (CID, REVOKED, "par_r_gone"),
                              (CID, EMPTY, "par_o1"), (OTHER, OPEN, "par_o1")):
            s.add(ChatterAccountAccess(chatter_id=cid, user_id=uid, account_id=aid))
        s.add(ChatterFolderAccess(chatter_id=CID, account_id="par_s2", folder_id=1))


async def _both(cid: str) -> tuple[set[str], set[str]]:
    async with get_session() as s:
        pairs = [tuple(r) for r in (await s.execute(
            select(UserAccount.user_id, UserAccount.account_id).where(UserAccount.user_id.in_(OWNERS))
        )).all()]
        py = chatters._filter_owner_accounts(pairs, await chatters._account_restrictions_for(s, cid))
        sql = set((await s.execute(select(UserAccount.account_id).where(
            UserAccount.user_id.in_(OWNERS),
            chatters._account_allowed_clause(cid, UserAccount.user_id, UserAccount.account_id),
        ))).scalars().all())
    return py, sql


async def case_sql_and_python_account_rules_agree():
    await _seed()
    py, sql = await _both(CID)
    assert py == sql, (py, sql)
    assert py == {"par_o1", "par_o2", "par_s1", "par_s3"}, py
    py, sql = await _both(OTHER)
    assert py == sql, (py, sql)
    assert py == {"par_o1", "par_s1", "par_s2", "par_s3", "par_r1"}, py
    py, sql = await _both("par_c_unknown")
    assert py == sql == {"par_o1", "par_o2", "par_s1", "par_s2", "par_s3", "par_r1"}, (py, sql)


_harness.run()
