from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import _harness  # noqa: E402

OF_PLACED = "123456"
FANSLY_PLACED = "999888"
INTAKE_ACTIVE = "555444"
LEFT_PLACED = "666555"
UNPLACED = "777777777"

_root = Path(tempfile.mkdtemp(prefix="cell_grant_ctl_"))
atexit.register(shutil.rmtree, _root, True)
_accounts_dir = _root / "accounts"
_accounts_dir.mkdir(parents=True, exist_ok=True)
_placement = _root / "placement.json"
_placement.write_text(json.dumps({
    "schema": 1,
    "agency": "acme",
    "generation": 1,
    "written_at": "2026-12-15T10:00:00Z",
    "by": "fleet.py",
    "min_cell_proto": 1,
    "intake": "s02",
    "cells": {
        "s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
        "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"},
    },
    "accounts": {
        f"onlyfans:{OF_PLACED}": "s02",
        f"fansly:{FANSLY_PLACED}": "s02",
        f"onlyfans:{LEFT_PLACED}": "s02",
    },
}))

os.environ.update({
    "OI_CELL_MAP": str(_placement),
    "OI_CELL_ID": "s01",
    "OI_CELL_ROLE": "control",
    "OI_ACCOUNTS": "",
    "OI_EPOCH": "1",
    "ALLOW_ANONYMOUS_ADMIN": "1",
})

_harness.bootstrap()

from sqlalchemy import select, text  # noqa: E402
import accounts  # noqa: E402
import creator_reservations  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, LeftCreator, User, UserAccount  # noqa: E402

accounts.ACCOUNTS_DIR = _accounts_dir
accounts.SESSIONS_DIR = _root
accounts.ACTIVE_FILE = _root / "active.json"
accounts.MIGRATED_MARKER = _root / ".migrated"

creator_reservations.install(os.environ["CHATTERLY_DB_URL"])
client = _harness.make_client()


async def _seed_user_and_intake() -> tuple[str, str, str]:
    uid = uuid.uuid4().hex
    mid = uuid.uuid4().hex
    uname = f"agency_{uid[:8]}"
    mname = f"master_{mid[:8]}"
    async with get_session() as s:
        s.add(User(id=uid, username=uname, password="pw", is_admin=False))
        s.add(User(id=mid, username=mname, password="pw", is_admin=True))
        s.add(LeftCreator(account_id=LEFT_PLACED, platform="onlyfans", left_at=datetime(2026, 12, 14), by_user_id=uid))
        await s.execute(text(
            "INSERT INTO creator_reservations (account_id, platform, cell, state, expires_at)"
            " VALUES (:aid, 'onlyfans', 's02', 'active', NULL)"
        ), {"aid": INTAKE_ACTIVE})
    return uid, uname, mname


def _login(username: str):
    c = _harness.make_client()
    r = c.post("/auth/login", json={"username": username, "password": "pw"})
    assert r.status_code == 200, (username, r.status_code, r.text)
    return c


async def _has_grant(uid: str, account_id: str) -> bool:
    async with get_session() as s:
        row = (await s.execute(
            select(UserAccount.account_id)
            .where(UserAccount.user_id == uid, UserAccount.account_id == account_id)
        )).scalar_one_or_none()
        return row is not None


async def _has_account_row(account_id: str) -> bool:
    async with get_session() as s:
        return await s.get(Account, account_id) is not None


def case_grant_placed_and_intake_accounts_on_control():
    uid, uname, mname = asyncio.run(_seed_user_and_intake())
    pw = os.environ["ADMIN_PASSWORD"]
    master = _login(mname)
    owner = _login(uname)

    anon = client.post(f"/admin/users/{uid}/accounts", json={"account_id": OF_PLACED, "admin_password": pw})
    assert anon.status_code == 401, (anon.status_code, anon.text)
    assert not asyncio.run(_has_grant(uid, OF_PLACED))

    non_master = owner.post(f"/admin/users/{uid}/accounts", json={"account_id": OF_PLACED, "admin_password": pw})
    assert non_master.status_code == 403, (non_master.status_code, non_master.text)
    assert not asyncio.run(_has_grant(uid, OF_PLACED))

    for aid in (OF_PLACED, FANSLY_PLACED, INTAKE_ACTIVE):
        r = master.post(f"/admin/users/{uid}/accounts", json={"account_id": aid, "admin_password": pw})
        assert r.status_code == 200, (aid, r.status_code, r.text)
        assert r.json() == {"ok": True, "user_id": uid, "account_id": aid}
        assert asyncio.run(_has_grant(uid, aid)), f"UserAccount missing for {aid}"

    again = master.post(f"/admin/users/{uid}/accounts", json={"account_id": OF_PLACED, "admin_password": pw})
    assert again.status_code == 200, (again.status_code, again.text)
    assert asyncio.run(_has_grant(uid, OF_PLACED))

    left = master.post(f"/admin/users/{uid}/accounts", json={"account_id": LEFT_PLACED, "admin_password": pw})
    assert left.status_code == 409, (left.status_code, left.text)
    assert not asyncio.run(_has_grant(uid, LEFT_PLACED))
    assert not asyncio.run(_has_account_row(LEFT_PLACED))

    miss = master.post(f"/admin/users/{uid}/accounts", json={"account_id": UNPLACED, "admin_password": pw})
    assert miss.status_code == 404, (miss.status_code, miss.text)
    assert not asyncio.run(_has_grant(uid, UNPLACED))


def test_grant_placed_and_intake_accounts_on_control():
    case_grant_placed_and_intake_accounts_on_control()


if __name__ == "__main__":
    _harness.run(case_grant_placed_and_intake_accounts_on_control)
