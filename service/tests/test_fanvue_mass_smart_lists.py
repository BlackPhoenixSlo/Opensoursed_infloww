#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
from itertools import count
from unittest.mock import patch

from test_fanvue_mass_message import (  # noqa: E402
    A, FAKE, FAN, FAN2, _GONE, _INCOMPLETE, _SEND, _SEND_BRANCH, _alias, _digest, _grant, _harness, _ledger, _list, _listed,
    _no_side_effects, _post, _posts, _route, _run, _runs, _wire, _writes,
)

import fanvue_backend  # noqa: E402
import mass_queue_api  # noqa: E402
import mass_queue_decide  # noqa: E402
from fake_fanvue import _uuid  # noqa: E402

_DYN = count(0x900)
_NON_RENEWING = "/v1/chats/lists/smart/non_renewing"
_NO_DYNAMIC = "platform_lacks:dynamic_lists"
_BOOM = (502, {"upstream_status": 500, "upstream_body": "upstream_error", "message": "Fanvue returned an error"})


def _smart(slug: str, *members: str) -> str:
    FAKE.creators[A].smart_lists[slug] = list(members)
    return slug


def _dynamic(*members: str) -> str:
    key = _uuid(0xE, next(_DYN))
    FAKE.add_dynamic_list(A, key, f"dyn {key[-4:]}", members)
    return key


def _dyn_alias(key: str) -> str:
    return str(next(r["id"] for r in fanvue_backend.get_client(A)._dynamic_rows() if r["name"] == f"dyn {key[-4:]}"))


def _sent_body(start: int) -> dict:
    posts = _posts(start)
    assert len(posts) == 1 and len(_writes(start)) == 1, _writes(start)
    assert _ledger()[-1][1] == "sent" and _digest(_ledger()[-1][0]) == hashlib.sha256(posts[0]["body"]).hexdigest()
    return json.loads(posts[0]["body"])


def _pages(path: str, edit):
    real = FAKE.handle

    def handle(method, url, **kw):
        answer = real(method, url, **kw)
        if method == "GET" and url.split("?")[0].endswith(path) and answer.status_code == 200:
            page = answer.json()
            edit(page)
            answer.content = json.dumps(page).encode()
        return answer
    return patch.object(FAKE, "handle", handle)


async def case_excluding_non_renewing_and_a_dynamic_list_drops_their_members_and_reaches_the_fake_by_kind():
    key, dyn = _list(FAN), _dynamic(FAN2)
    env = _grant(key, FAN)
    drops = [_alias("list", _smart("non_renewing", FAN)), _dyn_alias(dyn)]
    start, ledger = len(FAKE.requests), len(_ledger())
    assert await _run(_listed(key, excluded_user_lists=drops), env) == ("skipped", f"{_SEND_BRANCH}:audience_empty")
    nobody = mass_queue_decide.nobody_left_refusal(0, 0)
    assert _post(_route(key, require_recipients=True, excluded_user_lists=drops), env, "op-nr-all") == (422, nobody)
    assert _writes(start) == [] and [st for _op, st in _ledger()[ledger:]] == ["refused"], _ledger()[ledger:]
    _smart("non_renewing", FAN2)
    for via in ("runner", "route"):
        start = len(FAKE.requests)
        extra = {"text": f"hey nr {via}", "excluded_user_lists": drops}
        if via == "runner":
            assert (got := await _run(_listed(key, **extra), env)) == ("ok", None), got
        else:
            status, out = _post(_route(key, **extra), env, "op-nr")
            assert status == 200 and out["success"] is True, out
        assert _sent_body(start) == {**_wire(key, f"hey nr {via}"), "excludedLists": {
            "smartListIds": ["non_renewing"], "dynamicSmartListUuids": [dyn]}}
        mass = FAKE.creators[A].masses[-1]
        assert FAKE.mass_recipients[mass["uuid"]] == [FAN]
        assert mass["excludedLists"]["smartListIds"] == ["non_renewing"], mass["excludedLists"]
    _smart("non_renewing")


def case_a_smart_or_dynamic_exclude_changed_after_its_read_refuses_audience_changed_before_the_post():
    for kind in ("smart", "dynamic"):
        key = _list(FAN)
        drop = _smart("non_renewing", FAN2) if kind == "smart" else _dynamic(FAN2)
        members = (FAKE.creators[A].smart_lists["non_renewing"] if kind == "smart"
                   else FAKE.creators[A].dynamic_lists[drop]["members"])
        env, start, real, calls = _grant(key, FAN), len(FAKE.requests), mass_queue_api._resolve_audience, []

        async def resolve(aid, body):
            calls.append(aid)
            if len(calls) > 1 and FAN not in members:
                members.append(FAN)
            return await real(aid, body)
        with patch.object(mass_queue_api, "_resolve_audience", resolve):
            alias = _alias("list", drop) if kind == "smart" else _dyn_alias(drop)
            got = _post(_route(key, text=f"moved {kind}", excluded_user_lists=[alias]), env,
                        f"op-moved-{kind}")
        assert got == (501, f"{_SEND_BRANCH}:audience_changed"), (kind, got)
        assert len(calls) == 2 and _posts(start) == [] and _ledger()[-1][1] == "refused", (calls, _ledger()[-1])
    _smart("non_renewing")


async def case_an_incomplete_failed_or_gone_smart_or_dynamic_exclude_refuses_before_any_write():
    key = _list(FAN)
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    smart = [_alias("list", _smart("non_renewing", FAN2))]
    with _pages(_NON_RENEWING, lambda page: page.pop("nextCursor")):
        assert await _run(_listed(key, excluded_user_lists=smart), env) == ("skipped", _INCOMPLETE)
        assert _post(_route(key, excluded_user_lists=smart), env, "op-nr-partial") == (501, _INCOMPLETE)
    dyn = _dynamic(FAN2)
    FAKE.creators[A].dynamic_lists[dyn]["unavailable"] = True
    got = _post(_route(key, excluded_user_lists=[_dyn_alias(dyn)]), env, "op-dyn-unavailable")
    assert got == (503, {"upstream_status": 200, "upstream_body": "dynamic_list_unavailable",
                         "message": "Couldn't read the whole list on Fanvue. Try again."}), got
    gone = _dynamic(FAN2)
    alias = _dyn_alias(gone)
    assert _post(_route(key, text="warm", excluded_user_lists=[alias]), env, "op-dyn-warm")[0] == 200
    start, ledger = len(FAKE.requests), len(_ledger())
    del FAKE.creators[A].dynamic_lists[gone]
    assert await _run(_listed(key, excluded_user_lists=[alias]), env) == ("skipped", _GONE)
    assert _post(_route(key, excluded_user_lists=[alias]), env, "op-dyn-gone") == (501, _GONE)
    assert _writes(start) == [] and mass_queue_api._send_keys == {} and _ledger()[ledger:] == []
    FAKE.fail(500, {"error": "boom"}, path=_NON_RENEWING, times=4)
    got = _post(_route(key, excluded_user_lists=smart), env, "op-nr-failed")
    assert got == _BOOM and _writes(start) == [], (got, _writes(start))
    FAKE._fails.clear()
    _smart("non_renewing")


async def case_a_smart_or_dynamic_include_needs_its_list_grant_and_one_granted_member():
    dyn = _dynamic(FAN)
    for ref, field in ((_smart("subscribers", FAN), "smartListIds"), (dyn, "dynamicSmartListUuids")):
        alias = _alias("list", ref) if field == "smartListIds" else _dyn_alias(ref)
        list_grant = f"{A}:send_mass_message:list={alias}"
        fan_grant = f"{A}:send_mass_message:fan={_alias('fan', FAN)}"
        payload = {"text": f"hey {field}", "user_lists": [alias]}
        start, ledger = len(FAKE.requests), len(_ledger())
        for env in ({"PLATFORM_LIVE_CHECK": fan_grant}, {"PLATFORM_LIVE_CHECK": list_grant}):
            assert _post(payload, env, f"op-ungranted-{field}-{len(env['PLATFORM_LIVE_CHECK'])}") == (501, _SEND)
            assert await _run({**payload, "exclude_replied_hours": 0, "exclude_inbound_hours": 0}, env) == (
                "skipped", _SEND)
        both = {"PLATFORM_LIVE_CHECK": f"{list_grant},{fan_grant}"}
        members = (FAKE.creators[A].smart_lists["subscribers"] if field == "smartListIds"
                   else FAKE.creators[A].dynamic_lists[dyn]["members"])
        members.append(FAN2)
        assert _post(payload, both, f"op-two-{field}") == (501, _SEND)
        assert _writes(start) == [] and len(_ledger()) == ledger, _ledger()[ledger:]
        members.remove(FAN2)
        start = len(FAKE.requests)
        status, out = _post(payload, both, f"op-include-{field}")
        assert status == 200 and out["success"] is True, out
        assert _sent_body(start) == {"text": f"hey {field}", "includedLists": {field: [ref]}}
        assert FAKE.mass_recipients[FAKE.creators[A].masses[-1]["uuid"]] == [FAN]
    _no_side_effects(len(FAKE.requests), len(_ledger()))
    _smart("subscribers")


async def case_a_forbidden_dynamic_member_read_refuses_by_name_on_the_route_and_the_runner_before_any_write():
    key, dyn = _list(FAN), _dynamic(FAN2)
    alias, members = _dyn_alias(dyn), f"/v1/chats/lists/dynamic/{dyn}/members"
    env, start, ledger, runs = _grant(key, FAN), len(FAKE.requests), len(_ledger()), await _runs()
    FAKE.fail(403, {"error": "FORBIDDEN"}, path=members)
    assert (got := _post(_route(key, excluded_user_lists=[alias]), env, "op-dyn-403")) == (501, _NO_DYNAMIC), got
    FAKE.fail(403, {"error": "FORBIDDEN"}, path=members)
    assert (got := await _run(_listed(key, excluded_user_lists=[alias]), env)) == ("skipped", _NO_DYNAMIC), got
    assert [r["path"] for r in FAKE.requests[start:]].count(members) == 2, FAKE.requests[start:]
    _no_side_effects(start, ledger)
    assert await _runs() == runs


def case_a_completed_anchor_replays_its_stored_result_before_any_fanvue_read():
    key, dyn = _list(FAN), _dynamic(FAN2)
    env, body = _grant(key, FAN), _route(key, text="replay", excluded_user_lists=[_dyn_alias(dyn)])
    first = _post(body, env, "op-replay-dyn")
    assert first[0] == 200 and first[1]["success"] is True, first
    FAKE.fail(500, {"error": "boom"}, path=f"/v1/chats/lists/dynamic/{dyn}/members", times=4)
    start, ledger = len(FAKE.requests), len(_ledger())
    again = _post(body, env, "op-replay-dyn")
    assert again == first, (again, first, FAKE.requests[start:])
    assert FAKE.requests[start:] == [] and len(_ledger()) == ledger, FAKE.requests[start:]
    assert (got := _post(body, env, "op-replay-dyn-new")) == _BOOM, got
    FAKE._fails.clear()


if __name__ == "__main__":
    _harness.run()
