#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402

from curl_cffi import requests as curl_requests  # noqa: E402
from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import server  # noqa: E402
from db import account_purge  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import WallScanState  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
URL = f"/admin/vault/wall-media?account_id={AID}"
_orig_get_account = account_registry.get_account
account_registry.get_account = lambda a: {"id": a, "nickname": a} if a == AID else _orig_get_account(a)
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count_sql(_conn, _cursor, statement, *_a):
    _sql.append(statement.strip().upper())


class _Wall:
    user_id = "12345"
    posts = [(1, [11])]
    fail = False

    def user_posts(self, _uid, **_kw):
        if self.fail:
            raise curl_requests.exceptions.ConnectionError("down")
        return {"list": [{"id": day, "postedAt": f"2026-11-0{day}T10:00:00+00:00", "media": [{"id": m} for m in mids]}
                         for day, mids in reversed(self.posts)], "hasMore": False}


WALL = _Wall()
server._load_client = lambda _aid: WALL
OWNER = fx.login_owner("agency_a_owner")


def _get(path: str = URL) -> tuple[dict, list[str]]:
    _sql.clear()
    r = OWNER.get(path)
    assert r.status_code == 200, r.text
    return r.json(), [q for q in _sql if q.startswith(("BEGIN IMMEDIATE", "INSERT", "UPDATE", "DELETE"))]


async def _state() -> tuple:
    async with get_session() as s:
        st = await s.get(WallScanState, AID)
        return st.newest_post_published_at, st.oldest_post_published_at, st.fully_backfilled, st.last_scan_at


def case_refresh_writes_only_when_the_wall_moved():
    first, writes = _get()
    assert writes and (first["mode"], first["media_ids"], first["fully_backfilled"]) == ("first", [11], True), first
    stored = asyncio.run(_state())

    same, writes = _get()
    assert writes == [], writes
    assert (same["mode"], same["new_media_count"], same["incomplete"]) == ("refresh", 0, False), same
    for k in ("media_ids", "media_prices", "has_more", "fully_backfilled", "newest_post_published_at",
              "oldest_post_published_at"):
        assert same[k] == first[k], (k, first, same)
    assert same["last_scan_at"] > first["last_scan_at"], same
    assert asyncio.run(_state()) == stored

    WALL.posts = [(1, [11]), (2, [])]
    moved, writes = _get()
    assert writes and moved["newest_post_published_at"].startswith("2026-11-02") and moved["media_ids"] == [11], moved

    WALL.posts = [(1, [11]), (2, []), (3, [13])]
    new, writes = _get()
    assert writes and (new["media_ids"], new["new_media_count"]) == ([11, 13], 1), new
    assert asyncio.run(_state())[0].day == 3


def case_failed_refresh_reports_the_stored_scan_without_a_write():
    stored = asyncio.run(_state())
    WALL.fail = True
    try:
        body, writes = _get()
    finally:
        WALL.fail = False
    assert writes == [], writes
    assert body["incomplete"] and body["last_scan_at"] == stored[3].isoformat() + "Z", (body, stored)


def case_forced_scan_still_writes():
    body, writes = _get(URL + "&force=true")
    assert writes and body["mode"] == "first", (body, writes)


def case_creator_being_cleared_is_still_refused():
    account_purge._pending.add(AID)
    try:
        r = OWNER.get(URL)
    finally:
        account_purge._pending.discard(AID)
    assert r.status_code == 409, (r.status_code, r.text)


if __name__ == "__main__":
    _harness.run()
