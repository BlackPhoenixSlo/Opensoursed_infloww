#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import agency_copy as ac  # noqa: E402
import employees  # noqa: E402
import settings_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import UserSetting  # noqa: E402
from settings_schema import MANAGER_PAGES, page_of  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER = IDS["agency_a_owner"]
COLL = "/of-manager/collections"
FV, OF = next(iter(page_of(MANAGER_PAGES["fanvue"]).items()))
FS = next(k for k, v in page_of(MANAGER_PAGES["fansly"]).items() if v == OF)
PR = next(k for k, v in page_of(MANAGER_PAGES["privacy"]).items() if v == OF)
BEFORE = {"roles": [{"id": "va", "name": "va", "description": "", "scope": "self",
                     "permissions": {COLL: True, OF: True, "/of-manager/statistics": True,
                                     "/fansly-manager/creator": True}}]}
MIGRATIONS = (settings_api.migrate_role_enforcement_once, settings_api.migrate_bookmarks_page_once,
              settings_api.migrate_fanvue_pages_once, settings_api.migrate_fansly_privacy_pages_once,
              settings_api.migrate_fansly_creator_page_once)


def _blob() -> dict | None:
    async def _read():
        async with get_session() as s:
            row = await s.get(UserSetting, (OWNER, "roles"))
            return json.loads(row.config_json) if row else None
    return asyncio.run(_read())


def _cell(role: str) -> None:
    os.environ["OI_CELL_MAP"] = "test"
    os.environ["OI_CELL_ROLE"] = role
    ac.install(os.environ["CHATTERLY_DB_URL"], role)


def _boot() -> list[int]:
    return [asyncio.run(m()) for m in MIGRATIONS]


async def _pre_deploy(*_a, **_k):
    return 0


settings_api.give_role_to_unroled, _give = _pre_deploy, settings_api.give_role_to_unroled
asyncio.run(employees._ensure_login_mirrors(OWNER))
settings_api.give_role_to_unroled = _give


def _reset() -> None:
    fx.store_blob(OWNER, "roles", BEFORE)
    with sqlite3.connect(_harness.DB_PATH) as db:
        db.execute("DELETE FROM data_migrations")


def _assert_migrated() -> None:
    perms = _blob()["roles"][0]["permissions"]
    assert perms.get(FV) is True and perms.get(FS) is True and perms.get(PR) is True and len(perms) > 5, perms
    assert perms["/fansly-manager/creator"] is False, perms
    assert _blob()["assignments"], _blob()


_reset()


def case_box_boot_still_migrates_the_roles():
    os.environ.pop("OI_CELL_MAP", None)
    os.environ.pop("OI_CELL_ROLE", None)
    assert all(_boot()), "box skipped a role migration"
    _assert_migrated()
    _reset()


def case_data_cell_boot_leaves_the_copied_roles_alone():
    _cell("data")
    assert _boot() == [0, 0, 0, 0, 0]
    assert _blob() == BEFORE, _blob()


def case_control_still_migrates_the_roles():
    _cell("control")
    assert all(_boot()), "control skipped a role migration"
    _assert_migrated()


_harness.run()
