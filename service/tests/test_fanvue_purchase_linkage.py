#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_purchase_linkage_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"p" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import media_cotag  # noqa: E402
import relay_cache  # noqa: E402
import send_ops  # noqa: E402
import side_effect_gate as gate  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from automations import purchase_followup  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AutomationRule, AutomationRun, Message, PurchaseFollowupClaim, ScheduledJob, Transaction, User,
    UserAccount,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
BUYER, PAID_MEDIA_FAN = _uuid(0xF, 0x87), _uuid(0xF, 0x88)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "p" * 40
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
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
FAKE.add_fan(A, BUYER, "ppv_buyer", "PPV Buyer")
FAKE.add_fan(A, PAID_MEDIA_FAN, "media_fan", "Media Fan")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_linkage", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_linkage", "password": "pw"}).status_code == 200


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


PHOTO, PHOTO2, VIDEO = (fanvue_ids.to_alias(A, "media", _uuid(0x3, n)) for n in (1, 2, 3))


def _granted(method: str, *fans: str):
    return patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ",".join(f"{A}:{method}:fan={_fan(f)}" for f in fans)})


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


async def _send_ppv(fan_uuid: str, price: float) -> tuple[int, str]:
    with _granted("send_media_message", fan_uuid):
        r = _http.post(f"/api/of/v2/chats/{_fan(fan_uuid)}/messages", headers={"X-Account-Id": A, "X-Op-Id": f"ppv-{fan_uuid}"},
                       json={"text": "unlock me", "media_files": [PHOTO, PHOTO2], "price": price, "previews": [PHOTO2]})
    assert r.status_code == 200, (r.status_code, r.text)
    await _pump_one_tick()
    [sent] = [m for m in FAKE.creators[A].messages[fan_uuid] if m["sender"] == A and m["text"] == "unlock me"]
    return r.json()["id"], sent["uuid"]


def _buy(fan_uuid: str, message_uuid: str, gross: int, at: datetime) -> str:
    FAKE.add_earning(A, at, "message", gross, gross * 8 // 10, fan=fan_uuid, total=gross + 45)
    row = FAKE.creators[A].earnings[-1]
    row.update(messageUuid=message_uuid, messageType="SINGLE_RECIPIENT")
    FAKE.buy(A, fan_uuid, message_uuid, at)
    return row["transactionOrderId"]


def _banking():
    return patch.object(fanvue_revenue, "BANKING_SOURCES", frozenset({"ppv_message"}))


async def _revenue_tick() -> None:
    with _banking():
        await transaction_ingest.run_one_tick(A, mode="recent")


async def _rule(**steps) -> None:
    async with get_session() as s:
        for r in (await s.execute(select(AutomationRule).where(AutomationRule.account_id == A))).scalars():
            await s.delete(r)
        s.add(AutomationRule(account_id=A, name="thanks", kind="purchase_followup", trigger_json="{}", is_enabled=True,
                             steps_json=json.dumps({"enabled": True, "enabled_at": "2026-01-01T00:00:00",
                                                    "text": "thanks for unlocking", **steps})))
        await s.commit()


_REAL_PACED = ax.of_write_paced


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


async def _follow_up() -> dict:
    with patch.object(ax, "of_write_paced", _unpaced):
        return await purchase_followup.run(A, {}, run_id=0)


def _transactions():
    relay_cache.invalidate_account(A)
    return _http.get("/api/of/v2/payouts/transactions", params={"limit": 50, "offset": 0}, headers={"X-Account-Id": A})


async def _claims() -> list[tuple[int, int]]:
    async with get_session() as s:
        return sorted((c.fan_id, c.purchased_message_id) for c in (await s.execute(
            select(PurchaseFollowupClaim).where(PurchaseFollowupClaim.account_id == A))).scalars())


def _posts(start: int) -> list[tuple[str, dict]]:
    return [(c[1], c[2]) for c in FAKE.calls[start:] if c[0] == "POST" and c[1].endswith("/message")]


async def case_a_chat_ppv_sent_by_the_relay_banks_links_and_is_thanked_and_listed_once():
    alias, msg_uuid = await _send_ppv(BUYER, 3.0)
    sold = datetime.now(timezone.utc) - timedelta(minutes=10)
    order = _buy(BUYER, msg_uuid, 300, sold)
    await _revenue_tick()
    async with get_session() as s:
        [t] = (await s.execute(select(Transaction).where(Transaction.account_id == A))).scalars().all()
        m = await s.get(Message, (A, _fan(BUYER), alias))
    assert (t.kind, t.message_id, t.fan_id, t.amount_cents, t.net_cents) == ("ppv_message", alias, _fan(BUYER), 300, 240)
    assert (m.price_cents, m.is_paid) == (300, True), (m.price_cents, m.is_paid)
    await _rule(delay_range=[1, 3])

    picked = await purchase_followup._purchases(A, now=datetime.utcnow(), start=datetime(2026, 1, 1), delay=[1, 3])
    assert picked == {_fan(BUYER): [alias]}, picked
    start = len(FAKE.calls)
    got = await _follow_up()
    assert (got["sent"], got["candidates"], got.get("reason")) == (1, 1, None), got
    assert _posts(start) == [(f"/v1/chats/{BUYER}/message", {"text": "thanks for unlocking"})], _posts(start)
    assert await _claims() == [(_fan(BUYER), alias)]
    again = await _follow_up()
    assert (again["sent"], _posts(start)[1:]) == (0, []), again
    with _banking():
        listed = _transactions()
    assert listed.status_code == 200, listed.text
    assert listed.json()["list"][0] == {
        "id": order, "amount": 3.0, "net": 2.4, "fee": 0.6, "createdAt": sold.isoformat(timespec="seconds"),
        "currency": "USD", "description": "Message from PPV Buyer", "status": "done",
        "user": {"id": _fan(BUYER), "name": "PPV Buyer", "username": "ppv_buyer"}}, listed.json()


async def case_a_paid_follow_up_refuses_before_its_claim_as_the_burst_gate_gives_and_sends_once_granted():
    alias, msg_uuid = await _send_ppv(PAID_MEDIA_FAN, 4.0)
    _buy(PAID_MEDIA_FAN, msg_uuid, 400, datetime.now(timezone.utc) - timedelta(minutes=10))
    await _revenue_tick()
    await _rule(delay_range=[1, 3], media_ids=[VIDEO], price_cents=500)
    alone = patch.object(media_cotag, "would_cotag", lambda *_a: False)
    start = len(FAKE.calls)
    got = await _follow_up()
    assert (got["sent"], got["reason"]) == (0, "platform_lacks:tagged_users"), got
    with alone:
        got = await _follow_up()
    assert (got["sent"], got["reason"]) == (0, "platform_lacks:send_media_message"), got
    assert (_posts(start), (_fan(PAID_MEDIA_FAN), alias) in await _claims()) == ([], False)
    with alone, _granted("send_media_message", PAID_MEDIA_FAN):
        got = await _follow_up()
    assert (got["sent"], got.get("reason")) == (1, None), got
    [(path, body)] = _posts(start)
    assert (path, body["price"], body["mediaUuids"]) == (f"/v1/chats/{PAID_MEDIA_FAN}/message", 500,
                                                         [_uuid(0x3, 3)]), body
    assert (_fan(PAID_MEDIA_FAN), alias) in await _claims()


async def case_a_purchase_followup_rule_is_swept_on_fanvue():
    await _rule()
    async with get_session() as s:
        rule = (await s.execute(select(AutomationRule).where(AutomationRule.account_id == A))).scalar_one()
        rule.trigger_json = json.dumps({"every_seconds": 1})
        await s.commit()
    await asyncio.sleep(1.1)
    assert await ax._materialize_due_rules() == 1
    async with get_session() as s:
        for m in (ScheduledJob, AutomationRun):
            for row in (await s.execute(select(m).where(m.account_id == A, m.kind == "purchase_followup"))).scalars():
                await s.delete(row)
        await s.delete(rule)
        await s.commit()


if __name__ == "__main__":
    _harness.run()
