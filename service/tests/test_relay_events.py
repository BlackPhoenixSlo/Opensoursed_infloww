#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select, text  # noqa: E402

import deploy_notice  # noqa: E402
import relay_events  # noqa: E402
import server  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Base, RelayEvent  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0162_perf_events_chatter", "0163_relay_events"
LOCAL = TestClient(server.app, client=("127.0.0.1", 50123))


def _reset() -> None:
    relay_events._term_at = None
    deploy_notice._notice = None

    async def go():
        async with get_session() as s:
            await s.execute(delete(RelayEvent))
    asyncio.run(go())


def _rows() -> list[RelayEvent]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(RelayEvent).order_by(RelayEvent.id))).scalars())
    return asyncio.run(go())


def _wait_kinds(want: list[str], within_s: float = 5) -> list[RelayEvent]:
    end = time.monotonic() + within_s
    rows = _rows()
    while sorted(x.kind for x in rows) != sorted(want) and time.monotonic() < end:
        time.sleep(0.05)
        rows = _rows()
    return rows


def _hook(hooks, name):
    return next(h for h in hooks if h.__name__ == name)


def case_announce_writes_notice_row_with_deadline():
    _reset()
    before = datetime.utcnow()
    r = LOCAL.post(deploy_notice.PATH, json={"in_s": 90})
    assert r.status_code == 200, r.text
    rows = _rows()
    assert [x.kind for x in rows] == ["notice"], [x.kind for x in rows]
    assert before <= rows[0].at <= datetime.utcnow()
    assert abs((rows[0].deadline_at - rows[0].at).total_seconds() - 90) < 2, (rows[0].at, rows[0].deadline_at)


def case_refused_announce_writes_nothing():
    _reset()
    assert TestClient(server.app, client=("10.0.0.7", 50123)).post(deploy_notice.PATH, json={"in_s": 60}).status_code == 403
    assert LOCAL.post(deploy_notice.PATH, json={"in_s": "x"}).status_code == 422
    assert _rows() == []


def case_boot_hook_runs_after_db_init_and_writes_boot_row():
    _reset()
    names = [h.__name__ for h in server.app.router.on_startup]
    assert names.index("_record_relay_boot") > names.index("_start_event_pumps"), names
    asyncio.run(_hook(server.app.router.on_startup, "_record_relay_boot")())
    assert [(x.kind, x.deadline_at) for x in _wait_kinds(["boot"])] == [("boot", None)]


def case_locked_db_never_holds_boot_or_drains_past_cap():
    _reset()
    lock = sqlite3.connect(str(_harness.DB_PATH), isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")
        t0 = time.monotonic()
        asyncio.run(_hook(server.app.router.on_startup, "_record_relay_boot")())
        boot_s = time.monotonic() - t0
        t0 = time.monotonic()
        asyncio.run(_hook(server.app.router.on_shutdown, "_record_relay_stop")())
        stop_s = time.monotonic() - t0
        lock.execute("COMMIT")
    finally:
        lock.close()
    assert boot_s < 0.5, boot_s
    assert stop_s < relay_events.STOP_WAIT_S + 0.5, stop_s
    assert sorted(x.kind for x in _wait_kinds(["boot", "stop"])) == ["boot", "stop"], [x.kind for x in _rows()]


def case_graceful_stop_writes_stop_row_at_term_time():
    _reset()
    names = [h.__name__ for h in server.app.router.on_shutdown]
    assert names.index("_record_relay_stop") < names.index("_stop_event_pumps"), names
    term = datetime.utcnow() - timedelta(seconds=7)
    relay_events.mark_term(term)
    asyncio.run(_hook(server.app.router.on_shutdown, "_record_relay_stop")())
    assert [(x.kind, x.at) for x in _rows()] == [("stop", term)]


def case_stop_without_sigterm_uses_now():
    _reset()
    before = datetime.utcnow()
    asyncio.run(relay_events.record_stop())
    rows = _rows()
    assert [x.kind for x in rows] == ["stop"] and rows[0].at >= before


def case_boot_prunes_old_rows():
    _reset()

    async def seed():
        async with get_session() as s:
            for age in (31, 1):
                s.add(RelayEvent(at=datetime.utcnow() - timedelta(days=age), kind="boot"))
    asyncio.run(seed())
    asyncio.run(relay_events.record("boot"))
    assert len(_rows()) == 2 and all(x.at > datetime.utcnow() - timedelta(days=2) for x in _rows())


def case_missing_table_never_raises():
    _reset()

    async def drop():
        async with get_session() as s:
            await s.execute(text("ALTER TABLE relay_events RENAME TO relay_events_gone"))

    async def back():
        async with get_session() as s:
            await s.execute(text("ALTER TABLE relay_events_gone RENAME TO relay_events"))
    asyncio.run(drop())
    try:
        asyncio.run(relay_events.record("boot"))
        assert LOCAL.post(deploy_notice.PATH, json={"in_s": 30}).status_code == 200
    finally:
        asyncio.run(back())


def case_thread_start_failure_never_escapes_hooks():
    _reset()
    real = relay_events.threading

    class Boom(real.Thread):
        def start(self):
            raise RuntimeError("can't start new thread")
    relay_events.threading = types.SimpleNamespace(Thread=Boom)
    try:
        asyncio.run(_hook(server.app.router.on_startup, "_record_relay_boot")())
        asyncio.run(_hook(server.app.router.on_shutdown, "_record_relay_stop")())
        assert LOCAL.post(deploy_notice.PATH, json={"in_s": 30}).status_code == 200
    finally:
        relay_events.threading = real
    assert _rows() == []


def case_stop_wait_bounded_with_executor_queue():
    _reset()
    real = relay_events.asyncio.to_thread

    async def queued(fn, *a):
        await asyncio.sleep(5)
        return fn(*a)
    relay_events.asyncio.to_thread = queued
    try:
        t0 = time.monotonic()
        asyncio.run(_hook(server.app.router.on_shutdown, "_record_relay_stop")())
        took = time.monotonic() - t0
    finally:
        relay_events.asyncio.to_thread = real
    assert took < relay_events.STOP_WAIT_S + 0.5, took


def _kind_refused(engine) -> bool:
    try:
        with engine.begin() as con:
            con.execute(sa.text("INSERT INTO relay_events (at, kind) VALUES ('2026-12-01 00:00:00', 'reboot')"))
    except sa.exc.IntegrityError:
        return True
    return False


def case_kind_check_constraint():
    with tempfile.TemporaryDirectory(prefix="relay_events_ck_") as tmp:
        engine = sa.create_engine(f"sqlite:///{Path(tmp) / 'ck.db'}")
        RelayEvent.__table__.create(engine)
        assert _kind_refused(engine)
        engine.dispose()


def case_row_has_no_free_text_columns():
    assert {c.name for c in RelayEvent.__table__.columns} == {"id", "at", "kind", "deadline_at"}


def _tables() -> set[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    finally:
        c.close()


def case_fresh_boot_has_table():
    assert {"relay_events", "ix_relay_events_at"} <= _tables()


def case_old_db_without_table_boots_with_table():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("DROP TABLE relay_events")
        c.commit()
    finally:
        c.close()
    assert "relay_events" not in _tables()
    asyncio.run(init_db())
    assert {"relay_events", "ix_relay_events_at"} <= _tables()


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
    with tempfile.TemporaryDirectory(prefix="relay_events_migration_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        engine = sa.create_engine(url)
        Base.metadata.create_all(engine)
        with engine.begin() as con:
            con.execute(sa.text("DROP TABLE relay_events"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(engine)
        assert {c["name"] for c in insp.get_columns("relay_events")} == {"id", "at", "kind", "deadline_at"}
        assert "ix_relay_events_at" in {i["name"] for i in insp.get_indexes("relay_events")}
        assert _kind_refused(engine)
        _alembic(url, command.downgrade, PREV)
        assert not sa.inspect(engine).has_table("relay_events")
        engine.dispose()


_harness.run()
