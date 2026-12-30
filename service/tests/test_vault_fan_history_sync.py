#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

_harness.bootstrap()

import asyncio  # noqa: E402
import threading  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import insert, select, update  # noqa: E402

import accounts as account_registry  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, FanMediaSync, Message, Transaction, User, UserAccount, VaultSend  # noqa: E402

_harness.make_client()
import server  # noqa: E402

ACC, OTHER = "1000001", "2000002"
_ACCOUNTS = (ACC, OTHER)
account_registry.get_account = lambda aid: {"id": aid} if aid in _ACCOUNTS else None
account_registry.list_accounts = lambda: [{"id": a, "has_session": True} for a in _ACCOUNTS]
account_registry.is_account = lambda aid: aid in _ACCOUNTS


async def _setup() -> None:
    async with get_session() as s:
        a = User(id=uuid.uuid4().hex, username="owner_sync", password="pw")
        b = User(id=uuid.uuid4().hex, username="owner_other", password="pw")
        s.add_all([a, b, *(Account(id=x, nickname=x) for x in _ACCOUNTS)])
        await s.flush()
        s.add_all([UserAccount(user_id=a.id, account_id=ACC), UserAccount(user_id=b.id, account_id=OTHER)])
        await s.commit()


asyncio.run(_setup())


def _login(username: str = "owner_sync") -> TestClient:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": username, "password": "pw"})
    assert r.status_code == 200, r.text
    return c


def _q(stmt):
    async def go():
        async with get_session() as s:
            return (await s.execute(stmt)).all()
    return asyncio.run(go())


def _exec(stmt) -> None:
    async def go():
        async with get_session() as s:
            await s.execute(stmt)
            await s.commit()
    asyncio.run(go())


def _rows(fan: int) -> dict[tuple[int, int], tuple]:
    return {(m, msg): (bought, price, sent_at) for m, msg, bought, price, sent_at in _q(
        select(VaultSend.media_id, VaultSend.message_id, VaultSend.was_purchased, VaultSend.price_cents,
               VaultSend.sent_at).where(VaultSend.account_id == ACC, VaultSend.fan_id == fan))}


def _sync_row(fan: int):
    rows = _q(select(FanMediaSync.synced_at, FanMediaSync.last_attempt_at, FanMediaSync.pages,
                     FanMediaSync.complete).where(FanMediaSync.account_id == ACC, FanMediaSync.fan_id == fan))
    return rows[0] if rows else None


def _msg(mid: int, media: list[int], *, price: float = 0, opened: bool = False, sender: int | None = int(ACC),
         created: str = "2026-03-04T05:06:07+00:00") -> dict:
    m = {"id": mid, "price": price, "isOpened": opened, "createdAt": created, "media": [{"id": x} for x in media]}
    if sender is not None:
        m["fromUser"] = {"id": sender}
    return m


class _Gallery:

    user_id = ACC

    def __init__(self, pages: list[dict] | None = None, error: Exception | None = None, gate=None):
        self.pages = pages or [{"list": [], "hasMore": False}]
        self.error = error
        self.gate = gate
        self.calls: list[dict] = []

    def chat_media(self, chat_id, **kw):
        self.calls.append({"chat_id": chat_id, **kw})
        if self.gate is not None:
            self.gate.wait(10)
        if self.error is not None:
            raise self.error
        return self.pages[min(len(self.calls) - 1, len(self.pages) - 1)]


class _Using:
    def __init__(self, fake):
        self.fake = fake

    def __enter__(self):
        self.orig = server._load_client
        server._load_client = lambda _aid: self.fake
        return self.fake

    def __exit__(self, *_exc):
        server._load_client = self.orig


def _sync(c: TestClient, fan: int, **extra):
    return c.post("/admin/vault/fan-history/sync", json={"account_id": ACC, "fan_id": fan, **extra})


def case_backfill_flips_bought_never_back() -> None:
    c = _login()
    fan = 501
    r = c.post("/admin/vault/sends", json={
        "account_id": ACC, "fan_id": fan, "media_ids": [301], "message_id": 10, "price_cents": 500})
    assert r.status_code == 200, r.text
    assert _rows(fan)[(301, 10)][0] is None

    def bf(bought):
        return c.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
            {"message_id": 10, "media_ids": [301], "price_cents": 500, "was_purchased": bought}]}).json()

    body = bf(True)
    assert (body["inserted"], body["updated"]) == (0, 1), body
    assert body["history"]["by_media"]["301"]["was_purchased"] is True, body
    assert _rows(fan)[(301, 10)][0] is True
    body = bf(False)
    assert (body["inserted"], body["updated"], "history" in body) == (0, 0, False), body
    assert _rows(fan)[(301, 10)][0] is True, "a bought row flipped back"
    body = bf(True)
    assert (body["inserted"], body["updated"], body["skipped"], "history" in body) == (0, 0, 1, False), body


def case_backfill_stores_of_created_at() -> None:
    c = _login()
    fan = 502
    r = c.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": fan, "items": [
        {"message_id": 11, "media_ids": [302], "price_cents": 0, "sent_at": "2026-01-02T03:04:05Z"},
        {"message_id": 12, "media_ids": [303], "price_cents": 0, "sent_at": "garbage"}]})
    assert r.status_code == 200 and r.json()["inserted"] == 2, r.text
    rows = _rows(fan)
    assert rows[(302, 11)][2] == datetime(2026, 1, 2, 3, 4, 5), rows
    assert abs(rows[(303, 12)][2] - datetime.utcnow()) < timedelta(minutes=5), rows


def case_sync_walk_inserts_and_flips() -> None:
    c = _login()
    fan = 503
    c.post("/admin/vault/sends", json={
        "account_id": ACC, "fan_id": fan, "media_ids": [401], "message_id": 20, "price_cents": 900})
    fake = _Gallery([
        {"list": [
            _msg(20, [401], price=9, opened=True),
            _msg(21, [402], sender=fan),
            _msg(22, [403], opened=True, sender=None),
        ], "hasMore": True, "nextLastId": "22"},
        {"list": [_msg(23, [404, 405], price=12, created="2025-12-01T00:00:00Z")], "hasMore": False},
    ])
    with _Using(fake):
        r = _sync(c, fan)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {k: body[k] for k in ("synced", "cached", "inserted", "updated", "pages", "complete")} == {
        "synced": True, "cached": False, "inserted": 3, "updated": 1, "pages": 2, "complete": True}, body
    assert [(k["chat_id"], k["last_id"], k["from_user"], k["skip_users"], k["limit"]) for k in fake.calls] == [
        (fan, None, ACC, "all", 50), (fan, "22", ACC, "all", 50)], fake.calls
    rows = _rows(fan)
    assert set(rows) == {(401, 20), (403, 22), (404, 23), (405, 23)}, rows
    assert rows[(401, 20)][0] is True
    assert rows[(403, 22)][:2] == (None, 0)
    assert rows[(404, 23)][:3] == (False, 1200, datetime(2025, 12, 1)), rows[(404, 23)]
    hist = body["history"]["by_media"]
    assert hist["401"]["was_purchased"] is True and "402" not in hist and hist["404"]["was_purchased"] is False, hist
    synced_at, attempt, pages, complete = _sync_row(fan)
    assert synced_at is not None and attempt == synced_at and (pages, complete) == (2, True)


def case_sync_cache_hit_makes_no_of_call() -> None:
    c = _login()
    fan = 504
    with _Using(_Gallery([{"list": [_msg(30, [501])], "hasMore": False}])):
        assert _sync(c, fan).json()["synced"] is True
    fake = _Gallery([{"list": [_msg(31, [502])], "hasMore": False}])
    with _Using(fake):
        body = _sync(c, fan).json()
    assert fake.calls == [] and (body["synced"], body["cached"]) == (False, True), body
    assert set(body["history"]["by_media"]) == {"501"}, body
    _exec(update(FanMediaSync).where(FanMediaSync.account_id == ACC, FanMediaSync.fan_id == fan).values(
        synced_at=datetime.utcnow() - timedelta(days=8), last_attempt_at=datetime.utcnow() - timedelta(days=8)))
    with _Using(fake):
        assert _sync(c, fan).json()["synced"] is True
    assert len(fake.calls) == 1


def case_sync_failure_cools_down_an_hour() -> None:
    c = _login()
    fan = 505
    c.post("/admin/vault/sends", json={"account_id": ACC, "fan_id": fan, "media_ids": [601], "message_id": 40})
    bad = _Gallery(error=RuntimeError("OF said no"))
    with _Using(bad):
        r = _sync(c, fan)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["synced"], body["cached"], set(body["history"]["by_media"])) == (False, False, {"601"}), body
    synced_at, attempt, pages, _ = _sync_row(fan)
    assert synced_at is None and attempt is not None and pages == 0
    good = _Gallery([{"list": [_msg(41, [602])], "hasMore": False}])
    with _Using(good):
        assert _sync(c, fan).json()["cached"] is True
    assert good.calls == [], good.calls
    _exec(update(FanMediaSync).where(FanMediaSync.account_id == ACC, FanMediaSync.fan_id == fan).values(
        last_attempt_at=datetime.utcnow() - timedelta(minutes=61)))
    with _Using(good):
        body = _sync(c, fan).json()
    assert len(good.calls) == 1 and body["synced"] is True and "602" in body["history"]["by_media"], body


def case_sync_page_cap() -> None:
    c = _login()
    fan = 506
    fake = _Gallery([{"list": [_msg(50 + i, [701])], "hasMore": True, "nextLastId": 50 + i}
                     for i in range(10)])
    with _Using(fake):
        body = _sync(c, fan).json()
    assert len(fake.calls) == 10 and (body["pages"], body["complete"]) == (10, False), (len(fake.calls), body)
    assert _sync_row(fan)[2:] == (10, False)


def case_sync_concurrent_opens_walk_once() -> None:
    fan = 507
    gate = threading.Event()
    fake = _Gallery([{"list": [_msg(60, [801])], "hasMore": False}], gate=gate)
    out: list = []
    with TestClient(server.app) as c, _Using(fake):
        assert c.post("/auth/login", json={"username": "owner_sync", "password": "pw"}).status_code == 200
        ts = [threading.Thread(target=lambda: out.append(_sync(c, fan).json())) for _ in range(2)]
        for t in ts:
            t.start()
        for _ in range(100):
            if fake.calls:
                break
            threading.Event().wait(0.05)
        threading.Event().wait(0.2)
        gate.set()
        for t in ts:
            t.join(15)
    assert len(fake.calls) == 1, fake.calls
    assert sorted((b["synced"], b["cached"]) for b in out) == [(False, True), (True, False)], out
    assert all("801" in b["history"]["by_media"] for b in out), out


def case_sync_foreign_account_is_refused() -> None:
    c = _login("owner_other")
    fake = _Gallery()
    with _Using(fake):
        r = _sync(c, 508)
    assert r.status_code == 403 and fake.calls == [], (r.status_code, r.text, fake.calls)


async def case_overlapping_backfills_insert_once() -> None:
    from vault_sends_api import _VaultBackfillItem, _upsert_sends

    fan = 509
    items = [_VaultBackfillItem(message_id=70, media_ids=[901], price_cents=800, was_purchased=True)]
    results = await asyncio.gather(*(_upsert_sends(ACC, fan, items) for _ in range(2)))
    assert sum(result[0] for result in results) == 1, results
    async with get_session() as s:
        rows = (await s.scalars(select(VaultSend).where(VaultSend.account_id == ACC, VaultSend.fan_id == fan))).all()
        assert len(rows) == 1 and rows[0].was_purchased is True


def case_gallery_pages_use_walk_pacer() -> None:
    import time
    from unittest.mock import patch

    import of_pacing

    class PacedGallery(_Gallery):
        def chat_media(self, chat_id, **kw):
            def read():
                calls_at.append(time.monotonic())
                return super(PacedGallery, self).chat_media(chat_id, **kw)

            return of_pacing.paced(ACC, read)

    calls_at = []
    fake = PacedGallery([{"list": [], "hasMore": True, "nextLastId": 7},
                         {"list": [], "hasMore": False}])
    gap = 0.2
    try:
        with _Using(fake), patch.object(of_pacing, "PAGE_GAP_S", gap), patch.object(of_pacing, "JITTER_S", 0):
            body = _sync(_login(), 516).json()
        assert body["synced"] and body["pages"] == 2, body
        assert calls_at[1] - calls_at[0] >= gap - 0.01, calls_at
    finally:
        of_pacing._next_at.pop(ACC, None)


def case_gallery_429_walk_paces_retries_once_and_cools_down() -> None:
    import time
    from unittest.mock import patch

    from fastapi import HTTPException
    import of_pacing

    class PacedGallery(_Gallery):
        def chat_media(self, chat_id, **kw):
            def read():
                calls_at.append(time.monotonic())
                return super(PacedGallery, self).chat_media(chat_id, **kw)

            return of_pacing.paced(ACC, read)

    c = _login()
    calls_at: list[float] = []
    fake = PacedGallery(error=HTTPException(502, {"upstream_status": 429, "upstream_body": "Please allow 0 seconds"}))
    gap = 0.2
    try:
        with _Using(fake), patch.object(of_pacing, "PAGE_GAP_S", gap), patch.object(of_pacing, "JITTER_S", 0):
            for fan in (510, 511):
                body = _sync(c, fan).json()
                assert (body["synced"], body["cached"], body["history"]) == (False, False, {"by_media": {}, "currency": "USD"}), body
                synced_at, attempt, _, _ = _sync_row(fan)
                assert synced_at is None and attempt is not None
            assert len(calls_at) == 4, calls_at
            assert all(b - a >= gap - 0.01 for a, b in zip(calls_at, calls_at[1:])), calls_at
            for fan in (510, 511):
                assert _sync(c, fan).json()["cached"] is True
            assert len(calls_at) == 4, calls_at
    finally:
        of_pacing._next_at.pop(ACC, None)
        of_pacing._gates.pop(ACC, None)


def case_sync_uses_signed_creator_id() -> None:
    c = _login()
    fake = _Gallery([{"list": [_msg(70, [902], sender=321), _msg(71, [903])], "hasMore": False}])
    fake.user_id = "321"
    with _Using(fake):
        body = _sync(c, 512).json()
    assert str(fake.calls[0]["from_user"]) == "321"
    assert set(body["history"]["by_media"]) == {"902"}


def case_sync_without_of_identity_returns_local_history() -> None:
    c = _login()
    fake = _Gallery()
    fake.user_id = "fansly-id"
    with _Using(fake):
        assert _sync(c, 513).json() == {"history": {"by_media": {}, "currency": "USD"}, "synced": False, "cached": False}
    assert fake.calls == [] and _sync_row(513) is None


def case_sync_invalid_cursor_never_stamps_success() -> None:
    c = _login()
    for fan, pages in (
        (514, [{"list": [_msg(70, [902])], "hasMore": True}]),
        (515, [{"list": [], "hasMore": True, "nextLastId": 7},
               {"list": [], "hasMore": True, "nextLastId": "7"}]),
    ):
        fake = _Gallery(pages)
        with _Using(fake):
            body = _sync(c, fan).json()
        assert body["synced"] is False and body["history"] == {"by_media": {}, "currency": "USD"}, body
        assert _sync_row(fan)[0] is None
        assert len(fake.calls) == len(pages)


def case_backfill_duplicate_bought_copy_wins() -> None:
    c = _login()
    item = {"message_id": 80, "media_ids": [904], "price_cents": 800}
    body = c.post("/admin/vault/sends/backfill", json={"account_id": ACC, "fan_id": 516, "items": [
        {**item, "was_purchased": False}, {**item, "was_purchased": True},
    ]}).json()
    assert body["inserted"] == 1
    assert body["history"]["by_media"]["904"]["was_purchased"] is True
    assert _rows(516)[(904, 80)][0] is True


def case_history_deduplicates_message_sends_and_payments() -> None:
    fan = 517
    send = {"account_id": ACC, "fan_id": fan, "media_id": 905, "message_id": 81, "price_cents": 800}
    _exec(insert(VaultSend).values([send, send, {**send, "media_id": 906},
                                   *[{**send, "media_id": 907, "message_id": None}] * 2]))
    _exec(insert(Transaction).values(account_id=ACC, fan_id=fan, message_id=81, kind="ppv",
                                     amount_cents=800, occurred_at=datetime(2026, 3, 4)))

    response = _login().get("/admin/vault/fan-history", params={"account_id": ACC, "fan_id": fan})
    assert response.status_code == 200, response.text
    history = response.json()["by_media"]
    for media in ("905", "906"):
        entry = history[media]
        assert (entry["total_paid_cents"], entry["send_count"], entry["was_purchased"]) == (800, 1, True)
        assert entry["last_message_id"] == "81"
    assert history["907"]["send_count"] == 2


def _history(c: TestClient, fan: int) -> dict:
    r = c.get("/admin/vault/fan-history", params={"account_id": ACC, "fan_id": fan})
    assert r.status_code == 200, r.text
    return r.json()["by_media"]


def case_history_carries_newest_send_message_id() -> None:
    fan = 530
    tie = datetime(2026, 3, 1)
    big = 2 ** 60 + 1
    _exec(insert(VaultSend).values([
        {"account_id": ACC, "fan_id": fan, "media_id": media, "message_id": mid, "sent_at": at}
        for media, mid, at in [
            (910, 90, datetime(2026, 1, 1)), (910, 91, datetime(2026, 2, 1)),
            (911, None, datetime(2026, 2, 1)),
            (912, 93, tie), (912, 92, tie),
            (913, 94, tie), (913, 95, tie),
            (914, big, datetime(2026, 2, 1)),
        ]
    ]))
    history = _history(_login(), fan)
    got = {media: history[media]["last_message_id"] for media in ("910", "911", "912", "913", "914")}
    assert got == {"910": "91", "911": None, "912": "93", "913": "95", "914": str(big)}, got


def case_history_offers_no_message_id_for_a_mass_placeholder_or_ledger_row() -> None:
    fan = 539
    _exec(insert(VaultSend).values([
        {"account_id": ACC, "fan_id": fan, "media_id": media, "message_id": mid, "sent_at": at}
        for media, mid, at in [
            (915, 96, datetime(2026, 1, 1)), (915, 5_000_000_000_000_007, datetime(2026, 2, 1)),
            (916, 6_000_000_000_000_001, datetime(2026, 2, 1)),
            (917, 2 ** 53, datetime(2026, 2, 1)),
        ]
    ]))
    history = _history(_login(), fan)
    got = {media: history[media]["last_message_id"] for media in ("915", "916", "917")}
    assert got == {"915": None, "916": None, "917": str(2 ** 53)}, got


def case_unsend_drops_the_dead_message_id_from_history() -> None:
    fan = 531
    rows = [
        (fan, 912, 92, datetime(2026, 1, 1), None),
        (fan, 912, 93, datetime(2026, 2, 1), False),
        (fan, 913, 94, datetime(2026, 2, 1), None),
        (fan + 1, 912, 93, datetime(2026, 2, 1), None),
    ]
    _exec(insert(VaultSend).values([
        {"account_id": ACC, "fan_id": f, "media_id": media, "message_id": mid, "sent_at": at, "was_purchased": bought}
        for f, media, mid, at, bought in rows
    ]))
    _exec(insert(Message).values([
        {"account_id": ACC, "fan_id": f, "message_id": mid, "direction": "out", "media_ids": f"[{media}]", "media_count": 1,
         "created_at": at}
        for f, media, mid, at, _bought in rows
    ]))
    c = _login()
    assert _history(c, fan)["912"]["last_message_id"] == "93"
    replies: list[dict] = []

    class _Fake:
        def unsend_message(self, *_a, **_k):
            return replies.pop(0)

    original = server._get_client
    server._get_client = lambda *_a, **_k: _Fake()
    try:
        def unsend(mid: int):
            r = c.request("DELETE", f"/api/of/v2/messages/{mid}", headers={"X-Account-Id": ACC},
                          json={"withUserId": fan})
            assert r.status_code == 200, r.text

        replies.append({"success": False})
        unsend(93)
        assert _history(c, fan)["912"]["last_message_id"] == "93", "an unconfirmed unsend dropped the send"
        replies.append({"success": True})
        unsend(93)
    finally:
        server._get_client = original
    history = _history(c, fan)
    assert (history["912"]["last_message_id"], history["912"]["send_count"]) == ("92", 1), history
    assert history["913"]["last_message_id"] == "94", history
    assert _history(c, fan + 1)["912"]["last_message_id"] == "93", "another fan's send was dropped"
    sends = {(f, mid) for f, _m, mid, _a, _b in rows}
    kept = {(int(r[0]), int(r[1])) for r in _q(select(VaultSend.fan_id, VaultSend.message_id).where(
        VaultSend.account_id == ACC, VaultSend.fan_id.in_((fan, fan + 1))))}
    assert kept == sends, "vault_sends rows must survive an unsend"


def case_unsent_bought_send_keeps_its_purchase_in_history() -> None:
    fan = 533
    rows = [
        (915, 95, datetime(2026, 1, 1), 300, False),
        (915, 96, datetime(2026, 2, 1), 800, True),
        (916, 98, datetime(2026, 2, 1), 500, True),
        (917, 99, datetime(2026, 2, 1), 400, True),
    ]
    _exec(insert(VaultSend).values([
        {"account_id": ACC, "fan_id": fan, "media_id": media, "message_id": mid, "sent_at": at, "price_cents": price}
        for media, mid, at, price, _gone in rows
    ]))
    _exec(insert(Message).values([
        {"account_id": ACC, "fan_id": fan, "message_id": mid, "direction": "out", "media_ids": f"[{media}]",
         "media_count": 1, "created_at": at, "is_unsent": gone}
        for media, mid, at, _price, gone in rows
    ]))
    _exec(insert(Transaction).values([
        {"account_id": ACC, "fan_id": fan, "message_id": mid, "kind": "ppv", "amount_cents": amt,
         "occurred_at": datetime(2026, 2, 2)}
        for mid, amt in ((96, 800), (98, 500))
    ]))
    history = _history(_login(), fan)
    pick = ("was_purchased", "total_paid_cents", "last_purchase_at", "send_count", "last_message_id", "last_sent_at",
            "last_price_cents")
    got = {media: tuple(history[media][k] for k in pick) for media in ("915", "916")}
    assert got == {
        "915": (True, 800, "2026-02-02T00:00:00", 1, "95", "2026-01-01T00:00:00", 300),
        "916": (True, 500, "2026-02-02T00:00:00", 0, None, None, 0),
    }, got
    assert "917" not in history, history


def case_chat_media_cached_passively_ingests_and_skips_sync() -> None:
    import relay_cache

    c = _login()
    fan = 518
    fake = _Gallery([
        {"list": [_msg(91, [951], price=15, opened=True)], "hasMore": False},
        {"list": [_msg(92, [952], price=20, opened=False)], "hasMore": False},
    ])
    url = f"/api/of/v2/chats/{fan}/media?limit=50&skip_users=all&from_user={ACC}"
    with _Using(fake):
        r1 = c.get(url, headers={"X-Account-Id": ACC})
        r2 = c.get(url, headers={"X-Account-Id": ACC})
        assert r1.status_code == 200 and r2.status_code == 200 and r1.json() == r2.json()
        assert len(fake.calls) == 1, fake.calls
        assert (951, 91) in _rows(fan) and _rows(fan)[(951, 91)][0] is True
        assert _sync_row(fan)[2:] == (1, True)
        body = _sync(c, fan).json()
        assert (body["synced"], body["cached"]) == (False, True) and len(fake.calls) == 1, (body, fake.calls)
        relay_cache.invalidate_money_feeds(ACC)
        r3 = c.get(url, headers={"X-Account-Id": ACC})
        assert r3.status_code == 200 and len(fake.calls) == 2, fake.calls


def case_chat_media_multi_page_sync_never_reuses_cached_pages() -> None:
    c = _login()
    fan = 519
    first = {"list": [_msg(93, [961], price=10, opened=False)], "hasMore": True, "nextLastId": "93"}
    fake = _Gallery([first, first, {"list": [_msg(94, [962], price=12, opened=True)], "hasMore": False}])
    url = f"/api/of/v2/chats/{fan}/media?limit=50&skip_users=all&from_user={ACC}"
    with _Using(fake):
        r1 = c.get(url, headers={"X-Account-Id": ACC})
        assert r1.status_code == 200 and len(fake.calls) == 1
        assert (961, 93) in _rows(fan) and _sync_row(fan) is None
        body = _sync(c, fan).json()
        assert (body["synced"], body["pages"], body["complete"]) == (True, 2, True), body
        assert len(fake.calls) == 3 and fake.calls[1]["last_id"] is None and fake.calls[2]["last_id"] == "93", fake.calls
        assert set(_rows(fan)) == {(961, 93), (962, 94)}



def case_route_ingest_eligibility() -> None:
    import vault_sends_api

    seen: list[tuple] = []
    orig = vault_sends_api.ingest_chat_media_page

    async def spy(aid, fan, creator, payload, *, first_page):
        seen.append((creator, first_page))

    base = {"from_user": int(ACC), "purchased": None, "opened": None, "offset": 0, "last_id": None}
    table = [
        ({}, [(ACC, True)]),
        ({"last_id": "9"}, [(ACC, False)]),
        ({"purchased": 1}, []),
        ({"opened": 1}, []),
        ({"offset": 20}, []),
        ({"from_user": None}, []),
        ({"from_user": 77}, []),
    ]
    vault_sends_api.ingest_chat_media_page = spy
    try:
        for over, want in table:
            seen.clear()
            asyncio.run(vault_sends_api.ingest_route_page(ACC, 1, {"list": []}, lambda: _Gallery(), **{**base, **over}))
            assert seen == want, (over, seen)
    finally:
        vault_sends_api.ingest_chat_media_page = orig


def case_passive_ingest_marks_complete_only_on_a_lone_first_page() -> None:
    import vault_sends_api

    for fan, payload, first, want in [
        (520, {"list": [_msg(95, [970])], "hasMore": False}, True, (1, True)),
        (521, {"list": [_msg(96, [971])], "hasMore": True}, True, None),
        (522, {"list": [_msg(97, [972])], "hasMore": False}, False, None),
    ]:
        asyncio.run(vault_sends_api.ingest_chat_media_page(ACC, fan, ACC, payload, first_page=first))
        row = _sync_row(fan)
        assert (row[2:] if row else None) == want, (fan, row)
        assert len(_rows(fan)) == 1, _rows(fan)


def case_passive_ingest_does_not_wait_on_a_running_walk() -> None:
    import vault_sends_api

    fan = 523

    async def go():
        async with vault_sends_api._sync_lock(ACC, fan):
            await asyncio.wait_for(vault_sends_api.ingest_chat_media_page(
                ACC, fan, ACC, {"list": [_msg(98, [973])], "hasMore": False}, first_page=True), 2)
    asyncio.run(go())
    assert _sync_row(fan) is None and (973, 98) in _rows(fan)


def _bought(c: TestClient, fan: int) -> dict:
    r = _sync(c, fan, bought_only=True)
    assert r.status_code == 200, r.text
    return r.json()


def case_bought_check_reads_one_purchased_page_and_never_counts_as_a_sync() -> None:
    c, fan = _login(), 601
    c.post("/admin/vault/sends", json={
        "account_id": ACC, "fan_id": fan, "media_ids": [1101], "message_id": 110, "price_cents": 900})
    bare = _msg(111, [1102], price=12)
    del bare["isOpened"]
    fake = _Gallery([{"list": [_msg(110, [1101], price=9, opened=True), bare, _msg(112, [1103])],
                      "hasMore": True, "nextLastId": "112"}])
    with _Using(fake):
        body = _bought(c, fan)
        again = _bought(c, fan)
    assert fake.calls == [{"chat_id": fan, "limit": 50, "from_user": ACC, "skip_users": "all", "purchased": 1}], fake.calls
    assert (body["synced"], body["cached"], again["synced"], again["cached"]) == (True, False, False, True), (body, again)
    hist = body["history"]["by_media"]
    assert {k for k, v in hist.items() if v["was_purchased"]} == {"1101", "1102"} and "1103" not in hist, hist
    assert again["history"] == body["history"]
    assert _sync_row(fan)[:2] == (None, None), "a purchases-only read was stamped as a full sync"
    full = _Gallery()
    with _Using(full):
        assert _sync(c, fan).json()["synced"] is True
    assert len(full.calls) == 1, "the idle check held back the full sync"


def case_bought_check_skips_after_a_fresh_full_sync() -> None:
    c, fan = _login(), 602
    with _Using(_Gallery()):
        _sync(c, fan)
    fake = _Gallery()
    with _Using(fake):
        assert _bought(c, fan)["cached"] is True
    assert fake.calls == []


def case_bought_check_failure_cools_down() -> None:
    import vault_sends_api

    c, fan = _login(), 603
    fake = _Gallery(error=RuntimeError("OF said no"))
    with _Using(fake):
        failed = _bought(c, fan)
        assert (failed["synced"], failed["cached"], failed["busy"]) == (False, False, False), failed
        assert _bought(c, fan)["cached"] is False, "a failed check inside its cooldown looked answered"
        assert len(fake.calls) == 1, fake.calls
        assert _sync_row(fan) is None
        vault_sends_api._BOUGHT_FAILED[(ACC, fan)] = 0.0
        fake.error = None
        assert _bought(c, fan)["synced"] is True


def case_bought_check_with_no_parseable_row_fails_without_a_stamp() -> None:
    import time

    import vault_sends_api

    c, fan = _login(), 608
    fake = _Gallery([{"list": [{"id": 120, "price": 5, "media": []}, {"price": 5, "media": [{"id": 1201}]}],
                      "hasMore": False}])
    with _Using(fake):
        body = _bought(c, fan)
        assert (body["synced"], body["cached"]) == (False, False), body
        assert _sync_row(fan) is None
        assert time.monotonic() < vault_sends_api._BOUGHT_FAILED[(ACC, fan)]
        assert _bought(c, fan)["cached"] is False and len(fake.calls) == 1, fake.calls


def case_bought_check_without_a_session_user_fails() -> None:
    c, fan = _login(), 609
    fake = _Gallery()
    fake.user_id = ""
    with _Using(fake):
        body = _bought(c, fan)
    assert (body["synced"], body["cached"], body["busy"]) == (False, False, False), body
    assert fake.calls == [] and _sync_row(fan) is None


def case_bought_check_is_remembered_after_a_restart_even_with_nothing_bought() -> None:
    import vault_sends_api

    c, fan = _login(), 607
    fake = _Gallery()
    with _Using(fake):
        assert _bought(c, fan)["synced"] is True
        vault_sends_api._BOUGHT_FAILED.clear()
        again = _bought(c, fan)
        assert (again["cached"], again["busy"], len(fake.calls)) == (True, False, 1), (again, fake.calls)
        asyncio.run(vault_sends_api._stamp_sync(
            ACC, fan, bought_checked_at=datetime.utcnow() - vault_sends_api.SYNC_FRESH))
        assert _bought(c, fan)["synced"] is True and len(fake.calls) == 2


def case_bought_check_never_queues() -> None:
    from unittest.mock import patch

    import of_pacing

    gate = threading.Event()
    fake = _Gallery(gate=gate)
    first: list = []
    with TestClient(server.app) as c, _Using(fake):
        assert c.post("/auth/login", json={"username": "owner_sync", "password": "pw"}).status_code == 200
        t = threading.Thread(target=lambda: first.append(_bought(c, 604)))
        t.start()
        for _ in range(100):
            if fake.calls:
                break
            threading.Event().wait(0.05)
        second = _bought(c, 605)
        assert second["cached"] and second["busy"], "a second check on the same Creator waited or ran"
        assert _sync_row(605) is None
        gate.set()
        t.join(15)
        assert first[0]["synced"] is True and len(fake.calls) == 1, (first, fake.calls)
        with patch.object(of_pacing, "cooling", lambda _aid: True):
            assert _bought(c, 605)["busy"] is True
        assert len(fake.calls) == 1, fake.calls
        assert _bought(c, 605)["synced"] is True, "a skipped Fan must be checked later"


def case_bought_check_stays_out_of_the_activity_log() -> None:
    from sqlalchemy import func

    from db.models import Action

    def logged() -> int:
        return _q(select(func.count()).where(Action.action == "POST /admin/vault/fan-history/sync"))[0][0]

    c, fan = _login(), 610
    with _Using(_Gallery()):
        before = logged()
        _bought(c, fan)
        _bought(c, fan)
        assert logged() == before, "an automatic check was logged as something the person did"
        _sync(c, fan)
        assert logged() == before + 1


def case_bought_check_is_onlyfans_only_and_owned() -> None:
    from unittest.mock import patch

    import platforms

    fake = _Gallery()
    with _Using(fake):
        assert _sync(_login("owner_other"), 606, bought_only=True).status_code == 403
        c = _login()
        with patch.object(platforms, "for_account", lambda _aid: platforms.FANSLY):
            assert _bought(c, 606)["cached"] is True
    assert fake.calls == []


_harness.run()
