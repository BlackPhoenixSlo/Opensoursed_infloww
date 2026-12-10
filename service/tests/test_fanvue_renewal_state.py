#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_renewal_state_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"n" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402

ax.of_write_paced.__kwdefaults__["min_gap_s"] = 0.0
import of_stats_daily  # noqa: E402
import platforms  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from _kind_verdicts_lifecycle import renewal_state_lifted  # noqa: E402
from automations import lifecycle_messages as lm  # noqa: E402
from automations import smart_list_sync  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AutomationRule, Fan, LifecycleMessageClaim, OfStatsDaily, SmartList, SubscriberCrawl,
    SubscriberSnapshot, User, UserAccount,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from fake_fanvue_base import iso  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
ENDING, RENEWING, LATER = _uuid(0xF, 0x891), _uuid(0xF, 0x892), _uuid(0xF, 0x893)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
RENEWAL_STATE = "platform_lacks:renewal_state"

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "n" * 40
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
for _f, _h in ((ENDING, "ending_fan"), (RENEWING, "renewing_fan"), (LATER, "later_fan")):
    FAKE.add_fan(A, _f, _h, _h.replace("_", " ").title())


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _roster(now: datetime) -> None:
    FAKE.creators[A].subscriptions = {}
    FAKE.subscribe(A, ENDING, now - timedelta(days=29), now + timedelta(hours=30), auto_renew=False)
    FAKE.subscribe(A, RENEWING, now - timedelta(days=29), now + timedelta(hours=30))
    FAKE.subscribe(A, LATER, now - timedelta(days=5), now + timedelta(days=25), auto_renew=False)


async def _seed() -> None:
    aliases = [_fan(f) for f in (ENDING, RENEWING, LATER)]
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_renewal", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=A), *(Fan(account_id=A, fan_id=f) for f in aliases)])

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_renewal", "password": "pw"}).status_code == 200


async def _reset(rule: dict | None = None) -> None:
    async with get_session() as s:
        for model in (SubscriberSnapshot, SubscriberCrawl, LifecycleMessageClaim, AutomationRule, SmartList,
                      OfStatsDaily):
            await s.execute(delete(model).where(model.account_id == A))
        if rule is not None:
            s.add(AutomationRule(account_id=A, name=lm.EXPIRY, kind=lm.EXPIRY, trigger_json="{}", is_enabled=True,
                                 steps_json=json.dumps({"enabled": True, "enabled_at": "2026-01-01T00:00:00",
                                                        "messages": [{"variants": ["your sub ends soon"]}],
                                                        **rule})))
        await s.commit()
    FAKE.calls.clear()


def _sends() -> list[tuple[str, str]]:
    return [(p.split("/")[3], b.get("text")) for m, p, b, _q in FAKE.calls
            if m == "POST" and p.startswith("/v1/chats/") and p.endswith("/message")]


def _roster_reads() -> int:
    return sum(1 for m, p, _b, _q in FAKE.calls if (m, p) == ("GET", "/v1/subscribers"))


async def _claims() -> list[int]:
    async with get_session() as s:
        return sorted(int(c.fan_id) for c in (await s.execute(
            select(LifecycleMessageClaim).where(LifecycleMessageClaim.account_id == A))).scalars())


async def _snapshots() -> int:
    async with get_session() as s:
        return len((await s.execute(select(SubscriberSnapshot).where(SubscriberSnapshot.account_id == A))).all())


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def case_held_expiry_message_refuses_renewal_state_before_any_read_claim_or_send():
    assert lm.EXPIRY in platforms.FANVUE.open_kinds and platforms.Lack.RENEWAL_STATE in platforms.FANVUE.lacks
    assert platforms.job_refusal(A, lm.EXPIRY) is None
    _roster(_now())
    await _reset({"hours": 48})
    for payload in ({}, {"dry_run": True}, {"force_ids": [_fan(ENDING)]},
                    {"follow_up": {"fan_id": _fan(ENDING), "step": 0}}):
        got = await lm.sweep(lm.EXPIRY, A, payload)
        assert got == {"status": "skipped", "reason": RENEWAL_STATE, "sent": 0}, (payload, got)
    assert (FAKE.calls, await _claims(), await _snapshots()) == ([], [], 0)


async def case_lifted_expiry_message_sends_once_to_the_fan_whose_auto_renew_is_off_inside_the_window():
    _roster(_now())
    await _reset({"hours": 48})
    with renewal_state_lifted():
        dry = await lm.sweep(lm.EXPIRY, A, {"dry_run": True})
        assert (dry["status"], dry["would_send"], dry["candidates"]) == ("ok", 1, 1), dry
        assert _sends() == [], FAKE.calls
        got = await lm.sweep(lm.EXPIRY, A, {})
        assert (got["status"], got["sent"]) == ("ok", 1), got
        assert _sends() == [(ENDING, "your sub ends soon")], _sends()
        assert await _claims() == [_fan(ENDING)]
        FAKE.calls.clear()
        again = await lm.sweep(lm.EXPIRY, A, {})
        assert (again["status"], again["sent"], _sends()) == ("ok", 0, []), again


async def case_turning_auto_renew_back_on_drops_the_fan_from_the_expiry_window():
    _roster(_now())
    FAKE.set_auto_renew(A, ENDING, True)
    await _reset({"hours": 48})
    with renewal_state_lifted():
        got = await lm.sweep(lm.EXPIRY, A, {})
    assert (got["status"], got["sent"], got["candidates"], _sends()) == ("ok", 0, 0, []), got
    assert _roster_reads() == 1 and await _claims() == []


async def case_the_expiry_window_reads_the_roster_period_end():
    _roster(_now())
    await _reset({"hours": 24})
    with renewal_state_lifted():
        assert (await lm.sweep(lm.EXPIRY, A, {"dry_run": True}))["candidates"] == 0
        await _reset({"hours": 120})
        FAKE.renew(A, LATER, _now() - timedelta(days=29), _now() + timedelta(hours=100))
        got = await lm.sweep(lm.EXPIRY, A, {"dry_run": True})
    assert (got["candidates"], got["listed"]) == (2, 3), got


_RULES = {
    "Renew off": [{"field": "renew", "op": "==", "value": "off"}],
    "Renew on": [{"field": "renew", "op": "==", "value": "on"}],
    "Ends in 2 days": [{"field": "expires_at", "op": "within_next", "value": 2}],
}


async def _sync() -> tuple[dict, dict[str, set[int]], dict[str, tuple]]:
    async with get_session() as s:
        s.add_all([SmartList(account_id=A, name=n, is_active=True, rules_json=json.dumps({"match": "all", "rules": r}))
                   for n, r in _RULES.items()])
        await s.commit()
    got = await smart_list_sync.run(A, {}, run_id=0)
    members = {cl["name"]: {_fan(m) for m in cl["members"]} for cl in FAKE.creators[A].custom_lists.values()
               if cl["name"] in _RULES}
    async with get_session() as s:
        state = {r.name: (r.sync_state, r.sync_error) for r in (await s.execute(
            select(SmartList).where(SmartList.account_id == A))).scalars()}
    return got, members, state


def _drop_lists() -> None:
    FAKE.creators[A].custom_lists = {k: v for k, v in FAKE.creators[A].custom_lists.items()
                                     if v["name"] not in _RULES}


async def case_held_renew_and_expires_at_rules_sync_nothing_and_read_no_roster():
    _roster(_now())
    _drop_lists()
    await _reset()
    got, members, _state = await _sync()
    assert RENEWAL_STATE in json.dumps(got), got
    assert (members, _roster_reads(), _sends()) == ({}, 0, []), (members, FAKE.calls)
    assert not [c for c in FAKE.calls if c[0] == "POST"], FAKE.calls


async def case_lifted_renew_and_expires_at_rules_sync_the_fans_the_roster_read_gives():
    _roster(_now())
    _drop_lists()
    await _reset()
    with renewal_state_lifted():
        got, members, state = await _sync()
    assert members == {"Renew off": {_fan(ENDING), _fan(LATER)}, "Renew on": {_fan(RENEWING)},
                       "Ends in 2 days": {_fan(ENDING), _fan(RENEWING)}}, (got, members, state)
    assert _roster_reads() == 1 and all(v[1] is None for v in state.values()), state


def _subscribers() -> dict[int, dict]:
    r = _http.get("/api/of/v2/subscribers", params={"type": "active", "limit": 50}, headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    return {row["id"]: row for row in r.json()["list"]}


def _naive_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


async def case_held_subscribers_read_withholds_renewal_fields_and_lifted_read_returns_them():
    now = _now().replace(microsecond=0)
    _roster(now)
    back = now - timedelta(days=2)
    FAKE.renew(A, LATER, back, back + timedelta(days=30))
    await _reset()
    held = _subscribers()
    with renewal_state_lifted():
        lifted = _subscribers()
    assert set(held) == set(lifted) == {_fan(f) for f in (ENDING, RENEWING, LATER)}, held
    assert {f: r["subscribedOnData"] for f, r in held.items()} == {
        f: {"subscribeAt": r["subscribedOnData"]["subscribeAt"], "expiredAt": None, "renewedAt": None}
        for f, r in lifted.items()}, held
    assert all(r["subscribedOnData"]["subscribeAt"] for r in held.values()), held
    assert [{k: v for k, v in r.items() if k != "subscribedOnData"} for r in held.values()] == \
        [{k: v for k, v in lifted[f].items() if k != "subscribedOnData"} for f in held], held
    assert lifted[_fan(ENDING)]["subscribedOnData"] == {
        "subscribeAt": iso(now - timedelta(days=29)), "expiredAt": iso(now + timedelta(hours=30)),
        "renewedAt": None, "status": "Set to Expire"}, lifted
    assert lifted[_fan(RENEWING)]["subscribedOnData"]["status"] == "active", lifted
    assert lifted[_fan(LATER)]["subscribedOnData"]["renewedAt"] == iso(back), lifted
    assert [p.key for p in platforms.ALL if getattr(p.backend, "shown_subscribers", None) is not None] == ["fanvue"]


async def _renew_flags() -> dict[int, tuple]:
    async with get_session() as s:
        return {int(r.fan_id): (r.renew_on, r.expired_at) for r in (await s.execute(
            select(SubscriberSnapshot).where(SubscriberSnapshot.account_id == A))).scalars()}


async def _stamped_and_sampled() -> tuple[set[int], int | None]:
    fans = [_fan(f) for f in (ENDING, RENEWING, LATER)]
    out = await server._annotate_chat_rows(A, {"list": [{"withUser": {"id": f}} for f in fans]})
    stamped = {r["withUser"]["id"] for r in out["list"] if r["withUser"].get("autoRenewOff")}
    assert await of_stats_daily.sample_roster(A)
    async with get_session() as s:
        sampled = (await s.execute(select(OfStatsDaily.renew_on).where(OfStatsDaily.account_id == A))).scalar_one()
    return stamped, sampled


async def case_held_roster_keeps_period_ends_but_no_auto_renew_flag_so_chats_and_stats_show_none():
    now = _now().replace(microsecond=0)
    _roster(now)
    ends = {_fan(ENDING): now + timedelta(hours=30), _fan(RENEWING): now + timedelta(hours=30),
            _fan(LATER): now + timedelta(days=25)}
    await _reset()
    await lm.refresh_roster(A, fanvue_backend.get_client(A), now=_naive_utc(now), force=True)
    assert await _renew_flags() == {f: (None, _naive_utc(e)) for f, e in ends.items()}
    assert await _stamped_and_sampled() == (set(), None)
    await _reset()
    with renewal_state_lifted():
        await lm.refresh_roster(A, fanvue_backend.get_client(A), now=_naive_utc(now), force=True)
        assert await _renew_flags() == {_fan(ENDING): (False, _naive_utc(ends[_fan(ENDING)])),
                                        _fan(RENEWING): (True, _naive_utc(ends[_fan(RENEWING)])),
                                        _fan(LATER): (False, _naive_utc(ends[_fan(LATER)]))}
        assert await _stamped_and_sampled() == ({_fan(ENDING), _fan(LATER)}, 1)
    await _reset()


async def _expiry_rules() -> list[tuple[bool, dict]]:
    async with get_session() as s:
        return [(r.is_enabled, json.loads(r.steps_json or "{}")) for r in (await s.execute(
            select(AutomationRule).where(AutomationRule.account_id == A, AutomationRule.kind == lm.EXPIRY)
            .order_by(AutomationRule.id))).scalars()]


def _put_expiry(config: dict):
    return _http.put("/admin/lifecycle-message-config", headers={"X-Account-Id": A},
                     json={"account_id": A, "kind": lm.EXPIRY, "config": config})


async def case_held_expiry_config_saves_disabled_and_refuses_enabled_before_any_write():
    await _reset()
    for enabled in ({"enabled": True, "text": "ends soon", "hours": 48}, {"enabled": True}):
        r = _put_expiry(enabled)
        assert (r.status_code, r.json().get("detail")) == (501, RENEWAL_STATE), r.text
        assert await _expiry_rules() == [], enabled
    r = _put_expiry({"enabled": False, "text": "ends soon", "hours": 48})
    assert r.status_code == 200, r.text
    assert (r.json()["config"]["enabled"], r.json()["config"]["text"], r.json()["config"]["hours"]) == (
        False, "ends soon", 48), r.json()
    saved = await _expiry_rules()
    assert [(on, steps.get("enabled"), steps.get("text")) for on, steps in saved] == [(False, False, "ends soon")], saved
    for enabled in ({"enabled": True}, {"enabled": True, "text": "changed", "hours": 24}):
        r = _put_expiry(enabled)
        assert (r.status_code, r.json().get("detail")) == (501, RENEWAL_STATE), r.text
        assert await _expiry_rules() == saved, enabled
    with renewal_state_lifted():
        r = _put_expiry({"enabled": True, "text": "ends soon"})
    assert (r.status_code, r.json()["config"]["enabled"]) == (200, True), r.text
    assert [on for on, _steps in await _expiry_rules()] == [True]
    await _reset()


async def case_a_snapshot_crawled_before_the_hold_shows_no_renew_off_badge_or_report_figure_while_held():
    now = _now().replace(microsecond=0)
    _roster(now)
    await _reset()
    with renewal_state_lifted():
        await lm.refresh_roster(A, fanvue_backend.get_client(A), now=_naive_utc(now), force=True)
        assert await _stamped_and_sampled() == ({_fan(ENDING), _fan(LATER)}, 1)
    assert {f: on for f, (on, _end) in (await _renew_flags()).items()} == {
        _fan(ENDING): False, _fan(RENEWING): True, _fan(LATER): False}
    fans = [_fan(f) for f in (ENDING, RENEWING, LATER)]
    day = datetime.combine(_naive_utc(now).date(), datetime.min.time())
    window = (day, day + timedelta(days=1))
    held_rows = await server._annotate_chat_rows(A, {"list": [{"withUser": {"id": f}} for f in fans]})
    held_report = await of_stats_daily.window_figures([A], *window, now=day + timedelta(days=1, hours=1))
    with renewal_state_lifted():
        lifted_report = await of_stats_daily.window_figures([A], *window, now=day + timedelta(days=1, hours=1))
    assert not [r for r in held_rows["list"] if r["withUser"].get("autoRenewOff")], held_rows
    assert "of_renew_on" not in held_report.get(A, {}) and "of_renew_on_pct" not in held_report.get(A, {}), held_report
    assert (lifted_report[A]["of_renew_on"], lifted_report[A]["of_renew_on_pct"]) == (1, 33.33), lifted_report
    other_fansly, other_of = _uuid(0xA, 0x114), _uuid(0xA, 0x115)
    account_registry.save_meta(other_fansly, {"id": other_fansly, "platform": "fansly", "nickname": "Fansly"})
    account_registry.save_meta(other_of, {"id": other_of, "platform": "onlyfans", "nickname": "OF"})
    assert [platforms.renewal_withheld(x) for x in (A, other_fansly, other_of)] == [True, False, False]
    await _reset()


_harness.run()
