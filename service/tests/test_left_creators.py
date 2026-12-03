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
import time  # noqa: E402
import uuid  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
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


def _pending(aid: str) -> list:
    return _q("SELECT platform, by_user_id FROM left_pending WHERE account_id = ?", (aid,))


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


def case_data_cell_hard_delete_tells_control_in_the_background():
    uid = uuid.uuid4().hex
    _creator(GONE, uid)
    before = datetime.utcnow()
    with _env(DATA), _control_answers(200) as seen:
        spawned = asyncio.run(_remove(GONE, uid))
        assert set(spawned) == {f"account-purge:{GONE}"}, spawned
        assert _pending(GONE) == [("onlyfans", uid)]
        assert asyncio.run(left_creators.tell_control(GONE)) is False
        assert seen == [], "Control must not hear of the leave before local purge commits"
        asyncio.run(spawned[f"account-purge:{GONE}"])
        assert _pending(GONE)
        assert asyncio.run(left_creators.tell_control(GONE))
        assert not _pending(GONE)
    assert [(r.method, str(r.url)) for r in seen] == [("POST", "http://control.cells.test/fleet/accounts/left")]
    body = json.loads(seen[0].content)
    assert {k: v for k, v in body.items() if k != "left_at"} == {"platform": "onlyfans", "account_id": GONE,
                                                                    "by_user_id": uid}
    assert before <= datetime.fromisoformat(body["left_at"]) <= datetime.utcnow(), body
    assert seen[0].headers["authorization"] == f"Bearer {KEYS['s02']}"
    assert _pending(GONE) == [], "Control's ack clears the pending leave"
    assert _left(GONE) == [], "a data Cell never writes the copied tombstone itself"


def case_data_cell_placeholder_delete_still_tells_control():
    uid = uuid.uuid4().hex
    _creator(STRAY, uid, folder=False)
    with _env(DATA), _control_answers(200):
        spawned = asyncio.run(_remove(STRAY, uid))
        assert set(spawned) == {f"creator-left:{STRAY}"}, spawned
        assert _pending(STRAY) == [("onlyfans", uid)]
        assert asyncio.run(spawned[f"creator-left:{STRAY}"]) is True
    assert _pending(STRAY) == []
    _x("DELETE FROM user_accounts WHERE account_id = ?", (STRAY,))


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
    assert seen == [] and not any(str(s).startswith("creator-left:") for s in spawned)
    assert _left(aid) == [("onlyfans", uid)] and _pending(aid) == []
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
    assert _left(aid) == [] and _pending(aid) == []


def case_committed_leave_waits_for_local_cleanup_after_teardown_error():
    uid, aid = uuid.uuid4().hex, "2000013"
    _creator(aid, uid)
    with _env({**DATA, "OI_ACCOUNTS": f"{DATA['OI_ACCOUNTS']},onlyfans:{aid}"}), _control_answers(200) as seen:
        with patch.object(account_registry, "remove_pending_session", side_effect=OSError("disk")):
            spawned = asyncio.run(_remove(aid, uid))
        assert set(spawned) == {f"account-purge:{aid}"}, spawned
        assert _pending(aid) == [("onlyfans", uid)]
        assert aid not in left_creators._pending_ids()
        assert asyncio.run(left_creators.tell_control(aid)) is False
        assert not seen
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
        assert not seen and asyncio.run(left_creators.tell_control(aid))
        assert len(seen) == 1 and not _pending(aid)


def _save(aid: str) -> None:
    asyncio.run(left_creators.begin(aid, "onlyfans", "u", here=False))


def case_tell_control_sends_once_and_persists_final_refusal():
    aid = "2000030"
    with _env(DATA):
        _save(aid)
        with _control_answers(httpx.ConnectError("down"), 503, 409, (403, "forbidden"), 200) as seen:
            for attempt in range(4):
                assert asyncio.run(left_creators.tell_control(aid)) is False
                assert len(seen) == attempt + 1 and aid in left_creators._pending_ids()
            assert asyncio.run(left_creators.tell_control(aid)) is True
        for answer, failure in (((403, {"error": "not_owner"}), "not_owner"), (422, "422"),
                                ((409, {"error": "held_elsewhere"}), "held_elsewhere"), ((409, {"error": "stale_margin"}), "stale_margin")):
            _save(aid)
            with _control_answers(answer, 200) as seen:
                assert asyncio.run(left_creators.tell_control(aid)) is False
                assert asyncio.run(left_creators.tell_control(aid)) is False
            assert len(seen) == 1 and aid not in left_creators._pending_ids()
            assert _q("SELECT failure FROM left_pending WHERE account_id = ?", (aid,)) == [(failure,)]
            left_creators.linked(aid, "onlyfans")
            assert _pending(aid) == []



def case_pending_leave_survives_a_restart_and_a_readd_cancels_it():
    aid, back = "2000031", "2000032"
    with _env(DATA):
        _save(aid)
        _save(back)
        with patch.object(account_registry, "_CELLS", True), \
                patch.object(creator_reservations, "admit", lambda a, p: None):
            account_registry.ensure_platform(back, "onlyfans")
        assert _pending(back)
        left_creators.linked(back, "onlyfans")
        assert _pending(back) == [], "re-add on the Cell cancels the pending leave"
        ids = left_creators._pending_ids()
        assert aid in ids and back not in ids, ids
        with _control_answers(200) as seen:
            assert asyncio.run(left_creators.tell_control(aid)) is True
        assert len(seen) == 1 and _pending(aid) == []


def case_resend_loop_survives_errors_and_retries_a_refused_leave():
    aid = "2000034"
    real = left_creators._pending_ids
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real()

    async def run():
        task = asyncio.create_task(left_creators.resend_forever(idle_s=0, max_s=0))
        while _pending(aid):
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    with _env(DATA):
        _save(aid)
        with patch.object(left_creators, "_pending_ids", flaky), _control_answers(503, 200) as seen:
            asyncio.run(asyncio.wait_for(run(), 10))
    mine = [r for r in seen if json.loads(r.content)["account_id"] == aid]
    assert len(calls) >= 3 and len(mine) == 2, (len(calls), len(mine))


LEFT_AT = "2026-06-01T10:00:00"


def _take(key: str | None, aid: str, platform: str = "onlyfans", left_at: str = LEFT_AT):
    app = FastAPI()
    app.include_router(left_creators.router)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return TestClient(app).post("/fleet/accounts/left", headers=headers,
                                json={"platform": platform, "account_id": aid, "by_user_id": "owner-1",
                                      "left_at": left_at})


def case_control_refuses_to_purge_another_agencys_grant():
    aid = "2000019"
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))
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
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))
    _creator(aid, uid, folder=False)
    _x("INSERT INTO creator_reservations (account_id, platform, cell, state) VALUES (?, 'onlyfans', 's02', 'active')",
       (aid,))
    with _env(CONTROL):
        assert _take(None, aid).status_code == 403
        r = _take(KEYS["s03"], aid)
        assert (r.status_code, r.json()) == (403, {"detail": {"error": "not_owner"}}), r.text
        assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(1,)]
        r = _take(KEYS["s02"], aid)
        assert (r.status_code, r.json()) == (200, {"left": True}), r.text
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(0,)]
    assert _q("SELECT count(*) FROM creator_reservations WHERE account_id = ?", (aid,)) == [(0,)]
    assert _left(aid) == [("onlyfans", "owner-1")]
    assert _q("SELECT left_at FROM left_creators WHERE account_id = ?", (aid,)) == [("2026-06-01 10:00:00.000000",)]
    path = str(creator_reservations.db_path(sync_database_url()))
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "active")[0] == 200
    assert _left(aid) == [("onlyfans", "owner-1")], "an automated activation never clears the tombstone"
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "pending")[0] == 200
    assert _left(aid), "admission does not prove a session was persisted"
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "active", linked=True)[0] == 200
    assert _left(aid) == [], "verified link clears the tombstone"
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


def case_control_refuses_a_leave_older_than_a_readd():
    uid = "owner-1"
    aid = "2000021"
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))
    _creator(aid, uid, folder=False)
    path = str(creator_reservations.db_path(sync_database_url()))
    readd = datetime(2026, 6, 1, 12, tzinfo=timezone.utc).timestamp()
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "pending", now=readd)[0] == 200
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "active", now=readd + 60)[0] == 200
    with _env(CONTROL):
        r = _take(KEYS["s02"], aid, left_at="2026-06-01T11:59:00")
        assert (r.status_code, r.json()) == (409, {"detail": {"error": "stale"}}), r.text
        assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(1,)]
        assert _q("SELECT state FROM creator_reservations WHERE account_id = ?", (aid,)) == [("active",)]
        assert _left(aid) == []
        r = _take(KEYS["s02"], aid, left_at="2026-06-01T12:00:02Z")
        assert (r.status_code, r.json()) == (409, {"detail": {"error": "stale_margin"}}), r.text
        assert not account_purge.pending(aid)
        assert not _q("SELECT 1 FROM account_purges WHERE account_id = ?", (aid,))
        r = _take(KEYS["s02"], aid, left_at="2026-06-01T12:01:00Z")
        assert r.status_code == 200, r.text
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    assert _left(aid) == [("onlyfans", "owner-1")]


def case_control_refuses_a_claim_while_the_leave_purges():
    uid = "owner-1"
    aid = "2000022"
    placement = json.loads(PLACEMENT.read_text())
    placement["accounts"][f"onlyfans:{aid}"] = "s02"
    PLACEMENT.write_text(json.dumps(placement))
    _creator(aid, uid, folder=False)
    path = str(creator_reservations.db_path(sync_database_url()))
    real = account_purge.purge_account
    claims = []

    async def purge(a, **kw):
        account_purge._pending.discard(a)
        claims.append(await asyncio.to_thread(creator_reservations.reserve, path, "s02", "onlyfans", a, "pending"))
        return await real(a, **kw)
    with _env(CONTROL), patch.object(account_purge, "purge_account", purge):
        r = _take(KEYS["s02"], aid)
    assert r.status_code == 200, r.text
    assert claims == [(409, {"error": "purge_running", "account_id": aid})], claims
    account_purge._running.add(aid)
    try:
        assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "pending")[0] == 409
    finally:
        account_purge._running.discard(aid)
    assert creator_reservations.reserve(path, "s02", "onlyfans", aid, "pending")[0] == 200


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
        assert _take(KEYS["s02"], aid).status_code == 200
    assert _q("SELECT count(*) FROM user_accounts WHERE account_id = ?", (aid,)) == [(0,)]
    _x("DELETE FROM left_creators WHERE account_id = ?", (aid,))


def case_cell_sends_its_delete_time_and_a_stale_answer_acks():
    aid = "2000033"
    with _env(DATA):
        _save(aid)
        sent = _q("SELECT left_at FROM left_pending WHERE account_id = ?", (aid,))[0][0]
        real = httpx.AsyncClient
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(409, json={"detail": {"error": "stale"}})
        left_creators.httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
        try:
            assert asyncio.run(left_creators.tell_control(aid)) is False
        finally:
            left_creators.httpx.AsyncClient = real
    assert [b["left_at"] for b in seen] == [sent]
    assert _pending(aid) == [], "Control's stale answer is final"


def case_cell_sweep_purges_tombstoned_creators_but_not_a_fresh_readd():
    _creator(STRAY, folder=False)
    _creator(BACK)
    _x("INSERT INTO left_creators (account_id, platform, left_at) VALUES (?, 'onlyfans', '2026-01-01 00:00:00')",
       (STRAY,))
    _x("INSERT INTO left_creators (account_id, platform, left_at) VALUES (?, 'onlyfans', '2026-01-01 00:00:00')",
       (BACK,))
    (account_registry.ACCOUNTS_DIR / BACK / "latest.json").write_text("{}")
    gone = _sweep()
    assert gone == [STRAY], gone
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (STRAY,)) == [(0,)]
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (BACK,)) == [(1,)]
    assert _left(STRAY) == [("onlyfans", None)], "the sweep keeps the tombstone"
    t = time.time() - 10 * 86400
    os.utime(account_registry.ACCOUNTS_DIR / BACK / "latest.json", (t, t))
    _x("UPDATE left_creators SET left_at = datetime('now') WHERE account_id = ?", (BACK,))
    assert _sweep() == [BACK], "an old (copied) session is no re-add"
    assert not (account_registry.ACCOUNTS_DIR / BACK).exists()
    assert _sweep() == []


def case_sweep_keeps_a_failed_purge_retryable():
    aid = "2000043"
    _creator(aid, folder=False)
    _x("INSERT INTO left_creators (account_id, platform, left_at) VALUES (?, 'onlyfans', '2026-01-01')", (aid,))
    with patch.object(account_registry, "clear_creator_files", side_effect=OSError("disk")):
        assert _sweep() == []
    assert account_purge.pending(aid)
    assert _sweep() == [aid]
    assert not account_purge.pending(aid)


def case_sweep_keeps_a_different_platform_with_the_same_id():
    aid = "2000044"
    _creator(aid)
    (account_registry.ACCOUNTS_DIR / aid / "meta.json").write_text(json.dumps({"id": aid, "platform": "fansly"}))
    _x("INSERT INTO left_creators (account_id, platform, left_at) VALUES (?, 'onlyfans', '2026-01-01')", (aid,))
    assert _sweep() == []
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (aid,)) == [(1,)]


def _sweep() -> list[str]:
    with _relay_quiet():
        return asyncio.run(left_creators.sweep(DB))


def case_sweep_skips_a_creator_being_removed_and_an_unreadable_left_at():
    busy, odd = "2000040", "2000041"
    for aid, at in ((busy, "2026-01-01 00:00:00"), (odd, "not a time")):
        _creator(aid, folder=False)
        _x("INSERT INTO left_creators (account_id, platform, left_at) VALUES (?, 'onlyfans', ?)", (aid, at))
    asyncio.run(account_purge.mark(busy))
    try:
        assert _sweep() == []
    finally:
        asyncio.run(account_purge.clear_mark(busy))
    assert _q("SELECT count(*) FROM accounts WHERE id IN (?, ?)", (busy, odd)) == [(2,)]
    assert _sweep() == [busy], "an unreadable left_at never purges"
    assert _q("SELECT count(*) FROM accounts WHERE id = ?", (odd,)) == [(1,)]


if __name__ == "__main__":
    _harness.run()
