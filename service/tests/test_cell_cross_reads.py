from __future__ import annotations

import _harness

from _cell_cross_reads import *  # noqa: E402,F403
from _cell_cross_reads import _CELL_ENV, _EMP, _env, _cell, _get, _llm_key_status, _own_and_other  # noqa: E402


def case_roster_counts_own_creators_only() -> None:
    _own_and_other("GET /admin/accounts/roster-counts")


def case_full_ai_rules_answer_on_data_cells() -> None:
    _own_and_other("GET /admin/full-ai/rules")
    with _env():
        whole = _get("/admin/full-ai/rules")
    with _cell("s02"):
        assert _get("/admin/full-ai/rules") == whole


def case_proxies_list_own_creators_only() -> None:
    _own_and_other("GET /admin/proxies")


def case_rev_live_answers_on_data_cells() -> None:
    _own_and_other("GET /admin/rev/live")


def case_dashboard_screen_own_creators_only() -> None:
    _own_and_other("GET /admin/screens/dashboard")


def case_attribution_coverage_recent_own_creators_only() -> None:
    _own_and_other("GET /admin/stats/attribution-coverage/recent")


def case_chatting_stats_own_creators_only() -> None:
    _own_and_other("GET /admin/stats/chatting-stats")


def case_per_employee_own_creators_only() -> None:
    _own_and_other("GET /admin/stats/per-employee")


def case_user_accounts_own_creators_only() -> None:
    _own_and_other("GET /admin/users/{user_id}/accounts")


def case_llm_key_status_counts_own_creators_only() -> None:
    with _env():
        assert _llm_key_status() == {MASTER: 1, OWNER: 2}
    with _cell("s02", staged=True):
        assert _llm_key_status() == {MASTER: 0, OWNER: 1}
    with _cell("s03", staged=True):
        assert _llm_key_status() == {MASTER: 1, OWNER: 1}


def case_xlsx_export_answers_for_its_creator_only() -> None:
    client.cookies.clear()
    body = {"sheet": "Report", "rows": [["a", 1]]}
    with _env():
        assert client.post("/admin/stats/xlsx", json=body).status_code == 200
    with _cell("s02"):
        assert client.post("/admin/stats/xlsx", json=body, headers={"x-account-id": A}).status_code == 200
        r = client.post("/admin/stats/xlsx", json=body, headers={"x-account-id": B})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "not_owner", (r.status_code, r.text[:300])


def case_chatting_stats_keeps_raw_fields_only_in_cell_mode() -> None:
    with _env():
        rows = _get(f"/admin/stats/chatting-stats?{WINDOW}")["employees"]
    assert rows and all(set(r) == MAIN_CHATTING_KEYS for r in rows), [sorted(r) for r in rows]
    with _cell("s03"):
        rows = _get(f"/admin/stats/chatting-stats?{WINDOW}")["employees"]
    assert rows and all(set(r) == MAIN_CHATTING_KEYS | RAW_CHATTING_KEYS for r in rows), [sorted(r) for r in rows]
    assert all(r["clocked_minutes"] is None and r["sales_per_clocked_hour_cents"] is None for r in rows), rows
    assert all(r["chat_tip_cents"] >= 0 and r["reply_seconds"] > 0 for r in rows), rows


def case_control_answers_clocked_minutes_equal_to_single_box() -> None:
    from unittest import mock

    import chatters
    import stats_employees
    from db.models import ClockEvent

    async def seed_clock():
        async with get_session() as s:
            other = Employee(display_name="Bo", is_active=True, user_id=MASTER)
            s.add(other)
            await s.flush()
            for agency, emp in ((OWNER, _EMP["ana"]), (MASTER, other.id)):
                s.add(ClockEvent(agency_user_id=agency, employee_id=emp, in_utc=datetime(2026, 11, 2, 9),
                                 out_utc=datetime(2026, 11, 2, 13), close_reason="manual"))
            return other.id

    other = asyncio.run(seed_clock())
    clocked = f"/admin/stats/chatting-stats?{WINDOW}&clocked_only=true"
    with _env():
        (single,) = _get(f"/admin/stats/chatting-stats?{WINDOW}", OWNER)["employees"]
        client.cookies.clear()
        assert client.get(clocked).status_code == 401
    assert single["clocked_minutes"] == 240 and single["sales_per_clocked_hour_cents"] is not None, single
    with _env(**{**_CELL_ENV, "OI_CELL_ROLE": "control", "OI_CELL_ID": "ctl", "OI_ACCOUNTS": ""}):
        assert _get(clocked, OWNER) == {"clocked": {str(_EMP["ana"]): 240}}
        assert _get(clocked) == {"clocked": {str(_EMP["ana"]): 240, str(other): 240}}
        assert _get(f"{clocked}&chatter_only=true", OWNER) == {"clocked": {}}
        with mock.patch.object(stats_employees, "get_request_user", return_value=None), \
                mock.patch.object(chatters, "get_request_chatter", return_value=object()):
            assert _get(clocked) == {"clocked": None}
    with _cell("s02"):
        assert _get(clocked) == {"clocked": None}
    with _env(), mock.patch.object(stats_employees, "get_request_user", return_value=None), \
            mock.patch.object(chatters, "get_request_chatter", return_value=object()):
        (chatter_row,) = _get(f"/admin/stats/chatting-stats?{WINDOW}")["employees"]
    assert chatter_row["clocked_minutes"] is None and chatter_row["sales_per_clocked_hour_cents"] is None, chatter_row


def case_customs_include_unmarked_tips_with_no_marked_orders() -> None:
    async def seed_tip():
        async with get_session() as session:
            session.add(Transaction(
                account_id=A, fan_id=87654, kind="tip", amount_cents=10000, status="cleared",
                occurred_at=datetime.utcnow(), currency="USD", source="ledger",
            ))

    asyncio.run(seed_tip())
    with _env():
        result = _get("/admin/customs")
        assert result["count"] == 0 and result["customs"] == [], result
    with _cell("s02"):
        result = _get("/admin/customs")
        assert result["count"] == 1, result
        row = result["customs"][0]
        assert (row["account_id"], row["fan_id"], row["marked"]) == (A, 87654, False), row


def case_every_merged_row_has_a_case() -> None:
    doc = json.loads((SERVICE / "cell_scope.json").read_text())
    fail = {k for k, r in doc["routes"].items() if r.get("partial") == "fail"}
    siblings = "".join(p.read_text() for p in Path(__file__).parent.glob("test_cell_cross_reads_*.py"))
    missing = {k for k in fail - set(ROUTE_CASES) if f'"{k}"' not in siblings}
    assert fail and not missing, sorted(missing)


_harness.run()
