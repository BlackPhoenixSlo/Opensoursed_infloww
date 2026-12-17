#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_unread_mirror_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import event  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import secrets_store  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Chat, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
import fanvue_webhook as fw  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

HTTP = _harness.make_client().__enter__()
import fanvue_webhook_api  # noqa: E402
import read_flip  # noqa: E402
import accounts_admin_api  # noqa: E402
import messages  # noqa: E402
import relay_cache  # noqa: E402
import unread_total_decide  # noqa: E402
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
OF = "900000001"
SECRET = "whsec-synthetic-mirror"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret,
                        "FANVUE_WEBHOOK_SECRET": SECRET})

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_mirror", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_mirror", "password": "pw"}).status_code == 200


def _new_fan(n: int, *, unread: int) -> tuple[str, int]:
    fan_uuid = _uuid(0xF, 0x500 + n)
    FAKE.add_fan(A, fan_uuid, f"mirror_{n}", f"Mirror {n}")
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), at, from_creator=unread == 0, text="hello")
    for i in range(unread - 1):
        FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), at + timedelta(seconds=i + 1), from_creator=False, text="more")
    return fan_uuid, fanvue_ids.to_alias(A, "fan", fan_uuid)


def _rows(refresh: bool = False) -> list[dict]:
    if refresh:
        fanvue_backend.refresh_forget(A, "/api/of/v2/chats")
    r = HTTP.get("/api/of/v2/chats", headers={"X-Account-Id": A},
                 params={"limit": 50, **({"refresh": "true"} if refresh else {})})
    assert r.status_code == 200, r.text
    return r.json()["list"]


def _row(fan: int, refresh: bool = False) -> dict:
    return next(r for r in _rows(refresh) if r["withUser"]["id"] == fan)


def _db(fan: int) -> int | None:
    async def read() -> int | None:
        async with get_session() as s:
            chat = await s.get(Chat, (A, fan))
            return None if chat is None else chat.unread_count
    return asyncio.run(read())


def _until(fan: int, want: int) -> None:
    deadline = time.monotonic() + 10
    while _db(fan) != want:
        assert time.monotonic() < deadline, (fan, _db(fan), want)
        time.sleep(0.05)


def _settled(fan: int, want: int) -> None:
    _rows(refresh=True)
    _until(fan, want)


def _past_settle(fan: int) -> None:
    for flip in read_flip._flips.get(A, {}).values():
        flip.landed_ms = read_flip.now_ms() - read_flip.FLIP_KEEP_MS - 1


def _deliver_dm(fan_uuid: str) -> None:
    at = datetime.utcnow()
    body = {"id": f"evt-mirror-{uuid.uuid4().hex[:8]}", "type": fw.RECEIVED,
            "timestamp": at.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "data": {"creator": {"uuid": A}, "uuid": str(uuid.uuid4()), "sender": "fan",
                     "created_at": at.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "text": "webhook dm", "media_uuids": [],
                     "gif": None, "price": 0,
                     "fan": {"uuid": fan_uuid, "display_name": "Mirror", "handle": "mirror", "avatar_url": None}}}
    raw = json.dumps(body).encode()
    t = int(time.time())
    sig = f"t={t},v0=" + hmac.new(SECRET.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    r = HTTP.post(fanvue_webhook_api.PATH, content=raw, headers={"content-type": "application/json",
                                                                 "x-fanvue-signature": sig})
    assert r.status_code == 200, r.text


def case_a_webhook_dm_moves_the_row_count_before_fanvue_has_it():
    fan_uuid, fan = _new_fan(1, unread=1)
    _settled(fan, 1)
    _deliver_dm(fan_uuid)
    _until(fan, 2)
    assert FAKE.unread_count(A, fan_uuid) == 1
    row = _row(fan, refresh=True)
    assert (row["unreadMessagesCount"], row["hasUnreadMessages"]) == (2, True), row


def case_an_operator_mark_unread_shows_1_while_fanvue_says_0():
    fan_uuid, fan = _new_fan(2, unread=0)
    _settled(fan, 0)
    r = HTTP.delete(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    fanvue_backend.get_client(A).mark_chat_read(fan)
    assert FAKE.chat_read(A, fan_uuid)
    row = _row(fan, refresh=True)
    assert (row["unreadMessagesCount"], row["hasUnreadMessages"]) == (1, True), row


def case_a_mark_read_shows_0_while_fanvue_still_counts():
    fan_uuid, fan = _new_fan(3, unread=2)
    _settled(fan, 2)
    r = HTTP.post(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    fanvue_backend.get_client(A).mark_chat_unread(fan)
    assert not FAKE.chat_read(A, fan_uuid)
    row = _row(fan, refresh=True)
    assert (row["unreadMessagesCount"], row["hasUnreadMessages"]) == (0, False), row


def case_a_fresh_fanvue_read_settles_before_the_row_is_served():
    fan_uuid, fan = _new_fan(4, unread=1)
    _settled(fan, 1)
    _past_settle(fan)
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=1),
                     from_creator=False, text="newer on fanvue")
    assert _row(fan, refresh=True)["unreadMessagesCount"] == 2


async def case_one_query_per_page_and_a_fan_with_no_row_keeps_fanvues_count():
    known, unknown = 10**14 + 901, 10**14 + 902
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=known, unread_count=5))
    rows = [{"withUser": {"id": known}, "unreadMessagesCount": 1, "hasUnreadMessages": True},
            {"withUser": {"id": unknown}, "unreadMessagesCount": 3, "hasUnreadMessages": True}]
    seen: list[str] = []

    def count(_conn, _cursor, statement, *_a):
        if "FROM chats" in statement:
            seen.append(statement)
    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        out = await read_flip.mirror_unread(A, {"list": rows, "hasMore": False})
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert [r["unreadMessagesCount"] for r in out["list"]] == [5, 3], out
    assert out["hasMore"] is False and len(seen) == 1, seen
    account_registry.save_meta(OF, {"id": OF, "platform": "onlyfans", "nickname": "OF"})
    async with get_session() as s:
        s.add(Account(id=OF, nickname="OF"))
        await s.flush()
        s.add(Chat(account_id=OF, fan_id=known, unread_count=5))
    of = {"list": [dict(rows[0])]}
    assert await read_flip.mirror_unread(OF, of) is of


def case_a_slow_reconcile_does_not_hold_the_read_and_still_lands():
    fan_uuid, fan = _new_fan(5, unread=1)
    _settled(fan, 1)
    _past_settle(fan)
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=1),
                     from_creator=False, text="slow settle")
    real = messages.reconcile_chats_from_of

    async def slow(*a, **k):
        await asyncio.sleep(server._SETTLE_WAIT_S * 3)
        return await real(*a, **k)
    messages.reconcile_chats_from_of = slow
    try:
        t0 = time.monotonic()
        row = _row(fan, refresh=True)
        took = time.monotonic() - t0
    finally:
        messages.reconcile_chats_from_of = real
    assert took < server._SETTLE_WAIT_S * 2, took
    assert row["unreadMessagesCount"] == 1, row
    _until(fan, 2)


async def case_the_roster_badge_folds_the_same_db_count_as_the_chats_rows():
    import owed_chats
    from db.models import Message
    unread, owe, replied = 10**14 + 911, 10**14 + 912, 10**14 + 913
    before, _ = await owed_chats.owed_counts(A)
    await _harness.seed_owed(A, [unread, owe, replied], unread={unread})
    async with get_session() as s:
        s.add(Message(account_id=A, fan_id=replied, message_id=replied * 10 + 1, direction="out", body="ok",
                      created_at=datetime.utcnow()))
        await s.commit()

    def row(fan, last):
        return {"withUser": {"id": fan}, "unreadMessagesCount": 0, "hasUnreadMessages": False,
                "isMutedNotifications": False, "canSendMessage": True, "lastMessage": {"fromUser": {"id": last}}}
    window = {"list": [row(unread, unread), row(owe, owe), row(replied, A)], "hasMore": False,
              "fetched_at": int(time.time() * 1000)}
    relay_cache.invalidate("list_chats", A)
    await relay_cache.get_or_fetch("list_chats", A, unread_total_decide.WINDOW_KEY, ttl_seconds=300,
                                   fetcher=lambda: window)
    try:
        counts = await accounts_admin_api.fold_held_roster_window(A, A)
    finally:
        relay_cache.invalidate("list_chats", A)
    assert (counts["unread"], counts["owe_reply"]) == (1, before + 1), (counts, before)


if __name__ == "__main__":
    _harness.run()
