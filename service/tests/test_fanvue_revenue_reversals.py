#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_revenue_reversals_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"v" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from typing import NamedTuple  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import events  # noqa: E402
import fan_insights_api  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import fanvue_revenue_decide as decide  # noqa: E402
import secrets_store  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction, User, UserAccount  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid, iso  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue()
(MOVE, REREAD, DUP, OLD, UNBANKED, HELD, LATE, SAME, CLAMP, BIG, PAGED, DROP, SPEND, SPLIT, JOINT, SPLIT_BACK,
 JOINT_BACK, MIXED, MIXED_JOINT) = (_uuid(n, 0x80) for n in (*range(1, 16), 0x10, 0x11, 0x12, 0x13))
GRANTED = (MOVE, REREAD, DUP, OLD, UNBANKED, HELD, LATE, SAME, CLAMP, BIG, PAGED, DROP, SPEND, SPLIT, JOINT, SPLIT_BACK,
           JOINT_BACK, MIXED, MIXED_JOINT)
BUYER = _uuid(0xF, 0x80)
for _c in GRANTED:
    _h = f"reversal_{_c[-2:]}"
    FAKE.add_creator(_c, _h, _h, f"{_h}@example.invalid")
    FAKE.add_fan(_c, BUYER, "buyer_fan", "Buyer Fan")

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
for _aid in GRANTED:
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
        owner = User(id=uuid.uuid4().hex, username="fanvue_reversal_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in GRANTED)])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in GRANTED])

asyncio.run(_seed())

_EARNINGS = "/v1/insights/earnings"


class R(NamedTuple):
    order_id: str
    status: str
    gross: int
    net: int


class V(NamedTuple):
    order_id: str
    parent: str
    status: str
    gross: int = -999


SALE, REFUND, BACK = R("s1", "cleared", 999, 799), V("r1", "s1", "refunded"), V("c1", "s1", "chargedback")


def _acts(ops: list) -> list[tuple]:
    return [(o.action, o.row.order_id, o.lifetime_delta, o.key) for o in ops]


PLAN = [
    ("refund on a held sale", [], {"s1": decide.Held("cleared", 999, 799)}, [REFUND], {}, (),
     [("reverse", "r1", -999, "")]),
    ("chargeback on a pending sale", [], {"s1": decide.Held("pending", 999, 799)}, [BACK], {}, (),
     [("reverse", "c1", -999, "")]),
    ("replayed reversal", [], {"s1": decide.Held("refunded", 999, 799, "r1")}, [REFUND], {}, (), []),
    ("re-read after the reversal", [SALE], {"s1": decide.Held("refunded", 999, 799, "r1")}, [], {}, (), []),
    ("a second reversal id", [], {"s1": decide.Held("refunded", 999, 799, "r1")}, [BACK], {}, (),
     [("count", "c1", 0, "reversal:duplicate")]),
    ("two reversal ids on one page", [], {"s1": decide.Held("cleared", 999, 799)}, [REFUND, BACK], {}, (),
     [("reverse", "r1", -999, ""), ("count", "c1", 0, "reversal:duplicate")]),
    ("parent not held", [], {}, [REFUND], {}, (), [("fetch_parent", "r1", 0, "")]),
    ("parent seen unbanked", [], {}, [REFUND], {}, {"s1"}, [("count", "r1", 0, "reversal:of_unbanked")]),
    ("queued parent arrives", [SALE], {}, [], {"s1": [REFUND]}, (),
     [("insert", "s1", 999, ""), ("reverse", "r1", -999, "")]),
    ("parent and reversal on one page", [SALE], {}, [REFUND], {}, (),
     [("insert", "s1", 999, ""), ("reverse", "r1", -999, "")]),
    ("queued parent and its reversal re-read on one page", [SALE], {}, [REFUND], {"s1": [REFUND]}, (),
     [("insert", "s1", 999, ""), ("reverse", "r1", -999, "")]),
    ("partial refund", [], {"s1": decide.Held("cleared", 999, 799)}, [REFUND._replace(gross=-500)], {}, (),
     [("partial_reverse", "r1", -500, "")]),
    ("cumulative partial refunds", [SALE], {}, [REFUND._replace(gross=-500), BACK._replace(gross=-499)], {}, (),
     [("insert", "s1", 999, ""), ("partial_reverse", "r1", -500, ""), ("reverse", "c1", -499, "")]),
    ("fee-inclusive chargeback", [SALE], {}, [BACK._replace(gross=-1100)], {}, (),
     [("insert", "s1", 999, ""), ("reverse", "c1", -999, "")]),
    ("partial refund replayed", [], {"s1": decide.Held("refunded", 999, 799, "r1")}, [REFUND._replace(gross=-500)],
     {}, (), []),
    ("a second, partial reversal id", [], {"s1": decide.Held("refunded", 999, 799, "r1")}, [BACK._replace(gross=-5)],
     {}, (), [("count", "c1", 0, "reversal:duplicate")]),
    ("a partly refunded pending sale clearing lower", [SALE._replace(gross=400)],
     {"s1": decide.Held("pending", 999, 799, partials=(("r1", 500, "refunded"),))}, [], {}, (), [("patch_status", "s1", -499, "")]),
    ("a partly refunded pending sale clearing higher", [SALE._replace(gross=1200)],
     {"s1": decide.Held("pending", 999, 799, partials=(("r1", 500, "refunded"),))}, [], {}, (), [("patch_status", "s1", 201, "")]),
]


async def case_banking_requires_reversals_windows_and_counters():
    try:
        await fanvue_revenue._bank(DROP, [])
    except TypeError as exc:
        assert all(name in str(exc) for name in ("reversals", "w", "counts")), exc
    else:
        raise AssertionError("banking created a private window and lost its counters")


def case_the_reversal_plan_table():
    for name, rows, held, revs, queued, unbanked, want in PLAN:
        got = _acts(decide.plan(rows, held, revs, queued, unbanked))
        assert got == want, (name, got)


def case_parent_fetches_never_share_a_query_with_pending_and_missed_ones_wait_900_s():
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    w = decide.Windows.first(now)
    w.parents = {f"p{i}": None for i in range(decide.IDS_MAX + 1)}
    walk = decide.next_walk(w, "by_id", now, ["pending-1"])
    assert walk.ids == tuple(f"p{i}" for i in range(decide.IDS_MAX)) and not walk.pending, walk
    decide.answered(w, "by_id", now, None)
    assert w.by_id_at is None and w.parents_at == now, "a parent-only fetch moved the pending clock"
    assert w.missed == {f"p{i}" for i in range(decide.IDS_MAX)}, w.missed
    assert list(w.parents)[0] == f"p{decide.IDS_MAX}", "a missed parent was not rotated behind the rest"
    assert decide.next_walk(w, "by_id", now, ["pending-1"]).ids == (f"p{decide.IDS_MAX}",)
    decide.answered(w, "by_id", now + timedelta(seconds=10), None)
    assert w.parents_at == now and decide.orphans(w) == decide.IDS_MAX + 1
    walk = decide.next_walk(w, "by_id", now + timedelta(seconds=899), ["pending-1"])
    assert walk.ids == ("pending-1",) and walk.pending, "missed parents retried before 900 s"
    decide.answered(w, "by_id", now + timedelta(seconds=899), None)
    assert w.by_id_at == now + timedelta(seconds=899)
    assert decide.next_walk(w, "by_id", now + timedelta(seconds=899), ["pending-1"]) is None
    later = now + timedelta(seconds=900)
    assert decide.next_walk(w, "by_id", later, ["pending-1"]).ids == tuple(f"p{i}" for i in range(decide.IDS_MAX))
    decide.answered(w, "by_id", later, None)
    assert w.parents_at == later


def case_a_poison_parent_is_isolated_dropped_and_never_starves_pending_or_a_good_parent():
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    w = decide.Windows.first(start)
    w.parents = {"bad": None, "good": None}
    queries, pending_at, good_at = [], [], None
    for tick in range(120):
        now = start + timedelta(seconds=30 * tick)
        if (walk := decide.next_walk(w, "by_id", now, ["pend"])) is None:
            continue
        queries.append(walk.ids)
        if "bad" in walk.ids:
            assert decide.rejected(w, "by_id", now, 400) == "by_id_dropped"
            continue
        if "good" in walk.ids:
            decide.forget(w, "good")
            good_at = tick
        pending_at += [now] if walk.pending else []
        decide.answered(w, "by_id", now, None)
    assert good_at is not None and good_at <= 3, (good_at, queries)
    bad = [q for q in queries if "bad" in q]
    assert len(bad) == 1 + decide.PARENT_REJECTS and all(q == ("bad",) for q in bad[1:]), queries
    assert not any(set(q) & {"bad", "good"} and "pend" in q for q in queries), queries
    assert pending_at[0] - start <= timedelta(seconds=60), pending_at
    gaps = [b - a for a, b in zip(pending_at, pending_at[1:])]
    assert gaps and max(gaps) <= timedelta(seconds=930), gaps
    assert w.parents == {} and w.dropped == {"bad"} and decide.orphans(w) == 1, (w.parents, w.dropped)
    walk = decide.next_walk(w, "by_id", start + timedelta(hours=2), [])
    assert walk is None, "a dropped parent was queried again"


def case_a_suspect_answered_not_found_leaves_suspects_and_waits_for_the_900_s_retry():
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    w = decide.Windows.first(now)
    w.parents = {"a": None}
    decide.next_walk(w, "by_id", now, [])
    decide.rejected(w, "by_id", now, 400)
    assert decide.next_walk(w, "by_id", now, []).ids == ("a",) and w.suspect == {"a": 0}
    decide.answered(w, "by_id", now, None)
    assert w.suspect == {} and w.missed == {"a"} and decide.next_walk(w, "by_id", now + timedelta(seconds=30), []) is None


MALFORMED_REVERSALS = [
    {"reversedTransactionOrderId": None},
    {"reversedTransactionOrderId": ""},
    {"reversedTransactionOrderId": "x" * 65},
    {"reversedTransactionOrderId": "self"},
    {"gross": 0},
    {"gross": 999},
    {"gross": "-999"},
    {"date": "nope"},
    {"transactionOrderId": None},
]


def case_a_malformed_reversal_is_counted_malformed_and_never_queued():
    base = {"date": "2026-12-01T00:00:00Z", "gross": -999, "net": -799, "total": -1099, "currency": "USD",
            "source": "refund", "transactionOrderId": "self", "transactionOrderStatus": "availableForPayout",
            "reversedTransactionOrderId": "sale-1", "user": None}
    assert isinstance(fanvue_revenue.parse_earning(base), fanvue_revenue.Rev)
    assert fanvue_revenue.parse_earning({**base, "source": "chargeback"}).status == "chargedback"
    for extra in MALFORMED_REVERSALS:
        assert fanvue_revenue.parse_earning({**base, **extra}) == "malformed", extra
    page = fanvue_revenue._classify([{**base, "gross": 5}, base])
    assert page.counts == {"malformed": 1} and [r.parent for r in page.reversals] == ["sale-1"], page


async def case_a_queued_parent_seen_unbanked_beside_its_reversal_counts_once():
    w = decide.Windows.first(datetime.now(timezone.utc))
    parent = _sale(UNBANKED, datetime.now(timezone.utc) - timedelta(days=40), "message")
    FAKE.creators[UNBANKED].earnings.remove(parent)
    refund = {**parent, "source": "refund", "gross": -999, "net": -799, "total": -1099,
              "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}",
              "reversedTransactionOrderId": parent["transactionOrderId"]}
    w.parents[parent["transactionOrderId"]] = {refund["transactionOrderId"]: fanvue_revenue.parse_earning(refund)}
    counts: dict[str, int] = {}
    with _banking("subscription"):
        assert await fanvue_revenue._land(UNBANKED, [refund, parent], counts, w) == []
    assert counts == {"reversal:of_unbanked": 1, "ppv_message:unproven": 1}, counts
    assert w.parents == {} and parent["transactionOrderId"] in w.unbanked


def _sale(creator: str, at: datetime, source: str = "subscription") -> dict:
    FAKE.add_earning(creator, at, source, 999, 799, fan=BUYER, total=1099)
    row = FAKE.creators[creator].earnings[-1]
    row["transactionOrderId"] = f"fv-{uuid.uuid4().hex[:20]}"
    return row


def _reversal(creator: str, parent: dict, source: str = "refund", at: datetime | None = None) -> dict:
    row = {**parent, "date": iso(at or datetime.now(timezone.utc) - timedelta(minutes=5)), "source": source,
           "gross": -parent["gross"], "net": -parent["net"], "total": -parent["total"],
           "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}",
           "reversedTransactionOrderId": parent["transactionOrderId"]}
    FAKE.creators[creator].earnings.append(row)
    return row


@contextlib.contextmanager
def _banking(*kinds: str):
    real = fanvue_revenue.BANKING_SOURCES
    fanvue_revenue.BANKING_SOURCES = frozenset(kinds)
    try:
        yield
    finally:
        fanvue_revenue.BANKING_SOURCES = real


async def _tick(creator: str, banking=("subscription",)) -> tuple[dict, list[dict]]:
    start = len(FAKE.requests)
    frames: list[dict] = []
    real_broadcast = events.broadcast

    async def capture(event):
        frames.append(event)
        return 1

    events.broadcast = capture
    try:
        with _banking(*banking):
            CLOCK.next_window()
            res = await transaction_ingest.run_one_tick(creator, mode="recent")
    finally:
        events.broadcast = real_broadcast
    res["frames"] = frames
    return res, [r["query"] for r in FAKE.requests[start:] if r["path"] == _EARNINGS]


async def _held(creator: str) -> dict[str, Transaction]:
    async with get_session() as s:
        return {t.provider_transaction_id: t for t in (await s.execute(
            select(Transaction).where(Transaction.account_id == creator))).scalars()}


async def _lifetime(creator: str) -> int | None:
    fan = fanvue_ids.lookup(creator, "fan", BUYER)
    async with get_session() as s:
        stub = None if fan is None else await s.get(Fan, (creator, fan))
    return None if stub is None else stub.lifetime_spend_cents


def _by_id(reqs: list[dict]) -> list[list[str]]:
    return [q["transactionOrderIds"].split(",") for q in reqs if "transactionOrderIds" in q]


def _restart() -> None:
    importlib.reload(fanvue_revenue)


async def case_a_refund_and_a_chargeback_each_move_their_original_once():
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    a, b = _sale(MOVE, at), _sale(MOVE, at + timedelta(minutes=1))
    assert (await _tick(MOVE))[0]["rows_inserted"] == 2 and await _lifetime(MOVE) == 2 * 999
    refund, back = _reversal(MOVE, a), _reversal(MOVE, b, "chargeback")
    res, reqs = await _tick(MOVE)
    assert (res["rows_inserted"], res["rows_patched"]) == (0, 2), res
    assert _by_id(reqs) == [], "a held parent was fetched again"
    held = await _held(MOVE)
    assert set(held) == {a["transactionOrderId"], b["transactionOrderId"]}, "a reversal landed as its own row"
    ta, tb = held[a["transactionOrderId"]], held[b["transactionOrderId"]]
    assert (ta.status, tb.status) == ("refunded", "chargedback"), (ta.status, tb.status)
    assert (ta.amount_cents, ta.net_cents) == (999, 799), "the reversal rewrote the sale's amounts"
    assert json.loads(ta.raw_json) == {"earning": a, "reversal": refund}, ta.raw_json
    assert json.loads(tb.raw_json) == {"earning": b, "reversal": back}, tb.raw_json
    assert await _lifetime(MOVE) == 0, await _lifetime(MOVE)
    fan = fanvue_ids.lookup(MOVE, "fan", BUYER)
    assert sorted(f["transaction_recorded"]["status"] for f in res["frames"]) == ["chargedback", "refunded"], \
        res["frames"]
    assert all(f["transaction_recorded"]["fan_id"] == fan and f["transaction_recorded"]["reason"] == "status_flip"
               for f in res["frames"]), res["frames"]
    _restart()
    for _ in range(2):
        again, reqs = await _tick(MOVE)
        assert (again["rows_inserted"], again["rows_patched"], again["frames"]) == (0, 0, []), again
        assert _by_id(reqs) == [] and fanvue_revenue.seen(MOVE) == {}, (reqs, fanvue_revenue.seen(MOVE))
    assert await _lifetime(MOVE) == 0
    assert {t.status for t in (await _held(MOVE)).values()} == {"refunded", "chargedback"}


async def case_a_re_read_of_the_original_after_its_reversal_leaves_it_refunded():
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    sale = _sale(REREAD, at)
    sale["transactionOrderStatus"] = "pendingBalance"
    assert (await _tick(REREAD))[0]["rows_inserted"] == 1
    _reversal(REREAD, sale)
    assert (await _tick(REREAD))[0]["rows_patched"] == 1
    sale["transactionOrderStatus"] = "availableForPayout"
    FAKE.fail(200, {"data": [sale], "nextCursor": None}, path=_EARNINGS)
    res, _ = await _tick(REREAD)
    assert (res["rows_inserted"], res["rows_patched"]) == (0, 0), res
    [t] = (await _held(REREAD)).values()
    assert (t.status, t.cleared_at) == ("refunded", None), (t.status, t.cleared_at)
    assert await _lifetime(REREAD) == 0


async def case_a_different_reversal_id_against_a_reversed_sale_counts_duplicate():
    sale = _sale(DUP, datetime.now(timezone.utc) - timedelta(minutes=30))
    await _tick(DUP)
    first = _reversal(DUP, sale)
    await _tick(DUP)
    assert await _lifetime(DUP) == 0
    async with get_session() as s:
        (await s.get(Fan, (DUP, fanvue_ids.lookup(DUP, "fan", BUYER)))).lifetime_spend_cents = 5000
    second = _reversal(DUP, sale, "chargeback")
    res, _ = await _tick(DUP)
    assert (res["rows_inserted"], res["rows_patched"]) == (0, 0), res
    assert fanvue_revenue.seen(DUP) == {"reversal:duplicate": 1}, fanvue_revenue.seen(DUP)
    assert await _lifetime(DUP) == 5000, "a duplicate reversal moved lifetime"
    [t] = (await _held(DUP)).values()
    assert t.status == "refunded" and json.loads(t.raw_json)["reversal"] == first, t.raw_json
    assert second["transactionOrderId"] not in t.raw_json


async def case_an_orphan_from_before_the_floor_is_fetched_by_id_and_nets_to_zero_in_one_tick():
    parent = _sale(OLD, datetime.now(timezone.utc) - timedelta(days=200))
    refund = _reversal(OLD, parent)
    res, reqs = await _tick(OLD)
    assert _by_id(reqs) == [[parent["transactionOrderId"]]], reqs
    [q] = [q for q in reqs if "transactionOrderIds" in q]
    assert "startDate" not in q and "endDate" not in q, q
    assert (res["rows_inserted"], res["rows_patched"]) == (1, 1), res
    [t] = (await _held(OLD)).values()
    assert (t.provider_transaction_id, t.status) == (parent["transactionOrderId"], "refunded"), t.__dict__
    assert json.loads(t.raw_json) == {"earning": parent, "reversal": refund}
    assert await _lifetime(OLD) == 0
    assert fanvue_revenue.seen(OLD) == {} and fanvue_revenue._windows[OLD].parents == {}, fanvue_revenue.seen(OLD)
    for _ in range(2):
        again, reqs = await _tick(OLD)
        assert (again["rows_inserted"], again["rows_patched"]) == (0, 0) and _by_id(reqs) == [], (again, reqs)


async def case_an_orphan_whose_parent_is_unbanked_counts_of_unbanked_and_is_fetched_once():
    parent = _sale(UNBANKED, datetime.now(timezone.utc) - timedelta(days=20), "message")
    _reversal(UNBANKED, parent)
    res, reqs = await _tick(UNBANKED)
    assert _by_id(reqs) == [[parent["transactionOrderId"]]], reqs
    assert res["rows_inserted"] == 0 and await _held(UNBANKED) == {} and await _lifetime(UNBANKED) is None
    assert fanvue_revenue.seen(UNBANKED) == {"reversal:of_unbanked": 1, "ppv_message:unproven": 1}, \
        fanvue_revenue.seen(UNBANKED)
    again, reqs = await _tick(UNBANKED)
    assert _by_id(reqs) == [], "a known-unbanked parent was fetched again"
    assert fanvue_revenue.seen(UNBANKED) == {"reversal:of_unbanked": 1}, fanvue_revenue.seen(UNBANKED)


async def case_a_parent_not_found_is_held_retried_every_900_s_and_reversed_once_it_appears():
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    ghost = _sale(HELD, at)
    FAKE.creators[HELD].earnings.remove(ghost)
    _reversal(HELD, ghost)
    for retry in (True, False, True, False):
        if retry and (w := fanvue_revenue._windows.get(HELD)) is not None:
            w.parents_at -= decide.WALK_EVERY
        res, reqs = await _tick(HELD)
        assert _by_id(reqs) == ([[ghost["transactionOrderId"]]] if retry else []), (retry, reqs)
        assert res["rows_inserted"] == 0 and fanvue_revenue.seen(HELD) == {"reversal:orphan": 1}, \
            fanvue_revenue.seen(HELD)
    FAKE.creators[HELD].earnings.insert(0, {**ghost, "date": iso(at - timedelta(days=120))})
    fanvue_revenue._windows[HELD].parents_at -= decide.WALK_EVERY
    res, reqs = await _tick(HELD)
    assert _by_id(reqs) == [[ghost["transactionOrderId"]]], reqs
    assert (res["rows_inserted"], res["rows_patched"]) == (1, 1), res
    assert [t.status for t in (await _held(HELD)).values()] == ["refunded"] and await _lifetime(HELD) == 0
    assert fanvue_revenue.seen(HELD) == {}, fanvue_revenue.seen(HELD)
    assert _by_id((await _tick(HELD))[1]) == []


async def case_a_reversal_first_seen_on_request_5_gets_its_parent_fetched_first_next_call():
    parent = _sale(LATE, datetime.now(timezone.utc) - timedelta(days=100))
    FAKE.creators[LATE].earnings.clear()
    FAKE.creators[LATE].earnings.append(parent)
    refund = {**parent, "date": iso(datetime.now(timezone.utc) - timedelta(minutes=5)), "source": "refund",
              "gross": -999, "net": -799, "total": -1099, "transactionOrderId": f"fv-{uuid.uuid4().hex[:20]}",
              "reversedTransactionOrderId": parent["transactionOrderId"]}
    FAKE.fail(200, {"data": [], "nextCursor": "1"}, path=_EARNINGS, times=4)
    FAKE.fail(200, {"data": [refund], "nextCursor": "1"}, path=_EARNINGS)
    first, reqs = await _tick(LATE)
    assert len(reqs) == 5 and _by_id(reqs) == [], reqs
    assert first["rows_inserted"] == 0 and fanvue_revenue._windows[LATE].parents.keys() == {
        parent["transactionOrderId"]}
    second, reqs = await _tick(LATE)
    assert _by_id(reqs[:1]) == [[parent["transactionOrderId"]]], reqs
    assert (second["rows_inserted"], second["rows_patched"]) == (1, 1), second
    assert [t.status for t in (await _held(LATE)).values()] == ["refunded"] and await _lifetime(LATE) == 0


async def case_a_reversal_seen_with_requests_left_gets_its_parent_in_the_same_call_right_after():
    parent = _sale(SAME, datetime.now(timezone.utc) - timedelta(days=30))
    _reversal(SAME, parent, "chargeback")
    res, reqs = await _tick(SAME)
    assert "transactionOrderIds" not in reqs[0] and _by_id(reqs[1:2]) == [[parent["transactionOrderId"]]], reqs
    assert len(_by_id(reqs)) == 1 and len(reqs) == 5, reqs
    assert [t.status for t in (await _held(SAME)).values()] == ["chargedback"], "parent not reversed in one call"
    ghost = fanvue_revenue.parse_earning(_reversal(SAME, _sale(SAME, datetime.now(timezone.utc))))
    fanvue_revenue._windows[SAME].parents.update((f"fv-{uuid.uuid4().hex[:20]}", ghost) for _ in range(101))
    _, reqs = await _tick(SAME)
    assert [len(q) for q in _by_id(reqs)] == [decide.IDS_MAX], "more than one by-id request in one call"


async def case_the_spend_read_follows_the_lifetime_counter_through_bank_clear_and_reverse():
    from fans import ledger_spend_cents

    async def both() -> tuple[int | None, int | None]:
        fan = fanvue_ids.lookup(SPEND, "fan", BUYER)
        async with get_session() as s:
            spend = (await ledger_spend_cents(s, SPEND, [fan], {}))[fan]
        return spend, await _lifetime(SPEND)

    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    a, b = _sale(SPEND, at), _sale(SPEND, at + timedelta(minutes=1))
    a["transactionOrderStatus"] = "pendingBalance"
    await _tick(SPEND)
    assert await both() == (1998, 1998), await both()
    a["transactionOrderStatus"] = "availableForPayout"
    await _tick(SPEND)
    assert await both() == (1998, 1998), await both()
    _reversal(SPEND, a)
    assert (await _tick(SPEND))[0]["rows_patched"] == 1
    assert await both() == (999, 999), await both()
    _reversal(SPEND, b, "chargeback")
    await _tick(SPEND)
    assert await both() == (None, 0), await both()


async def case_partial_refunds_survive_replay_and_reduce_lifetime_spend_to_zero():
    from fans import ledger_spend_cents

    sale = _sale(CLAMP, datetime.now(timezone.utc) - timedelta(minutes=10))
    await _tick(CLAMP)
    first = _reversal(CLAMP, sale)
    first["gross"] = -500
    res, _reqs = await _tick(CLAMP)
    assert await _lifetime(CLAMP) == 499
    own = (await _held(CLAMP))[sale["transactionOrderId"]].status
    assert own != "refunded" and [f["transaction_recorded"]["status"] for f in res["frames"]] == [own], res["frames"]
    fan = fanvue_ids.lookup(CLAMP, "fan", BUYER)
    async with get_session() as s:
        assert (await ledger_spend_cents(s, CLAMP, [fan], {}))[fan] == 499
        assert (await ledger_spend_cents(s, CLAMP, [fan], {fan: 999}))[fan] == 499
        power = await fan_insights_api._spending_power(s, fan, fan_insights_api._org_filter(frozenset({CLAMP})), "USD",
                                                     frozenset({CLAMP}))
        assert power["spend_30d_cents"] == 499, power
    _restart()
    await _tick(CLAMP)
    assert await _lifetime(CLAMP) == 499
    second = _reversal(CLAMP, sale, "chargeback")
    second["gross"] = -499
    await _tick(CLAMP)
    assert await _lifetime(CLAMP) == 0
    assert (await _held(CLAMP))[sale["transactionOrderId"]].status == "chargedback"
    async with get_session() as s:
        assert (await ledger_spend_cents(s, CLAMP, [fan], {fan: 999}))[fan] == 0


async def case_a_partly_reversed_pending_sale_clearing_lower_keeps_its_reversal_type_in_either_order():
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    got = []
    for creator, source, reversed_first in ((SPLIT, "refund", True), (JOINT, "refund", False),
                                            (SPLIT_BACK, "chargeback", True), (JOINT_BACK, "chargeback", False)):
        sale = _sale(creator, at)
        sale["transactionOrderStatus"] = "pendingBalance"
        await _tick(creator)
        reversal = _reversal(creator, sale, source)
        reversal["gross"] = -500
        if reversed_first:
            await _tick(creator)
        sale.update(transactionOrderStatus="availableForPayout", gross=400, net=300)
        FAKE.fail(200, {"data": [sale] if reversed_first else [sale, reversal], "nextCursor": None}, path=_EARNINGS)
        await _tick(creator)
        got.append(((await _held(creator))[sale["transactionOrderId"]].status, await _lifetime(creator)))
    assert got == [("refunded", 0), ("refunded", 0), ("chargedback", 0), ("chargedback", 0)], got



async def case_a_chargeback_then_a_refund_on_a_pending_sale_clearing_lower_is_chargedback_on_either_page_split():
    at = datetime.now(timezone.utc) - timedelta(minutes=30)
    got = []
    for creator, reversed_first in ((MIXED, True), (MIXED_JOINT, False)):
        sale = _sale(creator, at)
        sale["transactionOrderStatus"] = "pendingBalance"
        await _tick(creator)
        reversals = [_reversal(creator, sale, "chargeback"), _reversal(creator, sale, "refund")]
        reversals[0]["gross"], reversals[1]["gross"] = -350, -100
        if reversed_first:
            await _tick(creator)
        sale.update(transactionOrderStatus="availableForPayout", gross=400, net=300)
        FAKE.fail(200, {"data": [sale] if reversed_first else [sale, *reversals], "nextCursor": None}, path=_EARNINGS)
        await _tick(creator)
        got.append(((await _held(creator))[sale["transactionOrderId"]].status, await _lifetime(creator)))
    assert got == [("chargedback", 0), ("chargedback", 0)], got


async def case_lifetime_spend_never_goes_below_zero():
    sale = _sale(CLAMP, datetime.now(timezone.utc) - timedelta(minutes=30))
    await _tick(CLAMP)
    async with get_session() as s:
        (await s.get(Fan, (CLAMP, fanvue_ids.lookup(CLAMP, "fan", BUYER)))).lifetime_spend_cents = 100
    _reversal(CLAMP, sale)
    assert (await _tick(CLAMP))[0]["rows_patched"] == 1
    assert await _lifetime(CLAMP) == 0, await _lifetime(CLAMP)


async def case_an_oversized_reversal_keeps_valid_capped_raw_json():
    sale = _sale(BIG, datetime.now(timezone.utc) - timedelta(minutes=30))
    sale["messageType"] = "m" * 20_000
    await _tick(BIG)
    refund = _reversal(BIG, sale)
    refund["messageType"] = "r" * 20_000
    assert (await _tick(BIG))[0]["rows_patched"] == 1
    [t] = (await _held(BIG)).values()
    raw = json.loads(t.raw_json)
    assert len(t.raw_json) <= 32 * 1024 and raw["truncated"] is True, len(t.raw_json)
    assert raw["reversal"]["transactionOrderId"] == refund["transactionOrderId"], raw["reversal"]
    assert raw["reversal"]["reversedTransactionOrderId"] == sale["transactionOrderId"], raw["reversal"]
    assert raw["earning"]["transactionOrderId"] == sale["transactionOrderId"] and t.status == "refunded"


def case_a_truncated_original_stays_marked_truncated_after_its_reversal():
    raw = fanvue_revenue._raw({"transactionOrderId": "s1", "messageType": "m" * 40_000})
    out = json.loads(fanvue_revenue._with_reversal(raw, {"transactionOrderId": "r1"}))
    assert out == {"earning": {"transactionOrderId": "s1"}, "reversal": {"transactionOrderId": "r1"}, "truncated": True}
    assert "truncated" not in json.loads(fanvue_revenue._with_reversal(fanvue_revenue._raw({"a": 1}), {}))


async def case_a_dropped_parent_is_never_queued_again_but_still_reverses_if_it_turns_up():
    parent = _sale(DROP, datetime.now(timezone.utc) - timedelta(minutes=30))
    rev = fanvue_revenue.parse_earning(_reversal(DROP, parent))
    w = decide.Windows.first(datetime.now(timezone.utc))
    w.dropped.add(parent["transactionOrderId"])
    counts: dict[str, int] = {}
    with _banking("subscription"):
        assert await fanvue_revenue._bank(DROP, [], [rev], w, counts) == [] and w.parents == {}
        written = await fanvue_revenue._bank(DROP, [fanvue_revenue.parse_earning(parent)], [rev], w, counts)
    assert [x.op.action for x in written] == ["insert", "reverse"] and w.dropped == set(), (written, w.dropped)
    assert decide.orphans(w) == 0 and await _lifetime(DROP) == 0


async def case_a_reversal_and_its_parent_on_two_pages_of_one_call_land_once():
    parent = _sale(PAGED, datetime.now(timezone.utc) - timedelta(minutes=30))
    refund = _reversal(PAGED, parent)
    FAKE.fail(200, {"data": [refund], "nextCursor": "1"}, path=_EARNINGS)
    FAKE.fail(200, {"data": [parent], "nextCursor": None}, path=_EARNINGS)
    res, reqs = await _tick(PAGED)
    assert (res["rows_inserted"], res["rows_patched"]) == (1, 1), res
    assert [t.status for t in (await _held(PAGED)).values()] == ["refunded"] and await _lifetime(PAGED) == 0
    assert fanvue_revenue._windows[PAGED].parents == {}


_harness.run()
