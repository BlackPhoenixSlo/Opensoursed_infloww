#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import event  # noqa: E402

import auth  # noqa: E402
import server  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Base, Chat, Message  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0199_of_stats_daily_new_fans"
REV = "0200_ndb_ai_replies_index"
INDEX = "ix_messages_full_ai_reply"
A1, A2 = "ndb_ai_a", "ndb_ai_b"


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add_all([Account(id=A1, nickname="AI A"), Account(id=A2, nickname="AI B")])
            for i in range(1, 30):
                aid = A1 if i % 2 else A2
                at = now - timedelta(minutes=i)
                s.add(Chat(account_id=aid, fan_id=1000 + i, last_message_id=i * 10, last_message_at=at))
                s.add(Message(
                    account_id=aid, fan_id=1000 + i, message_id=i * 10, direction="out",
                    body="normal", created_at=at, automation_kind=None,
                ))
            for i in (1, 2, 3):
                aid = A1 if i % 2 else A2
                at = now - timedelta(minutes=i)
                s.add(Message(
                    account_id=aid, fan_id=1000 + i, message_id=9000 + i, direction="out",
                    body="ai", created_at=at, automation_kind="full_ai_chat",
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


_seed()


def _shuffled_plans(queries, orders: int = 40):
    with contextlib.closing(sqlite3.connect(":memory:")) as m:
        with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as src:
            src.backup(m)
        indexes = sorted(m.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'messages' AND sql IS NOT NULL"))
        rng = random.Random(7)
        for _ in range(orders):
            rng.shuffle(indexes)
            for name, _sql in indexes:
                m.execute(f"DROP INDEX {name}")
            for _name, sql in indexes:
                m.execute(sql)
            m.execute("PRAGMA analysis_limit=400")
            m.execute("ANALYZE")
            for sql, params in queries:
                yield [r[3] for r in m.execute(f"EXPLAIN QUERY PLAN {sql}", tuple(params))]


def case_recent_ai_replies_uses_covering_partial_index_in_any_index_order():
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM messages" in stmt and "automation_kind" in stmt:
            captured.append((stmt, params))

    for aid in (A1, None):
        captured.clear()
        tok = auth._request_user.set(auth.AuthedUser("u-ai", "ai_owner", frozenset({A1, A2})))
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        try:
            res = asyncio.run(server.admin_chats_recent(limit=25, account_id=aid, ai_replies=True))
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
            auth._request_user.reset(tok)
        assert res["list"], f"expected ai_replies rows for account_id={aid}"
        assert captured, f"no ai_replies query captured for account_id={aid}"
        for plan in _shuffled_plans(captured):
            assert any(INDEX in line and "COVERING" in line for line in plan), (aid, plan)
            assert not any("ix_messages_dir_created" in line for line in plan), (aid, plan)


def case_boot_adds_index_and_migration_roundtrip():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        ix = {r[1] for r in c.execute("PRAGMA index_list(messages)")}
    finally:
        c.close()
    assert INDEX in ix, ix

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads

    with tempfile.TemporaryDirectory(prefix="ndb_ai_mig_") as td:
        url = f"sqlite:///{Path(td) / 'old.db'}"
        e = sa.create_engine(url)
        Base.metadata.create_all(e)
        with e.begin() as conn:
            conn.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX}"))

        prev_url = os.environ.get("CHATTERLY_DB_URL")
        os.environ["CHATTERLY_DB_URL"] = url
        try:
            command.stamp(cfg, PREV)
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("messages")}
            command.downgrade(cfg, PREV)
            assert INDEX not in {i["name"] for i in sa.inspect(e).get_indexes("messages")}
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("messages")}
        finally:
            if prev_url is None:
                os.environ.pop("CHATTERLY_DB_URL", None)
            else:
                os.environ["CHATTERLY_DB_URL"] = prev_url
        e.dispose()


_harness.run(
    case_recent_ai_replies_uses_covering_partial_index_in_any_index_order,
    case_boot_adds_index_and_migration_roundtrip,
)
