#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import audit_labels  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import login_throttle  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Action, Chatter, ChatterUser, LoginSession, PushSubscription, User  # noqa: E402
from sqlalchemy import select  # noqa: E402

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


def _run(coro_fn):
    return asyncio.run(coro_fn())


def _issued(client, cookie: str) -> int:
    return int(client.cookies.get(cookie).split(".")[1])


def _seed_chatter(owners: tuple[str, ...] = ("agency_a_owner",)) -> tuple[str, str]:
    name = f"lsa_{uuid.uuid4().hex[:8]}"

    async def _write():
        now = datetime.utcnow()
        async with get_session() as s:
            cid = uuid.uuid4().hex
            s.add(Chatter(id=cid, username=name, password=fx.PASSWORD, display_name=name,
                          created_at=now, last_seen_at=now))
            await s.flush()
            for owner in owners:
                s.add(ChatterUser(chatter_id=cid, user_id=IDS[owner], created_at=now))
            return cid
    return name, _run(_write)


def _seed_owner() -> tuple[str, str]:
    name = f"lsao_{uuid.uuid4().hex[:8]}"

    async def _write():
        now = datetime.utcnow()
        async with get_session() as s:
            uid = uuid.uuid4().hex
            s.add(User(id=uid, username=name, password=fx.PASSWORD, created_at=now, last_seen_at=now))
            return uid
    return name, _run(_write)


def _sign_in(name: str):
    c = _client()
    r = c.post("/auth/sign-in", json={"username": name, "password": fx.PASSWORD})
    assert r.status_code == 200, r.text
    time.sleep(0.005)
    return c


def _rows(kind: str, pid: str) -> dict[int, LoginSession]:
    async def _read():
        async with get_session() as s:
            rows = (await s.execute(select(LoginSession).where(
                LoginSession.kind == kind, LoginSession.principal_id == pid))).scalars().all()
            return {r.issued_ms: r for r in rows}
    return _run(_read)


def _seed_push(kind: str, pid: str, issued: int) -> str:
    sub_id = uuid.uuid4().hex

    async def _write():
        async with get_session() as s:
            s.add(PushSubscription(id=sub_id, endpoint=f"https://push.example/{sub_id}", p256dh="k", auth="a",
                                   principal_kind=kind, principal_id=pid, issued_ms=issued))
    _run(_write)
    return sub_id


def _push_ids(kind: str, pid: str) -> set[str]:
    async def _read():
        async with get_session() as s:
            return set((await s.execute(select(PushSubscription.id).where(
                PushSubscription.principal_kind == kind, PushSubscription.principal_id == pid))).scalars().all())
    return _run(_read)


def _actors_after(kind: str, pid: str):
    model = User if kind == "user" else Chatter

    async def _read():
        async with get_session() as s:
            return (await s.get(model, pid)).actors_valid_after
    return _run(_read)


def _audited(action: str) -> bool:
    async def _read():
        async with get_session() as s:
            return (await s.execute(select(Action.id).where(Action.action == action))).first() is not None
    return _run(_read)


def _employee_id(owner, username: str) -> int:
    rows = [r for r in owner.get("/admin/employees").json()["employees"] if r.get("username") == username]
    assert len(rows) == 1, rows
    return rows[0]["id"]


def _check_mine(kind: str, name: str, pid: str, cookie: str, me: str) -> None:
    with _flag(True):
        a, b = _sign_in(name), _sign_in(name)
        ia, ib = _issued(a, cookie), _issued(b, cookie)
        sub_b, sub_a = _seed_push(kind, pid, ib), _seed_push(kind, pid, ia)
        r = a.get("/auth/sessions")
        assert r.status_code == 200, r.text
        items = r.json()["sessions"]
        assert len(items) == 2, items
        assert [i["current"] for i in items].count(True) == 1, items
        rows = _rows(kind, pid)
        mine = next(i for i in items if i["current"])
        assert mine["sid"] == rows[ia].sid, (mine, rows[ia].sid)
        assert all("ip" not in i and i["country"] == "XX" for i in items), items
        assert mine["device"] == {"kind": "desktop", "os": "Mac", "browser": "Chrome"}, mine
        assert mine["last_seen_at"] and mine["created_at"], mine

        before = _actors_after(kind, pid)
        sid_b = rows[ib].sid
        r = a.post(f"/auth/sessions/{sid_b}/logout")
        assert r.status_code == 200, r.text
        assert _rows(kind, pid)[ib].revoked_at is not None
        assert _rows(kind, pid)[ia].revoked_at is None
        assert b.get("/auth/2fa").status_code == 401
        assert a.get("/auth/2fa").status_code == 200
        assert a.get(me).json() is not None
        assert _push_ids(kind, pid) == {sub_a}, (_push_ids(kind, pid), sub_b)
        after = _actors_after(kind, pid)
        assert after is not None and (before is None or after > before), (before, after)
        action = f"POST /auth/sessions/{sid_b}/logout"
        assert _audited(action), action
        assert audit_labels.action_label(action) == "Logged out a device"
        assert [i["sid"] for i in a.get("/auth/sessions").json()["sessions"]] == [rows[ia].sid]
        assert a.post(f"/auth/sessions/{sid_b}/logout").status_code == 404


def case_owner_lists_devices_marks_this_one_and_logs_one_out():
    name, uid = _seed_owner()
    _check_mine("user", name, uid, auth.COOKIE_NAME, "/auth/me")


def case_chatter_lists_devices_marks_this_one_and_logs_one_out():
    name, cid = _seed_chatter()
    _check_mine("chatter", name, cid, chatters.COOKIE_NAME, "/chatter/me")


def case_unknown_or_someone_elses_sid_is_404():
    oname, _uid = _seed_owner()
    cname, cid = _seed_chatter()
    with _flag(True):
        o, ch = _sign_in(oname), _sign_in(cname)
        csid = _rows("chatter", cid)[_issued(ch, chatters.COOKIE_NAME)].sid
        assert o.post(f"/auth/sessions/{csid}/logout").status_code == 404
        assert o.post(f"/auth/sessions/{uuid.uuid4().hex}/logout").status_code == 404
        assert ch.get("/chatter/me").json() is not None
        assert _rows("chatter", cid)[_issued(ch, chatters.COOKIE_NAME)].revoked_at is None


def case_revoke_others_marks_the_other_rows_revoked():
    name, uid = _seed_owner()
    with _flag(True):
        a, b, c = _sign_in(name), _sign_in(name), _sign_in(name)
        ia, ib, ic = (_issued(x, auth.COOKIE_NAME) for x in (a, b, c))
        sub_b = _seed_push("user", uid, ib)
        before = _actors_after("user", uid)
        r = a.post("/auth/sessions/revoke-others")
        assert r.status_code == 200, r.text
        rows = _rows("user", uid)
        assert rows[ib].revoked_at is not None and rows[ic].revoked_at is not None
        assert rows[ia].revoked_at is None
        assert sub_b not in _push_ids("user", uid)
        assert _actors_after("user", uid) != before
        new = _issued(a, auth.COOKIE_NAME)
        assert [i["sid"] for i in a.get("/auth/sessions").json()["sessions"]] == [rows[new].sid]
        assert _audited("POST /auth/sessions/revoke-others")


def case_revoke_others_emits_sessions_revoked_once():
    import events
    name, _uid = _seed_owner()
    sent = []
    real = events.publish_state
    with _flag(True):
        a, _b = _sign_in(name), _sign_in(name)
        events.publish_state = lambda kind, **kw: sent.append(kind)
        try:
            assert a.post("/auth/sessions/revoke-others").status_code == 200
        finally:
            events.publish_state = real
    assert sent.count("sessions_revoked") == 1, sent


def case_local_logout_drops_the_device_from_the_list():
    oname, uid = _seed_owner()
    cname, cid = _seed_chatter()
    for kind, name, pid, cookie, path in (("user", oname, uid, auth.COOKIE_NAME, "/auth/logout"),
                                          ("chatter", cname, cid, chatters.COOKIE_NAME, "/chatter/logout")):
        with _flag(True):
            a, b = _sign_in(name), _sign_in(name)
            ia, ib = _issued(a, cookie), _issued(b, cookie)
            assert b.post(path).status_code == 200
            rows = _rows(kind, pid)
            assert rows[ib].revoked_at is not None and rows[ia].revoked_at is None
            assert [i["sid"] for i in a.get("/auth/sessions").json()["sessions"]] == [rows[ia].sid]
    with _flag(True):
        c = _sign_in(oname)
        ic = _issued(c, auth.COOKIE_NAME)
    with _flag(False):
        assert c.post("/auth/logout").status_code == 200
    assert _rows("user", uid)[ic].revoked_at is None


def case_push_forget_waits_for_commit():
    import login_sessions
    import push_send
    name, uid = _seed_owner()
    with _flag(True):
        c = _sign_in(name)
        issued = _issued(c, auth.COOKIE_NAME)
        sub = _seed_push("user", uid, issued)
        sid = _rows("user", uid)[issued].sid
        push_send._subs[sub] = object()

        async def _rolled_back():
            try:
                async with get_session() as s:
                    assert await login_sessions.log_out(s, "user", uid, sid=sid) == 1
                    assert sub in push_send._subs
                    raise RuntimeError("abort")
            except RuntimeError:
                pass
        _run(_rolled_back)
        assert sub in push_send._subs and sub in _push_ids("user", uid)

        async def _committed():
            async with get_session() as s:
                assert await login_sessions.log_out(s, "user", uid, sid=sid) == 1
        _run(_committed)
        assert sub not in push_send._subs and sub not in _push_ids("user", uid)


def case_owner_lists_and_logs_out_an_employee_device():
    cname, cid = _seed_chatter()
    with _flag(True):
        owner = _sign_in("agency_a_owner")
        x, y = _sign_in(cname), _sign_in(cname)
        ix, iy = _issued(x, chatters.COOKIE_NAME), _issued(y, chatters.COOKIE_NAME)
        sub_x = _seed_push("chatter", cid, ix)
        eid = _employee_id(owner, cname)
        r = owner.get(f"/admin/employees/{eid}/sessions")
        assert r.status_code == 200, r.text
        items = r.json()["sessions"]
        rows = _rows("chatter", cid)
        assert {i["sid"] for i in items} == {rows[ix].sid, rows[iy].sid}, items
        assert not any(i["current"] for i in items) and all("ip" not in i for i in items), items
        before = _actors_after("chatter", cid)
        path = f"/admin/employees/{eid}/sessions/{rows[ix].sid}/logout"
        r = owner.post(path)
        assert r.status_code == 200, r.text
        assert x.get("/auth/2fa").status_code == 401
        assert y.get("/chatter/me").json() is not None
        assert sub_x not in _push_ids("chatter", cid)
        assert _actors_after("chatter", cid) != before
        assert _audited(f"POST {path}")
        assert audit_labels.action_label(f"POST {path}") == "Logged out an employee's device"
        oname, uid = _seed_owner()
        other = _sign_in(oname)
        usid = _rows("user", uid)[_issued(other, auth.COOKIE_NAME)].sid
        assert owner.post(f"/admin/employees/{eid}/sessions/{usid}/logout").status_code == 404
        assert other.get("/auth/me").json() is not None


def case_chatter_and_other_owner_refused_on_owner_route():
    cname, cid = _seed_chatter()
    with _flag(True):
        owner_a = _sign_in("agency_a_owner")
        ch = _sign_in(cname)
        eid = _employee_id(owner_a, cname)
        sid = _rows("chatter", cid)[_issued(ch, chatters.COOKIE_NAME)].sid
        assert ch.get(f"/admin/employees/{eid}/sessions").status_code in (401, 403)
        assert ch.post(f"/admin/employees/{eid}/sessions/{sid}/logout").status_code in (401, 403)
        owner_b = _sign_in("agency_b_owner")
        assert owner_b.get(f"/admin/employees/{eid}/sessions").status_code == 404
        assert owner_b.post(f"/admin/employees/{eid}/sessions/{sid}/logout").status_code == 404
        assert _rows("chatter", cid)[_issued(ch, chatters.COOKIE_NAME)].revoked_at is None


def case_shared_login_refused_on_owner_route():
    cname, cid = _seed_chatter(("agency_a_owner", "agency_b_owner"))
    with _flag(True):
        owner_a = _sign_in("agency_a_owner")
        ch = _sign_in(cname)
        eid = _employee_id(owner_a, cname)
        assert owner_a.get(f"/admin/employees/{eid}/sessions").status_code == 409
        sid = _rows("chatter", cid)[_issued(ch, chatters.COOKIE_NAME)].sid
        assert owner_a.post(f"/admin/employees/{eid}/sessions/{sid}/logout").status_code == 409


def case_flag_off_every_new_route_is_404():
    cname, cid = _seed_chatter()
    with _flag(True):
        ch = _sign_in(cname)
    issued = _issued(ch, chatters.COOKIE_NAME)
    sid = _rows("chatter", cid)[issued].sid
    with _flag(False):
        owner = _sign_in("agency_a_owner")
        eid = _employee_id(owner, cname)
        assert ch.get("/auth/sessions").status_code == 404
        assert ch.post(f"/auth/sessions/{sid}/logout").status_code == 404
        assert owner.get(f"/admin/employees/{eid}/sessions").status_code == 404
        assert owner.post(f"/admin/employees/{eid}/sessions/{sid}/logout").status_code == 404
        assert ch.post("/auth/sessions/revoke-others").status_code == 200
    assert _rows("chatter", cid)[issued].revoked_at is None


def case_cookie_without_row_is_not_listed():
    name, uid = _seed_owner()
    with _flag(False):
        old = _sign_in(name)
    with _flag(True):
        c = _sign_in(name)
        items = c.get("/auth/sessions").json()["sessions"]
        assert [i["sid"] for i in items] == [_rows("user", uid)[_issued(c, auth.COOKIE_NAME)].sid], items
        assert _issued(old, auth.COOKIE_NAME) not in _rows("user", uid)


_harness.run()
