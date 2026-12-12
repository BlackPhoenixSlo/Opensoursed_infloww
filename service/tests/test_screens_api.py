#!/usr/bin/env python3
import _harness  # MUST be first: binds temp DB

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

import anyio.from_thread  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import employees  # noqa: E402
import of_pacing  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, UserAccount  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from unittest.mock import Mock, patch  # noqa: E402

IDS = fx.seed_two_agencies()
A1, B1, A2 = IDS["creator_a"], IDS["creator_b"], "1000003"


async def _second_creator() -> None:
    async with get_session() as s:
        s.add(Account(id=A2, nickname="creator_a2", color="#aaaaaa"))
    async with get_session() as s:
        s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=A2))


asyncio.run(_second_creator())
for aid in (A1, B1, A2):
    d = account_registry.ACCOUNTS_DIR / aid
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(aid, nickname=f"n{aid}")
    (d / "latest.json").write_text(json.dumps({"session": "s.json"}))

EMP_A = asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#bbbbbb"))
# One loop for every request as in the relay: TestClient's per-request loop strands relay_cache's locks
_LOOP = contextlib.ExitStack()
PORTAL = _LOOP.enter_context(anyio.from_thread.start_blocking_portal())


def _one_loop(client):
    client.portal = PORTAL
    return client


OWNER_A = _one_loop(fx.login_owner("agency_a_owner"))
CHATTER_A = _one_loop(fx.login_chatter("chatter_a"))
CHATTER_AB = _one_loop(fx.login_chatter("chatter_ab"))
WINDOW = {"from": "2026-10-01T00:00:00Z", "to": "2026-10-31T00:00:00Z"}


class FakeOF:

    def __init__(self, aid: str, slow_s: float = 0.0, fail: set[str] | None = None,
                 slow_on: set[str] | None = None) -> None:
        self.aid, self.slow_s, self.fail, self.slow_on = aid, slow_s, fail or set(), slow_on
        self.more_fans = 0

    def _call(self, name: str, body):
        with LOCK:
            CALLS.append((self.aid, name))
        if self.slow_s and (self.slow_on is None or name in self.slow_on):
            time.sleep(self.slow_s)
        if name in self.fail:
            raise OFAPIError("boom", response=_Resp(500, '{"error":"slop"}'))
        return body

    def me(self):
        return self._call("me", {"id": int(self.aid), "username": f"u{self.aid}", "name": f"C {self.aid}"})

    def subscription_counts_all(self):
        n = int(self.aid) % 97 + self.more_fans
        return self._call("counts", {"subscribers": {"active": n, "all": 2 * n, "expired": n}})

    def subscribers_chart(self, start=None, end=None, by=None):
        return self._call("chart", {"subscribers": int(self.aid) % 13, "start": start, "end": end, "by": by})

    def notifications_count(self):
        return self._call("notif", {"all": int(self.aid) % 7, "tip": 1})

    def list_chats(self, **kw):
        n = 30 if self.aid == A1 else 3
        rows = [{"withUser": {"id": int(self.aid) * 100 + i}, "lastMessage": {"id": i, "text": "hi"},
                 "unreadMessagesCount": 0} for i in range(n)]
        off, lim = int(kw.get("offset") or 0), int(kw.get("limit") or 10)
        return self._call("chats", {"list": rows[off:off + lim], "hasMore": off + lim < n})


class _Resp:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code, self.text = status_code, text


LOCK = threading.Lock()
CALLS: list[tuple[str, str]] = []
FAKES: dict[str, FakeOF] = {}


def _use(**fakes: FakeOF) -> None:
    FAKES.clear()
    FAKES.update({f.aid: f for f in fakes.values()})
    CALLS.clear()
    import relay_cache
    import screens_api
    relay_cache._cache.clear()
    relay_cache._held.clear()
    screens_api._SHARED.clear()
    screens_api._LAST.clear()
    screens_api._EXPIRED_INBOX.clear()


server._load_client = lambda aid: FAKES[aid]
_use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))


def _get(client, path: str, aid: str | None = None, **params):
    r = client.get(path, params=params, headers={"X-Account-Id": aid} if aid else {})
    return r.status_code, r.json()


def _view(env: dict) -> dict:
    assert set(env) == {"answers", "asOf"} and isinstance(env["asOf"], int), set(env)
    v: dict = {"errors": [], "refreshing": [], "asOf": env["asOf"]}
    seen: set[tuple] = set()
    for a in env["answers"]:
        assert ("body" in a) != ("status" in a) and {"accountId", "read"} <= set(a), a
        assert (a["accountId"], a["read"]) not in seen, f"duplicate answer {a}"
        seen.add((a["accountId"], a["read"]))
        if "status" in a:
            v["errors"].append(a)
            continue
        if a.get("refreshing"):
            v["refreshing"].append({"accountId": a["accountId"], "read": a["read"]})
        if a["accountId"] is None:
            v[a["read"]] = a["body"]
        else:
            v.setdefault(a["read"], {})[a["accountId"]] = a["body"]
    return v


def _late(v: dict) -> set[tuple]:
    return {(e["accountId"], e["read"]) for e in v["errors"]
            if e["status"] == 504 and e["detail"] == {"upstream_status": "bundle_deadline"}}


def _dash(client, **params):
    r = client.get("/admin/screens/dashboard", params={**WINDOW, **params})
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    assert r.headers.get("cache-control") == "no-store"
    return _view(r.json())


def _inbox(client, **params):
    r = client.get("/admin/screens/inbox", params=params)
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-store", r.text
    return _view(r.json())


def _put(client, tab: str, blob: dict) -> None:
    r = client.put(f"/admin/settings/{tab}", json=blob)
    assert r.status_code == 200, f"PUT {tab}: {r.status_code} {r.text}"


def _role(pages: dict[str, bool]) -> None:
    _put(OWNER_A, "roles", {"enforce": True, "roles": [{"id": "fx", "name": "Fixture fx", "description": "",
                                                         "permissions": pages, "scope": "self"}],
                            "assignments": {str(EMP_A): "fx"}})


def _reset_roles() -> None:
    _put(OWNER_A, "roles", {"enforce": False})



def case_owner_dashboard_is_the_per_creator_routes_in_one_call():
    _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
    got = _dash(OWNER_A)
    assert list(got["profile"]) == [a["id"] for a in got["accounts"]["accounts"]], "roster order"
    assert sorted(got["profile"]) == [A1, A2], got["profile"]
    assert got["errors"] == [], got["errors"]
    assert got["settings"] == _get(OWNER_A, "/admin/settings/applied")[1]
    assert got["accounts"] == _get(OWNER_A, "/admin/accounts")[1]
    assert got["perModel"] == _get(OWNER_A, "/admin/stats/per-model", **WINDOW)[1]
    for aid in got["profile"]:
        assert got["profile"][aid] == _get(OWNER_A, "/api/of/v2/users/me", aid, max_age=1800)[1]
        assert got["subscriberCounts"][aid] == _get(OWNER_A, "/api/of/v2/subscriptions/count/all", aid)[1]
        chart = _get(OWNER_A, "/api/of/v2/subscriptions/subscribers/chart", aid,
                     start=WINDOW["from"], end=WINDOW["to"])[1]
        assert got["newFans"][aid] == {"subscribers": chart["subscribers"]}
    assert all(aid != B1 for aid, _ in CALLS), CALLS


def case_dashboard_without_dates_reads_the_chart_as_the_hook_does():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    got = _view(OWNER_A.get("/admin/screens/dashboard").json())
    assert got["newFans"][A1] == {"subscribers": int(A1) % 13}
    assert (A1, "chart") in CALLS


def case_owner_inbox_is_the_per_creator_routes_in_one_call():
    _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
    got = _inbox(OWNER_A)
    assert got["accounts"] == _get(OWNER_A, "/admin/accounts")[1]
    assert sorted(got["chats"]) == [A1, A2] and got["errors"] == [], got
    for aid in (A1, A2):
        assert got["notificationCounts"][aid] == _get(OWNER_A, "/api/of/v2/users/notifications/count", aid)[1]
        assert got["chats"][aid] == _get(OWNER_A, "/api/of/v2/chats", aid, limit=25, offset=0, order="recent")[1]
        assert got["splitInbox"][aid] == _get(OWNER_A, "/admin/split-inbox", account_id=aid)[1]
    assert {a: got["chats"][a]["hasMore"] for a in (A1, A2)} == {A1: True, A2: False}, got["chats"]
    nxt = _inbox(OWNER_A, cursor=25)
    assert nxt["chats"][A1] == _get(OWNER_A, "/api/of/v2/chats", A1, limit=25, offset=25, order="recent")[1]
    assert nxt["chats"][A1]["hasMore"] is False



def case_a_deep_inbox_bundle_cannot_forward_explicit_intent():
    for headers in ({"X-List-Caller": "replay"}, {"X-List-Intent": "explicit"}):
        _use(a1=FakeOF(A1), a2=FakeOF(A2))
        r = OWNER_A.get("/admin/screens/inbox", params={"cursor": 100}, headers=headers)
        assert r.status_code == 200, r.text
        got = _view(r.json())
        refused = {e["accountId"] for e in got["errors"] if e["read"] == "chats" and e["status"] == 428}
        assert refused == {A1, A2} and "chats" not in got, got
        assert not any(name == "chats" for _, name in CALLS), CALLS


def case_the_inbox_lists_only_onlyfans_creators():
    saved = account_registry.load_meta(A2)
    try:
        for key, listed in ((None, True), ("onlyfans", True), (" OnlyFans ", True), ("myspace", False),
                            ("fansly", False)):
            meta = {k: v for k, v in saved.items() if k != "platform"}
            if key is not None:
                meta["platform"] = key
            account_registry.save_meta(A2, meta)
            _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
            assert (A2 in _inbox(OWNER_A)["chats"]) is listed, key
    finally:
        account_registry.save_meta(A2, saved)

@contextlib.contextmanager
def _platform(aid: str, key: str):
    saved = account_registry.load_meta(aid)
    account_registry.save_meta(aid, {**saved, "platform": key})
    try:
        yield
    finally:
        account_registry.save_meta(aid, saved)


def _loads(aid: str):
    with LOCK:
        CALLS.append((aid, "client"))
    return FAKES[aid]


REFUSED = "subscribers chart: not on this platform"
CHART_ROUTE = (
    ("onlyfans", FakeOF, 200, {"subscribers": int(A2) % 13, "start": "a", "end": "b", "by": None},
     [(A2, "client"), (A2, "chart")]),
    ("fansly", FakeOF, 501, {"detail": REFUSED}, []),
)


def case_the_chart_route_on_fansly_answers_501_before_any_client():
    for platform, fake, status, body, calls in CHART_ROUTE:
        _use(a2=fake(A2))
        with _platform(A2, platform), patch.object(server, "_load_client", _loads):
            got = _get(OWNER_A, "/api/of/v2/subscriptions/subscribers/chart", A2, start="a", end="b")
        assert got == (status, body), (platform, got)
        assert CALLS == calls, (platform, CALLS)


NEW_FANS_WARM = (
    ({}, "_LAST"),
    ({"accounts": f"{A1},{A2}"}, "_cached"),
)


def case_fansly_new_fans_refuses_before_its_warm_last_value_and_cache():
    import relay_cache
    import screens_api
    for params, warm_path in NEW_FANS_WARM:
        _use(a1=FakeOF(A1), a2=FakeOF(A2))
        warm = _dash(OWNER_A)
        assert warm["newFans"][A2] is not None and not warm["errors"], warm
        assert any(k[1:3] == ("newFans", A2) for k in screens_api._LAST), warm_path
        assert any(k[:2] == ("screen_subs_chart", A2) for k in relay_cache._cache), warm_path
        n = len(CALLS)
        with _platform(A2, "fansly"):
            got = _dash(OWNER_A, **params)
        assert got["errors"] == [{"accountId": A2, "read": "newFans", "status": 501, "detail": REFUSED}], (
            warm_path, got["errors"])
        assert got["newFans"] == {A1: warm["newFans"][A1]}, (warm_path, got["newFans"])
        assert {r: got[r][A2] for r in ("profile", "subscriberCounts")} == {
            r: warm[r][A2] for r in ("profile", "subscriberCounts")}, warm_path
        assert [c for c in CALLS[n:] if c[0] == A2 and c[1] == "chart"] == [], (warm_path, CALLS[n:])


def _lanes() -> dict[str, dict]:
    with server._lane_stats_lock:
        return {aid: dict(server._lane_stats.get(aid) or server._new_lane_stat()) for aid in (A1, A2)}


def case_only_the_open_creator_reads_as_the_user():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    of_pacing._last_user.clear()
    before = _lanes()
    r = OWNER_A.get("/admin/screens/inbox", params={"focus": A1}, headers={"X-Priority": "user"})
    assert r.status_code == 200 and not _view(r.json())["errors"], r.text
    after = _lanes()
    d = {aid: {k: after[aid][k] - before[aid][k] for k in ("calls_user", "calls_background")} for aid in (A1, A2)}
    assert d[A1]["calls_user"] > 0 and d[A1]["calls_background"] == 0, d
    assert d[A2]["calls_user"] == 0 and d[A2]["calls_background"] > 0, d
    assert set(of_pacing._last_user) == {A1}, of_pacing._last_user


def case_reads_queued_at_the_deadline_run_on():
    import screens_api
    _use(a1=FakeOF(A1, slow_s=0.3), a2=FakeOF(A2, slow_s=0.3))
    real, screens_api.BUNDLE_READS = screens_api.BUNDLE_READS, 1
    try:
        first = _dash(OWNER_A, deadline_ms=100)
        assert len({(e["accountId"], e["read"]) for e in first["errors"]}) >= 5, first["errors"]
        time.sleep(7 * 0.3 + 0.8)
        n = len(CALLS)
        assert sorted(set(CALLS)) == sorted({(a, c) for a in (A1, A2) for c in ("me", "counts", "chart")}), CALLS
    finally:
        screens_api.BUNDLE_READS = real
    second = _dash(OWNER_A, deadline_ms=1000)
    assert second["errors"] == [], second
    assert CALLS[n:] == [], CALLS[n:]



def case_chatter_sees_only_its_creators_and_naming_another_reads_nothing():
    _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
    got = _dash(CHATTER_A)
    assert list(got["profile"]) == [A1, A2], got["profile"]
    assert "accounts" not in got, "a chatter's list is /chatter/me/accounts: never a bundle answer"
    narrowed = _dash(CHATTER_A, accounts=f"{B1},{A2}")
    assert list(narrowed["profile"]) == [A2], narrowed
    assert {"accountId": B1, "read": "*", "status": 404, "detail": "not on this screen"} in narrowed["errors"]
    inbox = _inbox(CHATTER_A, accounts=B1)
    assert "chats" not in inbox and inbox["errors"][0]["status"] == 404
    assert all(aid != B1 for aid, _ in CALLS), CALLS
    both = _dash(CHATTER_AB)
    assert sorted(both["profile"]) == sorted([A1, A2, B1])


def case_a_shared_inbox_read_never_crosses_a_split_inbox_binding():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    put = lambda cfg: OWNER_A.put("/admin/split-inbox", json={"account_id": A1, "config": cfg})
    assert put({"group_count": 2, "assignments": {},
                "chatter_groups": {IDS["chatter_a"]: 1, IDS["chatter_ab"]: 2}}).status_code == 200
    try:
        ids = lambda c: [r["withUser"]["id"] for r in _inbox(c, accounts=A1)["chats"][A1]["list"]]
        owner, one, two = ids(OWNER_A), ids(CHATTER_A), ids(CHATTER_AB)
        assert len(owner) == 25 and {i % 2 for i in owner} == {0, 1}, owner
        assert one and all(i % 2 == 0 for i in one), one
        assert two and all(i % 2 == 1 for i in two), two
    finally:
        put({"group_count": 1, "assignments": {}, "chatter_groups": {}})


def case_a_role_without_the_dashboard_gets_the_routes_own_403():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _role({"/messages-pro": True})
    try:
        got = _dash(CHATTER_A)
        want = _get(CHATTER_A, "/api/of/v2/subscriptions/count/all", A1)
        assert want[0] == 403, want
        errs = {(e["accountId"], e["read"]): e for e in got["errors"]}
        assert errs[A1, "subscriberCounts"]["status"] == 403
        assert errs[A1, "subscriberCounts"]["detail"] == want[1]["detail"], (errs, want)
        assert A1 not in got.get("subscriberCounts", {}), got
        assert not any(name == "counts" for _, name in CALLS), CALLS
    finally:
        _reset_roles()


def case_a_hidden_per_model_card_reads_none_of_it():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _role({"/": True, "/messages-pro": True, "/#card-per-model": False})
    try:
        got = _dash(CHATTER_A)
        assert "/#card-per-model" in got["settings"]["permissions"]["denied_cards"]
        assert "perModel" not in got
        assert "subscriberCounts" not in got and "newFans" not in got, got
        assert {name for _, name in CALLS} == {"me"}, CALLS
    finally:
        _reset_roles()



def case_a_slow_creator_is_stale_and_the_rest_is_on_time():
    _use(a1=FakeOF(A1), a2=FakeOF(A2, slow_s=1.5))
    t0 = time.monotonic()
    got = _dash(OWNER_A, deadline_ms=300)
    took = time.monotonic() - t0
    assert took < 1.2, f"bundle waited {took:.2f}s for the slow Creator"
    assert got["profile"][A1]["id"] == int(A1) and not {r for a, r in _late(got) if a == A1}, got
    assert A2 not in got["profile"], got["profile"]
    late = {e["read"] for e in got["errors"] if e["accountId"] == A2}
    assert late == {"profile", "subscriberCounts", "newFans"}, got["errors"]
    assert all(e["status"] == 504 and e["detail"] == {"upstream_status": "bundle_deadline"}
               for e in got["errors"]), got["errors"]


def case_an_of_error_is_the_routes_own_502():
    _use(a1=FakeOF(A1, fail={"counts"}), a2=FakeOF(A2))
    got = _dash(OWNER_A)
    want = _get(OWNER_A, "/api/of/v2/subscriptions/count/all", A1)
    assert want[0] == 502, want
    [e] = [e for e in got["errors"] if e["accountId"] == A1]
    assert e["read"] == "subscriberCounts" and e["status"] == 502 and e["detail"] == want[1]["detail"], (e, want)
    assert got["profile"][A1] is not None and got["subscriberCounts"][A2] is not None


def case_counts_are_one_of_read_across_concurrent_dashboards():
    _use(a1=FakeOF(A1, slow_s=0.2), a2=FakeOF(A2, slow_s=0.2))
    clients = [OWNER_A] + [_one_loop(fx.login_owner("agency_a_owner")) for _ in range(5)]
    out: list[dict] = []
    ts = [threading.Thread(target=lambda c=c: out.append(_dash(c))) for c in clients]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(out) == 6 and all(not o["errors"] for o in out), [o["errors"] for o in out]
    for aid in (A1, A2):
        for name in ("counts", "chart"):
            assert CALLS.count((aid, name)) == 1, (aid, name, CALLS)



def case_identical_reads_in_flight_run_once():
    _use(a1=FakeOF(A1, slow_s=0.2), a2=FakeOF(A2, slow_s=0.2))
    real, ran = server._annotate_chat_rows, []

    async def counted(aid, resp):
        ran.append(aid)
        return await real(aid, resp)

    server._annotate_chat_rows = counted
    try:
        clients = [OWNER_A] + [_one_loop(fx.login_owner("agency_a_owner")) for _ in range(5)]
        out: list[dict] = []
        ts = [threading.Thread(target=lambda c=c: out.append(_inbox(c))) for c in clients]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        server._annotate_chat_rows = real
    assert len(out) == 6 and all(sorted(o["chats"]) == [A1, A2] for o in out), out
    assert all(o["chats"] == out[0]["chats"] for o in out)
    assert sorted(ran) == [A1, A2], ran



def case_a_failed_read_is_never_reused():
    _use(a1=FakeOF(A1, fail={"notif"}), a2=FakeOF(A2))
    first = _inbox(OWNER_A)
    assert A1 not in first["notificationCounts"] and any(e["accountId"] == A1 for e in first["errors"]), first
    FAKES[A1].fail = set()
    again = _inbox(OWNER_A)
    assert again["notificationCounts"].get(A1) == {"all": int(A1) % 7, "tip": 1}, again



def case_a_warm_cache_never_reaches_a_caller_without_that_creator():
    _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
    warm = _dash(_one_loop(fx.login_owner("agency_b_owner")))
    assert warm["subscriberCounts"][B1] is not None, warm
    n = len(CALLS)
    got = _dash(OWNER_A, accounts=B1)
    assert "profile" not in got and got["errors"] == [
        {"accountId": B1, "read": "*", "status": 404, "detail": "not on this screen"}], got
    assert CALLS[n:] == [], CALLS[n:]




def _ids(page: dict) -> list[int]:
    return [r["withUser"]["id"] for r in page["list"]]


def case_a_late_chats_read_answers_the_held_window_and_the_late_read_fills_the_cache():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    warm = _inbox(OWNER_A)
    with patch.dict(os.environ, {"OI_CELL_MAP": "test"}):
        server.relay_cache.invalidate("list_chats", A1, keep_held=True)
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}
    t0 = time.monotonic()
    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)):
        got = _inbox(OWNER_A, deadline_ms=600)
    assert time.monotonic() - t0 < 0.9
    assert not _late(got) and _ids(got["chats"][A1]) == _ids(warm["chats"][A1]), got
    assert {"accountId": A1, "read": "chats"} in got["refreshing"], got["refreshing"]
    time.sleep(1.0)
    follow = _inbox(OWNER_A, accounts=A1)
    assert follow["refreshing"] == [] and _ids(follow["chats"][A1]) == _ids(warm["chats"][A1]), follow
    assert CALLS.count((A1, "chats")) == 2, CALLS


def case_single_box_does_not_answer_with_a_held_page():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _inbox(OWNER_A)
    with patch.dict(os.environ, {"OI_CELL_MAP": "test"}):
        server.relay_cache.invalidate("list_chats", A1, keep_held=True)
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}
    got = _inbox(OWNER_A, deadline_ms=300)
    assert _late(got) == {(A1, "chats")} and A1 not in got["chats"], got
    time.sleep(1.0)


def case_held_lookup_shares_the_inbox_deadline():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}

    async def slow_held(*_args):
        await asyncio.sleep(1.0)

    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)), patch.object(server, "held_chats", slow_held):
        t0 = time.monotonic()
        got = _inbox(OWNER_A, deadline_ms=450)
        elapsed = time.monotonic() - t0
    assert elapsed < 0.62, elapsed
    assert _late(got) == {(A1, "chats")}, got
    time.sleep(1.0)


def case_a_chat_write_discards_the_held_window():
    import read_flip
    from unread_total_decide import WINDOW_KEY
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _inbox(OWNER_A)
    assert server.relay_cache.peek_held("list_chats", A1, WINDOW_KEY) is not None
    read_flip.bust_chat_list_and_badges(A1)
    assert server.relay_cache.peek_held("list_chats", A1, WINDOW_KEY) is None


def case_a_restored_window_answers_refreshing_without_online_dots():
    import relay_cache
    import screens_api
    from unread_total_decide import WINDOW_KEY
    old = {"list": [{"withUser": {"id": 4242, "isOnline": True}, "isOnline": True, "unreadMessagesCount": 0}],
           "hasMore": False, "asked_at": 1, "fetched_at": 2}

    def restored():
        _use(a1=FakeOF(A1), a2=FakeOF(A2))
        FAKES[A1].slow_s, FAKES[A1].slow_on = 0.5, {"chats"}
        relay_cache.put("list_chats", A1, WINDOW_KEY, old, 0.0, unconfirmed=True)

    def offline(page: dict) -> bool:
        return all("isOnline" not in r and "isOnline" not in r["withUser"] for r in page["list"])

    restored()
    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)):
        got = _inbox(OWNER_A)
        assert {"accountId": A1, "read": "chats"} in got["refreshing"], got["refreshing"]
        assert _ids(got["chats"][A1]) == [4242] and offline(got["chats"][A1]), got["chats"][A1]
        time.sleep(1.0)
        screens_api._SHARED.clear()
        screens_api._LAST.clear()
        follow = _inbox(OWNER_A, accounts=A1)
        assert follow["refreshing"] == [] and 4242 not in _ids(follow["chats"][A1]), follow

    restored()
    screens_api._SHARED.clear()
    screens_api._LAST.clear()
    got = _inbox(OWNER_A)
    assert got["refreshing"] == [] and 4242 not in _ids(got["chats"][A1]), "non-Cells bundle never re-asks"

    restored()
    status, body = _get(OWNER_A, "/api/of/v2/chats", A1, limit=25, offset=0, order="recent")
    assert status == 200 and "refreshing" not in body and 4242 not in _ids(body), "direct read never re-asks"


def case_a_late_chats_read_with_nothing_held_stays_late():
    import relay_cache
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _inbox(OWNER_A)
    relay_cache.invalidate("list_chats", A1)
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}
    got = _inbox(OWNER_A, deadline_ms=300)
    assert _late(got) == {(A1, "chats")} and A1 not in got["chats"], got
    time.sleep(1.0)


def case_a_late_unauthorized_chats_read_is_terminal_on_follow_up():
    import screens_api

    class LateUnauthorized(FakeOF):
        def _call(self, name, body):
            if name == "chats":
                super()._call(name, body)
                raise OFAPIError("unauthorized", response=_Resp(401, "{}"))
            return super()._call(name, body)

    _use(a1=LateUnauthorized(A1, slow_s=0.45, slow_on={"chats"}), a2=FakeOF(A2))
    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)):
        got = _inbox(OWNER_A, accounts=A1, deadline_ms=300)
        assert _late(got) == {(A1, "chats")}, got
        time.sleep(0.55)
        response = OWNER_A.get("/admin/screens/inbox", params={"accounts": A1, "cursor": 25})
    answer = next(a for a in response.json()["answers"] if a["read"] == "chats")
    assert answer["status"] in (401, 502) and answer["detail"]["upstream_status"] == 401, answer
    assert CALLS.count((A1, "chats")) == 1, CALLS


def case_cell_inbox_skips_a_creator_with_a_known_dead_session():
    import screens_api
    from datetime import datetime
    from db.models import AccountHealth

    async def set_dead(dead):
        async with get_session() as s:
            row = await s.get(AccountHealth, A1)
            if row is None:
                row = AccountHealth(account_id=A1)
                s.add(row)
            row.session_dead_at = datetime.utcnow() if dead else None

    _use(a1=FakeOF(A1))
    PORTAL.call(set_dead, True)
    try:
        with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)):
            got = _inbox(OWNER_A, accounts=A1)
        assert any(e["read"] == "chats" and e["status"] == 401 for e in got["errors"]), got
        assert CALLS == [], CALLS
    finally:
        PORTAL.call(set_dead, False)


def _age_window(aid: str, age_s: float) -> None:
    import relay_cache
    from unread_total_decide import WINDOW_KEY
    k = ("list_chats", aid, WINDOW_KEY)
    v, _ = relay_cache._cache.get(k) or relay_cache._held[k]
    relay_cache._cache.pop(k, None)
    relay_cache._held[k] = (v, time.monotonic() - age_s + server._LIST_CHATS_TTL)


def case_a_late_chats_read_answers_an_hour_old_window_flagged_refreshing():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    warm = _inbox(OWNER_A)
    _age_window(A1, 3600.0)
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}
    cells = Mock(cells_on=lambda: True)
    with patch.object(screens_api, "cell_mode", cells), patch.object(server.relay_cache, "cell_mode", cells):
        got = _inbox(OWNER_A, deadline_ms=600)
    assert not _late(got) and _ids(got["chats"][A1]) == _ids(warm["chats"][A1]), got
    assert {"accountId": A1, "read": "chats"} in got["refreshing"], got["refreshing"]
    time.sleep(1.0)


def case_a_late_chats_read_past_six_hours_stays_late():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    _inbox(OWNER_A)
    _age_window(A1, server._HELD_WINDOW_MAX_AGE_S + 60.0)
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].slow_on = 1.0, {"chats"}
    cells = Mock(cells_on=lambda: True)
    with patch.object(screens_api, "cell_mode", cells), patch.object(server.relay_cache, "cell_mode", cells):
        got = _inbox(OWNER_A, deadline_ms=600)
    assert _late(got) == {(A1, "chats")} and A1 not in got["chats"], got
    time.sleep(1.0)


def case_a_429_never_answers_the_long_held_window():
    import relay_cache
    from fastapi import HTTPException
    from unread_total_decide import WINDOW_KEY
    _use(a1=FakeOF(A1))
    k = ("list_chats", A1, WINDOW_KEY)

    async def _throttled():
        raise HTTPException(429, {"upstream_status": 429, "upstream_body": "Please allow 5 seconds"})

    async def _ask(bypass: bool):
        return await server._cached_or_held_on_429("list_chats", A1, WINDOW_KEY, ttl_seconds=server._LIST_CHATS_TTL,
                                                   fetcher=_throttled, bypass=bypass,
                                                   stale_while_revalidate=server._LIST_CHATS_SWR)

    with patch.object(relay_cache, "cell_mode", Mock(cells_on=lambda: True)):
        relay_cache._held[k] = ({"list": [{"id": 1}]}, time.monotonic() - 3000.0)
        with contextlib.suppress(HTTPException):
            asyncio.run(_ask(False))
            raise AssertionError("a 429 answered the 1 h-old held window")
        assert relay_cache.peek_held(*k) == {"list": [{"id": 1}]}, "the held path still has it"
    relay_cache._held.clear()
    relay_cache._cache[k] = ({"list": [{"id": 2}]}, time.monotonic() + 100.0)
    assert asyncio.run(_ask(True)) == ({"list": [{"id": 2}]}, True), "a 429 still answers the cached window"
    relay_cache._cache.clear()


def case_a_late_counts_read_leaves_the_chats_on_time():
    _use(a1=FakeOF(A1, slow_s=1.0, slow_on={"notif"}), a2=FakeOF(A2))
    got = _inbox(OWNER_A, deadline_ms=300)
    assert _late(got) == {(A1, "notificationCounts")} and got["chats"][A1]["list"], got
    assert got["refreshing"] == [], got["refreshing"]
    time.sleep(1.0)


def case_a_cell_inbox_never_waits_on_a_slow_count():
    import screens_api
    _use(a1=FakeOF(A1, slow_s=1.0, slow_on={"notif"}), a2=FakeOF(A2))
    t0 = time.monotonic()
    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)):
        got = _inbox(OWNER_A, deadline_ms=2250)
    took = time.monotonic() - t0
    assert took < 0.6, f"cell inbox waited {took:.2f}s on the count"
    assert got["errors"] == [] and got["chats"][A1]["list"] and "notificationCounts" not in got, got
    assert not any(name == "notif" for _, name in CALLS), CALLS


def _active(v: dict, aid: str) -> int:
    return v["subscriberCounts"][aid]["subscribers"]["active"]


def case_the_last_value_answers_at_once_and_the_follow_up_has_the_new_one():
    import relay_cache
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    first = _dash(OWNER_A)
    assert first["refreshing"] == [] and first["errors"] == [], first
    old = _active(first, A1)
    relay_cache._cache.clear()
    screens_api._SHARED.clear()
    FAKES[A1].slow_s, FAKES[A1].more_fans = 1.0, 5
    t0 = time.monotonic()
    got = _dash(OWNER_A)
    took = time.monotonic() - t0
    assert took < 0.5, f"waited {took:.2f}s for OF behind a last value"
    assert _active(got, A1) == old and not got["errors"], got
    assert {(e["accountId"], e["read"]) for e in got["refreshing"]} == {
        (a, r) for a in (A1, A2) for r in ("profile", "subscriberCounts", "newFans")}, got["refreshing"]
    follow = _dash(OWNER_A, accounts=f"{A1},{A2}", deadline_ms=5000)
    assert follow["refreshing"] == [] and _active(follow, A1) == old + 5, follow
    assert CALLS.count((A1, "counts")) == 2, CALLS
    again = _dash(OWNER_A)
    assert _active(again, A1) == old + 5 and again["refreshing"], again


def case_a_last_value_is_only_its_own_principals():
    _use(a1=FakeOF(A1), a2=FakeOF(A2), b1=FakeOF(B1))
    assert _dash(OWNER_A)["refreshing"] == []
    assert _dash(OWNER_A)["refreshing"], "the owner's own second bundle: its last values"
    chatter = _dash(CHATTER_A)
    assert chatter["refreshing"] == [] and list(chatter["profile"]) == [A1, A2], chatter
    other = _dash(_one_loop(fx.login_owner("agency_b_owner")))
    assert other["refreshing"] == [] and list(other["profile"]) == [B1], other


def case_a_last_value_never_outlives_its_gate():
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    warm = _dash(CHATTER_A)
    assert warm["subscriberCounts"][A1] is not None, warm
    _role({"/messages-pro": True})
    try:
        got = _dash(CHATTER_A)
        errs = {(e["accountId"], e["read"]): e["status"] for e in got["errors"]}
        assert errs[A1, "subscriberCounts"] == 403 and A1 not in got.get("subscriberCounts", {}), got
        assert not any(e["read"] == "subscriberCounts" for e in got["refreshing"]), got["refreshing"]
    finally:
        _reset_roles()


def case_last_values_are_bounded_and_age_out():
    import screens_api
    _use(a1=FakeOF(A1), a2=FakeOF(A2))
    real = screens_api.STALE_ENTRIES, screens_api.STALE_MAX_S
    try:
        screens_api.STALE_ENTRIES = 2
        _dash(OWNER_A)
        assert len(screens_api._LAST) == 2, list(screens_api._LAST)
        screens_api.STALE_ENTRIES, screens_api.STALE_MAX_S = real[0], 0.0
        _dash(OWNER_A)
        assert _dash(OWNER_A)["refreshing"] == [], "older than STALE_MAX_S: read before answering"
    finally:
        screens_api.STALE_ENTRIES, screens_api.STALE_MAX_S = real


class UnreadOF(FakeOF):
    def list_chats(self, **kw):
        n, hour = (20, 9) if self.aid == A1 else (3, 11)
        rows = [{"withUser": {"id": int(self.aid) * 100 + i}, "unreadMessagesCount": 1,
                 "lastMessage": {"id": i, "text": "hi", "createdAt": f"2026-12-10T{hour:02d}:{59 - i:02d}:00+00:00"}}
                for i in range(n)]
        off, lim = int(kw.get("offset") or 0), int(kw.get("limit") or 10)
        return self._call("chats", {"list": rows[off:off + lim], "hasMore": off + lim < n})


def _heads(body: dict) -> list[int]:
    return [h["fan_id"] - int(body["list"][0]["withUser"]["id"]) for h in body.get("threadHeads", [])]


def case_inbox_carries_thread_heads_for_the_top_unread():
    from datetime import datetime

    from db.models import Message

    async def seed():
        async with get_session() as s:
            for aid, n in ((A1, 20), (A2, 3)):
                for i in range(n):
                    s.add(Message(account_id=aid, fan_id=int(aid) * 100 + i, message_id=900 + i, direction="in",
                                  body="hey", created_at=datetime(2026, 12, 10, 9, 0)))
    asyncio.run(seed())
    _use(a1=UnreadOF(A1), a2=UnreadOF(A2))
    heads = _heads
    got = _inbox(OWNER_A)
    assert heads(got["chats"][A2]) == [0, 1, 2], got["chats"][A2]
    assert heads(got["chats"][A1]) == list(range(12)), "the bundle ranks unread across Creators"
    route = _get(OWNER_A, "/api/of/v2/chats", A1, limit=25, offset=0, order="recent")[1]
    assert heads(route) == list(range(15)), route.get("threadHeads")
    assert route["threadHeads"][0]["messages"][0]["body"] == "hey"
    assert "threadHeads" not in _get(OWNER_A, "/api/of/v2/chats", A1, limit=10, offset=10, order="recent")[1]
    for view in ({"query": "fixture"}, {"filter": "unread"}, {"list_id": "7"}):
        other = _get(OWNER_A, "/api/of/v2/chats", A1, limit=25, offset=0, order="recent", **view)[1]
        assert other["list"] and "threadHeads" not in other, (view, other.get("threadHeads"))
    assert "threadHeads" not in _inbox(OWNER_A, cursor=25)["chats"].get(A1, {})


def case_messages_basic_gets_no_thread_heads():
    _use(a1=UnreadOF(A1), a2=UnreadOF(A2))
    try:
        _role({"/messages-pro": True})
        assert _heads(_inbox(CHATTER_A)["chats"][A1]), "control: a role with the local transcript gets heads"
        _role({"/of-manager/messages": True})
        assert _get(CHATTER_A, "/admin/messages/" + A1 + "/" + str(int(A1) * 100), A1)[0] == 403
        got = _inbox(CHATTER_A)
        assert got["chats"][A1]["list"] and "threadHeads" not in got["chats"][A1], got["chats"][A1].get("threadHeads")
        route = _get(CHATTER_A, "/api/of/v2/chats", A1, limit=25, offset=0, order="recent")
        assert route[0] == 200 and route[1]["list"] and "threadHeads" not in route[1], route
    finally:
        _reset_roles()


def case_late_thread_heads_are_skipped_not_waited_for():
    import screens_api
    import thread_heads

    budget = 0.5

    async def past_cap(pairs, per_chat=thread_heads.HEAD_MESSAGES):
        await asyncio.sleep(max(0.0, t0 + budget + screens_api.HEADS_GRACE_S + 0.15 - time.monotonic()))
        return {p: [{"body": "hey"}] for p in pairs}
    _use(a1=UnreadOF(A1), a2=UnreadOF(A2))
    with patch.object(thread_heads, "load", past_cap):
        t0 = time.monotonic()
        got = _inbox(OWNER_A, deadline_ms=int(budget * 1000))
        took = time.monotonic() - t0
        t0 = time.monotonic()
        route = _get(OWNER_A, "/api/of/v2/chats", A1, limit=25, offset=0, order="recent", refresh=1)[1]
        route_took = time.monotonic() - t0
    assert took < budget + screens_api.HEADS_GRACE_S + 0.3, took
    assert got["chats"][A1]["list"] and "threadHeads" not in got["chats"][A1], got["chats"][A1].get("threadHeads")
    assert "threadHeads" not in got["chats"][A2]
    assert route_took < 2.0 and route["list"] and "threadHeads" not in route, route_took


def case_chats_done_at_the_deadline_still_carry_thread_heads():
    import thread_heads

    async def quick(pairs, per_chat=thread_heads.HEAD_MESSAGES):
        await asyncio.sleep(0.3)
        return {p: [{"body": "hey"}] for p in pairs}
    _use(a1=UnreadOF(A1, slow_s=0.8, slow_on={"chats"}), a2=UnreadOF(A2, slow_s=0.8, slow_on={"chats"}))
    with patch.object(thread_heads, "load", quick):
        got = _inbox(OWNER_A, deadline_ms=1000)
    assert got["chats"][A1]["list"] and _heads(got["chats"][A1]) == list(range(12)), got["chats"][A1].get("threadHeads")
    assert _heads(got["chats"][A2]) == [0, 1, 2]


def case_cell_heads_past_the_deadline_land_inside_the_grace():
    import screens_api
    import thread_heads

    deadline, done = 1.0, []

    async def past_deadline(pairs, per_chat=thread_heads.HEAD_MESSAGES):
        await asyncio.sleep(0.7)
        done.append(time.monotonic())
        return {p: [{"body": "hey"}] for p in pairs}
    _use(a1=UnreadOF(A1, slow_s=0.45, slow_on={"chats"}), a2=UnreadOF(A2, slow_s=0.45, slow_on={"chats"}))
    with patch.object(screens_api, "cell_mode", Mock(cells_on=lambda: True)), patch.object(thread_heads, "load", past_deadline):
        t0 = time.monotonic()
        got = _inbox(OWNER_A, deadline_ms=int(deadline * 1000))
        took = time.monotonic() - t0
    assert not _late(got), got
    assert _heads(got["chats"][A1]) == list(range(12)), got["chats"][A1].get("threadHeads")
    assert _heads(got["chats"][A2]) == [0, 1, 2]
    assert done and done[0] - t0 > deadline, "heads must finish past the deadline for this case to mean anything"
    assert took < deadline + screens_api.HEADS_GRACE_S + 0.25, took

_harness.run()
