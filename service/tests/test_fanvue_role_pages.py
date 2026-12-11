#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import re
import sys
import types
from pathlib import Path

os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402

IDS = fx.seed_two_agencies()

import employees  # noqa: E402
import fanvue_backend  # noqa: E402
import permissions  # noqa: E402
import server  # noqa: E402
import settings_api  # noqa: E402
import settings_schema  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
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


async def _seed() -> int:
    async with get_session() as s:
        s.add(Account(id=A, nickname="Nova"))
        await s.flush()
        s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=A))
    emp = await employees.get_or_create_mirror_employee(
        IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#bbbbbb")
    assert emp is not None
    return emp

EMP = asyncio.run(_seed())


def _stored(rid: str, perms: dict) -> dict:
    return {"id": rid, "name": rid, "description": "", "permissions": perms, "scope": "self"}


B_ROLES = {"roles": [
    _stored("closer", {"/of-manager/messages": True, "/of-manager/statistics": True, "/messages-pro": True}),
    _stored("picked", {"/of-manager/messages": True, "/fanvue-manager/messages": False}),
    _stored("plain", {"/of-manager/messages": False, "/messages-pro": True}),
    _stored("grower", {"/growth/tracking-links": True}),
]}
fx.store_blob(IDS["agency_b_owner"], "roles", B_ROLES)
WIDENED = asyncio.run(settings_api.migrate_fanvue_pages_once())
OWNER = fx.login_owner("agency_a_owner")
CHATTER = fx.login_chatter("chatter_a")
H = {"X-Account-Id": A}

FANVUE_PAGES = ("/fanvue-manager/messages", "/fanvue-manager/vault", "/fanvue-manager/lists",
                "/fanvue-manager/insights", "/fanvue-manager/queue", "/fanvue-manager/notifications",
                "/fanvue-manager/tracking-links")
_READS = {"GET", "HEAD", "OPTIONS"}
STATS = ("/api/of/v2/earnings/chart", "/api/of/v2/payouts/stats", "/api/of/v2/subscriptions/subscribers/chart",
         "/api/of/v2/subscriptions/subscribers/top", "/api/of/v2/insights/fan-retention",
         "/api/of/v2/insights/spending")


def _grant(*pages: str) -> None:
    role = {"id": "role-fv", "name": "Fanvue fixture", "description": "", "scope": "all",
            "permissions": {h: True for h in pages}}
    r = OWNER.put("/admin/settings/roles", json={"enforce": True, "roles": [role], "assignments": {str(EMP): "role-fv"}})
    assert r.status_code == 200, r.text


def _writes(start: int) -> list[tuple[str, str]]:
    return [(c[0], c[1]) for c in FAKE.calls[start:] if c[0] not in _READS]


def _refused(r) -> None:
    assert r.status_code == 403 and r.json()["detail"].startswith("Your role does not allow"), (r.status_code, r.text)


def _write_routes(prefixes) -> list[tuple[str, str]]:
    out = []
    for route in server.app.routes:
        for method in sorted(set(getattr(route, "methods", None) or ()) - _READS):
            if any(permissions._matches(p, route.path) for p in prefixes):
                out.append((method, re.sub(r"\{[^}]+\}", "1", route.path)))
    return out


def case_a_role_holding_only_fanvue_messages_reads_fanvue_chats():
    _grant("/fanvue-manager/messages")
    chats = CHATTER.get("/api/of/v2/chats", headers=H, params={"limit": 10})
    assert chats.status_code == 200 and chats.json()["list"], chats.text
    fan = chats.json()["list"][0]["withUser"]["id"]
    thread = CHATTER.get(f"/api/of/v2/chats/{fan}/messages", headers=H, params={"limit": 10, "peek": "true"})
    assert thread.status_code == 200 and thread.json()["list"], thread.text
    assert CHATTER.get("/api/of/v2/users/me", headers=H).status_code == 200


def case_that_role_gets_403_on_fanvue_stats_with_no_fanvue_call():
    _grant("/fanvue-manager/messages")
    start = len(FAKE.calls)
    for path in STATS:
        _refused(CHATTER.get(path, headers=H))
    assert FAKE.calls[start:] == []


def case_that_role_gets_403_on_tracking_links_read_and_create():
    _grant("/fanvue-manager/messages")
    _refused(CHATTER.get("/admin/of-tracking-links", params={"account_id": A}))
    _refused(CHATTER.post("/admin/of-tracking-links", params={"account_id": A}, json={"name": "x"}))


def case_that_role_gets_403_on_every_chat_write_with_no_fanvue_write():
    _grant("/fanvue-manager/messages")
    routes = _write_routes(("/api/of/v2/chats", "/api/of/v2/messages", "/api/of/v2/scheduled-sends"))
    assert ("POST", "/api/of/v2/chats/1/messages") in routes and ("DELETE", "/api/of/v2/messages/1") in routes
    start = len(FAKE.calls)
    for method, path in routes:
        _refused(CHATTER.request(method, path, headers=H, json={"text": "x"}))
    assert _writes(start) == []


def case_each_fanvue_page_alone_opens_its_read():
    reads = {
        "/fanvue-manager/messages": ("/api/of/v2/chats", {"limit": 5}),
        "/fanvue-manager/vault": ("/api/of/v2/vault/media", {"limit": 5}),
        "/fanvue-manager/lists": ("/api/of/v2/lists", {"limit": 5}),
        "/fanvue-manager/insights": ("/api/of/v2/subscriptions/subscribers/top", {}),
        "/fanvue-manager/queue": ("/api/of/v2/messages/queue", {"limit": 5}),
        "/fanvue-manager/notifications": ("/api/of/v2/users/me", {}),
        "/fanvue-manager/tracking-links": ("/admin/of-tracking-links", {"account_id": A}),
    }
    assert set(reads) == set(FANVUE_PAGES)
    for page, (path, params) in reads.items():
        _grant(page)
        r = CHATTER.get(path, headers=H, params=params)
        assert r.status_code == 200, (page, path, r.status_code, r.text)
        _grant(*(p for p in FANVUE_PAGES if p != page))
        if page != "/fanvue-manager/notifications":
            _refused(CHATTER.get(path, headers=H, params=params))


def case_every_fanvue_page_together_authorises_no_write():
    _grant(*FANVUE_PAGES)
    prefixes = {p for page in FANVUE_PAGES for p in permissions.PAGE_MAP[page][1]}
    routes = _write_routes(prefixes)
    assert {("POST", "/api/of/v2/chats/1/messages"), ("POST", "/admin/of-tracking-links"),
            ("PATCH", "/api/of/v2/lists/1/pin-chat"), ("PUT", "/api/of/v2/schedules/1/publish")} <= set(routes), routes
    start = len(FAKE.calls)
    for method, path in routes:
        _refused(CHATTER.request(method, path, headers=H, params={"account_id": A}, json={}))
    assert _writes(start) == []


def case_an_onlyfans_page_still_reads_a_fanvue_creator_on_its_prefix():
    _grant("/of-manager/messages")
    assert CHATTER.get("/api/of/v2/chats", headers=H, params={"limit": 5}).status_code == 200


def case_every_fanvue_page_prefix_is_read_only_with_an_onlyfans_writer():
    assert set(FANVUE_PAGES) <= set(permissions.PAGE_MAP)
    for page in FANVUE_PAGES:
        prefixes = permissions.PAGE_MAP[page][1]
        assert prefixes and set(prefixes) == permissions.READ_ONLY_GRANTS[page], page
        for prefix in prefixes:
            pages = permissions.route_pages(prefix, "GET")
            assert page in pages, (page, prefix)
            writers = permissions.route_pages(prefix, "POST")
            assert writers and not set(writers) & set(FANVUE_PAGES), (prefix, writers)
    assert permissions.route_pages("/api/of/v2/insights/spending", "POST") == ("/of-manager/statistics",)


def case_each_onlyfans_counterpart_already_holds_every_prefix_of_its_fanvue_page():
    for fv, of in settings_schema.FANVUE_PAGE_OF.items():
        missing = set(permissions.PAGE_MAP[fv][1]) - set(permissions.PAGE_MAP[of][1])
        assert not missing, (fv, of, missing)


def case_a_chatter_without_the_fanvue_creator_ticked_gets_not_your_account_with_no_fanvue_call():
    _grant(*FANVUE_PAGES)
    r = OWNER.put(f"/admin/employees/{EMP}/access", json={"account_ids": [IDS["creator_a"]]})
    assert r.status_code == 200, r.text
    try:
        start = len(FAKE.calls)
        for path, params in (("/api/of/v2/chats", {"limit": 5}), ("/api/of/v2/vault/media", {"limit": 5}),
                             ("/admin/of-tracking-links", {"account_id": A})):
            denied = CHATTER.get(path, headers=H, params=params)
            assert denied.status_code == 403 and "not your account" in denied.text, (path, denied.status_code, denied.text)
        assert FAKE.calls[start:] == []
        empty = OWNER.put(f"/admin/employees/{EMP}/access", json={"account_ids": []})
        assert empty.status_code == 400 and "at least one Creator" in empty.text, empty.text
    finally:
        assert OWNER.put(f"/admin/employees/{EMP}/access", json={"account_ids": [], "wildcard": True}).status_code == 200
    assert CHATTER.get("/api/of/v2/chats", headers=H, params={"limit": 5}).status_code == 200


def case_the_import_time_assert_fires_when_insights_loses_its_onlyfans_writer():
    src = Path(permissions.__file__).read_text()
    stats = '"/api/of/v2/promotions/claims", "/api/of/v2/trials/claims", "/api/of/v2/campaigns/claimers",\n        "/api/of/v2/insights")),'
    assert src.count(stats) == 1
    mutant = types.ModuleType("permissions_mutant")
    mutant.__file__ = permissions.__file__
    try:
        exec(compile(src.replace(stats, stats.replace(',\n        "/api/of/v2/insights"', "")), "mutant", "exec"),
             mutant.__dict__)
    except AssertionError as e:
        assert "/api/of/v2/insights" in str(e), e
    else:
        raise AssertionError("the writer-page assert let a Fanvue-only prefix through")


def _roles_blob(owner: str) -> dict:
    async def _read():
        async with get_session() as s:
            return await settings_api.read_blob(s, IDS[owner], "roles")
    return asyncio.run(_read())


def case_stored_roles_gain_the_fanvue_pages_of_the_onlyfans_pages_they_grant_once():
    perms = {r["id"]: r["permissions"] for r in _roles_blob("agency_b_owner")["roles"]}
    assert perms == {
        "closer": {"/of-manager/messages": True, "/of-manager/statistics": True, "/messages-pro": True,
                   "/fanvue-manager/messages": True, "/fanvue-manager/insights": True},
        "picked": {"/of-manager/messages": True, "/fanvue-manager/messages": False},
        "plain": {"/of-manager/messages": False, "/messages-pro": True},
        "grower": {"/growth/tracking-links": True, "/fanvue-manager/tracking-links": True},
    }, perms
    assert WIDENED == 2, WIDENED
    fx.store_blob(IDS["agency_b_owner"], "roles", {"roles": [_stored("late", {"/of-manager/vault": True})]})
    assert asyncio.run(settings_api.migrate_fanvue_pages_once()) == 0
    assert _roles_blob("agency_b_owner")["roles"][0]["permissions"] == {"/of-manager/vault": True}


def case_built_in_roles_and_presets_hold_the_fanvue_page_of_each_onlyfans_page():
    rows = [*settings_schema.BUILT_IN_ROLE_DEFAULTS.values(), *settings_api.ROLE_PRESETS]
    for row in rows:
        pages = set(row["pages"])
        want = {fv for fv, of in settings_schema.FANVUE_PAGE_OF.items() if of in pages}
        assert pages & set(FANVUE_PAGES) == want, (row["name"], pages & set(FANVUE_PAGES), want)
    chatter = set(settings_schema.BUILT_IN_ROLE_DEFAULTS["chatter"]["pages"])
    assert {"/fanvue-manager/messages", "/fanvue-manager/notifications"} <= chatter
    assert "/fanvue-manager/insights" not in chatter


def case_the_nav_fanvue_pages_match_the_page_map_and_their_onlyfans_counterparts():
    nav_ts = (Path(__file__).resolve().parents[2] / "app/lib/navData.ts").read_text()
    block = nav_ts.split("export const FANVUE_PAGES = [", 1)[1].split("] as const;", 1)[0]
    rows = re.findall(r'\{ label: "([^"]+)", href: "([^"]+)", of: "([^"]+)" \}', block)
    assert [h for _, h, _ in rows] == list(FANVUE_PAGES)
    assert {h: label for label, h, _ in rows} == {h: permissions.PAGE_MAP[h][0] for h in FANVUE_PAGES}
    assert {h: of for _, h, of in rows} == settings_schema.FANVUE_PAGE_OF
    assert list(permissions.FANVUE_PAGES) == list(FANVUE_PAGES)


_harness.run()
