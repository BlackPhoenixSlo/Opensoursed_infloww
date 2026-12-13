from __future__ import annotations

import _harness  # noqa: F401

import contextlib  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import creator_takeover as ct  # noqa: E402


def _db(path: str) -> None:
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript(
            "CREATE TABLE users (id TEXT PRIMARY KEY, is_admin INTEGER DEFAULT 0);"
            "CREATE TABLE accounts (id TEXT PRIMARY KEY, is_active_default INTEGER);"
            "CREATE TABLE user_accounts (user_id TEXT, account_id TEXT, created_at TEXT, PRIMARY KEY (user_id, account_id));"
            "CREATE TABLE chatter_account_access (chatter_id TEXT, user_id TEXT, account_id TEXT, created_at TEXT);"
            "CREATE TABLE employee_account_access (employee_id TEXT, account_id TEXT);"
            "INSERT INTO users VALUES ('a', 0), ('b', 0), ('admin', 1);"
            "INSERT INTO accounts VALUES ('91', 0), ('92', 0);"
            "INSERT INTO user_accounts VALUES ('a', '91', ''), ('a', '92', '');"
            "INSERT INTO chatter_account_access VALUES ('ca', 'a', '91', ''), ('ca', 'a', '92', '');"
            "INSERT INTO employee_account_access VALUES ('ea', '91');")
        db.commit()


def _rows(path: str, sql: str) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


def test_single_box_link_drops_the_other_agency():
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / "c.db")
        _db(path)
        assert not ct.drop_others(path, "91", "b")
        assert not ct.drop_others(path, "91", "admin")
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO user_accounts VALUES ('b', '91', ''), ('admin', '92', '')")
            db.commit()
        assert not ct.drop_others(path, "92", "admin")
        assert ct.drop_others(path, "91", "b")
        assert _rows(path, "SELECT user_id FROM user_accounts WHERE account_id = '91'") == [("b",)]
        assert _rows(path, "SELECT account_id FROM chatter_account_access") == [("92",)]
        assert _rows(path, "SELECT * FROM employee_account_access") == []
        assert sorted(_rows(path, "SELECT user_id FROM user_accounts WHERE account_id = '92'")) == [("a",), ("admin",)]
