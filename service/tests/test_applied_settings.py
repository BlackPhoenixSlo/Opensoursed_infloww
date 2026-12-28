#!/usr/bin/env python3
import _harness  # MUST be first: binds a throwaway temp DB (unset env falls back to PROD)

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import employees  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Employee, Transaction, UserSetting  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from automations._fan_notes import DEFAULT_FAN_NOTE, NOTE_LABEL_FACTS  # noqa: E402

APPLIED = "/admin/settings/applied"

IDS = fx.seed_two_agencies()


def _mirror(chatter: str, owner: str) -> int:
    emp = asyncio.run(employees.get_or_create_mirror_employee(
        IDS[chatter], IDS[owner], display_name=chatter, color="#bbbbbb"))
    assert emp is not None
    return emp


def _mirror_count(chatter: str) -> int:
    async def _count():
        async with get_session() as s:
            return (await s.execute(select(func.count()).select_from(Employee)
                                    .where(Employee.chatter_id == IDS[chatter]))).scalar_one()
    return asyncio.run(_count())


EMP = {"chatter_a@a": _mirror("chatter_a", "agency_a_owner")}

OWNER_A = fx.login_owner("agency_a_owner")
OWNER_B = fx.login_owner("agency_b_owner")
MASTER = fx.login_owner("agency_master")
CHATTER_A = fx.login_chatter("chatter_a")
CHATTER_B = fx.login_chatter("chatter_b")
CHATTER_AB = fx.login_chatter("chatter_ab")

PROMPT = "Fixture translator prompt, never shown to a chatter"

ALL_OPT_IN = ["/growth/auto-funnel", "/growth/auto-mass", "/growth/auto-post", "/growth/auto-reply",
              "/growth/auto-story", "/growth/gen-info"]

FLAGS_DEFAULT = {"fansly_manager": True, "fanvue_manager": True, "leak_tracker": False, "loyalfans_manager": True,
                 "privacy_manager": True}
FANSLY_OFF = {**FLAGS_DEFAULT, "fansly_manager": False}
FANVUE_OFF = {**FLAGS_DEFAULT, "fanvue_manager": False}
PRIVACY_OFF = {**FLAGS_DEFAULT, "privacy_manager": False}
LOYALFANS_OFF = {**FLAGS_DEFAULT, "loyalfans_manager": False}
NOTE = {"default_fan_note": DEFAULT_FAN_NOTE, "fan_note_ai_labels": dict(NOTE_LABEL_FACTS)}
NO_LAYOUT = {"creator_cols": None}

DEFAULTS = {
    "preferences": {"tz": None, "report_tz": None, "week_start": "monday", "hide_trial_popup": False},
    "messaging": {**NOTE, "ai_translation": True},
    "permissions": {"enforced": True, "pages": None, "scope": "all", "opt_in": ALL_OPT_IN, "denied_actions": [], "denied_cards": []},
    "flags": FLAGS_DEFAULT,
    "reports": NO_LAYOUT,
}
ROLES_OFF = {**DEFAULTS, "permissions": {**DEFAULTS["permissions"], "enforced": False}}
CHATTER_DEFAULTS = {**ROLES_OFF, "permissions": {**ROLES_OFF["permissions"], "opt_in": [], "denied_actions": [], "denied_cards": []}}
CHATTER_HIDDEN_CARDS = ["/#card-earnings", "/#card-employee-sales", "/#card-per-model"]
CHATTER_DENIED_ACTIONS = [
    "/analytics/employee-reports#export",
    "/analytics/employee-reports#manage-report-data",
    "/analytics/employee-reports#reassign-sales",
]
NO_TRANSLATION = {**NOTE, "ai_translation": False}
MANUAL_ONLY = {**NOTE, "ai_translation": False, "manual_only": True}


def _put(client, tab: str, blob: dict) -> None:
    r = client.put(f"/admin/settings/{tab}", json=blob)
    assert r.status_code == 200, f"PUT {tab}: {r.status_code} {r.text}"


def _applied(client, creator: str | None = None) -> dict:
    headers = {"X-Account-Id": IDS[creator]} if creator else {}
    r = client.get(APPLIED, headers=headers)
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    return r.json()


def _agency_a_roles(**assignments: str) -> dict:
    return {
        "enforce": True,
        "roles": [{"id": "role-closer", "name": "Closer", "description": "Fixture role",
                   "permissions": {"/messages-pro": True, "/analytics/employee-reports": False},
                   "scope": "self"}],
        "assignments": assignments,
    }


_put(OWNER_A, "preferences", {"tz": "Europe/Ljubljana", "report_tz": "America/New_York",
                              "week_start": "sunday", "language": "es", "hide_trial_popup": True})
_put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})
AGENCY_A_ROLES = _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer", "999999": "admin"})
_put(OWNER_A, "roles", AGENCY_A_ROLES)
_put(OWNER_B, "preferences", {"tz": "Asia/Tokyo"})
_put(OWNER_B, "messaging", {"ai_translation": True})
_put(OWNER_B, "roles", {"enforce": False})


def _switch(client, creator: str, on: bool) -> None:
    r = client.patch(f"/admin/accounts/{IDS[creator]}", json={"translate": on})
    assert r.status_code == 200, f"PATCH translate {creator}: {r.status_code} {r.text}"


for _creator in ("creator_a", "creator_b"):
    account_registry.upsert_account(IDS[_creator], nickname=_creator)
_switch(OWNER_A, "creator_a", True)
_switch(OWNER_B, "creator_b", True)

AGENCY_A_PREFS = {"tz": "Europe/Ljubljana", "report_tz": "America/New_York", "week_start": "sunday",
                  "hide_trial_popup": True}
AGENCY_B_PREFS = {"tz": "Asia/Tokyo", "report_tz": None, "week_start": "monday", "hide_trial_popup": False}


def case_owner_reads_its_agency_and_is_never_role_checked():
    assert _applied(OWNER_A) == {
        "preferences": AGENCY_A_PREFS,
        "messaging": {**NOTE, "ai_translation": False},
        "permissions": {"enforced": True, "pages": None, "scope": "all", "opt_in": ALL_OPT_IN, "denied_actions": [], "denied_cards": []},
        "flags": FLAGS_DEFAULT,
        "reports": NO_LAYOUT,
    }


def case_owner_naming_its_own_creator_adds_translation_state():
    assert _applied(OWNER_A, "creator_a") == {**_applied(OWNER_A), "messaging": {**NOTE, "ai_translation": True}}


def case_timed_creator_switch_turns_itself_off_once_its_days_pass():
    meta_path = account_registry.account_dir(IDS["creator_b"]) / "meta.json"
    try:
        r = OWNER_B.patch(f"/admin/accounts/{IDS['creator_b']}", json={"translate": True, "translate_days": 3})
        assert r.status_code == 200, r.text
        until = r.json()["account"]["translate_until"]
        assert until > account_registry._utc_now(), until
        assert _applied(OWNER_B, "creator_b")["messaging"]["ai_translation"] is True
        meta = json.loads(meta_path.read_text())
        meta_path.write_text(json.dumps({**meta, "translate_until": "2000-01-01T00:00:00Z"}))
        assert _applied(OWNER_B, "creator_b")["messaging"]["ai_translation"] is False
        assert OWNER_B.patch(f"/admin/accounts/{IDS['creator_b']}", json={"translate_days": 0}).status_code == 422
        _switch(OWNER_B, "creator_b", True)
        assert "translate_until" not in json.loads(meta_path.read_text())
        assert _applied(OWNER_B, "creator_b")["messaging"]["ai_translation"] is True
    finally:
        _switch(OWNER_B, "creator_b", True)


def case_chatter_reads_its_agency_and_its_own_role():
    want = {
        "preferences": AGENCY_A_PREFS,
        "messaging": {**NOTE, "ai_translation": False},
        "permissions": {"enforced": True, "pages": ["/messages-pro"], "scope": "self", "opt_in": [], "denied_actions": [], "denied_cards": []},
        "flags": FLAGS_DEFAULT,
        "reports": NO_LAYOUT,
    }
    assert _applied(CHATTER_A) == want
    assert _applied(CHATTER_A, "creator_a") == want


def case_chatter_body_carries_no_roles_list_other_assignment_or_prompt():
    r = CHATTER_A.get(APPLIED)
    assert r.status_code == 200, r.text
    text = r.text
    for leak in ("Closer", "role-closer", "999999", "Fixture role", PROMPT, "assignments",
                 "roles", "prompt", "language", "analytics"):
        assert leak not in text, f"{leak!r} leaked into {text}"
    assert set(r.json()) == {"preferences", "messaging", "permissions", "flags", "reports"}


def case_never_saved_agency_reads_the_defaults_enforcement_on_and_roles_off_grants_every_page():
    assert _applied(MASTER) == {**DEFAULTS, "messaging": NO_TRANSLATION}
    assert _applied(CHATTER_B) == {**CHATTER_DEFAULTS, "preferences": AGENCY_B_PREFS, "messaging": NO_TRANSLATION}
    assert _applied(CHATTER_B, "creator_b") == {**CHATTER_DEFAULTS, "preferences": AGENCY_B_PREFS}


def case_master_reads_its_own_agency_even_naming_another_agencys_creator():
    assert _applied(MASTER, "creator_a") == DEFAULTS


def case_two_agency_chatter_with_no_creator_gets_no_zone_strictest_translation_and_any_page():
    assert _mirror_count("chatter_ab") == 0
    assert _applied(CHATTER_AB) == {
        "preferences": {"tz": None, "report_tz": None, "week_start": "monday", "hide_trial_popup": False},
        "messaging": {**NOTE, "ai_translation": False},
        "permissions": {"enforced": True, "pages": None, "scope": "self", "opt_in": [],
                        "denied_actions": CHATTER_DENIED_ACTIONS, "denied_cards": CHATTER_HIDDEN_CARDS},
        "flags": FLAGS_DEFAULT,
        "reports": NO_LAYOUT,
    }
    assert _mirror_count("chatter_ab") == 2


def case_two_agency_chatter_with_no_creator_gets_503_when_a_mirror_cannot_be_resolved():
    async def _db_down(chatter_id, owner_user_id, *, display_name, color):
        return None

    original = employees.get_or_create_mirror_employee
    employees.get_or_create_mirror_employee = _db_down
    try:
        r = CHATTER_AB.get(APPLIED)
    finally:
        employees.get_or_create_mirror_employee = original
    assert r.status_code == 503 and r.json() == {"detail": "mirror employee unavailable"}, \
        f"{r.status_code} {r.text}"


def case_two_agency_chatter_follows_the_creator_in_scope():
    assert _applied(CHATTER_AB, "creator_a") == {
        "preferences": AGENCY_A_PREFS,
        "messaging": {**NOTE, "ai_translation": False},
        "permissions": {"enforced": True, "pages": ["/", "/analytics/employee-reports", "/fansly-manager/messages",
                                                    "/fansly-manager/notifications", "/fanvue-manager/messages",
                                                    "/fanvue-manager/notifications", "/growth/get-to-know-fans",
                                                    "/growth/scripts", "/messages-pro", "/of-manager/messages",
                                                    "/of-manager/notifications", "/privacy-manager/chat",
                                                    "/privacy-manager/creator-hub"],
                        "scope": "self", "opt_in": [],
                        "denied_actions": CHATTER_DENIED_ACTIONS, "denied_cards": CHATTER_HIDDEN_CARDS},
        "flags": FLAGS_DEFAULT,
        "reports": NO_LAYOUT,
    }
    assert _applied(CHATTER_AB, "creator_b") == {**CHATTER_DEFAULTS, "preferences": AGENCY_B_PREFS}


def case_two_agency_chatter_with_both_enforcing_gets_the_union_of_granted_pages():
    EMP["chatter_ab@a"] = _mirror("chatter_ab", "agency_a_owner")
    EMP["chatter_ab@b"] = _mirror("chatter_ab", "agency_b_owner")
    _put(OWNER_A, "roles", _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer",
                                              str(EMP["chatter_ab@a"]): "role-closer"}))
    _put(OWNER_B, "roles", {
        "enforce": True,
        "roles": [{"id": "role-analyst", "name": "Analyst", "description": "",
                   "permissions": {"/analytics/employee-reports": True}, "scope": "all"}],
        "assignments": {str(EMP["chatter_ab@b"]): "role-analyst"},
    })
    _put(OWNER_A, "messaging", {"ai_translation": True, "prompt": PROMPT})
    try:
        assert _applied(CHATTER_AB) == {
            "preferences": {"tz": None, "report_tz": None, "week_start": "monday", "hide_trial_popup": False},
            "messaging": NO_TRANSLATION,
            "permissions": {"enforced": True,
                            "pages": ["/analytics/employee-reports", "/messages-pro"],
                            "scope": "self", "opt_in": [], "denied_actions": [], "denied_cards": []},
            "flags": FLAGS_DEFAULT,
            "reports": NO_LAYOUT,
        }
        assert _applied(CHATTER_AB, "creator_a")["messaging"] == {**NOTE, "ai_translation": True}
        assert _applied(CHATTER_AB, "creator_b")["permissions"] == {
            "enforced": True, "pages": ["/analytics/employee-reports"], "scope": "all", "opt_in": [], "denied_actions": [], "denied_cards": []}
    finally:
        _put(OWNER_A, "roles", _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer",
                                                  "999999": "admin"}))
        _put(OWNER_B, "roles", {"enforce": False})
        _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})


def case_built_in_admin_role_grants_every_page_with_all_data():
    _put(OWNER_A, "roles", _agency_a_roles(**{str(EMP["chatter_a@a"]): "admin"}))
    try:
        assert _applied(CHATTER_A)["permissions"] == {"enforced": True, "pages": None, "scope": "all",
                                                      "opt_in": [], "denied_actions": [], "denied_cards": []}
    finally:
        _put(OWNER_A, "roles", _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer",
                                                  "999999": "admin"}))


def case_enforcement_off_grants_every_page_whatever_the_role():
    roles = _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer"})
    _put(OWNER_A, "roles", {**roles, "enforce": False})
    try:
        assert _applied(CHATTER_A)["permissions"] == {"enforced": False, "pages": None, "scope": "all",
                                                      "opt_in": [], "denied_actions": [], "denied_cards": []}
    finally:
        _put(OWNER_A, "roles", _agency_a_roles(**{str(EMP["chatter_a@a"]): "role-closer",
                                                  "999999": "admin"}))


def case_another_agencys_session_never_sees_this_agencys_values():
    body = _applied(OWNER_B)
    assert body == {**ROLES_OFF, "preferences": AGENCY_B_PREFS, "messaging": NO_TRANSLATION}, body
    assert "Ljubljana" not in json.dumps(body)
    r = CHATTER_B.get(APPLIED, headers={"X-Account-Id": IDS["creator_a"]})
    assert r.status_code == 403, f"{r.status_code} {r.text}"
    assert "Ljubljana" not in r.text


def case_a_stored_invalid_field_reads_as_its_default():
    fx.store_blob(IDS["agency_b_owner"], "preferences",
                  {"tz": "Mars/Olympus_Mons", "report_tz": "Asia/Tokyo", "week_start": "friday",
                   "hide_trial_popup": "yes"})
    fx.store_blob(IDS["agency_b_owner"], "messaging", {"ai_translation": "no"})
    fx.store_blob(IDS["agency_b_owner"], "roles", {"enforce": "yes"})
    try:
        assert _applied(OWNER_B, "creator_b") == {
            "preferences": {"tz": None, "report_tz": "Asia/Tokyo", "week_start": "monday", "hide_trial_popup": False},
            "messaging": {**NOTE, "ai_translation": True},
            "permissions": {"enforced": True, "pages": None, "scope": "all", "opt_in": ALL_OPT_IN, "denied_actions": [], "denied_cards": []},
            "flags": FLAGS_DEFAULT,
            "reports": NO_LAYOUT,
        }
    finally:
        _put(OWNER_B, "preferences", {"tz": "Asia/Tokyo"})
        _put(OWNER_B, "messaging", {"ai_translation": True})
        _put(OWNER_B, "roles", {"enforce": False})


def case_fansly_manager_is_on_unless_the_agency_stored_it_false():
    _put(OWNER_A, "flags", {"fansly_manager": False})
    try:
        assert _applied(OWNER_A)["flags"] == FANSLY_OFF
        assert _applied(CHATTER_A)["flags"] == FANSLY_OFF
        assert _applied(CHATTER_AB, "creator_a")["flags"] == FANSLY_OFF
        assert _applied(OWNER_B)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB, "creator_b")["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == FANSLY_OFF
        _put(OWNER_A, "flags", {"fansly_manager": True})
        assert _applied(CHATTER_AB)["flags"] == FLAGS_DEFAULT
        _put(OWNER_A, "flags", {})
        _put(OWNER_B, "flags", {"fansly_manager": False})
        assert _applied(CHATTER_AB)["flags"] == FANSLY_OFF
        assert _applied(CHATTER_AB, "creator_a")["flags"] == FLAGS_DEFAULT
    finally:
        _put(OWNER_A, "flags", {})
        _put(OWNER_B, "flags", {})


def case_fanvue_manager_is_on_unless_the_agency_stored_it_false_and_merges_as_and():
    _put(OWNER_A, "flags", {"fanvue_manager": False})
    try:
        assert _applied(OWNER_A)["flags"] == FANVUE_OFF
        assert _applied(CHATTER_A)["flags"] == FANVUE_OFF
        assert _applied(CHATTER_AB, "creator_a")["flags"] == FANVUE_OFF
        assert _applied(OWNER_B)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB, "creator_b")["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == FANVUE_OFF
        _put(OWNER_A, "flags", {"fanvue_manager": True})
        assert _applied(CHATTER_AB)["flags"] == FLAGS_DEFAULT
    finally:
        _put(OWNER_A, "flags", {})


def case_privacy_manager_is_on_unless_the_agency_stored_it_false():
    _put(OWNER_A, "flags", {"privacy_manager": False})
    try:
        assert _applied(OWNER_A)["flags"] == PRIVACY_OFF
        assert _applied(CHATTER_A)["flags"] == PRIVACY_OFF
        assert _applied(OWNER_B)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB, "creator_b")["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == PRIVACY_OFF
        _put(OWNER_A, "flags", {"privacy_manager": True})
        assert _applied(OWNER_A)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == FLAGS_DEFAULT
    finally:
        _put(OWNER_A, "flags", {})


def case_loyalfans_manager_is_on_unless_the_agency_stored_it_false():
    _put(OWNER_A, "flags", {"loyalfans_manager": False})
    try:
        assert _applied(OWNER_A)["flags"] == LOYALFANS_OFF
        assert _applied(CHATTER_A)["flags"] == LOYALFANS_OFF
        assert _applied(OWNER_B)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB, "creator_b")["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == LOYALFANS_OFF
        _put(OWNER_A, "flags", {"loyalfans_manager": True})
        assert _applied(OWNER_A)["flags"] == FLAGS_DEFAULT
        assert _applied(CHATTER_AB)["flags"] == FLAGS_DEFAULT
    finally:
        _put(OWNER_A, "flags", {})


def case_a_stored_invalid_flag_reads_as_missing():
    fx.store_blob(IDS["agency_a_owner"], "flags", {"fansly_manager": "yes", "fanvue_manager": "no", "leak_tracker": "no",
                                                   "loyalfans_manager": "no", "privacy_manager": "no"})
    try:
        assert _applied(OWNER_A)["flags"] == FLAGS_DEFAULT
    finally:
        _put(OWNER_A, "flags", {})


def case_owner_saves_the_creator_columns_and_every_session_reads_them():
    cols = ["ppvsSent", "totalEarnings", "totalSubscriptionsEarnings"]
    try:
        _put(OWNER_A, "reports", {"creator_cols": cols})
        assert _applied(OWNER_A)["reports"] == {"creator_cols": cols}
        assert _applied(CHATTER_A)["reports"] == {"creator_cols": cols}
        assert _applied(OWNER_B)["reports"] == NO_LAYOUT
        assert CHATTER_A.put("/admin/settings/reports", json={"creator_cols": []}).status_code == 401
        for bad in ("x", ["a", "a"], [""], [1], [{}], [["x"]]):
            r = OWNER_A.put("/admin/settings/reports", json={"creator_cols": bad})
            assert r.status_code == 400 and "reports.creator_cols" in r.text, r.text
        assert _applied(OWNER_A)["reports"] == {"creator_cols": cols}
    finally:
        _put(OWNER_A, "reports", {})


def case_owner_saves_a_default_fan_note_and_its_chatters_read_it():
    note = "Age:\nJob:"
    _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT, "default_fan_note": note})
    try:
        assert OWNER_A.get("/admin/settings/messaging").json()["config"]["default_fan_note"] == note
        assert _applied(OWNER_A)["messaging"] == {**NOTE, "ai_translation": False, "default_fan_note": note}
        assert _applied(CHATTER_A, "creator_a")["messaging"]["default_fan_note"] == note
        assert _applied(CHATTER_AB, "creator_a")["messaging"]["default_fan_note"] == note
        assert _applied(CHATTER_AB, "creator_b")["messaging"]["default_fan_note"] == DEFAULT_FAN_NOTE
        assert _applied(OWNER_B)["messaging"]["default_fan_note"] == DEFAULT_FAN_NOTE
        assert "job" in _applied(OWNER_B)["messaging"]["fan_note_ai_labels"]
        r = OWNER_A.put("/admin/settings/messaging", json={"default_fan_note": "x" * 2001})
        assert r.status_code == 400, f"{r.status_code} {r.text}"
        for blank in ("", "  \n "):
            _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT, "default_fan_note": note})
            _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT, "default_fan_note": blank})
            assert "default_fan_note" not in OWNER_A.get("/admin/settings/messaging").json()["config"]
            assert _applied(OWNER_A)["messaging"]["default_fan_note"] == DEFAULT_FAN_NOTE
        assert CHATTER_A.put("/admin/settings/messaging", json={"default_fan_note": note}).status_code == 401
    finally:
        _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})


def case_signed_out_is_401():
    r = _harness.make_client().get(APPLIED)
    assert r.status_code == 401, f"{r.status_code} {r.text}"


# /applied is declared before /{tab}: an owner gets the read, never the 404 "unknown settings tab"
def case_applied_is_not_read_as_a_tab_name():
    r = OWNER_A.get(APPLIED)
    assert r.status_code == 200 and "tab" not in r.json(), r.text
    assert CHATTER_A.get("/admin/settings/preferences").status_code == 401


def _seed_report_sales() -> None:
    async def _seed():
        async with get_session() as s:
            for when, cents in (("2026-06-10T02:00:00", 200), ("2026-06-11T03:30:00", 1000),
                                ("2026-06-11T12:00:00", 500), ("2026-06-12T03:30:00", 300)):
                s.add(Transaction(account_id=IDS["creator_a"], kind="tip", amount_cents=cents,
                                  occurred_at=datetime.fromisoformat(when), status="cleared",
                                  currency="USD", source="ledger"))
    asyncio.run(_seed())


_seed_report_sales()

REPORT = "/admin/stats/revenue?from=2026-06-10&to=2026-06-11&group_by=day"
NEW_YORK_DAYS = [{"day": "2026-06-10", "kind": None, "total_cents": 1000, "count": 1},
                 {"day": "2026-06-11", "kind": None, "total_cents": 800, "count": 2}]
UTC_DAYS = [{"day": "2026-06-10", "kind": None, "total_cents": 200, "count": 1},
            {"day": "2026-06-11", "kind": None, "total_cents": 1500, "count": 2}]


def _report(client, account_id: str | None = None) -> list[dict]:
    url = REPORT + (f"&account_id={IDS[account_id]}" if account_id else "")
    r = client.get(url)
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    return r.json()["rows"]


@contextmanager
def _roles_not_enforced():
    _put(OWNER_A, "roles", {**AGENCY_A_ROLES, "enforce": False})
    try:
        yield
    finally:
        _put(OWNER_A, "roles", AGENCY_A_ROLES)


def case_report_days_start_and_end_at_midnight_in_the_report_time_zone():
    assert _report(OWNER_A, "creator_a") == NEW_YORK_DAYS
    assert _report(OWNER_A) == NEW_YORK_DAYS
    with _roles_not_enforced():
        assert _report(CHATTER_A) == NEW_YORK_DAYS


def case_two_agency_chatter_follows_the_report_zone_of_the_creator_in_scope():
    with _roles_not_enforced():
        assert _report(CHATTER_AB, "creator_a") == NEW_YORK_DAYS


def case_two_agency_chatter_with_no_creator_keeps_utc_days():
    with _roles_not_enforced():
        assert _report(CHATTER_AB) == UTC_DAYS


def case_no_report_zone_keeps_utc_days():
    _put(OWNER_A, "preferences", {"tz": "Europe/Ljubljana", "week_start": "sunday"})
    try:
        assert _report(OWNER_A, "creator_a") == UTC_DAYS
    finally:
        _put(OWNER_A, "preferences", {"tz": "Europe/Ljubljana", "report_tz": "America/New_York",
                                      "week_start": "sunday", "language": "es", "hide_trial_popup": True})


def case_a_stored_invalid_report_zone_keeps_utc_days():
    fx.store_blob(IDS["agency_a_owner"], "preferences", {"report_tz": "Mars/Olympus_Mons"})
    try:
        assert _report(OWNER_A, "creator_a") == UTC_DAYS
    finally:
        _put(OWNER_A, "preferences", {"tz": "Europe/Ljubljana", "report_tz": "America/New_York",
                                      "week_start": "sunday", "language": "es", "hide_trial_popup": True})


def case_full_iso_bounds_are_unchanged_by_the_report_zone():
    r = OWNER_A.get("/admin/stats/revenue?from=2026-06-11T00:00:00Z&to=2026-06-11T23:59:59Z"
                    "&group_by=kind")
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [{"day": None, "kind": "tip", "total_cents": 1500, "count": 2}]



TRANSLATE = "/admin/translate"
TURNED_OFF = {"detail": "Turned off by your organization"}
CREATOR_OFF = {"detail": "Translation is off for this Creator"}
_provider_calls: list[str] = []


@contextmanager
def _patched_provider():
    import translate_api

    async def _fake_fetch(client, sem, text: str, target: str, source: str = "auto"):
        _provider_calls.append(text)
        return {"text": f"EN:{text}", "lang": "es"}

    saved = translate_api._fetch_one
    translate_api._fetch_one = _fake_fetch
    _provider_calls.clear()
    try:
        yield
    finally:
        translate_api._fetch_one = saved


def _translate(client, text: str, creator: str | None = None, *, manual: bool = False):
    headers = {"X-Account-Id": IDS[creator]} if creator else {}
    body = {"texts": [text], "target": "en"} | ({"manual": True} if manual else {})
    with _patched_provider():
        return client.post(TRANSLATE, json=body, headers=headers)


def _translated(r, text: str) -> None:
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    assert r.json() == {"results": [{"text": f"EN:{text}", "lang": "es"}]}, r.text


def _refused(r, detail: dict = TURNED_OFF) -> None:
    assert (r.status_code, r.json()) == (403, detail), f"{r.status_code} {r.text}"
    assert _provider_calls == [], _provider_calls


def case_vault_fresh_filter_needs_the_host_env():
    os.environ.pop("VAULT_FRESH_FILTER", None)
    assert "vault" not in _applied(OWNER_B)
    os.environ["VAULT_FRESH_FILTER"] = "1"
    try:
        assert _applied(OWNER_B)["vault"]["fresh_filter"] is True
    finally:
        os.environ.pop("VAULT_FRESH_FILTER", None)


def case_scripts_sequences_only_needs_the_host_env():
    os.environ.pop("SCRIPTS_SEQUENCES_ONLY", None)
    assert "scripts" not in _applied(OWNER_B)
    os.environ["SCRIPTS_SEQUENCES_ONLY"] = "1"
    try:
        assert _applied(OWNER_B)["scripts"] == {"sequences_only": True}
    finally:
        os.environ.pop("SCRIPTS_SEQUENCES_ONLY", None)


def case_spenders_pct_needs_the_host_env():
    os.environ.pop("REPORTS_SPENDERS_PCT", None)
    assert "spenders_pct" not in _applied(OWNER_B)["reports"]
    os.environ["REPORTS_SPENDERS_PCT"] = "1"
    try:
        assert _applied(OWNER_B)["reports"]["spenders_pct"] is True
    finally:
        os.environ.pop("REPORTS_SPENDERS_PCT", None)


def case_ppv_levels_needs_the_host_env():
    os.environ.pop("MANUAL_PPV_LEVELS", None)
    assert "ppv_levels" not in _applied(OWNER_B)["messaging"]
    os.environ["MANUAL_PPV_LEVELS"] = "1"
    try:
        assert _applied(OWNER_B)["messaging"]["ppv_levels"] is True
    finally:
        os.environ.pop("MANUAL_PPV_LEVELS", None)


def case_sales_archive_needs_the_host_env():
    os.environ.pop("LEFT_CREATOR_SALES", None)
    assert "sales_archive" not in _applied(OWNER_B)
    os.environ["LEFT_CREATOR_SALES"] = "1"
    try:
        assert _applied(OWNER_B)["sales_archive"] is True
    finally:
        os.environ.pop("LEFT_CREATOR_SALES", None)


def case_login_devices_needs_the_host_env():
    os.environ.pop("LOGIN_DEVICES", None)
    assert "login_devices" not in _applied(OWNER_B)
    os.environ["LOGIN_DEVICES"] = "1"
    try:
        assert _applied(OWNER_B)["login_devices"] is True
    finally:
        os.environ.pop("LOGIN_DEVICES", None)


def case_translate_on_send_needs_the_host_env():
    os.environ.pop("TRANSLATE_ON_SEND", None)
    assert _applied(OWNER_B, "creator_b")["messaging"] == {**NOTE, "ai_translation": True}
    os.environ["TRANSLATE_ON_SEND"] = "1"
    try:
        assert _applied(OWNER_B, "creator_b")["messaging"] == {**NOTE, "ai_translation": True, "translate_on_send": True}
        assert _applied(OWNER_B)["messaging"] == {**NOTE, "ai_translation": False}
    finally:
        os.environ.pop("TRANSLATE_ON_SEND", None)


def case_translate_refuses_a_chatter_while_its_agency_has_ai_translation_off():
    _refused(_translate(CHATTER_A, "gate hola uno"), CREATOR_OFF)
    _refused(_translate(CHATTER_A, "gate hola dos", "creator_a"))


def case_applied_translation_and_write_gate_agree_for_each_switch():
    for agency_on in (False, True):
        for creator_on in (False, True):
            _put(OWNER_A, "messaging", {"ai_translation": agency_on})
            _switch(OWNER_A, "creator_a", creator_on)
            for client, expected in ((OWNER_A, creator_on), (CHATTER_A, creator_on and agency_on)):
                result = _translate(client, "gate hello", "creator_a")
                assert (result.status_code == 200) == expected, result.text
                assert _applied(client, "creator_a")["messaging"]["ai_translation"] is expected
    _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})
    _switch(OWNER_A, "creator_a", True)


def case_translate_allows_the_chatter_again_once_ai_translation_is_back_on():
    _put(OWNER_A, "messaging", {"ai_translation": True, "prompt": PROMPT})
    try:
        _translated(_translate(CHATTER_A, "gate hola cinco", "creator_a"), "gate hola cinco")
    finally:
        _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})


def case_translate_allows_a_chatter_whose_agency_never_stored_messaging_or_the_key():
    async def _drop_messaging_blob():
        async with get_session() as s:
            row = await s.get(UserSetting, (IDS["agency_b_owner"], "messaging"))
            if row is not None:
                await s.delete(row)
    asyncio.run(_drop_messaging_blob())
    try:
        _translated(_translate(CHATTER_B, "gate hola seis", "creator_b"), "gate hola seis")
        fx.store_blob(IDS["agency_b_owner"], "messaging", {"prompt": PROMPT})
        _translated(_translate(CHATTER_B, "gate hola siete", "creator_b"), "gate hola siete")
    finally:
        _put(OWNER_B, "messaging", {"ai_translation": True})


def case_translate_follows_the_creator_in_scope_for_a_two_agency_chatter():
    with _roles_not_enforced():
        _refused(_translate(CHATTER_AB, "gate hola ocho", "creator_a"))
        _translated(_translate(CHATTER_AB, "gate hola nueve", "creator_b"), "gate hola nueve")
        _refused(_translate(CHATTER_AB, "gate hola diez"), CREATOR_OFF)


def case_creator_switch_off_refuses_owner_and_chatter_and_applied_reads_false():
    _switch(OWNER_B, "creator_b", False)
    try:
        _refused(_translate(OWNER_B, "gate hola once", "creator_b"), CREATOR_OFF)
        _refused(_translate(CHATTER_B, "gate hola doce", "creator_b"), CREATOR_OFF)
        assert _applied(OWNER_B, "creator_b")["messaging"] == MANUAL_ONLY
        assert _applied(CHATTER_B, "creator_b")["messaging"] == MANUAL_ONLY
    finally:
        _switch(OWNER_B, "creator_b", True)
    _translated(_translate(OWNER_B, "gate hola trece", "creator_b"), "gate hola trece")
    assert _applied(OWNER_B, "creator_b")["messaging"] == {**NOTE, "ai_translation": True}


def case_creator_switch_off_still_lets_a_manual_click_translate_unless_the_agency_is_off():
    _put(OWNER_A, "messaging", {"ai_translation": False, "prompt": PROMPT})
    _switch(OWNER_B, "creator_b", False)
    _switch(OWNER_A, "creator_a", False)
    os.environ["TRANSLATE_ON_SEND"] = "1"
    try:
        _translated(_translate(OWNER_B, "gate hola manual uno", "creator_b", manual=True), "gate hola manual uno")
        _translated(_translate(CHATTER_B, "gate hola manual dos", "creator_b", manual=True), "gate hola manual dos")
        assert _applied(CHATTER_B, "creator_b")["messaging"] == MANUAL_ONLY
        _refused(_translate(CHATTER_A, "gate hola manual tres", "creator_a", manual=True))
        assert _applied(CHATTER_A, "creator_a")["messaging"] == NO_TRANSLATION
        _translated(_translate(OWNER_A, "gate hola manual cinco", "creator_a", manual=True), "gate hola manual cinco")
        assert _applied(OWNER_A, "creator_a")["messaging"] == MANUAL_ONLY
        _refused(_translate(OWNER_B, "gate hola manual cuatro", manual=True), CREATOR_OFF)
        with _patched_provider():
            r = OWNER_B.post(TRANSLATE, json={"texts": ["gate uno", "gate dos"], "target": "en", "manual": True},
                             headers={"X-Account-Id": IDS["creator_b"]})
        _refused(r, CREATOR_OFF)
        with _roles_not_enforced():
            _refused(_translate(CHATTER_AB, "gate hola manual seis", "creator_a", manual=True))
            _translated(_translate(CHATTER_AB, "gate hola manual siete", "creator_b", manual=True), "gate hola manual siete")
            _refused(_translate(CHATTER_AB, "gate hola manual ocho", manual=True), CREATOR_OFF)
    finally:
        os.environ.pop("TRANSLATE_ON_SEND", None)
        _switch(OWNER_B, "creator_b", True)
        _switch(OWNER_A, "creator_a", True)


def case_translate_refuses_another_agencys_creator_even_with_its_switch_on():
    r = _translate(OWNER_B, "gate hola catorce", "creator_a")
    assert r.status_code == 403 and _provider_calls == [], f"{r.status_code} {r.text}"
    r = _translate(CHATTER_B, "gate hola quince", "creator_a")
    assert r.status_code == 403 and _provider_calls == [], f"{r.status_code} {r.text}"
    with _patched_provider():
        r = OWNER_B.post(TRANSLATE, json={"texts": ["gate hola dieciseis"]}, headers={"X-Account-Id": "9999999"})
    assert r.status_code == 403 and _provider_calls == [], f"{r.status_code} {r.text}"


def case_chatter_patch_cannot_flip_the_creator_switch():
    r = CHATTER_B.patch(f"/admin/accounts/{IDS['creator_b']}", json={"translate": False})
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    assert account_registry.translate_on(IDS["creator_b"])


def case_chatter_turns_an_off_switch_on_for_three_days_only():
    path = f"/admin/accounts/{IDS['creator_b']}"
    try:
        r = CHATTER_B.patch(path, json={"translate": True})
        assert "translate_until" not in r.json()["account"], r.text
        _switch(OWNER_B, "creator_b", False)
        r = CHATTER_B.patch(path, json={"translate": True, "translate_days": 300})
        assert r.status_code == 200, r.text
        until = r.json()["account"]["translate_until"]
        assert account_registry._utc_now() < until <= (
            datetime.now(timezone.utc) + timedelta(days=3, minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), until
        assert account_registry.translate_on(IDS["creator_b"])
        r = CHATTER_B.patch(path, json={"translate": True, "translate_days": 300})
        assert r.json()["account"]["translate_until"] == until, r.text
    finally:
        _switch(OWNER_B, "creator_b", True)


def case_upsert_without_translate_keeps_the_stored_switch():
    account_registry.upsert_account(IDS["creator_b"], nickname="creator_b")
    assert account_registry.translate_on(IDS["creator_b"])
    r = OWNER_B.patch(f"/admin/accounts/{IDS['creator_b']}", json={"color": "#123456"})
    assert r.status_code == 200, r.text
    assert account_registry.translate_on(IDS["creator_b"])


def case_accounts_list_exposes_the_switch_as_a_bool():
    _switch(OWNER_B, "creator_b", False)
    try:
        assert "translate" not in account_registry.load_meta(IDS["creator_b"])
        r = OWNER_B.get("/admin/accounts")
        assert r.status_code == 200, r.text
        rows = r.json()["accounts"]
        assert {row["id"]: row["translate"] for row in rows} == {IDS["creator_b"]: False}, rows
    finally:
        _switch(OWNER_B, "creator_b", True)


def case_scope_account_query_resolves_single_agency_context():
    r = CHATTER_A.get("/admin/settings/applied", params={"scope_account": IDS["creator_a"]})
    assert r.status_code == 200, r.text
    assert CHATTER_A.get("/admin/settings/applied", params={"scope_account": IDS["creator_b"]}).status_code == 403


_harness.run()
