import asyncio
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

_tmp = tempfile.mkdtemp(prefix="ndb_notif_bot_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import notifications_api as napi  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Account, AgencyNotification, Fan, User, UserAccount  # noqa: E402


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def case_plans_and_unread_parity():
    await init_db()
    aid = "acc_ndb_nb"
    uid = "u_ndb_nb"
    now = datetime(2026, 12, 13, 12, 0, 0)
    async with get_session() as s:
        s.add(User(id=uid, username=uid, password="x"))
        s.add(Account(id=aid, nickname=aid))
        await s.flush()
        s.add(UserAccount(user_id=uid, account_id=aid))
        for i in range(200):
            s.add(Fan(
                account_id=aid, fan_id=80000 + i, of_username=f"f{i}",
                of_display_name=f"F{i}", is_bot=(i < 2),
            ))
        for i in range(200):
            s.add(AgencyNotification(
                agency_user_id=uid, kind="info", text=f"n{i}",
                account_id=aid, created_at=now - timedelta(minutes=i),
                read_at=None if i < 3 else now,
            ))
        s.add(AgencyNotification(
            agency_user_id=uid, kind=napi.PINNED_KIND, text="pinned",
            account_id=aid, created_at=now, read_at=now,
        ))

    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()

    p_bot = _plan("SELECT fan_id FROM fans WHERE account_id = ? AND is_bot IS 1", (aid,))
    assert any("COVERING INDEX ix_fans_is_bot" in x for x in p_bot), p_bot

    p_unread = _plan(
        "SELECT count(id) FROM agency_notifications "
        "WHERE (agency_user_id = ? AND read_at IS NULL AND kind != ?) "
        "OR (agency_user_id = ? AND kind = ? AND account_id IN "
        "(SELECT account_id FROM user_accounts WHERE user_id = ?))",
        (uid, napi.PINNED_KIND, uid, napi.PINNED_KIND, uid),
    )
    assert any("ix_agency_notifications_unread" in x for x in p_unread), p_unread
    assert any("ix_agency_notifications_agency_kind" in x for x in p_unread), p_unread

    async with get_session() as s:
        unread = await napi._unread(s, uid)
    assert unread == 4, unread


async def main():
    await case_plans_and_unread_parity()
    print("OK test_ndb_notif_and_bot_indexes")


if __name__ == "__main__":
    asyncio.run(main())
