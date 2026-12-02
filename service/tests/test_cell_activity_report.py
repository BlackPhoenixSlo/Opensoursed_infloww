from __future__ import annotations

import _harness

import hashlib
import json
import os
import time
from unittest import TestCase
from unittest.mock import patch

import contextlib  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

_harness.bootstrap()

import cell_activity as ac  # noqa: E402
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
    sample_from = int(now.replace(tzinfo=timezone.utc).timestamp()) - ac.ACTIVITY_WINDOW_S
    got = ac.employee_activity(path, sample_from)
    want = int((now - timedelta(minutes=5)).replace(tzinfo=timezone.utc).timestamp()) + 1
    assert got == f"7:{want}", got


def case_delayed_report_covers_only_its_snapshot() -> None:
    import agency_copy
    from db.engine import sync_database_url
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(agency_copy.router)
    key = "test-copy-key"
    digest = hashlib.sha256(key.encode()).hexdigest()
    placement = _TMP / "placement.json"
    placement.write_text(json.dumps({"schema": 1, "agency": "acme", "min_cell_proto": 1,
                                    "cells": {"s02": {"role": "data"}}}))
    with patch.dict(os.environ, {"OI_CELL_MAP": str(placement), "OI_CELL_COPY_KEYS": f"s02:{digest}"}):
        url = sync_database_url()
        agency_copy.install(url, "control")
        sampled = int(time.time()) - 600
        r = TestClient(app).get("/fleet/agency-copy", params={"hold": 0, "act": "", "act_at": sampled,
                                                          "act_from": sampled - 3600},
                                headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 200, r.text
        cutoff, _ = ac.cell_activity(agency_copy.db_path(url), [])
        assert cutoff == datetime.fromtimestamp(sampled, timezone.utc).replace(tzinfo=None), cutoff
        for start, end, expected in ((sampled + 1, sampled + 60, sampled), (sampled, sampled + 30, sampled + 30)):
            r = TestClient(app).get("/fleet/agency-copy",
                                    params={"hold": 0, "act": "", "act_at": end, "act_from": start},
                                    headers={"Authorization": f"Bearer {key}"})
            assert r.status_code == 200, r.text
            assert ac.cell_activity(agency_copy.db_path(url), [])[0] == (
                datetime.fromtimestamp(expected, timezone.utc).replace(tzinfo=None))


def case_legacy_report_still_gets_copy_without_coverage() -> None:
    import agency_copy
    from db.engine import sync_database_url
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(agency_copy.router)
    key = "test-copy-key"
    digest = hashlib.sha256(key.encode()).hexdigest()
    placement = _TMP / "legacy-placement.json"
    placement.write_text(json.dumps({"schema": 1, "agency": "acme", "min_cell_proto": 1,
                                    "cells": {"s03": {"role": "data"}}}))
    with patch.dict(os.environ, {"OI_CELL_MAP": str(placement), "OI_CELL_COPY_KEYS": f"s03:{digest}"}):
        url = sync_database_url()
        agency_copy.install(url, "control")
        client = TestClient(app)
        with TestCase().assertLogs(agency_copy.log, level="WARNING") as logs:
            for _ in range(2):
                r = client.get("/fleet/agency-copy", params={"hold": 0, "act": "7:1"},
                               headers={"Authorization": f"Bearer {key}"})
                assert r.status_code == 200, r.text
        assert len(logs.output) == 1 and "s03" in logs.output[0], logs.output
        assert ac.cell_activity(agency_copy.db_path(url), [7]) == (datetime.min, {})



def case_invalid_bounds_still_get_copy_without_activity_credit() -> None:
    import agency_copy
    from db.engine import sync_database_url
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(agency_copy.router)
    key = "test-skew-key"
    digest = hashlib.sha256(key.encode()).hexdigest()
    placement = _TMP / "skew-placement.json"
    placement.write_text(json.dumps({"schema": 1, "agency": "acme", "min_cell_proto": 1,
                                    "cells": {"s04": {"role": "data"}}}))
    with patch.dict(os.environ, {"OI_CELL_MAP": str(placement), "OI_CELL_COPY_KEYS": f"s04:{digest}"}):
        url = sync_database_url()
        agency_copy.install(url, "control")
        path = agency_copy.db_path(url)
        sampled = int(time.time()) - 600
        ac.report_activity(path, "s04", {}, sampled, sampled - 60)
        client = TestClient(app)
        with TestCase().assertLogs(agency_copy.log, level="WARNING") as logs:
            for start, end in ((sampled + 60, sampled + 30), (sampled + 3600, sampled + 3700)):
                r = client.get("/fleet/agency-copy",
                               params={"hold": 0, "act": f"7:{sampled}", "act_at": end, "act_from": start},
                               headers={"Authorization": f"Bearer {key}"})
                assert r.status_code == 200 and "sections" in r.json(), r.text
        assert len(logs.output) == 1 and "s04" in logs.output[0], logs.output
        assert ac.cell_activity(path, [7]) == (
            datetime.fromtimestamp(sampled, timezone.utc).replace(tzinfo=None), {})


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
