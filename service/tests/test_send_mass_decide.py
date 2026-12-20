#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first (binds a temp DB; this file never touches it)

import json  # noqa: E402
from dataclasses import replace  # noqa: E402

from audience_include import AudiencePolicy  # noqa: E402
from automations import send_mass_decide as smd  # noqa: E402
from automations.send_mass_decide import Funnel, Plan, Skip  # noqa: E402
from side_effect_gate import BROADCAST_REFUSALS, broadcast_branch_refusal, scheduled_for_ms  # noqa: E402

F = Funnel(id=3, opening_message="How many strokes? 😈")
NO_OPENER = Funnel(id=4, opening_message=None)


def plan(payload, *, funnel=F, resolved, opener=()):
    return smd.plan(payload, funnel=funnel, resolved=resolved,
                    list_ids=smd.list_ids_of(payload)[0], opener_media=list(opener))


def R(included, excluded=(), answered=None) -> dict:
    out = {"included_users": list(included), "excluded_users": list(excluded)}
    if answered is not None:
        out["skipped_funnel_responders"] = answered
    return out


def _table(rows, fn) -> None:
    bad = []
    for rid, args, want in rows:
        got = fn(*args)
        if got != want:
            bad.append(f"{rid}: {got!r} != {want!r}")
    assert not bad, "\n".join(bad)


def case_seed_table():
    _table([
        ("list ∪ explicit, explicit first",
         ({"included_users": [1, 2]}, [3, 4], []), ([1, 2, 3, 4], [])),
        ("dups kept for plan to drop",
         ({"included_users": [1, 2]}, [2, 3], []), ([1, 2, 2, 3], [])),
        ("fan_ids alias", ({"fan_ids": ["5"]}, [], []), ([5], [])),
        ("excludes + exclude-list members",
         ({"excluded_users": [9]}, [], [8, 9]), ([], [9, 8, 9])),
        ("empty", ({}, [], []), ([], [])),
    ], smd.seed)
    assert smd.list_ids_of({"list_ids": [7, "x"], "exclude_list_ids": ["4"]}) == ([7], [4])


def case_plan_audience_table():
    def go(payload, resolved):
        p = plan(payload, resolved=resolved)
        return p if isinstance(p, Skip) else p.recipients
    _table([
        ("dedupe keeps first-seen order", ({}, R([3, 1, 3, 2, 1])), [3, 1, 2]),
        ("exclusions win", ({}, R([1, 2, 3], [2])), [1, 3]),
        ("all excluded -> empty audience", ({}, R([1, 2], [1, 2])), Skip("empty_audience")),
        ("empty audience -> no send", ({}, R([])), Skip("empty_audience")),
        ("OF list names are an audience", ({"user_lists": ["fans"]}, R([])), []),
        ("online_only is an audience", ({"online_only": 1}, R([])), []),
        ("filters dict is an audience", ({"filters": {"online": 1}}, R([])), []),
        ("filters non-dict is not", ({"filters": "online"}, R([])), Skip("empty_audience")),
    ], go)
    p = plan({"excluded_user_lists": ["Mass_Exclude"]},
             resolved=R([1, 2], [2, 9], answered=[7]))
    assert p.excl_set == frozenset({2, 9}) and p.skipped_answered == [7], p
    assert p.excluded_user_lists == ["Mass_Exclude"] and not p.is_list_audience, p


def case_plan_text_table():
    def go(payload, funnel, resolved):
        p = plan(payload, funnel=funnel, resolved=resolved)
        return p if isinstance(p, Skip) else (p.text, p.funnel_id)
    _table([
        ("funnel opener", ({}, F, R([1])), ("How many strokes? 😈", 3)),
        ("payload text beats the opener", ({"text": "hi"}, F, R([1])), ("hi", 3)),
        ("text without a funnel", ({"text": "hi"}, None, R([1])), ("hi", None)),
        ("no text at all", ({}, None, R([1])), Skip("no_text")),
        ("funnel with no opener text", ({}, NO_OPENER, R([1])), Skip("no_text")),
        ("no_text checked before the audience", ({}, None, R([])), Skip("no_text")),
    ], go)


def case_opener_table():
    def go(payload, funnel, opener):
        p = plan(payload, funnel=funnel, resolved=R([1]), opener=opener)
        return (p.media_files, p.previews, p.price)
    _table([
        ("funnel send, opener mapped", ({}, F, [11, 12]), ([11, 12], [], 0)),
        ("funnel without opener media sends none", ({}, F, []), ([], [], 0)),
        ("payload previews kept with opener media", ({"previews": [5]}, F, [11]), ([11], [5], 0)),
        ("explicit media beats the opener",
         ({"media_files": ["7"], "price": 5}, F, [11]), ([7], [], 5)),
        ("no funnel: no opener media", ({"text": "hi"}, None, [11]), ([], [], 0)),
    ], go)


def case_opener_media_of():
    _table([
        ("ids", ("[1, \"2\"]",), [1, 2]),
        ("None", (None,), []),
        ("bad json", ("{nope",), []),
        ("not a list", ("{\"a\": 1}",), []),
    ], smd.opener_media_of)


def case_audience_filter_shape():
    p = plan({"user_lists": ["fans"], "list_ids": [7]}, resolved=R([1, 2], [9, 3]))
    assert isinstance(p, Plan), p
    p = replace(p, recipients=[1], excluded_user_lists=["x", 5])
    raw = smd.audience_filter(p, ref=41, fence=True)
    assert list(json.loads(raw)) == ["user_lists", "included_users", "excluded_users",
                                     "list_ids", "ref", "excluded_user_lists", "fence",
                                     "online", "filters", "auto_exclude_list",
                                     "unresolved_exclude_lists"], raw
    assert json.loads(raw) == {"user_lists": ["fans"], "included_users": [1],
                               "excluded_users": [3, 9], "list_ids": [7], "ref": "41",
                               "excluded_user_lists": ["x", 5], "fence": True,
                               "online": False, "filters": False,
                               "auto_exclude_list": None,
                               "unresolved_exclude_lists": ["x", 5]}, raw
    af = json.loads(smd.audience_filter(p, ref=None, fence=False, auto_exclude=5))
    assert (af["auto_exclude_list"], af["unresolved_exclude_lists"]) == (5, ["x"]), af
    assert json.loads(smd.audience_filter(p, ref=None, fence=False))["ref"] is None
    af = json.loads(smd.audience_filter(replace(p, online_only=True), ref=None, fence=False))
    assert (af["online"], af["filters"]) == (True, False), af
    af = json.loads(smd.audience_filter(replace(p, filters={"online": 1}), ref=None, fence=False))
    assert (af["online"], af["filters"]) == (False, True), af


def case_echoed_of_table():
    _table([
        ("queue object, no messages", ({"id": 1},), []),
        ("not a dict", (None,), []),
        ("userId/id", ({"messages": [{"userId": 5, "id": 50}]},), [(5, 50)]),
        ("aliases", ({"messages": [{"toUserId": "6", "messageId": "60"},
                                   {"recipientId": 7, "id": 70}]},), [(6, 60), (7, 70)]),
        ("malformed dropped, order kept",
         ({"messages": ["x", {"userId": 1}, {"userId": "a", "id": 2}, {"userId": 8, "id": 80}]},),
         [(8, 80)]),
    ], smd.echoed_of)


def case_dry_run_table():
    _table([
        ("flag", ({"dry_run": True},), True),
        ("truthy", ({"dry_run": 1},), True),
        ("absent", ({},), False),
        ("false", ({"dry_run": False},), False),
    ], smd.is_dry_run)
    lst = plan({"text": "hi", "user_lists": ["7"]}, resolved=R([], [9, 3]))
    exp = plan({"text": "hi"}, resolved=R([1, 2, 3], [3]))
    exl = plan({"text": "hi", "excluded_user_lists": [5]}, resolved=R([1, 2]))
    onl = plan({"text": "hi", "online_only": True}, resolved=R([]))
    flt = plan({"text": "hi", "filters": {"online": 1}}, resolved=R([]))
    ok = {"status": "ok", "dry_run": True, "sent": 0}
    _table([
        ("explicit = recipients", (exp,),
         {**ok, "would_send": [1, 2], "would_send_count": 2, "audience": "explicit"}),
        ("explicit + OF exclude lists refuses", (exl,),
         {**ok, "would_send": None, "would_send_count": None, "audience": "explicit",
          "reason": "excluded_lists_unresolved"}),
        ("online refuses", (onl,),
         {**ok, "would_send": None, "would_send_count": None, "audience": "list",
          "reason": "online_or_filtered"}),
        ("filters refuse", (flt,),
         {**ok, "would_send": None, "would_send_count": None, "audience": "list",
          "reason": "online_or_filtered"}),
        ("list never read", (lst,),
         {**ok, "would_send": None, "would_send_count": None, "audience": "list",
          "reason": "list_audience"}),
    ], smd.dry_run_result)


def pol(mode, *, paused=False, healthy=True) -> AudiencePolicy:
    return AudiencePolicy(mode=mode, configured_mode=mode, list_id=1, of_list_id=None,
                          member_ids=frozenset(), synced_at=None, healthy=healthy,
                          paused=paused, reason=None)


ONE = {"text": "hi", "user_lists": ["123456"]}
SEND = "platform_lacks:send_mass_message:"
SCHED = "platform_lacks:schedule_mass_message:"
UNSEND = "platform_lacks:unsend_mass_message"


def send_branch(args, policy):
    return broadcast_branch_refusal(args, policy, method="send_mass_message")


def schedule_branch(args, policy):
    return broadcast_branch_refusal(args, policy, method="schedule_mass_message")


BRANCH_ROWS = [
    ("eligible, string id", ({**ONE}, None), None),
    ("eligible, int id", ({"text": "hi", "user_lists": [123456]}, None), None),
    ("eligible, policy off", ({**ONE}, pol("off")), None),
    ("eligible, shadow policy", ({**ONE}, pol("shadow")), None),
    ("enforce paused keeps AudienceHalt", ({**ONE}, pol("enforce", paused=True)), None),
    ("enforce unhealthy keeps AudienceHalt", ({**ONE}, pol("enforce", healthy=False)), None),
    ("enforce", ({**ONE}, pol("enforce")), SEND + "autofence"),
    ("no list", ({"text": "hi"}, None), SEND + "audience_lists"),
    ("empty lists", ({"text": "hi", "user_lists": []}, None), SEND + "audience_lists"),
    ("None lists", ({"text": "hi", "user_lists": None}, None), SEND + "audience_lists"),
    ("two lists", ({"text": "hi", "user_lists": ["1", "2"]}, None), SEND + "audience_lists"),
    ("built-in list name", ({"text": "hi", "user_lists": ["fans"]}, None), SEND + "audience_lists"),
    ("bool is not an id", ({"text": "hi", "user_lists": [True]}, None), SEND + "audience_lists"),
    ("bare string, not a list", ({"text": "hi", "user_lists": "123456"}, None), SEND + "audience_lists"),
    ("explicit fans", ({**ONE, "included_users": [5]}, None), SEND + "recipients"),
    ("fan_ids alias", ({**ONE, "fan_ids": ["5"]}, None), SEND + "recipients"),
    ("route user_ids", ({**ONE, "user_ids": [5]}, None), SEND + "recipients"),
    ("local list id", ({**ONE, "list_ids": [7]}, None), SEND + "recipients"),
    ("recent chat hours", ({**ONE, "recent_chat_hours": 2}, None), SEND + "recipients"),
    ("recent chat limit", ({**ONE, "recent_chat_limit": 5}, None), SEND + "recipients"),
    ("unread", ({**ONE, "unread_limit": 3}, None), SEND + "recipients"),
    ("all-excluded fans still refuse",
     ({**ONE, "included_users": [5], "excluded_users": [5]}, None), SEND + "recipients"),
    ("exclude users", ({**ONE, "excluded_users": [9]}, None), SEND + "exclude_lists"),
    ("exclude lists", ({**ONE, "excluded_user_lists": ["8"]}, None), SEND + "exclude_lists"),
    ("local exclude list id", ({**ONE, "exclude_list_ids": [4]}, None), SEND + "exclude_lists"),
    ("built-in exclude name", ({**ONE, "excluded_user_lists": ["fans"]}, None), SEND + "audience_lists"),
    ("online only", ({**ONE, "online_only": True}, None), SEND + "filters"),
    ("filters dict", ({**ONE, "filters": {"online": 1}}, None), SEND + "filters"),
    ("filters non-dict", ({**ONE, "filters": "online"}, None), SEND + "filters"),
    ("min spent", ({**ONE, "min_total_spent": 5}, None), SEND + "filters"),
    ("min tipped", ({**ONE, "min_tipped": 1.5}, None), SEND + "filters"),
    ("subscribed over", ({**ONE, "subscribed_over_days": 30}, None), SEND + "filters"),
    ("expired over", ({**ONE, "expired_over_days": 7}, None), SEND + "filters"),
    ("price", ({**ONE, "price": 5}, None), SEND + "media"),
    ("media", ({**ONE, "media_files": [11]}, None), SEND + "media"),
    ("media folder", ({**ONE, "media_folder_id": 5}, None), SEND + "media"),
    ("previews", ({**ONE, "previews": [11]}, None), SEND + "media"),
    ("funnel id", ({**ONE, "funnel_id": 3}, None), SEND + "funnel"),
    ("funnel name", ({**ONE, "funnel_name": "opener"}, None), SEND + "funnel"),
    ("funnel alias", ({**ONE, "funnel": "opener"}, None), SEND + "funnel"),
    ("locked text", ({**ONE, "locked_text": True}, None), SEND + "extras"),
    ("tags", ({**ONE, "tagged_users": [2]}, None), SEND + "extras"),
    ("giphy", ({**ONE, "giphy_id": "g1"}, None), SEND + "extras"),
    ("auto unsend", ({**ONE, "unsend_after_hours": 2}, None), UNSEND),
]
SCHEDULED = "2030-01-01T00:00:00+00:00"
SCHED_ROWS = [(f"scheduled, {rid}", ({**args, "scheduled_date": SCHEDULED}, policy),
               want.replace(SEND, SCHED) if want else want)
              for rid, (args, policy), want in BRANCH_ROWS] + [
    ("missing date", ({**ONE}, None), SCHED + "scheduled_date"),
    ("branch without a date stays on schedule", ({**ONE, "price": 5}, None), SCHED + "media"),
    ("save for later", ({**ONE, "save_for_later": True}, None), SCHED + "save_for_later"),
    ("save for later with a date", ({**ONE, "save_for_later": True, "scheduled_date": SCHEDULED}, None),
     SCHED + "save_for_later"),
    ("unparseable date", ({**ONE, "scheduled_date": "tomorrow"}, None), SCHED + "scheduled_date"),
    ("past date", ({**ONE, "scheduled_date": "2000-01-01T00:00:00+00:00"}, None), SCHED + "scheduled_date"),
    ("date not a string", ({**ONE, "scheduled_date": 1893456000000}, None), SCHED + "scheduled_date"),
    ("app toISOString date", ({**ONE, "scheduled_date": "2030-01-01T00:00:00.000Z"}, None), None),
    ("branch beats a bad date", ({**ONE, "price": 5, "scheduled_date": "tomorrow"}, None), SCHED + "media"),
    ("bad date beats auto unsend", ({**ONE, "unsend_after_hours": 2, "scheduled_date": "tomorrow"}, None),
     SCHED + "scheduled_date"),
]


def case_broadcast_branch_table():
    _table(BRANCH_ROWS, send_branch)


def case_broadcast_schedule_method_table():
    _table(SCHED_ROWS, schedule_branch)


def case_built_in_exclude_refused_even_where_exclude_lists_are_allowed():
    allowed = frozenset({"exclude_lists"})
    for excl, want in ((["8"], None), ([8], None), (["fans"], SEND + "audience_lists"),
                       (["8", "Following"], SEND + "audience_lists")):
        for fan_ids in (False, True):
            args = {"text": "hi", "fan_ids": [5]} if fan_ids else {**ONE}
            got = broadcast_branch_refusal({**args, "excluded_user_lists": excl}, None,
                                           method="send_mass_message", allowed=allowed, fan_ids=fan_ids)
            assert got == want, (excl, fan_ids, got)


def case_scheduled_for_ms_table():
    _table([
        ("utc offset", ("2030-01-01T00:00:00+00:00",), 1893456000000),
        ("Z with ms", ("2030-01-01T00:00:00.123Z",), 1893456000123),
        ("other offset", ("2030-01-01T02:00:00+02:00",), 1893456000000),
        ("past", ("2000-01-01T00:00:00Z",), None),
        ("garbage", ("tomorrow",), None),
        ("empty", ("",), None),
        ("None", (None,), None),
    ], scheduled_for_ms)


def case_broadcast_tables_cover_every_reason():
    got = ({send_branch(*args) for _, args, _ in BRANCH_ROWS}
           | {schedule_branch(*args) for _, args, _ in SCHED_ROWS}) - {None}
    assert got == BROADCAST_REFUSALS | {UNSEND}, sorted(got ^ (BROADCAST_REFUSALS | {UNSEND}))


def case_broadcast_empty_values_are_absent():
    empty = {"included_users": [], "fan_ids": None, "user_ids": [], "list_ids": [],
             "recent_chat_hours": None, "recent_chat_limit": 0, "unread_limit": None,
             "excluded_users": [], "excluded_user_lists": [], "exclude_list_ids": [],
             "online_only": False, "filters": {}, "min_total_spent": None, "min_tipped": 0,
             "subscribed_over_days": None, "expired_over_days": None,
             "price": 0, "media_files": [], "media_folder_id": None, "previews": [], "funnel_id": None,
             "funnel_name": "", "funnel": None, "locked_text": False, "tagged_users": [],
             "giphy_id": None, "unsend_after_hours": None, "scheduled_date": None,
             "save_for_later": False}
    assert send_branch({**ONE, **empty}, pol("off")) is None


def case_broadcast_first_hit_order_table():
    _table([
        ("no list beats fans", ({"text": "hi", "included_users": [5], "price": 5}, pol("enforce")),
         SEND + "audience_lists"),
        ("recipients beat excludes", ({**ONE, "unread_limit": 3, "excluded_users": [9]}, None),
         SEND + "recipients"),
        ("excludes beat filters", ({**ONE, "excluded_user_lists": ["8"], "online_only": True}, None),
         SEND + "exclude_lists"),
        ("filters beat media", ({**ONE, "min_tipped": 2, "media_files": [1]}, None), SEND + "filters"),
        ("media beats funnel", ({**ONE, "price": 5, "funnel_id": 3}, None), SEND + "media"),
        ("funnel beats extras", ({**ONE, "funnel_id": 3, "giphy_id": "g"}, None), SEND + "funnel"),
        ("extras beat autofence", ({**ONE, "tagged_users": [2]}, pol("enforce")), SEND + "extras"),
        ("autofence beats auto unsend", ({**ONE, "unsend_after_hours": 2}, pol("enforce")),
         SEND + "autofence"),
    ], send_branch)


_harness.run()
