#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="privacy_automation_gates_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import automations.mass_premade  # noqa: E402,F401
import automations.full_ai_live as full_ai_live  # noqa: E402
import automations.priority_mass as pm  # noqa: E402
import automations.send_mass_message  # noqa: E402,F401
import audiences  # noqa: E402
import mass_queue_api  # noqa: E402
import smart_list_rules  # noqa: E402
from automations import autoreply, nudge_online, send_followup  # noqa: E402
import platforms  # noqa: E402
import run_decide  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
import side_effect_gate as gate  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AutomationRule, Fan, Message, PriorityMassRun, Transaction, User, UserAccount  # noqa: E402
from privacy_shim import PrivacyShimClient  # noqa: E402

http = _harness.make_client()

AID, FANSLY_AID, OF_AID = "8846101", "8846102", "8846103"
FAN = 9461
LIST = "900000000000000777"
_WATCHED = ("list_users_in", "get_list", "get_lists", "subscribers", "following", "send_message",
            "send_mass_message", "schedule_mass_message", "block_user", "restrict_user", "follow_user", "create_post",
            "unsend_message", "delete_post")


class _Spy(PrivacyShimClient):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def _request(self, method, path, *_a, **_k):
        self.calls.append(f"{method} {path}")
        raise AssertionError(f"privacy request {method} {path}")


def _watch(name: str):
    def call(self, *a, **k):
        self.calls.append(name)
        return getattr(PrivacyShimClient, name)(self, *a, **k)
    return call


for _name in _WATCHED:
    setattr(_Spy, _name, _watch(_name))


async def _owner() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        s.add_all([boss, *(Account(id=a, nickname=a) for a in (AID, FANSLY_AID, OF_AID))])
        await s.flush()
        s.add_all([UserAccount(user_id=boss.id, account_id=a) for a in (AID, FANSLY_AID, OF_AID)])

asyncio.run(_owner())
account_registry.save_meta(AID, {"id": AID, "nickname": AID, "platform": "privacy"})
account_registry.save_meta(FANSLY_AID, {"id": FANSLY_AID, "nickname": FANSLY_AID, "platform": "fansly"})
assert http.post("/auth/login", json={"username": "boss", "password": "pw"}).status_code == 200


@contextlib.contextmanager
def _unset():
    saved = os.environ.pop(gate.LIVE_CHECK_ENV, None)
    try:
        yield
    finally:
        if saved is not None:
            os.environ[gate.LIVE_CHECK_ENV] = saved


def _row_counts() -> dict[str, int]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def _delta(before: dict[str, int]) -> dict[str, int]:
    after = _row_counts()
    return {t: after[t] - before.get(t, 0) for t in after if after[t] != before.get(t, 0)}


def _call(method: str, path: str, client, **kw):
    with patch.object(server, "_get_client", return_value=client):
        return http.request(method, path, headers={"X-Account-Id": AID}, **kw)


async def _run(kind: str, payload: dict) -> tuple[dict, dict[str, int], list[str]]:
    spy = _Spy()
    real = ax._make_client
    ax._make_client = lambda _aid: spy  # type: ignore[assignment]
    try:
        with _unset():
            before = _row_counts()
            result = await ax.run_once(AID, kind, payload=payload)
            delta = _delta(before)
    finally:
        ax._make_client = real  # type: ignore[assignment]
    return result, delta, spy.calls


_CLEAN_MASS = {"text": "hey all", "user_lists": [LIST], "exclude_replied_hours": 0, "exclude_inbound_hours": 0}
_LACKS_MASS = "platform_lacks:send_mass_message"


async def case_mass_runners_refuse_before_any_list_read_claim_or_run_row():
    for kind, payload in (("send_mass_message", _CLEAN_MASS),
                          ("mass_premade", {"messages": [{"text": "m1", "user_lists": [LIST],
                                                          "exclude_replied_hours": 0, "exclude_inbound_hours": 0}]})):
        result, delta, calls = await _run(kind, payload)
        assert (result["status"], result.get("reason")) == ("skipped", _LACKS_MASS), (kind, result)
        assert (delta, calls) == ({"automation_runs": 1}, []), (kind, delta, calls)


def case_mass_queue_route_refuses_before_any_list_read_or_claim():
    bodies = ({"text": "hey all", "user_lists": [LIST]},
              {"text": "hey all", "user_lists": [LIST], "scheduled_date": "2026-12-01T10:00:00.000Z"},
              {"text": "hey all", "user_lists": [LIST], "save_for_later": True})
    for body, method in zip(bodies, ("send_mass_message", "schedule_mass_message", "schedule_mass_message")):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", "/api/of/v2/messages/queue", spy, json=body)
            delta = _delta(before)
        assert (r.status_code, r.json()["detail"]) == (501, f"platform_lacks:{method}"), (body, r.text)
        assert (delta, spy.calls) == ({}, []), (body, delta, spy.calls)


async def _pm_run(status: str = pm.RESOLVING, lists: tuple[str, ...] = ("fans",)) -> int:
    async with get_session() as s:
        row = PriorityMassRun(account_id=AID, status=status, text="priority hey", media_json="[]",
                              previews_json="[]", price_cents=0, locked_text=False,
                              audience_json=json.dumps({"user_lists": list(lists), "excluded_user_lists": []}),
                              created_at=datetime.utcnow())
        s.add(row)
        await s.flush()
        return int(row.id)


_PM_AUDIENCES = (("fans",), (LIST,))


async def case_priority_mass_runner_refuses_every_leg_before_client_load_or_claim():
    for lists in _PM_AUDIENCES:
        for status in (pm.RESOLVING, pm.RUNNING):
            rid = await _pm_run(status, lists)
            result, delta, calls = await _run(pm.KIND, {"run_id": rid})
            assert (result["status"], result.get("reason")) == ("skipped", "platform_lacks:priority_mass"), result
            assert (delta, calls) == ({"automation_runs": 1}, []), (lists, status, delta, calls)


def case_priority_mass_create_and_resume_answer_501_before_any_row():
    for lists in _PM_AUDIENCES:
        rid = asyncio.run(_pm_run(pm.RUNNING, lists))
        spy = _Spy()
        with _unset(), patch.object(pm, "ensure_leg", side_effect=AssertionError("ensure_leg before refusal")):
            before = _row_counts()
            created = _call("POST", "/admin/priority-mass/runs", spy,
                            json={"account_id": AID, "text": "hey there", "user_lists": list(lists)})
            resumed = _call("POST", f"/admin/priority-mass/runs/{rid}/resume", spy)
            delta = _delta(before)
        for r in (created, resumed):
            assert (r.status_code, r.json()["detail"]) == (501, "priority mass: not on this platform"), (lists, r.text)
        assert (delta, spy.calls) == ({}, []), (lists, delta, spy.calls)


def case_both_one_to_one_schedule_routes_answer_501_with_no_job_row():
    for path, body in ((f"/api/of/v2/chats/{FAN}/messages/scheduled",
                        {"text": "later", "scheduled_date": "2026-12-31T10:00:00+00:00"}),
                       ("/api/of/v2/scheduled-sends", {"fan_id": FAN, "run_at": "2026-12-31T10:00:00Z", "text": "soon"})):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", path, spy, json=body)
            delta = _delta(before)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:send_message"), (path, r.text)
        assert (delta, spy.calls) == ({}, []), (path, delta, spy.calls)


async def case_live_full_ai_queues_no_turn_for_the_blocked_send():
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=FAN, message_id=4401, direction="in", body="hi there",
                      created_at=datetime.utcnow()))
    with _unset():
        before = _row_counts()
        queued = await full_ai_live.enqueue(AID, FAN, 4401, 1)
        delta = _delta(before)
    assert (queued, delta) == (False, {}), (queued, delta)


def case_one_shot_enqueue_and_run_now_answer_501_with_no_job_row():
    async def rule() -> int:
        async with get_session() as s:
            r = AutomationRule(account_id=AID, name="r", kind="autoreply", trigger_json="{}", steps_json="[]",
                               is_enabled=False)
            s.add(r)
            await s.flush()
            return int(r.id)

    rid = asyncio.run(rule())
    asyncio.run(_mirror_employee())
    with _unset():
        before = _row_counts()
        replies = [(kind, http.post("/admin/automation/enqueue", json={"account_id": AID, "kind": kind}))
                   for kind in ("scheduled_send", "auto_posts", "s4s_post", "mass_premade", "auto_follow",
                                "auto_stories")]
        replies.append(("run-now", http.post(f"/admin/automation-rules/{rid}/run-now")))
        delta = _delta(before)
    for kind, r in replies:
        assert r.status_code == 501 and r.json()["detail"]["reason"].startswith("platform_lacks:"), (kind, r.text)
    assert delta == {}, delta


async def case_reply_webhook_enqueues_nothing_for_a_privacy_creator_and_still_does_for_onlyfans():
    async def classify(*_a, **_k):
        return "welcome_chatter_for_info", None

    async def cfg(*_a, **_k):
        return {"enabled": True}

    async def no(*_a, **_k):
        return None

    with _unset(), patch.object(webhook_dispatch, "_load_config", cfg), \
            patch.object(webhook_dispatch, "_classify", classify), \
            patch.object(webhook_dispatch, "_fan_paused_until", no), \
            patch.object(webhook_dispatch, "_scrape_after_blast", no), \
            patch.object(webhook_dispatch, "_schedule_wake", lambda _s: None), \
            patch.object(ax, "wake_supervisor", lambda: None):
        for aid, rows in ((AID, {}), (OF_AID, {"scheduled_jobs": 1})):
            before = _row_counts()
            await webhook_dispatch._dispatch_inbound(aid, FAN, 4501)
            assert _delta(before) == rows, (aid, _delta(before))


async def case_unsend_refuses_explicit_post_deletes_and_the_chat_sweep_with_no_client_call_or_retry_job():
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=FAN, message_id=4601, direction="out", body="old", media_count=0,
                      created_at=datetime.utcnow() - timedelta(hours=2)))
    for payload, reason in (({"targets": [{"post_id": 77, "local_post_id": None}]}, "platform_lacks:delete_post"),
                            ({"policy": {"text_hours": 1}}, "platform_lacks:unsend_message")):
        result, delta, calls = await _run("unsend_messages", payload)
        assert (delta, calls) == ({"automation_runs": 1}, []), (payload, delta, calls)
        assert (result["status"], result["reason"], result.get("post_retry_job_id")) == ("skipped", reason, None), result


async def _mirror_employee() -> None:
    from sqlalchemy import select

    from employees import get_owner_employee_id
    async with get_session() as s:
        boss = (await s.execute(select(User).where(User.username == "boss"))).scalar_one()
    await get_owner_employee_id(boss)


def case_composer_and_block_routes_answer_501_with_no_request_or_row():
    asyncio.run(_mirror_employee())
    for path, body, calls in ((f"/api/of/v2/chats/{FAN}/messages", {"text": "hi"}, ["send_message"]),
                              (f"/api/of/v2/users/{FAN}/block", None, [])):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", path, spy, json=body)
            delta = _delta(before)
        assert r.status_code == 501, (path, r.status_code, r.text)
        assert (delta, spy.calls) == ({}, calls), (path, delta, spy.calls)


def case_send_ops_refuses_every_capability_kind_before_a_claim():
    before = _row_counts()
    with _unset():
        for kind in send_ops.CAPABILITY:
            try:
                send_ops.begin("privacy", AID, f"op-{kind}", kind, str(FAN), "dig", ledger=True)
            except send_ops.SendRefused as e:
                assert (e.status_code, e.detail["error"]) == (501, "capability"), (kind, e.detail)
            else:
                raise AssertionError(f"{kind}: begin claimed")
    assert _delta(before) == {}


def case_burst_refuses_the_blocked_send():
    with _unset():
        assert gate.burst_refusal(AID, FAN) == "platform_lacks:send_message"


async def case_kind_write_method_kinds_skip_before_client_load_or_write():
    for kind, method in run_decide.KIND_WRITE_METHOD.items():
        method = platforms.KIND_NEEDS.get(kind, method)
        result, delta, calls = await _run(kind, {})
        assert (result["status"], result.get("reason")) == ("skipped", f"platform_lacks:{method}"), (kind, result)
        assert (delta, calls) == ({"automation_runs": 1}, []), (kind, delta, calls)


async def case_cadence_materializes_no_job_for_a_due_blocked_rule():
    async with get_session() as s:
        for kind in run_decide.KIND_WRITE_METHOD:
            s.add(AutomationRule(account_id=AID, name=f"cad-{kind}", kind=kind, steps_json="{}",
                                 trigger_json=json.dumps({"every_seconds": 60}), is_enabled=True))
    with _unset():
        before = _row_counts()
        await ax._materialize_due_rules()
        delta = _delta(before)
    assert "scheduled_jobs" not in delta, delta


def case_write_refusal_leaves_onlyfans_and_fansly_alone():
    for method in {*run_decide.KIND_WRITE_METHOD.values(), "unsend_message"} - {"post_story_from_url"}:
        assert gate.write_refusal(OF_AID, method) is None, method
        assert gate.write_refusal(FANSLY_AID, method) is None, method
    assert gate.write_refusal(OF_AID, "post_story_from_url") is None
    assert gate.write_refusal(FANSLY_AID, "post_story_from_url"), gate.write_refusal(FANSLY_AID, "post_story_from_url")
    assert run_decide.write_method("scrape_chats") is None


def case_the_only_live_check_name_privacy_reaches_is_the_priority_mass_lane():
    shim = platforms.PRIVACY.backend.Shim
    names = {n for n in (*dir(shim), *gate.LIVE_CHECK_LANES) if gate.is_live_check_name(platforms.PRIVACY, n)}
    assert names == gate.LIVE_CHECK_LANES, names
    with _unset():
        assert gate.live_check_methods(AID) == frozenset()

SPENDERS = (9701, 9702)


async def _spenders() -> None:
    async with get_session() as s:
        for aid, currencies in ((AID, ("BRL", "EUR")), (OF_AID, ("USD", "USD"))):
            for fid, currency in zip(SPENDERS, currencies):
                s.add(Fan(account_id=aid, fan_id=fid, lifetime_spend_cents=5000))
                s.add(Transaction(account_id=aid, fan_id=fid, kind="tip", amount_cents=5000, currency=currency,
                                  status="cleared", occurred_at=datetime.utcnow() - timedelta(days=1)))

asyncio.run(_spenders())


async def case_audience_spend_thresholds_admit_no_fan_of_a_non_usd_creator():
    for kw in ({"min_spent_cents": 100}, {"min_tips_cents": 100}):
        assert await audiences.threshold_fan_ids(AID, set(SPENDERS), **kw) == set(), kw
        assert await audiences.threshold_fan_ids(OF_AID, set(SPENDERS), **kw) == set(SPENDERS), kw


async def case_mass_queue_dollar_filters_admit_no_fan_of_a_non_usd_creator():
    for kw in ({"min_total_spent": 1}, {"min_tipped": 1}):
        body = mass_queue_api._MassScheduleBody(text="hey", user_ids=list(SPENDERS), **kw)
        with patch.object(mass_queue_api, "_get_client", lambda: None):
            privacy = await mass_queue_api._resolve_audience(AID, body)
            onlyfans = await mass_queue_api._resolve_audience(OF_AID, body)
        assert privacy["included_users"] == [], (kw, privacy)
        assert sorted(onlyfans["included_users"]) == list(SPENDERS), (kw, onlyfans)


async def case_a_sub_cent_dollar_filter_still_admits_no_fan_of_a_non_usd_creator():
    body = mass_queue_api._MassScheduleBody(text="hey", user_ids=list(SPENDERS), min_tipped=0.001)
    with patch.object(mass_queue_api, "_get_client", lambda: None):
        privacy = await mass_queue_api._resolve_audience(AID, body)
        onlyfans = await mass_queue_api._resolve_audience(OF_AID, body)
    assert privacy["included_users"] == [], privacy
    assert sorted(onlyfans["included_users"]) == list(SPENDERS), onlyfans


async def case_nudge_spend_gates_refuse_every_fan_of_a_non_usd_creator():
    now = datetime.utcnow()
    for cfg in ({"min_recent_spend_cents": 100}, {"max_recent_spend_cents": 10**9},
                {"max_lifetime_spend_cents": 10**9}, {"min_lifetime_spend_cents": 1}):
        async with get_session() as s:
            for aid, want in ((AID, "platform_lacks:tip_ledger"), (OF_AID, None)):
                fan = await s.get(Fan, (aid, SPENDERS[0]))
                got = await nudge_online._spend_gate_reason(s, aid, SPENDERS[0], fan, cfg, now)
                assert got == want, (cfg, aid, got)


def case_spending_power_never_ranks_a_non_usd_creators_fan_and_ranks_usd_spend_only():
    privacy = http.get(f"/admin/fans/{AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert privacy == {"label": "Insufficient Data", "spend_30d_cents": 0, "population": 0}, privacy
    onlyfans = http.get(f"/admin/fans/{OF_AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert (onlyfans["spend_30d_cents"], onlyfans["population"]) == (5000, 2), onlyfans


def case_spending_power_ranks_a_privacy_creator_that_banks_only_usd():
    with patch.object(platforms, "usd_ledger", lambda aid: aid not in (AID, OF_AID)):
        usd_privacy = http.get(f"/admin/fans/{OF_AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert (usd_privacy["spend_30d_cents"], usd_privacy["population"]) == (5000, 2), usd_privacy


def case_smart_list_spend_rules_refuse_a_non_usd_creator_even_with_a_tip_ledger():
    from dataclasses import replace
    ledger = replace(platforms.PRIVACY, lacks=frozenset())
    for field in ("lifetime_spend", "recent_spend", "total_spend", "ppv_spend", "tips_spend", "subscription_spend",
                  "highest_spend", "last_spend_amount"):
        rules = {"match": "all", "rules": [{"field": field, "op": ">=", "value": 1}]}
        assert smart_list_rules.rules_refusal(platforms.for_account(AID), rules) == "platform_lacks:tip_ledger", field
        assert smart_list_rules.rules_refusal(ledger, rules) == "platform_lacks:tip_ledger", field
        assert smart_list_rules.rules_refusal(platforms.for_account(OF_AID), rules) is None, field
    tag = {"match": "all", "rules": [{"field": "tag", "op": "has", "value": "vip"}]}
    assert smart_list_rules.rules_refusal(ledger, tag) is None


async def case_followup_eligibility_admits_no_fan_of_a_non_usd_creator():
    assert await send_followup._load_eligible_fans(AID, 50) == []
    assert sorted(f["fan_id"] for f in await send_followup._load_eligible_fans(OF_AID, 50)) == list(SPENDERS)



async def case_autoreply_new_fan_cap_names_the_missing_ledger_instead_of_a_silent_zero():
    now = datetime.utcnow()
    cfg = {"new_fans_enabled": True, "new_fan_hours": 24, "new_fan_max_spend_cents": 10000}

    async def first_seen(_aid, fans):
        return {int(f.fan_id): now for f in fans}

    with patch.object(autoreply, "_first_seen", first_seen):
        for aid, want_kept, want_reason in ((AID, 0, "platform_lacks:tip_ledger"), (OF_AID, len(SPENDERS), None)):
            cands = [(Fan(account_id=aid, fan_id=fid, lifetime_spend_cents=500), now) for fid in SPENDERS]
            kept, _, _, refused = await autoreply._audience(aid, cfg, cands, now)
            assert (len(kept), refused) == (want_kept, want_reason), (aid, kept, refused)
        cands = [(Fan(account_id=AID, fan_id=fid), now) for fid in SPENDERS]
        assert (await autoreply._audience(AID, {"folders_enabled": True}, cands, now))[3] is None


if __name__ == "__main__":
    _harness.run()
