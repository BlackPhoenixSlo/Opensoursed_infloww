#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import logging  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import diag_api  # noqa: E402
import server  # noqa: E402,F401 — mounts the routes
from db.engine import get_session, init_db  # noqa: E402
from db.models import PerfEventRow  # noqa: E402

IDS = fx.seed_two_agencies()
MASTER = fx.login_owner("agency_master")
CHATTER_A = fx.login_chatter("chatter_a")
P_CHATTER = f"c:{IDS['chatter_a']}"
TAB = "0f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
DOC = "1f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
UNIQUE = "ux_perf_events_doc_seq"
db_engine = sys.modules["db.engine"]
PERF = db_engine.perf_db_path()
SERVICE = Path(__file__).resolve().parents[1]
COLS = {c.name for c in PerfEventRow.__table__.columns}
INDEXES = {ix.name for ix in PerfEventRow.__table__.indexes}


def _tables(path) -> set[str]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    finally:
        c.close()


def _schema(path) -> tuple[set[str], dict[str, int]]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return ({r[1] for r in c.execute("pragma table_info(perf_events)")},
                {r[1]: r[2] for r in c.execute("pragma index_list(perf_events)")})
    finally:
        c.close()


def _raw(path, *stmts, many=None) -> None:
    c = sqlite3.connect(str(path))
    try:
        for s in stmts:
            c.execute(s)
        if many:
            c.executemany(*many)
        c.commit()
    finally:
        c.close()


def _v2_batch(n: int = 3) -> dict:
    return {"tabId": TAB, "docId": str(uuid.uuid4()), "parentTabId": None, "principal": P_CHATTER,
            "sentAt": int(time.time() * 1000),
            "events": [{"v": 2, "kind": "chat.list", "opId": f"chat.list:{i}:a1", "phase": "requested",
                        "ts": 1_765_000_000_000 + i, "seq": i} for i in range(n)]}


def _ids_in(path) -> list[int]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return [r[0] for r in c.execute("SELECT id FROM perf_events ORDER BY id")]
    finally:
        c.close()


def _reset() -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(PerfEventRow))
            await s.commit()
    asyncio.run(go())


def _ids() -> list[int]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(PerfEventRow.id).order_by(PerfEventRow.id))).scalars())
    return asyncio.run(go())


def _plant_main_table(rows) -> None:
    c = sqlite3.connect(f"file:{PERF}?mode=ro", uri=True)
    try:
        ddl = [r[0] for r in c.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name = 'perf_events' AND sql IS NOT NULL ORDER BY type DESC")]
    finally:
        c.close()
    _raw(_harness.DB_PATH, *ddl, many=(
        "INSERT INTO perf_events (id, tab_id, op_id, kind, phase, client_ts_ms, received_at, doc_id, seq) "
        "VALUES (?, ?, 'chat.open:1:a', 'chat.open', 'open', 1, CURRENT_TIMESTAMP, ?, ?)", rows))


def case_perf_file_sits_next_to_the_db():
    assert db_engine.perf_db_path("sqlite+aiosqlite:////srv/oi/data/chatterly.db") == Path("/srv/oi/data/chatterly.perf_events.db")
    assert PERF is not None and PERF.parent == _harness.DB_PATH.parent and PERF != _harness.DB_PATH
    for url in ("sqlite+aiosqlite:///file:x?mode=memory&cache=shared&uri=true", "sqlite:///:memory:", "sqlite://",
                "postgresql+asyncpg://u@h/db"):
        assert db_engine.perf_db_path(url) is None, url


def case_fresh_db_keeps_perf_events_only_in_the_perf_file():
    with tempfile.TemporaryDirectory(prefix="perf_own_file_") as tmp:
        db = Path(tmp) / "chatterly.db"
        env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}"}
        subprocess.run([sys.executable, "-c", "import asyncio; from db.engine import init_db; asyncio.run(init_db())"],
                       cwd=SERVICE, env=env, check=True, timeout=120)
        perf = Path(tmp) / "chatterly.perf_events.db"
        assert perf.exists(), sorted(p.name for p in Path(tmp).iterdir())
        cols, idx = _schema(perf)
        assert cols == COLS and set(idx) == INDEXES and len(idx) == 9 and idx[UNIQUE] == 1, (cols, idx)
        main = _tables(db)
        assert "perf_events" not in main and not any(n.startswith(("ix_perf_events", "ux_perf_events")) for n in main)
        assert "accounts" in main


def case_harness_db_has_perf_schema_in_the_perf_file():
    asyncio.run(init_db())
    cols, idx = _schema(PERF)
    assert cols == COLS and set(idx) == INDEXES, (cols, idx)
    assert "perf_events" not in _tables(_harness.DB_PATH)
    assert db_engine.perf_doc_seq_index is True


def case_old_db_rows_in_main_are_dropped_at_boot_and_the_stack_uses_the_perf_file():
    _reset()
    _plant_main_table([(1, TAB, DOC, 1), (2, TAB, DOC, 2)])
    assert "perf_events" in _tables(_harness.DB_PATH)
    assert _ids() == [1, 2]
    asyncio.run(init_db())
    main = _tables(_harness.DB_PATH)
    assert "perf_events" not in main and not any(n.startswith(("ix_perf_events", "ux_perf_events")) for n in main)
    assert db_engine.perf_doc_seq_index is True
    assert _ids() == []
    batch = _v2_batch()
    r = CHATTER_A.post("/admin/perflog/ingest", json=batch)
    assert r.status_code == 200 and r.json()["accepted"] == 3, r.text
    assert CHATTER_A.post("/admin/perflog/ingest", json=batch).json()["dup"] == 3
    assert len(_ids_in(PERF)) == 3 and "perf_events" not in _tables(_harness.DB_PATH)
    r = MASTER.get("/admin/perflog/recent", params={"limit": 2000})
    assert r.status_code == 200 and sorted(e["id"] for e in r.json()["list"]) == _ids_in(PERF), r.text
    _raw(PERF, "UPDATE perf_events SET received_at = '"
         + (datetime.utcnow() - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S") + "' WHERE id < (SELECT MAX(id) FROM perf_events)")
    asyncio.run(diag_api._perflog_sweep())
    assert len(_ids_in(PERF)) == 1


def case_duplicates_planted_in_the_perf_file_are_deduped_and_indexed():
    _reset()
    _raw(PERF, f"DROP INDEX IF EXISTS {UNIQUE}", many=(
        "INSERT INTO perf_events (id, tab_id, op_id, kind, phase, client_ts_ms, received_at, doc_id, seq) "
        "VALUES (?, ?, 'chat.open:1:a', 'chat.open', 'open', 1, CURRENT_TIMESTAMP, ?, ?)",
        [(10, TAB, DOC, 1), (11, TAB, DOC, 1), (12, TAB, DOC, 2), (13, TAB, None, None), (14, TAB, DOC, 2)]))
    assert db_engine.perf_doc_seq_index_ok(sa.inspect(db_engine.null_pool_sync_engine()), schema="perf") is False
    asyncio.run(init_db())
    assert _ids_in(PERF) == [10, 13, 14], _ids_in(PERF)
    assert _schema(PERF)[1][UNIQUE] == 1
    assert db_engine.perf_doc_seq_index is True


def case_drop_failure_logs_boot_continues_and_rows_keep_landing_in_main():
    _reset()
    _plant_main_table([(1, TAB, DOC, 1)])
    prior = db_engine.PERF_MAIN_DROP
    db_engine.PERF_MAIN_DROP = "DROP TABLE main.no_such_table"
    try:
        asyncio.run(init_db())
        assert "perf_events" in _tables(_harness.DB_PATH)
        assert db_engine.perf_doc_seq_index is True
        assert _ids() == [1]
    finally:
        db_engine.PERF_MAIN_DROP = prior
    asyncio.run(init_db())
    assert "perf_events" not in _tables(_harness.DB_PATH)


def case_drop_failure_on_an_old_main_table_repairs_it_and_v2_ingest_stores_there():
    _reset()
    _plant_main_table([(1, TAB, None, None)])
    _raw(_harness.DB_PATH, f"DROP INDEX {UNIQUE}", "ALTER TABLE perf_events DROP COLUMN seq")
    prior = db_engine.PERF_MAIN_DROP
    db_engine.PERF_MAIN_DROP = "DROP TABLE main.no_such_table"
    try:
        asyncio.run(init_db())
        cols, idx = _schema(_harness.DB_PATH)
        assert "seq" in cols and idx.get(UNIQUE) == 1, (cols, idx)
        assert db_engine.perf_doc_seq_index is True
        r = CHATTER_A.post("/admin/perflog/ingest", json=_v2_batch(2))
        assert r.status_code == 200 and r.json()["accepted"] == 2, r.text
        assert len(_ids_in(_harness.DB_PATH)) == 3
    finally:
        db_engine.PERF_MAIN_DROP = prior
    asyncio.run(init_db())
    assert "perf_events" not in _tables(_harness.DB_PATH)


def case_incomplete_perf_file_keeps_the_main_table_and_its_rows():
    _reset()
    _plant_main_table([(1, TAB, DOC, 1), (2, TAB, DOC, 2)])
    _raw(PERF, f"DROP INDEX {UNIQUE}", "ALTER TABLE perf_events DROP COLUMN phase", many=(
        "INSERT INTO perf_events (id, tab_id, op_id, kind, client_ts_ms, received_at, doc_id, seq) "
        "VALUES (?, ?, 'chat.open:1:a', 'chat.open', 1, CURRENT_TIMESTAMP, ?, ?)",
        [(50, TAB, DOC, 7), (51, TAB, DOC, 7)]))
    asyncio.run(init_db())
    assert "perf_events" in _tables(_harness.DB_PATH)
    assert _ids_in(_harness.DB_PATH) == [1, 2] and _ids() == [1, 2]
    assert db_engine.perf_doc_seq_index is True
    r = CHATTER_A.post("/admin/perflog/ingest", json=_v2_batch(2))
    assert r.status_code == 200 and r.json()["accepted"] == 2, r.text
    assert len(_ids_in(_harness.DB_PATH)) == 4 and _ids_in(PERF) == [50, 51]
    _raw(PERF, "DROP TABLE perf_events")
    asyncio.run(init_db())
    assert "perf_events" not in _tables(_harness.DB_PATH) and _schema(PERF)[1][UNIQUE] == 1


def case_pooled_connection_whose_attach_failed_attaches_on_a_later_checkout():
    prior = db_engine.PERF_DB
    db_engine._perf_attach_logged = True
    with tempfile.TemporaryDirectory(prefix="perf_pool_") as tmp:
        async def go():
            eng = db_engine._make_engine(f"sqlite+aiosqlite:///{tmp}/pool.db", True)
            try:
                async def look():
                    async with eng.connect() as c:
                        raw = await c.get_raw_connection()
                        names = {r[1] for r in (await c.exec_driver_sql("PRAGMA database_list")).all()}
                        return names, id(raw.driver_connection)
                db_engine.PERF_DB = Path(tmp)
                first, conn_a = await look()
                db_engine.PERF_DB = Path(tmp) / "pool.perf_events.db"
                second, conn_b = await look()
                return first, second, conn_a == conn_b
            finally:
                await eng.dispose()
        try:
            first, second, same = asyncio.run(go())
        finally:
            db_engine.PERF_DB = prior
        assert "perf" not in first and same, (first, same)
        assert "perf" in second, second


def case_corrupt_perf_file_keeps_control_up_logs_once_and_leaves_the_index_flag():
    seen: list[logging.LogRecord] = []

    class Catch(logging.Handler):
        def emit(self, record):
            if "not attached" in record.getMessage():
                seen.append(record)
    handler = Catch()
    logging.getLogger("of-relay.engine").addHandler(handler)
    prior = db_engine.PERF_DB
    db_engine._perf_attach_logged = False
    with tempfile.TemporaryDirectory(prefix="perf_corrupt_") as tmp:
        bad = Path(tmp) / "x.perf_events.db"
        bad.write_bytes(b"not a sqlite database " * 400)
        db_engine.PERF_DB = bad
        try:
            for _ in range(2):
                eng = db_engine.null_pool_sync_engine()
                with eng.begin() as c:
                    assert c.execute(sa.text("SELECT 1")).scalar_one() == 1
                    c.execute(sa.text("CREATE TABLE main.perf_attach_probe (x)"))
                    c.execute(sa.text("DROP TABLE main.perf_attach_probe"))
                eng.dispose()
            assert len(seen) == 1, seen
            assert db_engine.perf_doc_seq_index is True
        finally:
            db_engine.PERF_DB = prior
            logging.getLogger("of-relay.engine").removeHandler(handler)


CORRUPT_BOOT = """
import asyncio, os, sys
from pathlib import Path
from fastapi.testclient import TestClient
from db.engine import get_session, init_db
from db.models import User
import server
eng_mod = sys.modules["db.engine"]
asyncio.run(init_db())
assert eng_mod.perf_doc_seq_index is False

async def seed():
    async with get_session() as s:
        s.add(User(id="bootuser", username="bootuser", password="boot-pass-1234", is_admin=True))
        await s.commit()
asyncio.run(seed())
client = TestClient(server.app)
assert client.post("/auth/login", json={"username": "bootuser", "password": "boot-pass-1234"}).status_code == 200
r = client.post("/admin/perflog/ingest", json={"tabId": os.environ["TAB"], "docId": os.environ["DOC"],
    "principal": "u:bootuser", "sentAt": 1, "events": [{"v": 2, "kind": "chat.list", "opId": "chat.list:1:a1",
    "phase": "requested", "ts": 1, "seq": 1}]})
assert r.status_code == 503, r.text
perf = Path(os.environ["PERF"])
assert perf.read_bytes().startswith(b"not a sqlite database")
perf.unlink()
with eng_mod.null_pool_sync_engine().connect() as c:
    assert "perf" in {row[1] for row in c.exec_driver_sql("PRAGMA database_list")}
"""


def case_boot_with_a_corrupt_perf_file_completes_and_ingest_answers_503():
    with tempfile.TemporaryDirectory(prefix="perf_corrupt_boot_") as tmp:
        db = Path(tmp) / "chatterly.db"
        perf = Path(tmp) / "chatterly.perf_events.db"
        junk = b"not a sqlite database " * 400
        perf.write_bytes(junk)
        env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
               "PERF": str(perf), "TAB": TAB, "DOC": DOC}
        r = subprocess.run([sys.executable, "-c", CORRUPT_BOOT], cwd=SERVICE,
                           env=env, capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, "\n".join(r.stderr.splitlines()[-25:])
        assert "perf_events" not in _tables(db) and "accounts" in _tables(db)
        assert "perf_events" not in _tables(perf)


MEMORY_BOOT = """
import asyncio, os, sqlite3, sys
anchor = sqlite3.connect(os.environ["MEM_URI"], uri=True)
from fastapi.testclient import TestClient
from db.engine import init_db, perf_db_path
import server
assert perf_db_path() is None
asyncio.run(init_db())
from db.engine import get_session
from db.models import User

async def seed():
    async with get_session() as s:
        s.add(User(id="memuser", username="memuser", password="mem-pass-1234", is_admin=True))
        await s.commit()
asyncio.run(seed())
client = TestClient(server.app)
assert client.post("/auth/login", json={"username": "memuser", "password": "mem-pass-1234"}).status_code == 200
tab = "0f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
r = client.post("/admin/perflog/ingest", json={"tabId": tab, "events": [
    {"opId": "chat.open:1:a", "kind": "chat.open", "phase": "open", "ts": 1, "tabId": tab}]})
assert r.status_code == 200 and r.json()["inserted"] == 1, r.text
assert anchor.execute("SELECT count(*) FROM main.perf_events").fetchone()[0] == 1
"""


def case_memory_url_boots_with_perf_events_in_main_and_ingest_stores_a_row():
    name = f"perf_mem_{uuid.uuid4().hex}"
    uri = f"file:{name}?mode=memory&cache=shared"
    env = {**os.environ, "MEM_URI": uri, "DATABASE_URL": f"sqlite+aiosqlite:///{uri}&uri=true",
           "CHATTERLY_DB_URL": f"sqlite:///{uri}&uri=true"}
    r = subprocess.run([sys.executable, "-c", MEMORY_BOOT], cwd=SERVICE, env=env, capture_output=True, text=True,
                       timeout=180)
    assert r.returncode == 0, "\n".join(r.stderr.splitlines()[-25:])


def case_read_only_engine_reads_the_perf_file_and_cannot_write():
    _reset()
    _raw(PERF, "INSERT INTO perf_events (id, tab_id, op_id, kind, phase, client_ts_ms, received_at) "
         "VALUES (5, 't', 'o', 'k', 'open', 1, CURRENT_TIMESTAMP)")
    eng = db_engine.read_only_sync_engine()
    with eng.connect() as c:
        assert [r[0] for r in c.execute(sa.text("SELECT id FROM perf_events"))] == [5]
        try:
            c.execute(sa.text("DELETE FROM perf_events"))
        except sa.exc.OperationalError as e:
            assert "readonly" in str(e).replace(" ", "").lower(), e
        else:
            raise AssertionError("read-only engine wrote to perf_events")


_harness.run()
