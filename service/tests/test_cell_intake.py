from __future__ import annotations

import _harness  # noqa: F401

import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
import cell_mode  # noqa: E402
import creator_reservations as cr  # noqa: E402

PLACED, NEW = "900548100671225101", "900548100671225102"


@contextlib.contextmanager
def _cell(cell: str, intake: str | None, own: str = ""):
    with tempfile.TemporaryDirectory() as d:
        doc = {"generation": 1, "cells": {"s02": {"role": "data"}, "s03": {"role": "data"}},
               "accounts": {f"onlyfans:{PLACED}": "s03"}}
        if intake:
            doc["intake"] = intake
        p = Path(d) / "placement.json"
        p.write_text(json.dumps(doc))
        old = {k: os.environ.get(k) for k in ("OI_CELL_MAP", "OI_CELL_ID", "OI_ACCOUNTS")}
        os.environ.update(OI_CELL_MAP=str(p), OI_CELL_ID=cell, OI_ACCOUNTS=own)
        cell_mode._placed_cache = None
        try:
            yield
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            cell_mode._placed_cache = None


def test_intake_owns_unplaced_only():
    with _cell("s02", "s02"):
        assert cell_mode.is_intake()
        assert cell_mode.owned("onlyfans", NEW)
        assert not cell_mode.owned("onlyfans", PLACED)
    with _cell("s03", "s02", own=f"onlyfans:{PLACED}"):
        assert not cell_mode.is_intake()
        assert not cell_mode.owned("onlyfans", NEW)
        assert cell_mode.owned("onlyfans", PLACED)
    with _cell("s02", None):
        assert not cell_mode.is_intake() and not cell_mode.owned("onlyfans", NEW)


def test_intake_owned_ids_lists_local_unplaced():
    accounts.account_dir(NEW).mkdir(parents=True, exist_ok=True)
    accounts.account_dir(PLACED).mkdir(parents=True, exist_ok=True)
    accounts._IDS_CACHE = None
    with _cell("s02", "s02"):
        ids = cell_mode.owned_ids()
        assert NEW in ids and PLACED not in ids
    with _cell("s02", None):
        assert NEW not in cell_mode.owned_ids()


def _db(path: str) -> None:
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE users (id TEXT PRIMARY KEY, is_admin INTEGER DEFAULT 0);"
                         "CREATE TABLE accounts (id TEXT PRIMARY KEY, is_active_default INTEGER);"
                         "CREATE TABLE user_accounts (user_id TEXT, account_id TEXT, created_at TEXT,"
                         " PRIMARY KEY (user_id, account_id));"
                         "CREATE TABLE chatter_account_access (chatter_id TEXT, user_id TEXT, account_id TEXT,"
                         " created_at TEXT);"
                         "INSERT INTO users VALUES ('owner', 0), ('other', 0), ('admin', 1);")
        db.commit()


def _holders(path: str, aid: str) -> list[tuple[str]]:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)).fetchall()


def test_grant_intake_first_owner_then_only_a_proven_login_takes_over():
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / "c.db")
        _db(path)
        assert not cr._grant_intake(path, NEW, None, True)
        assert not cr._grant_intake(path, NEW, "ghost", True)
        assert cr._grant_intake(path, NEW, "owner", False)
        assert cr._grant_intake(path, NEW, "owner", False)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO chatter_account_access VALUES ('c1', 'owner', ?, '')", (NEW,))
            db.commit()
            assert db.execute("SELECT 1 FROM accounts WHERE id = ?", (NEW,)).fetchone()
        assert not cr._grant_intake(path, NEW, "admin", True)
        assert not cr._grant_intake(path, NEW, "other", False)
        assert _holders(path, NEW) == [("owner",)]
        assert cr._grant_intake(path, NEW, "other", True)
        assert _holders(path, NEW) == [("other",)]
        with contextlib.closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT count(*) FROM chatter_account_access").fetchone() == (0,)


def test_takeover_endpoint_moves_creator_placed_on_another_cell():
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02"):
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (PLACED,))
            db.commit()
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            body = cr._Takeover(creator_id=PLACED, platform="onlyfans", by_user_id="other")
            assert cr.take_over(body, "s03").status_code == 403
            assert cr.take_over(cr._Takeover(creator_id=NEW, platform="onlyfans", by_user_id="other"),
                                "s02").status_code == 409
            assert cr.take_over(body, "s02") == {"outcome": "moved", "cell": "s03"}
            assert _holders(path, PLACED) == [("other",)]
            assert cr.take_over(body, "s02") == {"outcome": "held", "cell": "s03"}
            admin = cr._Takeover(creator_id=PLACED, platform="onlyfans", by_user_id="admin")
            assert cr.take_over(admin, "s02").status_code == 403
        finally:
            cr.caller, cr.db_path = old_caller, old_path


def test_intake_admit_of_creator_on_another_cell_takes_it_over():
    calls = []
    old = cr.take_over_on_control

    def fake(platform, aid):
        calls.append((platform, aid))
        raise cr.CreatorMoved("moved")
    cr.take_over_on_control = fake
    token = cr.creator_takeover.proven_login.set(True)
    try:
        with _cell("s02", "s02"):
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("admit should raise")
            except cr.CreatorMoved:
                pass
            cr.creator_takeover.proven_login.set(False)
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("a pasted session must not take over")
            except Exception as e:  # noqa: BLE001
                assert "not_owner" in str(getattr(e, "detail", e))
            cr.creator_takeover.proven_login.set(True)
        with _cell("s03", "s02"):
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("admit should raise")
            except Exception as e:  # noqa: BLE001
                assert "not_owner" in str(getattr(e, "detail", e))
    finally:
        cr.creator_takeover.proven_login.reset(token)
        cr.take_over_on_control = old
    assert calls == [("onlyfans", PLACED)]


def test_intake_cell_named_in_placement():
    with _cell("s02", "s02"):
        assert cr._intake_cell() == "s02"
    with _cell("s02", None):
        assert cr._intake_cell() is None
