#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import chatters  # noqa: E402
import employees  # noqa: E402
import permissions  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Employee, EmployeeGroup  # noqa: E402

IDS = fx.seed_two_agencies()


async def _seed_employees():
    e_a = await employees.get_or_create_mirror_employee(
        IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#aaaaaa")
    e_ab = await employees.get_or_create_mirror_employee(
        IDS["chatter_ab"], IDS["agency_a_owner"], display_name="chatter_ab", color="#bbbbbb")
    async with get_session() as s:
        top = EmployeeGroup(agency_user_id=IDS["agency_a_owner"], name="Top", parent_id=None, created_at=datetime.utcnow())
        s.add(top)
        await s.flush()
        sub = EmployeeGroup(agency_user_id=IDS["agency_a_owner"], name="Sub", parent_id=top.id, created_at=datetime.utcnow())
        s.add(sub)
        await s.flush()
        (await s.get(Employee, e_a)).group_id = top.id
        (await s.get(Employee, e_ab)).group_id = sub.id
    return e_a, e_ab


EMP_A, EMP_AB = asyncio.run(_seed_employees())
OWNER_A = fx.login_owner("agency_a_owner")


def _ctx():
    return employees.AgencyContext(agency_user_id=IDS["agency_a_owner"], is_owner=False, is_master=False, employee_id=EMP_A)


def _put_role(role: dict) -> None:
    r = OWNER_A.put("/admin/settings/roles", json={"enforce": True, "roles": [role], "assignments": {str(EMP_A): role["id"]}})
    assert r.status_code == 200, r.text


def _scoped_for(path: str) -> set[int] | None:
    async def _run():
        identity = chatters.ChatterIdentity(
            id_=IDS["chatter_a"], username="chatter_a", display_name=None, color=None,
            owner_user_ids=frozenset({IDS["agency_a_owner"]}), account_ids=frozenset({IDS["creator_a"]}),
        )
        token = chatters._request_chatter.set(identity)
        try:
            return await permissions.scoped_employee_ids(path)
        finally:
            chatters._request_chatter.reset(token)
    return asyncio.run(_run())


def case_schema_validates_per_page_scopes():
    bad_type = OWNER_A.put("/admin/settings/roles", json={
        "roles": [{"id": "r1", "name": "R1", "description": "", "permissions": {"/": True}, "scope": "self", "scopes": "all"}],
    })
    assert bad_type.status_code == 400 and "roles.roles.0.scopes:" in bad_type.json()["detail"], bad_type.text
    bad_val = OWNER_A.put("/admin/settings/roles", json={
        "roles": [{"id": "r1", "name": "R1", "description": "", "permissions": {"/": True}, "scope": "self", "scopes": {"/": "everyone"}}],
    })
    assert bad_val.status_code == 400 and "roles.roles.0.scopes:" in bad_val.json()["detail"], bad_val.text
    good = OWNER_A.put("/admin/settings/roles", json={
        "roles": [{"id": "r1", "name": "R1", "description": "", "permissions": {"/": True}, "scope": "self",
                   "scopes": {"/": "team", "/analytics/employee-reports": "subordinates"}}],
    })
    assert good.status_code == 200, good.text
    assert good.json()["config"]["roles"][0]["scopes"] == {"/": "team", "/analytics/employee-reports": "subordinates"}


def case_missing_or_unknown_page_scope_never_widens():
    ctx = _ctx()
    blob_no_scopes = {"enforce": True, "assignments": {str(EMP_A): "r1"}, "roles": [
        {"id": "r1", "name": "R1", "permissions": {"/analytics/employee-reports": True}, "scope": "team"},
    ]}
    assert permissions._stored_scope(ctx, blob_no_scopes, "/analytics/employee-reports") == "team"
    assert permissions._stored_scope(ctx, blob_no_scopes, "/analytics/sales-records") == "team"
    assert permissions.data_scope(ctx, blob_no_scopes, "/analytics/employee-reports") == "self"

    blob_corrupt = {"enforce": True, "assignments": {str(EMP_A): "r1"}, "roles": [
        {"id": "r1", "name": "R1", "permissions": {"/analytics/employee-reports": True}, "scope": "all",
         "scopes": {"/analytics/employee-reports": "bogus", "/": None}},
    ]}
    assert permissions._stored_scope(ctx, blob_corrupt, "/analytics/employee-reports") == "self"
    assert permissions._stored_scope(ctx, blob_corrupt, "/") == "self"
    assert permissions.data_scope(ctx, blob_corrupt, "/analytics/employee-reports") == "self"
    assert permissions.data_scope(ctx, blob_corrupt) == "self"


def case_per_page_scope_narrows_and_never_widens_across_pages():
    _put_role({
        "id": "r-narrow", "name": "Narrow", "description": "", "scope": "all",
        "permissions": {"/": True, "/analytics/employee-reports": True, "/analytics/sales-records": True},
        "scopes": {"/": "all", "/analytics/employee-reports": "self"},
    })
    assert _scoped_for("/admin/stats/per-employee") == {EMP_A}
    assert _scoped_for("/admin/stats/sales-records") is None

    ctx = _ctx()
    blob = OWNER_A.get("/admin/settings/roles").json()["config"]
    assert permissions.data_scope(ctx, blob, "/analytics/employee-reports") == "self"
    assert permissions.data_scope(ctx, blob, "/analytics/sales-records") == "all"
    assert permissions.data_scope(ctx, blob) == "self"


def case_per_page_scope_team_and_subordinates_and_dashboard_only():
    _put_role({
        "id": "r-team", "name": "Team", "description": "", "scope": "self",
        "permissions": {"/analytics/employee-reports": True, "/analytics/sales-records": True},
        "scopes": {"/analytics/employee-reports": "team"},
    })
    got_team = _scoped_for("/admin/stats/per-employee")
    assert {EMP_A, EMP_AB} <= (got_team or set()), got_team
    assert _scoped_for("/admin/stats/sales-records") == {EMP_A}

    _put_role({
        "id": "r-sub", "name": "Sub", "description": "", "scope": "self",
        "permissions": {"/analytics/employee-reports": True},
        "scopes": {"/analytics/employee-reports": "subordinates"},
    })
    got_sub = _scoped_for("/admin/stats/per-employee")
    assert got_sub == {EMP_A, EMP_AB}, got_sub

    _put_role({
        "id": "r-dash", "name": "Dash", "description": "", "scope": "self",
        "permissions": {"/": True},
        "scopes": {"/": "team"},
    })
    got_dash = _scoped_for("/admin/stats/per-employee")
    assert {EMP_A, EMP_AB} <= (got_dash or set()), got_dash


def case_multi_page_route_uses_narrowest_scope_and_never_widens():
    _put_role({
        "id": "r-multi", "name": "Multi", "description": "", "scope": "all",
        "permissions": {"/analytics/sales-records": True, "/employees/shifts": True},
        "scopes": {"/analytics/sales-records": "all", "/employees/shifts": "self"},
    })
    assert _scoped_for("/admin/ingest/transactions/attribute") == {EMP_A}


_harness.run()
