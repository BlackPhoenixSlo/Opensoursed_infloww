#!/usr/bin/env python3
from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_subscriber_roster_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"r" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import platforms  # noqa: E402
import smart_lists_api  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from _kind_verdicts_lifecycle import renewal_state_lifted  # noqa: E402
from automations import lifecycle_messages as lm  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, SubscriberCrawl, SubscriberSnapshot  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
from fake_fanvue import _THREAD_DAY, FakeFanvue, _uuid  # noqa: E402
import fake_fanvue_base  # noqa: E402
from fake_fanvue_base import iso  # noqa: E402
from fanvue_client import FanvueBlocked, FanvueUnavailable  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN1, FAN2 = _uuid(0xF, 1), _uuid(0xF, 2)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "r" * 40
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
SEEDED = {f: json.loads(json.dumps(s)) for f, s in FAKE.creators[A].subscriptions.items()}


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=A, nickname="Nova"))

asyncio.run(_seed())


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _reset(subs: dict | None = None) -> None:
    FAKE.creators[A].subscriptions = json.loads(json.dumps(SEEDED if subs is None else subs))


async def _wipe() -> None:
    async with get_session() as s:
        await s.execute(delete(SubscriberSnapshot).where(SubscriberSnapshot.account_id == A))
        await s.execute(delete(SubscriberCrawl).where(SubscriberCrawl.account_id == A))
        await s.commit()


async def _snap() -> dict[int, SubscriberSnapshot]:
    async with get_session() as s:
        return {int(r.fan_id): r for r in (await s.execute(
            select(SubscriberSnapshot).where(SubscriberSnapshot.account_id == A))).scalars()}


@contextlib.contextmanager
def _debits():
    took: list[int] = []
    real = fanvue_client._Bucket.debit

    def debit(self, prio, cost, now):
        took.append(prio)
        return real(self, prio, cost, now)
    with patch.object(fanvue_client._Bucket, "debit", debit):
        yield took


@contextlib.contextmanager
def _empty_roster_confirmed(on: bool):
    fv = dataclasses.replace(platforms.FANVUE, confirms_empty_active_roster=on)
    with patch.dict(platforms._BY_KEY, {"fanvue": fv}):
        yield


def _roster_gets(since: int) -> list[dict]:
    return [q for m, p, _b, q in FAKE.calls[since:] if (m, p) == ("GET", "/v1/subscribers")]


async def _crawl(now: datetime) -> dict:
    return await lm.refresh_roster(A, fanvue_backend.get_client(A), now=_naive(now), force=True)


async def case_one_subscriber_maps_dates_renewal_and_both_renew_flags():
    with renewal_state_lifted():
        await _maps_dates_renewal_and_both_renew_flags()


async def _maps_dates_renewal_and_both_renew_flags():
    _reset()
    rows = {r["id"]: r for r in fanvue_backend.get_client(A).subscribers(type="active", limit=50, offset=0)["list"]}
    assert set(rows) == {_fan(FAN1), _fan(FAN2)}, rows
    one, two = rows[_fan(FAN1)], rows[_fan(FAN2)]
    assert one["subscribedOnData"] == {"subscribeAt": iso(_THREAD_DAY), "expiredAt": iso(_THREAD_DAY + timedelta(days=30)),
                                       "renewedAt": iso(_THREAD_DAY), "status": "active"}, one
    assert two["subscribedOnData"] == {"subscribeAt": iso(_THREAD_DAY + timedelta(days=8)),
                                       "expiredAt": iso(_THREAD_DAY + timedelta(days=38)),
                                       "renewedAt": None, "status": "Set to Expire"}, two
    assert (one["name"], one["username"]) == ("Orchid Wanderer", "orchid_fan"), one
    assert lm._sub_data(one) == (_naive(_THREAD_DAY), _naive(_THREAD_DAY + timedelta(days=30)), True, True)
    assert lm._sub_data(two)[2:] == (False, False), lm._sub_data(two)
    for on in (False, True):
        FAKE.set_auto_renew(A, FAN1, on)
        got = fanvue_backend.get_client(A).subscribers(type="active", limit=50, offset=0)["list"]
        row = next(r for r in got if r["id"] == _fan(FAN1))
        assert lm._sub_data(row)[2] is on, row
    del FAKE.creators[A].subscriptions[FAN1]["subscription"]["autoRenewalEnabled"]
    got = fanvue_backend.get_client(A).subscribers(type="active", limit=50, offset=0)["list"]
    assert lm._sub_data(next(r for r in got if r["id"] == _fan(FAN1)))[2] is None


async def case_fan_uuids_never_leave_the_shim():
    _reset()
    out = json.dumps(fanvue_backend.get_client(A).subscribers(type="active", limit=50, offset=0))
    assert not _UUID.search(out), out


async def case_a_row_without_a_uuid_fails_the_crawl_instead_of_reading_as_lapsed():
    _reset()
    FAKE.creators[A].fans[FAN2]["uuid"] = None
    try:
        fanvue_backend.get_client(A).subscribers(type="active", limit=50, offset=0)
        raise AssertionError("expected FanvueUnavailable")
    except FanvueUnavailable as e:
        assert "subscriber_without_uuid" in str(e), e
    finally:
        FAKE.creators[A].fans[FAN2]["uuid"] = FAN2


async def case_expired_and_online_rosters_refuse_without_a_request():
    _reset()
    n = len(FAKE.calls)
    for kw in ({"type": "expired"}, {"type": "all"}, {"type": "active", "online": True},
               {"type": "active", "online": False}, {"type": "active", "online": 0}):
        try:
            fanvue_backend.get_client(A).subscribers(limit=50, offset=0, **kw)
            raise AssertionError(kw)
        except FanvueBlocked:
            pass
    assert _roster_gets(n) == []


async def case_every_roster_request_is_one_admission_debit_across_pages():
    fans = [_uuid(0x5, i) for i in range(1, 62)]
    for i, f in enumerate(fans):
        FAKE.add_fan(A, f, f"roster_{i}", "Roster Fan")
    _reset({})
    for i, f in enumerate(fans):
        FAKE.subscribe(A, f, _THREAD_DAY - timedelta(minutes=i), _THREAD_DAY + timedelta(days=30))
    await _wipe()
    n = len(FAKE.calls)
    with _debits() as took, _empty_roster_confirmed(False):
        out = await _crawl(_THREAD_DAY)
    gets = _roster_gets(n)
    assert out == {"roster": "crawled", "listed": 61, "returned": 0}, out
    assert [(int(q["size"]), q.get("cursor")) for q in gets] == [(50, None), (50, "50")], gets
    assert len(took) == len(gets) == len(FAKE.calls) - n, (took, gets)
    assert set(await _snap()) == {_fan(f) for f in fans}
    for f in fans:
        del FAKE.creators[A].fans[f]
    _reset()
    await _wipe()


@contextlib.contextmanager
def _broken_page(at_cursor: str | None, mangle):
    real = FakeFanvue._subscribers

    def page(self, c, q):
        r = real(self, c, q)
        if q.get("cursor") != at_cursor:
            return r
        body = r.json()
        mangle(body)
        return fake_fanvue_base._Response(200, body)
    with patch.object(FakeFanvue, "_subscribers", page):
        yield


def _roster_of(n: int) -> list[str]:
    fans = [_uuid(0x6, i) for i in range(1, n + 1)]
    for i, f in enumerate(fans):
        FAKE.add_fan(A, f, f"page_{i}", "Page Fan")
    _reset({})
    for i, f in enumerate(fans):
        FAKE.subscribe(A, f, _THREAD_DAY - timedelta(minutes=i), _THREAD_DAY + timedelta(days=30))
    return fans


async def _stamp() -> datetime | None:
    async with get_session() as s:
        return await s.scalar(select(SubscriberCrawl.crawled_at).where(SubscriberCrawl.account_id == A))


async def case_an_incomplete_roster_page_fails_the_crawl_before_any_write():
    fans = _roster_of(61)
    await _wipe()
    t0 = _THREAD_DAY + timedelta(days=1)
    with _empty_roster_confirmed(False):
        assert (await _crawl(t0))["listed"] == 61
    before = {f: r.seen_at for f, r in (await _snap()).items()}
    stamp = await _stamp()
    broken = [
        (None, lambda b: b.pop("nextCursor")),
        ("50", lambda b: (b.pop("data"), b.update(nextCursor=None))),
        (None, lambda b: b.pop("data")),
        (None, lambda b: b.update(data={"0": b["data"][0]})),
        ("50", lambda b: b.update(data=None)),
        (None, lambda b: b.update(nextCursor=50)),
    ]
    for i, (cursor, mangle) in enumerate(broken):
        with _broken_page(cursor, mangle), _empty_roster_confirmed(False):
            try:
                out = await _crawl(t0 + timedelta(hours=1 + i))
                raise AssertionError((i, out))
            except FanvueUnavailable as e:
                assert "subscriber_page_incomplete" in str(e), (i, e)
        assert {f: r.seen_at for f, r in (await _snap()).items()} == before, i
        assert await _stamp() == stamp, i
        assert await lm.expired_fans(A) == {}, i
    for f in fans:
        del FAKE.creators[A].fans[f]
    _reset()
    await _wipe()


async def case_a_listed_fan_without_a_current_subscription_stays_on_the_roster():
    _reset()
    await _wipe()
    t0 = _THREAD_DAY + timedelta(days=1)
    with _empty_roster_confirmed(False):
        await _crawl(t0)
        FAKE.creators[A].subscriptions[FAN1]["subscription"] = None
        assert await _crawl(t0 + timedelta(hours=1)) == {"roster": "crawled", "listed": 2, "returned": 0}
    row = (await _snap())[_fan(FAN1)]
    assert (row.seen_at, row.subscribe_at, row.expired_at, row.renew_on) == (
        _naive(t0 + timedelta(hours=1)), None, None, None), row.__dict__
    assert await lm.expired_fans(A) == {}
    _reset()
    await _wipe()


async def case_active_empty_active_records_expired_then_resubscribed_when_empty_is_confirmed():
    _reset({})
    FAKE.subscribe(A, FAN1, _THREAD_DAY, _THREAD_DAY + timedelta(days=30))
    await _wipe()
    t0 = _THREAD_DAY + timedelta(days=1)
    with _empty_roster_confirmed(True):
        assert (await _crawl(t0))["roster"] == "crawled"
        FAKE.lapse(A, FAN1)
        assert await _crawl(t0 + timedelta(hours=1)) == {"roster": "crawled", "listed": 0, "returned": 0}
        assert await lm.expired_fans(A) == {_fan(FAN1): _naive(t0 + timedelta(hours=1))}
        back = t0 + timedelta(hours=2)
        FAKE.subscribe(A, FAN1, back, back + timedelta(days=30))
        assert await _crawl(t0 + timedelta(hours=3)) == {"roster": "crawled", "listed": 1, "returned": 1}
    row = (await _snap())[_fan(FAN1)]
    assert row.resubscribed_at == _naive(back) and row.subscribe_at == _naive(back), row.__dict__
    assert await lm.expired_fans(A) == {}
    _reset()
    await _wipe()


async def case_with_empty_unconfirmed_the_lapse_records_nothing_and_logs_empty():
    _reset({})
    FAKE.subscribe(A, FAN1, _THREAD_DAY, _THREAD_DAY + timedelta(days=30))
    await _wipe()
    t0 = _THREAD_DAY + timedelta(days=1)
    with _empty_roster_confirmed(False):
        assert (await _crawl(t0))["roster"] == "crawled"
        before = {f: (r.seen_at, r.resubscribed_at) for f, r in (await _snap()).items()}
        FAKE.lapse(A, FAN1)
        records: list[logging.LogRecord] = []
        handler = logging.Handler()
        handler.emit = records.append
        lm.log.addHandler(handler)
        try:
            assert await _crawl(t0 + timedelta(hours=1)) == {"roster": "empty"}
        finally:
            lm.log.removeHandler(handler)
    assert any("unusable" in r.getMessage() for r in records), [r.getMessage() for r in records]
    assert {f: (r.seen_at, r.resubscribed_at) for f, r in (await _snap()).items()} == before
    assert await lm.expired_fans(A) == {}
    _reset()
    await _wipe()


async def case_renewal_rules_read_the_crawled_roster():
    _reset()
    await _wipe()
    now = _THREAD_DAY + timedelta(days=1)
    with _empty_roster_confirmed(False), renewal_state_lifted():
        await _crawl(now)
        assert await lm.renew_off_fan_ids(A, [_fan(FAN1), _fan(FAN2)], _naive(now)) == {_fan(FAN2)}
    async with get_session() as s:
        snap = await smart_lists_api._snapshot(s, A, _naive(now))
    assert snap[_fan(FAN1)][:3] == ("active", "on", _naive(_THREAD_DAY)), snap
    assert snap[_fan(FAN2)][:2] == ("active", "off"), snap
    assert snap[_fan(FAN2)][3] == _naive(_THREAD_DAY + timedelta(days=38)), snap
    await _wipe()


async def case_live_table_keeps_the_renewal_lacks_and_empty_roster_unconfirmed():
    fv = platforms.FANVUE
    assert fv.confirms_empty_active_roster is False
    assert {platforms.Lack.RENEWAL_STATE, platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION} <= fv.lacks


_harness.run()
