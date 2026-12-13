from __future__ import annotations

import _harness

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import atexit  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

import accounts as account_registry  # noqa: E402
import client_pool  # noqa: E402
import permission_cache  # noqa: E402
import split_inbox  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, Chatter, ChatterUser, Employee, User, UserAccount, UserSetting,
)

_SESS_ROOT = Path(tempfile.mkdtemp(prefix="ndb_inbox_split_sessions_"))
account_registry.SESSIONS_DIR = _SESS_ROOT
account_registry.ACCOUNTS_DIR = _SESS_ROOT / "accounts"
account_registry.ACTIVE_FILE = _SESS_ROOT / "active.json"
account_registry.MIGRATED_MARKER = _SESS_ROOT / ".migrated"
account_registry.ACCOUNTS_DIR.mkdir(parents=True)
atexit.register(shutil.rmtree, _SESS_ROOT, True)

_harness.make_client()
import server  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402

OWNER_ID = uuid.uuid4().hex
OWNER_B_ID = uuid.uuid4().hex
CHATTER_ID = uuid.uuid4().hex
MIXED_CHATTER_ID = uuid.uuid4().hex
ACCOUNTS = [f"2900{i:03d}" for i in range(15)]
DENIED_ACCT = "2909999"
PW = "ndb-pw"


class _FakeOF:
    def __init__(self, aid: str) -> None:
        self.user_id = aid

    def list_chats(self, **_kw):
        return {"list": [], "hasMore": False}

    def notifications_count(self):
        return {}


async def _seed() -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="ndb_sb_owner", password=PW))
        s.add(User(id=OWNER_B_ID, username="ndb_sb_owner_b", password=PW))
        s.add(Chatter(id=CHATTER_ID, username="ndb_sb_chatter", password=PW,
                      display_name="Chatter", created_at=now, last_seen_at=now))
        s.add(Chatter(id=MIXED_CHATTER_ID, username="ndb_sb_mixed", password=PW,
                      display_name="Mixed", created_at=now, last_seen_at=now))
        for aid in (*ACCOUNTS, DENIED_ACCT):
            s.add(Account(id=aid, nickname=aid, color="#aaaaaa"))
        await s.flush()
        emp_b = Employee(display_name="MixedB", is_active=True, user_id=OWNER_B_ID, chatter_id=MIXED_CHATTER_ID)
        s.add(emp_b)
        await s.flush()
        s.add(ChatterUser(chatter_id=CHATTER_ID, user_id=OWNER_ID, created_at=now))
        s.add(ChatterUser(chatter_id=MIXED_CHATTER_ID, user_id=OWNER_ID, created_at=now))
        s.add(ChatterUser(chatter_id=MIXED_CHATTER_ID, user_id=OWNER_B_ID, created_at=now))
        s.add(UserAccount(user_id=OWNER_B_ID, account_id=DENIED_ACCT))
        s.add(UserSetting(
            user_id=OWNER_B_ID,
            tab="roles",
            config_json=json.dumps({
                "enforcing": True,
                "roles": [{"id": "no_mp", "name": "NoMP", "pages": ["/"], "scope": "self"}],
                "assignments": {str(emp_b.id): "no_mp"},
            }),
            updated_at=now,
        ))
        s.add(AccountAiConfig(
            account_id=DENIED_ACCT,
            utc_offset=0,
            split_inbox_json=json.dumps({"group_count": 3, "assignments": {}, "chatter_groups": {}}),
            updated_at=now,
        ))
        for i, aid in enumerate(ACCOUNTS):
            s.add(UserAccount(user_id=OWNER_ID, account_id=aid))
            if i % 2 == 0:
                s.add(AccountAiConfig(
                    account_id=aid,
                    utc_offset=0,
                    split_inbox_json=json.dumps({
                        "group_count": 2,
                        "assignments": {},
                        "chatter_groups": {CHATTER_ID: 1 + (i % 2)},
                    }),
                    updated_at=now,
                ))
    for aid in (*ACCOUNTS, DENIED_ACCT):
        d = account_registry.ACCOUNTS_DIR / aid
        d.mkdir(exist_ok=True)
        account_registry.upsert_account(aid, nickname=aid)
        (d / "latest.json").write_text(json.dumps({"session": "s.json"}))
    await seed_pre_enforcement_install()


asyncio.run(_seed())


def _login(path: str, username: str) -> TestClient:
    c = TestClient(server.app)
    r = c.post(path, json={"username": username, "password": PW})
    assert r.status_code == 200, (r.status_code, r.text)
    return c


def case_inbox_screen_batches_split_inbox_into_one_query() -> None:
    orig_get = client_pool.get
    client_pool.get = lambda aid, *_a, **_kw: _FakeOF(aid)
    try:
        owner = _login("/auth/login", "ndb_sb_owner")
        chatter = _login("/chatter/login", "ndb_sb_chatter")
        for label, client in (("owner", owner), ("chatter", chatter)):
            stmts: list[str] = []

            def _on_exec(_conn, _cur, stmt, _params, _ctx, _em):
                if "account_ai_config" in stmt and stmt.lstrip().upper().startswith("SELECT"):
                    stmts.append(stmt)

            event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
            try:
                r = client.get("/admin/screens/inbox")
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)

            assert r.status_code == 200, (label, r.status_code, r.text)
            assert len(stmts) == 1, f"{label}: expected 1 batched account_ai_config query for 15 accounts, got {len(stmts)}"

            got = {a["accountId"]: a["body"] for a in r.json()["answers"] if a["read"] == "splitInbox"}
            assert set(got) == set(ACCOUNTS), (label, len(got))
            for aid in (ACCOUNTS[0], ACCOUNTS[1], ACCOUNTS[-1]):
                direct = client.get(f"/admin/split-inbox?account_id={aid}")
                assert direct.status_code == 200
                assert got[aid] == direct.json(), (label, aid, got[aid], direct.json())
    finally:
        client_pool.get = orig_get


def case_mixed_permission_skips_denied_creator_and_defaults_failure_isolates_explicit() -> None:
    orig_get = client_pool.get
    client_pool.get = lambda aid, *_a, **_kw: _FakeOF(aid)
    permission_cache.invalidate()
    try:
        mixed = _login("/chatter/login", "ndb_sb_mixed")
        asyncio.run(split_inbox.warm([*ACCOUNTS, DENIED_ACCT]))
        healed: list[str] = []
        queried_params: list[object] = []
        orig_heal = split_inbox.heal

        def _track_heal(aid, *args, **kwargs):
            healed.append(str(aid))
            return orig_heal(aid, *args, **kwargs)

        def _on_exec(_conn, _cur, stmt, params, _ctx, _em):
            if "account_ai_config" in stmt and stmt.lstrip().upper().startswith("SELECT"):
                queried_params.append(params)

        event.listen(engine.sync_engine, "before_cursor_execute", _on_exec)
        try:
            with patch.object(split_inbox, "heal", _track_heal):
                r = mixed.get("/admin/screens/inbox")
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _on_exec)
        assert r.status_code == 200, (r.status_code, r.text)
        split_ans = {a["accountId"]: a for a in r.json()["answers"] if a["read"] == "splitInbox"}
        assert split_ans[DENIED_ACCT].get("status") == 403, split_ans[DENIED_ACCT]
        assert DENIED_ACCT not in healed, healed
        assert len(queried_params) == 1 and DENIED_ACCT not in queried_params[0], queried_params
        assert ACCOUNTS[0] in healed and "body" in split_ans[ACCOUNTS[0]], split_ans[ACCOUNTS[0]]

        import screens_api
        screens_api._SHARED.clear()
        owner = _login("/auth/login", "ndb_sb_owner")

        async def _boom(_s, _ids):
            raise RuntimeError("defaults failed")

        with patch.object(split_inbox, "_defaults", _boom):
            r2 = owner.get("/admin/screens/inbox")
        assert r2.status_code == 200, (r2.status_code, r2.text)
        ans2 = {a["accountId"]: a for a in r2.json()["answers"] if a["read"] == "splitInbox"}
        assert "body" in ans2[ACCOUNTS[0]] and ans2[ACCOUNTS[0]]["body"]["config"]["group_count"] == 2, ans2[ACCOUNTS[0]]
        assert ans2[ACCOUNTS[1]].get("status") == 500, ans2[ACCOUNTS[1]]

        screens_api._SHARED.clear()
        orig_gate = screens_api._gate

        async def _flaky_gate(inner):
            if inner.headers.get("x-account-id") == ACCOUNTS[2] and inner.url.path == "/admin/split-inbox":
                raise RuntimeError("gate db timeout")
            return await orig_gate(inner)

        with patch.object(screens_api, "_gate", _flaky_gate):
            r3 = owner.get("/admin/screens/inbox")
        assert r3.status_code == 200, (r3.status_code, r3.text)
        ans3 = {a["accountId"]: a for a in r3.json()["answers"] if a["read"] == "splitInbox"}
        assert "body" in ans3[ACCOUNTS[0]], ans3[ACCOUNTS[0]]
        assert ans3[ACCOUNTS[2]].get("status") == 500, ans3[ACCOUNTS[2]]
    finally:
        client_pool.get = orig_get


_harness.run()
