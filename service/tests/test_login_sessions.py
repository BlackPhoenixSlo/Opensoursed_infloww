#!/usr/bin/env python3
import _harness  # MUST be first: binds a throwaway temp DB (unset env falls back to PROD)

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_security as sec  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import login_sessions  # noqa: E402
import login_throttle  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Chatter, ChatterUser, LoginSession, User  # noqa: E402
from sqlalchemy import select, update  # noqa: E402
from starlette.requests import Request  # noqa: E402

IDS = fx.seed_two_agencies()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0 Safari/537.36 " + "x" * 600
PEER = "203.0.113.9"


def _client():
    from fastapi.testclient import TestClient
    return TestClient(_harness.make_client().app, client=(PEER, 50000), headers={"user-agent": UA})


def _rows(kind: str, pid: str) -> list[LoginSession]:
    async def _read():
        async with get_session() as s:
            return list((await s.execute(select(LoginSession).where(
                LoginSession.kind == kind, LoginSession.principal_id == pid,
            ).order_by(LoginSession.issued_ms))).scalars())
    return asyncio.run(_read())


def _issued(client, cookie: str, pid: str) -> int:
    value = client.cookies.get(cookie)
    parts = value.split(".")
    assert len(parts) == 3 and parts[0] == pid and parts[1].isdigit(), value
    return int(parts[1])


def _seed_chatter() -> tuple[str, str]:
    name = f"ls_{uuid.uuid4().hex[:8]}"

    async def _write():
        now = datetime.utcnow()
        async with get_session() as s:
            cid = uuid.uuid4().hex
            s.add(Chatter(id=cid, username=name, password=fx.PASSWORD, display_name=name,
                          created_at=now, last_seen_at=now))
            await s.flush()
            s.add(ChatterUser(chatter_id=cid, user_id=IDS["agency_a_owner"], created_at=now))
            return cid
    return name, asyncio.run(_write())


class _Flag:
    def __init__(self, on: bool):
        self.on = on

    def __enter__(self):
        self.prior = os.environ.get("LOGIN_DEVICES")
        os.environ["LOGIN_DEVICES"] = "1" if self.on else ""
        login_throttle.reset()

    def __exit__(self, *_):
        if self.prior is None:
            os.environ.pop("LOGIN_DEVICES", None)
        else:
            os.environ["LOGIN_DEVICES"] = self.prior


def _assert_new_row(before: list, kind: str, pid: str, issued: int) -> None:
    rows = _rows(kind, pid)
    new = [r for r in rows if r.sid not in {b.sid for b in before}]
    assert len(new) == 1, [(r.issued_ms, r.country) for r in new]
    row = new[0]
    assert row.issued_ms == issued, (row.issued_ms, issued)
    assert row.country == "XX" and not hasattr(row, "ip"), row.country
    assert row.user_agent == UA[:512], len(row.user_agent or "")
    assert len(row.sid) == 32 and row.revoked_at is None


def case_owner_password_sign_in_writes_one_row_and_keeps_the_cookie_format():
    pid = IDS["agency_a_owner"]
    with _Flag(True):
        before = _rows("user", pid)
        c = _client()
        r = c.post("/auth/login", json={"username": "agency_a_owner", "password": fx.PASSWORD})
        assert r.status_code == 200, r.text
        _assert_new_row(before, "user", pid, _issued(c, auth.COOKIE_NAME, pid))
        assert c.get("/auth/me").json()["username"] == "agency_a_owner"


def case_the_sign_in_form_and_register_write_a_row():
    with _Flag(True):
        name, cid = _seed_chatter()
        before = _rows("chatter", cid)
        c = _client()
        r = c.post("/auth/sign-in", json={"username": name, "password": fx.PASSWORD})
        assert r.status_code == 200 and r.json()["kind"] == "chatter", r.text
        _assert_new_row(before, "chatter", cid, _issued(c, chatters.COOKIE_NAME, cid))

        c = _client()
        r = c.post("/auth/register", json={"username": f"ls_{uuid.uuid4().hex[:8]}", "password": fx.PASSWORD})
        assert r.status_code == 200, r.text
        uid = r.json()["user_id"]
        _assert_new_row([], "user", uid, _issued(c, auth.COOKIE_NAME, uid))


def case_chatter_password_sign_in_writes_one_row():
    with _Flag(True):
        name, cid = _seed_chatter()
        c = _client()
        r = c.post("/chatter/login", json={"username": name, "password": fx.PASSWORD})
        assert r.status_code == 200, r.text
        _assert_new_row([], "chatter", cid, _issued(c, chatters.COOKIE_NAME, cid))
        assert c.get("/chatter/me").json()["username"] == name


def case_two_factor_verify_and_revoke_others_each_write_a_row():
    pid = IDS["agency_b_owner"]
    real_step = sec.current_step
    try:
        with _Flag(True):
            c = _client()
            assert c.post("/auth/login", json={"username": "agency_b_owner", "password": fx.PASSWORD}).status_code == 200
            step = real_step()
            sec.current_step = lambda: step
            init = c.post("/auth/2fa/init", json={}).json()
            r = c.post("/auth/2fa/activate", json={"enrol_token": init["enrol_token"],
                                                   "code": sec.totp(init["secret"], step)})
            assert r.status_code == 200, r.text
            codes = r.json()["recovery_codes"]

            fresh = _client()
            ticket = fresh.post("/auth/login", json={"username": "agency_b_owner",
                                                     "password": fx.PASSWORD}).json()["ticket"]
            before = _rows("user", pid)
            r = fresh.post("/auth/2fa/login", json={"ticket": ticket, "code": codes[0]})
            assert r.status_code == 200, r.text
            _assert_new_row(before, "user", pid, _issued(fresh, auth.COOKIE_NAME, pid))

            before = _rows("user", pid)
            r = fresh.post("/auth/sessions/revoke-others")
            assert r.status_code == 200, r.text
            _assert_new_row(before, "user", pid, _issued(fresh, auth.COOKIE_NAME, pid))
    finally:
        sec.current_step = real_step

        async def _clear():
            async with get_session() as s:
                await s.execute(update(User).where(User.id == pid).values(**sec.clear_two_factor_values()))
        asyncio.run(_clear())


def case_two_inserts_for_one_login_in_the_same_ms_share_a_row():
    pid = f"same_ms_{uuid.uuid4().hex[:8]}"
    req = Request({"type": "http", "method": "POST", "path": "/", "headers": [(b"user-agent", b"ua")],
                   "client": (PEER, 1)})

    async def _twice():
        for _ in range(2):
            async with get_session() as s:
                await login_sessions.record(s, "user", pid, 1765900000123, req)
    asyncio.run(_twice())
    assert [r.issued_ms for r in _rows("user", pid)] == [1765900000123]


def case_flag_off_writes_no_row_and_signs_in_as_today():
    name, cid = _seed_chatter()
    with _Flag(False):
        c = _client()
        r = c.post("/chatter/login", json={"username": name, "password": fx.PASSWORD})
        assert r.status_code == 200, r.text
        _issued(c, chatters.COOKIE_NAME, cid)
        assert c.get("/chatter/me").json()["username"] == name
    assert _rows("chatter", cid) == []


def case_a_failed_insert_never_fails_the_sign_in():
    name, cid = _seed_chatter()
    real = login_sessions.record

    async def _boom(*_a, **_k):
        raise RuntimeError("db locked")
    login_sessions.record = _boom
    try:
        with _Flag(True):
            c = _client()
            r = c.post("/chatter/login", json={"username": name, "password": fx.PASSWORD})
            assert r.status_code == 200, r.text
            assert c.get("/chatter/me").json()["username"] == name
    finally:
        login_sessions.record = real
    assert _rows("chatter", cid) == []


def case_a_stalled_insert_does_not_hold_the_sign_in_past_its_bound():
    name, cid = _seed_chatter()
    real = login_sessions.record

    async def _stall(*_a, **_k):
        await asyncio.sleep(30)
    login_sessions.record = _stall
    try:
        with _Flag(True):
            c = _client()
            t0 = time.monotonic()
            r = c.post("/chatter/login", json={"username": name, "password": fx.PASSWORD})
            took = time.monotonic() - t0
            assert r.status_code == 200, r.text
            assert took < 8, took
            _issued(c, chatters.COOKIE_NAME, cid)
    finally:
        login_sessions.record = real
    assert _rows("chatter", cid) == []


def case_a_chatter_sign_in_that_fails_on_identity_leaves_no_device_row():
    name, cid = _seed_chatter()
    real = chatters.load_identity

    async def _gone(_cid):
        return None
    chatters.load_identity = _gone
    try:
        with _Flag(True):
            c = _client()
            r = c.post("/chatter/login", json={"username": name, "password": fx.PASSWORD})
            assert r.status_code == 500, r.text
    finally:
        chatters.load_identity = real
    assert _rows("chatter", cid) == []


def case_mcp_internal_sign_in_writes_no_device_row():
    import mcp_api
    import toolbox
    pid = IDS["agency_a_owner"]
    with _Flag(True):
        before = _rows("user", pid)
        creds = toolbox.Creds(client_host=PEER)
        status, body, cookies = asyncio.run(mcp_api._inner(
            creds, "POST", "/auth/sign-in", {"username": "agency_a_owner", "password": fx.PASSWORD}))
        assert status == 200 and mcp_api._session(cookies), (status, body)
    assert len(_rows("user", pid)) == len(before)


_harness.run()
