#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AgencyNotification, Chatter, ChatterUser, User, UserAccount  # noqa: E402

client = _harness.make_client()

SOLO, SHARED, BOSSY, GONE, RETRY = "710001", "710002", "710003", "710004", "710005"
_ACCOUNTS = (SOLO, SHARED, BOSSY, GONE, RETRY)
account_registry.get_account = lambda aid: {"id": aid} if aid in _ACCOUNTS else None
account_registry.list_accounts = lambda **_: [{"id": a, "has_session": True} for a in _ACCOUNTS]
account_registry.is_account = lambda aid: aid in _ACCOUNTS
account_registry.account_ids = lambda: frozenset(_ACCOUNTS)

ALICE, BOB, BOSS = (uuid.uuid4().hex for _ in range(3))
CHATTER = uuid.uuid4().hex


async def _setup() -> None:
    async with get_session() as s:
        s.add_all([User(id=ALICE, username="alice", password="pw"),
                   User(id=BOB, username="bob", password="pw"),
                   User(id=BOSS, username="boss", password="pw", is_admin=True)])
        s.add_all([Account(id=a, nickname=a) for a in _ACCOUNTS])
        s.add(Chatter(id=CHATTER, username="chatty", password="pw"))
        await s.flush()
        s.add_all([UserAccount(user_id=ALICE, account_id=SOLO),
                   UserAccount(user_id=ALICE, account_id=SHARED), UserAccount(user_id=BOB, account_id=SHARED),
                   UserAccount(user_id=ALICE, account_id=BOSSY), UserAccount(user_id=BOSS, account_id=BOSSY),
                   UserAccount(user_id=ALICE, account_id=GONE), UserAccount(user_id=BOB, account_id=GONE),
                   UserAccount(user_id=ALICE, account_id=RETRY), UserAccount(user_id=BOB, account_id=RETRY),
                   ChatterUser(chatter_id=CHATTER, user_id=ALICE)])


asyncio.run(_setup())


def _cookie(user_id: str) -> dict[str, str]:
    return {auth.COOKIE_NAME: auth._make_cookie(user_id)}


def _revoke(user_id: str, account_id: str, body: dict, **kw):
    return client.request("DELETE", f"/admin/users/{user_id}/accounts/{account_id}", json=body, **kw)


def _holds(user_id: str, account_id: str) -> bool:
    async def go():
        async with get_session() as s:
            return (await s.execute(select(UserAccount).where(
                UserAccount.user_id == user_id, UserAccount.account_id == account_id))).first() is not None
    return asyncio.run(go())


def case_other_user_needs_password() -> None:
    r = _revoke(BOB, SHARED, {}, cookies=_cookie(ALICE))
    assert r.status_code == 403 and r.json()["detail"] == "master account required", (r.status_code, r.text)
    r = _revoke(BOB, SHARED, {"admin_password": "test-admin-password"}, cookies=_cookie(ALICE))
    assert r.status_code == 403 and r.json()["detail"] == "master account required", (r.status_code, r.text)
    r = _revoke(ALICE, SHARED, {}, cookies=_cookie(BOSS))
    assert r.status_code == 403, (r.status_code, r.text)
    r = _revoke(ALICE, SHARED, {})
    assert r.status_code in (401, 403), (r.status_code, r.text)
    assert _holds(BOB, SHARED) and _holds(ALICE, SHARED)


def case_wrong_password_on_self_still_refused() -> None:
    r = _revoke(ALICE, SHARED, {"admin_password": "nope"}, cookies=_cookie(ALICE))
    assert r.status_code == 403, (r.status_code, r.text)
    r = _revoke(ALICE, SHARED, {"admin_password": "nope"}, cookies=_cookie(BOSS))
    assert r.status_code == 403 and r.json()["detail"] == "wrong admin password", (r.status_code, r.text)
    assert _holds(ALICE, SHARED)


def case_chatter_refused() -> None:
    chat = {chatters.COOKIE_NAME: chatters._make_cookie(CHATTER)}
    r = _revoke(ALICE, SHARED, {"only_if_shared": True}, cookies=chat)
    assert r.status_code in (401, 403), (r.status_code, r.text)
    assert _holds(ALICE, SHARED)


def case_access_token_refused() -> None:
    r = client.post("/admin/owner-tokens", json={"name": "mcp"}, cookies=_cookie(ALICE))
    assert r.status_code == 200, (r.status_code, r.text)
    tok = r.json()["token"]
    r = _revoke(ALICE, SHARED, {"only_if_shared": True}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403, (r.status_code, r.text)
    assert _holds(ALICE, SHARED)


def case_only_if_shared_refuses_last_owner() -> None:
    r = _revoke(ALICE, SOLO, {"only_if_shared": True}, cookies=_cookie(ALICE))
    assert r.status_code == 409 and r.json()["detail"]["error"] == "last_owner", (r.status_code, r.text)
    r = _revoke(ALICE, BOSSY, {"only_if_shared": True}, cookies=_cookie(ALICE))
    assert r.status_code == 409 and r.json()["detail"]["error"] == "last_owner", (r.status_code, r.text)
    assert _holds(ALICE, SOLO) and _holds(ALICE, BOSSY)


def case_only_if_shared_leaves_when_another_owner_holds() -> None:
    from notifications_api import PINNED_KIND, pinned_key

    async def seed_pins():
        async with get_session() as s:
            for uid in (ALICE, BOB):
                s.add(AgencyNotification(agency_user_id=uid, account_id=SHARED, kind=PINNED_KIND,
                                         dedupe_key=pinned_key(SHARED), text="pinned"))
            await s.execute(text("""
                CREATE TRIGGER pins_require_committed_revoke BEFORE DELETE ON agency_notifications
                WHEN EXISTS (SELECT 1 FROM user_accounts WHERE user_id = OLD.agency_user_id AND account_id = OLD.account_id)
                BEGIN SELECT RAISE(ABORT, 'grant still held'); END
            """))

    async def remaining_pins():
        async with get_session() as s:
            return set(await s.scalars(select(AgencyNotification.agency_user_id)
                                       .where(AgencyNotification.dedupe_key == pinned_key(SHARED))))

    asyncio.run(seed_pins())
    r = _revoke(ALICE, SHARED, {"only_if_shared": True}, cookies=_cookie(ALICE))
    refused = _revoke(BOB, SHARED, {"only_if_shared": True}, cookies=_cookie(BOB))
    assert r.status_code == 200 and refused.status_code == 409, (r.text, refused.text)
    assert asyncio.run(remaining_pins()) == {BOB}
    assert not _holds(ALICE, SHARED) and _holds(BOB, SHARED)



def case_retry_finishes_cleanup_after_grant_commit() -> None:
    from notifications_api import PINNED_KIND, pinned_key

    async def seed():
        async with get_session() as s:
            s.add(AgencyNotification(agency_user_id=ALICE, account_id=RETRY, kind=PINNED_KIND,
                                     dedupe_key=pinned_key(RETRY), text="pinned"))
            await s.execute(text(f"""
                CREATE TRIGGER temporary_pin_delete_failure BEFORE DELETE ON agency_notifications
                WHEN OLD.account_id = '{RETRY}' BEGIN SELECT RAISE(ABORT, 'disk fault'); END
            """))

    async def clear_fault():
        async with get_session() as s:
            await s.execute(text("DROP TRIGGER temporary_pin_delete_failure"))

    async def pins():
        async with get_session() as s:
            return list(await s.scalars(select(AgencyNotification.agency_user_id)
                                        .where(AgencyNotification.dedupe_key == pinned_key(RETRY))))

    retry_client = TestClient(client.app, raise_server_exceptions=False)
    path = f"/admin/users/{ALICE}/accounts/{RETRY}"
    asyncio.run(seed())
    try:
        r = retry_client.request("DELETE", path, json={"only_if_shared": True}, cookies=_cookie(ALICE))
        assert r.status_code == 500, r.text
        assert not _holds(ALICE, RETRY) and asyncio.run(pins()) == [ALICE]
    finally:
        asyncio.run(clear_fault())
    r = _revoke(BOB, RETRY, {"admin_password": "test-admin-password"}, cookies=_cookie(BOSS))
    assert r.status_code == 200, r.text
    r = _revoke(ALICE, RETRY, {"only_if_shared": True}, cookies=_cookie(ALICE))
    assert r.status_code == 200 and asyncio.run(pins()) == [], r.text


def case_self_revoke_without_password_needs_only_if_shared() -> None:
    r = _revoke(ALICE, SOLO, {}, cookies=_cookie(ALICE))
    assert r.status_code == 403 and r.json()["detail"] == "master account required", (r.status_code, r.text)
    r = _revoke(ALICE, SOLO, {"only_if_shared": False}, cookies=_cookie(ALICE))
    assert r.status_code == 403, (r.status_code, r.text)
    assert _holds(ALICE, SOLO)


def case_password_path_unchanged() -> None:
    seen = []
    real_client = httpx.AsyncClient

    def control(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.read()))
        return httpx.Response(200)

    env = {"OI_CELL_MAP": "/unused", "OI_CELL_ROLE": "data", "OI_ACCOUNTS": f"onlyfans:{GONE}",
           "OI_CELL_CONTROL_URL": "http://control.cells.test"}
    with patch.dict("os.environ", env), patch.object(
        httpx, "AsyncClient", side_effect=lambda **kw: real_client(**kw, transport=httpx.MockTransport(control)),
    ):
        r = _revoke(BOB, GONE, {"admin_password": "test-admin-password"}, cookies=_cookie(BOSS))
    assert seen == [("POST", "http://control.cells.test/fleet/leak-watches/drop",
                     b'{"platform":"onlyfans","account_id":"710004"}')], seen
    assert r.status_code == 200, (r.status_code, r.text)
    assert not _holds(BOB, GONE) and _holds(ALICE, GONE)


_harness.run()
