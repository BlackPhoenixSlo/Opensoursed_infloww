#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_windows_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"w" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import importlib  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction, User, UserAccount  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fake_fanvue_base import _Response  # noqa: E402
from fanvue_client import P3  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
CAP, BUSY, ROTATE, GAP, REJECT, RESTART, POISON, SPLIT, HOLE, LOOP, BATCH = (_uuid(n, 0x78) for n in range(1, 12))
GRANTED = (CAP, BUSY, ROTATE, GAP, REJECT, RESTART, POISON, SPLIT, HOLE, LOOP, BATCH)
BUYER = _uuid(0xF, 0x78)
for _c in GRANTED:
    _h = f"windows_{_c[-2:]}"
    FAKE.add_creator(_c, _h, _h, f"{_h}@example.invalid")
    FAKE.add_fan(_c, BUYER, "buyer_fan", "Buyer Fan")

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
for _c in GRANTED:
    account_registry.save_meta(_c, {"id": _c, "platform": "fanvue", "nickname": _c})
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
        owner = User(id=uuid.uuid4().hex, username="fanvue_windows_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in GRANTED)])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in GRANTED])

asyncio.run(_seed())

_EARNINGS = "/v1/insights/earnings"
_SPANS = {timedelta(hours=2): "recent", timedelta(days=1): "backfill"}


def _t0() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _at(q: dict, key: str) -> datetime:
    return datetime.fromisoformat(q[key].replace("Z", "+00:00"))


def _tag(q: dict) -> tuple:
    if "transactionOrderIds" in q:
        return "by_id", q.get("cursor")
    return _SPANS.get(_at(q, "endDate") - _at(q, "startDate"), "trailing"), q.get("cursor")


@contextlib.contextmanager
def _clock(at: datetime):
    fanvue_revenue._utcnow = lambda: at
    try:
        yield
    finally:
        fanvue_revenue._utcnow = lambda: datetime.now(timezone.utc)


async def _call(creator: str, at: datetime, banking: frozenset = frozenset()) -> tuple[dict, list[dict]]:
    client = fanvue_backend.get_client(creator)
    seen: list[int] = []
    real_priority = client.api.priority
    client.api.priority = lambda: seen.append(real_priority()) or seen[-1]
    start = len(FAKE.requests)
    real = fanvue_revenue.BANKING_SOURCES
    fanvue_revenue.BANKING_SOURCES = banking
    try:
        with _clock(at):
            CLOCK.next_window()
            res = await transaction_ingest.run_one_tick(creator, mode="recent")
    finally:
        fanvue_revenue.BANKING_SOURCES = real
        client.api.priority = real_priority
    reqs = [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]
    assert seen == [P3] * len(reqs), (seen, reqs)
    return res, reqs


def _rows_at(creator: str, at: datetime, n: int, source: str = "message", status: str = "availableForPayout"):
    rows = []
    for i in range(n):
        FAKE.add_earning(creator, at - timedelta(seconds=i), source, 999, 799, fan=BUYER, total=1099)
        rows.append(FAKE.creators[creator].earnings[-1])
        rows[-1]["transactionOrderStatus"] = status
    return rows


async def _held(creator: str) -> list[Transaction]:
    async with get_session() as s:
        return list((await s.execute(select(Transaction).where(Transaction.account_id == creator))).scalars())


async def _lifetime(creator: str) -> int | None:
    fan = fanvue_ids.lookup(creator, "fan", BUYER)
    async with get_session() as s:
        stub = None if fan is None else await s.get(Fan, (creator, fan))
    return None if stub is None else stub.lifetime_spend_cents


def _restart() -> None:
    importlib.reload(fanvue_revenue)
    assert fanvue_revenue._windows == {}


async def case_windows_go_in_order_five_requests_a_call_and_an_unfinished_window_resumes_by_cursor():
    t0 = _t0()
    _rows_at(CAP, t0 - timedelta(hours=30), 160)
    first, reqs = await _call(CAP, t0)
    assert first["error"] is None, first
    assert [_tag(q) for q in reqs] == [("recent", None), ("trailing", None), ("trailing", "50"),
                                       ("trailing", "100"), ("trailing", "150")], reqs
    assert (_at(reqs[0], "startDate"), _at(reqs[0], "endDate")) == (t0 - timedelta(hours=2), t0), reqs[0]
    assert (_at(reqs[1], "startDate"), _at(reqs[1], "endDate")) == (t0 - timedelta(days=7), t0), reqs[1]
    assert all(str(q["size"]) == "50" for q in reqs), reqs

    _, reqs = await _call(CAP, t0)
    assert [_tag(q) for q in reqs] == [("recent", None), ("backfill", None), ("backfill", None),
                                       ("backfill", "50"), ("backfill", "100")], reqs
    day1, day2 = reqs[1], reqs[2]
    assert (_at(day1, "startDate"), _at(day1, "endDate")) == (t0 - timedelta(days=1), t0), day1
    assert (_at(day2, "startDate"), _at(day2, "endDate")) == (t0 - timedelta(days=2), t0 - timedelta(days=1)), day2
    assert all((q["startDate"], q["endDate"]) == (day2["startDate"], day2["endDate"]) for q in reqs[3:]), reqs

    _, reqs = await _call(CAP, t0)
    assert [_tag(q) for q in reqs] == [("recent", None), ("backfill", "150"), ("backfill", None),
                                       ("backfill", None), ("backfill", None)], reqs
    assert (reqs[1]["startDate"], reqs[1]["endDate"]) == (day2["startDate"], day2["endDate"]), reqs[1]
    assert [_at(q, "endDate") for q in reqs[2:]] == [t0 - timedelta(days=d) for d in (2, 3, 4)], reqs


async def case_a_busy_two_hour_window_still_lets_old_pending_the_trailing_walk_and_the_backfill_advance():
    t0 = _t0()
    [old] = _rows_at(BUSY, t0 - timedelta(days=8, minutes=10), 1, "subscription", "pendingBalance")
    await _call(BUSY, t0 - timedelta(days=8), frozenset({"subscription"}))
    [t] = await _held(BUSY)
    assert t.status == "pending", t.__dict__
    _restart()
    old["transactionOrderStatus"] = "availableForPayout"
    _rows_at(BUSY, t0 - timedelta(hours=1), 130)

    res, reqs = await _call(BUSY, t0, frozenset({"subscription"}))
    assert [_tag(q) for q in reqs] == [("by_id", None), ("recent", None), ("recent", "50"), ("trailing", None),
                                       ("trailing", "50")], reqs
    assert reqs[0]["transactionOrderIds"] == old["transactionOrderId"], reqs[0]
    assert "startDate" not in reqs[0] and "endDate" not in reqs[0], reqs[0]
    assert (res["rows_inserted"], res["rows_patched"]) == (0, 1), res
    [c] = await _held(BUSY)
    assert (c.id, c.status) == (t.id, "cleared") and c.cleared_at is not None, c.__dict__
    assert await _lifetime(BUSY) == 999

    later = t0 + timedelta(seconds=60)
    _, reqs = await _call(BUSY, later, frozenset({"subscription"}))
    assert [_tag(q) for q in reqs] == [("recent", "100"), ("recent", None), ("trailing", "100"),
                                       ("backfill", None), ("backfill", "50")], reqs
    assert _at(reqs[0], "endDate") == t0 and _at(reqs[1], "endDate") == later, reqs
    assert _at(reqs[3], "endDate") == t0, reqs[3]


async def case_pending_rows_older_than_seven_days_refresh_by_id_100_at_a_time_every_900_s():
    t0 = _t0()
    rows = _rows_at(ROTATE, t0 - timedelta(days=8, minutes=10), 101, "subscription", "pendingBalance")
    [young] = _rows_at(ROTATE, t0 - timedelta(days=6), 1, "subscription", "pendingBalance")
    [done] = _rows_at(ROTATE, t0 - timedelta(days=8, minutes=20), 1, "subscription")
    await _call(ROTATE, t0 - timedelta(days=8), frozenset({"subscription"}))
    assert len(await _held(ROTATE)) == 102
    _restart()
    sent = []
    for s in (0, 60, 120, 960, 1020):
        _, reqs = await _call(ROTATE, t0 + timedelta(seconds=s), frozenset({"subscription"}))
        sent.append([(q["transactionOrderIds"].split(","), q.get("cursor")) for q in reqs if _tag(q)[0] == "by_id"])
    assert [[(len(ids), cur) for ids, cur in got] for got in sent] == \
        [[(100, None)], [(100, "50")], [(1, None)], [], [(100, None)]], sent
    first = sent[0][0][0]
    assert sent[1][0][0] == first and set(sent[4][0][0]) == set(first), "the id set moved mid-query or never restarted"
    assert set(first) | set(sent[2][0][0]) == {r["transactionOrderId"] for r in rows}, "a pending row was skipped"
    held = {t.provider_transaction_id: t.status for t in await _held(ROTATE)}
    assert held[young["transactionOrderId"]] == "pending", held
    assert not [ids for got in sent for ids, _ in got if young["transactionOrderId"] in ids], "a young row went by id"
    assert not [ids for got in sent for ids, _ in got if done["transactionOrderId"] in ids], "a cleared row went by id"

    await _call(ROTATE, t0 + timedelta(seconds=1080), frozenset({"subscription"}))
    async with get_session() as s:
        [last] = [t for t in (await s.execute(select(Transaction).where(
            Transaction.provider_transaction_id == sent[2][0][0][0]))).scalars()]
        last.status = "cleared"
    by_id = []
    for s in (1140, 1200, 2040):
        _, reqs = await _call(ROTATE, t0 + timedelta(seconds=s), frozenset({"subscription"}))
        by_id.append([len(q["transactionOrderIds"].split(",")) for q in reqs if _tag(q)[0] == "by_id"])
    assert by_id == [[], [], [100]], "a sweep with nothing past its key did not end and wait 900 s"


async def case_a_creator_whose_last_walk_ended_10_days_ago_walks_back_10_days_capped_at_90():
    t0 = _t0()
    _, reqs = await _call(GAP, t0)
    assert [_tag(q) for q in reqs][:2] == [("recent", None), ("trailing", None)], reqs

    gone = t0 + timedelta(days=10)
    _, reqs = await _call(GAP, gone)
    [walk] = [q for q in reqs if _tag(q)[0] == "trailing"]
    assert (_at(walk, "startDate"), _at(walk, "endDate")) == (t0, gone), walk

    soon = gone + timedelta(seconds=899)
    _, reqs = await _call(GAP, soon)
    assert [q for q in reqs if _tag(q)[0] == "trailing"] == [], "the walk ran before 900 s"
    due = gone + timedelta(seconds=900)
    _, reqs = await _call(GAP, due)
    [walk] = [q for q in reqs if _tag(q)[0] == "trailing"]
    assert _at(walk, "startDate") == due - timedelta(days=7), walk

    far = due + timedelta(days=200)
    _, reqs = await _call(GAP, far)
    [walk] = [q for q in reqs if _tag(q)[0] == "trailing"]
    assert (_at(walk, "startDate"), _at(walk, "endDate")) == (far - timedelta(days=90), far), walk


async def case_a_rejected_cursor_restarts_its_window_and_a_plain_4xx_still_fails_the_tick():
    t0 = _t0()
    _rows_at(REJECT, t0 - timedelta(hours=1), 120)
    _, first = await _call(REJECT, t0)
    assert [_tag(q) for q in first][:2] == [("recent", None), ("recent", "50")], first

    FAKE.fail(400, {"error": "invalid_cursor"}, path=_EARNINGS)
    res, reqs = await _call(REJECT, t0)
    assert res["error"] is None, res
    assert [_tag(q) for q in reqs][:2] == [("recent", "100"), ("recent", None)], reqs
    assert (reqs[1]["startDate"], reqs[1]["endDate"]) == (first[0]["startDate"], first[0]["endDate"]), reqs
    assert len(reqs) == 5, reqs

    for status, tries in ((429, 2), (403, 1)):
        FAKE.fail(status, {"error": "nope"}, path=_EARNINGS, times=tries)
        start = len(FAKE.requests)
        try:
            with _clock(t0):
                CLOCK.next_window()
                await fanvue_revenue.run_one_tick(REJECT)
        except fanvue_backend.APIError as exc:
            assert exc.status == status, exc
        else:
            raise AssertionError(f"a {status} on a cursor was taken as a rejected cursor")
        sent = [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]
        assert [_tag(q) for q in sent] == [("recent", "50")] * tries, sent

    _, reqs = await _call(REJECT, t0)
    assert [_tag(q) for q in reqs][:2] == [("recent", "50"), ("recent", "100")], reqs
    FAKE.fail(400, {"error": "bad_request"}, path=_EARNINGS)
    start = len(FAKE.requests)
    try:
        with _clock(t0 + timedelta(seconds=60)):
            CLOCK.next_window()
            await fanvue_revenue.run_one_tick(REJECT)
    except fanvue_backend.APIError as exc:
        assert exc.status == 400, exc
    else:
        raise AssertionError("a 400 without a cursor did not fail the tick")
    sent = [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]
    assert [_tag(q) for q in sent] == [("recent", None)], sent


@contextlib.contextmanager
def _warnings():
    lines: list[str] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = lambda r: lines.append(r.getMessage())
    lg = logging.getLogger("of-relay.fanvue_revenue")
    lg.addHandler(handler)
    try:
        yield lines
    finally:
        lg.removeHandler(handler)


async def case_a_by_id_4xx_drops_that_query_and_the_other_windows_still_run():
    t0 = _t0()
    _rows_at(POISON, t0 - timedelta(days=8, minutes=10), 1, "subscription", "pendingBalance")
    await _call(POISON, t0 - timedelta(days=8), frozenset({"subscription"}))
    _restart()
    FAKE.fail(400, {"error": "invalid_transaction_order_ids"}, path=_EARNINGS)
    with _warnings() as lines:
        res, reqs = await _call(POISON, t0, frozenset({"subscription"}))
    assert res["error"] is None, res
    assert [_tag(q) for q in reqs] == [("by_id", None), ("recent", None), ("trailing", None), ("backfill", None),
                                       ("backfill", None)], reqs
    assert any(m.startswith("fanvue_revenue_by_id_dropped") and "status=400" in m for m in lines), lines
    _, reqs = await _call(POISON, t0 + timedelta(seconds=60), frozenset({"subscription"}))
    assert "by_id" not in [_tag(q)[0] for q in reqs], reqs
    _, reqs = await _call(POISON, t0 + timedelta(seconds=900), frozenset({"subscription"}))
    assert _tag(reqs[0]) == ("by_id", None), reqs


async def case_a_cyclic_cursor_restarts_without_spending_the_rest_of_the_tick():
    t0 = _t0()
    _restart()
    try:
        FAKE.fail(200, {"data": [], "nextCursor": "again"}, path=_EARNINGS, times=3)
        _, reqs = await _call(CAP, t0)
        assert [_tag(q) for q in reqs][:4] == [
            ("recent", None), ("recent", "again"), ("trailing", None), ("trailing", "again")], reqs
        assert fanvue_revenue._windows[CAP].open["recent"].cursor is None
        assert fanvue_revenue.seen(CAP)["cursor:cycle"] == 1
    finally:
        _restart()


async def case_a_second_cycle_cannot_skip_a_narrow_trailing_window():
    decide = fanvue_revenue.decide
    t0 = _t0()
    start = t0 - timedelta(milliseconds=750)
    _restart()
    try:
        w = fanvue_revenue._windows[CAP] = decide.Windows.first(t0)
        w.walked_to = start
        w.open["trailing"] = decide.Walk(start, t0, cursor="again", rejects=1, cursors=frozenset({"again"}))
        FAKE.fail(200, {"data": [], "nextCursor": "again"}, path=_EARNINGS, times=3)
        await _call(CAP, t0)
        assert w.walked_to == start and w.walked_at is None, w
        assert w.open["trailing"].bounds == (start, t0)
        assert w.open["trailing"].cursor is None, w.open["trailing"]
    finally:
        _restart()


async def case_a_trailing_window_that_cycles_only_when_broad_is_split_until_it_completes():
    decide = fanvue_revenue.decide
    t0 = _t0()
    real = FAKE._earnings

    def broad_cycles(c, q):
        if _at(q, "endDate") - _at(q, "startDate") > timedelta(days=2):
            return _Response(200, {"data": [], "nextCursor": "7"})
        return real(c, q)

    _restart()
    try:
        w = fanvue_revenue._windows[CAP] = decide.Windows.first(t0)
        w.walked_to = t0 - timedelta(days=7)
        FAKE._earnings = broad_cycles
        trailing = []
        for tick in range(12):
            _, reqs = await _call(CAP, t0 + timedelta(seconds=tick))
            trailing += [(q["startDate"], q["endDate"]) for q in reqs if _tag(q) == ("trailing", None)]
        assert "trailing" not in w.open and w.walked_to == t0 and w.walked_at is not None, (w.open, w.walked_to)
        assert len(trailing) >= 6 and len(set(trailing)) == len(trailing), trailing
    finally:
        FAKE.__dict__.pop("_earnings", None)
        _restart()


def _cycling(when):
    real = FAKE._earnings

    def answer(c, q):
        return _Response(200, {"data": [], "nextCursor": "again"}) if when(q) else real(c, q)
    return answer


async def case_a_by_id_cursor_that_always_cycles_is_asked_twice_then_frees_the_slot():
    decide = fanvue_revenue.decide
    t0 = _t0()
    _restart()
    try:
        w = fanvue_revenue._windows[CAP] = decide.Windows.first(t0)
        w.woken = {"w1": False}
        FAKE._earnings = _cycling(lambda q: "transactionOrderIds" in q)
        asked = []
        for tick in range(5):
            if tick == 4:
                w.woken["w2"] = False
            _, reqs = await _call(CAP, t0 + timedelta(seconds=tick))
            asked += [(q["transactionOrderIds"], q.get("cursor")) for q in reqs if _tag(q)[0] == "by_id"]
        assert asked == [("w1", None), ("w1", "again"), ("w1", None), ("w1", "again"), ("w2", None)], asked
    finally:
        FAKE.__dict__.pop("_earnings", None)
        _restart()


async def case_a_pending_order_whose_cursor_always_cycles_is_not_asked_again_after_the_cooldown():
    t0 = _t0()
    [row] = _rows_at(LOOP, t0 - timedelta(days=8, minutes=10), 1, "subscription", "pendingBalance")
    await _call(LOOP, t0 - timedelta(days=8), frozenset({"subscription"}))
    _restart()
    try:
        FAKE._earnings = _cycling(lambda q: "transactionOrderIds" in q)
        asked = []
        for s in (0, 1, 2, 3, 1000, 2000):
            _, reqs = await _call(LOOP, t0 + timedelta(seconds=s), frozenset({"subscription"}))
            asked += [(s, q.get("cursor")) for q in reqs if _tag(q)[0] == "by_id"]
        assert asked == [(0, None), (1, "again"), (2, None), (3, "again")], asked
        assert row["transactionOrderId"] in fanvue_revenue._windows[LOOP].abandoned
    finally:
        FAKE.__dict__.pop("_earnings", None)
        _restart()


async def case_a_two_order_batch_that_cycles_is_halved_and_only_the_cycling_order_is_abandoned_for_a_day():
    decide = fanvue_revenue.decide
    t0 = _t0()
    rows = _rows_at(BATCH, t0 - timedelta(days=8, minutes=10), 2, "subscription", "pendingBalance")
    await _call(BATCH, t0 - timedelta(days=8), frozenset({"subscription"}))
    bad, good = sorted(r["transactionOrderId"] for r in rows)
    _restart()
    try:
        FAKE._earnings = _cycling(lambda q: bad in q.get("transactionOrderIds", ""))
        asked = []
        for s in range(12):
            _, reqs = await _call(BATCH, t0 + timedelta(seconds=s), frozenset({"subscription"}))
            asked += [q["transactionOrderIds"] for q in reqs if _tag(q)[0] == "by_id"]
        w = fanvue_revenue._windows[BATCH]
        assert set(w.abandoned) == {bad} and good in asked, (w.abandoned, asked)
        later = t0 + decide.ABANDONED_FOR + timedelta(hours=1)
        _, reqs = await _call(BATCH, later, frozenset({"subscription"}))
        assert [q["transactionOrderIds"] for q in reqs if _tag(q)[0] == "by_id"] == [f"{bad},{good}"], reqs
    finally:
        FAKE.__dict__.pop("_earnings", None)
        _restart()


async def case_a_cycle_after_the_cursor_moved_past_the_retried_pages_gets_its_own_retry():
    decide = fanvue_revenue.decide
    t0 = _t0()
    start = t0 - timedelta(milliseconds=750)
    w = decide.Windows.first(t0)
    w.open["trailing"] = decide.Walk(start, t0)
    decide.answered(w, "trailing", t0, "a")
    assert decide.cycled(w, "trailing", t0) == "cursor_cycle"
    decide.answered(w, "trailing", t0, "a")
    assert w.open["trailing"].cycles == 1
    decide.answered(w, "trailing", t0, "b")
    assert decide.cycled(w, "trailing", t0) == "cursor_cycle"
    decide.answered(w, "trailing", t0, "a")
    decide.answered(w, "trailing", t0, "b")
    assert decide.cycled(w, "trailing", t0) == "cycle_abandoned" and "trailing" not in w.open, w.open
    w.open["backfill"] = decide.Walk(start, t0, piece=(t0 - timedelta(milliseconds=250), t0), cycles=1)
    decide.answered(w, "backfill", t0, None)
    assert w.open["backfill"].cycles == 0, w.open["backfill"]


async def case_a_narrow_window_that_always_cycles_is_abandoned_after_one_retry():
    decide = fanvue_revenue.decide
    t0 = _t0()
    start = t0 - timedelta(milliseconds=750)
    _restart()
    try:
        w = fanvue_revenue._windows[CAP] = decide.Windows.first(t0)
        w.walked_to = start
        w.open["trailing"] = decide.Walk(start, t0)
        FAKE._earnings = _cycling(lambda q: "transactionOrderIds" not in q and _tag(q)[0] == "trailing")
        asked = []
        for tick in range(4):
            _, reqs = await _call(CAP, t0 + timedelta(seconds=tick))
            asked += [q.get("cursor") for q in reqs if _tag(q)[0] == "trailing"]
        assert asked[:4] == [None, "again", None, "again"] and "trailing" not in w.open, (asked, w.open)
        assert w.walked_to == t0, w.walked_to
    finally:
        FAKE.__dict__.pop("_earnings", None)
        _restart()


async def case_a_cursor_rejected_every_time_splits_its_window_and_the_backfill_still_advances():
    t0 = _t0()
    _rows_at(SPLIT, t0 - timedelta(days=3), 160)
    FAKE.rejected_cursors = frozenset({"100"})
    calls, ends = [], []
    try:
        with _warnings() as lines:
            for i in range(80):
                w = fanvue_revenue._windows.get(SPLIT)
                ends.append(None if w is None else w.backfill_end)
                _, reqs = await _call(SPLIT, t0 + timedelta(seconds=i), frozenset({"ppv_message"}))
                calls.append(reqs)
                if len(await _held(SPLIT)) == 160 and "trailing" not in fanvue_revenue._windows[SPLIT].open:
                    break
    finally:
        FAKE.rejected_cursors = frozenset()
    w = fanvue_revenue._windows[SPLIT]
    assert len(await _held(SPLIT)) == 160, (len(calls), len(await _held(SPLIT)))
    assert any(m.startswith("fanvue_revenue_window_split") for m in lines), lines
    assert all(len(reqs) <= 5 for reqs in calls), calls
    starved = [i for i, (reqs, end) in enumerate(zip(calls, ends)) if i and end > w.floor and not any(
        _at(q, "endDate") <= end and _at(q, "startDate") >= end - timedelta(days=1) for q in reqs)]
    assert not starved, [calls[i] for i in starved]
    assert ends[1:] == sorted(ends[1:], reverse=True) and ends[-1] < t0 - timedelta(days=10), (len(calls), ends[-1])


async def case_a_lane_failing_for_over_7_days_walks_back_to_its_first_tick():
    t0 = _t0()
    FAKE.fail(400, {"error": "bad_request"}, path=_EARNINGS)
    try:
        with _clock(t0):
            CLOCK.next_window()
            await fanvue_revenue.run_one_tick(HOLE)
    except fanvue_backend.APIError:
        pass
    else:
        raise AssertionError("the injected 400 did not fail the first call")
    later = t0 + timedelta(days=10)
    _, reqs = await _call(HOLE, later)
    [walk] = [q for q in reqs if _tag(q)[0] == "trailing"]
    assert (_at(walk, "startDate"), _at(walk, "endDate")) == (t0, later), walk


async def _backfill_pass(at: datetime) -> tuple[list[dict], int]:
    days: list[dict] = []
    inserted = 0
    for _ in range(40):
        res, reqs = await _call(RESTART, at, frozenset({"subscription"}))
        inserted += res["rows_inserted"]
        if [_tag(q) for q in reqs] == [("recent", None)]:
            return days, inserted
        days += [q for q in reqs if _tag(q)[0] == "backfill"]
    raise AssertionError("the backfill never reached its floor")


async def case_a_restart_re_walks_the_90_day_backfill_and_a_banked_row_stays_one_row():
    t0 = _t0()
    [sale] = _rows_at(RESTART, t0 - timedelta(days=30), 1, "subscription")
    days, inserted = await _backfill_pass(t0)
    assert inserted == 1 and len(days) == 90, (inserted, len(days))
    assert _at(days[0], "endDate") == t0 and _at(days[-1], "startDate") == t0 - timedelta(days=90), \
        (days[0], days[-1])
    assert all(a["startDate"] == b["endDate"] for a, b in zip(days, days[1:])), "a backfill gap"
    [t] = await _held(RESTART)
    assert t.provider_transaction_id == sale["transactionOrderId"] and await _lifetime(RESTART) == 999

    _restart()
    again = t0 + timedelta(seconds=60)
    days, inserted = await _backfill_pass(again)
    assert inserted == 0 and len(days) == 90, (inserted, len(days))
    assert _at(days[-1], "startDate") == again - timedelta(days=90), days[-1]
    assert [x.id for x in await _held(RESTART)] == [t.id] and await _lifetime(RESTART) == 999


_harness.run()
