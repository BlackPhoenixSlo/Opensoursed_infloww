#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import accounts as account_registry  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chatter, ChatterUser, User, UserAccount  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="live_check_capabilities_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

_harness.make_client()
import side_effect_gate  # noqa: E402
import server  # noqa: E402

NOVA, DARK, OFA, WATCH, FOREIGN = (
    "900539700124344320", "900539700124344330", "312110001", "900539700124344340", "900539700124344350")
FAN = "900539700124344321"
VUE = "00000000-0000-4000-8000-0000000f1100"
MINE = (NOVA, DARK, OFA, WATCH)

account_registry.save_meta(NOVA, {"id": NOVA, "nickname": "Nova", "platform": "fansly"})
account_registry.save_meta(DARK, {"id": DARK, "nickname": "Dark", "platform": "fansly"})
account_registry.save_meta(OFA, {"id": OFA, "nickname": "Ava"})
account_registry.save_meta(WATCH, {"id": WATCH, "nickname": "Watch", "platform": "fansly",
                                   "role": account_registry.ROLE_WATCHER})
account_registry.save_meta(FOREIGN, {"id": FOREIGN, "nickname": "Else", "platform": "fansly"})
account_registry.save_meta(VUE, {"id": VUE, "nickname": "Vue", "platform": "fanvue"})


async def _setup() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        other = User(id=uuid.uuid4().hex, username="other", password="pw")
        s.add_all([boss, other])
        s.add_all([Account(id=a, nickname=a) for a in (*MINE, FOREIGN)])
        cid = uuid.uuid4().hex
        s.add(Chatter(id=cid, username="chat", password="pw", display_name="Chat",
                      created_at=datetime.utcnow(), last_seen_at=datetime.utcnow()))
        await s.flush()
        s.add_all([UserAccount(user_id=boss.id, account_id=a) for a in MINE])
        s.add(UserAccount(user_id=other.id, account_id=FOREIGN))
        s.add(ChatterUser(chatter_id=cid, user_id=boss.id, created_at=datetime.utcnow()))


asyncio.run(_setup())


@contextlib.contextmanager
def _env(value: str | None):
    saved = os.environ.pop("PLATFORM_LIVE_CHECK", None)
    try:
        if value is None:
            yield
        else:
            with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": value}):
                yield
    finally:
        if saved is not None:
            os.environ["PLATFORM_LIVE_CHECK"] = saved


def _grant(aid: str, method: str) -> str:
    return f"{aid}:{method}:fan={FAN}"


_GRANTED = ",".join([
    _grant(NOVA, "priority_mass"), _grant(NOVA, "send_mass_message"),
    _grant(OFA, "send_mass_message"), _grant(WATCH, "send_mass_message"), _grant(FOREIGN, "send_mass_message"),
])


def _login(path: str, username: str) -> TestClient:
    c = TestClient(server.app)
    r = c.post(path, json={"username": username, "password": "pw"})
    assert r.status_code == 200, (username, r.status_code, r.text)
    return c


def case_row_field_table():
    rows = [
        ("unset", None, NOVA, []),
        ("this account, gated lane, fan=", _grant(NOVA, "priority_mass"), NOVA, ["priority_mass"]),
        ("lifted methods drop out, UI-held ones stay",
         f"{_grant(NOVA, 'send_mass_message')},{_grant(NOVA, 'priority_mass')},{_grant(NOVA, 'block_user')}", NOVA,
         ["priority_mass", "send_mass_message"]),
        ("every UI-held method, sorted",
         ",".join(_grant(NOVA, m) for m in (
             "send_mass_message", "schedule_mass_message", "cancel_scheduled_mass_message")), NOVA, ["cancel_scheduled_mass_message", "schedule_mass_message", "send_mass_message"]),
        ("Fanvue: a schedule or cancel grant the Shim refuses drops, send stays",
         ",".join(_grant(VUE, m) for m in (
             "send_mass_message", "schedule_mass_message", "cancel_scheduled_mass_message")), VUE, ["send_mass_message"]),
        ("Fanvue schedule grant alone", _grant(VUE, "schedule_mass_message"), VUE, []),
        ("bare UI-held entry is inert", f"{NOVA}:send_mass_message", NOVA, []),
        ("OnlyFans account with a mass grant", _grant(OFA, "send_mass_message"), OFA, []),
        ("bare entry is inert", f"{NOVA}:priority_mass", NOVA, []),
        ("another account's grant", _grant(DARK, "priority_mass"), NOVA, []),
        ("unmarked method", _grant(NOVA, "send_message"), NOVA, []),
        ("passed lane", _grant(NOVA, "nudge_online"), NOVA, []),
        ("malformed entry", f"{NOVA}:Priority_Mass:fan={FAN}", NOVA, []),
        ("OnlyFans account with a lane grant", _grant(OFA, "priority_mass"), OFA, []),
    ]
    for name, env, aid, want in rows:
        with _env(env):
            got = side_effect_gate.granted_live_checks(aid)
        assert got == want, (name, got, want)


def case_owner_list_reports_grants_on_the_granted_creator_only():
    with _env(_GRANTED):
        body = _login("/auth/login", "boss").get("/admin/accounts").json()
    rows = {a["id"]: a for a in body["accounts"]}
    assert set(rows) == {NOVA, DARK, OFA}, sorted(rows)
    assert rows[NOVA]["live_check"] == ["priority_mass", "send_mass_message"], rows[NOVA]
    assert "live_check" not in rows[DARK], rows[DARK]
    assert "live_check" not in rows[OFA], rows[OFA]
    assert [w["id"] for w in body["watchers"]] == [WATCH], body["watchers"]
    assert "live_check" not in body["watchers"][0], body["watchers"][0]


def case_unset_variable_leaves_every_row_without_the_field():
    with _env(None):
        body = _login("/auth/login", "boss").get("/admin/accounts").json()
    assert [a["id"] for a in body["accounts"] + body["watchers"] if "live_check" in a] == [], body


def case_another_agencys_grant_never_reaches_the_owner_list():
    with _env(_GRANTED):
        body = _login("/auth/login", "boss").get("/admin/accounts").json()
    ids = [a["id"] for a in body["accounts"] + body["watchers"]]
    assert FOREIGN not in ids, ids
    assert [a["id"] for a in body["accounts"] + body["watchers"] if "live_check" in a] == [NOVA], body


def case_chatter_roster_carries_no_grant():
    with _env(_GRANTED):
        r = _login("/chatter/login", "chat").get("/chatter/me/accounts")
    assert r.status_code == 200, (r.status_code, r.text[:200])
    rows = r.json()
    assert {a["account_id"] for a in rows} == set(MINE), rows
    assert [a["account_id"] for a in rows if "live_check" in a] == [], rows


if __name__ == "__main__":
    _harness.run()
