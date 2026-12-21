#!/usr/bin/env python3
from __future__ import annotations

import re
from pathlib import Path

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import permissions  # noqa: E402
import settings_api  # noqa: E402
import settings_schema  # noqa: E402
from db.engine import get_session  # noqa: E402
from sqlalchemy import text  # noqa: E402

IDS = fx.seed_two_agencies()


def _stored(rid: str, perms: dict) -> dict:
    return {"id": rid, "name": rid, "description": "", "permissions": perms, "scope": "self"}


B_ROLES = {"roles": [
    _stored("closer", {"/of-manager/messages": True, "/of-manager/collections": True, "/analytics/creator-reports": True}),
    _stored("picked", {"/of-manager/messages": True, "/fansly-manager/messages": False, "/privacy-manager/chat": False}),
    _stored("plain", {"/of-manager/messages": False, "/messages-pro": True}),
]}
fx.store_blob(IDS["agency_b_owner"], "roles", B_ROLES)
WIDENED = asyncio.run(settings_api.migrate_fansly_privacy_pages_once())


def _roles_blob(owner: str) -> dict:
    async def _read():
        async with get_session() as s:
            return await settings_api.read_blob(s, IDS[owner], "roles")
    return asyncio.run(_read())


def case_stored_roles_gain_fansly_and_privacy_pages_of_their_onlyfans_pages_once():
    perms = {r["id"]: r["permissions"] for r in _roles_blob("agency_b_owner")["roles"]}
    assert perms == {
        "closer": {
            "/of-manager/messages": True,
            "/of-manager/collections": True,
            "/analytics/creator-reports": True,
            "/fansly-manager/messages": True,
            "/fansly-manager/subscriptions": True,
            "/fansly-manager/lists": True,
            "/fansly-manager/creator": True,
            "/fansly-manager/earning-statistics": True,
            "/privacy-manager/chat": True,
            "/privacy-manager/colecoes": True,
            "/privacy-manager/follow": True,
        },
        "picked": {"/of-manager/messages": True, "/fansly-manager/messages": False, "/privacy-manager/chat": False},
        "plain": {"/of-manager/messages": False, "/messages-pro": True},
    }, perms
    assert WIDENED == 1, WIDENED
    fx.store_blob(IDS["agency_b_owner"], "roles", {"roles": [_stored("late", {"/of-manager/vault": True})]})
    assert asyncio.run(settings_api.migrate_fansly_privacy_pages_once()) == 0
    assert _roles_blob("agency_b_owner")["roles"][0]["permissions"] == {"/of-manager/vault": True}


def case_stored_roles_hold_creator_dashboard_by_creator_reports_not_statistics_once():
    fx.store_blob(IDS["agency_a_owner"], "roles", {"roles": [
        _stored("stats-only", {"/of-manager/statistics": True, "/fansly-manager/creator": True}),
        _stored("reports-only", {"/analytics/creator-reports": True}),
        _stored("neither", {"/of-manager/messages": True}),
    ]})
    assert asyncio.run(settings_api.migrate_fansly_creator_page_once()) == 2
    perms = {r["id"]: r["permissions"] for r in _roles_blob("agency_a_owner")["roles"]}
    assert perms == {
        "stats-only": {"/of-manager/statistics": True, "/fansly-manager/creator": False},
        "reports-only": {"/analytics/creator-reports": True, "/fansly-manager/creator": True},
        "neither": {"/of-manager/messages": True},
    }, perms
    fx.store_blob(IDS["agency_a_owner"], "roles", {"roles": [_stored("late", {"/analytics/creator-reports": True})]})
    assert asyncio.run(settings_api.migrate_fansly_creator_page_once()) == 0


async def _rerun_creator_migration() -> int:
    async with get_session() as s:
        await s.execute(text("DELETE FROM data_migrations WHERE name = :n"),
                        {"n": settings_api._FANSLY_CREATOR_PAGE_MIGRATION})
    return await settings_api.migrate_fansly_creator_page_once()


def case_creator_page_migration_keeps_explicit_admin_choices_and_revokes_only_statistics_grants():
    page, src, old = "/fansly-manager/creator", "/analytics/creator-reports", "/of-manager/statistics"
    A = "absent"
    table = [
        (A, False, False, A), (A, False, True, A), (A, True, False, True), (A, True, True, True),
        (False, False, False, False), (False, False, True, False), (False, True, False, False), (False, True, True, False),
        (True, False, False, True), (True, False, True, False), (True, True, False, True), (True, True, True, True),
    ]
    roles = []
    for i, (have, src_on, old_on, _) in enumerate(table):
        perms = {src: src_on, old: old_on}
        if have != "absent":
            perms[page] = have
        roles.append(_stored(f"r{i}", perms))
    fx.store_blob(IDS["agency_a_owner"], "roles", {"roles": roles})
    asyncio.run(_rerun_creator_migration())
    got = {r["id"]: r["permissions"].get(page, "absent") for r in _roles_blob("agency_a_owner")["roles"]}
    want = {f"r{i}": row[3] for i, row in enumerate(table)}
    assert got == want, [(table[int(k[1:])], got[k]) for k in got if got[k] != want[k]]


def case_built_in_roles_and_presets_hold_fansly_and_privacy_pages_matching_onlyfans():
    rows = [*settings_schema.BUILT_IN_ROLE_DEFAULTS.values(), *settings_api.ROLE_PRESETS]
    combined = {**settings_schema.FANSLY_PAGE_OF, **settings_schema.PRIVACY_PAGE_OF}
    for row in rows:
        pages = set(row["pages"])
        want = {p for p, of in combined.items() if of in pages}
        assert pages & set(combined) == want, (row["name"], pages & set(combined), want)
    chatter = set(settings_schema.BUILT_IN_ROLE_DEFAULTS["chatter"]["pages"])
    assert {"/fansly-manager/messages", "/fansly-manager/notifications",
            "/privacy-manager/chat", "/privacy-manager/creator-hub"} <= chatter
    assert "/fansly-manager/earning-statistics" not in chatter
    assert "/privacy-manager/banco" not in chatter


def case_every_fansly_and_privacy_page_is_read_only_and_covered_by_its_onlyfans_counterpart():
    all_pages = {**permissions.FANSLY_PAGES, **permissions.PRIVACY_PAGES}
    combined_of = {**settings_schema.FANSLY_PAGE_OF, **settings_schema.PRIVACY_PAGE_OF}
    assert set(all_pages) == set(combined_of)
    for page, (_, prefixes) in all_pages.items():
        assert prefixes and set(prefixes) == permissions.READ_ONLY_GRANTS[page], page
        missing = set(prefixes) - set(permissions.PAGE_MAP[combined_of[page]][1])
        assert not missing, (page, combined_of[page], missing)
        for prefix in prefixes:
            assert page in (permissions.route_pages(prefix, "GET") or ()), (page, prefix)
            writers = permissions.route_pages(prefix, "POST")
            assert writers and not set(writers) & set(all_pages), (prefix, writers)


def case_nav_fansly_and_privacy_pages_match_page_map_and_counterparts():
    nav_ts = (Path(__file__).resolve().parents[2] / "app/lib/navData.ts").read_text()
    for const, page_map, of_map in (
        ("FANSLY_PAGES", permissions.FANSLY_PAGES, settings_schema.FANSLY_PAGE_OF),
        ("PRIVACY_PAGES", permissions.PRIVACY_PAGES, settings_schema.PRIVACY_PAGE_OF),
    ):
        block = nav_ts.split(f"export const {const} = [", 1)[1].split("] as const;", 1)[0]
        rows = re.findall(r'\{ label: "([^"]+)", href: "([^"]+)", of: "([^"]+)" \}', block)
        assert [h for _, h, _ in rows] == list(page_map), const
        assert {h: label for label, h, _ in rows} == {h: page_map[h][0] for h in page_map}, const
        assert {h: of for _, h, of in rows} == of_map, const


_harness.run()
