#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

_FANSLY = Path(__file__).resolve().parents[2] / "fansly"
sys.path.insert(0, str(_FANSLY))

from fansly_client import FanslySession  # noqa: E402
from fansly_shim import FanslyShimClient  # noqa: E402

import accounts as account_registry  # noqa: E402
from automations.scrape_chats import _message_row, save_thread_page, upsert_message  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message, User, UserAccount, VaultItem  # noqa: E402
from of_chat_vault_slim import slim_media  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from vault_sends_api import _sync_item  # noqa: E402

READS = json.loads((_FANSLY / "fixtures" / "reads.json").read_text())["responses"]
ACC, GROUP = "900000000000000001", "900000000000000101"
GRANT, VAULT = "900000000000000501", "900000000000000601"
OTHER = "900000000000000602"
assert float(VAULT) == float(OTHER) and int(VAULT) > 2**53

account_registry.get_account = lambda aid: {"id": aid} if aid == ACC else None
account_registry.list_accounts = lambda: [{"id": ACC, "has_session": True}]
account_registry.is_account = lambda aid: aid == ACC
account_registry.get_platform = lambda _aid: "fansly"


async def _setup() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="owner_vid", password="pw")
        s.add_all([owner, Account(id=ACC, nickname="vid")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=ACC))
        s.add_all([VaultItem(account_id=ACC, media_id=int(m), kind="photo", created_at=datetime(2026, 12, 1))
                   for m in (VAULT, OTHER)])
        await s.commit()


asyncio.run(_setup())
C = TestClient(server.app)
assert C.post("/auth/login", json={"username": "owner_vid", "password": "pw"}).status_code == 200
HEADERS = {"X-Account-Id": ACC}


def _shim(fan: str, *, vault_ids: bool = True) -> FanslyShimClient:
    thread = copy.deepcopy(READS["/api/v1/message"])
    feed = copy.deepcopy(READS["/api/v1/notifications"])
    if not vault_ids:
        for row in thread["accountMedia"]:
            del row["mediaId"]
    for row in feed["notifications"]:
        row["correlationGroupId"] = fan
    client = FanslyShimClient(FanslySession({
        "accountId": ACC, "token": "t", "check_key": "k", "device_id": "d", "user_agent": "UA"}))
    client._remember_group(fan, GROUP)

    def fake(method, path, **_kw):
        assert method == "GET", (method, path)
        return {"/message": thread, "/notifications": feed}[path]

    client._request = fake
    return client


class _using:
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        self.orig = server._load_client
        server._load_client = lambda _aid: self.client

    def __exit__(self, *_exc):
        server._load_client = self.orig


def _bought(rows: list[dict]) -> dict:
    [msg] = [m for m in rows if m["media"]]
    return msg


def _open_thread(fan: str, **kw) -> dict:
    with _using(_shim(fan, **kw)):
        r = C.get(f"/api/of/v2/chats/{fan}/messages", headers=HEADERS)
    assert r.status_code == 200, r.text
    return _bought(r.json()["list"])


def _backfill(fan: str, message_id: str, media_ids: list) -> dict:
    r = C.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
        {"message_id": message_id, "media_ids": media_ids, "price_cents": 300, "was_purchased": True}]})
    assert r.status_code == 200, r.text
    return r.json()


def _sell(fan: str, media: str):
    with _using(_shim(fan)):
        return C.post(f"/api/of/v2/chats/{fan}/messages", headers={**HEADERS, "X-Op-Id": uuid.uuid4().hex},
                      json={"text": "x", "price": 5, "media_files": [media]})


def case_thread_row_carries_the_grant_and_the_vault_id() -> None:
    msg = _open_thread("900000000000000002")
    [media] = msg["media"]
    assert (media["id"], media.get("vaultMediaId")) == (GRANT, VAULT), media
    assert msg["price"] == 3.0 and msg["isOpened"] is True and media["canView"] is True, msg


def case_a_bought_photo_shows_as_bought_in_the_picker_history() -> None:
    fan = "900000000000000003"
    msg = _open_thread(fan)
    _backfill(fan, msg["id"], [GRANT])
    out = _backfill(fan, msg["id"], [m.get("vaultMediaId") or m["id"] for m in msg["media"]])
    assert out["inserted"] == 1, out
    assert out["history"]["by_media"][VAULT]["was_purchased"] is True, out
    r = _sell(fan, VAULT)
    assert r.status_code == 409 and f'"owned_media":["{VAULT}"]' in r.text, (r.status_code, r.text)


def case_a_thread_read_alone_makes_the_guard_refuse_a_resale() -> None:
    fan = "900000000000000004"
    rows = _shim(fan).get_messages(fan)["list"]

    async def go() -> list[str]:
        await save_thread_page(ACC, int(fan), ACC, rows)
        async with get_session() as s:
            return list((await s.execute(select(Message.media_ids).where(
                Message.account_id == ACC, Message.fan_id == int(fan), Message.is_paid.is_(True)))).scalars())

    assert asyncio.run(go()) == [f"[{VAULT}]"]
    r = _sell(fan, VAULT)
    assert r.status_code == 409 and f'"owned_media":["{VAULT}"]' in r.text, (r.status_code, r.text)


async def _stored_ids(fan: str) -> list[str]:
    async with get_session() as s:
        return list((await s.execute(select(Message.media_ids).where(
            Message.account_id == ACC, Message.fan_id == int(fan), Message.is_paid.is_(True)))).scalars())


def case_a_reread_corrects_the_ids_an_older_read_stored() -> None:
    for fan, single in (("900000000000000006", False), ("900000000000000007", True)):
        old = _shim(fan, vault_ids=False).get_messages(fan)["list"]
        new = _shim(fan).get_messages(fan)["list"]

        async def go() -> tuple[list[str], list[str]]:
            await save_thread_page(ACC, int(fan), ACC, old)
            before = await _stored_ids(fan)
            if single:
                await upsert_message(ACC, int(fan), ACC, _bought(new))
            else:
                await save_thread_page(ACC, int(fan), ACC, new)
            return before, await _stored_ids(fan)

        assert asyncio.run(go()) == ([f"[{GRANT}]"], [f"[{VAULT}]"]), fan
        r = _sell(fan, VAULT)
        assert r.status_code == 409 and f'"owned_media":["{VAULT}"]' in r.text, (r.status_code, r.text)


def case_a_reread_keeps_stored_ids_that_are_not_this_rows_own() -> None:
    fan = "900000000000000008"

    def msg(*media: dict) -> dict:
        return {"id": 778, "fromUser": {"id": ACC}, "price": 3, "isOpened": True, "media": list(media)}

    async def go(*pages: dict) -> list[str]:
        for page in pages:
            await save_thread_page(ACC, int(fan), ACC, [page])
        return await _stored_ids(fan)

    assert asyncio.run(go(msg({"id": 11}), msg({"id": 12}))) == ["[11]"]
    assert asyncio.run(go(msg({"id": GRANT, "vaultMediaId": VAULT}))) == ["[11]"]


def case_gallery_sync_counts_the_vault_id() -> None:
    row = {"id": "900000000000000777", "fromUser": {"id": ACC}, "price": 3, "isOpened": True}
    both = _sync_item({**row, "media": [{"id": GRANT, "vaultMediaId": VAULT}, {"id": 901}]}, ACC)
    assert both is not None and both.media_ids == [int(VAULT), 901], both


def case_a_row_without_a_vault_id_behaves_as_before() -> None:
    fan = "900000000000000005"
    client = _shim(fan, vault_ids=False)
    msg = _bought(client.get_messages(fan)["list"])
    assert msg["media"][0]["id"] == GRANT and "vaultMediaId" not in msg["media"][0], msg["media"]
    assert "vaultMediaId" not in _open_thread(fan, vault_ids=False)["media"][0]
    row = _message_row(ACC, int(fan), ACC, msg, queue_flag=False)
    assert row is not None and row["media_ids"] == f"[{GRANT}]" and row["is_paid"] is True, row
    item = _sync_item(msg, ACC)
    assert item is not None and item.media_ids == [int(GRANT)], item


def case_an_integer_id_row_is_unchanged() -> None:
    media = {"id": 4390218143, "type": "photo", "canView": True}
    assert json.dumps(slim_media(media)) == json.dumps(media)
    msg = {"id": 77, "fromUser": {"id": 5}, "price": 3, "isOpened": True, "media": [media, {"id": "12"}, {"id": None}]}
    row = _message_row("5", 6, "5", msg, queue_flag=False)
    assert row is not None and row["media_ids"] == "[4390218143, 12]", row


if __name__ == "__main__":
    _harness.run()
