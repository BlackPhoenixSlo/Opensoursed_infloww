#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import event as sa_event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import messages  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Message, MessageMedia  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
OWNER_A = fx.login_owner("agency_a_owner")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _touching(table: str) -> list[str]:
    return [q for q in _sql if table in q]


async def _seed_messages(fan_id: int, mids: list[int]) -> None:
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        s.add_all([Message(account_id=AID, fan_id=fan_id, message_id=m, direction="out", body=f"m{m}",
                           created_at=now, ingested_at=now) for m in mids])


async def _media_rows(fan_id: int) -> dict:
    async with get_session() as s:
        rows = (await s.execute(select(MessageMedia).where(
            MessageMedia.account_id == AID, MessageMedia.fan_id == fan_id))).scalars().all()
    return {(r.message_id, r.media_id): (r.type, r.width, r.height, r.thumb_url, r.source_url, r.duration_ms)
            for r in rows}


def _item(media_id: int, *, sig: str = "a", w: int = 30, h: int = 40) -> dict:
    return {"id": media_id, "type": "photo", "files": {
        "full": {"url": f"https://cdn/{media_id}.jpg?{sig}", "width": w, "height": h},
        "thumb": {"url": f"https://cdn/{media_id}t.jpg?{sig}"}}}


def _want(media_id: int, *, sig: str = "a", w: int = 30, h: int = 40) -> tuple:
    return ("photo", w, h, f"https://cdn/{media_id}t.jpg?{sig}", f"https://cdn/{media_id}.jpg?{sig}", None)


def case_media_page_is_one_read_and_one_write_then_no_write_when_unchanged():
    fan, mids = 87001, [871001, 871002, 871003]
    page = [{"id": m, "media": [_item(m * 10 + i) for i in range(4)]} for m in mids]
    page.append({"id": 871999, "media": [_item(1)]})

    async def _go():
        await _seed_messages(fan, mids)
        _sql.clear()
        await messages.persist_rest_media_dims(AID, fan, page)
        first = list(_sql)
        want = {(m, m * 10 + i): _want(m * 10 + i) for m in mids for i in range(4)}
        assert await _media_rows(fan) == want
        _sql.clear()
        await messages.persist_rest_media_dims(AID, fan, page)
        again = list(_sql)
        page[1]["media"][2] = _item(8710022, sig="b")
        page[1]["media"][3] = {"id": 8710023}
        _sql.clear()
        await messages.persist_rest_media_dims(AID, fan, page)
        moved = list(_sql)
        want[(871002, 8710022)] = _want(8710022, sig="b")
        assert await _media_rows(fan) == want
        return first, again, moved

    first, again, moved = asyncio.run(_go())
    assert len(first) == 2, f"12 new media rows: {len(first)} statements"
    assert len(again) == 1 and again[0].startswith("SELECT"), again
    assert len(moved) == 2, moved


def case_media_repeated_in_one_message_keeps_the_last_value():
    fan, mid = 87002, 872001

    async def _go():
        await _seed_messages(fan, [mid])
        page = [{"id": mid, "media": [_item(5), _item(5, sig="b", w=0, h=0)]}]
        await messages.persist_rest_media_dims(AID, fan, page)
        assert await _media_rows(fan) == {(mid, 5): _want(5, sig="b")}
        await messages.persist_rest_media_dims(AID, fan, page)
        assert await _media_rows(fan) == {(mid, 5): _want(5, sig="b")}

    asyncio.run(_go())


def case_chat_page_and_its_media_are_one_statement():
    fan, other, mids = 87003, 87004, [873001, 873002, 873003]

    async def _seed():
        await _seed_messages(fan, mids)
        await _seed_messages(other, mids[:1])
        await messages.persist_rest_media_dims(AID, fan, [
            {"id": mids[0], "media": [_item(9), _item(7)]},
            {"id": mids[2], "media": [{"id": 2**52 + 1, "type": "video", "duration": 1.5}]}])
        await messages.persist_rest_media_dims(AID, other, [{"id": mids[0], "media": [_item(8)]}])

    def _wire(media_id: int, vals: tuple) -> dict:
        return dict(zip(("id", "type", "width", "height", "thumb_url", "source_url", "duration_ms"), (media_id, *vals)))

    asyncio.run(_seed())
    OWNER_A.get(f"/admin/messages/{AID}/1")
    _sql.clear()
    r = OWNER_A.get(f"/admin/messages/{AID}/{fan}")
    page = [q for q in _sql if "FROM users" not in q]
    assert r.status_code == 200, r.text
    assert [(m["message_id"], m["media"]) for m in r.json()["messages"]] == [
        (mids[2], [_wire(2**52 + 1, ("video", None, None, None, None, 1500))]),
        (mids[1], []),
        (mids[0], [_wire(7, _want(7)), _wire(9, _want(9))]),
    ], r.json()
    assert len(page) == 1, f"{len(page)} statements: {page}"

    _sql.clear()
    r = OWNER_A.get(f"/admin/screens/chat?account={AID}&fan={fan}&deadline_ms=8000")
    assert r.status_code == 200 and "body" in next(a for a in r.json()["answers"] if a["read"] == "seed"), r.text
    assert len(_touching("message_media")) == 1, _touching("message_media")

    async def _plan() -> str:
        async with engine.connect() as c:
            q = page[0].replace("?", "1")
            return " | ".join(row[3] for row in (await c.exec_driver_sql(f"EXPLAIN QUERY PLAN {q}")).all())

    plan = asyncio.run(_plan())
    assert "SCAN" not in plan and "TEMP B-TREE" not in plan, plan
    assert "sqlite_autoindex_message_media_1 (account_id=? AND fan_id=? AND message_id=?)" in plan, plan


_harness.run()
