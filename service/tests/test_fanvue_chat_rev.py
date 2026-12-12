#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_chat_rev_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import events  # noqa: E402
import fanvue_backend  # noqa: E402
import send_ops  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, MassRun, Message, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid, iso as fake_iso  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

HTTP = _harness.make_client().__enter__()
import server  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")


def _link(creator: str) -> None:
    account_registry.save_meta(creator, {"id": creator, "platform": "fanvue", "nickname": creator})
    verifier = f"verifier-{creator}-" + "x" * 20
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(creator, challenge, _REDIRECT),
              "code_verifier": verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(creator)).write_new(tokens, FAKE.client_id, 1)


for _c in (A,):
    _link(_c)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_rev", password="pw")
        s.add_all([owner, *(Account(id=c, nickname=c[-4:]) for c in (A,))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=c) for c in (A,)])

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_rev", "password": "pw"}).status_code == 200


def _fan(creator: str, fan_uuid: str) -> int:
    return fanvue_ids.to_alias(creator, "fan", fan_uuid)


async def _chat(aid: str, fan_id: int) -> Chat | None:
    async with get_session() as s:
        return await s.get(Chat, (aid, fan_id))


def _row(rows: list[dict], fan: int) -> dict:
    return next(r for r in rows if r["withUser"]["id"] == fan)


def _inbox(aid: str = A, **params) -> list[dict]:
    if params.get("refresh"):
        fanvue_backend.refresh_forget(aid, "/api/of/v2/chats")
    r = HTTP.get("/api/of/v2/chats", headers={"X-Account-Id": aid}, params={"limit": 10, **params})
    assert r.status_code == 200, r.text


def _db(aid: str, fans) -> list[int | None]:
    async def read() -> list[int | None]:
        out = []
        for f in fans:
            chat = await _chat(aid, f)
            out.append(None if chat is None else chat.unread_count)
        return out
    return asyncio.run(read())


def _settle_rows(aid: str, fans: list[int]) -> None:
    _inbox(aid, refresh=True)
    deadline = time.monotonic() + 10
    while None in _db(aid, fans):
        assert time.monotonic() < deadline, "the fresh chat read never reached the chats table"
        time.sleep(0.05)


async def _db_unread(fan: int) -> int:
    chat = await _chat(A, fan)
    return chat.unread_count



async def _fence(asked: int | None = None) -> read_flip.Fence:
    fence = await read_flip.capture(A)
    return fence if asked is None else dataclasses.replace(fence, asked_at=asked)


async def _rev(fan: int, aid: str = A) -> int:
    return (await _chat(aid, fan)).rev


def case_an_operator_mark_unread_landing_between_the_poll_read_and_its_commit_stays_unread():
    fan_uuid = _uuid(0xF, 0x66)
    FAKE.add_fan(A, fan_uuid, "race_fan", "Race Fan")
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=5),
                     from_creator=False, text="race")
    fan = _fan(A, fan_uuid)
    _settle_rows(A, [fan])
    client = fanvue_backend.get_client(A)
    client.mark_chat_read(fan)
    settle = asyncio.run(read_flip.snapshot(A))
    rows = client.list_chats(limit=50)["list"]
    assert _row(rows, fan)["unreadMessagesCount"] == 0 and _db(A, [fan]) == [1]

    order: list[str] = []
    real = read_flip._settle_chat

    async def operator_lands_first(aid, fid, *a, **kw):
        if fid == fan:
            order.append("poll commit")
            r = await asyncio.to_thread(HTTP.delete, f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
            assert r.status_code == 200, r.text
            order.append("operator landed")
        return await real(aid, fid, *a, **kw)
    with patch.object(read_flip, "_settle_chat", operator_lands_first):
        asyncio.run(settle(rows))
    assert order == ["poll commit", "operator landed"], order
    assert _db(A, [fan]) == [1] and not FAKE.chat_read(A, fan_uuid)


async def case_a_read_flip_in_flight_or_just_landed_holds_the_poll_off_that_chat():
    fan = _fan(A, _uuid(0xF, 0x64))
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=77))
    rows = [{"withUser": {"id": fan}, "lastMessage": {"id": 77}, "unreadMessagesCount": 1}]
    asked = read_flip.now_ms()
    fence = await _fence(asked)
    flip = read_flip._begin(A, fan)
    assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == []
    read_flip._land(A, flip)
    assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == []
    every = read_flip._begin(A, None)
    flip.landed_ms = asked - read_flip.FLIP_SETTLE_MS - 1
    try:
        assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == []
    finally:
        read_flip._land(A, every)
    every.landed_ms = asked - read_flip.FLIP_SETTLE_MS - 1
    assert await _db_unread(fan) == 0
    assert await read_flip.follow_platform_unread(
        A, rows, dataclasses.replace(fence, asked_at=read_flip.now_ms() - read_flip.FLIP_KEEP_MS), "poll") == []
    assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == [fan]
    assert await _db_unread(fan) == 1


async def case_a_snapshot_taken_before_a_reply_cannot_bring_its_unread_back_through_a_same_head_row():
    fan = _fan(A, _uuid(0xF, 0x6A))
    read_flip._flips.pop(A, None)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=95))
    rows = [{"withUser": {"id": fan}, "lastMessage": {"id": 95}, "unreadMessagesCount": 1}]
    asked = read_flip.now_ms() - 1000
    fence = await _fence(asked)
    read_flip.after_reply(A, fan, read_flip.now_ms())
    assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == [], "a pre-reply snapshot is held off"
    assert await _db_unread(fan) == 0
    read_flip._flips[A][fan].landed_ms = asked - read_flip.FLIP_SETTLE_MS - 1
    assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == [fan]


async def case_a_row_whose_head_moved_or_whose_count_already_agrees_is_left_alone():
    moved, same = _fan(A, _uuid(0xF, 0x65)), _fan(A, _uuid(0xF, 0x67))
    async with get_session() as s:
        s.add_all([Chat(account_id=A, fan_id=moved, unread_count=2, last_message_id=90),
                   Chat(account_id=A, fan_id=same, unread_count=1, last_message_id=91)])
    held = {"list": []}
    relay_cache._cache[("list_chats", A, ("left-alone",))] = (held, time.monotonic() + 60)
    rows = [{"withUser": {"id": moved}, "lastMessage": {"id": 89}, "unreadMessagesCount": 1},
            {"withUser": {"id": same}, "lastMessage": {"id": 91}, "unreadMessagesCount": 1}]
    published: list[dict] = []
    with patch.object(events, "publish", published.append):
        assert await read_flip.follow_platform_unread(A, rows, await _fence(), "poll") == []
    assert [await _db_unread(moved), await _db_unread(same)] == [2, 1]
    assert relay_cache.peek("list_chats", A, ("left-alone",)) is held and published == []


async def case_a_message_landing_between_the_poll_read_and_its_commit_keeps_the_row():
    import event_transcoder
    fan = _fan(A, _uuid(0xF, 0x68))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=2, last_message_id=92, last_message_at=at))
    real = read_flip._settle_chat

    async def message_first(aid, fid, *a, **kw):
        await event_transcoder.transcode(_frame(fid, 93, at + timedelta(seconds=1)))
        return await real(aid, fid, *a, **kw)
    rows = [{"withUser": {"id": fan}, "lastMessage": {"id": 92}, "unreadMessagesCount": 0}]
    fence = await _fence()
    with patch.object(read_flip, "_settle_chat", message_first):
        assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == []
    assert (await _db_unread(fan), (await _chat(A, fan)).last_message_id) == (3, 93)


async def case_an_ingest_bump_under_our_own_reply_head_is_not_erased_by_the_api_count():
    import event_transcoder
    fan = _fan(A, _uuid(0xF, 0x70))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=96, last_message_at=at + timedelta(seconds=1)))
        s.add_all([Message(account_id=A, fan_id=fan, message_id=95, direction="in", body="hi?", created_at=at),
                   Message(account_id=A, fan_id=fan, message_id=96, direction="out", body="hey you",
                           created_at=at + timedelta(seconds=1))])
    real = read_flip._settle_chat

    async def two_dms_first(aid, fid, *a, **kw):
        for mid, back in ((93, 3), (94, 2)):
            await event_transcoder.transcode(_frame(fid, mid, at - timedelta(seconds=back)))
        return await real(aid, fid, *a, **kw)
    rows = [{"withUser": {"id": fan}, "lastMessage": {"id": 95}, "unreadMessagesCount": 1}]
    fence = await _fence()
    with patch.object(read_flip, "_settle_chat", two_dms_first):
        assert await read_flip.follow_platform_unread(A, rows, fence, "poll") == []
    assert await _head(fan) == (2, 96, None)
    assert await read_flip.follow_platform_unread(A, rows, await _fence(), "poll") == [fan]
    assert await _db_unread(fan) == 1


async def case_a_fresh_chat_read_taken_before_an_operator_flip_does_not_overwrite_it():
    import messages
    fan = _fan(A, _uuid(0xF, 0x69))
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=94))
    fence = await _fence()
    await read_flip.set_local_unread(A, fan_id=fan, value=1)
    read_flip._land(A, read_flip._begin(A, fan))
    rows = [{"withUser": {"id": fan}, "lastMessage": {"id": 94, "fromUser": {"id": fan}}, "unreadMessagesCount": 0}]
    await messages.reconcile_chats_from_of(A, rows, fence)
    assert await _db_unread(fan) == 1


async def case_two_polls_fenced_at_the_same_rev_cannot_both_write_the_second_is_refused():
    fan = _fan(A, _uuid(0xF, 0x7A))
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=2, last_message_id=92))
    read_flip._flips.pop(A, None)
    first, second = await _fence(), await _fence()
    assert await read_flip.follow_platform_unread(
        A, [{"withUser": {"id": fan}, "lastMessage": {"id": 92}, "unreadMessagesCount": 0}], first, "poll") == [fan]
    assert await read_flip.follow_platform_unread(
        A, [{"withUser": {"id": fan}, "lastMessage": {"id": 92}, "unreadMessagesCount": 3}], second, "poll") == []
    assert await _db_unread(fan) == 0


async def _own_head_chat(fan: int, base: int, at: datetime) -> None:
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=base + 2,
                   last_message_at=at + timedelta(seconds=2), last_message_preview="ours"))
        s.add_all([Message(account_id=A, fan_id=fan, message_id=base + 1, direction="in", body="theirs", created_at=at),
                   Message(account_id=A, fan_id=fan, message_id=base + 2, direction="out", body="ours",
                           created_at=at + timedelta(seconds=2))])


def _frame(fan: int, mid: int, at: datetime, *, ours: bool = False) -> dict:
    who = {"chatUserId": fan} if ours else {"fromUser": {"id": fan}, "price": 0, "isTip": False,
                                            "responseType": "message"}
    return {"api2_chat_message": {"id": mid, "text": "late dm" if not ours else "sent from fanvue",
                                  "createdAt": fake_iso(at.replace(tzinfo=timezone.utc)), **who}, "__account_id": A}


async def _head(fan: int) -> tuple[int, int, str]:
    chat = await _chat(A, fan)
    return chat.unread_count, chat.last_message_id, chat.last_message_preview


def _api_row(fan: int, mid: int, count: int, *, at: datetime | None = None, text: str = "") -> dict:
    lm = {"id": mid, "text": text, **({"createdAt": fake_iso(at.replace(tzinfo=timezone.utc))} if at else {})}
    return {"withUser": {"id": fan}, "lastMessage": lm, "unreadMessagesCount": count}


async def case_a_dm_ingested_after_the_snapshot_keeps_its_count_against_the_stale_poll():
    import event_transcoder
    same, behind = _fan(A, _uuid(0xF, 0x71)), _fan(A, _uuid(0xF, 0x72))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    await _own_head_chat(same, 200, at)
    await _own_head_chat(behind, 300, at)
    read_flip._flips.pop(A, None)
    settle = await read_flip.snapshot(A)
    for fan, mid in ((same, 199), (behind, 299)):
        await event_transcoder.transcode(_frame(fan, mid, at - timedelta(seconds=1)))
    assert [await _head(f) for f in (same, behind)] == [(1, 202, "ours"), (1, 302, "ours")]
    stale = [_api_row(same, 202, 0), _api_row(behind, 301, 0)]
    await settle(stale)
    assert [await _head(f) for f in (same, behind)] == [(1, 202, "ours"), (1, 302, "ours")]
    await (await read_flip.snapshot(A))(stale)
    assert [await _head(f) for f in (same, behind)] == [(0, 202, "ours"), (0, 302, "ours")], \
        "a snapshot taken after the ingest writes the count; an older upstream head never replaces our reply"


async def case_a_one_to_one_mark_unread_after_the_fence_check_survives_the_stale_poll():
    fan = _fan(A, _uuid(0xF, 0x73))
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=1, last_message_id=400))
    read_flip._flips.pop(A, None)
    settle = await read_flip.snapshot(A)
    real = read_flip._settle_chat
    order: list[str] = []

    async def operator_after_the_fence(aid, fid, *a, still, **kw):
        assert still(), "the in-memory fence lets the poll through"
        order.append("fence passed")
        await read_flip.after_write(A, fid, 1, {"success": True}, at=read_flip.now_ms())
        order.append("operator 1->1")
        return await real(aid, fid, *a, still=still, **kw)
    with patch.object(read_flip, "_settle_chat", operator_after_the_fence):
        await settle([_api_row(fan, 400, 0)])
    assert order == ["fence passed", "operator 1->1"], order
    assert await _db_unread(fan) == 1


async def case_an_own_send_mirrored_after_the_snapshot_is_never_overwritten_by_head_adoption():
    import event_transcoder
    fan = _fan(A, _uuid(0xF, 0x74))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    await _own_head_chat(fan, 500, at)
    read_flip._flips.pop(A, None)
    settle = await read_flip.snapshot(A)
    await event_transcoder.transcode(_frame(fan, 503, at + timedelta(seconds=3), ours=True))
    assert await _head(fan) == (0, 503, "sent from fanvue")
    await settle([_api_row(fan, 501, 1)])
    assert await _head(fan) == (0, 503, "sent from fanvue")


async def case_only_the_inbox_mode_advances_to_a_newer_upstream_head_the_poll_leaves_it_to_its_own_ingest():
    fan = _fan(A, _uuid(0xF, 0x7F))
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=1, last_message_id=300, last_message_at=at,
                   last_message_preview="old"))
    read_flip._flips.pop(A, None)
    row = _api_row(fan, 305, 2, at=at + timedelta(seconds=1), text="newer")
    assert await read_flip.follow_platform_unread(A, [row], await _fence(), "poll") == []
    assert await _head(fan) == (1, 300, "old")
    assert await read_flip.follow_platform_unread(A, [row], await _fence(), "inbox") == [fan]
    assert await _head(fan) == (2, 305, "newer")


async def case_an_older_upstream_head_never_rewinds_our_newer_reply_only_its_unread_follows():
    import messages
    fan = _fan(A, _uuid(0xF, 0x7B))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    await _own_head_chat(fan, 510, at)
    read_flip._flips.pop(A, None)
    row = _api_row(fan, 511, 1, at=at, text="theirs")
    await (await read_flip.snapshot(A))([row])
    assert await _head(fan) == (1, 512, "ours")
    await messages.reconcile_chats_from_of(A, [{**row, "unreadMessagesCount": 0}], await _fence())
    assert await _head(fan) == (0, 512, "ours")


async def case_a_lagging_row_never_takes_back_an_adopted_reply_nor_rewinds_a_newer_dm_in_either_mode():
    fwd, back = _fan(A, _uuid(0xF, 0x96)), _fan(A, _uuid(0xF, 0x97))
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    later = at + timedelta(seconds=3)
    async with get_session() as s:
        s.add_all([Chat(account_id=A, fan_id=fwd, unread_count=1, last_message_id=521, last_message_at=at,
                        last_message_preview="theirs"),
                   Message(account_id=A, fan_id=fwd, message_id=521, direction="in", body="theirs", created_at=at),
                   Message(account_id=A, fan_id=fwd, message_id=520, direction="out", body="ours", created_at=later),
                   Chat(account_id=A, fan_id=back, unread_count=1, last_message_id=540, last_message_at=later,
                        last_message_preview="theirs"),
                   Message(account_id=A, fan_id=back, message_id=540, direction="in", body="theirs", created_at=later),
                   Message(account_id=A, fan_id=back, message_id=541, direction="out", body="ours", created_at=at)])
    read_flip._flips.pop(A, None)
    fresh = [_api_row(fwd, 520, 0, at=later, text="ours")]
    assert await read_flip.follow_platform_unread(A, fresh, await _fence(), "poll") == [fwd]
    lagging = [_api_row(fwd, 521, 1, at=at, text="theirs"), _api_row(back, 541, 0, at=at, text="ours")]
    for mode in ("poll", "inbox"):
        assert await read_flip.follow_platform_unread(A, lagging, await _fence(), mode) == [], mode
        assert [await _head(f) for f in (fwd, back)] == [(0, 520, "ours"), (1, 540, "theirs")], mode


async def case_a_dm_new_since_our_skewed_reply_takes_head_and_preview_in_either_mode():
    import event_transcoder
    noon = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    for n, mode in enumerate(("poll", "inbox")):
        fan = _fan(A, _uuid(0xF, 0x98 + n))
        async with get_session() as s:
            s.add_all([Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=552,
                            last_message_at=noon + timedelta(seconds=5), last_message_preview="ours"),
                       Message(account_id=A, fan_id=fan, message_id=552, direction="out", body="ours",
                               created_at=noon + timedelta(seconds=5))])
        read_flip.after_reply(A, fan, read_flip.now_ms())
        read_flip._flips.pop(A, None)
        await event_transcoder.transcode(_frame(fan, 551, noon + timedelta(seconds=2)))
        assert await _head(fan) == (1, 552, "ours"), mode
        row = _api_row(fan, 551, 1, at=noon + timedelta(seconds=2), text="late dm")
        for _ in range(2):
            await read_flip.follow_platform_unread(A, [row], await _fence(), mode)
            assert await _head(fan) == (1, 551, "late dm"), mode


async def case_a_dm_after_a_listed_reply_takes_head_even_when_it_reached_us_first():
    fan = _fan(A, _uuid(0xF, 0x9A))
    noon = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    async with get_session() as s:
        s.add_all([Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=562,
                        last_message_at=noon + timedelta(seconds=5), last_message_preview="ours"),
                   Message(account_id=A, fan_id=fan, message_id=562, direction="out", body="ours",
                           created_at=noon + timedelta(seconds=5)),
                   Message(account_id=A, fan_id=fan, message_id=561, direction="in", body="late dm",
                           created_at=noon + timedelta(seconds=2))])
    read_flip._flips.pop(A, None)
    await read_flip.follow_platform_unread(A, [_api_row(fan, 562, 0, at=noon, text="ours")], await _fence(), "poll")
    row = _api_row(fan, 561, 1, at=noon + timedelta(seconds=2), text="late dm")
    await read_flip.follow_platform_unread(A, [row], await _fence(), "poll")
    assert await _head(fan) == (1, 561, "late dm")


async def case_an_offset_sent_at_lands_on_one_clock_in_the_head_and_the_ingested_dm():
    import event_transcoder
    import messages
    fan = _fan(A, _uuid(0xF, 0x9B))
    wall = (datetime.now(timezone.utc) - timedelta(minutes=2)).replace(tzinfo=None, microsecond=0) + timedelta(hours=2)
    later = wall + timedelta(seconds=1)
    await event_transcoder.transcode({"api2_chat_message": {
        "id": 571, "text": "hi", "createdAt": wall.isoformat() + "+02:00", "fromUser": {"id": fan}, "price": 0,
        "isTip": False, "responseType": "message"}, "__account_id": A})
    await messages.reconcile_chats_from_of(A, [{"withUser": {"id": fan}, "lastMessage": {
        "id": 572, "fromUser": {"id": fan}, "text": "again", "createdAt": later.isoformat() + "+02:00"},
        "unreadMessagesCount": 2}], await _fence())
    async with get_session() as s:
        stored = [(await s.get(Message, (A, fan, m))).created_at for m in (571, 572)]
    assert ((await _chat(A, fan)).last_message_at, stored) == (later, [wall, later])


async def case_a_reconcile_batch_mixing_headed_and_headless_rows_stores_every_head_and_still_settles_unread():
    import messages
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    read_flip._flips.pop(A, None)
    for n, flip in enumerate((False, True)):
        known, headed, bare = (_fan(A, _uuid(0xF, 0x90 + 3 * n + k)) for k in range(3))
        async with get_session() as s:
            s.add(Chat(account_id=A, fan_id=known, unread_count=0, last_message_id=600 + n, last_message_at=at))
        pair = [_api_row(headed, 610 + n, 1, at=at, text="hi"), {"withUser": {"id": bare}, "unreadMessagesCount": 2}]
        rows = (pair[::-1] if flip else pair) + [_api_row(known, 600 + n, 3, at=at)]
        assert await messages.reconcile_chats_from_of(A, rows, await _fence()) == 3
        assert [await _head(f) for f in (known, headed, bare)] == [(3, 600 + n, None), (1, 610 + n, "hi"), (2, None, None)]
        assert (await _chat(A, headed)).last_message_at == at


async def case_fanvues_head_is_adopted_when_it_is_our_own_reply_sitting_over_a_fan_dm():
    fan = _fan(A, _uuid(0xF, 0x7C))
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=1, last_message_id=521, last_message_at=at,
                   last_message_preview="theirs"))
        s.add_all([Message(account_id=A, fan_id=fan, message_id=521, direction="in", body="theirs", created_at=at),
                   Message(account_id=A, fan_id=fan, message_id=520, direction="out", body="ours",
                           created_at=at + timedelta(seconds=3))])
    read_flip._flips.pop(A, None)
    await (await read_flip.snapshot(A))([_api_row(fan, 520, 0, at=at + timedelta(seconds=3), text="ours")])
    chat = await _chat(A, fan)
    assert (chat.unread_count, chat.last_message_id, chat.last_message_at, chat.last_message_preview) == \
        (0, 520, at + timedelta(seconds=3), "ours")


async def case_the_inbox_reconcile_holds_a_fence_taken_before_its_fetch():
    import event_transcoder
    import messages
    fan = _fan(A, _uuid(0xF, 0x76))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    await _own_head_chat(fan, 700, at)
    read_flip._flips.pop(A, None)
    fence = await _fence()
    await event_transcoder.transcode(_frame(fan, 699, at - timedelta(seconds=1)))
    await messages.reconcile_chats_from_of(A, [{"withUser": {"id": fan}, "lastMessage": {
        "id": 701, "fromUser": {"id": fan}}, "unreadMessagesCount": 0}], fence)
    assert await _head(fan) == (1, 702, "ours")


def case_every_waiter_on_a_coalesced_inbox_fetch_reconciles_under_the_leaders_fence():
    import messages
    import relay_coalesce
    fan_uuid = _uuid(0xF, 0x78)
    FAKE.add_fan(A, fan_uuid, "coalesce_fan", "Coalesce Fan")
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=5),
                     from_creator=True, text="ours")
    fan = _fan(A, fan_uuid)
    _settle_rows(A, [fan])
    assert _db(A, [fan]) == [0]
    entered, release = threading.Event(), threading.Event()
    real_page, real_reconcile = server._assemble_chats_page, messages.reconcile_chats_from_of
    fences: list = []

    def held_page(*a, **kw):
        entered.set()
        assert release.wait(30)
        return real_page(*a, **kw)

    async def recording(aid, chats, fence):
        n = await real_reconcile(aid, chats, fence)
        fences.append(fence)
        return n
    hits = lambda: relay_coalesce.stats()["coalesced_hits"].get("list_chats", 0)  # noqa: E731
    before = hits()
    out: list = []
    def get(prio):
        fanvue_backend.refresh_forget(A, "/api/of/v2/chats")
        out.append(HTTP.get("/api/of/v2/chats", params={"limit": 10, "refresh": True},
                            headers={"X-Account-Id": A, "x-priority": prio}))
    with patch.object(server, "_assemble_chats_page", held_page), \
            patch.object(messages, "reconcile_chats_from_of", recording):
        leader = threading.Thread(target=get, args=("user",))
        leader.start()
        assert entered.wait(30)
        asyncio.run(read_flip.set_local_unread(A, fan_id=fan, value=1))
        waiter = threading.Thread(target=get, args=("background",))
        waiter.start()
        deadline = time.monotonic() + 30
        while hits() == before:
            assert time.monotonic() < deadline, "the background read never joined the user-led fetch"
            time.sleep(0.02)
        release.set()
        for t in (leader, waiter):
            t.join(30)
        while len(fences) < 2:
            assert time.monotonic() < deadline + 30, fences
            time.sleep(0.02)
    assert [r.status_code for r in out] == [200, 200], [r.text for r in out]
    assert fences[0] == fences[1] and fences[0].revs[fan] < _rev_sync(fan), fences
    assert _db(A, [fan]) == [1], "the waiter's reconcile kept the leader's fence"


def _rev_sync(fan: int) -> int:
    return asyncio.run(_rev(fan))


async def case_a_mark_unread_on_a_chat_with_no_row_seeds_it_and_a_fetch_from_before_cannot_overwrite_it():
    import messages
    fan_uuid = _uuid(0xF, 0x79)
    FAKE.add_fan(A, fan_uuid, "rowless_fan", "Rowless Fan")
    FAKE.add_message(A, fan_uuid, str(uuid.uuid4()), datetime.now(timezone.utc) - timedelta(minutes=5),
                     from_creator=False, text="seen")
    fan = _fan(A, fan_uuid)
    assert await _chat(A, fan) is None
    fence = await _fence()
    r = await asyncio.to_thread(HTTP.delete, f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    assert await _db_unread(fan) == 1, "the flip seeds the missing row"
    await messages.reconcile_chats_from_of(A, [{"withUser": {"id": fan}, "lastMessage": {
        "id": 9001, "fromUser": {"id": fan}, "text": "seen"}, "unreadMessagesCount": 0}], fence)
    assert await _db_unread(fan) == 1


async def _mass_run() -> int:
    async with get_session() as s:
        run = MassRun(account_id=A, status="ok")
        s.add(run)
        await s.flush()
        return run.id


async def case_a_reconcile_adopts_a_mass_placeholder_only_while_the_chat_rev_matches_its_fence():
    import messages
    from attribution import write_mass_optimistic_rows
    fan = _fan(A, _uuid(0xF, 0x7D))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0))
    await write_mass_optimistic_rows(account_id=A, fan_ids=[fan], mass_run_id=await _mass_run(), sent_by_employee_id=None,
                                     body="mass promo", price_cents=0, created_at=at)
    ph = (await _chat(A, fan)).last_message_id
    row = {"withUser": {"id": fan}, "lastMessage": {"id": 9101, "fromUser": {"id": A}, "text": "mass promo",
                                                    "createdAt": fake_iso((at + timedelta(seconds=5)).replace(
                                                        tzinfo=timezone.utc))}, "unreadMessagesCount": 0}

    async def placeholder() -> bool:
        async with get_session() as s:
            return await s.get(Message, (A, fan, ph)) is not None
    stale = await _fence()
    await read_flip.set_local_unread(A, fan_id=fan, value=0)
    await messages.reconcile_chats_from_of(A, [row], stale)
    assert (await placeholder(), (await _chat(A, fan)).last_message_id) == (True, ph)
    await messages.reconcile_chats_from_of(A, [row], await _fence())
    assert (await placeholder(), (await _chat(A, fan)).last_message_id) == (False, 9101)


async def case_one_reconcile_adopts_a_placeholder_and_still_settles_that_chats_unread_under_its_own_bump():
    import messages
    from attribution import write_mass_optimistic_rows
    fan = _fan(A, _uuid(0xF, 0x7E))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0))
    await write_mass_optimistic_rows(account_id=A, fan_ids=[fan], mass_run_id=await _mass_run(), sent_by_employee_id=None,
                                     body="mass promo", price_cents=0, created_at=at)
    read_flip._flips.pop(A, None)
    fence = await _fence()
    row = {"withUser": {"id": fan}, "lastMessage": {"id": 9201, "fromUser": {"id": A}, "text": "mass promo",
                                                    "createdAt": fake_iso((at + timedelta(seconds=5)).replace(
                                                        tzinfo=timezone.utc))}, "unreadMessagesCount": 1}
    await messages.reconcile_chats_from_of(A, [row], fence)
    chat = await _chat(A, fan)
    assert (chat.last_message_id, chat.unread_count, chat.rev) == (9201, 1, fence.revs[fan] + 2), \
        (chat.last_message_id, chat.unread_count, chat.rev)


async def case_a_pending_mass_placeholder_head_is_not_swapped_for_fanvues_older_head():
    from attribution import _MASS_PLACEHOLDER_BASE
    fan, mid = _fan(A, _uuid(0xF, 0x77)), _MASS_PLACEHOLDER_BASE + 77
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=fan, unread_count=0, last_message_id=mid, last_message_preview="mass"))
        s.add_all([Message(account_id=A, fan_id=fan, message_id=801, direction="in", body="theirs", created_at=at),
                   Message(account_id=A, fan_id=fan, message_id=mid, direction="out", body="mass",
                           created_at=at + timedelta(seconds=2))])
    read_flip._flips.pop(A, None)
    await (await read_flip.snapshot(A))([_api_row(fan, 801, 0)])
    assert await _head(fan) == (0, mid, "mass")


async def case_every_write_that_moves_unread_or_the_head_bumps_the_rev_once_and_pin_hide_lists_do_not():
    import event_transcoder
    import sends_inflight
    from attribution import adopt_thread_placeholders, write_mass_optimistic_rows, write_outbound_attribution
    from automations import scrape_chats
    from sqlalchemy import update
    fan = _fan(A, _uuid(0xF, 0x75))
    at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2)
    await _own_head_chat(fan, 600, at)
    read_flip._flips.pop(A, None)
    moved: list[tuple[str, int]] = []

    async def step(name: str, write) -> None:
        before = await _rev(fan)
        await write
        moved.append((name, await _rev(fan) - before))

    async def deferred_echo() -> None:
        waiting = [True]
        with patch.object(sends_inflight, "pending", lambda *_a: waiting[0]):
            await event_transcoder.transcode(_frame(fan, 604, at + timedelta(seconds=4), ours=True))
            waiting[0] = False
            await asyncio.gather(*event_transcoder._deferred_echoes)

    async def scrape() -> None:
        async with get_session() as s:
            await scrape_chats._upsert_chat_and_history(s, A, fan, snapshot=(None, None), newest_id=606,
                                                        newest_text="scraped", newest_at=at + timedelta(seconds=6))
            await s.commit()

    async def adopt() -> None:
        async with get_session() as s:
            s.add(Message(account_id=A, fan_id=fan, message_id=608, direction="out", body="mass",
                          created_at=at + timedelta(seconds=8)))
            await s.flush()
            assert await adopt_thread_placeholders(s, account_id=A, fan_id=fan) == 1
            await s.commit()

    async def poll() -> None:
        head = (await _chat(A, fan)).last_message_id
        assert await read_flip.follow_platform_unread(A, [_api_row(fan, head, 4)], await _fence(), "poll") == [fan]

    async def open_chat() -> None:
        before = await _rev(fan)
        r = await asyncio.to_thread(HTTP.post, f"/admin/messages/{A}/{fan}/mark-read", headers={"X-Account-Id": A})
        assert r.status_code == 200 and r.json()["queued"], r.text
        for _ in range(200):
            if await _rev(fan) != before:
                return
            await asyncio.sleep(0.01)

    async def untracked() -> None:
        async with get_session() as s:
            await s.execute(update(Chat).where(Chat.account_id == A, Chat.fan_id == fan)
                            .values(is_pinned=True, hidden_locally=True, list_ids="[3]"))
            await s.commit()
    await step("fan dm", event_transcoder.transcode(_frame(fan, 599, at - timedelta(seconds=1))))
    await step("mark unread", read_flip.set_local_unread(A, fan_id=fan, value=1))
    await step("mark unread 1->1", read_flip.set_local_unread(A, fan_id=fan, value=1))
    await step("own echo", event_transcoder.transcode(_frame(fan, 603, at + timedelta(seconds=3), ours=True)))
    await step("deferred echo", deferred_echo())
    await step("outbound attribution", write_outbound_attribution(
        account_id=A, fan_id=fan, message_id=605, sent_by_employee_id=None, body="att", price_cents=0,
        created_at=at + timedelta(seconds=5)))
    await step("scrape", scrape())
    await step("mark unread again", read_flip.set_local_unread(A, fan_id=fan, value=1))
    await step("open chat", open_chat())
    await step("mass placeholder", write_mass_optimistic_rows(
        account_id=A, fan_ids=[fan], mass_run_id=await _mass_run(), sent_by_employee_id=None, body="mass", price_cents=0,
        created_at=at + timedelta(seconds=7)))
    await step("placeholder adoption", adopt())
    await step("poll", poll())
    await step("pin hide lists", untracked())
    assert moved == [(n, 0 if n == "pin hide lists" else 1) for n, _d in moved], moved


async def case_onlyfans_reconcile_and_flips_write_as_before_with_no_fence():
    import messages
    async with get_session() as s:
        s.add(Account(id="8562", nickname="of"))
        await s.flush()
        s.add(Chat(account_id="8562", fan_id=5, unread_count=0, last_message_id=10))
    assert not read_flip.follows_api("8562") and await read_flip.capture("8562") is None
    assert await read_flip.set_local_unread("8562", fan_id=6, value=1) and await _chat("8562", 6) is None
    await messages.reconcile_chats_from_of("8562", [{"withUser": {"id": 5}, "lastMessage": {
        "id": 11, "fromUser": {"id": 5}, "text": "hey"}, "unreadMessagesCount": 2}, {"withUser": {"id": 7}, "lastMessage": {
        "id": 12, "fromUser": {"id": 7}, "text": "x" * 200}, "unreadMessagesCount": 0}], None)
    chat = await _chat("8562", 5)
    assert (chat.unread_count, chat.last_message_id, chat.last_message_preview) == (2, 11, "hey")
    assert (await _chat("8562", 7)).last_message_preview == "x" * 120
    await messages.reconcile_chats_from_of("8562", [{"withUser": {"id": 8}, "lastMessage": {
        "id": 13, "fromUser": {"id": 8}, "createdAt": "2026-12-01T12:00:00+02:00"}}], None)
    async with get_session() as s:
        stored = (await s.get(Message, ("8562", 8, 13))).created_at
    assert ((await _chat("8562", 8)).last_message_at, stored) == (datetime(2026, 12, 1, 12), datetime(2026, 12, 1, 12))
    await messages.reconcile_chats_from_of("8562", [{"withUser": {"id": 5}, "lastMessage": {
        "id": 9, "fromUser": {"id": 5}, "text": "old"}, "unreadMessagesCount": 0}], None)
    chat = await _chat("8562", 5)
    assert (chat.unread_count, chat.last_message_id, chat.last_message_preview) == (0, 11, "hey")
    await read_flip.after_write("8562", 5, 1, {"success": True}, at=read_flip.now_ms())
    assert await _db_unread_of("8562", 5) == 1 and "8562" not in read_flip._flips


async def _db_unread_of(aid: str, fan: int) -> int:
    return (await _chat(aid, fan)).unread_count


if __name__ == "__main__":
    _harness.run()
