#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import delete, event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import diag_api  # noqa: E402
import server  # noqa: E402,F401 — mounts the routes
from db import schema_catchup  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Base, PerfEventRow  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
MASTER = fx.login_owner("agency_master")
OWNER_A = fx.login_owner("agency_a_owner")
CHATTER_A = fx.login_chatter("chatter_a")
TAB = "0f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
DOC = "1f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0163_relay_events", "0164_perf_events_v2"
COLS = {"v", "doc_id", "seq", "fg_ms", "start_ms", "trigger", "cell", "app_version", "skew_ms", "rid"}
UNIQUE = "ux_perf_events_doc_seq"
INDEXES = {UNIQUE, "ix_perf_events_chatter_ts", "ix_perf_events_emp_ts", "ix_perf_events_acct_ts",
           "ix_perf_events_kind_received"}
NOW = datetime.utcnow()
db_engine = sys.modules["db.engine"]
PERF = _harness.perf_path(_harness.DB_PATH)


def _schema(path=None) -> tuple[set[str], dict[str, int]]:
    c = sqlite3.connect(f"file:{path or PERF}?mode=ro", uri=True)
    try:
        return ({r[1] for r in c.execute("pragma table_info(perf_events)")},
                {r[1]: r[2] for r in c.execute("pragma index_list(perf_events)")})
    finally:
        c.close()


def _strip_v2(path=None) -> None:
    c = sqlite3.connect(str(path or PERF))
    try:
        for ix in INDEXES:
            c.execute(f"DROP INDEX IF EXISTS {ix}")
        for col in COLS:
            c.execute(f"ALTER TABLE perf_events DROP COLUMN {col}")
        c.commit()
    finally:
        c.close()


def _reset() -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(PerfEventRow))
            await s.commit()
    asyncio.run(go())


def _add(*rows: dict) -> None:
    async def go():
        async with get_session() as s:
            for r in rows:
                s.add(PerfEventRow(**{"tab_id": TAB, "op_id": "chat.open:1:a", "kind": "chat.open", "phase": "open",
                                      "client_ts_ms": 1, **r}))
            await s.commit()
    asyncio.run(go())


def _ids() -> list[int]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(PerfEventRow.id).order_by(PerfEventRow.id))).scalars())
    return asyncio.run(go())


def case_fresh_boot_has_v2_columns_and_indexes():
    asyncio.run(init_db())
    cols, idx = _schema()
    assert COLS <= cols, COLS - cols
    assert INDEXES <= set(idx), INDEXES - set(idx)
    assert idx[UNIQUE] == 1
    assert db_engine.perf_doc_seq_index is True


def case_old_schema_boots_with_v2_columns_and_indexes():
    _reset()
    _strip_v2()
    assert not COLS & _schema()[0]
    asyncio.run(init_db())
    cols, idx = _schema()
    assert COLS <= cols and INDEXES <= set(idx), (cols, idx)
    assert db_engine.perf_doc_seq_index is True


def _plant_duplicates() -> None:
    c = sqlite3.connect(str(PERF))
    try:
        c.execute(f"DROP INDEX IF EXISTS {UNIQUE}")
        c.executemany(
            "INSERT INTO perf_events (id, tab_id, op_id, kind, phase, client_ts_ms, received_at, doc_id, seq) "
            "VALUES (?, ?, 'chat.open:1:a', 'chat.open', 'open', 1, CURRENT_TIMESTAMP, ?, ?)",
            [(10, TAB, DOC, 1), (11, TAB, DOC, 1), (12, TAB, DOC, 2), (13, TAB, DOC, 1), (14, TAB, None, None),
             (15, TAB, None, None), (16, TAB, DOC, 2)])
        c.commit()
    finally:
        c.close()


def case_boot_drops_duplicate_doc_seq_keeping_lowest_id_but_never_the_newest():
    _reset()
    _plant_duplicates()
    asyncio.run(init_db())
    assert _ids() == [10, 14, 15, 16], _ids()
    assert UNIQUE in _schema()[1]
    assert db_engine.perf_doc_seq_index is True
    _add({"kind": "chat.open"})
    assert _ids()[-1] == 17, _ids()


def case_wrong_shape_index_is_rebuilt_unique():
    for ddl, dupes in ((f"CREATE INDEX {UNIQUE} ON perf_events (doc_id, seq)", True),
                       (f"CREATE UNIQUE INDEX {UNIQUE} ON perf_events (doc_id, seq) WHERE doc_id IS NOT NULL", False),
                       (f"CREATE UNIQUE INDEX {UNIQUE} ON perf_events (seq, doc_id)", False)):
        _reset()
        if dupes:
            _plant_duplicates()
        c = sqlite3.connect(str(PERF))
        try:
            c.execute(f"DROP INDEX IF EXISTS {UNIQUE}")
            c.execute(ddl)
            c.commit()
        finally:
            c.close()
        asyncio.run(init_db())
        c = sqlite3.connect(f"file:{PERF}?mode=ro", uri=True)
        try:
            sql = c.execute("SELECT sql FROM sqlite_master WHERE name = ?", (UNIQUE,)).fetchone()[0]
            cols = [r[2] for r in c.execute(f"pragma index_info({UNIQUE})")]
        finally:
            c.close()
        assert _schema()[1][UNIQUE] == 1 and cols == ["doc_id", "seq"] and "WHERE" not in sql.upper(), (ddl, sql)
        assert not dupes or _ids() == [10, 14, 15, 16], (ddl, _ids())
        assert db_engine.perf_doc_seq_index is True, ddl


def case_index_failure_logs_continues_and_flag_is_false():
    _reset()
    _plant_duplicates()
    prior = schema_catchup.PERF_DOC_SEQ_DEDUPE
    schema_catchup.PERF_DOC_SEQ_DEDUPE = "SELECT 1"
    try:
        asyncio.run(init_db())
        assert UNIQUE not in _schema()[1]
        assert db_engine.perf_doc_seq_index is False
    finally:
        schema_catchup.PERF_DOC_SEQ_DEDUPE = prior
    asyncio.run(init_db())
    assert db_engine.perf_doc_seq_index is True and UNIQUE in _schema()[1]


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _alembic(url: str, fn, rev: str) -> None:
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(_cfg(), rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def case_migration_single_head():
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV


def case_migration_upgrade_dedupes_and_downgrades():
    with tempfile.TemporaryDirectory(prefix="perf_v2_migration_") as tmp:
        path = Path(tmp) / "old.db"
        url = f"sqlite:///{path}"
        engine = sa.create_engine(url)
        Base.metadata.create_all(engine)
        engine.dispose()
        _strip_v2(path)
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        c = sqlite3.connect(str(path))
        try:
            c.executemany(
                "INSERT INTO perf_events (id, tab_id, op_id, kind, phase, client_ts_ms, received_at, doc_id, seq) "
                "VALUES (?, 't', 'o', 'k', 'open', 1, CURRENT_TIMESTAMP, ?, ?)", [(1, DOC, 1), (2, DOC, 2)])
            c.commit()
        finally:
            c.close()
        cols, idx = _schema(path)
        assert COLS <= cols and INDEXES <= set(idx), (cols, idx)
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        cols, idx = _schema(path)
        assert not COLS & cols and not INDEXES & set(idx), (cols, idx)
        c = sqlite3.connect(str(path))
        try:
            c.execute("ALTER TABLE perf_events ADD COLUMN doc_id VARCHAR(36)")
            c.execute("ALTER TABLE perf_events ADD COLUMN seq INTEGER")
            c.execute("UPDATE perf_events SET doc_id = ?, seq = 1", (DOC,))
            c.commit()
        finally:
            c.close()
        _alembic(url, command.upgrade, REV)
        c = sqlite3.connect(str(path))
        try:
            assert [r[0] for r in c.execute("SELECT id FROM perf_events ORDER BY id")] == [2]
        finally:
            c.close()
        assert UNIQUE in _schema(path)[1]


def _age(hours: float) -> datetime:
    return NOW - timedelta(hours=hours)


def case_evictor_drops_by_class_and_keeps_within_retention():
    _reset()
    _add({"id": 1, "kind": "frame", "received_at": _age(73)},
         {"id": 2, "kind": "scroll", "received_at": _age(71)},
         {"id": 3, "kind": "chat.open", "received_at": _age(6 * 24)},
         {"id": 4, "kind": "chat.open", "received_at": _age(8 * 24)},
         {"id": 5, "kind": "input", "received_at": _age(100)},
         {"id": 6, "kind": "chat.open", "received_at": _age(0)})
    asyncio.run(diag_api._perflog_sweep())
    assert _ids() == [2, 3, 6], _ids()


def case_short_normal_retention_never_cuts_bulk_below_72h():
    _reset()
    _add({"id": 1, "kind": "frame", "received_at": _age(30)},
         {"id": 2, "kind": "chat.open", "received_at": _age(30)},
         {"id": 3, "kind": "chat.open", "received_at": _age(0)})
    prior = diag_api._PERFLOG_RETAIN_S
    diag_api._PERFLOG_RETAIN_S = 86400
    try:
        asyncio.run(diag_api._perflog_sweep())
    finally:
        diag_api._PERFLOG_RETAIN_S = prior
    assert _ids() == [1, 3], _ids()


def case_evictor_selects_use_an_index_and_deletes_go_by_id():
    _reset()
    _add(*({"id": i, "kind": ("frame", "chat.open")[i % 2], "received_at": _age(200 * 24)} for i in range(1, 6)),
         *({"id": i, "kind": ("frame", "chat.open")[i % 2], "received_at": _age(1)} for i in range(6, 12)))
    seen: list[tuple[str, tuple]] = []

    def spy(conn, cursor, statement, params, context, executemany):
        if "perf_events" in statement:
            seen.append((statement, tuple(params or ())))
    prior = diag_api._PERFLOG_ROW_CAP
    diag_api._PERFLOG_ROW_CAP = 1
    event.listen(engine.sync_engine, "before_cursor_execute", spy)
    try:
        asyncio.run(diag_api._perflog_sweep())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", spy)
        diag_api._PERFLOG_ROW_CAP = prior
    assert _ids() == [11], _ids()
    picks = [(q, p) for q, p in seen if q.lstrip().upper().startswith("SELECT") and "LIMIT" in q.upper()]
    deletes = [q for q, _ in seen if q.lstrip().upper().startswith("DELETE")]
    assert len(picks) >= 4 and deletes, seen
    assert all(" IN (" in q and "SELECT" not in q.upper().split("WHERE", 1)[1] for q in deletes), deletes
    c = sqlite3.connect(f"file:{PERF}?mode=ro", uri=True)
    try:
        for q, p in picks:
            plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q, p)]
            steps = [step for step in plan if "perf_events" in step]
            if "received_at <" in q or "kind = ?" in q:
                assert steps and all(st.startswith("SEARCH") and "INDEX" in st for st in steps), (q, plan)
            else:
                assert steps and all("INDEX ix_perf_events_received_at" in st for st in steps), (q, plan)
            assert not any("TEMP B-TREE" in step for step in plan), (q, plan)
    finally:
        c.close()


def case_evictor_cap_drops_oldest_bulk_first_in_chunks():
    _reset()
    _add(*({"id": i, "kind": "frame" if i % 2 else "chat.open", "received_at": _age(1)} for i in range(1, 11)))
    sleeps = []
    real_sleep = asyncio.sleep

    async def spy(s, *a, **k):
        sleeps.append(s)
        await real_sleep(0)
    prior = diag_api._PERFLOG_ROW_CAP, diag_api._PERFLOG_EVICT_CHUNK, diag_api.asyncio.sleep
    diag_api._PERFLOG_ROW_CAP, diag_api._PERFLOG_EVICT_CHUNK = 6, 2
    diag_api.asyncio.sleep = spy
    try:
        asyncio.run(diag_api._perflog_sweep())
        assert _ids() == [2, 4, 6, 8, 9, 10], _ids()
        assert len(sleeps) >= 1, sleeps
        diag_api._PERFLOG_ROW_CAP = 3
        asyncio.run(diag_api._perflog_sweep())
        assert _ids() == [6, 8, 10], _ids()
    finally:
        diag_api._PERFLOG_ROW_CAP, diag_api._PERFLOG_EVICT_CHUNK, diag_api.asyncio.sleep = prior


def case_evictor_never_deletes_the_newest_row():
    _reset()
    _add({"id": 1, "kind": "frame", "received_at": _age(200)},
         {"id": 2, "kind": "chat.open", "received_at": _age(300)},
         {"id": 3, "kind": "frame", "received_at": _age(400)})
    asyncio.run(diag_api._perflog_sweep())
    assert _ids() == [3], _ids()
    prior = diag_api._PERFLOG_ROW_CAP
    diag_api._PERFLOG_ROW_CAP = 0
    try:
        asyncio.run(diag_api._perflog_sweep())
    finally:
        diag_api._PERFLOG_ROW_CAP = prior
    assert _ids() == [3], _ids()


def case_evictor_runs_every_ten_minutes():
    assert diag_api._PERFLOG_EVICT_INTERVAL_S == 600
    assert diag_api._PERFLOG_EVICT_CHUNK == 5000 and diag_api._PERFLOG_ROW_CAP == 2_500_000


def _recent(client, **q):
    r = client.get("/admin/perflog/recent", params={"limit": 2000, **q})
    assert r.status_code == 200, r.text
    return sorted(e["id"] for e in r.json()["list"])


def case_recent_filters_narrow_the_result():
    _reset()
    _add({"id": 1, "chatter_id": "c1", "employee_id": 7, "account_id": A, "client_ts_ms": 1000},
         {"id": 2, "chatter_id": "c1", "employee_id": 8, "account_id": B, "client_ts_ms": 2000},
         {"id": 3, "chatter_id": "c2", "employee_id": 7, "account_id": A, "client_ts_ms": 3000})
    assert _recent(MASTER) == [1, 2, 3]
    assert _recent(MASTER, chatter_id="c1") == [1, 2]
    assert _recent(MASTER, employee_id=7) == [1, 3]
    assert _recent(MASTER, account_id=B) == [2]
    assert _recent(MASTER, from_ms=2000) == [2, 3]
    assert _recent(MASTER, to_ms=2000) == [1]
    assert _recent(MASTER, chatter_id="c1", from_ms=1500, to_ms=2500) == [2]
    assert MASTER.get("/admin/perflog/recent", params={"limit": 2001}).status_code == 422
    for bad in ({"from_ms": 2 ** 63}, {"to_ms": -1}, {"employee_id": 2 ** 63}, {"chatter_id": "x" * 65}):
        assert MASTER.get("/admin/perflog/recent", params=bad).status_code == 422, bad


def case_recent_explicit_bounds_skip_the_one_hour_default():
    _reset()
    _add({"id": 1, "client_ts_ms": 1000, "received_at": _age(5)},
         {"id": 2, "client_ts_ms": 2000, "received_at": _age(0)})
    assert _recent(MASTER) == [2]
    assert _recent(MASTER, from_ms=0) == [1, 2]
    assert _recent(MASTER, to_ms=1500) == [1]
    assert _recent(MASTER, from_ms=0, since_minutes=60) == [2]


def case_meta_never_keeps_typed_names_cells_or_free_rids():
    words = "Sentinel_Q7"
    assert diag_api.perflog_clean_meta("input", {"name": words, "durationMs": 250}) == {"durationMs": 250}
    assert diag_api.perflog_clean_meta("input", {"name": "role:button"})["name"] == "role:button"
    assert diag_api.perflog_clean_meta("input", {"name": "button"}) == {}
    assert "cell" not in diag_api.perflog_clean_meta("inbox.creator", {"cell": words, "outcome": "rows"})
    assert diag_api.perflog_clean_meta("chat.send", {"rid": words}) == {}
    assert diag_api.perflog_clean_meta("chat.send", {"rid": "a1b2c3d4e5"}) == {"rid": "a1b2c3d4e5"}
    assert diag_api.perflog_clean_meta("chat.send", {"rid": "a" * 17}) == {}


def case_recent_refuses_non_master():
    for client in (OWNER_A, CHATTER_A):
        assert client.get("/admin/perflog/recent").status_code in (401, 403)


def _plan(sql: str) -> str:
    c = sqlite3.connect(f"file:{PERF}?mode=ro", uri=True)
    try:
        return " | ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql))
    finally:
        c.close()


def case_named_reads_use_an_index():
    chatter = _plan("SELECT id FROM perf_events WHERE chatter_id = 'c1' AND client_ts_ms >= 1 AND client_ts_ms < 9")
    creator = _plan("SELECT id FROM perf_events WHERE account_id = 'a' AND client_ts_ms >= 1 AND client_ts_ms < 9")
    assert "ix_perf_events_chatter_ts" in chatter and "SCAN perf_events" not in chatter, chatter
    assert "ix_perf_events_acct_ts" in creator and "SCAN perf_events" not in creator, creator


_harness.run()
