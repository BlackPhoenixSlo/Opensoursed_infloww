from __future__ import annotations

import _harness  # noqa: F401

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import accounts  # noqa: E402
import cell_mode  # noqa: E402
import creator_reservations as cr  # noqa: E402

PLACED, NEW, PLACED_HERE, COLLIDE = (
    "900548100671225101", "900548100671225102", "900548100671225103", "900548100671225104",
)


@contextlib.contextmanager
def _cell(cell: str, intake: str | None, own: str = "", extra_accounts: dict[str, str] | None = None):
    with tempfile.TemporaryDirectory() as d:
        accts = {f"onlyfans:{PLACED}": "s03", **(extra_accounts or {})}
        doc = {"generation": 1, "cells": {"s02": {"role": "data"}, "s03": {"role": "data"}},
               "accounts": accts}
        if intake:
            doc["intake"] = intake
        p = Path(d) / "placement.json"
        p.write_text(json.dumps(doc))
        old = {k: os.environ.get(k) for k in ("OI_CELL_MAP", "OI_CELL_ID", "OI_ACCOUNTS")}
        os.environ.update(OI_CELL_MAP=str(p), OI_CELL_ID=cell, OI_ACCOUNTS=own)
        cell_mode._placed_cache = None
        try:
            yield doc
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
    cr.install(f"sqlite:///{path}")
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE users (id TEXT PRIMARY KEY, is_admin INTEGER DEFAULT 0);"
                         "CREATE TABLE accounts (id TEXT PRIMARY KEY, is_active_default INTEGER);"
                         "CREATE TABLE user_accounts (user_id TEXT, account_id TEXT, created_at TEXT,"
                         " PRIMARY KEY (user_id, account_id));"
                         "CREATE TABLE chatter_users (chatter_id TEXT, user_id TEXT, PRIMARY KEY (chatter_id, user_id));"
                         "CREATE TABLE chatter_account_access (chatter_id TEXT, user_id TEXT, account_id TEXT,"
                         " created_at TEXT);"
                         "CREATE TABLE left_creators (account_id TEXT, platform TEXT, left_at TEXT,"
                         " by_user_id TEXT, link_gen INTEGER, PRIMARY KEY (account_id, platform));"
                         "INSERT INTO users VALUES ('owner', 0), ('other', 0), ('admin', 1);")
        db.commit()


def _holders(path: str, aid: str) -> list[tuple[str]]:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)).fetchall()


def test_grant_intake_first_owner_then_only_a_proven_login_takes_over():
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02"):
        path = str(Path(d) / "c.db")
        _db(path)
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            def claim(user, proven):
                return cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="active",
                                         by_user_id=user, proven=proven), "s02").status_code
            assert claim(None, True) == 403
            assert claim("ghost", True) == 403
            assert claim("owner", False) == 200
            assert claim("owner", False) == 200
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO chatter_account_access VALUES ('c1', 'owner', ?, '')", (NEW,))
                db.commit()
                assert db.execute("SELECT 1 FROM accounts WHERE id = ?", (NEW,)).fetchone()
            assert claim("admin", True) == 403
            assert claim("other", False) == 403
            assert _holders(path, NEW) == [("owner",)]
            assert claim("other", True) == 200
            assert _holders(path, NEW) == [("other",)]
            with contextlib.closing(sqlite3.connect(path)) as db:
                assert db.execute("SELECT count(*) FROM chatter_account_access").fetchone() == (0,)
        finally:
            cr.caller, cr.db_path = old_caller, old_path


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
            assert cr.take_over(body, "s02") == {"outcome": "moved", "cell": "s03", "synced": True}
            assert _holders(path, PLACED) == [("other",)]
            assert cr.take_over(body, "s02") == {"outcome": "held", "cell": "s03", "synced": True}
            admin = cr._Takeover(creator_id=PLACED, platform="onlyfans", by_user_id="admin")
            assert cr.take_over(admin, "s02").status_code == 403
            from db import account_purge
            with patch.object(account_purge, "running", return_value=True):
                assert cr.take_over(body, "s02").status_code == 409
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO left_creators VALUES (?, 'onlyfans', '2026-12-13', 'owner', 1)", (PLACED,))
                db.commit()
            assert cr.take_over(body, "s02").status_code == 409
        finally:
            cr.caller, cr.db_path = old_caller, old_path


def test_intake_admit_of_creator_on_another_cell_takes_it_over():
    calls = []
    old = cr.take_over_on_control

    def fake(platform, aid):
        calls.append((platform, aid))
        raise cr.CreatorMoved("moved", aid)
    cr.take_over_on_control = fake
    token = cr.creator_takeover.set_proven("onlyfans", PLACED)
    try:
        with _cell("s02", "s02"):
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("admit should raise")
            except cr.CreatorMoved:
                pass
            cr.creator_takeover.set_proven("onlyfans", NEW)
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("proof for another Creator must not take over")
            except Exception as e:  # noqa: BLE001
                assert "not_owner" in str(getattr(e, "detail", e))
            cr.creator_takeover.proven_login.set(None)
            try:
                cr.admit(PLACED, "onlyfans")
                raise AssertionError("a pasted session must not take over")
            except Exception as e:  # noqa: BLE001
                assert "not_owner" in str(getattr(e, "detail", e))
            cr.creator_takeover.set_proven("onlyfans", PLACED)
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


def test_intake_platform_collision_and_prerestart_placement():
    accounts.account_dir(PLACED_HERE).mkdir(parents=True, exist_ok=True)
    accounts.account_dir(COLLIDE).mkdir(parents=True, exist_ok=True)
    accounts._IDS_CACHE = None
    extra = {f"onlyfans:{PLACED_HERE}": "s02", f"fansly:{COLLIDE}": "s03"}
    with _cell("s02", "s02", own="", extra_accounts=extra):
        assert cell_mode.owned("onlyfans", PLACED_HERE)
        assert PLACED_HERE in cell_mode.owned_ids()
        assert not cell_mode.owned("onlyfans", COLLIDE)
        assert COLLIDE not in cell_mode.owned_ids()
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02", extra_accounts=extra):
        path = str(Path(d) / "c.db")
        _db(path)
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            r = cr.take(cr._Claim(creator_id=COLLIDE, platform="onlyfans", state="pending", by_user_id="owner"), "s02")
            assert r.status_code == 409 and json.loads(r.body)["detail"]["error"] == "PlatformCollision"
        finally:
            cr.caller, cr.db_path = old_caller, old_path


def test_pending_refuses_unproven_hijack_and_active_retries_with_saved_principal():
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02", extra_accounts={f"onlyfans:{PLACED_HERE}": "s02"}):
        path = str(Path(d) / "c.db")
        _db(path)
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            r1 = cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="pending", by_user_id="owner"), "s02")
            assert r1.status_code == 200
            r2 = cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="active", by_user_id=None), "s02")
            assert r2.status_code == 200
            assert _holders(path, NEW) == [("owner",)]
            r_reseed = cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="active", by_user_id=None), "s02")
            assert r_reseed.status_code == 200
            r_hijack = cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="pending",
                                         by_user_id="other", proven=False), "s02")
            assert r_hijack.status_code == 403
            r_rogue = cr.take(cr._Claim(creator_id="900548100671225199", platform="onlyfans", state="active",
                                        by_user_id=None), "s02")
            assert r_rogue.status_code == 403

            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (PLACED_HERE,))
                db.commit()
            r_placed_paste = cr.take(cr._Claim(creator_id=PLACED_HERE, platform="onlyfans", state="pending",
                                               by_user_id="other", proven=False), "s02")
            assert r_placed_paste.status_code == 403
            r_placed_pend = cr.take(cr._Claim(creator_id=PLACED_HERE, platform="onlyfans", state="pending",
                                              by_user_id="other", proven=True), "s02")
            assert r_placed_pend.status_code == 200
            r_placed_act = cr.take(cr._Claim(creator_id=PLACED_HERE, platform="onlyfans", state="active",
                                             by_user_id=None), "s02")
            assert r_placed_act.status_code == 200
            assert _holders(path, PLACED_HERE) == [("other",)]

            exp_id = "900548100671225198"
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (exp_id,))
                db.commit()
            t0 = 1_800_000_000.0
            assert cr.reserve(path, "s02", "onlyfans", exp_id, "pending", now=t0,
                              by_user_id="other", grant_mode="intake", proven=True)[0] == 200
            assert cr.reserve(path, "s02", "onlyfans", exp_id, "active", now=t0 + cr.PENDING_TTL_S + 1,
                              by_user_id=None, grant_mode="intake")[0] == 403
            assert _holders(path, exp_id) == [("owner",)]

            active_id = "900548100671225197"
            assert cr.reserve(path, "s02", "onlyfans", active_id, "pending", now=t0,
                              by_user_id="owner", grant_mode="intake", proven=False)[0] == 200
            assert cr.reserve(path, "s02", "onlyfans", active_id, "pending", now=t0 + 1,
                              by_user_id="other", grant_mode="intake", proven=True)[0] == 403
            assert cr.reserve(path, "s02", "onlyfans", active_id, "active", now=t0 + 2,
                              by_user_id=None, grant_mode="intake")[0] == 200
            assert _holders(path, active_id) == [("owner",)]
            assert cr.reserve(path, "s02", "onlyfans", active_id, "pending", now=t0 + 10,
                              by_user_id="other", grant_mode="intake", proven=True)[0] == 200
            assert cr.reserve(path, "s02", "onlyfans", active_id, "active", now=t0 + 11,
                              by_user_id=None, grant_mode="intake")[0] == 200
            assert _holders(path, active_id) == [("other",)]
        finally:
            cr.caller, cr.db_path = old_caller, old_path


def test_refused_reservation_rolls_back_grant_transfer_atomically():
    from db import account_purge
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02"):
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO accounts VALUES (?, 0)", (NEW,))
            db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (NEW,))
            db.commit()
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            with patch.object(account_purge, "running", return_value=True):
                r = cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="active",
                                      by_user_id="other", proven=True), "s02")
            assert r.status_code == 409
            assert _holders(path, NEW) == [("owner",)]
        finally:
            cr.caller, cr.db_path = old_caller, old_path


def test_terminal_activation_refusal_not_requeued_and_raises_for_sync_activate():
    accounts.account_dir(NEW).mkdir(parents=True, exist_ok=True)
    accounts._IDS_CACHE = None
    try:
        with _cell("s02", "s02"), patch.object(
                cr, "claim_on_control", side_effect=cell_mode.refusal(409, "not_owner", account_id=NEW)):
            assert NEW in cell_mode.owned_ids()
            assert not cr._activate("onlyfans", NEW)
            assert ("onlyfans", NEW) not in cr._pending_activation
            assert NEW not in cell_mode.owned_ids()
            try:
                cr._activate("onlyfans", NEW, raise_terminal=True)
                raise AssertionError("sync activate must raise terminal refusal")
            except HTTPException as e:
                assert e.status_code == 409 and e.detail["error"] == "not_owner"
        with _cell("s02", "s02"), patch.object(cr, "claim_on_control", return_value={"state": "active"}):
            assert cr._activate("onlyfans", NEW)
            assert NEW in cell_mode.owned_ids()
    finally:
        with cr._activation_lock:
            cr._refused_intake.discard(NEW)


def test_unnamed_intake_login_refuses_unadmitted_platform_before_browser():
    import remote_login_api
    from starlette.requests import Request
    req = Request({"type": "http", "method": "POST", "path": "/admin/login/remote/start", "headers": []})
    body = remote_login_api._StartBody(email="a@b.c", password="pw", platform="fansly")
    with _cell("s02", "s02"), patch.object(remote_login_api, "ADMITTED_PLATFORMS", frozenset({"onlyfans"})):
        try:
            remote_login_api.remote_login_start(req, body)
            raise AssertionError("fansly unnamed intake login must be refused")
        except HTTPException as e:
            assert e.status_code == 409 and e.detail["error"] == "platform_not_admitted"


def test_control_ownership_helpers_include_active_intake_reservations():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.ext.asyncio import AsyncSession

    async def _run():
        with tempfile.TemporaryDirectory() as d, _cell("s02", "s02") as doc:
            path = str(Path(d) / "c.db")
            _db(path)
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO creator_reservations (account_id, platform, cell, state)"
                           " VALUES (?, 'onlyfans', 's02', 'active')", (NEW,))
                db.commit()
            eng = create_async_engine(f"sqlite+aiosqlite:///{path}")
            try:
                async with AsyncSession(eng) as s:
                    merged = await cr.placed_with_intake(s, doc)
                    assert merged[f"onlyfans:{NEW}"] == "s02"
                    assert merged[f"onlyfans:{PLACED}"] == "s03"
                    assert await cr.cell_owns_on_control(s, doc, "s02", "onlyfans", NEW)
                    assert not await cr.cell_owns_on_control(s, doc, "s03", "onlyfans", NEW)
                    assert not await cr.cell_owns_on_control(s, doc, "s02", "onlyfans", PLACED)
            finally:
                await eng.dispose()

    asyncio.run(_run())


def test_takeover_checks_platform_reservation_sync_and_error_mapping():
    import agency_copy
    import httpx
    import threading
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02"):
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE agency_copy_version (epoch INTEGER, version INTEGER, grant_gen INTEGER)")
            db.execute("INSERT INTO agency_copy_version VALUES (1, 5, 5)")
            db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (PLACED,))
            db.execute("INSERT INTO creator_reservations (account_id, platform, cell, state) VALUES (?, 'onlyfans', 's99', 'active')", (PLACED,))
            db.commit()
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            bad_plat = cr._Takeover(creator_id=PLACED, platform="fansly", by_user_id="other")
            with patch.object(cr, "ADMITTED_PLATFORMS", frozenset({"onlyfans"})):
                assert cr.take_over(bad_plat, "s02").status_code == 403
            body = cr._Takeover(creator_id=PLACED, platform="onlyfans", by_user_id="other")
            assert cr.take_over(body, "s02").status_code == 409
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE creator_reservations SET cell = 's03' WHERE account_id = ?", (PLACED,))
                db.commit()
            agency_copy._note_cell_seen("s03", (1, 4))
            def _confirm():
                import time
                time.sleep(0.05)
                agency_copy._note_cell_seen("s03", (1, 5))
            t = threading.Thread(target=_confirm, daemon=True)
            t.start()
            res = cr.take_over(body, "s02")
            t.join(timeout=2)
            assert res == {"outcome": "moved", "cell": "s03", "synced": True}, res
        finally:
            cr.caller, cr.db_path = old_caller, old_path
            with agency_copy._cell_seen_cond:
                agency_copy._cell_seen.pop("s03", None)

    for status, payload, want_err in (
        (503, {"detail": {"error": "placement_unavailable"}}, "control_unreachable"),
        (409, {"detail": {"error": "purge_running"}}, "purge_running"),
        (409, {"detail": {"error": "left", "message": "left msg"}}, "left"),
    ):
        resp = httpx.Response(status, json=payload)
        with patch.dict(os.environ, {"OI_CELL_CONTROL_URL": "http://control.test"}), \
                patch("auth.get_request_user", return_value=type("U", (), {"id": "other"})()), \
                patch.object(httpx, "post", return_value=resp):
            try:
                cr.take_over_on_control("onlyfans", PLACED)
                raise AssertionError("expected refusal")
            except HTTPException as e:
                assert e.detail["error"] == want_err, (status, payload, e.detail)


    with patch.dict(os.environ, {"OI_CELL_CONTROL_URL": "http://control.test"}), \
            patch("auth.get_request_user", return_value=type("U", (), {"id": "other"})()), \
            patch.object(httpx, "post", return_value=httpx.Response(200, json={"outcome": "moved", "cell": "s03", "synced": False})):
        try:
            cr.take_over_on_control("onlyfans", PLACED)
            raise AssertionError("expected CreatorMoved")
        except cr.CreatorMoved as e:
            assert e.account_id == PLACED and e.ready is False, (e.account_id, e.ready)


def test_release_intake_claim_prevents_restart_takeover_and_require_confirm_raises():
    with tempfile.TemporaryDirectory() as d, _cell("s02", "s02"):
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO user_accounts VALUES ('owner', ?, '')", (NEW,))
            db.execute("INSERT INTO creator_reservations (account_id, platform, cell, state) VALUES (?, 'onlyfans', 's02', 'active')", (NEW,))
            db.commit()
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            assert cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="pending",
                                     by_user_id="other", proven=True), "s02").status_code == 200
            assert cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="release",
                                     by_user_id="other"), "s02").status_code == 200
            assert cr.take(cr._Claim(creator_id=NEW, platform="onlyfans", state="active",
                                     by_user_id=None), "s02").status_code == 200
            assert _holders(path, NEW) == [("owner",)]
        finally:
            cr.caller, cr.db_path = old_caller, old_path

    with _cell("s02", "s02"), patch.object(
            cr, "claim_on_control", side_effect=cell_mode.refusal(503, "control_unreachable", account_id=NEW)):
        try:
            cr.activate(NEW, require_confirm=True)
            raise AssertionError("proven activate must raise on transient control failure")
        except HTTPException as e:
            assert e.status_code == 503 and e.detail["error"] == "control_unreachable"
        assert ("onlyfans", NEW) not in cr._pending_activation


def test_placed_home_cell_proven_relink_drops_co_owners_and_absent_home_refused():
    with tempfile.TemporaryDirectory() as d, _cell("s03", "s02", extra_accounts={f"onlyfans:{COLLIDE}": "s_missing"}):
        path = str(Path(d) / "c.db")
        _db(path)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO user_accounts VALUES ('owner', ?, ''), ('other', ?, '')", (PLACED, PLACED))
            db.commit()
        old_caller, old_path = cr.caller, cr.db_path
        cr.caller, cr.db_path = (lambda a: a), (lambda url: path)
        try:
            r = cr.take(cr._Claim(creator_id=PLACED, platform="onlyfans", state="active",
                                  by_user_id="other", proven=True), "s03")
            assert r.status_code == 200 and json.loads(r.body)["moved"] is True, r.body
            assert _holders(path, PLACED) == [("other",)]
            r_miss = cr.take_over(cr._Takeover(creator_id=COLLIDE, platform="onlyfans", by_user_id="other"), "s02")
            assert r_miss.status_code == 409
        finally:
            cr.caller, cr.db_path = old_caller, old_path


if __name__ == "__main__":
    _harness.run(
        test_intake_owns_unplaced_only,
        test_intake_owned_ids_lists_local_unplaced,
        test_grant_intake_first_owner_then_only_a_proven_login_takes_over,
        test_takeover_endpoint_moves_creator_placed_on_another_cell,
        test_intake_admit_of_creator_on_another_cell_takes_it_over,
        test_intake_cell_named_in_placement,
        test_intake_platform_collision_and_prerestart_placement,
        test_pending_refuses_unproven_hijack_and_active_retries_with_saved_principal,
        test_refused_reservation_rolls_back_grant_transfer_atomically,
        test_terminal_activation_refusal_not_requeued_and_raises_for_sync_activate,
        test_unnamed_intake_login_refuses_unadmitted_platform_before_browser,
        test_control_ownership_helpers_include_active_intake_reservations,
        test_takeover_checks_platform_reservation_sync_and_error_mapping,
        test_release_intake_claim_prevents_restart_takeover_and_require_confirm_raises,
        test_placed_home_cell_proven_relink_drops_co_owners_and_absent_home_refused,
    )
