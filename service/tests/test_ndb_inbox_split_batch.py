from __future__ import annotations

import _harness

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

import accounts as account_registry  # noqa: E402
import client_pool  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, AccountAiConfig, Chatter, ChatterUser, User, UserAccount  # noqa: E402

_harness.make_client()
import server  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402

OWNER_ID = uuid.uuid4().hex
CHATTER_ID = uuid.uuid4().hex
ACCOUNTS = [f"2900{i:03d}" for i in range(15)]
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
        s.add(Chatter(id=CHATTER_ID, username="ndb_sb_chatter", password=PW,
                      display_name="Chatter", created_at=now, last_seen_at=now))
        for aid in ACCOUNTS:
            s.add(Account(id=aid, nickname=aid, color="#aaaaaa"))
        await s.flush()
        s.add(ChatterUser(chatter_id=CHATTER_ID, user_id=OWNER_ID, created_at=now))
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
    for aid in ACCOUNTS:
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


_harness.run()
