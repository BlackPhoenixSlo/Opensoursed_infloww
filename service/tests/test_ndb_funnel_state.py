import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import event

_tmp = tempfile.mkdtemp(prefix="ndb_funnel_state_")
_db_path = os.path.join(_tmp, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"
os.environ["CHATTERLY_TEST_MODE"] = "1"
os.environ["OF_AUTOMATION_ENABLE"] = "1"

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import automation_executor as ax  # noqa: E402
from automations import reply_mass_funnel  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    AccountAiConfig,
    Fan,
    FunnelAccountMedia,
    FunnelState,
    MASS_RUN_OK,
    MassMessageFunnel,
    MassRun,
    Message,
)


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


class _FakeOF:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self._next_id = 880000

    def send_message(self, fan_id, text, **_kw):
        self._next_id += 1
        self.sent.append((int(fan_id), str(text)))
        return {"id": self._next_id, "text": text, "createdAt": datetime.utcnow().isoformat() + "Z"}


def _plan(sql: str, params: tuple = ()) -> list[str]:
    con = sqlite3.connect(_db_path)
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
    finally:
        con.close()


async def _seed_fixtures():
    await init_db()
    aid = "acc_ndb_funnel"
    now = datetime.utcnow()
    steps = [
        {"step": 1, "messages": ["step one"]},
        {"step": 2, "messages": ["step two"]},
    ]
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(account_id=aid))
        fn = MassMessageFunnel(name="ndb_fn", opening_message="hi there", steps_json=json.dumps(steps))
        s.add(fn)
        await s.flush()
        fn_id = int(fn.id)
        s.add(FunnelAccountMedia(funnel_id=fn_id, account_id=aid, opening_media_ids="[]", steps_media_json="{}"))

        run_ids: list[int] = []
        for r in range(12):
            started = now - timedelta(days=30 if r == 11 else 1, minutes=r)
            mr = MassRun(account_id=aid, funnel_id=fn_id, status=MASS_RUN_OK, started_at=started)
            s.add(mr)
            await s.flush()
            mr_id = int(mr.id)
            run_ids.append(mr_id)
            for j in range(12):
                fid = 10000 + r * 100 + j
                s.add(Fan(account_id=aid, fan_id=fid, of_username=f"f{fid}", of_display_name=f"F{fid}"))
                s.add(FunnelState(
                    mass_run_id=mr_id,
                    fan_id=fid,
                    current_step=1,
                    status="completed",
                    updated_at=now - timedelta(hours=2),
                ))

        due_fid = 20001
        s.add(Fan(account_id=aid, fan_id=due_fid, of_username="due1", of_display_name="Due1"))
        s.add(FunnelState(
            mass_run_id=run_ids[11],
            fan_id=due_fid,
            current_step=0,
            next_check_at=now - timedelta(minutes=5),
            status="pending",
            updated_at=now - timedelta(hours=1),
        ))
        s.add(Message(
            account_id=aid, fan_id=due_fid, message_id=90001, direction="out",
            mass_run_id=run_ids[11], body="hi there", created_at=now - timedelta(hours=3),
        ))
        s.add(Message(
            account_id=aid, fan_id=due_fid, message_id=90002, direction="in",
            body="yes tell me", created_at=now - timedelta(hours=2),
        ))

        new_fid = 20002
        s.add(Fan(account_id=aid, fan_id=new_fid, of_username="new1", of_display_name="New1"))
        s.add(Message(
            account_id=aid, fan_id=new_fid, message_id=90003, direction="out",
            mass_run_id=run_ids[0], body="hi there", created_at=now - timedelta(minutes=30),
        ))
        s.add(Message(
            account_id=aid, fan_id=new_fid, message_id=90004, direction="in",
            body="interested!", created_at=now - timedelta(minutes=5),
        ))

    con = sqlite3.connect(_db_path)
    try:
        con.execute("PRAGMA analysis_limit=400")
        con.execute("PRAGMA optimize=0x10002")
        con.commit()
    finally:
        con.close()
    return aid, run_ids, due_fid, new_fid


async def case_plans_use_new_indexes():
    aid, run_ids, _due_fid, _new_fid = await _seed_fixtures()
    now_s = datetime.utcnow().isoformat(sep=" ")
    cutoff_s = (datetime.utcnow() - timedelta(days=14)).isoformat(sep=" ")

    p_pending = _plan(
        "SELECT funnel_state.fan_id FROM funnel_state "
        "JOIN mass_runs ON mass_runs.id = funnel_state.mass_run_id "
        "WHERE mass_runs.account_id = ? AND funnel_state.status = ?",
        (aid, "pending"),
    )
    assert any("COVERING INDEX ix_funnel_state_run_status" in x for x in p_pending), p_pending

    p_active = _plan(
        "SELECT mass_runs.id, mass_runs.funnel_id, mass_runs.queue_id, "
        "mass_runs.started_at, mass_runs.discovery_closed_at, mass_runs.audience_filter "
        "FROM mass_runs WHERE mass_runs.account_id = ? AND mass_runs.status = ? "
        "AND mass_runs.funnel_id IS NOT NULL AND (mass_runs.started_at >= ? OR EXISTS ("
        "SELECT funnel_state.fan_id FROM funnel_state "
        "WHERE funnel_state.mass_run_id = mass_runs.id AND funnel_state.status = ?)) "
        "ORDER BY mass_runs.id",
        (aid, MASS_RUN_OK, cutoff_s, "pending"),
    )
    assert any("ix_mass_runs_account_funnel" in x for x in p_active), p_active
    assert any("COVERING INDEX ix_funnel_state_run_status" in x for x in p_active), p_active
    assert not any("TEMP B-TREE" in x for x in p_active), p_active

    p_marked = _plan(
        "SELECT funnel_state.mass_run_id, funnel_state.fan_id FROM funnel_state "
        "JOIN mass_runs ON mass_runs.id = funnel_state.mass_run_id "
        "WHERE (funnel_state.sending_at IS NOT NULL OR funnel_state.unconfirmed_at IS NOT NULL) "
        "AND mass_runs.account_id = ? AND mass_runs.funnel_id IS NOT NULL "
        "ORDER BY funnel_state.sending_at, funnel_state.fan_id",
        (aid,),
    )
    assert any("ix_funnel_state_marked" in x for x in p_marked), p_marked
    assert not any("TEMP B-TREE" in x for x in p_marked), p_marked

    ph = ",".join("?" * len(run_ids))
    p_due = _plan(
        f"SELECT mass_run_id, fan_id FROM funnel_state "
        f"WHERE mass_run_id IN ({ph}) AND status = ? "
        f"AND (next_check_at IS NULL OR next_check_at <= ?) "
        f"AND sending_at IS NULL AND unconfirmed_at IS NULL "
        f"ORDER BY mass_run_id, fan_id",
        (*run_ids, "pending", now_s),
    )
    assert any("ix_funnel_state_run_status" in x for x in p_due), p_due
    assert not any("TEMP B-TREE" in x for x in p_due), p_due

    return aid, run_ids, _due_fid, _new_fid


async def case_batch_cuts_n_plus_1_and_preserves_behavior(aid, due_fid, new_fid):
    fake_dry = _FakeOF()
    with patch.object(ax, "_make_client", lambda _aid: fake_dry):
        with _capture_sql() as dry_stmts:
            dry_res = await reply_mass_funnel.run(aid, {"dry_run": True, "max_chats": 10}, run_id=1)
    assert dry_res["discovered"] == 1 and dry_res["advanced"] == 2 and not fake_dry.sent, dry_res
    dry_fs_sels = [q for q in dry_stmts if q.lstrip().upper().startswith("SELECT") and "funnel_state" in q.lower()]
    assert len(dry_fs_sels) <= 4, f"expected <=4 funnel_state SELECTs on 12 runs, got {len(dry_fs_sels)}"

    fake = _FakeOF()
    with patch.object(ax, "_make_client", lambda _aid: fake):
        with _capture_sql() as stmts:
            res = await reply_mass_funnel.run(aid, {"max_chats": 10}, run_id=2)
    assert res["discovered"] == 1 and res["advanced"] == 2, res
    assert {f for f, _ in fake.sent} == {due_fid, new_fid}, fake.sent
    fs_sels = [q for q in stmts if q.lstrip().upper().startswith("SELECT") and "funnel_state" in q.lower()]
    assert len(fs_sels) <= 6, f"expected <=6 funnel_state SELECTs with 1 enrollment, got {len(fs_sels)}"

    with patch.object(ax, "_make_client", lambda _aid: fake):
        with _capture_sql() as quiet_stmts:
            q_res = await reply_mass_funnel.run(aid, {"max_chats": 10}, run_id=3)
    assert q_res["discovered"] == 0 and q_res["advanced"] == 0, q_res
    quiet_fs_sels = [q for q in quiet_stmts if q.lstrip().upper().startswith("SELECT") and "funnel_state" in q.lower()]
    assert len(quiet_fs_sels) <= 5, f"expected <=5 funnel_state SELECTs on quiet tick, got {len(quiet_fs_sels)}"


async def main():
    aid, _run_ids, due_fid, new_fid = await case_plans_use_new_indexes()
    await case_batch_cuts_n_plus_1_and_preserves_behavior(aid, due_fid, new_fid)
    print("OK test_ndb_funnel_state")


if __name__ == "__main__":
    asyncio.run(main())
