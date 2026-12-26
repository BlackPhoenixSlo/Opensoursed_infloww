#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import employees  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Transaction, UserAccount  # noqa: E402

IDS = fx.seed_two_agencies()
OF, FANSLY, FOREIGN = IDS["creator_a"], "8800000000000000001", IDS["creator_b"]
FANVUE = "0a000000-0000-4000-8000-000000000001"
CENTS = {OF: 50_000, FANSLY: 700, FOREIGN: 90_000}
REVENUE = "/admin/stats/revenue"
WINDOW = {"from": "2026-03-01", "to": "2026-03-05", "group_by": "kind"}
FANSLY_REVENUE_PAGES = ("/fansly-manager/creator", "/fansly-manager/earning-statistics")

for _aid, _platform in ((FANSLY, "fansly"), (FANVUE, "fanvue")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _platform, "nickname": "Nova"})


async def _seed() -> int:
    async with get_session() as s:
        s.add_all(Account(id=aid, nickname="Nova") for aid in (FANSLY, FANVUE))
        await s.flush()
        s.add_all(UserAccount(user_id=IDS["agency_a_owner"], account_id=aid) for aid in (FANSLY, FANVUE))
        for aid, cents in CENTS.items():
            s.add(Transaction(account_id=aid, kind="tip", amount_cents=cents, status="cleared", currency="USD",
                              source="ledger", occurred_at=datetime(2026, 3, 3, 12)))
    emp = await employees.get_or_create_mirror_employee(
        IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#bbbbbb")
    assert emp is not None
    return emp


EMP = asyncio.run(_seed())
OWNER = fx.login_owner("agency_a_owner")
CHATTER = fx.login_chatter("chatter_a")


def _grant(perms: dict[str, bool]) -> None:
    role = {"id": "r", "name": "Fixture", "description": "", "scope": "all", "permissions": perms}
    r = OWNER.put("/admin/settings/roles", json={"enforce": True, "roles": [role], "assignments": {str(EMP): "r"}})
    assert r.status_code == 200, r.text


def _tick(*account_ids: str) -> None:
    r = OWNER.put(f"/admin/employees/{EMP}/access", json={"account_ids": list(account_ids)})
    assert r.status_code == 200, r.text


def _read(account_id=None, header: str | None = None, client=CHATTER) -> tuple[int, int | None]:
    params = WINDOW if account_id is None else {**WINDOW, "account_id": account_id}
    r = client.get(REVENUE, params=params, headers={"X-Account-Id": header} if header else {})
    return r.status_code, sum(row["total_cents"] for row in r.json()["rows"]) if r.status_code == 200 else None


REFUSED = (403, None)


def case_a_fansly_page_opens_revenue_only_for_named_fansly_creators():
    _tick(OF, FANSLY)
    for page in FANSLY_REVENUE_PAGES:
        _grant({page: True})
        got = {
            "fansly": _read(FANSLY), "fansly both": _read(FANSLY, FANSLY),
            "none": _read(), "empty": _read(""), "header only": _read(None, FANSLY), "header + empty": _read("", FANSLY),
            "of": _read(OF), "of under a fansly header": _read(OF, FANSLY), "mixed": _read(f"{FANSLY},{OF}"),
            "last is empty": _read([FANSLY, ""]),
            "foreign": _read(FOREIGN),
        }
        assert got == {**dict.fromkeys(got, REFUSED), "fansly": (200, 700), "fansly both": (200, 700)}, (page, got)


def case_a_hidden_earnings_card_stays_hidden_beside_a_fansly_page():
    _tick(OF, FANSLY)
    _grant({"/": True, "/#card-earnings": False, "/fansly-manager/creator": True})
    got = _read(), _read(None, FANSLY), _read(FANSLY)
    assert got == (REFUSED, REFUSED, (200, 700)), got


def case_a_fansly_page_without_a_named_creator_still_reads_when_every_creator_is_fansly():
    _tick(FANSLY)
    _grant({"/fansly-manager/creator": True})
    got = _read(), _read(None, FANSLY)
    assert got == ((200, 700), (200, 700)), got


def case_creator_reports_still_reads_every_assigned_creator():
    _tick(OF, FANSLY)
    _grant({"/analytics/creator-reports": True})
    got = _read(), _read(None, FANSLY), _read(OF)
    assert got == ((200, 50_700), (200, 50_700), (200, 50_000)), got


def case_a_header_naming_one_agencys_creator_does_not_open_the_other_agencys_revenue():
    ab = fx.login_chatter("chatter_ab")
    fx.store_blob(IDS["agency_a_owner"], "roles", {"enforce": False})
    fx.store_blob(IDS["agency_b_owner"], "roles", {"enforce": True, "roles": [], "assignments": {}})
    got = _read(None, OF, ab), _read(None, None, ab), _read(FOREIGN, None, ab), _read(OF, None, ab)
    assert got == (REFUSED, REFUSED, REFUSED, (200, 50_000)), got
    r = ab.get("/admin/stats/sales-records", params=WINDOW, headers={"X-Account-Id": OF})
    assert r.status_code == 200, (r.status_code, r.text[:200])


def case_a_fanvue_page_does_not_open_the_default_creators_onlyfans_earnings():
    _tick(OF, FANVUE)
    _grant({"/fanvue-manager/insights": True})
    account_registry.set_active_account_id(OF)
    for path in ("earnings/chart", "payouts/stats", "insights/spending", "subscriptions/subscribers/chart"):
        r = CHATTER.get(f"/api/of/v2/{path}")
        assert r.status_code == 403 and "Your role does not allow" in r.text, (path, r.status_code, r.text[:200])


_harness.run()
