#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import delete, event as sa_event, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import vault_runs  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import ChatterFolderAccess, VaultCacheRun, VaultItem  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
URL = f"/admin/vault-ai/cache/summary?account_id={AID}"
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count_sql(_conn, _cursor, statement, *_a):
    if "vault_items" in statement or "vault_cache_runs" in statement:
        _sql.append(statement)


def _item(mid: int, folder: int) -> VaultItem:
    return VaultItem(account_id=AID, media_id=mid, kind="photo", raw_json="{}", of_folder_ids=json.dumps([folder]),
                     created_at=datetime(2026, 1, 1), search_text="", tags="[]", of_terms="[]")


async def _seed() -> None:
    async with get_session() as s:
        s.add_all([_item(1, 12), _item(2, 13), _item(3, 13)])
        s.add(ChatterFolderAccess(chatter_id=IDS["chatter_a"], account_id=AID, folder_id=12, folder_name="f12",
                                  created_at=datetime.utcnow()))
        s.add(VaultCacheRun(account_id=AID, status="done", phase="done", total_seen=3,
                            started_at=datetime(2026, 1, 1), finished_at=datetime(2026, 1, 2)))
    await seed_pre_enforcement_install()


asyncio.run(_seed())
OWNER, CHATTER = fx.login_owner("agency_a_owner"), fx.login_chatter("chatter_a")


def _get(client) -> tuple[dict, int]:
    _sql.clear()
    r = client.get(URL)
    assert r.status_code == 200, r.text
    return r.json(), len(_sql)


async def _run(stmt) -> None:
    async with get_session() as s:
        await s.execute(stmt)


def case_repeat_reads_nothing_and_answers_the_same():
    for client, count, seen in ((OWNER, 3, 3), (CHATTER, 1, None)):
        first, _ = _get(client)
        again, n = _get(client)
        assert again == first and n == 0, (n, first, again)
        assert (first["count"], first["last_run"]["total_seen"], first["complete"]) == (count, seen, True), first


def case_writes_show_on_the_next_read():
    _get(OWNER)
    asyncio.run(_run(update(VaultItem).where(VaultItem.media_id == 3).values(removed_at=datetime.utcnow())))
    assert _get(OWNER)[0]["count"] == 2

    async def _start() -> int:
        async with get_session() as s:
            run = VaultCacheRun(account_id=AID, status="running", started_at=datetime(2026, 2, 1))
            s.add(run)
            await s.flush()
            return run.id
    run_id = asyncio.run(_start())
    got = _get(OWNER)[0]
    assert (got["last_run"]["id"], got["last_run"]["status"]) == (run_id, "interrupted"), got
    vault_runs.manual_running.add(AID)
    try:
        got = _get(OWNER)[0]
        assert got["running"] is True and got["last_run"]["status"] == "running", got
    finally:
        vault_runs.manual_running.discard(AID)
    asyncio.run(vault_runs.update_run(run_id, status="done", phase="done", error="capped", total_seen=9,
                                      finished_at=datetime(2026, 2, 2)))
    got = _get(OWNER)[0]
    assert (got["last_run"]["total_seen"], got["complete"]) == (9, False), got


def case_folder_change_applies_at_once():
    assert _get(CHATTER)[0]["count"] == 1
    asyncio.run(_run(update(ChatterFolderAccess).where(ChatterFolderAccess.account_id == AID).values(folder_id=99)))
    assert _get(CHATTER)[0]["count"] == 0
    asyncio.run(_run(delete(ChatterFolderAccess).where(ChatterFolderAccess.account_id == AID)))
    assert _get(CHATTER)[0]["count"] == _get(OWNER)[0]["count"]


if __name__ == "__main__":
    _harness.run()
