#!/usr/bin/env python3
import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import employees  # noqa: E402
from sqlalchemy import delete  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Message, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()


def _mirror(chatter: str, owner: str) -> int:
    emp = asyncio.run(employees.get_or_create_mirror_employee(
        IDS[chatter], IDS[owner], display_name=f"Fixture {chatter}", color="#bbbbbb"))
    assert emp is not None
    return emp


EMP_A = _mirror("chatter_a", "agency_a_owner")
EMP_B = _mirror("chatter_b", "agency_b_owner")
fx.store_blob(IDS["agency_a_owner"], "roles", {"enforce": False})
for _owner in ("agency_a_owner", "agency_b_owner"):
    fx.store_blob(IDS[_owner], "sales", {"exclude_of_fee": False})

OWNER_A = fx.login_owner("agency_a_owner")
OWNER_B = fx.login_owner("agency_b_owner")
CHATTER_A = fx.login_chatter("chatter_a")
ANON = _harness.make_client()

YESTERDAY = ("2026-10-13T10:00:00.000Z", "2026-10-14T09:59:59.999Z")
TODAY = ("2026-10-14T10:00:00.000Z", "2026-10-15T09:59:59.999Z")
WEEK = ("2026-10-11T10:00:00.000Z", "2026-10-18T09:59:59.999Z")


def _header_query(window: tuple[str, str], net: bool = False) -> str:
    q = {"from": window[0], "to": window[1], "group_by": "kind"}
    if net:
        q["include_net"] = "true"
    return "/admin/stats/revenue?" + urlencode(q)


def _put(client, tab: str, blob: dict) -> None:
    r = client.put(f"/admin/settings/{tab}", json=blob)
    assert r.status_code == 200, f"PUT {tab}: {r.status_code} {r.text}"


def _seed_sales() -> None:
    sales = (
        (IDS["creator_a"], "ppv_message", 700, 560, "2026-10-14T09:59:00"),
        (IDS["creator_a"], "tip", 1250, None, "2026-10-14T10:01:00"),
        (IDS["creator_b"], "subscription", 9000, 7200, "2026-10-13T20:00:00"),
        (IDS["creator_b"], "subscription", 4000, 3200, "2026-10-14T20:00:00"),
    )

    async def _seed():
        async with get_session() as s:
            for aid, kind, cents, net, when in sales:
                s.add(Transaction(account_id=aid, fan_id=1, kind=kind, amount_cents=cents, net_cents=net,
                                  occurred_at=datetime.fromisoformat(when), status="cleared",
                                  currency="USD", source="ledger"))
    asyncio.run(_seed())


def _seed_employee_sales() -> None:
    when = datetime.fromisoformat("2026-10-12T20:00:00")

    async def _seed():
        async with get_session() as s:
            for aid, fan, mid, emp, cents in ((IDS["creator_a"], 2, 9201, EMP_A, 3000),
                                              (IDS["creator_b"], 3, 9202, EMP_B, 2500)):
                s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction="out", body="x",
                              sent_by_employee_id=emp, created_at=when, ingested_at=when))
                s.add(Transaction(account_id=aid, fan_id=fan, kind="ppv_message", amount_cents=cents,
                                  message_id=mid, occurred_at=when, status="cleared", currency="USD",
                                  source="ledger"))
    asyncio.run(_seed())


_put(OWNER_A, "preferences", {"report_tz": "Pacific/Honolulu", "week_start": "sunday"})
_seed_sales()
_seed_employee_sales()


def _rows(client, window: tuple[str, str], net: bool = False) -> list[dict]:
    r = client.get(_header_query(window, net))
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    return r.json()["rows"]


def _row(kind: str, cents: int) -> dict:
    return {"day": None, "kind": kind, "total_cents": cents, "count": 1}


def _net_row(kind: str, cents: int, net: int, missing: int) -> dict:
    return {**_row(kind, cents), "net_cents": net, "net_missing_count": missing, "fee_cents": 0, "vat_cents": 0}


def case_the_query_is_the_one_the_header_sends():
    assert _header_query(TODAY) == (
        "/admin/stats/revenue?from=2026-10-14T10%3A00%3A00.000Z&to=2026-10-15T09%3A59%3A59.999Z&group_by=kind")


def case_the_net_query_is_the_one_the_header_sends():
    assert _header_query(YESTERDAY, net=True) == (
        "/admin/stats/revenue?from=2026-10-13T10%3A00%3A00.000Z&to=2026-10-14T09%3A59%3A59.999Z"
        "&group_by=kind&include_net=true")


def case_agency_a_owner_sees_only_agency_a_net_figures():
    assert _rows(OWNER_A, TODAY, net=True) == [_net_row("tip", 1250, 0, 1)]
    assert _rows(OWNER_A, YESTERDAY, net=True) == [_net_row("ppv_message", 700, 560, 0)]


def case_agency_b_owner_sees_none_of_agency_a_net_figures():
    assert _rows(OWNER_B, TODAY, net=True) == [_net_row("subscription", 4000, 3200, 0)]
    assert _rows(OWNER_B, YESTERDAY, net=True) == [_net_row("subscription", 9000, 7200, 0)]


def case_agency_a_owner_sees_only_agency_a_sales():
    assert _rows(OWNER_A, TODAY) == [_row("tip", 1250)]
    assert _rows(OWNER_A, YESTERDAY) == [_row("ppv_message", 700)]


def case_agency_b_owner_sees_none_of_agency_a():
    assert _rows(OWNER_B, TODAY) == [_row("subscription", 4000)]
    assert _rows(OWNER_B, YESTERDAY) == [_row("subscription", 9000)]


def case_chatter_linked_to_a_sees_only_a_creators():
    assert _rows(CHATTER_A, TODAY) == [_row("tip", 1250)]
    assert _rows(CHATTER_A, YESTERDAY) == [_row("ppv_message", 700)]


def case_signed_out_is_401():
    r = ANON.get(_header_query(TODAY))
    assert r.status_code == 401, f"{r.status_code} {r.text}"


def case_the_west_of_utc_midnight_splits_yesterday_and_today():
    assert [r["kind"] for r in _rows(OWNER_A, YESTERDAY)] == ["ppv_message"]
    assert [r["kind"] for r in _rows(OWNER_A, TODAY)] == ["tip"]
    utc_day = ("2026-10-14T00:00:00.000Z", "2026-10-14T23:59:59.999Z")
    assert sorted(r["kind"] for r in _rows(OWNER_A, utc_day)) == ["ppv_message", "tip"]



def _sales_query(window: tuple[str, str]) -> str:
    return "/admin/stats/per-employee?" + urlencode({"from": window[0], "to": window[1]})


def _sales(client, window: tuple[str, str] = WEEK) -> list[tuple[int | None, str, int]]:
    r = client.get(_sales_query(window))
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    return [(e["employee_id"], e["display_name"], e["revenue_cents"]) for e in r.json()["employees"]]


A_SALES = [(EMP_A, "Fixture chatter_a", 3000), (None, "Unattributed", 1950)]


def case_the_employee_sales_query_is_the_one_the_header_sends():
    assert _sales_query(YESTERDAY) == (
        "/admin/stats/per-employee?from=2026-10-13T10%3A00%3A00.000Z&to=2026-10-14T09%3A59%3A59.999Z")


def case_agency_a_owner_sees_only_agency_a_employees_and_sales():
    assert _sales(OWNER_A) == A_SALES
    assert _sales(OWNER_A, YESTERDAY) == [(None, "Unattributed", 700)]
    assert _sales(OWNER_A, TODAY) == [(None, "Unattributed", 1250)]


def case_agency_b_owner_sees_none_of_agency_a_employees_or_sales():
    assert _sales(OWNER_B) == [(EMP_B, "Fixture chatter_b", 2500)]
    assert _sales(OWNER_B, TODAY) == []


def case_chatter_linked_to_a_sees_only_a_creators_employee_sales():
    assert _sales(CHATTER_A) == A_SALES


def case_employee_sales_signed_out_is_401():
    r = ANON.get(_sales_query(WEEK))
    assert r.status_code == 401, f"{r.status_code} {r.text}"


def _roles(pages: dict[str, bool] | None, scope: str = "self") -> None:
    if pages is None:
        _put(OWNER_A, "roles", {"enforce": False})
        return
    _put(OWNER_A, "roles", {"enforce": True, "assignments": {str(EMP_A): "role-fixture"}, "roles": [
        {"id": "role-fixture", "name": "Fixture role", "description": "", "permissions": pages, "scope": scope}]})


def case_a_dashboard_only_chatter_loads_every_header_read_bounded_by_its_data_scope():
    try:
        _roles({"/": True})
        for path in ("/admin/settings/applied", _header_query(WEEK), _header_query(WEEK, net=True),
                     _sales_query(WEEK)):
            r = CHATTER_A.get(path)
            assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
        assert _sales(CHATTER_A) == [(EMP_A, "Fixture chatter_a", 3000)]
        _roles({"/": True}, scope="all")
        assert _sales(CHATTER_A) == A_SALES
    finally:
        _roles(None)


def case_a_role_granting_neither_the_dashboard_nor_employee_reports_is_refused_employee_sales():
    try:
        _roles({"/": False, "/analytics/employee-reports": False, "/analytics/creator-reports": True})
        r = CHATTER_A.get(_sales_query(WEEK))
        assert r.status_code == 403 and r.json() == {"detail": "Your role does not allow Dashboard"}, r.text
        _roles({"/analytics/employee-reports": True})
        assert CHATTER_A.get(_sales_query(WEEK)).status_code == 200
    finally:
        _roles(None)


def case_daily_employee_sales_preserves_totals_timezone_and_empty_days():
    r = OWNER_A.get(_sales_query(WEEK) + "&include_series=true")
    assert r.status_code == 200, r.text
    data = r.json()
    points = data["series"]
    assert len(points) == 7
    assert points[0]["start"] == "2026-10-11"
    assert points[-1]["start"] == "2026-10-17"
    assert sum(p["revenue_cents"] for p in points) == sum(e["revenue_cents"] for e in data["employees"])
    today = OWNER_A.get(_sales_query(TODAY) + "&include_series=true").json()["series"]
    assert today == [{"start": "2026-10-14", "revenue_cents": 1250, "messages_cents": 0, "tips_cents": 1250}]
    yesterday = OWNER_A.get(_sales_query(YESTERDAY) + "&include_series=true").json()["series"]
    assert yesterday == [{"start": "2026-10-13", "revenue_cents": 700, "messages_cents": 700, "tips_cents": 0}]
    assert points[-1]["revenue_cents"] == 0


def case_daily_employee_sales_obeys_self_scope():
    try:
        _roles({"/": True})
        r = CHATTER_A.get(_sales_query(WEEK) + "&include_series=true")
        assert r.status_code == 200, r.text
        assert sum(p["revenue_cents"] for p in r.json()["series"]) == 3000
    finally:
        _roles(None)


def _series(client, window: tuple[str, str], tz: str) -> dict:
    r = client.get(_sales_query(window) + "&" + urlencode({"include_series": "true", "tz": tz}))
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    return r.json()


@contextmanager
def _unset_report_zone():
    _put(OWNER_A, "preferences", {"week_start": "sunday"})
    try:
        yield
    finally:
        _put(OWNER_A, "preferences", {"report_tz": "Pacific/Honolulu", "week_start": "sunday"})


@contextmanager
def _honolulu_late_sale():
    async def _insert():
        async with get_session() as s:
            sale = Transaction(account_id=IDS["creator_a"], fan_id=9301, kind="tip", amount_cents=330,
                               occurred_at=datetime.fromisoformat("2026-10-15T09:30:00"), status="cleared",
                               currency="USD", source="ledger")
            s.add(sale)
            await s.flush()
            return sale.id

    sale_id = asyncio.run(_insert())
    try:
        yield
    finally:
        async def _remove():
            async with get_session() as s:
                await s.execute(delete(Transaction).where(Transaction.id == sale_id))
        asyncio.run(_remove())


def case_series_uses_honolulu_today_and_places_2330_sale_on_local_date():
    with _unset_report_zone(), _honolulu_late_sale():
        data = _series(OWNER_A, TODAY, "Pacific/Honolulu")
        assert data["series"] == [
            {"start": "2026-10-14", "revenue_cents": 1580, "messages_cents": 0, "tips_cents": 1580}]
        assert sum(e["revenue_cents"] for e in data["employees"]) == 1580


def case_series_uses_honolulu_last_30_local_dates():
    window = ("2026-09-15T10:00:00.000Z", "2026-10-15T09:59:59.999Z")
    with _unset_report_zone(), _honolulu_late_sale():
        data = _series(OWNER_A, window, "Pacific/Honolulu")
        labels = [p["start"] for p in data["series"]]
        assert len(labels) == 30
        assert labels == [f"2026-09-{day:02d}" for day in range(15, 31)] + [
            f"2026-10-{day:02d}" for day in range(1, 15)]
        assert data["series"][-1]["revenue_cents"] == 1580


def case_series_has_30_new_york_days_across_dst_change():
    window = ("2026-10-15T04:00:00.000Z", "2026-11-14T04:59:59.999Z")
    with _unset_report_zone():
        labels = [p["start"] for p in _series(OWNER_A, window, "America/New_York")["series"]]
    assert len(labels) == 30
    assert labels[0] == "2026-10-15" and labels[-1] == "2026-11-13"
    assert labels[17:19] == ["2026-11-01", "2026-11-02"]


def case_series_has_30_kathmandu_local_days():
    window = ("2026-09-14T18:15:00.000Z", "2026-10-14T18:14:59.999Z")
    with _unset_report_zone():
        labels = [p["start"] for p in _series(OWNER_A, window, "Asia/Kathmandu")["series"]]
    assert len(labels) == 30
    assert labels[0] == "2026-09-15" and labels[-1] == "2026-10-14"


def case_series_agency_report_zone_wins_over_query_tz():
    labels = [p["start"] for p in _series(OWNER_A, WEEK, "America/New_York")["series"]]
    assert labels == [f"2026-10-{day:02d}" for day in range(11, 18)]


def case_series_invalid_tz_falls_back_to_utc_without_500():
    utc_day = ("2026-10-14T00:00:00.000Z", "2026-10-14T23:59:59.999Z")
    with _unset_report_zone():
        data = _series(OWNER_A, utc_day, "Mars/Olympus_Mons")
    assert [p["start"] for p in data["series"]] == ["2026-10-14"]


def case_series_revenue_equals_all_employee_rows_including_unattributed():
    data = _series(OWNER_A, WEEK, "America/New_York")
    assert sum(p["revenue_cents"] for p in data["series"]) == sum(
        e["revenue_cents"] for e in data["employees"])
    assert any(e["employee_id"] is None and e["revenue_cents"] > 0 for e in data["employees"])


def case_series_without_from_or_to_is_422():
    r = OWNER_A.get("/admin/stats/per-employee?include_series=true")
    assert r.status_code == 422, r.status_code


_harness.run()
