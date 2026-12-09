#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_rebill_join_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"j" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import contextlib  # noqa: E402
import importlib  # noqa: E402
import itertools  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import fanvue_revenue_decide as decide  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid, iso  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
_SERIAL = itertools.count(1)
BUYER = _uuid(0xF, 0x89)
JOIN = "subscriptionUuid"
SUB = _uuid(0x5, 0x89)
EXPERIENCE = {"experienceUuid": _uuid(0xE, 0x89)}


async def _creator() -> str:
    n = next(_SERIAL)
    creator, handle = _uuid(0xA, 0x8900 + n), f"rebill_{n}"
    FAKE.add_creator(creator, handle, handle, f"{handle}@example.invalid")
    account_registry.save_meta(creator, {"id": creator, "platform": "fanvue", "nickname": creator})
    verifier = f"verifier-{creator}-{'x' * 20}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(creator, challenge, _REDIRECT),
              "code_verifier": verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(creator)).write_new(tokens, FAKE.client_id, 1)
    async with get_session() as s:
        s.add(Account(id=creator, nickname=creator))
    return creator


def _renewal(**extra) -> dict:
    return {"date": iso(datetime.now(timezone.utc) - timedelta(minutes=10)), "gross": 499, "net": 399,
            "total": 563, "currency": "USD", "source": "renewal", "tipContext": None,
            "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}", "transactionOrderStatus": "pendingBalance",
            "messageUuid": None, "experienceUuid": None, "user": {"uuid": BUYER, "isTopSpender": False}, **extra}


@contextlib.contextmanager
def _lane(join: str | None, banking: frozenset[str] = frozenset()):
    with patch.object(fanvue_revenue, "RENEWAL_JOIN", join), \
            patch.object(fanvue_revenue, "BANKING_SOURCES", fanvue_revenue.BANKING_SOURCES | banking):
        yield


async def _tick(creator: str, rows: list[dict]) -> dict:
    FAKE.fail(200, {"data": rows, "nextCursor": None}, path="/v1/insights/earnings")
    CLOCK.next_window()
    return await transaction_ingest.run_one_tick(creator, mode="recent")


async def _rows(creator: str) -> list[tuple]:
    async with get_session() as s:
        return [(t.kind, t.provider_transaction_id, t.amount_cents, t.net_cents, t.fan_id, t.status)
                for t in (await s.execute(select(Transaction).where(Transaction.account_id == creator))).scalars()]


async def _lifetime(creator: str) -> int | None:
    async with get_session() as s:
        fan = await s.get(Fan, {"account_id": creator, "fan_id": fanvue_ids.lookup(creator, "fan", BUYER)})
    return fan and fan.lifetime_spend_cents


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _log():
    lines, lg = _Lines(), logging.getLogger("of-relay.fanvue_revenue")
    prior = lg.level
    lg.addHandler(lines)
    lg.setLevel(logging.INFO)
    try:
        yield lines.lines
    finally:
        lg.removeHandler(lines)
        lg.setLevel(prior)


def _unproven(lines: list[str]) -> list[str]:
    return [m for m in lines if m.startswith("fanvue_revenue_unproven")]


def case_kind_of_maps_a_joined_renewal_to_rebill_and_nothing_else():
    table = [
        (("renewal", None, None, False), "renewal:untied"),
        (("renewal", None, None, True), "rebill"),
        (("renewal", None, EXPERIENCE["experienceUuid"], True), "renewal:experience"),
        (("renewal", None, EXPERIENCE["experienceUuid"], False), "renewal:experience"),
        (("subscription", None, None, True), "subscription"),
        (("checkoutLink", None, None, True), "checkoutLink:unbanked"),
    ]
    for args, want in table:
        assert decide.kind_of(*args) == want, (args, decide.kind_of(*args))
    assert decide.kind_of("renewal", None, None) == "renewal:untied"


async def case_the_documented_and_fake_profile_renewal_rows_name_no_join_and_count_untied():
    creator = await _creator()
    FAKE.add_fan(creator, BUYER, "renewing_fan", "Renewing Fan")
    FAKE.add_earning(creator, datetime.now(timezone.utc) - timedelta(minutes=10), "renewal", 499, 399, BUYER, 563)
    fake_row = FAKE.creators[creator].earnings[-1]
    documented = set(fanvue_revenue._LOG_KEYS) | {"user", "experienceAppUuid"}
    assert set(fake_row) <= documented and set(_renewal()) <= documented, set(fake_row) - documented
    assert fanvue_revenue._key_names(fake_row) == "[]"
    with _lane(None, frozenset({"rebill"})):
        res = await _tick(creator, [fake_row])
    assert res["rows_inserted"] == 0 and fanvue_revenue.seen(creator) == {"renewal:untied": 1}, res


async def case_the_shipped_lane_has_no_join_and_counts_every_renewal_untied():
    assert fanvue_revenue.RENEWAL_JOIN is None and "rebill" not in fanvue_revenue.BANKING_SOURCES
    creator = await _creator()
    with patch.object(fanvue_revenue, "BANKING_SOURCES", fanvue_revenue.BANKING_SOURCES | {"rebill"}):
        res = await _tick(creator, [_renewal(**{JOIN: SUB}), _renewal()])
    assert res["rows_inserted"] == 0, res
    assert fanvue_revenue.seen(creator) == {"renewal:untied": 2}, fanvue_revenue.seen(creator)
    assert await _rows(creator) == []


async def case_an_untied_renewal_logs_its_logged_keys_and_every_other_key_name_once_without_values():
    creator = await _creator()
    row = _renewal(**{JOIN: SUB, "buyerNote": "fan@example.invalid", "x" * 80: 1,
                      "subscription": {"uuid": SUB, "plan": [{"id": SUB}]}})
    row["user"] = {**row["user"], "handle": "buyer_fan"}
    alias = fanvue_ids.to_alias(creator, "fan", BUYER)
    with _lane(None), _log() as lines:
        await _tick(creator, [row])
        await _tick(creator, [row])
    [line] = _unproven(lines)
    assert f"kind=renewal:untied fan={alias} " in line, line
    names = ["buyerNote", "subscription", "subscription.plan", "subscription.plan[].id", "subscription.uuid", JOIN]
    assert row["transactionOrderId"] in line and json.dumps(names) in line, line
    assert SUB not in line and "fan@example.invalid" not in line and BUYER not in line, line
    assert "buyer_fan" not in line and "x" * 41 not in line, line


async def case_with_the_join_patched_a_joined_renewal_logs_rebill_unproven_with_its_join_value():
    creator = await _creator()
    row = _renewal(**{JOIN: SUB})
    with _lane(JOIN), _log() as lines:
        res = await _tick(creator, [row])
    assert res["rows_inserted"] == 0 and fanvue_revenue.seen(creator) == {"rebill:unproven": 1}, res
    [line] = _unproven(lines)
    assert "kind=rebill " in line and f'"{JOIN}": "{SUB}"' in line, line


async def case_with_the_join_patched_and_rebill_banked_the_restart_backfill_banks_the_earlier_untied_renewal():
    creator = await _creator()
    joined, plain, experience = _renewal(**{JOIN: SUB}), _renewal(), _renewal(**{JOIN: SUB}, **EXPERIENCE)
    with _lane(None, frozenset({"rebill"})):
        assert (await _tick(creator, [joined, plain, experience]))["rows_inserted"] == 0
    assert await _rows(creator) == [] and await _lifetime(creator) in (None, 0)
    importlib.reload(fanvue_revenue)
    with _lane(JOIN, frozenset({"rebill"})):
        res = await _tick(creator, [joined, plain, experience])
        again = await _tick(creator, [joined, plain, experience])
    assert (res["rows_inserted"], again["rows_inserted"]) == (1, 0), (res, again)
    alias = fanvue_ids.lookup(creator, "fan", BUYER)
    assert await _rows(creator) == [("rebill", joined["transactionOrderId"], 499, 399, alias, "pending")]
    assert await _lifetime(creator) == 499
    assert fanvue_revenue.seen(creator) == {"renewal:untied": 1, "renewal:experience": 1}, fanvue_revenue.seen(creator)
    async with get_session() as s:
        raw = json.loads((await s.execute(select(Transaction.raw_json).where(
            Transaction.account_id == creator))).scalar_one())
    assert raw["earning"][JOIN] == SUB, raw


async def case_only_a_non_empty_string_join_value_joins():
    creator = await _creator()
    falsy = ("", None, False, 0, 1, {}, [], {"uuid": SUB}, [SUB])
    with _lane(JOIN, frozenset({"rebill"})):
        res = await _tick(creator, [_renewal(**{JOIN: v}) for v in falsy])
    assert res["rows_inserted"] == 0 and fanvue_revenue.seen(creator) == {"renewal:untied": len(falsy)}, res
    nested = await _creator()
    with _lane("subscription.uuid", frozenset({"rebill"})):
        res = await _tick(nested, [_renewal(subscription={"uuid": SUB}), _renewal(subscription={"uuid": ""})])
    assert res["rows_inserted"] == 1 and fanvue_revenue.seen(nested) == {"renewal:untied": 1}, res


_harness.run()
