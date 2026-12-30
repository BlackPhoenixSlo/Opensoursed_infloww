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
            "CREATE TABLE chatter_users (chatter_id TEXT, user_id TEXT, PRIMARY KEY (chatter_id, user_id));"
            "CREATE TABLE chatter_account_access (chatter_id TEXT, user_id TEXT, account_id TEXT, created_at TEXT);"
            "CREATE TABLE chatter_folder_access (chatter_id TEXT, account_id TEXT, folder_id INTEGER, folder_name TEXT, created_at TEXT);"
            "CREATE TABLE employee_account_access (employee_id TEXT, account_id TEXT);"
            "INSERT INTO users VALUES ('a', 0), ('b', 0), ('admin', 1);"
            "INSERT INTO accounts VALUES ('91', 0), ('92', 0);"
            "INSERT INTO user_accounts VALUES ('a', '91', ''), ('a', '92', '');"
            "INSERT INTO chatter_users VALUES ('ca', 'a'), ('cb', 'a'), ('kb', 'b'), ('dual', 'a'), ('dual', 'b');"
            "INSERT INTO chatter_account_access VALUES ('ca', 'a', '91', ''), ('ca', 'a', '92', ''),"
            " ('cb', 'a', '91', ''), ('kb', 'b', '91', '');"
            "INSERT INTO chatter_folder_access VALUES ('ca', '91', 10, 'f1', ''), ('dual', '91', 20, 'f2', '');"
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
        assert sorted(_rows(path, "SELECT chatter_id, account_id FROM chatter_account_access")) == [
            ("ca", "92"), ("kb", "91"),
        ]
        assert sorted(_rows(path, "SELECT chatter_id, user_id FROM chatter_users")) == [
            ("ca", "a"), ("dual", "a"), ("dual", "b"), ("kb", "b"),
        ]
        assert _rows(path, "SELECT chatter_id, folder_id FROM chatter_folder_access") == [("dual", 20)]
        assert _rows(path, "SELECT * FROM employee_account_access") == []
        assert sorted(_rows(path, "SELECT user_id FROM user_accounts WHERE account_id = '92'")) == [("a",), ("admin",)]


def test_transfer_unlinks_chatter_whose_last_restricted_creator_moved():
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            assert ct.transfer_displaced(db, "91", "b", take_held=True)[0] == "moved"
            db.commit()
        assert sorted(_rows(path, "SELECT chatter_id, user_id FROM chatter_users")) == [
            ("ca", "a"), ("dual", "a"), ("dual", "b"), ("kb", "b"),
        ]
        assert sorted(_rows(path, "SELECT chatter_id, account_id FROM chatter_account_access")) == [
            ("ca", "92"), ("kb", "91"),
        ]
        assert _rows(path, "SELECT chatter_id, folder_id FROM chatter_folder_access") == [("dual", 20)]


def test_proven_login_drops_co_owners_preserves_incoming_employees_shifts_and_revokes_old_shares():
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript(
                "CREATE TABLE employees (id INTEGER PRIMARY KEY, user_id TEXT);"
                "CREATE TABLE shifts (id INTEGER PRIMARY KEY, agency_user_id TEXT);"
                "CREATE TABLE shift_assignments (shift_id INTEGER, employee_id INTEGER, account_id TEXT);"
                "CREATE TABLE link_shares (id INTEGER PRIMARY KEY, account_id TEXT, created_by TEXT, revoked_at TEXT);"
                "INSERT INTO user_accounts VALUES ('b', '91', '');"
                "INSERT INTO employees VALUES (1, 'a'), (2, 'b');"
                "DELETE FROM employee_account_access;"
                "INSERT INTO employee_account_access VALUES (1, '91'), (2, '91');"
                "INSERT INTO shifts VALUES (10, 'a'), (20, 'b');"
                "INSERT INTO shift_assignments VALUES (10, 1, '91'), (20, 2, '91');"
                "INSERT INTO link_shares VALUES (1, '91', 'a', NULL), (2, '91', 'b', NULL);"
            )
            db.commit()
        outcome, displaced, newly_linked = ct.link_or_takeover(path, "91", "b", proven=True)
        assert (outcome, displaced, newly_linked) == ("moved", ["a"], False)
        assert _rows(path, "SELECT user_id FROM user_accounts WHERE account_id = '91'") == [("b",)]
        assert [str(r[0]) for r in _rows(path, "SELECT employee_id FROM employee_account_access WHERE account_id = '91'")] == ["2"]
        assert _rows(path, "SELECT shift_id FROM shift_assignments WHERE account_id = '91'") == [(20,)]
        shares = dict(_rows(path, "SELECT id, revoked_at IS NOT NULL FROM link_shares WHERE account_id = '91'"))
        assert shares == {1: 1, 2: 0}, shares
        assert not ct.can_paste(path, "91", "a")
        assert ct.can_paste(path, "91", "b")
        assert ct.can_paste(path, "91", "admin")
        assert ct.can_paste(path, "unheld", "a")


def test_changed_publishes_revocation_for_displaced_agencies():
    import events
    seen = []
    orig = events.publish_state
    events.publish_state = lambda kind, **kw: seen.append((kind, kw))
    try:
        ct.changed(displaced=["a", "c"], linked_user="b")
    finally:
        events.publish_state = orig
    assert ("assignment_changed", {"agency": "a"}) in seen
    assert ("permissions_changed", {"agency": "a"}) in seen
    assert ("assignment_changed", {"agency": "c"}) in seen
    assert ("assignment_changed", {"agency": "b"}) in seen


if __name__ == "__main__":
    _harness.run(
        test_single_box_link_drops_the_other_agency,
        test_transfer_unlinks_chatter_whose_last_restricted_creator_moved,
        test_proven_login_drops_co_owners_preserves_incoming_employees_shifts_and_revokes_old_shares,
        test_changed_publishes_revocation_for_displaced_agencies,
    )
