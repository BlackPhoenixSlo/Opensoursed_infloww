#!/usr/bin/env python3
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_lapse_return_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"l" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402

ax.of_write_paced.__kwdefaults__["min_gap_s"] = 0.0
import platforms  # noqa: E402
import smart_list_rules  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from _kind_verdicts_lifecycle import lapse_return_lifted  # noqa: E402
from automations import lifecycle_messages as lm  # noqa: E402
from automations import smart_list_sync  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AutomationRule, Fan, LifecycleMessageClaim, SmartList, SubscriberCrawl, SubscriberSnapshot,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
GONE = _uuid(0xF, 0x911)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
LAPSE, RETURN = "platform_lacks:lapse_detection", "platform_lacks:return_detection"

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "l" * 40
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
FAKE.add_fan(A, GONE, "gone_fan", "Gone Fan")


def _fan() -> int:
    return fanvue_ids.to_alias(A, "fan", GONE)


async def _seed() -> None:
    alias = _fan()
    async with get_session() as s:
        s.add(Account(id=A, nickname="Nova"))
        await s.flush()
        s.add(Fan(account_id=A, fan_id=alias))

asyncio.run(_seed())


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


async def _reset(*kinds: str) -> None:
    FAKE.creators[A].subscriptions = {}
    async with get_session() as s:
        for model in (SubscriberSnapshot, SubscriberCrawl, LifecycleMessageClaim, AutomationRule, SmartList):
            await s.execute(delete(model).where(model.account_id == A))
        for kind in kinds:
            s.add(AutomationRule(account_id=A, name=kind, kind=kind, trigger_json="{}", is_enabled=True,
                                 steps_json=json.dumps({"enabled": True, "enabled_at": "2026-01-01T00:00:00",
                                                        "hours": 12, "messages": [{"variants": [f"{kind} text"]}]})))
        await s.commit()
    await _cooled()
    FAKE.calls.clear()


def _sends() -> list[tuple[str, str]]:
    return [(p.split("/")[3], b.get("text")) for m, p, b, _q in FAKE.calls
            if m == "POST" and p.startswith("/v1/chats/") and p.endswith("/message")]


def _roster_reads() -> int:
    return sum(1 for m, p, _b, _q in FAKE.calls if (m, p) == ("GET", "/v1/subscribers"))


async def _claims() -> list[tuple[str, int]]:
    async with get_session() as s:
        return sorted((c.kind, int(c.fan_id)) for c in (await s.execute(
            select(LifecycleMessageClaim).where(LifecycleMessageClaim.account_id == A))).scalars())


async def _cooled() -> None:
    async with get_session() as s:
        (await s.execute(select(Fan).where(Fan.account_id == A, Fan.fan_id == _fan()))).scalar_one() \
            .automation_paused_until = None
        await s.commit()


async def _snap() -> SubscriberSnapshot | None:
    async with get_session() as s:
        return (await s.execute(select(SubscriberSnapshot).where(
            SubscriberSnapshot.account_id == A, SubscriberSnapshot.fan_id == _fan()))).scalar_one_or_none()


async def _crawl(at: datetime) -> dict:
    return await lm.refresh_roster(A, fanvue_backend.get_client(A), now=_naive(at), force=True)


async def _lapse(end: datetime) -> datetime:
    now = _now()
    FAKE.subscribe(A, GONE, now - timedelta(days=40), end)
    assert (await _crawl(now - timedelta(hours=14)))["roster"] == "crawled"
    FAKE.lapse(A, GONE)
    gone_at = now - timedelta(hours=13)
    await _crawl(gone_at)
    FAKE.calls.clear()
    return gone_at


async def case_held_expired_and_resubscribe_refuse_their_lack_before_any_read_claim_or_send():
    for kind, reason, lack in ((lm.EXPIRED, LAPSE, platforms.Lack.LAPSE_DETECTION),
                               (lm.RESUBSCRIBE, RETURN, platforms.Lack.RETURN_DETECTION)):
        assert kind in platforms.FANVUE.open_kinds and lack in platforms.FANVUE.lacks, kind
        assert platforms.job_refusal(A, kind) is None and platforms.sweep_refusal(A, kind) == reason
        await _reset(kind)
        FAKE.subscribe(A, GONE, _now() - timedelta(hours=1), _now() + timedelta(days=30))
        for payload in ({}, {"dry_run": True}, {"force_ids": [_fan()]}, {"follow_up": {"fan_id": _fan(), "step": 0}}):
            got = await lm.sweep(kind, A, payload)
            assert got == {"status": "skipped", "reason": reason, "sent": 0}, (kind, payload, got)
        assert (FAKE.calls, await _claims(), await _snap()) == ([], [], None), kind


async def case_lifted_a_lapse_then_a_resubscribe_send_the_expired_then_the_resubscribe_message_once_each():
    await _reset(lm.EXPIRED, lm.RESUBSCRIBE)
    with lapse_return_lifted():
        await _lapse(_now() - timedelta(hours=13))
        assert await lm.expired_fans(A) == {_fan(): (await _snap()).expired_at}
        dry = await lm.sweep(lm.EXPIRED, A, {"dry_run": True})
        assert (dry["status"], dry["would_send"], dry["candidates"], _sends()) == ("ok", 1, 1, []), dry
        got = await lm.sweep(lm.EXPIRED, A, {})
        assert (got["status"], got["sent"], _sends()) == ("ok", 1, [(GONE, "expired_message text")]), got
        follow_refused = platforms.lacks_reason(A, "follow_user")
        assert follow_refused and (got["follow_outcomes"], got["follow_errors"]) == ({follow_refused: 1}, 0), got
        assert (await lm.sweep(lm.EXPIRED, A, {}))["sent"] == 0
        assert (await lm.sweep(lm.RESUBSCRIBE, A, {}))["candidates"] == 0
        await _cooled()
        FAKE.calls.clear()
        back = _now() - timedelta(hours=1)
        FAKE.subscribe(A, GONE, back, back + timedelta(days=30))
        assert (await _crawl(_now()))["returned"] == 1
        got = await lm.sweep(lm.RESUBSCRIBE, A, {})
        assert (got["status"], got["sent"]) == ("ok", 1), got
        assert _sends() == [(GONE, "resubscribe_message text")], _sends()
        assert (await _snap()).resubscribed_at == _naive(back) and await lm.expired_fans(A) == {}
        assert (await lm.sweep(lm.RESUBSCRIBE, A, {}))["sent"] == 0
        assert (await lm.sweep(lm.EXPIRED, A, {}))["candidates"] == 0
    assert await _claims() == sorted([(lm.EXPIRED, _fan()), (lm.RESUBSCRIBE, _fan())])


async def case_an_unsubscribe_that_ends_access_at_once_ends_the_sub_at_the_crawl_that_saw_it_gone():
    await _reset(lm.EXPIRED)
    with lapse_return_lifted():
        gone_at = await _lapse(_now() + timedelta(days=24))
        assert (await _snap()).expired_at == _naive(gone_at), (await _snap()).expired_at
        got = await lm.sweep(lm.EXPIRED, A, {})
    assert (got["sent"], _sends()) == (1, [(GONE, "expired_message text")]), got


async def case_a_fan_absent_past_its_period_end_keeps_that_end():
    await _reset()
    with lapse_return_lifted():
        end = _now() - timedelta(hours=20)
        await _lapse(end)
    assert (await _snap()).expired_at == _naive(end)


async def case_a_fan_already_gone_before_the_last_crawl_keeps_its_period_end():
    await _reset()
    end = _now() + timedelta(days=24)
    with lapse_return_lifted() as fv:
        FAKE.subscribe(A, GONE, _now() - timedelta(days=6), end)
        await _crawl(_now() - timedelta(hours=14))
        FAKE.lapse(A, GONE)
        with patch.dict(platforms._BY_KEY, {"fanvue": dataclasses.replace(fv, absence_ends_subscription=False)}):
            await _crawl(_now() - timedelta(hours=13))
        await _crawl(_now() - timedelta(hours=12))
    assert (await _snap()).expired_at == _naive(end), (await _snap()).expired_at


async def case_with_the_empty_roster_unconfirmed_the_lapse_and_the_return_record_nothing():
    await _reset(lm.EXPIRED, lm.RESUBSCRIBE)
    with lapse_return_lifted(confirm_empty=False):
        await _lapse(_now() - timedelta(hours=13))
        got = await lm.sweep(lm.EXPIRED, A, {})
        assert (got["roster"], got["candidates"], got["sent"]) == ("empty", 0, 0), got
        back = _now() - timedelta(hours=1)
        FAKE.subscribe(A, GONE, back, back + timedelta(days=30))
        assert (await _crawl(_now()))["returned"] == 0
        got = await lm.sweep(lm.RESUBSCRIBE, A, {})
        assert (got["candidates"], got["sent"]) == (0, 0), got
    assert (_sends(), await _claims(), (await _snap()).resubscribed_at) == ([], [], None)


_RULES = {"Lapsed": [{"field": "status", "op": "==", "value": "expired"}],
          "Came back": [{"field": "resubscribed_at", "op": "within_last", "value": 7}]}


async def _sync() -> tuple[dict[str, str | None], dict[str, set[int]]]:
    FAKE.creators[A].custom_lists = {k: v for k, v in FAKE.creators[A].custom_lists.items() if v["name"] not in _RULES}
    async with get_session() as s:
        s.add_all([SmartList(account_id=A, name=n, is_active=True, rules_json=json.dumps({"match": "all", "rules": r}))
                   for n, r in _RULES.items()])
        await s.commit()
    await smart_list_sync.run(A, {}, run_id=0)
    members = {cl["name"]: {fanvue_ids.to_alias(A, "fan", m) for m in cl["members"]}
               for cl in FAKE.creators[A].custom_lists.values() if cl["name"] in _RULES}
    async with get_session() as s:
        errors = {r.name: r.sync_error for r in (await s.execute(
            select(SmartList).where(SmartList.account_id == A))).scalars()}
        await s.execute(delete(SmartList).where(SmartList.account_id == A))
        await s.commit()
    return errors, members


async def case_held_status_and_resubscribed_rules_sync_nothing_and_read_no_roster():
    await _reset()
    for name, reason in (("Lapsed", LAPSE), ("Came back", RETURN)):
        async with get_session() as s:
            s.add(SmartList(account_id=A, name=name, is_active=True,
                            rules_json=json.dumps({"match": "all", "rules": _RULES[name]})))
            await s.commit()
        got = await smart_list_sync.run(A, {}, run_id=0)
        assert got == {"status": "skipped", "reason": reason}, (name, got)
        async with get_session() as s:
            await s.execute(delete(SmartList).where(SmartList.account_id == A))
            await s.commit()
    assert (FAKE.calls, _roster_reads()) == ([], 0), FAKE.calls


async def case_lifted_status_and_resubscribed_rules_follow_the_lapse_then_the_return():
    await _reset()
    with lapse_return_lifted():
        await _lapse(_now() - timedelta(hours=13))
        errors, members = await _sync()
        assert (errors, members) == (dict.fromkeys(_RULES), {"Lapsed": {_fan()}, "Came back": set()}), errors
        back = _now() - timedelta(hours=1)
        FAKE.subscribe(A, GONE, back, back + timedelta(days=30))
        await _crawl(_now())
        errors, members = await _sync()
    assert (errors, members) == (dict.fromkeys(_RULES), {"Lapsed": set(), "Came back": {_fan()}}), errors


def case_sub_start_stays_refused_with_all_six_money_lacks_narrowed():
    six = {platforms.Lack.TIP_LEDGER, platforms.Lack.PURCHASE_LINKAGE, platforms.Lack.RENEWAL_STATE,
           platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION, platforms.Lack.REFERRALS}
    fv = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - six, confirms_empty_active_roster=True)
    assert fv.lacks and not fv.lacks & six
    rule = {"rules": [{"field": "sub_start", "op": "within_last", "value": 7}]}
    assert smart_list_rules.rules_refusal(fv, rule) == smart_list_rules.PAID_START


def case_the_shipped_table_holds_both_lacks_with_the_empty_roster_unconfirmed():
    fv = platforms.FANVUE
    assert {platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION} <= fv.lacks
    assert fv.confirms_empty_active_roster is False and fv.absence_ends_subscription is True
    assert not platforms.FANSLY.absence_ends_subscription and not platforms.ONLYFANS.absence_ends_subscription


_harness.run()
