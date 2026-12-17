#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import event as sa_event, text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import agency_copy  # noqa: E402
import chatter_identity_cache  # noqa: E402
import img_api  # noqa: E402
import left_creators  # noqa: E402
import permission_cache  # noqa: E402
import vault_stills  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, ChatterFolderAccess, VaultItem  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
MID = 900101
_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
_URL = "https://cdn2.onlyfans.com/files/nsq_test.jpg"

_orig_get_account = account_registry.get_account
account_registry.get_account = (
    lambda a: {"id": a, "nickname": a} if a in (AID, "1000099") else _orig_get_account(a)
)
vault_stills.THUMB_DIR = Path(tempfile.mkdtemp(prefix="nsq_auth_thumbs_"))
img_api._IMG_CACHE_DIR = Path(tempfile.mkdtemp(prefix="nsq_auth_img_"))
vault_stills.write(vault_stills.thumb_path(AID, MID), _JPEG)
vault_stills.write(vault_stills.thumb_path("1000099", MID), _JPEG)
vault_stills.write(vault_stills.image_path(AID, MID), _JPEG)
vault_stills.write(vault_stills.poster_path(AID, MID, 0), _JPEG)
_HASH = img_api._img_hash_remember(AID, _URL)
_bin_p, _ct_p = img_api._img_cache_paths(img_api._img_cache_key(_URL, AID))
_bin_p.parent.mkdir(parents=True, exist_ok=True)
_bin_p.write_bytes(_JPEG)
_ct_p.write_text("image/jpeg")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count_sql(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _stmts(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


async def _seed_vault():
    async with get_session() as s:
        s.add(VaultItem(
            account_id=AID,
            media_id=MID,
            kind="photo",
            raw_json=json.dumps({"id": MID, "type": "photo", "listStates": [{"id": 12, "type": "custom"}]}),
            of_folder_ids=json.dumps([12]),
            created_at=datetime(2026, 1, 1),
            search_text="photo",
            tags="[]",
            of_terms="[]",
        ))
        s.add(ChatterFolderAccess(
            chatter_id=IDS["chatter_a"],
            account_id=AID,
            folder_id=12,
            folder_name="f12",
            created_at=datetime.utcnow(),
        ))
    await seed_pre_enforcement_install()


asyncio.run(_seed_vault())


def case_owner_session_single_query_and_me_zero_extra():
    owner = fx.login_owner("agency_a_owner")
    permission_cache.invalidate()
    r1, q1 = _stmts(lambda: owner.get("/auth/me"))
    assert r1.status_code == 200 and r1.json()["user_id"] == IDS["agency_a_owner"], r1.text
    assert r1.json()["created_at"] is not None, r1.json()
    assert len(q1) <= 1, f"owner /auth/me ran {len(q1)} queries (expected 1): {q1}"

    r2, q2 = _stmts(lambda: owner.get(f"/img/by-hash/{_HASH}?account_id={AID}"))
    assert r2.status_code == 200, r2.status_code
    assert len(q2) <= 1, f"owner /img/by-hash ran {len(q2)} queries (expected 1): {q2}"


def case_livez_zero_db_hits():
    owner = fx.login_owner("agency_a_owner")
    chatter = fx.login_chatter("chatter_a")
    permission_cache.invalidate()
    chatter_identity_cache.invalidate()
    r1, q1 = _stmts(lambda: owner.get("/livez"))
    r2, q2 = _stmts(lambda: chatter.get("/livez"))
    assert r1.status_code == 200 and r2.status_code == 200
    assert len(q1) == 0, f"owner /livez ran {len(q1)} queries: {q1}"
    assert len(q2) == 0, f"chatter /livez ran {len(q2)} queries: {q2}"


def case_chatter_agency_context_cached_and_invalidated():
    chatter = fx.login_chatter("chatter_a")
    r0 = chatter.get(f"/admin/sensitive-words?account_id={AID}")
    assert r0.status_code == 200, r0.text
    _, q1 = _stmts(lambda: chatter.get(f"/admin/sensitive-words?account_id={AID}"))
    agency_sels = [q for q in q1 if "user_accounts" in q.lower() or "chatter_account_access" in q.lower()]
    assert len(agency_sels) == 0, f"warm agency_context still queried {agency_sels}"

    extra_aid = "1000099"
    async def _add_acct():
        async with get_session() as s:
            s.add(Account(id=extra_aid, nickname="extra"))
    asyncio.run(_add_acct())
    here = fx.login_owner("agency_a_owner")
    master = fx.login_owner("agency_master")
    pw = os.environ["ADMIN_PASSWORD"]
    assert here.get(f"/admin/vault-ai/thumb?account_id={extra_aid}&media_id={MID}").status_code == 403
    r = master.post(f"/admin/users/{IDS['agency_a_owner']}/accounts",
                    json={"account_id": extra_aid, "admin_password": pw})
    assert r.status_code == 200, r.text
    assert here.get(f"/admin/vault-ai/thumb?account_id={extra_aid}&media_id={MID}").status_code != 403

    async def _core_revoke():
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM user_accounts WHERE user_id = :u AND account_id = :a"),
                {"u": IDS["agency_a_owner"], "a": extra_aid},
            )
    asyncio.run(_core_revoke())
    assert here.get(f"/admin/vault-ai/thumb?account_id={extra_aid}&media_id={MID}").status_code == 403

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        left_creators.rejoin(con, extra_aid, "onlyfans", IDS["agency_a_owner"])
        con.commit()
    finally:
        con.close()
    assert here.get(f"/admin/vault-ai/thumb?account_id={extra_aid}&media_id={MID}").status_code != 403
    asyncio.run(_core_revoke())


def case_cross_process_revocations_apply_immediately():
    here = fx.login_owner("agency_a_owner")
    there = fx.login_owner("agency_a_owner")
    assert there.get("/auth/me").json()["user_id"] == IDS["agency_a_owner"]
    assert here.post("/auth/sessions/revoke-others").status_code == 200
    assert there.get("/auth/me").json() is None, "in-process revoked owner session was accepted"

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        future = (datetime.utcnow() + timedelta(seconds=60)).isoformat(sep=" ")
        con.execute("UPDATE users SET sessions_valid_after = ? WHERE id = ?", (future, IDS["agency_a_owner"]))
        con.commit()
    finally:
        con.close()
    assert here.get("/auth/me").json() is None, "cross-process sessions_valid_after revoke lagged"

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute("UPDATE users SET sessions_valid_after = NULL WHERE id = ?", (IDS["agency_a_owner"],))
        con.commit()
    finally:
        con.close()

    chatter = fx.login_chatter("chatter_a")
    path = f"/admin/vault-ai/thumb?account_id={AID}&media_id={MID}"
    assert chatter.get(path).status_code == 200

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute(
            "UPDATE chatter_folder_access SET folder_id = 999 WHERE chatter_id = ? AND account_id = ?",
            (IDS["chatter_a"], AID),
        )
        con.commit()
    finally:
        con.close()
    assert chatter.get(path).status_code == 404, "cross-process folder revoke lagged"

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute(
            "UPDATE chatter_folder_access SET folder_id = 12 WHERE chatter_id = ? AND account_id = ?",
            (IDS["chatter_a"], AID),
        )
        con.execute(
            "UPDATE vault_items SET of_folder_ids = '[999]' WHERE account_id = ? AND media_id = ?",
            (AID, MID),
        )
        con.commit()
    finally:
        con.close()
    assert chatter.get(path).status_code == 404, "cross-process vault_items move lagged"

    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute(
            "UPDATE vault_items SET of_folder_ids = '[12]' WHERE account_id = ? AND media_id = ?",
            (AID, MID),
        )
        con.commit()
    finally:
        con.close()
    assert chatter.get(path).status_code == 200


def case_caches_bounded_ttl_and_table_cache_hooks():
    assert 0 < permission_cache.TTL_S <= 45.0, permission_cache.TTL_S
    assert permission_cache.MAX_ENTRIES <= 4096
    assert getattr(chatter_identity_cache, "MAX_ENTRIES", 10**9) <= 4096

    saved_max = chatter_identity_cache.MAX_ENTRIES
    chatter_identity_cache.MAX_ENTRIES = 3
    chatter_identity_cache.invalidate()
    try:
        gen = chatter_identity_cache.generation()
        for i in range(5):
            chatter_identity_cache.store(f"c{i}", object(), gen)
        assert len(chatter_identity_cache._entries) <= 3
    finally:
        chatter_identity_cache.MAX_ENTRIES = saved_max
        chatter_identity_cache.invalidate()

    assert hasattr(permission_cache, "TableCache") and hasattr(permission_cache, "session_dirty")
    tc = permission_cache.TableCache(frozenset({"vault_items"}))
    g0 = tc.generation()
    tc.store(("k",), "v", g0)
    assert tc.get(("k",)) == "v"
    agency_copy._notify_apply(_harness.DB_PATH, {"vault_items"}, set())
    assert tc.get(("k",)) is None


_harness.run()
