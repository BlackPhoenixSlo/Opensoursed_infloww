#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_yield_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"y" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import fanvue_revenue_sweep  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_client import P3  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
QUEUED, LOW, SPENT, SWEEP, HIST = (_uuid(n, 0x112) for n in range(1, 6))
GRANTED = (QUEUED, LOW, SPENT, SWEEP, HIST)
BUYER = _uuid(0xF, 0x112)
for _c in GRANTED:
    _h = f"yield_{_c[-2:]}"
    FAKE.add_creator(_c, _h, _h, f"{_h}@example.invalid")
    FAKE.add_fan(_c, BUYER, "buyer_fan", "Buyer Fan")

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
for _c in GRANTED:
    account_registry.save_meta(_c, {"id": _c, "platform": "fanvue", "nickname": _c})
    _verifier = f"verifier-{_c}-{'y' * 20}"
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


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_yield_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in GRANTED)])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in GRANTED])

asyncio.run(_seed())

_EARNINGS = "/v1/insights/earnings"
T0 = datetime.now(timezone.utc).replace(microsecond=0)
fanvue_revenue._utcnow = lambda: T0


def _rows(creator: str, n: int) -> None:
    for i in range(n):
        FAKE.add_earning(creator, T0 - timedelta(minutes=30, seconds=i), "message", 999, 799, fan=BUYER, total=1099)


async def _tick(creator: str) -> tuple[dict, list[dict], float]:
    start, slept = len(FAKE.requests), CLOCK.skipped
    res = await transaction_ingest.run_one_tick(creator, mode="recent")
    return res, [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS], CLOCK.skipped - slept


def _slot_of(q: dict) -> str:
    if q.get("transactionOrderIds"):
        return "by_id"
    span = datetime.fromisoformat(q["endDate"].replace("Z", "+00:00")) - datetime.fromisoformat(
        q["startDate"].replace("Z", "+00:00"))
    return {timedelta(hours=2): "recent", timedelta(days=1): "backfill"}.get(span, "trailing")


def _p3_reads(creator: str, n: int) -> float:
    api, slept = fanvue_backend.get_client(creator).api, CLOCK.skipped
    for _ in range(n):
        api.request("GET", "/v1/users/me", prio=P3)
    return CLOCK.skipped - slept


async def case_a_queued_read_or_four_calls_in_flight_make_the_tick_yield_and_the_next_call_reads():
    _rows(QUEUED, 60)
    CLOCK.next_window()
    adm = fanvue_backend.get_client(QUEUED).api.admission()
    for crowd in ([0, 1, 0, 0, 0], [0, 0, 0, 1, 0], [0, 0, 0, 0, 1], [4, 0, 0, 0, 0]):
        adm.in_flight += crowd[0]
        adm.waiters = [a + b for a, b in zip(adm.waiters, crowd[1:])]
        try:
            res, reqs, slept = await _tick(QUEUED)
        finally:
            adm.in_flight -= crowd[0]
            adm.waiters = [a - b for a, b in zip(adm.waiters, crowd[1:])]
        assert res["error"] is None and reqs == [] and slept == 0, (crowd, res, reqs, slept)
    assert "recent" not in fanvue_revenue._windows[QUEUED].open, "a yielded call opened a window"
    res, reqs, slept = await _tick(QUEUED)
    assert res["error"] is None and len(reqs) == 5 and slept == 0, (res, reqs, slept)
    assert reqs[0].get("cursor") is None and reqs[1].get("cursor") == "50", reqs


async def case_the_lane_stops_at_the_read_reserve_and_resumes_its_cursor_in_the_next_window():
    _rows(LOW, 120)
    CLOCK.next_window()
    assert _p3_reads(LOW, 13) == 0
    res, reqs, slept = await _tick(LOW)
    assert res["error"] is None and slept == 0, (res, slept)
    assert [q.get("cursor") for q in reqs] == [None, "50"], reqs
    res, reqs, _ = await _tick(LOW)
    assert reqs == [], reqs
    CLOCK.next_window()
    res, reqs, slept = await _tick(LOW)
    assert slept == 0 and [_slot_of(q) for q in reqs] == ["trailing"] * 3 + ["backfill"] * 2, reqs
    res, reqs, slept = await _tick(LOW)
    assert slept == 0 and reqs[0].get("cursor") == "100" and _slot_of(reqs[0]) == "recent", reqs


async def case_back_to_back_ticks_leave_the_reserve_so_a_background_read_never_waits():
    _rows(SPENT, 400)
    CLOCK.next_window()
    sent, slept = 0, 0.0
    for _ in range(8):
        res, reqs, s = await _tick(SPENT)
        assert res["error"] is None, res
        sent, slept = sent + len(reqs), slept + s
    assert slept == 0, f"the lane waited {slept}s in Admission"
    assert sent == 15, sent
    assert _p3_reads(SPENT, 15) == 0, "a P3 read waited behind the lane"


async def case_a_yielded_call_gives_the_sweep_no_reads():
    _rows(SWEEP, 10)
    CLOCK.next_window()
    seen: list[int] = []
    real = fanvue_revenue_sweep.sweep

    async def sweep(account_id, client, now, reads):
        seen.append(reads)
    fanvue_revenue_sweep.sweep = sweep
    adm = fanvue_backend.get_client(SWEEP).api.admission()
    try:
        await _tick(SWEEP)
        w = fanvue_revenue._windows[SWEEP]
        w.backfill_end, w.walked_at = w.floor, T0
        await _tick(SWEEP)
        adm.waiters[P3] += 1
        try:
            await _tick(SWEEP)
        finally:
            adm.waiters[P3] -= 1
    finally:
        fanvue_revenue_sweep.sweep = real
    assert seen[1:] == [4, 0], seen



async def case_reads_leaving_one_call_per_window_still_move_trailing_and_backfill_round_robin():
    for i in range(120):
        FAKE.add_earning(HIST, T0 - timedelta(days=3, seconds=i), "message", 999, 799, fan=BUYER, total=1099)
    seq = []
    for _ in range(7):
        CLOCK.next_window()
        assert _p3_reads(HIST, 14) == 0
        res, reqs, slept = await _tick(HIST)
        assert res["error"] is None and slept == 0 and len(reqs) == 1, (res, reqs, slept)
        seq.append((_slot_of(reqs[0]), reqs[0].get("cursor")))
    assert seq == [("recent", None), ("trailing", None), ("backfill", None), ("recent", None),
                   ("trailing", "50"), ("backfill", None), ("recent", None)], seq


_harness.run()
