from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import commit_cache  # noqa: E402
import vault_stills  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import ChatterFolderAccess, VaultItem  # noqa: E402

IDS = fx.seed_two_agencies()
AID, MID = IDS["creator_a"], 900102
THUMB = f"/admin/vault-ai/thumb?account_id={AID}&media_id={MID}"
_get_account = account_registry.get_account
account_registry.get_account = lambda a: {"id": a, "nickname": a} if a == AID else _get_account(a)
vault_stills.THUMB_DIR = Path(tempfile.mkdtemp(prefix="nsq2_thumbs_"))
vault_stills.write(vault_stills.thumb_path(AID, MID), b"\xff\xd8\xff\xe0" + b"0" * 64)

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _sent(fn):
    _sql.clear()
    return fn(), list(_sql)


def _other_process(sql: str, *params) -> None:
    code = ("import json,sqlite3,sys\n"
            "c=sqlite3.connect(sys.argv[1],timeout=10)\n"
            "c.execute(sys.argv[2],json.loads(sys.argv[3]))\n"
            "c.commit()\n"
            "c.close()\n")
    subprocess.run([sys.executable, "-c", code, str(_harness.DB_PATH), sql, json.dumps(params)],
                   check=True, timeout=30)


async def _seed():
    async with get_session() as s:
        s.add(VaultItem(account_id=AID, media_id=MID, kind="photo",
                        raw_json=json.dumps({"id": MID, "type": "photo"}), of_folder_ids="[12]",
                        created_at=datetime(2026, 1, 1), search_text="photo", tags="[]", of_terms="[]"))
        s.add(ChatterFolderAccess(chatter_id=IDS["chatter_a"], account_id=AID, folder_id=12, folder_name="f12",
                                  created_at=datetime.utcnow()))
    await seed_pre_enforcement_install()


asyncio.run(_seed())


def case_warm_requests_run_no_sql():
    owner, chatter = fx.login_owner("agency_a_owner"), fx.login_chatter("chatter_a")
    for client, path in ((owner, "/auth/me"), (owner, THUMB), (chatter, THUMB)):
        assert client.get(path).status_code == 200
        client.get(path)
        r, sent = _sent(lambda: [client.get(path) for _ in range(5)])
        assert all(x.status_code == 200 for x in r)
        assert not sent, f"{path}: 5 warm requests ran {len(sent)} statements: {sent[:3]}"


def case_other_process_revokes_owner_session_at_once():
    owner = fx.login_owner("agency_a_owner")
    for _ in range(3):
        assert owner.get("/auth/me").json()["user_id"] == IDS["agency_a_owner"]
    future = (datetime.utcnow() + timedelta(seconds=60)).isoformat(sep=" ")
    _other_process("UPDATE users SET sessions_valid_after = ? WHERE id = ?", future, IDS["agency_a_owner"])
    assert owner.get("/auth/me").json() is None, "revoked owner session was accepted"
    _other_process("UPDATE users SET sessions_valid_after = NULL WHERE id = ?", IDS["agency_a_owner"])


def case_other_process_folder_and_vault_moves_apply_at_once():
    chatter = fx.login_chatter("chatter_a")
    for _ in range(3):
        assert chatter.get(THUMB).status_code == 200
    grant = "UPDATE chatter_folder_access SET folder_id = ? WHERE chatter_id = ? AND account_id = ?"
    _other_process(grant, 999, IDS["chatter_a"], AID)
    assert chatter.get(THUMB).status_code == 404, "folder revoke lagged"
    _other_process(grant, 12, IDS["chatter_a"], AID)
    assert chatter.get(THUMB).status_code == 200
    move = "UPDATE vault_items SET of_folder_ids = ? WHERE account_id = ? AND media_id = ?"
    _other_process(move, "[999]", AID, MID)
    assert chatter.get(THUMB).status_code == 404, "vault move lagged"
    _other_process(move, "[12]", AID, MID)
    assert chatter.get(THUMB).status_code == 200


def _commit_here() -> None:
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        con.execute("UPDATE users SET last_seen_at = ? WHERE id = ?",
                    (datetime.utcnow().isoformat(sep=" "), IDS["agency_a_owner"]))
        con.commit()
    finally:
        con.close()


def case_load_overtaken_by_a_commit_is_not_kept():
    calls = []

    async def run():
        async def slow():
            calls.append(1)
            if len(calls) == 1:
                _commit_here()
                return "old"
            return "new"
        first = await commit_cache.read(("t", "race"), slow, ("users",))
        return first, await commit_cache.read(("t", "race"), slow, ("users",))
    assert asyncio.run(run()) == ("old", "new")


def case_burst_shares_one_load_and_survives_a_cancelled_leader():
    async def run():
        calls = []

        async def load():
            calls.append(1)
            await asyncio.sleep(0.05)
            return len(calls)
        got = await asyncio.gather(*(commit_cache.read(("t", "burst"), load, ("users",)) for _ in range(20)))
        assert set(got) == {1} and len(calls) == 1, (got, calls)

        leader = asyncio.create_task(commit_cache.read(("t", "cancel"), load, ("users",)))
        await asyncio.sleep(0.01)
        follower = asyncio.create_task(commit_cache.read(("t", "cancel"), load, ("users",)))
        await asyncio.sleep(0.01)
        leader.cancel()
        assert isinstance(await follower, int)
        assert not commit_cache._loading
    asyncio.run(run())


def case_bounded_and_off_without_a_file():
    saved = commit_cache.MAX_ENTRIES
    commit_cache.MAX_ENTRIES = 3

    async def value():
        return 1

    async def fill():
        for i in range(8):
            await commit_cache.read(("t", "fill", i), value, ("users",))
    try:
        asyncio.run(fill())
        assert len(commit_cache._entries) <= 3
    finally:
        commit_cache.MAX_ENTRIES = saved

    handle, commit_cache._handle = commit_cache._handle, lambda: None
    try:
        calls = []

        async def load():
            calls.append(1)

        async def twice():
            for _ in range(2):
                await commit_cache.read(("t", "nofile"), load, ("users",))
        asyncio.run(twice())
        assert len(calls) == 2, "cached without a commit counter"
    finally:
        commit_cache._handle = handle


_harness.run()
