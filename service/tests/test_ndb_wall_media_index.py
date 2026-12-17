#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import read_cache  # noqa: E402
import vault_sends_api  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import WallMedia  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname="WM A")
OWNER = fx.login_owner("agency_a_owner")


def _seed() -> None:
    async def go():
        async with get_session() as s:
            for i in range(1, 50):
                s.add(WallMedia(account_id=AID, media_id=9000 + i, post_id=100 + i, price_cents=500 if i % 2 else 0))
            await s.commit()

    asyncio.run(go())


_seed()


def case_wall_media_hits_read_cache_and_invalidates_on_insert():
    read_cache.invalidate_all()
    pages: list[dict] = [{"list": [], "hasMore": False}]
    fake = SimpleNamespace(user_id=AID, user_posts=lambda *a, **kw: pages[0])
    orig_load = vault_sends_api._load_client
    vault_sends_api._load_client = lambda aid: fake

    captured: list[str] = []

    def _cap(_conn, _cur, stmt, _params, _ctx, _em):
        if "FROM wall_media" in stmt:
            captured.append(stmt)

    try:
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        try:
            r1 = OWNER.get(f"/admin/vault/wall-media?account_id={AID}")
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        assert r1.status_code == 200 and len(r1.json()["media_ids"]) == 49
        assert len(captured) == 1, captured

        captured.clear()
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        try:
            r2 = OWNER.get(f"/admin/vault/wall-media?account_id={AID}")
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        assert r2.status_code == 200 and r2.json()["media_ids"] == r1.json()["media_ids"]
        assert r2.json()["media_prices"] == r1.json()["media_prices"]
        assert not captured, f"warm wall-media re-queried wall_media: {captured}"

        pages[0] = {
            "list": [{
                "id": 999999,
                "postedAt": "2026-12-17T00:00:00+00:00",
                "price": 12.5,
                "media": [{"id": 99999}],
            }],
            "hasMore": False,
        }
        captured.clear()
        event.listen(engine.sync_engine, "before_cursor_execute", _cap)
        try:
            r3 = OWNER.get(f"/admin/vault/wall-media?account_id={AID}")
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _cap)
        assert r3.status_code == 200
        body3 = r3.json()
        assert 99999 in body3["media_ids"] and body3["media_prices"].get("99999") == 1250
        assert len(captured) == 1, f"post-insert wall-media did not refresh: {captured}"
    finally:
        vault_sends_api._load_client = orig_load


_harness.run(
    case_wall_media_hits_read_cache_and_invalidates_on_insert,
)
