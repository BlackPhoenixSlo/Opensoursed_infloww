from __future__ import annotations

import _harness

from _cell_cross_reads import *  # noqa: E402,F403
from _cell_cross_reads import _env, _cell, _get, _llm_key_status, _own_and_other  # noqa: E402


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
