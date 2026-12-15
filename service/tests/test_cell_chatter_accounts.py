from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import _harness  # noqa: E402

OWNED_DEAD = "900539700124344401"
OWNED_WATCHER = "900539700124344402"
OWNED_ACTIVE = "900539700124344404"
OTHER_CELL = "900539700124344403"

_root = Path(tempfile.mkdtemp(prefix="cell_chatter_accts_"))
atexit.register(shutil.rmtree, _root, True)
_key_dir = _root / "actor"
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
    "cells": {
        "s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
        "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"},
        "s03": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:3", "role": "data", "state": "live"},
    },
    "accounts": {
        f"onlyfans:{OWNED_DEAD}": "s02",
        f"fansly:{OWNED_WATCHER}": "s02",
        f"onlyfans:{OWNED_ACTIVE}": "s02",
        f"onlyfans:{OTHER_CELL}": "s03",
    },
}))

import actor_token  # noqa: E402

_PUB = actor_token.new_key(_key_dir)

os.environ.update({
    "OI_CELL_MAP": str(_placement),
    "OI_CELL_ID": "s02",
    "OI_CELL_ROLE": "data",
    "OI_CELL_ACTOR_PUBKEY": _PUB,
    "OI_ACCOUNTS": f"onlyfans:{OWNED_DEAD},fansly:{OWNED_WATCHER},onlyfans:{OWNED_ACTIVE}",
    "OI_EPOCH": "1",
    "CHATTERLY_AGENCY_COPY_MAX_AGE_S": "3600",
})

_harness.bootstrap()

import accounts as account_registry  # noqa: E402
import agency_copy  # noqa: E402
import permission_cache  # noqa: E402
import shared_refresher  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountHealth, Chatter, ChatterUser, User, UserAccount  # noqa: E402

account_registry.ACCOUNTS_DIR = _accounts_dir
account_registry.SESSIONS_DIR = _root
account_registry.ACTIVE_FILE = _root / "active.json"
account_registry.MIGRATED_MARKER = _root / ".migrated"

client = _harness.make_client()


def _data_role(active: bool) -> None:
    role = "data" if active else "control"
    os.environ["OI_CELL_ROLE"] = role
    actor_token.ROLE = role
    actor_token.DATA = active
    os.environ["OI_CELL_ID"] = "s02" if active else "s01"


async def _seed() -> tuple[str, str]:
    uid = f"owner_{uuid.uuid4().hex[:8]}"
    cid = f"chatter_{uuid.uuid4().hex[:8]}"
    async with get_session() as s:
        s.add(User(id=uid, username=f"u_{uid[-6:]}", password="pw", is_admin=False))
        s.add(Chatter(id=cid, username=f"c_{cid[-6:]}", password="pw", is_active=True))
        await s.flush()
        s.add(ChatterUser(chatter_id=cid, user_id=uid))
        for aid, name in ((OWNED_DEAD, "Ella"), (OWNED_WATCHER, "Bella"), (OWNED_ACTIVE, "Cleo"), (OTHER_CELL, "Cora")):
            s.add(Account(id=aid, nickname=name))
        await s.flush()
        for aid in (OWNED_DEAD, OWNED_WATCHER, OWNED_ACTIVE, OTHER_CELL):
            s.add(UserAccount(user_id=uid, account_id=aid))
        s.add(AccountHealth(
            account_id=OWNED_DEAD,
            session_dead_at=datetime(2026, 12, 15, 9, 0, 0),
            session_dead_reason="wrong_user",
            deactivated_at=datetime(2026, 12, 15, 9, 5, 0),
        ))
    permission_cache.invalidate()
    account_registry.upsert_account(OWNED_DEAD, nickname="Ella", platform="onlyfans")
    account_registry.upsert_account(OWNED_WATCHER, nickname="Bella", platform="fansly", role="watcher")
    account_registry.upsert_account(OWNED_ACTIVE, nickname="Cleo", platform="onlyfans")
    (account_registry.account_dir(OWNED_ACTIVE) / "latest.json").write_text("{}")
    shared_refresher._state.shown[OWNED_DEAD] = {"cycle_s": 120, "live": "ok", "values": {"unread": 3}}
    shared_refresher._at_ms[OWNED_DEAD] = 1_765_800_000_000
    return uid, cid


def _with_chatter_token(cid: str, *, ggen: int, accounts: list[str] | None = None) -> str:
    os.environ["OI_CELL_ACTOR_KEY_FILE"] = str(_key_dir / "actor_ed25519.pem")
    actor_token._private = None
    actor_token._agency = "acme"
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    pem = (_key_dir / "actor_ed25519.pem").read_bytes()
    priv = serialization.load_pem_private_key(pem, password=None)
    assert isinstance(priv, Ed25519PrivateKey)
    actor_token._private = priv
    scoped = [OWNED_DEAD, OWNED_WATCHER, OWNED_ACTIVE, OTHER_CELL] if accounts is None else accounts
    tok = actor_token.mint("chatter", cid, ggen=ggen, accounts=scoped)
    os.environ.pop("OI_CELL_ACTOR_KEY_FILE", None)
    actor_token._private = None
    return tok


def case_data_cell_filters_owned_and_returns_live_fields():
    _uid, cid = asyncio.run(_seed())
    _data_role(True)
    actor_token.configure("acme")
    agency_copy._held = (time.time(), 5)

    fresh = _with_chatter_token(cid, ggen=5)
    stale = _with_chatter_token(cid, ggen=4)

    r = client.get("/chatter/me/accounts", cookies={actor_token.COOKIE: fresh})
    assert r.status_code == 200, (r.status_code, r.text)
    rows = {row["account_id"]: row for row in r.json()}
    assert set(rows) == {OWNED_DEAD, OWNED_WATCHER, OWNED_ACTIVE}, rows

    dead = rows[OWNED_DEAD]
    assert dead["session_dead_at"] is not None and dead["session_dead_reason"] == "wrong_user", dead
    assert dead["is_active"] is False, dead
    assert dead["in_reports"] is False, dead
    assert dead["platform"] == "onlyfans", dead
    assert dead["freshness"] is not None and dead["freshness"]["cycle_s"] == 120, dead

    active = rows[OWNED_ACTIVE]
    assert active["is_active"] is True and active["in_reports"] is True, active

    watcher = rows[OWNED_WATCHER]
    assert watcher["role"] == "watcher", watcher
    assert watcher["platform"] == "fansly", watcher
    assert watcher.get("freshness") is None, watcher

    r_stale = client.get("/chatter/me/accounts", cookies={actor_token.COOKIE: stale})
    assert r_stale.status_code == 401 and r_stale.json()["detail"]["error"] == "actor_stale", (
        r_stale.status_code, r_stale.text)

    r_me_stale = client.get("/chatter/me", cookies={actor_token.COOKIE: stale})
    assert r_me_stale.status_code == 200 and r_me_stale.json() is None, (
        r_me_stale.status_code, r_me_stale.text)

    r_missing = client.get("/chatter/me/accounts")
    assert r_missing.status_code == 401 and r_missing.json()["detail"]["error"] == "actor_missing", (
        r_missing.status_code, r_missing.text)

    import cell_mode
    narrow = _with_chatter_token(cid, ggen=5, accounts=[OWNED_ACTIVE])
    tok_front = cell_mode._front.set(True)
    try:
        r_legacy = client.get("/chatter/me/accounts", cookies={actor_token.COOKIE: narrow})
        assert r_legacy.status_code == 200, (r_legacy.status_code, r_legacy.text)
        assert {row["account_id"] for row in r_legacy.json()} == {OWNED_ACTIVE}, r_legacy.json()
    finally:
        cell_mode._front.reset(tok_front)

    _data_role(False)
    empty_dir = _root / "empty_ctl_accounts"
    empty_dir.mkdir(exist_ok=True)
    saved_dir = account_registry.ACCOUNTS_DIR
    try:
        import chatters
        r_ctl = client.get("/chatter/me/accounts", cookies={chatters.COOKIE_NAME: chatters._make_cookie(cid)})
        assert r_ctl.status_code == 200, (r_ctl.status_code, r_ctl.text)
        assert {row["account_id"] for row in r_ctl.json()} == {OWNED_DEAD, OWNED_WATCHER, OWNED_ACTIVE, OTHER_CELL}

        account_registry.ACCOUNTS_DIR = empty_dir
        import creator_reservations
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import text
        creator_reservations.install(os.environ["CHATTERLY_DB_URL"])

        async def _seed_gen() -> None:
            async with get_session() as s:
                await s.execute(text("CREATE TABLE IF NOT EXISTS agency_copy_version (grant_gen INTEGER NOT NULL)"))
                await s.execute(text("DELETE FROM agency_copy_version"))
                await s.execute(text("INSERT INTO agency_copy_version (grant_gen) VALUES (5)"))

        asyncio.run(_seed_gen())
        ctl_app = FastAPI()
        ctl_app.middleware("http")(chatters.chatter_session_middleware)
        ctl_app.include_router(actor_token.router())
        r_cells = TestClient(ctl_app).get("/auth/cells", cookies={chatters.COOKIE_NAME: chatters._make_cookie(cid)})
        assert r_cells.status_code == 200, (r_cells.status_code, r_cells.text)
        by_id = {row["account_id"]: row for row in r_cells.json()["accounts"]}
        assert set(by_id) == {OWNED_DEAD, OWNED_WATCHER, OWNED_ACTIVE, OTHER_CELL}, by_id
        assert by_id[OWNED_WATCHER]["platform"] == "fansly" and by_id[OWNED_WATCHER]["cell"] == "s02", by_id
    finally:
        account_registry.ACCOUNTS_DIR = saved_dir
        _data_role(True)


def test_data_cell_filters_owned_and_returns_live_fields():
    case_data_cell_filters_owned_and_returns_live_fields()


if __name__ == "__main__":
    _harness.run(case_data_cell_filters_owned_and_returns_live_fields)
