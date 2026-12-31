from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import employees  # noqa: E402
from db.engine import engine  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER, CHATTER, AID = IDS["agency_a_owner"], IDS["chatter_a"], IDS["creator_a"]
AT = "2026-01-01 00:00:00.000000"

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _seen(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _write(q: str, *p) -> None:
    with sqlite3.connect(_harness.DB_PATH, timeout=10) as db:
        assert db.execute(q, p).rowcount == 1, q
    db.close()


async def _mirrors() -> dict[str, int]:
    return {c: await employees.get_or_create_mirror_employee(IDS[c], IDS[o], display_name=c, color=None)
            for c, o in (("chatter_a", "agency_a_owner"), ("chatter_b", "agency_b_owner"))}


MIRRORS = asyncio.run(_mirrors())
CLIENT = fx.login_chatter("chatter_a")
VIEWS = {
    "accounts": "/chatter/me/accounts",
    "me": "/chatter/me",
    "folders": f"/chatter/me/folder-access?account_id={AID}",
    "split": f"/admin/split-inbox?account_id={AID}",
    "clock": "/admin/shifts/clock-status",
}


def _get(view: str, client=CLIENT) -> tuple[dict | list, int]:
    _sql.clear()
    r = client.get(VIEWS[view])
    assert r.status_code == 200, (view, r.text)
    body = r.json()
    if isinstance(body, dict):
        body.pop("server_now", None)
    for row in body if isinstance(body, list) else ():
        row.pop("freshness", None)
    return body, sum(q.lstrip().upper().startswith("SELECT") for q, _ in _sql)


def case_a_repeat_reads_nothing():
    for view in VIEWS:
        first, _ = _get(view)
        again, reads = _get(view)
        assert (again, reads) == (first, 0), (view, reads, first, again)


def _sees(view: str, *write, client=CLIENT) -> dict | list:
    before, _ = _get(view, client)
    _write(*write)
    after, _ = _get(view, client)
    assert after != before, (view, write, after)
    return after


def case_every_view_shows_an_outside_write_on_the_next_request():
    assert _sees("accounts", "UPDATE accounts SET nickname = 'renamed' WHERE id = ?", AID)[0]["nickname"] == "renamed"
    assert _sees("me", "UPDATE accounts SET nickname = 'again' WHERE id = ?", AID)["owners"][0]["accounts"][0]["nickname"] == "again"
    assert _sees("folders", "INSERT INTO chatter_folder_access (chatter_id, account_id, folder_id, folder_name, created_at) "
                 "VALUES (?, ?, 7, 'Beach', ?)", CHATTER, AID, AT)["folders"] == [{"folder_id": 7, "folder_name": "Beach"}]
    cfg = json.dumps({"group_count": 3, "assignments": {}, "chatter_groups": {}})
    assert _sees("split", "INSERT INTO user_settings (user_id, tab, config_json, updated_at) VALUES (?, 'split_inbox_default', ?, ?)",
                 OWNER, cfg, AT)["config"]["group_count"] == 3


def case_the_clock_follows_the_employee_row():
    agency, client = IDS["agency_b_owner"], fx.login_chatter("chatter_b")
    fx.store_blob(agency, "time-tracking", {"enabled": True, "role_ids": ["r1"]})
    eid = MIRRORS["chatter_b"]
    fx.store_blob(agency, "roles", {"assignments": {str(eid): "r1"}, "roles": [{"id": "r1", "name": "r"}]})
    assert _get("clock", client)[0]["reason"] is None, _get("clock", client)
    for active, reason in ((0, "inactive"), (1, None)):
        seen = _sees("clock", "UPDATE employees SET is_active = ? WHERE id = ?", active, eid, client=client)
        assert seen["reason"] == reason, seen


def case_the_split_a_save_returns_is_the_next_answer():
    owner = fx.login_owner("agency_a_owner")
    for n in (2, 4):
        r = owner.put("/admin/split-inbox", json={"account_id": AID, "config": {"group_count": n}})
        assert r.status_code == 200, r.text
        assert _get("split")[0]["config"]["group_count"] == n


_harness.run()
