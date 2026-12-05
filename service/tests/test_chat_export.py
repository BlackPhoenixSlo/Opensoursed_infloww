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
from db.models import Account, Fan, MassRun, Message, ScrapeHistory, Transaction, UserAccount  # noqa: E402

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
    (one,) = _get(f"/admin/stats/chat-export?account_id={C2}&fan_id={big}").json()["rows"]
    assert one == b, one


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


def case_other_agency_and_non_onlyfans_creators_are_refused():
    _get(f"/admin/stats/chat-export?account_id={IDS['creator_b']}", status=403)
    _get(f"/admin/stats/chat-export/thread?account_id={IDS['creator_b']}&fan_id=1", status=403)
    r = _get(f"/admin/stats/chat-export?account_id={CF}", status=501)
    assert r.json()["detail"] == "Chat export: not available for Fansly", r.text
    _get(f"/admin/stats/chat-export/thread?account_id={CF}&fan_id=1", status=501)
    assert OWNER_A.post(f"/admin/stats/chat-export/rescrape?account_id={CF}&fan_id=1").status_code == 501
    assert OWNER_A.post(f"/admin/stats/chat-export/rescrape?account_id={IDS['creator_b']}&fan_id=1").status_code == 403


def case_the_page_grants_its_own_rescrape_and_nothing_under_admin_messages():
    page = "/analytics/chat-export"
    assert page in permissions.route_pages("/admin/stats/chat-export/rescrape", "POST"), "rescrape"
    for path, method in (("/admin/messages/1/2/rescrape-now", "POST"), ("/admin/messages/1/2/mark-read", "POST"),
                         ("/admin/messages/detect-mass", "POST")):
        assert page not in (permissions.route_pages(path, method) or ()), path


_harness.run()
