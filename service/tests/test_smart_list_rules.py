#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

from fastapi import HTTPException  # noqa: E402

import smart_list_rules as R  # noqa: E402
from smart_list_rules import _eval_rule, _validate_rules, resolve  # noqa: E402

_OPS_NUM = (">", ">=", "<", "<=", "==", "!=")


def _fan(**kw) -> dict:
    return {"fan_id": 1, **kw}


def case_numeric_table():
    rows = []
    for field, fan in (
        ("lifetime_spend", _fan(lifetime_spend=500)),
        ("total_spend", _fan(facts={"total_spend:creator:all": 500})),
        ("last_active_days", _fan(last_active_days=500)),
    ):
        for op, v, want in (
            (">", 499, True), (">", 500, False),
            (">=", 500, True), (">=", 501, False),
            ("<", 501, True), ("<", 500, False),
            ("<=", 500, True), ("<=", 499, False),
            ("==", 500, True), ("==", 499, False),
            ("!=", 499, True), ("!=", 500, False),
            ("between", [400, 600], True), ("between", [500, 500], True),
            ("between", [501, 600], False),
            ("has", 500, False),
        ):
            rows.append((fan, {"field": field, "op": op, "value": v}, want))
    rows += [
        (_fan(facts={"tips_spend:org:30d": 900}),
         {"field": "tips_spend", "op": ">=", "value": 900, "scope": "org", "timeframe": "30d"}, True),
        (_fan(facts={"tips_spend:org:30d": 900}),
         {"field": "tips_spend", "op": ">=", "value": 900}, False),
        (_fan(), {"field": "total_spend", "op": "==", "value": 0}, True),
        (_fan(last_active_days=None), {"field": "last_active_days", "op": ">=", "value": 0}, False),
        (_fan(recent_spend={30: 700}), {"field": "recent_spend", "op": ">=", "value": 700}, True),
        (_fan(recent_spend={"7": 700}),
         {"field": "recent_spend", "op": ">=", "value": 700, "days": 7}, True),
        (_fan(recent_spend={7: 700}), {"field": "recent_spend", "op": ">=", "value": 700}, False),
        (_fan(facts={"ignored_ppvs": 3}), {"field": "ignored_ppvs", "op": ">=", "value": 3}, True),
        (_fan(facts={"ignored_ppvs": 2}), {"field": "ignored_ppvs", "op": ">=", "value": 3}, False),
        (_fan(), {"field": "ignored_ppvs", "op": "==", "value": 0}, True),
        (_fan(ignored_ppvs=4), {"field": "ignored_ppvs", "op": "between", "value": [3, 5]}, True),
    ]
    for fan, rule, want in rows:
        got = _eval_rule(rule, fan)
        assert got is want, f"{rule} on {fan}: {got} != {want}"


def case_date_table():
    def f(ago):
        return _fan(facts={"sub_start": ago, "expires_at": ago})
    rows = [
        (f(3), "sub_start", "within_last", 7, True),
        (f(7), "sub_start", "within_last", 7, True),
        (f(8), "sub_start", "within_last", 7, False),
        (f(-1), "sub_start", "within_last", 7, False),
        (f(31), "sub_start", "more_than", 30, True),
        (f(30), "sub_start", "more_than", 30, False),
        (f(10), "sub_start", "between", [5, 10], True),
        (f(5), "sub_start", "between", [5, 10], True),
        (f(11), "sub_start", "between", [5, 10], False),
        (f(-2), "expires_at", "within_next", 3, True),
        (f(-3), "expires_at", "within_next", 3, True),
        (f(-4), "expires_at", "within_next", 3, False),
        (f(0), "expires_at", "within_next", 3, False),
        (f(None), "sub_start", "within_last", 9999, False),
        (f(None), "sub_start", "more_than", 0, False),
        (f(3), "sub_start", ">=", 0, False),
    ]
    for fan, field, op, v, want in rows:
        got = _eval_rule({"field": field, "op": op, "value": v}, fan)
        assert got is want, f"{field} {op} {v} on {fan}: {got} != {want}"
    fan = _fan(facts={"last_purchase_at:org": 2, "last_ppv_purchased_at:creator": 5, "last_tip_at:org": 1.5})
    assert _eval_rule({"field": "last_purchase_at", "op": "within_last", "value": 3,
                       "scope": "org"}, fan) is True
    assert _eval_rule({"field": "last_purchase_at", "op": "within_last", "value": 3}, fan) is False
    assert _eval_rule({"field": "last_ppv_purchased_at", "op": "within_last", "value": 7}, fan) is True
    assert _eval_rule({"field": "last_ppv_purchased_at", "op": "more_than", "value": 7}, fan) is False
    assert _eval_rule({"field": "last_ppv_purchased_at", "op": "within_last", "value": 7,
                       "scope": "org"}, fan) is False
    assert _eval_rule({"field": "last_tip_at", "op": "within_last", "value": 2,
                       "scope": "org"}, fan) is True
    assert _eval_rule({"field": "last_tip_at", "op": "within_last", "value": 2}, fan) is False
    for field in ("last_message_received_at", "last_manual_message_at", "last_online_at"):
        assert _eval_rule({"field": field, "op": "within_last", "value": 0.5}, _fan(facts={field: 0.25})) is True
        assert _eval_rule({"field": field, "op": "within_last", "value": 0.25}, _fan(facts={field: 0.5})) is False
        assert _eval_rule({"field": field, "op": "more_than", "value": 0.25}, _fan(facts={field: 0.5})) is True
        assert _eval_rule({"field": field, "op": "within_last", "value": 7}, _fan(facts={field: None})) is False


def case_enum_table():
    rows = [
        (_fan(status="active"), "status", "==", "active", True),
        (_fan(status="Active"), "status", "==", "ACTIVE", True),
        (_fan(status="expired"), "status", "==", "active", False),
        (_fan(status="expired"), "status", "!=", "active", True),
        (_fan(status="active"), "status", "!=", "active", False),
        (_fan(status=None), "status", "!=", "active", True),
        (_fan(renew="off"), "renew", "==", "off", True),
        (_fan(renew="on"), "renew", "==", "off", False),
        (_fan(renew="on"), "renew", "!=", "off", True),
        (_fan(renew=None), "renew", "==", "off", False),
        (_fan(has_messaged_us="yes"), "has_messaged_us", "==", "yes", True),
        (_fan(has_messaged_us="no"), "has_messaged_us", "==", "no", True),
        (_fan(has_messaged_us="yes"), "has_messaged_us", "!=", "no", True),
        (_fan(has_messaged_us="no"), "has_messaged_us", "==", "yes", False),
        (_fan(facts={"has_messaged_us": "no"}), "has_messaged_us", "==", "no", True),
        (_fan(unreplied="yes"), "unreplied", "==", "yes", True),
        (_fan(unreplied="yes"), "unreplied", "==", "no", False),
        (_fan(unreplied="no"), "unreplied", "!=", "yes", True),
        (_fan(unreplied="no"), "unreplied", "==", "no", True),
        (_fan(status="active"), "status", "has", "active", False),
    ]
    for fan, field, op, v, want in rows:
        got = _eval_rule({"field": field, "op": op, "value": v}, fan)
        assert got is want, f"{field} {op} {v} on {fan}: {got} != {want}"


def case_tag_table():
    rows = [
        (_fan(tags=["whale", "vip"]), "has", "whale", True),
        (_fan(tags=["Whale"]), "has", "WHALE", True),
        (_fan(tags=["vip"]), "has", "whale", False),
        (_fan(tags=None), "has", "whale", False),
        (_fan(tags=["vip"]), "not_has", "whale", True),
        (_fan(tags=["whale"]), "not_has", "whale", False),
        (_fan(tags=None), "not_has", "whale", True),
        (_fan(tags=["whale"]), "==", "whale", False),
    ]
    for fan, op, v, want in rows:
        got = _eval_rule({"field": "tag", "op": op, "value": v}, fan)
        assert got is want, f"tag {op} {v} on {fan}: {got} != {want}"
    assert _eval_rule({"field": "bogus", "op": "==", "value": 1}, _fan()) is False


def case_resolve_match():
    fans = [
        {"fan_id": 3, "lifetime_spend": 100, "tags": ["vip"]},
        {"fan_id": 1, "lifetime_spend": 900, "tags": []},
        {"fan_id": 2, "lifetime_spend": 900, "tags": ["vip"]},
        {"fan_id": None, "lifetime_spend": 900, "tags": ["vip"]},
    ]
    big = {"field": "lifetime_spend", "op": ">=", "value": 500}
    vip = {"field": "tag", "op": "has", "value": "vip"}
    rows = [
        (None, [1, 2, 3]),
        ({}, [1, 2, 3]),
        ({"rules": []}, [1, 2, 3]),
        ({"rules": [big]}, [1, 2]),
        ({"rules": [big, vip]}, [2]),
        ({"match": "all", "rules": [big, vip]}, [2]),
        ({"match": "ANY", "rules": [big, vip]}, [1, 2, 3]),
        ({"match": "nonsense", "rules": [big, vip]}, [2]),
    ]
    for rules, want in rows:
        got = resolve(rules, fans)
        assert got == want, f"{rules}: {got} != {want}"


def _err(rules_obj) -> tuple[int, str]:
    try:
        _validate_rules(rules_obj)
    except HTTPException as e:
        return e.status_code, e.detail
    raise AssertionError(f"accepted: {rules_obj}")


def case_validate_errors():
    def one(**r):
        return {"rules": [r]}
    rows = [
        ("x", "rules must be an object"),
        ({"match": "some"}, "match must be 'all' or 'any'"),
        ({"rules": {"a": 1}}, "rules.rules must be a list"),
        ({"rules": ["x"]}, "each rule must be an object"),
        (one(field="bogus", op="==", value=1), "unknown field 'bogus'"),
        (one(op="==", value=1), "unknown field None"),
        (one(field="lifetime_spend", op="has", value=1),
         "lifetime_spend needs a numeric operator (!=, <, <=, ==, >, >=, between)"),
        (one(field="total_spend", op="within_last", value=1),
         "total_spend needs a numeric operator (!=, <, <=, ==, >, >=, between)"),
        (one(field="sub_start", op=">=", value=1),
         "sub_start needs one of between, more_than, within_last"),
        (one(field="sub_start", op="within_next", value=1),
         "sub_start needs one of between, more_than, within_last"),
        (one(field="expires_at", op="==", value=1),
         "expires_at needs one of between, more_than, within_last, within_next"),
        (one(field="status", op="has", value="active"), "status needs == or !="),
        (one(field="renew", op=">", value="on"), "renew needs == or !="),
        (one(field="tag", op="==", value="vip"), "tag needs 'has' or 'not_has'"),
        (one(field="lifetime_spend", op=">=", value="lots"), "lifetime_spend value must be a number"),
        (one(field="lifetime_spend", op=">=", value=None), "lifetime_spend value must be a number"),
        (one(field="tips_spend", op="between", value=5), "tips_spend between needs [low, high]"),
        (one(field="tips_spend", op="between", value=[1, 2, 3]), "tips_spend between needs [low, high]"),
        (one(field="tips_spend", op="between", value=[5, 1]), "tips_spend between needs low <= high"),
        (one(field="sub_start", op="within_last", value=-1), "sub_start days cannot be negative"),
        (one(field="sub_start", op="between", value=[-1, 3]), "sub_start days cannot be negative"),
        (one(field="recent_spend", op=">=", value=1, days="x"), "recent_spend days must be an integer"),
        (one(field="status", op="==", value="paused"), "status must be one of active, expired"),
        (one(field="renew", op="==", value=None), "renew must be one of on, off"),
        (one(field="has_messaged_us", op="==", value="maybe"), "has_messaged_us must be one of yes, no"),
        (one(field="has_messaged_us", op="has", value="yes"), "has_messaged_us needs == or !="),
        (one(field="ignored_ppvs", op=">=", value=-1), "ignored_ppvs cannot be negative"),
        (one(field="ignored_ppvs", op="between", value=[-2, 3]), "ignored_ppvs cannot be negative"),
        (one(field="last_ppv_purchased_at", op="within_next", value=2),
         "last_ppv_purchased_at needs one of between, more_than, within_last"),
        (one(field="last_tip_at", op="within_last", value=-1), "last_tip_at days cannot be negative"),
        (one(field="last_tip_at", op="within_last", value=2, scope="team"), "scope must be one of creator, org"),
        (one(field="unreplied", op="==", value="maybe"), "unreplied must be one of yes, no"),
        (one(field="unreplied", op="has", value="yes"), "unreplied needs == or !="),
        (one(field="last_online_at", op="within_next", value=1),
         "last_online_at needs one of between, more_than, within_last"),
        (one(field="last_message_received_at", op="within_last", value=-0.5),
         "last_message_received_at days cannot be negative"),
        (one(field="tag", op="has", value=""), "tag value cannot be blank"),
        (one(field="total_spend", op=">=", value=1, scope="team"), "scope must be one of creator, org"),
        (one(field="last_purchase_at", op="within_last", value=1, scope="team"),
         "scope must be one of creator, org"),
        (one(field="total_spend", op=">=", value=1, timeframe="1y"),
         "timeframe must be one of all, today, yesterday, this_week, 7d, 30d, 90d"),
    ]
    for rules_obj, want in rows:
        got = _err(rules_obj)
        assert got == (422, want), f"{rules_obj}: {got} != (422, {want!r})"


def case_max_rules():
    assert R._MAX_RULES == 20
    rule = {"field": "tag", "op": "has", "value": "vip"}
    ok = _validate_rules({"rules": [rule] * R._MAX_RULES})
    assert len(ok["rules"]) == R._MAX_RULES
    assert _err({"rules": [rule] * (R._MAX_RULES + 1)}) == (422, "at most 20 rules")


def case_validate_defaults():
    assert _validate_rules(None) == {"match": "all", "rules": []}
    assert _validate_rules({}) == {"match": "all", "rules": []}
    got = _validate_rules({"match": "ANY", "rules": [
        {"field": "total_spend", "op": ">=", "value": "100"},
        {"field": "last_spend_amount", "op": "<", "value": 5},
        {"field": "last_purchase_at", "op": "between", "value": [1, "2"]},
        {"field": "recent_spend", "op": ">", "value": 1},
        {"field": "recent_spend", "op": ">", "value": 1, "days": 99999},
        {"field": "status", "op": "==", "value": "ACTIVE"},
        {"field": "tag", "op": "not_has", "value": 7},
        {"field": "expires_at", "op": "within_next", "value": 3},
        {"field": "last_message_received_at", "op": "within_last", "value": "0.25"},
        {"field": "last_manual_message_at", "op": "between", "value": [0.25, "0.5"]},
        {"field": "unreplied", "op": "==", "value": "YES"},
        {"field": "last_online_at", "op": "within_last", "value": 0.5},
    ]})
    assert got == {"match": "any", "rules": [
        {"field": "total_spend", "op": ">=", "value": 100.0, "scope": "creator", "timeframe": "all"},
        {"field": "last_spend_amount", "op": "<", "value": 5.0, "scope": "creator"},
        {"field": "last_purchase_at", "op": "between", "value": [1.0, 2.0], "scope": "creator"},
        {"field": "recent_spend", "op": ">", "value": 1.0, "days": 30},
        {"field": "recent_spend", "op": ">", "value": 1.0, "days": 3650},
        {"field": "status", "op": "==", "value": "active"},
        {"field": "tag", "op": "not_has", "value": "7"},
        {"field": "expires_at", "op": "within_next", "value": 3.0},
        {"field": "last_message_received_at", "op": "within_last", "value": 0.25},
        {"field": "last_manual_message_at", "op": "between", "value": [0.25, 0.5]},
        {"field": "unreplied", "op": "==", "value": "yes"},
        {"field": "last_online_at", "op": "within_last", "value": 0.5},
    ]}, got
    assert R.fact_key({"field": "tips_spend", "scope": "org", "timeframe": "7d"}) == "tips_spend:org:7d"
    assert R.fact_key({"field": "last_spend_amount"}) == "last_spend_amount:creator"
    assert R.fact_key({"field": "last_ppv_purchased_at", "scope": "org"}) == "last_ppv_purchased_at:org"
    assert R.fact_key({"field": "last_tip_at"}) == "last_tip_at:creator"
    assert R.fact_key({"field": "sub_start", "scope": "org"}) == "sub_start"


def case_rule_readers():
    rs = lambda **kw: {"field": "recent_spend", "op": ">", "value": 1, **kw}  # noqa: E731
    assert R._windows_in_rules({"rules": [rs(), rs(days=-5), rs(days=99999), rs(days="x"),
                                          rs(days=7), {"field": "tag", "days": 5}]}) == {30, 1, 3650, 7}
    assert R._windows_in_rules({}) == set()
    assert R.uses_subscription_facts({"rules": [{"field": "idle_days"}]})
    assert not R.uses_subscription_facts({"rules": [{"field": "total_spend"}]})
    assert R.uses_ignored_ppvs({"rules": [{"field": "ignored_ppvs"}]})
    assert not R.uses_ignored_ppvs({"rules": [{"field": "has_messaged_us"}]})



def _rules(*rules, match="all") -> dict:
    return {"match": match, "rules": list(rules)}


def case_rules_refusal_table():
    import platforms
    money = [{"field": f, "op": ">=", "value": 1} for f in (
        "total_spend", "ppv_spend", "tips_spend", "subscription_spend", "highest_spend", "last_spend_amount",
        "lifetime_spend", "recent_spend")]
    money += [{"field": f, "op": "within_last", "value": 7} for f in (
        "last_purchase_at", "last_ppv_purchased_at", "last_tip_at", "idle_days")]
    rows = [(r, "platform_lacks:tip_ledger") for r in money] + [
        ({"field": "renew", "op": "==", "value": "on"}, "platform_lacks:renewal_state"),
        ({"field": "renew", "op": "!=", "value": "off"}, "platform_lacks:renewal_state"),
        ({"field": "expires_at", "op": "within_next", "value": 3}, "platform_lacks:renewal_state"),
        ({"field": "resubscribed_at", "op": "within_last", "value": 7}, "platform_lacks:return_detection"),
        ({"field": "status", "op": "==", "value": "expired"}, "platform_lacks:lapse_detection"),
        ({"field": "status", "op": "!=", "value": "active"}, "platform_lacks:lapse_detection"),
        ({"field": "status", "op": "!=", "value": "expired"}, "platform_lacks:lapse_detection"),
        ({"field": "status", "op": "==", "value": "active"}, None),
        ({"field": "sub_start", "op": "more_than", "value": 30}, "platform_lacks:subscribers:paid_start"),
        ({"field": "tag", "op": "has", "value": "vip"}, None),
        ({"field": "last_active_days", "op": "<=", "value": 7}, None),
        ({"field": "last_message_sent_at", "op": "within_last", "value": 7}, None),
        ({"field": "has_messaged_us", "op": "==", "value": "no"}, None),
        ({"field": "ignored_ppvs", "op": ">=", "value": 3}, "platform_lacks:purchase_linkage"),
        ({"field": "last_message_received_at", "op": "within_last", "value": 7}, None),
        ({"field": "last_manual_message_at", "op": "within_last", "value": 7}, None),
        ({"field": "unreplied", "op": "==", "value": "yes"}, None),
        ({"field": "last_online_at", "op": "within_last", "value": 1}, "platform_lacks:online_subscribers"),
    ]
    for rule, want in rows:
        assert R.rules_refusal(platforms.FANSLY, _rules(rule)) == want, (rule, want)
        assert R.rules_refusal(platforms.ONLYFANS, _rules(rule)) is None, rule
    ignored = _rules({"field": "ignored_ppvs", "op": ">=", "value": 3})
    assert R.rules_refusal(platforms.ONLYFANS, ignored) is None
    assert R.rules_refusal(platforms.FANVUE, ignored) is None
    assert R.rules_refusal(platforms.FANSLY, ignored) == "platform_lacks:purchase_linkage"
    assert R.rules_refusal(platforms.PRIVACY, ignored) == "platform_lacks:purchase_linkage"


def case_rules_refusal_names_the_first_refused_rule():
    import platforms
    tag = {"field": "tag", "op": "has", "value": "vip"}
    renew = {"field": "renew", "op": "==", "value": "on"}
    spend = {"field": "lifetime_spend", "op": ">", "value": 1}
    assert R.rules_refusal(platforms.FANSLY, _rules(tag, renew, spend)) == "platform_lacks:renewal_state"
    assert R.rules_refusal(platforms.FANSLY, _rules(tag, spend, renew, match="any")) == "platform_lacks:tip_ledger"
    assert R.rules_refusal(platforms.FANSLY, _rules()) is None
    assert R.rules_refusal(platforms.FANSLY, {}) is None
    assert R.rules_refusal(platforms.ONLYFANS, _rules(tag, renew, spend)) is None


def case_rules_refusal_keys_on_the_platforms_lacks():
    import dataclasses
    import platforms
    spend = _rules({"field": "lifetime_spend", "op": ">", "value": 1})
    renew = _rules({"field": "renew", "op": "==", "value": "on"})
    no_ledger_gap = dataclasses.replace(platforms.FANSLY, lacks=platforms.FANSLY.lacks - {platforms.Lack.TIP_LEDGER})
    assert R.rules_refusal(no_ledger_gap, spend) is None
    assert R.rules_refusal(no_ledger_gap, renew) == "platform_lacks:renewal_state"


def case_rules_refusal_classifies_every_field_and_refuses_the_rest():
    import dataclasses
    import platforms
    classified = R._CHAT_FIELDS | set(R._RULE_LACKS) | set(R._ANY_LACK_REASONS)
    assert R._FIELDS <= classified, sorted(R._FIELDS - classified)
    for field in R._FIELDS - R._CHAT_FIELDS:
        rule = _rules({"field": field, "op": "!=", "value": "x"})
        assert R.rules_refusal(platforms.FANSLY, rule), field
        assert R.rules_refusal(platforms.ONLYFANS, rule) is None, field
    new = _rules({"field": "fan_country", "op": "==", "value": "SI"})
    assert R.rules_refusal(platforms.FANSLY, new) == R.UNKNOWN_FIELD == "platform_lacks:rules:unknown_field"
    assert R.rules_refusal(platforms.ONLYFANS, new) is None
    one_lack = dataclasses.replace(platforms.FANSLY, lacks=frozenset({platforms.Lack.FOCUS}))
    sub_start = _rules({"field": "sub_start", "op": "more_than", "value": 30})
    assert R.rules_refusal(one_lack, sub_start) == "platform_lacks:subscribers:paid_start"
    assert R.rules_refusal(one_lack, _rules({"field": "renew", "op": "==", "value": "on"})) is None


_harness.run()
