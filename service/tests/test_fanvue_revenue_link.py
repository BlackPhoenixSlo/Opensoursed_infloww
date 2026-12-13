#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_link_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"l" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import event_transcode_decide as td  # noqa: E402
import event_transcoder  # noqa: E402
import events  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import purchase_notifications  # noqa: E402
import relay_cache  # noqa: E402
import send_ops  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from automations import purchase_followup  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MassRun, Account, Fan, FanvueId, Message, Transaction, VaultSend  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
CHAT, MASS, GHOST, TIP, MISMATCH, TAKEN, NOALIAS, COLD, TIPFIRST, PPVFIRST, ONEPAGE, OUTSIDE = (
    _uuid(n, 0x82) for n in range(1, 13))
CREATORS = (CHAT, MASS, GHOST, TIP, MISMATCH, TAKEN, NOALIAS, COLD, TIPFIRST, PPVFIRST, ONEPAGE, OUTSIDE)
BUYER, OTHER = _uuid(0xF, 0x82), _uuid(0xE, 0x82)
for _n, _c in enumerate(CREATORS):
    FAKE.add_creator(_c, f"link_{_n}", f"link_{_n}", f"link_{_n}@example.invalid")
    FAKE.add_fan(_c, BUYER, "buyer_fan", "Buyer Fan")
    FAKE.add_fan(_c, OTHER, "other_fan", "Other Fan")

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
for _c in CREATORS:
    account_registry.save_meta(_c, {"id": _c, "platform": "fanvue", "nickname": _c})
    _verifier = f"verifier-{_c}-{'x' * 20}"
    _challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
    _tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(_c, _challenge, _REDIRECT),
              "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(_c)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep


async def _seed_accounts() -> None:
    async with get_session() as s:
        s.add_all([Account(id=a, nickname=a) for a in CREATORS])

asyncio.run(_seed_accounts())


def _of_linker_must_not_run(name: str):
    async def boom(*_a, **_k):
        raise AssertionError(f"the Fanvue lane called the OnlyFans {name}")
    return boom


for _name in ("_link_ppv_message", "_synthesize_tip_message", "relink_orphan_ppvs"):
    setattr(transaction_ingest, _name, _of_linker_must_not_run(_name))


def _utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(at: datetime) -> str:
    return at.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _row(source: str, *, gross: int = 999, ago: timedelta = timedelta(minutes=5), **extra) -> dict:
    return {"date": _iso(_utc() - ago), "gross": gross, "net": gross * 8 // 10, "total": gross + 100,
            "currency": "USD", "source": source, "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}",
            "transactionOrderStatus": "availableForPayout",
            "user": {"uuid": BUYER, "handle": "buyer_fan", "displayName": "Buyer Fan"}, **extra}


async def _message(creator: str, fan_uuid: str, alias: int, *, direction: str = "out", price: int = 1500,
                   media: list[int] | None = None, tip: bool = False) -> None:
    fan = fanvue_ids.to_alias(creator, "fan", fan_uuid)
    async with get_session() as s:
        if await s.get(Fan, (creator, fan)) is None:
            s.add(Fan(account_id=creator, fan_id=fan))
        s.add(Message(account_id=creator, fan_id=fan, message_id=alias, direction=direction, body="",
                      media_ids=json.dumps(media or []), media_count=len(media or []), price_cents=price,
                      is_paid=False if price else None, is_tip=tip, created_at=_utc() - timedelta(hours=1)))


def _message_alias(creator: str, msg_uuid: str) -> int:
    return fanvue_ids.to_alias(creator, "message", msg_uuid,
                               sent_at_ms=int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp() * 1000))


@contextlib.contextmanager
def _captured():
    frames: list[dict] = []
    busts: list[str] = []
    real_broadcast, real_bust = events.broadcast, relay_cache.invalidate_money_feeds

    async def capture(event, **_kw):
        frames.append(event)
        return 1

    def bust(account_id):
        busts.append(account_id)
        return real_bust(account_id)

    events.broadcast, relay_cache.invalidate_money_feeds = capture, bust
    try:
        yield frames, busts
    finally:
        events.broadcast, relay_cache.invalidate_money_feeds = real_broadcast, real_bust


async def _tick(creator: str, rows: list[dict], banking=("ppv_message", "tip", "tip_post")) -> dict:
    FAKE.fail(200, {"data": rows, "nextCursor": None}, path="/v1/insights/earnings")
    real = fanvue_revenue.BANKING_SOURCES
    fanvue_revenue.BANKING_SOURCES = frozenset(banking)
    try:
        return await transaction_ingest.run_one_tick(creator, mode="recent")
    finally:
        fanvue_revenue.BANKING_SOURCES = real


async def _tx(creator: str) -> list[Transaction]:
    async with get_session() as s:
        return list((await s.execute(select(Transaction).where(Transaction.account_id == creator)
                                     .order_by(Transaction.id))).scalars())


async def _msg(creator: str, fan_uuid: str, alias: int) -> Message:
    async with get_session() as s:
        return await s.get(Message, (creator, fanvue_ids.lookup(creator, "fan", fan_uuid), alias))


async def _count(model, creator: str, *where) -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count()).select_from(model)
                                .where(model.account_id == creator, *where))).scalar_one()


def _kinds(frames: list[dict]) -> list[str]:
    return [next(k for k in f if k != "__account_id") for f in frames]


async def case_a_chat_ppv_links_to_its_exact_message_and_announces_once():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(CHAT, msg_uuid)
    await _message(CHAT, BUYER, alias, price=1500, media=[7001, 7002])
    row = _row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT")
    with _captured() as (frames, busts):
        res = await _tick(CHAT, [row])
        again = await _tick(CHAT, [row])
    assert (res["rows_inserted"], again["rows_inserted"]) == (1, 0), (res, again)
    [t] = await _tx(CHAT)
    m = await _msg(CHAT, BUYER, alias)
    fan = fanvue_ids.lookup(CHAT, "fan", BUYER)
    assert (t.kind, t.message_id, t.fan_id) == ("ppv_message", alias, fan), t.__dict__
    assert m.is_paid is True and m.purchased_at == t.occurred_at, (m.is_paid, m.purchased_at, t.occurred_at)
    assert m.price_cents == 1500, "the link overwrote the offer price the Echo stored"
    async with get_session() as s:
        owned = sorted((v.media_id, v.price_cents, v.message_id) for v in (await s.execute(
            select(VaultSend).where(VaultSend.account_id == CHAT, VaultSend.fan_id == fan,
                                    VaultSend.was_purchased.is_(True)))).scalars())
    assert owned == [(7001, 999, alias), (7002, 999, alias)], owned
    assert _kinds(frames).count("purchase_notified") == 1, frames
    assert _kinds(frames).count("vault_history_changed") == 1, frames
    [notified] = [f["purchase_notified"] for f in frames if "purchase_notified" in f]
    sold_at = datetime.fromisoformat(notified.pop("created_at").replace("Z", "+00:00"))
    assert sold_at == datetime.fromisoformat(row["date"].replace("Z", "+00:00")), (sold_at, row["date"])
    assert notified == {"notif_id": row["transactionOrderId"], "fan_id": fan, "message_id": alias,
                        "amount_cents": 999, "name": None, "source": "poll"}, notified
    assert CHAT in busts, "the money caches were not busted on a link"
    assert fanvue_revenue.seen(CHAT) == {}, fanvue_revenue.seen(CHAT)
    picked = await purchase_followup._purchases(CHAT, now=_utc() + timedelta(seconds=1),
                                                start=_utc() - timedelta(days=1), delay=None)
    assert picked == {fan: [alias]}, picked
    repoll = {"id": alias, "text": "", "price": 15.0, "isFree": False, "isOpened": False, "isFromQueue": False,
              "media": [], "createdAt": _iso(_utc() - timedelta(hours=1))}
    await event_transcoder._store_echo(CHAT, td.Echo(alias, fan), repoll, _utc(), strict=True)
    assert (await _msg(CHAT, BUYER, alias)).is_paid is True, "an Echo re-poll with no purchasedAt cleared the paid bit"


def _record_mass(creator: str, queue: int, recipients: list[str]) -> None:
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    with contextlib.closing(send_ops._connect()) as db:
        db.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, upstream_id, result, created_at,"
                   " updated_at) VALUES (?, ?, 'manual_mass_send', 'list', 'd', 'sent', ?, ?, '2026-01-01', '2026-01-01')",
                   (creator, f"op-{queue}", str(queue), json.dumps({"recipients": recipients, "media": []})))


async def _mass_case(creator: str, message_type: str, *, chat_copy: bool = False, buyer_listed: bool = True) -> None:
    msg_uuid = str(uuid.uuid4())
    alias = fanvue_ids.to_alias(creator, "mass", msg_uuid)
    await _message(creator, OTHER, alias, price=999)
    copy = _message_alias(creator, str(uuid.uuid4())) if chat_copy else alias
    await _message(creator, BUYER, copy, price=999)
    if chat_copy:
        async with get_session() as s:
            fan = fanvue_ids.lookup(creator, "fan", BUYER)
            row = await s.get(Message, (creator, fan, copy))
            row.body, row.raw_json = "broadcast offer", '{"isFromQueue":true}'
            s.add(MassRun(account_id=creator, queue_id=alias, sent_at=row.created_at, body=row.body,
                          audience_filter=json.dumps({"user_lists": [5]})))
        _record_mass(creator, alias, [str(fanvue_ids.lookup(creator, "fan", OTHER if not buyer_listed else BUYER))])
    with _captured():
        await _tick(creator, [_row("message", messageUuid=msg_uuid, messageType=message_type)])
    [t] = await _tx(creator)
    if not buyer_listed:
        assert t.message_id is None and (await _msg(creator, BUYER, copy)).is_paid is False, t.message_id
        return
    assert t.message_id == copy, (message_type, t.message_id, copy)
    assert (await _msg(creator, BUYER, copy)).is_paid is True, message_type
    assert (await _msg(creator, OTHER, alias)).is_paid is False, "the mass link paid another fan's copy"


async def case_a_broadcast_ppv_links_to_the_buyers_chat_copy():
    await _mass_case(MASS, "BROADCAST", chat_copy=True)


async def case_a_broadcast_ppv_never_links_a_matching_copy_for_a_fan_outside_the_recorded_recipients():
    await _mass_case(OUTSIDE, "BROADCAST", chat_copy=True, buyer_listed=False)


async def case_a_ghost_promotion_ppv_links_through_the_mass_alias():
    await _mass_case(GHOST, "GHOST_PROMOTION")


async def case_a_tip_links_to_fanvues_tip_message_with_no_paid_bit_and_no_new_bubble():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(TIP, msg_uuid)
    await _message(TIP, BUYER, alias, direction="in", price=0, tip=True)
    before = await _count(Message, TIP)
    with _captured() as (frames, _):
        await _tick(TIP, [_row("tip", messageUuid=msg_uuid, messageType="TIP")])
    [t] = await _tx(TIP)
    m = await _msg(TIP, BUYER, alias)
    assert (t.kind, t.message_id) == ("tip", alias), t.__dict__
    assert (m.is_paid, m.purchased_at) == (None, None), (m.is_paid, m.purchased_at)
    assert await _count(Message, TIP) == before, "a tip invented a bubble"
    assert "purchase_notified" not in _kinds(frames) and "vault_history_changed" not in _kinds(frames), frames


async def case_a_message_in_another_fans_chat_banks_unlinked_as_fan_mismatch():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(MISMATCH, msg_uuid)
    await _message(MISMATCH, OTHER, alias, price=999, media=[7101])
    with _captured() as (frames, _):
        res = await _tick(MISMATCH, [_row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT")])
    assert res["rows_inserted"] == 1, res
    [t] = await _tx(MISMATCH)
    assert t.message_id is None, t.message_id
    assert (await _msg(MISMATCH, OTHER, alias)).is_paid is False, "another fan's message was marked paid"
    assert fanvue_revenue.seen(MISMATCH) == {"link:fan_mismatch": 1}, fanvue_revenue.seen(MISMATCH)
    assert _kinds(frames) == ["transaction_recorded"], frames
    assert await _count(VaultSend, MISMATCH) == 0


async def case_a_second_order_for_one_fan_and_message_banks_unlinked_as_taken():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(TAKEN, msg_uuid)
    await _message(TAKEN, BUYER, alias, price=999)
    first, second, third = (_row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT") for _ in range(3))
    with _captured() as (frames, _):
        res = await _tick(TAKEN, [first, second])
        seen_one = fanvue_revenue.seen(TAKEN)
        later = await _tick(TAKEN, [first, second, third])
    assert (res["rows_inserted"], later["rows_inserted"]) == (2, 1), (res, later)
    assert seen_one == {"link:taken": 1}, seen_one
    assert fanvue_revenue.seen(TAKEN) == {"link:taken": 1}, fanvue_revenue.seen(TAKEN)
    links = {t.provider_transaction_id: t.message_id for t in await _tx(TAKEN)}
    assert links == {first["transactionOrderId"]: alias, second["transactionOrderId"]: None,
                     third["transactionOrderId"]: None}, links
    assert _kinds(frames).count("purchase_notified") == 1, frames


async def case_no_earnings_row_ever_allocates_a_message_or_mass_alias():
    unseen_msg, unseen_mass, junk, rowless = str(uuid.uuid4()), str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4())
    _message_alias(NOALIAS, rowless)
    kinds = (FanvueId.kind.in_(("message", "mass")),)
    before = await _count(FanvueId, NOALIAS, *kinds)
    with _captured() as (frames, _):
        res = await _tick(NOALIAS, [
            _row("message", messageUuid=unseen_msg, messageType="SINGLE_RECIPIENT"),
            _row("message", messageUuid=unseen_mass, messageType="BROADCAST"),
            _row("message", messageUuid=junk),
            _row("tip", messageUuid=str(uuid.uuid4()), messageType="TIP"),
            _row("message", messageUuid=rowless, messageType="SINGLE_RECIPIENT"),
            _row("subscription", messageUuid=str(uuid.uuid4()))], banking=("ppv_message", "tip", "tip_post", "subscription"))
    assert res["rows_inserted"] == 6, res
    assert [t.message_id for t in await _tx(NOALIAS)] == [None] * 6
    assert await _count(FanvueId, NOALIAS, *kinds) == before, "an earnings row minted a message alias"
    assert fanvue_ids.lookup(NOALIAS, "message", unseen_msg) is None
    assert fanvue_ids.lookup(NOALIAS, "mass", unseen_mass) is None
    assert fanvue_revenue.seen(NOALIAS) == {"link:no_message": 4}, fanvue_revenue.seen(NOALIAS)
    assert "purchase_notified" not in _kinds(frames), frames


async def case_a_cold_row_past_the_fresh_window_links_with_no_purchase_announcement():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(COLD, msg_uuid)
    await _message(COLD, BUYER, alias, price=999, media=[7201])
    real = purchase_notifications._ANNOUNCE_MAX_AGE_S
    purchase_notifications._ANNOUNCE_MAX_AGE_S = 60
    try:
        with _captured() as (frames, busts):
            await _tick(COLD, [_row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT")])
    finally:
        purchase_notifications._ANNOUNCE_MAX_AGE_S = real
    [t] = await _tx(COLD)
    assert t.message_id == alias and (await _msg(COLD, BUYER, alias)).is_paid is True
    assert "purchase_notified" not in _kinds(frames), frames
    assert _kinds(frames).count("vault_history_changed") == 1, frames
    assert COLD in busts, "a cold link left the money caches stale"


async def _tip_and_unlock(creator: str, pages: list[list[str]]) -> tuple[dict, list[dict]]:
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(creator, msg_uuid)
    await _message(creator, BUYER, alias, price=999, media=[7301])
    rows = {"tip": _row("tip", gross=500, messageUuid=msg_uuid, messageType="TIP"),
            "message": _row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT")}
    shown: list[dict] = []
    with _captured() as (frames, _):
        for page in pages:
            shown += [rows[k] for k in page]
            await _tick(creator, shown)
    links = {t.kind: t.message_id for t in await _tx(creator)}
    assert links == {"tip": None, "ppv_message": alias}, links
    assert (await _msg(creator, BUYER, alias)).is_paid is True, "the unlock lost its message to an earlier tip"
    assert _kinds(frames).count("purchase_notified") == 1, frames
    assert await _count(VaultSend, creator, VaultSend.was_purchased.is_(True)) == 1
    return fanvue_revenue.seen(creator), frames


async def case_an_unlock_takes_its_message_back_from_a_tip_that_claimed_it_first():
    seen, _ = await _tip_and_unlock(TIPFIRST, [["tip"], ["message"]])
    assert seen == {}, seen


async def case_a_tip_and_its_unlock_in_one_page_link_the_unlock():
    seen, _ = await _tip_and_unlock(ONEPAGE, [["tip", "message"]])
    assert seen == {}, seen


async def case_a_tip_after_the_unlock_on_one_message_banks_unlinked_as_taken():
    seen, _ = await _tip_and_unlock(PPVFIRST, [["message"], ["tip"]])
    assert seen == {"link:taken": 1}, seen


_harness.run()
