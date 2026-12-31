#!/usr/bin/env python3
import _harness  # MUST be first: binds a throwaway temp DB (unset env falls back to PROD)

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import commit_cache  # noqa: E402
import events  # noqa: E402
import login_sessions  # noqa: E402
import login_throttle  # noqa: E402
import push_scope  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chatter, ChatterUser, LoginSession, User  # noqa: E402
from sqlalchemy import event, select, update  # noqa: E402
from starlette.requests import Request  # noqa: E402

IDS = fx.seed_two_agencies()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0 Safari/537.36"
PEER = "203.0.113.9"


def _client():
    from fastapi.testclient import TestClient
    return TestClient(_harness.make_client().app, client=(PEER, 50000), headers={"user-agent": UA})


@contextmanager
def _flag(on: bool):
    prior = os.environ.get("LOGIN_DEVICES")
    os.environ["LOGIN_DEVICES"] = "1" if on else ""
    login_throttle.reset()
    try:
        yield
    finally:
        if prior is None:
            os.environ.pop("LOGIN_DEVICES", None)
        else:
            os.environ["LOGIN_DEVICES"] = prior


@contextmanager
def _statements():
    seen: list[str] = []

    def _on(_conn, _cursor, statement, *_a):
        seen.append(statement)
    event.listen(engine.sync_engine, "before_cursor_execute", _on)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on)


def _ls(seen: list[str], verb: str = "") -> list[str]:
    return [q for q in seen if "login_sessions" in q and q.lstrip().upper().startswith(verb)]


def _row(kind: str, pid: str, issued: int) -> LoginSession | None:
    async def _read():
        async with get_session() as s:
            return (await s.execute(select(LoginSession).where(
                LoginSession.kind == kind, LoginSession.principal_id == pid, LoginSession.issued_ms == issued,
            ))).scalar_one_or_none()
    return asyncio.run(_read())


def _issued(client, cookie: str) -> int:
    return int(client.cookies.get(cookie).split(".")[1])


def _seed_chatter() -> tuple[str, str]:
    name = f"lt_{uuid.uuid4().hex[:8]}"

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


def _seed_owner() -> tuple[str, str]:
    name = f"lto_{uuid.uuid4().hex[:8]}"

    async def _write():
        now = datetime.utcnow()
        async with get_session() as s:
            uid = uuid.uuid4().hex
            s.add(User(id=uid, username=name, password=fx.PASSWORD, created_at=now, last_seen_at=now))
            return uid
    return name, asyncio.run(_write())


def _sign_in(name: str, path: str = "/auth/sign-in"):
    c = _client()
    r = c.post(path, json={"username": name, "password": fx.PASSWORD})
    assert r.status_code == 200, r.text
    time.sleep(0.005)
    return c


def _revoke(kind: str, pid: str, issued: int) -> None:
    async def _write():
        async with get_session() as s:
            res = await s.execute(update(LoginSession).where(
                LoginSession.kind == kind, LoginSession.principal_id == pid, LoginSession.issued_ms == issued,
            ).values(revoked_at=datetime.utcnow()))
            assert res.rowcount == 1
        events.publish_state("sessions_revoked", agency=events.sessions_audience(kind, pid))
    asyncio.run(_write())


def _cleared(r, cookie: str) -> bool:
    return any(h.startswith(f"{cookie}=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))


def _check_revoked_one(kind: str, a, b, cookie: str, pid: str, me: str) -> None:
    _revoke(kind, pid, _issued(a, cookie))
    again = _client()
    again.cookies.set(cookie, a.cookies.get(cookie))
    r = again.get(me)
    assert r.status_code == 200 and r.json() is None, (r.status_code, r.text)
    assert _cleared(r, cookie), r.headers
    r = a.get("/auth/2fa")
    assert r.status_code == 401, (r.status_code, r.text)
    assert _cleared(r, cookie), r.headers
    assert a.cookies.get(cookie) is None
    r = b.get("/auth/2fa")
    assert r.status_code == 200, (r.status_code, r.text)
    assert b.get(me).json() is not None


def case_owner_revoked_device_401_and_cleared_sibling_stays():
    name, uid = _seed_owner()
    with _flag(True):
        a, b = _sign_in(name), _sign_in(name)
        ia, ib = _issued(a, auth.COOKIE_NAME), _issued(b, auth.COOKIE_NAME)
        assert ia != ib
        assert asyncio.run(push_scope.accounts_for("user", uid, ia)) is not None
        _check_revoked_one("user", a, b, auth.COOKIE_NAME, uid, "/auth/me")
        assert asyncio.run(push_scope.accounts_for("user", uid, ia)) is None
        assert asyncio.run(push_scope.accounts_for("user", uid, ib)) is not None


def case_chatter_revoked_device_401_and_cleared_sibling_stays():
    name, cid = _seed_chatter()
    with _flag(True):
        a, b = _sign_in(name), _sign_in(name)
        ia, ib = _issued(a, chatters.COOKIE_NAME), _issued(b, chatters.COOKIE_NAME)
        assert a.get("/chatter/me").json()["username"] == name
        assert asyncio.run(push_scope.accounts_for("chatter", cid, ia)) is not None
        _check_revoked_one("chatter", a, b, chatters.COOKIE_NAME, cid, "/chatter/me")
        assert asyncio.run(push_scope.accounts_for("chatter", cid, ia)) is None
        assert asyncio.run(push_scope.accounts_for("chatter", cid, ib)) is not None


def _check_relogin(name: str, kind: str, cookie: str, pid: str, me: str) -> None:
    with _flag(True):
        a = _sign_in(name)
        _revoke(kind, pid, _issued(a, cookie))
        r = a.post("/auth/sign-in", json={"username": name, "password": fx.PASSWORD})
        assert r.status_code == 200, r.text
        assert not _cleared(r, cookie), r.headers.get_list("set-cookie")
        assert a.cookies.get(cookie) is not None
        assert a.get(me).json() is not None


def case_owner_revoked_device_signs_in_again_and_keeps_cookie():
    name, uid = _seed_owner()
    _check_relogin(name, "user", auth.COOKIE_NAME, uid, "/auth/me")


def case_chatter_revoked_device_signs_in_again_and_keeps_cookie():
    name, cid = _seed_chatter()
    _check_relogin(name, "chatter", chatters.COOKIE_NAME, cid, "/chatter/me")


def case_revoked_ticket_is_refused():
    import account_security as sec
    import account_security_api as api
    from fastapi import HTTPException
    name, uid = _seed_owner()
    with _flag(True):
        ticket = sec.make_signed("verify", "user", uid)
        issued = int(ticket.split(".")[4])

        async def _check():
            async with get_session() as s:
                s.add(LoginSession(sid=uuid.uuid4().hex, kind="user", principal_id=uid, issued_ms=issued,
                                   revoked_at=datetime.utcnow()))
                await s.flush()
                try:
                    await api._ticket_principal(s, ticket, "verify")
                except HTTPException as e:
                    return e.status_code
                return 200
        assert asyncio.run(_check()) == 401


def _touch_case(name: str, kind: str, cookie: str, pid: str, me: str) -> None:
    with _flag(False):
        c = _sign_in(name)
    issued = _issued(c, cookie)
    assert _row(kind, pid, issued) is None
    with _flag(True):
        r = c.get(me)
        assert r.status_code == 200 and r.json() is not None, r.text
        row = _row(kind, pid, issued)
        assert row is not None and row.country == "XX" and row.revoked_at is None
        with _statements() as seen:
            for _ in range(5):
                assert c.get(me).json() is not None
        assert _ls(seen, "UPDATE") == [] and _ls(seen, "INSERT") == [], _ls(seen)

        stale = datetime.utcnow() - timedelta(hours=1)

        async def _age():
            async with get_session() as s:
                await s.execute(update(LoginSession).where(LoginSession.sid == row.sid).values(
                    last_seen_at=stale, country=None))
        asyncio.run(_age())
        key = (kind, pid, issued)
        login_sessions._touched[key] -= login_sessions.LAST_SEEN_TOUCH_S + 1
        with _statements() as seen:
            for _ in range(3):
                assert c.get(me).json() is not None
        assert len(_ls(seen, "UPDATE")) == 1 and _ls(seen, "INSERT") == [], _ls(seen)
        fresh = _row(kind, pid, issued)
        assert fresh.last_seen_at > stale + timedelta(minutes=59) and fresh.country == "XX"


def case_owner_cookie_without_row_gets_one_and_touches_once_per_300s():
    name, uid = _seed_owner()
    _touch_case(name, "user", auth.COOKIE_NAME, uid, "/auth/me")


def case_chatter_cookie_without_row_gets_one_and_touches_once_per_300s():
    name, cid = _seed_chatter()
    _touch_case(name, "chatter", chatters.COOKIE_NAME, cid, "/chatter/me")


def case_failed_touch_waits_for_next_window():
    name, uid = _seed_owner()
    with _flag(False):
        c = _sign_in(name)
    issued = _issued(c, auth.COOKIE_NAME)
    failed = []

    def _boom(_conn, _cursor, statement, *_a):
        if not failed and statement.lstrip().upper().startswith("UPDATE LOGIN_SESSIONS"):
            failed.append(statement)
            raise RuntimeError("injected touch failure")
    with _flag(True):
        event.listen(engine.sync_engine, "before_cursor_execute", _boom)
        try:
            assert c.get("/auth/me").json() is not None
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _boom)
        assert failed and _row("user", uid, issued) is None
        with _statements() as seen:
            assert c.get("/auth/me").json() is not None
        assert _ls(seen, "UPDATE") == [] and _ls(seen, "INSERT") == [], _ls(seen)
        login_sessions._touched[("user", uid, issued)] -= login_sessions.LAST_SEEN_TOUCH_S + 1
        with _statements() as seen:
            assert c.get("/auth/me").json() is not None
        assert len(_ls(seen, "UPDATE")) == 1, _ls(seen)
        assert _row("user", uid, issued) is not None


def case_chatter_logout_kills_copied_cookie_at_once():
    name, cid = _seed_chatter()
    with _flag(True):
        a = _sign_in(name)
        copy = _client()
        copy.cookies.set(chatters.COOKIE_NAME, a.cookies.get(chatters.COOKIE_NAME))
        assert copy.get("/auth/2fa").status_code == 200
        assert a.post("/chatter/logout").status_code == 200
        r = copy.get("/auth/2fa")
        assert r.status_code == 401, (r.status_code, r.text)


def case_full_map_evicts_expired_before_fresh():
    saved_max, saved = login_sessions._TOUCHED_MAX, dict(login_sessions._touched)
    login_sessions._TOUCHED_MAX = 3
    login_sessions._touched.clear()
    try:
        now = time.monotonic()
        old = now - login_sessions.LAST_SEEN_TOUCH_S - 1
        e1, e2, x, n1, n2 = (("user", f"k{i}", i) for i in range(5))
        login_sessions._mark(e1, old)
        login_sessions._mark(e2, old)
        login_sessions._mark(x, now)
        login_sessions._mark(n1, now)
        login_sessions._mark(n2, now)
        assert x in login_sessions._touched, login_sessions._touched
        assert e1 not in login_sessions._touched and e2 not in login_sessions._touched
        assert len(login_sessions._touched) <= 3
    finally:
        login_sessions._TOUCHED_MAX = saved_max
        login_sessions._touched.clear()
        login_sessions._touched.update(saved)


def case_touch_window_matches_the_cookie_touch():
    assert login_sessions.LAST_SEEN_TOUCH_S == auth.LAST_SEEN_TOUCH_S == chatters.LAST_SEEN_TOUCH_S


def case_owner_request_runs_no_extra_query_when_on():
    name, _uid = _seed_owner()
    counts = {}
    for on in (False, True):
        with _flag(on):
            c = _sign_in(name)
            c.get("/auth/me")
            with _statements() as seen:
                for _ in range(3):
                    assert c.get("/auth/me").json() is not None
            counts[on] = len(seen)
    assert counts[True] == counts[False], counts


def case_owner_revoked_check_is_a_point_lookup():
    name, uid = _seed_owner()
    with _flag(True):
        c = _sign_in(name)
        c.get("/auth/me")
        commit_cache._entries.clear()
        with _statements() as seen:
            assert c.get("/auth/me").json() is not None
    reads = _ls(seen, "SELECT")
    assert reads and all("json_group_array(login_sessions" not in q for q in reads), reads
    assert all("login_sessions.issued_ms =" in q for q in reads), reads


def case_chatter_cache_miss_runs_no_extra_query_when_on():
    import chatter_identity_cache as identity_cache
    name, _cid = _seed_chatter()
    counts = {}
    for on in (False, True):
        with _flag(on):
            c = _sign_in(name)
            c.get("/chatter/me")
            with _statements() as seen:
                for _ in range(3):
                    identity_cache.invalidate()
                    assert c.get("/chatter/me").json() is not None
            counts[on] = len(seen)
    assert counts[True] == counts[False], counts


def case_flag_off_runs_no_login_sessions_sql():
    oname, uid = _seed_owner()
    cname, cid = _seed_chatter()
    with _flag(False):
        with _statements() as seen:
            o = _sign_in(oname)
            ch = _sign_in(cname)
            for _ in range(3):
                assert o.get("/auth/me").json() is not None
                assert o.get("/auth/2fa").status_code == 200
                assert ch.get("/chatter/me").json() is not None
            push_scope.clear()
            assert asyncio.run(push_scope.accounts_for("user", uid, _issued(o, auth.COOKIE_NAME))) is not None
            assert asyncio.run(push_scope.accounts_for("chatter", cid, _issued(ch, chatters.COOKIE_NAME))) is not None
        assert _ls(seen) == [], _ls(seen)
    assert login_sessions._touched == {} or all(k[1] not in (uid, cid) for k in login_sessions._touched)


_harness.run()
