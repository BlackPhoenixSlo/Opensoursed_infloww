#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event

import read_cache
from automations import lifecycle_messages
from db.engine import engine, get_session, init_db
from db.models import Account, Base, ScrapeHistory, SkipList, SubscriberCrawl, SubscriberSnapshot

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0169_ndb_chats_recent_index"
REV = "0170_ndb_inbox_lookup_indexes"
SKIP_IX = "ix_skip_list_account_reason"
SNAP_SUB_IX = "ix_sub_snap_account_sub_at"
SCRAPE_IX = "ix_scrape_history_deferred"
AID = "ndb_inb_whale"


def _seed() -> datetime:
    now = datetime.utcnow().replace(microsecond=0)

    async def go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="Inbox Whale"))
            s.add(SubscriberCrawl(account_id=AID, crawled_at=now))
            for i in range(1, 201):
                s.add(SkipList(account_id=AID, fan_id=i, reason="opt_out" if i > 2 else "unreachable"))
                s.add(SubscriberSnapshot(
                    account_id=AID, fan_id=i,
                    subscribe_at=now - timedelta(days=i % 40),
                    expired_at=now + timedelta(days=5) if i <= 50 else now - timedelta(days=1),
                    renew_on=(i % 2 == 0),
                    seen_at=now,
                ))
                s.add(ScrapeHistory(
                    account_id=AID, fan_id=i, last_message_id=1000 + i,
                    history_deferred_at=now if i == 1 else None,
                ))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()
    return now


NOW = _seed()


def _plan(sql: str, params: tuple = ()) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        c.close()


def case_inbox_lookup_plans_use_covering_indexes():
    p_skip = _plan(
        "SELECT fan_id FROM skip_list WHERE account_id = ? AND reason IN (?, ?)",
        (AID, "unreachable", "bounced"),
    )
    assert any(SKIP_IX in line and "COVERING" in line for line in p_skip), p_skip

    since = (NOW - timedelta(days=30)).isoformat(sep=" ")
    until = (NOW + timedelta(days=1)).isoformat(sep=" ")
    p_sub = _plan(
        "SELECT account_id, fan_id, subscribe_at FROM subscriber_snapshot "
        "WHERE subscribe_at IS NOT NULL AND subscribe_at >= ? AND subscribe_at <= ? AND account_id IN (?)",
        (since, until, AID),
    )
    assert any(SNAP_SUB_IX in line and "COVERING" in line for line in p_sub), p_sub

    p_scrape = _plan(
        "SELECT fan_id FROM scrape_history WHERE account_id = ? AND history_deferred_at IS NOT NULL",
        (AID,),
    )
    assert any(SCRAPE_IX in line for line in p_scrape), p_scrape


def case_renew_off_filters_by_requested_fan_ids_and_preserves_cache():
    read_cache.invalidate_all()
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM subscriber_snapshot" in stmt and "renew_on" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        got = asyncio.run(lifecycle_messages.renew_off_fan_ids(AID, {1, 2, 3, 55}, NOW))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert got == {1, 3}, got
    assert len(captured) == 1, captured
    stmt, params = captured[0]
    assert "fan_id IN" in stmt, stmt
    p = _plan(stmt, tuple(params) if isinstance(params, (list, tuple)) else ())
    assert any("fan_id=?" in line for line in p), p

    captured.clear()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        got2 = asyncio.run(lifecycle_messages.renew_off_fan_ids(AID, {1, 2, 3, 55}, NOW))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert got2 == {1, 3} and not captured, captured


def case_boot_adds_indexes():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {SKIP_IX}")
        c.execute(f"DROP INDEX IF EXISTS {SNAP_SUB_IX}")
        c.execute(f"DROP INDEX IF EXISTS {SCRAPE_IX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        assert SKIP_IX in {r[1] for r in c.execute("PRAGMA index_list(skip_list)")}
        snap_ix = {r[1] for r in c.execute("PRAGMA index_list(subscriber_snapshot)")}
        assert SNAP_SUB_IX in snap_ix, snap_ix
        assert SCRAPE_IX in {r[1] for r in c.execute("PRAGMA index_list(scrape_history)")}
    finally:
        c.close()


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
    with tempfile.TemporaryDirectory(prefix="ndb_inb_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {SKIP_IX}"))
            con.execute(sa.text(f"DROP INDEX {SNAP_SUB_IX}"))
            con.execute(sa.text(f"DROP INDEX {SCRAPE_IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        insp = sa.inspect(eng)
        assert SKIP_IX in {i["name"] for i in insp.get_indexes("skip_list")}
        snap_ix = {i["name"] for i in insp.get_indexes("subscriber_snapshot")}
        assert SNAP_SUB_IX in snap_ix, snap_ix
        assert SCRAPE_IX in {i["name"] for i in insp.get_indexes("scrape_history")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        insp = sa.inspect(eng)
        assert SKIP_IX not in {i["name"] for i in insp.get_indexes("skip_list")}
        snap_ix = {i["name"] for i in insp.get_indexes("subscriber_snapshot")}
        assert SNAP_SUB_IX not in snap_ix, snap_ix
        assert SCRAPE_IX not in {i["name"] for i in insp.get_indexes("scrape_history")}
        eng.dispose()


_harness.run()
