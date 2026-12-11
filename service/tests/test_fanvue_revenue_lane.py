#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_lane_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"r" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import requests  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import events  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import purchase_poll  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction, TransactionScanHistory, User, UserAccount  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid, iso  # noqa: E402
from fake_fanvue_base import _Response  # noqa: E402
from fanvue_client import P3  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
A, B, UNGRANTED = _uuid(0xA, 0x75), _uuid(0xB, 0x75), _uuid(0xC, 0x75)
CLEAR, REPLAY, FRESH = _uuid(0xA, 0x77), _uuid(0xB, 0x77), _uuid(0xC, 0x77)
DRIFT_P, DRIFT_C, STALE, REVERSE = _uuid(0xD, 0x77), _uuid(0xE, 0x77), _uuid(0xF, 0x77), _uuid(0x1, 0x77)
LOST, RACE, RACE_BANK, PAIR = _uuid(0x2, 0x77), _uuid(0x3, 0x77), _uuid(0x4, 0x77), _uuid(0x5, 0x77)
FLIP_RACE, FLIP_BANK, DRIFT_N, WARM = _uuid(0x6, 0x77), _uuid(0x7, 0x77), _uuid(0x8, 0x77), _uuid(0x9, 0x77)
MAP, JUNK, RENEW, DEDUCT, ONCE, FREE, RAWLOG = (_uuid(n, 0x76) for n in range(1, 8))
FEED_FAIL, DEAD, BAD_BODY, RETRIED = (_uuid(n, 0x79) for n in range(1, 5))
GRANTED = (A, B, CLEAR, REPLAY, FRESH, DRIFT_P, DRIFT_C, STALE, REVERSE, LOST, RACE, RACE_BANK, PAIR, FLIP_RACE,
           FLIP_BANK, DRIFT_N, MAP, JUNK, RENEW, DEDUCT, ONCE, FREE, RAWLOG, FEED_FAIL, DEAD, BAD_BODY,
           RETRIED, WARM)
PENDING_NET = _uuid(7, 0x79)
GRANTED += (PENDING_NET,)
BUYER = _uuid(0xF, 0x75)
for _c, _h in zip(GRANTED, ("lane_a", "lane_b", "lane_clear", "lane_replay", "lane_fresh", "lane_drift_p",
                            "lane_drift_c", "lane_stale", "lane_reverse", "lane_lost", "lane_race",
                            "lane_race_bank", "lane_pair", "lane_flip_race", "lane_flip_bank", "lane_drift_n",
                            "lane_map", "lane_junk", "lane_renew", "lane_deduct", "lane_once", "lane_free",
                            "lane_rawlog", "lane_feed_fail", "lane_dead", "lane_bad_body", "lane_retried", "lane_warm",
                            "lane_pending_net")):
    FAKE.add_creator(_c, _h, _h, f"{_h}@example.invalid")
    FAKE.add_fan(_c, BUYER, "buyer_fan", "Buyer Fan")

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
for _aid in (*GRANTED, UNGRANTED):
    account_registry.save_meta(_aid, {"id": _aid, "platform": "fanvue", "nickname": _aid})
for _c in GRANTED:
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


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_lane_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in (*GRANTED, UNGRANTED))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in (*GRANTED, UNGRANTED)])

asyncio.run(_seed())
HTTP = _harness.make_client().__enter__()
assert HTTP.post("/auth/login", json={"username": "fanvue_lane_owner", "password": "pw"}).status_code == 200


def _docs_sample(creator: str, source: str) -> str:
    FAKE.add_earning(creator, datetime.now(timezone.utc) - timedelta(minutes=10), source, 999, 799,
                     fan=BUYER, total=1099)
    return FAKE.creators[creator].earnings[-1]["transactionOrderId"]


ORDER_A = _docs_sample(A, "subscription")
ORDER_B = _docs_sample(B, "message")


@contextlib.contextmanager
def _banking(*kinds: str):
    real = fanvue_revenue.BANKING_SOURCES
    fanvue_revenue.BANKING_SOURCES = frozenset(kinds)
    try:
        yield
    finally:
        fanvue_revenue.BANKING_SOURCES = real


@contextlib.contextmanager
def _watch(creator: str, during=None):
    client = fanvue_backend.get_client(creator)
    seen: list[int] = []
    real_priority, real_earnings = client.api.priority, client.earnings

    def earnings(**kw):
        if during is not None:
            during()
        return real_earnings(**kw)

    client.api.priority = lambda: seen.append(real_priority()) or seen[-1]
    client.earnings = earnings
    start = len(FAKE.requests)
    frames: list[dict] = []
    real_broadcast = events.broadcast

    async def capture(event, **_kw):
        frames.append(event)
        return 1

    events.broadcast = capture
    out = {"priorities": seen, "frames": frames, "requests": lambda: [
        r for r in FAKE.requests[start:] if r["path"] == "/v1/insights/earnings"]}
    try:
        yield out
    finally:
        events.broadcast = real_broadcast
        client.api.priority = real_priority
        del client.earnings


async def _rows(creator: str) -> list[Transaction]:
    async with get_session() as s:
        return list((await s.execute(select(Transaction).where(Transaction.account_id == creator))).scalars())


async def _scan_stamp(creator: str):
    async with get_session() as s:
        row = await s.get(TransactionScanHistory, creator)
        return None if row is None else row.last_scan_at


def _iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[tuple[int, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append((record.levelno, record.getMessage()))


async def case_the_shipped_banking_set_banks_no_subscription_and_counts_it_unproven():
    assert fanvue_revenue.BANKING_SOURCES == frozenset({"ppv_message", "ppv_post", "tip"}), fanvue_revenue.BANKING_SOURCES
    lines = _Lines()
    lg = logging.getLogger("of-relay.fanvue_revenue")
    prior = lg.level
    lg.addHandler(lines)
    lg.setLevel(logging.INFO)
    try:
        with _watch(A) as w:
            CLOCK.next_window()
            await transaction_ingest.run_one_tick(A, mode="recent")
    finally:
        lg.removeHandler(lines)
        lg.setLevel(prior)
    assert await _rows(A) == [], "an unproven kind banked"
    assert fanvue_revenue.seen(A) == {"subscription:unproven": 1}, fanvue_revenue.seen(A)
    assert any("subscription:unproven" in m and lvl == logging.INFO for lvl, m in lines.lines), lines.lines
    assert fanvue_ids.lookup(A, "fan", BUYER) is None, "an unbanked row minted a fan alias"
    assert w["frames"] == [], w["frames"]


async def case_a_banked_kind_lands_one_ledger_row_through_dispatch():
    before = await _scan_stamp(A)
    with _banking("subscription"), _watch(A) as w:
        CLOCK.next_window()
        res = await transaction_ingest.run_one_tick(A, mode="recent")
    assert res["rows_inserted"] == 1, res
    rows = await _rows(A)
    assert len(rows) == 1, rows
    t = rows[0]
    fan = fanvue_ids.lookup(A, "fan", BUYER)
    assert fan is not None, "the buyer got no fan alias"
    assert (t.kind, t.amount_cents, t.net_cents, t.currency, t.status, t.source) == \
        ("subscription", 999, 799, "USD", "cleared", "ledger"), t.__dict__
    assert (t.fee_cents, t.vat_cents, t.message_id) == (None, None, None), t.__dict__
    assert (t.fan_id, t.provider_transaction_id) == (fan, ORDER_A), t.__dict__
    raw = json.loads(t.raw_json)["earning"]
    assert (raw["total"], raw["currency"], raw["user"]["uuid"]) == (1099, "USD", BUYER), raw
    async with get_session() as s:
        stub = await s.get(Fan, (A, fan))
    assert stub is not None and stub.source == "ledger" and stub.lifetime_spend_cents == 999, stub

    reqs = w["requests"]()
    assert len(reqs) == fanvue_revenue.decide.CALL_REQUESTS, reqs
    assert w["priorities"] == [P3] * len(reqs), w["priorities"]
    q = reqs[0]["query"]
    assert _iso(q["endDate"]) - _iso(q["startDate"]) == timedelta(hours=2), q
    assert abs(_iso(q["endDate"]) - datetime.now(timezone.utc)) < timedelta(minutes=1), q
    assert w["frames"] == [{"transaction_recorded": {
        "fan_id": fan, "kind": "subscription", "status": "cleared", "reason": "insert"}, "__account_id": A}], w["frames"]
    after = await _scan_stamp(A)
    assert after is not None and (before is None or after > before), (before, after)

    r = HTTP.get("/admin/stats/revenue", params={"account_id": A, "group_by": "kind", "include_net": "true"})
    assert r.status_code == 200, (r.status_code, r.text)
    got = r.json()["rows"]
    assert [(x["count"], x["total_cents"], x["net_cents"]) for x in got] == [(1, 999, 799)], got
    assert _sales_records(A) == [], "Employee reports never credit a subscription, on any Platform"


def _sales_records(creator: str) -> list[tuple]:
    r = HTTP.get("/admin/stats/sales-records", params={"account_id": creator})
    assert r.status_code == 200, (r.status_code, r.text)
    return [(x["tx_id"], x["gross_cents"], x["net_cents"], x["kind"], x["fan_id"], x["rule"], x["employee_id"])
            for x in r.json()["rows"]]


async def case_the_fast_poll_reaches_the_same_lane_under_the_tick_lock():
    held: list[bool] = []
    with _banking("ppv_message"), _watch(B, during=lambda: held.append(transaction_ingest._tick_locks[B].locked())) as w:
        res = await purchase_poll.run_fast_tick(B)
        again = await purchase_poll.run_fast_tick(B)
    assert (res["rows_inserted"], again["rows_inserted"]) == (1, 0), (res, again)
    assert held and all(held), held
    rows = await _rows(B)
    assert [(t.provider_transaction_id, t.amount_cents) for t in rows] == [(ORDER_B, 999)], rows
    assert w["priorities"] == [P3] * len(held), w["priorities"]
    fan = fanvue_ids.lookup(B, "fan", BUYER)
    async with get_session() as s:
        assert (await s.get(Fan, (B, fan))).lifetime_spend_cents == 999
    assert _sales_records(B) == [(rows[0].id, 999, 799, "ppv_message", fan, "unassigned", None)], _sales_records(B)


async def case_junk_rows_never_abort_the_tick_and_an_oversized_row_keeps_valid_raw():
    junk = [{"source": ["message"]}, {"transactionOrderStatus": {"x": 1}}, {"date": "9999-12-31T23:59:59-23:59"},
            {"transactionOrderId": ["order-x"]}, {"user": {"uuid": 7}}, {"gross": 2**63}]
    rows = []
    for patch in [*junk, {"note": "x" * 40_000, "tipContext": "y" * 40_000, "currency": ["z"] * 9_000}]:
        _docs_sample(B, "message")
        rows.append({**FAKE.creators[B].earnings.pop(), **patch})
    big = rows[-1]["transactionOrderId"]
    FAKE.fail(200, {"data": rows, "nextCursor": None}, path="/v1/insights/earnings")
    with _banking("ppv_message"):
        CLOCK.next_window()
        res = await transaction_ingest.run_one_tick(B, mode="recent")
    assert res["rows_inserted"] == 1, res
    assert fanvue_revenue.seen(B).get("malformed") == 6, fanvue_revenue.seen(B)
    t = next(t for t in await _rows(B) if t.provider_transaction_id == big)
    raw = json.loads(t.raw_json)
    assert raw["truncated"] is True and raw["earning"]["total"] == 1099 and "tipContext" not in raw["earning"] and "currency" not in raw["earning"], raw
    assert raw["earning"]["user"]["uuid"] == BUYER, raw


async def case_a_creator_with_no_grant_answers_no_session():
    start = len(FAKE.requests)
    CLOCK.next_window()
    res = await transaction_ingest.run_one_tick(UNGRANTED, mode="recent")
    assert res["error"] == "no_session", res
    assert await _rows(UNGRANTED) == []
    assert FAKE.requests[start:] == [], "a Creator with no grant reached Fanvue"


_BODY_MARK = "fanvue-body-marker-79"


class _AllLines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        self.text: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.text.append(self.format(record))


async def _supervise(creator: str) -> tuple[list[str], list[dict]]:
    root, lines, start = logging.getLogger(), _AllLines(), len(FAKE.requests)
    prior = root.level
    root.addHandler(lines)
    root.setLevel(logging.DEBUG)
    real = transaction_ingest.live_account_ids

    async def only():
        return [creator]

    transaction_ingest.live_account_ids = only
    try:
        await transaction_ingest.supervisor_cycle()
    finally:
        transaction_ingest.live_account_ids = real
        root.removeHandler(lines)
        root.setLevel(prior)
    return lines.text, [r for r in FAKE.requests[start:] if r["path"] == "/v1/insights/earnings"]


async def _health(creator: str) -> dict:
    r = HTTP.get("/admin/ingest/transactions/health")
    assert r.status_code == 200, (r.status_code, r.text)
    [row] = [a for a in r.json()["accounts"] if a["account_id"] == creator]
    return row


def _secrets(creator: str) -> list[str]:
    env = json.loads(fanvue_backend.session_path(creator).read_text())
    found: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, str) and len(v) >= 16:
            found.append(v)
    walk(env)
    lease = fanvue_backend.get_client(creator).api.grant_store.lease()
    return [*found, lease.token, _BODY_MARK, "rate_limited", "buyer_fan", BUYER]


async def case_a_failing_feed_counts_one_failure_per_tick_with_method_path_status_only_then_pauses():
    leaks = _secrets(FEED_FAIL)
    body = {"error": "rate_limited", "message": _BODY_MARK, "user": {"uuid": BUYER, "handle": "buyer_fan"}}
    unreachable = requests.ConnectionError(f"{_BODY_MARK} https://api.fanvue.com/v1/insights/earnings")
    for n, answer, status in ((1, 500, "500"), (2, unreachable, "None"), (3, 500, "500")):
        FAKE.fail(answer, body, path="/v1/insights/earnings")
        text, reqs = await _supervise(FEED_FAIL)
        assert len(reqs) == 1, (n, reqs)
        row = await _health(FEED_FAIL)
        assert row["consecutive_failures"] == n, (n, row)
        assert re.fullmatch(rf"\w+\('GET /v1/insights/earnings answered {status}'\)", row["last_error"]), row
        assert any(t.startswith("WARNING of-relay.fanvue_revenue fanvue_revenue_feed_failed") and f"status={status}" in t
                   for t in text), text
        assert not [t for t in text for leak in leaks if leak in t], "a token, body or fan identity reached the log"
        assert not [leak for leak in leaks if leak in row["last_error"]]
    assert (row["current_status"], row["tier"]) == ("paused", "red"), row
    assert row["paused_until"] is not None, row
    _, reqs = await _supervise(FEED_FAIL)
    assert reqs == [], "a paused Creator was ticked"
    assert await _rows(FEED_FAIL) == []


async def case_a_dead_grant_takes_the_reauth_path_and_pauses_like_fansly():
    import account_health

    leaks = _secrets(DEAD)
    FAKE.revoke(DEAD)
    raised = []
    try:
        CLOCK.next_window()
        await fanvue_revenue.run_one_tick(DEAD)
    except fanvue_backend.FanvueAuthDead as exc:
        raised.append(exc)
    [exc] = raised
    assert account_health.is_session_dead_error(exc), exc
    assert fanvue_backend.http_error(exc)[1] == {"detail": fanvue_backend.REAUTH_REQUIRED}
    for n in (1, 2, 3):
        text, reqs = await _supervise(DEAD)
        assert reqs == [], "a Dead grant still called the feed"
        row = await _health(DEAD)
        assert row["consecutive_failures"] == n and "FanvueAuthDead" in row["last_error"], (n, row)
        assert not [t for t in text for leak in leaks if leak in t], "a token reached the log"
    assert (row["current_status"], row["tier"]) == ("paused", "red"), row


_EARNINGS = "/v1/insights/earnings"


def _answer(body) -> None:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    FAKE._fails.append((_EARNINGS, _Response(200, raw=raw), False))


async def case_a_malformed_200_fails_the_tick_with_a_fixed_reason_and_never_banks():
    good = _row(BAD_BODY, "message")
    shapes = [({}, "malformed"), ({"data": None}, "malformed"), ({"data": {}}, "malformed"),
              ({"data": "x"}, "malformed"), ({"data": [good, None]}, "malformed"), ({"data": [good, 7]}, "malformed"),
              ([good], "malformed"), (f"<html>{_BODY_MARK}</html>".encode(), "invalid_json")]
    for body, reason in shapes:
        _answer(body)
        with _banking("ppv_message"):
            try:
                CLOCK.next_window()
                await fanvue_revenue.run_one_tick(BAD_BODY)
            except fanvue_backend.APIError as exc:
                got = repr(exc)
            else:
                got = "no failure"
        assert got == f"FanvueAPIError('GET {_EARNINGS} answered 200 {reason}')", (body, got)
    assert await _rows(BAD_BODY) == []


async def case_malformed_and_unparseable_feeds_each_count_one_failure_then_pause():
    leaks = _secrets(BAD_BODY)
    feeds = (([{"x": 1}], "malformed"), (b"{not json " + _BODY_MARK.encode(), "invalid_json"),
             ({"data": [None]}, "malformed"))
    for n, (body, reason) in enumerate(feeds, 1):
        _answer(body)
        text, reqs = await _supervise(BAD_BODY)
        assert len(reqs) == 1, (n, reqs)
        row = await _health(BAD_BODY)
        assert row["consecutive_failures"] == n, (n, row)
        assert row["last_error"] == f"FanvueAPIError('GET {_EARNINGS} answered 200 {reason}')", row
        assert not [t for t in text for leak in leaks if leak in t], text
    assert (row["current_status"], row["tier"]) == ("paused", "red"), row


async def case_a_retried_401_kills_the_grant_with_a_fixed_reason_not_the_body_code():
    leaks = [fanvue_backend.get_client(RETRIED).api.grant_store.lease().token, _BODY_MARK, "rate_limited"]
    FAKE.fail(401, {"error": "rate_limited", "message": _BODY_MARK}, path=_EARNINGS, times=2)
    text, _ = await _supervise(RETRIED)
    row = await _health(RETRIED)
    assert row["consecutive_failures"] == 1 and "FanvueAuthDead" in row["last_error"], row
    assert "unauthorized" in row["last_error"] and not [x for x in leaks if x in row["last_error"]], row
    assert any("is dead (unauthorized)" in t for t in text), text
    assert not [t for t in text for leak in leaks if leak in t], text


def _pending(creator: str, at: datetime, source: str = "subscription") -> dict:
    FAKE.add_earning(creator, at, source, 999, 799, fan=BUYER, total=1099)
    row = FAKE.creators[creator].earnings[-1]
    row["transactionOrderStatus"] = "pendingBalance"
    return row


async def _lifetime(creator: str) -> int | None:
    fan = fanvue_ids.lookup(creator, "fan", BUYER)
    async with get_session() as s:
        stub = None if fan is None else await s.get(Fan, (creator, fan))
    return None if stub is None else stub.lifetime_spend_cents


def _frame(creator: str, status: str, reason: str) -> dict:
    return {"transaction_recorded": {"fan_id": fanvue_ids.lookup(creator, "fan", BUYER), "kind": "subscription",
                                     "status": status, "reason": reason}, "__account_id": creator}


def _utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _tick(creator: str) -> dict:
    with _banking("subscription"):
        CLOCK.next_window()
        return await transaction_ingest.run_one_tick(creator, mode="recent")


def _restart() -> None:
    importlib.reload(fanvue_revenue)
    assert fanvue_revenue.seen(REPLAY) == {} and fanvue_revenue.BANKING_SOURCES == frozenset({"ppv_message", "ppv_post", "tip"})


async def case_a_pending_sale_clears_in_place_and_lifetime_rises_once():
    row = _pending(CLEAR, datetime.now(timezone.utc) - timedelta(minutes=10))
    with _watch(CLEAR) as w:
        first = await _tick(CLEAR)
    assert (first["rows_inserted"], first["rows_patched"]) == (1, 0), first
    [t] = await _rows(CLEAR)
    assert (t.status, t.cleared_at, t.amount_cents, t.net_cents) == ("pending", None, 999, 799), t.__dict__
    assert await _lifetime(CLEAR) == 999
    assert w["frames"] == [_frame(CLEAR, "pending", "insert")], w["frames"]
    r = HTTP.get("/admin/stats/revenue", params={"account_id": CLEAR, "group_by": "kind", "include_net": "true"})
    assert [(x["count"], x["total_cents"]) for x in r.json()["rows"]] == [(1, 999)], r.json()

    row["transactionOrderStatus"] = "availableForPayout"
    before = _utc()
    with _watch(CLEAR) as w:
        flip = await _tick(CLEAR)
    assert (flip["rows_inserted"], flip["rows_patched"]) == (0, 1), flip
    [c] = await _rows(CLEAR)
    assert (c.id, c.status, c.amount_cents, c.net_cents, c.provider_transaction_id) == \
        (t.id, "cleared", 999, 799, row["transactionOrderId"]), c.__dict__
    assert c.cleared_at is not None and before <= c.cleared_at <= _utc(), c.cleared_at
    assert json.loads(c.raw_json)["earning"]["transactionOrderStatus"] == "availableForPayout", c.raw_json
    assert await _lifetime(CLEAR) == 999, "the pending→cleared flip moved lifetime spend"
    assert w["frames"] == [_frame(CLEAR, "cleared", "status_flip")], w["frames"]

    row["transactionOrderStatus"] = "pendingBalance"
    with _watch(CLEAR) as w:
        again = await _tick(CLEAR)
    assert (again["rows_inserted"], again["rows_patched"]) == (0, 0), again
    [d] = await _rows(CLEAR)
    assert (d.status, d.cleared_at) == ("cleared", c.cleared_at), "a stale pending read moved a cleared row back"
    assert await _lifetime(CLEAR) == 999 and w["frames"] == [], w["frames"]


def _earned(creator: str) -> tuple:
    h = {"X-Account-Id": creator}
    stats = HTTP.get("/api/of/v2/payouts/stats", headers=h).json()["list"]["total"]["all"]
    chart = HTTP.get("/api/of/v2/earnings/chart", headers=h).json()["total"]
    return stats["total_gross"], stats["total_net"], chart["gross"], chart["total"], sum(
        p["count"] for p in chart["chartCount"])


async def case_a_warm_earnings_read_right_after_banking_shows_the_sale_and_its_clear_counts_once():
    assert _earned(WARM) == (0, 0, 0, 0, 0)
    row = _pending(WARM, datetime.now(timezone.utc) - timedelta(minutes=10))
    await _tick(WARM)
    assert _earned(WARM) == (9.99, 7.99, 9.99, 7.99, 1)
    row["transactionOrderStatus"] = "availableForPayout"
    await _tick(WARM)
    [t] = await _rows(WARM)
    assert t.status == "cleared", t.__dict__
    assert _earned(WARM) == (9.99, 7.99, 9.99, 7.99, 1)


async def case_re_reads_a_wake_and_restarts_leave_one_row_and_one_lifetime_bump():
    row = _pending(REPLAY, datetime.now(timezone.utc) - timedelta(minutes=5))
    results = [await _tick(REPLAY), await _tick(REPLAY)]
    with _banking("subscription"), _watch(REPLAY) as w:
        woke = await purchase_poll.poll_now(REPLAY)
    assert woke is not None and woke["error"] is None and w["requests"](), woke
    _restart()
    results.append(await _tick(REPLAY))
    assert [r["rows_inserted"] for r in results] + [woke["rows_inserted"]] == [1, 0, 0, 0], (results, woke)
    [t] = await _rows(REPLAY)
    assert t.status == "pending" and await _lifetime(REPLAY) == 999, (t.status, await _lifetime(REPLAY))

    row["transactionOrderStatus"] = "availableForPayout"
    _restart()
    flip = await _tick(REPLAY)
    assert (flip["rows_inserted"], flip["rows_patched"]) == (0, 1), "the clear was decided from lane memory"
    _restart()
    with _banking("subscription"):
        woke = await purchase_poll.poll_now(REPLAY)
    last = await _tick(REPLAY)
    assert (woke["rows_patched"], last["rows_inserted"], last["rows_patched"]) == (0, 0, 0), (woke, last)
    [c] = await _rows(REPLAY)
    assert (c.id, c.status) == (t.id, "cleared") and c.cleared_at is not None, c.__dict__
    assert await _lifetime(REPLAY) == 999, await _lifetime(REPLAY)
    async with get_session() as s:
        assert (await s.get(TransactionScanHistory, REPLAY)).rows_inserted_total == 1


async def case_frames_fire_on_insert_and_flip_only_inside_48h():
    now = datetime.now(timezone.utc)
    old, fresh = _pending(FRESH, now - timedelta(hours=49)), _pending(FRESH, now - timedelta(minutes=3))
    FAKE.fail(200, {"data": [fresh, old], "nextCursor": None}, path="/v1/insights/earnings")
    with _watch(FRESH) as w:
        first = await _tick(FRESH)
    assert first["rows_inserted"] == 2, first
    assert w["frames"] == [_frame(FRESH, "pending", "insert")], w["frames"]
    for r in (old, fresh):
        r["transactionOrderStatus"] = "availableForPayout"
    FAKE.fail(200, {"data": [fresh, old], "nextCursor": None}, path="/v1/insights/earnings")
    with _watch(FRESH) as w:
        flip = await _tick(FRESH)
    assert (flip["rows_inserted"], flip["rows_patched"]) == (0, 2), flip
    assert w["frames"] == [_frame(FRESH, "cleared", "status_flip")], w["frames"]
    assert sorted(t.status for t in await _rows(FRESH)) == ["cleared", "cleared"]
    assert await _lifetime(FRESH) == 2 * 999


async def _money(creator: str) -> tuple:
    [t] = await _rows(creator)
    return t.status, t.amount_cents, t.net_cents, await _lifetime(creator)


async def case_a_drifted_clear_banks_the_cleared_amount_in_either_order():
    at = datetime.now(timezone.utc) - timedelta(minutes=10)
    first = _pending(DRIFT_P, at)
    assert (await _tick(DRIFT_P))["rows_inserted"] == 1
    first.update(transactionOrderStatus="availableForPayout", gross=1099, net=879)
    flip = await _tick(DRIFT_P)
    assert (flip["rows_inserted"], flip["rows_patched"]) == (0, 1), flip
    assert fanvue_revenue.seen(DRIFT_P).get("amount_drift") == 1, fanvue_revenue.seen(DRIFT_P)

    late = _pending(DRIFT_C, at)
    late.update(transactionOrderStatus="availableForPayout", gross=1099, net=879)
    assert (await _tick(DRIFT_C))["rows_inserted"] == 1
    late.update(transactionOrderStatus="pendingBalance", gross=999, net=799)
    again = await _tick(DRIFT_C)
    assert (again["rows_inserted"], again["rows_patched"]) == (0, 0), again
    assert await _money(DRIFT_P) == await _money(DRIFT_C) == ("cleared", 1099, 879, 1099), \
        (await _money(DRIFT_P), await _money(DRIFT_C))
    assert _rollup(DRIFT_P) == _rollup(DRIFT_C) == [(1, 1099, 879)], (_rollup(DRIFT_P), _rollup(DRIFT_C))

    net_only = _pending(DRIFT_N, at)
    assert (await _tick(DRIFT_N))["rows_inserted"] == 1
    net_only.update(transactionOrderStatus="availableForPayout", net=850)
    assert (await _tick(DRIFT_N))["rows_patched"] == 1
    assert fanvue_revenue.seen(DRIFT_N).get("amount_drift") == 1, fanvue_revenue.seen(DRIFT_N)
    assert await _money(DRIFT_N) == ("cleared", 999, 850, 999) and _rollup(DRIFT_N) == [(1, 999, 850)], \
        (await _money(DRIFT_N), _rollup(DRIFT_N))


def _rollup(creator: str) -> list[tuple]:
    r = HTTP.get("/admin/stats/revenue", params={"account_id": creator, "group_by": "kind", "include_net": "true"})
    assert r.status_code == 200, (r.status_code, r.text)
    return [(x["count"], x["total_cents"], x["net_cents"]) for x in r.json()["rows"]]


async def case_a_concurrent_lower_flip_lands_once():
    rows = {}
    for c in (FLIP_RACE, FLIP_BANK):
        rows[c] = _pending(c, datetime.now(timezone.utc) - timedelta(minutes=10))
        assert (await _tick(c))["rows_inserted"] == 1
        rows[c].update(transactionOrderStatus="availableForPayout", gross=699, net=559)
    with _banking("subscription"):
        CLOCK.next_window()
        both = await asyncio.gather(*(transaction_ingest.run_one_tick(FLIP_RACE, mode="recent") for _ in range(2)))
        sales = fanvue_revenue._classify(FAKE.creators[FLIP_BANK].earnings)[0]
        w = fanvue_revenue.decide.Windows.first(datetime.now(timezone.utc))
        banked = await asyncio.gather(*(fanvue_revenue._bank(FLIP_BANK, sales, [], w, {}) for _ in range(2)))
    assert sorted(r["rows_patched"] for r in both) == [0, 1], both
    assert sorted(len(b) for b in banked) == [0, 1], banked
    for c in (FLIP_RACE, FLIP_BANK):
        assert await _money(c) == ("cleared", 699, 559, 699) and _rollup(c) == [(1, 699, 559)], \
            (c, await _money(c), _rollup(c))


async def case_a_flip_notice_is_dated_by_the_stored_sale():
    now = datetime.now(timezone.utc)
    row = _pending(STALE, now - timedelta(hours=49))
    FAKE.fail(200, {"data": [row], "nextCursor": None}, path="/v1/insights/earnings")
    assert (await _tick(STALE))["rows_inserted"] == 1
    row.update(transactionOrderStatus="availableForPayout", date=iso(now - timedelta(hours=1)))
    with _watch(STALE) as w:
        flip = await _tick(STALE)
    assert flip["rows_patched"] == 1 and w["frames"] == [], (flip, w["frames"])
    [t] = await _rows(STALE)
    assert now.replace(tzinfo=None) - t.occurred_at > timedelta(hours=48), t.occurred_at


async def case_a_reversal_or_negative_gross_never_banks_as_a_sale():
    at = datetime.now(timezone.utc) - timedelta(minutes=10)
    neg = {**_pending(REVERSE, at), "gross": -999, "net": -799, "total": -1099}
    rev = {**_pending(REVERSE, at), "reversedTransactionOrderId": neg["transactionOrderId"]}
    FAKE.creators[REVERSE].earnings.clear()
    FAKE.fail(200, {"data": [neg, rev], "nextCursor": None}, path="/v1/insights/earnings")
    res = await _tick(REVERSE)
    assert res["rows_inserted"] == 0 and fanvue_revenue.seen(REVERSE) == {"malformed": 2}, \
        (res, fanvue_revenue.seen(REVERSE))
    assert await _rows(REVERSE) == [] and await _lifetime(REVERSE) is None


async def case_a_scan_stamp_failure_never_drops_the_flip_notice():
    row = _pending(LOST, datetime.now(timezone.utc) - timedelta(minutes=10))
    assert (await _tick(LOST))["rows_inserted"] == 1
    row["transactionOrderStatus"] = "availableForPayout"
    real = fanvue_revenue.mark_scanned

    async def boom(*a, **k):
        raise RuntimeError("scan history down")

    fanvue_revenue.mark_scanned = boom
    try:
        with _banking("subscription"), _watch(LOST) as w:
            try:
                CLOCK.next_window()
                await fanvue_revenue.run_one_tick(LOST)
            except RuntimeError:
                pass
            else:
                raise AssertionError("mark_scanned failure was swallowed")
    finally:
        fanvue_revenue.mark_scanned = real
    assert w["frames"] == [_frame(LOST, "cleared", "status_flip")], w["frames"]
    assert (await _rows(LOST))[0].status == "cleared"


async def case_concurrent_ticks_and_banks_leave_one_row_and_one_bump():
    _pending(RACE, datetime.now(timezone.utc) - timedelta(minutes=10))
    with _banking("subscription"):
        CLOCK.next_window()
        both = await asyncio.gather(*(transaction_ingest.run_one_tick(RACE, mode="recent") for _ in range(2)))
    assert sorted(r["rows_inserted"] for r in both) == [0, 1], both
    assert len(await _rows(RACE)) == 1 and await _lifetime(RACE) == 999

    _pending(RACE_BANK, datetime.now(timezone.utc) - timedelta(minutes=10))
    with _banking("subscription"):
        sales = fanvue_revenue._classify(FAKE.creators[RACE_BANK].earnings)[0]
        w = fanvue_revenue.decide.Windows.first(datetime.now(timezone.utc))
        banked = await asyncio.gather(*(fanvue_revenue._bank(RACE_BANK, sales, [], w, {}) for _ in range(2)))
    assert sorted(len(b) for b in banked) == [0, 1], banked
    assert len(await _rows(RACE_BANK)) == 1 and await _lifetime(RACE_BANK) == 999


async def case_two_sales_from_one_new_buyer_sum_into_lifetime():
    at = datetime.now(timezone.utc) - timedelta(minutes=10)
    _pending(PAIR, at)
    FAKE.add_earning(PAIR, at + timedelta(minutes=1), "subscription", 500, 400, fan=BUYER, total=550)
    assert (await _tick(PAIR))["rows_inserted"] == 2
    assert sorted(t.amount_cents for t in await _rows(PAIR)) == [500, 999] and await _lifetime(PAIR) == 1499


_WRITES_TRANSACTIONS = re.compile(r"\bTransaction\(|insert\(\s*Transaction\b|update\(\s*Transaction\b|"
                                  r"INSERT\s+INTO\s+transactions|UPDATE\s+transactions", re.I)


def case_the_lane_is_the_only_fanvue_writer_of_transactions():
    files = [p for p in (*(_ROOT / "service").glob("*fanvue*.py"), *(_ROOT / "fanvue").rglob("*.py"))
             if "tests" not in p.parts and not p.name.startswith("test_")]
    writers = sorted(str(p.relative_to(_ROOT)) for p in files if _WRITES_TRANSACTIONS.search(p.read_text()))
    assert writers == ["service/fanvue_revenue.py"], writers


ALL_KINDS = ("subscription", "rebill", "ppv_message", "ppv_post", "tip", "tip_post")
_NO_FAN = {"user": None}
_EXP = {"experienceUuid": _uuid(0xE, 0x76), "experienceAppUuid": _uuid(0xF, 0x76)}

KIND_MAP = [
    ("subscription", {}, "subscription"),
    ("message", {"messageUuid": _uuid(0x10, 0x76)}, "ppv_message"),
    ("message", {"messageUuid": _uuid(0x11, 0x76), "messageType": "BROADCAST"}, "ppv_message"),
    ("message", {"messageUuid": _uuid(0x12, 0x76), "messageType": "AUTOMATED_NEW_SUBSCRIBER"}, "ppv_message"),
    ("post", {"postUuid": _uuid(0x13, 0x76)}, "ppv_post"),
    ("tip", {"tipContext": "post", "postUuid": _uuid(0x14, 0x76), "messageUuid": _uuid(0x15, 0x76)}, "tip_post"),
    ("tip", {"tipContext": "message", "messageUuid": _uuid(0x16, 0x76)}, "tip"),
    ("tip", {}, "tip"),
]

COUNTED = [
    ("renewal", _EXP, "renewal:experience"),
    ("renewal", {}, "renewal:untied"),
    ("mediaLink", {}, "mediaLink:unbanked"),
    ("giveaway", {}, "giveaway:unbanked"),
    ("checkoutLink", {}, "checkoutLink:unbanked"),
    ("fanExperience", _EXP, "fanExperience:unbanked"),
    ("appStore", {}, "appStore:unbanked"),
    ("referral", _NO_FAN, "referral:unbanked"),
    ("affiliate", _NO_FAN, "affiliate:unbanked"),
    ("giveaway", _NO_FAN, "giveaway:unbanked"),
    ("appRevenueShare", _NO_FAN, "appRevenueShare:unbanked"),
    ("earningsDeduction", {"gross": 0, "net": -799, "total": 0, "reversedTransactionOrderId": "order-gone"},
     "earningsDeduction:unbanked"),
    ("brandNewSource", {}, "brandNewSource:unbanked"),
    ("earningsDeduction", {"gross": 0, "net": 120, "total": 0}, "earningsDeduction:unbanked"),
    ("all", {}, "all:unbanked"),
    ("referral", {**_NO_FAN, "transactionOrderId": None}, "referral:unbanked"),
    ("affiliate", {**_NO_FAN, "transactionOrderStatus": "reserved"}, "affiliate:unbanked"),
    ("giveaway", {**_NO_FAN, "gross": 1.5, "date": None, "total": None}, "giveaway:unbanked"),
    ("earningsDeduction", {"transactionOrderId": "", "transactionOrderStatus": None, "net": "x"},
     "earningsDeduction:unbanked"),
]


def _row(creator: str, source: str, extra: dict | None = None) -> dict:
    FAKE.add_earning(creator, datetime.now(timezone.utc) - timedelta(minutes=10), source, 999, 799, fan=BUYER,
                     total=1099)
    row = FAKE.creators[creator].earnings.pop()
    return {**row, "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}", **(extra or {})}


async def _feed(creator: str, rows: list, banking=frozenset()) -> dict:
    FAKE.fail(200, {"data": rows, "nextCursor": None}, path="/v1/insights/earnings")
    with _banking(*banking):
        CLOCK.next_window()
        return await transaction_ingest.run_one_tick(creator, mode="recent")


@contextlib.contextmanager
def _log():
    lines = _Lines()
    lg = logging.getLogger("of-relay.fanvue_revenue")
    prior = lg.level
    lg.addHandler(lines)
    lg.setLevel(logging.INFO)
    try:
        yield lines.lines
    finally:
        lg.removeHandler(lines)
        lg.setLevel(prior)


def _seen_lines(lines: list) -> list[tuple[int, dict]]:
    return [(lvl, json.loads(m.split("counts=", 1)[1])) for lvl, m in lines if m.startswith("fanvue_revenue_seen")]


async def case_every_kind_map_row_banks_under_its_kind_when_that_kind_is_proven():
    for source, extra, kind in KIND_MAP:
        row = _row(MAP, source, extra)
        res = await _feed(MAP, [row], banking={kind})
        unresolved = {"link:no_message": 1} if extra.get("messageUuid") and kind in ("ppv_message", "tip", "tip_post") else {}
        assert res["rows_inserted"] == 1 and fanvue_revenue.seen(MAP) == unresolved, (source, extra, res,
                                                                                      fanvue_revenue.seen(MAP))
        [t] = [t for t in await _rows(MAP) if t.provider_transaction_id == row["transactionOrderId"]]
        assert (t.kind, t.amount_cents, t.net_cents, t.message_id) == (kind, 999, 799, None), (source, t.__dict__)
        others = frozenset(ALL_KINDS) - {kind}
        unproven = _row(MAP, source, extra)
        assert (await _feed(MAP, [unproven], banking=others))["rows_inserted"] == 0, (source, extra)
        assert fanvue_revenue.seen(MAP) == {f"{kind}:unproven": 1}, (source, extra, fanvue_revenue.seen(MAP))


async def case_every_other_source_is_counted_by_name_and_never_banks():
    before = await _lifetime(MAP)
    for source, extra, key in COUNTED:
        with _log() as lines:
            res = await _feed(MAP, [_row(MAP, source, extra)], banking=ALL_KINDS)
        assert res["rows_inserted"] == 0, (source, extra, res)
        assert fanvue_revenue.seen(MAP) == {key: 1}, (source, extra, fanvue_revenue.seen(MAP))
        assert _seen_lines(lines) == [(logging.INFO, {key: 1})], (source, lines)
    assert await _lifetime(MAP) == before, "a counted source moved lifetime spend"
    assert fanvue_ids.lookup(MAP, "fan", _uuid(0xE, 0x76)) is None


def _no_fan(source: str) -> dict:
    return {**_row(JUNK, source), "user": None}


async def case_pending_sale_with_unknown_net_is_counted_until_net_is_reported():
    from fanvue_earnings import chart, day_sums

    row = _row(PENDING_NET, "message", {"net": None, "transactionOrderStatus": "pendingBalance"})
    assert (await _feed(PENDING_NET, [row], banking={"ppv_message"}))["rows_inserted"] == 1
    [tx] = [t for t in await _rows(PENDING_NET) if t.provider_transaction_id == row["transactionOrderId"]]
    assert (tx.status, tx.amount_cents, tx.net_cents) == ("pending", 999, None)
    cells = day_sums(PENDING_NET, tx.occurred_at, None)
    figures = chart(cells, None, None)["total"]
    assert (figures["gross"], figures["total"], figures["chartCount"][0]["count"]) == (9.99, 0, 1)
    settled = {**row, "net": 799, "transactionOrderStatus": "availableForPayout"}
    assert (await _feed(PENDING_NET, [settled], banking={"ppv_message"}))["rows_patched"] == 1
    assert chart(day_sums(PENDING_NET, tx.occurred_at, None), None, None)["total"]["total"] == 7.99


async def case_each_malformed_shape_is_skipped_counted_and_logged_at_warning():
    good = _row(JUNK, "message")
    edge = {**_row(JUNK, "message"), "transactionOrderId": "o" * 64}
    shapes = {
        "float gross": {"gross": 999.5}, "string gross": {"gross": "999"}, "bool gross": {"gross": True},
        "null gross": {"gross": None}, "float net": {"net": 799.0}, "string net": {"net": "799"},
        "float total": {"total": 1099.5}, "missing total": {"total": None}, "bad date": {"date": "yesterday"},
        "no date": {"date": None}, "empty order id": {"transactionOrderId": ""},
        "65-char order id": {"transactionOrderId": "o" * 65}, "unknown status": {"transactionOrderStatus": "held"},
        "list source": {"source": ["message"]}, "huge source": {"source": "x" * 5000},
        "negative net": {"net": -1}, "net above gross": {"net": 1000},
    }
    junk = [{**_row(JUNK, "message"), **patch} for patch in shapes.values()]
    junk += [_no_fan(s) for s in ("subscription", "message", "post", "tip", "renewal")]
    junk += [{**_row(JUNK, "renewal", _EXP), "user": None}, {**_row(JUNK, "renewal"), "net": -5}]
    with _log() as lines:
        res = await _feed(JUNK, [good, *junk, edge], banking={"ppv_message"})
    assert res["rows_inserted"] == 2, res
    assert sorted(t.provider_transaction_id for t in await _rows(JUNK)) == \
        sorted([good["transactionOrderId"], "o" * 64])
    assert fanvue_revenue.seen(JUNK) == {"malformed": len(junk)}, (len(junk), fanvue_revenue.seen(JUNK))
    assert _seen_lines(lines) == [(logging.WARNING, {"malformed": len(junk)})], lines
    assert all(len(m) < 2000 for _, m in lines), "a junk source blew up the Seen log line"


async def case_every_renewal_without_a_join_counts_untied_even_after_a_banked_subscription():
    sub = _row(RENEW, "subscription")
    assert (await _feed(RENEW, [sub], banking=ALL_KINDS))["rows_inserted"] == 1
    renewals = [_row(RENEW, "renewal"), _row(RENEW, "renewal"), _row(RENEW, "renewal", _EXP)]
    res = await _feed(RENEW, [*renewals, sub], banking=ALL_KINDS)
    assert res["rows_inserted"] == 0, res
    assert fanvue_revenue.seen(RENEW) == {"renewal:untied": 2, "renewal:experience": 1}, fanvue_revenue.seen(RENEW)
    assert [(t.kind, t.provider_transaction_id) for t in await _rows(RENEW)] == \
        [("subscription", sub["transactionOrderId"])]
    assert await _lifetime(RENEW) == 999


async def case_an_earnings_deduction_naming_a_sale_is_counted_not_applied():
    sale = _row(DEDUCT, "message", {"transactionOrderStatus": "pendingBalance"})
    assert (await _feed(DEDUCT, [sale], banking={"ppv_message"}))["rows_inserted"] == 1
    take = _row(DEDUCT, "earningsDeduction", {"gross": 0, "net": -799, "total": 0,
                                              "reversedTransactionOrderId": sale["transactionOrderId"]})
    release = {**take, "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}", "net": 799}
    res = await _feed(DEDUCT, [take, release, sale], banking=ALL_KINDS)
    assert (res["rows_inserted"], res["rows_patched"]) == (0, 0), res
    assert fanvue_revenue.seen(DEDUCT) == {"earningsDeduction:unbanked": 2}, fanvue_revenue.seen(DEDUCT)
    [t] = await _rows(DEDUCT)
    assert (t.provider_transaction_id, t.status, t.amount_cents, t.net_cents) == \
        (sale["transactionOrderId"], "pending", 999, 799), t.__dict__
    assert await _lifetime(DEDUCT) == 999


async def case_an_unchanged_seen_counter_logs_once_and_a_change_logs_again():
    rows = [_row(ONCE, "mediaLink"), _row(ONCE, "renewal")]
    with _log() as lines:
        await _feed(ONCE, rows)
        await _feed(ONCE, rows)
        await _feed(ONCE, [*rows, {**rows[1], "date": "nope"}])
        await _feed(ONCE, [*rows, {**rows[1], "date": "nope"}])
        await _feed(ONCE, rows)
    base = {"mediaLink:unbanked": 1, "renewal:untied": 1}
    assert _seen_lines(lines) == [(logging.INFO, base), (logging.WARNING, {**base, "malformed": 1}),
                                  (logging.INFO, base)], lines



FREE_ROWS = [("subscription", "subscription:free"), ("message", "ppv_message:free"), ("post", "ppv_post:free"),
             ("tip", "tip:free")]


async def case_a_free_fan_paid_row_is_counted_free_and_never_banks_or_announces():
    for source, key in FREE_ROWS:
        row = _row(FREE, source, {"gross": 0, "net": 0, "total": 0})
        with _watch(FREE) as w:
            res = await _feed(FREE, [row], banking=ALL_KINDS)
        assert res["rows_inserted"] == 0 and fanvue_revenue.seen(FREE) == {key: 1}, (source, res,
                                                                                    fanvue_revenue.seen(FREE))
        assert w["frames"] == [], (source, w["frames"])
    assert await _rows(FREE) == [] and await _lifetime(FREE) is None


def _unproven_lines(lines: list) -> list[str]:
    return [m for lvl, m in lines if m.startswith("fanvue_revenue_unproven") and lvl == logging.INFO]


async def case_an_unproven_row_logs_its_raw_row_once_with_ids_only():
    row = _row(RAWLOG, "message", {"messageUuid": _uuid(0x20, 0x76), "messageType": "m" * 40_000})
    row["user"] = {**row["user"], "email": "buyer@example.invalid"}
    with _log() as lines:
        await _feed(RAWLOG, [row])
        await _feed(RAWLOG, [row])
    [line] = _unproven_lines(lines)
    assert row["transactionOrderId"] in line and _uuid(0x20, 0x76) in line and " fan=" in line, line
    assert BUYER not in line, "a fan uuid reached the unproven log"
    assert "buyer@example.invalid" not in line and "buyer_fan" not in line and "Buyer Fan" not in line, line
    assert len(line) < 2000, len(line)
    other = _row(RAWLOG, "message")
    with _log() as lines:
        await _feed(RAWLOG, [row, other])
    [line] = _unproven_lines(lines)
    assert other["transactionOrderId"] in line, line


_harness.run()
