from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event

_ROOT = Path(__file__).resolve().parents[2]
_SERVICE = _ROOT / "service"
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_SERVICE))

_TMP = tempfile.TemporaryDirectory()
_DB = Path(_TMP.name) / "ndb_queue_unsent.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_DB}"
os.environ["CHATTERLY_TEST_MODE"] = "1"

from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Base, Message  # noqa: E402
import messages_unsent  # noqa: E402

PREV = "0177_ndb_retention_sweep_indexes"
REV = "0178_ndb_messages_queue_unsent_index"
IX = "ix_messages_queue_unsent"
MIGRATIONS = _SERVICE / "db" / "migrations"


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _alembic(url: str, fn, rev: str) -> None:
    prior = os.environ.get("CHATTERLY_DB_URL")
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(_cfg(), rev)
    finally:
        if prior is None:
            os.environ.pop("CHATTERLY_DB_URL", None)
        else:
            os.environ["CHATTERLY_DB_URL"] = prior


def _explain(db_path: Path, sql: str, params) -> list[str]:
    con = sqlite3.connect(db_path)
    try:
        return [r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()]
    finally:
        con.close()


def _test_migration() -> None:
    script = ScriptDirectory.from_config(_cfg())
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV

    with tempfile.TemporaryDirectory(prefix="ndb_qu_mig_") as tmp:
        url = f"sqlite:///{Path(tmp) / 'old.db'}"
        eng = sa.create_engine(url)
        Base.metadata.create_all(eng)
        with eng.begin() as con:
            con.execute(sa.text(f"DROP INDEX {IX}"))
        _alembic(url, command.stamp, PREV)
        _alembic(url, command.upgrade, REV)
        assert IX in {i["name"] for i in sa.inspect(eng).get_indexes("messages")}
        _alembic(url, command.upgrade, REV)
        _alembic(url, command.downgrade, PREV)
        assert IX not in {i["name"] for i in sa.inspect(eng).get_indexes("messages")}
        eng.dispose()


async def _test_plan_and_parity() -> None:
    await init_db()
    aid = "acct_ndb_unsent"
    sent_at = datetime(2026, 12, 10, 12, 0, 0)
    now = datetime.utcnow()

    async with get_session() as s:
        s.add(Account(id=aid, nickname="NDB Unsent"))
        s.add_all([
            Message(
                account_id=aid, fan_id=1, message_id=101, direction="out",
                body="hello blast", created_at=sent_at + timedelta(seconds=20),
                is_unsent=False,
            ),
            Message(
                account_id=aid, fan_id=2, message_id=102, direction="out",
                body="late copy", created_at=sent_at + timedelta(hours=3),
                raw_json=json.dumps({"queueId": 777}), is_unsent=False,
            ),
            Message(
                account_id=aid, fan_id=3, message_id=103, direction="out",
                body="hello blast", created_at=sent_at + timedelta(hours=3),
                is_unsent=False,
            ),
            Message(
                account_id=aid, fan_id=4, message_id=104, direction="out",
                body="no stamp", created_at=now - timedelta(hours=2),
                raw_json=json.dumps({"queueId": 888}), is_unsent=False,
            ),
        ])

    captured: list[tuple[str, object]] = []

    def _on_exec(_conn, _cursor, stmt, params, _ctx, _em):
        if "FROM messages" in stmt and stmt.lstrip().upper().startswith("SELECT"):
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        flipped1, _ = await messages_unsent.mark_queue_copies_unsent(
            aid, 777, body="hello blast", sent_at=sent_at, reason="test:sent",
        )
        assert flipped1 == 2, f"expected window body + late queueId copy flipped, got {flipped1}"
        assert len(captured) == 1, f"expected 1 SELECT, got {len(captured)}"
        plan1 = _explain(_DB, *captured[0])
        joined1 = " | ".join(plan1)
        assert "ix_messages_dir_created" in joined1 and "created_at>?" in joined1 and "created_at<?" in joined1, plan1
        assert IX in joined1, plan1

        captured.clear()
        flipped2, _ = await messages_unsent.mark_queue_copies_unsent(
            aid, 888, body=None, sent_at=None, reason="test:none",
        )
        assert flipped2 == 1, f"expected 1 sent_at=None queueId copy flipped, got {flipped2}"
        assert len(captured) == 1, f"expected 1 SELECT, got {len(captured)}"
        plan2 = _explain(_DB, *captured[0])
        assert any(IX in p for p in plan2), plan2
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

    con = sqlite3.connect(_DB)
    try:
        rows = dict(con.execute(
            "SELECT message_id, is_unsent FROM messages WHERE account_id = ?", (aid,)
        ).fetchall())
        assert rows == {101: 1, 102: 1, 103: 0, 104: 1}, rows
    finally:
        con.close()


def main() -> None:
    asyncio.run(_test_plan_and_parity())
    _test_migration()
    print("test_ndb_messages_queue_unsent: all cases passed")


if __name__ == "__main__":
    main()
