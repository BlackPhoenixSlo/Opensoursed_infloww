#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import vault_ai_api  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, VaultItem  # noqa: E402

AID = "ndb_vault_folders"
T0 = datetime(2026, 11, 1, 12, 0, 0)


async def _seed() -> None:
    def item(mid, kind="photo", folders=(7,), states=None, raw=None, name="Feet", **kw):
        states = [{"id": f, "name": name, "hasMedia": True} for f in folders or ()] if states is None else states
        return VaultItem(account_id=AID, media_id=mid, kind=kind, created_at=T0 + timedelta(minutes=mid),
                         of_folder_ids=None if folders is None else json.dumps(list(folders)),
                         raw_json=raw or json.dumps({"id": mid, "pad": "x" * 3000, "listStates": states}), **kw)

    posts = {"id": 1, "name": "Posts", "hasMedia": True}
    async with get_session() as s:
        s.add(Account(id=AID))
        s.add_all([
            item(1, name="Old feet"), *[item(i) for i in range(2, 202)],
            *[item(i, "video", folders=(7, 8), states=[posts, {**posts, "id": 2, "name": "Tips", "hasMedia": False},
                                                       {"id": 8, "name": "Beach", "hasMedia": True}])
              for i in range(300, 400)],
            item(500, "gif", folders=None, states=[posts, {"id": 9, "name": "Legacy", "hasMedia": True}]),
            item(501, folders=(), raw="{broken"), item(502, folders=(8,), raw="[1]"),
            item(503, removed_at=T0),
        ])


async def case_folder_counts_group_in_the_index():
    await _seed()
    seen: list[tuple] = []

    def before(_conn, _cursor, statement, params, *_):
        if "vault_items" in statement:
            seen.append((statement, params))

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        total, folders = await vault_ai_api._mirror_counts_snapshot(AID, None)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)
    got = {f["name"]: (f["id"], f["photosCount"], f["videosCount"], f["gifsCount"], f["builtin"]) for f in folders}
    assert got == {"Beach": (8, 1, 100, 0, False), "Legacy": (9, 0, 0, 1, False),
                   "Old feet": (7, 201, 100, 0, False), "Posts": (1, 0, 100, 1, True)}, got
    assert tuple(total) == (203, 100, 1, 0), total
    con = sqlite3.connect(_harness.DB_PATH)
    try:
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + seen[0][0], seen[0][1])]
        rows = con.execute(*seen[0]).fetchall()
    finally:
        con.close()
    assert plan == ["SEARCH vault_items USING INDEX ix_vault_folder_counts (account_id=?)"], plan
    assert len(seen) == 1 and len(rows) == 6, (len(seen), len(rows))


if __name__ == "__main__":
    _harness.run()
