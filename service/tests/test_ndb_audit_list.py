#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import random  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import event  # noqa: E402

import employees  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Action, Employee, User  # noqa: E402

T0 = datetime(2026, 12, 1, 12, 0, 0)
ME, OTHER = "ndb_audit_me", "ndb_audit_other"
MINE = {"ndb_acc_1", "ndb_acc_2"}


async def case_the_owners_feed_reads_only_the_newest_rows_of_each_creator_and_employee():
    rng = random.Random(7)
    async with get_session() as s:
        s.add_all([User(id=u, username=u, password="x") for u in (ME, OTHER)])
        await s.flush()
        staff = [Employee(user_id=u, display_name=f"{u} {i}") for u in (ME, OTHER) for i in range(2)]
        s.add_all(staff)
        await s.flush()
        ours, theirs = {e.id for e in staff[:2]}, {e.id for e in staff[2:]}
        rows = [Action(account_id=rng.choice([None, "ndb_acc_1", "ndb_acc_2", "ndb_acc_x"]),
                       employee_id=rng.choice([None, *ours, *theirs]),
                       action=rng.choice(["clock.in", "PUT /admin/settings/sales", "POST /admin/perflog/ingest"]),
                       at=T0 + timedelta(minutes=rng.randrange(300))) for _ in range(900)]
        s.add_all(rows)
        await s.flush()
        kept = sorted(((r.at, r.id, r.action) for r in rows if r.account_id in MINE or r.employee_id in ours), reverse=True)

    seen: list[tuple] = []

    def before(_conn, _cursor, statement, params, *_):
        if "FROM actions" in statement:
            seen.append((statement, params))

    async def got(account_ids=MINE, **kw):
        args = {"employee_id": None, "account_id": None, "limit": 50, "offset": 0, "from_": None, "to": None,
                "include_background": False, "kind": None, **kw}
        user = SimpleNamespace(id=ME, is_admin=False, account_ids=account_ids)
        with patch.object(employees, "get_request_user", lambda: user):
            return [a["id"] for a in (await employees.list_audit(**args))["actions"]]

    shown = [i for _, i, a in kept if "perflog" not in a]
    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        assert await got() == shown[:50]
        assert await got(limit=7, offset=13) == shown[13:20]
        assert await got(limit=500) == shown[:500]
        assert await got(offset=len(shown) + 5) == []
        assert await got(include_background=True) == [i for _, i, _ in kept[:50]]
        assert await got(from_="2026-12-01T13:00:00Z", to="2026-12-01T14:00:00Z", limit=500) == [
            i for at, i, a in kept if "perflog" not in a and T0 + timedelta(hours=1) <= at < T0 + timedelta(hours=2)]
        feeds = len(seen)
        one = next(iter(ours))
        assert set(await got(employee_id=one, limit=500)) == {
            r.id for r in rows if r.employee_id == one and "perflog" not in r.action}
        assert set(await got(account_id="ndb_acc_1", limit=500)) == {
            r.id for r in rows if r.account_id == "ndb_acc_1" and "perflog" not in r.action}
        assert await got(employee_id=next(iter(theirs))) == [] and await got(account_id="ndb_acc_x") == []
        assert set(await got(account_ids=set(), limit=500)) == {
            r.id for r in rows if r.employee_id in ours and "perflog" not in r.action}
        shallow = len(seen)
        with patch.object(employees, "_PER_OWNER_DEPTH", 19):
            assert await got(limit=7, offset=13) == shown[13:20]
            assert await got(account_ids=set(), limit=500) == [
                r.id for r in sorted(rows, key=lambda r: (r.at, r.id), reverse=True)
                if r.employee_id in ours and "perflog" not in r.action]
        deep = [q for q, _ in seen[shallow:]]
        del seen[shallow:]
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)

    assert len(deep) == 2 and not any("json_each" in q for q in deep), deep
    assert "json_each" in seen[0][0], seen[0]
    assert feeds == 6, feeds
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        for q, params in seen:
            plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q, params)]
            assert not any("MULTI-INDEX OR" in p or p.startswith("SCAN actions") for p in plan), (q, plan)
        steps = 0

        def tick():
            nonlocal steps
            steps += 1

        con.set_progress_handler(tick, 100)
        con.execute(*seen[1]).fetchall()
    finally:
        con.close()
    assert steps < 120, steps


if __name__ == "__main__":
    _harness.run()
