#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402

import automation_executor as ax  # noqa: E402
import link_share_api  # noqa: E402
import of_pacing  # noqa: E402
import of_tracking_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Transaction  # noqa: E402

_client = _harness.make_client()

_AID = "of_track_acct"


class FakeOF:

    def __init__(self, username="testcreator", page_cap=10):
        self._username = username
        self._page_cap = page_cap
        self.calls: list[dict] = []
        self.claimers: dict[int, list[int]] = {}
        self.claimer_calls: list[tuple[int, int, int]] = []
        self.claimers_fail: set[int] = set()
        self._code = 4
        self.store: dict[int, dict] = {}
        self._next_id = 3_600_000

    def me(self):
        return {"id": 999, "username": self._username}

    def seed(self, *, name, clicks=0, subs=0, created_at=None, fans=None):
        self._code += 1
        cid = self._next_id
        self._next_id += 1
        if fans is not None:
            self.claimers[cid] = list(fans)
            subs = subs or len(fans)
        self.store[cid] = {"id": cid, "campaignCode": self._code, "campaignName": name,
                           "countTransitions": clicks, "countSubscribers": subs,
                           "createdAt": created_at, "endDate": None, "isDeleted": False}
        return cid

    def campaign_claimers(self, campaign_id, *, limit=10, offset=0, query=None):
        self.claimer_calls.append((campaign_id, limit, offset))
        if campaign_id in self.claimers_fail:
            raise RuntimeError("429 Too Many Requests")
        ids = self.claimers.get(campaign_id, [])
        n = min(limit, self._page_cap)
        page = ids[offset:offset + n]
        return {"list": [{"id": i, "name": f"Fan {i}", "username": f"u{i}"} for i in page],
                "hasMore": offset + len(page) < len(ids), "marker": 1792340782}

    def tracking_links(self, *, limit=None, offset=0, with_deleted=False):
        self.calls.append({"limit": limit, "offset": offset, "with_deleted": with_deleted})
        rows = [c for c in self.store.values() if with_deleted or not c["isDeleted"]]
        n = min(limit or self._page_cap, self._page_cap)
        page = rows[offset:offset + n]
        return {"list": page, "hasMore": offset + len(page) < len(rows)}

    # OF create body field is `name` (campaignName 400s); the list response spells it campaignName.
    def create_tracking_link(self, *, name, code=None):
        if not name:
            raise RuntimeError('400 {"error":{"message":"Name is required"}}')
        self._code += 1
        cid = self._next_id
        self._next_id += 1
        item = {"id": cid, "campaignCode": self._code, "campaignName": name,
                "countTransitions": 0, "countSubscribers": 0,
                "createdAt": None, "endDate": None, "isDeleted": False}
        self.store[cid] = item
        return item

    def delete_tracking_link(self, campaign_id):
        c = self.store.get(int(campaign_id))
        if c:
            c.update(isDeleted=True, endDate="2026-10-18 12:00:00")
        return {"success": True}


def _use(fake):
    ax._make_client = lambda account_id: fake  # type: ignore[attr-defined]
    _fresh()
    return fake


def _fresh():
    of_tracking_api._CLAIMERS_CACHE.clear()
    of_tracking_api._CLAIMERS_FAILED.clear()
    of_tracking_api._COMPUTED.clear()
    of_tracking_api._WALKS.clear()
    while _spawned:
        _spawned.pop().close()


of_tracking_api._CLAIMERS_PAGE_SLEEP_S = 0
_spawned: list = []
_real_walk_spawn = of_tracking_api._spawn
of_tracking_api._spawn = _spawned.append


@contextlib.contextmanager
def _live_walks():
    of_tracking_api._spawn = _real_walk_spawn
    try:
        yield
    finally:
        of_tracking_api._spawn = _spawned.append


def _run_spawned():
    while _spawned:
        asyncio.run(_spawned.pop(0))



_n_acct = 0


def _acct() -> str:
    global _n_acct
    _n_acct += 1
    aid = f"of_track_earn_{_n_acct}"

    async def go():
        async with get_session() as s:
            s.add(Account(id=aid, nickname=aid))
    asyncio.run(go())
    return aid


def _tx(aid, fan, kind, cents, when, *, net=None, status="cleared"):
    async def go():
        async with get_session() as s:
            s.add(Transaction(account_id=aid, fan_id=fan, kind=kind, amount_cents=cents,
                              net_cents=net if net is not None else cents * 8 // 10,
                              occurred_at=datetime.fromisoformat(when), status=status,
                              currency="USD", source="ledger"))
    asyncio.run(go())


def _earnings(aid, *, settle=True):
    r = _client.get(f"/admin/of-tracking-links/earnings?account_id={aid}")
    assert r.status_code == 200, r.text
    if settle and _spawned:
        _run_spawned()
        r = _client.get(f"/admin/of-tracking-links/earnings?account_id={aid}")
    d = r.json()
    return d, {l["id"]: l for l in d["links"]}


def _fans(aid, cid):
    r = _client.get(f"/admin/of-tracking-links/{cid}/fans?account_id={aid}")
    assert r.status_code == 200, r.text
    return r.json()


def _age(aid, cid, by_s):
    subs, at, fans = of_tracking_api._CLAIMERS_CACHE[(aid, cid)]
    of_tracking_api._CLAIMERS_CACHE[(aid, cid)] = (subs, at - by_s, fans)


def _list():
    r = _client.get(f"/admin/of-tracking-links?account_id={_AID}")
    assert r.status_code == 200, r.text
    return r.json()


def case_url_is_built_from_username_and_code():
    f = _use(FakeOF(username="peerava"))
    f.seed(name="IG main")
    d = _list()
    assert d["username"] == "peerava", d
    assert d["url_verified"] is True, d
    row = d["links"][0]
    assert row["url"] == f"https://onlyfans.com/peerava/c{row['code']}", row


def case_create_uses_name_field_not_campaignname():
    _use(FakeOF())
    r = _client.post("/admin/of-tracking-links", json={"account_id": _AID, "name": "Reddit"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Reddit", body
    assert body["url"] and body["url"].endswith(f"/c{body['code']}"), body
    bad = _client.post("/admin/of-tracking-links", json={"account_id": _AID, "name": "  "})
    assert bad.status_code == 422, bad.text


def case_create_list_delete_round_trip():
    _use(FakeOF())
    made = _client.post("/admin/of-tracking-links",
                        json={"account_id": _AID, "name": "TikTok"}).json()
    cid = made["id"]
    assert cid is not None, made
    assert "TikTok" in {l["name"] for l in _list()["links"]}

    d = _client.delete(f"/admin/of-tracking-links/{cid}?account_id={_AID}")
    assert d.status_code == 200 and d.json()["deleted"] == cid, d.text
    row = next(l for l in _list()["links"] if l["name"] == "TikTok")
    assert row["is_deleted"] is True, row


def case_stats_map_clicks_and_subs():
    f = _use(FakeOF())
    f.seed(name="shoutout", clicks=42, subs=7)
    row = next(l for l in _list()["links"] if l["name"] == "shoutout")
    assert row["clicks"] == 42 and row["subscribers"] == 7, row


def case_of_unavailable_is_not_a_500():
    class Boom:
        def me(self): raise RuntimeError("no session")
        def tracking_links(self, **_kw): raise RuntimeError("no session")
    ax._make_client = lambda account_id: Boom()  # type: ignore[attr-defined]
    d = _list()
    assert d["of_available"] is False and d["links"] == [], d


def case_list_pages_through_has_more():
    f = _use(FakeOF(page_cap=10))
    for i in range(23):
        f.seed(name=f"L{i}", clicks=i)
    links = _list()["links"]
    assert [l["name"] for l in links] == [f"L{i}" for i in range(23)], [l["name"] for l in links]
    assert [c["offset"] for c in f.calls] == [0, 10, 20], f.calls
    assert all(c["with_deleted"] and c["limit"] for c in f.calls), f.calls


def case_deleted_rows_come_back_flagged_with_counts():
    f = _use(FakeOF())
    live = f.seed(name="live", clicks=5, subs=1)
    gone = f.seed(name="gone", clicks=9, subs=2)
    f.store[gone].update(isDeleted=True, endDate="2026-09-21 03:01:31")
    by = {l["id"]: l for l in _list()["links"]}
    assert by[live]["is_deleted"] is False, by
    assert by[gone]["is_deleted"] is True and by[gone]["clicks"] == 9 and by[gone]["subscribers"] == 2, by
    assert by[gone]["end_date"] == "2026-09-21 03:01:31", by



def case_earnings_sum_claimers_spend_per_link():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="IG", clicks=10, created_at="2026-09-01T00:00:00+00:00", fans=[1, 2])
    b = f.seed(name="TikTok", clicks=5, created_at="2026-09-02T00:00:00+00:00", fans=[3])
    z = f.seed(name="empty", clicks=3, created_at="2026-09-03T00:00:00+00:00")
    _tx(aid, 1, "ppv_message", 1000, "2026-09-10T10:00:00")
    _tx(aid, 2, "tip", 500, "2026-09-11T10:00:00")
    _tx(aid, 3, "ppv_post", 700, "2026-09-12T10:00:00")
    _tx(aid, 99, "tip", 9999, "2026-09-12T10:00:00")
    d, by = _earnings(aid)
    assert d["available"] is True, d
    assert by[a]["earnings_cents"] == 1500 and by[a]["fans_who_spent"] == 2 and by[a]["fans_counted"] == 2, by[a]
    assert by[b]["earnings_cents"] == 700 and by[b]["fans_who_spent"] == 1, by[b]
    assert by[z]["earnings_cents"] == 0 and by[z]["fans_who_spent"] == 0, by[z]
    assert z not in {c[0] for c in f.claimer_calls}, f.claimer_calls


def case_earnings_exclude_refunds_and_pre_created_and_post_end():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="IG", created_at="2026-09-05T12:00:00+00:00", fans=[1])
    f.store[a].update(isDeleted=True, endDate="2026-09-20 00:00:00")
    _tx(aid, 1, "tip", 100, "2026-09-05T11:59:59")
    _tx(aid, 1, "tip", 200, "2026-09-06T00:00:00")
    _tx(aid, 1, "tip", 400, "2026-09-07T00:00:00", status="refunded")
    _tx(aid, 1, "tip", 800, "2026-09-07T00:00:00", status="chargedback")
    _tx(aid, 1, "tip", 1600, "2026-09-07T00:00:00", status="failed")
    _tx(aid, 1, "tip", 3200, "2026-09-08T00:00:00", status="pending")
    _tx(aid, 1, "tip", 6400, "2026-09-21T00:00:00")
    _d, by = _earnings(aid)
    assert by[a]["earnings_cents"] == 3400, by[a]


def case_earnings_net_vs_gross_and_kind_buckets():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="IG", created_at="2026-09-01T00:00:00+00:00", fans=[1, 2])
    _tx(aid, 1, "subscription", 1000, "2026-09-02T00:00:00", net=800)
    _tx(aid, 1, "rebill", 1000, "2026-10-02T00:00:00", net=800)
    _tx(aid, 1, "ppv_message", 2000, "2026-09-03T00:00:00", net=1600)
    _tx(aid, 1, "ppv_post", 300, "2026-09-03T00:00:00", net=240)
    _tx(aid, 1, "ppv_stream", 400, "2026-09-03T00:00:00", net=320)
    _tx(aid, 1, "tip_post", 500, "2026-09-03T00:00:00", net=400)
    _tx(aid, 2, "subscription", 1000, "2026-09-02T00:00:00", net=777)
    _d, by = _earnings(aid)
    assert by[a]["earnings_cents"] == 6200 and by[a]["earnings_net_cents"] == 4937, by[a]
    assert by[a]["fans_who_spent"] == 1, by[a]
    fans = {r["fan_id"]: r for r in _client.get(
        f"/admin/of-tracking-links/{a}/fans?account_id={aid}").json()["fans"]}
    one = fans[1]
    assert (one["subs_cents"], one["messages_cents"], one["posts_cents"], one["streams_cents"], one["tips_cents"]) \
        == (2000, 2000, 300, 400, 500), one
    assert one["subs_net_cents"] == 1600 and one["total_net_cents"] == 4160, one
    assert one["total_cents"] == 5200 and one["other_cents"] == 0, one


def case_fan_claimed_by_two_links_splits_spend_by_time():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-08-01T00:00:00+00:00", fans=[1, 2])
    b = f.seed(name="B", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    f.store[b].update(isDeleted=True, endDate="2026-10-01 00:00:00")
    _tx(aid, 1, "tip", 500, "2026-08-15T00:00:00")
    _tx(aid, 1, "tip", 1000, "2026-09-15T00:00:00")
    _tx(aid, 1, "tip", 2000, "2026-10-15T00:00:00")
    _tx(aid, 2, "tip", 300, "2026-09-15T00:00:00")
    _d, by = _earnings(aid)
    assert by[a]["earnings_cents"] == 2800 and by[a]["fans_counted"] == 2, by[a]
    assert by[b]["earnings_cents"] == 1000 and by[b]["fans_counted"] == 1, by[b]

    def rows(cid):
        return {r["fan_id"]: r for r in _client.get(
            f"/admin/of-tracking-links/{cid}/fans?account_id={aid}").json()["fans"]}
    ra, rb = rows(a), rows(b)
    assert ra[1]["total_cents"] == 2500 and ra[1]["also_claimed_by"] == [b], ra[1]
    assert ra[2]["total_cents"] == 300 and ra[2]["also_claimed_by"] == [], ra[2]
    assert rb[1]["total_cents"] == 1000 and rb[1]["also_claimed_by"] == [a], rb[1]
    assert sum(r["total_cents"] for r in ra.values()) == by[a]["earnings_cents"]
    assert sum(r["total_cents"] for r in rb.values()) == by[b]["earnings_cents"]


def case_claimers_page_and_cache_until_subs_move():
    aid = _acct()
    f = _use(FakeOF(page_cap=10))
    a = f.seed(name="big", created_at="2026-09-01T00:00:00+00:00", fans=list(range(1, 24)))
    for fid in range(1, 24):
        _tx(aid, fid, "tip", 100, "2026-09-02T00:00:00")
    _d, by = _earnings(aid)
    assert by[a]["fans_counted"] == 23 and by[a]["earnings_cents"] == 2300, by[a]
    assert [c[2] for c in f.claimer_calls] == [0, 10, 20], f.claimer_calls
    list_calls = len(f.calls)
    _earnings(aid)
    assert len(f.claimer_calls) == 3, "a second read within the TTL must come from cache"
    assert len(f.calls) == list_calls, "within the memo's TTL /campaigns is not re-read either"
    of_tracking_api._COMPUTED.clear()
    _earnings(aid)
    assert len(f.claimer_calls) == 3 and len(f.calls) > list_calls, "claimers still cached past the memo"
    of_tracking_api._COMPUTED.clear()
    f.claimers[a].append(24)
    f.store[a]["countSubscribers"] = 24
    _tx(aid, 24, "tip", 100, "2026-09-02T00:00:00")
    d, by = _earnings(aid, settle=False)
    assert by[a]["fans_counted"] == 23 and d["pending"] == 0, "subs moved: the old claimers serve meanwhile"
    assert not _spawned, "walked under the re-walk floor ago: not re-walked yet"
    of_tracking_api._COMPUTED.clear()
    _age(aid, a, of_tracking_api._CLAIMERS_REWALK_MIN_S)
    d, by = _earnings(aid, settle=False)
    assert by[a]["fans_counted"] == 23 and d["pending"] == 0 and len(_spawned) == 1, (by[a], d)
    _run_spawned()
    _d, by = _earnings(aid)
    assert by[a]["fans_counted"] == 24 and len(f.claimer_calls) == 6, (by[a], f.claimer_calls)


def case_claimers_error_marks_only_that_link():
    aid = _acct()
    f = _use(FakeOF())
    ok = f.seed(name="ok", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    bad = f.seed(name="bad", created_at="2026-09-01T00:00:00+00:00", fans=[2])
    f.claimers_fail.add(bad)
    _tx(aid, 1, "tip", 100, "2026-09-02T00:00:00")
    d, by = _earnings(aid)
    assert d["available"] is True and by[ok]["earnings_cents"] == 100, by
    assert by[bad]["earnings_cents"] is None and by[bad]["fans_who_spent"] is None, by[bad]
    r = _client.get(f"/admin/of-tracking-links/{bad}/fans?account_id={aid}")
    assert r.status_code == 502, r.text
    calls = [c for c in f.claimer_calls if c[0] == bad]
    of_tracking_api._COMPUTED.clear()
    _d, by = _earnings(aid)
    assert by[bad]["earnings_cents"] is None and [c for c in f.claimer_calls if c[0] == bad] == calls, f.claimer_calls


def case_earnings_of_down_is_unavailable_not_500():
    class Boom:
        def me(self): raise RuntimeError("no session")
        def tracking_links(self, **_kw): raise RuntimeError("no session")
    ax._make_client = lambda account_id: Boom()  # type: ignore[attr-defined]
    d, _by = _earnings(_acct())
    assert d == {"available": False, "links": [], "pending": 0}, d


def case_fans_endpoint_details_rows():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="IG", created_at="2026-09-01T00:00:00+00:00", fans=[1, 2, 3])
    _tx(aid, 2, "tip", 900, "2026-09-02T00:00:00")
    _tx(aid, 3, "ppv_message", 400, "2026-09-02T00:00:00")
    d = _fans(aid, a)
    assert d["fans"] == [] and d["pending"] == 1 and d["counted_from"] == "2026-09-02T00:00:00Z", d
    assert d["counting"] is True, d
    assert not f.claimer_calls and len(_spawned) == 1, "never walked in the request"
    _run_spawned()
    r = _client.get(f"/admin/of-tracking-links/{a}/fans?account_id={aid}")
    assert r.status_code == 200 and r.json()["pending"] == 0 and r.json()["counting"] is False, r.text
    rows = r.json()["fans"]
    assert [x["fan_id"] for x in rows] == [2, 3, 1], rows
    assert rows[0]["name"] == "Fan 2" and rows[0]["username"] == "u2", rows[0]
    assert r.json()["counted_from"] == "2026-09-02T00:00:00Z", r.json()["counted_from"]
    assert _client.get(f"/admin/of-tracking-links/424242/fans?account_id={aid}").status_code == 404


def case_link_without_created_at_has_no_earnings():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="undated", created_at=None, fans=[1])
    _tx(aid, 1, "tip", 100, "2026-09-02T00:00:00")
    _d, by = _earnings(aid)
    assert by[a]["earnings_cents"] is None, by[a]
    assert not f.claimer_calls, f.claimer_calls


def case_net_missing_is_counted_not_imputed():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="IG", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    _tx(aid, 1, "tip", 1000, "2026-09-02T00:00:00", net=800)

    async def go():
        async with get_session() as s:
            s.add(Transaction(account_id=aid, fan_id=1, kind="tip", amount_cents=500, net_cents=None,
                              occurred_at=datetime.fromisoformat("2026-09-03T00:00:00"), status="cleared",
                              currency="USD", source="ws"))
    asyncio.run(go())
    _d, by = _earnings(aid)
    assert by[a]["earnings_cents"] == 1500 and by[a]["earnings_net_cents"] == 800, by[a]
    assert by[a]["net_missing_count"] == 1, by[a]


def case_cold_read_is_pending_and_one_walk_is_scheduled():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    b = f.seed(name="B", created_at="2026-09-02T00:00:00+00:00", fans=[2])
    _tx(aid, 1, "tip", 100, "2026-09-03T00:00:00")
    d, by = _earnings(aid, settle=False)
    assert d["available"] is True and d["pending"] == 2, d
    assert by[a]["earnings_cents"] is None and by[b]["fans_counted"] is None, by
    assert not f.claimer_calls and len(_spawned) == 1, (f.claimer_calls, _spawned)
    of_tracking_api._COMPUTED.clear()
    _earnings(aid, settle=False)
    _fans(aid, b)
    assert len(_spawned) == 1, "one walk per account at a time"
    _run_spawned()
    assert aid not in of_tracking_api._WALKS
    d, by = _earnings(aid)
    assert d["pending"] == 0 and by[a]["earnings_cents"] == 100 and by[b]["fans_counted"] == 1, by


def case_requested_link_is_walked_first():
    aid = _acct()
    f = _use(FakeOF())
    old = f.seed(name="old", created_at="2026-08-01T00:00:00+00:00", fans=[1])
    gone = f.seed(name="gone", created_at="2026-09-20T00:00:00+00:00", fans=[2])
    f.store[gone]["isDeleted"] = True
    mid = f.seed(name="mid", created_at="2026-09-01T00:00:00+00:00", fans=[3])
    new = f.seed(name="new", created_at="2026-09-10T00:00:00+00:00", fans=[4])
    _fans(aid, mid)
    _run_spawned()
    assert [c[0] for c in f.claimer_calls] == [mid, new, old, gone], f.claimer_calls
    _fresh()
    f.claimer_calls.clear()
    _earnings(aid, settle=False)
    of_tracking_api._COMPUTED.clear()
    _fans(aid, old)
    assert len(_spawned) == 1
    _run_spawned()
    assert [c[0] for c in f.claimer_calls] == [old, new, mid, gone], "a Details open jumps the running walk's queue"


def case_link_ended_before_the_ledger_is_never_walked():
    aid = _acct()
    f = _use(FakeOF())
    early = f.seed(name="early", created_at="2026-07-01T00:00:00+00:00", fans=[1, 2, 3])
    f.store[early].update(isDeleted=True, endDate="2026-08-01 00:00:00")
    open_gone = f.seed(name="open", created_at="2026-07-01T00:00:00+00:00", fans=[1])
    f.store[open_gone]["isDeleted"] = True
    _tx(aid, 1, "tip", 500, "2026-09-03T00:00:00")
    d, by = _earnings(aid)
    assert d["pending"] == 0, d
    assert by[early] == {"id": early, "earnings_cents": 0, "earnings_net_cents": 0, "fans_who_spent": 0,
                         "fans_counted": None, "net_missing_count": 0}, "fans never counted: no count, not OF's subs"
    assert by[open_gone]["earnings_cents"] == 500, "deleted without endDate is still walked"
    assert early not in {c[0] for c in f.claimer_calls}, f.claimer_calls
    got = _fans(aid, early)
    assert got["fans"] == [] and got["pending"] == 0 and got["counting"] is False, got
    of_tracking_api._CLAIMERS_CACHE[(aid, early)] = (3, time.monotonic(), [
        {"fan_id": i, "name": f"Fan {i}", "username": f"u{i}"} for i in (1, 2, 3)])
    of_tracking_api._COMPUTED.clear()
    _d, by = _earnings(aid)
    got = _fans(aid, early)
    assert by[early]["fans_counted"] == 3 == len(got["fans"]), (by[early], got)
    assert sum(r["total_cents"] for r in got["fans"]) == 0 == by[early]["earnings_cents"], got
    assert by[open_gone]["earnings_cents"] == 500, "an ended link's claimers take no spend"
    assert _fans(aid, open_gone)["fans"][0]["also_claimed_by"] == [], "an ended link shares no spend"


def case_walk_lock_is_free_between_links():
    aid = _acct()
    f = _use(FakeOF())
    for i in range(3):
        f.seed(name=f"L{i}", created_at=f"2026-09-0{i + 1}T00:00:00+00:00", fans=[i + 1])
    _earnings(aid, settle=False)
    walk = _spawned.pop()

    async def go():
        lock = of_tracking_api.walk_lock(aid)
        task = asyncio.create_task(walk)
        while not lock.locked():
            await asyncio.sleep(0)
        async with lock:
            seen = len(f.claimer_calls)
        await task
        return seen
    seen = asyncio.run(go())
    assert seen == 1 and len(f.claimer_calls) == 3, (seen, f.claimer_calls)
    of_tracking_api._WALK_LOCKS.pop(aid, None)


def case_shares_are_not_refreshed_while_pending():
    aid = _acct()
    f = _use(FakeOF())
    f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    calls = []
    real = link_share_api.refresh_shares

    async def spy(*a, **k):
        calls.append(a)
    link_share_api.refresh_shares = spy
    try:
        _earnings(aid, settle=False)
        assert calls == [], "pending figures never reach a public share"
        _run_spawned()
        assert len(calls) == 1 and calls[0][0] == aid, "the walk's end settles the shares, no read needed"
    finally:
        link_share_api.refresh_shares = real


def case_details_bump_while_the_walk_waits_on_the_lock():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-09-03T00:00:00+00:00", fans=[1])
    b = f.seed(name="B", created_at="2026-09-02T00:00:00+00:00", fans=[2])
    c = f.seed(name="C", created_at="2026-09-01T00:00:00+00:00", fans=[3])
    _earnings(aid, settle=False)
    walk = _spawned.pop()
    campaigns = list(f.store.values())

    async def go():
        lock = of_tracking_api.walk_lock(aid)
        await lock.acquire()
        task = asyncio.create_task(walk)
        for _ in range(5):
            await asyncio.sleep(0)
        of_tracking_api._schedule(aid, [], campaigns, c)
        lock.release()
        await task
    asyncio.run(go())
    assert [x[0] for x in f.claimer_calls] == [c, a, b], f.claimer_calls
    of_tracking_api._WALK_LOCKS.pop(aid, None)


def case_an_older_snapshot_is_not_republished_after_a_walk_drops_it():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    real = of_tracking_api._spend

    async def racing(*args):
        of_tracking_api._CLAIMERS_CACHE[(aid, a)] = (1, of_tracking_api.time.monotonic(), [{"fan_id": 1, "name": "",
                                                                                          "username": ""}])
        of_tracking_api._invalidate(aid)
        return await real(*args)
    of_tracking_api._spend = racing
    try:
        d, _by = _earnings(aid, settle=False)
    finally:
        of_tracking_api._spend = real
    assert d["pending"] == 1 and aid not in of_tracking_api._COMPUTED, "the stale pending snapshot is not memoised"
    d, by = _earnings(aid, settle=False)
    assert d["pending"] == 0 and by[a]["fans_counted"] == 1, d


def case_bad_later_campaigns_page_is_unavailable_not_partial():
    f = _use(FakeOF(page_cap=10))
    for i in range(15):
        f.seed(name=f"L{i}")
    real = f.tracking_links

    def flaky(*, limit=None, offset=0, with_deleted=False):
        return {"error": "rate limited"} if offset else real(limit=limit, offset=offset, with_deleted=with_deleted)
    f.tracking_links = flaky
    d = _list()
    assert d["of_available"] is False and d["links"] == [], d


class _Resp429:
    status_code = 429
    headers: dict = {}
    def __init__(self, text): self.text = text


def _of429(text):
    from of_client import OFAPIError
    return OFAPIError("429", response=_Resp429(text))


def _throttle_page2(f, text):
    real, hit = f.tracking_links, []
    def flaky(**kw):
        f.calls.append(dict(kw, flaky=True))
        if kw["offset"] and not hit:
            hit.append(1)
            raise _of429(text)
        return real(**kw)
    f.tracking_links = flaky


def _page2_calls(f):
    return [c for c in f.calls if c.get("flaky") and c["offset"]]


def case_list_retries_once_when_of_asks_to_wait_a_second():
    f = _use(FakeOF(page_cap=10))
    for i in range(13):
        f.seed(name=f"L{i}")
    _throttle_page2(f, '{"error":{"message":"Too many requests. Please allow 1 seconds."}}')
    try:
        d = _list()
        assert d["of_available"] is True and len(d["links"]) == 13, d
        assert len(_page2_calls(f)) == 2, f.calls
        assert of_pacing.cooling(_AID), "the 429 went through the Creator's gate"
    finally:
        of_pacing._gates.pop(_AID, None)


def case_list_long_of_wait_still_fails_fast():
    f = _use(FakeOF(page_cap=10))
    for i in range(13):
        f.seed(name=f"L{i}")
    _throttle_page2(f, '{"error":{"message":"Too many requests. Please allow 30 seconds."}}')
    t0 = time.monotonic()
    try:
        d = _list()
    finally:
        of_pacing._gates.pop(_AID, None)
    assert d["of_available"] is False and len(_page2_calls(f)) == 1, (d, f.calls)
    assert time.monotonic() - t0 < 2, "a wait past the budget fails at once"


class _Clock:
    time = staticmethod(time.time)

    def __init__(self):
        self.t = 10_000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0.0)


def case_walk_list_read_retries_only_through_paced():
    aid = _acct()
    sent = []

    class Paced(FakeOF):
        def tracking_links(self, **kw):
            def call():
                sent.append(kw["offset"])
                raise _of429('{"error":{"message":"Too many requests. Please allow 1 seconds."}}')
            return of_pacing.paced(aid, call)
    f = Paced()
    real_time = of_pacing.time
    of_pacing.time = _Clock()
    try:
        async def go():
            return await of_pacing.walk(aid, "tracking_claimers", lambda: asyncio.to_thread(of_tracking_api._read_all, f, aid))
        try:
            asyncio.run(go())
            raise AssertionError("a second 429 must fail the page")
        except Exception as e:
            assert of_pacing.retry_after(e) is not None, e
    finally:
        of_pacing.time = real_time
        of_pacing._gates.pop(aid, None)
    assert sent == [0, 0], f"one retry, paced's: {sent}"


def case_concurrent_reads_share_one_campaign_list_read():
    aid = _acct()
    f = _use(FakeOF())
    f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    real = f.tracking_links

    def slow(**kw):
        time.sleep(0.05)
        return real(**kw)
    f.tracking_links = slow

    async def go():
        return await asyncio.gather(of_tracking_api._compute(aid), of_tracking_api._compute(aid))
    a, b = asyncio.run(go())
    assert a is not None and b is not None and len(f.calls) == 1, f.calls


def case_walk_progress_rederives_from_the_list_already_read():
    aid = _acct()
    f = _use(FakeOF())
    for i in range(6):
        f.seed(name=f"L{i}", created_at=f"2026-09-0{i + 1}T00:00:00+00:00", fans=[i + 1])
    d, _by = _earnings(aid, settle=False)
    assert d["pending"] == 6 and len(f.calls) == 1, (d, f.calls)
    _run_spawned()
    d, _by = _earnings(aid, settle=False)
    assert d["pending"] == 0 and len(f.calls) == 1, ("progress and the walk's end re-read OF", f.calls)


def case_walk_that_cannot_build_a_client_marks_its_links_failed():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    f.seed(name="B", created_at="2026-09-02T00:00:00+00:00", fans=[2])
    _earnings(aid, settle=False)

    def no_session(_aid):
        raise RuntimeError("no session")
    ax._make_client = no_session
    try:
        _run_spawned()
    finally:
        ax._make_client = lambda _aid: f
    of_tracking_api._COMPUTED.clear()
    d, by = _earnings(aid, settle=False)
    assert d["pending"] == 0 and by[a]["earnings_cents"] is None, (d, by[a])
    assert not _spawned, "failed links back off; no walk respawned on every poll"


def case_link_queued_during_the_final_list_sync_is_walked():
    aid = _acct()
    f = _use(FakeOF())
    a = f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    _earnings(aid, settle=False)
    late = f.seed(name="late", created_at="2026-09-02T00:00:00+00:00", fans=[2])
    real = of_tracking_api._sync_lists

    async def sync(account_id, client, campaigns):
        if late not in {c[0] for c in f.claimer_calls}:
            of_tracking_api._schedule(account_id, [f.store[late]], campaigns, None)
        await real(account_id, client, campaigns)
    of_tracking_api._sync_lists = sync
    try:
        asyncio.run(_spawned.pop(0))
    finally:
        of_tracking_api._sync_lists = real
    assert [c[0] for c in f.claimer_calls] == [a, late] and aid not in of_tracking_api._WALKS, f.claimer_calls
    assert not _spawned, "walked in the same walk, not left for the next poll"


def case_prewarm_frees_the_walk_lock_between_moved_links():
    aid = _acct()
    f = _use(FakeOF())
    ids = [f.seed(name=f"L{i}", created_at=f"2026-09-0{i + 1}T00:00:00+00:00", fans=[i + 1]) for i in range(2)]
    for cid in ids:
        of_tracking_api._CLAIMERS_CACHE[(aid, cid)] = (0, time.monotonic(), [])

    settled = []

    async def settle(account_id):
        settled.append(account_id)

    async def go():
        lock = of_tracking_api.walk_lock(aid)
        task = asyncio.create_task(of_tracking_api.prewarm(aid, None))
        while not f.claimer_calls:
            await asyncio.sleep(0)
        async with lock:
            seen = len(f.claimer_calls)
        assert await task is True
        return seen
    real_settle, of_tracking_api._settle_shares = of_tracking_api._settle_shares, settle
    try:
        with _live_walks():
            seen = asyncio.run(go())
    finally:
        of_tracking_api._WALK_LOCKS.pop(aid, None)
        of_tracking_api._settle_shares = real_settle
    assert seen == 1 and sorted(c[0] for c in f.claimer_calls) == ids, (seen, f.claimer_calls)
    assert all(of_tracking_api._CLAIMERS_CACHE[(aid, cid)][0] == 1 for cid in ids)
    assert aid not in of_tracking_api._WALKS and not _spawned
    assert settled == [], "prewarm's own walk leaves the shares to the next page read"


def case_prewarm_waits_for_its_links_not_the_routes_walk():
    aid = _acct()
    f = _use(FakeOF())
    route = [f.seed(name=f"R{i}", created_at=f"2026-09-0{i + 1}T00:00:00+00:00", fans=[i + 1]) for i in range(4)]
    moved = f.seed(name="M", created_at="2026-08-01T00:00:00+00:00", fans=[9])
    of_tracking_api._CLAIMERS_CACHE[(aid, moved)] = (0, time.monotonic(), [])
    _earnings(aid, settle=False)
    walk = _spawned.pop()
    real = f.campaign_claimers

    def slow(campaign_id, **kw):
        if campaign_id != moved:
            time.sleep(0.2)
        return real(campaign_id, **kw)
    f.campaign_claimers = slow

    async def go():
        with _live_walks():
            pre = asyncio.create_task(of_tracking_api.prewarm(aid, None))
            await asyncio.sleep(0)
            task = asyncio.create_task(walk)
            assert await pre is True
            at_return = [c[0] for c in f.claimer_calls]
            await task
        return at_return
    try:
        at_return = asyncio.run(go())
    finally:
        of_tracking_api._WALK_LOCKS.pop(aid, None)
    assert moved in at_return and len([c for c in at_return if c in route]) <= 2, at_return
    assert sorted(c[0] for c in f.claimer_calls) == sorted(route + [moved]), f.claimer_calls
    assert of_tracking_api._CLAIMERS_CACHE[(aid, moved)][0] == 1 and aid not in of_tracking_api._WALKS


def _blocking_reads(f, walking: bool):
    gate, real = threading.Event(), f.tracking_links

    def read(**kw):
        out = real(**kw)
        if of_pacing.in_walk() == walking:
            gate.wait(5)
        return out
    f.tracking_links = read
    return gate


def case_route_read_never_joins_a_walks_list_read():
    aid = _acct()
    f = _use(FakeOF())
    f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    gate = _blocking_reads(f, walking=True)

    async def go():
        walk = asyncio.create_task(of_pacing.walk(aid, "link_prewarm", lambda: of_tracking_api._campaigns(aid)))
        while not f.calls:
            await asyncio.sleep(0.01)
        try:
            return await asyncio.wait_for(of_tracking_api._campaigns(aid), 2)
        finally:
            gate.set()
            await walk
    rows = asyncio.run(go())
    assert rows and len(f.calls) == 2, ("the route read its own list, inside its budget", f.calls)


def case_create_or_delete_drops_the_list_read_in_flight():
    aid = _acct()
    f = _use(FakeOF())
    f.seed(name="A", created_at="2026-09-01T00:00:00+00:00", fans=[1])
    gate = _blocking_reads(f, walking=False)

    async def go():
        before = asyncio.create_task(of_tracking_api._compute(aid))
        while not f.calls:
            await asyncio.sleep(0.01)
        made = f.seed(name="B", created_at="2026-09-02T00:00:00+00:00", fans=[2])
        of_tracking_api._invalidate(aid)
        gate.set()
        after = await of_tracking_api._compute(aid)
        await before
        return made, after
    made, after = asyncio.run(go())
    assert made in {c["id"] for c in after.campaigns}, ("the read after a create sees it", f.calls)


_harness.run()
