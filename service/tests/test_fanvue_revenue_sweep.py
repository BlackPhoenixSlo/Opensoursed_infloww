#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_sweep_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"s" * 32).decode().rstrip("=")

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

import events  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import fanvue_revenue_decide  # noqa: E402
import fanvue_revenue_sweep  # noqa: E402
import ownership  # noqa: E402
import purchase_notifications  # noqa: E402
import relay_cache  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message, Transaction, VaultSend  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
(LATE, FRESH, REVERSED, RESTAMP, POST, POSTREV, CAP, AGED, TIPREV, POSTCAP, HEADLAT, RELINK, BATCHREV, ISOLATE,
 POSTBUSY) = (_uuid(n, 0x83) for n in range(1, 16))
CREATORS = (LATE, FRESH, REVERSED, RESTAMP, POST, POSTREV, CAP, AGED, TIPREV, POSTCAP, HEADLAT, RELINK, BATCHREV,
            ISOLATE, POSTBUSY)
BUYER, OTHER = _uuid(0xF, 0x83), _uuid(0xE, 0x83)
for _n, _c in enumerate(CREATORS):
    FAKE.add_creator(_c, f"sweep_{_n}", f"sweep_{_n}", f"sweep_{_n}@example.invalid")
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
        CLOCK.next_window()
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




_EARNINGS = "/v1/insights/earnings"
_PAID = ("ppv_message", "tip", "tip_post", "ppv_post")


def _ppv(msg_uuid: str, **kw) -> dict:
    return _row("message", messageUuid=msg_uuid, messageType="SINGLE_RECIPIENT", **kw)


async def _owned(creator: str) -> list[tuple[int, int, int | None]]:
    fan = fanvue_ids.lookup(creator, "fan", BUYER)
    async with get_session() as s:
        return sorted((v.media_id, v.price_cents, v.message_id) for v in (await s.execute(
            select(VaultSend).where(VaultSend.account_id == creator, VaultSend.fan_id == fan,
                                    VaultSend.was_purchased.is_(True)))).scalars())


def _earnings_since(start: int) -> list[dict]:
    return [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]


async def _late_link(creator: str, rows: list[dict], msg_uuid: str, *, later: list[dict] | None = None,
                     media: list[int] | None = None) -> tuple[list[dict], list[dict], int]:
    with _captured():
        first = await _tick(creator, rows)
    assert first["rows_inserted"] >= 1, first
    assert fanvue_revenue.seen(creator) == {"link:no_message": 1}, fanvue_revenue.seen(creator)
    if later:
        with _captured():
            await _tick(creator, later)
    alias = _message_alias(creator, msg_uuid)
    await _message(creator, BUYER, alias, price=1500, media=media or [8301, 8302])
    start = len(FAKE.requests)
    with _captured() as (frames, busts):
        await _tick(creator, [])
    return frames, _earnings_since(start), alias


async def case_a_sale_whose_message_appears_30_d_later_links_next_tick_with_paid_bit_and_ownership():
    msg_uuid = str(uuid.uuid4())
    row = _ppv(msg_uuid, ago=timedelta(days=30))
    frames, earnings, alias = await _late_link(LATE, [row], msg_uuid)
    [t] = await _tx(LATE)
    m = await _msg(LATE, BUYER, alias)
    assert (t.message_id, t.status) == (alias, "cleared"), t.__dict__
    assert m.is_paid is True and m.purchased_at == t.occurred_at, (m.is_paid, m.purchased_at)
    assert m.price_cents == 1500, "the late link overwrote the Echo's offer price"
    assert await _owned(LATE) == [(8301, 999, alias), (8302, 999, alias)], await _owned(LATE)
    assert _kinds(frames).count("vault_history_changed") == 1, frames
    assert "purchase_notified" not in _kinds(frames), "a 30 d old sale was announced as a fresh purchase"
    assert all("transactionOrderIds" not in q for q in earnings), earnings
    with _captured() as (again, _):
        await _tick(LATE, [])
    assert _kinds(again) == [], again


async def case_a_fresh_broadcast_sale_links_to_the_chat_copy_and_announces_once():
    msg_uuid = str(uuid.uuid4())
    row = _row("message", messageUuid=msg_uuid, messageType="BROADCAST", ago=timedelta(minutes=1))
    fanvue_ids.to_alias(FRESH, "mass", msg_uuid)
    frames, _, alias = await _late_link(FRESH, [row], msg_uuid)
    [notified] = [f["purchase_notified"] for f in frames if "purchase_notified" in f]
    assert (notified["notif_id"], notified["message_id"]) == (row["transactionOrderId"], alias), notified
    with _captured() as (again, _):
        await _tick(FRESH, [row])
    assert "purchase_notified" not in _kinds(again), again


async def case_a_link_resolving_after_a_reversal_sets_the_message_only():
    msg_uuid = str(uuid.uuid4())
    row = _ppv(msg_uuid, ago=timedelta(days=2))
    refund = _row("refund", gross=-999, ago=timedelta(days=1), reversedTransactionOrderId=row["transactionOrderId"])
    frames, _, alias = await _late_link(REVERSED, [row], msg_uuid, later=[row, refund])
    [t] = await _tx(REVERSED)
    m = await _msg(REVERSED, BUYER, alias)
    assert (t.status, t.message_id) == ("refunded", alias), t.__dict__
    assert (m.is_paid, m.purchased_at) == (False, None), (m.is_paid, m.purchased_at)
    assert await _owned(REVERSED) == []
    assert "purchase_notified" not in _kinds(frames) and "vault_history_changed" not in _kinds(frames), frames


async def case_a_reversed_unlock_never_takes_its_message_from_a_linked_tip():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(TIPREV, msg_uuid)
    ppv = _ppv(msg_uuid, ago=timedelta(days=2))
    refund = _row("refund", gross=-999, ago=timedelta(days=1), reversedTransactionOrderId=ppv["transactionOrderId"])
    tip = _row("tip", gross=500, messageUuid=msg_uuid, messageType="TIP")
    with _captured():
        await _tick(TIPREV, [ppv, refund])
        await _message(TIPREV, BUYER, alias, price=999, media=[8401])
        await _tick(TIPREV, [tip])
        await _tick(TIPREV, [])
    links = {t.kind: (t.status, t.message_id) for t in await _tx(TIPREV)}
    assert links == {"ppv_message": ("refunded", None), "tip": ("cleared", alias)}, links


async def case_ownership_missing_after_the_commit_is_stamped_by_the_next_ticks_sweep():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(RESTAMP, msg_uuid)
    await _message(RESTAMP, BUYER, alias, price=1500, media=[8501, 8502])
    real = ownership.stamp_message_ownership

    async def crashed(*_a, **_k):
        raise RuntimeError("process died between the ledger commit and the stamp")

    ownership.stamp_message_ownership = crashed
    try:
        with _captured() as (frames, _):
            await _tick(RESTAMP, [_ppv(msg_uuid)])
    finally:
        ownership.stamp_message_ownership = real
    [t] = await _tx(RESTAMP)
    assert t.message_id == alias and await _owned(RESTAMP) == [], (t.message_id, await _owned(RESTAMP))
    assert _kinds(frames).count("purchase_notified") == 1, frames
    with _captured() as (frames, _):
        await _tick(RESTAMP, [])
    assert await _owned(RESTAMP) == [(8501, 999, alias), (8502, 999, alias)], await _owned(RESTAMP)
    assert _kinds(frames) == ["vault_history_changed"], frames
    calls: list[int] = []

    async def counted(*a, **k):
        calls.append(a[2])
        return await real(*a, **k)

    ownership.stamp_message_ownership = counted
    try:
        with _captured() as (frames, _):
            await _tick(RESTAMP, [])
    finally:
        ownership.stamp_message_ownership = real
    assert _kinds(frames) == [] and calls == [], "a fully owned sale was re-stamped every tick"


def _post(creator: str, media: int = 2) -> tuple[str, list[str]]:
    post_uuid = str(uuid.uuid4())
    FAKE.add_post(creator, post_uuid, _utc() - timedelta(days=3), text="paid post", published_at=_utc(),
                  price_cents=999, media=media)
    return post_uuid, FAKE.creators[creator].posts[-1]["mediaUuids"]


def _settle(creator: str) -> None:
    now = datetime.now(timezone.utc)
    w = fanvue_revenue._windows[creator] = fanvue_revenue_decide.Windows.first(now)
    w.backfill_end, w.walked_at = w.floor, now


def _post_reads(creator: str, post_uuid: str, start: int) -> int:
    return sum(r["path"] == f"/v1/creators/{creator}/posts/{post_uuid}" and r["method"] == "GET"
               for r in FAKE.requests[start:])


async def case_a_post_unlock_stamps_ownership_for_that_posts_media_through_the_shim():
    post_uuid, media = _post(POST)
    _settle(POST)
    start = len(FAKE.requests)
    with _captured() as (frames, _):
        res = await _tick(POST, [_row("post", postUuid=post_uuid)], banking=_PAID)
    assert res["rows_inserted"] == 1, res
    want = sorted((fanvue_ids.lookup(POST, "media", u), 999, None) for u in media)
    assert len(want) == 2 and await _owned(POST) == want, (await _owned(POST), want)
    assert _post_reads(POST, post_uuid, start) == 1
    assert fanvue_ids.lookup(POST, "post", post_uuid) is not None
    assert _kinds(frames).count("vault_history_changed") == 1, frames
    [t] = await _tx(POST)
    assert (t.kind, t.message_id) == ("ppv_post", None), t.__dict__
    start = len(FAKE.requests)
    with _captured() as (frames, _):
        await _tick(POST, [], banking=_PAID)
    assert _kinds(frames) == [] and _post_reads(POST, post_uuid, start) == 0, frames


async def case_a_post_unlock_reversed_before_the_sweep_stamps_nothing():
    post_uuid, _ = _post(POSTREV)
    sale = _row("post", postUuid=post_uuid, ago=timedelta(hours=3))
    refund = _row("refund", gross=-999, reversedTransactionOrderId=sale["transactionOrderId"])
    with _captured() as (frames, _):
        await _tick(POSTREV, [sale, refund], banking=_PAID)
    [t] = await _tx(POSTREV)
    assert t.status == "refunded" and await _owned(POSTREV) == [], (t.status, await _owned(POSTREV))
    assert "vault_history_changed" not in _kinds(frames), frames


async def case_post_reads_spend_only_the_ticks_leftover_budget_and_the_rest_stamp_next_tick():
    posts = [_post(POSTCAP, media=1)[0] for _ in range(7)]
    sales = [_row("post", postUuid=p, ago=timedelta(minutes=i + 1)) for i, p in enumerate(posts)]
    _settle(POSTCAP)
    start = len(FAKE.requests)
    with _captured():
        await _tick(POSTCAP, sales, banking=_PAID)
    assert len(FAKE.requests) - start == fanvue_revenue_decide.CALL_REQUESTS, FAKE.requests[start:]
    assert [_post_reads(POSTCAP, p, start) for p in posts] == [1] * 4 + [0] * 3
    assert len(await _owned(POSTCAP)) == 4, await _owned(POSTCAP)
    mid = len(FAKE.requests)
    with _captured():
        await _tick(POSTCAP, [], banking=_PAID)
    assert len(FAKE.requests) - mid == 1 + 3, FAKE.requests[mid:]
    assert [_post_reads(POSTCAP, p, start) for p in posts] == [1] * 7
    assert len(await _owned(POSTCAP)) == 7, await _owned(POSTCAP)


async def _seed_unlinked(creator: str, rows: list[dict]) -> None:
    fan = fanvue_ids.to_alias(creator, "fan", BUYER)
    async with get_session() as s:
        if await s.get(Fan, (creator, fan)) is None:
            s.add(Fan(account_id=creator, fan_id=fan))
        for r in rows:
            s.add(Transaction(account_id=creator, fan_id=fan, kind="ppv_message", message_id=None, amount_cents=999,
                              net_cents=799, currency="USD", occurred_at=fanvue_revenue._when(r["date"]),
                              raw_json=json.dumps({"earning": r}), provider_transaction_id=r["transactionOrderId"],
                              status="cleared", source="ledger"))


async def _linked(creator: str) -> set[str]:
    return {t.provider_transaction_id for t in await _tx(creator) if t.message_id is not None}


async def case_the_sweep_links_at_most_200_rows_per_tick_newest_first_and_reaches_older_ones_next():
    uuids = [str(uuid.uuid4()) for _ in range(205)]
    rows = [_ppv(u, ago=timedelta(hours=i + 1)) for i, u in enumerate(uuids)]
    await _seed_unlinked(CAP, rows)
    for u in uuids:
        await _message(CAP, BUYER, _message_alias(CAP, u), price=999)
    with _captured():
        await _tick(CAP, [])
    order = [r["transactionOrderId"] for r in rows]
    assert await _linked(CAP) == set(order[:200]), len(await _linked(CAP))
    with _captured():
        await _tick(CAP, [])
    assert await _linked(CAP) == set(order), len(await _linked(CAP))


async def case_unlinkable_newer_rows_never_starve_an_older_one_and_90_d_is_the_floor():
    stuck = [_ppv(str(uuid.uuid4()), ago=timedelta(minutes=i + 1)) for i in range(200)]
    older_uuid, aged_uuid = str(uuid.uuid4()), str(uuid.uuid4())
    older, aged = _ppv(older_uuid, ago=timedelta(days=60)), _ppv(aged_uuid, ago=timedelta(days=91))
    await _seed_unlinked(AGED, [*stuck, older, aged])
    for u in (older_uuid, aged_uuid):
        await _message(AGED, BUYER, _message_alias(AGED, u), price=999)
    with _captured():
        await _tick(AGED, [])
        assert await _linked(AGED) == set()
        await _tick(AGED, [])
        assert await _linked(AGED) == {older["transactionOrderId"]}
        await _tick(AGED, [])
        await _tick(AGED, [])
    assert await _linked(AGED) == {older["transactionOrderId"]}, "a 91 d old sale was linked past the floor"


async def case_a_tick_whose_walk_spent_the_budget_reads_no_post_but_still_passes_cached_ones():
    cached_uuid, _ = _post(POSTBUSY)
    _settle(POSTBUSY)
    with _captured():
        await _tick(POSTBUSY, [_row("post", postUuid=cached_uuid, ago=timedelta(minutes=1))], banking=_PAID)
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(POSTBUSY, msg_uuid)
    await _message(POSTBUSY, BUYER, alias, price=999, media=[8901])
    await _seed_unlinked(POSTBUSY, [_ppv(msg_uuid, ago=timedelta(minutes=10))])
    async with get_session() as s:
        [t] = (await s.execute(select(Transaction).where(Transaction.account_id == POSTBUSY,
                                                         Transaction.kind == "ppv_message"))).scalars().all()
        t.message_id = alias
    new_uuid, _ = _post(POSTBUSY)
    fanvue_revenue._windows.pop(POSTBUSY)
    start = len(FAKE.requests)
    with _captured():
        await _tick(POSTBUSY, [_row("post", postUuid=new_uuid, ago=timedelta(hours=1))], banking=_PAID)
    assert len(FAKE.requests) - start == fanvue_revenue_decide.CALL_REQUESTS, FAKE.requests[start:]
    assert _post_reads(POSTBUSY, new_uuid, start) == 0 and _post_reads(POSTBUSY, cached_uuid, start) == 0
    assert (8901, 999, alias) in await _owned(POSTBUSY), await _owned(POSTBUSY)


async def case_a_fresh_sale_links_next_tick_while_the_cursor_is_deep_in_a_long_backlog():
    stuck = [_ppv(str(uuid.uuid4()), ago=timedelta(hours=i + 1)) for i in range(250)]
    await _seed_unlinked(HEADLAT, stuck)
    with _captured():
        await _tick(HEADLAT, [])
    assert fanvue_revenue_sweep._after[(HEADLAT, "link")] is not None
    fresh_uuid = str(uuid.uuid4())
    fresh = _ppv(fresh_uuid, ago=timedelta(minutes=1))
    await _seed_unlinked(HEADLAT, [fresh])
    await _message(HEADLAT, BUYER, _message_alias(HEADLAT, fresh_uuid), price=999)
    with _captured():
        await _tick(HEADLAT, [])
    assert await _linked(HEADLAT) == {fresh["transactionOrderId"]}


async def case_a_later_paid_sale_takes_the_message_from_a_reversed_holder():
    msg_uuid = str(uuid.uuid4())
    first = _ppv(msg_uuid, ago=timedelta(days=2))
    refund = _row("refund", gross=-999, ago=timedelta(days=1), reversedTransactionOrderId=first["transactionOrderId"])
    _, _, alias = await _late_link(RELINK, [first], msg_uuid, later=[first, refund], media=[8601])
    again = _ppv(msg_uuid, ago=timedelta(minutes=5))
    with _captured() as (frames, _):
        await _tick(RELINK, [again])
        await _tick(RELINK, [])
    links = {t.provider_transaction_id: (t.status, t.message_id) for t in await _tx(RELINK)}
    assert links == {first["transactionOrderId"]: ("refunded", None),
                     again["transactionOrderId"]: ("cleared", alias)}, links
    assert (await _msg(RELINK, BUYER, alias)).is_paid is True
    assert await _owned(RELINK) == [(8601, 999, alias)], await _owned(RELINK)
    assert _kinds(frames).count("purchase_notified") == 1, frames


async def case_a_sale_and_its_refund_in_one_batch_link_the_message_only():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(BATCHREV, msg_uuid)
    await _message(BATCHREV, BUYER, alias, price=999, media=[8701])
    sale = _ppv(msg_uuid, ago=timedelta(minutes=30))
    refund = _row("refund", gross=-999, ago=timedelta(minutes=5), reversedTransactionOrderId=sale["transactionOrderId"])
    with _captured() as (frames, _):
        await _tick(BATCHREV, [sale, refund])
        await _tick(BATCHREV, [])
    [t] = await _tx(BATCHREV)
    assert (t.status, t.message_id) == ("refunded", alias), t.__dict__
    assert (await _msg(BATCHREV, BUYER, alias)).is_paid is False and await _owned(BATCHREV) == []
    assert "purchase_notified" not in _kinds(frames) and "vault_history_changed" not in _kinds(frames), frames


async def case_a_failing_link_lane_still_lets_the_stamp_lane_run():
    msg_uuid = str(uuid.uuid4())
    alias = _message_alias(ISOLATE, msg_uuid)
    await _message(ISOLATE, BUYER, alias, price=999, media=[8801])
    row = _ppv(msg_uuid)
    await _seed_unlinked(ISOLATE, [row])
    async with get_session() as s:
        [t] = (await s.execute(select(Transaction).where(Transaction.account_id == ISOLATE))).scalars().all()
        t.message_id = alias
    real = fanvue_revenue_sweep._link

    async def broken(*_a, **_k):
        raise RuntimeError("link lane down")

    fanvue_revenue_sweep._link = broken
    try:
        with _captured():
            await _tick(ISOLATE, [])
    finally:
        fanvue_revenue_sweep._link = real
    assert await _owned(ISOLATE) == [(8801, 999, alias)], await _owned(ISOLATE)


_harness.run()
