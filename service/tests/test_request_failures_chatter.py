#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import request_failures  # noqa: E402
import server  # noqa: E402 — mounts the routes
from db.engine import get_session, init_db  # noqa: E402
from db.models import Base, RequestFailure  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
CHATTER_A = fx.login_chatter("chatter_a")
CHATTER_B = fx.login_chatter("chatter_b")
OWNER_A = fx.login_owner("agency_a_owner")
FROZEN = datetime(2026, 12, 9, 12, 0, 30)
FAR = datetime(2100, 1, 1)
MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0164_perf_events_v2", "0165_request_failures_chatter"
INDEX = "ix_request_failures_chatter_last"


async def _boom_write():
    raise HTTPException(status_code=409, detail="send refused")

server.app.add_api_route("/admin/__rfc_boom", _boom_write, methods=["POST"])


def _reset() -> None:
    request_failures._now = lambda: FROZEN
    request_failures._last_flush = time.monotonic()
    request_failures._buckets.clear()

    async def go():
        async with get_session() as s:
            await s.execute(delete(RequestFailure))
    asyncio.run(go())


def _failures() -> list[RequestFailure]:
    asyncio.run(request_failures.flush(before=FAR))

    async def go():
        async with get_session() as s:
            return list((await s.execute(select(RequestFailure).order_by(RequestFailure.id))).scalars())
    return asyncio.run(go())


def case_chatter_failure_stamps_own_chatter_id_owner_gets_null():
    _reset()
    assert CHATTER_A.post("/admin/__rfc_boom", headers={"X-Account-Id": A}).status_code == 409
    assert OWNER_A.post("/admin/__rfc_boom", headers={"X-Account-Id": A}).status_code == 409
    got = sorted((f.chatter_id or "", f.status) for f in _failures())
    assert got == [("", 409), (IDS["chatter_a"], 409)], got


def case_chatter_without_mirror_still_stamped():
    _reset()
    assert CHATTER_B.post("/admin/__rfc_boom").status_code == 409
    rows = _failures()
    assert [(f.chatter_id, f.employee_id) for f in rows] == [(IDS["chatter_b"], None)], [
        (f.chatter_id, f.employee_id) for f in rows]


def case_two_chatters_same_route_status_two_rows():
    _reset()
    assert CHATTER_A.post("/admin/__rfc_boom").status_code == 409
    assert CHATTER_B.post("/admin/__rfc_boom").status_code == 409
    got = sorted((f.chatter_id, f.path, f.status, f.count) for f in _failures())
    assert got == sorted([(IDS["chatter_a"], "/admin/__rfc_boom", 409, 1),
                          (IDS["chatter_b"], "/admin/__rfc_boom", 409, 1)]), got


def case_actor_requires_explicit_chatter_id():
    try:
        request_failures.FailureActor(None, "k", ("o",))
    except TypeError:
        return
    raise AssertionError("FailureActor without chatter_id must not default to NULL")


def _schema() -> tuple[set[str], set[str]]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(request_failures)")}
        idx = {r[1] for r in c.execute("PRAGMA index_list(request_failures)")}
        return cols, idx
    finally:
        c.close()


def case_boot_adds_column_and_index():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.execute("ALTER TABLE request_failures DROP COLUMN chatter_id")
        c.commit()
    finally:
        c.close()
    assert "chatter_id" not in _schema()[0]
    asyncio.run(init_db())
    cols, idx = _schema()
    assert "chatter_id" in cols and INDEX in idx, (cols, idx)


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


def case_migration_upgrade_and_downgrade():
    with tempfile.TemporaryDirectory(prefix="rf_chatter_migration_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        engine = sa.create_engine(url)
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            con.execute(sa.text(f"DROP INDEX {INDEX}"))
            con.execute(sa.text("ALTER TABLE request_failures DROP COLUMN chatter_id"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(engine)
        assert "chatter_id" in {c["name"] for c in insp.get_columns("request_failures")}
        ix = {i["name"]: i["column_names"] for i in insp.get_indexes("request_failures")}
        assert ix.get(INDEX) == ["chatter_id", "last_at"], ix
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(engine)
        assert "chatter_id" not in {c["name"] for c in insp.get_columns("request_failures")}
        assert INDEX not in {i["name"] for i in insp.get_indexes("request_failures")}
        engine.dispose()


_harness.run()
