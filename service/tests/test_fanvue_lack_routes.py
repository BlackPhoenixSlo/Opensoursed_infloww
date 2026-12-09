#!/usr/bin/env python3
from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import os
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_lack_routes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402

import sqlalchemy as sa  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import of_ws  # noqa: E402
import platforms  # noqa: E402
import promo_create_guard  # noqa: E402
import unread_total  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (Account, PromoCampaign, PromoCreateReservation, User, UserAccount, WallMedia,  # noqa: E402
                       WallScanState)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
import fanvue_promos  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402,F401

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

OWNER = uuid.uuid4().hex


async def _seed() -> None:
    async with get_session() as s:
        s.add_all([User(id=OWNER, username="fanvue_lacks", password="pw"), Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=OWNER, account_id=A))
    await seed_pre_enforcement_install()

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_lacks", "password": "pw"}).status_code == 200
H = {"X-Account-Id": A}
C = FAKE.creators[A]
_DAY = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


@contextlib.contextmanager
def _narrowed(lack: platforms.Lack):
    was = platforms._BY_KEY["fanvue"]
    platforms._BY_KEY["fanvue"] = dataclasses.replace(was, lacks=was.lacks - {lack})
    try:
        yield
    finally:
        platforms._BY_KEY["fanvue"] = was


def _calls(start: int, method: str, path: str) -> list[tuple]:
    return [c for c in FAKE.calls[start:] if c[:2] == (method, path)]


async def _rows(model, **where) -> list:
    async with get_session() as s:
        q = sa.select(model).filter_by(**where)
        return list((await s.execute(q)).scalars())


async def _wipe(*models) -> None:
    async with get_session() as s:
        for m in models:
            await s.execute(sa.delete(m))


@contextlib.contextmanager
def _live_pump():
    pump = SimpleNamespace(connected_at=time.monotonic() - 5)
    with patch.dict(of_ws._LIVE_PUMPS, {A: pump}), patch.object(unread_total, "ENABLED", True):
        unread_total._held.pop(A, None)
        unread_total._shown.pop(A, None)
        yield


async def case_unread_total_counts_fanvue_unread_chats_once_its_lack_is_narrowed():
    import relay_host
    with _narrowed(platforms.Lack.UNREAD_TOTAL), _live_pump():
        n = relay_host.load_client(A).unread_chats()
        assert n > 0, n
        import events
        events._admit({"chat_messages": n}, A, None)
        unread_total.on_tick(A)
        slot = unread_total.snapshot(A)
        assert slot is not None and slot["grey"] is None and slot["n"] == n, slot
        counts = _http.get("/admin/accounts/roster-counts", params={"bust": A}).json()["counts"]
    assert counts[A]["unread"] == n, counts[A]


async def case_unread_total_stays_off_on_fanvue_while_the_lack_is_set():
    import events
    with _live_pump():
        events._admit({"chat_messages": 3}, A, None)
        assert unread_total.snapshot(A) is None
        counts = _http.get("/admin/accounts/roster-counts", params={"bust": A}).json()["counts"]
    assert counts[A]["unread"] != 3, counts[A]


async def case_unread_total_still_waits_for_restricted_on_a_platform_that_restricts_chats():
    with _narrowed(platforms.Lack.UNREAD_TOTAL), _live_pump(), \
            patch.dict(platforms._BY_KEY, {"fanvue": dataclasses.replace(platforms._BY_KEY["fanvue"],
                                                                         lacks=frozenset(), restricts_chats=True)}):
        unread_total._r.pop(A, None)
        assert unread_total.restricted_unknown(A)
        assert unread_total._restricted(A) is None


def _post(n: int, *, at: datetime, media: int, price: int | None = None, published: bool = True,
          pinned: bool = False) -> str:
    key = _uuid(0x9, n)
    FAKE.add_post(A, key, at, text=f"post {n}", published_at=at if published else None, price_cents=price,
                  media=media, pinned=pinned)
    return key


async def case_wall_media_walks_the_fanvue_creators_own_posts_once_its_lack_is_narrowed():
    C.posts.clear()
    await _wipe(WallMedia, WallScanState)
    for i in range(5):
        _post(i, at=_DAY - timedelta(days=i), media=2, price=500 if i == 1 else None)
    _post(9, at=_DAY + timedelta(days=1), media=1, published=False)
    expect = {fanvue_ids.to_alias(A, "media", u) for p in C.posts if p["publishedAt"] for u in p["mediaUuids"]}
    with _narrowed(platforms.Lack.WALL_MEDIA):
        start = len(FAKE.calls)
        r = _http.get("/admin/vault/wall-media", params={"account_id": A, "limit": 2, "pages": 2}, headers=H)
        assert r.status_code == 200, r.text
        first = r.json()
        assert first["mode"] == "first" and first["has_more"] and first["scanned_posts"] == 4, first
        r = _http.get("/admin/vault/wall-media", params={"account_id": A, "limit": 2, "pages": 5}, headers=H)
        body = r.json()
    assert body["mode"] == "backfill" and body["fully_backfilled"], body
    assert set(body["media_ids"]) == expect, (body["media_ids"], expect)
    paid = {fanvue_ids.to_alias(A, "media", u) for u in C.posts[1]["mediaUuids"]}
    assert body["media_prices"] == {str(m): 500 for m in paid}, body["media_prices"]
    walks = _calls(start, "GET", f"/v1/creators/{A}/posts")
    assert len(walks) >= 3, walks
    rows = await _rows(WallMedia, account_id=A)
    assert {r.media_id for r in rows} == expect
    assert all(r.post_id is not None for r in rows)
    state = (await _rows(WallScanState, account_id=A))[0]
    assert state.fully_backfilled and state.scanned_posts_total == 5, state


def case_wall_media_takes_only_a_uuid_shaped_fanvue_session_id():
    import vault_sends_api
    with _narrowed(platforms.Lack.WALL_MEDIA):
        assert vault_sends_api._session_user_id(A, SimpleNamespace(user_id=A)) == A
        for bad in ("12345", "", "not-a-uuid", None):
            assert vault_sends_api._session_user_id(A, SimpleNamespace(user_id=bad)) is None, bad
    assert vault_sends_api._session_user_id(A, SimpleNamespace(user_id=A)) is None


async def case_wall_media_refresh_stops_at_the_newest_known_fanvue_post():
    with _narrowed(platforms.Lack.WALL_MEDIA):
        _post(20, at=_DAY + timedelta(days=2), media=1)
        r = _http.get("/admin/vault/wall-media", params={"account_id": A, "limit": 2}, headers=H).json()
    assert r["mode"] == "refresh" and r["new_media_count"] == 1, r
    assert fanvue_ids.to_alias(A, "media", C.posts[-1]["mediaUuids"][0]) in r["media_ids"]


def _wall(**params) -> dict:
    r = _http.get("/admin/vault/wall-media", params={"account_id": A, **params}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def case_an_old_pinned_fanvue_post_never_hides_newer_posts_from_the_wall_walk():
    C.posts.clear()
    await _wipe(WallMedia, WallScanState)
    _post(40, at=_DAY - timedelta(days=30), media=1, pinned=True)
    for i in range(3):
        _post(41 + i, at=_DAY - timedelta(days=i), media=1)
    with _narrowed(platforms.Lack.WALL_MEDIA):
        for _ in range(8):
            body = _wall(limit=1, pages=1)
            if body["fully_backfilled"]:
                break
        assert body["fully_backfilled"], body
        expect = {fanvue_ids.to_alias(A, "media", u) for p in C.posts for u in p["mediaUuids"]}
        assert set(body["media_ids"]) == expect, (body["media_ids"], expect)
        assert body["oldest_post_published_at"].startswith((_DAY - timedelta(days=2)).strftime("%Y-%m-%dT%H")), body
        fresh = [_post(44 + i, at=_DAY + timedelta(days=1 + i), media=1) for i in range(2)]
        body = _wall(limit=2, pages=3)
    assert body["mode"] == "refresh" and body["new_media_count"] == 2, body
    want = {fanvue_ids.to_alias(A, "media", p["mediaUuids"][0]) for p in C.posts if p["uuid"] in fresh}
    assert want <= set(body["media_ids"]), (want, body["media_ids"])


async def case_wall_media_still_refuses_on_fanvue_while_the_lack_is_set():
    start = len(FAKE.calls)
    r = _http.get("/admin/vault/wall-media", params={"account_id": A}, headers=H)
    assert r.status_code == 501 and r.json()["detail"] == "not_built:list_posts", (r.status_code, r.text)
    assert not _calls(start, "GET", f"/v1/creators/{A}/posts")


def _alias_count() -> int:
    with fanvue_ids._db().connect() as con:
        return con.execute(sa.select(sa.func.count()).select_from(fanvue_ids._T)).scalar_one()


async def case_raw_own_wall_route_refuses_on_fanvue_while_the_lack_is_set():
    fresh = _post(30, at=_DAY + timedelta(days=3), media=1)
    start, aliases = len(FAKE.calls), _alias_count()
    for who in ("me", A):
        r = _http.get(f"/api/of/v2/users/{who}/posts", headers=H)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:wall_media"), (who, r.text)
    assert FAKE.calls[start:] == []
    assert _alias_count() == aliases and fanvue_ids.lookup(A, "post", fresh) is None
    with _narrowed(platforms.Lack.WALL_MEDIA):
        r = _http.get("/api/of/v2/users/me/posts", headers=H)
        assert r.status_code == 200, r.text
    assert fanvue_ids.lookup(A, "post", fresh) is not None


async def case_another_creators_wall_is_refused_before_any_request():
    import relay_host
    from fanvue_client import FanvueUnsupported
    client = relay_host.load_client(A)
    start = len(FAKE.calls)
    for other in (_uuid(0xB, 1), 12345):
        try:
            client.user_posts(other)
        except FanvueUnsupported as e:
            assert str(e).startswith("platform_lacks:user_posts"), e
        else:
            raise AssertionError(other)
    assert FAKE.calls[start:] == []


_PROMO = f"/v1/creators/{A}/promotions"


async def case_promotion_create_lands_on_fanvue_once_its_lack_is_narrowed():
    C.promotions.clear()
    await _wipe(PromoCampaign, PromoCreateReservation)
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        start = len(FAKE.calls)
        r = _http.post("/admin/promotions", headers=H, json={
            "account_id": A, "name": "Black Friday", "discount": 40, "subscribe_counts": 25, "subscribe_days": 30,
            "message": "40% off", "promo_type": ["all", "expired"], "finish_days": 7})
        assert r.status_code == 200, r.text
        made = r.json()
    posted = _calls(start, "POST", _PROMO)
    assert len(posted) == 1, posted
    p = C.promotions[-1]
    assert (p["type"], p["discountPercent"], p["availableToGroup"], p["maxUsages"], p["message"]) == \
        ("discount", 40, "all", 25, "40% off"), p
    assert made["of_promo_id"] == fanvue_ids.to_alias(A, "promotion", p["uuid"]), made
    row = (await _rows(PromoCampaign, account_id=A))[-1]
    assert (row.of_promo_id, row.name) == (made["of_promo_id"], "Black Friday"), row
    res = (await _rows(PromoCreateReservation, account_id=A))[-1]
    assert res.state == "created", res.state


async def case_raw_promotion_create_maps_a_100_percent_discount_to_a_fanvue_free_trial():
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        r = _http.post("/api/of/v2/promotions", headers=H, json={
            "discount": 100, "subscribe_counts": 0, "subscribe_days": 7, "type": "expired"})
        assert r.status_code == 200, r.text
    p = C.promotions[-1]
    assert (p["type"], p["freeTrialDays"], p["availableToGroup"], p["maxUsages"]) == \
        ("free_trial", 7, "expired_subscribers", None), p
    assert r.json()["id"] == fanvue_ids.to_alias(A, "promotion", p["uuid"]), r.json()


async def case_terms_fanvue_cannot_hold_are_refused_before_any_promotion_request():
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        start, held = len(FAKE.calls), len(await _rows(PromoCreateReservation, account_id=A))
        r = _http.post("/api/of/v2/promotions", headers=H, json={
            "discount": 30, "subscribe_counts": 5, "subscribe_days": 90})
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:promotion_type"), r.text
        too_long = {"account_id": A, "name": "too long trial", "discount": 100, "subscribe_counts": 5,
                    "subscribe_days": 60}
        r = _http.post("/admin/promotions", headers=H, json=too_long)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:promotion_type"), r.text
        assert len(await _rows(PromoCreateReservation, account_id=A)) == held
        with patch.object(fanvue_backend, "promo_terms_refusal", lambda terms: None):
            r = _http.post("/admin/promotions", headers=H, json=too_long)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:promotion_type"), r.text
    assert not _calls(start, "POST", _PROMO)
    res = (await _rows(PromoCreateReservation, account_id=A))[-1]
    assert res.state == "failed", res.state


def _promo(**over) -> object:
    return _http.post("/admin/promotions", headers=H, json={
        "account_id": A, "name": "n", "discount": 20, "subscribe_counts": 5, "subscribe_days": 30,
        "promo_type": "all", **over})


async def _age_reservations() -> None:
    old = datetime.utcnow() - timedelta(seconds=promo_create_guard.UNKNOWN_OFF_S + 1)
    async with get_session() as s:
        await s.execute(sa.update(PromoCreateReservation).values(created_at=old, sent_at=old))


async def case_a_fanvue_4xx_on_promotion_create_settles_failed_and_frees_the_next_create():
    C.promotions.clear()
    await _wipe(PromoCampaign, PromoCreateReservation)
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        FAKE.fail(422, {"error": "validation_failed"}, path=_PROMO)
        r = _promo()
        assert r.status_code == 502, r.text
        res = (await _rows(PromoCreateReservation, account_id=A))[-1]
        assert (res.state, res.error_class) == ("failed", "http_422"), (res.state, res.error_class)
        r = _promo()
        assert r.status_code == 200, r.text
    assert len(C.promotions) == 1, C.promotions


async def case_an_unknown_fanvue_promotion_create_clears_once_aged_and_the_retry_replaces_it():
    C.promotions.clear()
    await _wipe(PromoCampaign, PromoCreateReservation)
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        FAKE.fail(500, {"error": "boom"}, path=_PROMO, after=True)
        r = _promo()
        assert r.status_code == 502 and "may still have gone through" in r.text, r.text
        res = (await _rows(PromoCreateReservation, account_id=A))[-1]
        assert res.state == "unknown", res.state
        start = len(FAKE.calls)
        r = _promo()
        assert r.status_code == 409, r.text
        assert not _calls(start, "POST", _PROMO)
        await _age_reservations()
        assert _http.get("/admin/promotions", params={"account_id": A}, headers=H).status_code == 200
        res = (await _rows(PromoCreateReservation, account_id=A))[-1]
        assert res.state == "lost", res.state
        r = _promo()
        assert r.status_code == 200, r.text
    assert len(C.promotions) == 1, C.promotions


async def case_a_fanvue_promotion_create_replaces_the_same_audience_one_there_and_in_the_mirror():
    C.promotions.clear()
    await _wipe(PromoCampaign, PromoCreateReservation)
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        first = _promo(name="first").json()
        other = _promo(name="expired", promo_type="expired").json()
        second = _promo(name="second", discount=30).json()
    groups = sorted((p["availableToGroup"], p["discountPercent"]) for p in C.promotions)
    assert groups == [("expired_subscribers", 20), ("new_subscribers", 30)], groups
    status = {r.id: r.status for r in await _rows(PromoCampaign, account_id=A)}
    assert status == {first["id"]: "finished", other["id"]: "active", second["id"]: "active"}, status


async def case_fanvue_promotion_creates_refuse_terms_they_would_drop():
    with _narrowed(platforms.Lack.PROMOTION_TYPE):
        start = len(FAKE.calls)
        r = _http.post("/api/of/v2/promotions", headers=H, json={"discount": 20, "subscribe_counts": 5, "price": 9})
        assert (r.status_code, r.json()["detail"]) == (422, "Fanvue promotions take no price"), r.text
        r = _promo(price=9)
        assert (r.status_code, r.json()["detail"]) == (422, "Fanvue promotions take no price"), r.text
        held = len(await _rows(PromoCreateReservation, account_id=A))
        r = _promo(discount=100, subscribe_days=0)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:promotion_type"), r.text
        r = _http.post("/api/of/v2/promotions", headers=H, json={"discount": 20, "subscribe_counts": 5,
                                                                 "subscribe_days": 60})
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:promotion_type"), r.text
        assert len(await _rows(PromoCreateReservation, account_id=A)) == held
        assert not _calls(start, "POST", _PROMO)
        loose = dataclasses.replace(platforms._BY_KEY["fanvue"], strict_promo_terms=False,
                                    refusal_detail_is_reason=False)
        with patch.dict(platforms._BY_KEY, {"fanvue": loose}), \
                patch.object(fanvue_backend, "promo_terms_refusal", lambda terms: None):
            r = _promo(discount=100, subscribe_days=0, price=9)
            assert r.status_code == 200, r.text
            assert C.promotions[-1]["freeTrialDays"] == 1, C.promotions[-1]
            r = _promo(discount=100, subscribe_days=60)
            assert r.status_code == 502, r.text


async def case_promotion_create_still_refuses_on_fanvue_while_the_lack_is_set():
    start, before = len(FAKE.calls), len(await _rows(PromoCreateReservation, account_id=A))
    for path, body in (("/admin/promotions", {"account_id": A, "name": "x", "discount": 20}),
                       ("/api/of/v2/promotions", {"discount": 20, "subscribe_counts": 5})):
        r = _http.post(path, headers=H, json=body)
        assert r.status_code == 501 and r.json()["detail"] == "platform_lacks:promotion_type", (path, r.text)
    assert FAKE.calls[start:] == []
    assert len(await _rows(PromoCreateReservation, account_id=A)) == before


def case_promo_body_maps_each_fanvue_term():
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    body = fanvue_promos.promo_body
    assert body(subscribe_counts=0, discount=15, type="all", now=now) == \
        {"availableToGroup": "new_subscribers", "notifyFans": False, "discountPercent": 15}
    assert body(subscribe_counts=1000, discount=100, subscribe_days=30, type=["expired"], finish_days=3,
                message="hi", now=now) == {
        "availableToGroup": "expired_subscribers", "notifyFans": False, "freeTrial": True, "freeTrialDays": 30,
        "maxUsages": 1000, "endsAt": "2026-12-04T00:00:00Z", "message": "hi"}
    assert body(subscribe_counts=1, discount=100, subscribe_days=1, type=["all", "expired"], finish_days=0,
                now=now)["availableToGroup"] == "all"
    for bad in ({"discount": 100, "subscribe_days": 31}, {"discount": 100, "subscribe_days": 0},
                {"discount": 50, "subscribe_days": 29}, {"discount": 50, "subscribe_counts": 1001},
                {"discount": 50, "type": "followers"}, {"discount": 50, "type": []}):
        try:
            body(**{"subscribe_counts": 1, **bad})
        except fanvue_promos.FanvueUnsupported as e:
            assert str(e).startswith("platform_lacks:promotion_type"), (bad, e)
        else:
            raise AssertionError(bad)


_harness.run()
