from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

_harness.bootstrap()

import agency_copy as ac  # noqa: E402
from clock_api import due_clock_outs  # noqa: E402
from db.models import ClockEvent  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="cell-activity-"))


def case_parse_activity_table() -> None:
    for raw, want in (("", {}), ("7:100", {7: 100}), ("7:100,8:5,7:90", {7: 100, 8: 5}), ("7:100,", {7: 100}),
                      ("7", None), ("x:1", None), ("7:-1", None), ("7:1.5", None)):
        assert ac.parse_activity(raw) == want, (raw, ac.parse_activity(raw))


def case_employee_activity_reports_newest_per_employee_skips_background_and_old_rows_and_rounds_up() -> None:
    path = str(_TMP / "cell.db")
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as src, contextlib.closing(sqlite3.connect(path)) as dst:
        src.backup(dst)
    now = datetime(2026, 12, 1, 12, 0, 0)
    rows = [(7, now - timedelta(minutes=5, microseconds=-250_000), "POST /admin/chats/x"),
            (7, now - timedelta(minutes=9), "POST /api/of/v2/messages"),
            (8, now - timedelta(minutes=1), "POST /admin/perflog/upload"),
            (9, now - timedelta(days=2), "POST /admin/chats/y"),
            (None, now, "POST /admin/chats/z")]
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("DELETE FROM actions")
        for emp, at, action in rows:
            db.execute("INSERT INTO actions (employee_id, at, action) VALUES (?, ?, ?)", (emp, str(at), action))
    got = ac.employee_activity(path, now.replace(tzinfo=timezone.utc).timestamp())
    want = int((now - timedelta(minutes=5)).replace(tzinfo=timezone.utc).timestamp()) + 1
    assert got == f"7:{want}", got


def case_due_clock_outs_waits_for_every_cells_report() -> None:
    t = datetime(2026, 11, 2, 9)
    ev = ClockEvent(id=1, employee_id=10, account_id="c1", agency_user_id="a", in_utc=t, last_seen_utc=None)
    ten = {"a": timedelta(minutes=10)}
    late = t + timedelta(hours=1)
    for until, want in ((None, [(ev, t + timedelta(minutes=10))]), (datetime.max, [(ev, t + timedelta(minutes=10))]),
                        (t + timedelta(minutes=10), [(ev, t + timedelta(minutes=10))]),
                        (t + timedelta(minutes=9), []), (datetime.min, [])):
        got = due_clock_outs([ev], late, ten, {}) if until is None else due_clock_outs([ev], late, ten, {}, until)
        assert got == want, (until, got)


_harness.run()
