#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import base64  # noqa: E402
import contextlib  # noqa: E402
import gzip  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402
import accounts as account_registry  # noqa: E402
import accounts_admin_api  # noqa: E402
import auth  # noqa: E402
import creator_links  # noqa: E402
import creator_reservations  # noqa: E402
import leak_cells  # noqa: E402
import left_creators  # noqa: E402
from of_client import OFClient  # noqa: E402
from agency_copy import db_path  # noqa: E402
from db import account_purge  # noqa: E402
from db.engine import sync_database_url  # noqa: E402

fx.seed_two_agencies()
DB = db_path(sync_database_url())
KEYS = {"s02": "k2" * 24, "s03": "k3" * 24}
_dir = Path(tempfile.mkdtemp(prefix="left_creators_"))
PLACEMENT = _dir / "placement.json"
GONE, KEPT, BACK, STRAY = "2000001", "2000002", "2000003", "2000004"
PLACEMENT.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "min_cell_proto": 1,
    "cells": {"s01": {"role": "control", "relay": "10.0.0.1:8801"}, "s02": {"role": "data", "relay": "10.0.0.2:8802"},
              "s03": {"role": "data", "relay": "10.0.0.3:8803"}},
    "accounts": {f"onlyfans:{a}": "s02" for a in (GONE, KEPT, BACK, STRAY)}}))
SALES_ON = {"LEFT_CREATOR_SALES": "1"}
SALES_OFF = {"LEFT_CREATOR_SALES": None}
CONTROL = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "control", "OI_CELL_ID": "s01",
           "OI_CELL_COPY_KEYS": ",".join(f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in KEYS.items()),
           **SALES_ON}
DATA = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "data", "OI_CELL_ID": "s02",
        "OI_ACCOUNTS": ",".join(f"onlyfans:{a}" for a in (GONE, KEPT, BACK, STRAY)),
        "OI_CELL_CONTROL_URL": "http://control.cells.test/", "OI_CELL_COPY_KEY": KEYS["s02"],
        **SALES_ON}
creator_reservations.install(sync_database_url())
OFClient.SIGNED_WAIT_S = 0


@contextmanager
def _env(values: dict):
    saved = {k: os.environ.get(k) for k in values}
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextmanager
def _control_answers(*answers, probe_ok: bool = True):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient
    left = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        if probe_ok and json.loads(request.content).get("probe") == "sales_archive":
            if isinstance(left[0], Exception):
                seen.append(request)
                raise left[0]
            return httpx.Response(200, json={"sales_archive": True})
        seen.append(request)
        got = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(got, Exception):
            raise got
        if callable(got):
            return got(request)
        if isinstance(got, tuple):
            status, detail = got
            return httpx.Response(status, json={"detail": detail})
        return httpx.Response(got, json={})
    left_creators.httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    try:
        yield seen
    finally:
        left_creators.httpx.AsyncClient = real


def _q(sql: str, args=()) -> list:
    with contextlib.closing(sqlite3.connect(DB, timeout=30)) as db:
        return db.execute(sql, args).fetchall()


def _x(sql: str, args=()) -> None:
    with contextlib.closing(sqlite3.connect(DB, timeout=30)) as db, db:
        db.execute(sql, args)


def _creator(aid: str, *owners: str, folder: bool = True) -> None:
    _x("INSERT OR IGNORE INTO accounts (id, nickname, color, is_active_default) VALUES (?, ?, '#aaa', 1)", (aid, aid))
    for uid in owners:
        _x("INSERT OR IGNORE INTO users (id, username, password, is_admin) VALUES (?, ?, 'x', 0)", (uid, uid))
        _x("INSERT OR IGNORE INTO user_accounts (user_id, account_id) VALUES (?, ?)", (uid, aid))
    if folder:
        d = account_registry.ACCOUNTS_DIR / aid
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({"id": aid, "platform": "onlyfans", "nickname": aid}))


def _left(aid: str) -> list:
    return _q("SELECT platform, by_user_id FROM left_creators WHERE account_id = ?", (aid,))


def _gen(aid: str, gen: int | None) -> None:
    _x("DELETE FROM creator_links WHERE account_id = ?", (aid,))
    if gen is not None:
        _x("INSERT INTO creator_links (account_id, gen) VALUES (?, ?)", (aid, gen))


def _approve(gen: int | None = None, during=None, stored: bool = True):
    def answer(request: httpx.Request) -> httpx.Response:
        if during:
            during(json.loads(request.content))
        return httpx.Response(200, json={"left": True, "link_gen": gen, **({"sales_stored": True} if stored else {})})
    return answer


@contextmanager
def _relay_quiet():
    with patch.object(server, "_stop_account_pump", lambda a: None), \
            patch.object(server, "_invalidate_client", lambda a: None), \
            patch.object(server, "_kick_db_sync", lambda r: None), \
            patch.object(leak_cells, "drop_on_control", side_effect=lambda a: asyncio.sleep(0)):
        yield


async def _remove(aid: str, uid: str) -> dict:
    spawned = {}

    def spawn(coro, name):
        spawned[name] = coro

    me = auth.AuthedUser(uid, uid, frozenset({aid}))
    token = auth._request_user.set(me)
    try:
        with patch.object(server, "_spawn_bg", side_effect=spawn), _relay_quiet():
            await accounts_admin_api.admin_accounts_remove(aid)
    finally:
        auth._request_user.reset(token)
    return spawned


def case_data_cell_hard_delete_waits_for_control_then_tears_down():
    uid = uuid.uuid4().hex
    _creator(GONE, uid)
    _gen(GONE, 7)
    asked = []

    def during(body):
        asked.append(body)
        assert not account_purge.pending(GONE), "nothing is marked before Control approves"
    with _env(DATA), _control_answers(_approve(7, during)) as seen:
        spawned = asyncio.run(_remove(GONE, uid))
        assert set(spawned) == {f"account-purge:{GONE}"}, spawned
        assert account_purge.pending(GONE)
        asyncio.run(spawned[f"account-purge:{GONE}"])
    assert [(r.method, str(r.url)) for r in seen] == [("POST", "http://control.cells.test/fleet/accounts/left")]
    assert [b["sales"]["account_id"] for b in asked] == [GONE], asked
    assert [{k: v for k, v in b.items() if k != "sales"} for b in asked] == [
        {"platform": "onlyfans", "account_id": GONE, "by_user_id": uid, "link_gen": 7}], asked
    assert seen[0].headers["authorization"] == f"Bearer {KEYS['s02']}"
    assert not account_purge.pending(GONE) and not account_registry.is_account(GONE)
    assert _left(GONE) == [], "a data Cell never writes the copied tombstone itself"


def case_data_cell_finishes_an_approved_leave_even_if_a_claim_raced():
    uid, aid = "owner-1", "2000052"
    _place(aid)
    _creator(aid, uid, folder=False)
    _gen(aid, 3)

    def answer(request):
        with _env(CONTROL):
            sent = json.loads(request.content)
            r = _take(KEYS["s02"], aid, link_gen=sent["link_gen"], sales=sent["sales"])
            assert r.status_code == 200 and r.json()["link_gen"] == 3, r.text
            assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == []
            status, detail = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")
            assert status == 409 and detail["error"] == "left"
            denied, _ = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=4)
            assert denied == 409 and _left(aid) == [("onlyfans", uid)]
        _creator(aid)
        return httpx.Response(200, json=r.json())

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(answer) as seen:
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert len(seen) == 1
    assert not account_registry.is_account(aid) and not account_purge.pending(aid)
    assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == []


def case_data_cell_placeholder_delete_asks_control():
    uid = uuid.uuid4().hex
    _creator(STRAY, uid, folder=False)
    with _env(DATA), _control_answers(_approve()) as seen:
        spawned = asyncio.run(_remove(STRAY, uid))
    assert len(seen) == 1 and spawned == {}, spawned
    assert not account_purge.pending(STRAY)
    _x("DELETE FROM user_accounts WHERE account_id = ?", (STRAY,))


def case_data_cell_maps_control_refusals():
    uid, aid = uuid.uuid4().hex, "2000053"
    _creator(aid, uid)
    env = {**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}
    for answer, status, error in (((409, {"error": "stale"}), 409, "stale"),
                                  ((403, {"error": "not_owner"}), 409, "not_owner"),
                                  ((409, {"error": "purge_running"}), 409, "purge_running"),
                                  (200, 503, "control_unreachable"), (422, 503, "control_unreachable"), (500, 503, "control_unreachable"),
                                  *((lambda _r, b=bad: httpx.Response(200, json=b), 503, "control_unreachable")
                                    for bad in ({"left": False, "link_gen": None}, {"left": "true", "link_gen": None},
                                                {"left": True, "link_gen": -1}, {"left": True}))):
        with _env(env), _control_answers(answer):
            try:
                asyncio.run(_remove(aid, uid))
                raise AssertionError(f"{answer} deleted the Creator")
            except HTTPException as e:
                assert (e.status_code, e.detail["error"]) == (status, error), (answer, e.status_code, e.detail)
        assert account_registry.is_account(aid) and not account_purge.pending(aid)


def case_shared_creator_delete_refuses_and_never_tombstones():
    uid, other = uuid.uuid4().hex, uuid.uuid4().hex
    _creator(KEPT, uid, other)
    with _env(DATA), _control_answers(200) as seen:
        try:
            asyncio.run(_remove(KEPT, uid))
            raise AssertionError("shared Creator deleted")
        except HTTPException as e:
            assert e.status_code == 409, e.detail
    assert seen == [] and _left(KEPT) == []


def case_single_relay_delete_records_the_tombstone_locally():
    uid = uuid.uuid4().hex
    aid = "2000010"
    _creator(aid, uid)
    with _control_answers(200) as seen:
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert seen == [] and set(spawned) == {f"account-purge:{aid}"}
    assert _left(aid) == [("onlyfans", uid)]
    account_registry.ensure_platform(aid, "onlyfans")
    assert _left(aid), "admission alone must not clear a tombstone"
    left_creators.linked(aid, "fansly")
    assert _left(aid), "linking another Platform must not clear a tombstone"
    left_creators.linked(aid, "onlyfans")
    assert _left(aid) == [], "owner re-add clears the tombstone"


def case_single_relay_cleanup_continues_if_the_tombstone_write_fails():
    uid, aid = uuid.uuid4().hex, "2000014"
    _creator(aid, uid)
    with patch.object(left_creators, "record", side_effect=sqlite3.OperationalError("disk")):
        spawned = asyncio.run(_remove(aid, uid))
    asyncio.run(spawned[f"account-purge:{aid}"])
    assert not account_registry.is_account(aid)
    assert _q("SELECT id FROM accounts WHERE id = ?", (aid,)) == []


def case_old_relay_delete_writes_no_tombstone():
    uid = uuid.uuid4().hex
    aid = "2000011"
    _creator(aid, uid)
    with patch.object(left_creators, "_LEGACY", True):
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert _left(aid) == []


def case_approved_leave_resumes_local_cleanup_after_teardown_error():
    uid, aid = uuid.uuid4().hex, "2000013"
    _creator(aid, uid)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(_approve()) as seen:
        with patch.object(account_registry, "remove_pending_session", side_effect=OSError("disk")):
            spawned = asyncio.run(_remove(aid, uid))
        assert set(spawned) == {f"account-purge:{aid}"}, spawned
        assert account_purge.pending(aid)
        real = account_registry.clear_creator_files
        attempts = 0

        async def flaky(a):
            nonlocal attempts
            attempts += 1
            if attempts <= 3:
                raise OSError("disk")
            await real(a)

        with patch.object(account_registry, "clear_creator_files", flaky):
            asyncio.run(asyncio.wait_for(spawned[f"account-purge:{aid}"], 15))
        assert attempts == 4 and not account_purge.pending(aid)
    assert len(seen) == 1, "Control is asked once, before any local change"


def case_o1_data_cell_delete_waits_for_control_and_keeps_everything_on_refusal():
    uid, aid = uuid.uuid4().hex, "2000050"
    _creator(aid, uid)
    (account_registry.ACCOUNTS_DIR / aid / "latest.json").write_text("{}")
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}):
        for answer, status in (((409, {"error": "held_elsewhere"}), 409), (httpx.ConnectError("down"), 503)):
            with _control_answers(answer) as seen:
                try:
                    spawned = asyncio.run(_remove(aid, uid))
                    raise AssertionError(f"delete went through without Control approval: {spawned}")
                except HTTPException as e:
                    assert e.status_code == status, (e.status_code, e.detail)
            assert len(seen) == 1
            assert (account_registry.ACCOUNTS_DIR / aid / "latest.json").exists()
            assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(1,)]
            assert not account_purge.pending(aid)
            assert not _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,))


_AUTO_SALES = object()


def _take(key: str | None, aid: str, platform: str = "onlyfans", link_gen: int | None = None,
          sales: object = _AUTO_SALES, *, legacy: bool = False):
    app = FastAPI()
    app.include_router(left_creators.router)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if sales is _AUTO_SALES:
        sales = _wire(aid) if os.environ.get("LEFT_CREATOR_SALES") else None
    body = {"platform": platform, "account_id": aid, "by_user_id": "owner-1", "link_gen": link_gen,
            **({"sales": sales} if sales is not None else {}),
            **({"legacy": True} if legacy else {})}
    return TestClient(app).post("/fleet/accounts/left", headers=headers, json=body)


def _place(aid: str) -> None:
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))


PATH = str(db_path(sync_database_url()))


def _left_refusal(aid: str) -> dict:
    return {"error": "left", "account_id": aid, "message": left_creators.READD_MESSAGE}


def case_legacy_pending_leaves_survive_upgrade_and_retry_until_approved():
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine

    migration = import_module("db.migrations.versions.20261203_0400_left_link_gen")
    path = _dir / "legacy-pending.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            conn.exec_driver_sql("CREATE TABLE left_creators (account_id TEXT PRIMARY KEY, link_gen INTEGER)")
            migration.downgrade()
            conn.exec_driver_sql("CREATE TABLE account_purges (account_id TEXT PRIMARY KEY)")
            conn.exec_driver_sql("INSERT INTO left_pending (account_id, platform, left_at, by_user_id)"
                                 " VALUES ('legacy-a', 'onlyfans', '2026-12-01', 'owner-1')")
            migration.upgrade()
        assert conn.exec_driver_sql("SELECT account_id FROM left_pending").all() == [("legacy-a",)]
    _creator("legacy-back")
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE left_pending SET left_at = CURRENT_TIMESTAMP")
        conn.exec_driver_sql("INSERT INTO left_pending (account_id, platform, left_at) VALUES "
                             "('legacy-back', 'onlyfans', CURRENT_TIMESTAMP), "
                             "('legacy-old', 'onlyfans', '2000-01-01'), "
                             "('legacy-moved', 'onlyfans', CURRENT_TIMESTAMP)")
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:legacy-a,onlyfans:legacy-back,onlyfans:legacy-old"}), \
            _control_answers((500, "down"), _approve()) as seen:
        assert asyncio.run(left_creators.resend_legacy_once(path)) is True
        assert asyncio.run(left_creators.resend_legacy_once(path)) is False
    assert [json.loads(r.content) for r in seen] == [
        {"account_id": "legacy-a", "platform": "onlyfans", "by_user_id": "owner-1", "link_gen": None, "legacy": True},
    ] * 2
    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT account_id FROM left_pending").all() == [("legacy-old",)]
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        assert conn.exec_driver_sql("SELECT account_id FROM left_pending").all() == [("legacy-old",)]
    engine.dispose()


def case_legacy_leaves_drain_on_a_cell_whose_table_predates_failure():
    path = str(_dir / "legacy-no-failure.db")
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE left_pending (account_id VARCHAR NOT NULL PRIMARY KEY, platform VARCHAR NOT NULL,"
                   " left_at DATETIME NOT NULL, by_user_id VARCHAR)")
        db.execute("CREATE TABLE account_purges (account_id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO left_pending VALUES ('nf-ready', 'onlyfans', CURRENT_TIMESTAMP, 'owner-1'),"
                   " ('nf-old', 'onlyfans', '2000-01-01', 'owner-1')")
    env = {**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:nf-ready,onlyfans:nf-old"}
    with _env(env), _control_answers(_approve()) as seen:
        assert asyncio.run(left_creators.resend_legacy_once(path)) is False
        assert asyncio.run(left_creators.resend_legacy_once(path)) is False
    assert [json.loads(r.content)["account_id"] for r in seen] == ["nf-ready"]
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT account_id, failure FROM left_pending").fetchall() == [
            ("nf-old", "needs-owner: retry window expired")]


def case_legacy_leave_waits_for_its_unfinished_local_purge():
    aid = "legacy-marked"
    path = _dir / "legacy-marked.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE left_pending (account_id TEXT PRIMARY KEY, platform TEXT NOT NULL,"
                   " left_at TIMESTAMP NOT NULL, by_user_id TEXT, failure TEXT)")
        db.execute("CREATE TABLE account_purges (account_id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO left_pending VALUES (?, 'onlyfans', CURRENT_TIMESTAMP, 'owner-1', NULL)", (aid,))
        db.execute("INSERT INTO account_purges VALUES (?)", (aid,))
    _creator(aid)
    env = {**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}
    with _env(env), _control_answers(_approve()) as seen:
        assert asyncio.run(left_creators.resend_legacy_once(str(path))) is True
        assert seen == [], "a Creator whose purge is still marked is not a re-add"
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT account_id FROM left_pending").fetchall() == [(aid,)]
            db.execute("DELETE FROM account_purges")
        import shutil
        shutil.rmtree(account_registry.ACCOUNTS_DIR / aid)
        assert asyncio.run(left_creators.resend_legacy_once(str(path))) is False
    assert [json.loads(r.content)["account_id"] for r in seen] == [aid]
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT account_id FROM left_pending").fetchall() == []
    _x("DELETE FROM accounts WHERE id = ?", (aid,))


def case_control_refuses_to_purge_another_agencys_grant():
    aid = "2000019"
    _place(aid)
    _creator(aid, "owner-1", "owner-2", folder=False)
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid)
    assert (r.status_code, r.json()) == (409, {"detail": {"error": "held_elsewhere"}}), r.text
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(2,)]
    assert _left(aid) == []
    _x("DELETE FROM user_accounts WHERE account_id = ?", (aid,))


def case_control_purges_drops_the_reservation_and_tombstones():
    uid = "owner-1"
    aid = "2000020"
    _place(aid)
    _creator(aid, uid, folder=False)
    _x("INSERT INTO creator_reservations (account_id, platform, cell, state) VALUES (?, 'onlyfans', 's02', 'active')",
       (aid,))
    with _env(CONTROL):
        assert _take(None, aid).status_code == 403
        r = _take(KEYS["s03"], aid)
        assert (r.status_code, r.json()) == (403, {"detail": {"error": "not_owner"}}), r.text
        assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(1,)]
        r = _take(KEYS["s02"], aid)
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": None, "sales_stored": True}), r.text
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM creator_reservations WHERE account_id = ?", (aid,)) == [(0,)]
    assert _left(aid) == [("onlyfans", "owner-1")]
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active") == \
        (409, _left_refusal(aid)), "an activation without a newer gen never revives a Creator that left"
    assert _left(aid) == [("onlyfans", "owner-1")]
    outsider = uuid.uuid4().hex
    _x("INSERT INTO users (id, username, password, is_admin) VALUES (?, ?, 'x', 0)", (outsider, outsider))
    claim = FastAPI()
    claim.include_router(creator_reservations.router)
    with _env(CONTROL):
        client = TestClient(claim)
        headers = {"Authorization": f"Bearer {KEYS['s02']}"}
        body = {"creator_id": aid, "platform": "onlyfans", "state": "pending"}
        for by in (None, outsider, "chatter_a"):
            refused = client.post("/fleet/reservations", headers=headers, json={**body, "by_user_id": by})
            assert (refused.status_code, refused.json()) == (409, {"detail": _left_refusal(aid)}), (by, refused.text)
    assert not _q("SELECT 1 FROM user_accounts WHERE account_id = ?", (aid,))
    assert not _q("SELECT 1 FROM creator_reservations WHERE account_id = ?", (aid,))
    with patch.object(creator_reservations, "claim_on_control",
                      side_effect=creator_reservations.CreatorLeft(aid, left_creators.READD_MESSAGE)):
        assert not creator_reservations._activate("onlyfans", aid)
    assert ("onlyfans", aid) not in creator_reservations._pending_activation
    status, out = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending", by_user_id=uid)
    assert status == 200 and _left(aid), "admission does not prove a session was persisted"
    assert not _q("SELECT 1 FROM user_accounts WHERE account_id = ?", (aid,))
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=out["link_gen"])[0] == 200
    assert _left(aid) == [], "an activation newer than the leave clears the tombstone"
    assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == [(uid,)]
    with _env({**CONTROL, "OI_CELL_MAP": str(_dir / "missing.json")}):
        assert _take(KEYS["s02"], aid).status_code == 503


def case_owner_readds_a_creator_after_a_completed_leave_through_the_cell():
    import remote_login_api

    owner, aid = "owner-1", "2000065"
    outsider = uuid.uuid4().hex
    _x("INSERT INTO users (id, username, password, is_admin) VALUES (?, ?, 'x', 0)", (outsider, outsider))
    _place(aid)
    _creator(aid, owner, folder=False)
    _gen(aid, 2)
    with _env(CONTROL):
        assert _take(KEYS["s02"], aid, link_gen=2).status_code == 200
    assert not _q("SELECT 1 FROM user_accounts WHERE account_id = ?", (aid,)) and _left(aid)
    claim = FastAPI()
    claim.include_router(creator_reservations.router)
    control = TestClient(claim)

    def to_control(request):
        with _env(CONTROL):
            r = control.post("/fleet/reservations", content=request.content,
                             headers={"Authorization": request.headers["authorization"],
                                      "Content-Type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"Content-Type": "application/json"})

    def as_user(uid):
        return auth._request_user.set(auth.AuthedUser(uid, uid, frozenset()))

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            httpx.Client(transport=httpx.MockTransport(to_control)) as client, patch.object(httpx, "post", client.post):
        token = as_user(outsider)
        try:
            try:
                remote_login_api._require_account_grant(aid, in_cells=True, platform="onlyfans")
                raise AssertionError("an outsider passed the Cell grant check")
            except HTTPException as e:
                assert e.status_code == 403
            try:
                creator_reservations.admit(aid, "onlyfans")
                raise AssertionError("an outsider re-added a Creator that left")
            except creator_reservations.CreatorLeft as e:
                assert e.detail == _left_refusal(aid)
        finally:
            auth._request_user.reset(token)
        token = as_user(owner)
        try:
            remote_login_api._require_account_grant(aid, in_cells=True, platform="onlyfans")
            creator_reservations.admit(aid, "onlyfans")
        finally:
            auth._request_user.reset(token)
        assert not _q("SELECT 1 FROM user_accounts WHERE account_id = ?", (aid,)), "no grant before a session lands"
        creator_reservations.admit(aid, "onlyfans")
        assert creator_reservations._activate("onlyfans", aid)
    assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == [(owner,)]
    assert _left(aid) == []
    assert _q("SELECT cell, state FROM creator_reservations WHERE account_id = ?", (aid,)) == [("s02", "active")]
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (aid,))[0][0] > 2


def case_unbound_watch_refuses_the_leave_without_a_tombstone():
    aid, uid = "2000063", uuid.uuid4().hex
    _place(aid)
    _creator(aid, "owner-1")
    _x("INSERT INTO users (id, username, password, is_admin) VALUES (?, ?, 'x', 0)", (uid, uid))
    _x("INSERT INTO leak_watch (agency_user_id, account_id, watch_id, platform, username, consent_at, consent_by)"
       " VALUES (?, ?, 'unbound-watch', 'onlyfans', 'left2063', '2026-01-01', ?)", (uid, aid, uid))

    def refused(request):
        with _env(CONTROL):
            r = _take(KEYS["s02"], aid)
        assert r.status_code == 409, r.text
        return httpx.Response(r.status_code, json=r.json())

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(refused):
        try:
            asyncio.run(_remove(aid, "owner-1"))
            raise AssertionError("an unbound watch allowed the leave")
        except HTTPException as e:
            assert e.status_code == 503
    assert _left(aid) == [] and not account_purge.pending(aid)
    assert account_registry.is_account(aid)
    assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == [("owner-1",)]


def case_control_leave_queues_leak_watch_removal():
    uid, aid, watch = "owner-1", "2000023", "w-left-2000023"
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))
    _creator(aid, uid, folder=False)
    _x("INSERT OR IGNORE INTO leak_tracker_tenant (agency_user_id, tenant_id, bound_at) VALUES (?, 't-1', '2026-01-01')",
       (uid,))
    _x("INSERT INTO leak_watch (agency_user_id, account_id, watch_id, platform, username, consent_at, consent_by)"
       " VALUES (?, ?, ?, 'onlyfans', 'left2023', '2026-01-01', ?)", (uid, aid, watch, uid))
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid)
    assert r.status_code == 200, r.text
    assert _q("SELECT count(*) FROM leak_watch WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT account_id, tenant_id FROM leak_watch_tombstone WHERE watch_id = ?", (watch,)) == [(aid, "t-1")]


def case_control_accepts_only_the_current_gen_while_a_claim_lives():
    aid = "2000021"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    status, out = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")
    first = out["link_gen"]
    assert status == 200 and isinstance(first, int)
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=first)[1]["link_gen"] == first
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"] == first + 1
    with _env(CONTROL):
        for stale in (first, None):
            r = _take(KEYS["s02"], aid, link_gen=stale)
            assert (r.status_code, r.json()) == (409, {"detail": {"error": "stale", "link_gen": first + 1}}), \
                (stale, r.text)
        assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(1,)]
        assert _q("SELECT state FROM creator_reservations WHERE account_id = ?", (aid,)) == [("active",)]
        assert _left(aid) == [] and not account_purge.pending(aid)
        assert not _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,))
        r = _take(KEYS["s02"], aid, link_gen=first + 1)
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": first + 1, "sales_stored": True}), r.text
        r = _take(KEYS["s02"], aid, link_gen=first + 1)
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": first + 1, "sales_stored": True}), "a retried leave is idempotent"
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT link_gen FROM left_creators WHERE account_id = ?", (aid,)) == [(first + 1,)]
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (aid,)) == [(first + 1,)], "the counter outlives a purge"
    _creator(aid, "owner-1", folder=False)
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"] == first + 2


def case_control_accepts_any_gen_once_no_claim_lives():
    aid = "2000023"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    gen = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending", now=time.time() - 3600)[1]["link_gen"]
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid)
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": gen, "sales_stored": True}), r.text
    assert _q("SELECT link_gen FROM left_creators WHERE account_id = ?", (aid,)) == [(gen,)]


def case_control_refuses_a_claim_while_the_leave_purges():
    uid = "owner-1"
    aid = "2000022"
    _place(aid)
    _creator(aid, uid, folder=False)
    real = account_purge.purge_account
    claims = []

    async def purge(a, **kw):
        account_purge._pending.discard(a)
        claims.append(await asyncio.to_thread(creator_reservations.reserve, PATH, "s02", "onlyfans", a, "pending"))
        return await real(a, **kw)
    with _env(CONTROL), patch.object(account_purge, "purge_account", purge):
        r = _take(KEYS["s02"], aid)
    assert r.status_code == 200, r.text
    assert claims == [(409, {"error": "purge_running", "account_id": aid})], claims
    account_purge._running.add(aid)
    try:
        assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[0] == 409
    finally:
        account_purge._running.discard(aid)
    status, detail = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")
    assert status == 409 and detail["error"] == "left"


def case_control_leave_purges_under_the_purge_lock():
    aid = "2000024"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    held = asyncio.run(account_purge._flock(account_purge.lock_path(aid)))
    got = []
    try:
        with _env(CONTROL):
            t = threading.Thread(target=lambda: got.append(_take(KEYS["s02"], aid)))
            t.start()
            time.sleep(0.5)
            assert t.is_alive() and not got, "/leave purged while another relay held the purge lock"
            assert _q("SELECT 1 FROM accounts WHERE id = ?", (aid,)) == [(1,)]
            os.close(held)
            held = None
            t.join(15)
    finally:
        if held is not None:
            os.close(held)
    assert got and got[0].status_code == 200, got and got[0].text
    assert _q("SELECT 1 FROM accounts WHERE id = ?", (aid,)) == []


def case_control_leave_is_durable_before_the_first_purge_chunk():
    import leak_tracker

    aid = BACK
    _creator(aid, "owner-1", folder=False)
    with _env(CONTROL):
        async def fail(a, **kwargs):
            assert _left(a) == [("onlyfans", "owner-1")]
            assert _q("SELECT account_id FROM account_purges WHERE account_id = ?", (a,)) == [(a,)]
            raise OSError("interrupted cleanup")

        with patch.object(account_purge, "purge_account", fail):
            try:
                _take(KEYS["s02"], aid)
            except OSError:
                pass
            else:
                raise AssertionError("failed cleanup was acknowledged")
        account_purge._pending.discard(aid)
        assert aid in asyncio.run(account_purge.load_pending())
        assert not leak_tracker._creator_available(aid, "owner-1", "onlyfans")
        assert _take(KEYS["s02"], aid, link_gen=9).json() == {"detail": {"error": "purge_running"}}, \
            "a retry for another gen is not this leave"
        assert _take(KEYS["s02"], aid).status_code == 200
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    _x("DELETE FROM left_creators WHERE account_id = ?", (aid,))


def _tomb(aid: str, gen: int | None) -> None:
    _x("INSERT OR REPLACE INTO left_creators (account_id, platform, left_at, link_gen)"
       " VALUES (?, 'onlyfans', '2026-01-01 00:00:00', ?)", (aid, gen))


def case_cell_sweep_purges_tombstoned_creators_but_not_a_newer_link():
    _creator(STRAY, folder=False)
    _creator(BACK)
    _gen(STRAY, None)
    _tomb(STRAY, None)
    _tomb(BACK, 3)
    _gen(BACK, 4)
    gone = _sweep()
    assert gone == [STRAY], gone
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (STRAY,)) == [(0,)]
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (BACK,)) == [(1,)]
    assert _left(STRAY) == [("onlyfans", None)], "the sweep keeps the tombstone"
    _gen(BACK, 3)
    assert _sweep() == [BACK], "a link no newer than the leave is the one that left"
    assert not (account_registry.ACCOUNTS_DIR / BACK).exists()
    assert _sweep() == []
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (BACK,)) == [(3,)], "the counter outlives a purge"


def case_sweep_keeps_a_link_newer_than_an_untagged_tombstone():
    aid = "2000045"
    _creator(aid, folder=False)
    _tomb(aid, None)
    _gen(aid, 1)
    assert _sweep() == []
    _gen(aid, None)
    assert _sweep() == [aid]


def case_sweep_reads_a_tombstone_copy_without_link_gen():
    path = _dir / "old_copy.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE accounts (id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE left_creators (account_id TEXT PRIMARY KEY, platform TEXT, left_at TEXT, by_user_id TEXT)")
        db.execute("INSERT INTO accounts VALUES ('2000046')")
        db.execute("INSERT INTO left_creators VALUES ('2000046', 'onlyfans', '2026-01-01', NULL)")
    assert left_creators._here(str(path)) == [("2000046", "onlyfans", None)]


def case_every_claim_carries_the_cells_gen():
    aid = "2000047"
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"account_id": aid, "link_gen": 1})
    _gen(aid, 3)
    with _env(DATA), httpx.Client(transport=httpx.MockTransport(handler)) as client, \
            patch.object(httpx, "post", client.post):
        assert creator_reservations._activate("onlyfans", aid)
        creator_reservations.claim_on_control("onlyfans", aid, "pending")
    assert [(b["state"], b["link_gen"]) for b in sent] == [("active", 3), ("pending", 3)], sent


def case_cell_stores_the_highest_gen_control_answers():
    aid = "2000048"
    _gen(aid, None)
    answers = iter([5, 3, None])

    def handler(request):
        return httpx.Response(200, json={"account_id": aid, "state": "pending", "link_gen": next(answers)})
    with _env(DATA), httpx.Client(transport=httpx.MockTransport(handler)) as client, \
            patch.object(httpx, "post", client.post):
        for _ in range(3):
            creator_reservations.claim_on_control("onlyfans", aid, "pending")
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (aid,)) == [(5,)]


def case_sweep_keeps_a_failed_purge_retryable():
    aid = "2000043"
    _creator(aid, folder=False)
    _tomb(aid, None)
    with patch.object(account_registry, "clear_creator_files", side_effect=OSError("disk")):
        assert _sweep() == []
    assert account_purge.pending(aid)
    assert _sweep() == [aid]
    assert not account_purge.pending(aid)


def case_sweep_keeps_a_different_platform_with_the_same_id():
    aid = "2000044"
    _creator(aid)
    (account_registry.ACCOUNTS_DIR / aid / "meta.json").write_text(json.dumps({"id": aid, "platform": "fansly"}))
    _tomb(aid, None)
    assert _sweep() == []
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(1,)]


def _sweep() -> list[str]:
    with _relay_quiet():
        return asyncio.run(left_creators.sweep(DB))


def case_sweep_skips_a_creator_being_removed():
    busy = "2000040"
    _creator(busy, folder=False)
    _tomb(busy, None)
    asyncio.run(account_purge.mark(busy))
    try:
        assert _sweep() == []
    finally:
        asyncio.run(account_purge.clear_mark(busy))
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (busy,)) == [(1,)]
    assert _sweep() == [busy]


def case_x1_delayed_activation_of_the_departed_gen_never_revives_it():
    aid = "2000055"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    gen = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"]
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=gen)[0] == 200
    with _env(CONTROL):
        assert _take(KEYS["s02"], aid, link_gen=gen).status_code == 200
    _creator(aid, "owner-1", folder=False)
    for late in (gen, gen - 1, None):
        assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=late) == \
            (409, _left_refusal(aid)), late
    assert _left(aid) and not _q("SELECT 1 FROM creator_reservations WHERE account_id = ?", (aid,))
    newer = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"]
    assert newer == gen + 1 and _left(aid)
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=newer)[0] == 200
    assert _left(aid) == []


def case_x2_an_old_leave_after_expiry_tombstones_its_own_gen():
    aid = "2000056"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    old = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending", now=time.time() - 7200)[1]["link_gen"]
    creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending", now=time.time() - 3600)
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid, link_gen=old)
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": old, "sales_stored": True}), r.text
    assert _q("SELECT link_gen FROM left_creators WHERE account_id = ?", (aid,)) == [(old,)]


def _x3_race(aid: str, save, *, save_first: bool, admit_gen: int | None) -> tuple[dict, object]:
    import session_bootstrap
    uid = uuid.uuid4().hex
    _creator(aid, uid)
    _gen(aid, 3)
    out = {}

    def bootstrap():
        try:
            out["path"] = save()
        except Exception as e:
            out["error"] = e
    real_mark = account_purge.mark

    async def mark(a):
        if not save_first:
            await real_mark(a)
        thread = threading.Thread(target=bootstrap)
        thread.start()
        thread.join(10)
        if save_first:
            await real_mark(a)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(_approve(3)), \
            patch.object(account_registry, "ensure_platform", lambda a, k: _gen(a, admit_gen)), \
            patch.object(account_purge, "mark", mark), \
            patch.object(session_bootstrap, "SESSIONS_DIR", account_registry.ACCOUNTS_DIR):
        try:
            spawned = asyncio.run(_remove(aid, uid))
        except HTTPException as e:
            return out, e
        asyncio.run(spawned[f"account-purge:{aid}"])
    return out, spawned


def case_x3_bootstrap_racing_a_leave_must_be_redone():
    import session_bootstrap

    def save(aid):
        return lambda: session_bootstrap.persist_session(
            aid, profile_id="p", page_url="u", x_bc="b", x_of_rev="r", user_agent="ua", rules={}, samples=[],
            last_sign_seen="s", last_time_seen=0, chunk_url="c", chunk_code="x", cookies=[], make_active=False)

    for aid, save_first in (("2000054", True), ("2000060", False)):
        out, ended = _x3_race(aid, save(aid), save_first=save_first, admit_gen=4)
        assert not isinstance(ended, HTTPException)
        assert not account_purge.pending(aid) and not account_registry.is_account(aid)
        if save_first:
            assert "error" not in out and not out["path"].exists(), out
        else:
            assert isinstance(out.get("error"), account_purge.AccountWriteConflict), out


def case_single_box_session_save_skips_cell_write_checks():
    import fansly_backend
    import session_bootstrap

    with patch.object(account_registry, "ensure_platform"), \
            patch.object(account_purge, "check_write") as check, \
            patch.object(session_bootstrap, "SESSIONS_DIR", account_registry.ACCOUNTS_DIR):
        of_path = session_bootstrap.persist_session(
            "2000073", profile_id="p", page_url="u", x_bc="b", x_of_rev="r", user_agent="ua", rules={}, samples=[],
            last_sign_seen="s", last_time_seen=0, chunk_url="c", chunk_code="x", cookies=[], make_active=False)
        fansly_path = fansly_backend.save({"accountId": "2000074"}, {"name": "f"}, nickname=None, make_active=False)
    assert of_path.exists() and fansly_path.exists()
    check.assert_not_called()


def case_x3_fansly_save_cannot_land_after_the_leave_marks():
    import fansly_backend
    aid = "2000059"
    with patch.object(fansly_backend.proxies, "require_proxy", return_value={"label": "fansly-test"}):
        out, _ = _x3_race(aid, lambda: fansly_backend.save({"accountId": aid}, {"name": "f"}, nickname=None,
                                                          make_active=False), save_first=False, admit_gen=3)
    assert isinstance(out.get("error"), account_purge.AccountWriteConflict), out
    assert not account_registry.is_account(aid)


def case_x4_control_lifts_its_gen_to_the_cells_after_a_restore():
    aid = "2000057"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")
    _gen(aid, 1)
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=4)[1]["link_gen"] == 4
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"] == 5
    _gen(aid, 1)
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid, link_gen=5)
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": 5, "sales_stored": True}), r.text


def case_n1_gens_outside_the_counter_range_are_refused():
    aid = "2000061"
    _place(aid)
    claim = FastAPI()
    claim.include_router(creator_reservations.router)
    with _env(CONTROL):
        for bad in (-1, 2 ** 62 + 1, True, 1.0):
            assert _take(KEYS["s02"], aid, link_gen=bad).status_code == 422, bad
            r = TestClient(claim).post("/fleet/reservations", headers={"Authorization": f"Bearer {KEYS['s02']}"},
                                       json={"creator_id": aid, "platform": "onlyfans", "state": "active",
                                             "link_gen": bad})
            assert r.status_code == 422, (bad, r.text)
        assert _take(KEYS["s02"], aid, link_gen=2 ** 62).status_code == 200
    assert _q("SELECT link_gen FROM left_creators WHERE account_id = ?", (aid,)) == [(2 ** 62,)]


def case_c3_a_stale_refusal_stores_controls_gen():
    uid, aid = uuid.uuid4().hex, "2000058"
    _creator(aid, uid)
    _gen(aid, 2)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers((409, {"error": "stale", "link_gen": 6})):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("stale leave deleted the Creator")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (409, "stale"), e.detail
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (aid,)) == [(6,)]
    assert account_registry.is_account(aid)


def case_sweep_leaves_relinked_creator_registered_without_a_purge_mark():
    aid = "2000062"
    _creator(aid)
    _gen(aid, 4)
    _tomb(aid, 3)
    assert _sweep() == []
    assert not _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,))
    assert account_registry.is_account(aid)
    _x("DELETE FROM left_creators WHERE account_id = ?", (aid,))


def case_sweep_retries_a_failed_gen_read_without_blocking_other_creators():
    broken, other = "2000071", "2000072"
    for aid in (broken, other):
        _creator(aid)
        _gen(aid, 3)
        _tomb(aid, 3)

    sync, async_ = creator_links.get, creator_links.raise_and_get

    def get(aid, db=None):
        if aid == broken:
            raise sqlite3.OperationalError("locked")
        return sync(aid, db)

    async def get_async(conn, aid, gen):
        if aid == broken:
            raise sqlite3.OperationalError("locked")
        return await async_(conn, aid, gen)

    with patch.object(creator_links, "get", get), patch.object(creator_links, "raise_and_get", get_async):
        assert _sweep() == [other]
    assert not account_purge.pending(broken) and account_registry.is_account(broken)
    _gen(broken, 4)
    assert _sweep() == []
    assert account_registry.is_account(broken) and broken not in left_creators._sweep_retry


def _sale(aid: str, cents: int = 1000) -> None:
    _x("INSERT INTO transactions (account_id, fan_id, kind, amount_cents, currency, occurred_at, status, net_cents,"
       " fee_cents) VALUES (?, 77, 'ppv_message', ?, 'USD', '2026-12-01 10:00:00', 'cleared', ?, 0)", (aid, cents, cents))


def _csv_lines(sales: dict) -> list[str]:
    return gzip.decompress(base64.b64decode(sales["csv_gz"])).decode().splitlines()


def _archived(aid: str) -> list:
    return _q("SELECT a.agency_user_id, a.tx_count, a.gross_cents, a.left_at = l.left_at FROM creator_sales_archive a"
              " LEFT JOIN left_creators l ON l.account_id = a.account_id WHERE a.account_id = ?", (aid,))


def case_data_cell_leave_sends_the_sales_archive_to_control():
    uid, aid = uuid.uuid4().hex, "2000080"
    _creator(aid, uid)
    _sale(aid, 1500)
    asked = []
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(during=asked.append)):
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    sales = asked[0]["sales"]
    assert (sales["account_id"], sales["name"], sales["totals"]["sales"], sales["totals"]["gross_cents"]) == \
        (aid, aid, 1, 1500), sales
    lines = _csv_lines(sales)
    assert len(lines) == 2 and "amount_cents" in lines[0], lines
    assert not account_registry.is_account(aid)


def case_data_cell_placeholder_leave_sends_an_empty_sales_archive():
    uid, aid = uuid.uuid4().hex, "2000082"
    _x("INSERT OR IGNORE INTO users (id, username, password, is_admin) VALUES (?, ?, 'x', 0)", (uid, uid))
    _x("INSERT OR IGNORE INTO user_accounts (user_id, account_id) VALUES (?, ?)", (uid, aid))
    asked = []
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(during=asked.append)) as seen:
        asyncio.run(_remove(aid, uid))
    assert len(seen) == 1
    sales = asked[0]["sales"]
    assert sales["name"] is None and set(sales["totals"].values()) == {0}, sales
    assert len(_csv_lines(sales)) == 1
    _x("DELETE FROM user_accounts WHERE account_id = ?", (aid,))


def case_data_cell_refuses_the_leave_when_the_sales_archive_fails():
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000083"
    _creator(aid, uid)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(_approve()) as seen, \
            patch.object(sales_archive, "build", side_effect=sqlite3.OperationalError("locked")):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("left without a sales archive")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_failed"), e.detail
    assert seen == [] and account_registry.is_account(aid) and not account_purge.pending(aid)


def case_data_cell_refuses_when_control_does_not_store_the_sales():
    uid, aid = uuid.uuid4().hex, "2000084"
    _creator(aid, uid)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(stored=False)) as seen:
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("left while Control dropped the sales archive")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_not_stored"), e.detail
    assert len(seen) == 1 and account_registry.is_account(aid) and not account_purge.pending(aid)


def _money(sales: int = 0, gross: int = 0, net: int = 0) -> dict:
    return {"sales": sales, "revenue_cents": gross, "gross_cents": gross, "net_cents": net, "fee_cents": 0,
            "net_missing_count": 0, "fee_missing_count": 0, "of_net_cents": 0, "of_gross_cents": 0, "of_sales": 0}


def _wire_csv_gz() -> bytes:
    import sales_archive

    header = ",".join(c.name for c in sales_archive._sale_columns()) + "\n"
    return gzip.compress(header.encode(), mtime=0)


def _wire(aid: str) -> dict:
    return {"account_id": aid, "name": "Gone", "built_at": "2026-12-15T12:00:00",
            "totals": _money(2, 300, 240), "days": [],
            "months": [{"month": "2026-12", "mtd": True, **_money(2, 300, 240)}], "chatters": [],
            "csv_gz": base64.b64encode(_wire_csv_gz()).decode()}


def case_control_stores_the_sales_archive_with_the_tombstone():
    aid, old = "2000085", "2000086"
    for a in (aid, old):
        _place(a)
        _creator(a, "owner-1", folder=False)
    with _env(CONTROL):
        assert _take(KEYS["s02"], aid, sales={"account_id": aid}).status_code == 422
        assert _take(KEYS["s02"], aid, sales=_wire(old)).status_code == 422
        assert _left(aid) == [] and not account_purge.pending(aid)

        async def fail(a, **kwargs):
            raise OSError("interrupted cleanup")

        with patch.object(account_purge, "purge_account", fail):
            try:
                _take(KEYS["s02"], aid, sales=_wire(aid))
                raise AssertionError("failed cleanup was acknowledged")
            except OSError:
                pass
        assert _archived(aid) == [("owner-1", 2, 300, 1)], _archived(aid)
        r = _take(KEYS["s02"], aid, sales=_wire(aid))
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": None, "sales_stored": True}), r.text
        r = _take(KEYS["s02"], old, sales=None)
        assert (r.status_code, r.json()) == (422, {"detail": {"error": "sales_archive_required"}}), r.text
        assert _left(old) == [] and not account_purge.pending(old)
        r = _take(KEYS["s02"], old, sales=None, legacy=True)
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": None}), r.text
    assert _archived(aid) == [("owner-1", 2, 300, 1)], "a resumed leave keeps one archive"
    assert _q("SELECT csv_gz FROM creator_sales_archive WHERE account_id = ?", (aid,)) == [(_wire_csv_gz(),)]
    assert _archived(old) == [] and _left(old) == [("onlyfans", "owner-1")]


def case_single_relay_leave_archives_sales_before_the_purge_mark():
    uid, aid = uuid.uuid4().hex, "2000087"
    _creator(aid, uid)
    _sale(aid, 700)
    with _env(SALES_ON):
        spawned = asyncio.run(_remove(aid, uid))
    assert _q("SELECT 1 FROM creator_sales_archive WHERE account_id = ?", (aid,)), "archive commits with the mark"
    assert _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,)), "purge mark commits with the archive"
    asyncio.run(spawned[f"account-purge:{aid}"])
    assert not account_registry.is_account(aid)
    assert _q("SELECT count(*) FROM transactions WHERE account_id = ?", (aid,)) == [(0,)]
    assert _archived(aid) == [(uid, 1, 700, 1)], _archived(aid)


def case_single_relay_refuses_the_leave_when_the_sales_archive_fails():
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000088"
    _creator(aid, uid)
    with _env(SALES_ON), patch.object(sales_archive, "build", side_effect=sqlite3.OperationalError("locked")):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("left without a sales archive")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_failed"), e.detail
    assert account_registry.is_account(aid) and not account_purge.pending(aid) and _left(aid) == []
    assert _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,)) == []


def case_data_cell_probes_control_before_posting_so_old_control_never_tombstones():
    from pydantic import BaseModel, StrictStr

    uid, aid = uuid.uuid4().hex, "2000089"
    _creator(aid, uid)
    _sale(aid, 1200)

    class _OldLeft(BaseModel):
        platform: StrictStr
        account_id: StrictStr
        by_user_id: StrictStr | None = None
        link_gen: creator_links.LinkGen | None = None

    old_app = FastAPI()

    @old_app.post("/fleet/accounts/left")
    def old_take(body: _OldLeft):
        _tomb(body.account_id, body.link_gen)
        return {"left": True, "link_gen": body.link_gen}

    old_client = TestClient(old_app)

    def to_old(request: httpx.Request) -> httpx.Response:
        r = old_client.post("/fleet/accounts/left", content=request.content,
                            headers={"Content-Type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"Content-Type": "application/json"})

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(to_old, probe_ok=False) as seen:
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("left against old Control without sales archive support")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_not_stored"), e.detail
    assert [json.loads(r.content) for r in seen] == [{"probe": "sales_archive"}]
    assert _left(aid) == [] and _sweep() == []
    assert account_registry.is_account(aid) and _q("SELECT count(*) FROM transactions WHERE account_id = ?", (aid,)) == [(1,)]

    new_app = FastAPI()
    new_app.include_router(left_creators.router)
    new_client = TestClient(new_app)
    with _env(CONTROL):
        assert new_client.post("/fleet/accounts/left", json={"probe": "sales_archive"}).status_code == 403
        ok = new_client.post("/fleet/accounts/left", headers={"Authorization": f"Bearer {KEYS['s02']}"},
                             json={"probe": "sales_archive"})
        assert (ok.status_code, ok.json()) == (200, {"sales_archive": True}), ok.text
        assert new_client.post("/fleet/accounts/left", headers={"Authorization": f"Bearer {KEYS['s02']}"},
                               json={"probe": "sales_archive", "account_id": aid}).status_code == 422
        assert new_client.post("/fleet/accounts/left", headers={"Authorization": f"Bearer {KEYS['s02']}"},
                               json={}).status_code == 422

    _place(aid)

    def to_new(request: httpx.Request) -> httpx.Response:
        with _env(CONTROL):
            r = new_client.post("/fleet/accounts/left", content=request.content,
                                headers={"Authorization": request.headers["authorization"],
                                         "Content-Type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"Content-Type": "application/json"})

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(to_new, probe_ok=False) as seen:
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert len(seen) == 2 and json.loads(seen[0].content) == {"probe": "sales_archive"}
    assert json.loads(seen[1].content)["sales"]["totals"]["gross_cents"] == 1200
    assert _archived(aid) == [(uid, 1, 1200, 1)], _archived(aid)


def case_control_retried_successful_leave_reuses_tombstone_and_keeps_one_archive():
    for aid, gen in (("2000090", 5), ("2000091", None)):
        _place(aid)
        _creator(aid, "owner-1", folder=False)
        _gen(aid, gen)
        with _env(CONTROL):
            first = _take(KEYS["s02"], aid, link_gen=gen, sales=_wire(aid))
            assert not account_purge.pending(aid)
            second = _take(KEYS["s02"], aid, link_gen=gen, sales=_wire(aid))
        expected = {"left": True, "link_gen": gen, "sales_stored": True}
        assert (first.status_code, first.json()) == (200, expected), first.text
        assert (second.status_code, second.json()) == (200, expected), second.text
        assert _q("SELECT count(*) FROM creator_sales_archive WHERE account_id = ?", (aid,)) == [(1,)]
        assert _archived(aid) == [("owner-1", 2, 300, 1)], _archived(aid)


def case_control_rejects_corrupt_csv_gz_and_incomplete_sales_summary():
    aid = "2000092"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    bad_payloads = [
        {**_wire(aid), "csv_gz": "!!!!"},
        {**_wire(aid), "csv_gz": ""},
        {**_wire(aid), "csv_gz": base64.b64encode(b"not-gzip").decode()},
        {**_wire(aid), "csv_gz": base64.b64encode(gzip.compress(b"id\n", mtime=0)[:-4]).decode()},
        {**_wire(aid), "csv_gz": base64.b64encode(gzip.compress(b"", mtime=0)).decode()},
        {**_wire(aid), "csv_gz": base64.b64encode(gzip.compress(b"\xff\xfe\n", mtime=0)).decode()},
        {**_wire(aid), "csv_gz": base64.b64encode(gzip.compress(b"garbage\nnot-a-sale\n", mtime=0)).decode()},
        {**_wire(aid), "months": []},
        {k: v for k, v in _wire(aid).items() if k != "built_at"},
        {k: v for k, v in _wire(aid).items() if k != "months"},
        {**_wire(aid), "totals": {"sales": 1, "gross_cents": 100, "net_cents": 80}},
        {**_wire(aid), "months": [{"month": "2026-12"}]},
    ]
    with _env(CONTROL):
        for bad in bad_payloads:
            r = _take(KEYS["s02"], aid, sales=bad)
            assert r.status_code == 422, (bad, r.status_code, r.text)
    assert _left(aid) == [] and _archived(aid) == [] and not account_purge.pending(aid)
    assert _q("SELECT user_id FROM user_accounts WHERE account_id = ?", (aid,)) == [("owner-1",)]


def case_single_relay_aborted_leave_rolls_back_sales_archive():
    import leak_tracker

    uid, aid = uuid.uuid4().hex, "2000093"
    _creator(aid, uid)
    _sale(aid, 900)
    _x("INSERT INTO creator_sales_archive (account_id, left_at, platform, agency_user_id, name, tx_count,"
       " gross_cents, net_cents, summary_json, csv_gz) VALUES (?, '2026-01-01 00:00:00', 'onlyfans', ?, 'Prior',"
       " 1, 100, 80, '{}', ?)", (aid, uid, gzip.compress(b"id\n", mtime=0)))

    @contextlib.asynccontextmanager
    async def fail_watch(account_id, tell_control=True):
        raise HTTPException(status_code=409, detail="unbound_watch")
        yield

    with _env(SALES_ON), patch.object(leak_tracker, "removing_watches", fail_watch):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("aborted leave succeeded")
        except HTTPException as e:
            assert e.status_code == 409, e.detail
    assert account_registry.is_account(aid) and not account_purge.pending(aid) and _left(aid) == []
    assert _q("SELECT left_at FROM creator_sales_archive WHERE account_id = ?", (aid,)) == [("2026-01-01 00:00:00",)]


def case_single_relay_fanvue_stages_archive_before_fenced_delete():
    import fanvue_backend
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000094"
    _creator(aid, uid)
    (account_registry.ACCOUNTS_DIR / aid / "meta.json").write_text(
        json.dumps({"id": aid, "platform": "fanvue", "nickname": aid}))
    _sale(aid, 600)

    with _env(SALES_ON), patch.object(sales_archive, "store", side_effect=sqlite3.OperationalError("disk")), \
            patch.object(fanvue_backend, "delete") as fv_delete:
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("fanvue deleted after archive store failed")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_failed"), e.detail
    fv_delete.assert_not_called()
    assert account_registry.is_account(aid) and not account_purge.pending(aid)

    me = auth.AuthedUser(uid, uid, frozenset({aid}))
    token = auth._request_user.set(me)
    try:
        with _env(SALES_ON), patch.object(fanvue_backend, "delete", return_value=False), _relay_quiet():
            res = asyncio.run(accounts_admin_api.admin_accounts_remove(aid))
    finally:
        auth._request_user.reset(token)
    assert res == {"ok": False}, res
    assert _q("SELECT 1 FROM creator_sales_archive WHERE account_id = ?", (aid,)) == []
    assert account_registry.is_account(aid) and not account_purge.pending(aid) and _left(aid) == []


def case_data_cell_refuses_leave_if_link_gen_advances_during_sales_build():
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000095"
    _creator(aid, uid)
    _gen(aid, 3)
    _sale(aid, 500)
    real_build = sales_archive.build

    async def build_while_relinking(conn, account_id, *a, **kw):
        res = await real_build(conn, account_id, *a, **kw)
        if account_id == aid:
            _gen(aid, 4)
        return res

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(4)) as seen, \
            patch.object(sales_archive, "build", build_while_relinking):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("leave proceeded with stale snapshot after concurrent relink")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (409, "stale"), e.detail
    assert seen == [] and account_registry.is_account(aid) and not account_purge.pending(aid)


def case_flag_off_data_cell_leave_skips_probe_and_sales_archive():
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000096"
    _creator(aid, uid)
    _gen(aid, 2)
    _sale(aid, 800)
    asked = []
    with _env({**DATA, **SALES_OFF, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(2, asked.append, stored=False), probe_ok=False) as seen, \
            patch.object(sales_archive, "build", side_effect=AssertionError("build should be skipped")):
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert len(seen) == 1 and "sales" not in asked[0], asked
    assert asked[0] == {"platform": "onlyfans", "account_id": aid, "by_user_id": uid, "link_gen": 2}
    assert not account_registry.is_account(aid) and _archived(aid) == []


def case_flag_off_single_relay_leave_skips_sales_archive():
    import sales_archive

    uid, aid = uuid.uuid4().hex, "2000097"
    _creator(aid, uid)
    _sale(aid, 800)
    with _env(SALES_OFF), \
            patch.object(sales_archive, "build", side_effect=AssertionError("build should be skipped")), \
            patch.object(sales_archive, "store", side_effect=AssertionError("store should be skipped")):
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert not account_registry.is_account(aid)
    assert _left(aid) == [("onlyfans", uid)] and _archived(aid) == []


def case_flag_off_control_probe_returns_false_and_allows_leave_without_sales():
    aid_on, aid_off = "2000098", "2000099"
    for aid in (aid_on, aid_off):
        _place(aid)
        _creator(aid, "owner-1", folder=False)

    app = FastAPI()
    app.include_router(left_creators.router)
    client = TestClient(app)
    ctrl_off = {**CONTROL, **SALES_OFF}
    with _env(ctrl_off):
        probe = client.post("/fleet/accounts/left", headers={"Authorization": f"Bearer {KEYS['s02']}"},
                            json={"probe": "sales_archive"})
        assert (probe.status_code, probe.json()) == (200, {"sales_archive": False}), probe.text
        rejected = _take(KEYS["s02"], aid_on, sales=_wire(aid_on))
        assert rejected.status_code == 422, rejected.text
        assert _left(aid_on) == [] and _archived(aid_on) == []
        ok = _take(KEYS["s02"], aid_off)
        assert (ok.status_code, ok.json()) == (200, {"left": True, "link_gen": None}), ok.text
    assert _left(aid_off) == [("onlyfans", "owner-1")] and _archived(aid_off) == []

    _creator(aid_on, "owner-1")
    _sale(aid_on, 400)

    def to_off_control(request: httpx.Request) -> httpx.Response:
        with _env(ctrl_off):
            r = client.post("/fleet/accounts/left", content=request.content,
                            headers={"Authorization": request.headers["authorization"],
                                     "Content-Type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"Content-Type": "application/json"})

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid_on}"}), \
            _control_answers(to_off_control, probe_ok=False) as seen:
        try:
            asyncio.run(_remove(aid_on, "owner-1"))
            raise AssertionError("flag-on cell left against flag-off control")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (503, "sales_archive_not_stored"), e.detail
    assert [json.loads(r.content) for r in seen] == [{"probe": "sales_archive"}]
    assert _left(aid_on) == [] and account_registry.is_account(aid_on)


def case_control_authenticates_before_decoding_csv_gz_and_bounds_expansion():
    aid = "2000100"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    with _env(CONTROL):
        with patch.object(left_creators, "_decode_and_verify_csv_gz",
                          side_effect=AssertionError("must not decode before caller auth")):
            r = _take("wrong-key", aid, sales={**_wire(aid), "csv_gz": "not-valid-base64"})
            assert r.status_code == 403, (r.status_code, r.text)
        with patch.object(left_creators, "MAX_CSV_EXPANDED_BYTES", 32):
            r = _take(KEYS["s02"], aid, sales=_wire(aid))
            assert r.status_code == 422, (r.status_code, r.text)
    assert _left(aid) == [] and _archived(aid) == []


def case_data_cell_leave_succeeds_when_the_copied_tombstone_sweep_marks_first():
    real = left_creators._ask_control
    for aid, full_sweep in (("2000110", False), ("2000111", True)):
        uid = uuid.uuid4().hex
        _creator(aid, uid)
        _sale(aid, 700)

        async def ask_then_sweep(account_id, *a, _aid=aid, _full=full_sweep, **kw):
            out = await real(account_id, *a, **kw)
            _tomb(_aid, None)
            if _full:
                assert _aid in await left_creators.sweep(DB)
            else:
                await account_purge.mark(_aid)
            return out

        with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
                _control_answers(_approve()), patch.object(left_creators, "_ask_control", ask_then_sweep):
            spawned = asyncio.run(_remove(aid, uid))
            assert spawned == {}, spawned
            if not full_sweep:
                with _relay_quiet():
                    asyncio.run(account_registry.tear_down(aid, wait=True, tell_control=False, keep_mark=True))
        assert not account_registry.is_account(aid), aid


def case_data_cell_rebuilds_archive_if_sale_commits_before_purge_mark():
    uid, aid = uuid.uuid4().hex, "2000101"
    _creator(aid, uid)
    _sale(aid, 500)
    sent: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        if len(sent) == 1:
            _sale(aid, 900)
        return httpx.Response(200, json={"left": True, "link_gen": body.get("link_gen"), "sales_stored": True})

    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(answer, answer) as seen:
        spawned = asyncio.run(_remove(aid, uid))
        asyncio.run(spawned[f"account-purge:{aid}"])
    assert len(sent) == 2 and len(seen) == 2, len(sent)
    assert sent[0]["sales"]["totals"]["gross_cents"] == 500
    assert sent[1]["sales"]["totals"]["gross_cents"] == 1400


def case_single_relay_archive_is_invisible_until_purge_mark_commits():
    import fanvue_backend

    uid, aid = uuid.uuid4().hex, "2000102"
    _creator(aid, uid)
    (account_registry.ACCOUNTS_DIR / aid / "meta.json").write_text(
        json.dumps({"id": aid, "platform": "fanvue", "nickname": aid}))
    _sale(aid, 600)
    visible_during_delete = []

    def spy_delete(a, fence):
        visible_during_delete.append(_q("SELECT 1 FROM creator_sales_archive WHERE account_id = ?", (a,)))
        return False

    me = auth.AuthedUser(uid, uid, frozenset({aid}))
    token = auth._request_user.set(me)
    try:
        with _env(SALES_ON), patch.object(fanvue_backend, "delete", side_effect=spy_delete), _relay_quiet():
            res = asyncio.run(accounts_admin_api.admin_accounts_remove(aid))
    finally:
        auth._request_user.reset(token)
    assert res == {"ok": False}, res
    assert visible_during_delete == [[]], "archive must remain uncommitted until purge mark commits"
    assert _archived(aid) == []


def case_control_never_overwrites_archive_with_older_or_empty_retry_and_gates_legacy():
    aid, gen_aid = "2000103", "2000104"
    for a in (aid, gen_aid):
        _place(a)
        _creator(a, "owner-1", folder=False)
    _gen(gen_aid, 4)
    newer = {**_wire(aid), "built_at": "2026-12-15T12:05:00", "totals": _money(3, 900, 720)}
    older = {**_wire(aid), "built_at": "2026-12-15T12:00:00", "totals": _money(1, 100, 80)}
    empty_newer = {**_wire(aid), "built_at": "2026-12-15T12:10:00", "totals": _money(0, 0, 0)}
    with _env(CONTROL):
        assert _take(KEYS["s02"], aid, sales=newer).status_code == 200
        assert _take(KEYS["s02"], aid, sales=older).status_code == 200
        assert _archived(aid) == [("owner-1", 3, 900, 1)], "older retry must not overwrite newer archive"
        assert _take(KEYS["s02"], aid, sales=empty_newer).status_code == 200
        assert _archived(aid) == [("owner-1", 3, 900, 1)], "empty placeholder retry must not clobber populated archive"
        r_leg = _take(KEYS["s02"], gen_aid, sales=None, legacy=True)
        assert r_leg.status_code == 422, "legacy=True must not bypass archiving for a Creator with a link_gen"
        assert _left(gen_aid) == []


if __name__ == "__main__":
    _harness.run()
