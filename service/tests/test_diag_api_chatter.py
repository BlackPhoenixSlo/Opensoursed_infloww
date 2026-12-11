#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402,F401 — mounts the routes
from db.engine import get_session, init_db  # noqa: E402
from db.models import Base, Employee, PerfEventRow  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
CHATTER_A = fx.login_chatter("chatter_a")
CHATTER_AB = fx.login_chatter("chatter_ab")
OWNER_A = fx.login_owner("agency_a_owner")
TAB = "0f8e2c4a-1b3d-4e5f-9a7b-6c5d4e3f2a1c"
MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0161_request_failures", "0162_perf_events_chatter"
INDEX = "ix_perf_events_chatter"
INDEX_TS = "ix_perf_events_chatter_ts"
AS_A, AS_AB = f"chatter:{IDS['chatter_a']}", f"chatter:{IDS['chatter_ab']}"
AS_OWNER = f"user:{IDS['agency_a_owner']}"


def _reset() -> None:
    os.environ.pop("PERF_CAPTURE_OFF", None)

    async def go():
        async with get_session() as s:
            await s.execute(delete(PerfEventRow))
    asyncio.run(go())


def _rows() -> list[tuple]:
    async def go():
        async with get_session() as s:
            return [tuple(r) for r in (await s.execute(select(
                PerfEventRow.op_id, PerfEventRow.chatter_id, PerfEventRow.account_id, PerfEventRow.employee_id,
            ).order_by(PerfEventRow.id))).all()]
    return asyncio.run(go())


def _ev(op: str, meta=None) -> dict:
    return {"opId": op, "kind": "chat.open", "phase": "open", "ts": 1, "meta": meta}


def _post(client, *events, **body):
    r = client.post("/admin/perflog/ingest", json={"tabId": TAB, "events": list(events), **body})
    assert r.status_code == 200 and r.json()["ok"], r.text
    return r.json()


def case_two_owner_chatter_rows_carry_their_own_chatter_id():
    _reset()
    _post(CHATTER_AB, _ev("chat.open:1:ab", {"accountId": A}), _ev("chat.open:2:ab", {"accountId": B}), actor=AS_AB)
    _post(CHATTER_A, _ev("chat.open:3:a", {"accountId": A}), actor=AS_A)
    rows = [(op, c, acc) for op, c, acc, _e in _rows()]
    assert rows == [
        ("chat.open:1:ab", IDS["chatter_ab"], A),
        ("chat.open:2:ab", IDS["chatter_ab"], B),
        ("chat.open:3:a", IDS["chatter_a"], A)], rows


def case_chatter_never_files_under_another_agency_creator():
    _reset()
    _post(CHATTER_A, _ev("chat.open:1:x", {"accountId": B}), accountId=B, actor=AS_A)
    rows = [(c, acc) for _op, c, acc, _e in _rows()]
    assert rows == [(IDS["chatter_a"], None)], rows


def case_owner_row_has_null_chatter_and_owner_employee():
    _reset()
    _post(OWNER_A, _ev("chat.open:1:o", {"accountId": A}), actor=AS_OWNER)

    async def owner_employee():
        async with get_session() as s:
            return (await s.execute(select(Employee.id).where(
                Employee.chatter_id == f"owner:{IDS['agency_a_owner']}"))).scalars().all()
    rows = _rows()
    assert [(c, acc) for _op, c, acc, _e in rows] == [(None, A)], rows
    assert rows[0][3] is not None and rows[0][3] in asyncio.run(owner_employee()), rows


def case_capture_off_stores_nothing_and_answers_ok():
    _reset()
    os.environ["PERF_CAPTURE_OFF"] = "1"
    try:
        assert _post(CHATTER_AB, _ev("chat.open:1:off"), actor=AS_AB)["inserted"] == 0
        assert _post(OWNER_A, _ev("chat.open:2:off"), actor=AS_OWNER)["inserted"] == 0
    finally:
        os.environ.pop("PERF_CAPTURE_OFF", None)
    assert _rows() == []
    assert _post(CHATTER_AB, _ev("chat.open:3:on"), actor=AS_AB)["inserted"] == 1


def case_batch_from_another_signed_in_actor_is_dropped():
    _reset()
    assert _post(CHATTER_AB, _ev("chat.open:1:was_a", {"accountId": A}), actor=AS_A)["inserted"] == 0
    assert _post(OWNER_A, _ev("chat.open:2:was_a", {"accountId": A}), actor=AS_A)["inserted"] == 0
    assert _post(CHATTER_A, _ev("chat.open:3:was_owner", {"accountId": A}), actor=AS_OWNER)["inserted"] == 0
    assert _rows() == []
    assert _post(CHATTER_A, _ev("chat.open:4:a", {"accountId": A}), actor=AS_A)["inserted"] == 1
    assert [(op, c) for op, c, _acc, _e in _rows()] == [("chat.open:4:a", IDS["chatter_a"])]


def case_batch_without_actor_takes_the_session_chatter():
    _reset()
    assert _post(CHATTER_A, _ev("chat.open:1:old", {"accountId": A}))["inserted"] == 1
    assert _post(CHATTER_A, _ev("chat.open:2:unknown", {"accountId": A}), actor=None)["inserted"] == 1
    assert _post(OWNER_A, _ev("chat.open:3:owner", {"accountId": A}))["inserted"] == 1
    assert [(op, c, acc) for op, c, acc, _e in _rows()] == [
        ("chat.open:1:old", IDS["chatter_a"], A), ("chat.open:2:unknown", IDS["chatter_a"], A),
        ("chat.open:3:owner", None, A)]


def case_compose_forwards_the_kill_switch_to_the_relay():
    import yaml
    root = Path(__file__).resolve().parents[2]
    for path, service in (("docker-compose.yml", "openinflowwww-relay"), ("demo/docker-compose.yml", "demo-relay")):
        env = yaml.safe_load((root / path).read_text())["services"][service]["environment"]
        assert env.get("PERF_CAPTURE_OFF") == "${PERF_CAPTURE_OFF:-}", path


def _schema() -> tuple[set[str], set[str]]:
    c = sqlite3.connect(f"file:{_harness.perf_path(_harness.DB_PATH)}?mode=ro", uri=True)
    try:
        return ({r[1] for r in c.execute("pragma table_info(perf_events)")},
                {r[1] for r in c.execute("pragma index_list(perf_events)")})
    finally:
        c.close()


def case_fresh_boot_has_column_and_index():
    cols, idx = _schema()
    assert "chatter_id" in cols and INDEX in idx, (cols, idx)


def case_old_db_without_column_boots_with_column_and_index():
    c = sqlite3.connect(str(_harness.perf_path(_harness.DB_PATH)))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.execute(f"DROP INDEX IF EXISTS {INDEX_TS}")
        c.execute("ALTER TABLE perf_events DROP COLUMN chatter_id")
        c.commit()
    finally:
        c.close()
    assert "chatter_id" not in _schema()[0]
    asyncio.run(init_db())
    cols, idx = _schema()
    assert "chatter_id" in cols and INDEX in idx, (cols, idx)


def case_unstamped_legacy_db_gains_column_and_index_on_first_boot():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"ATTACH DATABASE '{_harness.perf_path(_harness.DB_PATH)}' AS perf")
        c.execute(f"DROP INDEX IF EXISTS perf.{INDEX}")
        c.execute(f"DROP INDEX IF EXISTS perf.{INDEX_TS}")
        c.execute("ALTER TABLE perf.perf_events DROP COLUMN chatter_id")
        c.execute("DROP TABLE alembic_version")
        c.commit()
    finally:
        c.close()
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
    with tempfile.TemporaryDirectory(prefix="perf_chatter_migration_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        engine = sa.create_engine(url)
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            con.execute(sa.text(f"DROP INDEX {INDEX}"))
            con.execute(sa.text(f"DROP INDEX {INDEX_TS}"))
            con.execute(sa.text("ALTER TABLE perf_events DROP COLUMN chatter_id"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(engine)
        assert "chatter_id" in {c["name"] for c in insp.get_columns("perf_events")}
        assert INDEX in {i["name"] for i in insp.get_indexes("perf_events")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(engine)
        assert "chatter_id" not in {c["name"] for c in insp.get_columns("perf_events")}
        assert INDEX not in {i["name"] for i in insp.get_indexes("perf_events")}
        engine.dispose()


_harness.run()
