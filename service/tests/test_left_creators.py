#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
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
CONTROL = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "control", "OI_CELL_ID": "s01",
           "OI_CELL_COPY_KEYS": ",".join(f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in KEYS.items())}
DATA = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "data", "OI_CELL_ID": "s02",
        "OI_ACCOUNTS": ",".join(f"onlyfans:{a}" for a in (GONE, KEPT, BACK, STRAY)),
        "OI_CELL_CONTROL_URL": "http://control.cells.test/", "OI_CELL_COPY_KEY": KEYS["s02"]}
creator_reservations.install(sync_database_url())
OFClient.SIGNED_WAIT_S = 0


@contextmanager
def _env(values: dict):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextmanager
def _control_answers(*answers):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient
    left = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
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


def _approve(gen: int | None = None, during=None):
    def answer(request: httpx.Request) -> httpx.Response:
        if during:
            during(json.loads(request.content))
        return httpx.Response(200, json={"left": True, "link_gen": gen})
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
    assert asked == [{"platform": "onlyfans", "account_id": GONE, "by_user_id": uid, "link_gen": 7}], asked
    assert seen[0].headers["authorization"] == f"Bearer {KEYS['s02']}"
    assert not account_purge.pending(GONE) and not account_registry.is_account(GONE)
    assert _left(GONE) == [], "a data Cell never writes the copied tombstone itself"


def case_data_cell_keeps_a_readd_that_raced_the_approval_and_says_so():
    uid, aid = uuid.uuid4().hex, "2000052"
    _creator(aid, uid)
    _gen(aid, 3)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), \
            _control_answers(_approve(3, lambda body: _gen(aid, 4))) as seen:
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("a kept re-add answered ok")
        except HTTPException as e:
            assert (e.status_code, e.detail["error"]) == (409, "relinked"), e.detail
    assert len(seen) == 1
    assert account_registry.is_account(aid) and not account_purge.pending(aid)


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
                                  (422, 503, "control_unreachable"), (500, 503, "control_unreachable")):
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


def _take(key: str | None, aid: str, platform: str = "onlyfans", link_gen: int | None = None):
    app = FastAPI()
    app.include_router(left_creators.router)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"platform": platform, "account_id": aid, "by_user_id": "owner-1", "link_gen": link_gen}
    return TestClient(app).post("/fleet/accounts/left", headers=headers, json=body)


def _place(aid: str) -> None:
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))


PATH = str(db_path(sync_database_url()))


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
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": None}), r.text
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM creator_reservations WHERE account_id = ?", (aid,)) == [(0,)]
    assert _left(aid) == [("onlyfans", "owner-1")]
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active") == \
        (409, {"error": "left", "account_id": aid}), "an activation without a newer gen never revives a Creator that left"
    assert _left(aid) == [("onlyfans", "owner-1")]
    status, out = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")
    assert status == 200 and _left(aid), "admission does not prove a session was persisted"
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=out["link_gen"])[0] == 200
    assert _left(aid) == [], "an activation newer than the leave clears the tombstone"
    with _env({**CONTROL, "OI_CELL_MAP": str(_dir / "missing.json")}):
        assert _take(KEYS["s02"], aid).status_code == 503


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
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": first + 1}), r.text
        r = _take(KEYS["s02"], aid, link_gen=first + 1)
        assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": first + 1}), "a retried leave is idempotent"
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT link_gen FROM left_creators WHERE account_id = ?", (aid,)) == [(first + 1,)]
    assert _q("SELECT gen FROM creator_links WHERE account_id = ?", (aid,)) == [(first + 1,)], "the counter outlives a purge"
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[1]["link_gen"] == first + 2


def case_control_accepts_any_gen_once_no_claim_lives():
    aid = "2000023"
    _place(aid)
    _creator(aid, "owner-1", folder=False)
    gen = creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending", now=time.time() - 3600)[1]["link_gen"]
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid)
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": gen}), r.text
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
    assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "pending")[0] == 200


def case_control_leave_is_durable_before_the_first_purge_chunk():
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
    for late in (gen, gen - 1, None):
        assert creator_reservations.reserve(PATH, "s02", "onlyfans", aid, "active", link_gen=late) == \
            (409, {"error": "left", "account_id": aid}), late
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
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": old}), r.text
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


def _x3_relinked(aid: str, ended: object) -> None:
    assert isinstance(ended, HTTPException) and (ended.status_code, ended.detail["error"]) == (409, "relinked"), ended
    assert not account_purge.pending(aid) and account_registry.is_account(aid)


def case_x3_bootstrap_racing_a_leave_keeps_the_newer_login():
    import session_bootstrap

    def save(aid):
        return lambda: session_bootstrap.persist_session(
            aid, profile_id="p", page_url="u", x_bc="b", x_of_rev="r", user_agent="ua", rules={}, samples=[],
            last_sign_seen="s", last_time_seen=0, chunk_url="c", chunk_code="x", cookies=[], make_active=False)
    for aid, save_first in (("2000054", True), ("2000060", False)):
        out, ended = _x3_race(aid, save(aid), save_first=save_first, admit_gen=4)
        _x3_relinked(aid, ended)
        if save_first:
            assert "error" not in out and out["path"].exists(), out
        else:
            assert isinstance(out.get("error"), account_purge.AccountWriteConflict), out


def case_x3_fansly_save_cannot_land_after_the_leave_marks():
    import fansly_backend
    aid = "2000059"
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
    assert (r.status_code, r.json()) == (200, {"left": True, "link_gen": 5}), r.text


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


def case_a_failed_gen_read_after_the_mark_leaves_no_mark():
    uid, aid = uuid.uuid4().hex, "2000062"
    _creator(aid, uid)
    _gen(aid, 3)
    real, reads = creator_links.get, []

    def get(a, db=None):
        reads.append(a)
        if len(reads) > 1:
            raise sqlite3.OperationalError("database is locked")
        return real(a, db)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(_approve(3)), \
            patch.object(creator_links, "get", get):
        try:
            asyncio.run(_remove(aid, uid))
            raise AssertionError("a failed gen read answered ok")
        except sqlite3.OperationalError:
            pass
    assert not account_purge.pending(aid) and _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,)) == []
    assert account_registry.is_account(aid)
    _tomb(aid, 3)
    with patch.object(creator_links, "get", lambda a, db=None: (_ for _ in ()).throw(sqlite3.OperationalError("x"))):
        try:
            _sweep()
            raise AssertionError("a failed gen read swept")
        except sqlite3.OperationalError:
            pass
    assert not account_purge.pending(aid) and account_registry.is_account(aid)


if __name__ == "__main__":
    _harness.run()
