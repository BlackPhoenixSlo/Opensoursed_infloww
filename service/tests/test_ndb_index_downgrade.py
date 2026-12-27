#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from db.engine import init_db

REPLACED = {
    "0206_messages_dir_created_fan": (
        "ix_messages_dir_created_fan", "ix_messages_dir_created",
        "messages (account_id, direction, created_at)"),
    "0207_messages_script_sales": (
        "ix_messages_script_sales", "ix_messages_saved_reply",
        "messages (account_id, saved_reply_id) WHERE saved_reply_id IS NOT NULL"),
    "0209_tx_uncleared": (
        "ix_tx_uncleared", "ix_tx_status_occurred",
        "transactions (status, occurred_at)"),
    "0210_messages_automation_sent": (
        "ix_messages_automation_sent", "ix_messages_automation_kind",
        "messages (account_id, automation_kind, created_at) WHERE automation_kind IS NOT NULL"),
}


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "db/migrations"))
    return cfg


def _indexes() -> dict[str, str]:
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        return {n: sql.split(" ON ", 1)[1].replace('"', "")
                for n, sql in con.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    finally:
        con.close()


def _assert_only_new() -> None:
    live = _indexes()
    for rev, (new, old, _ddl) in REPLACED.items():
        assert new in live and old not in live, (rev, new in live, old in live)


def case_downgrade_brings_the_replaced_index_back() -> None:
    revs = list(REPLACED)
    asyncio.run(init_db())
    _assert_only_new()
    command.stamp(_cfg(), revs[-1])
    command.downgrade(_cfg(), ScriptDirectory.from_config(_cfg()).get_revision(revs[0]).down_revision)
    live = _indexes()
    for rev, (new, old, ddl) in REPLACED.items():
        assert new not in live, (rev, new)
        assert live.get(old) == ddl, (rev, old, live.get(old))


def case_next_start_swaps_to_the_new_index_again() -> None:
    asyncio.run(init_db())
    _assert_only_new()


def main() -> int:
    for case in (case_downgrade_brings_the_replaced_index_back, case_next_start_swaps_to_the_new_index_again):
        case()
        print(f"[ok] {case.__name__}")
    print("all cases passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
