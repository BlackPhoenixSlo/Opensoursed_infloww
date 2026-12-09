#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_tip_ledger_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"t" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from automations import customs_watch, smart_list_sync  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AutomationRule, AutomationRun, Fan, Message, ScheduledJob, SmartList, Transaction, User, UserAccount,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
TIPPER = _uuid(0xF, 0x88)
TIP_MESSAGE = _uuid(0xE, 0x88)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "t" * 40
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
FAKE.add_fan(A, TIPPER, "tip_fan", "Tip Fan")
TIP_CENTS = 500


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_tips", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_tips", "password": "pw"}).status_code == 200


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


class _Ticker:
    def __init__(self) -> None:
        self._parked = asyncio.Event()
        self._go = asyncio.Event()

    async def sleep(self, _s: float) -> None:
        self._parked.set()
        await self._go.wait()
        self._go.clear()

    async def parked(self) -> None:
        await asyncio.wait_for(self._parked.wait(), 30)
        self._parked.clear()

    async def tick(self) -> None:
        self._go.set()
        await self.parked()


_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


async def _pump_one_tick() -> None:
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        await ticker.tick()
        await _drain()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _messages() -> int:
    async with get_session() as s:
        return (await s.execute(select(func.count()).select_from(Message).where(Message.account_id == A))).scalar_one()


async def _tip_in_chat() -> int:
    FAKE.add_message(A, TIPPER, TIP_MESSAGE, datetime.now(timezone.utc) - timedelta(minutes=12),
                     from_creator=False, text="", type="TIP")
    await _pump_one_tick()
    return fanvue_ids.lookup(A, "message", TIP_MESSAGE)


def _tip_earning(at: datetime) -> None:
    FAKE.add_earning(A, at, "tip", TIP_CENTS, TIP_CENTS * 8 // 10, fan=TIPPER, total=TIP_CENTS + 60)
    FAKE.creators[A].earnings[-1].update(messageUuid=TIP_MESSAGE, messageType="TIP", tipContext="message")


async def _revenue_tick() -> None:
    await transaction_ingest.run_one_tick(A, mode="recent")


async def _owed() -> datetime | None:
    async with get_session() as s:
        fan = await s.get(Fan, {"account_id": A, "fan_id": _fan(TIPPER)})
    return fan and fan.customs_owed_at


async def _unmark() -> None:
    async with get_session() as s:
        fan = await s.get(Fan, {"account_id": A, "fan_id": _fan(TIPPER)})
        fan.customs_owed_at = None
        await s.commit()


_MONEY = {"match": "all", "rules": [{"field": "tips_spend", "op": ">=", "value": TIP_CENTS},
                                    {"field": "lifetime_spend", "op": ">=", "value": TIP_CENTS}]}


def _preview():
    return _http.post("/admin/smart-lists/preview", json={"account_id": A, "rules": _MONEY})


async def _sync_tippers() -> tuple[dict, list[str]]:
    async with get_session() as s:
        for row in (await s.execute(select(SmartList).where(SmartList.account_id == A))).scalars():
            await s.delete(row)
        await s.commit()
    async with get_session() as s:
        s.add(SmartList(account_id=A, name="Tippers", is_active=True, rules_json=json.dumps(_MONEY)))
        await s.commit()
    got = await smart_list_sync.run(A, {}, run_id=0)
    members = [m for cl in FAKE.creators[A].custom_lists.values() if cl["name"] == "Tippers" for m in cl["members"]]
    return got, members


async def case_a_banked_fanvue_tip_is_seen_by_customs_watch_and_the_money_rules():
    alias = await _tip_in_chat()
    assert alias is not None
    before = await _messages()
    _tip_earning(datetime.now(timezone.utc) - timedelta(minutes=10))
    unbanked = await customs_watch.run(A, {"min_cents": TIP_CENTS}, run_id=0)
    assert (unbanked["tips_scanned"], unbanked["marked"], await _owed()) == (0, 0, None), unbanked
    assert _preview().json()["count"] == 0
    await _revenue_tick()
    await _revenue_tick()
    async with get_session() as s:
        [t] = (await s.execute(select(Transaction).where(Transaction.account_id == A))).scalars().all()
        m = await s.get(Message, (A, _fan(TIPPER), alias))
        fan = await s.get(Fan, {"account_id": A, "fan_id": _fan(TIPPER)})
    assert (t.kind, t.message_id, t.fan_id, t.amount_cents, t.status) == (
        "tip", alias, _fan(TIPPER), TIP_CENTS, "cleared"), t.__dict__
    assert (m.is_tip, m.is_paid, m.purchased_at, fan.lifetime_spend_cents) == (True, None, None, TIP_CENTS)
    assert await _messages() == before, "the tip invented a bubble"

    got = await customs_watch.run(A, {"min_cents": TIP_CENTS}, run_id=0)
    assert (got["tips_scanned"], got["marked"]) == (1, 1), got
    assert await _owed() is not None
    await _unmark()
    below = await customs_watch.run(A, {"min_cents": TIP_CENTS + 1}, run_id=0)
    assert (below["tips_scanned"], below["marked"], await _owed()) == (1, 0, None), below
    seen = _preview()
    assert seen.status_code == 200, seen.text
    assert (seen.json()["count"], [f["fan_id"] for f in seen.json()["sample"]]) == (1, [_fan(TIPPER)]), seen.json()
    got, members = await _sync_tippers()
    assert (got.get("ok"), members) == (1, [TIPPER]), (got, members)
    assert await _messages() == before


async def _drain_executor() -> None:
    await ax._drain_due_jobs_once()
    await ax._join_inflight_runs()


async def _customs_rows(aid: str) -> tuple[list, list]:
    async with get_session() as s:
        jobs, runs = [list((await s.execute(select(m).where(m.account_id == aid, m.kind == "customs_watch"))).scalars())
                      for m in (ScheduledJob, AutomationRun)]
    return jobs, runs


async def _sweep(aid: str = A) -> tuple[int, int, int]:
    made = await ax._materialize_due_rules()
    await _drain_executor()
    jobs, runs = await _customs_rows(aid)
    return made, len(jobs), len(runs)


async def _customs_rule(aid: str) -> int:
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name="customs", kind="customs_watch", is_enabled=True,
                              trigger_json=json.dumps({"every_seconds": 1}), steps_json=json.dumps({}))
        s.add(rule)
        await s.commit()
        return rule.id


async def _drop_customs(aid: str, rule_id: int) -> None:
    jobs, runs = await _customs_rows(aid)
    async with get_session() as s:
        for row in (*jobs, *runs):
            await s.delete(row)
        await s.delete(await s.get(AutomationRule, rule_id))
        await s.commit()


async def case_a_fanvue_customs_watch_rule_sweeps_and_runs_now():
    await _unmark()
    rule_id = await _customs_rule(A)
    messages = await _messages()
    assert await _sweep() == (1, 1, 1)
    r = _http.post(f"/admin/automation-rules/{rule_id}/run-now", headers={"X-Account-Id": A})
    assert r.status_code == 200, r.text
    await _drain_executor()
    jobs, runs = await _customs_rows(A)
    assert [run.status for run in runs] == ["ok", "ok"], [(run.status, run.stats_json, run.error_text) for run in runs]
    assert [j.status for j in jobs] == ["done", "done"], [j.status for j in jobs]
    assert await _messages() == messages
    await _drop_customs(A, rule_id)


async def _kind_rows(aid: str, kind: str) -> tuple[int, int, list[bool]]:
    async with get_session() as s:
        jobs, runs = [len(list((await s.execute(select(m).where(m.account_id == aid, m.kind == kind))).scalars()))
                      for m in (ScheduledJob, AutomationRun)]
        rules = [r.is_enabled for r in (await s.execute(select(AutomationRule).where(
            AutomationRule.account_id == aid, AutomationRule.kind == kind))).scalars()]
    return jobs, runs, rules


_HELD_LIFECYCLE = {
    "expiry_message": "platform_lacks:renewal_state",
    "expired_message": "platform_lacks:lapse_detection",
    "resubscribe_message": "platform_lacks:return_detection",
}


async def case_a_held_lifecycle_message_refuses_every_route_and_the_sweep_before_any_write():
    for kind, reason in _HELD_LIFECYCLE.items():
        async with get_session() as s:
            rule = AutomationRule(account_id=A, name=kind, kind=kind, is_enabled=False,
                                  trigger_json=json.dumps({"every_seconds": 1}), steps_json=json.dumps({"enabled": True}))
            s.add(rule)
            await s.commit()
            rule_id = rule.id
        calls, messages = len(FAKE.calls), await _messages()
        h = {"X-Account-Id": A}
        got = [_http.post("/admin/automation-rules/switch", headers=h,
                          json={"account_id": A, "kind": kind, "enable": True}),
               _http.post("/admin/automation-rules", headers=h,
                          json={"account_id": A, "name": "e", "kind": kind, "trigger": {"every_seconds": 60},
                                "steps": {}}),
               _http.patch(f"/admin/automation-rules/{rule_id}", headers=h, json={"is_enabled": True}),
               _http.post(f"/admin/automation-rules/{rule_id}/run-now", headers=h),
               _http.post("/admin/automation/enqueue", headers=h,
                          json={"account_id": A, "kind": kind, "payload": {"dry_run": True}})]
        assert [(r.status_code, r.json().get("detail")) for r in got] == [(501, reason)] * 5, (kind, [r.text for r in got])
        assert await _kind_rows(A, kind) == (0, 0, [False]), kind
        async with get_session() as s:
            (await s.get(AutomationRule, rule_id)).is_enabled = True
            await s.commit()
        for _ in range(2):
            await ax._materialize_due_rules()
            await _drain_executor()
            assert await _kind_rows(A, kind) == (0, 0, [True]), kind
            await asyncio.sleep(1.1)
        assert (FAKE.calls[calls:], await _messages()) == ([], messages), kind
        async with get_session() as s:
            await s.delete(await s.get(AutomationRule, rule_id))
            await s.commit()


if __name__ == "__main__":
    _harness.run()
