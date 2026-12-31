#!/usr/bin/env python3
import _harness

_harness.bootstrap()
_harness.reports_see_db_accounts()

import ast  # noqa: E402
import asyncio  # noqa: E402
import re  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from itertools import combinations  # noqa: E402
from pathlib import Path  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import _clock_fixtures  # noqa: E402
import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402
import link_metrics  # noqa: E402
import tx_rollup  # noqa: E402
from automations import full_ai_owned, gen_info, gen_info_plan  # noqa: E402
from sqlalchemy import select  # noqa: E402
from automations.lifecycle_messages import EXPIRY  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AiDecision, Employee, Fan, FanProfile, LifecycleMessageClaim, LinkClaimer, LinkMeta, Message, Transaction,
    UserAccount, VaultSend,
)

IDS = fx.seed_two_agencies()
OWNER = IDS["agency_a_owner"]
U, E = "5700001", "5700002"
CUR = {U: "USD", E: "EUR"}
AMT = {U: {"ppv_message": 10007, "tip": 1301, "subscription": 701},
       E: {"ppv_message": 20011, "tip": 2203, "subscription": 1103}}
FAN = 7_800_001
AT = (datetime.utcnow() - timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)
WINDOW = {"from": (AT - timedelta(days=10)).strftime("%Y-%m-%d"), "to": (AT + timedelta(days=1)).strftime("%Y-%m-%d")}


LINK = {U: 4401, E: 4402}
CAMPAIGN = 6601
PROMO = 4502


def _derived(x: int) -> set[int]:
    return {x, round(x * 0.8), x * 4 // 5}


def _subset_sums(values) -> list[int]:
    return [sum(c) for n in range(1, len(values) + 1) for c in combinations(values, n)]


def _named(sums: list[int]) -> set[int]:
    return {d for x in sums for d in _derived(x)}


USD_SUMS, EUR_SUMS = _named(_subset_sums(AMT[U].values())), _named(_subset_sums(AMT[E].values()))
MIXED = {d for a in _subset_sums(AMT[U].values()) for b in _subset_sums(AMT[E].values())
         for d in _derived(a + b) | {x + y for x in _derived(a) for y in _derived(b)}}
assert not (USD_SUMS & EUR_SUMS or USD_SUMS & MIXED or EUR_SUMS & MIXED)


def _seed() -> int:
    for aid in CUR:
        account_registry.save_meta(aid, {"id": aid, "nickname": f"m_{aid}",
                                         "platform": "onlyfans" if aid == U else "privacy"})

    async def go():
        async with get_session() as s:
            for aid in CUR:
                s.add(Account(id=aid, nickname=f"m_{aid}", color="#aaaaaa"))
            emp = Employee(display_name="Sentinel", is_active=True, user_id=OWNER)
            s.add(emp)
            await s.flush()
            eid = emp.id
        async with get_session() as s:
            for n, (aid, cur) in enumerate(CUR.items()):
                s.add(UserAccount(user_id=OWNER, account_id=aid))
                s.add(Fan(account_id=aid, fan_id=FAN, lifetime_spend_cents=0))
                s.add(FanProfile(account_id=aid, fan_id=FAN, nickname="Sentinel"))
                s.add(Message(account_id=aid, fan_id=FAN, message_id=900 + n, direction="out",
                              automation_kind="welcome", created_at=AT - timedelta(minutes=5)))
                s.add(Message(account_id=aid, fan_id=FAN, message_id=950 + n, direction="out", body="hi",
                              sent_by_employee_id=eid, created_at=AT + timedelta(minutes=30)))
                s.add(LinkMeta(account_id=aid, kind="trial", of_id=LINK[aid], claim_count=1,
                               walked_at=datetime.utcnow()))
                s.add(LinkClaimer(account_id=aid, kind="trial", of_id=LINK[aid], fan_id=FAN,
                                  subscribe_at=AT - timedelta(days=1), first_seen_at=AT - timedelta(days=1)))
                if aid == E:
                    s.add(LinkMeta(account_id=aid, kind="promo", of_id=PROMO, claim_count=1, walked_at=datetime.utcnow()))
                    s.add(LinkClaimer(account_id=aid, kind="promo", of_id=PROMO, fan_id=FAN,
                                      subscribe_at=AT - timedelta(days=3), first_seen_at=AT - timedelta(days=3)))
                s.add(AiDecision(account_id=aid, fan_id=FAN, mode="live", trigger_kind="dm", trigger_key=f"s{n}",
                                 route="sell_now", heat=0, route_row="sell", question_version="v", status="sent",
                                 created_at=AT - timedelta(hours=2), offer_price_cents=AMT[aid]["ppv_message"],
                                 offer_message_id=900 + n, outcome="bought"))
                s.add(LifecycleMessageClaim(account_id=aid, kind=EXPIRY, fan_id=FAN, event_key=f"s{n}",
                                            created_at=AT - timedelta(hours=1), message_idx=0))
                s.add(VaultSend(account_id=aid, fan_id=FAN, media_id=5001, message_id=900 + n,
                                price_cents=AMT[aid]["ppv_message"], sent_at=AT - timedelta(minutes=5)))
                for kind, cents in AMT[aid].items():
                    s.add(Transaction(account_id=aid, fan_id=FAN, kind=kind, amount_cents=cents, net_cents=cents,
                                      currency=cur, occurred_at=AT, status="cleared", source="ledger",
                                      attributed_employee_id=eid,
                                      message_id=900 + n if kind == "ppv_message" else None))
        return eid
    return asyncio.run(go())


EID = _seed()


class _FakeOF:
    def tracking_links(self, *, limit=None, offset=0, with_deleted=False):
        return {"list": [{"id": CAMPAIGN, "campaignCode": 1, "campaignName": "s", "countTransitions": 1,
                          "countSubscribers": 1, "createdAt": (AT - timedelta(days=3)).isoformat(),
                          "endDate": None, "isDeleted": False}], "hasMore": False}

    def campaign_claimers(self, campaign_id, *, limit=10, offset=0, query=None):
        return {"list": [{"id": FAN, "name": "Sentinel", "username": "s"}], "hasMore": False}


ax._make_client = lambda account_id: _FakeOF()  # type: ignore[attr-defined]


async def _seed_campaign():
    async with get_session() as s:
        for a in CUR:
            s.add(LinkMeta(account_id=a, kind="campaign", of_id=CAMPAIGN, claim_count=1, walked_at=datetime.utcnow()))
            s.add(LinkClaimer(account_id=a, kind="campaign", of_id=CAMPAIGN, fan_id=FAN, name="Sentinel",
                              username="s", first_seen_at=datetime.utcnow()))
asyncio.run(_seed_campaign())
_clock_fixtures.shift(AT - timedelta(hours=1), AT + timedelta(hours=1), [(EID, a) for a in CUR])
_clock_fixtures.agency_wide_event(EID, AT - timedelta(hours=1), AT + timedelta(hours=1))
CLIENT = fx.login_owner("agency_a_owner")
REPORT = {"window": {"from": WINDOW["from"], "to": WINDOW["to"]}}
DAY = {"from": AT.strftime("%Y-%m-%dT00:00:00Z"), "to": (AT + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")}

AGENCY = {
    "revenue_kind": ("GET", "/admin/stats/revenue", {"group_by": "kind", "include_net": "true", **WINDOW}),
    "revenue_day": ("GET", "/admin/stats/revenue", {"group_by": "day", "by_kind": "true", **WINDOW}),
    "revenue_week": ("GET", "/admin/stats/revenue", {"group_by": "hour_of_week", **WINDOW}),
    "per_model": ("GET", "/admin/stats/per-model", WINDOW),
    "per_employee": ("GET", "/admin/stats/per-employee", {"include_series": "true", "by_account": "true",
                                                          **WINDOW}),
    "chatting": ("GET", "/admin/stats/chatting-stats", WINDOW),
    "chatting_series": ("GET", "/admin/stats/chatting-stats", {"bucket": "day", **WINDOW}),
    "automation": ("GET", "/admin/stats/per-automation", WINDOW),
    "fan_report": ("GET", "/admin/stats/fan-report", WINDOW),
    "per_fan_data": ("GET", "/admin/stats/per-fan-data", {}),
    "shift_records": ("GET", "/admin/shifts/records", {"employee_id": str(EID), **DAY}),
    "timesheet": ("GET", "/admin/shifts/timesheet", DAY),
    "timesheet_creators": ("GET", "/admin/shifts/timesheet", {"group": "account", **DAY}),
    "top_tippers": ("GET", "/admin/top-tippers", WINDOW),
    "orphan_tips": ("GET", "/admin/ingest/transactions/orphan-tips", {"include_assigned": "true", **WINDOW}),
    "sales_attribution": ("GET", "/admin/ingest/transactions/sales-needing-attribution",
                          {"include_assigned": "true", **WINDOW}),
    "report_sales": ("POST", "/admin/reports/run", {"recipe": {"dataset": "sales", **REPORT}, "format": "json"}),
    "report_employee_sales": ("POST", "/admin/reports/run",
                              {"recipe": {"dataset": "employee_sales", **REPORT}, "format": "json"}),
    "report_fan_spend": ("POST", "/admin/reports/run",
                         {"recipe": {"dataset": "fan_spend", **REPORT}, "format": "json"}),
}
CREATOR_SCOPED = ("revenue_kind", "revenue_day", "revenue_week", "per_model", "automation", "fan_report",
                  "per_fan_data", "top_tippers")


def _single(name: str, aid: str) -> tuple[str, str, dict]:
    method, path, params = AGENCY[name]
    return method, path, {**params, "account_id": aid}


SINGLE = {f"{name}@{aid}": _single(name, aid) for name in CREATOR_SCOPED for aid in CUR}
SINGLE |= {f"ppv_history@{a}": ("GET", f"/admin/fans/{a}/{FAN}/ppv-history", {}) for a in CUR}
SINGLE |= {f"insights@{a}": ("GET", f"/admin/fans/{a}/{FAN}/insights", {}) for a in CUR}
SINGLE |= {f"spend_batch@{E}": ("GET", f"/admin/fans/{E}/spend-batch", {"ids": str(FAN)})}
SINGLE |= {f"link_fans@{a}": ("GET", "/admin/link-metrics/fans",
                               {"account_id": a, "kind": "trial", "of_id": str(LINK[a])}) for a in CUR}
SINGLE |= {f"report_sales@{a}": ("POST", "/admin/reports/run",
                                 {"recipe": {"dataset": "sales", "creators": [a], **REPORT}, "format": "json"})
           for a in CUR}
SINGLE |= {f"full_ai_revenue@{a}": ("GET", "/admin/full-ai/revenue", {"account_id": a}) for a in CUR}
SINGLE |= {f"lifecycle_buyers@{a}": ("GET", "/admin/lifecycle-message-config/buyers", {"account_id": a, "kind": EXPIRY})
           for a in CUR}
SINGLE |= {f"vault_history@{a}": ("GET", "/admin/vault/fan-history", {"account_id": a, "fan_id": str(FAN)})
           for a in CUR}
SINGLE |= {f"of_tracking_earnings@{a}": ("GET", "/admin/of-tracking-links/earnings", {"account_id": a}) for a in CUR}
SINGLE |= {f"of_tracking_fans@{a}": ("GET", f"/admin/of-tracking-links/{CAMPAIGN}/fans", {"account_id": a})
           for a in CUR}


async def _owned(account_id: str) -> list[dict]:
    sold = await full_ai_owned.load_sold(account_id, FAN)
    return [{**vars(p), "occurred_at": p.occurred_at.isoformat()}
            for p in full_ai_owned.purchases_live(sold.paid_msgs, sold.txs, sold.currency)]


SINGLE |= {f"full_ai_owned@{a}": ("CALL", _owned, {"account_id": a}) for a in CUR}


async def _profiled(account_id: str) -> list[gen_info_plan.Candidate]:
    return [c for c in await gen_info._gather_candidates(account_id, {FAN}, 10, datetime.utcnow()) if c.fan_id == FAN]


async def _gen_info(account_id: str) -> list[dict]:
    return [{"currency": getattr(c, "currency", None), "spend_cents": c.spend_cents,
             "recent_spend_cents": c.recent_spend_cents} for c in await _profiled(account_id)]


async def _link_list(account_id: str, kind: str, of_id: int) -> dict:
    return await link_metrics.for_list(account_id, kind, {of_id: [of_id]}, None)


SINGLE |= {f"gen_info@{a}": ("CALL", _gen_info, {"account_id": a}) for a in CUR}
SINGLE |= {f"trial_list@{a}": ("CALL", _link_list, {"account_id": a, "kind": "trial", "of_id": LINK[a]}) for a in CUR}
SINGLE |= {f"promo_list@{E}": ("CALL", _link_list, {"account_id": E, "kind": "promo", "of_id": PROMO})}


def _call(method: str, path, params: dict):
    if method == "CALL":
        return asyncio.run(path(**params))
    r = CLIENT.post(path, json=params) if method == "POST" else CLIENT.get(path, params=params)
    assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
    return r.json()


def _cents(v) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if isinstance(v, int) else round(v * 100)


def _walk(node, seen: set[str], cur: str | None = None, at: str = "$") -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        cur = node["currency"] if "currency" in node else cur
        for k, v in node.items():
            out += _walk(v, seen, cur, f"{at}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += _walk(v, seen, cur, f"{at}[{i}]")
    elif (c := _cents(node)) is not None:
        if c in MIXED:
            out.append(f"{at}={node} mixes USD and EUR")
        elif c in EUR_SUMS:
            out += [] if cur == "EUR" else [f"{at}={node} is EUR under currency {cur}"]
            seen.add("EUR")
        elif c in USD_SUMS:
            out += [f"{at}={node} is USD under currency EUR"] if cur == "EUR" else []
            if ".subtotals" not in at:
                seen.add("USD")
    return out


SHOWS_NONE = {
    ("link_fans@" + E, "EUR"): "link earnings sit beside USD promo costs: a non-USD Creator's are unknown",
    ("of_tracking_earnings@" + E, "EUR"): "tracking-link earnings sit beside USD promo costs, ROI and public shares",
    ("trial_list@" + E, "EUR"): "link earnings sit beside USD promo costs: a non-USD Creator's are unknown",
    ("promo_list@" + E, "EUR"): "link earnings sit beside USD promo costs: a non-USD Creator's are unknown",
}


def _expects(name: str) -> set[str]:
    aid = name.partition("@")[2]
    want = {CUR[aid]} if aid else {"USD", "EUR"}
    return {c for c in want if (name, c) not in SHOWS_NONE}


def _red(routes: dict) -> dict[str, list[str]]:
    red = {}
    for name, spec in routes.items():
        seen: set[str] = set()
        leaks = _walk(_call(*spec), seen)
        leaks += [f"shows no seeded {c} money" for c in sorted(_expects(name) - seen)]
        leaks += [f"SHOWS_NONE is stale: shows {c}" for c in seen if (name, c) in SHOWS_NONE]
        if leaks:
            red[name] = leaks
    return red


def case_agency_scope_money_never_mixes_and_eur_is_labelled():
    red = _red(AGENCY)
    assert not red, red


def case_single_creator_money_is_labelled_with_its_currency():
    red = _red(SINGLE)
    assert not red, red


def case_legacy_usd_fields_count_usd_rows_only():
    usd = AMT[U]
    rev = _call(*AGENCY["revenue_kind"])
    assert sum(r["total_cents"] for r in rev["rows"]) == sum(usd.values()), rev
    auto = _call(*AGENCY["automation"])
    assert auto["totals"]["revenue_cents"] == usd["ppv_message"], auto
    assert auto["totals"]["subtotals"] == [{"currency": "USD", "cents": usd["ppv_message"]},
                                           {"currency": "EUR", "cents": AMT[E]["ppv_message"]}], auto
    report = _call(*AGENCY["fan_report"])
    rows = {r["account_id"]: r for r in report["top_fans"]}
    assert rows.keys() == {U} and rows[U]["total_cents"] == sum(usd.values()), rows
    assert report["subtotals"] == [{"currency": "USD", "cents": sum(usd.values())},
                                   {"currency": "EUR", "cents": sum(AMT[E].values())}], report["subtotals"]
    tips = _call(*AGENCY["top_tippers"])["rows"]
    assert [(r["account_id"], r["total_cents"]) for r in tips] == [(U, usd["tip"])], tips
    for name in ("report_sales", "report_employee_sales", "report_fan_spend"):
        run = _call(*AGENCY[name])
        assert run["currency"] == "USD" and run["subtotals"] == report["subtotals"], (name, run)
        assert any("EUR 233.17 is left out" in n for n in run["notes"]), (name, run["notes"])


def case_a_single_creator_reads_in_its_own_currency():
    for aid, cur in CUR.items():
        one = _call(*SINGLE[f"revenue_kind@{aid}"])
        assert one["currency"] == cur and sum(r["total_cents"] for r in one["rows"]) == sum(AMT[aid].values()), one
        fans = _call(*SINGLE[f"fan_report@{aid}"])["top_fans"]
        assert [(f["currency"], f["total_cents"]) for f in fans] == [(cur, sum(AMT[aid].values()))], fans
        run = _call(*SINGLE[f"report_sales@{aid}"])
        assert run["currency"] == cur and f"Gross ({'$' if cur == 'USD' else cur})" in run["columns"], run
        assert run["rows"][0][1] == sum(AMT[aid].values()) / 100 and "subtotals" not in run, run


def case_a_non_usd_fan_never_passes_a_dollar_threshold():
    (eur,) = asyncio.run(_profiled(E))
    assert eur.spend_cents == 0 and "Lifetime spend: unknown" in gen_info_plan.build_user_prompt(eur), eur.spend_cents
    (usd,) = asyncio.run(_profiled(U))
    assert usd.spend_cents == sum(AMT[U].values()) >= gen_info_plan.SPENDER_CENTS, usd.spend_cents
    for name in ("trial_list@" + E, "promo_list@" + E):
        (fig,) = _call(*SINGLE[name])["by"].values()
        assert fig["earnings_cents"] is None and fig["claimers"] == 1 == fig["spend_unknown"], (name, fig)
    assert eur.lifetime_cents == sum(AMT[E].values()), eur.lifetime_cents

    async def knobs(aid: str) -> tuple:
        async with get_session() as s:
            return await gen_info.fan_cadence_knobs(s, aid, FAN, AT + timedelta(days=30), lifetime_spend_cents=60000)
    assert asyncio.run(knobs(E)) == gen_info_plan.CADENCE_MIDDLE and asyncio.run(knobs(U)) == gen_info_plan.CADENCE_PAYING


def case_an_account_outside_the_ledger_is_never_summed_as_usd():
    async def go():
        async with get_session() as s:
            narrow = await tx_rollup.ledger(s, [U])
            rows = await tx_rollup.window_sums(s, ("account_id",), account_ids=[U, E], start=None, end=None,
                                               ledger=narrow, currency=tx_rollup.USD)
            col = (await s.execute(select(narrow.column(Transaction.account_id))
                                   .where(Transaction.account_id == E))).scalars().all()
        return narrow, rows, col
    narrow, rows, col = asyncio.run(go())
    assert narrow.of(E) is None and narrow.of(U) == tx_rollup.USD, narrow
    assert {r.account_id for r in rows} == {U} and set(col) == {None}, (rows, col)


def case_employee_ratios_divide_usd_by_usd():
    (row,) = [r for r in _call(*AGENCY["chatting"])["employees"] if r["employee_id"] == EID]
    assert row["fans_chatted"] == 2 and row["fans_who_spent"] == 1 and row["fan_cvr"] == 100.0, row
    assert row["avg_spend_per_fan_cents"] == AMT[U]["ppv_message"] + AMT[U]["tip"], row
    assert row["clocked_minutes"] and row["sales_per_clocked_hour_cents"] is None, row
    (emp,) = [r for r in _call(*AGENCY["per_employee"])["employees"] if r["employee_id"] == EID]
    (e,) = [a for a in emp["per_account"] if a["account_id"] == E]
    assert e["revenue_cents"] == 0 and e["subtotals"] == [{"currency": "USD", "cents": 0},
                                                         {"currency": "EUR", "cents": sum(AMT[E].values())}], e


ROUTE_MODULES = {
    "stats.py": ("revenue_kind", "revenue_day", "revenue_week"),
    "stats_per_model.py": ("per_model",),
    "stats_employees.py": ("per_employee", "chatting", "chatting_series"),
    "msg_stats.py": ("chatting",),
    "sales_attribution.py": ("per_employee", "chatting", "shift_records", "timesheet"),
    "stats_ops.py": ("automation",),
    "stats_fans.py": ("fan_report",),
    "fan_data.py": ("per_fan_data",),
    "clock_api.py": ("shift_records",),
    "shifts_api.py": ("timesheet", "timesheet_creators"),
    "transactions.py": ("top_tippers",),
    "tx_ingest_admin_api.py": ("orphan_tips", "sales_attribution"),
    "link_metrics.py": ("link_fans@" + E, "trial_list@" + E, "promo_list@" + E),
    "report_recipe.py": ("report_sales", "report_employee_sales", "report_fan_spend"),
    "fans.py": ("ppv_history@" + E, "spend_batch@" + E),
    "fan_insights_api.py": ("insights@" + E,),
    "full_ai_revenue.py": ("full_ai_revenue@" + E,),
    "lifecycle_message_config_api.py": ("lifecycle_buyers@" + E,),
    "vault_sends_api.py": ("vault_history@" + E,),
    "of_tracking_api.py": ("of_tracking_earnings@" + E, "of_tracking_fans@" + E),
    "automations/full_ai_owned.py": ("full_ai_owned@" + E,),
    "automations/gen_info.py": ("gen_info@" + E,),
}
NOT_MONEY = {
    "tx_rollup.py": "the rollup engine and its currency seam (Ledger, window_sums, merge)",
    "of_top_up.py": "OnlyFans' own Statistics figures: OnlyFans Creators only, always USD",
    "of_stats_daily.py": "OnlyFans' own Statistics figures and counts: OnlyFans Creators only",
    "stats_chat_export.py": "one Creator's fans; refuses every non-OnlyFans Creator (501)",
    "assistant_fan_pack.py": "one fan of one Creator, fed to the assistant",
    "convo_review_fetch.py": "one fan of one Creator, fed to the review",
    "smart_lists_api.py": "one Creator's fans; spend rules refuse non-USD Creators (rules_refusal)",
    "audiences.py": "spend thresholds refuse non-USD Creators (usd_ledger)",
    "automations/nudge_online.py": "spend gates refuse non-USD Creators (usd_ledger)",
    "revenue_tick.py": "one Creator's receipts that are not counted; only LoyalFans fills the amounts, always USD",
    "sales_amend.py": "moves one sale's credit; no money total",
    "sub_cohort.py": "one Creator's new subs' spend; per_model nulls usd for non-USD Creators (without_money)",
    "sales_archive.py": "single Creator's own sales archive, grouped by native currency (never sums across currencies or Creators)",
    "auto_follow_api.py": "ping counts",
    "bio_pages/admin.py": "views and clicks",
    "convo_check_fetch.py": "message direction counts",
    "customs_api.py": "sums positive tips per Creator+fan as a pre-filter that bursts_per_fan re-checks per burst",
    "db_overview.py": "operator overview; revenue sums USD rows only",
    "db_retention.py": "byte sizes",
    "manual_ppv.py": "manual PPV bought counts per fan; prices only as min/max",
    "model_card_snapshot.py": "model card fan counts and profile metadata; no money totals",
    "tracking_stats.py": "click counts",
    "vault_internal_folders.py": "media counts",
}
SUM_COUNTS = {
    "assistant_fan_pack.py": 1, "audiences.py": 1, "auto_follow_api.py": 2, "automations/gen_info.py": 3,
    "automations/nudge_online.py": 1, "bio_pages/admin.py": 3, "convo_check_fetch.py": 2,
    "convo_review_fetch.py": 8, "customs_api.py": 1, "db_overview.py": 16, "db_retention.py": 3, "fan_data.py": 1, "fan_insights_api.py": 6, "fans.py": 5, "manual_ppv.py": 4,
    "msg_stats.py": 6, "model_card_snapshot.py": 1, "of_stats_daily.py": 2, "of_top_up.py": 7, "report_recipe.py": 1, "sales_archive.py": 15, "smart_lists_api.py": 2,
    "stats_chat_export.py": 5, "stats_employees.py": 1, "stats_fans.py": 5, "stats_ops.py": 13, "stats_per_model.py": 2,
    "throughput.py": 5, "tracking_stats.py": 2, "transactions.py": 4, "tx_rollup.py": 21, "vault_internal_folders.py": 1,
}
PY_SUM_COUNTS = {
    "automations/full_ai_owned.py": 1, "automations/gen_info.py": 1,
    "fans.py": 3, "full_ai_revenue.py": 2, "lifecycle_message_config_api.py": 1, "link_metrics.py": 7,
    "of_tracking_api.py": 6, "revenue_tick.py": 1, "sales_archive.py": 2, "stats.py": 6, "stats_employees.py": 7, "stats_ops.py": 1, "stats_per_model.py": 13,
    "sub_cohort.py": 1, "vault_sends_api.py": 1,
}
_SUM = re.compile(r"func\.sum\(|SUM\(")
_MONEY_CALLS = {"window_sums", "credited_sales", "event_sales", "_day_sums", "fan_spend_q", "channel_sales"}


def _is_cents(node: ast.AST) -> bool:
    for n in ast.walk(node):
        k = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else \
            n.value if isinstance(n, ast.Constant) else None
        if isinstance(k, str) and (k == "cents" or k.endswith("_cents")):
            return True
    return False


def _py_sums(tree: ast.AST) -> int:
    return sum(1 for n in ast.walk(tree)
               if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Add) and (_is_cents(n.target)
                                                                                  or _is_cents(n.value))
               or isinstance(n, ast.Call) and getattr(n.func, "id", None) == "sum" and any(map(_is_cents, n.args)))


def _money_calls(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)) in _MONEY_CALLS:
                return True
    return False


def case_every_money_module_is_in_the_sentinel_or_named_not_money():
    root = Path(__file__).resolve().parents[1]
    sums: dict[str, int] = {}
    py_sums: dict[str, int] = {}
    money: set[str] = set()
    readers: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("tests/", "db/")) or "/venv/" in rel:
            continue
        src = path.read_text()
        tree = ast.parse(src)
        if n := len(_SUM.findall(src)):
            sums[rel] = n
        reads = "Transaction" in src or _money_calls(tree)
        if reads:
            readers.add(rel)
        if reads and (py := _py_sums(tree)):
            py_sums[rel] = py
        if _money_calls(tree) or (reads and (n or py_sums.get(rel))):
            money.add(rel)
    for got, pinned in ((sums, SUM_COUNTS), (py_sums, PY_SUM_COUNTS)):
        assert got == pinned, {f: (n, pinned.get(f)) for f, n in got.items() if pinned.get(f) != n} \
            or {f: None for f in pinned if f not in got}
    routes = {**AGENCY, **SINGLE}
    assert all(r in routes for rs in ROUTE_MODULES.values() for r in rs), ROUTE_MODULES
    filed = ROUTE_MODULES.keys() | NOT_MONEY.keys()
    assert not ROUTE_MODULES.keys() & NOT_MONEY.keys()
    assert money <= filed, sorted(money - filed)
    assert not (stale := filed - money - readers - sums.keys()), sorted(stale)


_harness.run()
