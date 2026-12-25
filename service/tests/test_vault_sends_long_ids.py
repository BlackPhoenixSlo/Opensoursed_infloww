#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount, VaultItem, VaultSend  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from vault_sends_api import _sync_item  # noqa: E402

ACC = "900539700124344111"
FAN = "900539700124344321"
LONG = "900539700124344399"
NEAR = "900539700124344401"
MSG = "900539700124344777"
SMALL = 4390218143
assert float(LONG) == float(NEAR) and LONG != NEAR

account_registry.get_account = lambda aid: {"id": aid} if aid == ACC else None
account_registry.list_accounts = lambda: [{"id": ACC, "has_session": True}]
account_registry.is_account = lambda aid: aid == ACC
account_registry.get_platform = lambda _aid: "fansly"


async def _setup() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="owner_long", password="pw")
        s.add_all([owner, Account(id=ACC, nickname="long")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=ACC))
        s.add_all([VaultItem(account_id=ACC, media_id=int(m), kind="video", created_at=datetime(2026, 12, 1))
                   for m in (LONG, NEAR, SMALL)])
        await s.commit()


asyncio.run(_setup())
C = TestClient(server.app)
assert C.post("/auth/login", json={"username": "owner_long", "password": "pw"}).status_code == 200
HEADERS = {"X-Account-Id": ACC}


def _rows(fan) -> set[tuple[int, int | None]]:
    async def go():
        async with get_session() as s:
            return {tuple(r) for r in (await s.execute(select(VaultSend.media_id, VaultSend.message_id).where(
                VaultSend.account_id == ACC, VaultSend.fan_id == int(fan)))).all()}
    return asyncio.run(go())


def _history(fan) -> str:
    r = C.get("/admin/vault/fan-history", params={"account_id": ACC, "fan_id": fan})
    assert r.status_code == 200, r.text
    return r.text


class _Client:
    user_id = ACC

    def __init__(self, rows):
        self.rows = rows

    def chat_media(self, _chat_id, **_kw):
        return {"list": self.rows, "hasMore": False}

    def get_messages(self, _chat_id, **_kw):
        return {"list": self.rows, "hasMore": False}


class _using:
    def __init__(self, rows):
        self.fake = _Client(rows)

    def __enter__(self):
        self.orig = server._load_client
        server._load_client = lambda _aid: self.fake

    def __exit__(self, *_exc):
        server._load_client = self.orig


def case_send_body_stores_every_digit() -> None:
    r = C.post("/admin/vault/sends", json={
        "account_id": ACC, "fan_id": FAN, "media_ids": [LONG, SMALL], "message_id": MSG, "price_cents": 500})
    assert r.status_code == 200 and r.json()["inserted"] == 2, r.text
    assert _rows(FAN) == {(int(LONG), int(MSG)), (SMALL, int(MSG))}, _rows(FAN)
    raw = _history(FAN)
    assert f'"{LONG}":{{' in raw and f'"{SMALL}":{{' in raw and f'"last_message_id":"{MSG}"' in raw, raw
    assert NEAR not in raw, raw


def case_backfill_body_stores_every_digit() -> None:
    fan = "900539700124344323"
    r = C.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
        {"message_id": MSG, "media_ids": [LONG, SMALL], "price_cents": 500}]})
    assert r.status_code == 200 and r.json()["inserted"] == 2, r.text
    assert _rows(fan) == {(int(LONG), int(MSG)), (SMALL, int(MSG))}, _rows(fan)
    assert f'"{LONG}":{{' in r.text and f'"last_message_id":"{MSG}"' in r.text and NEAR not in r.text, r.text


def case_fan_history_sync_stores_every_digit() -> None:
    fan = "900539700124344325"
    was = platforms._BY_KEY["fansly"]
    platforms._BY_KEY["fansly"] = dataclasses.replace(was, lacks=was.lacks - {platforms.Lack.WALL_MEDIA})
    try:
        with _using([{"id": MSG, "fromUser": {"id": ACC}, "price": 5, "media": [{"id": LONG}, {"id": SMALL}]}]):
            r = C.post("/admin/vault/fan-history/sync", json={"account_id": ACC, "fan_id": fan})
    finally:
        platforms._BY_KEY["fansly"] = was
    assert r.status_code == 200 and r.json()["synced"] is True, r.text
    assert _rows(fan) == {(int(LONG), int(MSG)), (SMALL, int(MSG))}, _rows(fan)
    assert f'"{LONG}":{{' in _history(fan)


BAD = [True, False, "", "  ", -5, "-5", 1.5, "1.5", 9.508397001243444e17, "abc", "²", 0, "0", None]


def case_sync_item_drops_everything_that_is_not_an_id() -> None:
    row = {"fromUser": {"id": ACC}, "price": 0}
    item = _sync_item({**row, "id": MSG, "media": [{"id": b} for b in BAD] + [{"id": LONG}, {"id": SMALL}]}, ACC)
    assert item is not None and item.media_ids == [int(LONG), SMALL] and item.message_id == int(MSG), item
    for b in BAD:
        assert _sync_item({**row, "id": b, "media": [{"id": LONG}]}, ACC) is None, b
        assert _sync_item({**row, "id": MSG, "media": [{"id": b}]}, ACC) is None, b


def case_post_bodies_drop_everything_that_is_not_an_id() -> None:
    fan = "900539700124344327"
    for i, b in enumerate(BAD):
        r = C.post("/admin/vault/sends", json={
            "account_id": ACC, "fan_id": fan, "media_ids": [b, LONG], "message_id": 100 + i})
        assert r.status_code == 200, (b, r.text)
        r = C.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
            {"message_id": 200 + i, "media_ids": [b, LONG]}]})
        assert r.status_code == 200, (b, r.text)
    assert {m for m, _ in _rows(fan)} == {int(LONG)}, _rows(fan)


def _resale(fan: str, media: list, owned: list) -> str:
    r = C.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
        {"message_id": MSG, "media_ids": owned, "price_cents": 500, "was_purchased": True}]})
    assert r.status_code == 200, r.text
    with _using([]):
        r = C.post(f"/api/of/v2/chats/{fan}/messages", headers={**HEADERS, "X-Op-Id": uuid.uuid4().hex},
                   json={"text": "x", "price": 5, "media_files": media})
    assert r.status_code == 409, f"{r.status_code} {r.text}"
    return r.text


def case_resale_refusal_quotes_the_owned_ids() -> None:
    raw = _resale("900539700124344329", [LONG, NEAR], [LONG])
    assert f'"owned_media":["{LONG}"]' in raw, raw


def case_resale_refusal_keeps_small_ids_as_numbers() -> None:
    raw = _resale("77001", [SMALL], [SMALL])
    assert f'"owned_media":[{SMALL}]' in raw, raw


def case_every_http_exception_detail_is_js_safe() -> None:
    @server.app.get("/admin/accounts/__long_id_refusal/{status}")
    def _refusal(status: int):
        raise HTTPException(status, {"ids": [int(LONG), SMALL], "deep": {"id": int(NEAR)}, "ok": True},
                            headers={"X-Kept": "1"})

    for status in (400, 405, 409, 503):
        r = C.get(f"/admin/accounts/__long_id_refusal/{status}")
        assert r.status_code == status and r.headers.get("x-kept") == "1", (status, r.status_code, dict(r.headers))
        assert f'"ids":["{LONG}",{SMALL}]' in r.text and f'"id":"{NEAR}"' in r.text and '"ok":true' in r.text, r.text
    r = C.get("/admin/accounts/__long_id_refusal/204")
    assert (r.status_code, r.content) == (204, b""), (r.status_code, r.content)


def case_thread_read_quotes_the_media_ids() -> None:
    with _using([{"id": int(MSG), "text": "x", "fromUser": {"id": int(ACC)},
                  "media": [{"id": int(LONG), "type": "photo"}, {"id": NEAR, "type": "photo"}, {"id": SMALL, "type": "photo"}]}]):
        r = C.get(f"/api/of/v2/chats/{FAN}/messages", headers=HEADERS)
    assert r.status_code == 200, r.text
    for want in (f'"id":"{LONG}"', f'"id":"{NEAR}"', f'"id":{SMALL},', f'"id":"{MSG}"'):
        assert want in r.text, (want, r.text)
    assert json.loads(r.text)["list"][0]["media"][0]["id"] == LONG


if __name__ == "__main__":
    _harness.run()
