#!/usr/bin/env python3
import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
import csv  # noqa: E402
import io  # noqa: E402
import logging  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import _clock_fixtures  # noqa: E402
import accounts as account_registry  # noqa: E402
import tx_rollup  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Employee, Fan, Transaction, UserAccount  # noqa: E402
from sales_attribution import CreditedSale  # noqa: E402
from shifts_timesheet import timesheet_rows  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER = IDS["agency_a_owner"]
U, E, B, C = "5600001", "5600002", "5600003", "5600004"
MIXED, MIXED_USD = "5600005", "5600006"
MIX = {"EUR": 700, "BRL": 900}
SUB_EUR = 999
CUR = {U: "USD", E: "EUR", B: "BRL", C: "CLP"}
PPV = {U: 1000, E: 261, B: 1050, C: 1234}
TIP = {U: 500, E: 80, B: 300, C: 100}
FAN = 7_700_001
AT = datetime(2026, 3, 10, 12, 0)
WINDOW = {"from": "2026-03-01", "to": "2026-03-31"}


def _sub(**by: int) -> list[dict]:
    return tx_rollup.subtotals(by)


ALL_PPV = _sub(**{CUR[a]: PPV[a] for a in CUR})
ALL = _sub(**{CUR[a]: PPV[a] + TIP[a] for a in CUR})


def _seed() -> int:
    for aid in [*CUR, MIXED, MIXED_USD]:
        account_registry.save_meta(aid, {"id": aid, "nickname": f"m_{aid}",
                                         "platform": "onlyfans" if aid == U else "privacy"})

    async def go():
        async with get_session() as s:
            for aid in [*CUR, MIXED, MIXED_USD]:
                s.add(Account(id=aid, nickname=f"m_{aid}", color="#aaaaaa"))
            emp = Employee(display_name="Ana", is_active=True, user_id=OWNER)
            s.add(emp)
            await s.flush()
            eid = emp.id
        async with get_session() as s:
            for aid, cur in CUR.items():
                s.add(UserAccount(user_id=OWNER, account_id=aid))
                s.add(Fan(account_id=aid, fan_id=FAN, lifetime_spend_cents=0))
                s.add(Transaction(account_id=aid, fan_id=FAN, kind="ppv_message", amount_cents=PPV[aid],
                                  net_cents=PPV[aid] * 8 // 10, currency=cur, occurred_at=AT, status="cleared",
                                  source="ledger", attributed_employee_id=eid))
                s.add(Transaction(account_id=aid, fan_id=FAN, kind="tip", amount_cents=TIP[aid],
                                  net_cents=TIP[aid] * 8 // 10, currency=cur, occurred_at=AT, status="pending",
                                  source="ledger"))
            s.add(Transaction(account_id=E, fan_id=FAN, kind="subscription", amount_cents=SUB_EUR, currency="EUR",
                              occurred_at=datetime(2026, 1, 10), status="cleared", source="ledger"))
            s.add(UserAccount(user_id=OWNER, account_id=MIXED))
            for kind, (cur, cents) in zip(("ppv_message", "tip"), MIX.items()):
                s.add(Transaction(account_id=MIXED, fan_id=FAN, kind=kind, amount_cents=cents, net_cents=cents,
                                  currency=cur, occurred_at=AT, status="cleared", source="ledger",
                                  attributed_employee_id=eid))
            for cur in ("USD", "EUR"):
                s.add(Transaction(account_id=MIXED_USD, fan_id=FAN, kind="tip", amount_cents=100, currency=cur,
                                  occurred_at=AT, status="cleared", source="ledger"))
        return eid
    return asyncio.run(go())


EID = _seed()
OWNER_CLIENT = fx.login_owner("agency_a_owner")
assert OWNER_CLIENT.put("/admin/settings/sales", json={"exclude_of_fee": False},
                        params={"effective_from": "1970-01-01T00:00:00Z"}).status_code == 200


def _get(path: str, **params) -> dict:
    r = OWNER_CLIENT.get(path, params=params)
    assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
    return r.json()


def case_the_ledger_names_only_non_usd_creators():
    async def go():
        async with get_session() as s:
            return await tx_rollup.ledger(s, None), await tx_rollup.ledger(s, [U, E])
    every, two = asyncio.run(go())
    assert every.codes == {E: "EUR", B: "BRL", C: "CLP", MIXED: None, MIXED_USD: None}, every
    assert two.codes == {E: "EUR"} and (two.of(U), two.of(E)) == ("USD", "EUR"), two


class _Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def case_a_creator_with_two_currencies_is_left_out_of_subtotals_not_mislabelled():
    seen = _Warnings()
    logging.getLogger("of-relay.tx_rollup").addHandler(seen)

    async def go():
        async with get_session() as s:
            return await tx_rollup.ledger(s, [MIXED, MIXED_USD, U])
    try:
        assert asyncio.run(go()).codes == {MIXED: None, MIXED_USD: None}
    finally:
        logging.getLogger("of-relay.tx_rollup").removeHandler(seen)
    assert all(any(a in line for line in seen.lines) for a in (MIXED, MIXED_USD)), seen.lines
    one = _get("/admin/stats/revenue", group_by="kind", account_id=MIXED, **WINDOW)
    assert one["rows"] == [] and one["subtotals"] == _sub(), one
    rows = {r["account_id"]: r for r in _get("/admin/stats/per-model", **WINDOW)["per_model"]}
    assert rows[MIXED]["currency"] is None, rows[MIXED]


def case_window_sums_needs_the_ledger_and_a_currency_passed_in():
    async def go():
        async with get_session() as s:
            await tx_rollup.window_sums(s, (), account_ids=[U], start=None, end=None)
    try:
        asyncio.run(go())
    except TypeError:
        return
    raise AssertionError("window_sums summed without a currency")


def case_merge_adds_subtotals_per_currency_usd_first():
    assert tx_rollup.merge(_sub(EUR=5), _sub(USD=2, EUR=1), []) == [
        {"currency": "USD", "cents": 2}, {"currency": "EUR", "cents": 6}]


def case_agency_revenue_keeps_usd_and_adds_one_subtotal_per_currency():
    for group_by in ("kind", "day", "hour_of_week"):
        body = _get("/admin/stats/revenue", group_by=group_by, **WINDOW)
        assert sum(r["total_cents"] for r in body["rows"]) == PPV[U] + TIP[U], (group_by, body)
        assert body["subtotals"] == ALL, (group_by, body["subtotals"])
    one = _get("/admin/stats/revenue", group_by="kind", account_id=E, **WINDOW)
    assert one["currency"] == "EUR" and sum(r["total_cents"] for r in one["rows"]) == PPV[E] + TIP[E], one
    assert one["subtotals"] == _sub(EUR=PPV[E] + TIP[E]), one


def case_per_employee_revenue_is_usd_with_per_currency_subtotals():
    body = _get("/admin/stats/per-employee", include_series="true", **WINDOW)
    row = next(r for r in body["employees"] if r["employee_id"] == EID)
    assert (row["revenue_cents"], row["revenue_by_kind"]["ppv"]) == (PPV[U], PPV[U]), row
    assert row["subtotals"] == ALL_PPV, row
    assert sum(r["revenue_cents"] for r in body["employees"]) == PPV[U] + TIP[U], body
    assert body["subtotals"] == ALL, body["subtotals"]
    assert sum(p["revenue_cents"] for p in body["series"]) == PPV[U] + TIP[U], body["series"]


def case_chatting_stats_sales_are_usd_with_per_currency_subtotals():
    body = _get("/admin/stats/chatting-stats", **WINDOW)
    row = next(r for r in body["employees"] if r["employee_id"] == EID)
    assert (row["sales_cents"], row["ppv_sales_cents"]) == (PPV[U], PPV[U]), row
    assert row["subtotals"] == ALL_PPV and body["subtotals"] == ALL_PPV, (row, body["subtotals"])
    series = _get("/admin/stats/chatting-stats", bucket="day", **WINDOW)
    assert sum(p["sales_cents"] for p in series["series"]) == PPV[U], series
    assert series["subtotals"] == ALL_PPV, series["subtotals"]


def case_creator_scoped_reads_name_the_creators_currency():
    for aid, cur in CUR.items():
        h = _get(f"/admin/fans/{aid}/{FAN}/ppv-history")
        assert h["currency"] == cur and h["summary"]["messages_cents"] == PPV[aid], h
        assert h["summary"]["total_cents"] == PPV[aid] + TIP[aid] + (SUB_EUR if aid == E else 0), h["summary"]
    rows = {r["account_id"]: r for r in _get("/admin/stats/per-model", **WINDOW)["per_model"]}
    assert {a: rows[a]["currency"] for a in CUR} == CUR, rows


def case_timesheet_earnings_are_usd_with_per_currency_subtotals():
    sales = {1: [CreditedSale(EID, aid, "ppv_message", PPV[aid], AT, currency=cur) for aid, cur in CUR.items()]}
    for by_employee, key in ((True, EID), (False, E)):
        rows = timesheet_rows([], {}, [], [], sales, lo=datetime(2026, 3, 1), hi=datetime(2026, 4, 1),
                              now=datetime(2026, 5, 1), by_employee=by_employee)
        assert rows[key]["subtotals"] == (ALL_PPV if by_employee else _sub(EUR=PPV[E])), rows
        assert rows[key]["recorded_earnings_cents"] == (PPV[U] if by_employee else 0), rows


def case_clock_records_bill_usd_sales_and_subtotal_each_currency():
    lo, hi = AT - timedelta(hours=1), AT + timedelta(hours=1)
    _clock_fixtures.shift(lo, hi, [(EID, aid) for aid in [*CUR, MIXED]])
    ev = _clock_fixtures.agency_wide_event(EID, lo, hi)
    body = _get("/admin/shifts/records", employee_id=str(EID), **{"from": "2026-03-10T00:00:00Z",
                                                                    "to": "2026-03-11T00:00:00Z"})
    (rec,) = [r for r in body["records"] if r["clock_event_id"] == ev]
    assert (rec["sales_cents"], rec["subtotals"]) == (PPV[U], ALL_PPV), rec


def case_cell_shift_sales_carry_each_shares_currency():
    from stats_employees import shift_sales_router
    lo, hi = AT - timedelta(hours=1), AT + timedelta(hours=1)
    ev = _clock_fixtures.agency_wide_event(EID, lo, hi)
    body = {"events": [{"clock_event_id": ev, "employee_id": EID, "account_id": None,
                        "in_utc": lo.isoformat() + "Z", "out_utc": hi.isoformat() + "Z"}]}
    routes = OWNER_CLIENT.app.router.routes
    before = len(routes)
    OWNER_CLIENT.app.include_router(shift_sales_router)
    try:
        r = OWNER_CLIENT.post("/admin/stats/shift-sales", json=body)
    finally:
        del routes[before:]
    assert r.status_code == 200, r.text
    got = {(x["account_id"], x["currency"], x["cents"]) for x in r.json()["shares"] if x["clock_event_id"] == ev}
    assert {(a, CUR[a], PPV[a]) for a in CUR} <= got, got
    assert all(c is None for a, c, _ in got if a == MIXED), got


def case_top_tippers_rank_usd_tips_and_subtotal_each_currency():
    body = _get("/admin/top-tippers", **WINDOW)
    assert [(r["account_id"], r["total_cents"]) for r in body["rows"]] == [(U, TIP[U])], body["rows"]
    tips = {CUR[a]: TIP[a] for a in CUR}
    assert body["subtotals"] == _sub(**tips), body["subtotals"]
    one = _get("/admin/top-tippers", account_id=E, **WINDOW)
    assert [(r["account_id"], r["total_cents"], r["currency"]) for r in one["rows"]] == [(E, TIP[E], "EUR")], one
    r = OWNER_CLIENT.get("/admin/top-tippers", params={**WINDOW, "format": "csv"})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [(x["account_id"], x["total_cents"]) for x in rows] == [(U, str(TIP[U]))], rows
    r = OWNER_CLIENT.get("/admin/top-tippers", params={**WINDOW, "account_id": E, "format": "csv"})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [(x["account_id"], x["total_cents"], x["currency"]) for x in rows] == [(E, str(TIP[E]), "EUR")], rows


def case_sales_needing_attribution_rows_carry_their_currency():
    rows = _get("/admin/ingest/transactions/sales-needing-attribution", **WINDOW)["rows"]
    tips = {r["account_id"]: r["currency"] for r in rows if r["kind"] == "tip" and r["account_id"] in CUR}
    assert tips == CUR, rows


_harness.run()
