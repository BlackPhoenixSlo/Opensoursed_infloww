import _harness

_harness.bootstrap()

import asyncio  # noqa: E402

import settings_api  # noqa: E402
from _agency_fixtures import login_chatter, login_owner, seed_two_agencies, store_blob  # noqa: E402

IDS = seed_two_agencies()
OWNER_A = login_owner("agency_a_owner")


def _mirror(chatter: str, owner: str) -> int:
    import employees

    async def go():
        return await employees.get_or_create_mirror_employee(
            IDS[chatter], IDS[owner], display_name=chatter, color="#bbbbbb")
    return asyncio.run(go())


TRAINEE_EID = _mirror("chatter_a", "agency_a_owner")


def _roles(enforce: bool, assignments: dict[int, str]) -> dict:
    return {"enforce": enforce, "roles": [], "assignments": {str(k): v for k, v in assignments.items()}}


CLOSED = (
    "/admin/accounts",
    "/admin/messages/1000001/5",
    "/api/of/v2/users/me",
    "/admin/full-ai/config",
    "/admin/vault?account_id=1000001",
    "/admin/employees",
    "/chatter/me/accounts",
)


def _assert_fenced(client):
    for path in CLOSED:
        r = client.get(path)
        assert r.status_code == 403, (path, r.status_code, r.text[:200])
    me = client.get("/chatter/me")
    assert me.status_code == 200, me.text
    for owner in me.json()["owners"]:
        assert owner["accounts"] == [], owner
    applied = client.get("/admin/settings/applied")
    assert applied.status_code == 200, applied.text
    assert applied.json()["permissions"]["pages"] == [], applied.json()["permissions"]


def case_retired_trainee_fenced_with_enforcement_off():
    store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))
    _assert_fenced(login_chatter("chatter_a"))


def case_retired_trainee_fenced_with_enforcement_on_and_not_backfilled():
    store_blob(IDS["agency_a_owner"], "roles", _roles(True, {TRAINEE_EID: "trainee"}))
    n = asyncio.run(settings_api.give_role_to_unroled(IDS["agency_a_owner"], [TRAINEE_EID]))
    assert n == 0, f"retired trainee must not be backfilled to chatter (got {n})"
    _assert_fenced(login_chatter("chatter_a"))
    r = OWNER_A.get("/admin/settings/roles")
    assert r.status_code == 200, r.text
    assert r.json()["config"]["assignments"][str(TRAINEE_EID)] == "trainee"


def case_multi_agency_retired_trainee_fenced_across_agencies():
    eid_a = _mirror("chatter_ab", "agency_a_owner")
    eid_b = _mirror("chatter_ab", "agency_b_owner")
    b = IDS["creator_b"]
    store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee", eid_a: "trainee"}))
    store_blob(IDS["agency_b_owner"], "roles", _roles(False, {eid_b: "chatter"}))
    ab = login_chatter("chatter_ab")
    try:
        for path, hdrs in (
            ("/admin/full-ai/config", {"x-account-id": b}),
            (f"/admin/messages/{b}/5", {"x-account-id": b}),
            ("/api/of/v2/users/me", {"x-account-id": b}),
        ):
            r = ab.get(path, headers=hdrs)
            assert r.status_code == 403, (path, r.status_code, r.text[:200])
        applied = ab.get("/admin/settings/applied", headers={"x-account-id": b})
        assert applied.status_code == 200, applied.text
        assert applied.json()["permissions"]["pages"] == [], applied.json()["permissions"]
    finally:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))


def case_owner_cannot_newly_assign_trainee_but_can_reassign_to_lift_fence():
    store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))
    existing_session = login_chatter("chatter_a")
    assert existing_session.get("/admin/accounts").status_code == 403

    other_eid = _mirror("chatter_ab", "agency_a_owner")
    bad = OWNER_A.put("/admin/settings/roles", json=_roles(True, {TRAINEE_EID: "trainee", other_eid: "trainee"}))
    assert bad.status_code == 400, (bad.status_code, bad.text)

    keep = OWNER_A.put("/admin/settings/roles", json=_roles(True, {TRAINEE_EID: "trainee", other_eid: "chatter"}))
    assert keep.status_code == 200, (keep.status_code, keep.text)
    assert existing_session.get("/admin/accounts").status_code == 403

    reassigned = OWNER_A.put("/admin/settings/roles", json=_roles(True, {TRAINEE_EID: "chatter", other_eid: "chatter"}))
    assert reassigned.status_code == 200, (reassigned.status_code, reassigned.text)
    assert existing_session.get("/admin/messages/1000001/5").status_code == 200
    me = existing_session.get("/chatter/me")
    assert any(o["accounts"] for o in me.json()["owners"]), me.json()


def case_saved_trainee_definition_partial_put_and_retired_trainer_stay_safe():
    old_ui_roles = [
        {"id": "trainee", "name": "Trainee", "scope": "self", "permissions": {"/training": True}},
        {"id": "trainer", "name": "Trainer", "scope": "all", "permissions": {"/training": True}},
    ]
    trainer_eid = _mirror("chatter_ab", "agency_a_owner")
    store_blob(IDS["agency_a_owner"], "roles", {
        "enforce": False, "roles": old_ui_roles,
        "assignments": {str(TRAINEE_EID): "trainee", str(trainer_eid): "trainer"},
    })
    existing = login_chatter("chatter_a")
    _assert_fenced(existing)

    store_blob(IDS["agency_a_owner"], "roles", {
        "enforce": True, "roles": old_ui_roles,
        "assignments": {str(TRAINEE_EID): "trainee", str(trainer_eid): "trainer"},
    })
    assert asyncio.run(settings_api.give_role_to_unroled(IDS["agency_a_owner"], [TRAINEE_EID, trainer_eid])) == 0
    _assert_fenced(existing)
    trainer_client = login_chatter("chatter_ab")
    assert trainer_client.get("/admin/messages/1000001/5").status_code == 403

    bad_new = OWNER_A.put("/admin/settings/roles", json={
        "enforce": True, "roles": old_ui_roles,
        "assignments": {str(TRAINEE_EID): "trainee", str(trainer_eid): "trainee"},
    })
    assert bad_new.status_code == 400, (bad_new.status_code, bad_new.text)

    omitted = OWNER_A.put("/admin/settings/roles", json={"enforce": True, "roles": old_ui_roles, "assignments": {}})
    assert omitted.status_code == 200, (omitted.status_code, omitted.text)
    assert omitted.json()["config"]["assignments"][str(TRAINEE_EID)] == "trainee"
    assert omitted.json()["config"]["assignments"][str(trainer_eid)] == "trainer"
    assert existing.get("/admin/messages/1000001/5").status_code == 403


_harness.run(
    case_retired_trainee_fenced_with_enforcement_off,
    case_retired_trainee_fenced_with_enforcement_on_and_not_backfilled,
    case_multi_agency_retired_trainee_fenced_across_agencies,
    case_owner_cannot_newly_assign_trainee_but_can_reassign_to_lift_fence,
    case_saved_trainee_definition_partial_put_and_retired_trainer_stay_safe,
)
