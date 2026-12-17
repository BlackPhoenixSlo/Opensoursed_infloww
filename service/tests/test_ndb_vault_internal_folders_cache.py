#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import read_cache  # noqa: E402
import vault_internal_folders as vif  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import VaultFolder, VaultFolderItem, VaultItem  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname="VIF Cache")
OWNER = fx.login_owner("agency_a_owner")


def _seed() -> None:
    now = datetime.utcnow()

    async def go():
        async with get_session() as s:
            f = VaultFolder(account_id=AID, name="Bikini", created_by="operator")
            s.add(f)
            await s.flush()
            for i in range(1, 21):
                s.add(VaultItem(
                    account_id=AID, media_id=5000 + i, kind="photo" if i % 2 else "video",
                    created_at=now,
                ))
                s.add(VaultFolderItem(account_id=AID, folder_id=f.id, media_id=5000 + i))
            await s.commit()

    asyncio.run(go())


_seed()


def case_internal_folders_cached_and_invalidated_on_folder_or_item_change():
    read_cache.invalidate_all()
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, *_a):
        if "FROM vault_folders" in stmt:
            seen.append(stmt)

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r1 = OWNER.get(f"/admin/vault-ai/internal-folders?account_id={AID}")
        assert r1.status_code == 200
        body1 = r1.json()["list"]
        assert len(body1) == 1 and body1[0]["name"] == "Bikini" and body1[0]["items"] == 20
        assert len(seen) == 1, seen

        seen.clear()
        r2 = OWNER.get(f"/admin/vault-ai/internal-folders?account_id={AID}")
        assert r2.status_code == 200 and r2.json()["list"] == body1
        assert not seen, f"warm internal-folders re-queried vault_folders: {seen}"

        cr = OWNER.post("/admin/vault-ai/internal-folders", json={"account_id": AID, "name": "Lingerie"})
        assert cr.status_code == 200
        seen.clear()
        r3 = OWNER.get(f"/admin/vault-ai/internal-folders?account_id={AID}")
        assert r3.status_code == 200
        names = [x["name"] for x in r3.json()["list"]]
        assert names == ["Bikini", "Lingerie"], names
        assert len(seen) == 1, f"expected cache refresh after folder create: {seen}"
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)


def case_concurrent_cold_misses_coalesce():
    read_cache.invalidate_all()
    seen: list[str] = []

    def _cap(_conn, _cur, stmt, *_a):
        if "FROM vault_folders" in stmt:
            seen.append(stmt)

    async def _four():
        orig_owned = vif.assert_account_owned
        orig_allowed = vif.allowed_folder_ids_for_chatter
        vif.assert_account_owned = lambda _aid: None

        async def _no_limit(_aid):
            return None

        vif.allowed_folder_ids_for_chatter = _no_limit
        try:
            t1 = asyncio.create_task(vif.list_internal_folders(account_id=AID))
            t2 = asyncio.create_task(vif.list_internal_folders(account_id=AID))
            t3 = asyncio.create_task(vif.list_internal_folders(account_id=AID))
            t4 = asyncio.create_task(vif.list_internal_folders(account_id=AID))
            await asyncio.sleep(0)
            t2.cancel()
            try:
                await t2
            except asyncio.CancelledError:
                pass
            return await asyncio.gather(t1, t3, t4)
        finally:
            vif.assert_account_owned = orig_owned
            vif.allowed_folder_ids_for_chatter = orig_allowed

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        res = asyncio.run(_four())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert all(len(r["list"]) >= 1 for r in res), res
    assert len(seen) == 1, f"expected 1 coalesced vault_folders query, got {len(seen)}"


_harness.run(
    case_internal_folders_cached_and_invalidated_on_folder_or_item_change,
    case_concurrent_cold_misses_coalesce,
)
