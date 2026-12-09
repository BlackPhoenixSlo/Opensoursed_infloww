#!/usr/bin/env python3
from __future__ import annotations

import base64
import calendar
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_insights_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"i" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import platforms  # noqa: E402
import relay_cache  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
import of_tracking_api  # noqa: E402
import of_tracking_claimers  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, LinkClaimer, LinkMeta, Transaction, User, UserAccount  # noqa: E402
from sqlalchemy import delete  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
import fanvue_shim  # noqa: E402
from fake_fanvue import API_VERSION, FakeFanvue  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

GOLDEN = _ROOT / "app" / "lib" / "__fixtures__" / "fanvue-insights.json"
CAPTURED_SUMMARY = _ROOT / ".scratch" / "fanvue-relay" / "capture" / "fixtures" / "insights_earnings_summary.json"
WRITE = "--write-golden" in sys.argv

FAKE = FakeFanvue.seeded()
A, B = sorted(FAKE.creators)
_OF, _FANSLY = "8803301", "8803302"
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

for _aid, _key in ((A, "fanvue"), (B, "fanvue"), (_OF, "onlyfans"), (_FANSLY, "fansly")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _key, "nickname": _aid})
TOKENS: dict[str, str] = {}
for _c in (A, B):
    _verifier = f"verifier-{_c}-{'x' * 20}"
    _challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
    _tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(_c, _challenge, _REDIRECT),
              "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(_c)).write_new(_tokens, FAKE.client_id, 1)
    TOKENS[_c] = _tokens["access_token"]
fanvue_backend.transport = FAKE.transport()


CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
fanvue_backend.cdn = FAKE.cdn


async def _seed() -> None:
    async with get_session() as s:
        owner_a = User(id=uuid.uuid4().hex, username="fanvue_insights_a", password="pw")
        owner_b = User(id=uuid.uuid4().hex, username="fanvue_insights_b", password="pw")
        s.add_all([owner_a, owner_b, *(Account(id=a, nickname=a) for a in (A, B, _OF, _FANSLY))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner_a.id, account_id=a) for a in (A, _OF, _FANSLY)]
                  + [UserAccount(user_id=owner_b.id, account_id=B)])
        s.add_all([Transaction(account_id=aid, kind=kind, amount_cents=gross, net_cents=net, status=status,
                               occurred_at=datetime(2026, *at), source="ledger")
                   for aid, at, kind, gross, net, status in _LEDGER])


_LEDGER = (
    (A, (10, 20, 9), "subscription", 300, 240, "cleared"),
    (A, (11, 2, 0, 0, 0), "tip_post", 500, 400, "cleared"),
    (A, (11, 2, 14), "subscription", 999, 799, "pending"),
    (A, (11, 3, 9), "ppv_message", 999, 799, "pending"),
    (A, (11, 3, 10), "ppv_message", 1500, 1200, "cleared"),
    (A, (11, 3, 11), "tip", 1000, 800, "refunded"),
    (A, (11, 4, 12), "ppv_post", 1000, 800, "cleared"),
    (A, (11, 4, 13), "rebill", 999, 799, "cleared"),
    (A, (11, 5, 23, 59, 59), "ppv_message", 2000, 1600, "pending"),
    (A, (11, 6, 0, 0, 0), "ppv_message", 4000, 3200, "cleared"),
    (B, (11, 3, 12), "ppv_message", 7000, 5600, "cleared"),
    (_OF, (11, 3, 12), "ppv_message", 8000, 6400, "cleared"),
)

asyncio.run(_seed())


def _login(name: str):
    http = _harness.make_client().__enter__()
    assert http.post("/auth/login", json={"username": name, "password": "pw"}).status_code == 200
    return http


HTTP_A, HTTP_B = _login("fanvue_insights_a"), _login("fanvue_insights_b")
BODIES: list[tuple[str, str]] = []


def _get(path: str, aid: str = A, http=HTTP_A, **params):
    r = http.get(path, headers={"X-Account-Id": aid}, params=params)
    BODIES.append((aid, r.text))
    return r


def _ok(r) -> dict:
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


_spawned: list = []
of_tracking_api._spawn = _spawned.append


def _run_spawned() -> None:
    while _spawned:
        asyncio.run(_spawned.pop(0))


def _walked(path: str, **params):
    _get(path, **params)
    _run_spawned()
    of_tracking_api._COMPUTED.clear()
    return _get(path, **params)


ME = _ok(_get("/api/of/v2/users/me"))
_FANS = {c["withUser"]["username"]: c["withUser"]["id"] for c in _ok(_get("/api/of/v2/chats", limit=10))["list"]}
FAN, QP = _FANS["orchid_fan"], _FANS["quartz_fan"]
_WEEK = {"start": "2026-11-02 00:00:00", "end": "2026-11-05 23:59:59"}
TOP = _ok(_get("/api/of/v2/subscriptions/subscribers/top", by="total", **_WEEK))
_BEFORE_LEDGER_READS = len(FAKE.requests)
CHART = _ok(_get("/api/of/v2/earnings/chart", **_WEEK))
SUBS_CHART = _ok(_get("/api/of/v2/subscriptions/subscribers/chart", **_WEEK))
RETENTION = _ok(_get("/api/of/v2/insights/fan-retention", periods=2))
_NOVEMBER = {"start": "2026-11-01 00:00:00", "end": "2026-11-30 23:59:59"}
SPENDING = _ok(_get("/api/of/v2/insights/spending", **_NOVEMBER))
PAYOUTS = _ok(_get("/api/of/v2/payouts/stats", startDate="2026-10-01", endDate="2026-11-30"))
_LEDGER_READ_REQUESTS = [r["path"] for r in FAKE.requests[_BEFORE_LEDGER_READS:]
                         if r["path"].startswith("/v1/insights/earnings")]
_BANKED = frozenset({"subscription", "ppv_message", "ppv_post"})
_LIFT = (platforms.Lack.PURCHASE_LINKAGE, platforms.Lack.REFERRALS)


@contextlib.contextmanager
def _lifted(*lacks: platforms.Lack, banked: frozenset[str] = _BANKED):
    fv = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - set(lacks))
    relay_cache.invalidate_account(A)
    try:
        with patch.dict(platforms._BY_KEY, {"fanvue": fv}), patch.object(fanvue_revenue, "BANKING_SOURCES", banked):
            yield
    finally:
        relay_cache.invalidate_account(A)


with _lifted(*_LIFT):
    TRANSACTIONS = _ok(_get("/api/of/v2/payouts/transactions", limit=50, offset=0))
    REFERRALS = _ok(_get("/api/of/v2/payouts/referrals/chart", **_WEEK))
TRACKING = _ok(_get("/admin/of-tracking-links", account_id=A))
LINK = next((t for t in TRACKING["links"] if t["name"] == "Instagram bio"), {"id": 0})
LINK_FANS = _ok(_walked(f"/admin/of-tracking-links/{LINK['id']}/fans", account_id=A))
SURFACE = {
    "GET /api/of/v2/subscriptions/subscribers/top?by=total&start=2026-11-02 00:00:00&end=2026-11-05 23:59:59": TOP,
    "GET /api/of/v2/earnings/chart?start=2026-11-02 00:00:00&end=2026-11-05 23:59:59": CHART,
    "GET /api/of/v2/subscriptions/subscribers/chart?start=2026-11-02 00:00:00&end=2026-11-05 23:59:59": SUBS_CHART,
    "GET /api/of/v2/insights/fan-retention?periods=2": RETENTION,
    "GET /api/of/v2/insights/spending?start=2026-11-01 00:00:00&end=2026-11-30 23:59:59": SPENDING,
    "GET /api/of/v2/payouts/stats?startDate=2026-10-01&endDate=2026-11-30": PAYOUTS,
    "GET /api/of/v2/payouts/transactions?limit=50&offset=0 (PURCHASE_LINKAGE lifted; banked: subscription, "
    "ppv_message, ppv_post)": TRANSACTIONS,
    "GET /api/of/v2/payouts/referrals/chart?start=2026-11-02 00:00:00&end=2026-11-05 23:59:59 (REFERRALS lifted)":
        REFERRALS,
    "GET /admin/of-tracking-links?account_id={creator}": TRACKING,
    "GET /admin/of-tracking-links/{link_id}/fans?account_id={creator}": LINK_FANS,
}


def case_every_insights_read_matches_its_rows_in_the_golden_fixture():
    stable = {route: {k: v for k, v in body.items() if k not in ("asked_at", "fetched_at")}
              for route, body in SURFACE.items()}
    if WRITE:
        GOLDEN.write_text(json.dumps(stable, indent=2, sort_keys=True) + "\n")
    assert json.loads(GOLDEN.read_text()) == json.loads(json.dumps(stable)), "regen: --write-golden"


def case_top_spenders_rank_by_total_gross_in_dollars_ten_a_page():
    assert [(u["id"], u["name"], u["username"], u["subscribedOnData"]) for u in TOP["users"][:2]] == [
        (FAN, "Orchid Wanderer", "orchid_fan", {"totalSumm": 49.99}), (QP, "QP", "quartz_fan", {"totalSumm": 25.0})
    ], TOP["users"][:2]
    assert (len(TOP["users"]), TOP["hasMore"]) == (10, True), TOP
    more = _ok(_get("/api/of/v2/subscriptions/subscribers/top", by="total", offset=10, **_WEEK))
    assert [(u["username"], u["subscribedOnData"]["totalSumm"]) for u in more["users"]] == [
        ("spender_9", 6.5), ("spender_10", 6.0)], more
    assert more["hasMore"] is False, more
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/insights/top-spenders"]
    assert (sent[0]["startDate"], sent[0]["endDate"]) == ("2026-11-02T00:00:00.000Z", "2026-11-06T00:00:00.000Z"), sent


def case_top_spenders_by_a_source_answer_not_built_and_by_streams_platform_lacks():
    n = len(FAKE.requests)
    for by, kind in (("subscribes", "not_built"), ("tips", "not_built"), ("messages", "not_built"),
                     ("post", "not_built"), ("streams", "platform_lacks")):
        r = _get("/api/of/v2/subscriptions/subscribers/top", by=by)
        assert (r.status_code, r.json()["detail"]) == (501, f"{kind}:subscribers_top_{by}"), (by, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_the_earnings_chart_answers_every_series_by_day_from_the_banked_ledger_pending_included():
    assert set(CHART) == {"total", "subscribes", "tips", "chat_messages", "post"}, CHART
    days = [f"2026-11-0{d}T00:00:00.000Z" for d in (2, 3, 4, 5)]
    want = {"total": ([11.99, 19.99, 15.99, 16.0], [2, 2, 2, 1], 63.97, 79.97),
            "subscribes": ([7.99, 0, 7.99, 0], [1, 0, 1, 0], 15.98, 19.98),
            "tips": ([4.0, 0, 0, 0], [1, 0, 0, 0], 4.0, 5.0),
            "chat_messages": ([0, 19.99, 0, 16.0], [0, 2, 0, 1], 35.99, 44.99),
            "post": ([0, 0, 8.0, 0], [0, 0, 1, 0], 8.0, 10.0)}
    for key, (amounts, counts, net, gross) in want.items():
        got = CHART[key]
        assert got["chartAmount"] == [{"date": d, "count": a} for d, a in zip(days, amounts)], (key, got)
        assert got["chartCount"] == [{"date": d, "count": c} for d, c in zip(days, counts)], (key, got)
        assert (got["total"], got["gross"], got["delta"]) == (net, gross, None), (key, got)


def case_the_ledger_reads_send_fanvue_nothing():
    assert _LEDGER_READ_REQUESTS == [], _LEDGER_READ_REQUESTS
    n = len(FAKE.requests)
    _ok(_get("/api/of/v2/earnings/chart", start="2026-11-03", end="2026-11-03", filter="tips_amount"))
    _ok(_get("/api/of/v2/payouts/stats", startDate="2026-11-03", endDate="2026-11-03"))
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_a_chart_without_a_window_answers_only_the_days_with_sales():
    chart = _ok(_get("/api/of/v2/earnings/chart"))
    assert [p["date"][:10] for p in chart["total"]["chartAmount"]] == [
        "2026-10-20", "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"], chart["total"]
    assert (chart["total"]["total"], chart["total"]["gross"]) == (98.37, 122.97), chart["total"]


def case_a_date_only_window_ends_after_its_last_day():
    chart = _ok(_get("/api/of/v2/earnings/chart", start="2026-11-05", end="2026-11-05"))
    assert chart["total"]["chartAmount"] == [{"date": "2026-11-05T00:00:00.000Z", "count": 16.0}], chart["total"]
    quiet = _ok(_get("/api/of/v2/earnings/chart", start="2026-11-01", end="2026-11-02"))
    assert quiet["tips"]["chartCount"] == [{"date": "2026-11-01T00:00:00.000Z", "count": 0},
                                           {"date": "2026-11-02T00:00:00.000Z", "count": 1}], quiet["tips"]
    later = _ok(_get("/api/of/v2/earnings/chart", start="2026-11-06 00:00:00", end="2026-11-06 00:00:00"))
    assert later["chat_messages"]["total"] == 32.0, later["chat_messages"]


def case_the_fake_summary_carries_every_field_the_captured_summary_has():
    def shape(node):
        if isinstance(node, dict):
            return {k: shape(v) for k, v in node.items()}
        if isinstance(node, list):
            return [shape(node[0])] if node else []
        return None

    captured = shape(json.loads(CAPTURED_SUMMARY.read_text())["body"])
    page = FAKE.transport().request("GET", "https://api.fanvue.com/v1/insights/earnings/summary",
                                    headers={"Authorization": "Bearer " + TOKENS[A],
                                             "X-Fanvue-API-Version": API_VERSION},
                                    params={"startDate": "2026-11-01T00:00:00.000Z",
                                            "endDate": "2026-12-01T00:00:00.000Z",
                                            "granularity": "day", "timezone": "UTC"})
    assert page.status_code == 200, page.text
    assert shape(page.json()) == captured, (shape(page.json()), captured)


def _capped(path: str, **params):
    cap, size = fanvue_shim.WALK_PAGE_CAP, fanvue_shim.PAGE_MAX
    fanvue_shim.WALK_PAGE_CAP, fanvue_shim.PAGE_MAX = 1, 1
    try:
        return _get(path, **params)
    finally:
        fanvue_shim.WALK_PAGE_CAP, fanvue_shim.PAGE_MAX = cap, size


def case_a_repeated_upstream_cursor_answers_503_not_the_repeated_page():
    page = {"data": [{"date": "2026-08-01T00:00:00.000Z", "total": 9, "newSubscribersCount": 1,
                      "cancelledSubscribersCount": 0}], "nextCursor": "loop"}
    FAKE.fail(200, page, path="/v1/insights/subscribers", times=2)
    r = _get("/api/of/v2/subscriptions/subscribers/chart", start="2026-08-01 00:00:00", end="2026-08-01 23:59:59")
    assert r.status_code == 503 and r.headers.get("retry-after"), (r.status_code, r.text)
    assert r.json()["detail"]["upstream_body"] == "walk_cursor_cycle", r.text


def case_a_fan_on_two_top_spender_pages_counts_once():
    spender = next(r for r in FAKE.creators[A].top_spenders if r["user"]["handle"] == "spender_1")
    FAKE.add_top_spender(A, spender["user"]["uuid"], "spender_1", "Spender 1", 100, 80)
    size = fanvue_shim.PAGE_MAX
    fanvue_shim.PAGE_MAX = 5
    try:
        more = _ok(_get("/api/of/v2/subscriptions/subscribers/top", by="total", offset=10))
    finally:
        fanvue_shim.PAGE_MAX = size
        FAKE.creators[A].top_spenders.pop()
    assert [u["username"] for u in more["users"]] == ["spender_9", "spender_10"], more
    assert more["hasMore"] is False, more


def case_spending_wraps_fanvues_continuation_cursor_so_no_raw_uuid_leaves():
    upstream = f"after:{FAKE.creators[A].spending[0]['user']['uuid']}"
    FAKE.fail(200, {"data": [], "nextCursor": upstream}, path="/v1/insights/spending")
    body = _ok(_get("/api/of/v2/insights/spending", start="2026-10-01 00:00:00", end="2026-10-31 23:59:59"))
    assert upstream.split(":")[1] not in json.dumps(body), body
    assert body["hasMore"] is True and body["nextCursor"], body
    FAKE.fail(200, {"data": [], "nextCursor": None}, path="/v1/insights/spending")
    _ok(_get("/api/of/v2/insights/spending", cursor=body["nextCursor"], start="2026-10-01 00:00:00",
             end="2026-10-31 23:59:59"))
    assert [x["query"] for x in FAKE.requests if x["path"] == "/v1/insights/spending"][-1].get("cursor") == upstream
    n = len(FAKE.requests)
    for bad in ("not!base64", "\u00e9"):
        r = _get("/api/of/v2/insights/spending", cursor=bad)
        assert r.status_code == 400, (bad, r.status_code, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def _fresh_tracking() -> None:
    of_tracking_api._COMPUTED.clear()
    of_tracking_claimers._CLAIMERS_CACHE.clear()
    of_tracking_claimers._CLAIMERS_FAILED.clear()
    of_tracking_api._WALKS.clear()

    async def wipe():
        async with get_session() as s:
            await s.execute(delete(LinkClaimer).where(LinkClaimer.kind == "campaign"))
            await s.execute(delete(LinkMeta).where(LinkMeta.kind == "campaign"))
    asyncio.run(wipe())
    while _spawned:
        _spawned.pop().close()


def case_a_fanvue_link_with_no_acquired_subscribers_still_reads_its_users():
    tiktok = _link_uuid("TikTok bio")
    FAKE.creators[A].link_users[tiktok] = [FAKE.creators[A].spending[0]["user"]["uuid"]]
    _fresh_tracking()
    try:
        body = _ok(_walked(f"/admin/of-tracking-links/{fanvue_ids.to_alias(A, 'tracking_link', tiktok)}/fans",
                           account_id=A))
    finally:
        FAKE.creators[A].link_users[tiktok] = []
        _fresh_tracking()
    assert [f["username"] for f in body["fans"]] == ["orchid_fan"], body


def case_a_fanvue_rate_limit_in_the_background_link_users_walk_leaves_the_link_uncounted():
    users = f"/v1/tracking-links/{_link_uuid('Instagram bio')}/users"
    _fresh_tracking()
    FAKE.fail(429, {"error": "Too many requests"}, path=users, headers={"Retry-After": "7"}, times=2)
    _ok(_get(f"/admin/of-tracking-links/{LINK['id']}/fans", account_id=A))
    _run_spawned()
    of_tracking_api._COMPUTED.clear()
    body = _ok(_get("/admin/of-tracking-links/earnings", account_id=A))
    row = next(x for x in body["links"] if x["id"] == LINK["id"])
    assert row["earnings_cents"] is None and body["available"] is True, body
    _fresh_tracking()


def case_a_walk_that_hits_the_page_cap_answers_503_not_a_short_answer():
    for path, params in (("/admin/of-tracking-links", {"account_id": A}),):
        r = _capped(path, **params)
        assert r.status_code == 503 and r.headers.get("retry-after"), (path, r.status_code, r.text)


def case_the_monthly_earnings_bars_total_every_month_with_sales_from_the_ledger():
    n = len(FAKE.requests)
    got = _ok(_get("/api/of/v2/earnings/chart", monthlyTotal=1, start="2026-11-05", end="2026-11-05"))
    assert got == {"monthlyTotal": [{"date": "2026-10-01T00:00:00.000Z", "net": 2.4, "gross": 3.0},
                                    {"date": "2026-11-01T00:00:00.000Z", "net": 95.97, "gross": 119.97}]}, got
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def _day(m: int, d: int) -> int:
    return calendar.timegm((2026, m, d, 0, 0, 0))


def _items(*days: tuple[int, int, float, float]) -> list[dict]:
    return [{"time": _day(m, d), "gross": g, "net": n} for m, d, g, n in days]


def case_payout_stats_total_each_category_and_month_from_the_banked_ledger():
    assert PAYOUTS == {"list": {
        "total": {"all": {"total_gross": 122.97, "total_net": 98.37},
                  "subscribes": {"total_gross": 22.98, "total_net": 18.38},
                  "tips": {"total_gross": 5.0, "total_net": 4.0},
                  "chat_messages": {"total_gross": 84.99, "total_net": 67.99},
                  "post": {"total_gross": 10.0, "total_net": 8.0}},
        "months": {str(_day(10, 1)): {"total_gross": 3.0, "total_net": 2.4,
                                      "subscribes": _items((10, 20, 3.0, 2.4))},
                   str(_day(11, 1)): {"total_gross": 119.97, "total_net": 95.97,
                                      "subscribes": _items((11, 2, 9.99, 7.99), (11, 4, 9.99, 7.99)),
                                      "tips": _items((11, 2, 5.0, 4.0)),
                                      "chat_messages": _items((11, 3, 24.99, 19.99), (11, 5, 20.0, 16.0),
                                                              (11, 6, 40.0, 32.0)),
                                      "post": _items((11, 4, 10.0, 8.0))}}}}, PAYOUTS


def case_the_subscribers_chart_counts_new_subscribers_by_day():
    days = [f"2026-11-0{d}T00:00:00.000Z" for d in (2, 3, 4, 5)]
    assert SUBS_CHART == {"subscribes": [{"date": d, "count": c} for d, c in zip(days, (1, 0, 2, 1))],
                          "subscribers": 4, "total": None, "delta": None}, SUBS_CHART
    n = len(FAKE.requests)
    r = _get("/api/of/v2/subscriptions/subscribers/chart", by="renew", **_WEEK)
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:subscribers_chart_renew"), r.text
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_fan_retention_turns_its_revenue_and_ltv_cents_into_dollars():
    assert [r["periodStart"] for r in RETENTION["snapshots"]] == ["2026-11-23T00:00:00.000Z",
                                                                 "2026-11-16T00:00:00.000Z"], RETENTION
    first = RETENTION["snapshots"][0]
    assert {k: v for k, v in first.items() if k.startswith(("revenue", "ltv"))} == {
        "revenueCurrent": 123.45, "revenuePrevious": 98.0, "revenueRetained": 80.5, "revenueLost": 17.5,
        "revenueNewFans": 30.0, "revenueReactivatedFans": 12.95, "ltvSimple": 45.67, "ltvWeighted": 50.01}, first
    assert (first["paidActiveFansCount"], first["paidFanChurnRate"]) == (14, 0.125), first
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/insights/fan-retention-summary"]
    assert [q.get("periods") for q in sent] == [2], sent


def _published_post() -> str:
    return next(p["uuid"] for p in FAKE.creators[A].posts if p["text"] == "published post")


def case_spending_lists_refunds_and_chargebacks_in_dollars_with_aliases():
    assert SPENDING == {"list": [
        {"date": "2026-11-06T09:00:00.000Z", "gross": -9.99, "net": -7.99, "total": -10.99, "currency": "USD",
         "source": "chargeback", "postId": fanvue_ids.to_alias(A, "post", _published_post()),
         "user": {"id": QP, "name": "QP", "username": "quartz_fan"}},
        {"date": "2026-11-05T11:00:00.000Z", "gross": -15.0, "net": -12.0, "total": -16.5, "currency": "USD",
         "source": "refund", "postId": None, "user": {"id": FAN, "name": "Orchid Wanderer", "username": "orchid_fan"}},
    ], "nextCursor": None, "hasMore": False}, SPENDING
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/insights/spending"]
    assert (sent[0]["startDate"], sent[0]["endDate"]) == ("2026-11-01T00:00:00.000Z", "2026-12-01T00:00:00.000Z"), sent


def case_spending_passes_a_long_opaque_fanvue_cursor_through():
    cursor = "0" * 1000
    r = _get("/api/of/v2/insights/spending", cursor=base64.urlsafe_b64encode(cursor.encode()).decode().rstrip("="),
             **_NOVEMBER)
    assert r.status_code == 200, (r.status_code, r.text)
    assert [q.get("cursor") for q in (x["query"] for x in FAKE.requests if x["path"] == "/v1/insights/spending")][-1] \
        == cursor


def case_the_insights_routes_answer_501_on_onlyfans_and_fansly():
    for aid in (_OF, _FANSLY):
        for path, what in (("/api/of/v2/insights/fan-retention", "fan retention"),
                           ("/api/of/v2/insights/spending", "spending")):
            r = _get(path, aid)
            assert (r.status_code, r.json()["detail"]) == (501, f"{what}: not on this platform"), (aid, path, r.text)


def _link_uuid(name: str) -> str:
    return next(t["uuid"] for t in FAKE.creators[A].tracking_links if t["name"] == name)


def case_tracking_links_pass_fanvues_link_url_through_with_source_fanvue_and_aliased_ids():
    assert (TRACKING["of_available"], TRACKING["username"]) == (True, ME["username"]), TRACKING
    rows = {t["name"]: t for t in TRACKING["links"]}
    assert set(rows) == {"Instagram bio", "TikTok bio"}, TRACKING
    for name, url, clicks, subs, created in (("Instagram bio", "fv-1001", 1284, 2, "2026-10-26T12:00:00.000Z"),
                                             ("TikTok bio", "fv-1002", 563, 0, "2026-10-06T12:00:00.000Z")):
        got = rows[name]
        assert got["id"] == fanvue_ids.to_alias(A, "tracking_link", _link_uuid(name)), got
        assert {k: got[k] for k in ("code", "url", "clicks", "subscribers", "created_at", "end_date", "is_deleted",
                                    "source")} == {"code": None, "url": url, "clicks": clicks, "subscribers": subs,
                                                   "created_at": created, "end_date": None, "is_deleted": False,
                                                   "source": "fanvue"}, got
    assert not [k for t in TRACKING["links"] for k in t if k.endswith(("Gross", "Net", "Url"))], TRACKING
    assert [q.get("limit") for q in (r["query"] for r in FAKE.requests if r["path"] == "/v1/tracking-links")][:1] \
        == [50], FAKE.requests


def case_a_tracking_links_fans_are_its_claimers_by_alias():
    assert sorted((f["fan_id"], f["name"], f["username"], f["also_claimed_by"]) for f in LINK_FANS["fans"]) == sorted(
        [(FAN, "Orchid Wanderer", "orchid_fan", []), (QP, "QP", "quartz_fan", [])]), LINK_FANS
    assert LINK_FANS["counted_from"] == "2026-10-26T12:00:00Z", LINK_FANS
    sent = [r["path"] for r in FAKE.requests if r["path"].startswith("/v1/tracking-links/")]
    assert set(sent) == {f"/v1/tracking-links/{_link_uuid(n)}/users" for n in ("Instagram bio", "TikTok bio")}, sent


def case_an_onlyfans_tracking_read_that_fails_still_answers_of_unavailable():
    for path in ("/admin/of-tracking-links", "/admin/of-tracking-links/earnings"):
        r = _get(path, _OF, account_id=_OF)
        assert r.status_code == 200, (path, r.status_code, r.text)
        body = r.json()
        assert body.get("of_available", body.get("available")) is False and body["links"] == [], (path, body)


def _sale(order: str, at: str, gross: float, net: float, description: str, fan: int, name: str, handle: str,
          status: str = "done") -> dict:
    return {"id": order, "amount": gross, "net": net, "fee": round(gross - net, 2), "createdAt": at,
            "currency": "USD", "description": description, "status": status,
            "user": {"id": fan, "name": name, "username": handle}}


def case_transactions_answer_only_banked_kinds_in_of_shape_with_fan_aliases():
    assert TRANSACTIONS == {"list": [
        _sale("order-8", "2026-11-05T18:00:00+00:00", 20.0, 16.0, "Message from QP", QP, "QP",
              "quartz_fan"),
        _sale("order-6", "2026-11-04T08:00:00+00:00", 10.0, 8.0, "Post purchase by Orchid Wanderer", FAN,
              "Orchid Wanderer", "orchid_fan"),
        _sale("order-4", "2026-11-03T09:00:00+00:00", 15.0, 12.0, "Message from Orchid Wanderer", FAN,
              "Orchid Wanderer", "orchid_fan"),
        _sale("order-2", "2026-11-02T10:00:00+00:00", 9.99, 7.99, "Subscription from Orchid Wanderer", FAN,
              "Orchid Wanderer", "orchid_fan"),
    ], "hasMore": False}, TRANSACTIONS
    assert not _UUID.findall(json.dumps(TRANSACTIONS)), TRANSACTIONS


def case_a_pending_sale_answers_loading_and_a_banked_tip_answers_once_tips_bank():
    FAKE.add_earning(A, datetime(2026, 11, 7, 9, tzinfo=timezone.utc), "message", 700, 560,
                     FAKE.creators[A].spending[0]["user"]["uuid"])
    FAKE.creators[A].earnings[-1]["transactionOrderStatus"] = "pendingBalance"
    try:
        with _lifted(*_LIFT):
            first = _ok(_get("/api/of/v2/payouts/transactions", limit=1))
        with _lifted(*_LIFT, banked=_BANKED | {"tip"}):
            tips = _ok(_get("/api/of/v2/payouts/transactions", limit=50))
    finally:
        FAKE.creators[A].earnings.pop()
    assert [(r["status"], r["amount"]) for r in first["list"]] == [("loading", 7.0)] and first["hasMore"], first
    assert [r["description"] for r in tips["list"] if r["description"].startswith("Tip from ")] == [
        "Tip from QP", "Tip from Orchid Wanderer"], tips


def case_transactions_has_more_when_fanvue_has_another_feed_page():
    n = len(FAKE.creators[A].earnings)
    for i in range(50):
        FAKE.add_earning(A, datetime(2026, 10, 1, tzinfo=timezone.utc), "referral", 100 + i, 100 + i)
    try:
        with _lifted(*_LIFT):
            got = _ok(_get("/api/of/v2/payouts/transactions", limit=50))
    finally:
        del FAKE.creators[A].earnings[n:]
    assert len(got["list"]) < 50 and got["hasMore"] is True, got


def case_the_referrals_chart_drops_non_referral_rows_when_fanvue_ignores_the_source_filter():
    real = fanvue_shim.FanvueShimClient._walk

    def unfiltered(self, path, query, keep, *a, **kw):
        return real(self, path, {k: v for k, v in query.items() if k != "source"}, keep, *a, **kw)
    with _lifted(*_LIFT), patch.object(fanvue_shim.FanvueShimClient, "_walk", unfiltered):
        got = _ok(_get("/api/of/v2/payouts/referrals/chart", **_WEEK))
    assert got == REFERRALS, got


def case_a_buyer_uuid_equal_to_the_creators_answers_the_alias_banking_allocates():
    FAKE.add_earning(A, datetime(2026, 11, 7, 9, tzinfo=timezone.utc), "message", 300, 240,
                     FAKE.creators[A].spending[0]["user"]["uuid"])
    FAKE.creators[A].earnings[-1]["user"] = {**FAKE.creators[A].earnings[-1]["user"], "uuid": A}
    try:
        with _lifted(*_LIFT):
            got = _ok(_get("/api/of/v2/payouts/transactions", limit=1))
    finally:
        FAKE.creators[A].earnings.pop()
    assert got["list"][0]["user"]["id"] == fanvue_ids.to_alias(A, "fan", A), got
    assert isinstance(got["list"][0]["user"]["id"], int) and A not in json.dumps(got), got


def case_a_junk_window_answers_400_before_any_fanvue_request():
    n = len(FAKE.requests)
    with _lifted(*_LIFT):
        for path in ("/api/of/v2/payouts/transactions", "/api/of/v2/payouts/referrals/chart"):
            for params in ({"start": "junk"}, {"end": "2026-13-45"}):
                r = _get(path, **params)
                assert (r.status_code, r.json()["detail"]["error"]) == (400, "bad_date"), (path, params, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_a_referral_feed_past_one_page_takes_one_debit_per_page():
    n = len(FAKE.creators[A].earnings)
    for i in range(51):
        FAKE.add_earning(A, datetime(2026, 11, 4, 1, i, tzinfo=timezone.utc), "referral", 10, 10)
    try:
        with _lifted(*_LIFT), _admits() as took:
            got = _ok(_get("/api/of/v2/payouts/referrals/chart", **_WEEK))
    finally:
        del FAKE.creators[A].earnings[n:]
    assert took == ["/v1/insights/earnings"] * 2, took
    assert got["total"] == 7.6 and sum(c["count"] for c in got["chartCount"]) == 52, got


def case_transactions_paging_and_statements_filters_answer_not_built():
    n = len(FAKE.requests)
    with _lifted(*_LIFT):
        for params in ({"offset": 50}, {"type": "tips"}, {"type": ""}, {"startDate": "2026-11-01 00:00:00"},
                       {"startDate": ""}, {"marker": "1"}, {"tipsSource": "chat"}):
            r = _get("/api/of/v2/payouts/transactions", **params)
            assert (r.status_code, r.json()["detail"]) == (501, "not_built:transactions"), (params, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


@contextlib.contextmanager
def _admits():
    took: list[str] = []
    real = fanvue_client.Admission._take

    def take(self, prio, plan, buckets, now, spare=0):
        held = real(self, prio, plan, buckets, now, spare)
        if held is not None:
            took.append(plan.path_template)
        return held
    with patch.object(fanvue_client.Admission, "_take", take):
        yield took


def case_each_request_is_one_admission_debit():
    with _lifted(*_LIFT):
        for path, params in (("/api/of/v2/payouts/transactions", {"limit": 50, "offset": 0}),
                             ("/api/of/v2/payouts/referrals/chart", _WEEK)):
            with _admits() as took:
                _ok(_get(path, **params))
            assert took == ["/v1/insights/earnings"], (path, took)
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/insights/earnings"]
    assert sent[-1] == {"size": 50, "source": "referral", "startDate": "2026-11-02T00:00:00.000Z",
                        "endDate": "2026-11-06T00:00:00.000Z"}, sent[-1]
    assert sent[-2] == {"size": 50}, sent[-2]


def case_the_referrals_chart_answers_daily_gross_of_referral_rows():
    days = [f"2026-11-0{d}T00:00:00.000Z" for d in (2, 3, 4, 5)]
    assert REFERRALS == {"total": 2.5, "delta": None,
                         "chartAmount": [{"date": d, "count": c} for d, c in zip(days, (0, 0, 2.5, 0))],
                         "chartCount": [{"date": d, "count": c} for d, c in zip(days, (0, 0, 1, 0))]}, REFERRALS
    FAKE.add_earning(A, datetime(2026, 11, 4, 22, tzinfo=timezone.utc), "referral", 125, 100)
    try:
        with _lifted(*_LIFT):
            twice = _ok(_get("/api/of/v2/payouts/referrals/chart", start="2026-11-04", end="2026-11-04"))
    finally:
        FAKE.creators[A].earnings.pop()
    assert twice == {"total": 3.75, "delta": None, "chartAmount": [{"date": days[2], "count": 3.75}],
                     "chartCount": [{"date": days[2], "count": 2}]}, twice


def case_an_empty_referral_feed_answers_an_empty_chart():
    with _lifted(*_LIFT):
        quiet = _ok(_get("/api/of/v2/payouts/referrals/chart", start="2026-08-01", end="2026-08-02"))
        bare = _ok(_get("/api/of/v2/payouts/referrals/chart", start="2026-08-01 00:00:00", end="2026-08-01 23:59:59"))
    assert quiet == {"total": 0.0, "delta": None,
                     "chartAmount": [{"date": "2026-08-01T00:00:00.000Z", "count": 0},
                                     {"date": "2026-08-02T00:00:00.000Z", "count": 0}],
                     "chartCount": [{"date": "2026-08-01T00:00:00.000Z", "count": 0},
                                    {"date": "2026-08-02T00:00:00.000Z", "count": 0}]}, quiet
    assert bare["total"] == 0.0 and [p["count"] for p in bare["chartAmount"]] == [0], bare


def case_the_referrals_tile_reads_fanvue():
    relay_cache.invalidate_account(A)
    got = _ok(_get("/admin/stats/referrals", **{"from": "2026-11-02", "to": "2026-11-05", "account_id": A}))
    assert got == {"rows": [{"account_id": A, "total_cents": 250, "by_day": [
        {"day": "2026-11-02", "cents": 0}, {"day": "2026-11-03", "cents": 0}, {"day": "2026-11-04", "cents": 250},
        {"day": "2026-11-05", "cents": 0}]}], "unavailable": []}, got


def case_the_referrals_tile_answers_every_referral_row_on_the_fake():
    relay_cache.invalidate_account(A)
    n, buyer = len(FAKE.creators[A].earnings), FAKE.creators[A].spending[0]["user"]["uuid"]
    for day, gross in ((2, 100), (4, 75), (5, 40)):
        FAKE.add_earning(A, datetime(2026, 11, day, 9, tzinfo=timezone.utc), "referral", gross, gross)
    FAKE.add_earning(A, datetime(2026, 11, 3, 9, tzinfo=timezone.utc), "message", 999, 800, buyer)
    m = len(FAKE.requests)
    try:
        got = _ok(_get("/admin/stats/referrals", **{"from": "2026-11-02", "to": "2026-11-05", "account_id": A}))
        quiet = _ok(_get("/admin/stats/referrals", **{"from": "2026-08-01", "to": "2026-08-02", "account_id": A}))
    finally:
        del FAKE.creators[A].earnings[n:]
    assert got == {"rows": [{"account_id": A, "total_cents": 465, "by_day": [
        {"day": "2026-11-02", "cents": 100}, {"day": "2026-11-03", "cents": 0}, {"day": "2026-11-04", "cents": 325},
        {"day": "2026-11-05", "cents": 40}]}], "unavailable": []}, got
    assert quiet == {"rows": [{"account_id": A, "total_cents": 0, "by_day": [
        {"day": "2026-08-01", "cents": 0}, {"day": "2026-08-02", "cents": 0}]}], "unavailable": []}, quiet
    sent = [(r["method"], r["query"].get("source")) for r in FAKE.requests[m:] if r["path"] == "/v1/insights/earnings"]
    assert sent == [("GET", "referral")] * 2, sent


def case_a_referral_repeated_on_the_next_page_counts_once_on_the_tile():
    relay_cache.invalidate_account(A)
    row = lambda oid, day, gross: {"date": f"2026-11-0{day}T09:00:00.000Z", "gross": gross, "net": gross,
                                   "total": gross, "currency": "USD", "source": "referral", "transactionOrderId": oid,
                                   "transactionOrderStatus": "availableForPayout", "user": None}
    FAKE.fail(200, {"data": [row("ref-1", 2, 100), row("ref-2", 4, 75), row(None, 3, 10)], "nextCursor": "c1"},
              path="/v1/insights/earnings")
    FAKE.fail(200, {"data": [row("ref-2", 4, 75), row("ref-3", 5, 40), row(None, 3, 10)], "nextCursor": None},
              path="/v1/insights/earnings")
    got = _ok(_get("/admin/stats/referrals", **{"from": "2026-11-02", "to": "2026-11-05", "account_id": A}))
    assert got == {"rows": [{"account_id": A, "total_cents": 235, "by_day": [
        {"day": "2026-11-02", "cents": 100}, {"day": "2026-11-03", "cents": 20}, {"day": "2026-11-04", "cents": 75},
        {"day": "2026-11-05", "cents": 40}]}], "unavailable": []}, got


def case_the_second_agency_gets_403_on_every_insights_read():
    n = len(FAKE.requests)
    for path, params in (("/api/of/v2/subscriptions/subscribers/top", {"by": "total"}),
                         ("/api/of/v2/earnings/chart", {}), ("/api/of/v2/subscriptions/subscribers/chart", {}),
                         ("/api/of/v2/payouts/stats", {"startDate": "2026-10-01", "endDate": "2026-11-30"}),
                         ("/api/of/v2/insights/fan-retention", {}), ("/api/of/v2/insights/spending", {}),
                         ("/api/of/v2/payouts/transactions", {}), ("/api/of/v2/payouts/referrals/chart", {}),
                         ("/admin/of-tracking-links", {"account_id": A}),
                         ("/admin/of-tracking-links/earnings", {"account_id": A}),
                         (f"/admin/of-tracking-links/{LINK['id']}/fans", {"account_id": A})):
        r = _get(path, A, HTTP_B, **params)
        assert r.status_code == 403, (path, params, r.status_code, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_no_raw_fan_uuid_leaves_an_insights_read_and_nothing_was_written_upstream():
    foreign = {u.lower() for aid, body in BODIES for u in _UUID.findall(body)} - {A, B}
    assert not foreign, foreign
    assert [c for c in FAKE.calls if FAKE.effect(c) == "write"] == [], FAKE.calls
    assert FAKE.unmodelled == [], FAKE.unmodelled


if __name__ == "__main__":
    _harness.run()
