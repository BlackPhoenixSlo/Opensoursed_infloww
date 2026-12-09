#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_list_writes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fanvue_lists import list_ref  # noqa: E402
from fake_fanvue import FakeFanvue, _Response, _uuid  # noqa: E402
from fanvue_client import FanvueUnsupported  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from side_effect_gate import classify, method_reason  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402,F401

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN_A, FAN_B = _uuid(0xF, 0x61), _uuid(0xF, 0x62)
REASON = "platform_lacks:delete_list"
SMART = "platform_lacks:smart_list_write"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
FAKE.add_fan(A, FAN_A, "list_fan_a", "List Fan A")
FAKE.add_fan(A, FAN_B, "list_fan_b", "List Fan B")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_lister", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_lister", "password": "pw"}).status_code == 200
H = {"X-Account-Id": A}


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _grant(list_id: int, *fans: str):
    value = ",".join([f"{A}:delete_list:list={list_id}", *(f"{A}:send_message:fan={_fan(f)}" for f in fans)])
    return patch.dict(os.environ, {gate.LIVE_CHECK_ENV: value})


def _no_grant():
    return patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""})


def _list(*members: str) -> tuple[int, str]:
    key = str(uuid.uuid4())
    FAKE.add_custom_list(A, key, f"seg-{key[:8]}", datetime.now(timezone.utc), members)
    return fanvue_ids.to_alias(A, "list", key), key


def _writes(start: int) -> list[tuple]:
    return [(c[0], c[1]) for c in FAKE.calls[start:] if c[0] != "GET"]


def _members(list_id: int) -> set[int]:
    r = _http.get(f"/api/of/v2/lists/{list_id}/users", headers=H, params={"limit": 50})
    assert r.status_code == 200, r.text
    return {u["id"] for u in r.json()}


def case_every_list_write_but_delete_is_built_and_delete_is_a_live_check():
    client = fanvue_backend.Shim
    for name in ("create_list", "rename_list", "add_user_to_list", "add_users_to_lists", "remove_user_from_list"):
        assert classify(client, name)[0] == "built", (name, classify(client, name))
    assert classify(client, "delete_list")[0] == "live_check" and method_reason(client, "delete_list") == REASON


def case_create_rename_add_bulk_add_and_remove_change_the_fake_and_read_back():
    r = _http.post("/api/of/v2/lists", headers=H, json={"name": "Proof list"})
    assert r.status_code == 200, r.text
    lid = r.json()["id"]
    key = fanvue_ids.to_uuid(A, "list", lid)
    assert FAKE.creators[A].custom_lists[key]["name"] == "Proof list"
    assert any(row["id"] == lid and row["name"] == "Proof list"
               for row in _http.get("/api/of/v2/lists", headers=H, params={"limit": 50}).json()["list"])

    r = _http.patch(f"/api/of/v2/lists/{lid}", headers=H, json={"name": "Proof renamed"})
    assert r.status_code == 200, r.text
    assert FAKE.creators[A].custom_lists[key]["name"] == "Proof renamed"
    assert _http.get(f"/api/of/v2/lists/{lid}", headers=H).json()["name"] == "Proof renamed"

    r = _http.post(f"/api/of/v2/lists/{lid}/users/{_fan(FAN_A)}", headers=H)
    assert r.status_code == 200 and r.json() == {"success": True}, r.text
    assert _members(lid) == {_fan(FAN_A)}

    r = _http.post("/api/of/v2/lists/users", headers=H, json={str(lid): [_fan(FAN_A), _fan(FAN_B)]})
    assert r.status_code == 200, r.text
    assert r.json() == {str(lid): [_fan(FAN_A), _fan(FAN_B)]}, r.json()
    assert FAKE.creators[A].custom_lists[key]["members"] == [FAN_A, FAN_B]
    assert _members(lid) == {_fan(FAN_A), _fan(FAN_B)}

    r = _http.delete(f"/api/of/v2/lists/{lid}/users/{_fan(FAN_A)}", headers=H)
    assert r.status_code == 200, r.text
    assert _members(lid) == {_fan(FAN_B)}
    assert _http.get(f"/api/of/v2/lists/{lid}", headers=H).json()["usersCount"] == 1


def case_a_short_bulk_count_is_settled_by_one_membership_read():
    lid, key = _list()
    c = FAKE.client(A)
    assert c.add_users_to_lists({str(lid): [_fan(FAN_A), _fan(FAN_B)]}) == {str(lid): [_fan(FAN_A), _fan(FAN_B)]}
    many = [_fan(FAN_A)] + [_fan(_uuid(0x6, i)) for i in range(1, 101)]
    for u in many[1:]:
        FAKE.add_fan(A, fanvue_ids.to_uuid(A, "fan", u), f"bulk_{u}", "Bulk")
    start = len(FAKE.calls)
    got = c.add_users_to_lists({str(lid): many})
    posts = [x for x in FAKE.calls[start:] if x[0] == "POST"]
    assert [len(p[2]["userUuids"]) for p in posts] == [100, 1], posts
    assert got == {str(lid): many}, got
    walk = [x[3].get("cursor") for x in FAKE.calls[start:] if x[0] == "GET"]
    assert walk == [None, "50", "100"], walk
    assert len(FAKE.creators[A].custom_lists[key]["members"]) == 102


def case_an_ungranted_delete_answers_501_with_zero_fake_writes():
    lid, key = _list(FAN_A)
    for env in (_no_grant(), patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:delete_list:list={lid + 1}"})):
        start = len(FAKE.calls)
        with env:
            r = _http.delete(f"/api/of/v2/lists/{lid}", headers=H)
        assert r.status_code == 501 and r.json()["detail"] == REASON, r.text
        assert FAKE.calls[start:] == [] and key in FAKE.creators[A].custom_lists


def case_a_granted_delete_refuses_a_list_holding_a_second_fan():
    for granted in ((FAN_A,), ()):
        lid, key = _list(FAN_A, FAN_B)
        start = len(FAKE.calls)
        with _grant(lid, *granted):
            r = _http.delete(f"/api/of/v2/lists/{lid}", headers=H)
        assert r.status_code == 501, (granted, r.text)
        assert _writes(start) == [] and key in FAKE.creators[A].custom_lists, (granted, _writes(start))


def case_a_granted_delete_of_an_empty_or_granted_only_list_deletes_once():
    for members in ((), (FAN_A,)):
        lid, key = _list(*members)
        start = len(FAKE.calls)
        with _grant(lid, FAN_A):
            r = _http.delete(f"/api/of/v2/lists/{lid}", headers=H)
        assert r.status_code == 200 and r.json() == {"success": True}, (members, r.text)
        assert _writes(start) == [("DELETE", f"/v1/chats/lists/custom/{key}")], _writes(start)
        assert key not in FAKE.creators[A].custom_lists


def case_smart_list_writes_refuse_before_any_request():
    smart = fanvue_ids.to_alias(A, "list", "subscribers")
    for method, path, body in (("PATCH", f"/api/of/v2/lists/{smart}", {"name": "x"}),
                               ("POST", f"/api/of/v2/lists/{smart}/users/{_fan(FAN_A)}", None),
                               ("DELETE", f"/api/of/v2/lists/{smart}/users/{_fan(FAN_A)}", None)):
        start = len(FAKE.calls)
        r = _http.request(method, path, headers=H, json=body)
        assert r.status_code == 501 and "platform_lacks:smart_list_write" in r.text, (method, r.text)
        assert _writes(start) == [], (method, _writes(start))


def case_a_write_to_a_custom_list_fanvue_lost_is_list_gone():
    lid, key = _list(FAN_A)
    del FAKE.creators[A].custom_lists[key]
    r = _http.patch(f"/api/of/v2/lists/{lid}", headers=H, json={"name": "gone"})
    assert r.status_code == 501 and f"list {lid}" in r.text, r.text


def _dynamic(*members: str) -> tuple[int, str]:
    key = str(uuid.uuid4())
    FAKE.add_dynamic_list(A, key, f"dyn-{key[:8]}", members)
    return fanvue_ids.to_alias(A, "list", list_ref("dynamic", key)), key


def case_a_single_add_is_success_only_once_the_fan_is_on_the_list():
    lid, key = _list(FAN_A)
    stranger = _fan(_uuid(0xF, 0x99))
    start = len(FAKE.calls)
    r = _http.post(f"/api/of/v2/lists/{lid}/users/{stranger}", headers=H)
    assert r.status_code == 502 and "list_add_skipped" in r.text, r.text
    assert FAKE.creators[A].custom_lists[key]["members"] == [FAN_A]
    assert [c[0] for c in _writes(start)] == ["POST"], _writes(start)
    r = _http.post(f"/api/of/v2/lists/{lid}/users/{_fan(FAN_A)}", headers=H)
    assert r.status_code == 200 and r.json() == {"success": True}, r.text


def case_dynamic_smart_lists_refuse_every_write_with_zero_requests():
    lid, key = _dynamic(FAN_A)
    for method, path, body in (
            ("PATCH", f"/api/of/v2/lists/{lid}", {"name": "x"}),
            ("POST", f"/api/of/v2/lists/{lid}/users/{_fan(FAN_B)}", None),
            ("POST", "/api/of/v2/lists/users", {str(lid): [_fan(FAN_B)]}),
            ("DELETE", f"/api/of/v2/lists/{lid}/users/{_fan(FAN_A)}", None),
            ("DELETE", f"/api/of/v2/lists/{lid}", None)):
        start = len(FAKE.calls)
        with _grant(lid, FAN_A):
            r = _http.request(method, path, headers=H, json=body)
        assert r.status_code == 501 and SMART in r.text, (method, path, r.text)
        assert FAKE.calls[start:] == [], (method, path, FAKE.calls[start:])
    assert FAKE.creators[A].dynamic_lists[key]["members"] == [FAN_A] and key not in FAKE.creators[A].custom_lists
    start = len(FAKE.calls)
    try:
        FAKE.client(A).delete_list(lid)
        raise AssertionError("the Shim deleted a dynamic list")
    except FanvueUnsupported as e:
        assert e.reason == SMART, e.reason
    assert FAKE.calls[start:] == [], FAKE.calls[start:]


def case_a_retry_holding_an_already_present_fan_confirms_that_fan():
    lid, key = _list(FAN_A)
    stranger = _fan(_uuid(0xF, 0x98))
    c = FAKE.client(A)
    assert c.add_users_to_lists({str(lid): [_fan(FAN_A)]}) == {str(lid): [_fan(FAN_A)]}
    assert c.add_users_to_lists({str(lid): [_fan(FAN_A), _fan(FAN_B), stranger]}) == \
        {str(lid): [_fan(FAN_A), _fan(FAN_B)]}
    assert FAKE.creators[A].custom_lists[key]["members"] == [FAN_A, FAN_B]


def case_a_normal_write_is_one_request():
    lid, key = _list(FAN_A)
    for method, path, body in (("PATCH", f"/api/of/v2/lists/{lid}", {"name": "one call"}),
                               ("POST", f"/api/of/v2/lists/{lid}/users/{_fan(FAN_B)}", None),
                               ("DELETE", f"/api/of/v2/lists/{lid}/users/{_fan(FAN_B)}", None)):
        start = len(FAKE.calls)
        r = _http.request(method, path, headers=H, json=body)
        assert r.status_code == 200, (method, r.text)
        assert [c[0] for c in FAKE.calls[start:]] == [method], (method, FAKE.calls[start:])


def case_a_granted_delete_refuses_a_malformed_membership_page():
    lid, key = _list()
    start = len(FAKE.calls)
    with _grant(lid, FAN_A), patch.object(FakeFanvue, "_offset_page",
                                          staticmethod(lambda *a, **k: _Response(200, {"nextCursor": None}))):
        r = _http.delete(f"/api/of/v2/lists/{lid}", headers=H)
    assert r.status_code == 501, r.text
    assert _writes(start) == [] and key in FAKE.creators[A].custom_lists, _writes(start)


def case_a_bulk_add_validates_every_list_and_fan_before_the_first_post():
    custom, key = _list()
    smart, _ = _dynamic()
    for body, want in (({str(custom): [_fan(FAN_A)], str(smart): [_fan(FAN_B)]}, SMART),
                       ({str(custom): [_fan(FAN_A)], "subscribers": [_fan(FAN_B)]}, "unknown_alias"),
                       ({str(custom): [_fan(FAN_A), 987654321]}, "unknown_alias")):
        start = len(FAKE.calls)
        r = _http.post("/api/of/v2/lists/users", headers=H, json=body)
        assert r.status_code in (404, 501) and want in r.text, (body, r.text)
        assert _writes(start) == [] and FAKE.creators[A].custom_lists[key]["members"] == [], (body, _writes(start))


def case_removing_a_fan_who_is_not_on_the_list_is_already_removed():
    lid, key = _list(FAN_A)
    r = _http.delete(f"/api/of/v2/lists/{lid}/users/{_fan(FAN_B)}", headers=H)
    assert r.status_code == 200 and r.json() == {"success": True}, r.text
    assert FAKE.creators[A].custom_lists[key]["members"] == [FAN_A]


_harness.run()
