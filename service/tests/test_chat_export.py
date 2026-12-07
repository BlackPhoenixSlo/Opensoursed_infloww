#!/usr/bin/env python3
import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import permissions  # noqa: E402
from _clock_fixtures import IDS  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountHealth, Fan, MassRun, Message, ScrapeHistory, Transaction, UserAccount  # noqa: E402

OWNER_A = fx.login_owner("agency_a_owner")
T0 = datetime(2026, 3, 1, 12, 0)
_next_id = [1000]


def _creator(aid: str, platform: str | None = None) -> str:
    async def _seed():
        async with get_session() as s:
            s.add(Account(id=aid, nickname=f"ce_{aid[-2:]}", color="#aaaaaa"))
        async with get_session() as s:
            s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=aid))
    (account_registry.ACCOUNTS_DIR / aid).mkdir()
    if platform:
        account_registry.save_meta(aid, {"id": aid, "platform": platform})
    asyncio.run(_seed())
    return aid


def _add(*rows) -> None:
    async def _seed():
        async with get_session() as s:
            s.add_all(rows)
    asyncio.run(_seed())


def _msg(aid: str, fan: int, at: datetime, *, out: bool = True, price: int = 0, body: str = "hi",
         mid: int | None = None, **kw) -> int:
    if mid is None:
        _next_id[0] += 1
        mid = _next_id[0]
    _add(Message(account_id=aid, fan_id=fan, message_id=mid, direction="out" if out else "in", body=body,
                 price_cents=price, created_at=at, **kw))
    return mid


def _sale(aid: str, fan: int, kind: str, cents: int, at: datetime, *, msg: int | None = None,
          status: str = "cleared") -> None:
    _add(Transaction(account_id=aid, fan_id=fan, kind=kind, amount_cents=cents, occurred_at=at, status=status,
                     currency="USD", source="ledger", message_id=msg))


def _ppv(aid: str, fan: int, cents: int, at: datetime, *, status: str = "cleared", **kw) -> int:
    mid = _msg(aid, fan, at, price=cents, body=f"ppv {fan} {at.isoformat()}", **kw)
    _sale(aid, fan, "ppv_message", cents, at + timedelta(minutes=5), msg=mid, status=status)
    return mid


def _get(path: str, status: int = 200):
    r = OWNER_A.get(path)
    assert r.status_code == status, f"{path}: {r.status_code} {r.text}"
    return r


def _rows(aid: str, q: str = "") -> dict[int, dict]:
    body = _get(f"/admin/stats/chat-export?account_id={aid}{q}").json()
    return {r["fan_id"]: r for r in body["rows"]}


C1 = _creator("5700001")
C2 = _creator("5700002")
C3 = _creator("5700003")
CF = _creator("5700009", platform="fansly")


def case_mass_like_sales_drop_out_and_one_to_one_sales_count():
    fan = 1
    _add(Fan(account_id=C1, fan_id=fan, of_display_name="Mike", of_username="mike1"),
         MassRun(id=7001, account_id=C1, audience_filter="{}", recipient_count=50, started_at=T0, status="completed"))
    _ppv(C1, fan, 9000, T0, mass_run_id=7001)
    _ppv(C1, fan, 9100, T0 + timedelta(hours=1), raw_json=json.dumps({"queueId": 123, "isFromQueue": True}))
    _add(MassRun(id=7003, account_id=C1, audience_filter="{}", recipient_count=2, started_at=T0, status="completed",
                 queue_id=456))
    _ppv(C1, fan, 9110, T0 + timedelta(hours=1, minutes=10), raw_json=json.dumps({"queueId": 456, "isFromQueue": False}))
    _msg(C1, 200, T0 + timedelta(hours=1, minutes=30), raw_json=json.dumps({"queueId": 789, "isFromQueue": False}))
    _ppv(C1, fan, 9120, T0 + timedelta(hours=1, minutes=20), raw_json=json.dumps({"queueId": 789, "isFromQueue": False}))
    _ppv(C1, fan, 650, T0 + timedelta(hours=1, minutes=40), raw_json=json.dumps({"queueId": 999, "isFromQueue": False}))
    _ppv(C1, fan, 9200, T0 + timedelta(hours=2), funnel_step=1)
    _ppv(C1, fan, 9300, T0 + timedelta(hours=3), automation_kind="send_welcome")
    _ppv(C1, fan, 9400, T0 + timedelta(hours=4), automation_kind="online_blast")
    burst_at = T0 + timedelta(hours=5)
    for other in range(100, 105):
        _msg(C1, other, burst_at + timedelta(seconds=other - 100), price=999, body="blast")
    burst_mid = _msg(C1, fan, burst_at + timedelta(seconds=30), price=999, body="blast")
    _sale(C1, fan, "ppv_message", 999, burst_at + timedelta(minutes=2), msg=burst_mid)

    _ppv(C1, fan, 2000, T0 + timedelta(days=1))
    _ppv(C1, fan, 1500, T0 + timedelta(days=2), status="pending")
    _ppv(C1, fan, 700, T0 + timedelta(days=3), automation_kind="full_ai_chat")
    _ppv(C1, fan, 9999, T0 + timedelta(days=3, hours=1))
    _sale(C1, fan, "ppv_message", 9999, T0 + timedelta(days=3, hours=2), status="refunded")
    _sale(C1, fan, "tip", 500, T0 + timedelta(days=4))
    _sale(C1, fan, "ppv_message", 800, T0 + timedelta(days=5))
    _sale(C1, fan, "subscription", 1000, T0)
    _sale(C1, fan, "tip_post", 300, T0)
    _msg(C1, fan, T0 - timedelta(days=1), out=False, body="hey")

    row = _rows(C1)[fan]
    assert row["chat_cents"] == 650 + 2000 + 1500 + 700 + 9999 + 500 + 800, row
    assert row["unverified_cents"] == 800, row
    assert row["cut_at"] is None and row["made_cents"] == row["chat_cents"], row
    assert row["ai_sold"] is True, row
    assert (row["name"], row["username"], row["currency"]) == ("Mike", "mike1", "USD"), row
    mass_cents = 9000 + 9100 + 9110 + 9120 + 9200 + 9300 + 9400 + 999
    assert row["lifetime_cents"] == row["chat_cents"] + mass_cents + 1000 + 300, row
    assert row["first_at"] == "2026-02-28T12:00:00.000000Z", row
    assert row["history_complete"] is False, row


def case_bigger_fans_follow_in_range_fans_cut_where_spend_crossed_max():
    small, mid, big = 1, 2, 3
    _ppv(C2, small, 1200, T0)
    _ppv(C2, mid, 30000, T0)
    _ppv(C2, mid, 5000, T0 + timedelta(days=1))
    for i, cents in enumerate((20000, 20000, 20000, 20000)):
        _ppv(C2, big, cents, T0 + timedelta(days=i))
    _msg(C2, big, T0 + timedelta(days=10), out=False, body="after the cut")
    _ppv(C2, 4, 500, T0)

    body = _get(f"/admin/stats/chat-export?account_id={C2}").json()
    assert [r["fan_id"] for r in body["rows"]] == [mid, small, big], body
    assert (body["total"], body["has_more"], body["currency"]) == (3, False, "USD"), body
    rows = {r["fan_id"]: r for r in body["rows"]}
    b = rows[big]
    assert b["chat_cents"] == 80000 and b["made_cents"] == 60000, b
    assert b["cut_at"] == "2026-03-03T12:05:00.000000Z", b
    assert b["msgs"] == 3, b
    assert rows[mid]["msgs"] == 2 and rows[mid]["cut_at"] is None, rows[mid]

    page = _get(f"/admin/stats/chat-export?account_id={C2}&limit=1&offset=1").json()
    assert [r["fan_id"] for r in page["rows"]] == [small] and page["has_more"] is True, page
    narrow = _rows(C2, "&min_cents=2000&max_cents=40000")
    assert set(narrow) == {mid, big} and narrow[mid]["cut_at"] is None, narrow
    _get(f"/admin/stats/chat-export?account_id={C2}&min_cents=500&max_cents=100", status=400)


def case_the_cut_lands_on_the_sale_that_passed_max_not_the_one_that_reached_it():
    fan = 21
    _ppv(C2, fan, 5000, T0 + timedelta(days=20))
    _ppv(C2, fan, 5000, T0 + timedelta(days=21))
    _ppv(C2, fan, 5000, T0 + timedelta(days=22))
    row = _rows(C2, f"&min_cents=1000&max_cents=5000&fan_id={fan}")[fan]
    assert (row["cut_at"], row["made_cents"], row["chat_cents"]) == ("2026-03-22T12:05:00.000000Z", 10000, 15000), row
    exact = _rows(C2, f"&min_cents=1000&max_cents=15000&fan_id={fan}")[fan]
    assert exact["cut_at"] is None and exact["made_cents"] == 15000, exact


def case_thread_pages_oldest_first_stops_at_the_cut_and_skips_placeholders():
    fan = 9
    _add(ScrapeHistory(account_id=C3, fan_id=fan, last_message_id=1, last_scrape_at=T0),
         MassRun(id=7002, account_id=C3, audience_filter="{}", recipient_count=50, started_at=T0, status="completed"))
    _msg(C3, fan, T0, out=False, body="<p>hi <b>there</b></p>", mid=11)
    _msg(C3, fan, T0, body="hello", mid=12)
    ppv = _ppv(C3, fan, 2500, T0 + timedelta(minutes=1), is_paid=True, media_count=3)
    _msg(C3, fan, T0 + timedelta(minutes=2), out=False, body="$5.00 tip", is_tip=True,
         mid=6_000_000_000_000_001)
    _msg(C3, fan, T0 + timedelta(minutes=3), body="mass copy", mid=5_000_000_000_000_007)
    _msg(C3, fan, T0 + timedelta(minutes=4), body="ai line", automation_kind="full_ai_chat", mid=13)
    _msg(C3, fan, T0 + timedelta(minutes=5), body="blast", mass_run_id=7002, mid=14)
    _msg(C3, fan, T0 + timedelta(days=2), out=False, body="later", mid=15)

    base = f"/admin/stats/chat-export/thread?account_id={C3}&fan_id={fan}"
    one = _get(base + "&limit=3").json()
    assert [m["id"] for m in one["messages"]] == [11, 12, ppv], one
    assert one["messages"][0] == {"id": 11, "dir": "in", "body": "hi there", "at": "2026-03-01T12:00:00.000000Z",
                                  "price_cents": 0, "bought": False, "tip": False, "unsent": False, "mass": False,
                                  "ai": None, "n_media": 0}, one
    p = one["messages"][2]
    assert (p["price_cents"], p["bought"], p["n_media"]) == (2500, True, 3), p
    assert one["history_complete"] is True and one["currency"] == "USD", one
    two = _get(base + f"&limit=3&after={one['next']}&until=2026-03-01T12:10:00Z").json()
    assert [m["id"] for m in two["messages"]] == [6_000_000_000_000_001, 13, 14], two
    assert [(m["tip"], m["ai"], m["mass"]) for m in two["messages"]] == [
        (True, None, False), (False, "full_ai_chat", False), (False, None, True)], two
    three = _get(base + f"&limit=3&after={two['next']}&until=2026-03-01T12:10:00Z").json()
    assert three == {"messages": [], "next": None, "history_complete": True, "currency": "USD"}, three
    rest = _get(base + f"&after={two['next']}").json()
    assert [m["id"] for m in rest["messages"]] == [15] and rest["next"] is None, rest
    _get(base + "&after=nonsense", status=400)


C4 = _creator("5700004")
C5 = _creator("5700005")


class _R:
    def __init__(self, status: int, text: str = ""):
        self.status_code, self.text, self.headers = status, text, {}


class _FakeOF:
    user_id = "999"

    def __init__(self, fan: int, n: int = 0, *, fail: Exception | None = None, ok_pages: int | None = None):
        self.fan, self.fail, self.ok_pages = fan, fail, ok_pages
        self.ids = list(range(n, 0, -1))
        self.calls = 0

    def get_messages(self, chat_id, *, limit=10, order="desc", before_id=None, offset=None, peek=False, **kw):
        assert peek or before_id is not None, "first page must peek"
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        if self.ok_pages is not None and self.calls > self.ok_pages:
            from of_client import OFAPIError
            raise OFAPIError("429", response=_R(429))
        pool = [i for i in self.ids if before_id is None or i < int(before_id)]
        rows = [{"id": i, "text": f"m{i}", "createdAt": (T0 + timedelta(minutes=i)).isoformat() + "Z",
                 "fromUser": {"id": self.fan}} for i in pool[:13]]
        return {"list": rows, "hasMore": len(pool) > 13}


def _with_client(fake, coro_fn):
    import automation_executor as ax
    from automations import scrape_chats as sc
    real = (ax._make_client, sc._PAGE_SLEEP_S)
    ax._make_client, sc._PAGE_SLEEP_S = (lambda _aid: fake), 0
    try:
        return asyncio.run(coro_fn())
    finally:
        ax._make_client, sc._PAGE_SLEEP_S = real


def _of_err(status: int, msg: str):
    from of_client import OFAPIError
    body = '{"error":{"code":0,"message":"%s"}}' % msg
    return OFAPIError(f"{status} for https://onlyfans.com/api2/v2/chats/1/messages?id=9223372036854775807\n{body}",
                      response=_R(status, body))


def case_a_deleted_account_is_marked_gone_and_leaves_the_list():
    import messages as msg_routes
    no_row, with_row, forbidden, other_404 = 31, 32, 33, 34
    _add(Fan(account_id=C4, fan_id=with_row, of_display_name="Gone"))
    for fan in (no_row, with_row, forbidden, other_404):
        _ppv(C4, fan, 2000, T0)
    for fan in (no_row, with_row, 999):
        r = _with_client(_FakeOF(fan, fail=_of_err(404, "User not found")),
                         lambda: msg_routes._pull_whole_history(C4, fan))
        assert r.gone and not r.complete and not r.rate_limited, r
    for fan, err in ((forbidden, _of_err(403, "Unable to add user to user list")),
                     (other_404, _of_err(404, "Not found"))):
        try:
            _with_client(_FakeOF(fan, fail=err), lambda: msg_routes._pull_whole_history(C4, fan))
        except Exception as e:
            assert e is err, e
        else:
            raise AssertionError(f"{fan}: expected the OF error to raise")

    async def _gone():
        async with get_session() as s:
            return {r.fan_id: r.of_gone_at is not None for r in (await s.execute(
                Fan.__table__.select().where(Fan.account_id == C4))).all()}
    gone = asyncio.run(_gone())
    assert gone == {no_row: True, with_row: True}, gone
    assert set(_rows(C4)) == {forbidden, other_404}
    url = f"/admin/stats/chat-export/pull?account_id={C4}"
    status = _get(f"{url}&fan_id={no_row}&fan_id=999").json()
    assert status == {"statuses": [{"fan_id": no_row, "pull": None, "pull_result": "gone"}]}, status
    assert OWNER_A.post(url, json={"fan_ids": [no_row, 999]}).status_code == 404


def case_rate_limited_pull_stops_without_walking_again():
    import stats_chat_export as sce
    fan, fresh = 41, 42
    fake = _FakeOF(fan, 300, ok_pages=2)
    assert _with_client(fake, lambda: sce._pull_chat(C5, fan)) == "rate_limited"
    assert fake.calls == 3, fake.calls
    first = _FakeOF(fresh, 300, ok_pages=0)
    assert _with_client(first, lambda: sce._pull_chat(C5, fresh)) == "rate_limited"
    assert first.calls == 1, first.calls


def _scripted(script: dict[int, list], log: list):
    from messages import PullResult
    active = [0]

    async def fake(aid, fan, **kw):
        active[0] += 1
        assert active[0] == 1, "two chats pulled at once"
        log.append((fan, kw))
        await asyncio.sleep(0)
        active[0] -= 1
        step = script[fan].pop(0)
        if isinstance(step, Exception):
            raise step
        return PullResult(*step)
    return fake


def _drained(fan_ids: list[int], script: dict[int, list], log: list, aid: str = C5):
    import messages as msg_routes
    import stats_chat_export as sce
    _add(*(Fan(account_id=aid, fan_id=fid) for fid in dict.fromkeys(fan_ids)))
    real = (msg_routes._pull_whole_history, sce._one_creator)

    async def _ok(_aid):
        return "USD"

    async def go():
        sce._pulls.pop(aid, None)
        out = await sce.chat_export_pull(sce.PullBody(fan_ids=fan_ids), account_id=aid)
        p = sce._pulls[aid]
        seen = (sce._pull_state(aid, fan_ids[0]), sce._pull_state(aid, fan_ids[-1]))
        await p.task
        return out, p, seen
    msg_routes._pull_whole_history, sce._one_creator = _scripted(script, log), _ok
    try:
        return asyncio.run(go())
    finally:
        msg_routes._pull_whole_history, sce._one_creator = real


def case_pull_queue_runs_one_chat_at_a_time_and_stops_on_two_idle_runs():
    import stats_chat_export as sce
    a, b, c, d = 51, 52, 53, 54
    log: list = []
    script = {a: [(5, 5, False), (0, 0, False), (3, 3, False), (0, 9, False), (0, 9, False), (9, 9, True)],
              b: [(0, 0, True)], c: [RuntimeError("boom")], d: [(0, 0, False, False, True)]}
    out, p, seen = _drained([a, b, a, c, d], script, log)
    assert out["queued"] == 4, out
    assert seen == (("queued", None), ("queued", None)), seen
    assert [f for f, _ in log] == [a] * 5 + [b, c, d], log
    assert all(kw == {"budget_s": sce.PULL_RUN_BUDGET_S, "max_chunks": sce.PULL_RUN_MAX_CHUNKS} for _, kw in log)
    assert p.last == {a: "stalled", b: "empty", c: "error", d: "gone"}, p.last
    assert p.task is None and p.running is None and not p.queue
    assert sce._pull_state(C5, a) == (None, "stalled")


def case_a_rate_limit_drops_the_rest_of_the_queue():
    a, b, c = 61, 62, 63
    log: list = []
    _, p, _ = _drained([a, b, c], {a: [(4, 4, False, True)], b: [], c: []}, log)
    assert [f for f, _ in log] == [a], log
    assert p.last == {a: "rate_limited", b: "rate_limited", c: "rate_limited"}, p.last


def case_the_list_reports_a_queued_and_a_running_pull():
    import stats_chat_export as sce
    running, queued = 71, 72
    for fan in (running, queued):
        _ppv(C5, fan, 2000, T0)
    sce._pulls[C5] = sce._Pulls(queue=[queued], running=running)
    try:
        rows = _rows(C5)
        assert (rows[running]["pull"], rows[queued]["pull"]) == ("running", "queued"), rows
    finally:
        sce._pulls.pop(C5, None)
    assert OWNER_A.post(f"/admin/stats/chat-export/pull?account_id={C5}", json={"fan_ids": []}).status_code == 422


def case_pull_status_survives_spend_filter_and_lists_only_known_fans():
    import stats_chat_export as sce
    sce._pulls[C5] = sce._Pulls(running=71)
    try:
        listing = _get(f"/admin/stats/chat-export?account_id={C5}&min_cents=4000").json()
        assert not listing["rows"] and "gone" not in listing
        assert _get(f"/admin/stats/chat-export/pull?account_id={C5}&fan_id=71&fan_id=999").json() == {
            "statuses": [{"fan_id": 71, "pull": "running", "pull_result": None}],
        }
    finally:
        sce._pulls.pop(C5, None)


def case_pull_status_survives_a_dead_creator_session():
    import stats_chat_export as sce

    aid = _creator("5700008")
    fan = 71
    _add(Fan(account_id=aid, fan_id=fan), AccountHealth(account_id=aid, session_dead_at=T0))
    sce._pulls[aid] = sce._Pulls(last={fan: "session_expired"})
    try:
        url = f"/admin/stats/chat-export/pull?account_id={aid}"
        assert _get(f"{url}&fan_id={fan}").json() == {
            "statuses": [{"fan_id": fan, "pull": None, "pull_result": "session_expired"}],
        }
        assert OWNER_A.post(url, json={"fan_ids": [str(fan)]}).status_code == 404
    finally:
        sce._pulls.pop(aid, None)


def case_queue_capacity_and_fan_scope_are_checked_before_enqueue():
    import stats_chat_export as sce
    _msg(C4, 701, T0)
    _msg(C5, 702, T0)
    existing = list(range(1, sce.MAX_PULL_FANS))
    sce._pulls[C5] = sce._Pulls(queue=existing.copy(), running=999, task=object())
    try:
        url = f"/admin/stats/chat-export/pull?account_id={C5}"
        assert OWNER_A.post(url, json={"fan_ids": ["701"]}).status_code == 404
        assert OWNER_A.post(url, json={"fan_ids": ["701", "702"]}).status_code == 409
        assert sce._pulls[C5].queue == existing
    finally:
        sce._pulls.pop(C5, None)


def case_expired_fan_budget_does_not_start_an_upstream_read():
    from unittest.mock import patch

    import stats_chat_export as sce

    fake = _FakeOF(703, 300)
    with patch.object(sce, "PULL_FAN_BUDGET_S", 0):
        assert _with_client(fake, lambda: sce._pull_chat(C5, 703)) == "stalled"
    assert fake.calls == 0


def case_fan_deadline_keeps_the_queue_behind_the_active_wire_read():
    from threading import Event
    from unittest.mock import patch

    import stats_chat_export as sce

    started, release = Event(), Event()
    reads = []

    class SlowOF(_FakeOF):
        def get_messages(self, chat_id, **kwargs):
            reads.append(int(chat_id))
            if len(reads) == 1:
                started.set()
                assert release.wait(5)
            return super().get_messages(chat_id, **kwargs)

    async def drain():
        p = sce._Pulls(queue=[704, 705])
        task = asyncio.create_task(sce._drain(C5, p))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            await asyncio.sleep(0.35)
            assert p.running == 704 and reads == [704], (p.running, reads)
        finally:
            release.set()
            await task
        assert p.last == {704: "stalled", 705: "empty"}, p.last

    with patch.object(sce, "PULL_FAN_BUDGET_S", 0.25):
        _with_client(SlowOF(704), drain)


def case_a_401_stops_the_creators_queue_at_the_first_fan():
    import stats_chat_export as sce
    a, b = 710, 711
    fake = _FakeOF(a, fail=_of_err(401, "Session expired"))
    p = sce._Pulls(queue=[a, b])
    _with_client(fake, lambda: sce._drain(C5, p))
    assert fake.calls == 1
    assert p.last == {a: "session_expired", b: "session_expired"}


def case_refresh_reports_an_expired_session():
    from unittest.mock import patch

    import messages

    with patch.dict("os.environ", {"ALLOW_ANONYMOUS_ADMIN": "1"}):
        for error in (_of_err(401, "Session expired"), FileNotFoundError("no captured session")):
            fake = _FakeOF(714, fail=error)
            response = _with_client(fake, lambda: messages.rescrape_chat_now(C5, 714))
            assert response["status"] == "session_expired" and not response["ok"], response
            assert fake.calls == 1


def case_empty_upstream_history_gets_an_empty_result():
    import stats_chat_export as sce
    fan = 712
    _add(Fan(account_id=C5, fan_id=fan))
    _sale(C5, fan, "tip", 2000, T0)
    p = sce._Pulls(queue=[fan])
    _with_client(_FakeOF(fan), lambda: sce._drain(C5, p))
    assert p.last == {fan: "empty"}
    assert _get(f"/admin/stats/chat-export/thread?account_id={C5}&fan_id={fan}").json()["messages"] == []


def case_media_only_and_attributed_replies_dont_form_a_mass_burst():
    aid = _creator("5700007")
    for group, body, attrs in (
        (0, " \t", {"media_count": 1}),
        (10, "script", {"saved_reply_id": 7}),
        (20, "AI reply", {"automation_kind": "full_ai_chat"}),
        (30, "<p>blast</p>", {}),
        (40, "<p><br></p>", {"media_count": 1}),
        (50, "<p></p>", {"media_count": 1}),
        (60, "<P> &nbsp;<BR /> <br/>\n</P>", {"media_count": 1}),
    ):
        for fan in range(group + 1, group + 6):
            mid = _msg(aid, fan, T0, price=2000, body=body, **attrs)
            _sale(aid, fan, "ppv_message", 2000, T0, msg=mid)
    assert set(_rows(aid)) == {
        *range(1, 6), *range(11, 16), *range(21, 26), *range(41, 46), *range(51, 56), *range(61, 66),
    }


def case_chat_refresh_and_export_share_one_upstream_read():
    import messages
    import stats_chat_export as sce
    fan = 713
    fake = _FakeOF(fan, 1)

    async def both():
        from unittest.mock import patch

        with patch.dict("os.environ", {"ALLOW_ANONYMOUS_ADMIN": "1"}):
            return await asyncio.gather(messages.rescrape_chat_now(C5, fan), sce._pull_chat(C5, fan))

    refresh, exported = _with_client(fake, both)
    assert refresh["status"] == exported == "complete"
    assert fake.calls == 1


def case_other_agency_and_non_onlyfans_creators_are_refused():
    _get(f"/admin/stats/chat-export?account_id={IDS['creator_b']}", status=403)
    _get(f"/admin/stats/chat-export/thread?account_id={IDS['creator_b']}&fan_id=1", status=403)
    r = _get(f"/admin/stats/chat-export?account_id={CF}", status=501)
    assert r.json()["detail"] == "Chat export: not available for Fansly", r.text
    _get(f"/admin/stats/chat-export/thread?account_id={CF}&fan_id=1", status=501)
    _get(f"/admin/stats/chat-export/pull?account_id={CF}&fan_id=1", status=501)
    _get(f"/admin/stats/chat-export/pull?account_id={IDS['creator_b']}&fan_id=1", status=403)
    pull = {"fan_ids": [1]}
    assert OWNER_A.post(f"/admin/stats/chat-export/pull?account_id={CF}", json=pull).status_code == 501
    assert OWNER_A.post(f"/admin/stats/chat-export/pull?account_id={IDS['creator_b']}", json=pull).status_code == 403


def case_the_page_grants_its_own_pull_and_nothing_under_admin_messages():
    page = "/analytics/chat-export"
    assert page in permissions.route_pages("/admin/stats/chat-export/pull", "POST"), "pull"
    assert page in permissions.route_pages("/admin/stats/chat-export/pull", "GET")
    for path, method in (("/admin/messages/1/2/rescrape-now", "POST"), ("/admin/messages/1/2/mark-read", "POST"),
                         ("/admin/messages/detect-mass", "POST")):
        assert page not in (permissions.route_pages(path, method) or ()), path


_harness.run()
