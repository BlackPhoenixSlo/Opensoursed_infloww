import asyncio
import os
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import event

_tmp = tempfile.mkdtemp(prefix="ndb_apply_profiles_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"
os.environ["OF_AUTOMATION_ENABLE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

from automations import apply_profiles  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Fan, FanProfile  # noqa: E402


@contextmanager
def _capture_sql():
    stmts: list[str] = []

    def _before(_conn, _cursor, statement, _params, _ctx, _many):
        stmts.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before)
    try:
        yield stmts
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before)


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def _seed():
    await init_db()
    aid = "acc_ndb_ap"
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        for i in range(60):
            fid = 40000 + i
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}", occupation="Dev"))
            if i < 45:
                s.add(FanProfile(
                    account_id=aid, fan_id=fid, nickname=f"Nick{i}",
                    short_bio="bio" if i % 2 == 0 else None,
                    last_generated_at=now - timedelta(hours=2),
                ))
            elif i < 50:
                s.add(FanProfile(
                    account_id=aid, fan_id=fid, nickname=f"Old{i}",
                    last_applied_at=now - timedelta(hours=30),
                    last_applied_nickname=f"Old{i}",
                    last_applied_notes="Job: Dev",
                    last_generated_at=now - timedelta(hours=40),
                ))
            else:
                s.add(FanProfile(
                    account_id=aid, fan_id=fid, nickname=f"Fresh{i}",
                    last_applied_at=now - timedelta(hours=1),
                    last_applied_nickname=f"Fresh{i}",
                    last_applied_notes="Job: Dev",
                    last_generated_at=now - timedelta(hours=2),
                ))
    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()
    return aid, now


async def case_plans_and_batching():
    aid, now = await _seed()
    now_s = now.isoformat(sep=" ")
    cool_s = (now - timedelta(hours=24)).isoformat(sep=" ")

    p_pending = _plan(
        "SELECT fp.fan_id FROM fan_profiles fp "
        "WHERE fp.account_id = ? "
        "AND (fp.last_applied_at IS NULL OR fp.last_applied_nickname IS NULL "
        "OR fp.last_applied_notes IS NULL OR fp.last_generated_at > fp.last_applied_at) "
        "AND (fp.last_applied_at IS NULL OR fp.last_applied_at < ?) "
        "ORDER BY fp.last_applied_at ASC NULLS FIRST, fp.fan_id LIMIT 500",
        (aid, now_s),
    )
    assert any("ix_fan_profiles_pending_reapply" in x or "ix_fan_profiles_account_applied" in x for x in p_pending), p_pending
    assert not any("TEMP B-TREE" in x for x in p_pending), p_pending

    p_cool = _plan(
        "SELECT fp.fan_id FROM fan_profiles fp "
        "WHERE fp.account_id = ? AND fp.last_applied_at <= ? "
        "ORDER BY fp.last_applied_at ASC NULLS FIRST, fp.fan_id LIMIT 500",
        (aid, cool_s),
    )
    assert any("ix_fan_profiles_account_applied" in x for x in p_cool), p_cool
    assert not any("TEMP B-TREE" in x for x in p_cool), p_cool

    with _capture_sql() as stmts:
        res = await apply_profiles.run(aid, {"limit": 500}, run_id=1)
    assert res["applied"] == 50 and res["profiles_seen"] == 50, res
    fp_ins = [q for q in stmts if q.lstrip().upper().startswith("INSERT") and "fan_profiles" in q.lower()]
    fan_ins = [q for q in stmts if q.lstrip().upper().startswith("INSERT") and "into fans" in q.lower()]
    assert len(fp_ins) <= 4, f"expected <=4 batched fan_profiles upserts for 50 fans, got {len(fp_ins)}"
    assert len(fan_ins) <= 2, f"expected <=2 batched fans upserts for 50 fans, got {len(fan_ins)}"

    res2 = await apply_profiles.run(aid, {"limit": 500}, run_id=2)
    assert res2["applied"] == 0 and res2["profiles_seen"] == 0, res2

    async with get_session() as s:
        p = await s.get(FanProfile, (aid, 40055))
        p.last_generated_at = datetime.utcnow() - timedelta(seconds=1)
        p.nickname = "Updated55"
    res3 = await apply_profiles.run(aid, {"limit": 500}, run_id=3)
    assert res3["applied"] == 1 and res3["profiles_seen"] == 1, res3

    res4 = await apply_profiles.run(aid, {"limit": 500, "force_ids": [40056]}, run_id=4)
    assert res4["applied"] == 1 and res4["profiles_seen"] == 1, res4

    async with get_session() as s:
        p55 = await s.get(FanProfile, (aid, 40055))
        assert p55.last_applied_nickname == "Updated55", p55.last_applied_nickname
        p0 = await s.get(FanProfile, (aid, 40000))
        assert p0.applied_notes == "Job: Dev\nbio", p0.applied_notes
        f0 = await s.get(Fan, (aid, 40000))
        assert f0.applied_notes is None, "local-only run must not mark the OF note AI-owned"


async def main():
    await case_plans_and_batching()
    print("OK test_ndb_apply_profiles")


if __name__ == "__main__":
    asyncio.run(main())
