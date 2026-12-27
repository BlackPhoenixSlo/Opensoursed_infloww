#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import automation_rules_api as rules  # noqa: E402
import stats_ops  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Message  # noqa: E402

A, B, C = "ndb_auto_a", "ndb_auto_b", "ndb_auto_c"
T0 = datetime(2026, 12, 1, 12, 0, 0)


def _plans(seen):
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        return [[r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q, p)] for q, p in seen]
    finally:
        con.close()


async def case_sends_per_kind_seeks_only_the_window():
    n = 0

    def msg(aid, kind, day, *, direction="out", fan=1):
        nonlocal n
        n += 1
        return Message(account_id=aid, fan_id=fan, message_id=n, direction=direction, body="x",
                       automation_kind=kind, created_at=T0 + timedelta(days=day))

    async with get_session() as s:
        s.add_all([Account(id=A), Account(id=B), Account(id=C)])
        await s.flush()
        s.add_all([msg(A, "welcome", 0), msg(A, "welcome", 0), msg(A, "welcome", 5, fan=2), msg(A, "autoreply", 1),
                   msg(A, "old_only", -30), msg(A, None, 1), msg(A, "welcome", 1, direction="in"),
                   msg(B, "zz_last", 2), msg(B, "welcome", 2)])

    async def sends(*args):
        async with get_session() as s:
            return {r.kind: r.n for r in (await s.execute(stats_ops._sends_per_kind(*args))).all()}

    seen: list[tuple] = []

    def before(_conn, _cursor, statement, params, *_):
        if "messages.automation_kind" in statement:
            seen.append((statement, params))

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        assert await sends([A, B, C], T0, T0 + timedelta(days=3)) == {"welcome": 3, "autoreply": 1, "zz_last": 1}
        assert await sends([A], T0, None) == {"welcome": 3, "autoreply": 1}
        assert await sends(None, None, None) == {"welcome": 4, "autoreply": 1, "old_only": 1, "zz_last": 1}
        assert await sends([C], None, None) == {} and await sends([], None, None) == {}
        async with get_session() as s:
            assert await rules._sent_counts(s, [A, B]) == {(A, "send_welcome"): 2, (B, "send_welcome"): 1}
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)

    assert len(seen) == 6, len(seen)
    for (q, _), plan in zip(seen, _plans(seen)):
        reads = [p for p in plan if p.startswith(("SEARCH messages", "SCAN messages"))]
        assert reads and all("COVERING INDEX ix_messages_automation_sent" in p for p in reads), (q, plan)
    assert any("automation_kind=? AND created_at>? AND created_at<?" in p for p in _plans(seen)[0]), _plans(seen)[0]
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        names = {r[1] for r in con.execute("PRAGMA index_list(messages)")}
    finally:
        con.close()
    assert "ix_messages_automation_sent" in names and "ix_messages_automation_kind" not in names, names


if __name__ == "__main__":
    _harness.run()
